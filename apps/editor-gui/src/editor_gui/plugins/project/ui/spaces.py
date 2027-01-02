"""Buildings view: the imported location tree (building -> floor -> room -> ...) with the
devices placed in each space and the functions assigned to it."""

from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.loaded_key_text import loaded_key_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.add_dialog import (
    AddChoice,
    AddDialog,
    AddRequest,
    AddRow,
    UndoStep,
    add_menu_item,
    no_undo_step,
    one_row,
    start_add,
)
from editor_gui.plugins.project.ui.assign_devices import AssignDevicesDialog
from editor_gui.plugins.project.ui.building_search import BuildingSearch, Found
from editor_gui.plugins.project.ui.config_dialog import DeviceConfigDialog
from editor_gui.plugins.project.ui.function_suggestions import FunctionSuggestions
from editor_gui.plugins.project.ui.group_addresses import (
    add_group_addresses,
    address_groups,
    chosen_start_range,
    fit_from_start,
    group_choice,
    group_text,
)
from editor_gui.plugins.project.ui.light_from_objects import LightFromObjects
from editor_gui.plugins.project.ui.move_menu import render_move_menu
from editor_gui.plugins.project.ui.parameter_reset import render_reset_item
from editor_gui.plugins.project.ui.paste_special import (
    MenuGroups,
    PasteSpecialDialog,
    ShortcutRow,
    handle_row_keys,
    no_paste,
    render_copy_device_address_item,
    render_copy_group_address_item,
    render_copy_name_path_items,
    render_delete_item,
)
from editor_gui.plugins.project.ui.selection_items import render_selection_items
from editor_gui.plugins.project.ui.topology import render_read_device_item
from editor_gui.plugins.project.ui.tree_branches import Branches, TreeBranches
from editor_gui.plugins.project.ui.tree_drag import (
    Dragged,
    drag_source,
    dragged_ids,
    drop_target,
)
from editor_gui.plugins.project.ui.tree_rows import TreeRows
from editor_gui.widgets.combo import combo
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
from editor_gui.widgets.dpi import px_vec2
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.project_session import (
    GetSession,
    Reading,
    SessionWatch,
    never_busy,
    one_session,
)
from editor_gui.widgets.tree import (
    begin_tree_area,
    context_menu,
    ctrl_space_here,
    keyboard_moved_here,
    leaf_rows,
    node_label,
    row_chosen,
    row_out_of_view,
    row_selectable,
    tree_node,
)
from xknxeditor.app.plugins.project.element_status import usage_label, usage_options
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.space_text import (
    DEFAULT_FUNCTION_TYPE,
    add_item_text,
    add_title,
    default_function_name,
    default_name,
    function_label,
    function_link_text,
    function_roles_of,
    function_text,
    function_type_presets,
    space_label,
    trade_label,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.space_rules import ROOM, child_types, holds_devices

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import BuildingsView, ParameterReset
    from xknxeditor.proj.core.service import (
        FunctionGroupAddressInfo,
        FunctionInfo,
        GroupRangeInfo,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
    )


# The row of a device: its id, and the space or the trade it is shown in.
_Place = tuple[int, int | None, int | None]


def _join_path(*parts: str) -> str:
    """The non-empty ``parts`` joined with "/" (a tree path)."""
    return "/".join(part for part in parts if part)


# The type the "Add" dialog adds when it adds trades.
_TRADE = "Trade"


# Dialog ids: the translated title plus a stable per-target id (open_popup and begin_dialog
# must be passed the same string).
def _parent_id(
    tree: "Sequence[SpaceInfo] | Sequence[TradeInfo]", node_id: int
) -> int | None:
    """The id of the node ``node_id`` is below in ``tree`` (spaces or trades); None at the top
    level (or when it is not in the tree)."""

    def walk(
        nodes: "Sequence[SpaceInfo] | Sequence[TradeInfo]", parent: int | None
    ) -> int | None:
        for node in nodes:
            if node.id == node_id:
                return parent
            found = walk(node.children, node.id)
            if found is not None:
                return found
        return None

    return walk(tree, None)


def _find_node(tree: "Sequence[SpaceInfo] | Sequence[TradeInfo]", node_id: int) -> Any:
    """The space or trade ``node_id`` in ``tree``, None when it is not there."""
    for node in tree:
        if node.id == node_id:
            return node
        found = _find_node(node.children, node_id)
        if found is not None:
            return found
    return None


def _with_depth(
    spaces: "Sequence[SpaceInfo]", depth: int
) -> "Iterator[tuple[SpaceInfo, int]]":
    """Every space of ``spaces`` and below them with its depth, in tree order. Not a function
    nested in its caller: one calling itself is a reference cycle, and this runs in every frame
    (see xknxeditor.prod.gc_pause)."""
    for space in spaces:
        yield space, depth
        yield from _with_depth(space.children, depth + 1)


def _trade_devices_dialog(trade_id: int) -> str:
    return f"{S.TRADES_ADD_DEVICES_TITLE}###tradedev{trade_id}"


def _delete_space_dialog(space_id: int) -> str:
    return f"{S.SPACES_DELETE_TITLE}###delspace{space_id}"


def _role_options(function_type: str) -> list[tuple[str, str]]:
    """What a group address linked with a function of this type can be for: "Automatic" (""),
    then the roles of the type (value, name)."""
    return [("", S.SPACES_FN_ROLE_AUTOMATIC), *function_roles_of(function_type)]


def _link_function_dialog(function_id: int) -> str:
    return f"{S.SPACES_FN_LINK_TITLE}###linkfn{function_id}"


class SpacesPanel:
    def __init__(
        self,
        get_buildings_view: "Callable[[], BuildingsView]",
        on_select_device_id: Callable[[int], None],
        take_requested: Callable[[], tuple[str, int] | None] = lambda: None,
        on_create_function: Callable[[int, str, str], object] | None = None,
        on_remove_function: Callable[[int], None] | None = None,
        on_move_function: Callable[[int, int], None] | None = None,
        on_set_function_type: Callable[[int, str], None] | None = None,
        on_add_function_ga: Callable[[int, int, str], object] | None = None,
        on_remove_function_ga: Callable[[int], None] | None = None,
        on_set_function_ga_role: Callable[[int, str], None] | None = None,
        get_ga_range_tree: Callable[[], list[Any]] | None = None,
        on_create_space: Callable[[int | None, str, str, str], object] | None = None,
        get_selected_space_id: Callable[[], int | None] | None = None,
        on_select_space: Callable[[int], None] | None = None,
        on_move_space: Callable[[int, int | None], str | None] | None = None,
        on_remove_space: Callable[[int], None] | None = None,
        on_set_device_space: Callable[[int, int | None], str | None] | None = None,
        on_assign_devices: Callable[[Sequence[int], int], str | None] | None = None,
        on_copy_config: Callable[[int], None] | None = None,
        get_parameter_reset: "Callable[[int], ParameterReset] | None" = None,
        on_reset_parameters: Callable[[int], None] = lambda _n: None,
        on_paste_config: Callable[[int, bool, bool, bool], None] | None = None,
        on_duplicate_config: Callable[[int, bool, bool, bool], None] | None = None,
        can_paste_config: Callable[[int], bool] | None = None,
        count_paste_targets: Callable[[int], int] | None = None,
        on_device_info: Callable[[int], None] | None = None,
        on_compare: Callable[[int], None] | None = None,
        on_show_links: Callable[[int], None] | None = None,
        on_select_element: Callable[[str, int], None] = lambda _k, _i: None,
        get_selected_node_id: Callable[[], int | None] | None = None,
        on_select_devices: Callable[[int, list[int]], None] | None = None,
        get_selected_node_ids: Callable[[], Collection[int]] = tuple,
        can_select_device: Callable[[int], bool] = lambda _n: True,
        on_create_trade: Callable[[int | None, str], object] | None = None,
        on_move_trade: Callable[[int, int | None], None] | None = None,
        on_remove_trade: Callable[[int], None] | None = None,
        on_add_trade_device: Callable[[int, int], None] | None = None,
        on_remove_trade_device: Callable[[int, int], None] | None = None,
        get_space_devices: "Callable[[], list[SpaceDeviceInfo]]" = list,
        get_app_version: Callable[[int], str] = lambda _n: "",
        notify: Callable[[str], None] = lambda _t: None,
        one_undo_step: UndoStep = no_undo_step,
        paste_dialog: PasteSpecialDialog | None = None,
        on_delete_device: Callable[[int], None] | None = None,
        get_parked_address: Callable[[int], str] = lambda _n: "",
        group_style: Callable[[], GroupAddressStyle] = (
            lambda: GroupAddressStyle.THREE_LEVEL
        ),
        on_create_ga_in: Callable[[int, int, str], int | None] | None = None,
        get_selected_element: Callable[[], tuple[str, int] | None] = lambda: None,
        on_add_devices: Callable[[int], None] | None = None,
        why_no_pasted_links: Callable[[], str] = lambda: "",
        get_session: GetSession = one_session,
        reading: Reading = never_busy,
        get_loaded_key_ids: Callable[[], Collection[int]] = tuple,
        suggestions: FunctionSuggestions | None = None,
        light: LightFromObjects | None = None,
        on_show_group_address: Callable[[int], None] | None = None,
        description_first: Callable[[], bool] = lambda: False,
        branches: TreeBranches | None = None,
    ) -> None:
        """``on_add_devices`` opens the catalog to add new devices into a space (by id);
        ``notify`` shows the reason an edit was refused; ``one_undo_step`` makes the edits of
        one drop one undo step; ``paste_dialog`` asks how to copy what is dropped with Ctrl
        held (no copies without it); ``on_delete_device`` deletes a device (by id) from the
        project, after the user confirmed it; ``get_parked_address`` gives "1.5.-" for a device
        on a line without a device number. ``on_create_ga_in`` creates a group address (group
        id, address, name) for a function's "Add Group Addresses…", giving its id and raising
        ``ValueError`` when it does not fit there; ``get_selected_element`` is the element
        selected in any tree (kind, id). ``why_no_pasted_links`` tells why a configuration is
        pasted without its links ("": with them). In another ``get_session`` nothing of the
        project before stays selected. ``get_loaded_key_ids`` gives the devices (ids) that hold a
        KNX Secure key of the project, which the question before deleting one mentions.
        ``suggestions`` is the dialog of "Suggest Functions…", ``light`` that of "Function from
        Group Objects…". ``take_requested`` gives, once, the
        building part ("space"), function or trade another view asked to show here (kind, id).
        ``on_show_group_address`` shows a group address (by id) in the Group Addresses tree.
        ``description_first``: whether a device's row shows its description before its name.
        ``on_select_devices`` selects several devices (the one whose details show, and all),
        ``get_selected_node_ids`` gives them (without it a click always selects one);
        ``can_select_device``: whether a device (by id) can be one of them, as one without its
        product data cannot."""
        self._description_first = description_first
        self._on_show_group_address = on_show_group_address
        self._take_requested = take_requested
        # What was asked for, until it is drawn: scrolled to, with the building parts it is in
        # opened.
        self._reveal: tuple[str, int] | None = None
        self._reveal_in: set[int] = set()
        self._suggestions = suggestions
        self._light = light
        self._session = SessionWatch(get_session)
        self._reading = reading
        # Whether ``_frame`` is the project's data, not the placeholder of a busy project.
        self._frame_is_real = True
        self._get_parked_address = get_parked_address
        self._group_style = group_style
        self._on_create_ga_in = on_create_ga_in
        self._get_selected_element = get_selected_element
        self._on_add_devices = on_add_devices
        # Where the device selected in this tree was clicked, as it can also be in trades. The
        # keyboard acts on that row.
        self._device_place: _Place | None = None
        self._on_select_devices = on_select_devices
        self._get_selected_node_ids = get_selected_node_ids
        self._can_select_device = can_select_device
        # The row chosen last without Shift, where a Shift range starts.
        self._range_start: _Place | None = None
        # The device rows shown, in tree order: in this frame so far, and in the last one.
        self._drawn_places: list[_Place] = []
        self._places: list[_Place] = []
        # The devices highlighted in this frame, and those of them the filter lets through (also
        # in closed branches): what an action on one of several takes.
        self._selected_ids: set[int] = set()
        self._marked: tuple[int, ...] = ()
        # The group address link (of a function) selected in this tree.
        self._selected_link: int | None = None
        self._one_undo_step = one_undo_step
        self._paste_dialog = paste_dialog
        self._on_delete_device = on_delete_device
        self._get_loaded_key_ids = get_loaded_key_ids
        # The devices the "Delete Device" confirmation asks about: their ids and names.
        self._delete_targets: list[tuple[int, str]] = []
        self._open_delete_device = False
        self._on_create_trade = on_create_trade
        self._on_move_trade = on_move_trade
        self._on_remove_trade = on_remove_trade
        self._on_add_trade_device = on_add_trade_device
        self._on_remove_trade_device = on_remove_trade_device
        self._get_space_devices = get_space_devices
        self._get_app_version = get_app_version
        self._notify = notify
        # The trade selected in this tree (highlighted), until a space, function or device is.
        self._selected_trade: int | None = None
        # The "Add …" dialog of building parts and trades.
        self._adder = AddDialog("buildings")
        # The selected row as Ctrl+C/X/V take it, found each frame.
        self._shortcut_row: ShortcutRow | None = None
        self._rows = TreeRows()
        self._trade_device_filter = ""
        # Selecting a function (its comment shows in the Comment tab).
        self._on_select_element = on_select_element
        # The function selected in this tree: highlighted instead of the space until a space or a
        # device is selected here.
        self._selected_function: int | None = None
        self._get_buildings_view = get_buildings_view
        self._frame: BuildingsView | None = None
        self._on_select_device_id = on_select_device_id
        self._on_create_function = on_create_function
        self._on_remove_function = on_remove_function
        self._on_move_function = on_move_function
        self._on_set_function_type = on_set_function_type
        self._on_add_function_ga = on_add_function_ga
        self._on_set_function_ga_role = on_set_function_ga_role
        self._on_remove_function_ga = on_remove_function_ga
        self._get_ga_range_tree = get_ga_range_tree
        self._on_create_space = on_create_space
        self._get_selected_space_id = get_selected_space_id
        self._on_select_space = on_select_space
        self._on_move_space = on_move_space
        self._on_remove_space = on_remove_space
        self._on_set_device_space = on_set_device_space
        self._on_copy_config = on_copy_config
        self._get_parameter_reset = get_parameter_reset
        self._on_reset_parameters = on_reset_parameters
        self._can_paste_config_cb = can_paste_config
        self._on_device_info = on_device_info
        self._on_compare = on_compare
        # "Show in Bus Diagram": a device (by id) in the Bus Diagram's Links view.
        self._on_show_links = on_show_links
        # Node id of the globally selected device, so this tree highlights the matching leaf.
        self._get_selected_node_id = get_selected_node_id
        self._config_dialog = DeviceConfigDialog(
            "spaces",
            on_paste_config or (lambda _n, _p, _l, _o: None),
            on_duplicate_config or (lambda _n, _p, _l, _o: None),
            count_paste_targets or (lambda _n: 1),
            why_no_pasted_links,
        )
        self._filter_text: str = ""
        # Which branches are open, also after a restart.
        self._branches = branches or TreeBranches("buildings")
        self._search = BuildingSearch(self._device_label)
        # "Link with Group Address" dialog state.
        self._link_filter = ""
        # What the picked group address is for ("": found automatically).
        self._link_role = ""
        self._assign_devices = (
            AssignDevicesDialog(self._device_label, on_assign_devices, self._notify)
            if on_assign_devices is not None
            else None
        )
        # A popup requested from inside a context menu must be opened one scope up, not inside the
        # context-menu popup: imgui.open_popup() and begin_popup() only match when called in the
        # same window/id scope. Opening from within the context menu (a different popup window)
        # registers the popup under a mismatched id, so begin_dialog() at the tree scope never sees
        # it. The context menu stores its id here; the tree scope opens it (see _open_if_pending).
        self._pending_popup_id: str | None = None

    @property
    def _view(self) -> "BuildingsView":
        # Actions invoked outside render need the current project.
        return self._frame if self._frame is not None else self._get_buildings_view()

    def _forget_project(self) -> None:
        """Another project is open: nothing is selected and no dialog asks about an element of
        the one before."""
        close_dialogs_here()
        self._adder.cancel()
        if self._assign_devices is not None:
            self._assign_devices.cancel()
        self._config_dialog.cancel()
        if self._suggestions is not None:
            self._suggestions.forget_project()
        if self._light is not None:
            self._light.forget_project()
        if self._paste_dialog is not None:
            self._paste_dialog.cancel()
        self._pending_popup_id = None
        self._delete_targets = []
        self._open_delete_device = False
        self._shortcut_row = None
        self._rows = TreeRows()
        self._device_place = None
        self._range_start = None
        self._places = []
        self._marked = ()
        self._reveal = None
        self._clear_selection()

    def render(self) -> None:
        if self._session.switched():
            self._forget_project()
        with self._reading() as self._frame_is_real:
            self._frame = self._get_buildings_view()
        try:
            self._render_frame()
        finally:
            self._frame = None

    def _adopt_request(self) -> None:
        """Select what another view asked to show, and clear a filter that hides it."""
        # While another thread holds the project, the request waits.
        requested = self._take_requested() if self._frame_is_real else None
        if requested is None:
            return
        kind, ident = requested
        if kind == "trade":
            self._adopt_trade(ident)
            return
        path = self._path_to(self._view.spaces, kind, ident)
        if path is None:
            return  # deleted meanwhile
        self._clear_selection()
        if kind == "function":
            self._selected_function = ident
            self._on_select_element("function", ident)
        elif self._on_select_space is not None:
            self._on_select_space(ident)
        self._reveal = requested
        self._reveal_in = {space.id for space in path}
        found = self._search.find(self._view, self._filter_text)
        if found is None:
            return
        if kind == "space":
            shown = ident in found.shown_spaces
        else:
            shown = path[-1].id in found.spaces or any(
                found.has_function(f) for f in path[-1].functions if f.id == ident
            )
        if not shown:
            self._filter_text = ""

    def _adopt_trade(self, trade_id: int) -> None:
        """Select a trade another view asked to show, and clear a filter that hides it."""
        if _find_node(self._view.trades, trade_id) is None:
            return  # deleted meanwhile
        self._clear_selection()
        self._selected_trade = trade_id
        self._on_select_element("trade", trade_id)
        self._reveal = ("trade", trade_id)
        self._reveal_in = set()
        above = _parent_id(self._view.trades, trade_id)
        while above is not None:
            self._reveal_in.add(above)
            above = _parent_id(self._view.trades, above)
        found = self._search.find(self._view, self._filter_text)
        if found is not None and trade_id not in found.shown_trades:
            self._filter_text = ""

    def _path_to(
        self, spaces: "Sequence[SpaceInfo]", kind: str, ident: int
    ) -> "list[SpaceInfo] | None":
        """The building parts the building part or function ``ident`` is in, from the top; None
        when it is not below ``spaces``."""
        for space in spaces:
            if kind == "space" and space.id == ident:
                return []
            if kind == "function" and any(f.id == ident for f in space.functions):
                return [space]
            below = self._path_to(space.children, kind, ident)
            if below is not None:
                return [space, *below]
        return None

    def _render_frame(self) -> None:
        self._adopt_request()
        self._filter_text = filter_box(
            "##spaces_filter", S.SPACES_FILTER_HINT, self._filter_text
        )
        if imgui.get_id("##spaces_filter") == internal.get_active_id():
            self._search.prepare(self._view)
        found = self._search.find(self._view, self._filter_text)
        drawn = begin_tree_area("##spaces_tree", real=self._frame_is_real)
        self._shortcut_row = None
        self._rows.begin()
        self._branches.begin(self._all_branches, filtering=found is not None)
        self._forget_deleted()
        self._selected_ids = self._selected_devices()
        self._marked = self._marked_devices(found)
        self._drawn_places = []
        self._render_tree(self._view.spaces, found)
        if self._frame_is_real:
            self._places = self._drawn_places
        self._rows.end(real=self._frame_is_real)
        self._branches.end()
        if self._paste_dialog is not None:
            self._paste_dialog.handle_shortcuts(self._shortcut_row, self._rows)
        else:
            handle_row_keys(self._shortcut_row, self._rows)
        if drawn:
            self._reveal = None
        imgui.end_child()
        self._config_dialog.render()
        self._adder.render()
        if self._assign_devices is not None:
            self._assign_devices.render(self._view.unassigned, self._frame_is_real)
        if self._suggestions is not None:
            self._suggestions.render(self._all_spaces(), self._frame_is_real)
        if self._light is not None:
            self._light.render(self._all_spaces(), self._frame_is_real)
        self._render_delete_device_confirm()
        if self._paste_dialog is not None:
            self._paste_dialog.render()

    def _forget_deleted(self) -> None:
        """A function, a function's group address or a trade that is gone is not selected any
        more: the device the editor shows gets the highlight again."""
        if not self._frame_is_real:
            return
        functions = (
            [f for space, _depth in self._all_spaces() for f in space.functions]
            if self._selected_function is not None or self._selected_link is not None
            else []
        )
        if self._selected_function not in {f.id for f in functions}:
            self._selected_function = None
        if self._selected_link not in {
            ref.id for f in functions for ref in f.group_addresses
        }:
            self._selected_link = None
        if self._selected_trade is not None and not self._trade_exists(
            self._selected_trade
        ):
            self._selected_trade = None

    # While another thread holds the project, nothing counts as deleted.

    def _space_exists(self, space_id: int) -> bool:
        return (
            not self._frame_is_real
            or _find_node(self._view.spaces, space_id) is not None
        )

    def _trade_exists(self, trade_id: int) -> bool:
        return (
            not self._frame_is_real
            or _find_node(self._view.trades, trade_id) is not None
        )

    def _device_exists(self, device_id: int) -> bool:
        with self._reading() as real:
            return not real or any(
                device.id == device_id for device in self._get_space_devices()
            )

    def _all_branches(self) -> Branches:
        # Read now: what this frame shows can be the placeholder of a busy project.
        view = self._get_buildings_view()
        yield from (("spaces_root", True), ("trades_root", True), ("unassigned", False))
        spaces = list(view.spaces)
        while spaces:
            space = spaces.pop()
            spaces.extend(space.children)
            yield f"sp{space.id}", True
            for function in space.functions:
                yield f"fn{function.id}", False
        trades = list(view.trades)
        while trades:
            trade = trades.pop()
            trades.extend(trade.children)
            yield f"trade{trade.id}", False

    def _render_tree(self, tree: list["SpaceInfo"], found: Found | None) -> None:
        """The buildings and trades below the filter box, with their menus and dialogs: only
        what the filter ``found`` (None: everything)."""
        # "Buildings" holds the buildings, "Trades" the trades: both open by default.
        flags = imgui.TreeNodeFlags_.default_open
        reveal = self._reveal is not None and self._reveal[0] != "trade"
        if imgui.begin_popup_context_window("##spaces_tree_ctx"):
            self._branches.render_menu_items()
            imgui.end_popup()
        self._rows.row(("buildings",))
        if reveal or "spaces_root" not in self._branches.drawn:
            self._branches.before("spaces_root", first=True, reveal=reveal)
        buildings_open = tree_node(
            node_label(M.SPACES_ROOT_BUILDINGS, "spaces_root"), flags
        )
        if self._branches.drawn.get("spaces_root") != buildings_open:
            self._branches.after(
                "spaces_root", buildings_open, first=True, reveal=reveal
            )
        keyboard_moved_here()
        if self._on_create_space is not None and context_menu("##spaces_root_ctx"):
            if imgui.menu_item(M.SPACES_ADD_BUILDINGS, "", False)[0]:
                self._start_add(child_types(None)[0], None, M.SPACES_ROOT_BUILDINGS)
            if self._suggestions is not None and add_menu_item(
                S.SUGGEST_FUNCTIONS, "" if tree else S.SUGGEST_FUNCTIONS_NO_ROOMS
            ):
                self._suggestions.open()
            self._render_paste_items(lambda c: self._space_copy_target(None, c))
            imgui.separator()
            self._branches.render_menu_items()
            imgui.end_popup()
        self._drop_on_space(None)
        if buildings_open:
            if not tree:
                imgui.text_disabled(S.SPACES_EMPTY)
            for space in tree:
                self._render_space(space, found)
            imgui.tree_pop()
        self._render_trades(found)
        self._render_unassigned_section(found)

    def _drag_and_drop_space(self, space: "SpaceInfo") -> None:
        """A space is dragged where its "Move to" puts it; devices are dropped on it."""
        if self._on_move_space is not None:
            drag_source(Dragged("space", (space.id,)), space_label(space))
        self._drop_on_space(space)

    def _drop_on_space(self, space: "SpaceInfo | None") -> None:
        """The space just drawn (``None``: the "Buildings" root) as a place to drop on: the
        spaces that may go below it, functions, and devices when it holds them."""
        tree = self._view.spaces

        def accepts(dragged: Dragged) -> bool:
            if dragged.kind == "space":
                return self._on_move_space is not None and all(
                    self._space_may_go(tree, moving, space) for moving in dragged.ids
                )
            if dragged.kind == "function":
                if space is None or self._on_move_function is None:
                    return False
                there = {f.id for s, _depth in self._all_spaces() for f in s.functions}
                if not there.issuperset(dragged.ids):
                    return False  # deleted elsewhere while dragged
                return not {f.id for f in space.functions}.issuperset(dragged.ids)
            if dragged.kind != "device" or space is None:
                return False
            here = {device.id for device in space.devices}
            return (
                self._on_set_device_space is not None
                and holds_devices(space.space_type)
                and not here.issuperset(dragged.ids)
                and all(map(self._device_exists, dragged.ids))
            )

        drop = drop_target(
            accepts, lambda dragged: self._space_copy_target(space, dragged) is not None
        )
        if drop is None:
            return
        target = space.id if space is not None else None
        if drop.copy:
            assert self._paste_dialog is not None
            self._paste_dialog.open(
                drop.dragged.kind, list(drop.dragged.ids), PasteTarget("space", target)
            )
            return
        if drop.dragged.kind == "device":
            self._put_into_space(drop.dragged.ids, target)
            return
        with self._one_undo_step():
            for ident in drop.dragged.ids:
                if drop.dragged.kind == "space":
                    assert self._on_move_space is not None
                    self._report(self._on_move_space(ident, target))
                else:
                    assert self._on_move_function is not None and target is not None
                    self._on_move_function(ident, target)

    def _step_for(self, device_ids: Sequence[int]) -> AbstractContextManager[None]:
        """One undo step for an edit of all the devices; that of one is a step by itself, which
        does not read all devices again."""
        return self._one_undo_step() if len(device_ids) > 1 else nullcontext()

    def _put_into_space(self, device_ids: Sequence[int], space_id: int | None) -> None:
        """Put the devices into the space (None: into none), as one undo step. A reason they
        are refused is told once."""
        assert self._on_set_device_space is not None
        with self._step_for(device_ids):
            reasons = [
                self._on_set_device_space(device_id, space_id)
                for device_id in device_ids
            ]
        for reason in dict.fromkeys(reasons):
            self._report(reason)

    def _space_copy_target(
        self, space: "SpaceInfo | None", copied: Dragged
    ) -> PasteTarget | None:
        """Where copies of ``copied`` go when pasted on the space (``None``: the "Buildings"
        root); None when they may not go there: a building part only where its type may go
        (not into itself), a function into any building part, a device into one that holds
        devices."""
        if self._paste_dialog is None:
            return None
        target = PasteTarget("space", space.id if space is not None else None)
        if copied.kind == "space":
            tree = self._view.spaces
            parent_type = space.space_type if space is not None else None
            fits = all(
                (node := _find_node(tree, ident)) is not None
                and node.space_type in child_types(parent_type)
                and (space is None or _find_node([node], space.id) is None)
                for ident in copied.ids
            )
            return target if fits else None
        if space is None:
            return None
        if copied.kind == "function" or (
            copied.kind == "device" and holds_devices(space.space_type)
        ):
            return target
        return None

    def _beside_device_target(
        self, space_id: int | None, trade_id: int | None, copied: Dragged
    ) -> PasteTarget | None:
        """Where copies of ``copied`` go when pasted on a device or function in the space
        ``space_id`` or the trade ``trade_id``: there, when they may go there."""
        if space_id is not None:
            space = _find_node(self._view.spaces, space_id)
            return self._space_copy_target(space, copied) if space else None
        if trade_id is not None:
            trade = _find_node(self._view.trades, trade_id)
            return self._trade_copy_target(trade, copied) if trade else None
        return None

    def _render_paste_items(
        self, target_for: Callable[[Dragged], PasteTarget | None]
    ) -> None:
        """ "Paste" and "Paste Special…" in a context menu, with a separator above."""
        if self._paste_dialog is not None:
            imgui.separator()
            self._paste_dialog.render_paste_items(target_for)

    def _space_may_go(
        self, tree: "list[SpaceInfo]", moving_id: int, target: "SpaceInfo | None"
    ) -> bool:
        """Whether the space ``moving_id`` may go below ``target`` (``None``: the top level),
        as "Move to" offers it: where its type may go, not below itself, not where it is."""
        moving = _find_node(tree, moving_id)
        if moving is None or _parent_id(tree, moving_id) == (
            target.id if target is not None else None
        ):
            return False
        if target is None:
            return moving.space_type in child_types(None)
        return any(
            candidate.id == target.id
            for candidate, _depth in self._move_targets(moving_id, moving.space_type)
        )

    def _start_add(self, add_type: str, parent: int | None, parent_name: str) -> None:
        """Open the "Add …" dialog for ``add_type`` (a space type or ``_TRADE``) below
        ``parent`` (named ``parent_name``): rows of how many, their name (empty: the default
        one) and a room's use."""
        trade = add_type == _TRADE
        choice = AddChoice(S.SPACE_USE, usage_options()) if add_type == ROOM else None

        def add(request: AddRequest) -> None:
            self._add_rows(add_type, parent, parent_name, request)

        # A Shift+click adds one with the defaults, without the dialog.
        if imgui.get_io().key_shift:
            add(one_row(choice))
            return
        if trade:
            # Below a trade they are its subtrades.
            title = S.TRADES_TITLE if parent is None else S.TRADES_TITLE_SUBTRADES
        else:
            title = add_title(add_type)
        fallback = M.TRADES_DEFAULT if trade else default_name(add_type)
        self._adder.open(
            title,
            parent_name,
            add,
            # A room with a use (and no name) is named after its use.
            default_name=lambda row: (
                usage_label(row.choice) if add_type == ROOM and row.choice else fallback
            ),
            choice=choice,
        )

    def _add_rows(
        self, add_type: str, parent: int | None, parent_name: str, request: AddRequest
    ) -> None:
        """Add what the "Add …" dialog asks for, one undo step per row. A room with a use and
        no name is named after its use."""
        trade = add_type == _TRADE
        if parent is not None and not (
            self._trade_exists(parent) if trade else self._space_exists(parent)
        ):
            self._notify(M.ELEMENT_DELETED)
            return
        fallback = M.TRADES_DEFAULT if trade else default_name(add_type)
        several = (
            M.HISTORY_EV_ADDED_TRADES if trade else M.HISTORY_EV_ADDED_BUILDING_PARTS
        )
        for row in request.rows:
            name = row.name.strip()
            if not name and add_type == ROOM and row.choice:
                name = usage_label(row.choice)
            name = name or fallback
            label = (
                several(row.count).format(count=row.count, target=parent_name)
                if row.count > 1
                else None
            )
            with self._one_undo_step(label):
                for _ in range(row.count):
                    if trade and self._on_create_trade is not None:
                        self._on_create_trade(parent, name)
                    elif not trade and self._on_create_space is not None:
                        self._on_create_space(parent, add_type, name, row.choice)

    def _render_space(
        self, space: "SpaceInfo", found: Found | None = None, path: str = ""
    ) -> None:
        if found is not None and space.id not in found.shown_spaces:
            return  # while filtering, hide spaces with no match anywhere below
        space_path = _join_path(path, space_label(space))
        # A space found itself (by its name, number, type or description) shows all its contents;
        # otherwise only the devices and functions found (and child spaces with some).
        show_all = found is None or space.id in found.spaces
        branch = f"sp{space.id}"
        reveal = found is not None or (
            self._reveal is not None
            and self._reveal[0] != "trade"
            and space.id in self._reveal_in
        )
        # A click selects the space (its details show in place of the device's), the arrow and
        # a double click open it.
        flags = (
            imgui.TreeNodeFlags_.default_open
            | imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        selected = (
            self._get_selected_space_id() if self._get_selected_space_id else None
        )
        if (
            space.id == selected
            and self._selected_function is None
            and self._selected_link is None
        ):
            flags |= imgui.TreeNodeFlags_.selected
            self._rows.selected(("space", space.id))
            self._shortcut_row = ShortcutRow(
                Dragged("space", (space.id,)),
                lambda c: self._space_copy_target(space, c),
                on_delete=(
                    (lambda: self._ask_delete_space(space.id))
                    if self._on_remove_space is not None
                    else None
                ),
            )
        self._rows.row(("space", space.id))
        if reveal or branch not in self._branches.drawn:
            self._branches.before(branch, first=True, reveal=reveal)
        open_node = tree_node(node_label(space_label(space), branch), flags)
        if self._branches.drawn.get(branch) != open_node:
            self._branches.after(branch, open_node, first=True, reveal=reveal)
        if self._reveal == ("space", space.id):
            imgui.set_scroll_here_y()
        if self._on_select_space is not None and row_chosen():
            self._clear_selection()
            self._on_select_space(space.id)
        # The context menu and the space's own popups must run whether the node is expanded or not
        # (a collapsed node can still be moved/deleted), so render them before the return.
        self._render_space_context_menu(space, space_path)
        self._drag_and_drop_space(space)
        # A short description shows inline; a longer one shows while its icon is hovered.
        render_description(space.description)
        self._open_if_pending(_delete_space_dialog(space.id))
        self._render_space_delete_confirm(space.id)
        if not open_node:
            return
        for child in space.children:
            self._render_space(child, found, space_path)
        with leaf_rows():
            for device in space.devices:
                if found is None or show_all or device.id in found.devices:
                    self._render_device(device, space_id=space.id, path=space_path)
        for function in space.functions:
            if found is None or show_all or found.has_function(function):
                self._render_function(
                    function, space.id, space_path, found, space_shown=show_all
                )
        imgui.tree_pop()

    def _clear_selection(self) -> None:
        """Nothing selected in this tree any more but what is selected next."""
        self._selected_function = None
        self._selected_trade = None
        self._selected_link = None

    def _other_selected(self) -> bool:
        """Whether something other than a device is selected: a building part, a trade, a
        function, a function's group address or an element of another tree."""
        return (
            self._selected_function is not None
            or self._selected_trade is not None
            or self._selected_link is not None
            or (
                self._get_selected_space_id is not None
                and self._get_selected_space_id() is not None
            )
            or self._get_selected_element() is not None
        )

    def _ask_delete_space(self, space_id: int) -> None:
        """Ask before the space ``space_id`` is deleted with everything in it."""
        self._pending_popup_id = _delete_space_dialog(space_id)

    def _start_add_functions(self, space: "SpaceInfo") -> None:
        """The "Add" dialog of functions in ``space``: rows of how many, their name (empty:
        the name of their type) and their type."""
        choice = AddChoice(
            S.SPACES_FN_TYPE,
            [(code, label) for label, code in function_type_presets()],
            DEFAULT_FUNCTION_TYPE,
        )
        target = space_label(space)

        def add(request: AddRequest) -> None:
            self._add_functions(space.id, target, request)

        if imgui.get_io().key_shift:
            add(one_row(choice))
            return
        self._adder.open(
            S.SPACES_TITLE_FUNCTIONS,
            target,
            add,
            default_name=lambda row: default_function_name(row.choice),
            choice=choice,
        )

    def _add_functions(self, space_id: int, target: str, request: AddRequest) -> None:
        """Add the functions the dialog asks for, one undo step per row. Without a name a
        function is named after its type, a custom one "New function"."""
        if self._on_create_function is None:
            return
        if not self._space_exists(space_id):
            self._notify(M.ELEMENT_DELETED)
            return
        for row in request.rows:
            name = row.name.strip() or default_function_name(row.choice)
            label = (
                M.HISTORY_EV_ADDED_FUNCTIONS(row.count).format(
                    count=row.count, target=target
                )
                if row.count > 1
                else None
            )
            with self._one_undo_step(label):
                for _ in range(row.count):
                    self._on_create_function(space_id, row.choice, name)

    def _open_if_pending(self, popup_id: str) -> None:
        """Open ``popup_id`` here if a context menu requested it. Called at the tree scope, the
        same scope as the matching begin_dialog(), so the ids line up (see _pending_popup_id)."""
        if self._pending_popup_id == popup_id:
            self._pending_popup_id = None
            imgui.open_popup(popup_id)

    def _render_space_context_menu(self, space: "SpaceInfo", path: str) -> None:
        if not context_menu(f"##spctx{space.id}"):
            return
        editing = any(
            callback is not None
            for callback in (
                self._on_create_space,
                self._on_move_space,
                self._on_remove_space,
            )
        )
        if render_copy_name_path_items(space_label(space), path) and editing:
            imgui.separator()
        if not editing:
            imgui.end_popup()
            return
        self._render_add_menu(space)
        if self._on_move_space is not None:
            # Only where its type may go: a building to the top level, the others below the
            # types that hold them.
            targets: list[tuple[str, int | None]] = []
            if space.space_type in child_types(None):
                targets.append((S.SPACES_MOVE_ROOT, None))
            targets.extend(
                (
                    f"{'  ' * depth}{space_label(target)}##mv{space.id}_{target.id}",
                    target.id,
                )
                for target, depth in self._move_targets(space.id, space.space_type)
            )
            parent = _parent_id(self._view.spaces, space.id)
            chosen = render_move_menu(targets, parent)
            if chosen is not None:
                self._report(self._on_move_space(space.id, chosen[0]))
        if self._paste_dialog is not None:
            imgui.separator()
            self._paste_dialog.render_copy_item(Dragged("space", (space.id,)))
            self._paste_dialog.render_paste_items(
                lambda c: self._space_copy_target(space, c)
            )
            imgui.separator()
        self._branches.render_menu_items()
        if self._on_remove_space is not None:
            imgui.separator()
        if self._on_remove_space is not None and render_delete_item(S.SPACES_DELETE):
            self._ask_delete_space(space.id)
        imgui.end_popup()

    def _render_add_menu(self, space: "SpaceInfo") -> None:
        """The "Add" submenu of a space: the types it holds, then devices (when it holds
        them: new ones from the catalog, or those of the project) and functions."""
        if not imgui.begin_menu(S.SPACES_ADD_MENU):
            return
        if self._on_create_space is not None:
            for space_type in child_types(space.space_type):
                if imgui.menu_item(add_item_text(space_type), "", False)[0]:
                    self._start_add(space_type, space.id, space_label(space))
        if (
            holds_devices(space.space_type)
            and self._on_add_devices is not None
            and imgui.menu_item(S.SPACES_ADD_DEVICES, "", False)[0]
        ):
            self._on_add_devices(space.id)
        if (
            holds_devices(space.space_type)
            and self._assign_devices is not None
            and imgui.menu_item(S.SPACES_ADD_EXISTING_DEVICES, "", False)[0]
        ):
            self._assign_devices.open(space.id)
        if (
            self._on_create_function is not None
            and imgui.menu_item(S.SPACES_ADD_FUNCTIONS, "", False)[0]
        ):
            self._start_add_functions(space)
        if self._light is not None:
            tree = self._get_ga_range_tree() if self._get_ga_range_tree else []
            groups = address_groups(tree, self._group_style())
            if add_menu_item(
                S.LIGHT_FROM_OBJECTS,
                "" if groups else S.LIGHT_FROM_OBJECTS_NO_GROUP,
            ):
                self._light.open(space.id)
        imgui.end_menu()

    def _report(self, reason: str | None) -> None:
        """Show the reason an edit was refused."""
        if reason:
            self._notify(reason)

    def _move_targets(
        self, moving_id: int, space_type: str | None = None
    ) -> "list[tuple[SpaceInfo, int]]":
        """Flattened (space, depth) candidates to move ``moving_id`` under, excluding the space
        itself and its descendants (which would form a cycle); with ``space_type`` only those
        that hold its type, without it only those that hold devices."""
        out: list[tuple[SpaceInfo, int]] = []

        def fits(target: "SpaceInfo") -> bool:
            if space_type is None:
                return holds_devices(target.space_type)
            return space_type in child_types(target.space_type)

        def walk(spaces: "list[SpaceInfo]", depth: int, blocked: bool) -> None:
            for s in spaces:
                skip = blocked or s.id == moving_id
                if not skip and fits(s):
                    out.append((s, depth))
                walk(s.children, depth + 1, skip)

        walk(self._view.spaces, 0, False)
        return out

    def _render_move_device_menu(
        self,
        device_ids: Sequence[int],
        trade_id: int | None,
        before: Callable[[], object],
    ) -> None:
        """ "Move to" of devices (one undo step): from a trade into another trade, else (from a
        building part or "Without space") into a building part that holds devices; the others
        show grayed out, for the tree around them, as does the one all of them are in.
        ``before`` runs right before it shows."""
        if trade_id is not None:
            if self._on_add_trade_device is None:
                return
            trades: list[tuple[str, int]] = []

            def walk(nodes: "list[TradeInfo]", depth: int) -> None:
                for trade in nodes:
                    label = trade_label(trade)
                    trades.append((f"{'  ' * depth}{label}##mvdtr{trade.id}", trade.id))
                    walk(trade.children, depth + 1)

            walk(self._view.trades, 0)
            own = self._devices_of_trade(trade_id).issuperset(device_ids)
            chosen_trade = render_move_menu(
                trades, trade_id if own else None, before=before
            )
            if chosen_trade is not None:
                with self._step_for(device_ids):
                    for device_id in device_ids:
                        self._on_add_trade_device(chosen_trade[0], device_id)
            return
        if self._on_set_device_space is None:
            return
        spaces = self._all_spaces()
        space_of = self._spaces_of_devices()
        places = {space_of.get(device_id) for device_id in device_ids}
        chosen = render_move_menu(
            [
                (f"{'  ' * depth}{space_label(space)}##mvdev{space.id}", space.id)
                for space, depth in spaces
            ],
            places.pop() if len(places) == 1 else None,
            {
                space.id
                for space, _depth in spaces
                if not holds_devices(space.space_type)
            },
            before=before,
        )
        if chosen is not None:
            self._put_into_space(device_ids, chosen[0])

    def _spaces_of_devices(self) -> dict[int, int]:
        """The space each device that is in one is in."""
        return {
            device.id: space.id
            for space, _depth in self._all_spaces()
            for device in space.devices
        }

    def _devices_of_trade(self, trade_id: int) -> set[int]:
        trade = _find_node(self._view.trades, trade_id)
        return {link.device.id for link in trade.devices} if trade else set()

    def _all_spaces(self) -> "list[tuple[SpaceInfo, int]]":
        """Every space with its depth, in tree order."""
        return list(_with_depth(self._view.spaces, 0))

    def _ask_delete_device(self, device: "SpaceDeviceInfo") -> None:
        """Ask before ``device``, or all marked devices when it is one of several, are deleted
        from the project."""
        ids = self.marked_with(device.id)
        by_id = (
            {d.id: d for d in self._get_space_devices()}
            if len(ids) > 1
            else {device.id: device}
        )
        self._delete_targets = [
            (ident, self._device_label(by_id[ident])) for ident in ids if ident in by_id
        ]
        self._open_delete_device = bool(self._delete_targets)

    def _delete_dialog_title(self) -> str:
        """ "Delete Device", or "Delete Devices" for several (one dialog id for both)."""
        several = len(self._delete_targets) > 1
        title = S.DEVICE_DELETE_TITLE_SEVERAL if several else S.DEVICE_DELETE_TITLE
        return f"{title}###spaces_delete_devices"

    def _render_delete_device_confirm(self) -> None:
        """ "Delete Device": asks before devices are deleted from the project (one undo step)."""
        if self._delete_targets:
            # Not those deleted elsewhere (over MCP) while the question was open.
            with self._reading() as real:
                if real:
                    existing = {device.id for device in self._get_space_devices()}
                    self._delete_targets = [
                        target
                        for target in self._delete_targets
                        if target[0] in existing
                    ]
        if self._open_delete_device:
            imgui.open_popup(self._delete_dialog_title())
            self._open_delete_device = False
        if not begin_dialog(self._delete_dialog_title(), width=QUESTION_WIDTH):
            return
        devices = self._delete_targets
        if not devices:
            imgui.close_current_popup()
            end_dialog()
            return
        count = len(devices)
        if count == 1:
            text = S.DEVICE_DELETE_CONFIRM.format(name=devices[0][1])
        else:
            text = S.DEVICE_DELETE_CONFIRM_SEVERAL(count).format(count=count)
        imgui.text_wrapped(text)
        ids = [ident for ident, _name in devices]
        if text := loaded_key_text(ids, self._get_loaded_key_ids()):
            imgui.spacing()
            imgui.text_wrapped(text)
        clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
        if clicked == 0 and self._on_delete_device is not None:
            label = (
                S.HISTORY_EV_REMOVE_DEVICES(count).format(count=count)
                if count > 1
                else None
            )
            with self._one_undo_step(label):
                for ident in ids:
                    self._on_delete_device(ident)
        if clicked in (0, 1):
            self._delete_targets = []
            imgui.close_current_popup()
        end_dialog()

    def _render_space_delete_confirm(self, space_id: int) -> None:
        if self._on_remove_space is None or not begin_dialog(
            _delete_space_dialog(space_id), width=QUESTION_WIDTH
        ):
            return
        imgui.text_wrapped(S.SPACES_DELETE_CONFIRM)
        clicked = dialog_buttons(S.SPACES_DELETE, S.ML_CANCEL)
        if clicked == 0:
            self._on_remove_space(space_id)
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_unassigned_section(self, found: Found | None = None) -> None:
        if self._on_set_device_space is None:
            return
        devices = self._view.unassigned
        # While filtering, only the matching devices (and the section only when one matches).
        if found is not None:
            devices = [d for d in devices if d.id in found.devices]
        if not devices:
            return
        # Open while the filter finds something in it, by an id of its own: it is open or closed as
        # before once the filter is cleared.
        ident = "unassigned" if found is None else "found##unassigned"
        title = f"{S.SPACES_UNASSIGNED_TITLE} ({len(devices)})"
        self._rows.row(("unassigned",))
        if found is not None:
            imgui.set_next_item_open(True, imgui.Cond_.always)
        elif ident not in self._branches.drawn:
            self._branches.before(ident, first=False)
        opened = tree_node(node_label(title, ident))
        if found is None and self._branches.drawn.get(ident) != opened:
            self._branches.after(ident, opened, first=False)
        keyboard_moved_here()
        if not opened:
            return
        # A device goes into a building part by its "Move to", by drag and drop, or by the
        # building part's "Add → Devices…".
        with leaf_rows():
            for device in devices:
                self._render_device(device)
        imgui.tree_pop()

    def _device_label(self, device: "SpaceDeviceInfo") -> str:
        address, name = self._device_texts(device)
        ia = f"{address}  " if address else ""
        return f"{ia}{name}".strip()

    def _device_texts(self, device: "SpaceDeviceInfo") -> tuple[str, str]:
        """The address and the name a device is shown with."""
        # On a line without a device number: its line ("1.5.-").
        address = device.individual_address or self._get_parked_address(device.id)
        # Unnamed: the product/hardware name; the description never stands in for it.
        name = device.name or device.product_name or device.hardware_name or "?"
        return address, name

    # -- selecting devices ------------------------------------------------------------------

    def _selected_devices(self) -> set[int]:
        """The devices selected in the project: none while a building part, trade, function or
        another element selected after them has the highlight (the device stays the one the
        editor shows)."""
        if self._other_selected():
            return set()
        ids = set(self._get_selected_node_ids())
        if self._get_selected_node_id is not None:
            shown = self._get_selected_node_id()
            if shown is not None:
                ids.add(shown)
        return ids

    def _marked_devices(self, found: Found | None) -> tuple[int, ...]:
        """The selected devices that are not hidden by the filter."""
        ids = self._selected_ids
        if found is not None and len(ids) > 1:
            shown = set(found.devices)
            for space, _depth in self._all_spaces():
                if space.id in found.spaces:
                    shown.update(device.id for device in space.devices)
            for trade_id in found.trades:
                shown |= self._devices_of_trade(trade_id)
            ids = ids & shown
        return tuple(sorted(ids))

    def marked_with(self, device_id: int) -> tuple[int, ...]:
        """The devices an action on the device ``device_id`` takes: all marked ones when it is
        one of several, else only itself."""
        if device_id in self._marked and len(self._marked) > 1:
            return self._marked
        return (device_id,)

    def _handle_device_click(self, place: _Place) -> None:
        """Selection as in the Topology tree: a click selects one device, Ctrl adds it or takes
        it out, Shift selects a range (with Ctrl in addition). A row is chosen when the button
        comes up, so a press on one of several selected devices can drag them all."""
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        if self._on_select_devices is None or not (ctrl or io.key_shift):
            self._select_device(place)
        elif not self._can_select_device(place[0]):
            return
        elif io.key_shift:
            self._select_up_to(place, add=ctrl)
        else:
            self._toggle_device(place)

    def _select_device(self, place: _Place) -> None:
        """Select only the device of the row ``place``."""
        self._clear_selection()
        self._device_place = self._range_start = place
        if self._on_select_devices is None or not self._can_select_device(place[0]):
            self._on_select_device_id(place[0])
        else:
            self._on_select_devices(place[0], [place[0]])

    def _select_devices(self, place: _Place, device_ids: set[int]) -> None:
        """Select ``device_ids`` and show the device of the row ``place``."""
        assert self._on_select_devices is not None
        self._clear_selection()
        self._device_place = place
        self._on_select_devices(place[0], sorted(device_ids))

    def _toggle_device(self, place: _Place) -> None:
        """Add the device of the row ``place`` to the selection, or take it out."""
        self._range_start = place
        self._select_devices(place, self._selected_devices() ^ {place[0]})

    def _select_up_to(self, place: _Place, *, add: bool = False) -> None:
        """Select the devices of the rows shown from the one chosen last without Shift to
        ``place``, in addition to what is selected with ``add``; when that row is not shown,
        as a click on ``place`` alone (or with Ctrl)."""
        if self._range_start not in self._places or place not in self._places:
            if add:
                self._toggle_device(place)
            else:
                self._select_device(place)
            return
        ends = sorted(
            (self._places.index(self._range_start), self._places.index(place))
        )
        found = {
            row[0]
            for row in self._places[ends[0] : ends[1] + 1]
            if self._can_select_device(row[0])
        }
        if add:
            found |= self._selected_devices()
        self._select_devices(place, found)

    def _show_again(self, place: _Place) -> None:
        """Show the details of the device of the row ``place``, with what is selected
        unchanged: another of the selected devices may be the one shown."""
        if self._on_select_devices is not None and len(self._selected_ids) > 1:
            self._select_devices(place, self._selected_ids | {place[0]})

    def _render_device(
        self,
        device: "SpaceDeviceInfo",
        space_id: int | None = None,
        trade_id: int | None = None,
        path: str = "",
    ) -> None:
        detail: str | None = device.description
        leaf = self._device_label(device)
        selected = device.id in self._selected_ids
        # The same device can be in a space and in trades: the ids stay apart per place.
        where = f"t{trade_id}" if trade_id is not None else ""
        ident = f"spdev{where}{device.id}"
        label = f"{leaf}##{ident}"
        if self._description_first():
            address, name = self._device_texts(device)
            label = described_row_label(address, detail, name, ident)
            _shown, detail = leading_description(detail)
        place: _Place = (device.id, space_id, trade_id)
        self._drawn_places.append(place)
        named = selected and (self._shortcut_row is None or self._device_place == place)
        row = ("device", *place)
        if named:
            self._rows.selected(row)
        takes_keyboard = self._rows.row(row)
        if row_out_of_view(
            keep=takes_keyboard or selected or device.id in dragged_ids("device")
        ):
            return
        dragged = Dragged("device", self.marked_with(device.id))
        if named:
            self._shortcut_row = ShortcutRow(
                dragged,
                lambda c: self._beside_device_target(space_id, trade_id, c),
                on_delete=(
                    (lambda: self._ask_delete_device(device))
                    if self._on_delete_device is not None
                    else None
                ),
                on_rename=lambda: self._show_again(place),
            )
        if (
            row_selectable(label, selected)[0]
            or keyboard_moved_here()
            or ctrl_space_here()
        ):
            self._handle_device_click(place)
        hovered = row_details_wanted()  # capture before the context menu below
        several = len(dragged.ids) > 1
        drag_source(
            dragged,
            M.DRAG_DEVICES(len(dragged.ids)).format(count=len(dragged.ids))
            if several
            else leaf,
        )
        has_menu = (
            bool(device.individual_address)
            or (space_id is not None and self._on_set_device_space is not None)
            or (trade_id is not None and self._on_remove_trade_device is not None)
            or self._on_copy_config is not None
            or self._on_compare is not None
            or self._on_show_links is not None
            or self._paste_dialog is not None
            or self._on_delete_device is not None
            or self._on_select_devices is not None
            or bool(device.name)
            or bool(path)
        )
        if has_menu and context_menu(f"##spdev_ctx_{where}{device.id}"):
            # As in the Topology tree: its configuration; where it is and its address; reading,
            # comparing and unlinking; selecting several; then Copy / Cut / Paste and "Delete".
            # On one of several selected devices only what acts on all of them.
            if not several and render_copy_name_path_items(
                device.name or "", _join_path(path, device.name or leaf)
            ):
                imgui.separator()
            groups = MenuGroups()
            if self._on_copy_config is not None and groups.show():
                config_label = self._device_label(device)
                if not several and imgui.menu_item(S.CONTEXT_DUPLICATE, "", False)[0]:
                    self._config_dialog.open(device.id, config_label, "duplicate")
                if not several and imgui.menu_item(S.CONTEXT_COPY_CONFIG, "", False)[0]:
                    self._on_copy_config(device.id)
                if imgui.menu_item(
                    S.CONTEXT_PASTE_CONFIG,
                    "",
                    False,
                    self._can_paste_config_cb(device.id)
                    if self._can_paste_config_cb is not None
                    else False,
                )[0]:
                    self._config_dialog.open(device.id, config_label, "paste")
            if not several and self._get_parameter_reset is not None and groups.show():
                render_reset_item(
                    device.id, self._get_parameter_reset, self._on_reset_parameters
                )
            groups.next()
            self._render_move_device_menu(dragged.ids, trade_id, groups.show)
            if not several:
                render_copy_device_address_item(device.individual_address, groups.show)
            groups.next()
            if not several and self._on_device_info is not None and groups.show():
                render_read_device_item(
                    device.id, bool(device.individual_address), self._on_device_info
                )
            if (
                not several
                and self._on_compare is not None
                and groups.show()
                and imgui.menu_item(S.CONTEXT_COMPARE_DEVICE, "", False)[0]
            ):
                self._on_compare(device.id)
            if (
                not several
                and self._on_show_links is not None
                and groups.show()
                and imgui.menu_item(S.CONTEXT_SHOW_IN_BUS_DIAGRAM, "", False)[0]
            ):
                self._on_show_links(device.id)
            self._render_unlink_item(dragged.ids, trade_id, groups.show)
            groups.next()
            if (
                self._on_select_devices is not None
                and self._can_select_device(device.id)
                and groups.show()
            ):
                render_selection_items(
                    selected=device.id in self._marked,
                    can_remove=len(self._marked) > 1,
                    can_extend=self._range_start in self._places,
                    toggle=lambda: self._toggle_device(place),
                    extend=lambda: self._select_up_to(place),
                )
            groups.next()
            if self._paste_dialog is not None and groups.show():
                self._paste_dialog.render_copy_item(dragged)
                # What is pasted on a device goes where the device is.
                self._paste_dialog.render_paste_items(
                    lambda c: self._beside_device_target(space_id, trade_id, c)
                )
            groups.next()
            if (
                self._on_delete_device is not None
                and groups.show()
                and render_delete_item()
            ):
                self._ask_delete_device(device)
            imgui.end_popup()
        imgui.push_id(f"spdev{where}{device.id}")
        if render_device_marks(device.id, detail, show_pending=True):
            hovered = False
        imgui.pop_id()
        if hovered:
            parts = [
                p
                for p in (
                    device.manufacturer_name,
                    device.product_name,
                    device.hardware_name,
                )
                if p
            ]
            version = self._get_app_version(device.id)
            if version:
                parts.append(f"V{version}")
            if parts:
                imgui.set_tooltip("\n".join(parts))

    def _render_unlink_item(
        self,
        device_ids: Sequence[int],
        trade_id: int | None,
        before: Callable[[], bool],
    ) -> None:
        """ "Unlink" takes devices out of the trade (those of them in it) or the building part
        they show in, as one undo step. ``before`` runs right before the item shows."""
        if trade_id is not None:
            if (
                self._on_remove_trade_device is not None
                and before()
                and imgui.menu_item(S.TRADES_REMOVE_DEVICE, "", False)[0]
            ):
                in_trade = self._devices_of_trade(trade_id)
                inside = [ident for ident in device_ids if ident in in_trade]
                with self._step_for(inside):
                    for device_id in inside:
                        self._on_remove_trade_device(trade_id, device_id)
            return
        if self._on_set_device_space is None:
            return
        space_of = self._spaces_of_devices()
        placed = [device_id for device_id in device_ids if device_id in space_of]
        if placed and before() and imgui.menu_item(S.SPACES_UNASSIGN, "", False)[0]:
            self._put_into_space(placed, None)

    # -- trades -----------------------------------------------------------------------------

    def _render_trades(self, found: Found | None) -> None:
        """The "Trades" root: the trades, each with its sub-trades and devices."""
        trades = self._view.trades
        reveal = self._reveal is not None and self._reveal[0] == "trade"
        self._rows.row(("trades",))
        if reveal or "trades_root" not in self._branches.drawn:
            self._branches.before("trades_root", first=True, reveal=reveal)
        open_root = tree_node(
            node_label(M.SPACES_ROOT_TRADES, "trades_root"),
            imgui.TreeNodeFlags_.default_open,
        )
        if self._branches.drawn.get("trades_root") != open_root:
            self._branches.after("trades_root", open_root, first=True, reveal=reveal)
        keyboard_moved_here()
        if self._on_create_trade is not None and context_menu("##trades_root_ctx"):
            if imgui.menu_item(S.TRADES_ADD, "", False)[0]:
                self._start_add(_TRADE, None, M.SPACES_ROOT_TRADES)
            self._render_paste_items(lambda c: self._trade_copy_target(None, c))
            imgui.separator()
            self._branches.render_menu_items()
            imgui.end_popup()
        self._drop_on_trade(None)
        if not open_root:
            return
        for trade in trades:
            self._render_trade(trade, found)
        imgui.tree_pop()

    def _render_trade(self, trade: "TradeInfo", found: Found | None) -> None:
        if found is not None and trade.id not in found.shown_trades:
            return
        # As a space: one found itself shows all its devices.
        show_all = found is None or trade.id in found.trades
        branch = f"trade{trade.id}"
        reveal = found is not None or (
            self._reveal is not None
            and self._reveal[0] == "trade"
            and trade.id in self._reveal_in
        )
        # A click selects the trade (its details show in place of the device's), the arrow and
        # a double click open it.
        flags = (
            imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        if self._selected_trade == trade.id:
            flags |= imgui.TreeNodeFlags_.selected
            remove = self._on_remove_trade
            self._rows.selected(("trade", trade.id))
            self._shortcut_row = ShortcutRow(
                Dragged("trade", (trade.id,)),
                lambda c: self._trade_copy_target(trade, c),
                on_delete=(lambda: remove(trade.id)) if remove is not None else None,
                on_rename=lambda: self._on_select_element("trade", trade.id),
            )
        label = trade_label(trade)
        self._rows.row(("trade", trade.id))
        if reveal or branch not in self._branches.drawn:
            self._branches.before(branch, first=False, reveal=reveal)
        open_node = tree_node(node_label(label, branch), flags)
        if self._branches.drawn.get(branch) != open_node:
            self._branches.after(branch, open_node, first=False, reveal=reveal)
        if self._reveal == ("trade", trade.id):
            imgui.set_scroll_here_y()
        if row_chosen():
            self._clear_selection()
            self._selected_trade = trade.id
            self._on_select_element("trade", trade.id)
        self._render_trade_context_menu(trade, label)
        if self._on_move_trade is not None:
            drag_source(Dragged("trade", (trade.id,)), label)
        self._drop_on_trade(trade)
        render_description(trade.description)
        self._open_if_pending(_trade_devices_dialog(trade.id))
        self._render_trade_devices_popup(trade)
        if not open_node:
            return
        for child in trade.children:
            self._render_trade(child, found)
        with leaf_rows():
            for link in trade.devices:
                if found is None or show_all or link.device.id in found.devices:
                    self._render_device(link.device, trade_id=trade.id)
        imgui.tree_pop()

    def _render_trade_context_menu(self, trade: "TradeInfo", label: str) -> None:
        if self._on_create_trade is None or not context_menu(f"##tradectx{trade.id}"):
            return
        if imgui.begin_menu(S.SPACES_ADD_MENU):
            if imgui.menu_item(S.TRADES_ADD_TRADES, "", False)[0]:
                self._start_add(_TRADE, trade.id, label)
            if (
                self._on_add_trade_device is not None
                and imgui.menu_item(S.SPACES_ADD_EXISTING_DEVICES, "", False)[0]
            ):
                self._trade_device_filter = ""
                self._pending_popup_id = _trade_devices_dialog(trade.id)
            imgui.end_menu()
        if self._on_move_trade is not None:
            targets: list[tuple[str, int | None]] = [(S.SPACES_MOVE_ROOT, None)]
            targets.extend(
                (f"{'  ' * depth}{target.name}##mvtr{trade.id}_{target.id}", target.id)
                for target, depth in self._trade_targets(trade.id)
            )
            parent = _parent_id(self._view.trades, trade.id)
            chosen = render_move_menu(targets, parent)
            if chosen is not None:
                self._on_move_trade(trade.id, chosen[0])
        if self._paste_dialog is not None:
            imgui.separator()
            self._paste_dialog.render_copy_item(Dragged("trade", (trade.id,)))
            self._paste_dialog.render_paste_items(
                lambda c: self._trade_copy_target(trade, c)
            )
            imgui.separator()
        self._branches.render_menu_items()
        if self._on_remove_trade is not None:
            imgui.separator()
        if self._on_remove_trade is not None and render_delete_item(S.SPACES_DELETE):
            self._on_remove_trade(trade.id)
        imgui.end_popup()

    def _trade_copy_target(
        self, trade: "TradeInfo | None", copied: Dragged
    ) -> PasteTarget | None:
        """Where copies of ``copied`` go when pasted on the trade (``None``: the "Trades"
        root); None when they may not go there: a trade anywhere but into itself or a trade
        below it, a device into a trade."""
        if self._paste_dialog is None:
            return None
        target = PasteTarget("trade", trade.id if trade is not None else None)
        if copied.kind == "trade":
            trades = self._view.trades
            fits = trade is None or all(
                (node := _find_node(trades, ident)) is not None
                and _find_node([node], trade.id) is None
                for ident in copied.ids
            )
            return target if fits else None
        return target if copied.kind == "device" and trade is not None else None

    def _drop_on_trade(self, trade: "TradeInfo | None") -> None:
        """The trade just drawn (``None``: the "Trades" root) as a place to drop on: the trades
        that may go below it, and devices (a device leaves the trade it was in)."""
        trades = self._view.trades

        def accepts(dragged: Dragged) -> bool:
            if dragged.kind == "trade":
                target = trade.id if trade is not None else None
                return self._on_move_trade is not None and all(
                    self._trade_exists(moving)
                    and _parent_id(trades, moving) != target
                    and (
                        trade is None
                        or any(
                            t.id == trade.id for t, _d in self._trade_targets(moving)
                        )
                    )
                    for moving in dragged.ids
                )
            if dragged.kind != "device" or trade is None:
                return False
            here = {link.device.id for link in trade.devices}
            return (
                self._on_add_trade_device is not None
                and not here.issuperset(dragged.ids)
                and all(map(self._device_exists, dragged.ids))
            )

        drop = drop_target(
            accepts, lambda dragged: self._trade_copy_target(trade, dragged) is not None
        )
        if drop is None:
            return
        if drop.copy:
            assert self._paste_dialog is not None
            self._paste_dialog.open(
                drop.dragged.kind,
                list(drop.dragged.ids),
                PasteTarget("trade", trade.id if trade is not None else None),
            )
            return
        with self._one_undo_step():
            for ident in drop.dragged.ids:
                if drop.dragged.kind == "trade":
                    assert self._on_move_trade is not None
                    self._on_move_trade(ident, trade.id if trade is not None else None)
                else:
                    assert self._on_add_trade_device is not None and trade is not None
                    self._on_add_trade_device(trade.id, ident)

    def _trade_targets(self, moving_id: int) -> "list[tuple[TradeInfo, int]]":
        """The trades ``moving_id`` can go below: all but itself and the trades below it."""
        out: list[tuple[TradeInfo, int]] = []

        def walk(trades: "list[TradeInfo]", depth: int) -> None:
            for trade in trades:
                if trade.id == moving_id:
                    continue
                out.append((trade, depth))
                walk(trade.children, depth + 1)

        walk(self._view.trades, 0)
        return out

    def _render_trade_devices_popup(self, trade: "TradeInfo") -> None:
        """ "Add Devices" of a trade: the project's devices not in it yet; a click adds one."""
        if self._on_add_trade_device is None or not begin_dialog(
            _trade_devices_dialog(trade.id), undoable=True
        ):
            return
        self._trade_device_filter = filter_box(
            f"##tradedevflt{trade.id}", S.DEVICE_FILTER_HINT, self._trade_device_filter
        )
        needle = self._trade_device_filter.strip().lower()
        inside = {link.device.id for link in trade.devices}
        if imgui.begin_child("##tradedevlist", px_vec2(320.0, 260.0)):
            for device in self._get_space_devices():
                label = self._device_label(device)
                if device.id in inside or (needle and needle not in label.lower()):
                    continue
                if imgui.selectable(f"{label}##tradepick{trade.id}_{device.id}", False)[
                    0
                ]:
                    self._on_add_trade_device(trade.id, device.id)
        imgui.end_child()
        if dialog_buttons(S.ML_CANCEL) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _render_function(
        self,
        function: "FunctionInfo",
        space_id: int,
        path: str = "",
        found: Found | None = None,
        *,
        space_shown: bool = True,
    ) -> None:
        """A function with its group addresses; all of them when the filter found the function
        itself or its whole space is shown (``space_shown``), else only those found."""
        label = function_label(function)
        by_link = found is not None and function.id in found.functions_by_link
        refs = function.group_addresses
        if found is not None and not space_shown and function.id not in found.functions:
            refs = [ref for ref in refs if ref.id in found.links]
        # A click selects the function, the arrow and a double click open it.
        flags = (
            imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        leaf = imgui.TreeNodeFlags_.leaf
        if not function.group_addresses:
            flags |= leaf
        if self._selected_function == function.id:
            flags |= imgui.TreeNodeFlags_.selected
            remove = self._on_remove_function
            self._rows.selected(("function", function.id))
            self._shortcut_row = ShortcutRow(
                Dragged("function", (function.id,)),
                lambda c: self._beside_device_target(space_id, None, c),
                on_delete=(lambda: remove(function.id)) if remove is not None else None,
                on_rename=lambda: self._on_select_element("function", function.id),
            )
        # Open while one of its group addresses is found. This is a node of its own for imgui, so
        # that the function is open or closed as before once the filter no longer finds one.
        node = "found##fn" if by_link else "fn"
        row = node_label(function_text(function), f"{node}{function.id}")
        if by_link:
            # A filter can open thousands of functions: those out of view only take their room.
            # The dialog of one stays open though, which belongs to its open node.
            keys = [
                ("function", function.id),
                *(("function link", ref.id) for ref in refs),
            ]
            if row_out_of_view(
                keep=any(self._rows.wants(key) for key in keys)
                or self._selected_function == function.id
                or any(ref.id == self._selected_link for ref in refs)
                or function.id in dragged_ids("function"),
                rows=1 + len(refs),
            ):
                self._rows.rows(keys[0], keys[-1])
                imgui.push_id(row)
                self._open_if_pending(_link_function_dialog(function.id))
                self._render_link_dialog(function)
                imgui.pop_id()
                return
            imgui.set_next_item_open(True, imgui.Cond_.always)
        self._rows.row(("function", function.id))
        # While found, it is no branch the user opened or closed.
        branch = None if by_link or flags & leaf else f"fn{function.id}"
        if branch is not None and branch not in self._branches.drawn:
            self._branches.before(branch, first=False)
        open_node = tree_node(row, flags)
        if branch is not None and self._branches.drawn.get(branch) != open_node:
            self._branches.after(branch, open_node, first=False)
        if self._reveal == ("function", function.id):
            imgui.set_scroll_here_y()
        if row_chosen():
            self._clear_selection()
            self._selected_function = function.id
            self._on_select_element("function", function.id)
        self._render_function_context_menu(function, space_id, path)
        if self._on_move_function is not None:
            drag_source(Dragged("function", (function.id,)), label)
        render_description(function.description)
        self._open_if_pending(_link_function_dialog(function.id))
        self._render_link_dialog(function)
        if not open_node:
            return
        with leaf_rows():
            for ref in refs:
                self._render_function_link(function, ref)
        imgui.tree_pop()

    def _render_function_link(
        self, function: "FunctionInfo", ref: "FunctionGroupAddressInfo"
    ) -> None:
        """A group address a function is linked with: a click selects the group address (its
        details show), its menu shows it in the Group Addresses tree and has what it is for, and
        "Delete" there (or the Delete key) unlinks it."""
        text = function_link_text(ref)
        selected = self._selected_link == ref.id and self._get_selected_element() in (
            None,
            ("group_address", ref.group_address_id),
        )
        remove = self._on_remove_function_ga
        self._rows.row(("function link", ref.id))
        if selected:
            self._shortcut_row = ShortcutRow(
                None,
                no_paste,
                on_delete=(lambda: remove(ref.id)) if remove is not None else None,
            )
        if (
            row_selectable(f"{text}##fnga{ref.id}", selected)[0]
            or keyboard_moved_here()
        ):
            self._clear_selection()
            self._selected_link = ref.id
            self._on_select_element("group_address", ref.group_address_id)
        show = self._on_show_group_address
        if context_menu(f"##fnga_ctx{ref.id}"):
            render_copy_group_address_item(ref.text)
            if (
                show is not None
                and imgui.menu_item(S.SHOW_IN_GROUP_ADDRESSES, "", False)[0]
            ):
                show(ref.group_address_id)
            self._render_role_menu(function, ref)
            if remove is not None:
                imgui.separator()
                if render_delete_item():
                    remove(ref.id)
            imgui.end_popup()

    def _render_role_menu(
        self, function: "FunctionInfo", ref: "FunctionGroupAddressInfo"
    ) -> None:
        """ "Used For" of a group address: the roles of the function's type, the one that counts
        checked, and "Automatic", checked while none is chosen. A stored role the type does not
        have (from an import) is listed too."""
        choose = self._on_set_function_ga_role
        roles = function_roles_of(function.function_type)
        if ref.role and ref.role not in dict(roles):
            roles.append((ref.role, M.FUNCTION_ROLE(ref.role)))
        if choose is None or not roles or not imgui.begin_menu(S.SPACES_FN_ROLE):
            return
        if imgui.menu_item(f"{S.SPACES_FN_ROLE_AUTOMATIC}##role", "", not ref.role)[0]:
            choose(ref.id, "")
        imgui.separator()
        for role, name in roles:
            chosen = role == ref.role
            counts = role == ref.effective_role
            text = (
                S.SPACES_FN_ROLE_DERIVED.format(role=name)
                if counts and not chosen
                else name
            )
            if imgui.menu_item(f"{text}##role_{role}", "", chosen or counts)[0]:
                choose(ref.id, role)
        imgui.end_menu()

    def _render_function_context_menu(
        self, function: "FunctionInfo", space_id: int, path: str = ""
    ) -> None:
        editable = (
            self._on_move_function is not None
            or self._on_remove_function is not None
            or self._on_add_function_ga is not None
            or self._paste_dialog is not None
        )
        if not context_menu(f"##fnctx{function.id}"):
            return
        name = function_label(function)
        if render_copy_name_path_items(name, _join_path(path, name)) and editable:
            imgui.separator()
        if not editable:
            imgui.end_popup()
            return
        if self._on_add_function_ga is not None:
            if imgui.menu_item(S.SPACES_FN_LINK, "", False)[0]:
                self._link_filter = ""
                self._link_role = ""
                self._pending_popup_id = _link_function_dialog(function.id)
            tree = self._get_ga_range_tree() if self._get_ga_range_tree else []
            if self._on_create_ga_in is not None and add_menu_item(
                S.GA_ADD_GROUP_ADDRESSES,
                ""
                if address_groups(tree, self._group_style())
                else S.SPACES_FN_NO_GROUP,
            ):
                self._start_add_function_gas(function)
        if self._on_move_function is not None:
            # Into any other space.
            targets = [
                (
                    f"{'  ' * depth}{space_label(target)}##mvfn{function.id}_{target.id}",
                    target.id,
                )
                for target, depth in self._all_spaces()
            ]
            chosen = render_move_menu(targets, space_id)
            if chosen is not None:
                self._on_move_function(function.id, chosen[0])
        if self._paste_dialog is not None:
            imgui.separator()
            self._paste_dialog.render_copy_item(Dragged("function", (function.id,)))
            # What is pasted on a function goes into its building part.
            self._paste_dialog.render_paste_items(
                lambda c: self._beside_device_target(space_id, None, c)
            )
        if self._on_remove_function is not None:
            imgui.separator()
            if render_delete_item(S.SPACES_FN_DELETE):
                self._on_remove_function(function.id)
        imgui.end_popup()

    def _start_add_function_gas(self, function: "FunctionInfo") -> None:
        """ "Add Group Addresses…" of a function: the group addresses dialog of a group, with
        the group each row's go into (at first the group of the function's first group
        address); the new ones are linked with the function, in the row's undo step."""
        create = self._on_create_ga_in
        link = self._on_add_function_ga
        tree = self._get_ga_range_tree() if self._get_ga_range_tree else []
        style = self._group_style()
        groups = address_groups(tree, style)
        if create is None or link is None or not groups:
            self._notify(S.SPACES_FN_NO_GROUP)
            return
        linked = {ref.group_address_id for ref in function.group_addresses}
        first = next(
            (g for g in groups if any(ga.id in linked for ga in g.group_addresses)),
            groups[0],
        )
        choice = AddChoice(
            S.SPACES_FN_GA_GROUP,
            [(str(g.id), group_text(g)) for g in groups],
            str(first.id),
        )
        roles = _role_options(function.function_type)
        role_choice = AddChoice(S.SPACES_FN_ROLE, roles) if len(roles) > 1 else None
        free = style is GroupAddressStyle.FREE
        target = function_label(function)

        def has_room(request: AddRequest) -> bool:
            now = self._get_ga_range_tree() if self._get_ga_range_tree else []
            return fit_from_start(
                request, group_choice(address_groups(now, style)), now, style
            )

        def add(request: AddRequest) -> None:
            now = self._get_ga_range_tree() if self._get_ga_range_tree else []

            group_of = group_choice(address_groups(now, style))
            # What the group addresses of the row being added are for.
            role = ""

            def group_of_row(row: AddRow) -> "GroupRangeInfo | None":
                nonlocal role
                role = row.second
                return group_of(row)

            def create_linked(group_id: int, address: int, name: str) -> None:
                ga_id = create(group_id, address, name)
                if ga_id is not None:
                    link(function.id, ga_id, role)

            add_group_addresses(
                request,
                group_of_row,
                now,
                style,
                create_linked,
                target,
                self._one_undo_step,
                self._notify,
            )

        start_add(
            lambda: self._adder.open(
                S.GA_TITLE_GROUP_ADDRESSES,
                target,
                add,
                default_name=M.GA_DEFAULT_GROUP_ADDRESS,
                choice=choice,
                second=role_choice,
                numbered=True,
                start_range=lambda rows: chosen_start_range(groups, rows, style),
                has_room=has_room,
            ),
            add,
            self._notify,
            choice,
            start_with=first.range_start if free else 0,
        )

    def _render_link_dialog(self, function: "FunctionInfo") -> None:
        """ "Link with Group Address": the group addresses to pick one from, and what it is
        for."""
        function_id = function.id
        if not begin_dialog(_link_function_dialog(function_id)):
            return
        self._link_filter = filter_box(
            f"##fngaflt{function_id}", S.GA_FILTER_HINT, self._link_filter
        )
        needle = self._link_filter.strip().lower()
        roles = _role_options(function.function_type)
        values = [role for role, _name in roles]
        if self._link_role not in values:
            self._link_role = ""
        if len(roles) > 1:
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted(S.SPACES_FN_ROLE)
            imgui.same_line()
            imgui.set_next_item_width(-1.0)
            _, chosen = combo(
                f"##fngarole{function_id}",
                values.index(self._link_role),
                [name for _role, name in roles],
            )
            self._link_role = values[chosen]
        if (
            imgui.begin_child("##fngalist", px_vec2(320.0, 260.0))
            and self._get_ga_range_tree is not None
        ):
            for node in self._get_ga_range_tree():
                self._render_ga_pick_range(function_id, node, needle)
        imgui.end_child()
        if dialog_buttons(S.ML_CANCEL) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _render_ga_pick_range(self, function_id: int, node: Any, needle: str) -> None:
        if needle and not self._range_has_ga(node, needle):
            return
        if needle:
            imgui.set_next_item_open(True, imgui.Cond_.always)
        if not tree_node(node_label(group_text(node), f"fngr{node.id}")):
            return
        for child in node.children:
            self._render_ga_pick_range(function_id, child, needle)
        for ga in node.group_addresses:
            text = f"{ga.text}  {ga.name}"
            if needle and needle not in text.lower():
                continue
            if imgui.selectable(f"{text}##fngapick{function_id}_{ga.id}", False)[0]:
                if self._on_add_function_ga is not None:
                    self._on_add_function_ga(function_id, ga.id, self._link_role)
                imgui.close_current_popup()
        imgui.tree_pop()

    @staticmethod
    def _range_has_ga(node: Any, needle: str) -> bool:
        if any(needle in f"{g.text}  {g.name}".lower() for g in node.group_addresses):
            return True
        return any(SpacesPanel._range_has_ga(child, needle) for child in node.children)
