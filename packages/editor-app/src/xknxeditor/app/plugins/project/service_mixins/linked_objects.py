"""The group objects linked with a group address, and those of a building function."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.project.service_mixins._declared import Declared

if TYPE_CHECKING:
    from xknxeditor.app.device import Device, UnloadedDevice
    from xknxeditor.proj.core.service import DeviceLinkInfo

__all__ = [
    "FunctionAddress",
    "LinkedGroupObject",
    "LinkedObjectsMixin",
    "link_direction",
    "linked_device_text",
]


@dataclass(frozen=True)
class LinkedGroupObject:
    """A group object linked with a group address. When the product data of its device is missing,
    the device cannot be opened (``loaded`` is off), ``number`` is None and ``name`` "". ``sends`` and ``receives``: see
    :func:`link_direction`; ``is_sending`` only tells that the address is the object's sending
    one, which the first address linked always becomes."""

    node_id: int
    individual_address: str
    device_name: str
    # As the lists name the device: with its address, and its product where it has no name.
    device_text: str
    loaded: bool
    com_object_id: int
    number: int | None
    name: str
    sends: bool
    receives: bool
    is_sending: bool


@dataclass(frozen=True)
class FunctionAddress:
    """A group address of a building function: what it is for there (``role``, "" when not
    known) and the group objects linked with it."""

    group_address_id: int
    address: str
    name: str
    role: str
    objects: tuple[LinkedGroupObject, ...]


def link_direction(link: DeviceLinkInfo) -> tuple[bool, bool]:
    """Whether a group object sends and whether it receives on the group address of ``link``.

    This follows its flags, gated by Communication: it SENDS when it transmits there (Transmit on
    its sending link); it RECEIVES when it is written to (Write) or takes updates (Update).
    Answering read requests is not sending."""
    if not link.communication:
        return False, False
    return bool(link.transmit and link.is_sending), bool(link.write or link.update)


def linked_device_text(device: Device | UnloadedDevice) -> str:
    """A device as the lists of linked group objects name it: its address, then its name.
    Imported devices are often unnamed: those show their product's name."""
    name = device.display_name or "?"
    address = device.individual_address
    return f"{address}  {name}" if address else name


class LinkedObjectsMixin(Declared):
    @io_guarded(lambda: None)
    @revision_cached_by_args
    def linked_group_objects(self, ga_id: int) -> tuple[LinkedGroupObject, ...] | None:
        """The group objects linked with a group address, by device and object number, those of
        devices without product data last. None while another thread holds the project."""
        devices = self._devices_in_order()
        loaded = len(self.devices)
        known = self._objects_by_id()
        found: list[tuple[tuple[bool, int, int], LinkedGroupObject]] = []
        for link in self._links_by_group_address().get(ga_id, ()):
            index, device = devices.get(link.device_id, (len(devices), None))
            entry = known.get(link.com_object_id)
            com_object = entry[1] if entry is not None else None
            sends, receives = link_direction(link)
            linked = LinkedGroupObject(
                node_id=link.device_id,
                individual_address=(device.individual_address or "") if device else "",
                device_name=device.name if device else "",
                device_text=linked_device_text(device) if device else "?",
                loaded=index < loaded,
                com_object_id=link.com_object_id,
                number=com_object.number if com_object else None,
                name=com_object_display_name(com_object) if com_object else "",
                sends=sends,
                receives=receives,
                is_sending=link.is_sending,
            )
            order = (com_object is None, index, linked.number or 0)
            found.append((order, linked))
        found.sort(key=lambda entry: entry[0])
        return tuple(linked for _order, linked in found)

    @io_guarded(lambda: None)
    @revision_cached_by_args
    def function_group_objects(
        self, function_id: int
    ) -> tuple[FunctionAddress, ...] | None:
        """The group addresses of a building function in the order of the Buildings tree, each
        with the group objects linked with it. None without such a function, and while another
        thread holds the project."""
        function = self.find_function(function_id)
        if function is None:
            return None
        return tuple(
            FunctionAddress(
                ref.group_address_id,
                ref.text,
                ref.name,
                ref.role,
                self.linked_group_objects(ref.group_address_id) or (),
            )
            for ref in function.group_addresses
        )

    @revision_cached
    def _devices_in_order(self) -> dict[int, tuple[int, Device | UnloadedDevice]]:
        """Every device by its node id with its place, those without product data last."""
        return {
            device.node_id: (index, device)
            for index, device in enumerate([*self.devices, *self.unloaded_devices])
        }

    @revision_cached
    def _links_by_group_address(self) -> dict[int, list[DeviceLinkInfo]]:
        links: defaultdict[int, list[DeviceLinkInfo]] = defaultdict(list)
        for link in self.device_links():
            links[link.group_address_id].append(link)
        return dict(links)
