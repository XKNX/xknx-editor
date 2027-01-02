"""Links group objects of several devices with one group address: "Link Group Objects…" in the Group
Addresses panel. It lists the objects the Mass Linker lists, found by a search and ticked."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_address_dialogs import Question
from editor_gui.plugins.project.ui.group_address_selection import shown_addresses
from editor_gui.widgets.checkbox import (
    checkbox,
    checkbox_row_height,
    checkbox_text_indent,
)
from editor_gui.widgets.dialog import dialog_buttons, end_dialog
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.group_objects_widgets import sizes_differ
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app.device import object_size_text
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.health.type_sizes import datapoint_type_size
from xknxeditor.app.plugins.project.mass_linking import all_objects, object_text
from xknxeditor.app.word_search import Words, has_words, search_text, search_words

if TYPE_CHECKING:
    from xknxeditor.app.device import ComObject, Device
    from xknxeditor.app.plugins.project.service import Assignment
    from xknxeditor.proj.core.service import GroupRangeInfo

_WIDTH, _HEIGHT = 620.0, 520.0
# The list keeps this many rows in a low window, which scrolls then.
_MIN_ROWS = 5


class ObjectKey(NamedTuple):
    """A group object: its device, its reference in the application and its database id. All three,
    as the id of a deleted object may be another one's later."""

    node_id: int
    ref_id: str
    db_id: int


@dataclass(frozen=True)
class ChosenObject:
    """A group object to link, and how the list shows it."""

    key: ObjectKey
    device: str
    text: str


# Links the chosen objects with the group address (by id); whether it could be tried.
LinkObjects = Callable[[int, Sequence[ChosenObject]], bool]


class _Row(NamedTuple):
    object: ChosenObject
    size: str
    search: str


class _Line(NamedTuple):
    """A line of the list: a device (no ``row``), an object, or what is to be said of the object
    above (``note``)."""

    text: str
    row: _Row | None = None
    note: bool = False
    gray: bool = False


def _row(device: str, node_id: int, co: ComObject) -> _Row:
    assert co.db_id is not None
    text = object_text(co).replace("\n", " ")
    key = ObjectKey(node_id, co.id, co.db_id)
    return _Row(
        ChosenObject(key, device, text), co.object_size, search_text((device, text))
    )


class LinkObjectsDialog(Question):
    """See the module. ``get_revision`` tells when the project changed."""

    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_links: Callable[[int], list[Assignment]],
        get_revision: Callable[[], int],
        on_link: LinkObjects,
    ) -> None:
        super().__init__()
        self._get_devices = get_devices
        self._get_links = get_links
        self._get_revision = get_revision
        self._on_link = on_link
        self._filter = ""
        self._focus_filter = False
        self._chosen: dict[ObjectKey, ChosenObject] = {}
        # The state of the project the rows are from: its revision, list of devices and tree.
        self._read: tuple[int, object, object] | None = None
        self._rows: list[_Row] = []
        self._linked: set[int] = set()
        self._address = ""
        self._size: str | None = None
        # The room the buttons took below the list in the last frame.
        self._below = 0.0
        # The lines shown for the search and the rows, None: to be made.
        self._words: Words = ()
        self._lines: list[_Line] | None = None

    def open(self, tree: list[GroupRangeInfo], ga_ids: Sequence[int]) -> None:
        super().open(tree, ga_ids)
        self._forget()
        self._focus_filter = True

    def cancel(self) -> None:
        super().cancel()
        self._forget()

    def _forget(self) -> None:
        self._filter = ""
        self._chosen = {}
        self._read = None
        self._rows = []
        self._lines = None

    def render(self, tree: list[GroupRangeInfo], *, real: bool) -> None:
        ga_ids = self._begin(
            S.GA_LINK_OBJECTS_TITLE, tree, real=real, width=_WIDTH, height=_HEIGHT
        )
        if not ga_ids:
            return
        ga_id = ga_ids[0]
        if real:
            self._refresh(ga_id, tree)
        imgui.text_wrapped(self._address)
        if self._focus_filter:
            imgui.set_keyboard_focus_here()
            self._focus_filter = False
        self._filter = filter_box(
            "##ga_link_objects_filter", WIDGET_S.SEARCH_HINT, self._filter
        )
        self._render_list()
        top = imgui.get_cursor_pos_y()
        count = len(self._chosen)
        clicked = dialog_buttons(
            f"{S.GA_LINK_OBJECTS_LINK(count).format(count=count)}###ga_link_objects",
            S.BTN_CANCEL,
            enabled=(bool(count), True),
        )
        # Two rows where they do not fit beside each other (a phone).
        self._below = imgui.get_cursor_pos_y() - top + imgui.get_style().item_spacing.y
        if clicked == 1 or (
            clicked == 0 and self._on_link(ga_id, list(self._chosen.values()))
        ):
            self._close()
        end_dialog()

    def _refresh(self, ga_id: int, tree: list[GroupRangeInfo]) -> None:
        """Take over the objects, links and data type of the project where it changed."""
        devices = self._get_devices()
        read = (self._get_revision(), devices, tree)
        if (
            self._read is not None
            and self._read[0] == read[0]
            and all(a is b for a, b in zip(self._read[1:], read[1:], strict=True))
        ):
            return
        self._read = read
        self._rows = [_row(*entry) for entry in all_objects(devices)]
        self._linked = {link.com_object_id for link in self._get_links(ga_id)}
        # Those deleted meanwhile stay chosen: they are named once the others are linked.
        self._chosen = {
            key: chosen
            for key, chosen in self._chosen.items()
            if key.db_id not in self._linked
        }
        ga = next(ga for _, ga in shown_addresses(tree, None) if ga.id == ga_id)
        dpt = dpt_from_token(ga.datapoint_type)
        self._size = datapoint_type_size(dpt.major) if dpt.major else None
        self._address = f"{ga.text}  {ga.name}".rstrip()
        self._lines = None

    def _lines_shown(self) -> list[_Line]:
        words = search_words(self._filter)
        if self._lines is None or words != self._words:
            self._words = words
            lines: list[_Line] = []
            self._lines = lines
            device: int | None = None
            for row in self._rows:
                if not has_words(words, row.search):
                    continue
                chosen = row.object
                if chosen.key.node_id != device:
                    device = chosen.key.node_id
                    lines.append(_Line(chosen.device))
                if chosen.key.db_id in self._linked:
                    lines.append(_Line(chosen.text, row, gray=True))
                    lines.append(_Line(S.GA_LINK_OBJECTS_LINKED, row, note=True))
                    continue
                differs = self._size is not None and sizes_differ(row.size, self._size)
                lines.append(_Line(chosen.text, row, gray=differs))
                if differs and self._size is not None:
                    text = S.GA_LINK_OBJECTS_OTHER_SIZE.format(
                        size=object_size_text(row.size), address_size=self._size
                    )
                    lines.append(_Line(text, row, note=True))
        return self._lines

    def _render_list(self) -> None:
        """The devices with their objects; below it is room for the buttons."""
        row_height = checkbox_row_height()
        height = max(
            imgui.get_content_region_avail().y - self._below, _MIN_ROWS * row_height
        )
        if imgui.begin_child(
            "##ga_link_objects",
            imgui.ImVec2(0.0, float(int(height))),
            imgui.ChildFlags_.borders,
            # On a phone the end of a long name is reached by scrolling: nothing hovers there.
            imgui.WindowFlags_.horizontal_scrollbar,
        ):
            lines = self._lines_shown()
            if not lines:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(
                    S.GA_LINK_OBJECTS_NONE_FOUND
                    if self._words
                    else S.GA_LINK_OBJECTS_NONE
                )
                imgui.pop_text_wrap_pos()
            clipper = imgui.ListClipper()
            clipper.begin(len(lines), row_height)
            while clipper.step():
                for index in range(clipper.display_start, clipper.display_end):
                    top = imgui.get_cursor_pos_y()
                    self._render_line(lines[index])
                    # A line of text is lower than one with a checkbox.
                    imgui.set_cursor_pos_y(top + row_height)
            # The cursor was moved last: the window grows only by an item.
            imgui.dummy(imgui.ImVec2(0.0, 0.0))
        imgui.end_child()

    def _render_line(self, line: _Line) -> None:
        if line.row is None:
            imgui.text_unformatted(line.text)
            return
        indent = imgui.get_style().indent_spacing
        if line.note:
            indent += checkbox_text_indent()
        imgui.indent(indent)
        if line.note:
            imgui.text_disabled(line.text)
        else:
            self._render_object(line.row.object, gray=line.gray)
        imgui.unindent(indent)

    def _render_object(self, chosen: ChosenObject, *, gray: bool) -> None:
        key = chosen.key
        linked = key.db_id in self._linked
        if gray and not linked:
            color = imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            imgui.push_style_color(imgui.Col_.text, color)
        imgui.begin_disabled(linked)
        changed, on = checkbox(
            f"{chosen.text}##link{key.db_id}", linked or key in self._chosen
        )
        imgui.end_disabled()
        if gray and not linked:
            imgui.pop_style_color()
        if changed and not linked:
            if on:
                self._chosen[key] = chosen
            else:
                self._chosen.pop(key, None)
