"""The group objects linked with a group address, and those of a building function."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import (
    Device,
    UnloadedDevice,
    address_order,
    com_object_display_name,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import DeviceLinkInfo

__all__ = [
    "FunctionAddress",
    "LinkedDevice",
    "LinkedGroupObject",
    "LinkedObjectsMixin",
    "ValueType",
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


@dataclass(frozen=True, slots=True)
class LinkedDevice:
    """A device with a group object linked with one of several group addresses. ``pending``: the
    parts it needs a download for (``pending_downloads``); ``obstacle``: why it cannot be
    programmed, None when it can. ``full_only``: a partial download of it is refused, as its
    configuration from a manufacturer's plugin is only loaded as a whole (see
    ``_takes_only_full_download``)."""

    node_id: int
    individual_address: str
    name: str
    pending: tuple[str, ...]
    obstacle: Literal["no_product_data", "no_application", "no_address"] | None
    full_only: bool = False


@dataclass(frozen=True, slots=True)
class ValueType:
    """The data point type (``token``) the values of a group address are shown in, and whether it is
    that of the linked group objects (``from_objects``), as the address has none itself."""

    token: str
    from_objects: bool = False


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
    def linked_devices(
        self, ga_ids: Collection[int], *, pending_only: bool = False
    ) -> tuple[LinkedDevice, ...] | None:
        """The devices with a group object linked with one of the group addresses, each once and
        in the order of their individual addresses, those without one last; with ``pending_only``
        only those that need a download. None while another thread holds the project."""
        devices = self._devices_in_order()
        links = self._links_by_group_address()
        pending = self.pending_downloads()
        node_ids = {link.device_id for ga_id in ga_ids for link in links.get(ga_id, ())}
        found: list[LinkedDevice] = []
        for node_id in node_ids & devices.keys():
            if pending_only and node_id not in pending:
                continue
            _index, device = devices[node_id]
            address = device.individual_address or ""
            full_only = isinstance(device, Device) and self._takes_only_full_download(
                device
            )
            found.append(
                LinkedDevice(
                    node_id=node_id,
                    individual_address=address,
                    name=device.display_name,
                    pending=pending.get(node_id, ()),
                    obstacle="no_product_data"
                    if isinstance(device, UnloadedDevice)
                    else "no_application"
                    if not device.has_application
                    else None
                    if address
                    else "no_address",
                    full_only=full_only,
                )
            )
        found.sort(key=lambda d: (address_order(d.individual_address), d.node_id))
        return tuple(found)

    def _takes_only_full_download(self, device: Device) -> bool:
        """Whether what a partial download of the device would load now is not allowed for it.

        The menu asks in the window's frames, so no application is loaded only for this: a device
        whose application is not loaded and that has no configuration of such a plugin counts as
        one that takes every scope. The download checks it again when it starts."""
        from xknxeditor.app.plugin_providers import providers
        from xknxeditor.download.scope import DownloadScope

        if device.app is None:
            return False
        if not device.app.loaded:
            configurations = {p.blob_name for p in providers()}
            if all(row.name not in configurations for row in device.binary_data):
                return False
        scope = self.download_parts(device.node_id, DownloadScope.PARTIAL).scope
        return not self.allows_scope(device, scope)

    @io_guarded(dict)
    @revision_cached
    def value_types(self) -> dict[int, ValueType]:
        """The type to show the values of each group address in, by the address's id: its own, else
        the one type all group objects linked with it have. None is given for an address when
        they have different subtypes, or one has only a main type, no type or no product data.

        Only for showing a value: what is sent goes by the type of the address alone."""
        types = {
            ga.id: ValueType(ga.datapoint_type)
            for ga in self.group_addresses
            if ga.datapoint_type
        }
        objects = self._objects_by_id()
        # None: the objects do not agree.
        agreed: dict[int, str | None] = {}
        for link in self.device_links():
            ga_id = link.group_address_id
            if ga_id in types:
                continue
            entry = objects.get(link.com_object_id)
            dpt = entry[1].dpt if entry is not None else None
            token = dpt.token if dpt is not None and dpt.has_subtype else None
            if agreed.setdefault(ga_id, token) != token:
                agreed[ga_id] = None
        for ga_id, token in agreed.items():
            if token is not None:
                types[ga_id] = ValueType(token, from_objects=True)
        return types

    @io_guarded(frozenset)
    @revision_cached
    def addresses_with_differing_objects(self) -> frozenset[int]:
        """The ids of the group addresses without a type of their own whose linked group objects
        have different ones: another main type or another subtype. An object with only the main
        type, or without any, differs from none."""
        typed = {ga.id for ga in self.group_addresses if ga.datapoint_type}
        objects = self._objects_by_id()
        mains: defaultdict[int, set[int]] = defaultdict(set)
        subtypes: defaultdict[int, set[int]] = defaultdict(set)
        for link in self.device_links():
            ga_id = link.group_address_id
            entry = objects.get(link.com_object_id)
            dpt = entry[1].dpt if entry is not None else None
            if ga_id in typed or dpt is None or dpt.token is None:
                continue
            mains[ga_id].add(dpt.major)
            if dpt.has_subtype:
                subtypes[ga_id].add(dpt.minor)
        return frozenset(
            ga_id
            for ga_id, found in mains.items()
            if len(found) > 1 or len(subtypes[ga_id]) > 1
        )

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
