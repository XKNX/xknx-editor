"""The group addresses assigned to the tunnels of an IP interface, and its other bus interfaces
such as a USB port: listed per interface, and chosen in a dialog. They are what a program that is
connected through the interface uses (Home Assistant, a visualisation), so the couplers let them
through to it."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_addresses import group_text
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.dialog import (
    begin_dialog,
    dialog_buttons,
    dialog_room,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.text_util import text_clipped_tooltip
from editor_gui.widgets.tree import (
    begin_tree_area,
    label_offset,
    leaf_rows,
    tree_node,
)
from editor_gui.widgets.x_button import x_button

if TYPE_CHECKING:
    from editor_gui.plugins.project.service import BusInterfaceInfo
    from xknxeditor.proj.core.service import GroupRangeInfo

# The dialog's width and the height of its tree, at 100 % scaling.
_DIALOG_WIDTH = 560.0
_TREE_HEIGHT = 380.0

# Assigns and removes group addresses (node id, the interface's ref id, ids to add, ids to
# remove) in one undo step; the message when it is refused.
type ChangeGroupAddresses = Callable[
    [int, str, Collection[int], Collection[int]], str | None
]


@dataclass(frozen=True)
class _Group:
    """A main or middle group with what the filter leaves of it."""

    id: int
    label: str
    groups: list[_Group]
    addresses: list[tuple[int, str]]
    ids: frozenset[int]  # of all group addresses in it, its groups' included


def _groups(nodes: list[GroupRangeInfo], needle: str) -> list[_Group]:
    """The groups of ``nodes`` that have a group address matching ``needle`` (all of a group
    whose own label matches), with only those."""
    found: list[_Group] = []
    for node in nodes:
        label = group_text(node)
        below = "" if needle in label.lower() else needle
        groups = _groups(node.children, below)
        addresses = [
            (ga.id, text)
            for ga in node.group_addresses
            if below in (text := f"{ga.text}  {ga.name}").lower()
        ]
        ids = frozenset(i for i, _text in addresses).union(*(g.ids for g in groups))
        if ids:
            found.append(_Group(node.id, label, groups, addresses, ids))
    return found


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
    ) -> None:
        self._get_interfaces = get_interfaces
        self._get_range_tree = get_range_tree
        self._change = change
        self._node_id: int | None = None
        self._error = ""  # why the last removal in the list was refused
        # The dialog, open while it has an interface: that one, as last read, and what the user ticked
        # (True) or unticked (False) there against what is assigned.
        self._interface: BusInterfaceInfo | None = None
        self._choice: dict[int, bool] = {}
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
            self._close()
            self._error = ""
            self._interface = interface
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

    # -- the dialog --------------------------------------------------------

    def render_dialog(self, node_id: int) -> None:
        """The dialog; call once per frame in the window of the list, also while the list is
        closed."""
        self._follow(node_id)
        # The id stays when the language changes.
        popup = f"{S.TUNNEL_GAS_TITLE}###tunnel_group_addresses"
        interface = self._interface
        if interface is None:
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
        _hint(S.TUNNEL_GAS_SNAPSHOT)
        self._filter = filter_box("##tunnel_gas_filter", S.GA_FILTER_HINT, self._filter)
        everything = self._matching(tree, "")
        existing = frozenset[int]().union(*(group.ids for group in everything))
        ticked = {
            ga_id
            for ga_id in assigned | self._choice.keys()
            if self._choice.get(ga_id, True) and ga_id in existing
        }
        imgui.text_disabled(f"{S.FILTER_TABLE_GROUP_ADDRESSES} ({len(ticked)})")
        height = min(px(_TREE_HEIGHT), dialog_room(120.0))
        if begin_tree_area("##tunnel_gas_tree", height):
            needle = self._filter.strip().lower()
            for group in self._matching(tree, needle) if needle else everything:
                self._render_group(group, assigned, ticked, bool(needle))
        imgui.end_child()
        if self._dialog_error:
            _error(self._dialog_error)
        add = ticked - assigned
        remove = (assigned & existing) - ticked
        clicked = dialog_buttons(
            S.TUNNEL_GAS_APPLY,
            S.BTN_CANCEL,
            enabled=[now is not None and bool(add or remove), True],
        )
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

    def _matching(self, tree: list[GroupRangeInfo], needle: str) -> list[_Group]:
        """:func:`_groups`, made again only for another tree or filter text."""
        kept = self._shown.get(needle)
        if kept is None or kept[0] is not tree:
            # Of the unfiltered tree and the last filter text.
            self._shown = {k: v for k, v in self._shown.items() if not k}
            kept = self._shown[needle] = (tree, _groups(tree, needle))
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
