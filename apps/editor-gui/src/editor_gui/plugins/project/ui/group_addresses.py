"""Group Addresses view: the named range tree (main/middle/...) down to group addresses.

Shows, for the selected group address, the device com-objects assigned to it, and lets the user
create / rename / delete group addresses and groups (context menus + modals, mirroring the
Topology panel); a secured group address, and a group whose Security is on, shows the KNX Data
Secure shield. Address, data type and security are changed in the details."""

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui import file_dialogs
from editor_gui.color import themed
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.add_dialog import (
    AddChoice,
    AddDialog,
    AddRequest,
    AddRow,
    UndoStep,
    add_button,
    add_menu_item,
    add_rows,
    no_room,
    no_undo_step,
    numbers_fit,
    start_add,
)
from editor_gui.plugins.project.ui.group_address_dialogs import (
    DataTypeQuestion,
    DeleteQuestion,
)
from editor_gui.plugins.project.ui.group_address_selection import (
    GroupAddressSelection,
    shown_addresses,
)
from editor_gui.plugins.project.ui.group_value import GroupValueActions
from editor_gui.plugins.project.ui.link_objects_dialog import (
    LinkObjects,
    LinkObjectsDialog,
)
from editor_gui.plugins.project.ui.linked_objects import (
    LinkActions,
    LinkedObjectsList,
    ObjectNames,
)
from editor_gui.plugins.project.ui.move_menu import render_move_menu
from editor_gui.plugins.project.ui.paste_special import (
    PasteSpecialDialog,
    ShortcutRow,
    handle_row_keys,
    render_copy_group_address_item,
    render_copy_name_path_items,
    render_delete_item,
)
from editor_gui.plugins.project.ui.tree_drag import (
    Dragged,
    drag_source,
    dragged_ids,
    drop_target,
)
from editor_gui.plugins.project.ui.tree_rows import TreeRows
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.description import (
    description_icon,
    description_icon_width,
    render_description,
    row_details_wanted,
    secure_icon,
    secure_icon_width,
    shows_description_icon,
)
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    close_dialogs_here,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import GroupValueBus, type_label
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, checkbox_width, same_line_if_fits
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
    keyboard_moved_here,
    leaf_rows,
    node_label,
    row_chosen,
    row_out_of_view,
    row_selectable,
    same_row,
    tree_node,
)
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import translated_name
from xknxeditor.app.plugins.health.type_sizes import size_mismatch_text
from xknxeditor.app.plugins.project.group_address_files import GroupAddressImport
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service_mixins.linked_objects import (
    linked_device_text,
)
from xknxeditor.app.word_search import (
    Words,
    has_words,
    missing_words,
    search_text,
    search_words,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import AddressPool, group_base, place_range
from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import Assignment
    from xknxeditor.app.plugins.project.service_mixins.group_links import (
        GroupAddressUse,
    )
    from xknxeditor.proj.core.ga_export import NewGaProject
    from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo


# Keeps the toolbar buttons apart from the menu items of the same text.
TOOLBAR_ID = "##ga_toolbar"

# The most main groups (0 to 31) and middle groups of a main group (0 to 7).
_MAIN_GROUPS = 32
_MIDDLE_GROUPS = 8
# How many addresses a new Free style range at the top spans.
_FREE_RANGE_CAPACITY = 1024
# How many addresses, columns or data types a line of the import's result lists.
_IMPORT_LIST_LIMIT = 10

# Accent colour for the last value a group address was seen carrying on the bus, as (on dark
# themes, on light themes).
_LIVE_COLOR = (imgui.ImVec4(0.45, 0.7, 0.9, 1.0), imgui.ImVec4(0.1, 0.38, 0.7, 1.0))
# The filter is at least this wide with the switches beside it, at 100 % scaling.
_FILTER_MIN_WIDTH = 160.0
# Most linked objects a group address's hover tooltip lists before trailing off with an ellipsis.
_HOVER_OBJECT_LIMIT = 20


def _address_room(group: "GroupRangeInfo") -> int:
    """How many more group addresses ``group`` holds."""
    return group.range_end - group.range_start + 1 - len(group.group_addresses)


def _range_text(node: "GroupRangeInfo") -> str:
    """A group as a "Move to" target: its number and name ("1/2  Lights")."""
    return f"{group_text(node)}##mvgr{node.id}"


def group_text(node: "GroupRangeInfo") -> str:
    """A group as lists show it: its number and name ("1/2  Lights"), a Free style range its
    addresses and name ("1-1024  Lights")."""
    base = node.name or f"[{node.id}]"
    number = node.address or (
        f"{node.range_start}-{node.range_end}" if node.range_end else ""
    )
    return f"{number}  {base}" if number else base


def address_groups(
    tree: "list[GroupRangeInfo]", style: GroupAddressStyle
) -> "list[GroupRangeInfo]":
    """The groups that hold group addresses, in tree order: the middle groups, the main groups
    of the two-level style, every range of the Free style."""
    if style is GroupAddressStyle.THREE_LEVEL:
        return [middle for main in tree for middle in main.children]
    if style is GroupAddressStyle.TWO_LEVEL:
        return list(tree)
    out: list[GroupRangeInfo] = []

    def walk(nodes: "list[GroupRangeInfo]") -> None:
        for node in nodes:
            out.append(node)
            walk(node.children)

    walk(tree)
    return out


def has_group_addresses(tree: "list[GroupRangeInfo]") -> bool:
    """Whether any group of ``tree`` holds a group address."""
    stack = list(tree)
    while stack:
        each = stack.pop()
        if each.group_addresses:
            return True
        stack.extend(each.children)
    return False


def range_ga_texts(node: "GroupRangeInfo") -> list[str]:
    """Every group address under ``node`` (its own and its descendants'), as printed text,
    in tree order."""
    texts = [ga.text for ga in node.group_addresses]
    for child in node.children:
        texts.extend(range_ga_texts(child))
    return texts


def used_addresses(tree: "list[GroupRangeInfo]") -> set[int]:
    """Every address in use, in every group (Free style ranges may share them)."""
    used: set[int] = set()
    stack = list(tree)
    while stack:
        each = stack.pop()
        used.update(ga.address for ga in each.group_addresses)
        stack.extend(each.children)
    return used


def _without_type(tree: "list[GroupRangeInfo]") -> frozenset[int]:
    """The ids of the group addresses that have no data type."""
    return frozenset(
        ga.id
        for _, ga in shown_addresses(tree, None)
        if not (ga.datapoint_type or "").strip()
    )


def _type_text(datapoint_type: str | None, names: Mapping[str, str]) -> str:
    """What the filter finds the data type of a group address by: its number and its name as
    shown, and the English name too when ``names`` translate it."""
    texts: list[str] = []
    for token in (datapoint_type or "").split():
        texts.append(type_label(token, names))
        dpt = dpt_from_token(token)
        if translated_name(dpt.token, names):
            texts.append(dpt.name)
    return "\n".join(texts)


def _paths_to(
    tree: "list[GroupRangeInfo]", elements: set[tuple[str, int]]
) -> dict[tuple[str, int], tuple[int, ...]]:
    """The ids of the groups, from the top, that each of ``elements`` (kind and id) is in; one
    that is not in the tree is left out."""
    paths: dict[tuple[str, int], tuple[int, ...]] = {}

    def walk(nodes: "list[GroupRangeInfo]", above: tuple[int, ...]) -> None:
        for node in nodes:
            if ("group_range", node.id) in elements:
                paths["group_range", node.id] = above
            here = (*above, node.id)
            for ga in node.group_addresses:
                if ("group_address", ga.id) in elements:
                    paths["group_address", ga.id] = here
            walk(node.children, here)

    walk(tree, ())
    return paths


def _scroll_into_view() -> None:
    """Scroll to the row drawn last, unless all of it is in view already."""
    clip = internal.get_current_window().clip_rect
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    if low.y < clip.min.y or high.y > clip.max.y:
        imgui.set_scroll_here_y()


def _group_numbers(request: AddRequest, used: set[int], highest: int) -> AddressPool:
    """The free numbers up to ``highest`` of main or middle groups, given out as ``request``
    says."""
    return AddressPool(
        0,
        highest,
        used,
        request.allocation,
        start_with=request.start_with,
        skip_zero=False,
    )


def _start_base(group: "GroupRangeInfo", style: GroupAddressStyle) -> int:
    """Where "Start with" counts from in ``group``."""
    if style is GroupAddressStyle.FREE:
        return 0
    return group_base(group.range_start, style)


def _address_pool(
    group: "GroupRangeInfo",
    used: set[int],
    style: GroupAddressStyle,
    request: AddRequest,
) -> AddressPool:
    """The free addresses of ``group``, given out as ``request`` says."""
    return AddressPool(
        group.range_start,
        group.range_end,
        used,
        request.allocation,
        start_with=request.start_with,
        base=_start_base(group, style),
    )


def fit_from_start(
    request: AddRequest,
    group_of: "Callable[[AddRow], GroupRangeInfo | None]",
    tree: "list[GroupRangeInfo]",
    style: GroupAddressStyle,
) -> bool:
    """Whether every group (see :func:`add_group_addresses`) has room from "Start with" on for
    all the group addresses of its rows. A group that is gone is left to the adding, which
    tells so."""
    used = used_addresses(tree)
    groups: dict[int, GroupRangeInfo] = {}
    counts: dict[int, int] = {}
    for row in request.rows:
        if (group := group_of(row)) is not None:
            groups[group.id] = group
            counts[group.id] = counts.get(group.id, 0) + row.count
    return all(
        _address_pool(groups[id_], used, style, request).room_from_start() >= count
        for id_, count in counts.items()
    )


def group_choice(
    groups: "list[GroupRangeInfo]",
) -> "Callable[[AddRow], GroupRangeInfo | None]":
    """What finds the one of ``groups`` a row's choice names."""
    by_id = {str(group.id): group for group in groups}
    return lambda row: by_id.get(row.choice)


def start_range(
    groups: "Iterable[GroupRangeInfo]", style: GroupAddressStyle
) -> tuple[int, int]:
    """The first and the last number "Start with" takes for new group addresses in ``groups``:
    within its group, in the Free style the address itself."""
    low, high = 0xFFFF, 0
    for group in groups:
        base = _start_base(group, style)
        # The group address 0 is reserved.
        low = min(low, max(group.range_start, 1) - base)
        high = max(high, group.range_end - base)
    return low, high


def chosen_start_range(
    groups: "list[GroupRangeInfo]", rows: Iterable[AddRow], style: GroupAddressStyle
) -> tuple[int, int]:
    """The :func:`start_range` of the ones of ``groups`` that ``rows`` choose."""
    chosen = map(group_choice(groups), rows)
    return start_range([g for g in chosen if g is not None] or groups, style)


def add_group_addresses(
    request: AddRequest,
    group_of: "Callable[[AddRow], GroupRangeInfo | None]",
    tree: "list[GroupRangeInfo]",
    style: GroupAddressStyle,
    create: Callable[[int, int, str], object],
    target: str,
    undo_step: UndoStep,
    notify: Callable[[str], None],
) -> None:
    """Add the group addresses ``request`` asks for (to ``target``, its name), a row's into the
    group ``group_of`` gives it, numbered as its "Generate Addresses" says: "Start with" counts
    within the group, in the Free style it is the address itself. ``create`` makes one (group
    id, address, name) and raises ``ValueError`` when it cannot. One undo step per row."""
    used = used_addresses(tree)

    def add_one(row: AddRow) -> str | None:
        group = group_of(row)
        if group is None:
            return M.ADD_LIMIT_REACHED
        address = _address_pool(group, used, style, request).take()
        if address is None:
            return M.ADD_LIMIT_REACHED
        try:
            create(group.id, address, row.name.strip() or M.GA_DEFAULT_GROUP_ADDRESS)
        except ValueError as error:
            return str(error)
        used.add(address)
        return None

    add_rows(
        request,
        M.HISTORY_EV_ADDED_GROUP_ADDRESSES,
        target,
        add_one,
        undo_step,
        notify,
    )


class GroupAddressesPanel:
    def __init__(
        self,
        get_range_tree: "Callable[[], list[GroupRangeInfo]]",
        get_assignments_for_ga: "Callable[[int], list[Assignment]]",
        get_devices: "Callable[[], list[Device]]",
        on_create_ga_in: Callable[[int, int, str], int | None],
        on_remove_ga: Callable[[int], None],
        take_requested_ga: Callable[[], int | None] | None = None,
        on_create_range: Callable[[int | None, str, int | None], int | None]
        | None = None,
        on_remove_range: Callable[[int], None] | None = None,
        group_style: "Callable[[], GroupAddressStyle] | None" = None,
        on_select_device_id: Callable[[int], None] | None = None,
        on_select_element: Callable[[str, int], None] = lambda _k, _i: None,
        bus: GroupValueBus | None = None,
        on_import: Callable[[Path], GroupAddressImport] | None = None,
        on_export: Callable[[], None] | None = None,
        get_latest_value: Callable[[str, str | None], tuple[str, str, float] | None]
        | None = None,
        on_move_ga: Callable[[int, int], str | None] | None = None,
        on_move_range: Callable[[int, int | None], str | None] | None = None,
        notify: Callable[[str], None] = lambda _text: None,
        one_undo_step: UndoStep = no_undo_step,
        paste_dialog: PasteSpecialDialog | None = None,
        on_create_free_range: Callable[[int | None, str, int, int], int | None]
        | None = None,
        read_gap: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
        get_project_generation: Callable[[], int] = lambda: 0,
        get_revision: Callable[[], int] = lambda: 0,
        get_session: GetSession = one_session,
        reading: Reading = never_busy,
        is_open: Callable[[], bool] = lambda: True,
        on_move_gas: Callable[[Sequence[int], int], str | None] = lambda _i, _r: None,
        on_remove_gas: Callable[[Sequence[int]], str | None] = lambda _i: None,
        count_links: Callable[[Sequence[int]], int] = lambda _i: 0,
        on_set_dpt: Callable[[Sequence[int], str], str | None] | None = None,
        dpt_names: Callable[[], Mapping[str, str]] = dict,
        link_actions: LinkActions | None = None,
        get_without_link: Callable[[], frozenset[int]] = frozenset[int],
        get_uses: "Callable[[], Mapping[int, tuple[GroupAddressUse, ...]]]" = dict,
        integration_label: Callable[[str], str] = str,
        on_link_objects: LinkObjects | None = None,
    ) -> None:
        """``on_create_range`` adds a main group (parent None) or a middle group below a main
        group, with a name and a number (None: the next free one), giving its id or None;
        ``on_create_free_range`` a Free style range (parent, name, first and last address),
        ``on_create_ga_in`` a group address in a range (range id, address, name); both raise
        ``ValueError`` when it does not fit there.
        ``on_move_ga`` puts a group address into another group, ``on_move_range`` a middle
        group below another main group or a Free style range into another range (None: to the
        top) ("Move to"); both give the reason it cannot be, which
        ``notify`` shows. ``one_undo_step`` makes the edits of one drop one undo step;
        ``paste_dialog`` asks how to copy what is dropped with Ctrl held (no copies without
        it). In another ``get_session`` nothing of the project before stays selected.
        ``on_move_gas`` and ``on_remove_gas`` do for several group addresses what
        ``on_move_ga`` and ``on_remove_ga`` do for one, ``on_set_dpt`` sets the data type
        (one of ``dpt_names``, or "") of one or several; each gives the reason it cannot, and
        changes none of them then. ``count_links`` is how many links several have.
        ``link_actions``: the menu of the linked objects listed below the tree.
        ``get_without_link`` gives the ids of the group addresses no group object is linked
        with, and ``get_uses`` what else uses one. ``on_link_objects`` links the group objects
        chosen in "Link Group Objects…", which is not offered without it."""
        self._session = SessionWatch(get_session)
        self._reading = reading
        self._is_open = is_open
        self._one_undo_step = one_undo_step
        # The "Add …" dialog of main groups, middle groups and group addresses.
        self._adder = AddDialog("group_addresses")
        # The selected row as Ctrl+C/X/V take it, found each frame.
        self._shortcut_row: ShortcutRow | None = None
        self._rows = TreeRows()
        self._paste_dialog = paste_dialog
        self._on_move_ga = on_move_ga
        self._on_move_range = on_move_range
        self._notify = notify
        self._get_range_tree = get_range_tree
        # Selecting a group range or address (its comment shows in the Comment tab).
        self._on_select_element = on_select_element
        # The group range selected in this tree: highlighted instead of the group address until a
        # group address is selected again.
        self._selected_range_id: int | None = None
        self._linked_objects = LinkedObjectsList(
            get_assignments_for_ga,
            self._com_object_names,
            on_select_device_id,
            link_actions,
            reading,
            notify,
        )
        # The linked objects of the group address under the pointer, cached by the project's
        # revision and its id so the hover tooltip reads them once per hovered row, not every frame
        # (the getter is a DB query).
        self._hover_key: tuple[int, int] | None = None
        self._hover_objects: list[str] = []
        self._get_devices = get_devices
        self._on_remove_ga = on_remove_ga
        self._on_create_range = on_create_range
        self._on_create_free_range = on_create_free_range
        self._on_create_ga_in = on_create_ga_in
        self._on_remove_range = on_remove_range
        self._group_style = group_style
        self._bus = bus
        self._on_import = on_import
        self._on_export = on_export
        self._get_latest_value = get_latest_value
        self._import_dialog: file_dialogs.OpenFileDialog | None = None
        self._import_message = ""
        self._open_import_result = False
        # External "select this GA" requests (e.g. clicking a Health finding).
        self._take_requested_ga = take_requested_ga
        self._filter_text: str = ""
        self._filtered_tree: list[GroupRangeInfo] | None = None
        self._filtered_words: Words = ()
        # "Only without a link": whether it is on, and the group addresses it shows. The set is
        # another object after each change of the project.
        self._get_without_link = get_without_link
        self._get_uses = get_uses
        self._integration_label = integration_label
        self._only_without_link = False
        self._without_link: frozenset[int] = frozenset()
        self._filtered_without_link: frozenset[int] | None = None
        # The same of "Only without a data type", and the tree the set was made from.
        self._only_without_type = False
        self._without_type: frozenset[int] = frozenset()
        self._without_type_tree: list[GroupRangeInfo] | None = None
        self._filtered_without_type: frozenset[int] | None = None
        # The names of the data types the search texts were made with.
        self._filtered_names: Mapping[str, str] = {}
        # Of each range in the filtered tree, the search texts of its group addresses: with
        # thousands of them, typing on only looks through these.
        self._ga_texts: dict[int, list[str]] = {}
        self._matches: dict[int, list[GroupAddressInfo]] = {}
        self._selection = GroupAddressSelection()
        # The group address the mouse button was pressed on: its row is the one dragged.
        self._held_ga_id: int | None = None
        # The one chosen last, whose details the Device tab shows.
        self._detailed_ga_id: int | None = None
        # Com-object name/label map for the assignments table, cached by the project's revision (a
        # rename changes a device in place) and the identity of the device list, so it is not
        # rebuilt over every device + com-object each frame while a GA is selected.
        self._com_names_key: tuple[int, int] | None = None
        self._com_names_cache: dict[int, ObjectNames] = {}
        # When set (from an external navigation request), the tree force-opens the ancestor folders
        # of this GA and scrolls to it for one frame, then clears it.
        self._reveal_ga_id: int | None = None
        # What was added last, as (kind, id): the tree shows it once it holds it, opening the
        # groups above (``_open_ranges``, for one frame) and scrolling to the first.
        self._added: list[tuple[str, int]] = []
        self._open_ranges: frozenset[int] = frozenset()
        self._scroll_to: tuple[str, int] | None = None
        # The name and comment of the selected group address, and which one that is.
        self._selected_ga_named: int | None = None
        self._selected_ga_text: str = ""
        self._selected_ga_comment: str = ""
        self._bus = bus
        self._group_value = (
            GroupValueActions(bus, "ga_write_value") if bus is not None else None
        )
        # Reading a whole group sends one GroupValueRead at a time, ``read_gap`` seconds apart,
        # so a group of dozens of addresses does not flood the bus (each read draws a response).
        self._read_gap = read_gap
        self._clock = clock
        self._get_project_generation = get_project_generation
        self._get_revision = get_revision
        self._read_project_generation = 0
        self._pending_reads: list[str] = []
        self._pending_read: Future[Any] | None = None
        self._next_read_at = 0.0
        # Group-range (folder) modal state.
        self._popup_range_id: int = 0
        self._open_delete_range = False
        self._on_move_gas = on_move_gas
        self._dpt_names = dpt_names
        self._delete_question = DeleteQuestion(
            count_links,
            lambda ga_ids: self._report(on_remove_gas(ga_ids)),
            lambda ga_ids: len(get_uses().keys() & set(ga_ids)),
        )
        self._link_objects_dialog = (
            LinkObjectsDialog(
                get_devices, get_assignments_for_ga, get_revision, on_link_objects
            )
            if on_link_objects is not None
            else None
        )
        self._data_type_question = (
            DataTypeQuestion(
                dpt_names, lambda ga_ids, dpt: self._report(on_set_dpt(ga_ids, dpt))
            )
            if on_set_dpt is not None
            else None
        )

    def _forget_project(self) -> None:
        """Another project is open: nothing is selected and no dialog asks about an element of
        the one before."""
        close_dialogs_here()
        self._adder.cancel()
        if self._paste_dialog is not None:
            self._paste_dialog.cancel()
        self._open_delete_range = False
        self._delete_question.cancel()
        if self._data_type_question is not None:
            self._data_type_question.cancel()
        if self._link_objects_dialog is not None:
            self._link_objects_dialog.cancel()
        self._selected_range_id = None
        self._selection = GroupAddressSelection()
        self._linked_objects.forget_project()
        self._only_without_link = False
        self._without_link = frozenset()
        self._only_without_type = False
        self._without_type = frozenset()
        self._without_type_tree = None
        self._detailed_ga_id = None
        self._selected_ga_named = None
        self._selected_ga_text = ""
        self._selected_ga_comment = ""
        self._reveal_ga_id = None
        self._added = []
        self._shortcut_row = None
        self._rows = TreeRows()
        # Cached by the revision, which starts again in every project.
        self._hover_key = None
        self._com_names_key = None

    def render(self) -> None:
        if self._session.switched():
            # Before a requested selection is taken: that one is for this project.
            self._forget_project()
        tree, real = self._read_tree()
        self._pump_reads()

        # Adopt an externally requested selection (Health navigation) once, before drawing.
        # While another thread holds the project, the request waits.
        if real and self._take_requested_ga is not None:
            requested = self._take_requested_ga()
            if requested is not None:
                if requested not in self._without_link:
                    # It would stay hidden.
                    self._only_without_link = False
                if requested not in self._without_type:
                    self._only_without_type = False
                self._unhide(tree, ("group_address", requested))
                self._selection.choose(requested)
                self._detailed_ga_id = requested
                self._selected_range_id = None
                self._reveal_ga_id = requested
                self._on_select_element("group_address", requested)

        self._show_added(tree, real)

        if imgui.begin_popup_context_window("##ga_context"):
            self._render_create_menu_items()
            imgui.end_popup()

        # Visible toolbar (the right-click menu above is easy to miss). Shown before the modal
        # dispatch so a click is picked up the same frame, and above the empty-tree early return so
        # the first folder/address can be created in a fresh project.
        if add_button(
            f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}", self._no_address_group(tree)
        ):
            self._start_add_group_addresses_to(tree)
        # The buttons go on in the next line where the panel is too narrow (a phone).
        if self._folders_enabled():
            same_line_if_fits(button_width(S.GA_ADD_MAIN_GROUPS))
            if add_button(
                f"{S.GA_ADD_MAIN_GROUPS}{TOOLBAR_ID}",
                no_room(_MAIN_GROUPS - len(tree)),
            ):
                self._start_add_main_groups(tree)
        elif self._free_ranges_enabled():
            same_line_if_fits(button_width(S.GA_ADD_GROUP_RANGES))
            if imgui.button(f"{S.GA_ADD_GROUP_RANGES}{TOOLBAR_ID}"):
                self._start_add_free_ranges(None)
        if self._on_export is not None:
            same_line_if_fits(button_width(S.GA_EXPORT_BUTTON))
            # Off while there is no group address to export.
            imgui.begin_disabled(not has_group_addresses(tree))
            if imgui.button(S.GA_EXPORT_BUTTON):
                self._on_export()
            imgui.end_disabled()
        if self._on_import is not None:
            same_line_if_fits(button_width(S.GA_IMPORT_BUTTON))
            if imgui.button(S.GA_IMPORT_BUTTON):
                self.start_import()

        if self._open_delete_range:
            imgui.open_popup(S.GA_FOLDER_DELETE)
            self._open_delete_range = False
        if self._group_value is not None:
            self._group_value.render()
        self._adder.render()
        self._render_delete_range_popup()
        self._delete_question.render(tree, real=real)
        self._linked_objects.render_question()
        if self._data_type_question is not None:
            self._data_type_question.render(tree, real=real)
        if self._link_objects_dialog is not None:
            self._link_objects_dialog.render(tree, real=real)
        if self._paste_dialog is not None:
            self._paste_dialog.render()

        if not tree:
            self._update_matches(tree, ())
            imgui.text_disabled(
                S.TOOLS_SHIFT_NO_GAS if self._is_open() else S.GA_NO_PROJECT
            )
            return

        self._render_filter()
        words = search_words(self._filter_text)

        avail = imgui.get_content_region_avail()
        tree_height = max(avail.y * 0.6, 0.0)
        if begin_tree_area("##ga_tree", tree_height):
            # The context menu must live in the same window as the tree — begin_child is its own
            # window, so a right-click here does NOT reach the panel-level menu above (that one only
            # fires in the area below the tree). Register it inside the child too, like the Devices
            # panel does (which has no child, so its menu just works everywhere).
            if imgui.begin_popup_context_window("##ga_tree_ctx"):
                self._render_create_menu_items()
                imgui.end_popup()
            self._shortcut_row = None
            self._rows.begin()
            self._update_matches(tree, words)
            if self._only_without_link and not self._without_link:
                imgui.text_wrapped(S.GA_ALL_LINKED)
            if self._only_without_type and not self._without_type:
                imgui.text_wrapped(S.GA_ALL_WITH_DATA_TYPE)
            for node in tree:
                self._render_range(node, is_root=True)
            self._rows.end(real=real)
            if self._paste_dialog is not None:
                self._paste_dialog.handle_shortcuts(self._shortcut_row, self._rows)
            else:
                handle_row_keys(self._shortcut_row, self._rows)
        imgui.end_child()
        # Reveal is a one-frame action: ancestors were force-opened and the GA scrolled into view.
        self._reveal_ga_id = None

        imgui.separator()
        self._render_assignments()

    @property
    def _filtering(self) -> bool:
        """Whether the tree shows only what is in ``_matches``."""
        return self._filtered_tree is not None

    def _render_filter(self) -> None:
        """The filter, and beside it (below it in a narrow panel) the switches that leave only the
        group addresses without a link or without a data type, each with their number while it is
        on. What the editor cannot know about those without a link is said below."""
        link = S.GA_ONLY_WITHOUT_LINK
        if self._only_without_link:
            link += f" ({len(self._without_link)})"
        link += "###ga_only_without_link"
        dpt = S.GA_ONLY_WITHOUT_DATA_TYPE
        if self._only_without_type:
            dpt += f" ({len(self._without_type)})"
        dpt += "###ga_only_without_type"
        spacing = imgui.get_style().item_spacing.x
        room = checkbox_width(link) + checkbox_width(dpt) + spacing * 2
        beside = imgui.get_content_region_avail().x - room >= px(_FILTER_MIN_WIDTH)
        self._filter_text = filter_box(
            "##ga_filter",
            S.GA_TREE_FILTER_HINT,
            self._filter_text,
            reserve=room if beside else 0.0,
        )
        if beside:
            imgui.same_line()
        link_changed, self._only_without_link = checkbox(
            link, self._only_without_link, centred=beside
        )
        if beside:
            imgui.same_line()
        else:
            same_line_if_fits(checkbox_width(dpt))
        type_changed, self._only_without_type = checkbox(
            dpt, self._only_without_type, centred=beside
        )
        if (link_changed and self._only_without_link) or (
            type_changed and self._only_without_type
        ):
            self._read_tree()
        if self._only_without_link and self._without_link:
            imgui.text_wrapped(S.GA_WITHOUT_LINK_HINT)

    def _read_tree(self) -> "tuple[list[GroupRangeInfo], bool]":
        """The tree, and whether it is the project's: another thread may hold that. What is gone
        from it is no longer selected."""
        with self._reading() as real:
            tree = self._get_range_tree()
            if real and self._only_without_link:
                self._without_link = self._get_without_link()
            if real and self._only_without_type and tree is not self._without_type_tree:
                self._without_type = _without_type(tree)
                self._without_type_tree = tree
        self._selection.update(tree, real=real)
        return tree, real

    def render_several(self, ga_id: int) -> bool:
        """In place of the details of ``ga_id``, the group address chosen last here: how many are
        selected. False (and nothing drawn) when it is another one or not several are."""
        self._read_tree()
        count = len(self._selected_gas())
        if count < 2 or self._detailed_ga_id != ga_id:
            return False
        imgui.text_wrapped(S.GA_SELECTED(count).format(count=count))
        return True

    def _selected_gas(self) -> tuple[int, ...]:
        """The group addresses selected that no filter hides: none while a group is, which takes
        the highlight."""
        return () if self._selected_range_id is not None else self._selection.shown

    def _taken_with(self, ga_id: int) -> tuple[int, ...]:
        """The group addresses an action on ``ga_id`` takes: all selected ones when it is one of
        several, else only itself."""
        if self._selected_range_id is not None:
            return (ga_id,)
        return self._selection.taken_with(ga_id)

    def _choose_ga(self, ga_id: int) -> None:
        """The group address was clicked, or moved onto with the keyboard: with Ctrl it is added
        or taken out, with Shift the range up to it is selected."""
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        if io.key_shift:
            self._change_selection(lambda s: s.extend(ga_id, add=ctrl))
        elif ctrl:
            self._change_selection(lambda s: s.toggle(ga_id))
        else:
            self._change_selection(lambda s: s.choose(ga_id))

    def _change_selection(
        self, change: Callable[[GroupAddressSelection], None]
    ) -> None:
        if self._selected_range_id is not None:
            # A group was selected, and no group address.
            self._selection.clear()
            self._selected_range_id = None
        change(self._selection)
        if self._selection.lead is not None:
            self._detailed_ga_id = self._selection.lead
            self._on_select_element("group_address", self._selection.lead)

    def _move_gas(self, ga_ids: tuple[int, ...], range_id: int) -> None:
        """Move the group addresses to a group, all or none; the user is told why not."""
        if len(ga_ids) == 1:
            assert self._on_move_ga is not None
            self._report(self._on_move_ga(ga_ids[0], range_id))
            return
        reason = self._on_move_gas(ga_ids, range_id)
        if reason:
            self._notify(reason)
        else:
            self._selection.follow()

    def _render_create_menu_items(self) -> None:
        """The "Add …" items shared by the panel's context menus."""
        tree = self._get_range_tree()
        if add_menu_item(S.GA_ADD_GROUP_ADDRESSES, self._no_address_group(tree)):
            self._start_add_group_addresses_to(tree)
        if self._folders_enabled() and add_menu_item(
            S.GA_ADD_MAIN_GROUPS, no_room(_MAIN_GROUPS - len(tree))
        ):
            self._start_add_main_groups(tree)
        if (
            self._free_ranges_enabled()
            and imgui.menu_item(S.GA_ADD_GROUP_RANGES, "", False)[0]
        ):
            self._start_add_free_ranges(None)
        if self._paste_dialog is not None:
            # Main groups and Free style ranges pasted here go to the top.
            imgui.separator()
            self._paste_dialog.render_paste_items(self._top_copy_target)
        if self._on_export is not None or self._on_import is not None:
            imgui.separator()
        if (
            self._on_export is not None
            and imgui.menu_item(S.GA_EXPORT_MENU, "", False)[0]
        ):
            self._on_export()
        if (
            self._on_import is not None
            and imgui.menu_item(S.GA_IMPORT_MENU, "", False)[0]
        ):
            self.start_import()

    def start_import(self) -> None:
        """Ask for a group address file and import it into the open project."""
        if self._import_dialog is None:
            self._import_dialog = file_dialogs.open_file(
                S.GA_IMPORT_TITLE,
                "",
                [S.GA_IMPORT_FILTER, "*.xml *.csv", S.GA_IMPORT_ALL_FILES, "*"],
            )

    def render_import(self) -> None:
        """The import's file dialog and result; drawn every frame, also while the panel is hidden."""
        self._poll_import()
        # Another dialog, such as the progress window of a new project's import, stays, and one
        # opened in place of the result only delays it: it is shown until it is closed with OK.
        if closed_by_error(S.GA_IMPORT_TITLE):
            self._open_import_result = False
        if self._open_import_result and not imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup
        ):
            imgui.open_popup(S.GA_IMPORT_TITLE)
        self._render_import_result()

    def _poll_import(self) -> None:
        dialog = self._import_dialog
        if dialog is None or not dialog.ready() or self._on_import is None:
            return
        self._import_dialog = None
        paths = dialog.result()
        if not paths:
            return
        from xknxeditor.proj.core.ga_export import GroupAddressStyleMismatch

        try:
            result = self._on_import(Path(paths[0]))
        except GroupAddressStyleMismatch as exc:
            self._import_message = S.GA_IMPORT_STYLE_MISMATCH.format(
                file=_style_text(exc.file_style),
                project=_style_text(exc.project_style),
            )
        except ValueError as exc:
            self._import_message = S.GA_IMPORT_FAILED.format(error=exc)
        else:
            added, updated, skipped = result.added, result.updated, result.skipped
            added_text = S.GA_IMPORT_ADDED(added).format(count=added)
            updated_text = S.GA_IMPORT_UPDATED(updated).format(count=updated)
            self._import_message = f"{added_text}, {updated_text}."
            if described := result.groups_described:
                self._import_message += "\n" + S.GA_IMPORT_GROUPS_DESCRIBED(
                    described
                ).format(count=described)
            if skipped:
                self._import_message += "\n" + S.GA_IMPORT_SKIPPED(skipped).format(
                    count=skipped
                )
            self._import_message += _left_out_text(
                result.invalid,
                result.swallowed,
                result.repeated,
                result.left_out_columns,
                result.unknown_types,
            )
            if result.size_mismatches:
                self._import_message += "\n" + size_mismatch_text(
                    result.size_mismatches
                )
        self._open_import_result = True

    def show_new_project_result(self, made: "NewGaProject") -> None:
        """Tell what a group address file opened as a new project gave."""
        added_text = S.GA_IMPORT_ADDED(made.added).format(count=made.added)
        self._import_message = f"{added_text}." + _left_out_text(
            made.invalid,
            made.swallowed,
            made.repeated,
            made.left_out,
            made.unknown_types,
        )
        self._open_import_result = True

    def _render_import_result(self) -> None:
        if not begin_dialog(S.GA_IMPORT_TITLE, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(self._import_message)
        if dialog_buttons(S.BTN_OK) == 0:
            self._open_import_result = False
            imgui.close_current_popup()
        end_dialog()

    def _render_range(self, node: "GroupRangeInfo", is_root: bool = False) -> None:
        if self._filtering and node.id not in self._matches:
            return  # while filtering, hide ranges with no match in them
        # Show the folder's main/middle-group number before its name (like the leaf GA rows),
        # e.g. "0  Safety" and "0/1  Alarm". Free style has no number, so this stays the name only.
        base = node.name or f"[{node.id}]"
        number = getattr(node, "address", "")
        shown = f"{number}  {base}" if number else base
        label = node_label(shown, f"gr{node.id}")
        if self._filtering:
            imgui.set_next_item_open(True, imgui.Cond_.always)
        elif node.id in self._open_ranges or (
            self._reveal_ga_id is not None
            and self._range_contains_ga(node, self._reveal_ga_id)
        ):
            # Force-open the folders on the path to a GA we were asked to reveal, and to what
            # was added.
            imgui.set_next_item_open(True, imgui.Cond_.always)
        # Collapsed by default; a filter still force-opens matching ranges (above). A click selects
        # the range, the arrow and a double click open it.
        flags = (
            imgui.TreeNodeFlags_.open_on_arrow
            | imgui.TreeNodeFlags_.open_on_double_click
        )
        if node.id == self._selected_range_id:
            flags |= imgui.TreeNodeFlags_.selected
            self._rows.selected(("group_range", node.id))
            self._shortcut_row = ShortcutRow(
                Dragged("group_range", (node.id,)),
                lambda c: self._range_copy_target(node, is_root, c),
                # A main group stays where it is; a Free style range moves anywhere.
                movable=not is_root or self._free(),
                on_delete=(
                    (lambda: self._ask_delete_range(node.id))
                    if self._on_remove_range is not None
                    else None
                ),
                on_rename=lambda: self._on_select_element("group_range", node.id),
            )
        self._rows.row(("group_range", node.id))
        open_node = tree_node(label, flags)
        if self._scroll_to == ("group_range", node.id):
            _scroll_into_view()
        if row_chosen():
            self._selected_range_id = node.id
            if self._selection.lead is not None:
                self._selection.choose(self._selection.lead)
            self._on_select_element("group_range", node.id)
        self._render_range_context_menu(node, is_root)
        self._drag_and_drop_range(node, is_root, shown)
        if _forced_on(node):
            # The KNX Data Secure shield after a group whose Security is on.
            secure_icon(
                x=imgui.get_item_rect_min().x
                + imgui.get_tree_node_to_label_spacing()
                + imgui.calc_text_size(shown).x
                + imgui.get_style().item_spacing.x
            )
        render_description(node.description)
        if not open_node:
            return
        for child in node.children:
            self._render_range(child)
        with leaf_rows():
            self._render_group_addresses(node)
        imgui.tree_pop()

    def _drag_and_drop_range(
        self, node: "GroupRangeInfo", is_root: bool, shown: str
    ) -> None:
        """Drag and drop as "Move to" does: a middle group onto another main group, a group
        address onto another group that holds group addresses, a Free style range into another
        range. With Ctrl held they are copied there, also into their own group; a main group's
        copy (dragged onto any main group) goes to the top."""
        middle = self._middle_enabled()
        free = self._free()
        movable = self._on_move_range is not None and (free or (middle and not is_root))
        if movable or (is_root and self._paste_dialog is not None):
            drag_source(Dragged("group_range", (node.id,)), shown)
        holds_addresses = free or (
            self._folders_enabled() and (not is_root if middle else is_root)
        )

        def accepts(dragged: Dragged) -> bool:
            # Group addresses and groups have ids of their own: the same number may be both.
            inside = (
                node.group_addresses
                if dragged.kind == "group_address"
                else node.children
            )
            if {each.id for each in inside}.issuperset(dragged.ids):
                return False
            if dragged.kind == "group_address":
                return holds_addresses and self._on_move_ga is not None
            if dragged.kind == "group_range" and free:
                return self._on_move_range is not None and not self._inside_any(
                    node.id, dragged.ids
                )
            return (
                dragged.kind == "group_range"
                and middle
                and is_root
                and self._main_groups().isdisjoint(dragged.ids)
            )

        def copy_target(dragged: Dragged) -> PasteTarget | None:
            return self._range_copy_target(node, is_root, dragged)

        drop = drop_target(accepts, lambda dragged: copy_target(dragged) is not None)
        if drop is None:
            return
        if drop.copy:
            target = copy_target(drop.dragged)
            assert self._paste_dialog is not None and target is not None
            self._paste_dialog.open(drop.dragged.kind, list(drop.dragged.ids), target)
            return
        if drop.dragged.kind == "group_address":
            self._move_gas(drop.dragged.ids, node.id)
            return
        with self._one_undo_step():
            for ident in drop.dragged.ids:
                assert self._on_move_range is not None
                self._report(self._on_move_range(ident, node.id))

    def _top_copy_target(self, copied: Dragged) -> PasteTarget | None:
        """Where ``copied`` goes when pasted beside the groups: main groups and Free style
        ranges to the top."""
        if copied.kind != "group_range" or not (
            self._free() or self._main_groups().issuperset(copied.ids)
        ):
            return None
        return PasteTarget("group_range", None)

    def _range_copy_target(
        self, node: "GroupRangeInfo", is_root: bool, copied: Dragged
    ) -> PasteTarget | None:
        """Where copies of ``copied`` go when pasted on the group ``node`` (a main group with
        ``is_root``): group addresses into it when it holds group addresses (also their own),
        middle groups into a main group, main groups to the top; None for anything else."""
        if self._paste_dialog is None:
            return None
        middle = self._middle_enabled()
        free = self._free()
        if copied.kind == "group_address":
            holds_addresses = free or (
                self._folders_enabled() and (not is_root if middle else is_root)
            )
            return PasteTarget("group_range", node.id) if holds_addresses else None
        if copied.kind == "group_range" and free:
            # Into any range but itself and those in it.
            if self._inside_any(node.id, copied.ids):
                return None
            return PasteTarget("group_range", node.id)
        if copied.kind != "group_range" or not is_root:
            return None
        mains = self._main_groups()
        if mains.issuperset(copied.ids):
            return PasteTarget("group_range", None)
        if middle and mains.isdisjoint(copied.ids):
            return PasteTarget("group_range", node.id)
        return None

    def _render_group_addresses(self, node: "GroupRangeInfo") -> None:
        spacing = imgui.get_style().item_spacing.x
        lead = self._selection.lead
        # Drawn wherever they are.
        always = {lead, self._reveal_ga_id}
        if self._scroll_to is not None and self._scroll_to[0] == "group_address":
            always.add(self._scroll_to[1])
        if dragged_ids("group_address"):
            always.add(self._held_ga_id)
        marked: frozenset[int] = frozenset()
        if self._selected_range_id is None:
            marked = self._selection.shown_set
        uses: Mapping[int, tuple[GroupAddressUse, ...]] = (
            self._get_uses() if self._only_without_link else {}
        )
        rows = self._matches[node.id] if self._filtering else node.group_addresses
        needed = {*always, *marked, *self._rows.needed("group_address")} - {None}
        if (
            rows
            and not (needed and any(ga.id in needed for ga in rows))
            and row_out_of_view(rows=len(rows))
        ):
            # Asked for each row, a tree with thousands of them takes longer than a frame.
            self._rows.rows(
                ("group_address", rows[0].id), ("group_address", rows[-1].id)
            )
            return
        for ga in rows:
            selected = ga.id in marked
            # Also when no selected row is in view. What is pasted goes to the group of the one
            # chosen last.
            if selected and (self._shortcut_row is None or ga.id == lead):
                self._rows.selected(("group_address", ga.id))
                taken = self._selection.shown
                self._shortcut_row = ShortcutRow(
                    Dragged("group_address", taken),
                    lambda c, group=node: (
                        PasteTarget("group_range", group.id)
                        if c.kind == "group_address"
                        else None
                    ),
                    on_delete=lambda ga_ids=taken: self._delete_gas(ga_ids),
                    on_rename=lambda ga_id=ga.id: self._on_select_element(
                        "group_address", ga_id
                    ),
                )
            takes_keyboard = self._rows.row(("group_address", ga.id))
            if row_out_of_view(keep=takes_keyboard or ga.id in always):
                continue
            name = f"{ga.text}  {ga.name}"
            # Full-width row so the whole line is the click / right-click target and the name stays
            # fully visible; the last value seen on the bus is drawn after it (dimmed accent) and
            # clipped, so it never covers the name. allow_overlap lets the value be hovered for a
            # tooltip without fighting the row below it.
            row_x = imgui.get_cursor_pos_x()
            clicked = row_selectable(
                f"{name}##ga{ga.id}", selected, imgui.SelectableFlags_.allow_overlap
            )[0]
            hovered = row_details_wanted()
            if imgui.is_item_active():
                self._held_ga_id = ga.id
            if clicked or keyboard_moved_here():
                self._choose_ga(ga.id)
            if ga.id == self._selection.lead:
                # Kept current: the comment can change while it is selected.
                self._name_selected(ga)
            if ga.id == self._reveal_ga_id:
                imgui.set_scroll_here_y()
            elif self._scroll_to == ("group_address", ga.id):
                _scroll_into_view()
            # Context menu while the selectable is still the last item, so it binds to the row.
            self._render_ga_context_menu(ga, node)
            if self._on_move_ga is not None and (
                self._folders_enabled() or self._free()
            ):
                taken = self._taken_with(ga.id)
                count = len(taken)
                drag_source(
                    Dragged("group_address", taken),
                    S.GA_SEVERAL(count).format(count=count) if count > 1 else name,
                )
            end = row_x + imgui.calc_text_size(name).x
            # Screen x of the window's x 0 (``end`` counts in window coordinates).
            left = imgui.get_item_rect_min().x - row_x
            if ga.data_secure:
                # The KNX Data Secure shield right after the name, as after a secure device.
                if secure_icon(x=left + end + spacing):
                    hovered = False
                end += spacing + secure_icon_width()
            # Its description: a short one inline, a longer one behind the note icon.
            description = (ga.description or "").strip()
            if description and shows_description_icon(description):
                if description_icon(description, x=left + end + spacing):
                    hovered = False
                end += spacing + description_icon_width()
            elif description:
                with same_row():
                    imgui.set_cursor_pos_x(end + spacing)
                    imgui.text_disabled(description)
                end += spacing + imgui.calc_text_size(description).x
            if ga.id in uses:
                with same_row():
                    imgui.set_cursor_pos_x(end + spacing)
                    imgui.text_colored(status_color("warning"), S.GA_USED_ELSEWHERE)
                if imgui.is_item_hovered():
                    hovered = False
                    imgui.set_tooltip(_uses_text(uses[ga.id], self._integration_label))
                end += spacing + imgui.calc_text_size(S.GA_USED_ELSEWHERE).x
            live = (
                self._get_latest_value(ga.text, ga.datapoint_type)
                if self._get_latest_value is not None
                else None
            )
            value_text, value_time = (live[0], live[1]) if live else ("", "")
            if value_text:
                with same_row():
                    imgui.set_cursor_pos_x(end + spacing * 3.0)
                    imgui.text_colored(themed(*_LIVE_COLOR), value_text)
                if imgui.is_item_hovered():
                    hovered = False
                    imgui.set_tooltip(
                        f"{value_text}\n{value_time}" if value_time else value_text
                    )
            if hovered:
                lines: list[str] = []
                dpt = type_label(ga.datapoint_type, self._dpt_names())
                if dpt:
                    lines.append(dpt)
                lines.extend(self._hover_object_lines(ga.id))
                if lines:
                    imgui.set_tooltip("\n".join(lines))

    def _name_selected(self, ga: "GroupAddressInfo") -> None:
        self._selected_ga_named = ga.id
        self._selected_ga_text = f"{ga.text}  {ga.name}"
        self._selected_ga_comment = plain_text(parse_rich_text(ga.comment))

    def _update_matches(self, tree: "list[GroupRangeInfo]", words: Words) -> None:
        # ProjectService returns a fresh tree when it can have changed. Keep the original nodes
        # for actions (e.g. moving a range must include its hidden addresses).
        without_link = self._without_link if self._only_without_link else None
        without_type = self._without_type if self._only_without_type else None
        only = without_link
        if without_type is not None:
            only = without_type if only is None else only & without_type
        if not words and only is None:
            self._filtered_tree = None
            self._matches.clear()
            self._ga_texts.clear()
            self._selection.filter(None)
            return
        names = self._dpt_names() if words else self._filtered_names
        same_names = names is self._filtered_names or names == self._filtered_names
        if (
            tree is self._filtered_tree
            and words == self._filtered_words
            and without_link is self._filtered_without_link
            and without_type is self._filtered_without_type
            and same_names
        ):
            return

        if tree is not self._filtered_tree or not same_names:
            self._ga_texts.clear()
        texts = self._ga_texts
        matches: dict[int, list[GroupAddressInfo]] = {}
        # Thousands of group addresses share a few types.
        type_texts: dict[str | None, str] = {}

        def type_text(token: str | None) -> str:
            if token not in type_texts:
                type_texts[token] = _type_text(token, names)
            return type_texts[token]

        def matching(node: "GroupRangeInfo", left: Words) -> "list[GroupAddressInfo]":
            addresses = node.group_addresses
            if not left:
                if only is None:
                    return addresses
                return [ga for ga in addresses if ga.id in only]
            if node.id not in texts:
                texts[node.id] = [
                    search_text(
                        (
                            ga.text,
                            ga.name,
                            ga.description,
                            type_text(ga.datapoint_type),
                        )
                    )
                    for ga in node.group_addresses
                ]
            rows = zip(node.group_addresses, texts[node.id], strict=True)
            return [
                ga
                for ga, text in rows
                if (only is None or ga.id in only) and has_words(left, text)
            ]

        def visit(node: "GroupRangeInfo", words: Words) -> None:
            # What the name and description of a range have counts for everything in it.
            left = missing_words(words, search_text((node.name, node.description)))
            for child in node.children:
                visit(child, left)
            rows = matching(node, left)
            if (
                (not left and only is None)
                or rows
                or any(child.id in matches for child in node.children)
            ):
                matches[node.id] = rows

        for node in tree:
            visit(node, words)
        self._matches = matches
        self._selection.filter(matches)
        self._filtered_tree = tree
        self._filtered_words = words
        self._filtered_without_link = without_link
        self._filtered_without_type = without_type
        self._filtered_names = names

    def _range_contains_ga(self, node: "GroupRangeInfo", ga_id: int) -> bool:
        if any(ga.id == ga_id for ga in node.group_addresses):
            return True
        return any(self._range_contains_ga(child, ga_id) for child in node.children)

    def _show_added(self, tree: "list[GroupRangeInfo]", real: bool) -> None:
        """Have the tree show what was added last: the groups above it open and the first of it
        in view. A filter that would hide that one is taken off."""
        self._open_ranges = frozenset()
        self._scroll_to = None
        if not self._added or not real:
            # While another thread holds the project, the tree does not have it yet.
            return
        paths = _paths_to(tree, set(self._added))
        # What is not there was undone or deleted meanwhile.
        added = [element for element in self._added if element in paths]
        self._added = []
        if not added:
            return
        self._open_ranges = frozenset(ident for each in added for ident in paths[each])
        self._scroll_to = added[0]
        if added[0][0] == "group_range":
            # Without a group address yet, it has none without a link or a data type.
            self._only_without_link = False
            self._only_without_type = False
        self._unhide(tree, added[0])

    def _unhide(self, tree: "list[GroupRangeInfo]", element: tuple[str, int]) -> None:
        """Take off a text in the filter that hides ``element`` (kind and id)."""
        path = _paths_to(tree, {element}).get(element)
        if path is None:
            return
        self._update_matches(tree, search_words(self._filter_text))
        if self._filtering and not self._matched(element, path):
            self._filter_text = ""
            self._update_matches(tree, ())

    def _matched(self, element: tuple[str, int], path: tuple[int, ...]) -> bool:
        """Whether the filter shows ``element``, which is in the groups ``path``."""
        kind, ident = element
        if kind == "group_range":
            return ident in self._matches
        return any(ga.id == ident for ga in self._matches.get(path[-1], ()))

    def _name_path(
        self, *, ga_id: int | None = None, range_id: int | None = None
    ) -> str:
        """The "/"-joined names from the top group down to a group address or a group range
        (empty names skipped); "" when not found. Walked on demand (only a context menu asks)."""

        def walk(nodes: "list[GroupRangeInfo]", prefix: list[str]) -> list[str] | None:
            for node in nodes:
                here = [*prefix, node.name]
                if range_id is not None and node.id == range_id:
                    return here
                if ga_id is not None:
                    for ga in node.group_addresses:
                        if ga.id == ga_id:
                            return [*here, ga.name]
                found = walk(node.children, here)
                if found is not None:
                    return found
            return None

        chain = walk(self._get_range_tree(), [])
        return "/".join(part for part in chain if part) if chain else ""

    def _render_ga_context_menu(
        self, ga: "GroupAddressInfo", group: "GroupRangeInfo"
    ) -> None:
        """The menu of a group address in ``group``: what is pasted on it goes into its
        group. On one of several selected ones it holds only what acts on all of them."""
        if not context_menu(f"##ga_ctx_{ga.id}"):
            return
        taken = self._taken_with(ga.id)
        several = len(taken) > 1
        # As a device's: where it is and its address; reading and writing its value; then
        # Copy / Cut / Paste and "Delete".
        self._render_move_ga_menu(taken)
        if not several:
            if self._only_without_link and (used := self._get_uses().get(ga.id)):
                # On touch nothing can be hovered.
                imgui.text_disabled(_uses_text(used, self._integration_label))
                imgui.separator()
            render_copy_group_address_item(ga.text)
            render_copy_name_path_items(ga.name, self._name_path(ga_id=ga.id))
        if (
            self._data_type_question is not None
            and imgui.menu_item(S.GA_SET_DATA_TYPE, "", False)[0]
        ):
            self._data_type_question.open(self._get_range_tree(), taken)
        if (
            self._link_objects_dialog is not None
            and not several
            and imgui.menu_item(S.GA_LINK_OBJECTS, "", False)[0]
        ):
            self._link_objects_dialog.open(self._get_range_tree(), taken)
        if self._group_value is not None and not several:
            imgui.separator()
            self._group_value.render_menu_items(ga.text, ga.name, ga.datapoint_type)
        imgui.separator()
        self._render_selection_items(ga.id)
        if self._paste_dialog is not None:
            imgui.separator()
            self._paste_dialog.render_copy_item(Dragged("group_address", taken))
            self._paste_dialog.render_paste_items(
                lambda c: (
                    PasteTarget("group_range", group.id)
                    if c.kind == "group_address"
                    else None
                )
            )
        imgui.separator()
        if render_delete_item():
            self._delete_gas(taken)
        imgui.end_popup()

    def _render_selection_items(self, ga_id: int) -> None:
        """What Ctrl+click and Shift+click do, for touch, which has no keys."""
        selected = self._selected_gas()
        if ga_id not in selected:
            if imgui.menu_item(S.GA_ADD_TO_SELECTION, "", False)[0]:
                self._change_selection(lambda s: s.toggle(ga_id))
        elif imgui.menu_item(S.GA_REMOVE_FROM_SELECTION, "", False, len(selected) > 1)[
            0
        ]:
            self._change_selection(lambda s: s.toggle(ga_id))
        can_extend = self._selected_range_id is None and self._selection.can_extend()
        if imgui.menu_item(S.GA_SELECT_UP_TO_HERE, "", False, can_extend)[0]:
            self._change_selection(lambda s: s.extend(ga_id))

    def _delete_gas(self, ga_ids: tuple[int, ...]) -> None:
        """Delete the group addresses ``ga_ids`` ("Delete" in their menu, or the Delete key);
        several after a question."""
        if len(ga_ids) > 1:
            self._delete_question.open(self._get_range_tree(), ga_ids)
            return
        for ga_id in ga_ids:
            self._on_remove_ga(ga_id)
        if self._selection.lead in ga_ids:
            self._selection.clear()

    def _ask_delete_range(self, range_id: int) -> None:
        """Ask before the group ``range_id`` is deleted with everything in it."""
        self._popup_range_id = range_id
        self._open_delete_range = True

    def _render_move_ga_menu(self, ga_ids: tuple[int, ...]) -> None:
        """ "Move to" of one or several group addresses: the groups that hold group addresses (the
        middle groups, or the main groups of the two-level style, every range of the Free style),
        their own grayed out. The middle groups are listed below their main groups, which are
        grayed out; the ranges of the Free style below the ranges they are in."""
        if self._on_move_ga is None or not (self._folders_enabled() or self._free()):
            return
        tree = self._get_range_tree()
        style = self._style()
        groups = address_groups(tree, style)
        # None when they are in different groups.
        current = next(
            (
                g.id
                for g in groups
                if {a.id for a in g.group_addresses}.issuperset(ga_ids)
            ),
            None,
        )
        targets: list[tuple[str, int]] = []
        disabled: set[int] = set()
        if style is GroupAddressStyle.THREE_LEVEL:
            for main in tree:
                targets.append((_range_text(main), main.id))
                disabled.add(main.id)
                targets.extend(
                    (f"  {_range_text(middle)}", middle.id) for middle in main.children
                )
        else:
            depth_of = self._depths(tree)
            targets = [
                (f"{'  ' * depth_of[g.id]}{_range_text(g)}", g.id) for g in groups
            ]
        chosen = render_move_menu(targets, current, disabled)
        if chosen is not None:
            self._move_gas(ga_ids, chosen[0])

    def _render_move_range_menu(self, range_id: int) -> None:
        """ "Move to" of a middle group: the main groups, its own grayed out. Of a Free style
        range: the top, then every range but itself and those in it, where it is grayed
        out."""
        if self._on_move_range is None:
            return
        tree = self._get_range_tree()
        if self._free():
            parent = next(
                (
                    g.id
                    for g in address_groups(tree, GroupAddressStyle.FREE)
                    if any(c.id == range_id for c in g.children)
                ),
                None,
            )
            targets: list[tuple[str, int | None]] = [(S.SPACES_MOVE_ROOT, None)]
            depth_of = self._depths(tree)
            targets.extend(
                (f"{'  ' * depth_of[g.id]}{_range_text(g)}", g.id)
                for g in address_groups(tree, GroupAddressStyle.FREE)
                if not self._inside_any(g.id, (range_id,))
            )
            chosen_free = render_move_menu(targets, parent)
            if chosen_free is not None:
                self._report(self._on_move_range(range_id, chosen_free[0]))
            return
        if not self._middle_enabled():
            return
        current = next(
            (main.id for main in tree if any(m.id == range_id for m in main.children)),
            None,
        )
        if current is None:
            return
        chosen = render_move_menu([(_range_text(m), m.id) for m in tree], current)
        if chosen is not None:
            self._report(self._on_move_range(range_id, chosen[0]))

    def _main_groups(self) -> set[int]:
        """The ids of the main groups (the top of the tree)."""
        return {node.id for node in self._get_range_tree()}

    def _report(self, reason: str | None) -> None:
        if reason:
            self._notify(reason)

    def _folders_enabled(self) -> bool:
        """Folders (group ranges) only exist in the level-based styles, not Free."""
        from xknxeditor.proj.core.addressing import GroupAddressStyle

        return (
            self._on_create_range is not None
            and self._group_style is not None
            and self._group_style() is not GroupAddressStyle.FREE
        )

    def _middle_enabled(self) -> bool:
        """Middle groups (a folder under a main group) exist only in ThreeLevel."""
        from xknxeditor.proj.core.addressing import GroupAddressStyle

        return (
            self._on_create_range is not None
            and self._group_style is not None
            and self._group_style() is GroupAddressStyle.THREE_LEVEL
        )

    def _render_range_context_menu(self, node: "GroupRangeInfo", is_root: bool) -> None:
        editing = self._on_create_range is not None or self._on_remove_range is not None
        # Open the menu when it would hold something: editing, reading the values, or a name
        # to copy (an unnamed folder with nothing to do gets no empty popup).
        if not (editing or self._group_value is not None or node.name):
            return
        if not context_menu(f"##gr_ctx_{node.id}"):
            return
        # Copy the group's name or its full path, then read its values from the bus.
        head = render_copy_name_path_items(node.name, self._name_path(range_id=node.id))
        head = self._render_range_read_item(node) or head
        if not editing:
            imgui.end_popup()
            return
        if head:
            imgui.separator()
        # Group addresses live in middle groups (ThreeLevel) or main groups (TwoLevel).
        if not (is_root and self._middle_enabled()) and add_menu_item(
            S.GA_ADD_GROUP_ADDRESSES, no_room(_address_room(node))
        ):
            self._start_add_group_addresses(node)
        # A middle group can only be added under a top-level (main) group, ThreeLevel only.
        if (
            is_root
            and self._middle_enabled()
            and add_menu_item(
                S.GA_ADD_MIDDLE_GROUPS,
                no_room(_MIDDLE_GROUPS - len(node.children)),
            )
        ):
            self._start_add_middle_groups(node)
        # A Free style range holds ranges as well as group addresses.
        if (
            self._free_ranges_enabled()
            and imgui.menu_item(S.GA_ADD_GROUP_RANGES, "", False)[0]
        ):
            self._start_add_free_ranges(node)
        if not is_root or self._free():
            self._render_move_range_menu(node.id)
        if self._paste_dialog is not None:
            imgui.separator()
            # A main group cannot be moved: no "Cut".
            self._paste_dialog.render_copy_item(
                Dragged("group_range", (node.id,)), movable=not is_root or self._free()
            )
            self._paste_dialog.render_paste_items(
                lambda c: self._range_copy_target(node, is_root, c)
            )
        if self._on_remove_range is not None:
            imgui.separator()
            if render_delete_item():
                self._ask_delete_range(node.id)
        imgui.end_popup()

    def _render_range_read_item(self, node: "GroupRangeInfo") -> bool:
        """ "Read Values": read every group address in this group (its own and its descendants')
        from the bus, one at a time so the group does not flood it. Shown only when a bus
        connection is wired; returns whether it was shown."""
        if self._bus is None:
            return False
        addresses = range_ga_texts(node)
        connected = self._bus.connected()
        if imgui.menu_item(S.GA_READ_VALUES, "", False, connected and bool(addresses))[
            0
        ]:
            self.cancel_reads()
            self._pending_reads = addresses
            self._read_project_generation = self._get_project_generation()
            self._next_read_at = 0.0  # send the first at once
        if not connected:
            imgui.set_item_tooltip(S.GA_NOT_CONNECTED)
        return True

    def cancel_reads(self) -> None:
        """Stop Read Values, including a read still waiting for a connection."""
        self._pending_reads.clear()
        if self._pending_read is not None and self._bus is not None:
            if not self._pending_read.done():
                self._bus.cancel_read(self._pending_read)
            self._pending_read = None

    def _pump_reads(self) -> None:
        """Send the next queued group-address read once its gap has passed (see "Read Values");
        a disconnect or project change drops the rest."""
        if not self._pending_reads and self._pending_read is None:
            return
        if (
            self._bus is None
            or not self._bus.connected()
            or self._read_project_generation != self._get_project_generation()
        ):
            self.cancel_reads()
            return
        now = self._clock()
        if self._pending_read is not None:
            if not self._pending_read.done():
                return
            if self._pending_read.cancelled():
                self.cancel_reads()
                return
            self._pending_read = None
            self._next_read_at = now + self._read_gap
        if not self._pending_reads or now < self._next_read_at:
            return
        self._pending_read = self._bus.read(self._pending_reads.pop(0))
        if self._pending_read is None:  # refused before the send started
            self._next_read_at = now + self._read_gap

    def _style(self) -> "GroupAddressStyle":
        from xknxeditor.proj.core.addressing import GroupAddressStyle

        if self._group_style is None:
            return GroupAddressStyle.THREE_LEVEL
        return self._group_style()

    def _start_add_main_groups(self, tree: "list[GroupRangeInfo]") -> None:
        """ "Add Main Groups": numbers 0 to 31, at most 32 main groups."""
        target = M.PANEL_GROUP_ADDRESSES

        def numbers(request: AddRequest) -> AddressPool:
            used = {node.range_start >> 11 for node in self._get_range_tree()}
            return _group_numbers(request, used, 31)

        def add(request: AddRequest) -> None:
            self._add_groups(
                request,
                None,
                numbers(request),
                M.GA_DEFAULT_MAIN_GROUP,
                target,
                main=True,
            )

        start_add(
            lambda: self._adder.open(
                S.GA_TITLE_MAIN_GROUPS,
                target,
                add,
                default_name=M.GA_DEFAULT_MAIN_GROUP,
                numbered=True,
                start_range=(0, 31),
                has_room=lambda request: numbers_fit(request, numbers(request)),
                limit=_MAIN_GROUPS - len(tree),
            ),
            add,
            self._notify,
        )

    def _start_add_middle_groups(self, node: "GroupRangeInfo") -> None:
        """ "Add Middle Groups" below a main group: numbers 0 to 7, at most 8."""
        target = f"{node.address} {node.name}".strip()

        def numbers(request: AddRequest) -> AddressPool:
            main = self._find_range(node.id) or node
            used = {(child.range_start >> 8) & 7 for child in main.children}
            return _group_numbers(request, used, 7)

        def add(request: AddRequest) -> None:
            if self._range_deleted(node.id):
                self._notify(M.ELEMENT_DELETED)
                return
            self._add_groups(
                request,
                node.id,
                numbers(request),
                M.GA_DEFAULT_MIDDLE_GROUP,
                target,
                main=False,
            )

        start_add(
            lambda: self._adder.open(
                S.GA_TITLE_MIDDLE_GROUPS,
                target,
                add,
                default_name=M.GA_DEFAULT_MIDDLE_GROUP,
                numbered=True,
                start_range=(0, 7),
                has_room=lambda request: numbers_fit(request, numbers(request)),
                limit=_MIDDLE_GROUPS - len(node.children),
            ),
            add,
            self._notify,
        )

    def _add_groups(
        self,
        request: AddRequest,
        parent: int | None,
        pool: AddressPool,
        default: str,
        target: str,
        *,
        main: bool,
    ) -> None:
        if self._on_create_range is None:
            return
        create = self._on_create_range

        def add(row: AddRow) -> str | None:
            number = pool.take()
            if number is None:
                return M.ADD_LIMIT_REACHED
            created = create(parent, row.name.strip() or default, number)
            if created is None:
                return M.ADD_LIMIT_REACHED
            self._added.append(("group_range", created))
            return None

        add_rows(
            request,
            M.HISTORY_EV_ADDED_MAIN_GROUPS
            if main
            else M.HISTORY_EV_ADDED_MIDDLE_GROUPS,
            target,
            add,
            self._one_undo_step,
            self._notify,
        )

    def _create_ga_in(self, range_id: int, address: int, name: str) -> None:
        """Create a group address the tree then shows."""
        created = self._on_create_ga_in(range_id, address, name)
        if created is not None:
            self._added.append(("group_address", created))

    def _start_add_group_addresses(self, node: "GroupRangeInfo") -> None:
        """ "Add Group Addresses" to a middle group (a main group in two-level style): "Start
        with" is the address within the group."""
        style = self._style()
        free = style is GroupAddressStyle.FREE
        target = f"{node.address} {node.name}".strip() or node.name

        def add(request: AddRequest) -> None:
            if self._range_deleted(node.id):
                self._notify(M.ELEMENT_DELETED)
                return
            group = self._find_range(node.id) or node
            add_group_addresses(
                request,
                lambda _row: group,
                self._get_range_tree(),
                style,
                self._create_ga_in,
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
                numbered=True,
                start_range=start_range([node], style),
                has_room=lambda request: fit_from_start(
                    request,
                    lambda _row: self._find_range(node.id),
                    self._get_range_tree(),
                    style,
                ),
                limit=_address_room(node),
            ),
            add,
            self._notify,
            start_with=node.range_start if free else 0,
        )

    def _no_address_group(self, tree: "list[GroupRangeInfo]") -> str:
        """Why no group address can be added from the panel: no group holds any ("" when one
        does)."""
        return "" if address_groups(tree, self._style()) else S.SPACES_FN_NO_GROUP

    def _start_add_group_addresses_to(self, tree: "list[GroupRangeInfo]") -> None:
        """ "Add Group Addresses" from the panel: the group each row's go into is chosen in the
        dialog, at first the selected group (or the group of the selected group address)."""
        style = self._style()
        groups = address_groups(tree, style)
        if not groups:
            return
        first = next(
            (
                g
                for g in groups
                if g.id == self._selected_range_id
                or any(ga.id == self._selection.lead for ga in g.group_addresses)
            ),
            groups[0],
        )
        choice = AddChoice(
            S.SPACES_FN_GA_GROUP,
            [(str(g.id), group_text(g)) for g in groups],
            str(first.id),
        )
        free = style is GroupAddressStyle.FREE
        target = M.PANEL_GROUP_ADDRESSES

        def has_room(request: AddRequest) -> bool:
            now = self._get_range_tree()
            return fit_from_start(
                request, group_choice(address_groups(now, style)), now, style
            )

        def add(request: AddRequest) -> None:
            now = self._get_range_tree()
            add_group_addresses(
                request,
                group_choice(address_groups(now, style)),
                now,
                style,
                self._create_ga_in,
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
                numbered=True,
                start_range=lambda rows: chosen_start_range(groups, rows, style),
                has_room=has_room,
            ),
            add,
            self._notify,
            choice,
            start_with=first.range_start if free else 0,
        )

    def _start_add_free_ranges(self, parent: "GroupRangeInfo | None") -> None:
        """ "Add Group Ranges" of the Free style, at the top or in ``parent``: each row's ranges
        span its Capacity (1024 at the top, a quarter of the parent in one), placed as
        "Generate Addresses" says ("Start with" is the first address)."""
        create = self._on_create_free_range
        if create is None:
            return
        low, high = (
            (1, 0xFFFF) if parent is None else (parent.range_start, parent.range_end)
        )
        capacity = (
            _FREE_RANGE_CAPACITY
            if parent is None
            else max(1, (parent.range_end - parent.range_start) // 4)
        )
        parent_id = parent.id if parent is not None else None
        target = M.PANEL_GROUP_ADDRESSES if parent is None else parent.name

        def spans() -> list[tuple[int, int]]:
            siblings = self._get_range_tree()
            if parent is not None:
                siblings = (self._find_range(parent.id) or parent).children
            return [(n.range_start, n.range_end) for n in siblings]

        def place(
            request: AddRequest, row: AddRow, taken: list[tuple[int, int]]
        ) -> int | None:
            return place_range(
                low, high, taken, row.capacity, request.allocation, request.start_with
            )

        def has_room(request: AddRequest) -> bool:
            taken = spans()
            for row in request.rows:
                for _ in range(row.count):
                    start = place(request, row, taken)
                    # Without room from there on it is the lowest place.
                    if start is None or start < request.start_with:
                        return False
                    taken.append((start, start + row.capacity - 1))
            return True

        def add(request: AddRequest) -> None:
            if parent is not None and self._range_deleted(parent.id):
                self._notify(M.ELEMENT_DELETED)
                return
            taken = spans()

            def add_one(row: AddRow) -> str | None:
                start = place(request, row, taken)
                if start is None:
                    return M.ADD_LIMIT_REACHED
                end = start + row.capacity - 1
                try:
                    created = create(
                        parent_id,
                        row.name.strip() or M.GA_DEFAULT_GROUP_RANGE,
                        start,
                        end,
                    )
                except ValueError as error:
                    return str(error)
                if created is not None:
                    self._added.append(("group_range", created))
                taken.append((start, end))
                return None

            add_rows(
                request,
                M.HISTORY_EV_ADDED_GROUP_RANGES,
                target,
                add_one,
                self._one_undo_step,
                self._notify,
            )

        start_add(
            lambda: self._adder.open(
                S.GA_TITLE_GROUP_RANGES,
                target,
                add,
                default_name=M.GA_DEFAULT_GROUP_RANGE,
                numbered=True,
                start_range=(low, high),
                has_room=has_room,
                capacity=capacity,
            ),
            add,
            self._notify,
            start_with=low,
            capacity=capacity,
        )

    def _free_ranges_enabled(self) -> bool:
        """Group ranges of any span: the Free style."""
        return self._on_create_free_range is not None and self._free()

    def _free(self) -> bool:
        """Whether the project has the Free style: ranges of any span, anywhere."""
        return (
            self._group_style is not None
            and self._group_style() is GroupAddressStyle.FREE
        )

    def _inside_any(self, range_id: int, ids: "Iterable[int]") -> bool:
        """Whether the range ``range_id`` is one of the ranges ``ids`` or in one of them."""
        for ident in ids:
            node = self._find_range(ident)
            if node is not None and _contains_range(node, range_id):
                return True
        return False

    @staticmethod
    def _depths(tree: "list[GroupRangeInfo]") -> dict[int, int]:
        """How deep each range of ``tree`` is (0 at the top)."""
        depths: dict[int, int] = {}

        def walk(nodes: "list[GroupRangeInfo]", depth: int) -> None:
            for node in nodes:
                depths[node.id] = depth
                walk(node.children, depth + 1)

        walk(tree, 0)
        return depths

    def _find_range(self, range_id: int) -> "GroupRangeInfo | None":
        """The group ``range_id`` as the tree shows it now."""
        stack = list(self._get_range_tree())
        while stack:
            node = stack.pop()
            if node.id == range_id:
                return node
            stack.extend(node.children)
        return None

    def _range_deleted(self, range_id: int) -> bool:
        """Whether the group ``range_id`` is gone. Not known, so False, while another thread holds
        the project."""
        with self._reading() as real:
            return real and self._find_range(range_id) is None

    def _render_delete_range_popup(self) -> None:
        if self._on_remove_range is None:
            return
        if not begin_dialog(S.GA_FOLDER_DELETE, width=QUESTION_WIDTH):
            return
        if self._range_deleted(self._popup_range_id):
            # Deleted elsewhere (over MCP) while the question was open.
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.GA_FOLDER_DELETE_CONFIRM)
        clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
        if clicked == 0:
            self._on_remove_range(self._popup_range_id)
            imgui.close_current_popup()
        if clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_assignments(self) -> None:
        count = len(self._selected_gas())
        if count > 1:
            imgui.text_disabled(S.GA_SELECTED(count).format(count=count))
            return
        lead = self._selection.lead
        if lead is None:
            imgui.text_disabled(S.GA_ASSIGNED_OBJECTS)
            return
        if self._selected_ga_named != lead:
            # Its row was not drawn yet: its group is closed.
            for _, ga in shown_addresses(self._get_range_tree(), None):
                if ga.id == lead:
                    self._name_selected(ga)
        # The description shows in the tree (behind its icon when long) and in the details.
        if self._link_objects_dialog is not None:
            imgui.align_text_to_frame_padding()
        imgui.text_disabled(self._selected_ga_text)
        if self._link_objects_dialog is not None:
            # Beside it where there is room: on a phone the list has little.
            same_line_if_fits(button_width(S.GA_LINK_OBJECTS))
            if imgui.button(f"{S.GA_LINK_OBJECTS}{TOOLBAR_ID}"):
                self._link_objects_dialog.open(self._get_range_tree(), (lead,))
        if self._selected_ga_comment:
            imgui.text_wrapped(f"{S.GA_COMMENT}: {self._selected_ga_comment}")

        self._linked_objects.render(lead)

    def _hover_object_lines(self, ga_id: int) -> list[str]:
        """The group address's linked objects as ``device — object`` lines (sending ones marked),
        cached per revision and hovered id so the DB-backed getter runs once per hovered row, not
        every frame."""
        key = (self._get_revision(), ga_id)
        if key == self._hover_key:
            return self._hover_objects
        names = self._com_object_names()
        assignments = self._linked_objects.sorted_links(ga_id)
        lines: list[str] = []
        for a in assignments[:_HOVER_OBJECT_LIMIT]:
            entry = names.get(a.com_object_id)
            device_label, co_name = (entry.device, entry.name) if entry else ("?", "?")
            marker = "» " if a.is_sending else ""
            lines.append(f"{marker}{device_label}  —  {co_name}")
        if len(assignments) > _HOVER_OBJECT_LIMIT:
            lines.append("…")
        self._hover_key, self._hover_objects = key, lines
        return lines

    def _com_object_names(self) -> dict[int, ObjectNames]:
        """Every com-object, by its db id, as the lists name it. Cached by revision
        and device-list identity."""
        devices = self._get_devices()
        key = (self._get_revision(), id(devices))
        if key == self._com_names_key:
            return self._com_names_cache
        names: dict[int, ObjectNames] = {}
        for index, device in enumerate(devices):
            label = linked_device_text(device)
            for co in device.com_objects:
                if co.db_id is not None:
                    names[co.db_id] = ObjectNames(
                        label,
                        com_object_display_name(co),
                        device.node_id,
                        (index, co.number),
                    )
        self._com_names_cache = names
        self._com_names_key = key
        return names


def _uses_text(
    uses: "Iterable[GroupAddressUse]", integration_label: Callable[[str], str]
) -> str:
    """What uses a group address other than group objects, a line each."""
    return "\n".join(_use_text(use, integration_label) for use in uses)


def _use_text(use: "GroupAddressUse", integration_label: Callable[[str], str]) -> str:
    match use.kind:
        case "tunnel":
            return S.GA_USE_TUNNEL.format(device=use.name)
        case "function":
            return S.GA_USE_FUNCTION.format(name=use.name)
        case "another_program":
            marked = S.GA_WRITTEN_BY_ANOTHER_PROGRAM
            return f"{marked} ({use.name})" if use.name else marked
        case _:
            return integration_label(use.kind)


def _contains_range(node: "GroupRangeInfo", range_id: int) -> bool:
    """Whether ``range_id`` is ``node`` or a range in it."""
    return node.id == range_id or any(
        _contains_range(child, range_id) for child in node.children
    )


def _forced_on(node: "GroupRangeInfo") -> bool:
    """Whether a group's Security is on: its own, or that of a group above it that forces one."""
    forced = node.forced_by
    return (forced.mode if forced is not None else node.security_mode) == "On"


def _style_text(style: "GroupAddressStyle") -> str:
    from xknxeditor.proj.core.addressing import GroupAddressStyle

    return {
        GroupAddressStyle.THREE_LEVEL: S.GA_STYLE_THREE_LEVEL,
        GroupAddressStyle.TWO_LEVEL: S.GA_STYLE_TWO_LEVEL,
        GroupAddressStyle.FREE: S.GA_STYLE_FREE,
    }[style]


def _left_out_text(
    invalid: Sequence[str],
    swallowed: Sequence[str],
    repeated: Sequence[str],
    columns: Sequence[str],
    unknown_types: Sequence[str],
) -> str:
    """The lines of an import's result on the addresses that are not valid, lost to a stray
    quotation mark or repeated, and on the columns and data types that were not taken over."""
    text = ""
    if invalid:
        text += "\n" + S.GA_IMPORT_INVALID(len(invalid)).format(
            count=len(invalid), addresses=_first_of(invalid)
        )
    if swallowed:
        text += "\n" + S.GA_IMPORT_SWALLOWED(len(swallowed)).format(
            count=len(swallowed), addresses=_first_of(swallowed)
        )
    if repeated:
        text += "\n" + S.GA_IMPORT_REPEATED.format(addresses=_first_of(repeated))
    if columns:
        text += "\n" + S.GA_IMPORT_LEFT_OUT_COLUMNS.format(columns=_first_of(columns))
    if unknown_types:
        text += "\n" + S.GA_IMPORT_UNKNOWN_TYPES.format(
            data_types=_first_of(unknown_types)
        )
    return text


def _first_of(entries: Sequence[str]) -> str:
    """The first of ``entries`` and how many more there are."""
    text = ", ".join(entries[:_IMPORT_LIST_LIMIT])
    more = len(entries) - _IMPORT_LIST_LIMIT
    return f"{text} {S.GA_IMPORT_MORE.format(count=more)}" if more > 0 else text
