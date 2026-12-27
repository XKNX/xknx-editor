"""The group addresses assigned to the tunnels of an IP interface, and its other bus interfaces
such as a USB port: listed per interface, and chosen in a dialog. They are what a program that is
connected through the interface uses (Home Assistant, a visualisation), so the couplers let them
through to it. Those that Home Assistant uses can be suggested, and the dialog shows how many
group addresses each coupler lets through before and after the change."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_addresses import group_text
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    dialog_room,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    text_table_height,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from editor_gui.widgets.tree import (
    begin_tree_area,
    label_offset,
    leaf_rows,
    tree_node,
)
from editor_gui.widgets.x_button import x_button

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        CouplerRouting,
        SuggestedGroupAddresses,
    )
    from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

# The dialog's width and the height of its tree, at 100 % scaling.
_DIALOG_WIDTH = 560.0
_TREE_HEIGHT = 380.0
# The least the tree gets on a small screen, the most rows of couplers shown without scrolling,
# and the width below which their table scrolls sideways.
_MIN_TREE_HEIGHT = 100.0
_COUPLER_ROWS = 4
_COUPLER_TABLE_WIDTH = 240.0

# Assigns and removes group addresses (node id, the interface's ref id, ids to add, ids to
# remove) in one undo step; the message when it is refused.
type ChangeGroupAddresses = Callable[
    [int, str, Collection[int], Collection[int]], str | None
]

# How many group addresses each coupler routes before and after such a change, which is not made
# (the same arguments); None while the project is busy.
type CouplerRoutingPreview = Callable[
    [int, str, frozenset[int], frozenset[int]], list[CouplerRouting] | None
]
# What Home Assistant uses and the tunnel lacks; None when that is not known.
type SuggestGroupAddresses = Callable[
    [BusInterfaceInfo], SuggestedGroupAddresses | None
]


@dataclass(frozen=True)
class _Group:
    """A main or middle group with what the filter leaves of it."""

    id: int
    label: str
    groups: list[_Group]
    addresses: list[tuple[int, str]]
    ids: frozenset[int]  # of all group addresses in it, its groups' included


def _groups(
    nodes: list[GroupRangeInfo],
    needle: str,
    only: Mapping[int, tuple[str, ...]] | None = None,
) -> list[_Group]:
    """The groups of ``nodes`` that have a group address matching ``needle`` (all of a group
    whose own label matches), with only those. ``only``: of these group addresses, by id, each
    shown with what uses it."""
    found: list[_Group] = []
    for node in nodes:
        label = group_text(node)
        below = "" if needle in label.lower() else needle
        groups = _groups(node.children, below, only)
        addresses = [
            (ga.id, text)
            for ga in node.group_addresses
            if (only is None or ga.id in only)
            and below in (text := _address_text(ga, only)).lower()
        ]
        ids = frozenset(i for i, _text in addresses).union(*(g.ids for g in groups))
        if ids:
            found.append(_Group(node.id, label, groups, addresses, ids))
    return found


def _address_text(
    ga: GroupAddressInfo, users: Mapping[int, tuple[str, ...]] | None
) -> str:
    text = f"{ga.text}  {ga.name}"
    names = ", ".join(users.get(ga.id, ())) if users else ""
    return f"{text}  ({names})" if names else text


def _in_use(interface: BusInterfaceInfo) -> bool:
    """Whether the interface's group addresses count for the filter tables."""
    return interface.index == 0 or interface.address is not None


def interface_label(interface: BusInterfaceInfo) -> str:
    """The interface as the list names it: its number among the additional addresses, its kind,
    individual address and name ("#1  Tunnel 1.1.251  Home Assistant")."""
    address = interface.address or "-"
    kind = {
        "USB": S.TUNNEL_GAS_USB,
        "Routing": S.CONFIGURE_IP_SECURE_ROUTING,
        "Internal": S.TUNNEL_GAS_INTERNAL,
    }.get(interface.access)
    parts = [
        f"#{interface.index}" if interface.index else "",
        S.CONFIGURE_IP_SECURE_TUNNEL.format(address=address)
        if kind is None
        else f"{kind} {address}",
        interface.name,
    ]
    return "  ".join(part for part in parts if part)


def _wrapped(text: str, color: imgui.ImVec4) -> None:
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _not_in_project(count: int) -> str:
    return S.TUNNEL_GAS_NOT_IN_PROJECT(count).format(count=count)


def _hint(text: str) -> None:
    _wrapped(text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))


def _error(text: str) -> None:
    _wrapped(text, status_color("error"))


class TunnelGroupAddresses:
    """The list of a device's bus interfaces with their group addresses, and the dialog that
    changes those of one."""

    def __init__(
        self,
        get_interfaces: Callable[[int], list[BusInterfaceInfo]],
        get_range_tree: Callable[[], list[GroupRangeInfo]],
        change: ChangeGroupAddresses,
        coupler_routing: CouplerRoutingPreview = lambda _n, _r, _a, _d: [],
        suggest: SuggestGroupAddresses = lambda _interface: None,
    ) -> None:
        self._get_interfaces = get_interfaces
        self._get_range_tree = get_range_tree
        self._change = change
        self._coupler_routing = coupler_routing
        self._suggest = suggest
        self._node_id: int | None = None
        self._error = ""  # why the last removal in the list was refused
        # The dialog, open while it has an interface: that one, as last read, and what the user ticked
        # (True) or unticked (False) there against what is assigned.
        self._interface: BusInterfaceInfo | None = None
        self._choice: dict[int, bool] = {}
        # What Home Assistant used when the dialog was opened to suggest it: only that is shown.
        self._suggested: SuggestedGroupAddresses | None = None
        # The couplers as last read, shown while the project is busy.
        self._couplers: list[CouplerRouting] = []
        self._filter = ""
        self._dialog_error = ""
        # The groups shown, by filter text, with the tree they were made from.
        self._shown: dict[str, tuple[list[GroupRangeInfo], list[_Group]]] = {}

    def reset(self) -> None:
        """Forget everything: another project is open."""
        self._node_id = None
        self._error = ""
        self._close()

    def _close(self) -> None:
        self._interface = None
        self._choice = {}
        self._suggested = None
        self._couplers = []
        self._filter = ""
        self._dialog_error = ""
        self._shown = {}

    def _follow(self, node_id: int) -> None:
        if self._node_id != node_id:
            self.reset()
            self._node_id = node_id

    # -- the list ----------------------------------------------------------

    def render_list(self, node_id: int) -> None:
        """Every bus interface of the device with its group addresses."""
        self._follow(node_id)
        _hint(S.TUNNEL_GAS_HINT)
        if self._error:
            _error(self._error)
        for interface in self._get_interfaces(node_id):
            imgui.push_id(interface.ref_id)
            self._render_interface(node_id, interface)
            imgui.pop_id()

    def _render_interface(self, node_id: int, interface: BusInterfaceInfo) -> None:
        assigned = interface.group_addresses
        # The id stays while the address, the name and the count change.
        opened = tree_node(
            f"{interface_label(interface)} ({len(assigned)})###interface"
        )
        if not _in_use(interface) and (opened or assigned):
            # Below the row's label, as the rest of an open one.
            shift = 0.0 if opened else label_offset()
            if shift:
                imgui.indent(shift)
            _hint(S.TUNNEL_GAS_NOT_IN_USE)
            if shift:
                imgui.unindent(shift)
        if not opened:
            return
        if imgui.button(S.TUNNEL_GAS_ASSIGN):
            self._open(interface)
        self._render_suggest(interface)
        if not assigned:
            imgui.text_disabled(S.TUNNEL_GAS_NONE)
        size = imgui.get_frame_height()
        rows = sorted(assigned, key=lambda ga: ga.raw)
        clipper = imgui.ListClipper()
        # In whole pixels, as imgui places the rows (see checkbox_row_height).
        clipper.begin(len(rows), float(int(imgui.get_frame_height_with_spacing())))
        while clipper.step():
            for ga in rows[clipper.display_start : clipper.display_end]:
                if x_button(f"remove{ga.id}", imgui.ImVec2(size, size)):
                    self._error = (
                        self._change(node_id, interface.ref_id, (), (ga.id,)) or ""
                    )
                if imgui.is_item_hovered():
                    imgui.set_tooltip(S.TUNNEL_GAS_REMOVE)
                imgui.same_line()
                imgui.align_text_to_frame_padding()
                text_clipped_tooltip(f"{ga.address}  {ga.name}")
        imgui.tree_pop()

    def _render_suggest(self, interface: BusInterfaceInfo) -> None:
        """The button that suggests what Home Assistant uses, or that nothing of it is missing."""
        suggested = self._suggest(interface)
        if suggested is None:
            return
        if suggested.users:
            same_line_if_fits(button_width(S.TUNNEL_GAS_SUGGEST))
            if imgui.button(S.TUNNEL_GAS_SUGGEST):
                self._open(interface, suggested)
            return
        _hint(S.TUNNEL_GAS_NOTHING_MISSING)
        if suggested.not_in_project:
            _hint(_not_in_project(suggested.not_in_project))

    # -- the dialog --------------------------------------------------------

    def _open(
        self,
        interface: BusInterfaceInfo,
        suggested: SuggestedGroupAddresses | None = None,
    ) -> None:
        """Open the dialog for ``interface``, with all of ``suggested`` ticked and only that
        shown. What Home Assistant uses from then on is not added: only what the user saw is
        assigned."""
        self._close()
        self._error = ""
        self._interface = interface
        if suggested is not None:
            self._suggested = suggested
            self._choice = dict.fromkeys(suggested.users, True)

    def render_dialog(self, node_id: int) -> None:
        """The dialog; call once per frame in the window of the list, also while the list is
        closed."""
        self._follow(node_id)
        # The id stays when the language changes.
        suggested = self._suggested
        title = S.TUNNEL_GAS_TITLE if suggested is None else S.TUNNEL_GAS_SUGGEST_TITLE
        popup = f"{title}###tunnel_group_addresses"
        interface = self._interface
        if interface is None:
            return
        if closed_by_error(popup):
            self._close()
            return
        # Also again when the panel was not drawn for a while, which closes it in imgui: a
        # background task that holds the project leaves the panel without a device. What was
        # ticked is still there.
        if not imgui.is_popup_open(popup):
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=_DIALOG_WIDTH):
            return
        # Read again, as it can change while the dialog is open (undo, MCP, another browser).
        # Missing when the project got busy in this frame: the last one stays shown then.
        now = next(
            (i for i in self._get_interfaces(node_id) if i.ref_id == interface.ref_id),
            None,
        )
        if now is not None:
            interface = self._interface = now
        assigned = {ga.id for ga in interface.group_addresses}
        tree = self._get_range_tree()
        imgui.text_wrapped(interface_label(interface))
        if not _in_use(interface):
            _hint(S.TUNNEL_GAS_NOT_IN_USE)
        if suggested is None:
            _hint(S.TUNNEL_GAS_SNAPSHOT)
        else:
            _hint(S.TUNNEL_GAS_SUGGEST_HINT)
            if suggested.not_in_project:
                _hint(_not_in_project(suggested.not_in_project))
        # Enter ends the typing in the filter. It must not press Apply in the same frame, which
        # would also assign what the filter hides.
        entered = imgui.is_any_item_active() and (
            imgui.is_key_pressed(imgui.Key.enter)
            or imgui.is_key_pressed(imgui.Key.keypad_enter)
        )
        self._filter = filter_box("##tunnel_gas_filter", S.GA_FILTER_HINT, self._filter)
        everything = self._matching(tree, "")
        existing = frozenset[int]().union(*(group.ids for group in everything))
        ticked = {
            ga_id
            for ga_id in assigned | self._choice.keys()
            if self._choice.get(ga_id, True) and ga_id in existing
        }
        add = ticked - assigned
        remove = (assigned & existing) - ticked
        if now is not None:
            routing = self._coupler_routing(
                node_id, interface.ref_id, frozenset(add), frozenset(remove)
            )
            if routing is not None:
                self._couplers = routing
        count = (
            f"{len(ticked)}/{len(existing)}"
            if suggested is not None
            else str(len(ticked))
        )
        imgui.text_disabled(f"{S.FILTER_TABLE_GROUP_ADDRESSES} ({count})")
        height = min(px(_TREE_HEIGHT), dialog_room() - self._height_below_tree())
        # An area of its own for what is suggested: its groups start open.
        area = "##tunnel_gas_tree" if suggested is None else "##tunnel_gas_suggested"
        if begin_tree_area(area, max(height, px(_MIN_TREE_HEIGHT))):
            needle = self._filter.strip().lower()
            for group in self._matching(tree, needle) if needle else everything:
                self._render_group(group, assigned, ticked, bool(needle))
        imgui.end_child()
        self._render_couplers()
        if self._dialog_error:
            _error(self._dialog_error)
        clicked = dialog_buttons(
            S.TUNNEL_GAS_APPLY,
            S.BTN_CANCEL,
            enabled=[now is not None and bool(add or remove), True],
        )
        if clicked == 0 and entered:
            clicked = None
        if clicked == 0:
            # Refused, the dialog stays with what was ticked.
            self._dialog_error = (
                self._change(node_id, interface.ref_id, sorted(add), sorted(remove))
                or ""
            )
        if clicked == 1 or (clicked == 0 and not self._dialog_error):
            self._close()
            imgui.close_current_popup()
        end_dialog()

    def _height_below_tree(self) -> float:
        """What the couplers and the message of a refused change take below the tree."""
        style = imgui.get_style()
        line = imgui.get_text_line_height() + style.item_spacing.y
        if self._couplers:
            rows = min(len(self._couplers), _COUPLER_ROWS)
            height = text_table_height(rows, _COUPLER_TABLE_WIDTH) + line
        else:
            height = self._text_height(S.TUNNEL_GAS_NO_COUPLERS)
        # The spacing above them, and that of the table.
        height += 2 * style.item_spacing.y
        return height + (
            self._text_height(self._dialog_error) if self._dialog_error else 0.0
        )

    @staticmethod
    def _text_height(text: str) -> float:
        width = imgui.get_content_region_avail().x
        size = imgui.calc_text_size(text, wrap_width=width)
        return size.y + imgui.get_style().item_spacing.y

    def _render_couplers(self) -> None:
        """How many group addresses each coupler lets through before and after the change."""
        imgui.spacing()
        if not self._couplers:
            _hint(S.TUNNEL_GAS_NO_COUPLERS)
            return
        imgui.text_disabled(S.TUNNEL_GAS_COUPLERS)
        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.scroll_y
        )
        rows = min(len(self._couplers), _COUPLER_ROWS)
        size = imgui.ImVec2(0.0, text_table_height(rows, _COUPLER_TABLE_WIDTH))
        if not begin_data_table(
            "tunnel_gas_couplers", 3, flags, size, min_width=_COUPLER_TABLE_WIDTH
        ):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(S.TUNNEL_GAS_COUPLER, stretch, 0.6)
        imgui.table_setup_column(S.TUNNEL_GAS_BEFORE, stretch, 0.2)
        imgui.table_setup_column(S.TUNNEL_GAS_AFTER, stretch, 0.2)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(self._couplers))
        while clipper.step():
            for row in self._couplers[clipper.display_start : clipper.display_end]:
                imgui.table_next_row()
                imgui.table_next_column()
                text_clipped_tooltip(f"{row.address}  {row.name}")
                imgui.table_next_column()
                imgui.text(str(row.before))
                imgui.table_next_column()
                if row.after == row.before:
                    imgui.text(str(row.after))
                else:
                    change = f"{row.after} ({row.after - row.before:+d})"
                    imgui.text_colored(status_color("info"), change)
        imgui.end_table()

    def _matching(self, tree: list[GroupRangeInfo], needle: str) -> list[_Group]:
        """:func:`_groups`, made again only for another tree or filter text."""
        kept = self._shown.get(needle)
        if kept is None or kept[0] is not tree:
            # Of the unfiltered tree and the last filter text.
            self._shown = {k: v for k, v in self._shown.items() if not k}
            only = self._suggested.users if self._suggested is not None else None
            kept = self._shown[needle] = (tree, _groups(tree, needle, only))
        return kept[1]

    def _tick(self, ids: Collection[int], assigned: set[int], value: bool) -> None:
        for ga_id in ids:
            if (ga_id in assigned) == value:
                self._choice.pop(ga_id, None)
            else:
                self._choice[ga_id] = value

    def _render_group(
        self, group: _Group, assigned: set[int], ticked: set[int], filtered: bool
    ) -> None:
        """A group with its checkbox, which ticks all of its group addresses shown, or none when
        they all are ticked already."""
        count = len(group.ids & ticked)
        everything = count == len(group.ids)
        # In a group, so that its row starts at the top, not where the lowered checkbox does.
        imgui.begin_group()
        if count and not everything:
            imgui.push_item_flag(imgui.ItemFlags_.mixed_value, True)
        changed, _ = checkbox(f"##group{group.id}", everything, centred=True)
        if count and not everything:
            imgui.pop_item_flag()
        imgui.end_group()
        if changed:
            self._tick(group.ids, assigned, not everything)
        imgui.same_line()
        if filtered:
            imgui.set_next_item_open(True)
        elif self._suggested is not None:
            imgui.set_next_item_open(True, imgui.Cond_.once)
        # The id stays while the count changes.
        if not tree_node(f"{group.label} ({count}/{len(group.ids)})###node{group.id}"):
            return
        for child in group.groups:
            self._render_group(child, assigned, ticked, filtered)
        if group.addresses:
            self._render_addresses(group, assigned, ticked)
        imgui.tree_pop()

    def _render_addresses(
        self, group: _Group, assigned: set[int], ticked: set[int]
    ) -> None:
        with leaf_rows():
            # A tree row leaves no room below it, the checkboxes have some between them.
            imgui.dummy(imgui.ImVec2(0.0, 0.0))
            clipper = imgui.ListClipper()
            clipper.begin(len(group.addresses), checkbox_row_height())
            while clipper.step():
                shown = slice(clipper.display_start, clipper.display_end)
                for ga_id, text in group.addresses[shown]:
                    changed, value = checkbox(f"{text}###ga{ga_id}", ga_id in ticked)
                    if changed:
                        self._tick((ga_id,), assigned, value)
