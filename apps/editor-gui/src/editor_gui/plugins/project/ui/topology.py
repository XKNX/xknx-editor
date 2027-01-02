from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from imgui_bundle import imgui

from editor_gui.plugins.project.loaded_key_text import loaded_key_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.add_dialog import (
    AddChoice,
    AddDialog,
    AddRequest,
    AddRow,
    UndoStep,
    add_menu_item,
    add_rows,
    no_room,
    no_undo_step,
    numbers_fit,
    start_add,
)
from editor_gui.plugins.project.ui.config_dialog import DeviceConfigDialog
from editor_gui.plugins.project.ui.filter_table import FilterTableDialog
from editor_gui.plugins.project.ui.move_menu import render_move_menu
from editor_gui.plugins.project.ui.parameter_reset import render_reset_item
from editor_gui.plugins.project.ui.paste_special import (
    MenuGroups,
    PasteSpecialDialog,
    ShortcutRow,
    handle_row_keys,
    render_copy_device_address_item,
    render_copy_name_path_items,
    render_delete_item,
)
from editor_gui.plugins.project.ui.selection_items import render_selection_items
from editor_gui.plugins.project.ui.tree_branches import Branches, TreeBranches
from editor_gui.plugins.project.ui.tree_drag import (
    Dragged,
    drag_source,
    dragged_ids,
    drop_target,
)
from editor_gui.plugins.project.ui.tree_rows import TreeRows
from editor_gui.strings import S as APP_S
from editor_gui.theme import status_color
from editor_gui.widgets.description import (
    described_row_label,
    leading_description,
    render_description,
    render_device_marks,
    row_details_wanted,
)
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    close_dialogs_here,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.project_session import Reading, never_busy
from editor_gui.widgets.tree import (
    begin_tree_area,
    context_menu,
    ctrl_space_here,
    keyboard_moved_here,
    leaf_rows,
    node_label,
    row_chosen,
    row_out_of_view,
    tree_node,
)
from xknxeditor.app.device import Device, UnloadedDevice, address_order, device_label
from xknxeditor.app.device_info import device_app_version_text
from xknxeditor.app.plugins.project.medium_text import (
    medium_error_text,
    segment_display_name,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.project_session import GetSession, SessionWatch, one_session
from xknxeditor.app.word_search import (
    Words,
    has_words,
    missing_words,
    search_text,
    search_words,
)
from xknxeditor.proj.core.medium import (
    MAX_LINES,
    MAX_SEGMENTS,
    MEDIUM_IP,
    MEDIUM_TP,
    MediumError,
    check_new_sub_segment,
    medium_name,
    sub_segment_media,
)
from xknxeditor.proj.core.paste import AddressPool

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import (
        CouplerFilterTable,
        ParameterReset,
    )
    from xknxeditor.proj.core.service import ProductTexts

TreeDevice = Device | UnloadedDevice

# The most areas a project has (numbers 0 to 15).
_MAX_AREAS = 16


def _address_order(device: TreeDevice) -> tuple[tuple[int, int, int], int]:
    """Numeric individual-address order; devices without a valid address keep their creation
    order after the addressed ones."""
    return (address_order(device.individual_address), device.node_id)


def _line_of_address(address: str | None) -> tuple[int, int] | None:
    """The area and line numbers an ``a.l.d`` individual address names, None for none."""
    parts = (address or "").split(".")
    if len(parts) < 3:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


@dataclass
class Area:
    id: int
    number: int
    name: str
    description: str = ""


@dataclass
class Segment:
    """A sub-segment of a line (its main segment is the line itself)."""

    id: int
    name: str
    description: str = ""
    medium_type: str = MEDIUM_TP


@dataclass
class Line:
    id: int
    area_id: int
    number: int
    name: str
    segments: list[Segment] = field(default_factory=list[Segment])
    medium_type: str = MEDIUM_TP
    # The line's own segment (its devices not on a sub-segment); None when unknown.
    main_segment_id: int | None = None
    description: str = ""


@dataclass
class _LineRows:
    line: Line
    segments: list[tuple[Segment, list[TreeDevice]]]
    main: list[TreeDevice]
    # Whether the filter leaves the line in the tree.
    shown: bool = True

    @property
    def has_devices(self) -> bool:
        return bool(self.main) or any(devices for _, devices in self.segments)


def _split_line(
    line: Line, devices: list[TreeDevice], segment_of: dict[int, int]
) -> tuple[list[tuple[Segment, list[TreeDevice]]], list[TreeDevice]]:
    """A line's devices by where they show: each sub-segment with its own, and the main
    segment's, which show directly under the line."""
    by_segment: dict[int, list[TreeDevice]] = {s.id: [] for s in line.segments}
    main: list[TreeDevice] = []
    for device in devices:
        own = by_segment.get(segment_of.get(device.node_id, -1))
        (main if own is None else own).append(device)
    return [(s, by_segment[s.id]) for s in line.segments], main


def _missing(element: Area | Line | Segment, words: Words) -> Words:
    """The filter's ``words`` that are not in the element's own name or description: what is in
    the element still needs these."""
    return missing_words(words, search_text((element.name, element.description)))


def _segment_room(line: Line) -> int:
    """How many more sub-segments ``line`` takes (its main segment counts)."""
    return MAX_SEGMENTS - 1 - len(line.segments)


def _no_segment(line: Line) -> str:
    """Why ``line`` takes no more sub-segment: its medium takes none, or it has the most ("" when
    it takes one)."""
    if not sub_segment_media(line.medium_type):
        try:
            check_new_sub_segment(line.medium_type, MEDIUM_TP)
        except MediumError as error:
            return medium_error_text(error)
    return no_room(_segment_room(line))


@dataclass
class _DeleteElement:
    """The area, line or segment a question before deleting is about: its name, the segments it
    has and what deletes it."""

    name: str
    segment_ids: frozenset[int]
    delete: Callable[[], None]


def _numbers(request: AddRequest, taken: Iterable[Area | Line]) -> AddressPool:
    """The free numbers of areas or lines beside ``taken``, given out as ``request`` says."""
    return AddressPool(
        0,
        15,
        (each.number for each in taken),
        request.allocation,
        start_with=request.start_with,
    )


def _segment_ids(*lines: Line) -> frozenset[int]:
    """The main segments and sub-segments of ``lines``."""
    ids = {segment.id for line in lines for segment in line.segments}
    ids.update(ln.main_segment_id for ln in lines if ln.main_segment_id is not None)
    return frozenset(ids)


class TopologyPanel:
    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_areas: Callable[[], list[Area]],
        get_lines: Callable[[int], list[Line]],
        on_select_device: Callable[[Device], None],
        on_move_device: Callable[[Device, int, int], None],
        on_create_area: Callable[[int, str, str], str | None],
        on_remove_area: Callable[[Area], None],
        on_create_line: Callable[[int, int, str, str], str | None],
        on_remove_line: Callable[[Line], None],
        get_selected_node_id: Callable[[], int | None] = lambda: None,
        on_select_devices: Callable[[Device, list[int]], None] | None = None,
        get_selected_node_ids: Callable[[], set[int]] = lambda: set(),
        on_delete_device: Callable[[TreeDevice], None] = lambda _d: None,
        on_copy_config: Callable[[int], None] = lambda _n: None,
        get_parameter_reset: "Callable[[int], ParameterReset] | None" = None,
        on_reset_parameters: Callable[[int], None] = lambda _n: None,
        on_paste_config: Callable[
            [int, bool, bool, bool], None
        ] = lambda _n, _p, _l, _o: None,
        on_duplicate_config: Callable[[int, bool, bool, bool], None] = (
            lambda _n, _p, _l, _o: None
        ),
        can_paste_config: Callable[[int], bool] = lambda _n: False,
        count_paste_targets: Callable[[int], int] = lambda _n: 1,
        get_unloaded_devices: Callable[[], list[UnloadedDevice]] = lambda: [],
        on_device_info: Callable[[int], None] | None = None,
        on_compare: Callable[[int], None] | None = None,
        on_show_links: Callable[[int], None] | None = None,
        on_select_element: Callable[[str, int], None] = lambda _k, _i: None,
        get_selected_topology: Callable[[], tuple[str, int] | None] = lambda: None,
        get_device_segments: Callable[[], dict[int, int]] = dict,
        get_device_product: Callable[[int], tuple[str, str, str]] = lambda _n: (
            "",
            "",
            "",
        ),
        get_product_texts: "Callable[[], Mapping[int, ProductTexts]]" = dict,
        on_add_segment: Callable[[Line, str, str], str | None] = (
            lambda _l, _n, _m: None
        ),
        on_remove_segment: Callable[[Segment], None] = lambda _s: None,
        on_move_device_to_segment: Callable[[Device, Segment], None] = (
            lambda _d, _s: None
        ),
        on_move_line: Callable[[int, int], None] = lambda _l, _a: None,
        on_move_segment: Callable[[int, int], None] = lambda _s, _l: None,
        one_undo_step: UndoStep = no_undo_step,
        paste_dialog: PasteSpecialDialog | None = None,
        on_unlink_device: Callable[[int], None] | None = None,
        get_new_line_media: Callable[[int, int], list[str]] = lambda _a, _l: [
            MEDIUM_TP
        ],
        notify: Callable[[str], None] = lambda _t: None,
        on_park_device: Callable[[int], None] | None = None,
        on_add_devices: Callable[[int | None], None] | None = None,
        is_coupler: Callable[[int], bool] = lambda _n: False,
        get_filter_table: "Callable[[int], CouplerFilterTable | None] | None" = None,
        dpt_names: "Callable[[], Mapping[str, str]]" = dict,
        why_no_pasted_links: Callable[[], str] = lambda: "",
        get_session: GetSession = one_session,
        reading: Reading = never_busy,
        get_loaded_key_ids: Callable[[], Collection[int]] = tuple,
        take_requested: Callable[[], tuple[str, int] | None] = lambda: None,
        description_first: Callable[[], bool] = lambda: False,
        branches: TreeBranches | None = None,
    ) -> None:
        """``on_park_device`` clears a device's (by id) device number, keeping it on its line
        ("Park"). ``on_add_devices`` opens the catalog to add devices to a segment (by id; None:
        where the catalog puts them), "Add → Devices…". ``on_create_area`` adds an area (number, name, its main line's medium),
        ``on_create_line`` a line (area id, number, name, medium) and ``on_add_segment`` a
        sub-segment (line, name, medium), each giving the reason it cannot, or None;
        ``get_new_line_media`` gives the media a new line (area and line number) can have.
        ``on_move_line`` puts a sub line (id) into an area (id), ``on_move_segment`` a
        sub-segment (id) onto a line (id); ``one_undo_step`` makes the edits of one drop one
        undo step; ``paste_dialog`` asks how to copy what is dropped with Ctrl held (no copies
        without it); ``on_unlink_device`` takes a device (by id) off its line ("Unlink");
        ``on_show_links`` shows a device (by id) in the Bus Diagram's Links view.
        ``description_first``: whether a device's row shows its description before its name.
        ``notify`` tells why something was not added. ``why_no_pasted_links`` tells why a
        configuration is pasted without its links ("": with them). In another ``get_session``
        no dialog asks about a device of the project before. ``get_loaded_key_ids`` gives the
        devices (ids) that hold a KNX Secure key of the project: an area, line or segment with
        one is only deleted after a question. ``take_requested`` gives, once, the "backbone",
        "area", "line" or "segment" another view asked to show here (kind, id)."""
        self._take_requested = take_requested
        # What was asked for, until it is drawn: scrolled to, with the area and line (kind, id) it
        # is in opened.
        self._shown: tuple[str, int] | None = None
        self._shown_in: set[tuple[str, int]] = set()
        self._description_first = description_first
        self._session = SessionWatch(get_session)
        self._reading = reading
        self._get_devices = get_devices
        self._get_new_line_media = get_new_line_media
        self._notify = notify
        self._adder = AddDialog("topology")
        self._one_undo_step = one_undo_step
        self._paste_dialog = paste_dialog
        self._on_unlink_device = on_unlink_device
        self._on_park_device = on_park_device
        self._on_add_devices = on_add_devices
        self._is_coupler = is_coupler
        self._filter_table_dialog = (
            FilterTableDialog(get_filter_table, dpt_names)
            if get_filter_table is not None
            else None
        )
        self._on_move_line = on_move_line
        self._on_move_segment = on_move_segment
        # A line's sub-segments show as nodes before its main segment's devices, each with its
        # own devices (``get_device_segments``: node id -> segment id).
        self._get_device_segments = get_device_segments
        self._get_device_product = get_device_product
        self._get_product_texts = get_product_texts
        # Those the filter searches, read once per frame while something is typed.
        self._product_texts: Mapping[int, ProductTexts] = {}
        self._on_add_segment = on_add_segment
        self._on_remove_segment = on_remove_segment
        self._on_move_device_to_segment = on_move_device_to_segment
        # Selecting an area or a line (its details and comment show in place of the device's),
        # and the one selected: highlighted instead of the device until a device is selected.
        self._on_select_element = on_select_element
        self._get_selected_topology = get_selected_topology
        self._on_device_info = on_device_info
        self._on_compare = on_compare
        self._on_show_links = on_show_links
        self._get_unloaded_devices = get_unloaded_devices
        self._get_areas = get_areas
        self._get_lines = get_lines
        self._on_select_device = on_select_device
        self._get_selected_node_id = get_selected_node_id
        # Multi-select (Ctrl/Shift). When wired, drives a device selection *set*; the plain
        # on_select_device path stays as the single-select fallback.
        self._on_select_devices = on_select_devices
        self._get_selected_node_ids = get_selected_node_ids
        self._last_selected: int | None = None
        self._on_delete_device = on_delete_device
        self._on_copy_config = on_copy_config
        self._get_parameter_reset = get_parameter_reset
        self._on_reset_parameters = on_reset_parameters
        self._can_paste_config_cb = can_paste_config
        self._config_dialog = DeviceConfigDialog(
            "topology",
            on_paste_config,
            on_duplicate_config,
            count_paste_targets,
            why_no_pasted_links,
        )
        self._on_move_device = on_move_device
        self._on_create_area = on_create_area
        self._on_remove_area = on_remove_area
        self._on_create_line = on_create_line
        self._on_remove_line = on_remove_line
        self._filter_text: str = ""
        # Which branches are open, also after a restart.
        self._branches = branches or TreeBranches("topology")
        # The selected row as Ctrl+C/X/V take it, and the devices selected, found each frame.
        self._shortcut_row: ShortcutRow | None = None
        self._rows = TreeRows()
        self._selected_devices: set[int] = set()
        # Those of them the tree shows, also in closed branches, in tree order: what acts on
        # several devices takes these, never one the filter hides.
        self._marked: tuple[int, ...] = ()
        # The devices "Delete" asks about, whose branches are opened to show them.
        self._reveal: frozenset[int] = frozenset()
        # The devices drawn wherever they are, found each frame: those and the dragged ones.
        self._always_drawn: set[int] = set()
        # Per frame: the line of each device placed on one ("1.5"), and the devices with an
        # individual address.
        self._line_text: dict[int, str] = {}
        self._addressed: set[int] = set()

        # The devices "Delete" (or the Delete key) asks about: one, or the selected ones.
        self._delete_targets: list[TreeDevice] = []
        self._open_delete_device_popup: bool = False
        self._get_loaded_key_ids = get_loaded_key_ids
        # The area, line or segment "Delete" asks about.
        self._delete_element: _DeleteElement | None = None
        self._open_delete_element_popup: bool = False
        # The selected device pressed while several are selected (see _handle_device_click).
        self._press_in_selection: Device | None = None

    def _forget_project(self) -> None:
        """Another project is open: no dialog asks about an element of the one before, and a
        Shift+click or the button let go selects none by its id."""
        close_dialogs_here()
        self._adder.cancel()
        self._config_dialog.cancel()
        if self._paste_dialog is not None:
            self._paste_dialog.cancel()
        self._delete_targets = []
        self._open_delete_device_popup = False
        self._delete_element = None
        self._open_delete_element_popup = False
        self._press_in_selection = None
        self._last_selected = None
        self._shown = None
        self._shown_in = set()
        self._shortcut_row = None
        self._rows = TreeRows()
        self._marked = ()
        self._reveal = frozenset()

    def render(self) -> None:
        if self._session.switched():
            self._forget_project()
        self._settle_press_in_selection()
        with self._reading() as real:
            devices: list[TreeDevice] = sorted(
                [*self._get_devices(), *self._get_unloaded_devices()],
                key=_address_order,
            )
        areas = self._get_areas()
        lines_of = {area.id: self._get_lines(area.id) for area in areas}
        segment_of = self._get_device_segments()
        device_tree, unassigned = self._device_lines(
            devices, areas, lines_of, segment_of
        )

        requested = self._take_requested() if real else None
        if requested is not None:
            self._product_texts = self._get_product_texts()
            self._adopt_request(requested, areas, lines_of, device_tree, segment_of)

        self._filter_text = filter_box(
            "##device_filter", S.TOPOLOGY_FILTER_HINT, self._filter_text
        )
        words = search_words(self._filter_text)
        self._product_texts = self._get_product_texts() if words else {}
        drawn = begin_tree_area("##topology_tree", real=real)
        self._shortcut_row = None
        self._rows.begin()
        self._branches.begin(self._all_branches, filtering=bool(words))
        rows: dict[int, list[_LineRows]] = {}
        ordered_ids: list[int] = []
        # The Shift range includes matching devices in collapsed branches, in tree order.
        for area in areas:
            lines = sorted(lines_of[area.id], key=lambda line: line.number == 0)
            rows[area.id] = []
            for line in lines:
                found = device_tree.get(area.number, {}).get(line.number, [])
                row = _LineRows(line, *_split_line(line, found, segment_of))
                if words:
                    row = self._filter_line(area, row, words)
                rows[area.id].append(row)
                for _, segment_devices in row.segments:
                    ordered_ids.extend(
                        device.node_id
                        for device in segment_devices
                        if isinstance(device, Device)
                    )
                ordered_ids.extend(
                    device.node_id for device in row.main if isinstance(device, Device)
                )
        if words:
            unassigned = [
                device for device in unassigned if self._device_matches(device, words)
            ]
        ordered_ids.extend(
            device.node_id for device in unassigned if isinstance(device, Device)
        )

        selected = self._selected_node_ids()
        self._marked = tuple(i for i in ordered_ids if i in selected)
        if real:
            self._forget_deleted({device.node_id for device in devices})

        self._render_tree(
            areas, rows, unassigned, ordered_ids, words, empty=not devices and not areas
        )
        self._reveal = frozenset()
        if drawn:
            self._shown = None
            self._shown_in = set()
        self._rows.end(real=real)
        self._branches.end()
        if self._paste_dialog is not None:
            self._paste_dialog.handle_shortcuts(self._shortcut_row, self._rows)
        else:
            handle_row_keys(self._shortcut_row, self._rows)
        imgui.end_child()

    def _adopt_request(
        self,
        requested: tuple[str, int],
        areas: list[Area],
        lines_of: dict[int, list[Line]],
        device_tree: dict[int, dict[int, list[TreeDevice]]],
        segment_of: dict[int, int],
    ) -> None:
        """Select what another view asked to show, and clear a filter that hides it. A main line
        shows as its area, a main segment as its line."""
        words = search_words(self._filter_text)
        for area in areas:
            top = ("backbone" if area.number == 0 else "area", area.id)
            lines = lines_of[area.id]
            path: list[tuple[str, int]] | None = (
                [top] if requested[1] == area.id else None
            )
            if requested[0] not in ("backbone", "area"):
                path = self._path_in_area(requested, top, lines)
            if path is None:
                continue
            self._shown = path[-1]
            self._shown_in = set(path[:-1])
            self._select_element(*path[-1])
            rows = [
                self._filter_line(
                    area,
                    _LineRows(
                        line,
                        *_split_line(
                            line,
                            device_tree.get(area.number, {}).get(line.number, []),
                            segment_of,
                        ),
                    ),
                    words,
                )
                for line in lines
            ]
            left = {("line", row.line.id) for row in rows if row.shown}
            if left or not _missing(area, words):
                left.add(top)
            left.update(("segment", s.id) for row in rows for s, _ in row.segments)
            if words and not left.issuperset(path):
                self._filter_text = ""
            return

    @staticmethod
    def _path_in_area(
        requested: tuple[str, int], area: tuple[str, int], lines: list[Line]
    ) -> list[tuple[str, int]] | None:
        """The nodes from the ``area`` down to the line or segment ``requested``; None when it is
        not one of ``lines``."""
        for line in lines:
            node = [area] if line.number == 0 else [area, ("line", line.id)]
            if requested in (("line", line.id), ("segment", line.main_segment_id)):
                return node
            if requested[0] == "segment" and any(
                segment.id == requested[1] for segment in line.segments
            ):
                return [*node, requested]
        return None

    def _all_branches(self) -> Branches:
        yield "unassigned", True
        for area in self._get_areas():
            yield f"area_{area.id}", True
            for line in self._get_lines(area.id):
                yield f"line_{line.id}", True
                for segment in line.segments:
                    yield f"segment_{segment.id}", True

    def _render_tree(
        self,
        areas: list[Area],
        rows: dict[int, list[_LineRows]],
        unassigned: list[TreeDevice],
        ordered_ids: list[int],
        words: Words,
        *,
        empty: bool,
    ) -> None:
        """Render the topology below the filter box, with unassigned devices at the end."""
        if empty:
            imgui.text_disabled(S.DEVICE_EMPTY_HINT.format(menu=APP_S.MENU_FILE))

        # Below the elements only areas are added (lines, segments and devices in their
        # elements' menus).
        if imgui.begin_popup_context_window("##topology_context"):
            if add_menu_item(
                S.TOPOLOGY_ADD_AREAS_ITEM, no_room(_MAX_AREAS - len(self._get_areas()))
            ):
                self._start_add_areas()
            imgui.separator()
            self._branches.render_menu_items()
            imgui.end_popup()

        if self._open_delete_device_popup:
            imgui.open_popup(self._delete_dialog_title())
            self._open_delete_device_popup = False
        if self._open_delete_element_popup:
            imgui.open_popup(self._delete_element_title())
            self._open_delete_element_popup = False

        self._adder.render()
        self._render_delete_device_popup()
        self._render_delete_element_popup()
        self._config_dialog.render()
        if self._paste_dialog is not None:
            self._paste_dialog.render()
        if self._filter_table_dialog is not None:
            self._filter_table_dialog.render()

        leaf_flags = (
            imgui.TreeNodeFlags_.leaf
            | imgui.TreeNodeFlags_.no_tree_push_on_open
            | imgui.TreeNodeFlags_.span_avail_width
        )
        # Highlight every selected device (multi-select); include the single primary for safety.
        selected_ids = self._selected_node_ids()
        target = self._get_selected_topology()
        single = self._get_selected_node_id()
        if single is not None and target is None:
            selected_ids.add(single)
        self._selected_devices = selected_ids
        self._always_drawn = selected_ids.union(dragged_ids("device"))

        def _leaf(device: TreeDevice) -> int:
            flags = leaf_flags
            if device.node_id in selected_ids:
                flags = flags | imgui.TreeNodeFlags_.selected
            return flags

        for area in areas:
            lines = rows[area.id]
            if words and _missing(area, words) and not any(row.shown for row in lines):
                continue  # while filtering, hide areas with no match in them
            main = next((row.line for row in lines if row.line.number == 0), None)
            kind = "backbone" if area.number == 0 else "area"
            # A click selects the area, the arrow and a double click open it.
            area_flags = (
                imgui.TreeNodeFlags_.default_open
                | imgui.TreeNodeFlags_.span_avail_width
                | imgui.TreeNodeFlags_.open_on_arrow
                | imgui.TreeNodeFlags_.open_on_double_click
            )
            if not any(
                row.shown and (row.line.number != 0 or row.has_devices or row.segments)
                for row in lines
            ):
                area_flags |= imgui.TreeNodeFlags_.leaf
            if target == (kind, area.id):
                area_flags |= imgui.TreeNodeFlags_.selected
                self._rows.selected(("area", area.id))
                if main is not None:
                    self._shortcut_row = ShortcutRow(
                        None,
                        lambda c, a=area, m=main: self._line_copy_target(
                            a, m, c, area_node=True
                        ),
                        on_delete=lambda a=area, m=main: self._delete_area(a, m),
                    )
            branch = f"area_{area.id}"
            reveal = (
                bool(words)
                or any(self._reveals(row) for row in lines)
                or (kind, area.id) in self._shown_in
            )
            label = node_label(self._format_area_label(area, main), branch)
            # The context menu belongs to the node whether it is open or closed.
            self._rows.row(("area", area.id))
            if reveal or branch not in self._branches.drawn:
                self._branches.before(branch, first=True, reveal=reveal)
            area_open = tree_node(label, area_flags)
            if (
                not area_flags & imgui.TreeNodeFlags_.leaf
                and self._branches.drawn.get(branch) != area_open
            ):
                self._branches.after(branch, area_open, first=True, reveal=reveal)
            if self._shown == (kind, area.id):
                imgui.set_scroll_here_y()
            if row_chosen():
                self._select_element(kind, area.id)
            self._render_area_context_menu(area, [row.line for row in lines], main)
            if main is not None:
                self._render_line_drop_target(area, main, area_node=True)
            render_description(area.description)
            if area_open:
                area_name = self._area_plain_name(area, main)
                for row in lines:
                    if row.line.number == 0:
                        self._render_line_content(
                            area, row, _leaf, ordered_ids, area_name
                        )
                    elif row.shown:
                        self._render_line(area, row, _leaf, ordered_ids, area_name)
                imgui.tree_pop()

        if unassigned:
            unassigned_flags = (
                imgui.TreeNodeFlags_.default_open
                | imgui.TreeNodeFlags_.span_avail_width
            )
            reveal = any(device.node_id in self._reveal for device in unassigned)
            # An id of its own while filtering: it is open or closed as before once the filter is
            # cleared.
            label = node_label(
                S.DEVICE_UNASSIGNED.format(count=len(unassigned)),
                "found##unassigned" if words else "unassigned",
            )
            self._rows.row(("unassigned",))
            if words:
                imgui.set_next_item_open(True, imgui.Cond_.always)
            elif reveal or "unassigned" not in self._branches.drawn:
                self._branches.before("unassigned", first=True, reveal=reveal)
            unassigned_open = tree_node(label, unassigned_flags)
            if not words and self._branches.drawn.get("unassigned") != unassigned_open:
                self._branches.after(
                    "unassigned", unassigned_open, first=True, reveal=reveal
                )
            keyboard_moved_here()
            if unassigned_open:
                with leaf_rows(nodes=True):
                    for device in unassigned:
                        self._render_device_node(device, _leaf, ordered_ids, "")
                imgui.tree_pop()

    def _render_line(
        self,
        area: Area,
        row: _LineRows,
        leaf: Callable[[TreeDevice], int],
        ordered_ids: list[int],
        area_name: str,
    ) -> None:
        """A sub-line's node with its sub-segments and devices below it."""
        line = row.line
        path = self._join_path(area_name, self._line_plain_name(line))
        flags = (
            imgui.TreeNodeFlags_.default_open
            | imgui.TreeNodeFlags_.span_avail_width
            | imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        if not row.has_devices and not row.segments:
            flags |= imgui.TreeNodeFlags_.leaf
        if self._get_selected_topology() == ("line", line.id):
            flags |= imgui.TreeNodeFlags_.selected
            self._rows.selected(("line", line.id))
            self._shortcut_row = ShortcutRow(
                Dragged("line", (line.id,)),
                lambda c: self._line_copy_target(area, line, c),
                on_delete=lambda: self._delete_line(area, line),
            )
        label = self._format_line_label(area, line)
        branch = f"line_{line.id}"
        reveal = (
            bool(self._filter_text.strip())
            or self._reveals(row)
            or ("line", line.id) in self._shown_in
        )
        self._rows.row(("line", line.id))
        if reveal or branch not in self._branches.drawn:
            self._branches.before(branch, first=True, reveal=reveal)
        opened = tree_node(node_label(label, branch), flags)
        if (
            not flags & imgui.TreeNodeFlags_.leaf
            and self._branches.drawn.get(branch) != opened
        ):
            self._branches.after(branch, opened, first=True, reveal=reveal)
        if self._shown == ("line", line.id):
            imgui.set_scroll_here_y()
        if row_chosen():
            self._select_element("line", line.id)
        self._render_line_context_menu(area, line, path)
        drag_source(Dragged("line", (line.id,)), label)
        self._render_line_drop_target(area, line)
        render_description(line.description)
        if opened:
            self._render_line_content(area, row, leaf, ordered_ids, path)
            imgui.tree_pop()

    def _render_line_content(
        self,
        area: Area,
        row: _LineRows,
        leaf: Callable[[TreeDevice], int],
        ordered_ids: list[int],
        path: str,
    ) -> None:
        """A line's sub-segments, then the devices of its main segment."""
        for segment, segment_devices in row.segments:
            self._render_segment(
                area, row.line, segment, segment_devices, leaf, ordered_ids, path
            )
        with leaf_rows(nodes=True):
            for device in row.main:
                self._render_device_node(device, leaf, ordered_ids, path)

    def _render_segment(
        self,
        area: Area,
        line: Line,
        segment: Segment,
        devices: list[TreeDevice],
        leaf: Callable[[TreeDevice], int],
        ordered_ids: list[int],
        path: str,
    ) -> None:
        """A sub-segment's node, its devices below it; a click selects it, a device dropped on
        it moves there."""
        segment_path = self._join_path(
            path, segment_display_name(segment.name, segment.medium_type)
        )
        flags = (
            imgui.TreeNodeFlags_.default_open
            | imgui.TreeNodeFlags_.span_avail_width
            | imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        if not devices:
            flags |= imgui.TreeNodeFlags_.leaf
        if self._get_selected_topology() == ("segment", segment.id):
            flags |= imgui.TreeNodeFlags_.selected
            self._rows.selected(("segment", segment.id))
            self._shortcut_row = ShortcutRow(
                Dragged("segment", (segment.id,)),
                lambda c: (
                    PasteTarget("segment", segment.id) if c.kind == "device" else None
                ),
                on_delete=lambda: self._delete_segment(area, line, segment),
            )
        label = self._format_segment_label(area, line, segment)
        branch = f"segment_{segment.id}"
        reveal = bool(self._filter_text.strip()) or any(
            device.node_id in self._reveal for device in devices
        )
        self._rows.row(("segment", segment.id))
        if reveal or branch not in self._branches.drawn:
            self._branches.before(branch, first=True, reveal=reveal)
        opened = tree_node(node_label(label, branch), flags)
        if (
            not flags & imgui.TreeNodeFlags_.leaf
            and self._branches.drawn.get(branch) != opened
        ):
            self._branches.after(branch, opened, first=True, reveal=reveal)
        if self._shown == ("segment", segment.id):
            imgui.set_scroll_here_y()
        if row_chosen():
            self._select_element("segment", segment.id)
        if context_menu(f"##segment_ctx_{segment.id}"):
            name = segment_display_name(segment.name, segment.medium_type)
            if render_copy_name_path_items(name, segment_path):
                imgui.separator()
            if self._on_add_devices is not None and imgui.begin_menu(S.SPACES_ADD_MENU):
                self._render_add_devices_item(segment.id)
                imgui.end_menu()
            self._render_move_segment_menu(segment, line)
            self._render_clipboard_items(
                Dragged("segment", (segment.id,)),
                lambda c: (
                    PasteTarget("segment", segment.id) if c.kind == "device" else None
                ),
            )
            imgui.separator()
            self._branches.render_menu_items()
            imgui.separator()
            if render_delete_item():
                self._delete_segment(area, line, segment)
            imgui.end_popup()
        drag_source(Dragged("segment", (segment.id,)), label)
        self._drop_devices(
            segment.id, lambda device: self._on_move_device_to_segment(device, segment)
        )
        render_description(segment.description)
        if opened:
            with leaf_rows(nodes=True):
                for device in devices:
                    self._render_device_node(device, leaf, ordered_ids, segment_path)
            imgui.tree_pop()

    def _render_device_node(
        self,
        device: TreeDevice,
        leaf: Callable[[TreeDevice], int],
        ordered_ids: list[int],
        path: str,
    ) -> None:
        row = ("device", device.node_id)
        named = (
            isinstance(device, Device)
            and device.node_id in self._selected_devices
            and self._shortcut_row is None
        )
        if named:
            self._rows.selected(row)
        takes_keyboard = self._rows.row(row)
        if row_out_of_view(keep=takes_keyboard or device.node_id in self._always_drawn):
            return
        device_path = self._join_path(path, device.name or self._device_text(device))
        if isinstance(device, UnloadedDevice):
            # Shown like any device, but without an application there is nothing to configure.
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            tree_node(self._row_label(device), leaf(device))
            imgui.pop_style_color()
            keyboard_moved_here()
            hovered = row_details_wanted()
            self._render_unloaded_device_context_menu(device, device_path)
            if self._render_description(device) or not hovered:
                return
            imgui.set_tooltip(M.DEVICE_PRODUCT_DATA_MISSING)
            return
        tree_node(self._row_label(device), leaf(device))
        hovered = row_details_wanted()  # capture before the context menu below
        if named:
            segment = self._get_device_segments().get(device.node_id)
            dragged = self._dragged_devices(device)
            self._shortcut_row = ShortcutRow(
                dragged,
                lambda c: (
                    PasteTarget("segment", segment)
                    if c.kind == "device" and segment is not None
                    else None
                ),
                # The Delete key deletes all selected devices.
                on_delete=lambda: self._ask_delete_devices(self._devices_of(dragged)),
                on_rename=lambda: self._select_again(device),
            )
        if imgui.is_item_clicked() or keyboard_moved_here() or ctrl_space_here():
            self._handle_device_click(device, ordered_ids)
        self._render_device_context_menu(device, device_path, ordered_ids)
        self._render_device_drag_source(device)
        # A note/security/pending marker takes the hover (it has its own tooltip).
        if self._render_description(device):
            hovered = False
        if hovered:
            self._device_tooltip(device)

    def _device_tooltip(self, device: Device) -> None:
        """Show the product data, application version and order number."""
        manufacturer, product, hardware = self._get_device_product(device.node_id)
        lines = [
            p for p in (manufacturer, product or device.product_name, hardware) if p
        ]
        if device.app is not None:
            version = device_app_version_text(device)
            name = device.app.name
            lines.append(name if version in name else f"{name} V{version}".strip())
        if device.order_number:
            lines.append(device.order_number)
        if lines:
            imgui.set_tooltip("\n".join(lines))

    def _render_description(self, device: TreeDevice) -> bool:
        """Append security, pending download and description markers to the device's row."""
        description: str | None = device.description
        if self._description_first():
            _shown, description = leading_description(description)
        return render_device_marks(device.node_id, description, show_pending=True)

    def _render_unloaded_device_context_menu(
        self, device: UnloadedDevice, path: str
    ) -> None:
        if context_menu(f"##dev_ctx_{device.node_id}"):
            if render_copy_name_path_items(device.name or "", path):
                imgui.separator()
            groups = MenuGroups()
            if self._get_parameter_reset is not None and groups.show():
                render_reset_item(
                    device.node_id, self._get_parameter_reset, self._on_reset_parameters
                )
            groups.next()
            self._render_move_device_menu(device, groups.show)
            render_copy_device_address_item(device.individual_address, groups.show)
            groups.next()
            self._render_unlink_item((device.node_id,), groups.show)
            groups.next()
            groups.show()
            if render_delete_item():
                self._ask_delete_device(device)
            imgui.end_popup()

    def _ask_delete_device(self, device: TreeDevice) -> None:
        """Ask before ``device`` is deleted from the project."""
        self._ask_delete_devices([device])

    def _ask_delete_devices(self, devices: Sequence[TreeDevice]) -> None:
        """Ask before ``devices`` are deleted from the project (one undo step)."""
        if not devices:
            return
        self._delete_targets = list(devices)
        self._reveal = frozenset(device.node_id for device in devices)
        self._open_delete_device_popup = True

    def _forget_deleted(self, existing: set[int]) -> None:
        """Devices deleted elsewhere (over MCP) while "Delete" asks about them are not deleted
        again: their ids may be those of new devices once something else is added."""
        self._delete_targets = [
            device for device in self._delete_targets if device.node_id in existing
        ]

    def _reveals(self, row: _LineRows) -> bool:
        """Whether one of the devices "Delete" asks about is on the line."""
        return bool(self._reveal) and any(
            device.node_id in self._reveal
            for devices in (row.main, *(devices for _, devices in row.segments))
            for device in devices
        )

    def _devices_of(self, dragged: Dragged) -> list[Device]:
        """The devices ``dragged`` names, in its order."""
        by_id = {d.node_id: d for d in self._get_devices()}
        return [by_id[i] for i in dragged.ids if i in by_id]

    def _render_unlink_item(
        self, node_ids: tuple[int, ...], before: Callable[[], bool]
    ) -> None:
        """ "Park" of devices with a device number: they keep their line ("1.5.-"); "Unlink" of
        devices on a line: they are on no line then. One undo step each. ``before`` runs right
        before an item shows."""
        segment_of = self._get_device_segments()
        on_line = [n for n in node_ids if n in segment_of]
        numbered = [n for n in on_line if n in self._addressed]
        if (
            self._on_park_device is not None
            and numbered
            and before()
            and imgui.menu_item(S.CONTEXT_PARK, "", False)[0]
        ):
            with self._one_undo_step():
                for node_id in numbered:
                    self._on_park_device(node_id)
        if self._on_unlink_device is None:
            return
        if (
            on_line
            and before()
            and imgui.menu_item(S.CONTEXT_UNLINK_LINE, "", False)[0]
        ):
            with self._one_undo_step():
                for node_id in on_line:
                    self._on_unlink_device(node_id)

    def _selected_node_ids(self) -> set[int]:
        """The devices selected in the tree: none while an area, a line or a segment is, which
        takes the highlight."""
        if self._get_selected_topology() is not None:
            return set()
        return set(self._get_selected_node_ids())

    def marked_with(self, node_id: int) -> tuple[int, ...]:
        """The devices an action on the device ``node_id`` takes: all marked ones the tree shows
        when it is one of several, else only itself."""
        if node_id in self._marked and len(self._marked) > 1:
            return self._marked
        return (node_id,)

    def _select_again(self, device: Device) -> None:
        """Show ``device``'s details, with what is marked unchanged: an element of another tree
        may have been selected after it."""
        if self._on_select_devices is not None:
            ids = self._selected_node_ids() | {device.node_id}
            self._on_select_devices(device, sorted(ids))
        else:
            self._on_select_device(device)

    def _select_element(self, kind: str, element_id: int) -> None:
        self._on_select_element(kind, element_id)

    def _handle_device_click(self, device: Device, ordered_ids: list[int]) -> None:
        """Selection: plain click = single, Ctrl = toggle, Shift = range (additive with
        Ctrl) from the device chosen last without Shift. Falls back to single-select when the
        multi-select callback is not wired."""
        if self._on_select_devices is None:
            self._on_select_device(device)
            return
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        shift = io.key_shift
        if shift:
            self._select_up_to(device, ordered_ids, add=ctrl)
        elif ctrl:
            self._toggle_device(device)
        elif len(self.marked_with(device.node_id)) > 1:
            # A press on one of several selected devices may start dragging them all: it
            # selects only this one when the button comes up without a drag.
            self._press_in_selection = device
        else:
            self._select_from(device, {device.node_id})

    def _select_from(self, device: Device, node_ids: set[int]) -> None:
        """Select ``node_ids`` and show ``device``, where the next range starts."""
        self._last_selected = device.node_id
        if self._on_select_devices is not None:
            self._on_select_devices(device, sorted(node_ids))

    def _toggle_device(self, device: Device) -> None:
        """Add ``device`` to the selection, or take it out."""
        self._select_from(device, self._selected_node_ids() ^ {device.node_id})

    def _select_up_to(
        self, device: Device, ordered_ids: list[int], *, add: bool = False
    ) -> None:
        """Select the range from the device chosen last without it to ``device``, in addition to
        what is selected with ``add``; without one shown, a click on ``device`` alone (or with
        Ctrl)."""
        if self._last_selected not in ordered_ids or device.node_id not in ordered_ids:
            if add:
                self._toggle_device(device)
            else:
                self._select_from(device, {device.node_id})
            return
        ends = (
            ordered_ids.index(self._last_selected),
            ordered_ids.index(device.node_id),
        )
        found = set(ordered_ids[min(ends) : max(ends) + 1])
        if add:
            found |= self._selected_node_ids()
        # The range starts at the same device until one is chosen without Shift.
        if self._on_select_devices is not None:
            self._on_select_devices(device, sorted(found))

    def _settle_press_in_selection(self) -> None:
        """A press on one of several selected devices: a drag takes them all along; released
        without one, only that device stays selected."""
        device = self._press_in_selection
        if device is None:
            return
        if imgui.is_mouse_dragging(imgui.MouseButton_.left):
            self._press_in_selection = None
        elif not imgui.is_mouse_down(imgui.MouseButton_.left):
            self._press_in_selection = None
            self._select_from(device, {device.node_id})

    def _render_device_context_menu(
        self, device: Device, path: str, ordered_ids: list[int]
    ) -> None:
        if context_menu(f"##dev_ctx_{device.node_id}"):
            # Its configuration; where it is and its address; reading, comparing and
            # unlinking; selecting several; then Copy / Cut / Paste and "Delete". On one of
            # several selected devices only what acts on all of them (pasting a configuration
            # into them, moving, parking and unlinking them, Copy / Cut / Paste and deleting
            # them) and what selects.
            dragged = self._dragged_devices(device)
            several = len(dragged.ids) > 1
            if not several and render_copy_name_path_items(device.name or "", path):
                imgui.separator()
            groups = MenuGroups()
            label = self._device_display_name(device)
            groups.show()
            if not several and imgui.menu_item(S.CONTEXT_DUPLICATE, "", False)[0]:
                self._config_dialog.open(device.node_id, label, "duplicate")
            if not several and imgui.menu_item(S.CONTEXT_COPY_CONFIG, "", False)[0]:
                self._on_copy_config(device.node_id)
            if imgui.menu_item(
                S.CONTEXT_PASTE_CONFIG,
                "",
                False,
                self._can_paste_config_cb(device.node_id),
            )[0]:
                self._config_dialog.open(device.node_id, label, "paste")
            if not several and self._get_parameter_reset is not None:
                render_reset_item(
                    device.node_id, self._get_parameter_reset, self._on_reset_parameters
                )
            groups.next()
            self._render_move_device_menu(device, groups.show, dragged.ids)
            if not several:
                render_copy_device_address_item(device.individual_address, groups.show)
            groups.next()
            if not several and self._on_device_info is not None and groups.show():
                render_read_device_item(
                    device.node_id,
                    bool(device.individual_address),
                    self._on_device_info,
                )
            if (
                not several
                and self._on_compare is not None
                and groups.show()
                and imgui.menu_item(S.CONTEXT_COMPARE_DEVICE, "", False)[0]
            ):
                self._on_compare(device.node_id)
            if (
                not several
                and self._on_show_links is not None
                and groups.show()
                and imgui.menu_item(S.CONTEXT_SHOW_IN_BUS_DIAGRAM, "", False)[0]
            ):
                self._on_show_links(device.node_id)
            if (
                not several
                and self._filter_table_dialog is not None
                and self._is_coupler(device.node_id)
                and groups.show()
                and imgui.menu_item(S.FILTER_TABLE_MENU, "", False)[0]
            ):
                self._filter_table_dialog.open(device.node_id)
            self._render_unlink_item(dragged.ids, groups.show)
            groups.next()
            if self._on_select_devices is not None and groups.show():
                render_selection_items(
                    selected=device.node_id in self._marked,
                    can_remove=len(self._marked) > 1,
                    can_extend=self._last_selected in ordered_ids,
                    toggle=lambda: self._toggle_device(device),
                    extend=lambda: self._select_up_to(device, ordered_ids),
                )
            # Devices pasted on a device go to its segment.
            segment = self._get_device_segments().get(device.node_id)
            self._render_clipboard_items(
                dragged,
                lambda c: (
                    PasteTarget("segment", segment)
                    if c.kind == "device" and segment is not None
                    else None
                ),
            )
            imgui.separator()
            if render_delete_item():
                self._ask_delete_devices(self._devices_of(dragged))
            imgui.end_popup()

    def _render_move_device_menu(
        self,
        device: TreeDevice,
        before: Callable[[], object],
        node_ids: tuple[int, ...] = (),
    ) -> None:
        """ "Move to" of a device, or of the devices ``node_ids`` (several selected, also on
        different lines; one undo step): every line (as its main segment) and sub-segment, the
        one they are on grayed out. A device keeps its address within its line and gets the
        lowest free one of another line. ``before`` runs right before it shows."""
        segment_of = self._get_device_segments()
        moved = node_ids or (device.node_id,)
        on = {segment_of.get(node_id) for node_id in moved}
        own = next(iter(on)) if len(on) == 1 else None
        targets: list[tuple[str, int]] = []
        for area in self._get_areas():
            for line in sorted(self._get_lines(area.id), key=lambda ln: ln.number):
                if line.main_segment_id is None:
                    continue
                label = (
                    self._format_area_label(area, line)
                    if line.number == 0
                    else self._format_line_label(area, line)
                )
                targets.append(
                    (f"{label}##mvdev{line.main_segment_id}", line.main_segment_id)
                )
                targets.extend(
                    (
                        f"  {self._format_segment_label(area, line, s)}##mvdev{s.id}",
                        s.id,
                    )
                    for s in line.segments
                )
        chosen = render_move_menu(
            targets, own if own is not None else -1, before=before
        )
        if chosen is None:
            return
        if len(moved) == 1:
            self._on_move_device_to_segment(
                cast(Device, device), Segment(chosen[0], "")
            )
            return
        with self._one_undo_step():
            for each in self._devices_of(Dragged("device", moved)):
                if segment_of.get(each.node_id) != chosen[0]:
                    self._on_move_device_to_segment(each, Segment(chosen[0], ""))

    def _delete_dialog_title(self) -> str:
        """ "Delete Device", or "Delete Devices" for several (one dialog id for both)."""
        several = len(self._delete_targets) > 1
        title = S.DEVICE_DELETE_TITLE_SEVERAL if several else S.DEVICE_DELETE_TITLE
        return f"{title}###topology_delete_devices"

    def _render_delete_device_popup(self) -> None:
        if begin_dialog(self._delete_dialog_title(), width=QUESTION_WIDTH):
            devices = self._delete_targets
            if not devices:
                imgui.close_current_popup()
                end_dialog()
                return
            if len(devices) == 1:
                text = S.DEVICE_DELETE_CONFIRM.format(
                    name=self._device_display_name(devices[0])
                )
            else:
                text = S.DEVICE_DELETE_CONFIRM_SEVERAL(len(devices)).format(
                    count=len(devices)
                )
            imgui.text_wrapped(text)
            self._render_loaded_keys(device.node_id for device in devices)
            clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
            if clicked == 0:
                # Several in one undo step.
                label = (
                    S.HISTORY_EV_REMOVE_DEVICES(len(devices)).format(count=len(devices))
                    if len(devices) > 1
                    else None
                )
                with self._one_undo_step(label):
                    for device in devices:
                        self._on_delete_device(device)
                self._delete_targets = []
                imgui.close_current_popup()
            elif clicked == 1:
                self._delete_targets = []
                imgui.close_current_popup()
            end_dialog()

    def _render_loaded_keys(self, node_ids: Iterable[int]) -> None:
        """The paragraph about the KNX Secure keys deleted with the devices ``node_ids``, if
        any."""
        if text := loaded_key_text(node_ids, self._get_loaded_key_ids()):
            imgui.spacing()
            imgui.text_wrapped(text)

    def _devices_in(self, segment_ids: Collection[int]) -> list[int]:
        """The ids of the devices on the segments ``segment_ids``."""
        segment_of = self._get_device_segments()
        return [node for node, segment in segment_of.items() if segment in segment_ids]

    def _delete_area(self, area: Area, main: Line | None) -> None:
        self._delete_or_ask(
            _DeleteElement(
                self._format_area_label(area, main),
                _segment_ids(*self._get_lines(area.id)),
                lambda: self._on_remove_area(area),
            )
        )

    def _delete_line(self, area: Area, line: Line) -> None:
        self._delete_or_ask(
            _DeleteElement(
                self._format_line_label(area, line),
                _segment_ids(line),
                lambda: self._on_remove_line(line),
            )
        )

    def _delete_segment(self, area: Area, line: Line, segment: Segment) -> None:
        self._delete_or_ask(
            _DeleteElement(
                self._format_segment_label(area, line, segment),
                frozenset({segment.id}),
                lambda: self._on_remove_segment(segment),
            )
        )

    def _delete_or_ask(self, element: _DeleteElement) -> None:
        """Delete ``element`` with its devices, after a question when one of them holds a KNX
        Secure key of the project."""
        loaded = self._get_loaded_key_ids()
        if not loaded_key_text(self._devices_in(element.segment_ids), loaded):
            element.delete()
            return
        self._delete_element = element
        self._open_delete_element_popup = True

    @staticmethod
    def _delete_element_title() -> str:
        return f"{S.CONTEXT_DELETE}###topology_delete_element"

    def _render_delete_element_popup(self) -> None:
        if not begin_dialog(self._delete_element_title(), width=QUESTION_WIDTH):
            return
        element = self._delete_element
        if element is not None:
            imgui.text_wrapped(S.TOPOLOGY_DELETE_CONFIRM.format(name=element.name))
            self._render_loaded_keys(self._devices_in(element.segment_ids))
        clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
        if clicked == 0 and element is not None:
            element.delete()
        if clicked is not None:
            self._delete_element = None
            imgui.close_current_popup()
        end_dialog()

    def _device_display_name(self, device: TreeDevice) -> str:
        """Human label for dialogs: name, else product/app name, prefixed with the address."""
        return device_label(device)

    def _filter_line(self, area: Area, row: _LineRows, words: Words) -> _LineRows:
        """What the filter leaves of a line: the matching devices and the segments with one. The
        names and descriptions of the area, the line and the segment count for what is in them;
        an element that has every word with those above it shows everything in it."""

        def matching(devices: list[TreeDevice], left: Words) -> list[TreeDevice]:
            if not left:
                return devices
            return [device for device in devices if self._device_matches(device, left)]

        left = _missing(area, words)
        # The tree shows the area's name and description on its main line, never the line's own.
        if row.line.number != 0:
            left = _missing(row.line, left)
        segments: list[tuple[Segment, list[TreeDevice]]] = []
        for segment, devices in row.segments:
            in_segment = _missing(segment, left)
            kept = matching(devices, in_segment)
            if not in_segment or kept:
                segments.append((segment, kept))
        main = matching(row.main, left)
        return _LineRows(row.line, segments, main, bool(not left or segments or main))

    def _device_matches(self, device: TreeDevice, words: Words) -> bool:
        """Whether every one of ``words`` is in the device's name, product, order number,
        manufacturer, address, description or application."""
        app = None if isinstance(device, UnloadedDevice) else device.app
        texts = (
            device.name or "",
            device.product_name or "",
            device.individual_address or "",
            device.description or "",
            getattr(app, "name", None) or "",
            *self._product_texts.get(device.node_id, ()),
        )
        return has_words(words, search_text(texts))

    def _device_text(self, device: TreeDevice) -> str:
        # Imported devices are often unnamed; fall back to the product/application name. One on
        # a line without a device number shows its line's address ("1.5.-").
        line = self._line_text.get(device.node_id)
        if not device.individual_address and line is not None:
            return f"{line}.-  {device.display_name or '?'}"
        return device_label(device)

    def _device_label(self, device: TreeDevice) -> str:
        return f"{self._device_text(device)}##dev{device.node_id}"

    def _row_label(self, device: TreeDevice) -> str:
        """What the device's row shows: its label, with its description before its name when the
        setting says so. Everything else that names the device takes :meth:`_device_label`."""
        if not self._description_first():
            return self._device_label(device)
        address = device.individual_address
        line = self._line_text.get(device.node_id)
        if not address and line is not None:
            address = f"{line}.-"
        return described_row_label(
            address or "",
            device.description,
            device.display_name or "?",
            f"dev{device.node_id}",
        )

    @staticmethod
    def _format_area_label(area: Area, main: Line | None) -> str:
        """An area as its main line: "1.0 Name"; one without a name is called after its medium
        ("0.0 IP backbone line", "1.0 TP main line")."""
        name = area.name
        if not name:
            medium = medium_name(main.medium_type) if main is not None else ""
            text = M.BACKBONE_LINE_NAME if area.number == 0 else M.MAIN_LINE_NAME
            name = text.format(medium=medium).strip()
        return f"{area.number}.0 {name}"

    @staticmethod
    def _format_line_label(area: Area, line: Line) -> str:
        """A line as "1.1 Name"; one without a name is called after its medium ("1.1 TP
        line")."""
        name = line.name or M.LINE_NAME.format(medium=medium_name(line.medium_type))
        return f"{area.number}.{line.number} {name}"

    @staticmethod
    def _format_segment_label(area: Area, line: Line, segment: Segment) -> str:
        name = segment_display_name(segment.name, segment.medium_type)
        return f"{area.number}.{line.number} {name}"

    @staticmethod
    def _area_plain_name(area: Area, main: Line | None) -> str:
        """An area's name without the "1.0" prefix (its medium-based default when unnamed)."""
        name = area.name
        if not name:
            medium = medium_name(main.medium_type) if main is not None else ""
            text = M.BACKBONE_LINE_NAME if area.number == 0 else M.MAIN_LINE_NAME
            name = text.format(medium=medium).strip()
        return name

    @staticmethod
    def _line_plain_name(line: Line) -> str:
        return line.name or M.LINE_NAME.format(medium=medium_name(line.medium_type))

    @staticmethod
    def _join_path(*parts: str) -> str:
        """The non-empty ``parts`` joined with "/" (a tree path)."""
        return "/".join(part for part in parts if part)

    def _render_area_context_menu(
        self, area: Area, lines: list[Line], main: Line | None
    ) -> None:
        if context_menu(f"##area_ctx_{area.id}"):
            name = self._area_plain_name(area, main)
            if render_copy_name_path_items(name, name):
                imgui.separator()
            if imgui.begin_menu(S.SPACES_ADD_MENU):
                self._render_add_items(area, lines, main)
                if main is not None:
                    self._render_add_devices_item(main.main_segment_id)
                imgui.end_menu()
            if main is not None:
                self._render_clipboard_items(
                    None,
                    lambda c: self._line_copy_target(area, main, c, area_node=True),
                )
            imgui.separator()
            self._branches.render_menu_items()
            imgui.separator()
            if render_delete_item():
                self._delete_area(area, main)
            imgui.end_popup()

    def _render_line_context_menu(self, area: Area, line: Line, path: str) -> None:
        if context_menu(f"##line_ctx_{line.id}"):
            if render_copy_name_path_items(self._line_plain_name(line), path):
                imgui.separator()
            if imgui.begin_menu(S.SPACES_ADD_MENU):
                if add_menu_item(S.TOPOLOGY_ADD_SEGMENTS, _no_segment(line)):
                    self._start_add_segments(area, line)
                self._render_add_devices_item(line.main_segment_id)
                imgui.end_menu()
            self._render_move_line_menu(area, line)
            # The backbone or main line of an area cannot be copied.
            self._render_clipboard_items(
                Dragged("line", (line.id,)) if line.number != 0 else None,
                lambda c: self._line_copy_target(area, line, c),
            )
            imgui.separator()
            self._branches.render_menu_items()
            imgui.separator()
            if render_delete_item():
                self._delete_line(area, line)
            imgui.end_popup()

    def _render_add_devices_item(self, segment_id: int | None) -> None:
        """ "Devices…" of an "Add" submenu: the catalog, adding devices to the segment
        ``segment_id`` (None: where the catalog puts them)."""
        if (
            self._on_add_devices is not None
            and imgui.menu_item(S.SPACES_ADD_DEVICES, "", False)[0]
        ):
            self._on_add_devices(segment_id)

    def _render_move_line_menu(self, area: Area, line: Line) -> None:
        """ "Move to" of a sub line: every area (by its main line), its own grayed out. It
        keeps its number when free there, else gets the lowest free one."""
        targets: list[tuple[str, int]] = []
        for target in self._get_areas():
            main = next(
                (ln for ln in self._get_lines(target.id) if ln.number == 0), None
            )
            label = self._format_area_label(target, main)
            targets.append((f"{label}##mvline{line.id}_{target.id}", target.id))
        chosen = render_move_menu(targets, area.id)
        if chosen is not None:
            self._on_move_line(line.id, chosen[0])

    def _render_move_segment_menu(self, segment: Segment, line: Line) -> None:
        """ "Move to" of a sub-segment: every line (main lines by their area), its own grayed
        out. It gets the line's lowest free segment number."""
        targets: list[tuple[str, int]] = []
        for area in self._get_areas():
            for target in sorted(self._get_lines(area.id), key=lambda ln: ln.number):
                label = (
                    self._format_area_label(area, target)
                    if target.number == 0
                    else self._format_line_label(area, target)
                )
                targets.append((f"{label}##mvseg{segment.id}_{target.id}", target.id))
        chosen = render_move_menu(targets, line.id)
        if chosen is not None:
            self._on_move_segment(segment.id, chosen[0])

    def _render_add_items(
        self, area: Area, lines: list[Line], main: Line | None
    ) -> None:
        """The items of an area's "Add" submenu: areas (of the backbone), lines of the area and
        segments of its main line."""
        if area.number == 0 and add_menu_item(
            S.TOPOLOGY_ADD_AREAS, no_room(_MAX_AREAS - len(self._get_areas()))
        ):
            self._start_add_areas()
        if add_menu_item(S.TOPOLOGY_ADD_LINES, no_room(MAX_LINES - len(lines))):
            self._start_add_lines(area, lines, main)
        if main is not None and add_menu_item(
            S.TOPOLOGY_ADD_SEGMENTS, _no_segment(main)
        ):
            self._start_add_segments(area, main)

    def _start(
        self,
        on_add: Callable[[AddRequest], None],
        choice: AddChoice,
        open_dialog: Callable[[], bool],
    ) -> None:
        start_add(open_dialog, on_add, self._notify, choice)

    @staticmethod
    def _medium_choice(media: list[str], default: str) -> AddChoice:
        """The Medium column of the media offered, ``default`` chosen (else the first)."""
        return AddChoice(
            S.MEDIUM,
            [(medium, medium_name(medium)) for medium in media],
            default if default in media else media[0],
        )

    def _start_add_areas(self) -> None:
        areas = self._get_areas()
        used = {a.number for a in areas}
        free = next((n for n in range(1, 16) if n not in used), 1)
        media = self._get_new_line_media(free, 0) or [MEDIUM_TP]
        choice = self._medium_choice(media, MEDIUM_TP)
        target = M.PANEL_TOPOLOGY
        self._start(
            lambda request: self._add_areas(request, target),
            choice,
            lambda: self._adder.open(
                S.TOPOLOGY_TITLE_AREAS,
                target,
                lambda request: self._add_areas(request, target),
                # An area without a name shows as its main line ("TP main line").
                default_name=lambda row: M.MAIN_LINE_NAME.format(
                    medium=medium_name(row.choice)
                ),
                choice=choice,
                numbered=True,
                start_range=(1, 15),
                has_room=lambda request: numbers_fit(
                    request, _numbers(request, self._get_areas())
                ),
                limit=_MAX_AREAS - len(areas),
            ),
        )

    def _add_areas(self, request: AddRequest, target: str) -> None:
        pool = _numbers(request, self._get_areas())

        def add(row: AddRow) -> str | None:
            number = pool.take()
            if number is None:
                return M.ADD_LIMIT_REACHED
            return self._on_create_area(number, row.name.strip(), row.choice)

        self._add_rows(request, M.HISTORY_EV_ADDED_AREAS, target, add)

    def _start_add_lines(
        self, area: Area, lines: list[Line], main: Line | None
    ) -> None:
        used = {ln.number for ln in lines}
        free = next((n for n in range(1, 16) if n not in used), 1)
        media = self._get_new_line_media(area.number, free)
        target = self._format_area_label(area, main)
        if not media:
            self._notify(S.ADD_NO_LINE_MEDIUM.format(area=target))
            return
        default = main.medium_type if main is not None else MEDIUM_TP
        if default == MEDIUM_IP or area.number == 0:
            default = MEDIUM_TP
        choice = self._medium_choice(media, default)
        self._start(
            lambda request: self._add_lines(request, area, target),
            choice,
            lambda: self._adder.open(
                S.TOPOLOGY_TITLE_LINES,
                target,
                lambda request: self._add_lines(request, area, target),
                # One without a name shows after its medium ("TP line").
                default_name=lambda row: M.LINE_NAME.format(
                    medium=medium_name(row.choice)
                ),
                choice=choice,
                numbered=True,
                start_range=(1, 15),
                has_room=lambda request: numbers_fit(
                    request, _numbers(request, self._get_lines(area.id))
                ),
                limit=MAX_LINES - len(lines),
            ),
        )

    def _add_lines(self, request: AddRequest, area: Area, target: str) -> None:
        with self._reading() as real:
            deleted = real and all(each.id != area.id for each in self._get_areas())
        if deleted:
            self._notify(M.ELEMENT_DELETED)
            return
        pool = _numbers(request, self._get_lines(area.id))

        def add(row: AddRow) -> str | None:
            number = pool.take()
            if number is None:
                return M.ADD_LIMIT_REACHED
            return self._on_create_line(area.id, number, row.name.strip(), row.choice)

        self._add_rows(request, M.HISTORY_EV_ADDED_LINES, target, add)

    def _start_add_segments(self, area: Area, line: Line) -> None:
        media = list(sub_segment_media(line.medium_type))
        if not media:
            return
        default = line.medium_type
        if default == MEDIUM_IP or area.number == 0:
            default = MEDIUM_TP
        choice = self._medium_choice(media, default)
        target = (
            self._format_area_label(area, line)
            if line.number == 0
            else self._format_line_label(area, line)
        )
        self._start(
            lambda request: self._add_segments(request, line, target),
            choice,
            lambda: self._adder.open(
                S.TOPOLOGY_TITLE_SEGMENTS,
                target,
                lambda request: self._add_segments(request, line, target),
                # One without a name shows after its medium ("TP segment").
                default_name=lambda row: segment_display_name("", row.choice),
                choice=choice,
                limit=_segment_room(line),
            ),
        )

    def _add_segments(self, request: AddRequest, line: Line, target: str) -> None:
        with self._reading() as real:
            deleted = real and line.id not in self._area_of_lines()
        if deleted:
            self._notify(M.ELEMENT_DELETED)
            return
        self._add_rows(
            request,
            M.HISTORY_EV_ADDED_SEGMENTS,
            target,
            lambda row: self._on_add_segment(line, row.name.strip(), row.choice),
        )

    def _add_rows(
        self,
        request: AddRequest,
        several: Callable[[int], str],
        target: str,
        add: Callable[[AddRow], str | None],
    ) -> None:
        add_rows(request, several, target, add, self._one_undo_step, self._notify)

    def _device_lines(
        self,
        devices: list[TreeDevice],
        areas: list[Area],
        area_lines: dict[int, list[Line]],
        segment_of: dict[int, int],
    ) -> tuple[dict[int, dict[int, list[TreeDevice]]], list[TreeDevice]]:
        """The devices by area and line number, and those on no line ("Unassigned"). A device
        is on the line of its segment, else (its segment not known) on the line its individual
        address names; one on neither is on no line."""
        lines_of: dict[int, set[int]] = {}
        place: dict[int, tuple[int, int]] = {}
        for area in areas:
            for line in area_lines[area.id]:
                lines_of.setdefault(area.number, set()).add(line.number)
                for segment_id in (
                    line.main_segment_id,
                    *(s.id for s in line.segments),
                ):
                    if segment_id is not None:
                        place[segment_id] = (area.number, line.number)
        tree: dict[int, dict[int, list[TreeDevice]]] = {}
        unassigned: list[TreeDevice] = []
        self._line_text = {}
        self._addressed = {d.node_id for d in devices if d.individual_address}
        for device in devices:
            where = place.get(segment_of.get(device.node_id, -1))
            if where is not None:
                self._line_text[device.node_id] = f"{where[0]}.{where[1]}"
            if where is None:
                where = _line_of_address(device.individual_address)
                if where is not None and where[1] not in lines_of.get(where[0], set()):
                    where = None
            if where is None:
                unassigned.append(device)
                continue
            tree.setdefault(where[0], {}).setdefault(where[1], []).append(device)
        return tree, unassigned

    def _render_device_drag_source(self, device: Device) -> None:
        """A device is dragged, together with the other selected ones when it is selected."""
        dragged = self._dragged_devices(device)
        text = device.display_name
        if len(dragged.ids) > 1:
            text = M.DRAG_DEVICES(len(dragged.ids)).format(count=len(dragged.ids))
        drag_source(dragged, text)

    def _dragged_devices(self, device: Device) -> Dragged:
        """The device, or all selected devices when it is one of several selected."""
        return Dragged("device", tuple(sorted(self.marked_with(device.node_id))))

    def _line_copy_target(
        self, area: Area, line: Line, copied: Dragged, *, area_node: bool = False
    ) -> PasteTarget | None:
        """Where copies of ``copied`` go when pasted on the line: devices onto its main
        segment, segments onto the line, sub lines into the area when it is the area's node
        (a main line is not copied); None for anything else."""
        if self._paste_dialog is None:
            return None
        if copied.kind == "device" and line.main_segment_id is not None:
            return PasteTarget("segment", line.main_segment_id)
        if copied.kind == "segment":
            return PasteTarget("line", line.id)
        if (
            copied.kind == "line"
            and area_node
            and self._main_lines().isdisjoint(copied.ids)
        ):
            return PasteTarget("area", area.id)
        return None

    def _render_clipboard_items(
        self,
        copied: Dragged | None,
        target_for: Callable[[Dragged], PasteTarget | None],
    ) -> None:
        """ "Copy" and "Cut" of ``copied`` (None: none), "Paste" and "Paste Special…" in a
        context menu, with a separator above."""
        if self._paste_dialog is None:
            return
        imgui.separator()
        if copied is not None:
            self._paste_dialog.render_copy_item(copied)
        self._paste_dialog.render_paste_items(target_for)

    def _render_line_drop_target(
        self, area: Area, line: Line, *, area_node: bool = False
    ) -> None:
        """A line as a place to drop on: devices go onto its main segment, sub-segments onto the
        line; an area's node (its main line) also takes the lines of other areas."""

        def accepts(dragged: Dragged) -> bool:
            if dragged.kind == "segment":
                line_of = self._line_of_segments()
                return any(line_of.get(ident) != line.id for ident in dragged.ids)
            if dragged.kind == "line":
                area_of = self._area_of_lines()
                return area_node and any(
                    area_of.get(ident) != area.id for ident in dragged.ids
                )
            return False

        def copy_target(dragged: Dragged) -> PasteTarget | None:
            return self._line_copy_target(area, line, dragged, area_node=area_node)

        def move(device: Device) -> None:
            # From a sub-segment of the line onto its main segment: a new address on the same
            # line would leave the device where it is.
            main = line.main_segment_id
            segment = self._get_device_segments().get(device.node_id)
            if main is not None and segment in {s.id for s in line.segments}:
                self._on_move_device_to_segment(device, Segment(main, ""))
            else:
                self._on_move_device(device, area.number, line.number)

        self._drop_devices(
            line.main_segment_id,
            move,
            accepts,
            lambda dragged, ident: (
                self._on_move_segment(ident, line.id)
                if dragged.kind == "segment"
                else self._on_move_line(ident, area.id)
            ),
            copy_target,
        )

    def _main_lines(self) -> set[int]:
        """The ids of the areas' main lines."""
        return {
            line.id
            for area in self._get_areas()
            for line in self._get_lines(area.id)
            if line.number == 0
        }

    def _line_of_segments(self) -> dict[int, int]:
        """The line of each sub-segment, by segment id."""
        return {
            segment.id: line.id
            for area in self._get_areas()
            for line in self._get_lines(area.id)
            for segment in line.segments
        }

    def _area_of_lines(self) -> dict[int, int]:
        """The area of each line, by line id."""
        return {
            line.id: area.id
            for area in self._get_areas()
            for line in self._get_lines(area.id)
        }

    def _drop_devices(
        self,
        segment_id: int | None,
        move: Callable[[Device], None],
        accepts_other: Callable[[Dragged], bool] = lambda _d: False,
        move_other: Callable[[Dragged, int], None] = lambda _d, _i: None,
        copy_other: Callable[[Dragged], PasteTarget | None] = lambda _d: None,
    ) -> None:
        """The line or segment just drawn (``segment_id``) as a place to drop devices on, from
        this tree or the Buildings tree; they move there as with "Move to", or are copied there
        with Ctrl held. ``accepts_other`` and ``move_other`` take other dragged elements (lines,
        segments) there, ``copy_other`` names where their copies go (None: not here)."""
        segment_of = self._get_device_segments()

        def accepts(dragged: Dragged) -> bool:
            if dragged.kind != "device":
                return accepts_other(dragged)
            return any(segment_of.get(ident) != segment_id for ident in dragged.ids)

        def copy_target(dragged: Dragged) -> PasteTarget | None:
            if self._paste_dialog is None:
                return None
            if dragged.kind == "device":
                return (
                    PasteTarget("segment", segment_id)
                    if segment_id is not None
                    else None
                )
            return copy_other(dragged)

        drop = drop_target(accepts, lambda dragged: copy_target(dragged) is not None)
        if drop is None:
            return
        if drop.copy:
            target = copy_target(drop.dragged)
            assert self._paste_dialog is not None and target is not None
            self._paste_dialog.open(drop.dragged.kind, list(drop.dragged.ids), target)
            return
        with self._one_undo_step():
            if drop.dragged.kind != "device":
                for ident in drop.dragged.ids:
                    move_other(drop.dragged, ident)
                return
            devices = {d.node_id: d for d in self._get_devices()}
            for ident in drop.dragged.ids:
                device = devices.get(ident)
                if device is not None and segment_of.get(ident) != segment_id:
                    move(device)


def render_read_device_item(
    node_id: int, enabled: bool, on_read: Callable[[int], None]
) -> None:
    """The "Read from device" entry of a device's context menu (the menu draws the separators
    around its group)."""
    if imgui.menu_item(S.BTN_READ_DEVICE_INFO, "", False, enabled)[0]:
        on_read(node_id)
