"""One device of a project file, read to bring it back into another state of the same project.

The file is a copy of a backup. :func:`stored_devices` lists what is in it and finds each device in
the open project, :func:`read_device` reads one as the :class:`StoredDevice` that
``ProjectService.restore_device_settings`` and ``ProjectService.add_stored_device`` write. Neither
changes the open project."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

from sqlalchemy.orm import Session

from xknxeditor.proj.core.acknowledgements import acknowledges
from xknxeditor.proj.core.events import COM_OBJECT_FLAGS, additional_address_entries
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.loaded_keys import SECURITY_SUBTREES
from xknxeditor.proj.core.origin import read_origin
from xknxeditor.proj.core.reused_ids import reused_ids
from xknxeditor.proj.models import (
    ComObject,
    Device,
    Line,
    Project,
    Segment,
    Space,
    Trade,
    installation_hints,
)

# What is set on a group object besides its flags, its priority and its links.
OBJECT_TEXTS = (
    "text_override",
    "function_text_override",
    "description_override",
    "datapoint_type_override",
)
PRODUCT_FIELDS = (
    "product_ref_id",
    "order_number",
    "hardware_name",
    "product_name",
    "manufacturer_name",
)
_TEXTS = ("description", "comment", "completion_status")
_ATTRIBUTES = ("IsRFRetransmitter", "Context")


class LineAddress(NamedTuple):
    """Where a segment is: its area and line, and its number in the line."""

    area: int
    line: int
    segment: int


@dataclass(frozen=True)
class StoredLink:
    """A link of a group object: the group address as a number, as its id can be that of another
    one in the open project."""

    address: int
    sending: bool
    acknowledged: bool


@dataclass(frozen=True)
class StoredObject:
    """A group object with everything set on it, by stored field."""

    key: str
    ref_id: str
    instance_ref_id: str
    channel_id: str | None
    flags: Mapping[str, bool | None]
    priority: str | None
    texts: Mapping[str, str | None]
    links: tuple[StoredLink, ...]


@dataclass(frozen=True)
class StoredDeviceInfo:
    """A device of the file. ``open_id``: the same device in the open project, None when that has
    it no more."""

    device_id: int
    individual_address: str
    name: str
    description: str
    product: Mapping[str, str]
    hardware2program_ref_id: str | None
    application_program_ref_id: str | None
    # The building parts from the outermost to the room.
    room: tuple[str, ...]
    open_id: int | None


@dataclass(frozen=True)
class StoredDevice:
    """A device of the file with its settings. ``segment_id``, ``space_id`` and ``trades`` are ids
    of the open project: of the place it had, as far as that is still there."""

    info: StoredDeviceInfo
    address: int | None
    line: LineAddress | None
    segment_id: int | None
    has_room: bool
    space_id: int | None
    # (trade id, place in the trade)
    trades: tuple[tuple[int, int], ...]
    parameters: tuple[tuple[str, str], ...]
    # The labels of their own that parameters have.
    parameter_labels: Mapping[str, str]
    module_instances: tuple[tuple[str, str], ...]
    objects: tuple[StoredObject, ...]
    # (name, data, ref_id, do_not_copy)
    binary_data: tuple[tuple[str, bytes, str, bool], ...]
    # (app_id, suffix, data, metadata_xml)
    addin_data: tuple[tuple[str, str, bytes, str], ...]
    group_object_tree: str
    texts: Mapping[str, Any]
    attributes: Mapping[str, str]
    ip_config: Mapping[str, str]
    additional_addresses: tuple[dict[str, Any], ...]
    # What is kept as imported, such as the names of the channels, and the KNX Secure data. That
    # is only read for a device the open project has no more, sealed for the open project.
    subtrees: Mapping[str, str] = field(repr=False)
    serial_number: str = ""
    # Its KNX Secure data was left out, as the open project has no password to store it with.
    secured_without_password: bool = False

    def without_identity(self) -> StoredDevice:
        """The device without its serial number and its KNX Secure data."""
        subtrees = {
            name: xml
            for name, xml in self.subtrees.items()
            if name not in SECURITY_SUBTREES
        }
        return replace(self, subtrees=subtrees, serial_number="")

    @property
    def groups(self) -> frozenset[int]:
        """The group addresses it links."""
        return frozenset(link.address for co in self.objects for link in co.links)


def _application(ref_id: str) -> str:
    return "_".join(ref_id.split("_")[:2])


def object_key(co: ComObject) -> str:
    """Which group object of its application it is: the same for an imported one and one made in
    the editor."""
    return qualified_com_object_ref(
        co.ref_id, co.instance_ref_id or "", _application(co.ref_id)
    )


def individual_address(device: Device) -> str:
    segment = device.segment
    if segment is None or device.address is None:
        return ""
    return f"{segment.line.area.address}.{segment.line.address}.{device.address}"


def _place(segment: Segment) -> LineAddress:
    return LineAddress(segment.line.area.address, segment.line.address, segment.number)


def _same_kind(one: Device, other: Device) -> bool:
    """Whether both are of the same product, or run the same application."""
    return one.product_ref_id == other.product_ref_id or bool(
        one.application_program_ref_id
        and one.application_program_ref_id == other.application_program_ref_id
    )


class _SameElements:
    """Which elements of a file are which of the open project."""

    def __init__(self, stored: Session, current: Session) -> None:
        self._current = current
        origins = [
            read_origin(session, session.query(Project.id).scalar() or "")
            for session in (stored, current)
        ]
        # After another import over the project the same id says nothing.
        self._ids_tell = origins[0] == origins[1]
        self._reused = reused_ids(current, stored) if self._ids_tell else {}

    def same_id(
        self, model: type[Device | Segment | Space | Trade], row_id: int
    ) -> bool:
        return (
            self._ids_tell
            and row_id not in self._reused.get(model.__name__, ())
            and self._current.get(model, row_id) is not None
        )

    def devices(self, stored: Iterable[Device]) -> dict[int, int]:
        """The id in the open project by that in the file: the device with the same id, else the
        only one at its individual address, when it is of the same kind and no other device of
        the file."""
        found: dict[int, int] = {}
        left: list[Device] = []
        for device in stored:
            other = self._current.get(Device, device.id)
            if (
                other is not None
                and self.same_id(Device, device.id)
                and (
                    _same_kind(device, other)
                    or individual_address(device) == individual_address(other)
                )
            ):
                found[device.id] = other.id
            else:
                left.append(device)
        if not left:
            return found
        taken = set(found.values())
        current = self._current.query(Device).all()
        count = Counter(individual_address(device) for device in current)
        by_address = {individual_address(device): device for device in current}
        for device in left:
            address = individual_address(device)
            other = by_address.get(address)
            if (
                address
                and other is not None
                and count[address] == 1
                and other.id not in taken
                and _same_kind(device, other)
            ):
                found[device.id] = other.id
        return found

    def segment(self, stored: Segment) -> int | None:
        """The segment of the open project at the same place of the topology, else the main one of
        that line, None without the line."""
        place = _place(stored)
        for line in self._current.query(Line).filter(Line.address == place.line):
            if line.area.address != place.area:
                continue
            numbers = {segment.number: segment.id for segment in line.segments}
            return numbers.get(place.segment, numbers.get(0))
        return None


def _room(space: Space | None) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[int] = set()
    while space is not None and space.id not in seen:
        seen.add(space.id)
        names.append(space.name or space.number)
        space = space.parent
    return tuple(reversed(names))


def _info(device: Device, open_id: int | None) -> StoredDeviceInfo:
    return StoredDeviceInfo(
        device_id=device.id,
        individual_address=individual_address(device),
        name=device.name,
        description=device.description,
        product={name: getattr(device, name) or "" for name in PRODUCT_FIELDS},
        hardware2program_ref_id=device.hardware2program_ref_id,
        application_program_ref_id=device.application_program_ref_id,
        room=_room(device.space),
        open_id=open_id,
    )


def _order(device: Device) -> tuple[bool, tuple[int, ...], int]:
    address = individual_address(device)
    parts = tuple(int(part) for part in address.split(".")) if address else ()
    return not address, parts, device.id


def stored_devices(stored: Session, current: Session) -> list[StoredDeviceInfo]:
    """The devices of the project ``stored``, in the order of their addresses."""
    rows = sorted(stored.query(Device), key=_order)
    same = _SameElements(stored, current).devices(rows)
    return [_info(row, same.get(row.id)) for row in rows]


def _object(co: ComObject) -> StoredObject:
    return StoredObject(
        key=object_key(co),
        ref_id=co.ref_id,
        instance_ref_id=co.instance_ref_id or "",
        channel_id=co.channel_id,
        flags={
            name: getattr(co, name)
            for flag in sorted(COM_OBJECT_FLAGS)
            for name in (flag, f"{flag}_override")
        },
        priority=co.priority,
        texts={name: getattr(co, name) for name in OBJECT_TEXTS},
        links=tuple(
            StoredLink(
                link.group_address.address,
                link.is_sending,
                acknowledges(co, link.group_address),
            )
            for link in co.links
        ),
    )


def read_device(stored: Session, current: Session, device_id: int) -> StoredDevice:
    """The device ``device_id`` of the project ``stored``. Raises ``KeyError`` when it has none
    with this id."""
    row = stored.get(Device, device_id)
    if row is None:
        raise KeyError(f"No device with id {device_id}")
    same = _SameElements(stored, current)
    open_id = same.devices(stored.query(Device)).get(row.id)
    space_id = row.space_id
    return StoredDevice(
        info=_info(row, open_id),
        address=row.address,
        line=_place(row.segment) if row.segment is not None else None,
        segment_id=same.segment(row.segment) if row.segment is not None else None,
        has_room=space_id is not None,
        space_id=space_id
        if space_id is not None and same.same_id(Space, space_id)
        else None,
        trades=tuple(
            (link.trade_id, link.order)
            for link in row.trade_links
            if same.same_id(Trade, link.trade_id)
        ),
        parameters=tuple((p.ref_id, p.value) for p in row.parameters),
        parameter_labels={
            p.ref_id: p.customized_text for p in row.parameters if p.customized_text
        },
        module_instances=tuple(
            (mi.instance_id, mi.ref_id) for mi in row.module_instances
        ),
        objects=tuple(_object(co) for co in row.com_objects),
        binary_data=tuple(
            (b.name, bytes(b.data or b""), b.ref_id, b.do_not_copy)
            for b in row.binary_data
        ),
        addin_data=tuple(
            (a.app_id, a.suffix, bytes(a.data), a.metadata_xml) for a in row.addin_data
        ),
        group_object_tree=row.group_object_tree,
        texts={
            **{name: getattr(row, name) for name in _TEXTS},
            "installation_hints": installation_hints(row),
        },
        attributes={
            key: value
            for key, value in (row.extra_attributes or {}).items()
            if key in _ATTRIBUTES
        },
        ip_config=dict(row.ip_config or {}),
        additional_addresses=tuple(additional_address_entries(row)),
        subtrees={
            name: xml
            for name, xml in (row.extra_subtrees or {}).items()
            if open_id is None or name not in SECURITY_SUBTREES
        },
        serial_number=row.serial_number if open_id is None else "",
    )
