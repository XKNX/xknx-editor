"""Events: each edit's reversible unit, run against a SQLAlchemy ``Session``.

An event changes the relational graph and can undo itself. On first ``apply`` it records every row
id it creates (the ``if self.x_id is not None`` guard) so a redo reuses those ids and foreign keys
elsewhere stay valid. ``to_dict``/``from_dict`` round-trip the whole payload — inputs, captured ids,
and any pre-change values ``revert`` needs — through the ``events`` JSON column, surviving reopen.
"""

from __future__ import annotations

import base64
import itertools
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, cast

from sqlalchemy import func
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session, selectinload

from xknxeditor.namespaces.ids import unpadded_id
from xknxeditor.proj.core import ip_secure
from xknxeditor.proj.core.addressing import numbered_start
from xknxeditor.proj.core.ga_security import (
    commissioned_device_on,
    effective_mode,
    effective_modes,
    portions,
    secure_commissioned,
)
from xknxeditor.proj.core.group_range_search import GroupRangeSearch, innermost_search
from xknxeditor.proj.core.history_targets import (
    address_on,
    device_text,
    element_text,
    group_address_text,
    removed_texts,
    share_group_address_style,
)
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.ip_settings import ASSIGN_FIXED
from xknxeditor.proj.core.loaded_keys import SECURITY_SUBTREES, set_serial_number
from xknxeditor.proj.core.skeleton import MEDIUM_IP
from xknxeditor.proj.models import (
    Area,
    Base,
    ComObject,
    ComObjectLink,
    Device,
    DeviceAddinData,
    DeviceAdditionalAddress,
    DeviceBinaryData,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    ModuleInstance,
    Parameter,
    Project,
    Segment,
    Space,
    Trade,
    TradeDevice,
    installation_hints,
)

EVENT_TYPES: dict[str, type[Event]] = {}


def _texts(target: str, detail: str = "") -> dict[str, str]:
    """The history texts of an event for its ``to_dict``, only the ones it has: events stored
    before them, and ones that name nothing, keep their form."""
    return {
        key: value for key, value in (("target", target), ("detail", detail)) if value
    }


def _register[E: Event](cls: type[E]) -> type[E]:
    EVENT_TYPES[cls.event_type] = cls
    return cls


class UnreadableStep(ValueError):
    """A step of the history that a newer version of the editor has written: of a kind this one
    does not know, or with a field it does not know."""


def deserialize_event(event_type: str, data: dict[str, Any]) -> Event:
    """The event as stored by :func:`event_data`. Raises :class:`UnreadableStep`."""
    cls = EVENT_TYPES.get(event_type)
    if cls is None:
        raise UnreadableStep(f"Unknown event type: {event_type}")
    try:
        if "cleared" not in data or "cleared" in {
            f.name for f in fields(cast(Any, cls))
        }:
            return cls.from_dict(data)
        event = cls.from_dict({k: v for k, v in data.items() if k != "cleared"})
    except TypeError as exc:
        # ``cls(**data)`` with a field it does not have. Any other is a defect.
        if "unexpected keyword argument" not in str(exc):
            raise
        raise UnreadableStep(f"Unknown data of {event_type}: {exc}") from exc
    event.cleared = data["cleared"]
    return event


def is_readable(event_type: str, data: dict[str, Any]) -> bool:
    """Whether this version can undo and redo the stored step."""
    try:
        deserialize_event(event_type, data)
    except UnreadableStep:
        return False
    return True


def event_data(event: Event) -> dict[str, Any]:
    """The event as stored: its ``to_dict`` with the devices it marked (``cleared``)."""
    data = event.to_dict()
    cleared = getattr(event, "cleared", None)
    if cleared:
        data["cleared"] = cleared
    return data


def before_redo(event: Event) -> None:
    """Prepare an event read from the project to be applied again: a record of an earlier version
    that this one did not undo is not a new one."""
    if isinstance(event, CompositeEvent):
        for inner in event.events:
            before_redo(inner)
    elif (
        isinstance(event, SetDeviceCommissioning | UpsertDeviceBinaryData)
        and event.download
        and event.revision is None
    ):
        event.revision = _UNKNOWN


def cleared_devices(event: Event) -> dict[str, Any]:
    """The devices ``event`` marked as without their group communication, those of the events of
    a composite included, each with what was loaded before the whole step."""
    found = dict(cast("dict[str, Any]", getattr(event, "cleared", None) or {}))
    if isinstance(event, CompositeEvent):
        for inner in event.events:
            for device, saved in cleared_devices(inner).items():
                found.setdefault(device, saved)
    return found


class Event(ABC):
    """One change of the project. The events of a step share one transaction: an event that adds or
    deletes rows by their key, past a list of them that may be loaded (``device.com_objects``),
    expires that list, so that the next event reads the rows as they are."""

    event_type: ClassVar[str]
    # The devices whose group communication the step marked as not loaded, by id (see
    # ``mark_not_loaded``). The event store adds the devices whose security tables the step
    # changed (KNX Data Secure). Only set on an event that marked some.
    cleared: dict[str, Any]

    @abstractmethod
    def apply(self, session: Session) -> None: ...

    @abstractmethod
    def revert(self, session: Session) -> None: ...

    @abstractmethod
    def to_dict(self) -> dict[str, Any]: ...

    @classmethod
    @abstractmethod
    def from_dict(cls, data: dict[str, Any]) -> Event: ...


@_register
@dataclass
class AddInstallation(Event):
    event_type: ClassVar[str] = "AddInstallation"

    index: int
    name: str
    installation_id: int | None = None
    area_id: int | None = None
    line_id: int | None = None
    segment_id: int | None = None

    def apply(self, session: Session) -> None:
        inst = Installation(index=self.index, name=self.name)
        if self.installation_id is not None:
            inst.id = self.installation_id
        area = Area(address=0, name="")
        if self.area_id is not None:
            area.id = self.area_id
        line = Line(address=0, name="")
        if self.line_id is not None:
            line.id = self.line_id
        segment = Segment(number=0, medium_type=MEDIUM_IP)
        if self.segment_id is not None:
            segment.id = self.segment_id
        line.segments.append(segment)
        area.lines.append(line)
        inst.areas.append(area)
        session.add(inst)
        session.flush()
        self.installation_id = inst.id
        self.area_id = area.id
        self.line_id = line.id
        self.segment_id = segment.id

    def revert(self, session: Session) -> None:
        inst = session.get(Installation, self.installation_id)
        if inst is not None:
            session.delete(inst)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "installation_id": self.installation_id,
            "area_id": self.area_id,
            "line_id": self.line_id,
            "segment_id": self.segment_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AddInstallation:
        return cls(**data)


@_register
@dataclass
class CreateArea(Event):
    event_type: ClassVar[str] = "CreateArea"

    installation_id: int
    address: int
    name: str
    area_id: int | None = None

    def apply(self, session: Session) -> None:
        area = Area(
            installation_id=self.installation_id, address=self.address, name=self.name
        )
        if self.area_id is not None:
            area.id = self.area_id
        session.add(area)
        session.flush()
        self.area_id = area.id

    def revert(self, session: Session) -> None:
        area = session.get(Area, self.area_id)
        if area is not None:
            session.delete(area)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "address": self.address,
            "name": self.name,
            "area_id": self.area_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateArea:
        return cls(**data)


@_register
@dataclass
class CreateLine(Event):
    event_type: ClassVar[str] = "CreateLine"

    area_id: int
    address: int
    name: str
    medium_type: str
    line_id: int | None = None
    segment_id: int | None = None
    # The main segment's domain address (an RF, PL or IoT line's), None for none.
    domain_address: int | None = None

    def apply(self, session: Session) -> None:
        line = Line(area_id=self.area_id, address=self.address, name=self.name)
        if self.line_id is not None:
            line.id = self.line_id
        segment = Segment(
            number=0, medium_type=self.medium_type, domain_address=self.domain_address
        )
        if self.segment_id is not None:
            segment.id = self.segment_id
        line.segments.append(segment)
        session.add(line)
        session.flush()
        self.line_id = line.id
        self.segment_id = segment.id

    def revert(self, session: Session) -> None:
        line = session.get(Line, self.line_id)
        if line is not None:
            session.delete(line)

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_id": self.area_id,
            "address": self.address,
            "name": self.name,
            "medium_type": self.medium_type,
            "line_id": self.line_id,
            "segment_id": self.segment_id,
            "domain_address": self.domain_address,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateLine:
        return cls(**data)


@_register
@dataclass
class CreateSegment(Event):
    event_type: ClassVar[str] = "CreateSegment"

    line_id: int
    number: int
    medium_type: str
    name: str
    segment_id: int | None = None

    def apply(self, session: Session) -> None:
        segment = Segment(
            line_id=self.line_id,
            number=self.number,
            medium_type=self.medium_type,
            name=self.name,
        )
        if self.segment_id is not None:
            segment.id = self.segment_id
        session.add(segment)
        session.flush()
        self.segment_id = segment.id

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            session.delete(segment)

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_id": self.line_id,
            "number": self.number,
            "medium_type": self.medium_type,
            "name": self.name,
            "segment_id": self.segment_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateSegment:
        return cls(**data)


@_register
@dataclass
class SetSegmentDomainAddress(Event):
    """A segment's domain address (None for none)."""

    event_type: ClassVar[str] = "SetSegmentDomainAddress"

    segment_id: int
    domain_address: int | None
    old_domain_address: int | None = None
    captured: bool = False
    # The segment's devices whose individual address was loaded before: the domain address goes
    # into a device with it.
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            self.old_domain_address = segment.domain_address
            self.captured = True
            self.address_loaded = (
                mark_not_loaded(session, _segment_devices(segment), _ADDRESS)
                if segment.domain_address != self.domain_address
                else {}
            )
            segment.domain_address = self.domain_address

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None and self.captured:
            segment.domain_address = self.old_domain_address
            restore_loaded(
                session,
                self.address_loaded,
                _ADDRESS,
                _segment_devices(segment)
                if self.old_domain_address != self.domain_address
                else (),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "domain_address": self.domain_address,
            "old_domain_address": self.old_domain_address,
            "captured": self.captured,
            "address_loaded": self.address_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSegmentDomainAddress:
        return cls(**data)


@_register
@dataclass
class SetSegmentBusAccess(Event):
    """A segment's bus connection: the ``<BusAccess>`` attributes (``Name``, ``Parameter``), None
    for "Automatic"."""

    event_type: ClassVar[str] = "SetSegmentBusAccess"

    segment_id: int
    bus_access: dict[str, str] | None
    old_bus_access: dict[str, str] | None = None
    captured: bool = False

    def apply(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            self.old_bus_access = segment.bus_access
            self.captured = True
            segment.bus_access = self.bus_access

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None and self.captured:
            segment.bus_access = self.old_bus_access

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "bus_access": self.bus_access,
            "old_bus_access": self.old_bus_access,
            "captured": self.captured,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSegmentBusAccess:
        return cls(**data)


@_register
@dataclass
class SetInstallationAttribute(Event):
    """Set one attribute of the installation (``IPRoutingLatencyTolerance``, ...), or remove it
    with ``value`` None. ``devices`` get it with their medium configuration, which is marked as
    not loaded."""

    event_type: ClassVar[str] = "SetInstallationAttribute"

    installation_id: int
    name: str
    value: str | None
    old_value: str | None = None
    captured: bool = False
    devices: list[int] = field(default_factory=list[int])
    medium_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        installation = session.get(Installation, self.installation_id)
        if installation is None:
            return
        self.medium_loaded = mark_not_loaded(session, self.devices, _MEDIUM)
        attributes = dict(installation.extra_attributes or {})
        self.old_value = attributes.get(self.name)
        self.captured = True
        _set_attribute(attributes, self.name, self.value)
        installation.extra_attributes = attributes or None

    def revert(self, session: Session) -> None:
        installation = session.get(Installation, self.installation_id)
        if installation is None or not self.captured:
            return
        attributes = dict(installation.extra_attributes or {})
        _set_attribute(attributes, self.name, self.old_value)
        installation.extra_attributes = attributes or None
        restore_loaded(session, self.medium_loaded, _MEDIUM, also=self.devices)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "installation_id": self.installation_id,
            "name": self.name,
            "value": self.value,
            "old_value": self.old_value,
            "captured": self.captured,
        }
        if self.devices:
            data |= {"devices": self.devices, "medium_loaded": self.medium_loaded}
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetInstallationAttribute:
        return cls(**data)


def _set_attribute(attributes: dict[str, str], name: str, value: str | None) -> None:
    if value is None:
        attributes.pop(name, None)
    else:
        attributes[name] = value


@_register
@dataclass
class RenameSegment(Event):
    event_type: ClassVar[str] = "RenameSegment"

    segment_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            self.target = element_text(session, segment)
            self.old_name = segment.name
            segment.name = self.name

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None and self.old_name is not None:
            segment.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameSegment:
        return cls(**data)


@_register
@dataclass
class SetSegmentMedium(Event):
    """A segment's medium (``MT-0`` …), with the domain address it gets (None for none)."""

    event_type: ClassVar[str] = "SetSegmentMedium"

    segment_id: int
    medium_type: str
    domain_address: int | None = None
    old_medium_type: str | None = None
    old_domain_address: int | None = None
    # See :class:`SetSegmentDomainAddress`.
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            self.old_medium_type = segment.medium_type
            self.old_domain_address = segment.domain_address
            self.address_loaded = (
                mark_not_loaded(session, _segment_devices(segment), _ADDRESS)
                if segment.domain_address != self.domain_address
                else {}
            )
            segment.medium_type = self.medium_type
            segment.domain_address = self.domain_address

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None and self.old_medium_type is not None:
            segment.medium_type = self.old_medium_type
            segment.domain_address = self.old_domain_address
            restore_loaded(
                session,
                self.address_loaded,
                _ADDRESS,
                _segment_devices(segment)
                if self.old_domain_address != self.domain_address
                else (),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "medium_type": self.medium_type,
            "domain_address": self.domain_address,
            "old_medium_type": self.old_medium_type,
            "old_domain_address": self.old_domain_address,
            "address_loaded": self.address_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSegmentMedium:
        return cls(**data)


@_register
@dataclass
class AddDevice(Event):
    event_type: ClassVar[str] = "AddDevice"

    # None for a device on no line.
    segment_id: int | None
    address: int | None
    name: str
    product_ref_id: str
    hardware2program_ref_id: str | None
    # The application-program ref (``M-XXXX_A-...``), used as a resolution fallback when the hardware
    # program is not in the catalog (see ProjectService._resolve_app). ``None`` = unknown.
    application_program_ref_id: str | None = None
    parameters: list[list[str]] = field(default_factory=list[list[str]])
    # [ref_id, channel_id] per row (channel_id optional)
    com_objects: list[list[str | None]] = field(default_factory=list[list[str | None]])
    # [instance_id, ref_id] per row, e.g. ["M-100_MI-1", "M-100"]
    module_instances: list[list[str]] = field(default_factory=list[list[str]])
    # Display fields of the product, as an imported device has them.
    product_name: str = ""
    hardware_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""
    # The Tool Key (an ``enc1:`` token) of a device added with secure commissioning activated.
    tool_key: str | None = None
    # The device's additional individual addresses (see :class:`SetDeviceAdditionalAddresses`).
    additional_addresses: list[dict[str, Any]] = field(
        default_factory=list[dict[str, Any]]
    )
    # The space the device is added to, None for none.
    space_id: int | None = None
    addin_data: list[list[str]] = field(default_factory=list[list[str]])
    device_id: int | None = None
    parameter_ids: list[int] = field(default_factory=list[int])
    com_object_ids: list[int] = field(default_factory=list[int])
    module_instance_ids: list[int] = field(default_factory=list[int])
    # What the device had counted when the step was undone: its downloads are still in the
    # undone steps, and only the last one tells what it holds.
    loaded_revision: int = 0
    # The filter table a coupler held then, which may be noted in no step.
    filter_table_digest: str | None = None
    # The KNX Secure data it had then, encrypted as in the device: the loaded Tool Key and the
    # KNX IP Secure passwords are stored in no step. Also the ``ChannelInstances`` of a copy: a
    # field of their own would keep an earlier version from undoing the step.
    security: dict[str, str] = field(default_factory=dict[str, str])

    def apply(self, session: Session) -> None:
        device = Device(
            loaded_revision=self.loaded_revision,
            filter_table_digest=self.filter_table_digest,
            segment_id=self.segment_id,
            space_id=self.space_id,
            address=self.address,
            name=self.name,
            product_ref_id=self.product_ref_id,
            hardware2program_ref_id=self.hardware2program_ref_id,
            application_program_ref_id=self.application_program_ref_id,
            product_name=self.product_name,
            hardware_name=self.hardware_name,
            order_number=self.order_number,
            manufacturer_name=self.manufacturer_name,
        )
        if self.security:
            device.extra_subtrees = dict(self.security)
        if self.tool_key is not None:
            _set_tool_key(device, self.tool_key)
        if self.device_id is not None:
            device.id = self.device_id
        for i, (instance_id, ref_id) in enumerate(self.module_instances):
            mi = ModuleInstance(instance_id=instance_id, ref_id=ref_id)
            if i < len(self.module_instance_ids):
                mi.id = self.module_instance_ids[i]
            device.module_instances.append(mi)
        for i, (ref_id, value) in enumerate(self.parameters):
            param = Parameter(ref_id=ref_id, value=value)
            if i < len(self.parameter_ids):
                param.id = self.parameter_ids[i]
            device.parameters.append(param)
        for i, (ref_id, channel_id) in enumerate(self.com_objects):
            assert ref_id is not None
            com_object = ComObject(ref_id=ref_id, channel_id=channel_id)
            if i < len(self.com_object_ids):
                com_object.id = self.com_object_ids[i]
            device.com_objects.append(com_object)
        for attachment in self.addin_data:
            app_id, suffix, payload = attachment[:3]
            metadata = attachment[3] if len(attachment) > 3 else ""
            from .addin_data import validate_key

            validate_key(app_id, suffix)
            device.addin_data.append(
                DeviceAddinData(
                    app_id=app_id,
                    suffix=suffix,
                    data=base64.b64decode(payload, validate=True),
                    metadata_xml=metadata,
                )
            )
        _set_additional_entries(device, self.additional_addresses)
        session.add(device)
        session.flush()
        self.device_id = device.id
        self.module_instance_ids = [mi.id for mi in device.module_instances]
        self.parameter_ids = [p.id for p in device.parameters]
        self.com_object_ids = [c.id for c in device.com_objects]

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None:
            self.loaded_revision = device.loaded_revision
            self.filter_table_digest = device.filter_table_digest
            # It comes back without its serial number, which later steps give it again.
            set_serial_number(device, "")
            subtrees = device.extra_subtrees or {}
            self.security = {
                name: xml
                for name in (*SECURITY_SUBTREES, "ChannelInstances")
                if (xml := subtrees.get(name))
            }
            session.delete(device)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "address": self.address,
            "name": self.name,
            "product_ref_id": self.product_ref_id,
            "hardware2program_ref_id": self.hardware2program_ref_id,
            "application_program_ref_id": self.application_program_ref_id,
            "parameters": self.parameters,
            "addin_data": self.addin_data,
            "com_objects": self.com_objects,
            "module_instances": self.module_instances,
            "product_name": self.product_name,
            "hardware_name": self.hardware_name,
            "order_number": self.order_number,
            "manufacturer_name": self.manufacturer_name,
            "tool_key": self.tool_key,
            "additional_addresses": self.additional_addresses,
            "space_id": self.space_id,
            "device_id": self.device_id,
            "parameter_ids": self.parameter_ids,
            "com_object_ids": self.com_object_ids,
            "module_instance_ids": self.module_instance_ids,
            "loaded_revision": self.loaded_revision,
            "filter_table_digest": self.filter_table_digest,
            "security": self.security,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AddDevice:
        return cls(**data)


def _snapshot_com_object(co: ComObject) -> dict[str, Any]:
    """Everything set on a group object and its links, for :func:`_restore_com_object`."""
    snap: dict[str, Any] = {
        "id": co.id,
        "ref_id": co.ref_id,
        "instance_ref_id": co.instance_ref_id,
        "channel_id": co.channel_id,
        "links": [
            [link.id, link.group_address_id, link.is_sending] for link in co.links
        ],
        "text_override": co.text_override,
        "function_text_override": co.function_text_override,
        "description_override": co.description_override,
        "priority": co.priority,
        "datapoint_type_override": co.datapoint_type_override,
        "acknowledges": co.acknowledges,
    }
    for flag in COM_OBJECT_FLAGS:
        snap[flag] = getattr(co, flag)
        snap[f"{flag}_override"] = getattr(co, f"{flag}_override")
    return snap


def _restore_com_object(session: Session, device_id: int, snap: dict[str, Any]) -> None:
    """Add a removed group object again as :func:`_snapshot_com_object` captured it. A step stored
    by an older version may lack the fields read with ``get``."""
    co = ComObject(
        device_id=device_id,
        ref_id=snap["ref_id"],
        instance_ref_id=snap.get("instance_ref_id", ""),
        channel_id=snap["channel_id"],
        text_override=snap.get("text_override"),
        function_text_override=snap.get("function_text_override"),
        description_override=snap.get("description_override"),
        priority=snap.get("priority"),
        datapoint_type_override=snap.get("datapoint_type_override"),
        acknowledges=snap.get("acknowledges"),
    )
    co.id = snap["id"]
    for flag in COM_OBJECT_FLAGS:
        setattr(co, flag, snap[flag])
        setattr(co, f"{flag}_override", snap.get(f"{flag}_override"))
    session.add(co)
    session.flush()
    for link_id, group_address_id, is_sending in snap["links"]:
        link = ComObjectLink(
            com_object_id=co.id,
            group_address_id=group_address_id,
            is_sending=is_sending,
        )
        link.id = link_id
        session.add(link)


@_register
@dataclass
class UpdateDeviceApplication(Event):
    """Update a device to a newer version of the *same* application program, keeping parameter
    values and group-address links (like "Update Application Program").

    Repoints the device's ``product_ref_id``/``hardware2program_ref_id`` to the new version and
    re-prefixes every ``Parameter``/``ComObject`` ``ref_id`` from ``old_app_id`` to ``new_app_id``.
    A row whose re-prefixed ref does not exist in the new application (``valid_ref_ids``) is dropped
    (its ``ComObjectLink`` rows cascade). Rows that are not application-id-prefixed (module-instance
    parameters, foreign refs) are left untouched. Links of carried com-objects are preserved because
    they hang off ``com_object_id``, which does not change.
    """

    event_type: ClassVar[str] = "UpdateDeviceApplication"

    device_id: int
    new_product_ref_id: str
    new_hardware2program_ref_id: str | None
    old_app_id: str
    new_app_id: str
    valid_ref_ids: list[str]
    # Optional display columns to refresh from the new product (empty/None = leave unchanged).
    new_order_number: str | None = None
    new_hardware_name: str | None = None
    new_product_name: str | None = None
    new_manufacturer_name: str | None = None
    new_description: str | None = None
    # Captured on apply for revert.
    old_product_ref_id: str | None = None
    old_hardware2program_ref_id: str | None = None
    old_display: dict[str, str] | None = None
    renamed: list[list[str]] = field(default_factory=list[list[str]])
    # [id, ref_id, value, customized_text, grant_use_by_customer] per row; a step stored by an
    # older version has only the first three.
    deleted_params: list[list[Any]] = field(default_factory=list[list[Any]])
    deleted_com_objects: list[dict[str, Any]] = field(
        default_factory=list[dict[str, Any]]
    )
    old_loaded: list[Any] | None = None

    _DISPLAY_COLS: ClassVar[tuple[str, ...]] = (
        "order_number",
        "hardware_name",
        "product_name",
        "manufacturer_name",
        "description",
    )

    def _remap(
        self, ref: str, valid: set[str], valid_unpadded: dict[str, str]
    ) -> str | None:
        """New ref if the row should be kept, ``None`` if it should be dropped. A ref the new
        application spells with other leading zeros (``valid_unpadded``: the valid refs by their
        unpadded id) gets the new application's spelling."""
        if not ref.startswith(self.old_app_id):
            return ref  # not application-prefixed -> carry unchanged
        candidate = self.new_app_id + ref[len(self.old_app_id) :]
        if candidate in valid:
            return candidate
        return valid_unpadded.get(unpadded_id(candidate))

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        valid = set(self.valid_ref_ids)

        self.old_product_ref_id = device.product_ref_id
        self.old_hardware2program_ref_id = device.hardware2program_ref_id
        device.product_ref_id = self.new_product_ref_id
        device.hardware2program_ref_id = self.new_hardware2program_ref_id
        # Keep the application-ref fallback in step with the repoint, else a later failed
        # hardware-program lookup would resolve the OLD application against new parameter refs.
        device.application_program_ref_id = self.new_app_id

        self.old_display = {col: getattr(device, col) for col in self._DISPLAY_COLS}
        new_display = {
            "order_number": self.new_order_number,
            "hardware_name": self.new_hardware_name,
            "product_name": self.new_product_name,
            "manufacturer_name": self.new_manufacturer_name,
            "description": self.new_description,
        }
        for col, value in new_display.items():
            if value:
                setattr(device, col, value)
        self.old_loaded = _clear_application_loaded(device)

        self.renamed = []
        self.deleted_params = []
        self.deleted_com_objects = []

        valid_unpadded = {unpadded_id(ref): ref for ref in valid}
        # The rows of refs the new application spells the same way first: when a parameter ref
        # is stored under two spellings, that row is kept and the other one dropped.
        params = sorted(
            device.parameters,
            key=lambda p: self._remap(p.ref_id, valid, {}) is None,
        )
        kept: set[str] = set()
        for param in params:
            new_ref = self._remap(param.ref_id, valid, valid_unpadded)
            if new_ref in kept:
                new_ref = None
            if new_ref is None:
                self.deleted_params.append(
                    [
                        param.id,
                        param.ref_id,
                        param.value,
                        param.customized_text,
                        param.grant_use_by_customer,
                    ]
                )
                session.delete(param)
                continue
            kept.add(new_ref)
            if new_ref != param.ref_id:
                self.renamed.append(["P", str(param.id), param.ref_id, new_ref])
                param.ref_id = new_ref

        for co in list(device.com_objects):
            new_ref = self._remap(co.ref_id, valid, {})
            if new_ref is None:
                self.deleted_com_objects.append(_snapshot_com_object(co))
                session.delete(co)
                continue
            # ETS4 can store a fully app-prefixed instance_ref_id; re-prefix it to the new
            # application too, or the qualified lookup would double-prefix (NEWAPP_OLDAPP_...).
            if co.instance_ref_id.startswith(self.old_app_id):
                new_inst = self.new_app_id + co.instance_ref_id[len(self.old_app_id) :]
                if new_inst != co.instance_ref_id:
                    self.renamed.append(
                        ["OI", str(co.id), co.instance_ref_id, new_inst]
                    )
                    co.instance_ref_id = new_inst
            if new_ref != co.ref_id:
                self.renamed.append(["O", str(co.id), co.ref_id, new_ref])
                co.ref_id = new_ref
        session.flush()
        session.expire(device, ["parameters", "com_objects"])

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        if self.old_product_ref_id is not None:
            device.product_ref_id = self.old_product_ref_id
        device.hardware2program_ref_id = self.old_hardware2program_ref_id
        device.application_program_ref_id = self.old_app_id
        if self.old_display is not None:
            for col, value in self.old_display.items():
                setattr(device, col, value)
        if self.old_loaded is not None:
            _restore_application_loaded(device, self.old_loaded)

        for kind, row_id, old_ref, _new_ref in self.renamed:
            if kind == "P":
                param = session.get(Parameter, int(row_id))
                if param is not None:
                    param.ref_id = old_ref
                continue
            co = session.get(ComObject, int(row_id))
            if co is None:
                continue
            if kind == "OI":
                co.instance_ref_id = old_ref
            else:
                co.ref_id = old_ref

        for pid, ref_id, value, *later in self.deleted_params:
            customized_text, grant_use_by_customer = later or (None, None)
            param = Parameter(
                device_id=self.device_id,
                ref_id=ref_id,
                value=value,
                customized_text=customized_text,
                grant_use_by_customer=grant_use_by_customer,
            )
            param.id = pid
            session.add(param)

        for snap in self.deleted_com_objects:
            _restore_com_object(session, self.device_id, snap)
        session.flush()
        session.expire(device, ["parameters", "com_objects"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "new_product_ref_id": self.new_product_ref_id,
            "new_hardware2program_ref_id": self.new_hardware2program_ref_id,
            "old_app_id": self.old_app_id,
            "new_app_id": self.new_app_id,
            "valid_ref_ids": self.valid_ref_ids,
            "new_order_number": self.new_order_number,
            "new_hardware_name": self.new_hardware_name,
            "new_product_name": self.new_product_name,
            "new_manufacturer_name": self.new_manufacturer_name,
            "new_description": self.new_description,
            "old_product_ref_id": self.old_product_ref_id,
            "old_hardware2program_ref_id": self.old_hardware2program_ref_id,
            "old_display": self.old_display,
            "renamed": self.renamed,
            "deleted_params": self.deleted_params,
            "deleted_com_objects": self.deleted_com_objects,
            "old_loaded": self.old_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UpdateDeviceApplication:
        return cls(**data)


_APPLICATION_LOADED = (
    "application_program_loaded",
    "parameters_loaded",
    "communication_part_loaded",
)

# DeviceInstance commissioning blobs that identify the loaded image (captured verbatim into
# extra_attributes on import). An application change invalidates them — they belong to the OLD
# program — so clear them alongside the loaded flags; leaving them would attach the old program's
# image/checksums to the new one on export.
_LOADED_IMAGE_ATTRS = ("CheckSums", "LoadedImage")


def rename_bus_interfaces(device: Device, names: Mapping[str, str]) -> dict[str, str]:
    """See :func:`.ip_secure.rename_bus_interfaces`."""
    raw = (device.extra_subtrees or {}).get("BusInterfaces")
    if not raw or not names:
        return {}
    root = ip_secure.bus_interfaces(raw)
    renamed = ip_secure.rename_bus_interfaces(root, names)
    if renamed:
        device.extra_subtrees = {
            **(device.extra_subtrees or {}),
            "BusInterfaces": ET.tostring(root, encoding="unicode"),
        }
    return renamed


def _clear_application_loaded(device: Device) -> list[Any]:
    """Clear the loaded-application flags and the now-stale loaded-image attributes; return the old
    values ``[flags, removed_attributes, loaded_revision]`` for undo."""
    old = [getattr(device, name) for name in _APPLICATION_LOADED]
    for name in _APPLICATION_LOADED:
        setattr(device, name, False)
    attrs = dict(device.extra_attributes or {})
    removed = {k: attrs.pop(k) for k in _LOADED_IMAGE_ATTRS if k in attrs}
    if removed:
        device.extra_attributes = (
            attrs  # reassign: the JSON column is not mutation-tracked
        )
    return [old, removed, device.loaded_revision]


def _restore_application_loaded(device: Device, saved: Sequence[Any]) -> None:
    """Undo :func:`_clear_application_loaded`, as far as the device is still what it was."""
    values, removed, *revision = saved
    unchanged = revision == [device.loaded_revision]
    for name, value in zip(_APPLICATION_LOADED, values, strict=True):
        setattr(device, name, value and unchanged)
    if removed and unchanged:
        device.extra_attributes = {**(device.extra_attributes or {}), **removed}


@_register
@dataclass
class ChangeDeviceApplication(Event):
    """Switch a device to another application program of its hardware, starting from that
    application's defaults ("Change Application Program") or with values carried over from the
    old one ("Update Application Program Version").

    Parameters, module instances, com objects with their group-address links, binary data, the
    group-object tree and the channel instances are removed; the new application's module
    instances, ``parameters`` and com objects are added. ``com_object_data`` holds, per entry of
    ``com_objects``, the flags, priority, datapoint type, description, acknowledged group
    addresses and links to set, or ``None``. The application, parameter and communication loaded flags are cleared. The individual address,
    name, serial number, security and IP settings, additional addresses and bus interfaces stay;
    ``bus_interfaces`` gives the bus interfaces the ids they have in the new application.
    """

    event_type: ClassVar[str] = "ChangeDeviceApplication"

    device_id: int
    new_hardware2program_ref_id: str
    new_app_id: str
    # [ref_id, channel_id] per row
    com_objects: list[list[str | None]] = field(default_factory=list[list[str | None]])
    # [instance_id, ref_id] per row
    module_instances: list[list[str]] = field(default_factory=list[list[str]])
    # [ref_id, value] per row
    parameters: list[list[str]] = field(default_factory=list[list[str]])
    com_object_data: list[dict[str, Any] | None] = field(
        default_factory=list[dict[str, Any] | None]
    )
    com_object_ids: list[int] = field(default_factory=list[int])
    module_instance_ids: list[int] = field(default_factory=list[int])
    parameter_ids: list[int] = field(default_factory=list[int])
    link_ids: list[int] = field(default_factory=list[int])
    # [old @RefId, new @RefId] per bus interface. Their passwords are no part of the event, as
    # they change without an undo step.
    bus_interfaces: list[list[str]] = field(default_factory=list[list[str]])
    # Captured on apply for revert.
    old_hardware2program_ref_id: str | None = None
    old_app_id: str | None = None
    old_fields: dict[str, Any] = field(default_factory=dict[str, Any])
    removed: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    _SUBTREE_KEY: ClassVar[str] = "ChannelInstances"

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.old_hardware2program_ref_id = device.hardware2program_ref_id
        self.old_app_id = device.application_program_ref_id
        self.old_fields = {
            "loaded": _clear_application_loaded(device),
            "group_object_tree": device.group_object_tree,
            "extra_subtrees": device.extra_subtrees,
        }
        self.removed = []
        for rows in (
            device.parameters,
            device.module_instances,
            device.com_objects,
            device.binary_data,
            device.addin_data,
        ):
            for row in list(rows):
                self.removed.extend(_snapshot_subtree(row))
                session.delete(row)
        session.flush()
        session.expire(
            device,
            [
                "parameters",
                "module_instances",
                "com_objects",
                "binary_data",
                "addin_data",
            ],
        )

        device.hardware2program_ref_id = self.new_hardware2program_ref_id
        device.application_program_ref_id = self.new_app_id
        device.group_object_tree = ""
        if device.extra_subtrees and self._SUBTREE_KEY in device.extra_subtrees:
            device.extra_subtrees = {
                key: value
                for key, value in device.extra_subtrees.items()
                if key != self._SUBTREE_KEY
            } or None
        self.bus_interfaces = [
            list(names)
            for names in rename_bus_interfaces(
                device, {old: new for old, new in self.bus_interfaces}
            ).items()
        ]

        added_instances: list[ModuleInstance] = []
        for i, (instance_id, ref_id) in enumerate(self.module_instances):
            instance = ModuleInstance(
                device_id=self.device_id, instance_id=instance_id, ref_id=ref_id
            )
            if i < len(self.module_instance_ids):
                instance.id = self.module_instance_ids[i]
            session.add(instance)
            added_instances.append(instance)
        added_parameters: list[Parameter] = []
        for i, (ref_id, value) in enumerate(self.parameters):
            parameter = Parameter(device_id=self.device_id, ref_id=ref_id, value=value)
            if i < len(self.parameter_ids):
                parameter.id = self.parameter_ids[i]
            session.add(parameter)
            added_parameters.append(parameter)
        added_objects: list[ComObject] = []
        for i, (ref_id, channel_id) in enumerate(self.com_objects):
            assert ref_id is not None
            com_object = ComObject(
                device_id=self.device_id, ref_id=ref_id, channel_id=channel_id
            )
            data = self.com_object_data[i] if i < len(self.com_object_data) else None
            for name, value in (data or {}).get("fields", {}).items():
                setattr(com_object, name, value)
            if i < len(self.com_object_ids):
                com_object.id = self.com_object_ids[i]
            session.add(com_object)
            added_objects.append(com_object)
        session.flush()
        added_links: list[ComObjectLink] = []
        for com_object, data in zip(added_objects, self.com_object_data, strict=False):
            for group_address_id, is_sending in (data or {}).get("links", []):
                link = ComObjectLink(
                    com_object_id=com_object.id,
                    group_address_id=group_address_id,
                    is_sending=is_sending,
                )
                if len(added_links) < len(self.link_ids):
                    link.id = self.link_ids[len(added_links)]
                session.add(link)
                added_links.append(link)
        session.flush()
        self.module_instance_ids = [row.id for row in added_instances]
        self.parameter_ids = [row.id for row in added_parameters]
        self.com_object_ids = [row.id for row in added_objects]
        self.link_ids = [row.id for row in added_links]

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        # Also the rows a calculation added since, which are no step: they belong to the
        # application the device leaves.
        for rows in (
            device.parameters,
            device.module_instances,
            device.com_objects,
            device.binary_data,
            device.addin_data,
        ):
            for row in list(rows):
                session.delete(row)
        session.flush()
        device.hardware2program_ref_id = self.old_hardware2program_ref_id
        device.application_program_ref_id = self.old_app_id
        if self.old_fields:
            _restore_application_loaded(device, self.old_fields["loaded"])
            device.group_object_tree = self.old_fields["group_object_tree"]
            # The device's Tool Keys (a download) and its KNX IP Secure passwords may have
            # changed since, without an undo step; they stay.
            restored = dict(self.old_fields["extra_subtrees"] or {})
            for name in SECURITY_SUBTREES:
                current = (device.extra_subtrees or {}).get(name)
                restored.pop(name, None)
                if current:
                    restored[name] = current
            device.extra_subtrees = restored or None
        rename_bus_interfaces(device, {new: old for old, new in self.bus_interfaces})
        _restore_rows(session, self.removed)
        session.expire(device)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "new_hardware2program_ref_id": self.new_hardware2program_ref_id,
            "new_app_id": self.new_app_id,
            "com_objects": self.com_objects,
            "module_instances": self.module_instances,
            "parameters": self.parameters,
            "com_object_data": self.com_object_data,
            "com_object_ids": self.com_object_ids,
            "module_instance_ids": self.module_instance_ids,
            "parameter_ids": self.parameter_ids,
            "link_ids": self.link_ids,
            "bus_interfaces": self.bus_interfaces,
            "old_hardware2program_ref_id": self.old_hardware2program_ref_id,
            "old_app_id": self.old_app_id,
            "old_fields": self.old_fields,
            "removed": self.removed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChangeDeviceApplication:
        return cls(**data)


@_register
@dataclass
class SyncDeviceComObjects(Event):
    """Reconcile a device's com-object rows to a target set of ``[ref_id, channel_id]`` — the
    parameter-driven "should exist" set after a structure-driving parameter change. Adds rows for new
    refs (default/inherited flags), removes rows whose ref is no longer wanted (their links cascade),
    and leaves survivors untouched (flags + links preserved). Reversible: added rows are dropped and
    removed rows re-created with their original ids, flags and links (mirrors UpdateDeviceApplication).
    The device's tables hold its links and every object's flags, so a changed set marks its group
    communication as not loaded, with a link removed also that of the devices it affects.
    """

    event_type: ClassVar[str] = "SyncDeviceComObjects"

    device_id: int
    target: list[list[str | None]] = field(default_factory=list[list[str | None]])
    # The app program id, so existing rows can be resolved to the same qualified per-instance ref the
    # ``target`` speaks (module instances collapse in ``ComObject.ref_id``; see
    # :func:`qualified_com_object_ref`). Empty only for legacy/non-module callers, where ``ref_id`` is
    # already the qualified id.
    app_program_id: str = ""
    added_ids: list[int] = field(default_factory=list[int])
    removed: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # The id of each group object the step has added, by its ref in ``target``. Later steps name
    # the objects by these. Stored as a third element of the ``target`` rows: earlier versions
    # read only two, but fail on a field they do not know.
    object_ids: dict[str, int] = field(default_factory=dict[str, int])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        target_refs = {row[0] for row in self.target}
        # Match on the qualified per-instance ref, not the stored (module-instance-stripped) ``ref_id``
        # — otherwise every imported module object mismatches ``target`` and would be deleted and
        # recreated, dropping its links and flag overrides.
        existing_by_qual = {
            qualified_com_object_ref(
                co.ref_id, co.instance_ref_id, self.app_program_id
            ): co
            for co in device.com_objects
        }

        gone = [co for qual, co in existing_by_qual.items() if qual not in target_refs]
        existing_quals = set(existing_by_qual)
        to_add = [row for row in self.target if row[0] not in existing_quals]
        affected = {self.device_id} if gone or to_add else set[int]()
        for co in gone:
            for link in co.links:
                affected |= devices_affected_by_link(
                    session, co.id, link.group_address_id
                )
        self.cleared = mark_not_loaded(session, affected)
        self.removed = []
        for co in gone:
            self.removed.append(_snapshot_com_object(co))
            session.delete(co)
        session.flush()

        # A calculation since the undo can have changed which objects are missing, so their
        # position does not tell the ids. A step of an earlier version may know no more than that.
        ids = self.object_ids or {
            str(row[0]): row_id
            for row, row_id in zip(to_add, self.added_ids, strict=False)
        }
        kept = {q: co for q, co in existing_by_qual.items() if q in target_refs}
        renumbered = self._take_misnumbered(session, ids, kept)
        for snap in renumbered:
            if snap["id"] is not None:
                _restore_com_object(session, self.device_id, snap)
        # First the objects with an id, so that a new one does not get it.
        to_add.sort(key=lambda row: row[0] not in ids)
        new_cos: list[ComObject] = []
        for row in to_add:
            ref_id, channel_id = row[0], (row[1] if len(row) > 1 else None)
            co = ComObject(
                device_id=self.device_id, ref_id=ref_id, channel_id=channel_id
            )
            if ref_id in ids:
                co.id = ids[ref_id]
            session.add(co)
            new_cos.append(co)
        session.flush()
        for snap in renumbered:
            if snap["id"] is None:
                _restore_com_object(session, self.device_id, snap)
        self.object_ids = {**ids, **{co.ref_id: co.id for co in new_cos}}
        session.expire(device, ["com_objects"])
        self.added_ids = [co.id for co in new_cos]

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        found: dict[str, int] = {}
        for cid in self.added_ids:
            co = session.get(ComObject, cid)
            if co is not None:
                ref = qualified_com_object_ref(
                    co.ref_id, co.instance_ref_id, self.app_program_id
                )
                found[ref] = cid
                session.delete(co)  # links cascade
        # A step of an earlier version does not tell yet which id is whose. Learned only when all
        # its objects are still there; else their position has to tell it.
        if not self.object_ids and len(found) == len(self.added_ids):
            self.object_ids = found
        session.flush()
        for snap in self.removed:
            _restore_com_object(session, self.device_id, snap)
        session.flush()
        session.expire(device, ["com_objects"])
        restore_loaded(
            session,
            self.cleared,
            also=(self.device_id,) if self.added_ids or self.removed else (),
        )

    def _take_misnumbered(
        self, session: Session, ids: dict[str, int], kept: dict[str, ComObject]
    ) -> list[dict[str, Any]]:
        """Remove the group objects a calculation since the undo has shown with another id than
        later steps name them by (``ids``), or with the id of another one. Returns them as
        :func:`_restore_com_object` adds them again, with the right id or ``None`` for a new one.
        An id that another device has is not freed: the redo fails, or a later step would
        change that device."""
        by_id = {co.id: co for co in kept.values()}
        new_ids: dict[int, int | None] = {}
        for ref, row_id in ids.items():
            shown = kept.get(ref)
            if shown is not None and shown.id == row_id:
                continue
            if row_id in by_id:
                new_ids.setdefault(row_id, None)
            if shown is not None:
                new_ids[shown.id] = row_id
        taken = [
            {**_snapshot_com_object(by_id[old]), "id": new}
            for old, new in new_ids.items()
        ]
        for old in new_ids:
            session.delete(by_id[old])
        session.flush()
        return taken

    def changes_links(self, session: Session, *, undo: bool) -> bool:
        """Whether applying (or undoing) the event now changes a link: it removes a linked
        object or brings one back. An object it added can have a link too when it is undone, by
        a change that is no undo step."""
        if undo and any(snap["links"] for snap in self.removed):
            return True
        linked = session.query(ComObject.ref_id, ComObject.instance_ref_id).filter(
            ComObject.links.any()
        )
        if undo:
            linked = linked.filter(ComObject.id.in_(self.added_ids))
            return linked.first() is not None
        target_refs = {row[0] for row in self.target}
        return any(
            qualified_com_object_ref(ref_id, instance_ref_id, self.app_program_id)
            not in target_refs
            for ref_id, instance_ref_id in linked.filter_by(device_id=self.device_id)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "target": [
                [*[*row, None][:2], self.object_ids[row[0]]]
                if row[0] in self.object_ids
                else row
                for row in self.target
            ],
            "app_program_id": self.app_program_id,
            "added_ids": self.added_ids,
            "removed": self.removed,
            "cleared": self.cleared,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncDeviceComObjects:
        rows: list[list[Any]] = data.get("target", [])
        fields: dict[str, Any] = {**data, "target": [row[:2] for row in rows]}
        ids = {row[0]: row[2] for row in rows if len(row) > 2}
        return cls(**fields, object_ids=ids)


@_register
@dataclass
class EditDeviceInstances(Event):
    """Remove overrides and replace only the named module instances, including arguments."""

    event_type: ClassVar[str] = "EditDeviceInstances"
    device_id: int
    reset: list[str]
    remove: list[str]
    modules: list[dict[str, Any]]
    previous: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    added_ids: list[int] = field(default_factory=list[int])
    loaded: list[Any] = field(default_factory=list[Any])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("Missing device")
        reset, remove = set(self.reset), set(self.remove)
        gone: list[Parameter | ModuleInstance] = [
            p for p in device.parameters if p.ref_id in reset
        ]
        gone.extend(m for m in device.module_instances if m.instance_id in remove)
        if len(gone) != len(reset) + len(remove):
            raise ValueError("Ambiguous or missing device instance")
        self.loaded = _clear_application_loaded(device)
        self.previous = [_row_to_dict(row) for row in gone]
        for row in gone:
            session.delete(row)
        session.flush()
        added = [
            ModuleInstance(device_id=device.id, **values) for values in self.modules
        ]
        for module, row_id in zip(added, self.added_ids, strict=False):
            module.id = row_id
        session.add_all(added)
        session.flush()
        self.added_ids = [m.id for m in added]
        session.expire(device, ["parameters", "module_instances"])

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("Missing device")
        for module in list(device.module_instances):
            if module.id in self.added_ids:
                session.delete(module)
        session.flush()
        _restore_rows(session, self.previous)
        _restore_application_loaded(device, self.loaded)
        session.expire(device, ["parameters", "module_instances"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "reset": self.reset,
            "remove": self.remove,
            "modules": self.modules,
            "previous": self.previous,
            "added_ids": self.added_ids,
            "loaded": self.loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EditDeviceInstances:
        return cls(**data)


@_register
@dataclass
class SyncDeviceModuleInstances(Event):
    """Bring a device's saved module instances in line with a parameter change: add the instances it
    created (``[instance_id, ref_id]`` each) and remove those it ended (``remove``, saved instance
    ids). Rows carrying what an import captured (arguments, repeat index) are never removed, and
    parameter values are separate rows that stay, so an instance that comes back gets them again."""

    event_type: ClassVar[str] = "SyncDeviceModuleInstances"

    device_id: int
    instances: list[list[str]] = field(default_factory=list[list[str]])
    remove: list[str] = field(default_factory=list[str])
    added_ids: list[int] = field(default_factory=list[int])
    removed: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        gone = set(self.remove)
        self.removed = []
        for row in list(device.module_instances):
            if row.instance_id in gone and not row.arguments and not row.repeat_index:
                self.removed.append(
                    {
                        "id": row.id,
                        "instance_id": row.instance_id,
                        "ref_id": row.ref_id,
                        "repeat_index": row.repeat_index,
                        "arguments": [dict(a) for a in row.arguments],
                    }
                )
                session.delete(row)
        session.flush()
        kept = {
            mi.instance_id
            for mi in device.module_instances
            if mi.id not in {r["id"] for r in self.removed}
        }
        rows: list[ModuleInstance] = []
        for instance_id, ref_id in self.instances:
            if instance_id in kept:
                continue
            row = ModuleInstance(
                device_id=self.device_id, instance_id=instance_id, ref_id=ref_id
            )
            if len(rows) < len(self.added_ids):
                row.id = self.added_ids[len(rows)]
            session.add(row)
            rows.append(row)
        session.flush()
        session.expire(device, ["module_instances"])
        self.added_ids = [row.id for row in rows]

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        for row_id in self.added_ids:
            row = session.get(ModuleInstance, row_id)
            if row is not None:
                session.delete(row)
        session.flush()
        for snap in self.removed:
            session.add(
                ModuleInstance(
                    id=snap["id"],
                    device_id=self.device_id,
                    instance_id=snap["instance_id"],
                    ref_id=snap["ref_id"],
                    repeat_index=snap.get("repeat_index", ""),
                    arguments=[dict(a) for a in snap.get("arguments", [])],
                )
            )
        session.flush()
        session.expire(device, ["module_instances"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "instances": self.instances,
            "remove": self.remove,
            "added_ids": self.added_ids,
            "removed": self.removed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncDeviceModuleInstances:
        return cls(**data)


@_register
@dataclass
class SetParameter(Event):
    event_type: ClassVar[str] = "SetParameter"

    device_id: int
    ref_id: str
    value: str
    existed: bool | None = None
    old_value: str | None = None
    parameter_id: int | None = None
    # The device's parameters were loaded before (at its ``loaded_revision``): a changed value
    # marks them not loaded.
    parameters_were_loaded: bool = False
    loaded_revision: int | None = None
    # The parameter with its device, and the value as shown, for the history.
    target: str = ""
    detail: str = ""

    def _find(self, session: Session) -> Parameter | None:
        """The device's row of the parameter ref: under ``ref_id``, else under its unpadded
        spelling (an application may pad the numbers of its ids with zeros, a project stores
        them without; see ``unpadded_id``), which then keeps its spelling."""
        query = session.query(Parameter).filter_by(device_id=self.device_id)
        param = query.filter_by(ref_id=self.ref_id).first()
        if param is None and (unpadded := unpadded_id(self.ref_id)) != self.ref_id:
            param = query.filter_by(ref_id=unpadded).first()
        return param

    def apply(self, session: Session) -> None:
        param = self._find(session)
        if param is None or param.value != self.value:
            device = session.get(Device, self.device_id)
            self.parameters_were_loaded = (
                device is not None and device.parameters_loaded
            )
            if device is not None:
                self.loaded_revision = device.loaded_revision
                device.parameters_loaded = False
        if param is not None:
            self.existed = True
            self.old_value = param.value
            param.value = self.value
        else:
            self.existed = False
            param = Parameter(
                device_id=self.device_id, ref_id=self.ref_id, value=self.value
            )
            # On redo, a value calculated since the undo, stored as no step, may have the id.
            if (
                self.parameter_id is not None
                and session.get(Parameter, self.parameter_id) is None
            ):
                param.id = self.parameter_id
            session.add(param)
            session.flush()
            self.parameter_id = param.id

    def revert(self, session: Session) -> None:
        if self.existed:
            param = self._find(session)
            if param is not None and self.old_value is not None:
                param.value = self.old_value
        else:
            param = session.get(Parameter, self.parameter_id)
            if param is not None:
                session.delete(param)
        if not self.existed or self.old_value != self.value:
            restore_loaded(
                session,
                {
                    str(self.device_id): [
                        self.parameters_were_loaded,
                        self.loaded_revision,
                    ]
                },
                "parameters_loaded",
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "ref_id": self.ref_id,
            "value": self.value,
            "existed": self.existed,
            "old_value": self.old_value,
            "parameter_id": self.parameter_id,
            "parameters_were_loaded": self.parameters_were_loaded,
            "loaded_revision": self.loaded_revision,
            **_texts(self.target, self.detail),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetParameter:
        return cls(**data)


@_register
@dataclass
class ResetDeviceParameters(Event):
    """Take away every stored parameter value of a device, so that it has those of a new device of
    its application: also the values of module instances it does not have now, which would come
    back with them. ``values`` (``[ref_id, value]`` each) are stored in their place: what the
    application calculates in a new device. A parameter in ``values`` keeps the label and the
    release for the customer it had."""

    event_type: ClassVar[str] = "ResetDeviceParameters"

    device_id: int
    values: list[list[str]] = field(default_factory=list[list[str]])
    # The device, for the history.
    target: str = ""
    # The id of each row in ``values``, and the rows that were stored before.
    added_ids: list[int] = field(default_factory=list[int])
    removed: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    # As in SetParameter.
    parameters_were_loaded: bool = False
    loaded_revision: int | None = None

    @staticmethod
    def _delete_all(session: Session, device: Device) -> None:
        for row in list(device.parameters):
            session.delete(row)
        session.flush()
        session.expire(device, ["parameters"])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.parameters_were_loaded = device.parameters_loaded
        self.loaded_revision = device.loaded_revision
        device.parameters_loaded = False
        self.removed = [
            row
            for parameter in device.parameters
            for row in _snapshot_subtree(parameter)
        ]
        self._delete_all(session, device)
        before = {unpadded_id(row["ref_id"]): row for row in self.removed}
        added: list[Parameter] = []
        for i, (ref_id, value) in enumerate(self.values):
            old = before.get(unpadded_id(ref_id), {})
            parameter = Parameter(
                device_id=self.device_id,
                ref_id=ref_id,
                value=value,
                customized_text=old.get("customized_text"),
                grant_use_by_customer=old.get("grant_use_by_customer"),
            )
            # On redo, a value calculated since the undo, stored as no step, may have the id.
            if (
                i < len(self.added_ids)
                and session.get(Parameter, self.added_ids[i]) is None
            ):
                parameter.id = self.added_ids[i]
            session.add(parameter)
            added.append(parameter)
        session.flush()
        session.expire(device, ["parameters"])
        self.added_ids = [parameter.id for parameter in added]

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        # Also the values calculated since, which are no step: the device gets back exactly
        # those it had.
        self._delete_all(session, device)
        _restore_rows(session, self.removed)
        session.expire(device, ["parameters"])
        restore_loaded(
            session,
            {str(self.device_id): [self.parameters_were_loaded, self.loaded_revision]},
            "parameters_loaded",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "values": self.values,
            "added_ids": self.added_ids,
            "removed": self.removed,
            "parameters_were_loaded": self.parameters_were_loaded,
            "loaded_revision": self.loaded_revision,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResetDeviceParameters:
        return cls(**data)


def _reread(session: Session) -> None:
    """Between two events of a step: write what the one did, and let the next read the rows anew,
    as after the commit between two steps. An event moves, adds and deletes rows by their key, so
    a list loaded before (``segment.devices``) would still have a device that has left, and the
    delete of the segment would take it along."""
    session.flush()
    session.expire_all()


@_register
@dataclass
class CompositeEvent(Event):
    """A group of sub-events applied and reverted as a single undo step.

    Used when one user action must persist several events atomically — e.g. changing a structure
    parameter (:class:`SetParameter`) plus the com-object re-instantiation it triggers
    (:class:`SyncDeviceComObjects`) — so one undo/redo reverts/re-applies the whole action instead of
    leaving an inconsistent half-state. Sub-events apply in order and revert in reverse; each captures
    its own reversal state on apply (so re-serialising after apply persists it for reopen). Links
    that follow each other are written together (see :class:`_LinkRun`)."""

    event_type: ClassVar[str] = "Composite"

    events: list[Event] = field(default_factory=list[Event])
    label: str | None = None
    # The step as the history names it, as an event {"type", "data"} worded when shown (so in
    # the language shown); ``label`` stays for a reader that does not know it.
    label_as: dict[str, Any] | None = None

    def apply(self, session: Session) -> None:
        # What the event store noted when this was a step of its own does not count again.
        self.cleared = {}
        with share_group_address_style(session):
            for event in _links_together(self.events):
                event.apply(session)
                _reread(session)

    def revert(self, session: Session) -> None:
        for event in reversed(_links_together(self.events)):
            event.revert(session)
            # Here, not after the whole step: an event before it can bring back what was loaded
            # before it cleared that itself.
            restore_loaded(session, getattr(event, "cleared", None) or {})
            _reread(session)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "events": [
                {"type": event.event_type, "data": event_data(event)}
                for event in self.events
            ]
        }
        if self.label is not None:
            data["label"] = self.label
        if self.label_as is not None:
            data["label_as"] = self.label_as
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompositeEvent:
        if unknown := data.keys() - {"events", "label", "label_as"}:
            raise UnreadableStep(f"Unknown data of Composite: {sorted(unknown)}")
        events = [deserialize_event(sub["type"], sub["data"]) for sub in data["events"]]
        # Earlier versions did not tell what a download wrote into the project beside its record.
        records = {
            event.device_id: event
            for event in events
            if isinstance(event, SetDeviceCommissioning) and event.download
        }
        for event in events:
            if (
                isinstance(event, UpsertDeviceBinaryData)
                and (record := records.get(event.device_id)) is not None
            ):
                event.download = True
                event.revision = record.revision
        return cls(
            events=events,
            label=data.get("label"),
            label_as=data.get("label_as"),
        )


@_register
@dataclass
class CreateGroupAddress(Event):
    """Insert a group address, creating any missing containing ranges, as a single undoable step.

    ``levels`` is the ``[range_start, range_end, name]`` chain (top → leaf) for the project style —
    see :func:`xknxeditor.proj.core.addressing.ranges_for`. ``range_ids`` and ``created``, filled
    on apply, hold each level's id and whether this event made it, so revert drops only what it added
    and redo rebuilds with identical ids; when ``range_ids`` is already given (for an existing
    chain or on replay), a matching row with that id is preferred over searching by start."""

    event_type: ClassVar[str] = "CreateGroupAddress"

    installation_id: int
    address: int
    name: str
    levels: list[list[Any]] = field(default_factory=list[list[Any]])
    range_ids: list[int] = field(default_factory=list[int])
    created: list[bool] = field(default_factory=list[bool])
    ga_id: int | None = None

    def apply(self, session: Session) -> None:
        parent_id: int | None = None
        range_ids: list[int] = []
        created: list[bool] = []
        for i, (start, end, range_name) in enumerate(self.levels):
            existing = None
            if i < len(self.range_ids):
                candidate = session.get(GroupRange, self.range_ids[i])
                if (
                    candidate is not None
                    and candidate.installation_id == self.installation_id
                    and candidate.parent_id == parent_id
                    and candidate.range_start == start
                ):
                    existing = candidate
            if existing is None:
                existing = (
                    session.query(GroupRange)
                    .filter_by(
                        installation_id=self.installation_id,
                        parent_id=parent_id,
                        range_start=start,
                    )
                    .first()
                )
            if existing is None:
                group_range = GroupRange(
                    installation_id=self.installation_id,
                    parent_id=parent_id,
                    range_start=start,
                    range_end=end,
                    name=range_name,
                )
                if i < len(self.range_ids):
                    group_range.id = self.range_ids[i]
                session.add(group_range)
                session.flush()
                created.append(True)
            else:
                group_range = existing
                created.append(False)
            range_ids.append(group_range.id)
            parent_id = group_range.id
        self.range_ids = range_ids
        self.created = created

        ga = GroupAddress(
            group_range_id=parent_id, address=self.address, name=self.name
        )
        if self.ga_id is not None:
            ga.id = self.ga_id
        session.add(ga)
        session.flush()
        self.ga_id = ga.id

    def revert(self, session: Session) -> None:
        # Remove the topmost range this event created (cascade takes the deeper ones and the group
        # address); if none were created, delete just the group address.
        first_created = next((i for i, made in enumerate(self.created) if made), None)
        if first_created is not None:
            target = session.get(GroupRange, self.range_ids[first_created])
        else:
            target = session.get(GroupAddress, self.ga_id)
        if target is not None:
            session.delete(target)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "address": self.address,
            "name": self.name,
            "levels": self.levels,
            "range_ids": self.range_ids,
            "created": self.created,
            "ga_id": self.ga_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateGroupAddress:
        return cls(**data)


def _may_be_secured(
    session: Session, group_address: GroupAddress, device_id: int | None = None
) -> bool:
    """Whether the group address is or may become secured by a change of its links (with
    ``device_id`` joining): never with Security ``Off``; with ``On``, a key or a securely
    commissioned device on it (``Auto``, see :mod:`.ga_security`) it may. The mode is the one
    that counts, a group above it may force it."""
    mode = effective_mode(group_address)
    if mode == "Off":
        return False
    if mode == "On" or group_address.security_key:
        return True
    joining = session.get(Device, device_id) if device_id is not None else None
    if joining is not None and secure_commissioned(joining):
        return True
    return commissioned_device_on(session, group_address.id)


def _devices_on(session: Session, group_address_id: int) -> set[int]:
    """The devices with a group object linked to the group address."""
    return {
        device_id
        for (device_id,) in session.query(ComObject.device_id)
        .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
        .filter(ComObjectLink.group_address_id == group_address_id)
    }


def _devices_on_each(
    session: Session, group_address_ids: Collection[int]
) -> dict[int, set[int]]:
    """:func:`_devices_on` for several group addresses."""
    on: dict[int, set[int]] = {ga_id: set() for ga_id in group_address_ids}
    for ids in portions(group_address_ids):
        for ga_id, device_id in (
            session.query(ComObjectLink.group_address_id, ComObject.device_id)
            .join(ComObject, ComObjectLink.com_object_id == ComObject.id)
            .filter(ComObjectLink.group_address_id.in_(ids))
            .distinct()
        ):
            on[ga_id].add(device_id)
    return on


def _rows_of[T: (ComObjectLink, Device, GroupAddress)](
    session: Session, model: type[T], ids: Collection[int]
) -> dict[int, T]:
    return {
        row.id: row
        for some in portions(ids)
        for row in session.query(model).filter(model.id.in_(some))
    }


def devices_affected_by_link(
    session: Session, com_object_id: int, group_address_id: int
) -> set[int]:
    """The devices whose group communication a change of this link changes: the group object's
    own device and, for a secured group address, every device linked to it (their Security
    Individual Address Tables list each other)."""
    affected: set[int] = set()
    com_object = session.get(ComObject, com_object_id)
    if com_object is not None:
        affected.add(com_object.device_id)
    group_address = session.get(GroupAddress, group_address_id)
    if group_address is not None and _may_be_secured(
        session, group_address, com_object.device_id if com_object else None
    ):
        affected |= _devices_on(session, group_address_id)
    return affected


_ADDRESS = "individual_address_loaded"
_COMMUNICATION = "communication_part_loaded"
_MEDIUM = "medium_config_loaded"


def mark_not_loaded(
    session: Session, device_ids: Collection[int], part: str = _COMMUNICATION
) -> dict[str, Any]:
    """Mark ``part`` (a "loaded" field of :class:`Device`) of the devices as not loaded. What
    :func:`restore_loaded` needs, by device id: whether it was loaded, also for one where it was
    not, and the device's ``loaded_revision``."""
    return _mark_part(_devices_of(session, device_ids), device_ids, part)


def _devices_of(session: Session, device_ids: Iterable[int]) -> dict[int, Device]:
    return {
        device_id: device
        for device_id in device_ids
        if (device := session.get(Device, device_id)) is not None
    }


def _mark_part(
    devices: Mapping[int, Device], device_ids: Collection[int], part: str
) -> dict[str, Any]:
    """:func:`mark_not_loaded` with the ``devices`` read already."""
    saved: dict[str, Any] = {}
    for device_id in sorted(device_ids):
        device = devices.get(device_id)
        if device is not None:
            saved[str(device_id)] = [getattr(device, part), device.loaded_revision]
            setattr(device, part, False)
    return saved


def restore_loaded(
    session: Session,
    saved: dict[str, Any],
    part: str = _COMMUNICATION,
    also: Iterable[int] = (),
) -> None:
    """After the undo of a step that marked ``part`` of the devices ``saved`` as not loaded (see
    :func:`mark_not_loaded`): it is loaded again when it was before and nothing was loaded into
    or unloaded from the device since. Else the device holds something other than what the undo
    brought back, and the part is not loaded. So it is too where that cannot be told: for the
    devices ``also`` when ``saved`` lacks them, and for a step stored by an earlier version,
    whose ``saved`` holds no revision."""
    also = set(also)
    devices = _devices_of(session, {*map(int, saved), *also})
    _restore_part(devices, saved, part, also)


def _restore_part(
    devices: Mapping[int, Device],
    saved: dict[str, Any],
    part: str,
    also: Collection[int],
) -> None:
    """:func:`restore_loaded` with the ``devices`` read already."""
    for device_id in {*map(int, saved), *also}:
        device = devices.get(device_id)
        if device is None:
            continue
        before = saved.get(str(device_id))
        setattr(
            device,
            part,
            isinstance(before, list | tuple)
            and list(cast("list[Any]", before)) == [True, device.loaded_revision],
        )


def _segment_devices(segment: Segment) -> list[int]:
    return [device.id for device in segment.devices]


def _devices_under(element: Area | Line | Segment) -> list[Device]:
    """The devices on an area, a line or a segment."""
    if isinstance(element, Area):
        return [device for line in element.lines for device in _devices_under(line)]
    if isinstance(element, Line):
        return [device for segment in element.segments for device in segment.devices]
    return list(element.devices)


def _addresses_loaded(devices: Iterable[Device]) -> dict[str, Any]:
    """What :func:`restore_loaded` needs for the individual addresses of ``devices``, before a
    step that changes them (a :class:`SetDeviceCommissioning` beside it marks those loaded)."""
    return {
        str(device.id): [device.individual_address_loaded, device.loaded_revision]
        for device in devices
    }


def _device_of(session: Session, com_object_id: int) -> set[int]:
    """The device of a group object, as a set (empty for an unknown one)."""
    com_object = session.get(ComObject, com_object_id)
    return set() if com_object is None else {com_object.device_id}


@_register
@dataclass
class LinkComObject(Event):
    event_type: ClassVar[str] = "LinkComObject"

    com_object_id: int
    group_address_id: int
    is_sending: bool = False
    link_id: int | None = None
    # Devices whose group communication the step marks as not loaded (see mark_not_loaded).
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # What the history names: the group object (given by the caller) and the group address.
    target: str = ""
    detail: str = ""
    # The object's links that were sending before a sending link took over (one sends).
    previous_senders: list[int] = field(default_factory=list[int])

    def apply(self, session: Session) -> None:
        _LinkRun([self]).apply(session)

    def revert(self, session: Session) -> None:
        _LinkRun([self]).revert(session)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "com_object_id": self.com_object_id,
            "group_address_id": self.group_address_id,
            "is_sending": self.is_sending,
            "link_id": self.link_id,
            "cleared": self.cleared,
            **_texts(self.target, self.detail),
        }
        if self.previous_senders:
            data["previous_senders"] = self.previous_senders
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LinkComObject:
        return cls(**data)


class _LinkRun:
    """Links that are made, or taken back, one after the other. What that needs is read once for
    all of them and followed in memory; each event keeps what it would alone."""

    def __init__(self, events: Sequence[LinkComObject]) -> None:
        self._events = events

    def apply(self, session: Session) -> None:
        events = self._events
        own = self._own_devices(session)
        addresses = _rows_of(
            session, GroupAddress, {event.group_address_id for event in events}
        )
        modes = {ga_id: effective_mode(ga) for ga_id, ga in addresses.items()}
        # Never secured: who is on it does not matter.
        on = _devices_on_each(
            session, {ga_id for ga_id in modes if modes[ga_id] != "Off"}
        )
        devices = _rows_of(
            session, Device, {*own.values(), *(d for ids in on.values() for d in ids)}
        )
        secure = {d for d, device in devices.items() if secure_commissioned(device)}
        senders = self._senders(session)
        # The ids SQLite gives.
        highest = session.query(func.max(ComObjectLink.id)).scalar() or 0
        for event in events:
            device_id = own.get(event.com_object_id)
            affected = set[int]() if device_id is None else {device_id}
            address = addresses.get(event.group_address_id)
            if address is not None:
                event.detail = group_address_text(session, address)
                linked = on.get(address.id)
                if linked is not None:
                    if device_id is not None:
                        linked.add(device_id)
                    if (
                        modes[address.id] == "On"
                        or address.security_key
                        or linked & secure
                    ):
                        affected |= linked
            event.cleared = _mark_part(devices, affected, _COMMUNICATION)
            if event.link_id is None:
                event.link_id = highest + 1
            highest = max(highest, event.link_id)
            link = ComObjectLink(
                id=event.link_id,
                com_object_id=event.com_object_id,
                group_address_id=event.group_address_id,
                is_sending=event.is_sending,
            )
            if event.is_sending:
                previous = senders.get(event.com_object_id, [])
                event.previous_senders = [sender.id for sender in previous]
                for sender in previous:
                    sender.is_sending = False
                senders[event.com_object_id] = [link]
            session.add(link)
        session.flush()

    def revert(self, session: Session) -> None:
        events = self._events
        own = self._own_devices(session)
        links = _rows_of(
            session,
            ComObjectLink,
            {event.link_id for event in events if event.link_id is not None}.union(
                *(event.previous_senders for event in events)
            ),
        )
        devices = _rows_of(
            session,
            Device,
            {*own.values(), *(int(d) for event in events for d in event.cleared)},
        )
        for event in reversed(events):
            if event.link_id is not None and event.link_id in links:
                session.delete(links.pop(event.link_id))
            for sender_id in event.previous_senders:
                if sender_id in links:
                    links[sender_id].is_sending = True
            device_id = own.get(event.com_object_id)
            _restore_part(
                devices,
                event.cleared,
                _COMMUNICATION,
                () if device_id is None else (device_id,),
            )

    def _own_devices(self, session: Session) -> dict[int, int]:
        """The device of each group object."""
        found: dict[int, int] = {}
        for ids in portions({event.com_object_id for event in self._events}):
            for com_object_id, device_id in session.query(
                ComObject.id, ComObject.device_id
            ).filter(ComObject.id.in_(ids)):
                found[com_object_id] = device_id
        return found

    def _senders(self, session: Session) -> dict[int, list[ComObjectLink]]:
        """The sending links of the objects that get another one."""
        found: dict[int, list[ComObjectLink]] = {}
        objects = {event.com_object_id for event in self._events if event.is_sending}
        for ids in portions(objects):
            for link in (
                session.query(ComObjectLink)
                .filter(ComObjectLink.com_object_id.in_(ids))
                .filter(ComObjectLink.is_sending.is_(True))
                .order_by(ComObjectLink.id)
            ):
                found.setdefault(link.com_object_id, []).append(link)
        return found


def _links_together(events: Iterable[Event]) -> list[Event | _LinkRun]:
    """The events in their order, several links that follow each other as one."""
    found: list[Event | _LinkRun] = []
    for are_links, some in itertools.groupby(
        events, lambda event: isinstance(event, LinkComObject)
    ):
        run = list(some)
        if are_links and len(run) > 1:
            found.append(_LinkRun(cast("list[LinkComObject]", run)))
        else:
            found += run
    return found


COM_OBJECT_FLAGS = frozenset(
    {
        "read_flag",
        "write_flag",
        "communication_flag",
        "transmit_flag",
        "update_flag",
        "read_on_init_flag",
    }
)

# Valid per-instance ComObjectInstanceRef @Priority values (ComObjectPriority_t). ``None`` clears
# the override so the application/product default is inherited.
COM_OBJECT_PRIORITIES = ("Low", "High", "Alert")


@_register
@dataclass
class SetComObjectFlag(Event):
    """Force a com-object flag: ``True``/``False`` overrides it, ``None`` falls back to the product
    default."""

    event_type: ClassVar[str] = "SetComObjectFlag"

    com_object_id: int
    flag: str
    value: bool | None
    captured: bool = False
    old: bool | None = None
    old_override: bool | None = None
    # Devices whose group communication the step marks as not loaded (see mark_not_loaded).
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # The group object as the history names it (given by the caller).
    target: str = ""

    def apply(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None:
            self.old = getattr(com_object, self.flag)
            self.old_override = getattr(com_object, f"{self.flag}_override")
            self.captured = True
            # The flags are part of the group object table.
            if self.old != self.value:
                self.cleared = mark_not_loaded(session, {com_object.device_id})
            # Forcing a flag is both the effective value the device download programs AND an explicit
            # override the export must re-emit, so set the effective column and its ``_override`` twin.
            setattr(com_object, self.flag, self.value)
            setattr(com_object, f"{self.flag}_override", self.value)

    def revert(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None and self.captured:
            setattr(com_object, self.flag, self.old)
            setattr(com_object, f"{self.flag}_override", self.old_override)
            if self.old != self.value:
                restore_loaded(session, self.cleared, also=(com_object.device_id,))

    def to_dict(self) -> dict[str, Any]:
        return {
            "com_object_id": self.com_object_id,
            "flag": self.flag,
            "value": self.value,
            "captured": self.captured,
            "old": self.old,
            "old_override": self.old_override,
            "cleared": self.cleared,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComObjectFlag:
        return cls(**data)


@_register
@dataclass
class SetComObjectDatapointType(Event):
    """Pin (or clear with ``None``) the per-instance DatapointType of a group object
    (``ComObjectInstanceRef/@DatapointType``). ``None`` inherits the application/product default."""

    event_type: ClassVar[str] = "SetComObjectDatapointType"

    com_object_id: int
    datapoint_type: str | None
    captured: bool = False
    old: str | None = None
    # The group object as the history names it (given by the caller).
    target: str = ""

    def apply(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None:
            self.old = com_object.datapoint_type_override
            self.captured = True
            com_object.datapoint_type_override = self.datapoint_type

    def revert(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None and self.captured:
            com_object.datapoint_type_override = self.old

    def to_dict(self) -> dict[str, Any]:
        return {
            "com_object_id": self.com_object_id,
            "datapoint_type": self.datapoint_type,
            "captured": self.captured,
            "old": self.old,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComObjectDatapointType:
        return cls(**data)


@_register
@dataclass
class SetComObjectPriority(Event):
    """Set (or clear with ``None``) the per-instance Priority of a group object
    (``ComObjectInstanceRef/@Priority``). ``None`` inherits the application/product default."""

    event_type: ClassVar[str] = "SetComObjectPriority"

    com_object_id: int
    priority: str | None
    captured: bool = False
    old: str | None = None
    # Devices whose group communication the step marks as not loaded (see mark_not_loaded).
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # The group object as the history names it (given by the caller).
    target: str = ""

    def apply(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None:
            self.old = com_object.priority
            self.captured = True
            # The priority is part of the group object table.
            if self.old != self.priority:
                self.cleared = mark_not_loaded(session, {com_object.device_id})
            com_object.priority = self.priority

    def revert(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None and self.captured:
            com_object.priority = self.old
            if self.old != self.priority:
                restore_loaded(session, self.cleared, also=(com_object.device_id,))

    def to_dict(self) -> dict[str, Any]:
        return {
            "com_object_id": self.com_object_id,
            "priority": self.priority,
            "captured": self.captured,
            "old": self.old,
            "cleared": self.cleared,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComObjectPriority:
        return cls(**data)


@_register
@dataclass
class SetComObjectDescription(Event):
    """Set (or clear with ``None``) the per-instance Description of a group object
    (``ComObjectInstanceRef/@Description``). ``None`` inherits the application/product default."""

    event_type: ClassVar[str] = "SetComObjectDescription"

    com_object_id: int
    description: str | None
    captured: bool = False
    old: str | None = None
    # The group object as the history names it (given by the caller).
    target: str = ""

    def apply(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None:
            self.old = com_object.description_override
            self.captured = True
            com_object.description_override = self.description

    def revert(self, session: Session) -> None:
        com_object = session.get(ComObject, self.com_object_id)
        if com_object is not None and self.captured:
            com_object.description_override = self.old

    def to_dict(self) -> dict[str, Any]:
        return {
            "com_object_id": self.com_object_id,
            "description": self.description,
            "captured": self.captured,
            "old": self.old,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComObjectDescription:
        return cls(**data)


@_register
@dataclass
class SetGroupAddressDatapointType(Event):
    event_type: ClassVar[str] = "SetGroupAddressDatapointType"

    group_address_id: int
    datapoint_type: str | None
    captured: bool = False
    old: str | None = None
    # The group address as the history names it (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None:
            self.old = ga.datapoint_type
            self.captured = True
            self.target = group_address_text(session, ga)
            ga.datapoint_type = self.datapoint_type

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.captured:
            ga.datapoint_type = self.old

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "datapoint_type": self.datapoint_type,
            "captured": self.captured,
            "old": self.old,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupAddressDatapointType:
        return cls(**data)


@_register
@dataclass
class SetGroupAddressSecurity(Event):
    """Set a group address's KNX Data Secure state: its ``@Security`` mode (``"Auto"``/``"On"``/
    ``"Off"``, ``None`` = default), whether it is secured (``data_secure``) and its key (an
    ``enc1:`` token, kept once generated; ``security_key``/``old_security_key`` are encrypted
    like the column, see :mod:`project_secrets`). Devices linked to it then need a group download, so
    their group-communication loaded flag is cleared (restored on revert)."""

    event_type: ClassVar[str] = "SetGroupAddressSecurity"

    group_address_id: int
    security_mode: str | None
    data_secure: bool
    security_key: str | None
    captured: bool = False
    old_mode: str | None = None
    old_data_secure: bool = False
    old_security_key: str | None = None
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is None:
            return
        self.old_mode = ga.security_mode
        self.old_data_secure = ga.data_secure
        self.old_security_key = ga.security_key
        self.captured = True
        self.cleared = mark_not_loaded(
            session, _devices_on(session, self.group_address_id)
        )
        ga.security_mode = self.security_mode
        ga.data_secure = self.data_secure
        ga.security_key = self.security_key

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.captured:
            ga.security_mode = self.old_mode
            ga.data_secure = self.old_data_secure
            ga.security_key = self.old_security_key
            restore_loaded(
                session, self.cleared, also=_devices_on(session, self.group_address_id)
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "security_mode": self.security_mode,
            "data_secure": self.data_secure,
            "security_key": self.security_key,
            "captured": self.captured,
            "old_mode": self.old_mode,
            "old_data_secure": self.old_data_secure,
            "old_security_key": self.old_security_key,
            "cleared": self.cleared,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupAddressSecurity:
        data = dict(data)
        if "old_key" in data:  # the field name of earlier builds
            data["old_security_key"] = data.pop("old_key")
        return cls(**data)


def addresses_below(group_range: GroupRange) -> list[GroupAddress]:
    """The group addresses of a group and of every group below it."""
    found = list(group_range.group_addresses)
    for child in group_range.children:
        found.extend(addresses_below(child))
    return found


def _devices_below(session: Session, group_range: GroupRange) -> set[int]:
    """The devices linked to a group address of the group or of a group below it."""
    return {
        device
        for ga in addresses_below(group_range)
        for device in _devices_on(session, ga.id)
    }


@_register
@dataclass
class SetGroupRangeSecurity(Event):
    """Set a main or middle group's ``@Security``: ``"On"``/``"Off"`` force it on everything below
    it, ``"Auto"`` or ``None`` leave them their own (see :mod:`.ga_security`). ``keys`` gives the
    group addresses it secures that have no key yet theirs (``group address id -> enc1:
    token``), taken back on revert. Devices linked below it then need a group download, so their
    group-communication loaded flag is cleared (restored on revert)."""

    event_type: ClassVar[str] = "SetGroupRangeSecurity"

    group_range_id: int
    security_mode: str | None
    keys: dict[int, str] = field(default_factory=dict[int, str])
    captured: bool = False
    old_mode: str | None = None
    added_keys: list[int] = field(default_factory=list[int])
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.group_range_id)
        if group_range is None:
            return
        self.old_mode = group_range.security_mode
        self.captured = True
        addresses = addresses_below(group_range)
        self.cleared = mark_not_loaded(session, _devices_below(session, group_range))
        group_range.security_mode = self.security_mode
        self.added_keys = []
        for ga in addresses:
            key = self.keys.get(ga.id)
            if key is not None and ga.security_key is None:
                ga.security_key = key
                self.added_keys.append(ga.id)

    def revert(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.group_range_id)
        if group_range is None or not self.captured:
            return
        group_range.security_mode = self.old_mode
        for ga_id in self.added_keys:
            ga = session.get(GroupAddress, ga_id)
            if ga is not None:
                ga.security_key = None
        restore_loaded(session, self.cleared, also=_devices_below(session, group_range))

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_range_id": self.group_range_id,
            "security_mode": self.security_mode,
            "keys": self.keys,
            "captured": self.captured,
            "old_mode": self.old_mode,
            "added_keys": self.added_keys,
            "cleared": self.cleared,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupRangeSecurity:
        payload = dict(data)
        # JSON object keys are strings; group address ids must round-trip back to int.
        raw: dict[Any, str] = payload.get("keys") or {}
        payload["keys"] = {int(k): v for k, v in raw.items()}
        return cls(**payload)


@_register
@dataclass
class SetGroupAddressCentral(Event):
    """Mark a group address as central (``@Central``) or not."""

    event_type: ClassVar[str] = "SetGroupAddressCentral"

    group_address_id: int
    central: bool
    old_central: bool | None = None

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None:
            self.old_central = ga.central
            ga.central = self.central

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.old_central is not None:
            ga.central = self.old_central

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "central": self.central,
            "old_central": self.old_central,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupAddressCentral:
        return cls(**data)


@_register
@dataclass
class SetGroupAddressWrittenByAnotherProgram(Event):
    """Mark a group address as written by another program (a visualisation, Home Assistant) or
    not. Editor data: no export carries it."""

    event_type: ClassVar[str] = "SetGroupAddressWrittenByAnotherProgram"

    group_address_id: int
    written: bool
    old_written: bool | None = None

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None:
            self.old_written = ga.written_by_another_program
            ga.written_by_another_program = self.written

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.old_written is not None:
            ga.written_by_another_program = self.old_written

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "written": self.written,
            "old_written": self.old_written,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupAddressWrittenByAnotherProgram:
        return cls(**data)


@_register
@dataclass
class SetGroupRangeWrittenByAnotherProgram(Event):
    """Mark a main or middle group as written by another program or not: every group address
    below it, also one added later, counts as written by another program. Editor data: no
    export carries it."""

    event_type: ClassVar[str] = "SetGroupRangeWrittenByAnotherProgram"

    group_range_id: int
    written: bool
    old_written: bool | None = None

    def apply(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.group_range_id)
        if group_range is not None:
            self.old_written = group_range.written_by_another_program
            group_range.written_by_another_program = self.written

    def revert(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.group_range_id)
        if group_range is not None and self.old_written is not None:
            group_range.written_by_another_program = self.old_written

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_range_id": self.group_range_id,
            "written": self.written,
            "old_written": self.old_written,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupRangeWrittenByAnotherProgram:
        return cls(**data)


def devices_affected_by_commissioning(
    session: Session, device_id: int, *, activating: bool
) -> set[int]:
    """Include peers whose group security or communication tables may change."""
    affected = {device_id}
    group_addresses = (
        session.query(GroupAddress)
        .join(ComObjectLink, ComObjectLink.group_address_id == GroupAddress.id)
        .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
        .filter(ComObject.device_id == device_id)
        .distinct()
    )
    for ga in group_addresses:
        if activating or _may_be_secured(session, ga, device_id):
            affected |= _devices_on(session, ga.id)
    return affected


@_register
@dataclass
class SetDeviceSecureCommissioning(Event):
    """Activate or deactivate a device's secure commissioning: set its Tool Key (an ``enc1:``
    token) or, with ``None``, remove it. Only ``<Security @ToolKey>`` changes: the key the device
    holds (``@LoadedToolKey``) stays, as the device keeps using it until it is switched to plain
    communication or reset. The device and the devices sharing a group address with it that may be
    secured need a group download, so their loaded flags are cleared (restored on revert).
    ``tool_key``/``old_tool_key`` are encrypted like the column (see :mod:`project_secrets`)."""

    event_type: ClassVar[str] = "SetDeviceSecureCommissioning"

    device_id: int
    tool_key: str | None
    captured: bool = False
    old_tool_key: str | None = None
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # A KNX IP Secure device: its passwords go with its medium configuration, and are not in it
    # when its secure commissioning is activated, or activated again by an undo after it was
    # downloaded in the clear (``medium_loaded``: what restore_loaded needs).
    ip_secure: bool = False
    medium_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        affected = devices_affected_by_commissioning(
            session, self.device_id, activating=bool(self.tool_key)
        )
        self.cleared = mark_not_loaded(session, affected)
        if self.ip_secure:
            loaded = device.medium_config_loaded
            self.medium_loaded = mark_not_loaded(session, {self.device_id}, _MEDIUM)
            if not self.tool_key:
                device.medium_config_loaded = loaded
        self.old_tool_key = _set_tool_key(device, self.tool_key)
        self.captured = True

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None and self.captured:
            _set_tool_key(device, self.old_tool_key)
            restore_loaded(session, self.cleared, also=(self.device_id,))
            restore_loaded(session, self.medium_loaded, _MEDIUM)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "tool_key": self.tool_key,
            "captured": self.captured,
            "old_tool_key": self.old_tool_key,
            "cleared": self.cleared,
            "ip_secure": self.ip_secure,
            "medium_loaded": self.medium_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceSecureCommissioning:
        return cls(**data)


def _set_tool_key(device: Device, tool_key: str | None) -> str | None:
    """Set (or with ``None`` remove) the device's ``<Security @ToolKey>``; the previous value."""
    subtrees = dict(device.extra_subtrees or {})
    raw = subtrees.get("Security")
    try:
        security = ET.fromstring(raw) if raw else ET.Element("Security")
    except ET.ParseError:
        security = ET.Element("Security")
    previous = security.get("ToolKey")
    if tool_key is None:
        security.attrib.pop("ToolKey", None)
    else:
        security.set("ToolKey", tool_key)
    if security.attrib or len(security):
        subtrees["Security"] = ET.tostring(security, encoding="unicode")
    else:
        subtrees.pop("Security", None)
    device.extra_subtrees = subtrees or None
    return previous


def additional_address_entries(device: Device) -> list[dict[str, Any]]:
    """The device's additional individual addresses as event entries, in order."""
    return [
        {
            "address": row.address,
            "name": row.name,
            "description": row.description,
            "comment": row.comment,
        }
        for row in device.additional_addresses
    ]


def _set_additional_entries(device: Device, entries: list[dict[str, Any]]) -> None:
    """Make the device's additional individual addresses ``entries``, updating the existing rows in
    place (their order is the entry number) and adding or removing rows at the end."""
    rows = device.additional_addresses
    for index, entry in enumerate(entries):
        if index < len(rows):
            row = rows[index]
        else:
            row = DeviceAdditionalAddress()
            rows.append(row)
        address = entry.get("address")
        row.address = int(address) if address is not None else None
        row.name = str(entry.get("name") or "")
        row.description = str(entry.get("description") or "")
        row.comment = str(entry.get("comment") or "")
    for row in list(rows[len(entries) :]):
        rows.remove(row)


@_register
@dataclass
class SetDeviceIpConfig(Event):
    """Set the IP settings of an IP device (see :mod:`xknxeditor.proj.core.ip_settings`): how it
    gets its address (``assign``) and its IP address, subnet mask and default gateway, ``None``
    for none. The MAC address stays. ``clear_medium_config`` marks the device's IP configuration
    as not downloaded. Revert restores what the change set, so an address or a MAC address a
    download found since stays. ``label`` names the change in the history."""

    event_type: ClassVar[str] = "SetDeviceIpConfig"

    device_id: int
    assign: str
    ip_address: str | None = None
    subnet_mask: str | None = None
    default_gateway: str | None = None
    clear_medium_config: bool = False
    label: str | None = None
    old_ip_config: dict[str, str] | None = None
    old_medium_config_loaded: bool | None = None
    loaded_revision: int | None = None

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.old_ip_config = device.ip_config
        self.old_medium_config_loaded = device.medium_config_loaded
        self.loaded_revision = device.loaded_revision
        config = dict(device.ip_config or {})
        for key, value in self._settings().items():
            if value is None:
                config.pop(key, None)
            else:
                config[key] = value
        device.ip_config = config
        if self.clear_medium_config:
            device.medium_config_loaded = False

    def _settings(self) -> dict[str, str | None]:
        return {
            "Assign": self.assign,
            "IPAddress": self.ip_address,
            "SubnetMask": self.subnet_mask,
            "DefaultGateway": self.default_gateway,
        }

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        old = self.old_ip_config or {}
        config = dict(device.ip_config or {})
        for key, value in self._settings().items():
            if old.get(key) == value:
                continue
            if key in old:
                config[key] = old[key]
            else:
                config.pop(key, None)
        device.ip_config = config or self.old_ip_config
        # An earlier version did not mark a device that got its address automatically again.
        fixed = ASSIGN_FIXED in (self.assign, old.get("Assign"))
        if self.clear_medium_config or (self.loaded_revision is None and fixed):
            saved = [self.old_medium_config_loaded, self.loaded_revision]
            restore_loaded(session, {str(self.device_id): saved}, _MEDIUM)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "device_id": self.device_id,
            "assign": self.assign,
            "ip_address": self.ip_address,
            "subnet_mask": self.subnet_mask,
            "default_gateway": self.default_gateway,
            "clear_medium_config": self.clear_medium_config,
            "old_ip_config": self.old_ip_config,
            "old_medium_config_loaded": self.old_medium_config_loaded,
            "loaded_revision": self.loaded_revision,
        }
        if self.label is not None:
            data["label"] = self.label
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceIpConfig:
        return cls(**data)


@_register
@dataclass
class SetDeviceAdditionalAddresses(Event):
    """Set a device's complete list of additional individual addresses (the tunnelling addresses
    of an IP interface, the addresses a coupler claims). Each entry holds ``address`` (the device
    number 1-255 in the device's line, or ``None``), ``name``, ``description`` and ``comment``;
    revert restores the previous list. ``label`` names the change in the history. The addresses
    are part of the device's medium configuration, which another address marks as not loaded; the
    names and texts are the project's only."""

    event_type: ClassVar[str] = "SetDeviceAdditionalAddresses"

    device_id: int
    entries: list[dict[str, Any]]
    label: str | None = None
    old_entries: list[dict[str, Any]] | None = None
    medium_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def _changes_addresses(self) -> bool:
        def addresses(entries: list[dict[str, Any]]) -> dict[int, Any]:
            return {
                index: entry["address"]
                for index, entry in enumerate(entries)
                if entry.get("address") is not None
            }

        return addresses(self.entries) != addresses(self.old_entries or [])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.old_entries = additional_address_entries(device)
        self.medium_loaded = (
            mark_not_loaded(session, {self.device_id}, _MEDIUM)
            if self._changes_addresses()
            else {}
        )
        _set_additional_entries(device, self.entries)
        session.flush()

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None or self.old_entries is None:
            return
        _set_additional_entries(device, self.old_entries)
        session.flush()
        if self._changes_addresses():
            restore_loaded(session, self.medium_loaded, _MEDIUM, also=(self.device_id,))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "device_id": self.device_id,
            "entries": self.entries,
            "old_entries": self.old_entries,
            "medium_loaded": self.medium_loaded,
        }
        if self.label is not None:
            data["label"] = self.label
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceAdditionalAddresses:
        return cls(**data)


@_register
@dataclass
class SetBusInterfaceGroupAddresses(Event):
    """Set the group addresses assigned to a bus interface (a tunnel) of an IP device, whose
    ``@RefId`` is ``ref_id``: ``refs`` are their ids in the project file, in order. Only its
    ``<Connector>`` elements change. Its password is no part of the event, as it changes without
    an undo step. ``tokens`` gives group addresses made in the editor the id they are named by
    (``[group_address_id, id]``)."""

    event_type: ClassVar[str] = "SetBusInterfaceGroupAddresses"

    device_id: int
    ref_id: str
    refs: list[str]
    tokens: list[list[Any]] = field(default_factory=list[list[Any]])
    old_refs: list[str] = field(default_factory=list[str])
    # Whether the event made the ``<BusInterface>``.
    created: bool = False
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    target: str = ""

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.target = self.target or device_text(device)
        for group_address_id, token in self.tokens:
            group_address = session.get(GroupAddress, group_address_id)
            if group_address is not None:
                group_address.source_id = token
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        self.created = ip_secure.bus_interface(root, self.ref_id) is None
        self.old_refs = ip_secure.connected_refs(root, self.ref_id)
        ip_secure.set_connected_refs(root, self.ref_id, self.refs)
        _store_bus_interfaces(device, root)
        self.cleared = {}

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        ip_secure.set_connected_refs(root, self.ref_id, self.old_refs)
        element = ip_secure.bus_interface(root, self.ref_id)
        # One that got a password or another setting since stays.
        if self.created and element is not None and list(element.keys()) == ["RefId"]:
            root.remove(element)
        _store_bus_interfaces(device, root)
        for group_address_id, _token in self.tokens:
            group_address = session.get(GroupAddress, group_address_id)
            if group_address is not None:
                group_address.source_id = ""
        restore_loaded(session, self.cleared)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "ref_id": self.ref_id,
            "refs": self.refs,
            "tokens": self.tokens,
            "old_refs": self.old_refs,
            "created": self.created,
            "cleared": self.cleared,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetBusInterfaceGroupAddresses:
        return cls(**data)


@_register
@dataclass
class SetSecureTunnelling(Event):
    """Secure all bus interfaces of a KNX IP Secure device the project has settings for, or none
    of them (``@IsSecureEnabled``). Only a step when group addresses assigned to them go with it;
    otherwise it is stored directly, like the passwords (``ProjectService.set_ip_secrets``). The
    device gets it with its medium configuration, which is marked as not loaded."""

    event_type: ClassVar[str] = "SetSecureTunnelling"

    device_id: int
    secured: bool
    # By ``@RefId``.
    old_secured: dict[str, bool] = field(default_factory=dict[str, bool])
    medium_loaded: dict[str, Any] = field(default_factory=dict[str, Any])
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    target: str = ""

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        self.target = self.target or device_text(device)
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        self.old_secured = {}
        for element in root.iter("BusInterface"):
            self.old_secured[element.get("RefId", "")] = ip_secure.stored_secure(
                element
            )
            ip_secure.set_stored_secure(element, self.secured)
        _store_bus_interfaces(device, root)
        self.medium_loaded = mark_not_loaded(session, {self.device_id}, _MEDIUM)

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        for element in root.iter("BusInterface"):
            old = self.old_secured.get(element.get("RefId", ""))
            if old is not None:
                ip_secure.set_stored_secure(element, old)
        _store_bus_interfaces(device, root)
        restore_loaded(session, self.medium_loaded, _MEDIUM)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "secured": self.secured,
            "old_secured": self.old_secured,
            "medium_loaded": self.medium_loaded,
            "cleared": self.cleared,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSecureTunnelling:
        return cls(**data)


def _store_bus_interfaces(device: Device, root: ET.Element) -> None:
    subtrees = dict(device.extra_subtrees or {})
    if len(root):
        subtrees["BusInterfaces"] = ET.tostring(root, encoding="unicode")
    else:
        subtrees.pop("BusInterfaces", None)
    device.extra_subtrees = subtrees or None


@_register
@dataclass
class RenameGroupAddress(Event):
    event_type: ClassVar[str] = "RenameGroupAddress"

    group_address_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None:
            self.target = element_text(session, ga)
            self.old_name = ga.name
            ga.name = self.name

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.old_name is not None:
            ga.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameGroupAddress:
        return cls(**data)


@_register
@dataclass
class SetGroupAddressAddress(Event):
    """Renumber a group address: change its numeric address and re-home it under the range chain
    for the new address, creating any missing main/middle ranges. The ``GroupAddress`` row (and
    its id) is kept, so com-object links -- which reference the group address by id -- stay valid.
    This mirrors ETS's "change the address of a group address": the links move with it, nothing is
    re-wired. One undoable step; ``levels`` is the ``[range_start, range_end, name]`` chain for the
    new address (see :func:`ranges_for`), like :class:`CreateGroupAddress`.
    """

    event_type: ClassVar[str] = "SetGroupAddressAddress"

    group_address_id: int
    installation_id: int
    address: int
    levels: list[list[Any]] = field(default_factory=list[list[Any]])
    range_ids: list[int] = field(default_factory=list[int])
    created: list[bool] = field(default_factory=list[bool])
    old_address: int | None = None
    old_group_range_id: int | None = None
    # Devices whose group communication the step marks as not loaded (the address is in their tables).
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # Without ``levels`` (a move into a range, the Free style): the range it goes into; None keeps
    # it in its range.
    group_range_id: int | None = None

    def apply(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is None:
            return
        self.old_address = ga.address
        self.old_group_range_id = ga.group_range_id
        # Only a new address changes what the devices have loaded.
        self.cleared = (
            mark_not_loaded(session, _devices_on(session, self.group_address_id))
            if self.address != ga.address
            else {}
        )

        # Ensure the target range chain exists (same walk as CreateGroupAddress), tracking which
        # ranges this event created so revert drops exactly those and redo rebuilds identical ids.
        parent_range: GroupRange | None = None
        range_ids: list[int] = []
        created: list[bool] = []
        for i, (start, end, range_name) in enumerate(self.levels):
            parent_id = parent_range.id if parent_range is not None else None
            existing = (
                session.query(GroupRange)
                .filter_by(
                    installation_id=self.installation_id,
                    parent_id=parent_id,
                    range_start=start,
                )
                .first()
            )
            if existing is None:
                group_range = GroupRange(
                    installation_id=self.installation_id,
                    parent_id=parent_id,
                    range_start=start,
                    range_end=end,
                    name=range_name,
                )
                if i < len(self.range_ids):
                    group_range.id = self.range_ids[i]
                session.add(group_range)
                session.flush()
                created.append(True)
            else:
                group_range = existing
                created.append(False)
            range_ids.append(group_range.id)
            parent_range = group_range
        self.range_ids = range_ids
        self.created = created

        # Move the existing group address: new address + new containing range. Its links are not
        # touched (they hang off group_address_id, which does not change). Assign the relationship
        # (not the raw FK) so the ORM collections stay in sync -- otherwise reverting could leave
        # the GA in a to-be-deleted range's loaded collection and cascade-delete it. Empty levels
        # (Free style) keep the GA under its current range: Free folders are not address-derived.
        ga.address = self.address
        if parent_range is not None:
            ga.group_range = parent_range
        elif self.group_range_id is not None:
            target = session.get(GroupRange, self.group_range_id)
            if target is not None:
                ga.group_range = target

    def revert(self, session: Session) -> None:
        ga = session.get(GroupAddress, self.group_address_id)
        if ga is not None and self.old_address is not None:
            ga.address = self.old_address
            if self.old_group_range_id is not None:
                # Set the relationship (not the FK) so ``ga`` leaves the created range's loaded
                # collection; deleting that empty range below then cannot cascade the GA away.
                old_range = session.get(GroupRange, self.old_group_range_id)
                if old_range is not None:
                    ga.group_range = old_range
        session.flush()
        # Drop the topmost range this event created (cascade removes the deeper ones); the moved GA
        # is already back under its old range, so a created range is empty and safe to delete.
        first_created = next((i for i, made in enumerate(self.created) if made), None)
        if first_created is not None:
            target = session.get(GroupRange, self.range_ids[first_created])
            if target is not None:
                session.delete(target)
        restore_loaded(
            session,
            self.cleared,
            also=_devices_on(session, self.group_address_id)
            if self.old_address != self.address
            else (),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_address_id": self.group_address_id,
            "installation_id": self.installation_id,
            "address": self.address,
            "levels": self.levels,
            "range_ids": self.range_ids,
            "created": self.created,
            "old_address": self.old_address,
            "old_group_range_id": self.old_group_range_id,
            "cleared": self.cleared,
            "group_range_id": self.group_range_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupAddressAddress:
        return cls(**data)


@_register
@dataclass
class SetComObjectSending(Event):
    """Mark one link as sending and clear the bit on the com-object's other links (at most one
    sends). ``previous`` stores each sibling's earlier bit for revert."""

    event_type: ClassVar[str] = "SetComObjectSending"

    link_id: int
    captured: bool = False
    previous: dict[str, bool] = field(default_factory=dict[str, bool])
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # What the history names: the group object (given by the caller) and the group address.
    target: str = ""
    detail: str = ""

    def apply(self, session: Session) -> None:
        link = session.get(ComObjectLink, self.link_id)
        if link is None:
            return
        self.detail = group_address_text(session, link.group_address)
        com_object = session.get(ComObject, link.com_object_id)
        self.cleared = mark_not_loaded(
            session, {com_object.device_id} if com_object is not None else set()
        )
        siblings = (
            session.query(ComObjectLink)
            .filter_by(com_object_id=link.com_object_id)
            .all()
        )
        self.previous = {str(s.id): s.is_sending for s in siblings}
        self.captured = True
        for sibling in siblings:
            sibling.is_sending = sibling.id == self.link_id

    def revert(self, session: Session) -> None:
        if not self.captured:
            return
        for sibling_id, was_sending in self.previous.items():
            sibling = session.get(ComObjectLink, int(sibling_id))
            if sibling is not None:
                sibling.is_sending = was_sending
        link = session.get(ComObjectLink, self.link_id)
        restore_loaded(
            session,
            self.cleared,
            also=_device_of(session, link.com_object_id) if link is not None else (),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "link_id": self.link_id,
            "captured": self.captured,
            "previous": self.previous,
            "cleared": self.cleared,
            **_texts(self.target, self.detail),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComObjectSending:
        return cls(**data)


# --- reversible deletes (snapshot subtree on delete, re-insert on revert) ----------


@dataclass
class _SubtreeDelete(Event):
    """Delete a row plus its cascade-owned descendants, snapshotting them first so revert can
    re-insert with the original ids and keep external foreign keys valid."""

    _model: ClassVar[type[Base]]

    target_id: int
    rows: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    # What the history names: the removed element and, for a link of two, the second one (see
    # history_targets); a target given by the caller is kept.
    target: str = ""
    detail: str = ""

    def apply(self, session: Session) -> None:
        obj = session.get(self._model, self.target_id)
        if obj is not None:
            target, detail = removed_texts(session, obj)
            self.target = self.target or target
            self.detail = self.detail or detail
            self.rows = _snapshot_subtree(obj)
            session.delete(obj)

    def revert(self, session: Session) -> None:
        _restore_rows(session, self.rows)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "rows": self.rows,
            **_texts(self.target, self.detail),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> _SubtreeDelete:
        return cls(**data)


@_register
@dataclass
class RemoveDevice(_SubtreeDelete):
    event_type: ClassVar[str] = "RemoveDevice"
    _model: ClassVar[type[Base]] = Device


@dataclass
class _LinesDelete(_SubtreeDelete):
    """A delete of lines: the spaces whose Current Line is one of them lose it, and get it back
    on revert."""

    space_lines: dict[int, int] = field(default_factory=dict[int, int])

    def apply(self, session: Session) -> None:
        obj = session.get(self._model, self.target_id)
        if obj is None:
            return
        lines = obj.lines if isinstance(obj, Area) else [cast(Line, obj)]
        line_ids = {line.id for line in lines}
        spaces = (
            session.query(Space).filter(Space.default_line_id.in_(line_ids)).all()
            if line_ids
            else []
        )
        self.space_lines = {
            space.id: space.default_line_id
            for space in spaces
            if space.default_line_id is not None
        }
        for space in spaces:
            space.default_line_id = None
        session.flush()
        super().apply(session)

    def revert(self, session: Session) -> None:
        super().revert(session)
        for space_id, line_id in self.space_lines.items():
            space = session.get(Space, space_id)
            if space is not None:
                space.default_line_id = line_id

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "space_lines": self.space_lines}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> _LinesDelete:
        payload = dict(data)
        # JSON object keys are strings; space ids must round-trip back to int.
        raw: dict[Any, int] = payload.get("space_lines") or {}
        payload["space_lines"] = {int(k): v for k, v in raw.items()}
        return cls(**payload)


@_register
@dataclass
class RemoveArea(_LinesDelete):
    event_type: ClassVar[str] = "RemoveArea"
    _model: ClassVar[type[Base]] = Area


@_register
@dataclass
class RemoveLine(_LinesDelete):
    event_type: ClassVar[str] = "RemoveLine"
    _model: ClassVar[type[Base]] = Line


@_register
@dataclass
class RemoveSegment(_SubtreeDelete):
    event_type: ClassVar[str] = "RemoveSegment"
    _model: ClassVar[type[Base]] = Segment


@dataclass
class _LoadedSubtreeDelete(_SubtreeDelete):
    """A delete that also changes the group communication of devices (see ``_affected``)."""

    cleared: dict[str, Any] = field(default_factory=dict[str, Any])

    def _affected(self, session: Session) -> set[int]:
        raise NotImplementedError

    def apply(self, session: Session) -> None:
        self.cleared = mark_not_loaded(session, self._affected(session))
        super().apply(session)

    def revert(self, session: Session) -> None:
        super().revert(session)
        restore_loaded(session, self.cleared, also=self._affected(session))

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "cleared": self.cleared}


@_register
@dataclass
class RemoveGroupAddress(_LoadedSubtreeDelete):
    event_type: ClassVar[str] = "RemoveGroupAddress"
    _model: ClassVar[type[Base]] = GroupAddress

    def _affected(self, session: Session) -> set[int]:
        return _devices_on(session, self.target_id)


@_register
@dataclass
class UnlinkComObject(_LoadedSubtreeDelete):
    event_type: ClassVar[str] = "UnlinkComObject"
    _model: ClassVar[type[Base]] = ComObjectLink

    def _affected(self, session: Session) -> set[int]:
        link = session.get(ComObjectLink, self.target_id)
        if link is None:
            return set()
        return devices_affected_by_link(
            session, link.com_object_id, link.group_address_id
        )


# --- field changes (stash the prior value, put it back on revert) --------------


@_register
@dataclass
class RenameArea(Event):
    event_type: ClassVar[str] = "RenameArea"

    area_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        area = session.get(Area, self.area_id)
        if area is not None:
            self.target = element_text(session, area)
            self.old_name = area.name
            area.name = self.name

    def revert(self, session: Session) -> None:
        area = session.get(Area, self.area_id)
        if area is not None and self.old_name is not None:
            area.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_id": self.area_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameArea:
        return cls(**data)


@_register
@dataclass
class SetProjectName(Event):
    event_type: ClassVar[str] = "SetProjectName"

    project_id: str
    name: str
    old_name: str | None = None

    def apply(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None:
            self.old_name = project.name
            project.name = self.name

    def revert(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None and self.old_name is not None:
            project.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "name": self.name,
            "old_name": self.old_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetProjectName:
        return cls(**data)


@_register
@dataclass
class SetProjectUserFile(Event):
    """Add or replace one shared attachment without changing device configuration."""

    event_type: ClassVar[str] = "SetProjectUserFile"
    project_id: str
    filename: str
    data: str
    old_data: str | None = None
    old_metadata: str | None = None
    old_archive_missing: bool = False

    def apply(self, session: Session) -> None:
        from .user_files import read_user_file, write_user_file

        project = session.get(Project, self.project_id)
        if project is None:
            raise ValueError("Project no longer exists")
        old = read_user_file(project, self.filename)
        self.old_data = (
            base64.b64encode(old).decode("ascii") if old is not None else None
        )
        self.old_metadata = (project.extra_subtrees or {}).get("UserFiles")
        self.old_archive_missing = project.imported_project_files is None
        write_user_file(
            project, self.filename, base64.b64decode(self.data, validate=True)
        )

    def revert(self, session: Session) -> None:
        from .user_files import write_user_file

        project = session.get(Project, self.project_id)
        if project is None:
            return
        write_user_file(
            project,
            self.filename,
            base64.b64decode(self.old_data) if self.old_data is not None else None,
        )
        metadata = dict(project.extra_subtrees or {})
        if self.old_metadata is None:
            metadata.pop("UserFiles", None)
        else:
            metadata["UserFiles"] = self.old_metadata
        project.extra_subtrees = metadata
        if self.old_archive_missing:
            project.imported_project_files = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "filename": self.filename,
            "data": self.data,
            "old_data": self.old_data,
            "old_metadata": self.old_metadata,
            "old_archive_missing": self.old_archive_missing,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetProjectUserFile:
        return cls(**data)


@_register
@dataclass
class SetProjectCodePage(Event):
    """Set the project's ``CodePage`` (``ProjectInformation/@CodePage``); ``None`` removes it, which
    means the system language."""

    event_type: ClassVar[str] = "SetProjectCodePage"

    project_id: str
    code_page: str | None
    old_code_page: str | None = None

    @staticmethod
    def _write(project: Project, code_page: str | None) -> None:
        # A new dict, so the JSON column registers the change.
        attributes = dict(project.extra_attributes or {})
        if code_page is None:
            attributes.pop("CodePage", None)
        else:
            attributes["CodePage"] = code_page
        project.extra_attributes = attributes or None

    def apply(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None:
            self.old_code_page = (project.extra_attributes or {}).get("CodePage")
            self._write(project, self.code_page)

    def revert(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None:
            self._write(project, self.old_code_page)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "code_page": self.code_page,
            "old_code_page": self.old_code_page,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetProjectCodePage:
        return cls(**data)


@_register
@dataclass
class SetDeviceCertificates(Event):
    """Replace the project's ``<DeviceCertificates>`` (the FDSKs, kept encrypted as they are)."""

    event_type: ClassVar[str] = "SetDeviceCertificates"

    project_id: str
    certificates: str | None
    old_certificates: str | None = None

    def apply(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None:
            self.old_certificates = (project.info_subtrees or {}).get(
                "DeviceCertificates"
            )
            _set_info_subtree(project, "DeviceCertificates", self.certificates)

    def revert(self, session: Session) -> None:
        project = session.get(Project, self.project_id)
        if project is not None:
            _set_info_subtree(project, "DeviceCertificates", self.old_certificates)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "certificates": self.certificates,
            "old_certificates": self.old_certificates,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceCertificates:
        return cls(**data)


def _set_info_subtree(project: Project, name: str, xml: str | None) -> None:
    subtrees = {k: v for k, v in (project.info_subtrees or {}).items() if k != name}
    if xml:
        subtrees[name] = xml
    project.info_subtrees = subtrees or None


@_register
@dataclass
class RenameLine(Event):
    event_type: ClassVar[str] = "RenameLine"

    line_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        line = session.get(Line, self.line_id)
        if line is not None:
            self.target = element_text(session, line)
            self.old_name = line.name
            line.name = self.name

    def revert(self, session: Session) -> None:
        line = session.get(Line, self.line_id)
        if line is not None and self.old_name is not None:
            line.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_id": self.line_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameLine:
        return cls(**data)


@_register
@dataclass
class SetDeviceName(Event):
    event_type: ClassVar[str] = "SetDeviceName"

    device_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None:
            self.target = element_text(session, device)
            self.old_name = device.name
            device.name = self.name

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None and self.old_name is not None:
            device.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceName:
        return cls(**data)


@_register
@dataclass
class SetDeviceDescription(Event):
    event_type: ClassVar[str] = "SetDeviceDescription"

    device_id: int
    description: str
    old_description: str | None = None

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None:
            self.old_description = device.description
            device.description = self.description

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None and self.old_description is not None:
            device.description = self.old_description

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "description": self.description,
            "old_description": self.old_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceDescription:
        return cls(**data)


# The elements that carry a comment, by the kind name ``SetComment`` uses.
COMMENT_KINDS: dict[str, type[Any]] = {
    "project": Project,
    "area": Area,
    "line": Line,
    "segment": Segment,
    "device": Device,
    "space": Space,
    "function": Function,
    "trade": Trade,
    "group_range": GroupRange,
    "group_address": GroupAddress,
}


def stored_comment(
    session: Session, kind: str, element_id: int, field: str
) -> str | None:
    """The comment (RTF as stored) of an element, or a device's installation hints for ``field``
    "installation_hints"; None when there is no such element."""
    if kind == "project":
        # Only the column: the project row also holds the product archives (tens of MB).
        return session.query(Project.comment).limit(1).scalar()
    element = _comment_element(session, kind, element_id)
    if element is None:
        return None
    if field == "installation_hints":
        return installation_hints(cast(Device, element))
    return cast(str, element.comment or "")


def _comment_element(session: Session, kind: str, element_id: int) -> Any:
    model = COMMENT_KINDS.get(kind)
    return None if model is None else session.get(model, element_id)


_TOPOLOGY_KINDS: dict[str, type[Area | Line | Segment]] = {
    "area": Area,
    "line": Line,
    "segment": Segment,
}


def _topology_element(
    session: Session, kind: str, element_id: int
) -> Area | Line | Segment | None:
    model = _TOPOLOGY_KINDS.get(kind)
    return None if model is None else session.get(model, element_id)


@_register
@dataclass
class SetTopologyDescription(Event):
    """The description of an area, a line or a segment (``kind`` "area", "line" or
    "segment")."""

    event_type: ClassVar[str] = "SetTopologyDescription"

    kind: str
    element_id: int
    description: str
    old_description: str | None = None

    def apply(self, session: Session) -> None:
        element = _topology_element(session, self.kind, self.element_id)
        if element is not None:
            self.old_description = element.description
            element.description = self.description

    def revert(self, session: Session) -> None:
        element = _topology_element(session, self.kind, self.element_id)
        if element is not None and self.old_description is not None:
            element.description = self.old_description

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "element_id": self.element_id,
            "description": self.description,
            "old_description": self.old_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetTopologyDescription:
        return cls(**data)


@_register
@dataclass
class SetTopologyAddress(Event):
    """The address of an area or a line (``kind`` "area" or "line"): the individual addresses of
    its devices change with it."""

    event_type: ClassVar[str] = "SetTopologyAddress"

    kind: str
    element_id: int
    address: int
    old_address: int | None = None
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def _element(self, session: Session) -> Area | Line | None:
        element = _topology_element(session, self.kind, self.element_id)
        return None if isinstance(element, Segment) else element

    def apply(self, session: Session) -> None:
        element = self._element(session)
        if element is not None:
            self.old_address = element.address
            self.address_loaded = _addresses_loaded(_devices_under(element))
            element.address = self.address

    def revert(self, session: Session) -> None:
        element = self._element(session)
        if element is not None and self.old_address is not None:
            element.address = self.old_address
            restore_loaded(
                session,
                self.address_loaded,
                _ADDRESS,
                [d.id for d in _devices_under(element)],
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "element_id": self.element_id,
            "address": self.address,
            "old_address": self.old_address,
            "address_loaded": self.address_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetTopologyAddress:
        return cls(**data)


@_register
@dataclass
class SetGroupDescription(Event):
    """The description of a group range or a group address (``kind`` "group_range" or
    "group_address")."""

    event_type: ClassVar[str] = "SetGroupDescription"

    kind: str
    element_id: int
    description: str
    old_description: str | None = None

    def _element(self, session: Session) -> GroupRange | GroupAddress | None:
        model = GroupRange if self.kind == "group_range" else GroupAddress
        return session.get(model, self.element_id)

    def apply(self, session: Session) -> None:
        element = self._element(session)
        if element is not None:
            self.old_description = element.description
            element.description = self.description

    def revert(self, session: Session) -> None:
        element = self._element(session)
        if element is not None and self.old_description is not None:
            element.description = self.old_description

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "element_id": self.element_id,
            "description": self.description,
            "old_description": self.old_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupDescription:
        return cls(**data)


def _range_subtree(group_range: GroupRange) -> list[GroupRange]:
    ranges = [group_range]
    for child in group_range.children:
        ranges += _range_subtree(child)
    return ranges


@_register
@dataclass
class SetGroupRangeAddress(Event):
    """Give a main or middle group another number: the range, the ranges below it and all their
    group addresses move by ``offset`` (in raw address units). The devices linked to those group
    addresses get their group communication marked as not loaded, as for one renumbered group
    address. ``starts`` are the ranges whose start does not move by ``offset``, as
    ``[range_id, old_start, new_start]``: the ranges of group 0 start at 1 (address 0 is
    reserved), the others at the first number of their group."""

    event_type: ClassVar[str] = "SetGroupRangeAddress"

    range_id: int
    offset: int
    # Devices whose group communication the step marks as not loaded (the addresses are in their tables).
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    starts: list[list[int]] = field(default_factory=list[list[int]])

    def apply(self, session: Session) -> None:
        devices = _shift_group_range(session, self.range_id, self.offset, self.starts)
        self.cleared = mark_not_loaded(session, devices)

    def revert(self, session: Session) -> None:
        devices = _shift_group_range(
            session, self.range_id, -self.offset, self.starts, undo=True
        )
        restore_loaded(session, self.cleared, also=devices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "range_id": self.range_id,
            "offset": self.offset,
            "cleared": self.cleared,
            **_range_starts(self.starts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetGroupRangeAddress:
        return cls(**data)


def _range_starts(starts: list[list[int]]) -> dict[str, Any]:
    """The ``starts`` of a stored event, left out when there are none: an event without them is
    one an earlier version reads."""
    return {"starts": starts} if starts else {}


def moved_range_starts(
    group_range: GroupRange, offset: int, *, numbered: bool
) -> list[list[int]]:
    """The ``starts`` (see :class:`SetGroupRangeAddress`) of a move of ``group_range`` by
    ``offset``. Main and middle groups are ``numbered``; a Free style range that starts at the
    reserved address 0 starts at the first address it can hold after the move."""
    starts: list[list[int]] = []
    for node in _range_subtree(group_range) if offset else ():
        old = node.range_start
        new = max(1, numbered_start(old) + offset) if numbered else max(1, old) + offset
        if new != old + offset:
            starts.append([node.id, old, new])
    return starts


def _shift_group_range(
    session: Session,
    range_id: int,
    offset: int,
    starts: list[list[int]],
    *,
    undo: bool = False,
) -> set[int]:
    """Move a group range, the ranges below it and their group addresses by ``offset``, and give
    the ranges in ``starts`` their new start (with ``undo`` their old one); the devices linked
    to those group addresses."""
    group_range = session.get(GroupRange, range_id)
    if group_range is None:
        return set()
    own_starts = {node: old if undo else new for node, old, new in starts}
    devices: set[int] = set()
    for node in _range_subtree(group_range):
        node.range_start = own_starts.get(node.id, node.range_start + offset)
        node.range_end += offset
        for ga in node.group_addresses:
            ga.address += offset
            devices |= _devices_on(session, ga.id)
    return devices


@_register
@dataclass
class MoveGroupRange(Event):
    """Put a middle group below another main group, or a Free style range into another range
    (``new_parent_id`` None: to the top): it, the ranges below it and all their group addresses
    move by ``offset`` (in raw address units; ``starts`` as in :class:`SetGroupRangeAddress`),
    and the devices linked to them get their group communication marked as not loaded, as for a
    renumbered group."""

    event_type: ClassVar[str] = "MoveGroupRange"

    range_id: int
    new_parent_id: int | None
    offset: int
    old_parent_id: int | None = None
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    starts: list[list[int]] = field(default_factory=list[list[int]])

    def _reparent(self, session: Session, parent_id: int | None) -> None:
        group_range = session.get(GroupRange, self.range_id)
        if group_range is None:
            return
        old_parent = group_range.parent
        # The key, not the relationship: a range taken out of its parent's children (to the
        # top) would be deleted as an orphan.
        group_range.parent_id = parent_id
        session.flush()
        session.expire(group_range, ["parent"])
        new_parent = (
            session.get(GroupRange, parent_id) if parent_id is not None else None
        )
        for parent in (old_parent, new_parent):
            if parent is not None:
                session.expire(parent, ["children"])

    def apply(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.range_id)
        if group_range is None:
            return
        self.old_parent_id = group_range.parent_id
        self._reparent(session, self.new_parent_id)
        devices = _shift_group_range(session, self.range_id, self.offset, self.starts)
        self.cleared = mark_not_loaded(session, devices)

    def revert(self, session: Session) -> None:
        devices = _shift_group_range(
            session, self.range_id, -self.offset, self.starts, undo=True
        )
        self._reparent(session, self.old_parent_id)
        restore_loaded(session, self.cleared, also=devices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "range_id": self.range_id,
            "new_parent_id": self.new_parent_id,
            "offset": self.offset,
            "old_parent_id": self.old_parent_id,
            "cleared": self.cleared,
            **_range_starts(self.starts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveGroupRange:
        return cls(**data)


@_register
@dataclass
class SetComment(Event):
    """An element's comment, or a device's installation hints (``field`` "installation_hints");
    both are RTF. ``kind`` is a ``COMMENT_KINDS`` name; the project ignores ``element_id``."""

    event_type: ClassVar[str] = "SetComment"

    kind: str
    element_id: int
    comment: str
    field: str = "comment"
    old_comment: str | None = None

    def apply(self, session: Session) -> None:
        self.old_comment = stored_comment(
            session, self.kind, self.element_id, self.field
        )
        self._set(session, self.comment)

    def revert(self, session: Session) -> None:
        if self.old_comment is not None:
            self._set(session, self.old_comment)

    def _set(self, session: Session, value: str) -> None:
        if self.kind == "project":
            session.query(Project).update(
                {Project.comment: value}, synchronize_session="fetch"
            )
            return
        element = _comment_element(session, self.kind, self.element_id)
        if element is None:
            return
        if self.field != "installation_hints":
            element.comment = value
            return
        device = cast(Device, element)
        device.installation_hints = value
        if device.extra_attributes and "InstallationHints" in device.extra_attributes:
            # Kept there by projects saved before the column existed; the column wins now.
            device.extra_attributes = {
                k: v
                for k, v in device.extra_attributes.items()
                if k != "InstallationHints"
            }

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "element_id": self.element_id,
            "comment": self.comment,
            "field": self.field,
            "old_comment": self.old_comment,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetComment:
        return cls(**data)


# The elements whose "Status" (``CompletionStatus``) the editor shows and edits, by the kind name
# ``SetCompletionStatus`` uses.
STATUS_KINDS: dict[str, type[Any]] = {
    "project": Project,
    "area": Area,
    "line": Line,
    "segment": Segment,
    "device": Device,
    "space": Space,
    "function": Function,
    "trade": Trade,
}


def stored_completion_status(
    session: Session, kind: str, element_id: int
) -> str | None:
    """The ``CompletionStatus`` of an element (a ``STATUS_KINDS`` name); None when there is no
    such element. The project ignores ``element_id``."""
    if kind == "project":
        # Only the column: the project row also holds the product archives (tens of MB).
        return session.query(Project.completion_status).limit(1).scalar()
    model = STATUS_KINDS.get(kind)
    element = None if model is None else session.get(model, element_id)
    # An imported trade without one keeps it empty (and exports none): the default.
    return (
        None if element is None else cast(str, element.completion_status or "Undefined")
    )


@_register
@dataclass
class SetCompletionStatus(Event):
    """An element's "Status" (``CompletionStatus``, one of ``COMPLETION_STATUSES``). ``kind`` is a
    ``STATUS_KINDS`` name; the project ignores ``element_id``."""

    event_type: ClassVar[str] = "SetCompletionStatus"

    kind: str
    element_id: int
    status: str
    old_status: str | None = None

    def apply(self, session: Session) -> None:
        self.old_status = stored_completion_status(session, self.kind, self.element_id)
        self._set(session, self.status)

    def revert(self, session: Session) -> None:
        if self.old_status is not None:
            self._set(session, self.old_status)

    def _set(self, session: Session, value: str) -> None:
        if self.kind == "project":
            session.query(Project).update(
                {Project.completion_status: value}, synchronize_session="fetch"
            )
            return
        model = STATUS_KINDS.get(self.kind)
        element = None if model is None else session.get(model, self.element_id)
        if element is not None:
            element.completion_status = value

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "element_id": self.element_id,
            "status": self.status,
            "old_status": self.old_status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetCompletionStatus:
        return cls(**data)


@_register
@dataclass
class MoveDevice(Event):
    """Relocate a device to a different segment and/or set a new individual-address octet;
    ``segment_id`` None takes it off every line (unassigned)."""

    event_type: ClassVar[str] = "MoveDevice"

    device_id: int
    segment_id: int | None
    address: int | None
    old_segment_id: int | None = None
    old_address: int | None = None
    # Whether apply recorded the old place (the old segment may be None: on no line).
    captured: bool = False
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])
    # The device as the history names it, and its new individual address (see history_targets).
    target: str = ""
    detail: str = ""

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None:
            self.old_segment_id = device.segment_id
            self.old_address = device.address
            self.captured = True
            self.target = device_text(device)
            self.detail = address_on(session, self.segment_id, self.address)
            self.address_loaded = _addresses_loaded([device])
            device.segment_id = self.segment_id
            device.address = self.address
            # Read already, it would stay the old one until the commit.
            session.expire(device, ["segment"])

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None and (self.captured or self.old_segment_id is not None):
            place = address_on(session, self.segment_id, self.address)
            device.segment_id = self.old_segment_id
            device.address = self.old_address
            session.expire(device, ["segment"])
            if place != address_on(session, self.old_segment_id, self.old_address):
                restore_loaded(session, self.address_loaded, _ADDRESS, [device.id])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "segment_id": self.segment_id,
            "address": self.address,
            "old_segment_id": self.old_segment_id,
            "old_address": self.old_address,
            "captured": self.captured,
            "address_loaded": self.address_loaded,
            **_texts(self.target, self.detail),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveDevice:
        return cls(**data)


@_register
@dataclass
class MoveLine(Event):
    """Put a line into another area with the line number ``address``; its devices' individual
    addresses follow."""

    event_type: ClassVar[str] = "MoveLine"

    line_id: int
    area_id: int
    address: int
    old_area_id: int | None = None
    old_address: int | None = None
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        line = session.get(Line, self.line_id)
        if line is not None:
            self.address_loaded = _addresses_loaded(_devices_under(line))
            self.old_area_id = line.area_id
            self.old_address = line.address
            line.area_id = self.area_id
            line.address = self.address
            session.expire(line, ["area"])

    def revert(self, session: Session) -> None:
        line = session.get(Line, self.line_id)
        if line is not None and self.old_area_id is not None:
            line.area_id = self.old_area_id
            line.address = cast(int, self.old_address)
            session.expire(line, ["area"])
            restore_loaded(
                session,
                self.address_loaded,
                _ADDRESS,
                [d.id for d in _devices_under(line)],
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_id": self.line_id,
            "area_id": self.area_id,
            "address": self.address,
            "old_area_id": self.old_area_id,
            "old_address": self.old_address,
            "address_loaded": self.address_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveLine:
        return cls(**data)


@_register
@dataclass
class MoveSegment(Event):
    """Put a sub-segment onto another line as its segment number ``number``; its devices go
    along."""

    event_type: ClassVar[str] = "MoveSegment"

    segment_id: int
    line_id: int
    number: int
    old_line_id: int | None = None
    old_number: int | None = None
    address_loaded: dict[str, Any] = field(default_factory=dict[str, Any])

    def apply(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None:
            self.address_loaded = _addresses_loaded(_devices_under(segment))
            self.old_line_id = segment.line_id
            self.old_number = segment.number
            segment.line_id = self.line_id
            segment.number = self.number
            session.expire(segment, ["line"])

    def revert(self, session: Session) -> None:
        segment = session.get(Segment, self.segment_id)
        if segment is not None and self.old_line_id is not None:
            segment.line_id = self.old_line_id
            segment.number = cast(int, self.old_number)
            session.expire(segment, ["line"])
            restore_loaded(
                session,
                self.address_loaded,
                _ADDRESS,
                [d.id for d in _devices_under(segment)],
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "line_id": self.line_id,
            "number": self.number,
            "old_line_id": self.old_line_id,
            "old_number": self.old_number,
            "address_loaded": self.address_loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveSegment:
        return cls(**data)


# --- subtree snapshot/restore helpers -------------------------------------------------

# Every mapped model, keyed by class name, for snapshot/restore. Derived from the SQLAlchemy
# registry (not a hand-kept list) so a newly added cascade-owned model — e.g. DeviceAdditionalAddress
# or Trade — is covered automatically; a stale list here silently breaks undo with a KeyError in
# _restore_rows when such a row appears in a snapshotted subtree.
_MODELS: dict[str, type[Base]] = {
    mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers
}


def _row_to_dict(obj: Base) -> dict[str, Any]:
    mapper = sa_inspect(type(obj))
    data: dict[str, Any] = {"__model__": type(obj).__name__}
    for column in mapper.columns:
        value = getattr(obj, column.name)
        # The whole snapshot is round-tripped through the ``events`` JSON column, which cannot hold
        # raw bytes (e.g. ``DeviceBinaryData.data`` for an MDT DALI DCA backup). Base64-encode them
        # behind a marker so ``_restore_rows`` can turn them back into bytes verbatim.
        if isinstance(value, bytes):
            value = {"__bytes_b64__": base64.b64encode(value).decode("ascii")}
        data[column.name] = value
    return data


def _cascades_on_delete(rel: Any) -> bool:
    """True if the child rows of a ONETOMANY relationship carry a DB-level ``ON DELETE CASCADE`` FK.

    Such rows vanish when the parent is deleted even without an ORM ``delete-orphan`` cascade (e.g.
    ``TradeDevice.device_id``, where ``Trade`` owns the association but a device delete still drops
    it). They must be snapshotted so undo can restore them."""
    return any(
        (fk.ondelete or "").upper() == "CASCADE"
        for col in rel.remote_side
        for fk in col.foreign_keys
    )


def _snapshot_subtree(obj: Base) -> list[dict[str, Any]]:
    """Snapshot ``obj`` and all cascade-owned descendants, parents first so restore order is safe."""
    rows = [_row_to_dict(obj)]
    mapper = sa_inspect(type(obj))
    for rel in mapper.relationships:
        if rel.direction.name == "ONETOMANY" and (
            rel.cascade.delete_orphan or _cascades_on_delete(rel)
        ):
            for child in getattr(obj, rel.key):
                rows.extend(_snapshot_subtree(child))
    return rows


def _add_links(
    session: Session, targets: list[dict[str, Any]], object_ids: list[int]
) -> None:
    """Link each target's object to the group addresses its ``links`` name, see
    :class:`RebindDeviceComObjects`."""
    for target, object_id in zip(targets, object_ids, strict=True):
        wanted = cast(list[dict[str, Any]], target.get("links") or [])
        replace_links = bool(target.get("replace_links"))
        if not wanted and not replace_links:
            continue
        co = session.get(ComObject, object_id)
        if co is None:
            raise ValueError("com object no longer exists")
        if replace_links:
            for existing in list(co.links):
                session.delete(existing)
            session.flush()
            session.expire(co, ["links"])
        present = {link.group_address_id for link in co.links}
        sending = any(link.is_sending for link in co.links)
        for link in wanted:
            address_id = int(link["group_address_id"])
            if address_id in present:
                continue
            if session.get(GroupAddress, address_id) is None:
                raise ValueError("group address no longer exists")
            is_sending = bool(link.get("is_sending")) and not sending
            sending = sending or is_sending
            present.add(address_id)
            session.add(
                ComObjectLink(
                    com_object_id=object_id,
                    group_address_id=address_id,
                    is_sending=is_sending,
                )
            )
        session.flush()
        session.expire(co, ["links"])


def _restore_rows(session: Session, rows: list[dict[str, Any]]) -> None:
    for data in rows:
        payload = dict(data)
        model = _MODELS[payload.pop("__model__")]
        for key, value in payload.items():
            # Reverse the base64 marker written by ``_row_to_dict`` for bytes columns.
            if isinstance(value, dict) and "__bytes_b64__" in value:
                encoded = cast(str, value["__bytes_b64__"])
                payload[key] = base64.b64decode(encoded)
        session.add(model(**payload))
    session.flush()


# --- building functions (Function + its group-address roles) ------------------


@_register
@dataclass
class CreateFunction(Event):
    """Add a building function (a named grouping of group addresses by role) to a space."""

    event_type: ClassVar[str] = "CreateFunction"

    space_id: int
    function_type: str
    name: str
    order: int = 0
    function_id: int | None = None

    def apply(self, session: Session) -> None:
        fn = Function(
            space_id=self.space_id,
            function_type=self.function_type,
            name=self.name,
            order=self.order,
        )
        if self.function_id is not None:
            fn.id = self.function_id
        session.add(fn)
        session.flush()
        self.function_id = fn.id

    def revert(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None:
            session.delete(fn)

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "function_type": self.function_type,
            "name": self.name,
            "order": self.order,
            "function_id": self.function_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateFunction:
        return cls(**data)


@_register
@dataclass
class RemoveFunction(_SubtreeDelete):
    event_type: ClassVar[str] = "RemoveFunction"
    _model: ClassVar[type[Base]] = Function


@_register
@dataclass
class RenameFunction(Event):
    event_type: ClassVar[str] = "RenameFunction"

    function_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None:
            self.target = element_text(session, fn)
            self.old_name = fn.name
            fn.name = self.name

    def revert(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None and self.old_name is not None:
            fn.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameFunction:
        return cls(**data)


@_register
@dataclass
class SetFunctionType(Event):
    event_type: ClassVar[str] = "SetFunctionType"

    function_id: int
    function_type: str
    old_type: str | None = None

    def apply(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None:
            self.old_type = fn.function_type
            fn.function_type = self.function_type

    def revert(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None and self.old_type is not None:
            fn.function_type = self.old_type

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "function_type": self.function_type,
            "old_type": self.old_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetFunctionType:
        return cls(**data)


@_register
@dataclass
class SetFunctionDescription(Event):
    """Set a building function's description."""

    event_type: ClassVar[str] = "SetFunctionDescription"

    function_id: int
    description: str
    old_description: str | None = None

    def apply(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None:
            self.old_description = fn.description
            fn.description = self.description

    def revert(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None and self.old_description is not None:
            fn.description = self.old_description

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "description": self.description,
            "old_description": self.old_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetFunctionDescription:
        return cls(**data)


@_register
@dataclass
class AddFunctionGroupAddress(Event):
    """Assign a group address to a function under a role (empty role = unassigned)."""

    event_type: ClassVar[str] = "AddFunctionGroupAddress"

    function_id: int
    group_address_id: int
    role: str = ""
    link_id: int | None = None

    def apply(self, session: Session) -> None:
        link = FunctionGroupAddress(
            function_id=self.function_id,
            group_address_id=self.group_address_id,
            role=self.role,
        )
        if self.link_id is not None:
            link.id = self.link_id
        session.add(link)
        session.flush()
        self.link_id = link.id

    def revert(self, session: Session) -> None:
        link = session.get(FunctionGroupAddress, self.link_id)
        if link is not None:
            session.delete(link)

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "group_address_id": self.group_address_id,
            "role": self.role,
            "link_id": self.link_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AddFunctionGroupAddress:
        return cls(**data)


@_register
@dataclass
class SetFunctionGroupAddressRole(Event):
    """Set what a group address is for in its function (empty role = derived from the type)."""

    event_type: ClassVar[str] = "SetFunctionGroupAddressRole"

    link_id: int
    role: str
    old_role: str | None = None
    # The group address as the history names it (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        link = session.get(FunctionGroupAddress, self.link_id)
        if link is not None:
            self.target = element_text(session, link.group_address)
            self.old_role = link.role
            link.role = self.role

    def revert(self, session: Session) -> None:
        link = session.get(FunctionGroupAddress, self.link_id)
        if link is not None and self.old_role is not None:
            link.role = self.old_role

    def to_dict(self) -> dict[str, Any]:
        return {
            "link_id": self.link_id,
            "role": self.role,
            "old_role": self.old_role,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetFunctionGroupAddressRole:
        return cls(**data)


@_register
@dataclass
class RemoveFunctionGroupAddress(_SubtreeDelete):
    event_type: ClassVar[str] = "RemoveFunctionGroupAddress"
    _model: ClassVar[type[Base]] = FunctionGroupAddress


@_register
@dataclass
class CreateFunctionWithGroupAddresses(Event):
    """Create a function and assign group addresses to it as one undoable step.

    The group-address links depend on the function id, which only exists after the function is
    created, so this cannot be a :class:`CompositeEvent` of the two separate events. Reverting
    deletes the function; its ``group_addresses`` cascade removes the links."""

    event_type: ClassVar[str] = "CreateFunctionWithGroupAddresses"

    space_id: int
    function_type: str
    name: str
    group_address_ids: list[int] = field(default_factory=list[int])
    order: int = 0
    function_id: int | None = None
    link_ids: list[int] | None = None
    # The role of each group address, in their order; none in a step of an earlier version.
    roles: list[str] = field(default_factory=list[str])

    def apply(self, session: Session) -> None:
        fn = Function(
            space_id=self.space_id,
            function_type=self.function_type,
            name=self.name,
            order=self.order,
        )
        if self.function_id is not None:
            fn.id = self.function_id
        session.add(fn)
        session.flush()
        self.function_id = fn.id
        new_link_ids: list[int] = []
        for i, ga_id in enumerate(self.group_address_ids):
            link = FunctionGroupAddress(
                function_id=fn.id,
                group_address_id=ga_id,
                role=self.roles[i] if i < len(self.roles) else "",
            )
            if self.link_ids is not None and i < len(self.link_ids):
                link.id = self.link_ids[i]
            session.add(link)
            session.flush()
            new_link_ids.append(link.id)
        self.link_ids = new_link_ids

    def revert(self, session: Session) -> None:
        fn = session.get(Function, self.function_id)
        if fn is not None:
            session.delete(fn)

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "function_type": self.function_type,
            "name": self.name,
            "group_address_ids": self.group_address_ids,
            "order": self.order,
            "function_id": self.function_id,
            "link_ids": self.link_ids,
            "roles": self.roles,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateFunctionWithGroupAddresses:
        return cls(**data)


# --- building spaces (location tree: building / floor / room / …) -------------


@_register
@dataclass
class CreateSpace(Event):
    """Add a node to the building/location tree (a building, floor, room, …). ``parent_id`` is
    ``None`` for a top-level space."""

    event_type: ClassVar[str] = "CreateSpace"

    installation_id: int
    space_type: str
    name: str
    parent_id: int | None = None
    number: str = ""
    order: int = 0
    space_id: int | None = None
    # A room's use: the master data's SpaceUsage id and its text (see ``SetSpaceUsage``).
    usage: str = ""
    usage_text: str = ""

    def apply(self, session: Session) -> None:
        space = Space(
            installation_id=self.installation_id,
            parent_id=self.parent_id,
            space_type=self.space_type,
            name=self.name,
            number=self.number,
            order=self.order,
            usage=self.usage,
            usage_text=self.usage_text,
        )
        if self.space_id is not None:
            space.id = self.space_id
        session.add(space)
        session.flush()
        self.space_id = space.id

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            session.delete(space)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "space_type": self.space_type,
            "name": self.name,
            "parent_id": self.parent_id,
            "number": self.number,
            "order": self.order,
            "space_id": self.space_id,
            "usage": self.usage,
            "usage_text": self.usage_text,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateSpace:
        return cls(**data)


@_register
@dataclass
class RenameSpace(Event):
    event_type: ClassVar[str] = "RenameSpace"

    space_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.target = element_text(session, space)
            self.old_name = space.name
            space.name = self.name

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.old_name is not None:
            space.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameSpace:
        return cls(**data)


@_register
@dataclass
class SetSpaceNumber(Event):
    """Set a space's number, a free text (e.g. a room number)."""

    event_type: ClassVar[str] = "SetSpaceNumber"

    space_id: int
    number: str
    old_number: str | None = None

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_number = space.number
            space.number = self.number

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.old_number is not None:
            space.number = self.old_number

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "number": self.number,
            "old_number": self.old_number,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSpaceNumber:
        return cls(**data)


@_register
@dataclass
class SetSpaceUsage(Event):
    """Set a room's use ("Use", ``@Usage``): a SpaceUsage id of the master data (e.g. ``SU-4``)
    or "" for none, with its text."""

    event_type: ClassVar[str] = "SetSpaceUsage"

    space_id: int
    usage: str
    usage_text: str = ""
    old_usage: str | None = None
    old_usage_text: str | None = None

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_usage = space.usage
            self.old_usage_text = space.usage_text
            space.usage = self.usage
            space.usage_text = self.usage_text

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.old_usage is not None:
            space.usage = self.old_usage
            space.usage_text = self.old_usage_text or ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "usage": self.usage,
            "usage_text": self.usage_text,
            "old_usage": self.old_usage,
            "old_usage_text": self.old_usage_text,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSpaceUsage:
        return cls(**data)


@_register
@dataclass
class SetSpaceDefaultLine(Event):
    """Set a space's "Current Line" (``@DefaultLine``), or clear it with ``line_id`` None."""

    event_type: ClassVar[str] = "SetSpaceDefaultLine"

    space_id: int
    line_id: int | None
    old_line_id: int | None = None
    applied: bool = False

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_line_id = space.default_line_id
            self.applied = True
            space.default_line_id = self.line_id

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.applied:
            space.default_line_id = self.old_line_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "line_id": self.line_id,
            "old_line_id": self.old_line_id,
            "applied": self.applied,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSpaceDefaultLine:
        return cls(**data)


@_register
@dataclass
class SetSpaceDescription(Event):
    """Set a space's description."""

    event_type: ClassVar[str] = "SetSpaceDescription"

    space_id: int
    description: str
    old_description: str | None = None

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_description = space.description
            space.description = self.description

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.old_description is not None:
            space.description = self.old_description

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "description": self.description,
            "old_description": self.old_description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSpaceDescription:
        return cls(**data)


@_register
@dataclass
class SetSpaceType(Event):
    event_type: ClassVar[str] = "SetSpaceType"

    space_id: int
    space_type: str
    old_type: str | None = None

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_type = space.space_type
            space.space_type = self.space_type

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self.old_type is not None:
            space.space_type = self.old_type

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "space_type": self.space_type,
            "old_type": self.old_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetSpaceType:
        return cls(**data)


@_register
@dataclass
class MoveSpace(Event):
    """Re-parent a space (``new_parent_id`` ``None`` = move to top level). The caller guards against
    cycles; this only records the move so it can be reverted."""

    event_type: ClassVar[str] = "MoveSpace"

    space_id: int
    new_parent_id: int | None
    old_parent_id: int | None = None
    _had_old: bool = False

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None:
            self.old_parent_id = space.parent_id
            self._had_old = True
            space.parent_id = self.new_parent_id

    def revert(self, session: Session) -> None:
        space = session.get(Space, self.space_id)
        if space is not None and self._had_old:
            space.parent_id = self.old_parent_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "space_id": self.space_id,
            "new_parent_id": self.new_parent_id,
            "old_parent_id": self.old_parent_id,
            "_had_old": self._had_old,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveSpace:
        return cls(**data)


# --- trades (Gewerke: devices grouped by discipline, in a tree) -------------------------------


@_register
@dataclass
class CreateTrade(Event):
    """Add a trade below ``parent_id``, or at the top level for None."""

    event_type: ClassVar[str] = "CreateTrade"

    installation_id: int
    name: str
    parent_id: int | None = None
    order: int = 0
    trade_id: int | None = None

    def apply(self, session: Session) -> None:
        trade = Trade(
            installation_id=self.installation_id,
            parent_id=self.parent_id,
            name=self.name,
            order=self.order,
        )
        if self.trade_id is not None:
            trade.id = self.trade_id
        session.add(trade)
        session.flush()
        self.trade_id = trade.id

    def revert(self, session: Session) -> None:
        trade = session.get(Trade, self.trade_id)
        if trade is not None:
            session.delete(trade)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "name": self.name,
            "parent_id": self.parent_id,
            "order": self.order,
            "trade_id": self.trade_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateTrade:
        return cls(**data)


# The fields of a trade ``SetTradeField`` changes.
TRADE_FIELDS = ("name", "number", "description")


@_register
@dataclass
class SetTradeField(Event):
    """A trade's name, number or description (``field``, one of ``TRADE_FIELDS``)."""

    event_type: ClassVar[str] = "SetTradeField"

    trade_id: int
    field: str
    value: str
    old_value: str | None = None
    # The trade as the history names it before a rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        trade = session.get(Trade, self.trade_id)
        if trade is not None and self.field in TRADE_FIELDS:
            if self.field == "name":
                self.target = element_text(session, trade)
            self.old_value = getattr(trade, self.field)
            setattr(trade, self.field, self.value)

    def revert(self, session: Session) -> None:
        trade = session.get(Trade, self.trade_id)
        if trade is not None and self.old_value is not None:
            setattr(trade, self.field, self.old_value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "field": self.field,
            "value": self.value,
            "old_value": self.old_value,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetTradeField:
        return cls(**data)


@_register
@dataclass
class MoveTrade(Event):
    """Put a trade below another one (``new_parent_id`` None: at the top level), last among its
    new siblings. The caller guards against cycles."""

    event_type: ClassVar[str] = "MoveTrade"

    trade_id: int
    new_parent_id: int | None
    new_order: int = 0
    old_parent_id: int | None = None
    old_order: int = 0
    applied: bool = False

    def apply(self, session: Session) -> None:
        trade = session.get(Trade, self.trade_id)
        if trade is not None:
            self.old_parent_id, self.old_order = trade.parent_id, trade.order
            self.applied = True
            trade.parent_id, trade.order = self.new_parent_id, self.new_order

    def revert(self, session: Session) -> None:
        trade = session.get(Trade, self.trade_id)
        if trade is not None and self.applied:
            trade.parent_id, trade.order = self.old_parent_id, self.old_order

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "new_parent_id": self.new_parent_id,
            "new_order": self.new_order,
            "old_parent_id": self.old_parent_id,
            "old_order": self.old_order,
            "applied": self.applied,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveTrade:
        return cls(**data)


@_register
@dataclass
class MoveFunction(Event):
    """Put a building function into another space, last among its functions."""

    event_type: ClassVar[str] = "MoveFunction"

    function_id: int
    space_id: int
    new_order: int = 0
    old_space_id: int | None = None
    old_order: int = 0

    def apply(self, session: Session) -> None:
        function = session.get(Function, self.function_id)
        if function is not None:
            self.old_space_id, self.old_order = function.space_id, function.order
            function.space_id, function.order = self.space_id, self.new_order

    def revert(self, session: Session) -> None:
        function = session.get(Function, self.function_id)
        if function is not None and self.old_space_id is not None:
            function.space_id, function.order = self.old_space_id, self.old_order

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "space_id": self.space_id,
            "new_order": self.new_order,
            "old_space_id": self.old_space_id,
            "old_order": self.old_order,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MoveFunction:
        return cls(**data)


@_register
@dataclass
class RemoveTrade(_SubtreeDelete):
    """Delete a trade with its sub-trades and device references (the devices stay)."""

    event_type: ClassVar[str] = "RemoveTrade"
    _model: ClassVar[type[Base]] = Trade


@_register
@dataclass
class AddTradeDevice(Event):
    """Put a device into a trade, after its other devices."""

    event_type: ClassVar[str] = "AddTradeDevice"

    trade_id: int
    device_id: int
    order: int = 0
    link_id: int | None = None

    def apply(self, session: Session) -> None:
        link = TradeDevice(
            trade_id=self.trade_id, device_id=self.device_id, order=self.order
        )
        if self.link_id is not None:
            link.id = self.link_id
        session.add(link)
        session.flush()
        self.link_id = link.id

    def revert(self, session: Session) -> None:
        link = session.get(TradeDevice, self.link_id)
        if link is not None:
            session.delete(link)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "device_id": self.device_id,
            "order": self.order,
            "link_id": self.link_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AddTradeDevice:
        return cls(**data)


@_register
@dataclass
class RemoveTradeDevice(_SubtreeDelete):
    """Take a device out of a trade (``target_id`` is the reference, the device stays)."""

    event_type: ClassVar[str] = "RemoveTradeDevice"
    _model: ClassVar[type[Base]] = TradeDevice


@_register
@dataclass
class SetDeviceSpace(Event):
    """Assign a device to a space (room), or unassign it (``space_id`` ``None``)."""

    event_type: ClassVar[str] = "SetDeviceSpace"

    device_id: int
    space_id: int | None
    old_space_id: int | None = None
    _had_old: bool = False

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None:
            self.old_space_id = device.space_id
            self._had_old = True
            device.space_id = self.space_id

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is not None and self._had_old:
            device.space_id = self.old_space_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "space_id": self.space_id,
            "old_space_id": self.old_space_id,
            "_had_old": self._had_old,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceSpace:
        return cls(**data)


# What of a device is loaded, as the fields of :class:`Device`.
LOADED_FIELDS = (
    "individual_address_loaded",
    "application_program_loaded",
    "communication_part_loaded",
    "medium_config_loaded",
    "parameters_loaded",
)
# The ``revision`` of a record that is not the last one of its device, and of one an earlier version
# stored and undid, which may not be the last one either.
_OUTDATED = -1
_UNKNOWN = -2
_COMMISSIONING_FIELDS = (
    "serial_number",
    "last_download",
    *LOADED_FIELDS,
    "filter_table_digest",
)
# What an unload of the address clears from the IP configuration, and an unload from the
# device attributes the last download left.
_NETWORK_IP_KEYS = ("MACAddress", "IPAddress", "MulticastAddress")
_LOAD_DATA_KEYS = ("LoadedImage", "CheckSums")


@_register
@dataclass
class SetDeviceCommissioning(Event):
    """Update a device's commissioning state ("loaded" ticks + serial / last download, and
    the MAC address read from an IP device and the IP address it was found at, both kept in its
    IP configuration).

    Each field is optional; ``None`` leaves it unchanged (so e.g. programming can set only the
    flags for its scope). The previous values of the changed fields are captured for undo.

    An unload clears what the device no longer holds: ``clear_load_data`` the image and the
    check sums of its last download, ``clear_network`` (its address went too) the serial number,
    the MAC address and the IP address it was given (not a fixed one).

    What was recorded from the bus (``download``) has happened: undo leaves it, and it counts the
    device's ``loaded_revision`` up, so that the undo of an earlier edit does not mark a part as
    loaded again. Redo only applies the last record again: the device holds what that one left. One
    stored by an earlier version is the last when it is undone before any other.
    """

    event_type: ClassVar[str] = "SetDeviceCommissioning"

    device_id: int
    serial_number: str | None = None
    last_download: str | None = None
    individual_address_loaded: bool | None = None
    application_program_loaded: bool | None = None
    communication_part_loaded: bool | None = None
    medium_config_loaded: bool | None = None
    parameters_loaded: bool | None = None
    mac_address: str | None = None
    _old: dict[str, Any] = field(default_factory=dict[str, Any])
    # Recorded by a download, which leaves the device's "Last Modified" as it was.
    download: bool = False
    ip_address: str | None = None
    clear_load_data: bool = False
    clear_network: bool = False
    # The device's ``loaded_revision``: a record's own, for an edit the one it was made at.
    revision: int | None = None
    # Of the filter table a download wrote into a coupler.
    filter_table_digest: str | None = None
    # The serial number was read over the device's own Tool Key: it is not another device's, so
    # the loaded keys stay (see ``loaded_keys.set_serial_number``).
    same_device: bool = False

    def _sets_loaded(self) -> bool:
        return any(getattr(self, name) is not None for name in LOADED_FIELDS)

    def _left(self, name: str) -> Any:
        """The value the edit gave the field ``name``."""
        if name == "serial_number" and self.clear_network:
            return ""
        return getattr(self, name, None)

    def _set(self, device: Device, name: str, value: Any) -> None:
        if name == "serial_number":
            set_serial_number(device, value, same_device=self.same_device)
        else:
            setattr(device, name, value)

    def changed(self) -> bool:
        """Whether applying it changed a value (the old ones are in ``_old``)."""
        if any(
            self._old[name] != getattr(self, name)
            for name in _COMMISSIONING_FIELDS
            if name in self._old
        ):
            return True
        if "extra_attributes" in self._old:
            return True
        if "ip_config" not in self._old:
            return False
        old_config = cast("dict[str, str] | None", self._old["ip_config"]) or {}
        if self.clear_network:
            return any(key in old_config for key in _NETWORK_IP_KEYS)
        return any(
            new is not None and old_config.get(key) != new
            for key, new in (
                ("MACAddress", self.mac_address),
                ("IPAddress", self.ip_address),
            )
        )

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        if self.download and self._sets_loaded():
            if self.revision == _UNKNOWN:
                device.loaded_revision += 1
            elif self.revision is None:
                device.loaded_revision += 1
                self.revision = device.loaded_revision
            elif self.revision != device.loaded_revision:
                return
        before, redone = self._old, self.revision not in (None, device.loaded_revision)
        if not self.download:
            self.revision = device.loaded_revision
        self._old = {}
        for name in _COMMISSIONING_FIELDS:
            new = getattr(self, name)
            if (
                redone
                and name in before
                and name not in LOADED_FIELDS
                and getattr(device, name) != before[name]
            ):
                # What a download read from the device since stays, as on undo.
                self._old[name] = before[name]
                continue
            if self.revision == _UNKNOWN and name in LOADED_FIELDS and new:
                continue
            if new is not None:
                self._old[name] = getattr(device, name)
                self._set(device, name, new)
        if self.mac_address is not None or self.ip_address is not None:
            self._old["ip_config"] = device.ip_config
            config = dict(device.ip_config or {})
            if self.mac_address is not None:
                config["MACAddress"] = self.mac_address
            if self.ip_address is not None:
                config["IPAddress"] = self.ip_address
            device.ip_config = config
        if self.clear_network:
            if device.serial_number and "serial_number" not in self._old:
                self._old["serial_number"] = device.serial_number
                set_serial_number(device, "")
            config = dict(device.ip_config or {})
            keys = [
                key
                for key in _NETWORK_IP_KEYS
                if key in config
                and not (key == "IPAddress" and config.get("Assign") == "Fixed")
            ]
            if keys:
                self._old.setdefault("ip_config", device.ip_config)
                for key in keys:
                    del config[key]
                device.ip_config = config
        if self.clear_load_data:
            extra = dict(device.extra_attributes or {})
            if any(key in extra for key in _LOAD_DATA_KEYS):
                self._old["extra_attributes"] = device.extra_attributes
                for key in _LOAD_DATA_KEYS:
                    extra.pop(key, None)
                device.extra_attributes = extra

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        if self.download:
            if self.revision is None and self._sets_loaded():
                # Of an earlier version: the last record when nothing was counted yet.
                last = device.loaded_revision == 0
                device.loaded_revision += last
                self.revision = device.loaded_revision if last else _OUTDATED
            return
        unchanged = self.revision == device.loaded_revision
        for name, old in self._old.items():
            if name in LOADED_FIELDS:
                setattr(device, name, old and unchanged)
            elif (
                self.revision is None
                or getattr(device, name) == self._left(name)
                or (unchanged and name not in _COMMISSIONING_FIELDS)
            ):
                if name == "serial_number" and old and not unchanged:
                    # The number of another device: what was loaded since is not in it.
                    for part in LOADED_FIELDS:
                        setattr(device, part, False)
                self._set(device, name, old)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            **{name: getattr(self, name) for name in _COMMISSIONING_FIELDS},
            "mac_address": self.mac_address,
            "ip_address": self.ip_address,
            "_old": self._old,
            "download": self.download,
            "clear_load_data": self.clear_load_data,
            "clear_network": self.clear_network,
            "revision": self.revision,
            "same_device": self.same_device,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceCommissioning:
        return cls(**data)


def _devices_in_subtree(space: Space) -> list[Device]:
    """Every device assigned to ``space`` or any space below it (used to snapshot/restore
    device→space assignments when a space subtree is deleted)."""
    devices = list(space.devices)
    for child in space.children:
        devices.extend(_devices_in_subtree(child))
    return devices


@_register
@dataclass
class RemoveSpace(_SubtreeDelete):
    """Delete a space and its cascade-owned children/functions. Devices are NOT owned by a space
    (deleting a space only unassigns them), so their ``space_id`` is captured and restored on revert
    — otherwise undo would re-create the spaces but leave the devices orphaned."""

    event_type: ClassVar[str] = "RemoveSpace"
    _model: ClassVar[type[Base]] = Space

    device_space: dict[int, int] = field(default_factory=dict[int, int])

    def apply(self, session: Session) -> None:
        space = session.get(Space, self.target_id)
        if space is None:
            return
        # Capture each device's original space before the delete nulls the foreign key.
        self.device_space = {
            d.id: d.space_id
            for d in _devices_in_subtree(space)
            if d.space_id is not None
        }
        for device in _devices_in_subtree(space):
            device.space_id = None
        session.flush()
        self.target = self.target or space.name
        self.rows = _snapshot_subtree(space)
        session.delete(space)

    def revert(self, session: Session) -> None:
        _restore_rows(session, self.rows)
        for device_id, space_id in self.device_space.items():
            device = session.get(Device, device_id)
            if device is not None:
                device.space_id = space_id

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "device_space": self.device_space}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoveSpace:
        payload = dict(data)
        # JSON object keys are strings; device ids must round-trip back to int.
        raw: dict[Any, int] = payload.get("device_space") or {}
        payload["device_space"] = {int(k): v for k, v in raw.items()}
        return cls(**payload)


# --- group-address folders (GroupRange: main / middle groups) ------------------


@_register
@dataclass
class CreateGroupRange(Event):
    """Add an (initially empty) group-range folder — a main or middle group. ``range_start`` /
    ``range_end`` define its address span (derived by the service from the next free number for the
    project's style); ``parent_id`` is ``None`` for a main group, the main group's id for a middle
    group."""

    event_type: ClassVar[str] = "CreateGroupRange"

    installation_id: int
    range_start: int
    range_end: int
    name: str
    parent_id: int | None = None
    range_id: int | None = None

    def apply(self, session: Session) -> None:
        group_range = GroupRange(
            installation_id=self.installation_id,
            parent_id=self.parent_id,
            range_start=self.range_start,
            range_end=self.range_end,
            name=self.name,
        )
        if self.range_id is not None:
            group_range.id = self.range_id
        session.add(group_range)
        session.flush()
        self.range_id = group_range.id

    def revert(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.range_id)
        if group_range is not None:
            session.delete(group_range)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installation_id": self.installation_id,
            "range_start": self.range_start,
            "range_end": self.range_end,
            "name": self.name,
            "parent_id": self.parent_id,
            "range_id": self.range_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CreateGroupRange:
        return cls(**data)


@_register
@dataclass
class RenameGroupRange(Event):
    event_type: ClassVar[str] = "RenameGroupRange"

    range_id: int
    name: str
    old_name: str | None = None
    # The element as the history names it before the rename (see history_targets).
    target: str = ""

    def apply(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.range_id)
        if group_range is not None:
            self.target = element_text(session, group_range)
            self.old_name = group_range.name
            group_range.name = self.name

    def revert(self, session: Session) -> None:
        group_range = session.get(GroupRange, self.range_id)
        if group_range is not None and self.old_name is not None:
            group_range.name = self.old_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "range_id": self.range_id,
            "name": self.name,
            "old_name": self.old_name,
            **_texts(self.target),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenameGroupRange:
        return cls(**data)


@_register
@dataclass
class RemoveGroupRange(_LoadedSubtreeDelete):
    """Delete a group-range folder and everything it owns (child ranges, the group addresses in it,
    and their com-object/function links — all cascade-owned, so the snapshot restores them on undo).
    The devices linked to those group addresses are marked like for :class:`RemoveGroupAddress`."""

    event_type: ClassVar[str] = "RemoveGroupRange"
    _model: ClassVar[type[Base]] = GroupRange

    def _affected(self, session: Session) -> set[int]:
        group_range = session.get(GroupRange, self.target_id)
        return set() if group_range is None else _devices_below(session, group_range)


# Group address fields an import sets.
_IMPORT_FIELDS = (
    "name",
    "datapoint_type",
    "description",
    "security_mode",
    "central",
    "unfiltered",
)


@_register
@dataclass
class ImportGroupAddresses(Event):
    """Import group address folders and group addresses as one undoable step.

    ``ranges`` are ``[range_start, range_end, name, parent_start]`` in parent-first order
    (``parent_start`` ``None`` for a top level folder), optionally with a fifth entry, the folder's
    Security (``None`` keeps it), a sixth, the position of its parent in ``ranges``, and a
    seventh, the id of the folder of the project it is (``None`` makes a new one). An existing
    folder is renamed when the import has a name for it. Events of earlier versions have neither
    position nor id: they find both by the start address, which a main group shares with its
    middle group 0, and are redone that way, as the steps after them were made on the result.
    ``addresses`` are dicts with ``address`` and the fields of :data:`_IMPORT_FIELDS` that the
    import sets (missing or ``None`` = keep). A new address goes into the smallest folder that
    contains it, of several of the same size into the deepest one if it has ``innermost`` (steps of
    earlier versions do not); an existing one keeps its folder and gets the given fields.

    Filled on apply so revert/redo restore exactly: ``range_ids`` (id per entry of ``ranges``,
    ``created_ranges`` marks the new ones), ``renamed`` (``[range_id, old_name]``),
    ``resecured`` (``[range_id, old_security]``), ``ga_ids`` (id per address, ``created_gas``
    marks the new ones) and ``old_values`` (previous values of updated addresses).

    The devices linked to a group address whose Security (its own or that of a group above it)
    comes out different are marked as in :class:`SetGroupAddressSecurity`."""

    event_type: ClassVar[str] = "ImportGroupAddresses"

    installation_id: int
    ranges: list[list[Any]] = field(default_factory=list[list[Any]])
    addresses: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    range_ids: list[int] = field(default_factory=list[int])
    created_ranges: list[bool] = field(default_factory=list[bool])
    renamed: list[list[Any]] = field(default_factory=list[list[Any]])
    ga_ids: list[int] = field(default_factory=list[int])
    created_gas: list[bool] = field(default_factory=list[bool])
    old_values: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    label: str | None = None
    resecured: list[list[Any]] = field(default_factory=list[list[Any]])
    cleared: dict[str, Any] = field(default_factory=dict[str, Any])
    # How many groups that were in the project got another description. Not stored, only told
    # to who imports (see ImportWithDescriptions).
    described: int = 0

    def apply(self, session: Session) -> None:
        modes = effective_modes(session)
        self._apply(session)
        self.cleared = mark_not_loaded(session, _devices_resecured(session, modes))

    def _apply(self, session: Session) -> None:
        reuse_ranges = list(self.range_ids)
        reuse_gas = list(self.ga_ids)
        self.range_ids, self.created_ranges, self.renamed = [], [], []
        self.resecured = []
        self.ga_ids, self.created_gas, self.old_values = [], [], []

        by_start: dict[tuple[int | None, int], GroupRange] = {
            (gr.parent_id, gr.range_start): gr
            for gr in session.query(GroupRange).filter_by(
                installation_id=self.installation_id
            )
        }
        ids_by_start: dict[int, int] = {}
        for index, entry in enumerate(self.ranges):
            start, end, name, parent_start = entry[:4]
            security: str | None = entry[4] if len(entry) > 4 else None
            existing: GroupRange | None = None
            if len(entry) > 5:
                parent_index: int | None = entry[5]
                range_id: int | None = entry[6]
                parent_id = (
                    None if parent_index is None else self.range_ids[parent_index]
                )
                if range_id is not None:
                    existing = session.get(GroupRange, range_id)
            else:
                parent_id = (
                    None if parent_start is None else ids_by_start.get(parent_start)
                )
                found = by_start.get((parent_id, start))
                if found is not None and found.range_end == end:
                    existing = found
            if existing is not None:
                if name and existing.name != name:
                    self.renamed.append([existing.id, existing.name])
                    existing.name = name
                if security is not None and (existing.security_mode or "Auto") != (
                    security
                ):
                    self.resecured.append([existing.id, existing.security_mode])
                    existing.security_mode = security
                group_range, created = existing, False
            else:
                group_range = GroupRange(
                    installation_id=self.installation_id,
                    parent_id=parent_id,
                    range_start=start,
                    range_end=end,
                    name=name,
                    security_mode=security,
                )
                if index < len(reuse_ranges):
                    group_range.id = reuse_ranges[index]
                session.add(group_range)
                session.flush()
                by_start[(parent_id, start)] = group_range
                created = True
            ids_by_start[start] = group_range.id
            self.range_ids.append(group_range.id)
            self.created_ranges.append(created)

        all_ranges = (
            session.query(GroupRange)
            .filter_by(installation_id=self.installation_id)
            .all()
        )
        existing_gas = {
            ga.address: ga
            for ga in session.query(GroupAddress)
            .join(GroupRange)
            .filter(GroupRange.installation_id == self.installation_id)
        }
        search: GroupRangeSearch | None = None
        for index, item in enumerate(self.addresses):
            values = {k: item[k] for k in _IMPORT_FIELDS if item.get(k) is not None}
            ga = existing_gas.get(item["address"])
            if ga is not None:
                old: dict[str, Any] = {}
                for key, value in values.items():
                    if getattr(ga, key) != value:
                        old[key] = getattr(ga, key)
                        setattr(ga, key, value)
                self.ga_ids.append(ga.id)
                self.created_gas.append(False)
                self.old_values.append(old)
                continue
            if item.get("innermost"):
                if search is None:
                    positions = {gr.id: i for i, gr in enumerate(all_ranges)}
                    search = innermost_search(
                        all_ranges,
                        [
                            None if gr.parent_id is None else positions[gr.parent_id]
                            for gr in all_ranges
                        ],
                    )
                container = search.find(item["address"])
            else:
                container = _smallest_range(all_ranges, item["address"])
            if container is None:
                self.ga_ids.append(0)
                self.created_gas.append(False)
                self.old_values.append({})
                continue
            ga = GroupAddress(group_range_id=container.id, address=item["address"])
            for key, value in values.items():
                setattr(ga, key, value)
            if index < len(reuse_gas) and reuse_gas[index]:
                ga.id = reuse_gas[index]
            session.add(ga)
            session.flush()
            existing_gas[ga.address] = ga
            self.ga_ids.append(ga.id)
            self.created_gas.append(True)
            self.old_values.append({})

    def revert(self, session: Session) -> None:
        modes = effective_modes(session)
        self._revert(session)
        restore_loaded(session, self.cleared, also=_devices_resecured(session, modes))

    def _revert(self, session: Session) -> None:
        imported = list(
            zip(self.ga_ids, self.created_gas, self.old_values, strict=True)
        )
        # Read together, the new ones with the links that are deleted with them.
        new = {ga_id for ga_id, created, _ in imported if created}
        updated = {ga_id for ga_id, _, old in imported if old} - new
        links = (
            selectinload(GroupAddress.links),
            selectinload(GroupAddress.function_links),
        )
        rows = {
            ga.id: ga
            for wanted, options in ((new, links), (updated, ()))
            for ids in portions(wanted)
            for ga in session.query(GroupAddress)
            .filter(GroupAddress.id.in_(ids))
            .options(*options)
        }
        for ga_id, created, old in reversed(imported):
            if (ga := rows.get(ga_id)) is None:
                continue
            if created:
                session.delete(ga)
            else:
                for key, value in old.items():
                    setattr(ga, key, value)
        session.flush()
        for range_id, created in zip(
            reversed(self.range_ids), reversed(self.created_ranges), strict=True
        ):
            if (
                created
                and (group_range := session.get(GroupRange, range_id)) is not None
            ):
                # Its children as they are now: the addresses and sub-ranges deleted above are
                # still in the collections loaded before, and deleting them again matches no row.
                session.expire(group_range)
                session.delete(group_range)
                session.flush()
        for range_id, old_name in reversed(self.renamed):
            if (group_range := session.get(GroupRange, range_id)) is not None:
                group_range.name = old_name
        for range_id, old_security in reversed(self.resecured):
            if (group_range := session.get(GroupRange, range_id)) is not None:
                group_range.security_mode = old_security

    @property
    def added(self) -> int:
        return sum(self.created_gas)

    @property
    def updated(self) -> int:
        """How many group addresses that were in the project got other values. One that is in
        the file more than once counts once."""
        changed = {
            g for g, old in zip(self.ga_ids, self.old_values, strict=True) if old
        }
        created = {
            g for g, new in zip(self.ga_ids, self.created_gas, strict=True) if new
        }
        return len(changed - created)

    @property
    def skipped(self) -> int:
        return sum(1 for ga_id in self.ga_ids if not ga_id)

    @property
    def old_range_names(self) -> dict[int, str]:
        """The name each folder of the project that was renamed had before, by its id."""
        created = {
            r for r, new in zip(self.range_ids, self.created_ranges, strict=True) if new
        }
        names: dict[int, str] = {}
        for range_id, name in self.renamed:
            if range_id not in created:
                names.setdefault(range_id, name or "")
        return names

    @property
    def old_address_names(self) -> dict[int, str]:
        """The name each group address of the project that was renamed had before, by its id. One
        that is in the file more than once is renamed several times, the last time maybe back."""
        created = {
            g for g, new in zip(self.ga_ids, self.created_gas, strict=True) if new
        }
        names: dict[int, str] = {}
        for ga_id, old in zip(self.ga_ids, self.old_values, strict=True):
            if "name" in old and ga_id not in created:
                names.setdefault(ga_id, old["name"] or "")
        return names

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "installation_id": self.installation_id,
            "ranges": self.ranges,
            "addresses": self.addresses,
            "range_ids": self.range_ids,
            "created_ranges": self.created_ranges,
            "renamed": self.renamed,
            "ga_ids": self.ga_ids,
            "created_gas": self.created_gas,
            "old_values": self.old_values,
            "resecured": self.resecured,
            "cleared": self.cleared,
        }
        if self.label is not None:
            data["label"] = self.label
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImportGroupAddresses:
        return cls(**data)


@dataclass
class ImportWithDescriptions(CompositeEvent):
    """An :class:`ImportGroupAddresses`, the only one of ``events``, that also sets the
    ``descriptions`` of its groups, by position in its ``ranges``. The ids of new groups are known
    only once it is applied, so the :class:`SetFields` for the texts is made then.

    Stored, and read again, as a composite of these two: a field of its own in
    :class:`ImportGroupAddresses` would keep an earlier version from undoing the step."""

    descriptions: dict[int, str] = field(default_factory=dict[int, str])

    def apply(self, session: Session) -> None:
        super().apply(session)
        (event,) = self.events
        assert isinstance(event, ImportGroupAddresses)
        # By id: a group can be in ``ranges`` more than once.
        texts = {event.range_ids[i]: text for i, text in self.descriptions.items()}
        created = {
            range_id
            for range_id, new in zip(event.range_ids, event.created_ranges, strict=True)
            if new
        }
        event.described = len(texts.keys() - created)
        described = SetFields(
            rows=[
                ["group_range", i, {"description": text}] for i, text in texts.items()
            ]
        )
        described.apply(session)
        self.events.append(described)


def _devices_resecured(session: Session, before: dict[int, str | None]) -> set[int]:
    """The devices linked to a group address whose Security that counts is another one than
    ``before`` (:func:`.ga_security.effective_modes`)."""
    return {
        device
        for ga_id, mode in effective_modes(session).items()
        if ga_id in before and (mode or "Auto") != (before[ga_id] or "Auto")
        for device in _devices_on(session, ga_id)
    }


def _smallest_range(ranges: list[GroupRange], address: int) -> GroupRange | None:
    """The narrowest folder whose window contains ``address``."""
    best: GroupRange | None = None
    for gr in ranges:
        if gr.range_start <= address <= gr.range_end and (
            best is None
            or gr.range_end - gr.range_start < best.range_end - best.range_start
        ):
            best = gr
    return best


@_register
@dataclass
class UpsertDeviceBinaryData(Event):
    """Insert or replace a device's binary-data entry (keyed by ``name``), as one undo step.

    Used by DALI DCA write-backs that persist a channel's state blob into the project. The
    event records the previous row (verbatim) so revert restores it; if no row existed, revert
    deletes the one this event created. What a download wrote into the device (``download``) stays,
    like its record (see :class:`SetDeviceCommissioning`).
    """

    event_type: ClassVar[str] = "UpsertDeviceBinaryData"

    device_id: int
    name: str
    data: bytes = b""
    ref_id: str = ""
    do_not_copy: bool = False
    row_id: int | None = None
    previous: dict[str, Any] | None = None
    download: bool = False
    # Of a download: the ``revision`` its record beside it gets.
    revision: int | None = None

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        if self.download:
            if self.revision is None:
                self.revision = device.loaded_revision + 1
            elif self.revision not in (_UNKNOWN, device.loaded_revision):
                return
        row = next(
            (r for r in device.binary_data if r.name == self.name),
            None,
        )
        if row is None:
            new_row = DeviceBinaryData(
                name=self.name,
                data=self.data,
                ref_id=self.ref_id,
                do_not_copy=self.do_not_copy,
            )
            if self.row_id is not None:
                new_row.id = self.row_id
            # Through the device's entries, so that they stay in step with the rows.
            device.binary_data.append(new_row)
            session.flush()
            self.row_id = new_row.id
            self.previous = None
            return
        self.previous = {
            "id": row.id,
            "data": row.data,
            "ref_id": row.ref_id,
            "do_not_copy": row.do_not_copy,
        }
        self.row_id = row.id
        row.data = self.data
        row.ref_id = self.ref_id
        row.do_not_copy = self.do_not_copy
        session.flush()

    def revert(self, session: Session) -> None:
        if self.row_id is None or self.download:
            return
        row = session.get(DeviceBinaryData, self.row_id)
        if self.previous is None:
            if row is not None:
                # Through the device's entries: a removal of the device in the same step
                # would delete the row again from entries loaded before.
                row.device.binary_data.remove(row)
                session.flush()
            return
        if row is None:
            return
        prev = self.previous
        row.data = cast(bytes, prev["data"])
        row.ref_id = cast(str, prev["ref_id"])
        row.do_not_copy = cast(bool, prev["do_not_copy"])
        session.flush()

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "data": {"__bytes_b64__": base64.b64encode(self.data).decode("ascii")},
            "ref_id": self.ref_id,
            "do_not_copy": self.do_not_copy,
            "row_id": self.row_id,
            "previous": _encode_previous(self.previous),
            "download": self.download,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UpsertDeviceBinaryData:
        payload = dict(data)
        raw = payload.get("data")
        if isinstance(raw, dict) and "__bytes_b64__" in raw:
            payload["data"] = base64.b64decode(cast(str, raw["__bytes_b64__"]))
        prev = payload.get("previous")
        payload["previous"] = _decode_previous(prev)
        return cls(**payload)


@_register
@dataclass
class RemoveDeviceBinaryData(Event):
    """Remove a device's binary-data entry (by ``name``), as one undo step: the source of a pasted
    configuration does not have it."""

    event_type: ClassVar[str] = "RemoveDeviceBinaryData"

    device_id: int
    name: str
    previous: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        rows = [r for r in device.binary_data if r.name == self.name]
        self.previous = [_row_to_dict(r) for r in rows]
        for row in rows:
            device.binary_data.remove(row)
        session.flush()

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            return
        _restore_rows(session, self.previous)
        session.expire(device, ["binary_data"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "previous": self.previous,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoveDeviceBinaryData:
        return cls(**data)


@_register
@dataclass
class SetDeviceAddinData(Event):
    """Update related app attachments in a single reversible operation."""

    event_type: ClassVar[str] = "SetDeviceAddinData"
    device_id: int
    app_id: str
    entries: dict[str, str | None]
    previous: list[dict[str, Any]] | None = None
    metadata: dict[str, str] = field(default_factory=dict[str, str])

    def apply(self, session: Session) -> None:
        from .addin_data import validate_key

        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("Device no longer exists")
        for suffix, data in self.entries.items():
            validate_key(self.app_id, suffix)
            if data is not None:
                base64.b64decode(data, validate=True)
        rows = [
            r
            for r in device.addin_data
            if r.app_id == self.app_id and r.suffix in self.entries
        ]
        self.previous = [_row_to_dict(r) for r in rows]
        metadata = {r.suffix: r.metadata_xml for r in rows}
        metadata.update(self.metadata)
        for row in rows:
            device.addin_data.remove(row)
        session.flush()
        for suffix, data in self.entries.items():
            if data is not None:
                device.addin_data.append(
                    DeviceAddinData(
                        app_id=self.app_id,
                        suffix=suffix,
                        data=base64.b64decode(data),
                        metadata_xml=metadata.get(suffix, ""),
                    )
                )
        session.flush()

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("Device no longer exists")
        for row in list(device.addin_data):
            if row.app_id == self.app_id and row.suffix in self.entries:
                device.addin_data.remove(row)
        session.flush()
        _restore_rows(session, self.previous or [])
        session.expire(device, ["addin_data"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "app_id": self.app_id,
            "entries": self.entries,
            "previous": self.previous,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetDeviceAddinData:
        return cls(**data)


def _encode_previous(previous: dict[str, Any] | None) -> dict[str, Any] | None:
    if previous is None:
        return None
    out = dict(previous)
    data = out.get("data")
    if isinstance(data, bytes):
        out["data"] = {"__bytes_b64__": base64.b64encode(data).decode("ascii")}
    return out


def _decode_previous(previous: Any) -> dict[str, Any] | None:
    if not isinstance(previous, dict):
        return None
    out: dict[str, Any] = {
        str(k): v for k, v in cast("dict[Any, Any]", previous).items()
    }
    data = out.get("data")
    if isinstance(data, dict) and "__bytes_b64__" in data:
        out["data"] = base64.b64decode(cast(str, data["__bytes_b64__"]))
    return out


@_register
@dataclass
class RebindDeviceComObjects(Event):
    """Replace an object view, preserving only explicitly matched rows and links.

    A target may name ``links`` (``[{"group_address_id", "is_sending"}]``) its object gets in
    addition: a group address it is linked to already stays as it is, and an object that
    sends on a group address keeps that one as its only sending link."""

    event_type: ClassVar[str] = "RebindDeviceComObjects"
    device_id: int
    targets: list[dict[str, Any]]
    previous: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    added_ids: list[int] = field(default_factory=list[int])
    loaded: Any = None

    def apply(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("device no longer exists")
        existing = {co.id: co for co in device.com_objects}
        sources = [
            t["source_id"] for t in self.targets if t.get("source_id") is not None
        ]
        if len(set(sources)) != len(sources) or set(sources) - set(existing):
            raise ValueError("invalid object rebinding source")
        snapshots = {key: _snapshot_subtree(co) for key, co in existing.items()}
        self.previous = [row for rows in snapshots.values() for row in rows]
        self.loaded = _clear_application_loaded(device)
        for co in existing.values():
            session.delete(co)
        session.flush()
        for target in self.targets:
            source_id = target.get("source_id")
            if source_id is not None:
                rows = [dict(row) for row in snapshots[source_id]]
                rows[0].update(target["fields"])
                _restore_rows(session, rows)
        restored: list[int] = []
        for i, target in enumerate(self.targets):
            source_id = target.get("source_id")
            if source_id is not None:
                restored.append(source_id)
            else:
                co = ComObject(device_id=self.device_id, **target["fields"])
                if i < len(self.added_ids):
                    co.id = self.added_ids[i]
                session.add(co)
                session.flush()
                restored.append(co.id)
        self.added_ids = restored
        _add_links(session, self.targets, restored)
        session.expire(device, ["com_objects"])

    def revert(self, session: Session) -> None:
        device = session.get(Device, self.device_id)
        if device is None:
            raise ValueError("device no longer exists")
        for co in list(device.com_objects):
            session.delete(co)
        session.flush()
        _restore_rows(session, self.previous)
        _restore_application_loaded(device, self.loaded)
        session.expire(device, ["com_objects"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "targets": self.targets,
            "previous": self.previous,
            "added_ids": self.added_ids,
            "loaded": self.loaded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RebindDeviceComObjects:
        return cls(**data)


# The rows :class:`SetFields` writes to, by kind.
_FIELD_ROWS: dict[str, type[Base]] = {
    "device": Device,
    "com_object": ComObject,
    "space": Space,
    "trade": Trade,
    "function": Function,
    "function_group_address": FunctionGroupAddress,
    "area": Area,
    "group_address": GroupAddress,
    "group_range": GroupRange,
    "line": Line,
    "parameter": Parameter,
    "segment": Segment,
}


@_register
@dataclass
class SetFields(Event):
    """Set stored fields of several rows at once: ``rows`` holds ``[kind, row id, {field:
    value}]`` (a kind of :data:`_FIELD_ROWS`), as a copy takes over what its source has. The
    values before are kept for undo."""

    event_type: ClassVar[str] = "SetFields"

    rows: list[list[Any]]
    old: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def apply(self, session: Session) -> None:
        old: list[dict[str, Any]] = []
        for kind, row_id, values in self.rows:
            row = session.get(_FIELD_ROWS[kind], row_id)
            wanted = cast("dict[str, Any]", values)
            if row is None:
                old.append({})
                continue
            before = {name: getattr(row, name) for name in wanted}
            if isinstance(row, Device) and any(n in wanted for n in LOADED_FIELDS):
                before["loaded_revision"] = row.loaded_revision
            old.append(before)
            for name, value in wanted.items():
                setattr(row, name, value)
        self.old = old

    def revert(self, session: Session) -> None:
        for (kind, row_id, _values), before in zip(self.rows, self.old, strict=False):
            row = session.get(_FIELD_ROWS[kind], row_id)
            if row is None:
                continue
            for name, value in before.items():
                if isinstance(row, Device) and name in LOADED_FIELDS:
                    saved = [value, before.get("loaded_revision")]
                    restore_loaded(session, {str(row.id): saved}, name)
                elif name != "loaded_revision":
                    setattr(row, name, value)

    def changes(
        self, session: Session, *, undo: bool
    ) -> Iterator[tuple[str, Base | None, set[str]]]:
        """Each row's kind, the row (None: not there) and the fields that applying (or undoing)
        the event now gives another value."""
        for number, (kind, row_id, values) in enumerate(self.rows):
            row = session.get(_FIELD_ROWS[kind], row_id)
            wanted = cast("dict[str, Any]", self.old[number] if undo else values)
            yield (
                kind,
                row,
                {n for n, value in wanted.items() if getattr(row, n, None) != value},
            )

    def to_dict(self) -> dict[str, Any]:
        return {"rows": self.rows, "old": self.old}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SetFields:
        return cls(**data)
