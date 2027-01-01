"""File dialogs and notices of the browser UI, drawn by the app like its other dialogs.

They are polled like ``portable_file_dialogs`` (``ready()``, then ``result()``). *Open* uploads
files from the user's computer into the file folder (the browser's own file picker, or files dropped
on the page) or picks one already there; *Save* and *Select folder* name a file or folder in the
file folder and, when the user wants, download it once the app has saved it
(:func:`editor_gui.file_dialogs.saved`). All three go into the subfolders of the file folder, never
above it, and read and write in the folder they show.

:class:`DialogHost` shows them one at a time: nested in the topmost open dialog (from
``end_dialog``), so a dialog that asked for a file stays open below, or on their own when no dialog
is open."""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from imgui_bundle import imgui

from editor_gui import web
from editor_gui.strings import S
from editor_gui.web.files import (
    DATABASE_SIDE_FILES,
    Entry,
    FileFolder,
    FileInUseError,
    matches,
    safe_name,
)
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.icon_button import ICON_DOWNLOAD
from editor_gui.widgets.replace_file import replace_file_question
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.text_util import fit_text
from editor_gui.widgets.x_button import (
    glyph_button,
    small_glyph_size,
    small_x_size,
    x_button,
)
from xknxeditor.app.file_size import human_size
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.settings import load_settings, save_settings

if TYPE_CHECKING:
    from editor_gui.web.server import WebHub

_ids = itertools.count(1)
_WIDTH = 620.0
_LIST_HEIGHT = 220.0
# Where there is less room, the list scrolls sideways.
_NARROW_LIST = 560.0
_NARROW_FOLDER_LIST = 300.0
# How often an open dialog reads the file folder again (seconds).
_REFRESH_SECONDS = 2.0
# The entry of a list that leads to the folder above.
_UP = Entry("..", 0, 0.0, folder=True)


def filter_pairs(filters: list[str] | None) -> list[tuple[str, list[str]]]:
    """``portable_file_dialogs`` filters (label, patterns, label, patterns, …) as pairs."""
    items = list(filters or [])
    pairs: list[tuple[str, list[str]]] = []
    for i in range(0, len(items) - 1, 2):
        patterns = [p for p in items[i + 1].split() if p]
        pairs.append((items[i], ["*"] if patterns == ["*"] else patterns))
    return pairs


def _suffixes(patterns: list[str]) -> list[str]:
    """The extensions of a file type: ``.knxproj`` for ``*.knxproj``. A save adds the first one
    to a name that has none of them."""
    return [
        pattern[1:]
        for pattern in patterns
        if pattern.startswith("*.") and not any(c in pattern[2:] for c in "*?[")
    ]


def _modified(timestamp: float) -> str:
    """A file's time in local time in the regional date and time formats."""
    return date_time_text(datetime.fromtimestamp(timestamp))


def _download_default(filters: list[tuple[str, list[str]]]) -> bool:
    """Whether "Download to this computer" starts ticked: not when a project is saved, which
    stays on the server, but for exports."""
    return not any("*.xknx" in patterns for _, patterns in filters[:1])


def _download_wanted(title: str, default: bool) -> bool:
    """Whether "Download to this computer" starts ticked in a dialog of this title: as the user
    left it there, when that differs from ``default`` (saving a project on the server and
    exporting one are asked separately)."""
    choices = load_settings("web").get("download_choices")
    if isinstance(choices, dict):
        value = cast("dict[str, object]", choices).get(title)
        if isinstance(value, bool):
            return value
    return default


def _remember_download(title: str, value: bool, default: bool) -> None:
    """Keep the choice of a dialog of this title when it differs from ``default``."""
    settings = load_settings("web")
    stored = settings.get("download_choices")
    choices = (
        dict(cast("dict[str, object]", stored)) if isinstance(stored, dict) else {}
    )
    changed = choices.pop(title, None) is not None
    if value != default:
        choices[title] = value
        changed = True
    if changed:
        save_settings("web", {**settings, "download_choices": choices})


def _last_folder(files: FileFolder) -> Path:
    """The folder a file was last opened from or saved in, the file folder itself when it is gone."""
    last = load_settings("web").get("last_folder")
    folder = files.folder(last) if isinstance(last, str) else None
    return files.root if folder is None else folder


def _remember_folder(files: FileFolder, folder: Path) -> None:
    settings = load_settings("web")
    last = files.relative(folder)
    if settings.get("last_folder", "") != last:
        save_settings("web", {**settings, "last_folder": last})


class _Item:
    """Something :class:`DialogHost` shows: a file dialog or a notice."""

    popup_id = ""
    closing = False
    # The page actions of this item's buttons are keyed with this prefix.
    area_prefix = ""

    def draw(self) -> None:
        raise NotImplementedError

    def dismiss(self) -> None:
        """Close it without an answer."""
        self.closing = True


def _item_rect() -> tuple[float, float, float, float] | None:
    """The part of the last item's screen rectangle that shows, None when it is scrolled out of
    view."""
    if not imgui.is_item_visible():
        return None
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    drawn = imgui.get_window_draw_list()
    clip_low, clip_high = drawn.get_clip_rect_min(), drawn.get_clip_rect_max()
    x, y = max(low.x, clip_low.x), max(low.y, clip_low.y)
    width, height = min(high.x, clip_high.x) - x, min(high.y, clip_high.y) - y
    return (x, y, width, height) if width > 0 and height > 0 else None


class _Downloads:
    """The Download buttons in the rows of a list. The page starts the download itself, in the
    click's own handler: Safari allows it only there."""

    def __init__(self, hub: WebHub, prefix: str) -> None:
        self._hub = hub
        self._prefix = prefix
        self._urls: dict[Path, str] = {}
        # The buttons the page knows, and those drawn in this frame.
        self._known: set[str] = set()
        self._drawn: set[str] = set()

    def _url(self, path: Path) -> str:
        if path not in self._urls:
            self._urls[path] = self._hub.file_url(path)
        return self._urls[path]

    def button_drawn(self, path: Path) -> None:
        """The last item is the button of the file ``path``."""
        # What is open above the list (a question, a drop-down) takes the clicks.
        if imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id):
            return
        rect = _item_rect()
        if rect is None:
            return
        key = f"{self._prefix}{path.name}"
        self._drawn.add(key)
        action = {"kind": "download", "url": self._url(path), "name": path.name}
        self._hub.page_action(key, rect, action)

    def list_drawn(self) -> None:
        """The whole list is drawn: the page forgets the buttons that no longer show."""
        for key in self._known - self._drawn:
            self._hub.page_action(key, None, {})
        self._known, self._drawn = self._drawn, set()

    def start(self, path: Path) -> None:
        """The button of ``path`` was pressed, maybe with the keyboard."""
        self._hub.download(self._url(path), path.name)


def _enter_key() -> bool:
    """Whether Enter is pressed: on a row of the list it does what a double click does, as the
    keyboard does not get from the list to the buttons below."""
    return imgui.is_key_pressed(imgui.Key.enter) or imgui.is_key_pressed(
        imgui.Key.keypad_enter
    )


def _entries_table(
    table_id: str,
    entries: list[Entry],
    *,
    selected: set[str] | None = None,
    sizes: bool = True,
    download: bool = False,
    on_download: Callable[[Entry], None] | None = None,
    on_delete: Callable[[Entry], None] | None = None,
    focus: str = "",
) -> tuple[Entry | None, bool, Entry | None]:
    """The files (or folders) of the file folder as a table: the clicked entry, whether it was a
    double click (or Enter), and the entry whose Download button was clicked. With ``on_delete``,
    each file has a button that asks to delete it. ``focus``: the entry that gets the keyboard."""
    clicked: Entry | None = None
    double = False
    fetch: Entry | None = None
    delete = on_delete is not None
    columns = 2 + int(sizes) + int(download) + int(delete)
    # Fixed columns as wide as their widest content (always computed, never a width saved from an
    # earlier list), the name gets the rest and long names end in "…".
    flags = (
        imgui.TableFlags_.borders_inner
        | imgui.TableFlags_.row_bg
        | imgui.TableFlags_.scroll_y
        | imgui.TableFlags_.sizing_stretch_prop
        | imgui.TableFlags_.resizable
        | imgui.TableFlags_.no_saved_settings
    )
    if not begin_data_table(
        table_id,
        columns,
        flags,
        imgui.ImVec2(0, px(_LIST_HEIGHT)),
        # A list of folders alone has room on a phone.
        min_width=_NARROW_LIST if columns > 2 else _NARROW_FOLDER_LIST,
    ):
        return None, False, None
    imgui.table_setup_scroll_freeze(0, 1)
    imgui.table_setup_column(S.WEB_COL_NAME, imgui.TableColumnFlags_.width_stretch)
    if sizes:
        imgui.table_setup_column(
            S.WEB_COL_SIZE,
            imgui.TableColumnFlags_.width_fixed,
            max(imgui.calc_text_size(t).x for t in ("999.9 MB", S.WEB_COL_SIZE)),
        )
    imgui.table_setup_column(
        S.WEB_COL_MODIFIED,
        imgui.TableColumnFlags_.width_fixed,
        max(
            imgui.calc_text_size(t).x
            for t in (_modified(datetime.now().timestamp()), S.WEB_COL_MODIFIED)
        ),
    )
    if download:
        imgui.table_setup_column(
            "", imgui.TableColumnFlags_.width_fixed, small_glyph_size(ICON_DOWNLOAD).x
        )
    if delete:
        imgui.table_setup_column(
            "", imgui.TableColumnFlags_.width_fixed, small_x_size().x
        )
    data_table_headers()
    # Every row as high as one with buttons: only the rows in view are drawn, wherever the list is
    # scrolled to.
    row_height = (
        max(imgui.get_text_line_height(), small_glyph_size(ICON_DOWNLOAD).y)
        + 2 * imgui.get_style().cell_padding.y
    )
    focused = next(
        (i for i, e in enumerate(entries) if focus and e.name == focus), None
    )
    clipper = imgui.ListClipper()
    clipper.begin(len(entries), row_height)
    if focused is not None:
        clipper.include_item_by_index(focused)
    while clipper.step():
        for index in range(clipper.display_start, clipper.display_end):
            entry = entries[index]
            imgui.table_next_row(0, row_height)
            imgui.table_set_column_index(0)
            chosen = selected is not None and entry.name in selected
            row_flags = imgui.SelectableFlags_.allow_double_click
            if not download and not delete:
                row_flags |= imgui.SelectableFlags_.span_all_columns
            full = (
                f"{entry.name}/" if entry.folder and entry.name != ".." else entry.name
            )
            shown = fit_text(full, imgui.get_content_region_avail().x)
            if imgui.selectable(f"{shown}##{entry.name}", chosen, row_flags)[0]:
                clicked = entry
                double = imgui.is_mouse_double_clicked(imgui.MouseButton_.left) or (
                    _enter_key()
                )
            if index == focused:
                imgui.set_keyboard_focus_here(-1)
            if shown != full and imgui.is_item_hovered():
                imgui.set_tooltip(full)
            if sizes:
                imgui.table_next_column()
                if not entry.folder:
                    imgui.text_disabled(human_size(entry.size))
            imgui.table_next_column()
            if entry.name != "..":
                imgui.text_disabled(_modified(entry.modified))
            if download:
                imgui.table_next_column()
                if not entry.folder:
                    # An icon as the row's "x" to delete it, of the same size.
                    if glyph_button(
                        f"download_{entry.name}",
                        ICON_DOWNLOAD,
                        small_glyph_size(ICON_DOWNLOAD),
                    ):
                        fetch = entry
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(S.WEB_DOWNLOAD)
                    if on_download is not None:
                        on_download(entry)
            if on_delete is not None:
                imgui.table_next_column()
                if not entry.folder:
                    if x_button(f"delete_{entry.name}", small_x_size()):
                        on_delete(entry)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(S.WEB_DELETE_HINT)
    imgui.end_table()
    return clicked, double, fetch


class WebDialog(_Item):
    kind = ""

    def __init__(
        self,
        hub: WebHub,
        title: str,
        default_path: str = "",
        filters: list[str] | None = None,
        *,
        multiselect: bool = False,
        filter_index: int = 0,
    ) -> None:
        self.id = next(_ids)
        self._hub = hub
        self._done = threading.Event()
        self.title = title
        self.popup_id = f"{title}###web-file-dialog-{self.id}"
        self.area_prefix = f"dialog-{self.id}:"
        self.default_name = safe_name(default_path) if default_path else ""
        self.filters = filter_pairs(filters) or [(S.FILE_DIALOG_ALL_FILES, ["*"])]
        self.multiselect = multiselect
        self._filter = filter_index if 0 <= filter_index < len(self.filters) else 0
        self._name = self.default_name
        # The files chosen in the folder shown.
        self._selected: set[str] = set()
        self._status = ""
        # The folder shown: the file folder, or one below it.
        self.folder = self._start_folder(default_path)
        self._folders: list[Entry] = []
        self._files: list[Entry] = []
        self._unreadable = False
        self._read_at = 0.0
        self._read_again = _REFRESH_SECONDS
        # The files of a file type (its index), looked up again after each reading.
        self._matching: tuple[int, list[Entry]] | None = None
        # The row that gets the keyboard next, and whether the list shows a folder just entered.
        self._focus = ""
        self._entered = False
        # The folder whose list was drawn last.
        self._list_shown: Path | None = None
        self._downloads = _Downloads(hub, f"{self.area_prefix}file:")
        self._download_default = _download_default(self.filters)
        self._download = _download_wanted(title, self._download_default)
        # The file whose deletion the user is asked to confirm.
        self._deleting: str | None = None
        # Whether its question dialog is still to be opened.
        self._ask = False
        hub.open_dialog(self)

    def _start_folder(self, default_path: str) -> Path:
        return _last_folder(self._hub.files)

    def ready(self, timeout: int = 20) -> bool:
        return self._done.is_set()

    def kill(self) -> bool:
        self._finish()
        return True

    def event(self) -> dict[str, Any]:
        """What the browser page needs to know: whether files can be dropped on it."""
        return {
            "t": "dialog",
            "id": self.id,
            "upload": self.kind == "open",
            "multi": self.multiselect,
            "accept": self._accept_attribute(),
        }

    @property
    def filter_index(self) -> int:
        return self._filter

    def _accept_attribute(self) -> str:
        patterns = self.filters[self._filter][1]
        suffixes = [p[1:] for p in patterns if p.startswith("*.") and "*" not in p[2:]]
        return ",".join(suffixes)

    def answer(self, event: dict[str, Any]) -> None:
        """The user's answer (from this dialog, or an upload from the page)."""
        if self._done.is_set():
            return
        index = event.get("filter")
        if isinstance(index, int) and 0 <= index < len(self.filters):
            self._filter = index
        if event.get("ok") and not self._accept(event):
            return
        self._finish()

    def dismiss(self) -> None:
        self._finish()

    def _finish(self) -> None:
        self._done.set()
        self.closing = True
        self._hub.close_dialog(self.id)

    def _accept(self, event: dict[str, Any]) -> bool:
        """Take the answer; False when it names nothing usable (the dialog stays open)."""
        raise NotImplementedError

    def _refuse(self, name: str) -> None:
        """Tell that ``name`` cannot be used, in the dialog."""
        self._status = S.WEB_NAME_REFUSED.format(name=name)

    def _refuse_folder(self, name: str) -> None:
        """Tell that the folder in the typed ``name`` is not there, in the dialog."""
        folder = name.replace("\\", "/").rpartition("/")[0]
        self._status = S.WEB_NO_SUCH_FOLDER.format(name=folder or "/")

    def upload_event(self, event: dict[str, Any]) -> None:
        """Progress of an upload into this dialog, reported by the page (only *Open* takes
        uploads)."""
        if self.kind != "open":
            return
        state = event.get("state")
        if state == "start":
            self._status = S.WEB_UPLOADING.format(name=str(event.get("name", "")))
        elif state == "error":
            self._status = S.WEB_UPLOAD_FAILED.format(error=str(event.get("error", "")))
        elif state == "done":
            names = event.get("names")
            if isinstance(names, list) and names:
                self.answer({"ok": True, "names": cast("list[object]", names)})

    def _go_to(self, folder: Path) -> None:
        """Show ``folder``."""
        came_from = self.folder
        self.folder = folder
        self._selected = set()
        # A question about a file of the folder left ends: the name can be another file here.
        self._deleting = None
        self._read_at = 0.0
        # With the keyboard, on the folder it came from, or the first entry.
        if imgui.get_io().nav_visible:
            self._focus = came_from.name if came_from.parent == folder else ".."
        self._entered = True

    def _open_folder(self, entry: Entry) -> None:
        """Go into the folder of a row, or up for ".."."""
        self._status = ""
        up = entry.name == ".."
        self._go_to(self.folder.parent if up else self.folder / entry.name)

    def _read_folder(self) -> None:
        """Read the folder shown again now and then."""
        now = imgui.get_time()
        if self._read_at and now - self._read_at <= self._read_again:
            return
        files = self._hub.files
        there = files.existing(self.folder)
        if there != self.folder:  # deleted meanwhile
            self._go_to(there)
        started = time.perf_counter()
        try:
            self._folders, found = files.read(self.folder)
            self._unreadable = False
        except OSError:
            self._folders, found, self._unreadable = [], [], True
        self._files = [entry for entry in found if not self._beside_project(entry)]
        # A folder that takes long to read (a slow network drive) is read less often.
        took = time.perf_counter() - started
        self._read_again = max(_REFRESH_SECONDS, 20 * took)
        self._read_at = now or 1e-9
        self._matching = None

    def _beside_project(self, entry: Entry) -> bool:
        """Whether SQLite keeps the file beside the open project: nothing to open or download."""
        in_use = self._hub.file_in_use
        return (
            in_use is not None
            and entry.name.endswith(DATABASE_SIDE_FILES)
            and in_use(self.folder / entry.name)
        )

    def _listed(self) -> list[Entry]:
        """The files of the folder shown that the file type takes."""
        if self._matching is None or self._matching[0] != self._filter:
            patterns = self.filters[self._filter][1]
            found = [e for e in self._files if matches(e.name, patterns)]
            self._matching = (self._filter, found)
        return self._matching[1]

    def _list(self, *, files: bool = True) -> tuple[Entry | None, bool]:
        """The folder shown and what is in it: the folders, and the files with their buttons. A
        click on a folder goes into it. Returns the clicked file and whether it was a double
        click."""
        self._read_folder()
        root = self._hub.files.root
        imgui.text_disabled(S.WEB_SERVER_FILES)
        imgui.text_wrapped(f"{root.name}/{self._hub.files.relative(self.folder)}")
        entries = [_UP] if self.folder != root else []
        entries += self._folders
        if files:
            entries += self._listed()
        clicked: Entry | None = None
        double = False
        if entries:
            # A list drawn for the first time gives the keyboard to its headers by itself: the
            # row gets it in the frame after that.
            focus = self._focus if self._list_shown == self.folder else ""
            if focus:
                self._focus = ""
            self._list_shown = self.folder
            # A table for each folder: every one keeps where it was scrolled to.
            imgui.push_id(str(self.folder))
            clicked, double, fetch = _entries_table(
                "##web_files",
                entries,
                selected=self._selected,
                sizes=files,
                download=files,
                on_download=self._download_button,
                on_delete=self._ask_delete if files else None,
                focus=focus,
            )
            imgui.pop_id()
            if fetch is not None:
                self._downloads.start(self.folder / fetch.name)
        self._downloads.list_drawn()
        if note := self._list_note(files):
            imgui.text_wrapped(note)
        if clicked is None:
            return None, False
        # The second half of the double click that opened this folder means nothing in it.
        entered, self._entered = self._entered, False
        if entered and imgui.is_mouse_double_clicked(imgui.MouseButton_.left):
            return None, False
        if clicked.folder:
            self._open_folder(clicked)
            return None, False
        return clicked, double

    def _list_note(self, files: bool) -> str:
        """Why the list is empty, "" when it is not."""
        if self._unreadable:
            return S.WEB_FOLDER_UNREADABLE
        if not files:
            return "" if self._folders else S.WEB_NO_FOLDERS
        if self._listed():
            return ""
        if hidden := len(self._files):
            return S.WEB_FILES_HIDDEN(hidden).format(count=hidden)
        return "" if self._folders else S.WEB_NO_FILES

    def _download_button(self, entry: Entry) -> None:
        self._downloads.button_drawn(self.folder / entry.name)

    def _file_type(self) -> None:
        if len(self.filters) < 2:
            return
        imgui.text_disabled(S.WEB_FILE_TYPE)
        imgui.set_next_item_width(-1)
        changed, self._filter = combo(
            "##file_type", self._filter, [label for label, _ in self.filters]
        )
        if changed and self.kind == "open":
            self._hub.open_dialog(self)  # the page's file picker follows the type

    def _name_field(self, label: str) -> bool:
        """The name input; whether Enter was pressed in it."""
        imgui.text_disabled(label)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        entered, self._name = imgui.input_text(
            "##name", self._name, imgui.InputTextFlags_.enter_returns_true
        )
        return bool(entered)

    def _download_box(self) -> None:
        imgui.spacing()
        _, self._download = checkbox(S.WEB_DOWNLOAD_AFTER, self._download)

    def _ask_delete(self, entry: Entry) -> None:
        """A row's delete button: the user confirms in a dialog of its own first."""
        self._deleting = entry.name
        self._ask = True
        self._status = ""

    def delete(self, name: str) -> None:
        """Delete a file of the folder shown; a file the app holds open stays, with a note."""
        try:
            self._hub.delete_file(self._hub.files.relative(self.folder / name))
        except FileInUseError:
            self._status = S.WEB_FILE_IN_USE.format(name=name)
            return
        except OSError as exc:
            self._status = S.WEB_DELETE_FAILED.format(name=name, error=exc)
            return
        self._selected.discard(name)
        self._read_at = 0.0

    def _delete_confirmation(self) -> None:
        """While a file is to be deleted: a dialog over this one asks, with Delete and Cancel
        (Escape cancels)."""
        if self._deleting is None:
            return
        title = f"{S.WEB_DELETE_TITLE}###web-delete-{self.id}"
        if self._ask:
            imgui.open_popup(title)
            self._ask = False
        # Ended with end_popup, not end_dialog: the file dialogs are not drawn inside it again.
        if not begin_dialog(title, width=QUESTION_WIDTH):
            self._deleting = None
            return
        imgui.text_wrapped(S.WEB_DELETE_QUESTION.format(name=self._deleting))
        chosen = dialog_buttons(S.WEB_DELETE, S.BTN_CANCEL)
        if chosen == 0:
            self.delete(self._deleting)
        if chosen is not None:
            self._deleting = None
            imgui.close_current_popup()
        imgui.end_popup()

    def draw(self) -> None:
        if not begin_dialog(self.popup_id, width=_WIDTH):
            return
        if self.closing:
            imgui.close_current_popup()
        else:
            self._draw_content()
        end_dialog()

    def _draw_content(self) -> None:
        raise NotImplementedError


class WebOpenFile(WebDialog):
    """Pick or upload files; ``result()`` is the list of their server paths."""

    kind = "open"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._paths: list[str] = []
        super().__init__(*args, **kwargs)

    def _accept(self, event: dict[str, Any]) -> bool:
        names = event.get("names")
        if not isinstance(names, list):
            return False
        files = self._hub.files
        # Named from the file folder on: an upload may end when another folder is shown.
        given = [files.file(str(name)) for name in cast("list[object]", names)]
        found = [path for path in given if path is not None]
        if not self.multiselect:
            found = found[:1]
        if not found:
            return False
        self._paths = [str(path) for path in found]
        _remember_folder(files, found[0].parent)
        return True

    def result(self) -> list[str]:
        return list(self._paths)

    def _draw_content(self) -> None:
        if imgui.button(S.WEB_UPLOAD):
            self._status = ""
            self._hub.request_pick(self)
        # A click on the button opens the browser's file picker in the page itself (Firefox and
        # Safari open it only from the click's own handler).
        self._hub.page_action(
            f"{self.area_prefix}pick", _item_rect(), {**self.event(), "kind": "pick"}
        )
        imgui.same_line()
        imgui.text_disabled(S.WEB_DROP_HINT)
        if self._status:
            imgui.text_wrapped(self._status)
        imgui.spacing()
        self._file_type()
        clicked, double = self._list()
        # Not a file the list no longer shows (another file type, deleted meanwhile).
        if self._selected:
            self._selected &= {entry.name for entry in self._listed()}
        self._delete_confirmation()
        if clicked is not None:
            before = set(self._selected)
            # A finger has no Ctrl key: each tap adds a file or takes it away.
            add = imgui.get_io().key_ctrl or web.touch_used()
            if not (self.multiselect and add):
                self._selected = set()
            self._selected ^= {clicked.name}
            if double:
                # Enter opens what was chosen with Ctrl+Space too.
                kept = before if self.multiselect and _enter_key() else set[str]()
                self._selected = kept | {clicked.name}
        chosen = dialog_buttons(
            S.WEB_OPEN, S.BTN_CANCEL, enabled=[bool(self._selected), True]
        )
        if chosen == 0 or (double and self._selected):
            relative = self._hub.files.relative
            names = [relative(self.folder / name) for name in sorted(self._selected)]
            self.answer({"ok": True, "names": names})
        elif chosen == 1:
            self.answer({"ok": False})


class WebSaveFile(WebDialog):
    """Name a file in the file folder; ``result()`` is its server path ("" when cancelled).
    ``ask_replace``: ask before an existing file is picked. ``beside_project``: start in the
    folder of the open project."""

    kind = "save"

    def __init__(
        self,
        *args: Any,
        ask_replace: bool = True,
        beside_project: bool = True,
        offer_download: bool = True,
        **kwargs: Any,
    ) -> None:
        self._path = ""
        self._offer_download = offer_download
        self._ask_replace = ask_replace
        self._start_beside_project = beside_project
        # The answer held back until the user confirms that its file is replaced, and that file.
        self._replacing: tuple[dict[str, Any], Path] | None = None
        super().__init__(*args, **kwargs)

    def _start_folder(self, default_path: str) -> Path:
        project = self._hub.project_file() if self._start_beside_project else None
        folder = self._hub.files.listed_folder(project.parent) if project else None
        return folder or super()._start_folder(default_path)

    def _target(self, event: dict[str, Any]) -> Path | None:
        """The file an answer names, with the extension of its file type; None when it names a
        folder that is not there."""
        typed = self._hub.files.typed(self.folder, str(event.get("name", "")))
        if typed is None:
            return None
        folder, name = typed[0], safe_name(typed[1])
        chosen = int(event.get("filter", self._filter) or 0)
        patterns = self.filters[chosen][1] if 0 <= chosen < len(self.filters) else []
        suffixes = _suffixes(patterns)
        if suffixes and not name.lower().endswith(tuple(x.lower() for x in suffixes)):
            name += suffixes[0]
        return folder / safe_name(name)  # not too long with the extension either

    def _accept(self, event: dict[str, Any]) -> bool:
        path = self._target(event)
        if path is None:
            self._refuse_folder(str(event.get("name", "")))
            return False
        if not self._hub.files.usable(path):
            self._refuse(path.name)
            return False
        self._path = str(path)
        _remember_folder(self._hub.files, path.parent)
        self._hub.chosen(
            path, download=self._offer_download and bool(event.get("download"))
        )
        return True

    def result(self) -> str:
        return self._path

    def _draw_content(self) -> None:
        entered = self._name_field(S.WEB_FILE_NAME)
        self._file_type()
        clicked, double = self._list()
        self._delete_confirmation()
        self._replace_confirmation()
        if self._status:
            imgui.text_wrapped(self._status)
        if clicked is not None:
            self._name = clicked.name
        if self._offer_download:
            self._download_box()
        named = bool(self._name.strip())
        chosen = dialog_buttons(S.WEB_SAVE, S.BTN_CANCEL, enabled=[named, True])
        if named and (chosen == 0 or entered or double):
            event = {
                "ok": True,
                "name": self._name.strip(),
                "filter": self._filter,
                "download": self._download,
            }
            target = self._target(event)
            if (
                self._ask_replace
                and target is not None
                and self._hub.files.usable(target)
                and target.exists()
            ):
                self._replacing = (event, target)
                imgui.open_popup(self._replace_title())
            else:
                self._save(event)
        elif chosen == 1:
            self.answer({"ok": False})

    def _save(self, event: dict[str, Any]) -> None:
        self.answer(event)
        if self.ready() and self._offer_download:
            _remember_download(self.title, self._download, self._download_default)

    def _replace_title(self) -> str:
        return f"{S.OVERWRITE_TITLE}###web-replace-{self.id}"

    def _replace_confirmation(self) -> None:
        """While an existing file is picked: a dialog over this one asks whether to replace it."""
        if self._replacing is None:
            return
        event, target = self._replacing
        # Ended with end_popup, as in _delete_confirmation.
        if not begin_dialog(self._replace_title(), width=QUESTION_WIDTH):
            self._replacing = None
            return
        replace = replace_file_question(target)
        if replace is not None:
            self._replacing = None
            imgui.close_current_popup()
        imgui.end_popup()
        if replace:
            self._save(event)


class WebSelectFolder(WebDialog):
    """Choose the folder shown, or name one in it; ``result()`` is its server path ("" when
    cancelled). It starts in the folder of its default path when that is in the file folder.
    ``offer_download``: the app writes the folder, which can be downloaded then."""

    kind = "folder"

    def __init__(self, *args: Any, offer_download: bool = False, **kwargs: Any) -> None:
        self._path = ""
        self._offer_download = offer_download
        super().__init__(*args, **kwargs)
        self._download = self._download and offer_download

    def _start_folder(self, default_path: str) -> Path:
        path = Path(default_path)
        if path.is_absolute():
            files = self._hub.files
            if folder := files.listed_folder(path):
                self._name = self.default_name = ""
                return folder
            if folder := files.listed_folder(path.parent):
                return folder
        return super()._start_folder(default_path)

    def _go_to(self, folder: Path) -> None:
        if self._name == self.default_name:
            # Offered for the folder shown first: the one entered is not to get a folder of it.
            self._name = ""
        super()._go_to(folder)

    def _named(self, name: str) -> Path | None:
        """The folder an answer names (without a name the one shown), None when it names a folder
        above it that is not there."""
        if not name.strip():
            return self.folder
        files = self._hub.files
        typed = files.typed(self.folder, name)
        if typed is None:
            return None
        folder, last = typed
        return files.subfolder(folder, last) or folder / safe_name(last)

    def _accept(self, event: dict[str, Any]) -> bool:
        path = self._named(str(event.get("name", "")))
        if path is None:
            self._refuse_folder(str(event.get("name", "")))
            return False
        try:
            if not self._hub.files.usable(path, folder=True):
                raise FileExistsError(path)
            path.mkdir(exist_ok=True)
        except OSError:
            self._refuse(path.name)
            return False
        self._path = str(path)
        _remember_folder(self._hub.files, self.folder)
        self._hub.chosen(
            path, download=self._offer_download and bool(event.get("download"))
        )
        return True

    def result(self) -> str:
        return self._path

    def _draw_content(self) -> None:
        entered = self._name_field(S.WEB_FOLDER_NAME)
        imgui.text_wrapped(S.WEB_FOLDER_HINT)
        self._list(files=False)
        if self._status:
            imgui.text_wrapped(self._status)
        if self._offer_download:
            self._download_box()
        # Not the whole file folder where the folder is written and downloaded.
        whole = self._offer_download and self.folder == self._hub.files.root
        usable = bool(self._name.strip()) or not whole
        chosen = dialog_buttons(S.WEB_SELECT, S.BTN_CANCEL, enabled=[usable, True])
        if usable and (chosen == 0 or entered):
            self.answer(
                {"ok": True, "name": self._name.strip(), "download": self._download}
            )
            if self.ready() and self._offer_download:
                _remember_download(self.title, self._download, self._download_default)
        elif chosen == 1:
            self.answer({"ok": False})


class FolderNotice(_Item):
    """A folder of the server ("Open … Folder"), its files downloadable one by one. Its subfolders
    open with a click, ".." goes back up, but not above the folder shown first."""

    def __init__(self, hub: WebHub, folder: Path) -> None:
        self._hub = hub
        self.root = folder
        self.folder = folder
        number = next(_ids)
        self.popup_id = f"{S.WEB_FOLDER_TITLE}###web-folder-{number}"
        self.area_prefix = f"folder-{number}:"
        self._downloads = _Downloads(hub, self.area_prefix)
        self.entries = self._list()

    def _list(self) -> list[Entry]:
        """The subfolders by name, then the newest files (at most 200)."""
        try:
            children = list(self.folder.iterdir())
        except OSError:
            children = []
        folders: list[Entry] = []
        files: list[Entry] = []
        for child in children:
            try:
                stat = child.stat()
                is_dir = child.is_dir()
            except OSError:
                continue
            if is_dir:
                folders.append(Entry(child.name, 0, stat.st_mtime, folder=True))
            else:
                files.append(Entry(child.name, stat.st_size, stat.st_mtime))
        folders.sort(key=lambda e: e.name.lower())
        files.sort(key=lambda e: e.modified, reverse=True)
        up = [_UP] if self.folder != self.root else []
        return up + folders + files[:200]

    def open(self, entry: Entry) -> None:
        """Go into the folder ``entry``, or up for ".."."""
        if entry.name == "..":
            self.folder = self.folder.parent
        else:
            self.folder = self.folder / entry.name
        self.entries = self._list()

    def _download_button(self, entry: Entry) -> None:
        self._downloads.button_drawn(self.folder / entry.name)

    def draw(self) -> None:
        if not begin_dialog(self.popup_id, width=_WIDTH):
            return
        if not self.closing:
            imgui.text_disabled(str(self.folder))
            clicked, _, fetch = _entries_table(
                "##web_folder_files",
                self.entries,
                download=True,
                on_download=self._download_button,
            )
            self._downloads.list_drawn()
            if clicked is not None and clicked.folder:
                self.open(clicked)
            elif fetch is not None:
                self._downloads.start(self.folder / fetch.name)
            if dialog_buttons(S.BTN_CLOSE) == 0:
                self.closing = True
        if self.closing:
            imgui.close_current_popup()
        end_dialog()


class LinkNotice(_Item):
    """A link or report the browser did not open by itself: the user opens it with a click."""

    def __init__(self, hub: WebHub, url: str, *, show: bool, name: str = "") -> None:
        self._hub = hub
        self.url = url
        self.show = show
        self.name = name or url
        number = next(_ids)
        self.popup_id = f"{S.WEB_OPEN_LINK}###web-link-{number}"
        self.area_prefix = f"link-{number}:"

    def draw(self) -> None:
        if not begin_dialog(self.popup_id, width=520.0):
            return
        if not self.closing:
            imgui.text_wrapped(S.WEB_LINK_BLOCKED)
            imgui.text_disabled(self.name)
            rects: list[tuple[float, float, float, float]] = []
            chosen = dialog_buttons(
                S.WEB_SHOW if self.show else S.WEB_OPEN, S.BTN_CLOSE, rects=rects
            )
            self._hub.page_action(
                f"{self.area_prefix}open",
                rects[0],
                {"kind": "open", "url": self.url, "name": self.name},
            )
            if chosen == 0:
                self._hub.open_url(self.url, name=self.name, show=self.show)
            if chosen is not None:
                self.closing = True
        if self.closing:
            imgui.close_current_popup()
        end_dialog()


class DownloadNotice(_Item):
    """A file ready for download, for a browser that starts downloads only from a click (Safari)."""

    def __init__(self, hub: WebHub, url: str, name: str) -> None:
        self._hub = hub
        self.url = url
        self.name = name
        number = next(_ids)
        self.popup_id = f"{S.WEB_DOWNLOAD}###web-download-{number}"
        self.area_prefix = f"download-{number}:"

    def draw(self) -> None:
        if not begin_dialog(self.popup_id, width=460.0):
            return
        if not self.closing:
            imgui.text_wrapped(S.WEB_FILE_READY.format(name=self.name))
            rects: list[tuple[float, float, float, float]] = []
            chosen = dialog_buttons(S.WEB_DOWNLOAD, S.BTN_CLOSE, rects=rects)
            self._hub.page_action(
                f"{self.area_prefix}download",
                rects[0],
                {"kind": "download", "url": self.url, "name": self.name},
            )
            if chosen == 0:
                self._hub.download(self.url, self.name)
            if chosen is not None:
                self.closing = True
        if self.closing:
            imgui.close_current_popup()
        end_dialog()


class DialogHost:
    """Shows the web dialogs and notices one at a time, on the GUI thread."""

    def __init__(self, clear_actions: Callable[[str], None] | None = None) -> None:
        self._items: list[_Item] = []
        self._frame = -1
        self._clear_actions = clear_actions
        # The frame each item was added in (see draw).
        self._added: dict[int, int] = {}

    def add(self, item: _Item) -> None:
        if item not in self._items:
            self._items.append(item)
            # (Without an imgui context, in tests, there is no frame to wait for.)
            if imgui.get_current_context() is not None:
                self._added[id(item)] = imgui.get_frame_count()

    @property
    def items(self) -> list[_Item]:
        return list(self._items)

    def draw(self) -> None:
        """Called inside every ending dialog and once after the app's windows: shows the first
        item where it belongs, at most once a frame."""
        frame = imgui.get_frame_count()
        if not self._items or self._frame == frame:
            return
        item = self._items[0]
        # Not in the frame it was asked for: a dialog closing with that click (a confirmation)
        # would still be the one to nest it in, and a popup opened in a closed dialog never shows
        # but keeps every later one waiting.
        if self._added.get(id(item)) == frame:
            return
        if closed_by_error(item.popup_id):
            item.dismiss()
        mine = imgui.is_popup_open(item.popup_id)
        if not mine and item.closing:
            self._remove(item)
            return
        # Another popup is open at this level (a deeper dialog): that one ends first and shows it.
        if not mine and imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id):
            return
        self._frame = frame
        if not mine:
            imgui.open_popup(item.popup_id)
        item.draw()
        if item.closing and not imgui.is_popup_open(item.popup_id):
            self._remove(item)

    def _remove(self, item: _Item) -> None:
        self._items.remove(item)
        self._added.pop(id(item), None)
        if self._clear_actions is not None and item.area_prefix:
            self._clear_actions(item.area_prefix)
