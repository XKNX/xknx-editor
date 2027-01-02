from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import io_guarded
from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.plugins.project.medium_text import (
    segment_display_name,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    line_display_name,
)
from xknxeditor.proj.core.medium import (
    MEDIUM_TP,
)
from xknxeditor.proj.core.space_rules import holds_devices

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import (
        SpaceInfo,
    )

__all__ = ["NavigationMixin", "ObjectRequest", "_NavigationState", "_stored_kind"]


def _stored_kind(kind: str) -> str:
    """The kind the project stores an element's status, comment and description under: the
    backbone is area 0."""
    return "area" if kind == "backbone" else kind


@dataclass(frozen=True, eq=False)
class ObjectRequest:
    """The group object (its database id) of a device to show in the Group Objects tab; None: all
    of the device without a link."""

    node_id: int
    com_object_id: int | None


@dataclass
class _NavigationState:
    """One-shot panel requests and persistent catalog targets for the current project."""

    requested_ga_id: int | None = None
    requested_range_id: int | None = None
    requested_topology: tuple[str, int] | None = None
    focus_topology_requested: bool = False
    requested_object: "ObjectRequest | None" = None
    focus_editor_requested: bool = False
    focus_group_addresses_requested: bool = False
    requested_building_element: tuple[str, int] | None = None
    focus_buildings_requested: bool = False
    focus_bus_diagram_requested: bool = False
    bus_diagram_request: tuple[int, str] | None = None
    focus_catalog_requested: bool = False
    device_target_segment: int | None = None
    device_target_space: int | None = None


class NavigationMixin(Declared):
    @property
    def selected_device(self) -> Device | None:
        if self._selected_node_id is not None:
            _ = self.devices  # another selected one takes the place of a deleted one
        node_id = self._selected_node_id
        return self.find_device_by_node_id(node_id) if node_id is not None else None

    @selected_device.setter
    def selected_device(self, device: Device | None) -> None:
        new_id = device.node_id if device is not None else None
        requested = self._navigation.requested_object
        if requested is not None and requested.node_id != new_id:
            self._navigation.requested_object = None
        # Selecting a device (also the one already selected) shows its details again.
        self._selected_space_id = None
        self._comment_target = ("device", new_id) if new_id is not None else None
        self._selected_element = None
        # Any single-device select (command palette, Health/Cockpit navigate), also of the device
        # already shown, collapses the multi-selection to just this device; set_multi_selection
        # re-widens it afterwards.
        self._selected_node_ids = {new_id} if new_id is not None else set[int]()
        if new_id != self._selected_node_id:
            self._selected_node_id = new_id
            # Keep the few most-recently-viewed devices' DynamicUI resident (instant toggling);
            # release those that fall out of the small LRU (no-op if they have unsaved edits).
            if new_id is not None:
                if new_id in self._dynui_lru:
                    self._dynui_lru.remove(new_id)
                self._dynui_lru.insert(0, new_id)
                for evicted in self._dynui_lru[self._dynui_keep :]:
                    dev = self.find_device_by_node_id(evicted)
                    if dev is not None:
                        dev.release_dynamic_ui()
                del self._dynui_lru[self._dynui_keep :]
            self._emit("device_selected", device)

    def set_resident_devices(self, count: int) -> None:
        """Keep the evaluated parameters of the ``count`` devices viewed last (at least one);
        those of the others beyond it are dropped now (see Device.release_dynamic_ui)."""
        self._dynui_keep = max(1, count)
        for evicted in self._dynui_lru[self._dynui_keep :]:
            device = self.find_device_by_node_id(evicted)
            if device is not None:
                device.release_dynamic_ui()
        del self._dynui_lru[self._dynui_keep :]

    def _note_dynamic_ui_use(self, device: Device) -> None:
        # By the object: a device built again may be used after the one it replaced.
        self._dynui_used[id(device)] = device

    def _forget_replaced(self, device: Device) -> None:
        """Keep nothing of a device that was built again: many edits in one frame (an MCP batch)
        would else keep an evaluation each until the next one."""
        device.dynamic_ui_used = None
        self._dynui_used.pop(id(device), None)
        self._dynui_idle.pop(id(device), None)
        device.release_dynamic_ui()

    def release_unused_dynamic_ui(self) -> None:
        """Release the evaluated parameters of the devices outside the selection and its last
        viewed devices that nothing used in a whole frame (call once per frame, on the UI thread).
        Whatever reads a device's parameters outside the selection (MCP, a check, another panel)
        keeps them as long as it uses them every frame, like a panel showing the device; after
        that the next use evaluates them again (see Device.release_dynamic_ui). A device nobody
        asks to show any more is not loaded in the background any more either."""
        self._device_loader.end_frame()
        used, self._dynui_used = self._dynui_used, {}
        # A background job (a download evaluating a device) may still note a use in the dict
        # just taken: work on a copy, so it never changes size while it is iterated.
        idle = dict(list(used.items()))
        keep = {*self._dynui_lru, *self._selected_node_ids}
        unused = [d for key, d in list(self._dynui_idle.items()) if key not in idle]
        current = {id(d) for d in self._devices_cache or ()} if unused else set[int]()
        for device in unused:
            if device.node_id in keep and id(device) in current:
                # Selected: released once it is not any more.
                idle[id(device)] = device
            else:
                device.release_dynamic_ui()
        self._dynui_idle = idle

    @property
    def selected_node_ids(self) -> set[int]:
        """All selected devices (their node ids); empty when none is."""
        if self._selected_node_ids:
            _ = self.devices  # those deleted meanwhile leave the selection
        return set(self._selected_node_ids)

    def set_multi_selection(self, primary_id: int | None, node_ids: list[int]) -> None:
        """Set the selection set and its primary (the device the single-device panels track). The
        primary is forced into the set; an empty selection clears everything."""
        ids = set(node_ids)
        if primary_id is not None and primary_id not in ids:
            primary_id = None
        if primary_id is None and ids:
            primary_id = min(ids)
        # Assign the primary first (the setter collapses _selected_node_ids to {primary}), then
        # widen to the full multi-selection set.
        self.selected_device = (
            self.find_device_by_node_id(primary_id) if primary_id is not None else None
        )
        self._selected_node_ids = ids

    def _deselect_deleted(self, existing: Collection[int]) -> None:
        """Take the devices that are not among ``existing`` out of the selection; the others stay
        selected, and one of them is shown when the one shown is gone."""
        self._selected_node_ids = {
            node_id for node_id in self._selected_node_ids if node_id in existing
        }
        shown = self._selected_node_id
        if shown is None or shown in existing:
            return
        self._selected_node_id = min(self._selected_node_ids, default=None)
        if self._comment_target == ("device", shown):
            self._comment_target = (
                ("device", self._selected_node_id)
                if self._selected_node_id is not None
                else None
            )

    def request_group_address(self, ga_id: int) -> None:
        """Ask the Group Addresses panel to select ``ga_id`` (cross-panel navigation, e.g. Health)."""
        self._navigation.requested_ga_id = ga_id

    def take_requested_group_address(self) -> int | None:
        """One-shot: the pending externally-requested group-address selection, then cleared."""
        ga_id = self._navigation.requested_ga_id
        self._navigation.requested_ga_id = None
        return ga_id

    def request_group_range(self, range_id: int) -> None:
        """Ask the Group Addresses panel to show and select the main or middle group (in the Free
        style: the group) ``range_id``."""
        self._navigation.requested_range_id = range_id

    def take_requested_group_range(self) -> int | None:
        """One-shot: the group the Group Addresses panel was asked to show, then cleared."""
        range_id = self._navigation.requested_range_id
        self._navigation.requested_range_id = None
        return range_id

    def request_topology(self, kind: str, element_id: int) -> None:
        """Ask the Topology panel to show and select the "backbone", an "area", a "line" or a
        "segment"."""
        self._navigation.requested_topology = (kind, element_id)

    def take_requested_topology(self) -> tuple[str, int] | None:
        """One-shot: the kind and id of the element the Topology panel was asked to show, then
        cleared."""
        requested = self._navigation.requested_topology
        self._navigation.requested_topology = None
        return requested

    def focus_topology(self) -> None:
        """Ask the Topology tab to come to the front."""
        self._navigation.focus_topology_requested = True

    def take_focus_topology(self) -> bool:
        """One-shot: whether the Topology tab was asked to focus, then cleared."""
        requested = self._navigation.focus_topology_requested
        self._navigation.focus_topology_requested = False
        return requested

    def show_in_tree(self, kind: str, element_id: int) -> None:
        """Show and select an element in its tree, which comes to the front: a "group_address" or
        "group_range", a "space", "function" or "trade", the "backbone", an "area", a "line" or a
        "segment"."""
        if kind == "group_address":
            self.request_group_address(element_id)
            self.focus_group_addresses()
        elif kind == "group_range":
            self.request_group_range(element_id)
            self.focus_group_addresses()
        elif kind in ("space", "function", "trade"):
            self.request_building_element(kind, element_id)
            self.focus_buildings()
        else:
            self.request_topology(kind, element_id)
            self.focus_topology()

    def request_group_object(self, com_object_id: int) -> bool:
        """Select the device of a group object and ask the editor to show the object in the Group
        Objects tab, as soon as it lists it. Whether there is such an object."""
        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return False
        device, _ = entry
        self.selected_device = device
        self._navigation.requested_object = ObjectRequest(device.node_id, com_object_id)
        self.focus_editor()
        return True

    def request_objects_without_link(self, node_id: int) -> bool:
        """Select a device and ask the editor to show its group objects without a link in the Group
        Objects tab. Whether there is such a device, with its product data."""
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return False
        self.selected_device = device
        self._navigation.requested_object = ObjectRequest(node_id, None)
        self.focus_editor()
        return True

    @property
    def requested_group_object(self) -> ObjectRequest | None:
        """The group object to show, until it is shown or another device is selected."""
        return self._navigation.requested_object

    def group_object_shown(self) -> None:
        """The requested group object is shown, or cannot be."""
        self._navigation.requested_object = None

    def focus_editor(self) -> None:
        """Ask the editor tab to come to the front (after selecting a device from another view)."""
        self._navigation.focus_editor_requested = True

    def take_focus_editor(self) -> bool:
        """One-shot: whether the editor tab was asked to focus, then cleared."""
        requested = self._navigation.focus_editor_requested
        self._navigation.focus_editor_requested = False
        return requested

    def focus_group_addresses(self) -> None:
        """Ask the Group Addresses tab to come to the front (e.g. clicking a linked GA)."""
        self._navigation.focus_group_addresses_requested = True

    def take_focus_group_addresses(self) -> bool:
        """One-shot: whether the Group Addresses tab was asked to focus, then cleared."""
        requested = self._navigation.focus_group_addresses_requested
        self._navigation.focus_group_addresses_requested = False
        return requested

    def request_building_element(self, kind: str, element_id: int) -> None:
        """Ask the Buildings panel to show and select a building part (``kind`` "space"), a
        function ("function") or a trade ("trade")."""
        self._navigation.requested_building_element = (kind, element_id)

    def take_requested_building_element(self) -> tuple[str, int] | None:
        """One-shot: the kind and id of the element the Buildings panel was asked to select, then
        cleared."""
        requested = self._navigation.requested_building_element
        self._navigation.requested_building_element = None
        return requested

    def focus_buildings(self) -> None:
        """Ask the Buildings tab to come to the front."""
        self._navigation.focus_buildings_requested = True

    def take_focus_buildings(self) -> bool:
        """One-shot: whether the Buildings tab was asked to focus, then cleared."""
        requested = self._navigation.focus_buildings_requested
        self._navigation.focus_buildings_requested = False
        return requested

    def show_segment(self, segment_id: int) -> None:
        """Bring the Topology to the front with a segment selected: a line's main segment as its
        line, a main line's as its area or the backbone. One that is gone is left alone."""
        for area in self.get_areas():
            for line in self.get_lines(area.id):
                if segment_id == line.main_segment_id:
                    if line.line_number:
                        element = ("line", line.id)
                    else:
                        element = ("area" if area.area_number else "backbone", area.id)
                elif any(segment_id == s.id for s in line.segments):
                    element = ("segment", segment_id)
                else:
                    continue
                self.show_in_tree(*element)
                return

    def show_in_bus_diagram(self, node_id: int, channel: str = "") -> None:
        """Ask the Bus Diagram to come to the front and show the links of a device, or of its
        channel ``channel`` (the channel's id)."""
        self._navigation.bus_diagram_request = (node_id, channel)
        self._navigation.focus_bus_diagram_requested = True

    def take_focus_bus_diagram(self) -> bool:
        """One-shot: whether the Bus Diagram was asked to focus, then cleared."""
        requested = self._navigation.focus_bus_diagram_requested
        self._navigation.focus_bus_diagram_requested = False
        return requested

    def take_bus_diagram_request(self) -> tuple[int, str] | None:
        """One-shot: the device and channel the Bus Diagram was asked to show, then cleared."""
        request, self._navigation.bus_diagram_request = (
            self._navigation.bus_diagram_request,
            None,
        )
        return request

    def add_devices_to(self, segment_id: int | None) -> None:
        """ "Add → Devices…" in the Topology tree: the catalog comes to the front and adds
        devices to the segment ``segment_id`` (a line's main segment or a sub-segment; None:
        the space's Current Line or the first TP line below a main line), into no room."""
        self._navigation.device_target_segment = segment_id
        self._navigation.device_target_space = None
        self._navigation.focus_catalog_requested = True

    def add_devices_into(self, space_id: int) -> None:
        """ "Add → Devices…" in the Buildings tree: the catalog comes to the front and adds
        devices into the space ``space_id``, on its Current Line ("Automatic")."""
        self._navigation.device_target_space = space_id
        self._navigation.device_target_segment = None
        self._navigation.focus_catalog_requested = True

    @property
    def device_target(self) -> tuple[int | None, int | None]:
        """The segment and the space chosen for the catalog to add devices to, not checked: also
        right while another thread holds the project, which then seems to have no lines and
        spaces."""
        return (
            self._navigation.device_target_segment,
            self._navigation.device_target_space,
        )

    @property
    def device_target_space(self) -> int | None:
        """The space the catalog adds devices into; None (also when it is gone or holds no
        devices): none."""
        space = self._navigation.device_target_space
        if space is None:
            return None

        def holds(spaces: "list[SpaceInfo]") -> bool:
            return any(
                (s.id == space and holds_devices(s.space_type)) or holds(s.children)
                for s in spaces
            )

        return space if holds(self.get_space_tree()) else None

    @device_target_space.setter
    def device_target_space(self, space_id: int | None) -> None:
        self._navigation.device_target_space = space_id

    def take_focus_catalog(self) -> bool:
        """One-shot: whether the catalog was asked to focus, then cleared."""
        requested, self._navigation.focus_catalog_requested = (
            self._navigation.focus_catalog_requested,
            False,
        )
        return requested

    @property
    def device_target_segment(self) -> int | None:
        """The segment the catalog adds devices to; None (also when it is gone): the space's
        Current Line or the first TP line below a main line."""
        segment = self._navigation.device_target_segment
        if segment is None or all(s != segment for s, _text in self.segment_choices()):
            return None
        return segment

    @device_target_segment.setter
    def device_target_segment(self, segment_id: int | None) -> None:
        self._navigation.device_target_segment = segment_id

    def segment_choices(self) -> list[tuple[int, str]]:
        """Every line (as its main segment) and sub-segment devices can go on, as the segment
        id and its text ("1.1 Name", a sub-segment's indented below its line), in address
        order."""
        out: list[tuple[int, str]] = []
        for area in sorted(self.get_areas(), key=lambda a: a.area_number):
            for line in sorted(self.get_lines(area.id), key=lambda ln: ln.line_number):
                prefix = f"{area.area_number}.{line.line_number}"
                if line.main_segment_id is not None:
                    name = line_display_name(area.area_number, line)
                    out.append((line.main_segment_id, f"{prefix} {name}".rstrip()))
                out.extend(
                    (
                        segment.id,
                        f"  {prefix} "
                        + segment_display_name(segment.name, segment.medium_type),
                    )
                    for segment in line.segments
                )
        return out

    def _installation(self) -> Any:
        assert self._pid is not None
        return self._svc.topology(self._pid, _INSTALLATION)

    def _default_device_segment_id(self) -> int | None:
        """Segment a new device lands on when no line is chosen, the first in address order: a TP
        segment of a line 1 to 15 in an area 1 to 15 (end devices belong there, not on the
        backbone or a main line, also when those are TP), else one of a main line, else any TP
        segment (the backbone). Falls back to the very first segment if the project has no TP
        segment (e.g. an IP-only setup); None if it has no line at all."""
        segments = [
            (area.address, line.address, segment)
            for area in sorted(self._installation().areas, key=lambda a: a.address)
            for line in sorted(area.lines, key=lambda ln: ln.address)
            for segment in line.segments
        ]

        def rank(place: tuple[int, int, Any]) -> int:
            area, line, segment = place
            if segment.medium_type != MEDIUM_TP:
                return 3
            if area == 0:
                return 2
            return 1 if line == 0 else 0

        # The first one of the best rank.
        best = min(segments, key=rank, default=None)
        return best[2].id if best is not None else None

    @property
    def selected_space_id(self) -> int | None:
        """The space selected in the Buildings tree, if a space rather than a device is."""
        return self._selected_space_id

    @selected_space_id.setter
    def selected_space_id(self, space_id: int | None) -> None:
        self._selected_space_id = space_id
        if space_id is not None:
            self._comment_target = ("space", space_id)
            self._selected_element = None

    @property
    def selected_element(self) -> tuple[str, int] | None:
        """``(kind, id)`` of the area, line, group range or group address selected, if one rather
        than a device or a space is."""
        return self._selected_element

    @property
    def selected_topology(self) -> tuple[str, int] | None:
        """The selected element if it is the backbone, an area, a line or a segment."""
        element = self._selected_element
        return (
            element
            if element is not None
            and element[0] in ("backbone", "area", "line", "segment")
            else None
        )

    def select_element(self, kind: str, element_id: int) -> None:
        """An area, line, group range or group address was selected: its details show in place of
        the device's, its comment in the Comment tab. The backbone is area 0 ("backbone")."""
        self._selected_element = (kind, element_id)
        self._selected_space_id = None
        self._comment_target = (_stored_kind(kind), element_id)

    @property
    def comment_target(self) -> tuple[str, int] | None:
        """``(kind, id)`` of the element selected last in a tree, whose comment the Comment panel
        shows; None when nothing is selected."""
        return self._comment_target

    def select_comment_target(self, kind: str, element_id: int) -> None:
        """An element without its own details panel (area, line, group range, group address,
        function) was selected: the Comment panel shows its comment."""
        self._comment_target = (kind, element_id)

    @io_guarded(lambda: None)
    def comment(self, kind: str, element_id: int, field: str = "comment") -> str | None:
        """An element's comment (RTF as stored) or a device's installation hints (``field``
        "installation_hints"); None when the element does not exist (any more), and while another
        thread holds the project."""
        if self._pid is None:
            return None
        key = (kind, element_id, field)
        cached = self._comment_cache.get(key)
        if cached is not None and cached[0] == self._version:
            return cached[1]
        value = self._svc.comment(self._pid, kind, element_id, field)
        self._comment_cache[key] = (self._version, value)
        return value

    def set_comment(
        self, kind: str, element_id: int, value: str, field: str = "comment"
    ) -> None:
        """Store an element's comment or a device's installation hints (RTF); undoable."""
        if self._pid is None or self.comment(kind, element_id, field) in (None, value):
            return
        self._svc.set_comment(self._pid, kind, element_id, value, field)
        self._bump(structural=False)

    def completion_status(self, kind: str, element_id: int) -> str | None:
        """The "Status" of the project (``kind`` "project"), an area, a line, a device (its
        database id), a space or a function; None when it does not exist (any more). The
        backbone's is area 0's."""
        if self._pid is None:
            return None
        kind = _stored_kind(kind)
        key = (kind, element_id)
        cached = self._status_cache.get(key)
        if cached is not None and cached[0] == self._version:
            return cached[1]
        value = self._svc.completion_status(self._pid, kind, element_id)
        self._status_cache[key] = (self._version, value)
        return value

    def set_completion_status(self, kind: str, element_id: int, status: str) -> None:
        """Set an element's "Status" (one of ``COMPLETION_STATUSES``); undoable."""
        kind = _stored_kind(kind)
        if self._pid is None or self.completion_status(kind, element_id) in (
            None,
            status,
        ):
            return
        self._svc.set_completion_status(self._pid, kind, element_id, status)
        self._bump(structural=False)
