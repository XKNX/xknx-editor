"""A Busch-Jaeger (or ABB) touch panel in a device's Plugin Config tab: its pages, rooms, floors,
functions and settings in a tree, the grid of the selected page and the parameters of what is
selected, with a toolbar for project files, the image file, clear all, repair, the clipboard,
favourite controls, the building structure and the mounting position. Every change goes
through the project service, one undo step each."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.widgets.bidi import visual_order
from editor_gui.widgets.checkbox import checkbox, checkbox_text_indent, radio_button
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    close_dialogs_here,
    dialog_buttons,
    dialog_room,
    end_dialog,
    focus_when_appearing,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import title_case
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.parameter_widgets import render_ui_tree
from editor_gui.widgets.tree import (
    begin_tree_area,
    context_menu,
    keyboard_moved_here,
    label_offset,
    leaf_rows,
    row_selectable,
    tree_node,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import RemovesLinks
from xknxeditor.app.plugins.project.smarttouch import error_text, is_smarttouch
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.vendor.smarttouch import ALARMS, ROOT, cells

if TYPE_CHECKING:
    from editor_gui.file_dialogs import OpenFileDialog, SaveFileDialog
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.prod.parser_v2.ui import UiNode

_log = structlog.get_logger("smarttouch")

# What is selected: ("item", id) a page, room, floor or function; ("channel", number) a settings
# channel or the section of the fault and alarm messages, logic functions or scene actuators;
# ("favourite", index) a favourite control.
Selection = tuple[str, int]
# A button or menu entry: its label, why it is disabled (None: enabled; "": for no reason worth
# a tooltip) and what it does.
Action = tuple[str, str | None, Callable[[], object]]

# Colour schemes of the controls (Grey, Light, Blind, Temperature, Scene, Alarm, Feedback), mixed
# into the window's background so that the theme's text stays readable on them.
_SCHEMES = (
    (0.55, 0.55, 0.55),
    (0.95, 0.75, 0.15),
    (0.25, 0.55, 0.90),
    (0.95, 0.45, 0.20),
    (0.60, 0.40, 0.85),
    (0.90, 0.25, 0.25),
    (0.30, 0.75, 0.40),
)
_TINT = 0.38
_TINT_HOVERED = 0.5
_WIDE = 640.0
_NAVIGATION_WIDTH = 260.0
_LEAST_HEIGHT = 520.0
_NARROW_TREE_HEIGHT = 260.0
_PARAMETERS_HEIGHT = 320.0
_CELL_GAP = 4.0
_CELL_PADDING = 4.0
_CELL_MIN = 44.0
_CELL_MAX = 120.0
# The kind of the items of each list of functions.
_KINDS = {
    "alarms": "alarm",
    "logic_functions": "logic_function",
    "scene_actuators": "scene_actuator",
    "time_programs": "time_program",
    "rtc_internals": "rtc_internal",
}
_PAGES = ("homepage", "room_page")
_BUILDING_HEIGHT = 260.0
_LINKS_HEIGHT = 200.0


@dataclass(frozen=True)
class _Question:
    """A change that removes group address links, made only when the user confirms it: the
    links as shown and the project's revision they were read at."""

    call: Callable[[], object]
    select: bool
    links: list[str]
    revision: int


@dataclass
class _Entry:
    """An item of the panel: its kind, its data and the ids of the siblings it moves among
    (empty: it does not move)."""

    kind: str
    item: dict[str, Any]
    siblings: list[int]
    first: int = 0


@dataclass
class _State:
    selected: Selection = ("item", ROOT)
    control: int | None = None
    add_type: int = 1
    error: str = ""
    panel: dict[str, Any] | None = None
    entries: dict[int, _Entry] = field(default_factory=dict[int, _Entry])
    pages_used: int = 0
    rooms_used: int = 0
    rename: tuple[int, str] | None = None
    rename_error: str = ""
    # The name it is about.
    rename_refused: str = ""
    open_rename: bool = False
    # What the name dialog was opened for (see ``_named``).
    rename_of: tuple[object, ...] | None = None
    rename_favourite: bool = False
    # The dialog names a favourite control to be kept of the control ``rename[0]``.
    new_favourite: bool = False
    rename_title: str = ""
    # What a click on a free cell does besides adding a control of ``add_type``: ("paste", id)
    # or ("favourite", index).
    place: tuple[str, int] | None = None
    # What was copied or cut: (item id, cut).
    clipboard: tuple[int, bool] | None = None
    clipboard_of: tuple[object, ...] | None = None
    import_data: bytes | None = None
    import_assignments: bool = False
    open_import: bool = False
    open_clear: bool = False
    open_building: bool = False
    building: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    chosen: set[int] = field(default_factory=set[int])
    open_mounting: bool = False
    vertical: bool = False
    question: _Question | None = None
    open_question: bool = False


def _sections(panel: dict[str, Any]) -> list[tuple[int, str, str]]:
    """The panel's lists of functions: (channel, key, kind of their items)."""
    return [(f["channel"], f["key"], _KINDS[f["key"]]) for f in panel["functions"]]


def _main(panel: dict[str, Any]) -> int:
    """The id of the main homepage, else of the first homepage."""
    main = panel["main_homepage"]
    if main is None and panel["homepages"]:
        main = panel["homepages"][0]["id"]
    return ROOT if main is None else main


def _deletable(panel: dict[str, Any], item_id: int) -> bool:
    return item_id != panel["main_homepage"] or panel["main_homepage_rule"] != "fixed"


def _index(state: _State, panel: dict[str, Any]) -> None:
    """The entries of ``panel`` (read once per change of the panel)."""
    if state.panel is panel:
        return
    entries: dict[int, _Entry] = {}

    def page(item: dict[str, Any], kind: str, siblings: list[int], first: int) -> None:
        entries[item["id"]] = _Entry(kind, item, siblings, first)
        for control in item["controls"]:
            entries[control["id"]] = _Entry("control", control, [])

    def room(item: dict[str, Any], siblings: list[int]) -> None:
        entries[item["id"]] = _Entry("room", item, siblings)
        pages = [p["id"] for p in item["pages"]]
        for p in item["pages"]:
            page(p, "room_page", pages, 0)

    homepages = [p["id"] for p in panel["homepages"]]
    # The first page is the main homepage where it moves; else the main homepage stays first.
    first = 0 if panel["main_homepage_rule"] == "first" else 1
    for p in panel["homepages"]:
        fixed = first and p["id"] == panel["main_homepage"]
        page(p, "homepage", [] if fixed else homepages, first)
    rooms = [r["id"] for r in panel["rooms"]]
    for r in panel["rooms"]:
        room(r, rooms)
    floors = [f["id"] for f in panel["floors"]]
    for f in panel["floors"]:
        entries[f["id"]] = _Entry("floor", f, floors)
        floor_rooms = [r["id"] for r in f["rooms"]]
        for r in f["rooms"]:
            room(r, floor_rooms)
    for orphan in panel["orphans"]:
        if orphan["kind"] == "room":
            room(orphan, [])
        else:
            page(orphan, "room_page", [], 0)
    for _channel, key, kind in _sections(panel):
        for f in panel[key]:
            entries[f["id"]] = _Entry(kind, f, [])
    state.entries = entries
    state.pages_used = sum(
        1 for e in entries.values() if e.kind in ("homepage", "room_page")
    )
    state.rooms_used = sum(1 for e in entries.values() if e.kind == "room")
    state.panel = panel
    if state.clipboard is not None and state.clipboard_of != _sort(
        entries.get(state.clipboard[0])
    ):
        # Its item is gone; another one may have got its id.
        state.clipboard = None


def _sort(entry: _Entry | None) -> tuple[object, ...] | None:
    """What an item stays as long as it is the same one: its kind, and a control its type (a
    function may be given another one)."""
    if entry is None:
        return None
    control = entry.kind == "control"
    return entry.kind, entry.item["function_code"] if control else None


def _named(state: _State, number: int, favourite: bool) -> tuple[object, ...] | None:
    """The item (or favourite control) ``number`` as the name dialog shows it; None: gone."""
    if favourite:
        items = (state.panel or {}).get("favourites", ())
        return next(
            ((f["name"], f["function_code"]) for f in items if f["index"] == number),
            None,
        )
    entry = state.entries.get(number)
    return None if entry is None else (entry.item["name"], _sort(entry))


def _label(item: dict[str, Any]) -> str:
    return item["name"] or str(item["id"])


def _tint(scheme: int, hovered: bool) -> int:
    base = imgui.get_style().color_(imgui.Col_.window_bg)
    r, g, b = _SCHEMES[scheme] if 0 <= scheme < len(_SCHEMES) else _SCHEMES[0]
    t = _TINT_HOVERED if hovered else _TINT
    return imgui.get_color_u32(
        imgui.ImVec4(
            base.x + (r - base.x) * t,
            base.y + (g - base.y) * t,
            base.z + (b - base.z) * t,
            1.0,
        )
    )


@contextmanager
def _beside_nodes() -> Generator[None]:
    """Rows without an arrow beside tree nodes, their labels in line with the nodes' labels."""
    imgui.indent(label_offset())
    try:
        yield
    finally:
        imgui.unindent(label_offset())


def _limit(fits: bool) -> str | None:
    return None if fits else M.SMARTTOUCH_LIMIT_REACHED


def _why_disabled(why: str | None) -> None:
    if why and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
        imgui.set_tooltip(why)


def _failure(exc: Exception) -> str:
    """The message of a change refused (a ``ValueError``) or failed; a failure is logged."""
    if isinstance(exc, ValueError):
        return error_text(exc)
    _log.error("SmartTouch change failed", exc_info=exc)
    return M.PLUGIN_CHANGE_FAILED.format(error=str(exc) or type(exc).__name__)


def _buttons(actions: list[Action]) -> Callable[[], object] | None:
    """``actions`` as a row of buttons that wraps; the one clicked."""
    chosen: Callable[[], object] | None = None
    for n, (label, why, run) in enumerate(actions):
        if n:
            same_line_if_fits(button_width(label))
        imgui.begin_disabled(why is not None)
        if imgui.button(label):
            chosen = run
        imgui.end_disabled()
        _why_disabled(why)
    return chosen


def _paste_target(state: _State, source: _Entry, here: _Entry | None) -> int | None:
    """Where an item of the clipboard goes when pasted into ``here``: a page into the room
    (or the start pages) ``here`` is or is in, a room into the floor (or the top level), a
    floor onto the top level, a function into its own section; None where it cannot go."""
    if source.kind in _PAGES:
        if here is None:
            return None
        if here.kind == "room":
            return here.item["id"]
        if here.kind == "room_page":
            return here.item["parent"]
        return ROOT if here.kind == "homepage" else None
    if source.kind == "room":
        if here is None:
            return ROOT
        if here.kind == "floor":
            return here.item["id"]
        if here.kind == "room_page":
            here = state.entries.get(here.item["parent"])
        return here.item["parent"] if here is not None and here.kind == "room" else ROOT
    if source.kind == "floor":
        return ROOT
    panel = state.panel or {"functions": []}
    return next((c for c, _key, kind in _sections(panel) if kind == source.kind), None)


def _menu(actions: list[Action]) -> Callable[[], object] | None:
    chosen: Callable[[], object] | None = None
    for label, why, run in actions:
        if imgui.menu_item(label, "", False, why is None)[0]:
            chosen = run
    return chosen


class SmartTouchPanel:
    def __init__(self) -> None:
        self._states: dict[int, _State] = {}
        self._generation: int | None = None
        self._open: OpenFileDialog | None = None
        self._save: SaveFileDialog | None = None
        self._export = b""
        # The project generation and device a file dialog is for.
        self._file_target: tuple[int, int] | None = None
        # The project generation and device shown, and whether the panel is set up: the open
        # dialogs are about them.
        self._shown: tuple[int, int, bool] | None = None

    def _show(self, shown: tuple[int, int, bool] | None) -> None:
        """Close the open dialogs when something else is shown than what they are about."""
        if self._shown is not None and self._shown != shown:
            close_dialogs_here()
        self._shown = shown

    def render(self, device: Device, project: ProjectService) -> None:
        if not is_smarttouch(device):
            self._show(None)
            return
        if self._generation != project.generation:
            self._states.clear()
            self._generation = project.generation
        state = self._states.setdefault(device.node_id, _State())
        try:
            panel = project.smarttouch(device.node_id)
        except ValueError as exc:
            self._show(None)
            imgui.text_wrapped(error_text(exc))
            return
        self._show((project.generation, device.node_id, panel["has_main_homepage"]))
        self._poll(project)
        imgui.push_id("smarttouch")
        try:
            if not panel["has_main_homepage"]:
                imgui.text_wrapped(M.SMARTTOUCH_NOT_SET_UP)
                set_up: Callable[[], object] = partial(
                    project.smarttouch_add_main_homepage, device.node_id
                )
                if panel["can_rotate"]:
                    state.vertical = self._mounting_choice(state.vertical)
                    set_up = partial(
                        project.smarttouch_set_mounting, device.node_id, state.vertical
                    )
                chosen = _buttons(
                    [
                        (S.SMARTTOUCH_SET_UP, None, set_up),
                        (
                            S.SMARTTOUCH_BTN_IMPORT_PROJECT,
                            None,
                            lambda: self._choose_import(project, device.node_id),
                        ),
                    ]
                )
                if chosen is not None:
                    self._run(state, project, chosen)
                self._error(state)
            else:
                _index(state, panel)
                self._check_selection(state)
                self._toolbar(state, device, project)
                self._layout(state, device, project, panel)
                self._rename_dialog(state, device, project)
                self._clear_dialog(state, device, project)
                self._building_dialog(state, device, project)
                self._mounting_dialog(state, device, project)
                self._question_dialog(state, project)
            self._import_dialog(state, device, project)
        finally:
            imgui.pop_id()

    # -- toolbar --------------------------------------------------------------------------

    def _toolbar(self, state: _State, device: Device, project: ProjectService) -> None:
        node = device.node_id
        selected = state.control if state.control is not None else None
        kind, number = state.selected
        if selected is None and kind == "item":
            selected = number
        entry = state.entries.get(selected) if selected is not None else None
        panel = state.panel
        assert panel is not None
        structure = project.smarttouch_building_structure()

        def building() -> None:
            state.building = structure
            state.chosen = {
                space["id"]
                for item in structure
                for space in (
                    *(() if item["floor"] is None else (item["floor"],)),
                    *item["rooms"],
                )
            }
            state.open_building = True

        def clear() -> None:
            state.open_clear = True

        def mounting() -> None:
            state.vertical = panel["vertical"]
            state.open_mounting = True

        def pid() -> None:
            name, data = project.smarttouch_pid(node)
            self._save_file(
                project,
                node,
                data,
                S.SMARTTOUCH_BTN_EXPORT_PID,
                name,
                [S.SMARTTOUCH_PID_FILTER, "*.pid"],
            )

        actions: list[Action] = [
            (
                S.SMARTTOUCH_BTN_IMPORT_PROJECT,
                None,
                lambda: self._choose_import(project, node),
            ),
            (
                S.SMARTTOUCH_BTN_EXPORT_PROJECT,
                None,
                lambda: self._save_file(
                    project,
                    node,
                    project.smarttouch_export_project(node),
                    S.SMARTTOUCH_BTN_EXPORT_PROJECT,
                    "project.stpl",
                    [S.SMARTTOUCH_PROJECT_FILTER, "*.stpl"],
                ),
            ),
            (S.SMARTTOUCH_BTN_EXPORT_PID, None, pid),
        ]
        if panel["has_rooms"]:
            actions.append(
                (
                    S.SMARTTOUCH_BTN_IMPORT_BUILDING,
                    None if structure else S.SMARTTOUCH_NO_BUILDING,
                    building,
                )
            )
        if panel["can_rotate"]:
            actions.append((S.SMARTTOUCH_BTN_MOUNTING, None, mounting))
        actions += [
            (
                S.SMARTTOUCH_BTN_REPAIR,
                None,
                lambda: (
                    S.SMARTTOUCH_REPAIRED
                    if project.smarttouch_repair(node)
                    else S.SMARTTOUCH_NOTHING_TO_REPAIR
                ),
            ),
            (S.SMARTTOUCH_BTN_CLEAR_ALL, None, clear),
            *self._clipboard_actions(
                state, project, node, selected, number if kind == "item" else -1
            ),
        ]
        favourite = number if kind == "favourite" else None
        if favourite is not None:
            actions.append(
                (
                    S.SMARTTOUCH_DELETE_BUTTON,
                    None,
                    lambda: project.smarttouch_delete_favourite(node, favourite),
                )
            )
        else:
            actions.append(
                (
                    S.SMARTTOUCH_DELETE_BUTTON,
                    None
                    if entry is not None and _deletable(panel, selected or 0)
                    else "",
                    lambda: self._delete(state, project, node, selected or 0),
                )
            )
        actions.append(
            (
                S.SMARTTOUCH_BTN_ADD_FAVOURITE,
                None if entry is not None and entry.kind == "control" else "",
                lambda: self._add_favourite(state, project, node, selected or 0),
            )
        )
        imgui.push_id("toolbar")
        chosen = _buttons(actions)
        imgui.pop_id()
        if chosen is not None:
            self._run(state, project, chosen, select=True)
        imgui.separator()

    def _choose_import(self, project: ProjectService, node_id: int) -> None:
        self._file_target = (project.generation, node_id)
        self._open = file_dialogs.open_file(
            S.SMARTTOUCH_BTN_IMPORT_PROJECT,
            filters=[S.SMARTTOUCH_PROJECT_FILTER, "*.stpl"],
        )

    def _save_file(
        self,
        project: ProjectService,
        node_id: int,
        data: bytes,
        title: str,
        default_path: str,
        filters: list[str],
    ) -> None:
        self._file_target = (project.generation, node_id)
        self._export = data
        self._save = file_dialogs.save_file(
            title, default_path=default_path, filters=filters
        )

    def _poll(self, project: ProjectService) -> None:
        """Take the result of a file dialog when it is there."""
        target = self._file_target
        state = (
            self._states.setdefault(target[1], _State())
            if target is not None and target[0] == project.generation
            else None
        )
        if self._open is not None and self._open.ready():
            result = self._open.result()
            self._open = None
            if result and state is not None:
                try:
                    state.import_data = Path(result[0]).read_bytes()
                except OSError as exc:
                    state.error = str(exc)
                else:
                    state.import_assignments = False
                    state.open_import = True
        if self._save is not None and self._save.ready():
            result = self._save.result()
            self._save = None
            if result and state is not None:
                try:
                    write_whole(result, self._export)
                    file_dialogs.saved(result)
                    state.error = ""
                except OSError as exc:
                    state.error = str(exc)
            self._export = b""

    def _delete(
        self, state: _State, project: ProjectService, node_id: int, item_id: int
    ) -> None:
        project.smarttouch_delete(node_id, item_id)
        # As the configuration tool does: a deletion empties the clipboard.
        state.clipboard = None
        state.place = None

    def _add_favourite(
        self, state: _State, project: ProjectService, node_id: int, control_id: int
    ) -> None:
        """Ask for the name of a favourite control to be kept of the control; it is kept as
        the dialog closes, in one undo step."""
        name = project.smarttouch_favourite_name(node_id, control_id)
        self._start_rename(state, control_id, name)
        state.new_favourite = True
        state.rename_title = S.SMARTTOUCH_FAVOURITE_TITLE

    def _clipboard_actions(
        self,
        state: _State,
        project: ProjectService,
        node_id: int,
        item_id: int | None,
        here: int,
    ) -> list[Action]:
        """Copy and Cut for ``item_id``, Paste into the item ``here`` (as the tree has it
        selected)."""
        entry = state.entries.get(item_id) if item_id is not None else None
        kind = entry.kind if entry is not None else ""
        main = (state.panel or {}).get("main_homepage")
        copyable = (
            entry is not None and item_id != main and entry.item.get("copyable", True)
        )
        cuttable = kind in ("control", "room", "room_page") or (
            kind == "homepage" and item_id != main
        )

        def keep(cut: bool) -> Callable[[], None]:
            def run() -> None:
                assert item_id is not None
                state.clipboard = (item_id, cut)
                state.clipboard_of = _sort(entry)
                state.place = None
                if kind == "control":
                    # A free cell's click pastes it then, not move the control.
                    state.place = ("paste", item_id)
                    state.control = None

            return run

        why, paste = self._paste(state, project, node_id, here)
        return [
            (S.CONTEXT_COPY, None if copyable else "", keep(False)),
            (S.CONTEXT_CUT, None if cuttable else "", keep(True)),
            (S.CONTEXT_PASTE, why, paste),
        ]

    def _paste(
        self, state: _State, project: ProjectService, node_id: int, here: int
    ) -> tuple[str | None, Callable[[], object]]:
        """Why the clipboard cannot be pasted into the item ``here`` (None: it can), and what
        pastes it; a control is pasted on a free cell of the page shown."""
        source = state.entries.get(state.clipboard[0]) if state.clipboard else None
        if state.clipboard is None or source is None:
            return S.SMARTTOUCH_NOTHING_TO_PASTE, lambda: None
        item_id, cut = state.clipboard
        target = state.entries.get(here)
        if source.kind == "control":
            if target is None or target.kind not in _PAGES:
                return S.SMARTTOUCH_PASTE_ON_PAGE, lambda: None

            def arm() -> None:
                state.place = ("paste", item_id)
                state.control = None

            return None, arm
        into = _paste_target(state, source, target)
        if into is None:
            return S.SMARTTOUCH_CANNOT_PASTE_HERE, lambda: None

        def run() -> int:
            pasted = project.smarttouch_paste(node_id, item_id, into, cut=cut)
            if cut:
                state.clipboard = None
            return pasted

        return None, run

    # -- state ----------------------------------------------------------------------------

    @staticmethod
    def _check_selection(state: _State) -> None:
        kind, number = state.selected
        entry = state.entries.get(number)
        favourites = {f["index"] for f in (state.panel or {}).get("favourites", ())}
        if (kind == "item" and (entry is None or entry.kind == "control")) or (
            kind == "favourite" and number not in favourites
        ):
            state.selected = ("item", _main(state.panel or {"main_homepage": ROOT}))
        control = state.entries.get(state.control or 0)
        if control is None or control.item["page"] != state.selected[1]:
            state.control = None

    @staticmethod
    def _run(
        state: _State,
        project: ProjectService,
        call: Callable[[], object],
        select: bool = False,
        confirmed: bool = False,
    ) -> None:
        """Run a change of the service; its refusal or failure is shown, and so is a text it
        returns. ``select``: select the item it returns (an added one). A change that removes
        group address links is made only once the user has ``confirmed`` it."""
        try:
            with nullcontext() if confirmed else project.refuse_removed_links():
                result = call()
        except RemovesLinks as exc:
            state.error = ""
            state.question = _Question(
                call,
                select,
                [f"{link.group_object}: {link.group_address}" for link in exc.links],
                project.revision,
            )
            state.open_question = True
            return
        except Exception as exc:
            state.error = refused(_failure(exc))
            return
        state.error = result if isinstance(result, str) else ""
        if select and isinstance(result, int):
            state.selected = ("item", result)
            state.control = None

    @staticmethod
    def _error(state: _State) -> None:
        if state.error:
            imgui.text_wrapped(state.error)

    def _select(self, state: _State, selection: Selection) -> None:
        if state.selected != selection:
            state.selected = selection
            state.control = None

    # -- layout ---------------------------------------------------------------------------

    def _layout(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
    ) -> None:
        avail = imgui.get_content_region_avail()
        if avail.x < px(_WIDE):
            self._navigation(state, device, project, panel, px(_NARROW_TREE_HEIGHT))
            self._details(state, device, project, panel)
            return
        height = max(avail.y, px(_LEAST_HEIGHT))
        flags = imgui.TableFlags_.resizable | imgui.TableFlags_.borders_inner_v
        if not imgui.begin_table("##layout", 2, flags):
            return
        imgui.table_setup_column(
            "##navigation", imgui.TableColumnFlags_.width_fixed, px(_NAVIGATION_WIDTH)
        )
        imgui.table_setup_column("##details", imgui.TableColumnFlags_.width_stretch)
        imgui.table_next_row()
        imgui.table_next_column()
        self._navigation(state, device, project, panel, height)
        imgui.table_next_column()
        if imgui.begin_child("##details", imgui.ImVec2(0.0, height)):
            self._details(state, device, project, panel)
        imgui.end_child()
        imgui.end_table()

    # -- navigation -----------------------------------------------------------------------

    def _navigation(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
        height: float,
    ) -> None:
        if begin_tree_area("##navigation", height):
            self._tree(state, device, project, panel)
        imgui.end_child()

    def _tree(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
    ) -> None:
        node = device.node_id
        limits = panel["limits"]
        homepages = panel["homepages"]
        free_page = state.pages_used < limits["pages"]
        open_flags = imgui.TreeNodeFlags_.default_open
        title = f"{S.SMARTTOUCH_START_PAGES} ({len(homepages)}/{limits['homepages']})"
        if tree_node(f"{title}###start_pages", open_flags):
            with leaf_rows():
                for page in homepages:
                    self._row(state, device, project, page)
                self._add_row(
                    state,
                    project,
                    S.SMARTTOUCH_BTN_ADD_HOMEPAGE,
                    _limit(free_page and len(homepages) < limits["homepages"]),
                    lambda: project.smarttouch_add_page(node, ROOT),
                )
            imgui.tree_pop()
        if panel["has_rooms"]:
            self._rooms(state, device, project, panel)
        imgui.separator()
        for channel, key, _kind in _sections(panel):
            if limits[key]:
                self._section(state, device, project, panel, channel, key)
        self._favourites(state, device, project, panel)
        imgui.separator()
        with _beside_nodes():
            for group in panel["settings"]:
                selection = ("channel", group["number"])
                if (
                    row_selectable(
                        f"{title_case(group['text'])}###settings{group['number']}",
                        state.selected == selection,
                    )[0]
                    or keyboard_moved_here()
                ):
                    self._select(state, selection)
        if panel["orphans"] and tree_node(
            f"{S.SMARTTOUCH_ORPHANS}###orphans", open_flags
        ):
            for orphan in panel["orphans"]:
                if orphan["kind"] == "room":
                    self._room(state, device, project, panel, orphan)
                else:
                    with _beside_nodes():
                        self._row(state, device, project, orphan)
            imgui.tree_pop()

    def _rooms(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
    ) -> None:
        node = device.node_id
        limits = panel["limits"]
        open_flags = imgui.TreeNodeFlags_.default_open
        for room in panel["rooms"]:
            self._room(state, device, project, panel, room)
        with _beside_nodes():
            self._add_row(
                state,
                project,
                S.SMARTTOUCH_BTN_ADD_ROOM,
                _limit(state.rooms_used < limits["rooms"]),
                lambda: project.smarttouch_add_room(node, ROOT),
            )
        for floor in panel["floors"]:
            flags = open_flags | self._node_flags(state, ("item", floor["id"]))
            opened = tree_node(f"{_label(floor)}###floor{floor['id']}", flags)
            self._chosen(state, ("item", floor["id"]))
            self._context_menu(state, device, project, floor["id"])
            if opened:
                for room in floor["rooms"]:
                    self._room(state, device, project, panel, room)
                with _beside_nodes():
                    self._add_row(
                        state,
                        project,
                        S.SMARTTOUCH_BTN_ADD_ROOM,
                        _limit(self._room_fits(state, panel, floor)),
                        partial(project.smarttouch_add_room, node, floor["id"]),
                        f"floor{floor['id']}",
                    )
                imgui.tree_pop()
        with _beside_nodes():
            self._add_row(
                state,
                project,
                S.SMARTTOUCH_BTN_ADD_FLOOR,
                _limit(len(panel["floors"]) < limits["floors"]),
                lambda: project.smarttouch_add_floor(node),
            )

    @staticmethod
    def _node_flags(state: _State, selection: Selection) -> int:
        flags = (
            imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        if state.selected == selection:
            flags |= imgui.TreeNodeFlags_.selected
        return flags

    def _chosen(self, state: _State, selection: Selection) -> None:
        clicked = imgui.is_item_clicked() and not imgui.is_item_toggled_open()
        if clicked or keyboard_moved_here():
            self._select(state, selection)

    @staticmethod
    def _room_fits(state: _State, panel: dict[str, Any], floor: dict[str, Any]) -> bool:
        limits = panel["limits"]
        return (
            state.rooms_used < limits["rooms"]
            and len(floor["rooms"]) < limits["rooms_per_floor"]
        )

    def _room(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
        room: dict[str, Any],
    ) -> None:
        selection = ("item", room["id"])
        flags = imgui.TreeNodeFlags_.default_open | self._node_flags(state, selection)
        opened = tree_node(f"{_label(room)}###room{room['id']}", flags)
        self._chosen(state, selection)
        self._context_menu(state, device, project, room["id"])
        if not opened:
            return
        with leaf_rows():
            for page in room["pages"]:
                self._row(state, device, project, page)
            self._add_row(
                state,
                project,
                S.SMARTTOUCH_BTN_ADD_PAGE,
                _limit(self._page_fits(state, panel, room)),
                lambda: project.smarttouch_add_page(device.node_id, room["id"]),
                f"room{room['id']}",
            )
        imgui.tree_pop()

    @staticmethod
    def _page_fits(state: _State, panel: dict[str, Any], room: dict[str, Any]) -> bool:
        limits = panel["limits"]
        return (
            state.pages_used < limits["pages"]
            and len(room["pages"]) < limits["pages_per_room"]
        )

    def _row(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        item: dict[str, Any],
    ) -> None:
        selection = ("item", item["id"])
        label = f"{_label(item)}###item{item['id']}"
        if (
            row_selectable(label, state.selected == selection)[0]
            or keyboard_moved_here()
        ):
            self._select(state, selection)
        self._context_menu(state, device, project, item["id"])

    def _add_row(
        self,
        state: _State,
        project: ProjectService,
        label: str,
        why: str | None,
        add: Callable[[], int],
        key: str = "",
    ) -> None:
        """A row of the tree that adds an item (and selects it)."""
        imgui.begin_disabled(why is not None)
        clicked = row_selectable(f"{label}##add{key}", False)[0]
        imgui.end_disabled()
        _why_disabled(why)
        if clicked:
            self._run(state, project, add, select=True)

    def _section(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
        channel: int,
        key: str,
    ) -> None:
        node = device.node_id
        items = panel[key]
        limit = panel["limits"][key]
        selection = ("channel", channel)
        flags = imgui.TreeNodeFlags_.default_open | self._node_flags(state, selection)
        title = f"{S.SMARTTOUCH_SECTIONS[key]} ({len(items)}/{limit})"
        opened = tree_node(f"{title}###section{channel}", flags)
        self._chosen(state, selection)
        if not opened:
            return
        with leaf_rows():
            enabled = True
            if channel == ALARMS:
                enabled = panel["alarms_enabled"]
                changed, value = checkbox(S.SMARTTOUCH_USE_ALARMS, enabled)
                if changed:
                    self._run(
                        state,
                        project,
                        lambda: project.smarttouch_set_alarms_enabled(node, value),
                    )
            if enabled:
                for item in items:
                    self._row(state, device, project, item)
                self._add_row(
                    state,
                    project,
                    S.SMARTTOUCH_BTN_ADD_FUNCTION[key],
                    _limit(len(items) < limit),
                    lambda: project.smarttouch_add_function(node, key),
                )
        imgui.tree_pop()

    def _favourites(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
    ) -> None:
        items = panel["favourites"]
        title = f"{S.SMARTTOUCH_FAVOURITES} ({len(items)})"
        if not tree_node(f"{title}###favourites", imgui.TreeNodeFlags_.default_open):
            return
        with leaf_rows():
            for item in items:
                selection = ("favourite", item["index"])
                label = f"{item['name'] or item['index']}###favourite{item['index']}"
                if (
                    row_selectable(label, state.selected == selection)[0]
                    or keyboard_moved_here()
                ):
                    self._select(state, selection)
                if context_menu(f"##favourite_menu{item['index']}"):
                    chosen = _menu(
                        self._favourite_actions(state, device, project, item)
                    )
                    imgui.end_popup()
                    if chosen is not None:
                        self._select(state, selection)
                        self._run(state, project, chosen)
        imgui.tree_pop()

    def _favourite_actions(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        item: dict[str, Any],
    ) -> list[Action]:
        index = item["index"]
        return [
            (
                S.SMARTTOUCH_RENAME_BUTTON,
                None,
                lambda: self._start_rename(state, index, item["name"], favourite=True),
            ),
            (
                S.SMARTTOUCH_DELETE_BUTTON,
                None,
                lambda: project.smarttouch_delete_favourite(device.node_id, index),
            ),
        ]

    def _context_menu(
        self, state: _State, device: Device, project: ProjectService, item_id: int
    ) -> None:
        if not context_menu(f"##menu{item_id}"):
            return
        chosen = _menu(self._actions(state, device, project, item_id))
        imgui.separator()
        chosen = (
            _menu(
                self._clipboard_actions(
                    state, project, device.node_id, item_id, item_id
                )
            )
            or chosen
        )
        imgui.end_popup()
        if chosen is not None:
            self._select(state, ("item", item_id))
            self._run(state, project, chosen, select=True)

    def _actions(
        self, state: _State, device: Device, project: ProjectService, item_id: int
    ) -> list[Action]:
        """What can be done with an item: as buttons beside it and in its context menu."""
        node = device.node_id
        entry = state.entries[item_id]
        item = entry.item
        panel = state.panel
        assert panel is not None
        actions: list[Action] = []
        if entry.kind == "room":
            actions.append(
                (
                    S.SMARTTOUCH_BTN_ADD_PAGE,
                    _limit(self._page_fits(state, panel, item)),
                    lambda: project.smarttouch_add_page(node, item_id),
                )
            )
        if entry.kind == "floor":
            actions.append(
                (
                    S.SMARTTOUCH_BTN_ADD_ROOM,
                    _limit(self._room_fits(state, panel, item)),
                    lambda: project.smarttouch_add_room(node, item_id),
                )
            )

        actions.append(
            (
                S.SMARTTOUCH_RENAME_BUTTON,
                None,
                lambda: self._start_rename(state, item_id, item["name"]),
            )
        )
        if entry.siblings:
            index = entry.siblings.index(item_id)
            actions += [
                (
                    S.SMARTTOUCH_MOVE_UP,
                    None if index - 1 >= entry.first else "",
                    lambda: project.smarttouch_move(node, item_id, index - 1),
                ),
                (
                    S.SMARTTOUCH_MOVE_DOWN,
                    None if index + 1 < len(entry.siblings) else "",
                    lambda: project.smarttouch_move(node, item_id, index + 1),
                ),
            ]
        actions.append(
            (
                S.SMARTTOUCH_DELETE_BUTTON,
                None if _deletable(panel, item_id) else "",
                lambda: self._delete(state, project, node, item_id),
            )
        )
        return actions

    # -- details --------------------------------------------------------------------------

    def _refresh(self, state: _State, project: ProjectService, node_id: int) -> bool:
        """Read the panel again after a change made in this frame; whether the selection is
        still the same (else the rest is drawn in the next frame)."""
        before = state.selected
        _index(state, project.smarttouch(node_id))
        self._check_selection(state)
        return state.selected == before

    def _details(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
    ) -> None:
        node = device.node_id
        if not self._refresh(state, project, node):
            return
        panel = state.panel or panel
        kind, number = state.selected
        if kind == "favourite":
            item = next(f for f in panel["favourites"] if f["index"] == number)
            imgui.text(item["name"] or str(number))
            imgui.same_line()
            imgui.text_disabled(S.SMARTTOUCH_KINDS["favourite"])
            imgui.text_disabled(item["type"])
            imgui.push_id("favourite")
            chosen = _buttons(self._favourite_actions(state, device, project, item))
            imgui.pop_id()
            if chosen is not None:
                self._run(state, project, chosen)
            self._error(state)
            return
        if kind == "channel":
            section = next((s for s in _sections(panel) if s[0] == number), None)
            group = next((g for g in panel["settings"] if g["number"] == number), None)
            if section is not None:
                imgui.text(S.SMARTTOUCH_SECTIONS[section[1]])
            elif group is not None:
                imgui.text(title_case(group["text"]))
            self._error(state)
            nodes = self._nodes(
                state, lambda: project.smarttouch_channel_parameters(node, number)
            )
            self._parameters(state, device, project, nodes)
            return
        entry = state.entries[number]
        imgui.text(_label(entry.item))
        imgui.same_line()
        imgui.text_disabled(S.SMARTTOUCH_KINDS[entry.kind])
        imgui.push_id("item")
        chosen = _buttons(self._actions(state, device, project, number))
        imgui.pop_id()
        if chosen is not None:
            self._run(state, project, chosen, select=True)
            if not self._refresh(state, project, node):
                return
        self._error(state)
        if entry.kind in ("homepage", "room_page"):
            self._page(state, device, project, panel, entry.item)
            if not self._refresh(state, project, node):
                return
        target = state.control if state.control is not None else number
        nodes = self._nodes(
            state, lambda: project.smarttouch_item_parameters(node, target)
        )
        self._parameters(state, device, project, nodes)

    @staticmethod
    def _nodes(state: _State, read: Callable[[], list[UiNode]]) -> list[UiNode]:
        try:
            return read()
        except ValueError as exc:
            state.error = error_text(exc)
            return []

    def _parameters(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        nodes: list[UiNode],
    ) -> None:
        imgui.separator_text(S.SMARTTOUCH_PARAMETERS)
        if not nodes:
            imgui.text_disabled(S.SMARTTOUCH_NO_PARAMETERS)
            return
        height = max(imgui.get_content_region_avail().y, px(_PARAMETERS_HEIGHT))
        if imgui.begin_child("##parameters", imgui.ImVec2(0.0, height)):
            render_ui_tree(
                device,
                nodes,
                lambda d, ref, value: self._run(
                    state,
                    project,
                    lambda: project.smarttouch_set_parameter(d.node_id, ref, value),
                ),
            )
        imgui.end_child()

    # -- page grid ------------------------------------------------------------------------

    def _page(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        panel: dict[str, Any],
        page: dict[str, Any],
    ) -> None:
        node = device.node_id
        types = {t["function_code"]: t for t in panel["control_types"]}
        imgui.spacing()
        if panel["limits"]["controls"]:
            imgui.text_disabled(
                f"{S.SMARTTOUCH_CONTROLS_USED} "
                f"({panel['control_count']}/{panel['limits']['controls']})"
            )
        control = next((c for c in page["controls"] if c["id"] == state.control), None)
        if control is not None:
            self._control_tools(state, device, project, page, control, types)
            imgui.text_wrapped(S.SMARTTOUCH_MOVE_HINT)
        elif types:
            self._place_choice(state, panel, types)
        clicked = self._grid(state, page, types)
        if clicked is None:
            return
        what, value = clicked
        if what == "control":
            state.control = None if state.control == value else value
        elif state.control is not None:
            moving = state.control
            self._run(
                state,
                project,
                lambda: project.smarttouch_move_control(node, moving, value),
            )
        elif state.place is not None and state.place[0] == "paste":
            item_id = state.place[1]
            cut = state.clipboard == (item_id, True)

            def paste() -> int:
                pasted = project.smarttouch_paste(
                    node, item_id, page["id"], value, cut=cut
                )
                if cut:
                    state.clipboard = None
                    state.place = None
                return pasted

            self._run(state, project, paste)
        elif state.place is not None:
            index = state.place[1]
            self._run(
                state,
                project,
                lambda: project.smarttouch_place_favourite(
                    node, index, page["id"], value
                ),
            )
        else:
            self._run(
                state,
                project,
                lambda: project.smarttouch_add_control(
                    node, page["id"], state.add_type, value
                ),
            )

    @staticmethod
    def _place_choice(
        state: _State, panel: dict[str, Any], types: dict[int, dict[str, Any]]
    ) -> None:
        """What a click on a free cell adds: a control of a type, the control on the clipboard
        or one from a favourite control."""
        codes = sorted(types)
        if state.add_type not in types:
            state.add_type = codes[0]
        choices: list[tuple[str, tuple[str, int] | None, int]] = []
        clip = state.clipboard
        copied = state.entries.get(clip[0]) if clip is not None else None
        if clip is not None and copied is not None and copied.kind == "control":
            name = _label(copied.item)
            choices.append(
                (S.SMARTTOUCH_PASTE_ENTRY.format(name=name), ("paste", clip[0]), 0)
            )
        choices += [(types[c]["name"], None, c) for c in codes]
        choices += [
            (
                S.SMARTTOUCH_FAVOURITE_ENTRY.format(name=f["name"]),
                ("favourite", f["index"]),
                0,
            )
            for f in panel["favourites"]
        ]
        if state.place not in {place for _, place, _ in choices}:
            state.place = None
        current = next(
            n
            for n, (_, place, code) in enumerate(choices)
            if place == state.place and (place is not None or code == state.add_type)
        )
        imgui.set_next_item_width(px(200))
        changed, index = combo(
            S.SMARTTOUCH_CONTROL_TYPE, current, [label for label, _, _ in choices]
        )
        if changed:
            _, state.place, code = choices[index]
            if state.place is None:
                state.add_type = code
        hint = S.SMARTTOUCH_ADD_HINT
        if state.place is not None:
            paste = state.place[0] == "paste"
            hint = S.SMARTTOUCH_PASTE_HINT if paste else S.SMARTTOUCH_PLACE_HINT
        imgui.text_wrapped(hint)

    def _control_tools(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        page: dict[str, Any],
        control: dict[str, Any],
        types: dict[int, dict[str, Any]],
    ) -> None:
        node = device.node_id
        control_id = control["id"]
        columns, rows = page["columns"], page["rows"]
        kind = types.get(control["function_code"])
        imgui.text(_label(control))
        if kind is not None:
            imgui.same_line()
            imgui.text_disabled(kind["name"])
        imgui.push_id("control")
        chosen = _buttons(self._actions(state, device, project, control_id))
        row, column = divmod(control["position"], columns)
        moves = (
            (imgui.Dir.left, "left", -1, column > 0),
            (imgui.Dir.right, "right", 1, column + control["columns"] < columns),
            (imgui.Dir.up, "up", -columns, row > 0),
            (imgui.Dir.down, "down", columns, row + control["rows"] < rows),
        )
        target: int | None = None
        for n, (direction, name, step, possible) in enumerate(moves):
            if n:
                imgui.same_line()
            imgui.begin_disabled(not possible)
            if imgui.arrow_button(f"##move_{name}", direction):
                target = control["position"] + step
            imgui.end_disabled()
            imgui.set_item_tooltip(S.SMARTTOUCH_MOVE_CONTROL_TIPS[name])
        width: int | None = None
        size: tuple[int, int] | None = None
        widths: list[int] = control["resize_columns"]
        sizes: list[list[int]] = control["sizes"]
        if kind is not None and kind["sizes"] and len(sizes) > 1:
            same_line_if_fits(px(160))
            imgui.set_next_item_width(px(80))
            now = [control["columns"], control["rows"]]
            current = sizes.index(now) if now in sizes else 0
            changed, index = combo(
                S.SMARTTOUCH_SIZE, current, [f"{c} x {r}" for c, r in sizes]
            )
            if changed:
                size = (sizes[index][0], sizes[index][1])
        elif kind is not None and kind["resizable"] and widths:
            same_line_if_fits(px(160))
            imgui.set_next_item_width(px(80))
            current = (
                widths.index(control["columns"]) if control["columns"] in widths else 0
            )
            changed, index = combo(
                S.SMARTTOUCH_COLUMNS, current, [str(w) for w in widths]
            )
            if changed:
                width = widths[index]
        else:
            same_line_if_fits(imgui.calc_text_size(S.SMARTTOUCH_FIXED_SIZE).x)
            imgui.text_disabled(S.SMARTTOUCH_FIXED_SIZE)
        imgui.pop_id()
        if target is not None:
            chosen = partial(project.smarttouch_move_control, node, control_id, target)
        elif width is not None:
            chosen = partial(project.smarttouch_resize_control, node, control_id, width)
        elif size is not None:
            chosen = partial(
                project.smarttouch_resize_control, node, control_id, size[0], size[1]
            )
        if chosen is not None:
            self._run(state, project, chosen)

    @staticmethod
    def _grid(
        state: _State, page: dict[str, Any], types: dict[int, dict[str, Any]]
    ) -> tuple[str, int] | None:
        """The page's grid; what was clicked: ("control", id) or ("cell", position) of a free
        cell."""
        columns, rows = page["columns"], page["rows"]
        gap = px(_CELL_GAP)
        pad = px(_CELL_PADDING)
        avail = imgui.get_content_region_avail().x
        width = min(
            max((avail - gap * (columns - 1)) / columns, px(_CELL_MIN)), px(_CELL_MAX)
        )
        line = imgui.get_text_line_height()
        height = max(width * 0.6, line * 2 + pad * 2)
        origin = imgui.get_cursor_screen_pos()
        draw = imgui.get_window_draw_list()
        rounding = imgui.get_style().frame_rounding

        def corners(
            position: int, wide: int, high: int
        ) -> tuple[imgui.ImVec2, imgui.ImVec2]:
            row, column = divmod(position, columns)
            x = origin.x + column * (width + gap)
            y = origin.y + row * (height + gap)
            return imgui.ImVec2(x, y), imgui.ImVec2(
                x + wide * width + (wide - 1) * gap,
                y + high * height + (high - 1) * gap,
            )

        clicked: tuple[str, int] | None = None
        used: set[int] = set()
        for control in page["controls"]:
            used |= cells(
                control["position"], control["columns"], control["rows"], columns
            )
        for position in range(columns * rows):
            if position in used:
                continue
            low, high = corners(position, 1, 1)
            imgui.set_cursor_screen_pos(low)
            if imgui.invisible_button(
                f"##cell{position}", imgui.ImVec2(high.x - low.x, high.y - low.y)
            ):
                clicked = ("cell", position)
            fill = (
                imgui.Col_.frame_bg_hovered
                if imgui.is_item_hovered()
                else imgui.Col_.frame_bg
            )
            draw.add_rect_filled(low, high, imgui.get_color_u32(fill), rounding)
            draw.add_rect(low, high, imgui.get_color_u32(imgui.Col_.border), rounding)
        for control in page["controls"]:
            low, high = corners(
                control["position"], control["columns"], control["rows"]
            )
            imgui.set_cursor_screen_pos(low)
            if imgui.invisible_button(
                f"##control{control['id']}",
                imgui.ImVec2(high.x - low.x, high.y - low.y),
            ):
                clicked = ("control", control["id"])
            kind = types.get(control["function_code"])
            type_name = kind["name"] if kind is not None else ""
            draw.add_rect_filled(
                low,
                high,
                _tint(control["color_scheme"], imgui.is_item_hovered()),
                rounding,
            )
            if state.control == control["id"]:
                draw.add_rect(
                    low,
                    high,
                    imgui.get_color_u32(imgui.Col_.check_mark),
                    rounding,
                    px(2.0),
                )
            draw.push_clip_rect(low, high, True)
            text = imgui.ImVec2(low.x + pad, low.y + pad)
            draw.add_text(
                text,
                imgui.get_color_u32(imgui.Col_.text),
                visual_order(control["name"] or type_name),
            )
            draw.add_text(
                imgui.ImVec2(text.x, text.y + line),
                imgui.get_color_u32(imgui.Col_.text_disabled),
                visual_order(type_name),
            )
            draw.pop_clip_rect()
        # The grid's room, and an item after the cursor moves above.
        imgui.set_cursor_screen_pos(origin)
        imgui.dummy(
            imgui.ImVec2(
                columns * width + (columns - 1) * gap, rows * height + (rows - 1) * gap
            )
        )
        return clicked

    # -- rename ---------------------------------------------------------------------------

    @staticmethod
    def _start_rename(
        state: _State, number: int, name: str, favourite: bool = False
    ) -> None:
        """Open the name dialog for an item (``favourite``: for a favourite control)."""
        state.rename = (number, name)
        state.rename_of = _named(state, number, favourite)
        state.rename_favourite = favourite
        state.new_favourite = False
        state.rename_title = ""
        state.rename_error = ""
        state.open_rename = True

    def _rename_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{state.rename_title or S.SMARTTOUCH_RENAME_TITLE}###smarttouch_rename"
        if state.open_rename:
            state.open_rename = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=360):
            return
        if state.rename is None:
            imgui.close_current_popup()
            end_dialog()
            return
        item_id, name = state.rename
        if _named(state, item_id, state.rename_favourite) != state.rename_of:
            # Changed or deleted meanwhile; another item may have got its id.
            state.rename = None
            state.error = S.SMARTTOUCH_CHANGED_MEANWHILE
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text(S.SMARTTOUCH_NAME)
        focus_when_appearing()
        imgui.set_next_item_width(-1.0)
        _, name = imgui.input_text("##name", name)
        state.rename = (item_id, name)
        if state.rename_error:
            # Told on as long as the refused name is in the field.
            unchanged = name == state.rename_refused
            imgui.text_wrapped(
                refused(state.rename_error) if unchanged else state.rename_error
            )
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        node = device.node_id
        done = clicked == 1
        if clicked == 0:
            try:
                if state.new_favourite:
                    # Left empty, it keeps its default name.
                    project.smarttouch_add_favourite(node, item_id, name or None)
                elif state.rename_favourite:
                    project.smarttouch_rename_favourite(node, item_id, name)
                else:
                    project.smarttouch_rename(node, item_id, name)
            except Exception as exc:
                state.rename_error = refused(_failure(exc))
                state.rename_refused = name
            else:
                done = True
        elif clicked == 1 and state.new_favourite:
            # Cancelled, it is kept with its default name, as in the configuration tool.
            self._run(
                state, project, lambda: project.smarttouch_add_favourite(node, item_id)
            )
        if done:
            state.rename = None
            imgui.close_current_popup()
        end_dialog()

    # -- links a change removes ------------------------------------------------------------

    def _question_dialog(self, state: _State, project: ProjectService) -> None:
        """Ask before a change that removes group address links."""
        title = f"{S.GROUP_ADDRESS_LINKS}###smarttouch_links"
        if state.open_question:
            state.open_question = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=480):
            return
        question = state.question
        clicked: int | None = 1
        if question is not None and question.revision != project.revision:
            state.error = S.SMARTTOUCH_CHANGED_MEANWHILE
        elif question is not None:
            imgui.text_wrapped(S.SMARTTOUCH_REMOVES_LINKS)
            line = imgui.get_text_line_height_with_spacing()
            height = min(
                px(_LINKS_HEIGHT), dialog_room(80.0), line * (len(question.links) + 1)
            )
            if imgui.begin_child(
                "##links", imgui.ImVec2(0.0, height), imgui.ChildFlags_.borders
            ):
                for link in question.links:
                    imgui.text_wrapped(link)
            imgui.end_child()
            clicked = dialog_buttons(S.DALI_CONTINUE, S.BTN_CANCEL)
            if clicked == 0:
                self._run(
                    state, project, question.call, question.select, confirmed=True
                )
        if clicked is not None:
            state.question = None
            imgui.close_current_popup()
        end_dialog()

    # -- import, clear all, building structure --------------------------------------------

    def _import_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{S.SMARTTOUCH_IMPORT_TITLE}###smarttouch_import"
        if state.open_import:
            state.open_import = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=480):
            return
        data = state.import_data
        if data is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.SMARTTOUCH_IMPORT_NOTE)
        imgui.spacing()
        for value, label, hint in (
            (
                False,
                S.SMARTTOUCH_WITHOUT_ASSIGNMENTS,
                S.SMARTTOUCH_WITHOUT_ASSIGNMENTS_HINT,
            ),
            (True, S.SMARTTOUCH_WITH_ASSIGNMENTS, S.SMARTTOUCH_WITH_ASSIGNMENTS_HINT),
        ):
            if radio_button(label, state.import_assignments is value):
                state.import_assignments = value
            imgui.indent(checkbox_text_indent())
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(hint)
            imgui.pop_text_wrap_pos()
            imgui.unindent(checkbox_text_indent())
        clicked = dialog_buttons(S.GA_IMPORT_BUTTON, S.BTN_CANCEL)
        if clicked == 0:
            assignments = state.import_assignments

            def run() -> str:
                counts = project.smarttouch_import_project(
                    device.node_id, data, assignments
                )
                state.clipboard = None
                state.place = None
                if not assignments:
                    return S.SMARTTOUCH_IMPORTED
                return f"{S.SMARTTOUCH_IMPORTED} " + S.SMARTTOUCH_IMPORT_COUNTS.format(
                    linked=counts["linked"],
                    created=counts["created_group_addresses"],
                    skipped=counts["not_linked"],
                )

            self._run(state, project, run)
            clicked = 1
        if clicked == 1:
            state.import_data = None
            imgui.close_current_popup()
        end_dialog()

    def _clear_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{S.SMARTTOUCH_CLEAR_ALL_TITLE}###smarttouch_clear"
        if state.open_clear:
            state.open_clear = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(S.SMARTTOUCH_CLEAR_ALL_CONFIRM)
        clicked = dialog_buttons(S.SMARTTOUCH_CLEAR_ALL_TITLE, S.BTN_CANCEL)
        if clicked == 0:

            def run() -> None:
                project.smarttouch_clear_all(device.node_id)
                state.selected = ("item", ROOT)
                state.control = None
                state.clipboard = None
                state.place = None

            self._run(state, project, run)
        if clicked is not None:
            imgui.close_current_popup()
        end_dialog()

    @staticmethod
    def _mounting_choice(vertical: bool) -> bool:
        """Radio buttons for the mounting position; the one chosen."""
        imgui.text(S.SMARTTOUCH_MOUNTING_TITLE)
        for label, value in (
            (S.SMARTTOUCH_LANDSCAPE, False),
            (S.SMARTTOUCH_PORTRAIT, True),
        ):
            if radio_button(f"{label}##mounting{int(value)}", vertical is value):
                vertical = value
        return vertical

    def _mounting_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{S.SMARTTOUCH_MOUNTING_TITLE}###smarttouch_mounting"
        if state.open_mounting:
            state.open_mounting = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        state.vertical = self._mounting_choice(state.vertical)
        imgui.text_wrapped(S.SMARTTOUCH_MOUNTING_NOTE)
        panel = state.panel or {}
        changed = state.vertical != panel.get("vertical", state.vertical)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        if clicked == 0 and changed:
            vertical = state.vertical

            def run() -> None:
                project.smarttouch_set_mounting(device.node_id, vertical)
                state.selected = ("item", ROOT)
                state.control = None
                state.clipboard = None
                state.place = None

            self._run(state, project, run)
        if clicked is not None:
            imgui.close_current_popup()
        end_dialog()

    def _building_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{S.SMARTTOUCH_BUILDING_TITLE}###smarttouch_building"
        if state.open_building:
            state.open_building = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=420):
            return
        imgui.text_wrapped(S.SMARTTOUCH_BUILDING_NOTE)
        height = min(px(_BUILDING_HEIGHT), dialog_room(120.0))
        if imgui.begin_child(
            "##spaces", imgui.ImVec2(0.0, height), imgui.ChildFlags_.borders
        ):
            for n, item in enumerate(state.building):
                rooms = [r["id"] for r in item["rooms"]]
                floor = item["floor"]
                ids = [*rooms, *(() if floor is None else (floor["id"],))]
                label = (
                    S.SMARTTOUCH_BUILDING_TOP_LEVEL if floor is None else floor["name"]
                )
                on = (
                    all(i in state.chosen for i in ids)
                    if floor is None
                    else floor["id"] in state.chosen
                )
                changed, on = checkbox(f"{label}##group{n}", on)
                if changed:
                    # A floor or the top level ticks or unticks its rooms with it.
                    (state.chosen.update if on else state.chosen.difference_update)(ids)
                imgui.indent(checkbox_text_indent())
                for room in item["rooms"]:
                    changed, on = checkbox(
                        f"{room['name']}##space{room['id']}", room["id"] in state.chosen
                    )
                    if changed:
                        (state.chosen.add if on else state.chosen.discard)(room["id"])
                imgui.unindent(checkbox_text_indent())
        imgui.end_child()
        clicked = dialog_buttons(S.GA_IMPORT_BUTTON, S.BTN_CANCEL)
        if clicked == 0:
            chosen = set(state.chosen)

            def run() -> str:
                added = project.smarttouch_import_building(device.node_id, chosen)
                text = S.SMARTTOUCH_BUILDING_COUNTS.format(
                    floors=len(added["floors"]), rooms=len(added["rooms"])
                )
                if added["skipped"]:
                    skipped = S.SMARTTOUCH_BUILDING_SKIPPED.format(
                        names=", ".join(added["skipped"])
                    )
                    text = f"{text} {skipped}"
                return text

            self._run(state, project, run)
        if clicked is not None:
            imgui.close_current_popup()
        end_dialog()
