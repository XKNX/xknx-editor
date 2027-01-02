"""`ProjectService` — holds any number of open projects (one SQLite file each), keyed by project id.

Each edit goes through an :class:`~xknxeditor.proj.core.event_store.EventStore` that applies the
event, appends it to the ``events`` log, and moves the undo/redo cursor. Live state lives in the
relational tables and reads hand back ORM rows. Installation-scoped calls pass the 0-based
``index``; everything else uses internal row ids.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import datetime
import hashlib
import io
import ipaddress
import itertools
import logging
import re
import secrets
import sqlite3
import unicodedata
import zipfile
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Collection, Generator, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from enum import StrEnum
from json import JSONDecodeError
from pathlib import Path
from typing import Any, NamedTuple, cast
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy import ColumnElement, String, delete, func, inspect, or_, select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import (
    InstrumentedAttribute,
    Session,
    joinedload,
    selectinload,
    subqueryload,
)

from xknxeditor.namespaces.ids import unpadded_id
from xknxeditor.namespaces.intermediate.text_encoding_t import TextEncoding
from xknxeditor.proj.core import import_notes, ip_secure
from xknxeditor.proj.core.address_writes import NEW_OR_GONE, AddressWrites
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    RangeNames,
    check_topology_number,
    format_ga,
    format_group_range,
    format_ia,
    free_block,
    is_group_address,
    numbered_start,
    parse_ia,
    ranges_for,
)
from xknxeditor.proj.core.bus_load import (
    BusLoad,
    Hardware,
    device_current,
    needs_estimate,
    shown_current,
)
from xknxeditor.proj.core.bus_load import total as bus_total
from xknxeditor.proj.core.carry_keys import carry_keys
from xknxeditor.proj.core.carry_loaded import (
    Carried,
    Knowledge,
    LostKey,
    carry_loaded,
)
from xknxeditor.proj.core.compact import (
    CompactResult,
    analyse_compaction,
    compact_project,
    device_products,
)
from xknxeditor.proj.core.coupler_rules import CouplerDevice, check_coupler
from xknxeditor.proj.core.device_restore import (
    PRODUCT_FIELDS,
    StoredDevice,
    StoredDeviceInfo,
    object_key,
    read_device,
    stored_devices,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.event_store import EventStore, HistoryEntry
from xknxeditor.proj.core.events import (
    COM_OBJECT_FLAGS,
    COM_OBJECT_PRIORITIES,
    STATUS_KINDS,
    TRADE_FIELDS,
    AddDevice,
    AddFunctionGroupAddress,
    AddInstallation,
    AddTradeDevice,
    ChangeDeviceApplication,
    CompositeEvent,
    CreateArea,
    CreateFunction,
    CreateFunctionWithGroupAddresses,
    CreateGroupAddress,
    CreateGroupRange,
    CreateLine,
    CreateSegment,
    CreateSpace,
    CreateTrade,
    EditDeviceInstances,
    Event,
    ImportGroupAddresses,
    ImportWithDescriptions,
    LinkComObject,
    MoveDevice,
    MoveFunction,
    MoveGroupRange,
    MoveLine,
    MoveSegment,
    MoveSpace,
    MoveTrade,
    RebindDeviceComObjects,
    RemoveArea,
    RemoveDevice,
    RemoveDeviceBinaryData,
    RemoveFunction,
    RemoveFunctionGroupAddress,
    RemoveGroupAddress,
    RemoveGroupRange,
    RemoveLine,
    RemoveSegment,
    RemoveSpace,
    RemoveTrade,
    RemoveTradeDevice,
    RenameArea,
    RenameFunction,
    RenameGroupAddress,
    RenameGroupRange,
    RenameLine,
    RenameSegment,
    RenameSpace,
    ResetDeviceParameters,
    SetBusInterfaceGroupAddresses,
    SetComment,
    SetComObjectDatapointType,
    SetComObjectDescription,
    SetComObjectFlag,
    SetComObjectPriority,
    SetComObjectSending,
    SetCompletionStatus,
    SetDeviceAdditionalAddresses,
    SetDeviceCertificates,
    SetDeviceCommissioning,
    SetDeviceDescription,
    SetDeviceIpConfig,
    SetDeviceName,
    SetDeviceSecureCommissioning,
    SetDeviceSpace,
    SetFields,
    SetFunctionDescription,
    SetFunctionGroupAddressRole,
    SetFunctionType,
    SetGroupAddressAddress,
    SetGroupAddressCentral,
    SetGroupAddressDatapointType,
    SetGroupAddressSecurity,
    SetGroupAddressWrittenByAnotherProgram,
    SetGroupDescription,
    SetGroupRangeAddress,
    SetGroupRangeSecurity,
    SetGroupRangeWrittenByAnotherProgram,
    SetInstallationAttribute,
    SetParameter,
    SetProjectCodePage,
    SetProjectName,
    SetSecureTunnelling,
    SetSegmentBusAccess,
    SetSegmentDomainAddress,
    SetSegmentMedium,
    SetSpaceDefaultLine,
    SetSpaceDescription,
    SetSpaceNumber,
    SetSpaceUsage,
    SetTopologyAddress,
    SetTopologyDescription,
    SetTradeField,
    SyncDeviceComObjects,
    SyncDeviceModuleInstances,
    UnlinkComObject,
    UpdateDeviceApplication,
    UpsertDeviceBinaryData,
    additional_address_entries,
    addresses_below,
    devices_affected_by_commissioning,
    devices_affected_by_link,
    moved_range_starts,
    rename_bus_interfaces,
    stored_comment,
    stored_completion_status,
)
from xknxeditor.proj.core.fdsk import (
    Fdsk,
    InvalidFdskError,
    parse_certificate,
    parse_fdsk,
)
from xknxeditor.proj.core.function_detect import (
    LinkedObject,
    detect_loads,
    may_be_load,
)
from xknxeditor.proj.core.function_preview import (
    TOLD_TYPES,
    FunctionPreview,
    FunctionRequest,
    KnownAddress,
    is_command_of,
    preview_function,
    told_roles,
)
from xknxeditor.proj.core.function_roles import (
    FUNCTION_POINTS,
    function_roles,
    link_roles,
)
from xknxeditor.proj.core.ga_export import (
    GaExport,
    GroupAddressStyleMismatch,
)
from xknxeditor.proj.core.ga_security import (
    AUTO_MODES,
    FORCED_MODES,
    ProjectSecurity,
    SecurityContext,
    assignments_lost,
    bus_interface_secured,
    commissioned_devices,
    effective_mode,
    effective_modes,
    exports_key,
    forcing_range,
    group_address_security,
    is_secured,
    linked_devices,
    loaded_key_devices,
    modes_changed_by_move,
    portions,
    project_security,
    secure_commissioned,
    secured_group_addresses,
    security_attributes,
    set_security_context,
    takes_secured,
    unsecured_assignment,
)
from xknxeditor.proj.core.group_range_search import free_gap
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.import_folders import ImportFolders
from xknxeditor.proj.core.import_notes import ImportLoss
from xknxeditor.proj.core.ip_settings import (
    ASSIGN_AUTO,
    ASSIGN_FIXED,
    ASSIGNMENTS,
    check_values,
    parse_ipv4,
)
from xknxeditor.proj.core.knxproj_export import relidref
from xknxeditor.proj.core.loaded_keys import (
    KEY_NAMES,
    SECURITY_SUBTREES,
    set_unconfirmed_keys,
    unconfirmed_keys,
)
from xknxeditor.proj.core.manufacturer_xml import (
    DeviceProduct,
    defined_products,
    defined_programs,
)
from xknxeditor.proj.core.medium import (
    MAX_LINES,
    MAX_SEGMENTS,
    MEDIUM_IOT,
    MEDIUM_IP,
    MEDIUM_NAMES,
    MEDIUM_RF,
    MEDIUM_TP,
    LineView,
    MediumError,
    SegmentView,
    check_line_move,
    check_medium_change,
    check_new_sub_segment,
    check_segment_move,
    domain_address_changes,
    domain_addresses,
    new_domain_address,
    sub_segment_media,
)
from xknxeditor.proj.core.modified import project_timestamp, stamp_project
from xknxeditor.proj.core.object_tree import group_object_channels
from xknxeditor.proj.core.origin import read_origin, store_origin
from xknxeditor.proj.core.paste import Allocation, place_in_group, place_range
from xknxeditor.proj.core.product_data import (
    Row,
    missing_programs,
    product_rows,
    store_rows,
    stored_archive,
    stored_products,
    undeclared_products,
)
from xknxeditor.proj.core.product_prune import ProductPruneReport, ProgressCallback
from xknxeditor.proj.core.project_secrets import (
    InvalidProjectPassword,
    ProjectCipher,
    ProjectPasswordRequired,
    has_secure_data,
    history_has_secure_data,
    new_salt,
    recrypt,
    seal_left_in_the_clear,
)
from xknxeditor.proj.core.puids import raise_last_used
from xknxeditor.proj.core.reused_ids import (
    HistoryMark,
    devices_added,
    history_mark,
    is_same_element,
    reused_ids,
)
from xknxeditor.proj.core.skeleton import seed_new_project
from xknxeditor.proj.core.space_rules import (
    CABINET,
    SpaceRuleError,
    check_child,
    holds_devices,
)
from xknxeditor.proj.core.used_addresses import UsedAddresses
from xknxeditor.proj.db import (
    ProjectWriteError,
    WriteProblem,
    explain_write_errors,
    make_engine,
    url_for,
    write_error_text,
)
from xknxeditor.proj.models import (
    COMPLETION_STATUSES,
    Area,
    Base,
    ComObject,
    ComObjectLink,
    Device,
    DeviceAdditionalAddress,
    DeviceBinaryData,
    DeviceExportInputSnapshot,
    DeviceSnapshot,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Parameter,
    Project,
    ProjectTrace,
    RunningDownload,
    Segment,
    Space,
    Trade,
    TradeDevice,
)
from xknxeditor.proj.models import Event as EventModel

logger = logging.getLogger(__name__)

_RUNNING_DOWNLOADS = Base.metadata.tables[RunningDownload.__tablename__]
# The key of free access (no access protection).
_FREE_ACCESS_KEY = 0xFFFFFFFF
# The network latency tolerance (ms) of an installation without one of its own.
DEFAULT_LATENCY = 2000
_BACKBONE_KEY_NEEDS_PASSWORD = "a backbone key is stored with the project password"
# The KNXnet/IP routing multicast address a backbone has unless it sets another.
DEFAULT_MULTICAST_ADDRESS = "224.0.23.12"


@dataclass(frozen=True)
class _ListedAddresses:
    """The group addresses as :meth:`ProjectService.grouped_addresses` gave them last, with what
    was read for them: the group objects linked to each, and which are secured."""

    infos: list[tuple[int, GroupAddressInfo]]
    links: dict[int, list[int]]
    secured: set[int]


@dataclass
class _Open:
    engine: Engine
    session: Session
    store: EventStore
    address_writes: AddressWrites
    used_addresses: UsedAddresses
    # The key of a password-protected project and its password (needed by the export), held only
    # while the project is open; ``None`` for an unprotected project.
    cipher: ProjectCipher | None = None
    password: str | None = None
    # Tells the open file from another one at its path (see :func:`_file_id`).
    file_id: tuple[int, int] | None = None
    # None when nothing is known of what changed since: then all of them are read.
    listed: _ListedAddresses | None = None


def _file_id(path: Path) -> tuple[int, int] | None:
    """What identifies the file at ``path`` whatever its name; ``None`` without one."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


@dataclass(frozen=True)
class BinaryDataEntry:
    """A ``BinaryData`` entry of a device, what a configuration plug-in keeps in the project."""

    name: str
    data: bytes
    ref_id: str = ""
    do_not_copy: bool = False

    @classmethod
    def of(cls, row: DeviceBinaryData) -> BinaryDataEntry:
        return cls(row.name, bytes(row.data or b""), row.ref_id, row.do_not_copy)


class ComObjectRef(NamedTuple):
    """Which group object of its application a stored one is."""

    ref_id: str
    instance_ref_id: str
    channel_id: str | None

    @classmethod
    def of(cls, row: ComObject) -> ComObjectRef:
        return cls(row.ref_id, row.instance_ref_id or "", row.channel_id)

    @property
    def key(self) -> str:
        """The same for an imported group object and one made in the editor."""
        application = "_".join(self.ref_id.split("_")[:2])
        return qualified_com_object_ref(self.ref_id, self.instance_ref_id, application)


@dataclass(frozen=True)
class LinkAddress:
    """The address data needed when checking a new group object link."""

    id: int
    address: int
    datapoint_type: str | None
    links: list[int]
    effective_security_mode: str | None


@dataclass(frozen=True)
class GroupAddressInfo:
    """A display-ready group address: value, style-formatted string, and its links."""

    id: int
    address: int
    text: str
    name: str
    datapoint_type: str | None
    links: list[int]
    description: str
    comment: str
    # Whether it is secured now (see :mod:`.ga_security`).
    data_secure: bool
    # The ``@Security`` mode: "Auto"/"On"/"Off" (None = default, treated as Auto).
    security_mode: str | None = None
    # The mode that counts: the one of a group above it that forces one (``forced_by``), else
    # its own.
    effective_security_mode: str | None = None
    forced_by: ForcedSecurity | None = None
    # Marked as central (``@Central``).
    central: bool = False
    # Passed through line couplers unconditionally (``@Unfiltered``), marked on itself.
    unfiltered: bool = False
    # Marked as written by another program itself, and the main or middle group above it that
    # marks everything below it so (None for none): it has a sender when either is set.
    written_by_another_program: bool = False
    written_by_another_program_from: WrittenByAnotherProgramFrom | None = None

    @property
    def has_another_program_sender(self) -> bool:
        """Written by another program, marked on itself or on a group above it."""
        return (
            self.written_by_another_program
            or self.written_by_another_program_from is not None
        )


@dataclass(frozen=True)
class WrittenByAnotherProgramFrom:
    """The main or middle group that marks the group addresses below it as written by another
    program: its id and its name."""

    group_range_id: int
    name: str


@dataclass(frozen=True)
class ForcedSecurity:
    """A main or middle group that forces its Security on what is below it: its id, its name
    and the mode it forces ("On" or "Off")."""

    group_range_id: int
    name: str
    mode: str


@dataclass(frozen=True)
class GroupRangeInfo:
    """A node in the group-address range tree, resolved for display (recursive)."""

    id: int
    name: str
    range_start: int
    range_end: int
    children: list[GroupRangeInfo]
    group_addresses: list[GroupAddressInfo]
    # The folder's style-formatted number (main group "0", middle group "0/1"); empty for Free.
    address: str = ""
    description: str = ""
    # Its own ``@Security`` mode (None = default, Auto), and the group above it that forces one.
    security_mode: str | None = None
    forced_by: ForcedSecurity | None = None
    # Marked as written by another program itself (so is everything below it), and the group
    # above it that marks it so (None for none).
    written_by_another_program: bool = False
    written_by_another_program_from: WrittenByAnotherProgramFrom | None = None


@dataclass(frozen=True)
class SpaceDeviceInfo:
    """A device as referenced from a space (building tree leaf), with display metadata."""

    id: int
    name: str
    individual_address: str | None
    description: str
    product_name: str
    hardware_name: str
    manufacturer_name: str
    order_number: str = ""


class ProductTexts(NamedTuple):
    """What the project knows of a device's product, "" for what it does not."""

    product_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""


@dataclass(frozen=True)
class FunctionGroupAddressInfo:
    """A group address referenced by a function, with the ``role`` stored for it ("" for none).
    ``effective_role`` is the one that counts, as an export writes it: the stored one, or the
    one derived from the function's type (see :func:`.function_roles.function_roles`)."""

    id: int  # FunctionGroupAddress link id (for removal)
    group_address_id: int
    text: str
    role: str
    name: str = ""
    effective_role: str = ""


def _with_effective_roles(
    function_type: str, links: Sequence[tuple[FunctionGroupAddressInfo, str | None]]
) -> list[FunctionGroupAddressInfo]:
    """The group addresses of a function of ``function_type`` (each with its datapoint type), in
    their order, with the role that counts."""
    roles = function_roles(function_type, [(link.role, dpt) for link, dpt in links])
    return [
        replace(link, effective_role=role)
        for (link, _dpt), role in zip(links, roles, strict=True)
    ]


@dataclass(frozen=True)
class FunctionInfo:
    """A function assigned to a space, resolved for display."""

    id: int
    name: str
    function_type: str
    usage_text: str
    group_addresses: list[FunctionGroupAddressInfo]
    description: str = ""
    # Its ``@Id`` in the imported project ("" for one created in the editor).
    source_id: str = ""


@dataclass(frozen=True)
class GroupObjectFacts:
    """What the application says about a group object. The project stores it for the linked objects
    of an imported device only, not for the others nor for a device added in the editor."""

    datapoint_type: str | None
    communication: bool
    read: bool
    write: bool
    transmit: bool
    # Its size as the application names it ("1 Bit"), "" when not given.
    object_size: str = ""


@dataclass(frozen=True)
class CandidateRoom:
    id: int
    name: str


@dataclass(frozen=True)
class FunctionCandidate:
    """A light or blind found in the links of an actuator channel, to be made a building function.

    Produced by :meth:`ProjectService.function_candidates` and consumed by
    :meth:`ProjectService.accept_function_candidate`; name, type and room can be changed in
    between (``dataclasses.replace``). ``space_id`` is None when the room is not clear: ``rooms``
    are those it could be in, none when nothing tells."""

    device_id: int
    channel_id: str
    name: str
    function_type: str
    space_id: int | None
    space_name: str
    rooms: tuple[CandidateRoom, ...]
    device_name: str
    group_address_ids: list[int]
    group_address_texts: list[str]
    # The role of each group address in a function of this type.
    roles: list[str]


@dataclass(frozen=True)
class SpaceInfo:
    """A node in the building/location tree, resolved for display (recursive)."""

    id: int
    name: str
    space_type: str
    number: str
    usage_text: str
    description: str
    children: list[SpaceInfo]
    devices: list[SpaceDeviceInfo]
    functions: list[FunctionInfo]
    # The room's use: a SpaceUsage id of the master data (``SU-4``), "" for none.
    usage: str = ""
    # The space's own Current Line, None for none (see ``ProjectService.current_line``).
    default_line_id: int | None = None
    # Its lasting number (see ``ProjectService.give_missing_puids``), None for none yet.
    puid: int | None = None


@dataclass(frozen=True)
class TradeDeviceInfo:
    """A device in a trade: the reference's id and the device."""

    link_id: int
    device: SpaceDeviceInfo


@dataclass(frozen=True)
class TradeInfo:
    """A trade with its sub-trades and devices, in their order (recursive)."""

    id: int
    name: str
    number: str
    description: str
    children: list[TradeInfo]
    devices: list[TradeDeviceInfo]


@dataclass(frozen=True, slots=True)
class ModelLink:
    """A group object's link (see :class:`ModelSource`)."""

    id: int
    group_address_id: int
    is_sending: bool


@dataclass(frozen=True, slots=True)
class ModelComObject:
    """A group object with links: the columns of ``ComObject`` a description of the project
    takes (see :class:`ModelSource`)."""

    id: int
    device_id: int
    ref_id: str
    instance_ref_id: str
    channel_id: str | None
    read_flag: bool | None
    write_flag: bool | None
    communication_flag: bool | None
    transmit_flag: bool | None
    update_flag: bool | None
    read_on_init_flag: bool | None
    text_override: str | None
    function_text_override: str | None
    description_override: str | None
    datapoint_type_override: str | None
    links: tuple[ModelLink, ...]


@dataclass(frozen=True, slots=True)
class ModelGroupAddress:
    """The columns of ``GroupAddress`` a description of the project takes (see
    :class:`ModelSource`)."""

    id: int
    group_range_id: int
    address: int
    name: str
    datapoint_type: str | None
    description: str
    comment: str
    puid: int | None
    source_id: str


@dataclass(frozen=True)
class ModelSource:
    """Every row a full description of the project is built from, read in a few queries with
    what the rows refer to, so nothing more is read while it is built.

    The devices come with their module instances, the functions with their group addresses,
    the trades with their devices. The group objects with links and the group addresses are
    plain values (a project has thousands of them). ``parameters`` holds each device's
    parameter values by ref id, ``keyed`` the ids of the group addresses a project file carries
    a Data Secure key of (those secured now, and unlinked ones in ``Auto`` mode).
    """

    project: Project
    areas: list[Area]
    lines: list[Line]
    segments: list[Segment]
    devices: list[Device]
    com_objects: list[ModelComObject]
    parameters: dict[int, dict[str, str]]
    group_ranges: list[GroupRange]
    group_addresses: list[ModelGroupAddress]
    spaces: list[Space]
    functions: list[Function]
    keyed: set[int]
    trades: list[Trade]


# What can be set on a group object, besides its links.
_OBJECT_SETTINGS = (
    *COM_OBJECT_FLAGS,
    *(f"{flag}_override" for flag in COM_OBJECT_FLAGS),
    "text_override",
    "function_text_override",
    "description_override",
    "priority",
    "datapoint_type_override",
    "acknowledges",
)


def _named_parts(subtrees: Mapping[str, str]) -> list[str]:
    """What the user gave the channels, tunnels and fast acknowledge slots in a device's
    ``extra_subtrees``: without which channels are active, which follows from the parameters,
    and without the KNX Secure data."""
    parts: list[str] = []
    for name, tag in (
        ("ChannelInstances", "ChannelInstance"),
        ("BusInterfaces", "BusInterface"),
    ):
        if not (raw := subtrees.get(name)):
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            parts.append(raw)
            continue
        for element in root.iter(tag):
            own = [element.get("Name", ""), element.get("Description", "")]
            own += [ET.tostring(child, encoding="unicode") for child in element]
            if any(own):
                parts.append(" ".join([element.get("RefId", ""), *own]))
    if slots := subtrees.get("RfFastAckSlots"):
        parts.append(slots)
    return sorted(parts)


@dataclass(frozen=True)
class DevicePlacement:
    """A device's segment and line (both None on no line), its device number (None for none)
    and its hardware program (``hardware2program_ref_id``, None for none)."""

    segment_id: int | None
    line_id: int | None
    address: int | None
    hardware2program_ref_id: str | None


@dataclass(frozen=True)
class DeviceSettings:
    """What is set on a device and a removed and added one would lose: to compare with what was
    set at another time. Not what says where and what it is (texts, status, room, trades,
    additional addresses, IP settings), its KNX Secure data or what is loaded into it. Nothing in
    here is a row id, so undoing and redoing gives the same again."""

    # (reference, value, own text, whether the end customer may edit it) per parameter
    parameters: tuple[tuple[str | None, ...], ...]
    # (reference, reference of the instance, what is set on it, its links as (group address,
    # sending)) per group object
    com_objects: tuple[
        tuple[str, str, tuple[Any, ...], tuple[tuple[int, bool], ...]], ...
    ]
    modules: tuple[tuple[str, str], ...]
    # (name, digest) per attachment of a manufacturer's plug-in
    plugin_data: tuple[tuple[str, str], ...]
    # The names of its channels and tunnels, the group addresses of its tunnels, and its fast
    # acknowledge slots
    parts: tuple[str, ...]


@dataclass(frozen=True)
class CurrentLine:
    """The Current Line of a space: the line, and the space that sets it (the space itself or
    one above it)."""

    line_id: int
    space_id: int


@dataclass(frozen=True)
class DeviceKeys:
    """A device's KNX Data Secure tool keys from the project. ``loaded_tool_key`` is the key the
    device holds; ``tool_key`` the one it is given on secure commissioning; ``fdsk`` its factory
    key from the device certificates. ``None`` when absent. ``unconfirmed`` are the keys it may
    have taken instead of the loaded one, as its answer did not arrive."""

    tool_key: bytes | None
    loaded_tool_key: bytes | None
    fdsk: bytes | None = None
    unconfirmed: tuple[bytes, ...] = ()

    @property
    def held(self) -> tuple[bytes, ...]:
        """The Tool Keys the device may hold, the loaded one first."""
        if self.loaded_tool_key is None:
            return ()
        others = [key for key in self.unconfirmed if key != self.loaded_tool_key]
        return (self.loaded_tool_key, *dict.fromkeys(others))


@dataclass(frozen=True)
class IpBusInterface:
    """A bus interface of an IP device: its application ``@RefId``, its password (``None`` when
    unknown) and whether it is secured (``@IsSecureEnabled``)."""

    ref_id: str
    password: str | None = None
    secure: bool = True


@dataclass(frozen=True)
class IpSecrets:
    """The KNX IP Secure passwords the project holds for an IP device, decrypted: its device
    authentication code, its management (user 1) password and its bus interfaces in the
    device's order, which gives each its user id (see :mod:`.ip_secure`). ``None`` when
    unknown."""

    device_authentication_code: str | None = None
    management_password: str | None = None
    bus_interfaces: list[IpBusInterface] = field(default_factory=list[IpBusInterface])


@dataclass(frozen=True)
class SecureCommissioningImpact:
    """What deactivating a device's secure commissioning changes: the group addresses that then
    communicate in the clear (``Auto`` ones it is secured with now) and the links that are
    removed, as they may not communicate in the clear (see
    :meth:`ProjectService.secure_commissioning_impact`), with those group addresses.
    ``removed_assignments``: the group addresses its bus interfaces (tunnels) lose, as
    ``(@RefId, group address id)``."""

    unsecured: list[int]
    removed_links: list[int]
    removed_from: list[int]
    removed_assignments: list[tuple[str, int]] = field(
        default_factory=list[tuple[str, int]]
    )


@dataclass(frozen=True)
class AdditionalAddressInfo:
    """One additional individual address of a device: its entry number ``index`` (1-based, the
    ``AddressIndex`` a tunnelling bus interface names), the full ``address`` (``a.l.d`` in the
    device's line) and its device number ``octet`` (both ``None`` when the entry has no address),
    and its name and description."""

    index: int
    address: str | None
    octet: int | None
    name: str
    description: str


@dataclass(frozen=True)
class DeviceInfo:
    """A display-ready device. The refs point at the catalog product and loaded program; the caller
    resolves the application from them, since this package is ref-only."""

    id: int
    name: str
    individual_address: str | None
    product_ref_id: str
    hardware2program_ref_id: str | None
    description: str
    order_number: str
    hardware_name: str
    product_name: str
    manufacturer_name: str
    # The IP settings of an IP device as the project stores them (its <IPConfig> attributes, see
    # ``core.ip_settings``); None when it has none.
    ip_config: dict[str, str] | None
    # Commissioning state ("loaded" ticks + serial / last download).
    serial_number: str
    last_download: str | None
    individual_address_loaded: bool
    application_program_loaded: bool
    communication_part_loaded: bool
    medium_config_loaded: bool
    parameters_loaded: bool
    # The additional individual addresses (tunnelling addresses of an IP interface), in order.
    additional_addresses: tuple[AdditionalAddressInfo, ...] = ()
    # When its configuration last changed (UTC, as the project stores it), None for never.
    last_modified: str | None = None


@dataclass(frozen=True)
class LinkInfo:
    """A com-object-to-group-address link; ``is_sending`` flags a transmitting one."""

    id: int
    com_object_id: int
    group_address_id: int
    is_sending: bool


@dataclass(frozen=True)
class SecureSenderCandidate:
    """A group object that can send a secured group address for a connection (see
    :meth:`ProjectService.secure_sender_candidates`): its device (id and raw individual
    address), whether the device's individual address and application are downloaded, and
    whether it is on an RF segment."""

    device_id: int
    com_object_id: int
    address: int
    individual_address_loaded: bool
    application_program_loaded: bool
    rf: bool


@dataclass(frozen=True)
class DeviceLinkInfo:
    """A group-address link with the device of its com-object and the com-object's flags as the
    project stores them: ``None`` where it leaves a flag to the application (the caller that knows
    the application resolves it, see ``com_object_id``)."""

    device_id: int
    group_address_id: int
    is_sending: bool
    communication: bool | None
    read: bool | None
    write: bool | None
    transmit: bool | None
    update: bool | None
    com_object_id: int = 0


def _linked_object(
    row: ComObject,
    channel_id: str | None,
    links: tuple[tuple[int, str | None, bool], ...],
    facts: Mapping[int, GroupObjectFacts],
) -> LinkedObject:
    """``row`` with its links; what the project leaves to the application from ``facts``."""
    known = facts.get(row.id)

    def flag(stored: bool | None, name: str) -> bool | None:
        if stored is not None or known is None:
            return stored
        return bool(getattr(known, name))

    number = re.search(r"O-([\d-]*\d)", row.ref_id)
    return LinkedObject(
        device_id=row.device_id,
        channel_id=channel_id,
        order=(*map(int, number.group(1).split("-")),) if number else (),
        datapoint_type=row.datapoint_type_override
        or (known.datapoint_type if known else None),
        communication=flag(row.communication_flag, "communication"),
        read=flag(row.read_flag, "read"),
        write=flag(row.write_flag, "write"),
        transmit=flag(row.transmit_flag, "transmit"),
        links=links,
    )


def _links_of(row: ComObject) -> tuple[tuple[int, str | None, bool], ...]:
    """The links of a group object as :class:`LinkedObject` has them."""
    return tuple(
        (link.group_address_id, link.group_address.datapoint_type, link.is_sending)
        for link in sorted(row.links, key=lambda link: link.id)
    )


def _device_objects(
    device: Device,
    facts: Mapping[int, GroupObjectFacts],
    read_channels: Callable[[int], Mapping[int, str]] | None,
) -> dict[int, LinkedObject]:
    """The group objects of ``device`` by their id, with their channels; ``read_channels`` is only
    asked when the project does not know all of them."""
    channels: dict[int, str | None] = {}
    tree = group_object_channels(device.group_object_tree)
    unknown = False
    for row in device.com_objects:
        instance = row.instance_ref_id or relidref(row.ref_id)
        channels[row.id] = row.channel_id or tree.get(instance)
        unknown |= not row.channel_id and instance not in tree
    if unknown and read_channels is not None:
        channels.update(read_channels(device.id))
    return {
        row.id: _linked_object(row, channels[row.id], _links_of(row), facts)
        for row in device.com_objects
    }


def _forced_by(group_range: GroupRange | None) -> ForcedSecurity | None:
    """The group from ``group_range`` up that forces its Security on what is below it."""
    forcing = forcing_range(group_range)
    if forcing is None or forcing.security_mode is None:
        return None
    return ForcedSecurity(forcing.id, forcing.name, forcing.security_mode)


def _written_from(group_range: GroupRange | None) -> WrittenByAnotherProgramFrom | None:
    """The group from ``group_range`` up, the outermost first, that marks what is below it as
    written by another program."""
    found: GroupRange | None = None
    while group_range is not None:
        if group_range.written_by_another_program:
            found = group_range
        group_range = group_range.parent
    if found is None:
        return None
    return WrittenByAnotherProgramFrom(found.id, found.name)


def _listed_group_addresses(listed: str) -> list[int]:
    """The raw group addresses in an ``AdditionalGroupAddresses`` list, in address order."""
    addresses: set[int] = set()
    for raw in listed.split(","):
        try:
            value = int(raw)
        except ValueError:  # hand-edited project data must not break a download
            continue
        if 0 <= value <= 0xFFFF:
            addresses.add(value)
    return sorted(addresses)


def line_views(
    installation: Installation, line_names: Mapping[int, str] | None = None
) -> list[LineView]:
    """The installation's lines as the medium rules see them; a line without a name of its own
    is called as ``line_names`` (by line id) shows it."""
    names = line_names or {}
    return [
        LineView(
            id=line.id,
            area=area.address,
            address=line.address,
            name=line.name or names.get(line.id, ""),
            segments=tuple(
                SegmentView(
                    id=s.id,
                    number=s.number,
                    medium=s.medium_type,
                    name=s.name,
                    domain_address=s.domain_address,
                    devices=tuple((d.id, d.address) for d in s.devices),
                )
                for s in sorted(line.segments, key=lambda s: (s.number, s.id))
            ),
        )
        for area in installation.areas
        for line in area.lines
        if line.segments
    ]


def _new_line_medium(
    session: Session, area_id: int, address: int
) -> tuple[str, int | None]:
    """The medium and domain address of a new line ``address`` in the area ``area_id``: a
    backbone gets TP, a main line the backbone's medium, any other line its area main line's
    medium and domain address; TP when there is none of them."""
    area = session.get(Area, area_id)
    if area is None or (area.address == 0 and address == 0):
        return MEDIUM_TP, None
    if address == 0:
        source = next(
            (
                ln
                for a in area.installation.areas
                if a.address == 0
                for ln in a.lines
                if ln.address == 0 and ln.segments
            ),
            None,
        )
        return (
            (_main_segment(source).medium_type, None) if source else (MEDIUM_TP, None)
        )
    main = next((ln for ln in area.lines if ln.address == 0 and ln.segments), None)
    if main is None:
        return MEDIUM_TP, None
    segment = _main_segment(main)
    return segment.medium_type, segment.domain_address


# A device's coupler data and name for the coupler rules, by its id and hardware program; None
# for a device that is no coupler.
CouplerOf = Callable[[int, str | None], "tuple[CouplerDevice, str] | None"]


def _address_change_events(
    devices: Iterable[Device], couplers: Collection[int] = ()
) -> list[Event]:
    """What a change of their individual addresses takes from the downloaded state of
    ``devices``: the address, of a coupler (``couplers``: the devices that are couplers but no
    segment couplers) also its group communication, and of a device with additional addresses
    its medium configuration."""
    events: list[Event] = []
    for device in devices:
        address = device.individual_address_loaded
        # Also where they are not loaded yet: a download may come before the change is undone
        # (the step itself keeps that of the address).
        communication = device.id in couplers
        medium = bool(device.additional_addresses)
        if address or communication or medium:
            events.append(
                SetDeviceCommissioning(
                    device_id=device.id,
                    individual_address_loaded=False if address else None,
                    communication_part_loaded=False if communication else None,
                    medium_config_loaded=False if medium else None,
                )
            )
    return events


def _moved_line_domain(
    medium: str, target_main: SegmentView | None, used: set[int]
) -> int | None:
    """The domain address of the main segment of a line moved into an area: none on TP or IP,
    the one of the area's main line when it has the same medium, else a new one."""
    if medium in (MEDIUM_TP, MEDIUM_IP):
        return None
    if target_main is not None and target_main.medium == medium:
        return target_main.domain_address
    return new_domain_address(medium, used)


def _check_group_address(address: int) -> None:
    if not is_group_address(address):
        raise ValueError(f"group address {address} is not between 1 and 65535")


def _free_number(used: set[int], count: int, wanted: int | None) -> int | None:
    """``wanted`` when it is one of ``0..count-1`` and not ``used``, without one the lowest such
    number not used; None when there is none."""
    if wanted is not None:
        return wanted if 0 <= wanted < count and wanted not in used else None
    return next((n for n in range(count) if n not in used), None)


def _main_segment(line: Line) -> Segment:
    """A line's main segment: its lowest numbered one."""
    return min(line.segments, key=lambda s: (s.number, s.id))


_SPACE_SORT_TRANSLATION = str.maketrans(
    {
        char: base
        for base, letters in {
            "a": "àáâãäåāăą",
            "ae": "æ",
            "c": "çćĉċč",
            "d": "ðďđ",
            "e": "èéêëēĕėęě",
            "g": "ĝğġģ",
            "h": "ĥħ",
            "i": "ìíîïĩīĭįıİ",
            "ij": "ĳ",
            "j": "ĵ",
            "k": "ķ",
            "l": "ĺļľŀł",
            "n": "ñńņňŋ",
            "o": "òóôõöøōŏő",
            "oe": "œ",
            "r": "ŕŗř",
            "s": "śŝşšș",
            "t": "ţťŧț",
            "th": "þ",
            "u": "ùúûüũūŭůűų",
            "w": "ŵ",
            "y": "ýÿŷ",
            "z": "źżž",
        }.items()
        for char in letters + letters.upper()
    }
)


def _space_order(
    name: str, order: int, space_id: int
) -> tuple[tuple[str | int, ...], int, int]:
    name = (
        unicodedata.normalize("NFC", name).translate(_SPACE_SORT_TRANSLATION).casefold()
    )
    parts = tuple(
        int(part) if part.isdecimal() else part for part in re.split(r"(\d+)", name)
    )
    return parts, order, space_id


class _PlacedDevice(NamedTuple):
    """A device as the Buildings view lists it."""

    space_id: int | None
    # In the order of the individual addresses, devices without one (or on no line) last by id.
    order: tuple[int, int, int, int, int]
    info: SpaceDeviceInfo


def _take_legacy_password(session: Session) -> str | None:
    """The password an earlier build kept in the clear in ``projects.password``, removed from the
    file together with the history steps that recorded it."""
    columns = {row[1] for row in session.execute(text("PRAGMA table_info(projects)"))}
    if "password" not in columns:
        return None
    password = session.execute(text("SELECT password FROM projects")).scalar()
    if password is None:
        return None
    session.execute(text("UPDATE projects SET password = NULL"))
    session.execute(text("DELETE FROM events WHERE type = 'SetProjectPassword'"))
    session.commit()
    return str(password) or None


def _p2p_links(xml: str) -> list[tuple[str | None, list[tuple[str, list[str]]]]]:
    """Each ``<P2PLink>`` as ``(key, [(device id, security role ids)])`` from a stored
    ``<P2PLinks>`` string. Both endpoint kinds (``DeviceEndpoint``, ``BusInterfaceEndpoint``) name
    their device by ``@DeviceRefId``; a device endpoint lists the roles its device is given on the
    other end (``@SecurityRoles``)."""
    if not xml:
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    links: list[tuple[str | None, list[tuple[str, list[str]]]]] = []
    for link in root.iter("P2PLink"):
        endpoints = [
            (ref, (endpoint.get("SecurityRoles") or "").split())
            for endpoint in link
            if (ref := endpoint.get("DeviceRefId"))
        ]
        links.append((link.get("Key"), endpoints))
    return links


# A point-to-point link: its key and its endpoints, each with the device (None: not in the
# project) and the security roles it lists.
_P2PLink = tuple[bytes, list[tuple[Device | None, list[str]]]]


def _p2p_partners(
    links: Iterable[_P2PLink], device_id: int, role_masks: Mapping[str, int]
) -> list[tuple[int, bytes, int]]:
    """The partners of the device in ``links``, see :meth:`ProjectService.p2p_security`."""
    result: list[tuple[int, bytes, int]] = []
    for key, endpoints in links:
        if not any(d is not None and d.id == device_id for d, _ in endpoints):
            continue
        no_partner: tuple[Device | None, list[str]] = (None, [])
        partner, listed = next(
            ((d, r) for d, r in endpoints if d is not None and d.id != device_id),
            no_partner,
        )
        address = None if partner is None else _individual_address(partner)
        if address is None:
            continue
        roles = 0
        for role in listed:
            roles |= role_masks.get(role, 0)
        result.append((address, key, roles & 0xFFFF))
    return result


def _last_valid_sequence_number(device: Device) -> int:
    """The last valid Sequence Number of a sender for a receiver's Security Individual Address
    Table: one below the device's ``<Security @SequenceNumber>`` (its next Sequence Number
    Sending, as last read), else 0 (unknown, 3/5/1 6.3.8.5)."""
    value = security_attributes(device).get("SequenceNumber")
    try:
        return max(int(value) - 1, 0) if value else 0
    except ValueError:
        return 0


def _individual_address(device: Device) -> int | None:
    """The device's individual address (raw); None for one without an address or line."""
    if device.address is None or device.segment is None:
        return None
    line = device.segment.line
    return (line.area.address << 12) | (line.address << 8) | device.address


def _carry_last_puid(target: Session, current: Session) -> None:
    """Take every ``Puid`` given in the project ``current`` as given in ``target`` too: what got one
    since the backup keeps it for itself. The project's own number covers each one given here; the
    rows with a ``Puid`` are not read, as a damaged table would fail this."""
    given = current.scalar(select(Project.last_used_puid))
    if given:
        raise_last_used(target.connection(), given)


def _cipher_of(
    session: Session, password: str | None, other: _Open
) -> ProjectCipher | None:
    """The cipher of the project in ``session``, which has ``password`` or that of the ``other``
    one; None when it is not protected."""
    salt, check = session.query(Project.password_salt, Project.password_check).one()
    if not salt:
        return None
    # The key takes a moment to derive.
    if other.cipher is not None and other.cipher.verify(check or ""):
        return other.cipher
    if not password:
        raise ProjectPasswordRequired("the project is password-protected")
    cipher = ProjectCipher.derive(password, salt)
    if not cipher.verify(check or ""):
        raise InvalidProjectPassword("wrong project password")
    return cipher


def _sequence_timestamp() -> str:
    """The current UTC time in the form of ``<Security @SequenceNumberTimestamp>``."""
    now = datetime.datetime.now(datetime.UTC)
    return f"{now:%Y-%m-%dT%H:%M:%S}.{now.microsecond:06d}0Z"


def _backbone_secured(attributes: Mapping[str, str]) -> bool | None:
    """What a download tells the devices that can secure their routing: to route with the
    installation's backbone key, or (switched off) without security. ``None``: nothing, without a
    key."""
    if attributes.get("IPRoutingBackboneSecurity") == "Off":
        return False
    return True if attributes.get("IPRoutingBackboneKey") else None


def _key(value: str | None) -> bytes | None:
    """A base64 key attribute as its 16 key bytes, or ``None`` when absent or malformed."""
    if not value:
        return None
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    return key if len(key) == 16 else None


NOT_ENOUGH_ADDITIONAL_ADDRESSES = (
    "The line does not provide enough addresses for all necessary additional addresses."
)


class IndividualAddressInUseError(ValueError):
    """The individual address is another device's on the line, or one of its additional ones."""


class AdditionalAddressError(ValueError):
    """An additional individual address that cannot be set or assigned. ``kind`` says why:
    :attr:`NOT_ENOUGH` (the line has too few free device numbers), :attr:`INVALID` (not a device
    number from 1 to 255), :attr:`OTHER_LINE` (outside the device's line, ``address`` is that
    line ``a.l``), :attr:`IN_USE` (a device or another additional address of the line has it,
    ``address`` is the ``a.l.d`` concerned) or :attr:`NO_LINE` (the device is on no line)."""

    NOT_ENOUGH = "not_enough"
    INVALID = "invalid"
    OTHER_LINE = "other_line"
    IN_USE = "in_use"
    NO_LINE = "no_line"

    def __init__(self, kind: str, message: str, address: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.address = address


def _device_line(device: Device) -> Line:
    """The line of the device; raises :class:`AdditionalAddressError` (``NO_LINE``) when it is
    on none."""
    if device.segment is None:
        raise AdditionalAddressError(
            AdditionalAddressError.NO_LINE, "The device is on no line."
        )
    return device.segment.line


def _empty_additional_entry() -> dict[str, Any]:
    return {"address": None, "name": "", "description": "", "comment": ""}


def _fill_additional_entries(entries: list[dict[str, Any]], used: set[int]) -> None:
    """Give each entry without an address the highest free device number of the line, counting
    down from 255 and skipping ``used``. Raises :class:`AdditionalAddressError` when the line has
    too few free numbers (the entries are left unchanged then)."""
    missing = [entry for entry in entries if entry.get("address") is None]
    if not missing:
        return
    free = [number for number in range(255, 0, -1) if number not in used]
    if len(free) < len(missing):
        raise AdditionalAddressError(
            AdditionalAddressError.NOT_ENOUGH, NOT_ENOUGH_ADDITIONAL_ADDRESSES
        )
    for entry, number in zip(missing, free, strict=False):
        entry["address"] = number


class GroupAddressInUseError(ValueError):
    """A group address to create is in use: ``address`` as the project prints it, and the id and
    name of the group address that has it."""

    def __init__(self, address: str, group_address_id: int, name: str) -> None:
        super().__init__(
            f"group address {address} is already in use by {name!r} (id {group_address_id})"
        )
        self.address = address
        self.group_address_id = group_address_id
        self.name = name


class GroupMoveRefusal(StrEnum):
    """Why a group address or a group cannot go to another place or get another number."""

    NO_FREE_ADDRESS = "no_free_address"
    NO_FREE_GROUP = "no_free_group"
    NO_ROOM = "no_room"
    INTO_ITSELF = "into_itself"
    # Another group beside it has the number.
    NUMBER_IN_USE = "number_in_use"
    # A group address outside the group has the address one of its own would get.
    ADDRESS_TAKEN = "address_taken"
    HOLDS_NO_ADDRESSES = "holds_no_addresses"


class GroupMoveError(ValueError):
    """A group address or a group cannot be moved or renumbered: ``reason`` tells why,
    ``address`` the group number in use as the project prints it (``NUMBER_IN_USE``)."""

    def __init__(
        self, reason: GroupMoveRefusal, message: str, address: str = ""
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.address = address


_UNSECURED_ASSIGNMENT = (
    "a secured group address can only be assigned to a secured bus interface of a device "
    "commissioned securely"
)


class GroupAddressSecurityError(ValueError):
    """A link or Security mode would put a device that is not commissioned securely on a
    secured group address, or a group object that requires security on one in the clear.
    ``mode`` is the refused Security mode ("On" or "Off"), ``by_group`` whether a group forces it
    on the address; ``group_address_id`` and ``device_id`` are the (first) group address and
    device it is refused for, where known. ``bus_interface``: not a link of the device is the
    reason but the assignment to one of its bus interfaces (a tunnel)."""

    def __init__(
        self,
        message: str,
        *,
        mode: str = "On",
        by_group: bool = False,
        group_address_id: int | None = None,
        device_id: int | None = None,
        bus_interface: bool = False,
    ):
        super().__init__(message)
        self.mode = mode
        self.by_group = by_group
        self.group_address_id = group_address_id
        self.device_id = device_id
        self.bus_interface = bus_interface


class ReservedGroupAddressError(ValueError):
    """A group cannot get the number 0: its group address ``address`` would become the reserved
    address ``reserved`` (both as the project prints them)."""

    def __init__(self, address: str, reserved: str) -> None:
        super().__init__(
            f"group address {address} would become {reserved}, which is reserved"
        )
        self.address = address
        self.reserved = reserved


def _hardware_of(blob: bytes | None) -> dict[str, bytes]:
    """The ``Hardware.xml`` files of a stored product data ZIP (the application programs stay
    packed)."""
    if not blob:
        return {}
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return {
            name: zf.read(name)
            for name in zf.namelist()
            if name.endswith("/Hardware.xml")
        }


def _with_master(blob: bytes, master: bytes) -> bytes:
    """A stored product data ZIP with ``knx_master.xml`` added, as a product archive. Appended, so the
    other members are not packed again; with a fixed date, so the same data gives the same bytes."""
    buffer = io.BytesIO(blob)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as zf:
        if "knx_master.xml" not in zf.namelist():
            info = zipfile.ZipInfo("knx_master.xml", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, master)
    return buffer.getvalue()


class ProjectService:
    def __init__(self) -> None:
        self._projects: dict[str, _Open] = {}
        # The names of the main and middle groups made for a new group address (asked for each
        # time, so they can follow the interface language).
        self.range_names: Callable[[], RangeNames] = RangeNames
        # The message of a change that cannot be written to the project file (also asked for each
        # time).
        self.write_error_text: Callable[[WriteProblem, Path], str] = write_error_text

    # --- lifecycle --------------------------------------------------------

    def create(
        self,
        path: Path | str,
        project_id: str | None = None,
        *,
        name: str = "New project",
        group_address_style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
        building_name: str | None = None,
    ) -> str:
        # Project IDs are "P-" + 4 hex digits (spec Project Scheme §4.2.3, e.g. "P-02D7").
        pid = project_id or f"P-{uuid4().hex[:4].upper()}"
        engine = make_engine(url_for(Path(path)))
        session = Session(engine)
        try:
            # The default building is named after the project file when none is given.
            seed_new_project(
                session,
                pid,
                name,
                group_address_style,
                building_name if building_name is not None else Path(path).stem,
            )
        except Exception:
            # Left open, the file could not be deleted on Windows.
            session.close()
            engine.dispose()
            raise
        self._register(pid, engine, session)
        return pid

    def open(
        self,
        path: Path | str,
        password: str | None = None,
        *,
        copy_of: Path | str | None = None,
    ) -> str:
        """Open the project at ``path``. A password-protected project needs its ``password``:
        :class:`ProjectPasswordRequired` without one, :class:`InvalidProjectPassword` for a wrong
        one. The password is ignored for an unprotected project. A missing or empty file raises
        :class:`FileNotFoundError` and is left as it is, never made into an empty project.
        ``copy_of``: the file the user knows, named in these errors when ``path`` is a copy of
        it."""
        named = copy_of or path
        if not Path(path).is_file() or Path(path).stat().st_size == 0:
            raise FileNotFoundError(f"{named} is missing or empty, not a project")
        engine = make_engine(url_for(Path(path)))
        session = Session(engine)
        try:
            legacy = _take_legacy_password(session)
            project = session.query(Project).first()
            if project is None:
                raise ValueError(f"{named} is not a project (no project row)")
            cipher: ProjectCipher | None = None
            if project.password_salt:
                if not password:
                    raise ProjectPasswordRequired("the project is password-protected")
                cipher = ProjectCipher.derive(password, project.password_salt)
                if not cipher.verify(project.password_check or ""):
                    raise InvalidProjectPassword("wrong project password")
                try:
                    if seal_left_in_the_clear(session, cipher):
                        session.commit()
                except (OperationalError, JSONDecodeError) as exc:
                    # A write-protected, locked or damaged file: it opens as it is.
                    session.rollback()
                    logger.warning(
                        "secrets left in the clear were not encrypted: %s",
                        type(exc).__name__,
                    )
        except Exception:
            session.close()
            engine.dispose()
            raise
        self._register(
            project.id, engine, session, cipher, password if cipher else None
        )
        if legacy and cipher is None:
            # A project of an earlier build kept its password in the clear: protect it with it.
            self._store_password(project.id, legacy, stamp=False)
        return project.id

    def close(self, project_id: str) -> None:
        state = self._projects.pop(project_id)
        state.session.close()
        state.engine.dispose()

    def connection(self, project_id: str) -> Connection:
        """The connection of the open project, to read it with. It still reads the project when its
        file was moved or deleted, or another one is in its place."""
        return self._state(project_id).session.connection()

    def copy_to(self, project_id: str, dest: Path) -> None:
        """Write the project as it is now to the new file ``dest``, also when its own file was
        moved or deleted meanwhile: the open connection still reads it. Raises
        ``sqlite3.Error`` when ``dest`` cannot be written, or while another program has the
        project's file locked."""
        source = self.connection(project_id).connection.driver_connection
        assert isinstance(source, sqlite3.Connection)
        with (
            contextlib.closing(sqlite3.connect(dest)) as target,
            # A backup waits for a locked file without end, a query only for a few seconds. Kept
            # open, it holds the file readable for the backup.
            contextlib.closing(
                source.execute("SELECT 1 FROM sqlite_master")
            ) as reading,
        ):
            reading.fetchone()
            source.backup(target)

    def carry_loaded_state(
        self, project_id: str, restored: Path, password: str | None = None
    ) -> Carried:
        """Take what the devices hold from the open project over into the project file
        ``restored``, a backup that is to replace it and is not open: what was loaded since the
        backup was made counts there as not loaded (see :mod:`.carry_loaded`), and the KNX Secure
        keys and serial numbers of the devices are kept (see :mod:`.carry_keys`). ``password`` is
        that of ``restored``, needed when it is not the open project's. The open project is only
        read."""
        with self._restoring(project_id, restored, password) as (target, current, two):
            backup, now = Knowledge(target), Knowledge(current)
            now.tell_apart(backup)
            carried = carry_loaded(target, current, backup, now)
            lost, protected = carry_keys(target, current, backup, now, *two)
            _carry_last_puid(target, current)
            # A download that ran when the backup was made: the open project knows how it ended.
            if inspect(target.connection()).has_table(_RUNNING_DOWNLOADS.name):
                target.execute(delete(RunningDownload))
            target.commit()
        return replace(carried, lost_keys=tuple(lost), protected=protected)

    def carry_keys_only(
        self, project_id: str, restored: Path, password: str | None = None
    ) -> Carried:
        """What :meth:`carry_loaded_state` does for the KNX Secure keys and serial numbers and for
        the last ``Puid`` given, for an open project that is damaged: it reads less of it. What was
        loaded or unloaded since the backup was made is not known in ``restored`` then."""
        with self._restoring(project_id, restored, password) as (target, current, two):
            backup, now = Knowledge(target), Knowledge(current, noted=False)
            now.tell_apart(backup)
            lost, protected = carry_keys(target, current, backup, now, *two)
            _carry_last_puid(target, current)
            target.commit()
        return Carried({}, frozenset(), tuple(lost), protected)

    def keys_lost_by(
        self, project_id: str, restored: Path, password: str | None = None
    ) -> tuple[LostKey, ...]:
        """The devices of the open project whose KNX Secure key would be lost with
        :meth:`carry_loaded_state`, as ``restored`` does not have the device, and the scanned
        certificates that would be. Nothing is changed."""
        self._state(project_id).store.require_same_password()
        stored = Device.extra_subtrees.cast(String)
        with_key = or_(*(stored.contains(name) for name in KEY_NAMES))
        steps = EventModel.data.cast(String)
        # Also of a device that was removed.
        in_step = or_(*(steps.contains(name) for name in KEY_NAMES))
        session = self._state(project_id).session
        subtrees = session.query(Project).one().info_subtrees or {}
        if not (
            session.query(Device.id).filter(with_key).first()
            or session.query(EventModel.id).filter(in_step).first()
            or "FDSK=" in (subtrees.get("DeviceCertificates") or "")
        ):
            return ()
        with self._restoring(project_id, restored, password) as (target, current, two):
            backup, now = Knowledge(target), Knowledge(current, noted=False)
            now.tell_apart(backup)
            return tuple(carry_keys(target, current, backup, now, *two)[0])

    def stored_devices(
        self, project_id: str, stored: Path, password: str | None = None
    ) -> list[StoredDeviceInfo]:
        """The devices in the project file ``stored``, a copy of a backup of the open project that
        is not open, in the order of their addresses. ``password`` is that of ``stored``, needed
        when it is not the open project's. Nothing is changed."""
        with self._restoring(project_id, stored, password) as (target, current, _two):
            return stored_devices(target, current)

    def stored_device(
        self,
        project_id: str,
        stored: Path,
        device_id: int,
        password: str | None = None,
    ) -> StoredDevice:
        """The device ``device_id`` of ``stored`` (see :meth:`stored_devices`) with its settings.
        One the open project has no more comes with the KNX Secure keys and the serial number the
        two projects know of it (see :mod:`.carry_keys`), sealed for the open project; without
        them when that has no password. Raises ``KeyError`` for an unknown device. Nothing is
        changed."""
        with self._restoring(project_id, stored, password) as (target, current, two):
            found = read_device(target, current, device_id)
            if found.info.open_id is not None:
                return found
            backup, now = Knowledge(target), Knowledge(current, noted=False)
            now.tell_apart(backup)
            carry_keys(target, current, backup, now, *two)
            theirs, mine = two
            if mine is not None and theirs is not None and theirs is not mine:
                recrypt(target, theirs, mine)
            target.flush()
            target.expire_all()
            found = read_device(target, current, device_id)
            if mine is not None or theirs is None:
                return found
            # Secrets are stored with the project password only.
            secured = any(
                "enc1:" in found.subtrees.get(name, "") for name in SECURITY_SUBTREES
            )
            return replace(
                found,
                subtrees=found.without_identity().subtrees,
                secured_without_password=secured,
            )

    def device_number_free(self, project_id: str, segment_id: int, number: int) -> bool:
        """Whether no device on the line of the segment has the device number ``number``, also not
        as an additional address."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        return number not in self._line_numbers_in_use(state, segment.line_id)

    def add_stored_device(
        self, project_id: str, stored: StoredDevice, address: int | None
    ) -> int:
        """Add ``stored``, a device the project has no more, again: at its place, with the device
        number ``address`` (None: without one), its texts, additional addresses, IP settings, KNX
        Secure data and serial number. An additional address that is in use by now is left empty.
        Its parameters, group objects and links come with :meth:`restore_device_settings`. Several
        undo steps. Nothing counts as loaded."""
        state = self._state(project_id)
        info = stored.info
        entries = [dict(entry) for entry in stored.additional_addresses]
        if stored.segment_id is None:
            address = None
            used = set(range(256))
        else:
            if address is not None:
                self._check_unique_address(state, stored.segment_id, address)
            segment = state.session.get(Segment, stored.segment_id)
            if segment is None:
                raise KeyError(f"No segment with id {stored.segment_id}")
            used = self._line_numbers_in_use(state, segment.line_id)
            if address is not None:
                used.add(address)
        for entry in entries:
            if entry["address"] in used:
                entry["address"] = None
        event = AddDevice(
            segment_id=stored.segment_id,
            address=address,
            name=info.name,
            product_ref_id=info.product["product_ref_id"],
            hardware2program_ref_id=info.hardware2program_ref_id,
            application_program_ref_id=info.application_program_ref_id,
            module_instances=[list(row) for row in stored.module_instances],
            product_name=info.product["product_name"],
            hardware_name=info.product["hardware_name"],
            order_number=info.product["order_number"],
            manufacturer_name=info.product["manufacturer_name"],
            additional_addresses=entries,
            space_id=stored.space_id,
            # Not what else is kept as it was imported: an undo would lose it.
            security={
                name: xml
                for name, xml in stored.subtrees.items()
                if name in (*SECURITY_SUBTREES, "ChannelInstances")
            },
        )
        state.store.append(event)
        assert event.device_id is not None
        fields: dict[str, Any] = dict(stored.texts)
        if stored.attributes:
            fields["extra_attributes"] = dict(stored.attributes)
        if stored.ip_config:
            fields["ip_config"] = dict(stored.ip_config)
        self.set_fields(project_id, [["device", event.device_id, fields]])
        if stored.serial_number:
            self.set_device_commissioning(
                project_id, event.device_id, serial_number=stored.serial_number
            )
        for trade_id, order in stored.trades:
            self.add_trade_device(project_id, trade_id, event.device_id, order=order)
        return event.device_id

    def restore_device_settings(
        self,
        project_id: str,
        device_id: int,
        stored: StoredDevice,
        *,
        plugin: bool = False,
        bus_interfaces: Mapping[str, str] | None = None,
    ) -> None:
        """Give a device the settings of ``stored``, the same one in another state of the project:
        its application, parameters, the settings of its group objects, the data of configuration
        plug-ins, its name and description. What is the same already stays as it is, and only a
        part something changed in counts as not loaded. ``plugin``: a download compiles the
        plug-in data, so the whole application does when that differs. The individual address, the
        KNX Secure data, the serial number and the IP settings of the device stay. ``bus_interfaces``
        as in :meth:`change_device_application`. The links are restored by
        :meth:`restore_device_links`. Several undo steps."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        info = stored.info
        program = info.hardware2program_ref_id, info.application_program_ref_id or ""
        if program[0] is not None and program != (
            device.hardware2program_ref_id,
            device.application_program_ref_id or "",
        ):
            self.change_device_application(
                project_id,
                device_id,
                hardware2program_ref_id=program[0],
                new_app_id=program[1],
                com_objects=[],
                bus_interfaces=bus_interfaces,
            )
        fields = {
            name: value
            for name, value in info.product.items()
            if (getattr(device, name) or "") != value
        }
        if fields:
            assert fields.keys() <= set(PRODUCT_FIELDS)
            self.set_fields(project_id, [["device", device_id, fields]])
        own = [(p.ref_id, p.value) for p in device.parameters]
        if sorted(own) != sorted(stored.parameters):
            self.reset_device_parameters(project_id, device_id, stored.parameters)
        present = {mi.instance_id for mi in device.module_instances}
        wanted = {instance_id for instance_id, _ref in stored.module_instances}
        new = [list(row) for row in stored.module_instances if row[0] not in present]
        # What an import captured stays, see the event.
        gone = [
            mi.instance_id
            for mi in device.module_instances
            if mi.instance_id not in wanted and not mi.arguments and not mi.repeat_index
        ]
        if new or gone:
            state.store.append(
                SyncDeviceModuleInstances(
                    device_id=device_id, instances=new, remove=gone
                )
            )
        self._restore_objects(project_id, device, stored)
        if self._restore_plugin_data(state, device, stored):
            parts = ["parameters_loaded"]
            if plugin:
                parts += ["application_program_loaded", "communication_part_loaded"]
            loaded = {part: False for part in parts if getattr(device, part)}
            if loaded:
                self.set_fields(project_id, [["device", device_id, loaded]])
        if device.group_object_tree != stored.group_object_tree:
            tree = {"group_object_tree": stored.group_object_tree}
            self.set_fields(project_id, [["device", device_id, tree]])
        if device.name != info.name:
            self.set_device_name(project_id, device_id, info.name)
        if device.description != info.description:
            self.set_device_description(project_id, device_id, info.description)

    def _restore_objects(
        self, project_id: str, device: Device, stored: StoredDevice
    ) -> None:
        """Give the device the group objects of ``stored`` with their settings. One that it has
        already keeps its links."""
        wanted = {co.key: co for co in stored.objects}
        own = {object_key(co) for co in device.com_objects}
        if own != wanted.keys():
            sample = next(iter(wanted or own))
            self.sync_device_com_objects(
                project_id,
                device.id,
                [(key, co.channel_id) for key, co in wanted.items()],
                app_program_id="_".join(sample.split("_")[:2]),
            )
        flags: list[tuple[int, str, bool | None, str]] = []
        rows: list[list[Any]] = []
        store = self._state(project_id).store
        for row in list(device.com_objects):
            co = wanted[object_key(row)]
            for flag in COM_OBJECT_FLAGS:
                override = co.flags[f"{flag}_override"]
                if getattr(row, f"{flag}_override") != override:
                    flags.append((row.id, flag, override, ""))
            if row.priority != co.priority:
                store.append(
                    SetComObjectPriority(com_object_id=row.id, priority=co.priority)
                )
        self.set_com_object_flags(project_id, flags)
        for row in list(device.com_objects):
            co = wanted[object_key(row)]
            # The step for a flag also sets the value the product gives it.
            fields = {
                "ref_id": co.ref_id,
                "instance_ref_id": co.instance_ref_id,
                "channel_id": co.channel_id,
                **co.flags,
                **co.texts,
            }
            changed = {k: v for k, v in fields.items() if getattr(row, k) != v}
            if changed:
                rows.append(["com_object", row.id, changed])
        self.set_fields(project_id, rows)

    @staticmethod
    def _restore_plugin_data(
        state: _Open, device: Device, stored: StoredDevice
    ) -> bool:
        """Give the device the plug-in data of ``stored`` in place of its own; whether that
        changed anything."""
        from .events import SetDeviceAddinData

        entries = {row[0]: BinaryDataEntry(*row) for row in stored.binary_data}
        present = {row.name: BinaryDataEntry.of(row) for row in device.binary_data}
        events: list[Event] = [
            RemoveDeviceBinaryData(device_id=device.id, name=name)
            for name in present
            if name not in entries
        ]
        events += [
            UpsertDeviceBinaryData(
                device_id=device.id,
                name=name,
                data=entry.data,
                ref_id=entry.ref_id,
                do_not_copy=entry.do_not_copy,
            )
            for name, entry in entries.items()
            if present.get(name) != entry
        ]
        addins = {(a, s): (data, xml) for a, s, data, xml in stored.addin_data}
        own = {
            (a.app_id, a.suffix): (bytes(a.data), a.metadata_xml)
            for a in device.addin_data
        }
        for app_id in sorted({app for app, _suffix in (*addins, *own)}):
            suffixes = {
                suffix
                for app, suffix in (*addins, *own)
                if app == app_id and addins.get((app, suffix)) != own.get((app, suffix))
            }
            kept = {s: addins[app_id, s] for s in suffixes if (app_id, s) in addins}
            if suffixes:
                events.append(
                    SetDeviceAddinData(
                        device.id,
                        app_id,
                        {
                            suffix: base64.b64encode(kept[suffix][0]).decode("ascii")
                            if suffix in kept
                            else None
                            for suffix in sorted(suffixes)
                        },
                        metadata={suffix: xml for suffix, (_, xml) in kept.items()},
                    )
                )
        if events:
            state.store.append(CompositeEvent(events=events))
        return bool(events)

    def restore_device_links(
        self, project_id: str, device_id: int, stored: StoredDevice
    ) -> list[tuple[str, int]]:
        """Give the group objects of a device the links they have in ``stored``, in place of their
        own, to the group addresses with the same numbers. Returns the links left out, as the key
        of the group object (see :func:`.device_restore.object_key`) and the number of the group
        address: the project has it no more, or it is secured and the device is not commissioned
        securely. Several undo steps."""
        state = self._state(project_id)
        session = state.session
        device = self._require_device(state, device_id)
        numbers = stored.groups
        groups = {
            ga.address: ga
            for ids in portions(numbers)
            for ga in session.query(GroupAddress).filter(GroupAddress.address.in_(ids))
        }
        objects = {object_key(co): co for co in device.com_objects}
        left_out: list[tuple[str, int]] = []
        add: list[tuple[int, int, bool]] = []
        added: list[tuple[str, int]] = []
        wanted: dict[int, dict[int, bool]] = {}
        acknowledged: dict[tuple[int, int], bool] = {}
        for co in stored.objects:
            row = objects[co.key]
            links = wanted.setdefault(row.id, {})
            linked = {link.group_address_id for link in row.links}
            for link in co.links:
                ga = groups.get(link.address)
                if ga is None:
                    left_out.append((co.key, link.address))
                    continue
                links[ga.id] = link.sending
                acknowledged[row.id, ga.id] = link.acknowledged and not ga.central
                if ga.id not in linked:
                    add.append((row.id, ga.id, False))
                    added.append((co.key, link.address))
        made = self.link_com_objects(project_id, add) if add else []
        left_out += [
            link for link, made_id in zip(added, made, strict=True) if made_id is None
        ]
        remove: set[int] = set()
        senders: list[int] = []
        for row in device.com_objects:
            for link in row.links:
                sending = wanted.get(row.id, {}).get(link.group_address_id)
                if sending is None:
                    remove.add(link.id)
                elif sending and not link.is_sending:
                    senders.append(link.id)
        for link_id in senders:
            self.set_com_object_sending(project_id, link_id)
        if remove:
            self._append_keeping_senders(
                state,
                [UnlinkComObject(target_id=link_id) for link_id in sorted(remove)],
                remove,
            )
        for row in list(device.com_objects):
            for link in list(row.links):
                key = row.id, link.group_address_id
                self.set_com_object_acknowledgement(
                    project_id, *key, acknowledged.get(key, False)
                )
        return left_out

    def devices_intact(self, project_id: str) -> bool:
        """Whether SQLite finds the table of the devices intact in the open project's file. When it
        is damaged, a query can return fewer devices without an error."""
        rows = self.connection(project_id).exec_driver_sql(
            f"PRAGMA integrity_check({Device.__tablename__})"
        )
        return [row[0] for row in rows] == ["ok"]

    @contextlib.contextmanager
    def _restoring(
        self, project_id: str, restored: Path, password: str | None
    ) -> Generator[
        tuple[Session, Session, tuple[ProjectCipher | None, ProjectCipher | None]]
    ]:
        """The project file ``restored`` and the open project, each to be read on its own, with
        their ciphers. What is not committed is dropped."""
        if not restored.is_file() or restored.stat().st_size == 0:
            raise FileNotFoundError(f"{restored} is missing or empty, not a project")
        state = self._state(project_id)
        # Else its keys could not be read any more, nor those sealed here.
        state.store.require_same_password()
        engine = make_engine(url_for(restored))
        try:
            with (
                Session(engine) as target,
                # Through the open connection: another file can be at the project's path now.
                # Closing it leaves the connection as it is.
                Session(state.session.connection()) as current,
            ):
                yield (
                    target,
                    current,
                    (_cipher_of(target, password, state), state.cipher),
                )
        finally:
            engine.dispose()

    def file_in_place(self, project_id: str) -> bool:
        """Whether the open project's file is still at its path: not renamed, moved or deleted,
        and no other file is there instead."""
        state = self._state(project_id)
        return _file_id(self._path(state)) == state.file_id

    def highest_removed_address(self, project_id: str) -> int:
        """The highest id of a group address removed since the project was opened (0: none was):
        no new one gets it."""
        return self._state(project_id).store.highest_removed_address

    def keep_removed_addresses(self, project_id: str, highest: int) -> None:
        """Give no new group address an id up to ``highest`` either: what was copied before the
        project was opened from its new file still remembers those."""
        store = self._state(project_id).store
        store.highest_removed_address = max(store.highest_removed_address, highest)

    def list(self) -> list[str]:
        return list(self._projects)

    # --- commands (one public method each) --------------------------------

    def add_installation(self, project_id: str, name: str) -> int:
        state = self._state(project_id)
        highest = state.session.query(func.max(Installation.index)).scalar()
        index = highest + 1 if highest is not None else 0
        state.store.append(AddInstallation(index=index, name=name))
        return index

    def create_area(
        self,
        project_id: str,
        installation: int,
        address: int,
        name: str,
        *,
        medium_type: str | None = None,
    ) -> int:
        """Add the area ``address``; with ``medium_type`` also its main line (``x.0``) of that
        medium, in the same undo step. Raises ``ValueError`` for an address in use or not from
        0 to 15, ``MediumError`` for a medium the rules refuse (nothing is added then)."""
        check_topology_number("area", address)
        state = self._state(project_id)
        inst = self._installation(state, installation)
        clash = (
            state.session.query(Area)
            .filter_by(installation_id=inst.id, address=address)
            .first()
        )
        if clash is not None:
            raise ValueError(
                f"Area address {address} already used in this installation by area {clash.id}"
            )
        if medium_type is not None:
            self.check_new_line(project_id, installation, address, 0, medium_type)
        start = state.store.cursor
        event = CreateArea(
            installation_id=inst.id,
            address=address,
            name=name,
        )
        state.store.append(event)
        assert event.area_id is not None
        if medium_type is not None:
            self.create_line(project_id, event.area_id, 0, "", medium_type=medium_type)
            state.store.group_since(start)
        return event.area_id

    def create_line(
        self,
        project_id: str,
        area_id: int,
        address: int,
        name: str,
        *,
        medium_type: str | None = None,
    ) -> int:
        """Add the line ``address`` to an area, of ``medium_type`` (by default the medium a new
        line there gets, see :func:`_new_line_medium`), in one undo step. Raises ``ValueError``
        for an address in use or not from 0 to 15, ``MediumError`` for a medium the rules
        refuse, ``KeyError`` for an unknown area."""
        check_topology_number("line", address)
        state = self._state(project_id)
        area = state.session.get(Area, area_id)
        if area is None:
            raise KeyError(f"No area with id {area_id}")
        clash = (
            state.session.query(Line)
            .filter_by(area_id=area_id, address=address)
            .first()
        )
        if clash is not None:
            raise ValueError(
                f"Line address {address} already used in this area by line {clash.id}"
            )
        medium, domain_address = _new_line_medium(state.session, area_id, address)
        if medium_type is not None and medium_type != medium:
            self.check_new_line(
                project_id, area.installation.index, area.address, address, medium_type
            )
        start = state.store.cursor
        event = CreateLine(
            area_id=area_id,
            address=address,
            name=name,
            medium_type=medium,
            domain_address=domain_address,
        )
        state.store.append(event)
        assert event.line_id is not None and event.segment_id is not None
        if medium_type is not None and medium_type != medium:
            self.set_segment_medium(project_id, event.segment_id, medium_type)
            state.store.group_since(start)
        return event.line_id

    def new_line_media(
        self, project_id: str, installation: int, area_address: int, line_address: int
    ) -> list[str]:
        """The media an empty new line ``line_address`` of the area ``area_address`` can have
        as the medium rules allow them (line 0 of an area not there yet: the main line of a new
        area), in the order lines offer them; none for a number that is not from 0 to 15."""
        allowed: list[str] = []
        if not (0 <= area_address <= 15 and 0 <= line_address <= 15):
            return allowed
        for medium in MEDIUM_NAMES:
            try:
                self.check_new_line(
                    project_id, installation, area_address, line_address, medium
                )
            except MediumError:
                continue
            allowed.append(medium)
        return allowed

    def check_new_line(
        self,
        project_id: str,
        installation: int,
        area_address: int,
        line_address: int,
        medium: str,
    ) -> None:
        """Raise a ``MediumError`` unless an empty new line (see :meth:`new_line_media`) can
        have ``medium``."""
        state = self._state(project_id)
        lines = [
            view
            for view in line_views(self._installation(state, installation))
            if (view.area, view.address) != (area_address, line_address)
        ]
        trial = LineView(
            id=-1,
            area=area_address,
            address=line_address,
            name="",
            segments=(SegmentView(id=-1, number=0, medium=MEDIUM_TP),),
        )
        check_medium_change([*lines, trial], -1, medium)

    def bus_loads(
        self, project_id: str, hardware: Mapping[str, Hardware]
    ) -> tuple[dict[int, BusLoad], dict[int, BusLoad]]:
        """The devices, the bus current they draw and the one the power supplies give, of every
        line (its main segment's) and every segment, by line id and by segment id (see
        :mod:`.bus_load`). ``hardware`` is what the catalog tells about a device's hardware program (``hardware2program_ref_id``)."""
        state = self._state(project_id)
        lines: dict[int, BusLoad] = {}
        segments: dict[int, BusLoad] = {}
        for line in state.session.query(Line).options(
            selectinload(Line.segments).selectinload(Segment.devices)
        ):
            if not line.segments:
                continue
            main = _main_segment(line)
            for segment in line.segments:
                parts = [
                    device_current(
                        hardware.get(device.hardware2program_ref_id or ""),
                        has_address=device.address is not None,
                        estimate=needs_estimate(
                            hardware.get(device.hardware2program_ref_id or ""),
                            segment.medium_type,
                            main.medium_type,
                        ),
                    )
                    for device in segment.devices
                ]
                known = (
                    hardware.get(device.hardware2program_ref_id or "")
                    for device in segment.devices
                )
                supplies = [h for h in known if h is not None and h.power_supply]
                segments[segment.id] = bus_total(parts, len(segment.devices), supplies)
            lines[line.id] = replace(
                segments[main.id],
                devices=sum(segments[s.id].devices for s in line.segments),
            )
        return lines, segments

    def check_coupler(
        self,
        project_id: str,
        segment_id: int,
        device: CouplerDevice,
        label: str,
        *,
        ip_routers: Collection[int] = (),
        moving: Collection[int] = (),
        count: int = 1,
        line_names: Mapping[int, str] | None = None,
    ) -> None:
        """Raise a ``MediumError`` unless the coupler or KNXnet/IP router ``device`` (named
        ``label``) may go to the segment (see :func:`.coupler_rules.check_coupler`). Raises
        ``KeyError`` for an unknown segment."""
        segment = self._state(project_id).session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        lines = line_views(segment.line.area.installation, line_names)
        check_coupler(
            lines,
            segment_id,
            device,
            label,
            ip_routers=ip_routers,
            moving=moving,
            count=count,
        )

    def device_bus_current(
        self, project_id: str, device_id: int, hardware: Hardware | None
    ) -> tuple[float | None, bool]:
        """A device's own bus current as its details show it (see
        :func:`.bus_load.shown_current`): its hardware's, else the estimate; None for neither.
        A device on no line is estimated as on TP. Raises ``KeyError`` for an unknown device."""
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        segment = device.segment
        if segment is None:
            estimate = needs_estimate(hardware, MEDIUM_TP, MEDIUM_TP)
        else:
            estimate = needs_estimate(
                hardware, segment.medium_type, _main_segment(segment.line).medium_type
            )
        return shown_current(hardware, estimate=estimate)

    def add_segment(
        self,
        project_id: str,
        line_id: int,
        *,
        medium_type: str | None = None,
        name: str = "",
    ) -> int:
        """Append a sub-segment to a line, numbering it after the line's existing segments. It
        gets ``medium_type``, by default the line's own when a sub-segment can have it, else TP.
        Raises ``MediumError`` when the line allows no such sub-segment or has the most segments
        a line can have, ``KeyError`` for an unknown line."""
        state = self._state(project_id)
        line = state.session.get(Line, line_id)
        if line is None:
            raise KeyError(f"No line with id {line_id}")
        if not line.segments:
            raise KeyError(f"Line {line_id} has no segment")
        main = _main_segment(line).medium_type
        default = main if main in sub_segment_media(main) else MEDIUM_TP
        if medium_type is None:
            medium_type = default
        check_new_sub_segment(main, medium_type)
        if len(line.segments) >= MAX_SEGMENTS:
            raise MediumError("too_many_segments")
        number = max(s.number for s in line.segments) + 1
        start = state.store.cursor
        event = CreateSegment(
            line_id=line_id, number=number, medium_type=default, name=name
        )
        state.store.append(event)
        assert event.segment_id is not None
        if medium_type != default:
            # Another medium as a change of it, which gives its domain address.
            self.set_segment_medium(project_id, event.segment_id, medium_type)
            state.store.group_since(start)
        return event.segment_id

    def device_segments(self, project_id: str) -> dict[int, int]:
        """Every device's segment: ``device id -> segment id`` (not the devices on no line)."""
        session = self._state(project_id).session
        return {
            device_id: segment_id
            for device_id, segment_id in session.query(Device.id, Device.segment_id)
            if segment_id is not None
        }

    def device_programs(self, project_id: str) -> dict[int, str]:
        """Every device's hardware program: ``device id -> hardware2program ref id`` (devices
        without one are left out)."""
        session = self._state(project_id).session
        return {
            device_id: program
            for device_id, program in session.query(
                Device.id, Device.hardware2program_ref_id
            ).all()
            if program
        }

    def device_placement(self, project_id: str, device_id: int) -> DevicePlacement:
        """Where a device is, and its hardware program. Raises ``KeyError`` for an unknown
        device."""
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        return DevicePlacement(
            segment_id=device.segment_id,
            line_id=device.segment.line_id if device.segment is not None else None,
            address=device.address,
            hardware2program_ref_id=device.hardware2program_ref_id,
        )

    def device_settings(self, project_id: str, device_id: int) -> DeviceSettings:
        """What is set on a device now. Raises ``KeyError`` for an unknown device."""
        session = self._state(project_id).session
        device = session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        links: dict[int, list[tuple[int, bool]]] = {}
        for object_id, address, is_sending in session.execute(
            select(
                ComObjectLink.com_object_id,
                GroupAddress.address,
                ComObjectLink.is_sending,
            )
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .where(ComObject.device_id == device_id)
        ):
            links.setdefault(object_id, []).append((address, is_sending))
        com_objects = [
            (
                com_object.ref_id,
                com_object.instance_ref_id,
                tuple(getattr(com_object, name) for name in _OBJECT_SETTINGS),
                tuple(sorted(links.get(com_object.id, ()))),
            )
            for com_object in session.scalars(
                select(ComObject).where(ComObject.device_id == device_id)
            )
        ]
        plugin_data = [
            *(
                (f"{row.app_id} {row.suffix}", row.data + row.metadata_xml.encode())
                for row in device.addin_data
            ),
            *((row.name, row.data + row.ref_id.encode()) for row in device.binary_data),
        ]
        return DeviceSettings(
            parameters=tuple(
                sorted(
                    (
                        (
                            parameter.ref_id,
                            parameter.value,
                            parameter.customized_text,
                            parameter.grant_use_by_customer,
                        )
                        for parameter in device.parameters
                    ),
                    key=repr,
                )
            ),
            com_objects=tuple(sorted(com_objects, key=repr)),
            modules=tuple(
                sorted((row.instance_id, row.ref_id) for row in device.module_instances)
            ),
            plugin_data=tuple(
                sorted(
                    (name, hashlib.sha256(data).hexdigest())
                    for name, data in plugin_data
                )
            ),
            parts=tuple(_named_parts(device.extra_subtrees or {})),
        )

    def rename_segment(self, project_id: str, segment_id: int, name: str) -> None:
        self._state(project_id).store.append(
            RenameSegment(segment_id=segment_id, name=name)
        )

    def set_domain_address(
        self, project_id: str, segment_id: int, address: int | None = None
    ) -> int:
        """Give an RF, PL or IoT segment the domain ``address``, or a new one (None: the lowest
        free PL one, a random unused RF or IoT one). The main segment of a main line takes the
        segments of its area with the same medium along (see
        :func:`.medium.domain_address_changes`); one undo step. Returns the address. Raises
        ``MediumError`` for an address the rules refuse, ``KeyError`` for an unknown
        segment."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        lines = line_views(segment.line.area.installation)
        if address is None:
            used = {
                s.domain_address
                for ln in lines
                for s in ln.segments
                if s.domain_address is not None
            }
            address = new_domain_address(segment.medium_type, used)
            if address is None:
                raise MediumError("domain_invalid")
        changes = domain_address_changes(lines, segment_id, address)
        events: list[Event] = [
            SetSegmentDomainAddress(segment_id=sid, domain_address=value)
            for sid, value in changes.items()
            if value != state.session.get(Segment, sid).domain_address  # type: ignore[union-attr]
        ]
        if events:
            state.store.append(
                events[0] if len(events) == 1 else CompositeEvent(events)
            )
        return address

    def set_segment_medium(
        self,
        project_id: str,
        segment_id: int,
        medium_type: str,
        *,
        couplers: Collection[int] = (),
        ip_routers: Collection[int] = (),
        line_names: Mapping[int, str] | None = None,
    ) -> None:
        """Change a segment's medium; the main segment's is the line's. The rules of
        :func:`.medium.check_medium_change` decide, with the devices that are couplers and
        KNXnet/IP routers (``couplers``, ``ip_routers``: device ids, from the catalog); their
        reasons call a line without a name as ``line_names`` (by line id) does. The domain
        addresses change with it (:func:`.medium.domain_addresses`), and a backbone that
        becomes IP no longer forces its security on; all in one undo step. Raises
        ``MediumError`` when the rules refuse it, ``KeyError`` for an unknown segment."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        if medium_type not in MEDIUM_NAMES:
            raise MediumError("unknown_medium", medium=medium_type)
        if segment.medium_type == medium_type:
            return
        installation = segment.line.area.installation
        lines = line_views(installation, line_names)
        check_medium_change(lines, segment_id, medium_type, couplers, ip_routers)
        domains = domain_addresses(lines, segment_id, medium_type)
        events: list[Event] = [
            SetSegmentMedium(
                segment_id=segment_id,
                medium_type=medium_type,
                domain_address=domains.pop(segment_id, None),
            ),
            *(
                SetSegmentDomainAddress(segment_id=other, domain_address=address)
                for other, address in domains.items()
            ),
        ]
        line = segment.line
        attributes = installation.extra_attributes or {}
        if (
            line.area.address == 0
            and line.address == 0
            and segment.id == _main_segment(line).id
            and medium_type == MEDIUM_IP
            and attributes.get("IPRoutingBackboneSecurity") == "On"
        ):
            events.append(
                SetInstallationAttribute(
                    installation_id=installation.id,
                    name="IPRoutingBackboneSecurity",
                    value=None,
                )
            )
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def set_line_medium(
        self,
        project_id: str,
        line_id: int,
        medium_type: str,
        *,
        couplers: Collection[int] = (),
        ip_routers: Collection[int] = (),
        line_names: Mapping[int, str] | None = None,
    ) -> None:
        """Change a line's medium: its main segment's (see :meth:`set_segment_medium`)."""
        line = self._state(project_id).session.get(Line, line_id)
        if line is None or not line.segments:
            raise KeyError(f"No line with id {line_id}")
        self.set_segment_medium(
            project_id,
            _main_segment(line).id,
            medium_type,
            couplers=couplers,
            ip_routers=ip_routers,
            line_names=line_names,
        )

    def add_device(
        self,
        project_id: str,
        segment_id: int | None,
        product_ref_id: str,
        *,
        address: int | None = None,
        name: str = "",
        addin_data: Sequence[tuple[str, str, bytes, str]] = (),
        hardware2program_ref_id: str | None = None,
        application_program_ref_id: str | None = None,
        parameters: list[tuple[str, str]] | None = None,
        com_objects: list[tuple[str, str | None]] | None = None,
        module_instances: list[tuple[str, str]] | None = None,
        product_name: str = "",
        hardware_name: str = "",
        order_number: str = "",
        manufacturer_name: str = "",
        secure_commissioning: bool = False,
        additional_addresses: int = 0,
        additional_texts: Sequence[Mapping[str, str]] = (),
        channel_instances: str = "",
        space_id: int | None = None,
    ) -> int:
        """Add a device, to the space ``space_id`` when given, on no line (and without an
        individual address) for ``segment_id`` None. ``product_ref_id`` names the catalog product; ``hardware2program_ref_id`` is
        the loaded program the application resolves through. Being ref-only, this package never
        reads the catalog, so the caller expands the application and supplies ``parameters``
        (``(ref_id, value)``), ``com_objects`` (``(ref_id, channel_id)``), ``module_instances``
        (``(instance_id, ref_id)``) and the product's display fields. ``secure_commissioning``
        activates it for a device that supports KNX Data Secure, in the same undo step (see
        :meth:`set_secure_commissioning`). ``additional_addresses`` entries (the application's
        additional individual addresses) are created with the addresses
        :meth:`assign_additional_addresses` picks, in the same undo step; too few free numbers in
        the line raise :class:`AdditionalAddressError`. A copy of a device has what its source
        gives it in the same undo step: ``additional_texts`` (``name``, ``description`` and
        ``comment`` of each additional address) and ``channel_instances`` (its
        ``<ChannelInstances>``)."""
        state = self._state(project_id)
        if segment_id is None:
            address = None
        elif address is not None:
            self._check_unique_address(state, segment_id, address)
        if space_id is not None:
            space = state.session.get(Space, space_id)
            if space is None:
                raise KeyError(f"No space with id {space_id}")
            if not holds_devices(space.space_type):
                raise SpaceRuleError("no_devices")
        entries = [_empty_additional_entry() for _ in range(additional_addresses)]
        for entry, texts in zip(entries, additional_texts, strict=False):
            entry.update(
                {key: texts.get(key, "") for key in ("name", "description", "comment")}
            )
        if entries and segment_id is not None:
            segment = state.session.get(Segment, segment_id)
            if segment is None:
                raise KeyError(f"No segment with id {segment_id}")
            used = self._line_numbers_in_use(state, segment.line_id)
            if address is not None:
                used.add(address)
            _fill_additional_entries(entries, used)
        tool_key: str | None = None
        if secure_commissioning:
            if state.cipher is None:
                raise ProjectPasswordRequired(
                    "a Tool Key is stored with the project password"
                )
            tool_key = state.cipher.seal(
                base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            )
        event = AddDevice(
            segment_id=segment_id,
            address=address,
            name=name,
            product_ref_id=product_ref_id,
            hardware2program_ref_id=hardware2program_ref_id,
            application_program_ref_id=application_program_ref_id,
            addin_data=[
                [app, suffix, base64.b64encode(data).decode("ascii"), metadata]
                for app, suffix, data, metadata in addin_data
            ],
            parameters=[[ref, value] for ref, value in (parameters or [])],
            com_objects=[[ref, channel] for ref, channel in (com_objects or [])],
            module_instances=[[iid, rid] for iid, rid in (module_instances or [])],
            product_name=product_name,
            hardware_name=hardware_name,
            order_number=order_number,
            manufacturer_name=manufacturer_name,
            tool_key=tool_key,
            additional_addresses=entries,
            security={"ChannelInstances": channel_instances}
            if channel_instances
            else {},
            space_id=space_id,
        )
        state.store.append(event)
        assert event.device_id is not None
        return event.device_id

    def set_parameter(
        self, project_id: str, device_id: int, ref_id: str, value: str
    ) -> None:
        self._state(project_id).store.append(
            SetParameter(device_id=device_id, ref_id=ref_id, value=value)
        )

    def store_calculated_parameters(
        self,
        project_id: str,
        device_id: int,
        changes: Sequence[tuple[str, str | None, str]],
        com_object_target: list[tuple[str, str | None]] | None = None,
        app_program_id: str = "",
        module_instances: Sequence[tuple[str, str]] | None = None,
        removed_module_instances: Sequence[str] | None = None,
        binary_data: Mapping[str, bytes] | None = None,
    ) -> list[str]:
        """Store the values a calculation of the device wrote, ``(ref_id, old, new)``, not as
        an undo step: an undo or redo later sets the values its step holds. A value is stored
        only where the device still has ``old`` (or no value): one changed since stays. A
        changed value marks the device's parameters not loaded, which stamps its "Last
        Modified" when they were loaded. When a value is stored, the module instances, the
        group objects and the ``binary_data`` entries are made what the calculation left, as
        with :meth:`set_parameters`. Returns the refs stored."""
        state = self._state(project_id)
        state.store.require_unchanged()
        session = state.session
        stored: list[str] = []
        try:
            for ref_id, old, new in changes:
                query = session.query(Parameter).filter_by(device_id=device_id)
                param = query.filter_by(ref_id=ref_id).first()
                if param is None and (unpadded := unpadded_id(ref_id)) != ref_id:
                    param = query.filter_by(ref_id=unpadded).first()
                if param is None:
                    session.add(
                        Parameter(device_id=device_id, ref_id=ref_id, value=new)
                    )
                elif param.value == old and param.value != new:
                    param.value = new
                else:
                    continue
                stored.append(ref_id)
            device = session.get(Device, device_id)
            if stored and device is not None:
                if device.parameters_loaded:
                    device.parameters_loaded = False
                    device.last_modified = project_timestamp()
                # No undo step: the undo of an earlier one does not bring the old values back.
                device.loaded_revision += 1
            if stored and (module_instances or removed_module_instances):
                SyncDeviceModuleInstances(
                    device_id=device_id,
                    instances=[[i, r] for i, r in module_instances or ()],
                    remove=list(removed_module_instances or ()),
                ).apply(session)
            if stored and com_object_target is not None:
                with state.store.unrecorded_change():
                    SyncDeviceComObjects(
                        device_id=device_id,
                        target=[[r, c] for r, c in com_object_target],
                        app_program_id=app_program_id,
                    ).apply(session)
            if stored and device is not None:
                for event in self._binary_data_events(device, binary_data):
                    event.apply(session)
            session.commit()
        except Exception:
            session.rollback()
            raise
        return stored

    def create_group_address(
        self, project_id: str, installation: int, address: int, name: str
    ) -> int:
        """Create the group address ``address`` with the groups it belongs in and return its id.
        Raises ``ValueError`` for a number no group address has (1 to 65535),
        :class:`GroupAddressInUseError` when the installation has it."""
        _check_group_address(address)
        state = self._state(project_id)
        installation_id = self._installation(state, installation).id
        self._require_unused_group_address(state, installation_id, address)
        style = self._style(state)
        if style is GroupAddressStyle.FREE:
            range_id, span = self._free_range_for(state, installation_id, address)
            if range_id is not None:
                return self.create_group_address_in(project_id, range_id, address, name)
            assert span is not None
            levels: list[list[Any]] = [[span[0], span[1], self.range_names().free]]
        else:
            levels = self._stored_levels(
                state,
                installation_id,
                ranges_for(address, style, self.range_names()),
            )
        event = CreateGroupAddress(
            installation_id=installation_id,
            address=address,
            name=name,
            levels=levels,
        )
        with state.used_addresses.adding(installation_id, address):
            state.store.append(event)
        assert event.ga_id is not None
        return event.ga_id

    def _free_range_for(
        self, state: _Open, installation_id: int, address: int
    ) -> tuple[int | None, tuple[int, int] | None]:
        """Find the smallest range holding ``address`` (innermost on ties), or the free
        top-level gap around ``address`` when none holds it."""
        rows = (
            state.session.query(
                GroupRange.id,
                GroupRange.parent_id,
                GroupRange.range_start,
                GroupRange.range_end,
            )
            .filter(GroupRange.installation_id == installation_id)
            .all()
        )
        parent_of: dict[int, int | None] = {}
        matches: list[tuple[int, int]] = []
        top_spans: list[tuple[int, int]] = []
        for range_id, parent_id, start, end in rows:
            parent_of[range_id] = parent_id
            if start > end:
                continue
            if start <= address <= end:
                matches.append((end - start, range_id))
            elif parent_id is None:
                top_spans.append((start, end))
        if not matches:
            return None, free_gap(address, top_spans)
        if len(matches) == 1:
            return matches[0][1], None

        def depth(range_id: int) -> int:
            d = 0
            cur = parent_of[range_id]
            while cur is not None:
                d += 1
                cur = parent_of.get(cur)
            return d

        return min(matches, key=lambda m: (m[0], -depth(m[1])))[1], None

    def _stored_levels(
        self,
        state: _Open,
        installation_id: int,
        levels: Sequence[tuple[int, int, str]],
    ) -> list[list[Any]]:
        """The chain ``levels`` (see :func:`ranges_for`) as an event finds the group ranges:
        main group 0 and middle group 0/0 with the span they have in the project. It starts at 1,
        or at 0 when it was imported so or an earlier version gave the group the number 0."""
        stored: list[list[Any]] = []
        parent_id: int | None = None
        for start, end, name in levels:
            row = None
            # Below a group that does not exist yet there is none.
            if start <= 1 and (not stored or parent_id is not None):
                row = (
                    state.session.query(GroupRange)
                    .filter(
                        GroupRange.installation_id == installation_id,
                        GroupRange.parent_id.is_(None)
                        if parent_id is None
                        else GroupRange.parent_id == parent_id,
                        GroupRange.range_start <= 1,
                    )
                    .order_by(GroupRange.range_start.desc(), GroupRange.id)
                    .first()
                )
            if row is not None:
                start, end = row.range_start, row.range_end
            parent_id = None if row is None else row.id
            stored.append([start, end, name])
        return stored

    def create_group_range(
        self,
        project_id: str,
        installation: int,
        parent_id: int | None,
        name: str,
        number: int | None = None,
    ) -> int | None:
        """Create an empty group-range folder (a main or middle group) and return its id.

        ``parent_id`` ``None`` adds a main group (the next free main number); a main group's id adds
        a middle group under it (the next free middle, ThreeLevel only); ``number`` asks for that
        main or middle number. Returns ``None`` when the style has no such folders (Free, or a
        middle group in TwoLevel), the level is full or ``number`` is taken."""
        state = self._state(project_id)
        style = self._style(state)
        if style is GroupAddressStyle.FREE:
            return None
        inst = self._installation(state, installation)
        if parent_id is None:
            # Main group: lowest unused main number (0-31), range = main << 11 .. + 0x7FF.
            used = {
                rs >> 11
                for (rs,) in state.session.query(GroupRange.range_start).filter(
                    GroupRange.installation_id == inst.id,
                    GroupRange.parent_id.is_(None),
                )
            }
            number = _free_number(used, 32, number)
            if number is None:
                return None
            base = number << 11
            start, end = max(1, base), base + 0x7FF
        else:
            # Middle group under a main (ThreeLevel only): lowest unused middle (0-7).
            if style is not GroupAddressStyle.THREE_LEVEL:
                return None
            parent = state.session.get(GroupRange, parent_id)
            if parent is None:
                return None
            main = parent.range_start >> 11
            used = {
                (rs >> 8) & 0x7
                for (rs,) in state.session.query(GroupRange.range_start).filter(
                    GroupRange.installation_id == inst.id,
                    GroupRange.parent_id == parent_id,
                )
            }
            number = _free_number(used, 8, number)
            if number is None:
                return None
            base = (main << 11) + (number << 8)
            start, end = max(1, base), base + 0xFF
        event = CreateGroupRange(
            installation_id=inst.id,
            parent_id=parent_id,
            range_start=start,
            range_end=end,
            name=name,
        )
        state.store.append(event)
        return event.range_id

    def create_free_group_range(
        self,
        project_id: str,
        installation: int,
        parent_id: int | None,
        name: str,
        start: int,
        end: int,
    ) -> int:
        """Create a group range of the Free style spanning ``start`` to ``end``, at the top
        (``parent_id`` None, within 1 to 65535) or in the range ``parent_id`` (within it), and
        return its id. Raises ``ValueError`` in another style, for a span outside its place or
        one that overlaps a range beside it; ``KeyError`` for an unknown parent."""
        state = self._state(project_id)
        if self._style(state) is not GroupAddressStyle.FREE:
            raise ValueError("only the Free style has group ranges of any span")
        inst = self._installation(state, installation)
        low, high = 1, 0xFFFF
        if parent_id is not None:
            parent = state.session.get(GroupRange, parent_id)
            if parent is None:
                raise KeyError(f"No group range {parent_id}")
            low, high = parent.range_start, parent.range_end
        if not low <= start <= end <= high:
            raise ValueError(f"the range {start}-{end} is not within {low}-{high}")
        siblings = state.session.query(
            GroupRange.range_start, GroupRange.range_end
        ).filter(
            GroupRange.installation_id == inst.id,
            GroupRange.parent_id.is_(None)
            if parent_id is None
            else GroupRange.parent_id == parent_id,
        )
        if any(not (end < s or start > e) for s, e in siblings):
            raise ValueError(f"the range {start}-{end} overlaps another one")
        event = CreateGroupRange(
            installation_id=inst.id,
            parent_id=parent_id,
            range_start=start,
            range_end=end,
            name=name,
        )
        state.store.append(event)
        assert event.range_id is not None
        return event.range_id

    def create_group_address_in(
        self, project_id: str, range_id: int, address: int, name: str
    ) -> int:
        """Create the group address ``address`` in the group range ``range_id`` (which must hold
        it) and return its id. Raises ``KeyError`` for an unknown range, ``ValueError`` when the
        address is outside it or none a group address can have (1 to 65535; an imported range
        may start at 0), :class:`GroupAddressInUseError` when the installation has it."""
        _check_group_address(address)
        state = self._state(project_id)
        group_range = state.session.get(GroupRange, range_id)
        if group_range is None:
            raise KeyError(f"No group range with id {range_id}")
        if not group_range.range_start <= address <= group_range.range_end:
            raise ValueError(f"Group address {address} is outside range {range_id}")
        self._require_unused_group_address(state, group_range.installation_id, address)
        chain: list[GroupRange] = []
        node: GroupRange | None = group_range
        while node is not None:
            chain.insert(0, node)
            node = node.parent
        event = CreateGroupAddress(
            installation_id=group_range.installation_id,
            address=address,
            name=name,
            levels=[[r.range_start, r.range_end, r.name] for r in chain],
            range_ids=[r.id for r in chain],
        )
        with state.used_addresses.adding(group_range.installation_id, address):
            state.store.append(event)
        assert event.ga_id is not None
        return event.ga_id

    def _require_unused_group_address(
        self, state: _Open, installation_id: int, address: int
    ) -> None:
        """Raise :class:`GroupAddressInUseError` when the installation has ``address``. Not a
        matter of the event: the history of a project may hold the creation of duplicates."""
        used = (
            state.session.query(GroupAddress.id, GroupAddress.name)
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(
                GroupRange.installation_id == installation_id,
                GroupAddress.address == address,
            )
            .order_by(GroupAddress.id)
            .first()
        )
        if used is not None:
            ga_id, name = used
            raise GroupAddressInUseError(
                format_ga(address, self._style(state)), ga_id, name
            )

    def used_group_addresses(self, project_id: str, installation: int) -> set[int]:
        """The group addresses the installation has, as numbers."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        return {
            address
            for (address,) in state.session.query(GroupAddress.address)
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(GroupRange.installation_id == inst.id)
        }

    def root_group_ranges(self, project_id: str, installation: int) -> list[GroupRange]:
        """The installation's top group ranges (its main groups), by their start."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        return (
            state.session.query(GroupRange)
            .filter(
                GroupRange.installation_id == inst.id, GroupRange.parent_id.is_(None)
            )
            .order_by(GroupRange.range_start)
            .all()
        )

    def set_fields(self, project_id: str, rows: list[list[Any]]) -> None:
        """Set stored fields of several rows in one step (see :class:`.SetFields`)."""
        if rows:
            self._state(project_id).store.append(SetFields(rows=rows))

    def row[T: Base](self, project_id: str, model: type[T], row_id: int) -> T | None:
        """The stored row ``row_id`` of ``model``, None when there is none."""
        return self._state(project_id).session.get(model, row_id)

    def rename_group_range(self, project_id: str, range_id: int, name: str) -> None:
        state = self._state(project_id)
        group_range = state.session.get(GroupRange, range_id)
        if group_range is not None and group_range.name == name:
            return
        state.store.append(RenameGroupRange(range_id=range_id, name=name))

    def remove_group_range(self, project_id: str, range_id: int) -> None:
        """Remove a main or middle group with everything below it, the links of its group
        addresses included (see :meth:`_keep_senders`)."""
        state = self._state(project_id)
        children: dict[int | None, list[int]] = {}
        for child_id, parent_id in state.session.query(
            GroupRange.id, GroupRange.parent_id
        ):
            children.setdefault(parent_id, []).append(child_id)
        ranges: set[int] = set()
        pending = [range_id]
        while pending:
            current = pending.pop()
            if current not in ranges:
                ranges.add(current)
                pending.extend(children.get(current, []))
        removed = {
            link_id
            for (link_id,) in state.session.query(ComObjectLink.id)
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .filter(GroupAddress.group_range_id.in_(ranges))
        }
        self._append_keeping_senders(
            state, [RemoveGroupRange(target_id=range_id)], removed
        )

    def import_group_addresses(
        self,
        project_id: str,
        installation: int,
        export: GaExport,
        label: str | None = None,
        requires_security: Callable[[int], bool] | None = None,
    ) -> ImportGroupAddresses:
        """Import ``export`` (a parsed group address file) into the project as one undo step.

        Folders and addresses are added; existing ones get the file's names and values (empty
        values keep what is there). An address outside every folder gets the default folders a new
        address would get. Raises ``ValueError`` when the file uses another address style, and
        ``GroupAddressSecurityError``, taking over nothing, when its Security would secure a group
        address linked to a device that is not commissioned securely, or put one in the clear
        with a group object on it that requires security (``requires_security(com object id)``)."""
        state = self._state(project_id)
        style = self._style(state)
        if export.style is not style:
            raise GroupAddressStyleMismatch(export.style, style)
        inst = self._installation(state, installation)
        folders = ImportFolders(
            state.session.query(GroupRange)
            .filter(GroupRange.installation_id == inst.id)
            .order_by(GroupRange.range_start, GroupRange.id)
            .all(),
            style,
            self.range_names(),
        )
        for gr in export.ranges:
            folders.add_file_range(gr, None)
        in_project = self.used_group_addresses(project_id, installation)
        for addr in export.addresses:
            if addr.address not in in_project:
                folders.add_missing(addr.address)
        ranges = folders.entries

        # Only new steps say so: those of earlier versions are redone as they were done.
        innermost = {"innermost": True} if style is GroupAddressStyle.FREE else {}
        event = ImportGroupAddresses(
            installation_id=inst.id,
            ranges=ranges,
            addresses=[
                {
                    "address": addr.address,
                    "name": addr.name or None,
                    "datapoint_type": addr.datapoint_type,
                    "description": addr.description or None,
                    "security_mode": addr.security,
                    "central": addr.central,
                    "unfiltered": addr.unfiltered,
                    **innermost,
                }
                for addr in export.addresses
            ],
            label=label,
        )
        if export.has_security:
            self._check_import_security(state, event, requires_security)
        descriptions = folders.changed_descriptions()
        state.store.append(
            ImportWithDescriptions([event], label=label, descriptions=descriptions)
            if descriptions
            else event
        )
        return event

    def _check_import_security(
        self,
        state: _Open,
        event: ImportGroupAddresses,
        requires_security: Callable[[int], bool] | None,
    ) -> None:
        """Refuse an import whose Security the linked devices cannot take (see
        :meth:`import_group_addresses`), as :meth:`set_group_address_security` does. A mode the
        project has already is no reason."""
        session = state.session
        before = effective_modes(session)
        try:
            # Tried out: only the modes that count afterwards tell.
            deepcopy(event).apply(session)
            session.flush()
            changed = {
                ga_id: mode
                for ga_id, mode in effective_modes(session).items()
                if ga_id in before and mode != before[ga_id] and mode in FORCED_MODES
            }
            by_group = {
                ga_id
                for ga_id in changed
                if (ga := session.get(GroupAddress, ga_id)) is not None
                and forcing_range(ga.group_range) is not None
            }
        finally:
            session.rollback()
        self._check_modes(session, changed, requires_security, by_group)

    @staticmethod
    def _check_modes(
        session: Session,
        modes: Mapping[int, str | None],
        requires_security: Callable[[int], bool] | None,
        by_group: Collection[int],
    ) -> None:
        """Refuse (``GroupAddressSecurityError``) a step after which the Security ``modes`` count
        for group addresses (by id; ``by_group``: those a group forces it on) when a device linked
        to one with ``On`` is not commissioned securely, one with ``On`` is assigned to a bus
        interface that cannot take it (see :meth:`_check_assignments`), or a group object linked
        to one with ``Off`` requires security (``requires_security(com object id)``)."""
        secure: dict[int, bool] = {}

        def is_secure(device_id: int) -> bool:
            if device_id not in secure:
                device = session.get(Device, device_id)
                secure[device_id] = device is None or secure_commissioned(device)
            return secure[device_id]

        checked = [
            ga_id
            for ga_id, mode in modes.items()
            if mode == "On" or (mode == "Off" and requires_security is not None)
        ]
        # In portions: SQLite takes a limited number of values in a statement.
        for ids in itertools.batched(checked, 10_000, strict=False):
            for ga_id, com_object_id, device_id in (
                session.query(
                    ComObjectLink.group_address_id,
                    ComObjectLink.com_object_id,
                    ComObject.device_id,
                )
                .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
                .filter(ComObjectLink.group_address_id.in_(ids))
                .order_by(ComObjectLink.id)
            ):
                if modes[ga_id] == "On":
                    if is_secure(device_id):
                        continue
                    message = "a secured group address can only be linked to devices commissioned securely"
                elif requires_security is not None and requires_security(com_object_id):
                    message = "a group object on the group address requires secure communication"
                else:
                    continue
                raise GroupAddressSecurityError(
                    message,
                    mode=modes[ga_id] or "On",
                    by_group=ga_id in by_group,
                    group_address_id=ga_id,
                    device_id=device_id,
                )
        ProjectService._check_assignments(
            session, {ga_id for ga_id, mode in modes.items() if mode == "On"}, by_group
        )

    @staticmethod
    def _check_assignments(
        session: Session, secured: Collection[int], by_group: Collection[int] = ()
    ) -> None:
        """Refuse (``GroupAddressSecurityError``) Security ``On`` for the group addresses
        ``secured`` while one is assigned to a bus interface that is not secured or whose device
        is not commissioned securely, as assigning it there is."""
        found = unsecured_assignment(session, secured)
        if found is not None:
            ga_id, device_id = found
            raise GroupAddressSecurityError(
                _UNSECURED_ASSIGNMENT,
                by_group=ga_id in by_group,
                group_address_id=ga_id,
                device_id=device_id,
                bus_interface=True,
            )

    def _check_mode_step(
        self,
        state: _Open,
        changing: GroupAddress | GroupRange,
        mode: str | None,
        requires_security: Callable[[int], bool] | None,
    ) -> dict[int, str | None]:
        """Refuse (``GroupAddressSecurityError``) giving a group address or a group the Security
        ``mode`` when a group address cannot take the one that counts for it afterwards. Only
        those for which another one counts than now are checked, and an address set to ``On``
        again: a mode stored below a group that forces its own changes nothing. Returns the modes
        that count afterwards, of the group address or of all below the group, by group address
        id."""
        session = state.session
        addresses = (
            [changing]
            if isinstance(changing, GroupAddress)
            else addresses_below(changing)
        )
        asked = changing.id if isinstance(changing, GroupAddress) else None
        before = {ga.id: effective_mode(ga) for ga in addresses}
        old_mode = changing.security_mode
        # Tried on the row in memory only.
        with session.no_autoflush:
            changing.security_mode = mode
            after = {ga.id: effective_mode(ga) for ga in addresses}
            by_group = {
                ga.id for ga in addresses if forcing_range(ga.group_range) is not None
            }
            changing.security_mode = old_mode
        changed = {
            ga_id: new
            for ga_id, new in after.items()
            if (new or "Auto") != (before[ga_id] or "Auto")
            # On asked for again for the address itself is checked as well: a linked device may
            # have lost its secure commissioning since.
            or (ga_id == asked and new == "On" and ga_id not in by_group)
        }
        self._check_modes(session, changed, requires_security, by_group)
        if requires_security is not None:
            released = {
                ga_id: new
                for ga_id, new in changed.items()
                if before[ga_id] == "On" and new in AUTO_MODES
            }
            self._check_released(session, released, requires_security)
        return after

    @staticmethod
    def _check_released(
        session: Session,
        released: Mapping[int, str | None],
        requires_security: Callable[[int], bool],
    ) -> None:
        """Refuse (``GroupAddressSecurityError``) leaving the Security of the group addresses
        ``released`` (by id, with their new mode), ``On`` until now, to their links when one of
        their group objects requires security and would communicate in the clear then. Only a
        project with a plain device or bus interface on such an address (an imported one) has
        that."""
        required = [
            (ga_id, device_id)
            for ids in portions(released)
            for ga_id, com_object_id, device_id in session.query(
                ComObjectLink.group_address_id,
                ComObjectLink.com_object_id,
                ComObject.device_id,
            )
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .filter(ComObjectLink.group_address_id.in_(ids))
            .order_by(ComObjectLink.id)
            if requires_security(com_object_id)
        ]
        if not required:
            return
        security = ProjectSecurity(session, modes=released)
        linked = linked_devices(session)
        for ga_id, device_id in required:
            if security.secured_for(device_id, ga_id):
                continue
            # A device without an address takes part in no domain yet.
            if security.devices[device_id].address is None and is_secured(
                released[ga_id], linked[ga_id], security.commissioned
            ):
                continue
            raise GroupAddressSecurityError(
                "a group object on the group address requires secure communication",
                mode="Off",
                group_address_id=ga_id,
                device_id=device_id,
            )

    def _check_new_place(
        self,
        state: _Open,
        moving: GroupAddress | GroupRange,
        place: GroupRange | None,
        requires_security: Callable[[int], bool] | None,
    ) -> None:
        """Refuse putting a group address, or a group with all below it, into the group ``place``
        (None: to the top) when the Security that counts there is one the linked devices cannot
        take, as :meth:`set_group_range_security` does. Only what the step changes counts, and
        undoing or redoing one is never refused."""
        changed = modes_changed_by_move(moving, place)
        if changed:
            by_group = changed if forcing_range(place) is not None else ()
            self._check_modes(state.session, changed, requires_security, by_group)

    def link_com_object(
        self,
        project_id: str,
        com_object_id: int,
        group_address_id: int,
        *,
        sending: bool = False,
        derive_datapoint_type: str | None = None,
        target: str = "",
    ) -> int:
        """Attach a com-object to a group address; ``sending`` makes it the transmitting link. Use
        :meth:`set_com_object_sending` to move the sender among a com-object's links. A linked
        group object always sends on one of its group addresses: the link is the sending one
        also when the object has no sending link yet (its first).

        When ``derive_datapoint_type`` is given, the link and the resulting group-address
        datapoint type are recorded as one undo step, so typing a group address
        from the object it is linked to stays one action."""
        state = self._state(project_id)
        self._check_secure_link(state, com_object_id, group_address_id)
        event = LinkComObject(
            com_object_id=com_object_id,
            group_address_id=group_address_id,
            is_sending=sending or self._sends_nowhere(state.session, com_object_id),
            target=target,
        )
        if derive_datapoint_type:
            state.store.append(
                CompositeEvent(
                    events=[
                        event,
                        SetGroupAddressDatapointType(
                            group_address_id=group_address_id,
                            datapoint_type=normalize_datapoint_type(
                                derive_datapoint_type
                            ),
                        ),
                    ]
                )
            )
        else:
            state.store.append(event)
        assert event.link_id is not None
        return event.link_id

    def link_com_objects(
        self, project_id: str, links: Sequence[tuple[int, int, bool]]
    ) -> list[int | None]:
        """Attach group objects to group addresses as one step, much faster than one after the
        other. Each of ``links`` is a group object, a group address and whether the link is the
        sending one, with the outcome of :meth:`link_com_object` for each in this order. The ids
        of the links, None for one that is refused, which leaves the others."""
        state = self._state(project_id)
        session = state.session
        objects = {com_object_id for com_object_id, _, _ in links}
        # The check finds them in the session as long as they are held here.
        read: list[ComObject | GroupAddress] = []
        for ids in portions(objects):
            read += session.query(ComObject).filter(ComObject.id.in_(ids))
        for ids in portions({group_address_id for _, group_address_id, _ in links}):
            read += session.query(GroupAddress).filter(GroupAddress.id.in_(ids))
        sending = self._sending_objects(session, objects)
        events: list[LinkComObject | None] = []
        for com_object_id, group_address_id, sends in links:
            try:
                self._check_secure_link(state, com_object_id, group_address_id)
            except GroupAddressSecurityError:
                events.append(None)
                continue
            events.append(
                LinkComObject(
                    com_object_id=com_object_id,
                    group_address_id=group_address_id,
                    is_sending=sends or com_object_id not in sending,
                )
            )
            sending.add(com_object_id)
        self._append_together(state, [event for event in events if event is not None])
        return [None if event is None else event.link_id for event in events]

    @staticmethod
    def _sending_objects(session: Session, com_object_ids: Collection[int]) -> set[int]:
        """Those of the group objects that have a sending link."""
        return {
            com_object_id
            for ids in portions(com_object_ids)
            for (com_object_id,) in session.query(ComObjectLink.com_object_id)
            .filter(ComObjectLink.com_object_id.in_(ids))
            .filter(ComObjectLink.is_sending.is_(True))
        }

    @staticmethod
    def _sends_nowhere(session: Session, com_object_id: int) -> bool:
        """Whether the group object has no sending link yet, so that a new one becomes it."""
        return (
            session.query(ComObjectLink.id)
            .filter_by(com_object_id=com_object_id, is_sending=True)
            .first()
            is None
        )

    @staticmethod
    def _check_secure_link(
        state: _Open, com_object_id: int, group_address_id: int
    ) -> None:
        """Refuse linking a device that is not commissioned securely to a group address with
        Security ``On`` (``GroupAddressSecurityError``)."""
        ga = state.session.get(GroupAddress, group_address_id)
        com_object = state.session.get(ComObject, com_object_id)
        if ga is None or com_object is None or effective_mode(ga) != "On":
            return
        device = state.session.get(Device, com_object.device_id)
        if device is not None and not secure_commissioned(device):
            raise GroupAddressSecurityError(
                "a secured group address can only be linked to devices commissioned securely"
            )

    def set_com_object_sending(
        self, project_id: str, link_id: int, *, target: str = ""
    ) -> None:
        """Set this link as the com-object's sender, clearing the bit on its siblings;
        ``target`` names the group object in the history."""
        self._state(project_id).store.append(
            SetComObjectSending(link_id=link_id, target=target)
        )

    def set_com_object_acknowledgement(
        self, project_id: str, com_object_id: int, group_address_id: int, enabled: bool
    ) -> None:
        """Select a group's acknowledging object on a device in one undo step."""
        from xknxeditor.proj.core.acknowledgements import acknowledges

        state = self._state(project_id)
        co = state.session.get(ComObject, com_object_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if (
            co is None
            or ga is None
            or not any(link.group_address_id == group_address_id for link in co.links)
        ):
            raise ValueError("The group object is not linked to this address")
        if type(enabled) is not bool:
            raise ValueError("Acknowledgement must be a boolean")
        if enabled and ga.central:
            raise ValueError("Central group addresses cannot be acknowledged")
        if acknowledges(co, ga) == enabled:
            return
        rows: list[list[Any]] = []
        token = ga.source_id.rsplit("_", 1)[-1]
        if not token:
            token = f"GA-{self._last_group_address_number(state.session) + 1}"
            rows.append(["group_address", ga.id, {"source_id": token}])
        for obj in co.device.com_objects:
            if obj is not co and not enabled:
                continue
            old = (obj.acknowledges or "").split()
            values = [v for v in old if v.rsplit("_", 1)[-1] != token]
            if obj is co and enabled:
                values.append(token)
            if values != old:
                rows.append(
                    ["com_object", obj.id, {"acknowledges": " ".join(values) or None}]
                )
        rows.append(["device", co.device_id, {"communication_part_loaded": False}])
        self.set_fields(project_id, rows)

    def com_object_flags_set(self, project_id: str) -> dict[int, set[str]]:
        """The flags the history says were set on a group object, by its id. Early versions
        stored only the flag itself, not that it was set (its ``_override``)."""
        found: dict[int, set[str]] = {}

        def read(kind: str, data: dict[str, Any]) -> None:
            for event in data.get("events", ()):
                read(event.get("type", ""), event.get("data", {}))
            if kind == SetComObjectFlag.event_type and "com_object_id" in data:
                flags = found.setdefault(data["com_object_id"], set())
                if data["value"] is None:
                    flags.discard(data["flag"])
                else:
                    flags.add(data["flag"])

        # Only the steps that set a flag, alone or together with others, are read.
        for kind, data in (
            self._state(project_id)
            .session.query(EventModel.type, EventModel.data)
            .filter(
                EventModel.reverted.is_(False),
                or_(
                    EventModel.type == SetComObjectFlag.event_type,
                    EventModel.data.cast(String).contains(SetComObjectFlag.event_type),
                ),
            )
            .order_by(EventModel.id)
        ):
            read(kind, data)
        return {com_object_id: flags for com_object_id, flags in found.items() if flags}

    def acknowledged_links(self, project_id: str) -> set[tuple[int, int]]:
        """The links whose group object acknowledges the group address, as (group object id,
        group address id)."""
        from xknxeditor.proj.core.acknowledgements import names_address

        rows = (
            self._state(project_id)
            .session.query(
                ComObject.id,
                ComObject.acknowledges,
                GroupAddress.id,
                GroupAddress.source_id,
            )
            .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .filter(ComObject.acknowledges.is_not(None))
            .all()
        )
        return {
            (co_id, ga_id)
            for co_id, tokens, ga_id, source_id in rows
            if names_address(tokens, source_id)
        }

    def set_com_object_flag(
        self,
        project_id: str,
        com_object_id: int,
        flag: str,
        value: bool | None,
        *,
        target: str = "",
    ) -> bool:
        """Force a com-object flag (``value`` overrides; ``None`` restores the product default).

        ``flag`` must be one of :data:`~xknxeditor.proj.core.events.COM_OBJECT_FLAGS`.
        Returns whether it was an edit: forcing the value already forced records nothing.
        ``target`` names the group object in the history (here and in the other group object
        setters)."""
        if flag not in COM_OBJECT_FLAGS:
            raise ValueError(f"Unknown com-object flag {flag!r}")
        state = self._state(project_id)
        row = state.session.get(ComObject, com_object_id)
        if row is None or (
            getattr(row, flag) == value and getattr(row, f"{flag}_override") == value
        ):
            return False
        state.store.append(
            SetComObjectFlag(
                com_object_id=com_object_id, flag=flag, value=value, target=target
            )
        )
        return True

    def set_com_object_flags(
        self, project_id: str, changes: Iterable[tuple[int, str, bool | None, str]]
    ) -> None:
        """Force or restore several flags as :meth:`set_com_object_flag` does, in one undo step:
        ``(com-object id, flag, value, target)`` each. The security tables, which each step
        works out again, are so only once."""
        state = self._state(project_id)
        events: list[Event] = []
        for com_object_id, flag, value, target in changes:
            if flag not in COM_OBJECT_FLAGS:
                raise ValueError(f"Unknown com-object flag {flag!r}")
            row = state.session.get(ComObject, com_object_id)
            if row is None or (
                getattr(row, flag) == value
                and getattr(row, f"{flag}_override") == value
            ):
                continue
            events.append(
                SetComObjectFlag(
                    com_object_id=com_object_id, flag=flag, value=value, target=target
                )
            )
        if events:
            state.store.append(
                events[0] if len(events) == 1 else CompositeEvent(events)
            )

    def set_com_object_datapoint_type(
        self,
        project_id: str,
        com_object_id: int,
        datapoint_type: str | None,
        *,
        target: str = "",
    ) -> bool:
        """Pin (or clear with ``None``) the per-instance DatapointType of a group object. The value
        is normalized to ETS token form (``DPST-5-1`` / ``DPT-5``); an unparseable value raises
        ``ValueError`` rather than being stored. Returns whether it was an edit: the type already
        pinned (or clearing no pinned type) records nothing."""
        token = normalize_datapoint_type(datapoint_type)
        state = self._state(project_id)
        row = state.session.get(ComObject, com_object_id)
        if row is None or row.datapoint_type_override == token:
            return False
        state.store.append(
            SetComObjectDatapointType(
                com_object_id=com_object_id, datapoint_type=token, target=target
            )
        )
        return True

    def set_com_object_priority(
        self,
        project_id: str,
        com_object_id: int,
        priority: str | None,
        *,
        target: str = "",
    ) -> bool:
        """Set (or clear with ``None``, inherit the default) the per-instance Priority of a group
        object. ``priority`` must be one of
        :data:`~xknxeditor.proj.core.events.COM_OBJECT_PRIORITIES`. Returns whether it was an
        edit: the priority already set records nothing."""
        if priority is not None and priority not in COM_OBJECT_PRIORITIES:
            raise ValueError(f"Unknown com-object priority {priority!r}")
        state = self._state(project_id)
        row = state.session.get(ComObject, com_object_id)
        if row is None or row.priority == priority:
            return False
        state.store.append(
            SetComObjectPriority(
                com_object_id=com_object_id, priority=priority, target=target
            )
        )
        return True

    def set_com_object_description(
        self,
        project_id: str,
        com_object_id: int,
        description: str | None,
        *,
        target: str = "",
    ) -> bool:
        """Set (or clear with an empty/``None`` value, inherit the default) the per-instance
        Description of a group object. Returns whether it was an edit: the description already
        set records nothing."""
        value = description or None
        state = self._state(project_id)
        row = state.session.get(ComObject, com_object_id)
        if row is None or row.description_override == value:
            return False
        state.store.append(
            SetComObjectDescription(
                com_object_id=com_object_id, description=value, target=target
            )
        )
        return True

    def set_group_address_datapoint_type(
        self, project_id: str, group_address_id: int, datapoint_type: str | None
    ) -> bool:
        """Set (or clear with ``None``) a group address' datapoint type.

        The value is normalized to ETS token form (``DPST-1-1`` / ``DPT-5``); a value
        that cannot be parsed raises :class:`ValueError` rather than being stored, so a
        dotted ``1.001`` never reaches the exported archive (ETS fails to open it).
        Returns whether it was an edit: the type already set records nothing."""
        token = normalize_datapoint_type(datapoint_type)
        state = self._state(project_id)
        row = state.session.get(GroupAddress, group_address_id)
        if row is None or row.datapoint_type == token:
            return False
        state.store.append(
            SetGroupAddressDatapointType(
                group_address_id=group_address_id, datapoint_type=token
            )
        )
        return True

    def set_group_address_security(
        self,
        project_id: str,
        group_address_id: int,
        mode: str | None,
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Set a group address's ``@Security`` mode (``"Auto"``/``"On"``/``"Off"``, ``None`` =
        default; see :mod:`.ga_security`). Securing one for the first time generates a random AES
        key, stored encrypted, so the project needs a password (:class:`ProjectPasswordRequired`
        otherwise); the key is kept once made, so toggling the mode does not change it across the
        installation. ``On`` is refused (``GroupAddressSecurityError``) while a linked device is
        not commissioned securely, or the group address is assigned to a bus interface that is not
        secured; a mode that puts a group object that requires security
        (``requires_security(com object id)``) in the clear is refused too. Below a group that
        forces its Security, the mode is kept for when the group no longer does, and changes
        nothing until then, so it is not refused. The mode set already records nothing, unless a
        secured group address has no key yet."""
        if mode not in AUTO_MODES and mode not in FORCED_MODES:
            raise ValueError(f"Unknown group address security mode {mode!r}")
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if ga is None:
            raise KeyError(f"No group address with id {group_address_id}")
        effective = self._check_mode_step(state, ga, mode, requires_security)[ga.id]
        devices = linked_devices(state.session).get(ga.id, set())
        secured = is_secured(effective, devices, commissioned_devices(state.session))
        key = ga.security_key
        # The stored data_secure can differ, as links and groups change what counts without
        # setting it. That alone is no reason to load the devices again.
        if (ga.security_mode or "Auto") == (mode or "Auto") and not (
            secured and key is None
        ):
            return
        if secured and key is None:
            key = self._new_group_key(state)
        state.store.append(
            SetGroupAddressSecurity(
                group_address_id=group_address_id,
                security_mode=mode,
                data_secure=secured,
                security_key=key,
            )
        )

    def set_group_range_security(
        self,
        project_id: str,
        group_range_id: int,
        mode: str | None,
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Set a main or middle group's ``@Security``: ``"On"``/``"Off"`` force it on every group
        address and group below it, ``"Auto"`` or ``None`` leave them their own (see
        :mod:`.ga_security`). Only the group addresses for which another mode counts afterwards
        can refuse it (``GroupAddressSecurityError``): one that gets ``On`` while a linked
        device is not commissioned securely or it is assigned to a bus interface that is not
        secured, or one that ends up in the clear while a linked group object requires security
        (``requires_security(com object id)``). That is so too when the group no longer forces
        a mode and their own count again. A group address it secures gets
        its key in the same undo step, so the project then needs a password
        (:class:`ProjectPasswordRequired`)."""
        if mode not in AUTO_MODES and mode not in FORCED_MODES:
            raise ValueError(f"Unknown group range security mode {mode!r}")
        state = self._state(project_id)
        session = state.session
        group_range = session.get(GroupRange, group_range_id)
        if group_range is None:
            raise KeyError(f"No group range with id {group_range_id}")
        if (group_range.security_mode or "Auto") == (mode or "Auto"):
            return
        after = self._check_mode_step(state, group_range, mode, requires_security)
        addresses = addresses_below(group_range)
        linked = linked_devices(session)
        commissioned = commissioned_devices(session)
        keys = {
            ga.id: self._new_group_key(state)
            for ga in addresses
            if ga.security_key is None
            and is_secured(after[ga.id], linked.get(ga.id, ()), commissioned)
        }
        state.store.append(
            SetGroupRangeSecurity(
                group_range_id=group_range_id, security_mode=mode, keys=keys
            )
        )

    def set_group_address_central(
        self, project_id: str, group_address_id: int, central: bool
    ) -> None:
        """Mark a group address as central or not. Raises ``KeyError`` for an unknown one."""
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if ga is None:
            raise KeyError(f"No group address with id {group_address_id}")
        if ga.central == central:
            return
        state.store.append(
            SetGroupAddressCentral(group_address_id=group_address_id, central=central)
        )

    def set_group_address_written_by_another_program(
        self, project_id: str, group_address_id: int, written: bool
    ) -> None:
        """Mark a group address as written by another program (a visualisation, Home Assistant)
        or not: it then has a value source without a device of the project. Editor data, not
        exported. Raises ``KeyError`` for an unknown one."""
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if ga is None:
            raise KeyError(f"No group address with id {group_address_id}")
        if ga.written_by_another_program == written:
            return
        state.store.append(
            SetGroupAddressWrittenByAnotherProgram(
                group_address_id=group_address_id, written=written
            )
        )

    def set_group_range_written_by_another_program(
        self, project_id: str, group_range_id: int, written: bool
    ) -> None:
        """Mark a main or middle group as written by another program or not: every group address
        below it, also one added later, then counts as written by another program. Editor data,
        not exported. Raises ``KeyError`` for an unknown one."""
        state = self._state(project_id)
        group_range = state.session.get(GroupRange, group_range_id)
        if group_range is None:
            raise KeyError(f"No group range with id {group_range_id}")
        if group_range.written_by_another_program == written:
            return
        state.store.append(
            SetGroupRangeWrittenByAnotherProgram(
                group_range_id=group_range_id, written=written
            )
        )

    @staticmethod
    def _new_group_key(state: _Open) -> str:
        """A new random group address key, sealed with the project password."""
        if state.cipher is None:
            raise ProjectPasswordRequired(
                "a group address key is stored with the project password"
            )
        state.store.require_same_password()
        return state.cipher.seal(base64.b64encode(secrets.token_bytes(16)).decode())

    # --- building functions -----------------------------------------------

    def create_function(
        self, project_id: str, space_id: int, function_type: str, name: str
    ) -> int:
        """Create a building function in a space, after its others; returns the new function
        id."""
        state = self._state(project_id)
        event = CreateFunction(
            space_id=space_id,
            function_type=function_type,
            name=name,
            order=self._next_function_order(state, space_id),
        )
        state.store.append(event)
        assert event.function_id is not None
        return event.function_id

    def remove_function(self, project_id: str, function_id: int) -> None:
        self._state(project_id).store.append(RemoveFunction(target_id=function_id))

    def move_function(self, project_id: str, function_id: int, space_id: int) -> None:
        """Put a building function into another space, after its functions; undoable. Nothing
        changes when it is in that space already. Raises ``KeyError`` for an unknown function or
        space."""
        state = self._state(project_id)
        function = state.session.get(Function, function_id)
        space = state.session.get(Space, space_id)
        if function is None or space is None:
            raise KeyError(f"No function {function_id} or space {space_id}")
        if function.space_id == space_id:
            return
        state.store.append(
            MoveFunction(
                function_id=function_id,
                space_id=space_id,
                new_order=self._next_function_order(state, space_id),
            )
        )

    @staticmethod
    def _next_function_order(state: _Open, space_id: int) -> int:
        highest = (
            state.session.query(func.max(Function.order))
            .filter(Function.space_id == space_id)
            .scalar()
        )
        return highest + 1 if highest is not None else 0

    def rename_function(self, project_id: str, function_id: int, name: str) -> None:
        state = self._state(project_id)
        function = state.session.get(Function, function_id)
        if function is not None and function.name == name:
            return
        state.store.append(RenameFunction(function_id=function_id, name=name))

    def set_function_type(
        self, project_id: str, function_id: int, function_type: str
    ) -> None:
        self._state(project_id).store.append(
            SetFunctionType(function_id=function_id, function_type=function_type)
        )

    def set_function_description(
        self, project_id: str, function_id: int, description: str
    ) -> None:
        self._state(project_id).store.append(
            SetFunctionDescription(function_id=function_id, description=description)
        )

    def add_function_group_address(
        self, project_id: str, function_id: int, group_address_id: int, role: str = ""
    ) -> int:
        """Assign a group address to a function under ``role``; returns the new link id."""
        state = self._state(project_id)
        event = AddFunctionGroupAddress(
            function_id=function_id, group_address_id=group_address_id, role=role
        )
        state.store.append(event)
        assert event.link_id is not None
        return event.link_id

    def set_function_group_address_role(
        self, project_id: str, link_id: int, role: str
    ) -> None:
        """Set what a group address is for in its function; "" takes a role away, so that it is
        derived again. The link keeps its place; undoable. Nothing changes when it has that role
        already. Raises ``KeyError`` for an unknown link."""
        state = self._state(project_id)
        link = state.session.get(FunctionGroupAddress, link_id)
        if link is None:
            raise KeyError(f"No function group address {link_id}")
        if link.role == role:
            return
        state.store.append(SetFunctionGroupAddressRole(link_id=link_id, role=role))

    def remove_function_group_address(self, project_id: str, link_id: int) -> None:
        self._state(project_id).store.append(
            RemoveFunctionGroupAddress(target_id=link_id)
        )

    def function_candidates(
        self,
        project_id: str,
        installation: int,
        facts: Mapping[int, GroupObjectFacts] | None = None,
        not_rail_mounted: Collection[int] = (),
        read_channels: Callable[[int], Mapping[int, str]] | None = None,
    ) -> list[FunctionCandidate]:
        """The lights and blinds the actuator channels control, as building functions to create
        (see :mod:`.function_detect` for what counts as one). ``facts`` are those of the
        application by group object id, for what the project does not store;
        ``not_rail_mounted`` the devices known not to be made for a DIN rail. ``read_channels``
        gives the channels of a device (by id) from its application, by group object id, relative
        to the application. That can take long: it is only asked for a device that may control a
        load and has objects whose channel the project does not know.

        The room is that of the devices that send the commands, a push button mostly. An actuator
        that is not made for a DIN rail counts with its own room as well, a device in a cabinet
        never. With several rooms, or none, the room is left open.

        Loads whose switching or up/down address is in a function already are left out."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        style = self._style(state)
        session = state.session

        assigned = {
            gid
            for (gid,) in session.query(FunctionGroupAddress.group_address_id)
            .join(Function, FunctionGroupAddress.function_id == Function.id)
            .join(Space, Function.space_id == Space.id)
            .filter(Space.installation_id == inst.id)
            .all()
        }
        in_installation = (
            select(Device.id)
            .join(Segment, Device.segment_id == Segment.id)
            .join(Line, Segment.line_id == Line.id)
            .join(Area, Line.area_id == Area.id)
            .where(Area.installation_id == inst.id)
        )
        addresses: dict[int, GroupAddress] = {}
        links: dict[int, list[tuple[int, str | None, bool]]] = {}
        for link, ga in (
            session.query(ComObjectLink, GroupAddress)
            .join(GroupAddress, ComObjectLink.group_address_id == GroupAddress.id)
            .order_by(ComObjectLink.id)
        ):
            addresses[ga.id] = ga
            links.setdefault(link.com_object_id, []).append(
                (ga.id, ga.datapoint_type, link.is_sending)
            )
        devices = {
            device.id: device
            for device in session.query(Device).options(selectinload(Device.space))
        }
        by_device: dict[int, list[tuple[int, LinkedObject]]] = {}
        # The devices with an object whose channel is not known: a linked one, or one a change of
        # a parameter added, which may tell that the channel is a push button's.
        unknown: set[int] = set()
        trees: dict[int, dict[str, str | None]] = {}
        for row in (
            session.query(ComObject)
            .filter(ComObject.device_id.in_(in_installation))
            .order_by(ComObject.id)
        ):
            channel_id = row.channel_id
            if not channel_id:
                # An import stores it for some objects only; the tree of the device has all.
                if row.device_id not in trees:
                    trees[row.device_id] = group_object_channels(
                        devices[row.device_id].group_object_tree
                    )
                instance = row.instance_ref_id or relidref(row.ref_id)
                channel_id = trees[row.device_id].get(instance)
                if instance not in trees[row.device_id] and (
                    row.id in links or not row.instance_ref_id
                ):
                    unknown.add(row.device_id)
            by_device.setdefault(row.device_id, []).append(
                (
                    row.id,
                    _linked_object(
                        row, channel_id, tuple(links.get(row.id, ())), facts or {}
                    ),
                )
            )
        objects: list[LinkedObject] = []
        # By program, so that each application is loaded once.
        for device_id, own in sorted(
            by_device.items(),
            key=lambda item: devices[item[0]].hardware2program_ref_id or "",
        ):
            channels: Mapping[int, str] = {}
            if (
                read_channels is not None
                and device_id in unknown
                and any(may_be_load(obj) for _id, obj in own)
            ):
                channels = read_channels(device_id)
            objects.extend(
                replace(obj, channel_id=channels.get(object_id, obj.channel_id))
                for object_id, obj in own
            )
        # The devices sending on each group address, with the channel they do it from.
        senders: dict[int, set[tuple[int, str | None]]] = {}
        for obj in objects:
            if obj.sends and (ga_id := obj.sending_address) is not None:
                senders.setdefault(ga_id, set()).add((obj.device_id, obj.channel_id))

        def room_of(device_id: int) -> CandidateRoom | None:
            space = devices[device_id].space
            if space is None or space.space_type == CABINET:
                return None
            return CandidateRoom(space.id, space.name)

        candidates: list[FunctionCandidate] = []
        central = {ga.id for ga in addresses.values() if ga.central}
        for load in detect_loads(objects, central):
            ga_ids = [ga_id for ga_id, _role in load.group_addresses]
            if ga_ids[0] in assigned:
                continue
            placed = {
                device_id
                for ga_id in load.commands
                for device_id, channel_id in senders.get(ga_id, ())
                if (device_id, channel_id) != (load.device_id, load.channel_id)
            }
            if load.device_id in not_rail_mounted:
                placed.add(load.device_id)
            found = {room_of(device_id) for device_id in placed} - {None}
            rooms = sorted(filter(None, found), key=lambda room: (room.name, room.id))
            clear = rooms[0] if len(rooms) == 1 else None
            device = devices[load.device_id]
            members = [addresses[ga_id] for ga_id in ga_ids]
            candidates.append(
                FunctionCandidate(
                    device_id=load.device_id,
                    channel_id=load.channel_id,
                    name=next((ga.name for ga in members if ga.name), device.name),
                    function_type=load.function_type,
                    space_id=clear.id if clear is not None else None,
                    space_name=clear.name if clear is not None else "",
                    rooms=tuple(rooms),
                    device_name=device.name,
                    group_address_ids=ga_ids,
                    group_address_texts=[
                        f"{ga.name} ({format_ga(ga.address, style)})"
                        if ga.name
                        else format_ga(ga.address, style)
                        for ga in members
                    ],
                    roles=[role for _ga_id, role in load.group_addresses],
                )
            )
        candidates.sort(key=lambda c: (c.device_name, c.device_id, c.channel_id))
        return candidates

    def accept_function_candidate(
        self, project_id: str, candidate: FunctionCandidate
    ) -> int:
        """Create the suggested function and link its group addresses as one undoable step. Raises
        ``ValueError`` while its room is open, ``KeyError`` for an unknown one."""
        state = self._state(project_id)
        if candidate.space_id is None:
            raise ValueError("The function needs a room.")
        if state.session.get(Space, candidate.space_id) is None:
            raise KeyError(f"No space with id {candidate.space_id}")
        # Another type chosen for it may not have the role.
        known = {
            name for name, _dpt in FUNCTION_POINTS.get(candidate.function_type, ())
        }
        return self.create_function_with_group_addresses(
            project_id,
            candidate.space_id,
            candidate.function_type,
            candidate.name,
            [
                (ga_id, role if role in known else "")
                for ga_id, role in zip(
                    candidate.group_address_ids, candidate.roles, strict=True
                )
            ],
        )

    def create_function_with_group_addresses(
        self,
        project_id: str,
        space_id: int,
        function_type: str,
        name: str,
        group_addresses: Sequence[tuple[int, str]],
    ) -> int:
        """Create a building function with its ``group_addresses`` (ids and roles) as one undoable
        step; its id."""
        state = self._state(project_id)
        event = CreateFunctionWithGroupAddresses(
            space_id=space_id,
            function_type=function_type,
            name=name,
            group_address_ids=[ga_id for ga_id, _role in group_addresses],
            roles=[role for _ga_id, role in group_addresses],
            order=self._next_function_order(state, space_id),
        )
        state.store.append(event)
        assert event.function_id is not None
        return event.function_id

    def preview_function(
        self,
        project_id: str,
        installation: int,
        request: FunctionRequest,
        *,
        read_facts: Callable[[int], Mapping[int, GroupObjectFacts]] | None = None,
        read_channels: Callable[[int], Mapping[int, str]] | None = None,
    ) -> FunctionPreview:
        """What the building function of ``request`` would be: its group addresses, the links and
        what stands in the way (see :mod:`.function_preview`). Changes nothing.

        ``read_facts`` and ``read_channels`` give what the application of a device (by id) says
        about its group objects, by their id, for what the project does not store. Raises
        ``KeyError`` for an unknown space, group or group object, ``ValueError`` for a group that
        takes no group addresses in the style of the project, and for what
        :func:`.function_preview.preview_function` does not accept."""
        state = self._state(project_id)
        session = state.session
        inst = self._installation(state, installation)
        style = self._style(state)
        space = session.get(Space, request.space_id)
        if space is None or space.installation_id != inst.id:
            raise KeyError(f"No space with id {request.space_id}")
        groups: dict[int, GroupRange] = {}
        for range_id in (
            request.group_range_id,
            *(range_id for _role, range_id in request.group_range_ids),
        ):
            group = session.get(GroupRange, range_id)
            if group is None or group.installation_id != inst.id:
                raise KeyError(f"No group range with id {range_id}")
            if style is not GroupAddressStyle.FREE:
                start, end, _name = ranges_for(group.range_end, style)[-1]
                # An imported first group may start at 0 instead of 1.
                if group.range_end != end or group.range_start < start - 1:
                    raise ValueError(
                        "New group addresses go into a middle group"
                        if style is GroupAddressStyle.THREE_LEVEL
                        else "New group addresses go into a main group"
                    )
            groups[range_id] = group

        facts: dict[int, Mapping[int, GroupObjectFacts]] = {}

        def facts_of(device_id: int) -> Mapping[int, GroupObjectFacts]:
            if device_id not in facts:
                facts[device_id] = read_facts(device_id) if read_facts else {}
            return facts[device_id]

        def linked_object(row: ComObject, channel_id: str | None) -> LinkedObject:
            return _linked_object(
                row, channel_id, _links_of(row), facts_of(row.device_id)
            )

        devices: dict[int, Device] = {}
        linked: dict[int, GroupAddress] = {}
        for wanted in request.chosen:
            row = session.get(ComObject, wanted.com_object_id)
            if row is None:
                raise KeyError(f"No group object with id {wanted.com_object_id}")
            devices[row.device_id] = row.device
            linked.update(
                (link.group_address_id, link.group_address) for link in row.links
            )
        objects: dict[int, LinkedObject] = {}
        for device in devices.values():
            objects.update(_device_objects(device, facts_of(device.id), read_channels))

        # The first one when a group address is in several.
        functions = {
            ga_id: function_id
            for ga_id, function_id in session.query(
                FunctionGroupAddress.group_address_id, FunctionGroupAddress.function_id
            )
            .filter(FunctionGroupAddress.group_address_id.in_(linked))
            .order_by(FunctionGroupAddress.id.desc())
        }

        chosen_ids = {wanted.com_object_id for wanted in request.chosen}

        def known_address(ga: GroupAddress) -> KnownAddress:
            found = [
                (link.com_object_id, linked_object(link.com_object, None))
                for link in ga.links
            ]
            senders = {
                object_id: obj.device_id
                for object_id, obj in found
                if obj.sends and obj.sending_address == ga.id
            }
            # What only listens, also without an exact type: many old actuators have none.
            listeners = {
                object_id
                for object_id, obj in found
                if obj.only_receives
                and obj.device_id not in senders.values()
                and is_command_of(request.function_type, obj)
            }
            return KnownAddress(
                ga.address,
                ga.name,
                ga.datapoint_type,
                ga.central,
                1 if listeners <= chosen_ids else len(listeners),
                functions.get(ga.id),
                other_sender=any(
                    object_id in senders and not obj.write
                    for object_id, obj in found
                    if object_id not in chosen_ids
                ),
                others=any(object_id not in chosen_ids for object_id, _obj in found),
            )

        used = state.used_addresses.get(
            inst.id, lambda: self.used_group_addresses(project_id, installation)
        )
        names: dict[str, tuple[int, ...]] = {}
        for ga_id, ga_name in (
            session.query(GroupAddress.id, GroupAddress.name)
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(
                GroupRange.installation_id == inst.id,
                GroupAddress.name.in_(request.new_names),
            )
            .order_by(GroupAddress.address)
        ):
            names[ga_name] = (*names.get(ga_name, ()), ga_id)
        preview = preview_function(
            request,
            objects,
            {ga.id: known_address(ga) for ga in linked.values()},
            {
                range_id: {
                    place_in_group(address, group.range_start, style): address
                    for address in range(max(1, group.range_start), group.range_end + 1)
                    if address not in used
                }
                for range_id, group in groups.items()
            },
            sizes={
                object_id: known.object_size
                for device_id in devices
                for object_id, known in facts_of(device_id).items()
            },
            taken_names=names,
        )
        return replace(
            preview,
            addresses=tuple(
                replace(a, text=format_ga(a.address, style))
                if a.address is not None
                else a
                for a in preview.addresses
            ),
            space_name=space.name,
        )

    def told_function_roles(
        self,
        project_id: str,
        installation: int,
        *,
        read_facts: Callable[[int], Mapping[int, GroupObjectFacts]] | None = None,
        read_channels: Callable[[int], Mapping[int, str]] | None = None,
    ) -> dict[int, dict[int, frozenset[str]]]:
        """The roles the linked group objects tell of the group addresses of each function (by its
        id, then by that of the group address, see :func:`.function_preview.told_roles`). Only for
        functions with a role that is not certain without them (see
        :func:`.function_roles.link_roles`). ``read_facts`` and ``read_channels`` as for
        :meth:`preview_function`."""
        state = self._state(project_id)
        session = state.session
        inst = self._installation(state, installation)
        # By device: its objects, and their sizes.
        read: dict[int, tuple[dict[int, LinkedObject], dict[int, str]]] = {}

        def of_device(device: Device) -> tuple[dict[int, LinkedObject], dict[int, str]]:
            if device.id not in read:
                facts: Mapping[int, GroupObjectFacts] = (
                    read_facts(device.id) if read_facts else {}
                )
                read[device.id] = (
                    _device_objects(device, facts, read_channels),
                    {number: known.object_size for number, known in facts.items()},
                )
            return read[device.id]

        found: dict[int, dict[int, frozenset[str]]] = {}
        for function in (
            session.query(Function)
            .join(Space, Function.space_id == Space.id)
            .filter(
                Space.installation_id == inst.id,
                Function.function_type.in_(TOLD_TYPES),
            )
            .order_by(Function.id)
        ):
            links = sorted(function.group_addresses, key=lambda link: link.id)
            roles = link_roles(
                function.function_type,
                [(link.role, link.group_address.datapoint_type) for link in links],
            )
            if all(role.certain for role in roles):
                continue
            objects: dict[int, LinkedObject] = {}
            sizes: dict[int, str] = {}
            for link in links:
                for linked in link.group_address.links:
                    own, own_sizes = of_device(linked.com_object.device)
                    objects.update(own)
                    sizes.update(own_sizes)
            told = told_roles(
                function.function_type,
                {link.group_address_id for link in links},
                objects,
                sizes,
            )
            if told:
                found[function.id] = told
        return found

    # --- building spaces (location tree) ----------------------------------

    def create_space(
        self,
        project_id: str,
        installation: int,
        space_type: str,
        name: str,
        parent_id: int | None = None,
        usage: str = "",
        usage_text: str = "",
    ) -> int:
        """Create a building space (building/floor/room/…) under ``parent_id`` (or at the top level
        when ``None``), a room with its ``usage`` (a SpaceUsage id) and its text. New siblings are
        appended after the existing ones; returns the new id."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        parent = state.session.get(Space, parent_id) if parent_id is not None else None
        if parent_id is not None and parent is None:
            raise KeyError(f"No space with id {parent_id}")
        check_child(parent.space_type if parent is not None else None, space_type)
        highest = (
            state.session.query(func.max(Space.order))
            .filter(Space.installation_id == inst.id, Space.parent_id == parent_id)
            .scalar()
        )
        order = highest + 1 if highest is not None else 0
        event = CreateSpace(
            installation_id=inst.id,
            space_type=space_type,
            name=name,
            parent_id=parent_id,
            order=order,
            usage=usage,
            usage_text=usage_text,
        )
        state.store.append(event)
        assert event.space_id is not None
        return event.space_id

    def give_missing_puids(self, project_id: str) -> None:
        """Give every space and function without a ``Puid`` one: a number that stays with it
        through export and import, and that no other element gets. One added here has it from the
        start; one of an older project, or added by an earlier version of the editor, has none.
        No undo step."""
        self._state(project_id).store.give_missing_puids()

    def rename_space(self, project_id: str, space_id: int, name: str) -> None:
        state = self._state(project_id)
        space = state.session.get(Space, space_id)
        if space is not None and space.name == name:
            return
        state.store.append(RenameSpace(space_id=space_id, name=name))

    def set_space_number(self, project_id: str, space_id: int, number: str) -> None:
        """Set the number of a space, a free text."""
        self._state(project_id).store.append(
            SetSpaceNumber(space_id=space_id, number=number)
        )

    def set_space_usage(
        self, project_id: str, space_id: int, usage: str, usage_text: str = ""
    ) -> None:
        """Set a room's use: a SpaceUsage id of the master data, or "" for none, with its text."""
        self._state(project_id).store.append(
            SetSpaceUsage(space_id=space_id, usage=usage, usage_text=usage_text)
        )

    def set_space_default_line(
        self, project_id: str, space_id: int, line_id: int | None
    ) -> None:
        """Set a space's Current Line, or clear it with ``line_id`` None. Raises ``ValueError``
        for an unknown space, or a line that is not in the space's installation."""
        state = self._state(project_id)
        space = state.session.get(Space, space_id)
        if space is None:
            raise ValueError(f"unknown space {space_id}")
        if line_id is not None:
            line = state.session.get(Line, line_id)
            if line is None or line.area.installation_id != space.installation_id:
                raise ValueError(f"unknown line {line_id}")
        if space.default_line_id == line_id:
            return
        state.store.append(SetSpaceDefaultLine(space_id=space_id, line_id=line_id))

    def current_line(self, project_id: str, space_id: int) -> CurrentLine | None:
        """The Current Line of a space: its own, else that of the nearest space above it that has
        one; None when none has. ``CurrentLine.space_id`` is the space that sets it."""
        space = self._state(project_id).session.get(Space, space_id)
        while space is not None:
            if space.default_line_id is not None:
                return CurrentLine(line_id=space.default_line_id, space_id=space.id)
            space = space.parent
        return None

    def current_line_segment(self, project_id: str, space_id: int) -> int | None:
        """The main segment of the space's Current Line (see :meth:`current_line`), where a device
        added to the space is placed; None when the space has no Current Line."""
        current = self.current_line(project_id, space_id)
        if current is None:
            return None
        line = self._state(project_id).session.get(Line, current.line_id)
        if line is None or not line.segments:
            return None
        return min(line.segments, key=lambda s: (s.number, s.id)).id

    def set_space_description(
        self, project_id: str, space_id: int, description: str
    ) -> None:
        self._state(project_id).store.append(
            SetSpaceDescription(space_id=space_id, description=description)
        )

    def move_space(
        self, project_id: str, space_id: int, new_parent_id: int | None
    ) -> None:
        """Put a space below another one (``new_parent_id`` None: at the top level). Raises
        ``SpaceRuleError`` for a target that cannot hold its type (see
        :func:`.space_rules.check_child`) or that is the space itself or below it, ``KeyError``
        for an unknown space."""
        state = self._state(project_id)
        space = state.session.get(Space, space_id)
        target = (
            state.session.get(Space, new_parent_id)
            if new_parent_id is not None
            else None
        )
        if space is None or (new_parent_id is not None and target is None):
            raise KeyError(
                f"No space with id {space_id if space is None else new_parent_id}"
            )
        ancestor = target
        while ancestor is not None:
            if ancestor.id == space_id:
                raise SpaceRuleError("target_is_child")
            ancestor = ancestor.parent
        check_child(target.space_type if target is not None else None, space.space_type)
        if space.parent_id == new_parent_id:
            return
        state.store.append(MoveSpace(space_id=space_id, new_parent_id=new_parent_id))

    def remove_space(self, project_id: str, space_id: int) -> None:
        self._state(project_id).store.append(RemoveSpace(target_id=space_id))

    # --- trades ---------------------------------------------------------------------------

    def trade_tree(self, project_id: str, installation: int) -> list[TradeInfo]:
        """The installation's trades (top level first, each with its sub-trades and devices)."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        session = state.session
        # As plain values, see space_tree.
        in_trades = Device.id.in_(select(TradeDevice.device_id))
        devices = {d.info.id: d.info for d in self._placed_devices(state, in_trades)}
        members: dict[int, list[TradeDeviceInfo]] = {}
        for trade_id, link_id, device_id in session.query(
            TradeDevice.trade_id, TradeDevice.id, TradeDevice.device_id
        ).order_by(TradeDevice.order, TradeDevice.id):
            members.setdefault(trade_id, []).append(
                TradeDeviceInfo(link_id, devices[device_id])
            )
        top: list[TradeInfo] = []
        below: dict[int, list[TradeInfo]] = {}
        for (
            trade_id,
            parent_id,
            installation_id,
            name,
            number,
            description,
        ) in session.query(
            Trade.id,
            Trade.parent_id,
            Trade.installation_id,
            Trade.name,
            Trade.number,
            Trade.description,
        ).order_by(Trade.order, Trade.id):
            info = TradeInfo(
                id=trade_id,
                name=name,
                number=number,
                description=description,
                children=below.setdefault(trade_id, []),
                devices=members.get(trade_id, []),
            )
            if parent_id is not None:
                below.setdefault(parent_id, []).append(info)
            elif installation_id == inst.id:
                top.append(info)
        return top

    def create_trade(
        self,
        project_id: str,
        installation: int,
        name: str,
        parent_id: int | None = None,
    ) -> int:
        """Create a trade below ``parent_id`` (at the top level for None), after its siblings;
        returns its id. Raises ``KeyError`` for an unknown parent."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        if parent_id is not None and state.session.get(Trade, parent_id) is None:
            raise KeyError(f"No trade with id {parent_id}")
        event = CreateTrade(
            installation_id=inst.id,
            name=name,
            parent_id=parent_id,
            order=self._next_trade_order(state, inst.id, parent_id),
        )
        state.store.append(event)
        assert event.trade_id is not None
        return event.trade_id

    @staticmethod
    def _next_trade_order(
        state: _Open, installation_id: int, parent_id: int | None
    ) -> int:
        highest = (
            state.session.query(func.max(Trade.order))
            .filter(
                Trade.installation_id == installation_id, Trade.parent_id == parent_id
            )
            .scalar()
        )
        return highest + 1 if highest is not None else 0

    def set_trade_field(
        self, project_id: str, trade_id: int, field: str, value: str
    ) -> None:
        """Set a trade's ``field`` ("name", "number" or "description"); one undo step, none when
        it does not change. Raises ``KeyError`` for an unknown trade, ``ValueError`` for another
        field."""
        if field not in TRADE_FIELDS:
            raise ValueError(f"Unknown trade field {field!r}")
        state = self._state(project_id)
        trade = state.session.get(Trade, trade_id)
        if trade is None:
            raise KeyError(f"No trade with id {trade_id}")
        if getattr(trade, field) != value:
            state.store.append(
                SetTradeField(trade_id=trade_id, field=field, value=value)
            )

    def move_trade(
        self, project_id: str, trade_id: int, new_parent_id: int | None
    ) -> None:
        """Put a trade below another one (None: at the top level), after its new siblings.
        Raises ``ValueError`` for a move into itself or a trade below it, ``KeyError`` for an
        unknown trade."""
        state = self._state(project_id)
        trade = state.session.get(Trade, trade_id)
        if trade is None:
            raise KeyError(f"No trade with id {trade_id}")
        ancestor = (
            state.session.get(Trade, new_parent_id)
            if new_parent_id is not None
            else None
        )
        if new_parent_id is not None and ancestor is None:
            raise KeyError(f"No trade with id {new_parent_id}")
        while ancestor is not None:
            if ancestor.id == trade_id:
                raise ValueError("cannot move a trade into itself or a trade below it")
            ancestor = ancestor.parent
        if trade.parent_id == new_parent_id:
            return
        state.store.append(
            MoveTrade(
                trade_id=trade_id,
                new_parent_id=new_parent_id,
                new_order=self._next_trade_order(
                    state, trade.installation_id, new_parent_id
                ),
            )
        )

    def remove_trade(self, project_id: str, trade_id: int) -> None:
        """Delete a trade with its sub-trades; their devices stay in the project."""
        self._state(project_id).store.append(RemoveTrade(target_id=trade_id))

    def add_trade_device(
        self,
        project_id: str,
        trade_id: int,
        device_id: int,
        *,
        order: int | None = None,
    ) -> None:
        """Put a device into a trade, out of the one it was in (a device is in one trade at
        most); one undo step, nothing when it is in that trade already. It comes last, or at
        ``order``, the place of a device it replaces. Raises ``KeyError`` for an unknown trade
        or device."""
        state = self._state(project_id)
        trade = state.session.get(Trade, trade_id)
        if trade is None:
            raise KeyError(f"No trade with id {trade_id}")
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        if any(link.device_id == device_id for link in trade.devices):
            return
        if order is None:
            order = max((link.order for link in trade.devices), default=-1) + 1
        events: list[Event] = [
            RemoveTradeDevice(target_id=link.id) for link in device.trade_links
        ]
        events.append(
            AddTradeDevice(trade_id=trade_id, device_id=device_id, order=order)
        )
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def remove_trade_device(
        self, project_id: str, trade_id: int, device_id: int
    ) -> None:
        """Take a device out of a trade (the device stays in the project)."""
        state = self._state(project_id)
        trade = state.session.get(Trade, trade_id)
        link = next(
            (
                ln
                for ln in (trade.devices if trade else [])
                if ln.device_id == device_id
            ),
            None,
        )
        if link is not None:
            state.store.append(RemoveTradeDevice(target_id=link.id))

    def set_device_space(
        self, project_id: str, device_id: int, space_id: int | None
    ) -> None:
        """Assign a device to a space (a stairway, room, corridor or cabinet), or unassign it
        (``space_id`` ``None``). Raises ``SpaceRuleError`` for a space that holds no devices,
        ``KeyError`` for an unknown space."""
        state = self._state(project_id)
        if space_id is not None:
            space = state.session.get(Space, space_id)
            if space is None:
                raise KeyError(f"No space with id {space_id}")
            if not holds_devices(space.space_type):
                raise SpaceRuleError("no_devices")
        device = state.session.get(Device, device_id)
        if device is not None and device.space_id == space_id:
            return
        state.store.append(SetDeviceSpace(device_id=device_id, space_id=space_id))

    def set_device_commissioning(
        self,
        project_id: str,
        device_id: int,
        *,
        serial_number: str | None = None,
        last_download: str | None = None,
        individual_address_loaded: bool | None = None,
        application_program_loaded: bool | None = None,
        communication_part_loaded: bool | None = None,
        medium_config_loaded: bool | None = None,
        parameters_loaded: bool | None = None,
        mac_address: str | None = None,
        download: bool = False,
        ip_address: str | None = None,
        clear_load_data: bool = False,
        clear_network: bool = False,
        binary_updates: Mapping[str, tuple[bytes, bytes]] | None = None,
        filter_table_digest: str | None = None,
        same_device: bool = False,
    ) -> None:
        """Update a device's commissioning state (loaded ticks, serial, last download, the MAC
        address read from an IP device and the IP address it was found at).

        Each field is optional; ``None`` leaves it unchanged. Typically called after programming to
        record what was loaded (``download``: then its "Last Modified" stays), and by the
        importer's round-trip (the ``.knxproj`` carries it). After an unload, ``clear_load_data``
        and ``clear_network`` clear what the device no longer holds (see
        :class:`SetDeviceCommissioning`). ``filter_table_digest``: of the filter table a download
        wrote into a coupler. Another serial number is that of another device, which does not
        hold the loaded keys: they are kept for the old number, unless the new one was read from
        the ``same_device``, reached with them."""
        state = self._state(project_id)
        events: list[Event] = []
        # Only stored images to update need the device; the commissioning record alone is
        # appended as before (applying it to a device that is gone does nothing).
        device = self._require_device(state, device_id) if binary_updates else None
        for name, (expected, data) in (binary_updates or {}).items():
            assert device is not None
            row = next((r for r in device.binary_data if r.name == name), None)
            if row is None or bytes(row.data or b"") != expected:
                raise ValueError("Device configuration changed while programming")
            events.append(
                UpsertDeviceBinaryData(
                    device_id=device_id,
                    name=name,
                    data=data,
                    ref_id=row.ref_id,
                    do_not_copy=row.do_not_copy,
                    download=download,
                )
            )
        events.append(
            SetDeviceCommissioning(
                device_id=device_id,
                serial_number=serial_number,
                last_download=last_download,
                individual_address_loaded=individual_address_loaded,
                application_program_loaded=application_program_loaded,
                communication_part_loaded=communication_part_loaded,
                medium_config_loaded=medium_config_loaded,
                parameters_loaded=parameters_loaded,
                mac_address=mac_address,
                download=download,
                ip_address=ip_address,
                clear_load_data=clear_load_data,
                clear_network=clear_network,
                filter_table_digest=filter_table_digest,
                same_device=same_device,
            )
        )
        state.store.append(
            CompositeEvent(events=events) if binary_updates else events[0]
        )

    # --- remove / rename / move -------------------------------------------

    def set_device_ip_config(
        self,
        project_id: str,
        device_id: int,
        *,
        assign: str | None = None,
        ip_address: str | None = None,
        subnet_mask: str | None = None,
        default_gateway: str | None = None,
        tool_managed: bool = True,
        label: str | None = None,
    ) -> bool:
        """Change the IP settings of an IP device in one undo step; ``None`` leaves a value. One
        that is never right raises ``IpSettingsError``, a ``ValueError`` (see
        :func:`~xknxeditor.proj.core.ip_settings.check_values`).

        ``assign`` is "Auto" or "Fixed"; the addresses are read by
        :func:`~xknxeditor.proj.core.ip_settings.parse_ipv4` and stored dotted. Changing
        ``assign`` keeps the addresses. When the application leaves its IP configuration to the
        tool (``tool_managed``), a fixed assignment and the way back to an automatic one mark
        the IP configuration as not downloaded. Returns whether anything changed. Raises
        ``ValueError`` for an unknown assignment or an address that cannot be read."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        current = device.ip_config or {}
        if assign is not None and assign not in ASSIGNMENTS:
            raise ValueError(f"unknown IP assignment: {assign!r}")
        old_assign = current.get("Assign") or ASSIGN_AUTO
        new_assign = assign or old_assign
        new = {
            key: None if value is None else parse_ipv4(value)
            for key, value in (
                ("IPAddress", ip_address),
                ("SubnetMask", subnet_mask),
                ("DefaultGateway", default_gateway),
            )
        }
        check_values(
            ip_address=new["IPAddress"],
            subnet_mask=new["SubnetMask"],
            default_gateway=new["DefaultGateway"],
            fixed=tool_managed and new_assign == ASSIGN_FIXED,
        )
        addresses = {
            key: current.get(key) if value is None else value
            for key, value in new.items()
        }
        if new_assign == old_assign and all(
            addresses[key] == current.get(key) for key in addresses
        ):
            return False
        state.store.append(
            SetDeviceIpConfig(
                device_id=device_id,
                assign=new_assign,
                ip_address=addresses["IPAddress"],
                subnet_mask=addresses["SubnetMask"],
                default_gateway=addresses["DefaultGateway"],
                clear_medium_config=tool_managed
                and ASSIGN_FIXED in (old_assign, new_assign),
                label=label,
            )
        )
        return True

    def remove_device(self, project_id: str, device_id: int) -> None:
        self._state(project_id).store.append(RemoveDevice(target_id=device_id))

    def remove_area(self, project_id: str, area_id: int) -> None:
        self._state(project_id).store.append(RemoveArea(target_id=area_id))

    def remove_line(self, project_id: str, line_id: int) -> None:
        self._state(project_id).store.append(RemoveLine(target_id=line_id))

    def remove_segment(self, project_id: str, segment_id: int) -> None:
        """Remove a sub-segment with its devices. Raises ``MediumError`` for a line's main
        segment."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is not None and _main_segment(segment.line).id == segment.id:
            raise MediumError("main_segment")
        state.store.append(RemoveSegment(target_id=segment_id))

    def remove_group_address(self, project_id: str, group_address_id: int) -> None:
        """Remove a group address with its links (see :meth:`_keep_senders`)."""
        self.remove_group_addresses(project_id, [group_address_id])

    def remove_group_addresses(
        self, project_id: str, group_address_ids: Collection[int]
    ) -> None:
        """Remove group addresses with their links as one step (see :meth:`_keep_senders`)."""
        state = self._state(project_id)
        removed = {
            link_id
            for ids in portions(group_address_ids)
            for (link_id,) in state.session.query(ComObjectLink.id).filter(
                ComObjectLink.group_address_id.in_(ids)
            )
        }
        self._append_keeping_senders(
            state, [RemoveGroupAddress(target_id=i) for i in group_address_ids], removed
        )

    def unlink_com_object(
        self, project_id: str, link_id: int, *, target: str = ""
    ) -> None:
        """Remove a group object's link; ``target`` names the group object in the history. When
        it was the object's sending link, the object's first other link becomes the sending one
        in the same step (see :meth:`_keep_senders`)."""
        state = self._state(project_id)
        self._append_keeping_senders(
            state, [UnlinkComObject(target_id=link_id, target=target)], {link_id}
        )

    def _append_keeping_senders(
        self, state: _Open, events: Sequence[Event], removed_links: set[int]
    ) -> None:
        """Append ``events``, which remove ``removed_links``, with the sending links they take
        from group objects that keep other links (see :meth:`_keep_senders`) as one step."""
        self._append_together(
            state, [*events, *self._keep_senders(state, removed_links)]
        )

    @staticmethod
    def _append_together(state: _Open, events: list[Event]) -> None:
        """Append ``events`` as one step; none when there is none."""
        if events:
            state.store.append(
                events[0] if len(events) == 1 else CompositeEvent(events=events)
            )

    @staticmethod
    def _keep_senders(state: _Open, removed_links: set[int]) -> list[Event]:
        """A linked group object always sends on one of its group addresses: for each object
        that loses its sending link among ``removed_links`` but keeps others, the event that
        makes the first of those (in link order) its sending link."""
        objects = {
            com_object_id
            for ids in portions(removed_links)
            for (com_object_id,) in state.session.query(ComObjectLink.com_object_id)
            .filter(ComObjectLink.id.in_(ids))
            .filter(ComObjectLink.is_sending.is_(True))
        }
        # Each object's first remaining link, and whether one of them sends.
        remaining: dict[int, tuple[int, bool]] = {}
        for ids in portions(objects):
            for link_id, com_object_id, is_sending in (
                state.session.query(
                    ComObjectLink.id,
                    ComObjectLink.com_object_id,
                    ComObjectLink.is_sending,
                )
                .filter(ComObjectLink.com_object_id.in_(ids))
                .order_by(ComObjectLink.id)
            ):
                if link_id not in removed_links:
                    first, sends = remaining.get(com_object_id, (link_id, False))
                    remaining[com_object_id] = first, sends or is_sending
        return [
            SetComObjectSending(link_id=first)
            for _com_object_id, (first, sends) in sorted(remaining.items())
            if not sends
        ]

    def devices_affected_by_commissioning(
        self, project_id: str, device_id: int, *, activating: bool
    ) -> set[int]:
        """Devices affected by a secure commissioning change, even if not yet loaded."""
        return devices_affected_by_commissioning(
            self._state(project_id).session, device_id, activating=activating
        )

    def devices_affected_by_link(
        self, project_id: str, com_object_id: int, group_address_id: int
    ) -> set[int]:
        """Devices whose communication tables would change on linking or unlinking."""
        return devices_affected_by_link(
            self._state(project_id).session, com_object_id, group_address_id
        )

    def devices_affected_by_unlink(self, project_id: str, link_id: int) -> set[int]:
        """Resolve both ends from the link being removed."""
        link = self._state(project_id).session.get(ComObjectLink, link_id)
        if link is None:
            return set()
        return self.devices_affected_by_link(
            project_id, link.com_object_id, link.group_address_id
        )

    def com_object_of_link(self, project_id: str, link_id: int) -> int | None:
        """The group object a link belongs to, ``None`` for an unknown link."""
        link = self._state(project_id).session.get(ComObjectLink, link_id)
        return None if link is None else link.com_object_id

    def rename_area(self, project_id: str, area_id: int, name: str) -> None:
        self._state(project_id).store.append(RenameArea(area_id=area_id, name=name))

    def set_project_name(self, project_id: str, name: str) -> None:
        self._state(project_id).store.append(
            SetProjectName(project_id=project_id, name=name)
        )

    def project_code_page(self, project_id: str) -> str | None:
        """The project's ``CodePage`` (a ``knx:TextEncoding_t`` value such as ``iso-8859-1``), or
        ``None`` for the system language."""
        return (self.project(project_id).extra_attributes or {}).get("CodePage")

    def project_user_file(self, project_id: str, filename: str) -> bytes | None:
        from .user_files import read_user_file

        return read_user_file(self.project(project_id), filename)

    def set_project_user_file(
        self, project_id: str, filename: str, data: bytes, *, label: str
    ) -> None:
        """Store a shared attachment and its metadata as one undo step."""
        from .events import SetProjectUserFile

        if self.project_user_file(project_id, filename) == data:
            return
        self._state(project_id).store.append(
            CompositeEvent(
                events=[
                    SetProjectUserFile(
                        project_id, filename, base64.b64encode(data).decode("ascii")
                    )
                ],
                label=label,
            )
        )

    def set_project_code_page(self, project_id: str, code_page: str | None) -> None:
        """Set the project's ``CodePage`` (one undo step); ``None`` is the system language. Raises
        :class:`ValueError` for a value the project schema does not know."""
        if code_page is not None and code_page not in {e.value for e in TextEncoding}:
            raise ValueError(f"unknown code page {code_page!r}")
        if code_page == self.project_code_page(project_id):
            return
        self._state(project_id).store.append(
            SetProjectCodePage(project_id=project_id, code_page=code_page)
        )

    def set_project_password(self, project_id: str, password: str | None) -> None:
        """Set or change the project password, or remove it with ``None``. Every secret of the
        project, the undo history included, is encrypted again with the new password (or stored in
        the clear without one), so this is not an undoable step. A project with KNX Secure data
        keeps a password, also with such data in its history only: removing it raises
        :class:`ValueError`. It changes the project's "Last Modified"."""
        self._store_password(project_id, password, stamp=True)

    def _store_password(
        self, project_id: str, password: str | None, *, stamp: bool
    ) -> None:
        """:meth:`set_project_password`; with ``stamp`` False the project's "Last Modified" stays
        (a password kept in the clear by an earlier build, protected on open)."""
        state = self._state(project_id)
        # Encrypting again with the key another editor has replaced would destroy the secrets.
        state.store.require_unchanged()
        if not password and has_secure_data(state.session):
            raise ValueError("a project with KNX Secure data needs a password")
        # A project without a password has nothing to lose.
        if (
            not password
            and state.cipher is not None
            and history_has_secure_data(state.session)
        ):
            raise ValueError(
                "the history of the project holds KNX Secure keys, which need its password"
            )
        salt = new_salt() if password else None
        cipher = ProjectCipher.derive(password, salt) if password and salt else None
        try:
            recrypt(state.session, state.cipher, cipher)
            project = state.session.query(Project).one()
            project.password_salt = salt
            project.password_check = cipher.check_value() if cipher else None
            if stamp:
                stamp_project(state.session)
            state.store.commit_history()
        except Exception:
            state.session.rollback()
            raise
        state.cipher = cipher
        state.password = password or None

    def is_password_protected(self, project_id: str) -> bool:
        return self._state(project_id).cipher is not None

    def project_password(self, project_id: str) -> str | None:
        """The password of the open project, ``None`` when it is not protected."""
        return self._state(project_id).password

    def needs_password(self, project_id: str) -> bool:
        """Whether the project holds KNX Secure data but no password protects it yet."""
        state = self._state(project_id)
        return state.cipher is None and has_secure_data(state.session)

    def reveal(self, project_id: str, data: bytes) -> bytes:
        """Serialized XML of the project with its encrypted secrets in the clear."""
        cipher = self._state(project_id).cipher
        return cipher.reveal(data) if cipher is not None else data

    def has_secure_data(self, project_id: str) -> bool:
        """Whether the project holds KNX Secure data (see :func:`project_secrets.has_secure_data`)."""
        return has_secure_data(self._state(project_id).session)

    def history_has_secure_data(self, project_id: str) -> bool:
        """Whether the undo history holds KNX Secure keys, which only the project password
        protects (see :func:`project_secrets.history_has_secure_data`)."""
        return history_has_secure_data(self._state(project_id).session)

    def device_certificates(self, project_id: str) -> dict[str, Fdsk]:
        """The project's device certificates by serial number (base64, as on the devices), without
        those that cannot be used (see :func:`~xknxeditor.proj.core.fdsk.parse_certificate`)."""
        state = self._state(project_id)
        project = state.session.query(Project).one()
        raw = (project.info_subtrees or {}).get("DeviceCertificates")
        if not raw:
            return {}
        result: dict[str, Fdsk] = {}
        for element in ET.fromstring(raw).iter("DeviceCertificate"):
            serial, code = element.get("SerialNumber"), element.get("FDSK")
            if not serial or not code:
                continue
            if state.cipher is not None:
                code = state.cipher.value(code) or ""
            try:
                result[serial] = parse_certificate(serial, code)
            except InvalidFdskError:
                continue
        return result

    def device_serials(
        self, project_id: str, serials: Iterable[bytes]
    ) -> dict[int, bytes]:
        """The devices with one of the given serial numbers, by device id."""
        encoded = {base64.b64encode(sn).decode("ascii"): sn for sn in serials}
        session = self._state(project_id).session
        return {
            node_id: encoded[serial]
            for batch in itertools.batched(encoded, 10_000, strict=False)
            for node_id, serial in session.query(
                Device.id, Device.serial_number
            ).filter(Device.serial_number.in_(batch))
        }

    def remove_device_certificate(self, project_id: str, serial_number: bytes) -> None:
        """Remove the device certificate of ``serial_number`` (one undo step)."""
        state = self._state(project_id)
        project = state.session.query(Project).one()
        raw = (project.info_subtrees or {}).get("DeviceCertificates")
        if not raw:
            return
        root = ET.fromstring(raw)
        serial = base64.b64encode(serial_number).decode("ascii")
        removed = [e for e in root if e.get("SerialNumber") == serial]
        if not removed:
            return
        for element in removed:
            root.remove(element)
        state.store.append(
            SetDeviceCertificates(
                project_id=project.id,
                certificates=ET.tostring(root, encoding="unicode"),
            )
        )

    def add_device_certificate(self, project_id: str, code: str) -> Fdsk:
        """Add (or replace) the certificate of the device with the serial number in the FDSK label
        ``code``; the FDSK is stored encrypted, so the project needs a password
        (:class:`ProjectPasswordRequired` otherwise). A certificate the project has already stays
        as it is, also in the form ETS wrote. Raises ``InvalidFdskError`` for a bad code."""
        state = self._state(project_id)
        fdsk = parse_fdsk(code)
        if state.cipher is None:
            raise ProjectPasswordRequired("an FDSK is stored with the project password")
        project = state.session.query(Project).one()
        raw = (project.info_subtrees or {}).get("DeviceCertificates")
        root = ET.fromstring(raw) if raw else ET.Element("DeviceCertificates")
        serial = base64.b64encode(fdsk.serial_number).decode("ascii")
        same = [e for e in root if e.get("SerialNumber") == serial]
        if len(same) == 1 and self.device_certificates(project_id).get(serial) == fdsk:
            return fdsk
        for element in same:
            root.remove(element)
        ET.SubElement(
            root,
            "DeviceCertificate",
            SerialNumber=serial,
            FDSK=state.cipher.seal(fdsk.label),
        )
        state.store.append(
            SetDeviceCertificates(
                project_id=project.id,
                certificates=ET.tostring(root, encoding="unicode"),
            )
        )
        return fdsk

    def installation_attributes(self, project_id: str) -> dict[str, str]:
        """The installation's attributes kept from the import (e.g. its IP routing settings)."""
        installation = self._state(project_id).session.query(Installation).first()
        return dict(installation.extra_attributes or {}) if installation else {}

    def set_ip_routing(
        self,
        project_id: str,
        *,
        latency: int | None = None,
        multicast_address: str | None = None,
        latency_devices: Collection[int] = (),
        multicast_devices: Collection[int] = (),
    ) -> None:
        """Set the IP routing of the installation's backbone: the network ``latency`` tolerance
        (milliseconds, ``IPRoutingLatencyTolerance``) and the routing ``multicast_address``
        (``IPRoutingMulticastAddress``, a multicast IPv4 address). Each is an undo step; the
        default multicast address is stored as no address. ``latency_devices`` and
        ``multicast_devices`` are those whose download writes the value: they do not hold a new
        one, so their medium configuration counts as not loaded. The value there is, also by
        default, changes nothing. Raises ``ValueError`` for a latency that is not positive or an
        address that is not a multicast one."""
        state = self._state(project_id)
        installation = state.session.query(Installation).first()
        if installation is None:
            raise KeyError("The project has no installation")
        attributes = installation.extra_attributes or {}
        changes: list[tuple[str, str | None, str, Collection[int]]] = []
        if latency is not None:
            if not 0 < latency <= 0xFFFF:
                raise ValueError(f"Invalid network latency {latency}")
            changes.append(
                (
                    "IPRoutingLatencyTolerance",
                    str(latency),
                    str(DEFAULT_LATENCY),
                    latency_devices,
                )
            )
        if multicast_address is not None:
            try:
                parsed = ipaddress.IPv4Address(multicast_address.strip())
            except ValueError as exc:
                raise ValueError(
                    f"Invalid multicast address {multicast_address!r}"
                ) from exc
            if not parsed.is_multicast:
                raise ValueError(f"Invalid multicast address {multicast_address!r}")
            value = str(parsed)
            changes.append(
                (
                    "IPRoutingMulticastAddress",
                    None if value == DEFAULT_MULTICAST_ADDRESS else value,
                    DEFAULT_MULTICAST_ADDRESS,
                    multicast_devices,
                )
            )
        for name, value, default, devices in changes:
            if (attributes.get(name) or default) != (value or default):
                state.store.append(
                    SetInstallationAttribute(
                        installation_id=installation.id,
                        name=name,
                        value=value,
                        devices=sorted(devices),
                    )
                )

    def set_segment_bus_access(
        self, project_id: str, segment_id: int, parameter: str | None
    ) -> None:
        """Set the bus connection of a segment (the main segment's is its line's): the
        ``Parameter`` of its ``<BusAccess>`` ("Type=IpTunneling;HostAddress=…"), None for
        "Automatic". One undo step; nothing when it does not change. Raises ``KeyError`` for an
        unknown segment."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        bus_access = None if not parameter else {"Name": "", "Parameter": parameter}
        if (segment.bus_access or None) == bus_access:
            return
        state.store.append(
            SetSegmentBusAccess(segment_id=segment_id, bus_access=bus_access)
        )

    def backbone_security(self, project_id: str) -> str | None:
        """The installation's KNX IP Secure routing setting (``@IPRoutingBackboneSecurity``:
        ``"On"``/``"Off"``, ``None`` = Auto, secured once it has a backbone key)."""
        return self.installation_attributes(project_id).get("IPRoutingBackboneSecurity")

    def set_backbone_security(
        self, project_id: str, mode: str | None, devices: Collection[int] = ()
    ) -> None:
        """Set the installation's KNX IP Secure routing (``"On"``/``"Off"``/``None`` = Auto). On
        gives it a backbone key when it has none (see :meth:`ensure_backbone_key`), so without a
        project password it is refused. Stored directly: devices may hold the key. It changes the
        project's "Last Modified". ``devices`` are those whose download writes the backbone key:
        once the backbone is secured or switched off, they do not have it so, and their medium
        configuration counts as not loaded."""
        if mode not in (None, "Auto", "On", "Off"):
            raise ValueError(f"Unknown backbone security {mode!r}")
        state = self._state(project_id)
        state.store.require_unchanged()
        installation = state.session.query(Installation).first()
        if installation is None:
            raise KeyError("The project has no installation")
        attributes = dict(installation.extra_attributes or {})
        secured = _backbone_secured(attributes)
        if (
            mode == "On"
            and state.cipher is None
            and not attributes.get("IPRoutingBackboneKey")
        ):
            raise ProjectPasswordRequired(_BACKBONE_KEY_NEEDS_PASSWORD)
        if mode in (None, "Auto"):
            attributes.pop("IPRoutingBackboneSecurity", None)
        else:
            attributes["IPRoutingBackboneSecurity"] = mode
        if (now := _backbone_secured(attributes)) is not None and now != secured:
            self._backbone_security_changed(state, devices)
        installation.extra_attributes = attributes
        stamp_project(state.session)
        state.store.commit_history()
        if mode == "On":
            self.ensure_backbone_key(project_id, devices)

    def _backbone_security_changed(self, state: _Open, devices: Iterable[int]) -> None:
        for device_id in devices:
            device = state.session.get(Device, device_id)
            if device is not None:
                self._ip_secure_changed(device)

    def ensure_backbone_key(
        self, project_id: str, devices: Collection[int] = ()
    ) -> bool:
        """Give the installation a random KNX IP Secure backbone key when it has none and its
        routing security is not switched off; stored encrypted (the project needs a password).
        ``True`` when one was made: ``devices``, those whose download writes it, do not hold it
        (see :meth:`set_backbone_security`)."""
        state = self._state(project_id)
        installation = state.session.query(Installation).first()
        if installation is None:
            return False
        attributes = dict(installation.extra_attributes or {})
        if attributes.get("IPRoutingBackboneKey"):
            return False
        if attributes.get("IPRoutingBackboneSecurity") == "Off":
            return False
        if state.cipher is None:
            raise ProjectPasswordRequired(_BACKBONE_KEY_NEEDS_PASSWORD)
        state.store.require_same_password()
        attributes["IPRoutingBackboneKey"] = state.cipher.seal(
            base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        )
        self._backbone_security_changed(state, devices)
        installation.extra_attributes = attributes
        state.session.commit()
        return True

    def ip_backbone_key(self, project_id: str) -> bytes | None:
        """The installation's KNX IP Secure routing backbone key (16 octets), decrypted, or
        ``None`` when the project has none."""
        state = self._state(project_id)
        installation = state.session.query(Installation).first()
        attrs = installation.extra_attributes if installation is not None else None
        value = (attrs or {}).get("IPRoutingBackboneKey")
        if value and state.cipher is not None:
            value = state.cipher.value(value)
        return _key(value)

    def bcu_key(self, project_id: str) -> int:
        """The installation's access key (``BCUKey``) devices with access protection are
        authorized with, decrypted; the free access key 0xFFFFFFFF when the project has none."""
        state = self._state(project_id)
        installation = state.session.query(Installation).first()
        attrs = installation.extra_attributes if installation is not None else None
        value = (attrs or {}).get("BCUKey")
        if value and state.cipher is not None:
            value = state.cipher.value(value)
        try:
            key = int(value or "")
        except ValueError:
            return _FREE_ACCESS_KEY
        return key if 0 <= key <= _FREE_ACCESS_KEY else _FREE_ACCESS_KEY

    def ip_secrets(self, project_id: str, device_id: int) -> IpSecrets:
        """The device's KNX IP Secure passwords from its ``<Security>`` and ``<BusInterfaces>``."""
        state = self._state(project_id)
        device = state.session.get(Device, device_id)
        if device is None:
            return IpSecrets()

        def clear(value: str | None) -> str | None:
            if value and state.cipher is not None:
                value = state.cipher.value(value)
            return value or None

        attributes = security_attributes(device)
        bus_interfaces = [
            IpBusInterface(
                ref_id=element.get("RefId", ""),
                password=clear(element.get("Password")),
                secure=ip_secure.stored_secure(element),
            )
            for element in ip_secure.bus_interfaces(
                (device.extra_subtrees or {}).get("BusInterfaces")
            ).iter("BusInterface")
            if element.get("RefId")
        ]
        return IpSecrets(
            device_authentication_code=clear(
                attributes.get("DeviceAuthenticationCode")
            ),
            management_password=clear(attributes.get("DeviceManagementPassword")),
            bus_interfaces=bus_interfaces,
        )

    def secured_group_keys(self, project_id: str) -> dict[int, bytes]:
        """The key of every secured group address (raw address -> 16 octets); one without a key
        yet gets one, stored directly (see :meth:`group_security`)."""
        state = self._state(project_id)
        secured = secured_group_addresses(state.session)
        keys: dict[int, bytes] = {}
        created = False
        for ga in state.session.query(GroupAddress).filter(
            GroupAddress.id.in_(secured)
        ):
            if ga.security_key is None:
                ga.security_key = self._new_group_key(state)
                ga.data_secure = True
                created = True
            value = ga.security_key
            if state.cipher is not None:
                value = state.cipher.value(value)
            key = _key(value)
            if key is not None:
                keys[ga.address] = key
        if created:
            state.session.commit()
        return keys

    def connection_group_security(
        self,
        project_id: str,
        local_address: int | None,
        rf_domain_address: int | None = None,
    ) -> tuple[dict[int, bytes], set[int]]:
        """KNX Data Secure of a connection to the bus: the key of every group address that has
        one (raw address -> 16 octets; a secured one without a key yet gets one, see
        :meth:`secured_group_keys`), to decrypt what is received, and the group addresses (raw)
        it sends secured: those secured in every security domain they take part in and, of
        those secured in some domains only, the ones secured in the domain of the connection's
        line (``local_address``: its raw individual address; None when unknown, then they are
        sent in the clear), or of its RF segment through an RF interface with
        ``rf_domain_address`` (see :meth:`.ga_security.ProjectSecurity.local_domain`)."""
        keys = self.group_keys(project_id)
        if not keys:
            return {}, set()
        state = self._state(project_id)
        security = project_security(state.session, for_tables=True)
        always = security.always_secured(state.session)
        local_domain = (
            security.local_domain(local_address, rf_domain_address)
            if local_address is not None
            else None
        )
        secured = {
            address
            for ga_id, address in state.session.query(
                GroupAddress.id, GroupAddress.address
            ).filter(GroupAddress.security_key.is_not(None))
            if ga_id in always or security.sent_secured(ga_id, local_domain)
        }
        return keys, secured & set(keys)

    def secure_sender_candidates(
        self, project_id: str, group_address: int
    ) -> list[SecureSenderCandidate]:
        """The group objects that can send a group address (raw) secured for a connection: those
        linked to it as sending, in link order, of devices with an individual address (not on
        a KNX IoT segment) in a security domain where it is secured."""
        state = self._state(project_id)
        security = project_security(state.session)
        rows = (
            state.session.query(ComObjectLink, ComObject.device_id)
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .filter(GroupAddress.address == group_address, ComObjectLink.is_sending)
            .order_by(ComObjectLink.id)
            .all()
        )
        candidates: list[SecureSenderCandidate] = []
        for link, device_id in rows:
            device = security.devices.get(device_id)
            if device is None or device.address is None or device.segment is None:
                continue
            if device.segment.medium_type == MEDIUM_IOT:
                continue
            if not security.secured_for(device_id, link.group_address_id):
                continue
            line = device.segment.line
            candidates.append(
                SecureSenderCandidate(
                    device_id=device_id,
                    com_object_id=link.com_object_id,
                    address=(line.area.address << 12)
                    | (line.address << 8)
                    | device.address,
                    individual_address_loaded=device.individual_address_loaded,
                    application_program_loaded=device.application_program_loaded,
                    rf=device.segment.medium_type == MEDIUM_RF,
                )
            )
        return candidates

    def group_address_security(
        self, project_id: str, group_address_id: int
    ) -> dict[str, Any]:
        """Why a group address is secured or in the clear, per security domain (see
        :func:`~xknxeditor.proj.core.ga_security.group_address_security`)."""
        return group_address_security(self._state(project_id).session, group_address_id)

    def device_sequence_number(self, project_id: str, device_id: int) -> int | None:
        """The device's next Sequence Number Sending as last read (``None`` when unknown)."""
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            return None
        value = security_attributes(device).get("SequenceNumber")
        try:
            return int(value) if value else None
        except ValueError:
            return None

    def secure_senders(
        self, project_id: str, can_send: Callable[[int], bool] | None = None
    ) -> dict[int, int]:
        """Every device that can send on a secured group address (raw individual address) with
        its last valid Sequence Number (see :meth:`group_security`)."""
        session = self._state(project_id).session
        secured = secured_group_addresses(session)
        rows = (
            session.query(Device, ComObject.id)
            .join(ComObject, ComObject.device_id == Device.id)
            .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
            .filter(ComObjectLink.group_address_id.in_(secured))
            .all()
        )
        senders: dict[int, int] = {}
        for device, com_object_id in rows:
            if device.address is None or device.segment is None:
                continue
            if can_send is not None and not can_send(com_object_id):
                continue
            line = device.segment.line
            address = (line.area.address << 12) | (line.address << 8) | device.address
            senders[address] = _last_valid_sequence_number(device)
        return senders

    def bus_interface_group_addresses(
        self, project_id: str, device_id: int
    ) -> dict[str, list[int]]:
        """The group addresses (raw) assigned to each of the device's bus interfaces (its
        ``<Connector>`` elements), by the bus interface's ``@RefId``."""
        return self._bus_interface_links(project_id, device_id, GroupAddress.address)

    def bus_interface_group_address_ids(
        self, project_id: str, device_id: int
    ) -> dict[str, list[int]]:
        """As :meth:`bus_interface_group_addresses`, with the ids of the group addresses."""
        return self._bus_interface_links(project_id, device_id, GroupAddress.id)

    def bus_interface_secured(
        self, project_id: str, device_id: int, ref_id: str
    ) -> bool:
        """Whether the bus interface ``ref_id`` of the device is secured by its own setting,
        whatever the device's secure commissioning. ``KeyError`` for an unknown device."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        return bus_interface_secured(state.session, device, ref_id)

    def all_bus_interface_group_addresses(
        self, project_id: str
    ) -> dict[int, dict[str, list[int]]]:
        """:meth:`bus_interface_group_addresses` of every device that has any, by device id: read
        together, in as many queries for many devices as for one."""
        session = self._state(project_id).session
        roots = {
            device_id: ip_secure.bus_interfaces(subtrees.get("BusInterfaces"))
            for device_id, subtrees in session.query(Device.id, Device.extra_subtrees)
            if subtrees
        }
        return self._connected(session, roots, GroupAddress.address)

    def _bus_interface_links(
        self, project_id: str, device_id: int, column: InstrumentedAttribute[int]
    ) -> dict[str, list[int]]:
        """``column`` of the group addresses assigned to each of the device's bus interfaces."""
        session = self._state(project_id).session
        device = session.get(Device, device_id)
        if device is None:
            return {}
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        return self._connected(session, {device_id: root}, column).get(device_id, {})

    @staticmethod
    def _connected(
        session: Session,
        roots: Mapping[int, ET.Element],
        column: InstrumentedAttribute[int],
    ) -> dict[int, dict[str, list[int]]]:
        """``column`` of the group addresses assigned to each bus interface in ``roots`` (the
        ``<BusInterfaces>`` by device id); devices and interfaces without any are left out."""
        wanted = {
            ref.rsplit("_", 1)[-1]
            for root in roots.values()
            for connector in root.iter("Connector")
            if (ref := connector.get("GroupAddressRefId"))
        }
        if not wanted:
            # Most devices, and most projects.
            return {}
        by_source = {
            token: value
            for source_id, value in session.query(GroupAddress.source_id, column)
            if source_id and (token := source_id.rsplit("_", 1)[-1]) in wanted
        }
        result: dict[int, dict[str, list[int]]] = {}
        for device_id, root in roots.items():
            for element in root.iter("BusInterface"):
                ref_id = element.get("RefId", "")
                values = [
                    by_source[token]
                    for ref in ip_secure.connected_refs(root, ref_id)
                    if (token := ref.rsplit("_", 1)[-1]) in by_source
                ]
                if values:
                    result.setdefault(device_id, {})[ref_id] = values
        return result

    def change_bus_interface_group_addresses(
        self,
        project_id: str,
        device_id: int,
        ref_id: str,
        *,
        add: Collection[int] = (),
        remove: Collection[int] = (),
    ) -> set[int] | None:
        """Assign the group addresses ``add`` to the bus interface ``ref_id`` (its ``@RefId``)
        of the device, after those it has, and take ``remove`` from it; one undo step. Returns
        the devices whose group communication the step marks as not loaded, with KNX Data Secure
        those that get another sender; ``None`` when there is nothing to change (no step).
        ``KeyError`` for an unknown device or group address; ``GroupAddressSecurityError``, as for a link, when one with Security ``On``
        would get an interface that is not secured or whose device is not commissioned
        securely."""
        state = self._state(project_id)
        session = state.session
        device = self._require_device(state, device_id)
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        # One whose group address was deleted stays: the undo of that brings it back.
        old = ip_secure.connected_refs(root, ref_id)
        tokens = [ref.rsplit("_", 1)[-1] for ref in old]
        wanted = [*dict.fromkeys(add)]
        source_ids: dict[int, str] = {
            ga_id: source_id
            for ga_id, source_id in session.query(
                GroupAddress.id, GroupAddress.source_id
            )
        }
        if missing := {*wanted, *remove} - source_ids.keys():
            raise KeyError(f"No group address with id {min(missing)}")
        gone = {
            source_ids[ga_id].rsplit("_", 1)[-1]
            for ga_id in remove
            if source_ids[ga_id]
        }
        refs = [
            ref for ref, token in zip(old, tokens, strict=True) if token not in gone
        ]
        kept = {ref.rsplit("_", 1)[-1] for ref in refs}
        made: list[list[Any]] = []
        new: list[int] = []
        number: int | None = None
        for ga_id in wanted:
            source_id = source_ids[ga_id]
            if not source_id:
                if number is None:
                    number = self._last_group_address_number(session)
                number += 1
                source_id = f"GA-{number}"
                made.append([ga_id, source_id])
            if source_id.rsplit("_", 1)[-1] not in kept:
                refs.append(source_id)
                new.append(ga_id)
        if refs == old:
            return None
        if new and not takes_secured(session, device, ref_id):
            modes = effective_modes(session)
            for ga_id in new:
                if modes[ga_id] == "On":
                    raise GroupAddressSecurityError(
                        _UNSECURED_ASSIGNMENT,
                        group_address_id=ga_id,
                        device_id=device_id,
                        bus_interface=True,
                    )
        event = SetBusInterfaceGroupAddresses(
            device_id=device_id,
            ref_id=ref_id,
            refs=refs,
            tokens=made,
        )
        state.store.append(event)
        return set(map(int, event.cleared))

    @staticmethod
    def _last_group_address_number(session: Session) -> int:
        """The highest ``n`` of the ids ``GA-n`` the project's group addresses have or a stored
        reference names: a reference to a deleted group address must not find a new one."""
        texts = [
            *(source for (source,) in session.query(GroupAddress.source_id)),
            *(tokens for (tokens,) in session.query(ComObject.acknowledges) if tokens),
            *(
                (subtrees or {}).get("BusInterfaces", "")
                for (subtrees,) in session.query(Device.extra_subtrees)
            ),
            *(
                xml
                for (devices,) in session.query(Installation.unassigned_devices_xml)
                for xml in devices or ()
            ),
        ]
        return max(
            (
                int(number)
                for stored in texts
                for number in re.findall(r"(?<![A-Za-z])GA-(\d+)", stored)
            ),
            default=0,
        )

    def group_range_address_ids(
        self, project_id: str, group_range_id: int
    ) -> list[int]:
        """The ids of the group addresses in a main or middle group and the groups below it, in
        address order. ``KeyError`` for an unknown one."""
        group_range = self._state(project_id).session.get(GroupRange, group_range_id)
        if group_range is None:
            raise KeyError(f"No group range with id {group_range_id}")
        found = sorted(addresses_below(group_range), key=lambda ga: ga.address)
        return [ga.id for ga in found]

    def device_additional_addresses(
        self, project_id: str, device_id: int
    ) -> list[int | None]:
        """The last octet of each additional individual address entry of the device (its
        tunnelling addresses; ``None`` for an entry without an address), in order: entry ``n`` is
        the one a bus interface with ``AddressIndex`` ``n`` uses."""
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            return []
        return [a.address for a in device.additional_addresses]

    def additional_addresses(
        self, project_id: str, device_id: int
    ) -> list[AdditionalAddressInfo]:
        """The device's additional individual addresses, every entry (with or without an
        address) in order."""
        state = self._state(project_id)
        return self._additional_infos(self._require_device(state, device_id))

    def additional_addresses_in_use(self, project_id: str) -> dict[int, dict[int, str]]:
        """By device id: its additional individual addresses that are set, as ``a.l.d`` by their
        index (see :meth:`additional_addresses`), of all devices in one query. A device on no
        line has none."""
        rows = (
            self._state(project_id)
            .session.query(
                DeviceAdditionalAddress.device_id,
                DeviceAdditionalAddress.address,
                Line.address,
                Area.address,
            )
            .join(Device, Device.id == DeviceAdditionalAddress.device_id)
            .join(Segment, Segment.id == Device.segment_id)
            .join(Line, Line.id == Segment.line_id)
            .join(Area, Area.id == Line.area_id)
            .order_by(DeviceAdditionalAddress.id)
        )
        entries: dict[int, int] = {}
        result: dict[int, dict[int, str]] = {}
        for device_id, address, line, area in rows:
            index = entries[device_id] = entries.get(device_id, 0) + 1
            if address is not None:
                result.setdefault(device_id, {})[index] = format_ia(area, line, address)
        return result

    def assign_additional_addresses(
        self,
        project_id: str,
        device_id: int,
        count: int | None = None,
        *,
        label: str | None = None,
    ) -> list[AdditionalAddressInfo]:
        """Give each additional address of the device without one an address, after adding
        entries up to ``count``: the highest free device numbers of its line, counting down from
        255 and skipping the numbers its devices and their additional addresses use. One undo step
        (``label`` names it in the history); nothing is recorded when nothing changes. Raises
        :class:`AdditionalAddressError` when the line has too few free numbers."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        entries = additional_address_entries(device)
        before = [dict(entry) for entry in entries]
        while len(entries) < (count or 0):
            entries.append(_empty_additional_entry())
        _fill_additional_entries(
            entries, self._line_numbers_in_use(state, _device_line(device).id)
        )
        if entries != before:
            state.store.append(
                SetDeviceAdditionalAddresses(
                    device_id=device_id, entries=entries, label=label
                )
            )
        return self._additional_infos(device)

    def take_over_additional_addresses(
        self,
        project_id: str,
        device_id: int,
        entries: Sequence[Mapping[str, Any]],
        count: int = 0,
    ) -> None:
        """Give the additional addresses of a device the device numbers and the texts of
        ``entries``, those of a device it replaces (see :func:`additional_address_entries`), as
        far as it has as many; undoable. On a line, one that was added without entries (too few
        free numbers for all) gets up to ``count``, the application's number. A number in use in
        its line is replaced by the highest free one. On no line it gets the texts only."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        own = additional_address_entries(device)
        room = len(own)
        if device.segment is not None:
            room = max(room, min(count, len(entries)))
        taken = [dict(entry) for entry in entries[:room]]
        new = [*taken, *own[len(taken) :]]
        if device.segment is None:
            for entry in new:
                entry["address"] = None
        else:
            used = self._line_numbers_in_use(
                state, device.segment.line_id, without_device=device_id
            )
            for entry in new:
                if entry["address"] in used:
                    entry["address"] = None
                elif entry["address"] is not None:
                    used.add(entry["address"])
            with contextlib.suppress(AdditionalAddressError):
                _fill_additional_entries(new, used)
        if new != own:
            state.store.append(
                SetDeviceAdditionalAddresses(device_id=device_id, entries=new)
            )

    def set_additional_address(
        self,
        project_id: str,
        device_id: int,
        index: int,
        address: int | str | None,
        *,
        label: str | None = None,
    ) -> None:
        """Set the address of the device's additional address ``index`` (1-based; missing entries
        up to it are added), undoable. ``address`` is the device number (1-255) or the full
        ``a.l.d`` in the device's line; ``None`` or ``""`` clears it. Raises
        :class:`AdditionalAddressError` for a number outside 1-255, another line, or a number a
        device or another additional address of the line uses (the device's own included)."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        line = _device_line(device)
        number = self._additional_number(line, address)
        entries = self._entries_up_to(device, index)
        entry = entries[index - 1]
        if entry["address"] == number and len(entries) == len(
            device.additional_addresses
        ):
            return
        if number is not None:
            used = self._line_numbers_in_use(state, line.id, without_device=device_id)
            used |= {
                other["address"]
                for position, other in enumerate(entries, start=1)
                if position != index and other["address"] is not None
            }
            if number in used:
                full = format_ia(line.area.address, line.address, number)
                raise AdditionalAddressError(
                    AdditionalAddressError.IN_USE,
                    f"The individual address {full} is already used in this line.",
                    full,
                )
        entry["address"] = number
        state.store.append(
            SetDeviceAdditionalAddresses(
                device_id=device_id, entries=entries, label=label
            )
        )

    def additional_address_text(
        self, project_id: str, device_id: int, address: int | str | None
    ) -> str | None:
        """The full ``a.l.d`` that ``address`` (a device number or a full address) names as an
        additional address of the device, ``None`` for no address. Raises
        :class:`AdditionalAddressError` like :meth:`set_additional_address` for a number outside
        1-255 or another line (whether the address is free is not checked)."""
        state = self._state(project_id)
        line = _device_line(self._require_device(state, device_id))
        number = self._additional_number(line, address)
        if number is None:
            return None
        return format_ia(line.area.address, line.address, number)

    def set_additional_address_name(
        self,
        project_id: str,
        device_id: int,
        index: int,
        name: str,
        *,
        label: str | None = None,
    ) -> None:
        """Set the name of the device's additional address ``index`` (1-based), undoable."""
        self._set_additional_text(project_id, device_id, index, "name", name, label)

    def set_additional_address_description(
        self,
        project_id: str,
        device_id: int,
        index: int,
        description: str,
        *,
        label: str | None = None,
    ) -> None:
        """Set the description of the device's additional address ``index`` (1-based),
        undoable."""
        self._set_additional_text(
            project_id, device_id, index, "description", description, label
        )

    def _set_additional_text(
        self,
        project_id: str,
        device_id: int,
        index: int,
        key: str,
        value: str,
        label: str | None,
    ) -> None:
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        entries = self._entries_up_to(device, index)
        if entries[index - 1][key] == value and len(entries) == len(
            device.additional_addresses
        ):
            return
        entries[index - 1][key] = value
        state.store.append(
            SetDeviceAdditionalAddresses(
                device_id=device_id, entries=entries, label=label
            )
        )

    @staticmethod
    def _entries_up_to(device: Device, index: int) -> list[dict[str, Any]]:
        """The device's additional-address entries, with empty ones added up to ``index``."""
        if not 1 <= index <= 255:
            raise IndexError(f"No additional address {index}")
        entries = additional_address_entries(device)
        while len(entries) < index:
            entries.append(_empty_additional_entry())
        return entries

    @staticmethod
    def _additional_number(line: Line, address: int | str | None) -> int | None:
        """The device number ``address`` names in ``line``, ``None`` for no address."""
        number: int | None
        if isinstance(address, str):
            text = address.strip()
            if not text:
                return None
            own = f"{line.area.address}.{line.address}"
            try:
                if "." in text:
                    area_no, line_no, number = parse_ia(text)
                else:
                    area_no, line_no, number = (
                        line.area.address,
                        line.address,
                        int(text),
                    )
            except ValueError as exc:
                raise AdditionalAddressError(
                    AdditionalAddressError.INVALID,
                    f"{text!r} is not an individual address.",
                    text,
                ) from exc
            if (area_no, line_no) != (line.area.address, line.address):
                raise AdditionalAddressError(
                    AdditionalAddressError.OTHER_LINE,
                    f"An additional address must be in the device's line {own}.",
                    own,
                )
        else:
            number = address
        if number is None:
            return None
        if not 1 <= number <= 255:
            raise AdditionalAddressError(
                AdditionalAddressError.INVALID,
                "An additional address takes a device number from 1 to 255.",
                str(number),
            )
        return number

    def bus_interface_refs(self, project_id: str, device_id: int) -> list[str]:
        """The ``@RefId`` of each bus interface stored for the device."""
        device = self._require_device(self._state(project_id), device_id)
        return ip_secure.ref_ids((device.extra_subtrees or {}).get("BusInterfaces"))

    def foreign_bus_interfaces(
        self, project_id: str
    ) -> list[tuple[int, str | None, str | None, list[str]]]:
        """The devices with a bus interface stored that is not one of their application's, as
        ``(id, hardware program, application, @RefId of each bus interface)``."""
        session = self._state(project_id).session
        found: list[tuple[int, str | None, str | None, list[str]]] = []
        for device_id, program, application, subtrees in session.query(
            Device.id,
            Device.hardware2program_ref_id,
            Device.application_program_ref_id,
            Device.extra_subtrees,
        ):
            refs = ip_secure.ref_ids((subtrees or {}).get("BusInterfaces"))
            if any(ref.rpartition("_BI-")[0] != application for ref in refs):
                found.append((device_id, program, application, refs))
        return found

    def rename_bus_interfaces(
        self, project_id: str, device_id: int, names: Mapping[str, str]
    ) -> bool:
        """Give the device's bus interfaces the ids of its application (``@RefId`` -> new one),
        with their passwords and other settings, for a project whose application change left them
        with the ids of the old one. Stored directly, no undo step: it repairs, it is no edit.
        ``True`` when anything changed."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        # The tunnels send again on the group addresses assigned to them.
        with state.store.unrecorded_change(senders=True):
            renamed = rename_bus_interfaces(device, names)
        state.store.commit()
        return bool(renamed)

    def ensure_ip_secrets(
        self, project_id: str, device_id: int, bus_interface_refs: Sequence[str]
    ) -> bool:
        """Give a secure IP device the KNX IP Secure passwords it has none of yet: a device
        authentication code, a commissioning password and a password for each of
        ``bus_interface_refs`` (its application's tunnelling and routing bus interfaces, in the
        application's order), random, with their hashes. Stored directly, encrypted (so the
        project needs a password): once made they are kept, as the device may hold them.
        ``True`` when anything was added."""
        state = self._state(project_id)
        if state.cipher is None:
            raise ProjectPasswordRequired(
                "KNX IP Secure passwords are stored with the project password"
            )
        state.store.require_same_password()
        cipher = state.cipher
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        security = self._security_element(state, device_id)
        changed = False
        for name, derive in (
            ("DeviceAuthenticationCode", ip_secure.authentication_code_hash),
            ("DeviceManagementPassword", ip_secure.password_hash),
        ):
            if not security.get(name):
                value = ip_secure.new_password()
                security.set(name, cipher.seal_attribute(value))
                security.set(
                    f"{name}Hash", cipher.seal(ip_secure.encoded(derive(value)))
                )
                changed = True
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        stored = {e.get("RefId"): e for e in root.iter("BusInterface")}
        unsecured = bool(stored) and not any(
            map(ip_secure.stored_secure, stored.values())
        )
        ip_secure.add_bus_interfaces(root, bus_interface_refs)
        for element in root.iter("BusInterface"):
            # Whether the tunnels are secured is one setting of the device.
            if unsecured and element.get("RefId") not in stored:
                ip_secure.set_stored_secure(element, False)
        for ref in bus_interface_refs:
            element = ip_secure.bus_interface(root, ref)
            if element is not None and not element.get("Password"):
                value = ip_secure.new_password()
                element.set("Password", cipher.seal_attribute(value))
                element.set(
                    "PasswordHash",
                    cipher.seal(ip_secure.encoded(ip_secure.password_hash(value))),
                )
                changed = True
        if changed:
            subtrees = dict(device.extra_subtrees or {})
            subtrees["BusInterfaces"] = ET.tostring(root, encoding="unicode")
            device.extra_subtrees = subtrees
            self._store_security(state, device_id, security)
        return changed

    def set_ip_secrets(
        self,
        project_id: str,
        device_id: int,
        *,
        authentication_code: str | None = None,
        management_password: str | None = None,
        bus_interface_passwords: Mapping[str, str] | None = None,
        secure_tunnelling: bool | None = None,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Change a secure IP device's KNX IP Secure settings (``None`` keeps one): its device
        authentication code, its commissioning password, the passwords of bus interfaces (by
        ``@RefId``) and whether its tunnels are secured. Stored directly like the generated ones;
        the next download writes them (they mark the medium configuration as not loaded).
        ``ValueError`` for a password the device cannot take.

        Tunnels that are no longer secured lose the group addresses that have to be (see
        :meth:`secure_tunnelling_impact`, also for ``requires_security``). Then this switch is an
        undo step, together with these assignments."""
        state = self._state(project_id)
        if state.cipher is None:
            raise ProjectPasswordRequired(
                "KNX IP Secure passwords are stored with the project password"
            )
        state.store.require_unchanged()
        cipher = state.cipher
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        for value in (
            authentication_code,
            management_password,
            *(bus_interface_passwords or {}).values(),
        ):
            if value is not None:
                ip_secure.check_password(value)
        security = self._security_element(state, device_id)
        changed = False
        for name, value, derive in (
            (
                "DeviceAuthenticationCode",
                authentication_code,
                ip_secure.authentication_code_hash,
            ),
            ("DeviceManagementPassword", management_password, ip_secure.password_hash),
        ):
            if value is not None:
                changed = changed or cipher.value(security.get(name)) != value
                security.set(name, cipher.seal_attribute(value))
                security.set(
                    f"{name}Hash", cipher.seal(ip_secure.encoded(derive(value)))
                )
        root = ip_secure.bus_interfaces(
            (device.extra_subtrees or {}).get("BusInterfaces")
        )
        for ref, value in (bus_interface_passwords or {}).items():
            ip_secure.add_bus_interfaces(root, [ref])
            element = ip_secure.bus_interface(root, ref)
            assert element is not None
            changed = changed or cipher.value(element.get("Password")) != value
            element.set("Password", cipher.seal_attribute(value))
            element.set(
                "PasswordHash",
                cipher.seal(ip_secure.encoded(ip_secure.password_hash(value))),
            )
        tunnels = secure_tunnelling is not None and any(
            ip_secure.stored_secure(element) != secure_tunnelling
            for element in root.iter("BusInterface")
        )
        lost = (
            self.secure_tunnelling_impact(project_id, device_id, requires_security)
            if tunnels and not secure_tunnelling
            else []
        )
        if tunnels and not lost:
            for element in root.iter("BusInterface"):
                ip_secure.set_stored_secure(element, bool(secure_tunnelling))
        # A tunnel that is no longer secured puts the group addresses assigned to it in the clear.
        with (
            state.store.unrecorded_change(senders=True)
            if tunnels and not lost
            else contextlib.nullcontext()
        ):
            if changed or (tunnels and not lost):
                self._ip_secure_changed(device)
            subtrees = dict(device.extra_subtrees or {})
            if len(root):
                subtrees["BusInterfaces"] = ET.tostring(root, encoding="unicode")
            device.extra_subtrees = subtrees
        self._store_security(state, device_id, security)
        if lost:
            state.store.append(
                CompositeEvent(
                    events=[
                        SetSecureTunnelling(device_id=device_id, secured=False),
                        *self._without_assignments(state, device_id, lost),
                    ]
                )
            )

    def secure_tunnelling_impact(
        self,
        project_id: str,
        device_id: int,
        requires_security: Callable[[int], bool] | None = None,
    ) -> list[tuple[str, int]]:
        """The group addresses the device's bus interfaces (tunnels) lose once they are not
        secured, as ``(@RefId, group address id)``: those with Security ``On``, and those with a
        group object that requires security (``requires_security(com object id)``), which such an
        interface would put in the clear."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        return assignments_lost(
            state.session,
            device,
            commissioned=secure_commissioned(device),
            stored=False,
            requires_security=requires_security,
        )

    @staticmethod
    def _without_assignments(
        state: _Open, device_id: int, lost: Iterable[tuple[str, int]]
    ) -> list[Event]:
        """The events that take the group addresses ``lost`` (``(@RefId, group address id)``) from
        the device's bus interfaces."""
        device = state.session.get(Device, device_id)
        root = ip_secure.bus_interfaces(
            ((device and device.extra_subtrees) or {}).get("BusInterfaces")
        )
        gone: dict[str, set[str]] = {}
        for ref_id, ga_id in lost:
            source_id = state.session.get_one(GroupAddress, ga_id).source_id
            gone.setdefault(ref_id, set()).add(source_id.rsplit("_", 1)[-1])
        return [
            SetBusInterfaceGroupAddresses(
                device_id=device_id,
                ref_id=ref_id,
                refs=[
                    ref
                    for ref in ip_secure.connected_refs(root, ref_id)
                    if ref.rsplit("_", 1)[-1] not in tokens
                ],
            )
            for ref_id, tokens in gone.items()
        ]

    @staticmethod
    def _ip_secure_changed(device: Device) -> None:
        """The device does not hold its KNX IP Secure settings: they are loaded with its medium
        configuration. No undo step, so the undo of an earlier one must not mark it as loaded."""
        device.medium_config_loaded = False
        device.loaded_revision += 1

    def set_ip_secure_loaded(
        self,
        project_id: str,
        device_id: int,
        *,
        backbone_key: bytes | None = None,
        authentication_code_hash: bytes | None = None,
        management_password_hash: bytes | None = None,
        routing_unsecured: bool = False,
    ) -> None:
        """Record the KNX IP Secure settings a secure download wrote: the backbone key
        (``@LoadedIPRoutingBackboneKey``) and the hashes of the device authentication code and the
        management password, all encrypted (a hash is what a client authenticates with). Stored
        directly, like the Tool Keys. With ``routing_unsecured`` the device routes without
        security now: the backbone key it had is forgotten."""
        state = self._state(project_id)
        if state.cipher is None:
            raise ProjectPasswordRequired(
                "KNX IP Secure keys are stored with the project password"
            )
        state.store.require_same_password()
        security = self._security_element(state, device_id)
        for name, value in (
            ("LoadedIPRoutingBackboneKey", backbone_key),
            ("LoadedDeviceAuthenticationCodeHash", authentication_code_hash),
            ("LoadedDeviceManagementPasswordHash", management_password_hash),
        ):
            if value is not None:
                security.set(
                    name, state.cipher.seal(base64.b64encode(value).decode("ascii"))
                )
        if routing_unsecured:
            security.attrib.pop("LoadedIPRoutingBackboneKey", None)
        self._store_security(state, device_id, security)

    def secure_commissioning(self, project_id: str, device_id: int) -> bool:
        """Whether the device is commissioned securely (the project holds a Tool Key for it)."""
        device = self._state(project_id).session.get(Device, device_id)
        return device is not None and secure_commissioned(device)

    def secured_group_addresses(self, project_id: str) -> set[int]:
        """The ids of the group addresses that are secured now, in at least one security domain
        (see :mod:`.ga_security`)."""
        return secured_group_addresses(self._state(project_id).session)

    def groups_force_security(self, project_id: str) -> bool:
        """Whether a group forces the Security of the group addresses in it (``On`` or ``Off``),
        so that another place can change which ones are secured."""
        rows = self._state(project_id).session.query(GroupRange.id)
        return (
            rows.filter(GroupRange.security_mode.in_(FORCED_MODES)).first() is not None
        )

    def set_security_context(
        self, project_id: str, context: SecurityContext | None
    ) -> None:
        """What the products tell about couplers and bus interfaces, for the project's security
        domains (see :class:`.ga_security.SecurityContext`)."""
        set_security_context(self._state(project_id).session, context)

    def secure_commissioned_devices(self, project_id: str) -> set[int]:
        """The ids of the devices commissioned securely (KNX Data Secure)."""
        return commissioned_devices(self._state(project_id).session)

    def loaded_key_devices(self, project_id: str) -> set[int]:
        """The ids of the devices that hold a Tool Key of the project (``@LoadedToolKey``)."""
        return loaded_key_devices(self._state(project_id).session)

    def secure_commissioning_impact(
        self,
        project_id: str,
        device_id: int,
        requires_security: Callable[[int], bool] | None = None,
    ) -> SecureCommissioningImpact:
        """What :meth:`set_secure_commissioning` with ``False`` would change for the device. A
        link is removed when it may not communicate in the clear: to a group address with Security
        ``On``, of a group object that requires security, or to a group address one of whose group
        objects requires it (``requires_security(com object id)``, from the application). Its bus
        interfaces lose the group addresses with Security ``On``."""
        session = self._state(project_id).session
        device = session.get(Device, device_id)
        secured = secured_group_addresses(session)
        rows = (
            session.query(ComObjectLink.id, ComObjectLink.com_object_id, GroupAddress)
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .filter(ComObject.device_id == device_id)
            .order_by(GroupAddress.address, ComObjectLink.id)
            .all()
        )

        def must_be_secured(com_object_id: int, ga: GroupAddress) -> bool:
            mode = effective_mode(ga)
            if mode == "On":
                return True
            if requires_security is None or mode == "Off":
                return False
            return requires_security(com_object_id) or any(
                requires_security(link.com_object_id) for link in ga.links
            )

        unsecured: list[int] = []
        removed: list[int] = []
        removed_from: list[int] = []
        for link_id, com_object_id, ga in rows:
            if must_be_secured(com_object_id, ga):
                removed.append(link_id)
                if ga.id not in removed_from:
                    removed_from.append(ga.id)
            elif ga.id in secured and ga.id not in unsecured:
                unsecured.append(ga.id)
        return SecureCommissioningImpact(
            unsecured=unsecured,
            removed_links=removed,
            removed_from=removed_from,
            removed_assignments=assignments_lost(session, device, commissioned=False)
            if device is not None
            else [],
        )

    def set_secure_commissioning(
        self,
        project_id: str,
        device_id: int,
        activated: bool,
        requires_security: Callable[[int], bool] | None = None,
        *,
        ip_secure: bool = False,
    ) -> None:
        """Activate or deactivate the device's secure commissioning, as one undo step.

        Activating gives the device a new random Tool Key, stored encrypted, so the project needs
        a password (:class:`ProjectPasswordRequired` otherwise). Deactivating removes it; the
        device's links that may not communicate in the clear are removed with it, and so are the
        group addresses of its bus interfaces that have to be secured (see
        :meth:`secure_commissioning_impact`), and its other ``Auto`` group addresses communicate in
        the clear. The key the device holds is kept: the next download switches the device to plain
        communication with it. A KNX IP Secure device (``ip_secure``) does not have its passwords
        once activated: its medium configuration, which they are loaded with, is marked too."""
        state = self._state(project_id)
        if self.secure_commissioning(project_id, device_id) == activated:
            return
        if activated:
            if state.cipher is None:
                raise ProjectPasswordRequired(
                    "a Tool Key is stored with the project password"
                )
            key = state.cipher.seal(
                base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            )
            state.store.append(
                SetDeviceSecureCommissioning(
                    device_id=device_id, tool_key=key, ip_secure=ip_secure
                )
            )
            return
        impact = self.secure_commissioning_impact(
            project_id, device_id, requires_security
        )
        events: list[Event] = [
            UnlinkComObject(target_id=link_id) for link_id in impact.removed_links
        ]
        events += self._keep_senders(state, set(impact.removed_links))
        events.append(
            SetDeviceSecureCommissioning(
                device_id=device_id, tool_key=None, ip_secure=ip_secure
            )
        )
        events += self._without_assignments(
            state, device_id, impact.removed_assignments
        )
        state.store.append(
            events[0] if len(events) == 1 else CompositeEvent(events=events)
        )

    def set_tool_key_loaded(
        self, project_id: str, device_id: int, tool_key: bytes
    ) -> None:
        """Record that the device uses ``tool_key`` now (``LoadedToolKey``): the one a download
        wrote, which is not the project's any more when another editor gave the device a new one
        or turned its secure commissioning off meanwhile. It is the only one the device has then.
        Raises a :class:`ProjectWriteError` (``KEY_NOT_STORED``) when it cannot be stored."""
        state = self._state(project_id)
        device, security, stored = self._key_to_note(state, device_id, tool_key)
        if security.get("LoadedToolKey") == stored and not unconfirmed_keys(device):
            return
        security.set("LoadedToolKey", stored)
        set_unconfirmed_keys(device, [])
        self._store_security(state, device_id, security)

    def set_tool_key_unconfirmed(
        self, project_id: str, device_id: int, tool_key: bytes
    ) -> None:
        """Record that a download sent the device ``tool_key`` without its answer arriving. It may
        have that one or any it could have before, so all of them are kept until one is known to
        be its own (:meth:`set_tool_key_loaded`). For a device that held none it counts as loaded:
        what it can have besides is its FDSK or a key from elsewhere (a keyring). Raises like :meth:`set_tool_key_loaded`."""
        state = self._state(project_id)
        device, security, stored = self._key_to_note(state, device_id, tool_key)
        loaded, unconfirmed = security.get("LoadedToolKey"), unconfirmed_keys(device)
        if stored == loaded:
            return
        if loaded is None:
            security.set("LoadedToolKey", stored)
        else:
            others = [key for key in unconfirmed if key != stored]
            set_unconfirmed_keys(device, [stored, *others])
        self._store_security(state, device_id, security)

    def set_tool_key_answered(
        self, project_id: str, device_id: int, tool_key: bytes
    ) -> None:
        """Record that the device answered to ``tool_key``: when it is one of several the device
        may have, the others are given up."""
        state = self._state(project_id)
        # Else the keys cannot be read, or they went with the device, and all of them stay.
        if (
            not state.store.same_password()
            or self._stored_device(state, device_id) is None
        ):
            return
        keys = self.device_keys(project_id, device_id)
        if keys is not None and len(keys.held) > 1 and tool_key in keys.held:
            self.set_tool_key_loaded(project_id, device_id, tool_key)

    def _key_to_note(
        self, state: _Open, device_id: int, tool_key: bytes
    ) -> tuple[Device, ET.Element, str]:
        """The device and its ``<Security>`` as the file has them now, and ``tool_key`` as it is
        stored there."""
        device = self._stored_device(state, device_id)
        # The number of a removed device goes to the next one, which does not have the key.
        if device is None or any(
            isinstance(step, AddDevice) and step.device_id == device_id
            for step in state.store.steps_elsewhere()
        ):
            raise self._key_not_stored(state)
        security = self._security_element(state, device_id)
        if state.store.same_password():
            known = [security.get("LoadedToolKey"), security.get("ToolKey")]
            stored = self._stored_tool_key(
                state, [*known, *unconfirmed_keys(device)], tool_key
            )
        else:
            # Neither can the keys be read, nor could one encrypted here. The project's own is
            # the one written unless it was changed too.
            stored = security.get("ToolKey")
            if not stored or any(
                isinstance(step, SetDeviceSecureCommissioning)
                and step.device_id == device_id
                for step in state.store.steps_elsewhere()
            ):
                raise self._key_not_stored(state)
        return device, security, stored

    @staticmethod
    def _stored_tool_key(
        state: _Open, known: Iterable[str | None], tool_key: bytes
    ) -> str:
        """``tool_key`` as the project stores it: as one of the ``known`` ones, else encrypted."""
        for stored in known:
            if stored and (
                _key(state.cipher.value(stored) if state.cipher is not None else stored)
                == tool_key
            ):
                return stored
        if state.cipher is None:
            raise ProjectPasswordRequired(
                "a Tool Key is stored with the project password"
            )
        return state.cipher.seal(base64.b64encode(tool_key).decode("ascii"))

    def _key_not_stored(self, state: _Open) -> ProjectWriteError:
        problem = WriteProblem.KEY_NOT_STORED
        return ProjectWriteError(
            problem, self.write_error_text(problem, self._path(state))
        )

    def unicast_broadcast_blocking(self, project_id: str, device_id: int) -> str | None:
        """A coupler's blocking of point-to-point and broadcast messages
        (``<Security @UnicastBroadcastBlocking>``: ``"On"``/``"Off"``, ``None`` = Auto)."""
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            return None
        value = security_attributes(device).get("UnicastBroadcastBlocking")
        return None if value in (None, "Auto") else value

    def set_unicast_broadcast_blocking(
        self, project_id: str, device_id: int, mode: str | None
    ) -> None:
        """Set a coupler's blocking of point-to-point and broadcast messages (``"On"``/``"Off"``,
        ``None`` = Auto); the next download writes it."""
        if mode not in (None, "Auto", "On", "Off"):
            raise ValueError(f"Unknown blocking {mode!r}")
        state = self._state(project_id)
        state.store.require_unchanged()
        security = self._security_element(state, device_id)
        if mode in (None, "Auto"):
            security.attrib.pop("UnicastBroadcastBlocking", None)
        else:
            security.set("UnicastBroadcastBlocking", mode)
        self._store_security(state, device_id, security)

    def set_tool_key_unloaded(self, project_id: str, device_id: int) -> None:
        """Record that the device holds no Tool Key any more (a factory reset): its
        ``LoadedToolKey`` goes, and so do those it may have taken; its Tool Key stays for the next
        secure commissioning."""
        state = self._state(project_id)
        security = self._security_element(state, device_id)
        device = state.session.get_one(Device, device_id)
        if "LoadedToolKey" not in security.attrib and not unconfirmed_keys(device):
            return
        security.attrib.pop("LoadedToolKey", None)
        set_unconfirmed_keys(device, [])
        self._store_security(state, device_id, security)

    @staticmethod
    def _store_security(state: _Open, device_id: int, security: ET.Element) -> None:
        """Store the device's ``<Security>`` directly, not as an undo step: what a download left in
        the device (the Tool Key it uses, its Sequence Number) must survive an undo, or the project
        would be locked out of the device."""
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        subtrees = {
            k: v for k, v in (device.extra_subtrees or {}).items() if k != "Security"
        }
        subtrees["Security"] = ET.tostring(security, encoding="unicode")
        device.extra_subtrees = subtrees
        state.store.commit()

    @staticmethod
    def _stored_device(state: _Open, device_id: int) -> Device | None:
        """The device as the file has it now: another editor may have changed it since it was
        read, and storing what was read then would take that back."""
        state.session.flush()
        return state.session.get(Device, device_id, populate_existing=True)

    @classmethod
    def _security_element(cls, state: _Open, device_id: int) -> ET.Element:
        device = cls._stored_device(state, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        raw = (device.extra_subtrees or {}).get("Security")
        return ET.fromstring(raw) if raw else ET.Element("Security")

    def group_security(
        self,
        project_id: str,
        device_id: int,
        can_send: Callable[[int], bool] | None = None,
        tunnel_senders: Mapping[int, Sequence[tuple[int, int]]] | None = None,
    ) -> tuple[dict[int, bytes], list[tuple[int, int]]]:
        """The keys of the group addresses the device is linked to that are secured in its
        security domain (raw address -> key) and who may send on them there:
        ``(individual address (raw), last valid sequence number)`` of every other device
        commissioned securely with a group object sending on one of them that can send
        (``can_send(com object id)``: its flags let it transmit, answer read requests or request
        a read; every such object without it), of the Security Proxies translating one of them
        into the domain, and the tunnels it is assigned to (``tunnel_senders``: raw group address
        -> ``(raw tunnelling address, device id)``, sequence number 0) on secured bus interfaces;
        the devices and tunnels within the domains the group address reaches without being
        translated (see :class:`.ga_security.ProjectSecurity`). A secured group address without a
        key yet gets one, stored directly: devices may hold it from now on, so it is not an undo
        step."""
        state = self._state(project_id)
        session = state.session
        linked = (
            session.query(GroupAddress)
            .join(ComObjectLink, ComObjectLink.group_address_id == GroupAddress.id)
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .filter(ComObject.device_id == device_id)
            .distinct()
            .all()
        )
        security = project_security(session)
        domain = security.domain_of(device_id)
        secured = [ga for ga in linked if security.secured_in(ga.id, domain)]
        keys: dict[int, bytes] = {}
        created = False
        for ga in secured:
            key, made = self._group_key(state, ga)
            created = created or made
            if key is not None:
                keys[ga.address] = key
        senders: dict[int, int] = {}
        for ga_id, address in [(ga.id, ga.address) for ga in secured]:
            if address in keys and domain is not None:
                self._add_senders(
                    senders,
                    security,
                    (ga_id, address, domain, None),
                    device_id,
                    can_send,
                    tunnel_senders,
                )
        if created:
            session.commit()
        return keys, sorted(senders.items())

    def tunnel_group_addresses(
        self,
        project_id: str,
        device_id: int,
        tunnel: int,
        group_addresses: Iterable[int],
        can_send: Callable[[int], bool] | None = None,
        tunnel_senders: Mapping[int, Sequence[tuple[int, int]]] | None = None,
    ) -> dict[int, list[int]]:
        """The group addresses (raw) of a tunnel of the device, with tunnelling address
        ``tunnel`` (raw), for a keyring: of those assigned to it (``group_addresses``) that are
        not set to ``Off``, the ones secured in the device's security domain, each with who may
        send on it there (raw individual addresses, sorted; see :meth:`group_security`), the
        tunnel itself not."""
        state = self._state(project_id)
        security = project_security(state.session)
        domain = security.domain_of(device_id)
        wanted = set(group_addresses)
        result: dict[int, list[int]] = {}
        if domain is None or not wanted:
            return result
        for ga_id, address, mode in state.session.query(
            GroupAddress.id, GroupAddress.address, GroupAddress.security_mode
        ).filter(GroupAddress.address.in_(wanted)):
            if mode == "Off" or not security.secured_in(ga_id, domain):
                continue
            senders: dict[int, int] = {}
            self._add_senders(
                senders,
                security,
                (ga_id, address, domain, None),
                -1,
                can_send,
                tunnel_senders,
            )
            senders.pop(tunnel, None)
            result[address] = sorted(senders)
        return result

    def group_keys(self, project_id: str) -> dict[int, bytes]:
        """The key of every group address that has one (raw address -> 16 octets), a secured
        one without a key yet getting one (see :meth:`secured_group_keys`)."""
        keys = self.secured_group_keys(project_id)
        return {**self.stored_group_keys(project_id), **keys}

    def stored_group_keys(
        self, project_id: str, *, skip_damaged: bool = False
    ) -> dict[int, bytes]:
        """The key of every group address that has one stored (raw address -> 16 octets). Only
        reads the project, unlike :meth:`group_keys`, which makes the keys that are missing.
        A key that cannot be decrypted raises, or is left out with ``skip_damaged``."""
        state = self._state(project_id)
        keys: dict[int, bytes] = {}
        for address, stored in state.session.query(
            GroupAddress.address, GroupAddress.security_key
        ).filter(GroupAddress.security_key.is_not(None)):
            try:
                key = _key(state.cipher.value(stored) if state.cipher else stored)
            # TypeError: a binary value in the file, which SQLite hands over as bytes.
            except (ValueError, TypeError):
                if not skip_damaged:
                    raise
                continue
            if key is not None:
                keys[address] = key
        return keys

    def group_key_digests(self, project_id: str) -> dict[int, str]:
        """A digest of the stored key of every group address that has one, by the group address's
        id: tells whether two keys are the same without handing them out. Only reads the project
        (:meth:`group_keys` makes the keys that are missing)."""
        state = self._state(project_id)
        digests: dict[int, str] = {}
        for ga_id, stored in state.session.query(
            GroupAddress.id, GroupAddress.security_key
        ).filter(GroupAddress.security_key.is_not(None)):
            key = _key(state.cipher.value(stored) if state.cipher else stored)
            if key is not None:
                digests[ga_id] = hashlib.sha256(key).hexdigest()
        return digests

    def backbone_key_digest(self, project_id: str) -> str:
        """A digest of the backbone key (:meth:`ip_backbone_key`), "" without one: tells whether
        two keys are the same without handing them out."""
        key = self.ip_backbone_key(project_id)
        return hashlib.sha256(key).hexdigest() if key is not None else ""

    def security_proxy_table(
        self,
        project_id: str,
        device_id: int,
        group_addresses: Iterable[int],
        can_send: Callable[[int], bool] | None = None,
        tunnel_senders: Mapping[int, Sequence[tuple[int, int]]] | None = None,
    ) -> tuple[list[tuple[int, bytes, bool]], list[tuple[int, int]]] | None:
        """The Security Proxy Group Key Table of a coupler used as Security Proxy, for the group
        addresses (raw) it routes: ``(group address, key, secured on the primary side)`` for each
        one secured on one side only, and who may send on them on their secured side (see
        :meth:`group_security`), whose telegrams it translates. None for a device that feeds no
        security domain of its own. A group address without a key yet gets one, stored
        directly."""
        state = self._state(project_id)
        session = state.session
        security = project_security(session)
        sides = security.sides(device_id)
        if sides is None:
            return None
        primary, secondary = sides
        wanted = set(group_addresses)
        entries: list[tuple[int, bytes, bool]] = []
        senders: dict[int, int] = {}
        created = False
        for ga in session.query(GroupAddress).order_by(GroupAddress.address):
            if ga.address not in wanted:
                continue
            on_primary = security.secured_in(ga.id, primary)
            if on_primary == security.secured_in(ga.id, secondary):
                continue
            key, made = self._group_key(state, ga)
            created = created or made
            if key is None:
                continue
            entries.append((ga.address, key, on_primary))
            secured, other = (
                (primary, secondary) if on_primary else (secondary, primary)
            )
            self._add_senders(
                senders,
                security,
                (ga.id, ga.address, secured, other),
                device_id,
                can_send,
                tunnel_senders,
            )
        if created:
            session.commit()
        return entries, sorted(senders.items())

    def _group_key(self, state: _Open, ga: GroupAddress) -> tuple[bytes | None, bool]:
        """The key of a secured group address, and whether it was made now (one without a key
        yet gets one)."""
        created = False
        if ga.security_key is None:
            ga.security_key = self._new_group_key(state)
            ga.data_secure = True
            created = True
        value = ga.security_key
        if state.cipher is not None:
            value = state.cipher.value(value)
        return _key(value), created

    @staticmethod
    def _add_senders(
        senders: dict[int, int],
        security: ProjectSecurity,
        where: tuple[int, int, int, int | None],
        device_id: int,
        can_send: Callable[[int], bool] | None,
        tunnel_senders: Mapping[int, Sequence[tuple[int, int]]] | None,
    ) -> None:
        """Add who may send on a group address ``(id, raw address, domain it is secured in, a
        domain not to join)`` to ``senders`` (raw individual address -> last valid sequence
        number), but the device itself."""
        ga_id, address, domain, do_not_join = where
        devices, interfaces, proxies = security.senders(
            ga_id, domain, can_send, do_not_join
        )
        for other_id in sorted(devices | set(proxies)):
            other = security.devices.get(other_id)
            if other_id == device_id or other is None:
                continue
            individual = _individual_address(other)
            if individual is not None:
                senders[individual] = _last_valid_sequence_number(other)
        for tunnel, owner in (tunnel_senders or {}).get(address, ()):
            if owner in interfaces:
                senders.setdefault(tunnel, 0)

    def security_table_sizes(
        self,
        project_id: str,
        device_ids: Sequence[int] | None = None,
        can_send: Callable[[int], bool] | None = None,
        with_link: tuple[int, int] | None = None,
        sending_link: int | None = None,
        *,
        link_sends: bool = False,
    ) -> dict[int, tuple[int, int]]:
        """How many group keys and individual addresses the devices' security tables hold (of
        every device commissioned securely without ``device_ids``): what :meth:`group_security`
        gives with the tunnels of the project's bus interfaces, and the partners of
        :meth:`p2p_security`, which are in the same table as the senders. Not the entries a
        Security Proxy has for the group addresses it translates. ``can_send`` is that of
        :meth:`group_security`; without it the flags stored now decide (see
        :meth:`.ga_security.SecurityContext.can_send`), also inside a :meth:`trial`.

        With the link ``(com object id, group address id)`` counted in as well as
        :meth:`link_com_object` makes it (``link_sends`` is its ``sending``), or as if the
        group object of the link with the id ``sending_link`` sent on that one (neither is
        stored)."""
        state = self._state(project_id)
        session = state.session
        tried = with_link is not None or sending_link is not None
        with state.store.taken_back() if tried else contextlib.nullcontext():
            if sending_link is not None:
                SetComObjectSending(link_id=sending_link).apply(session)
                session.flush()
            if with_link is not None:
                com_object_id, group_address_id = with_link
                LinkComObject(
                    com_object_id=com_object_id,
                    group_address_id=group_address_id,
                    is_sending=link_sends
                    or self._sends_nowhere(session, com_object_id),
                ).apply(session)
                session.flush()
            security = project_security(session, for_tables=True)
            if device_ids is None:
                device_ids = sorted(security.commissioned)
            elif not security.commissioned.issuperset(device_ids):
                security = project_security(session)
            linked: dict[int, dict[int, int]] = {}
            for device_id, ga_id, address in (
                session.query(
                    ComObject.device_id, GroupAddress.id, GroupAddress.address
                )
                .join(ComObjectLink, ComObject.id == ComObjectLink.com_object_id)
                .join(GroupAddress, ComObjectLink.group_address_id == GroupAddress.id)
                .filter(ComObject.device_id.in_(device_ids))
                .distinct()
            ):
                linked.setdefault(device_id, {})[ga_id] = address
            if can_send is None:
                can_send = self._stored_flags_let_send(
                    session, security, {ga for gas in linked.values() for ga in gas}
                )
            p2p = self._resolved_p2p_links(state)
            sizes: dict[int, tuple[int, int]] = {}
            for device_id in device_ids:
                domain = security.domain_of(device_id)
                secured = {
                    ga_id: address
                    for ga_id, address in linked.get(device_id, {}).items()
                    if security.secured_in(ga_id, domain)
                }
                senders: dict[int, int] = {}
                if domain is not None:
                    for ga_id, address in secured.items():
                        self._add_senders(
                            senders,
                            security,
                            (ga_id, address, domain, None),
                            device_id,
                            can_send,
                            {address: security.tunnels.get(ga_id, ())},
                        )
                partners = _p2p_partners(p2p, device_id, {})
                addresses = {*senders, *(address for address, _key, _roles in partners)}
                sizes[device_id] = (len(secured), len(addresses))
            return sizes

    def security_table_bounds(
        self, project_id: str, device_ids: Collection[int]
    ) -> tuple[dict[int, int], int]:
        """What :meth:`security_table_sizes` cannot exceed, much faster: how many group
        addresses each of the devices is linked to, and how many individual addresses can
        send in the project."""
        session = self._state(project_id).session
        linked = dict.fromkeys(device_ids, 0)
        for device_id, count in (
            session.query(
                ComObject.device_id,
                func.count(ComObjectLink.group_address_id.distinct()),
            )
            .join(ComObjectLink, ComObject.id == ComObjectLink.com_object_id)
            .filter(ComObject.device_id.in_(device_ids))
            .group_by(ComObject.device_id)
        ):
            linked[device_id] = count
        partners = any(xml for (xml,) in session.query(Installation.p2p_links_xml))
        senders = (
            session.query(func.count(Device.id)).scalar() or 0
            if partners
            else len(commissioned_devices(session))
        )
        tunnels = session.query(func.count(DeviceAdditionalAddress.id)).scalar() or 0
        return linked, senders + tunnels

    @staticmethod
    def _stored_flags_let_send(
        session: Session, security: ProjectSecurity, group_addresses: Collection[int]
    ) -> Callable[[int], bool]:
        """Whether a group object sending on one of the group addresses (ids) can send, by its
        flags as stored now."""
        sending = {
            com_object_id
            for com_object_id, _device_id, ga_id, sends in security.links
            if sends and ga_id in group_addresses
        }
        # In portions: SQLite takes a limited number of values in a statement.
        rows = {
            com_object.id: com_object
            for ids in itertools.batched(sending, 10_000, strict=False)
            for com_object in session.query(ComObject).filter(ComObject.id.in_(ids))
        }
        known: dict[int, bool] = {}

        def can_send(com_object_id: int) -> bool:
            if com_object_id not in known:
                row = rows.get(com_object_id)
                known[com_object_id] = row is None or security.context.can_send(row)
            return known[com_object_id]

        return can_send

    def set_device_sequence_number(
        self, project_id: str, device_id: int, sequence_number: int
    ) -> None:
        """Record the device's next Sequence Number Sending, read at the end of a secured
        download (``<Security @SequenceNumber>`` with its timestamp). Stored directly, like the
        Tool Keys: it describes the device, not an edit."""
        state = self._state(project_id)
        security = self._security_element(state, device_id)
        security.set("SequenceNumber", str(sequence_number))
        security.set("SequenceNumberTimestamp", _sequence_timestamp())
        self._store_security(state, device_id, security)

    def p2p_security(
        self,
        project_id: str,
        device_id: int,
        role_masks: Mapping[str, int] | None = None,
    ) -> list[tuple[int, bytes, int]]:
        """The device's secure point-to-point / broadcast partners as ``(partner individual
        address (raw), 16-octet key, roles)``, read from the installation's ``<P2PLinks>``.
        ``roles`` are the roles the partner has on this device (3/5/1 6.3.6.1): the masks
        (``role_masks``, this device's application ``SecurityRole @Id`` -> ``@Mask``) of the roles
        the partner's endpoint lists, ORed; roles of other applications are not this device's.
        Endpoints resolve by the device's source ``@Id``; a link whose partner cannot be resolved
        is skipped."""
        return _p2p_partners(
            self._resolved_p2p_links(self._state(project_id)),
            device_id,
            role_masks or {},
        )

    @staticmethod
    def _resolved_p2p_links(state: _Open) -> list[_P2PLink]:
        """The installation's ``<P2PLinks>`` with their devices, those with a key only."""
        stored = [
            xml for (xml,) in state.session.query(Installation.p2p_links_xml) if xml
        ]
        if not stored:
            return []
        owner_of = {
            other.source_id: other
            for other in state.session.query(Device)
            if other.source_id
        }
        links: list[_P2PLink] = []
        for xml in stored:
            for value, endpoints in _p2p_links(xml):
                if value and state.cipher is not None:
                    value = state.cipher.value(value)
                key = _key(value)
                if key is not None:
                    links.append(
                        (key, [(owner_of.get(ref), roles) for ref, roles in endpoints])
                    )
        return links

    def device_keys(self, project_id: str, device_id: int) -> DeviceKeys | None:
        """The device's tool keys from its ``<Security>`` and its FDSK from the device certificate
        of its serial number, or ``None`` when it has none of them."""
        state = self._state(project_id)
        device = state.session.get(Device, device_id)
        if device is None:
            return None
        certificate = self.device_certificates(project_id).get(device.serial_number)
        fdsk = certificate.key if certificate is not None else None
        raw = (device.extra_subtrees or {}).get("Security")
        try:
            security = ET.fromstring(raw) if raw else ET.Element("Security")
        except ET.ParseError:
            security = ET.Element("Security")

        def key(value: str | None) -> bytes | None:
            if value and state.cipher is not None:
                value = state.cipher.value(value)
            return _key(value)

        unconfirmed = [key(value) for value in unconfirmed_keys(device)]
        keys = DeviceKeys(
            tool_key=key(security.get("ToolKey")),
            loaded_tool_key=key(security.get("LoadedToolKey")),
            fdsk=fdsk,
            unconfirmed=tuple(value for value in unconfirmed if value is not None),
        )
        return keys if keys.tool_key or keys.loaded_tool_key or keys.fdsk else None

    def rename_line(self, project_id: str, line_id: int, name: str) -> None:
        self._state(project_id).store.append(RenameLine(line_id=line_id, name=name))

    def rename_group_address(
        self, project_id: str, group_address_id: int, name: str
    ) -> None:
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if ga is not None and ga.name == name:
            return
        state.store.append(
            RenameGroupAddress(group_address_id=group_address_id, name=name)
        )

    def set_group_address_address(
        self,
        project_id: str,
        group_address_id: int,
        new_address: int,
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Renumber a group address to ``new_address``, moving it (and its com-object links) under
        the range chain for the new address. Mirrors ETS's "change address": links are preserved
        because they reference the group address by id. Raises ``ValueError`` if the group address
        is unknown or ``new_address`` is outside the valid 1..65535 range,
        :class:`GroupAddressInUseError` if another group address in the same installation already
        uses it, and ``GroupAddressSecurityError`` when its devices cannot take the Security of its
        new groups (see :meth:`move_group_address`).
        """
        self.set_group_address_addresses(
            project_id,
            [(group_address_id, new_address)],
            requires_security=requires_security,
        )

    def set_group_address_addresses(
        self,
        project_id: str,
        addresses: Sequence[tuple[int, int]],
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Renumber group addresses (each id once, with its new address) in this order, each as
        :meth:`set_group_address_address` does, as one step: all of them or none."""
        state = self._state(project_id)
        rows = {
            ga.id: ga
            for ids in portions([ga_id for ga_id, _ in addresses])
            for ga in state.session.query(GroupAddress).filter(GroupAddress.id.in_(ids))
        }
        # Free style has no address-derived folder hierarchy: keep the group address under its
        # current range (empty levels) rather than forcing it into the catch-all range, which the
        # range-start match cannot place correctly against imported non-canonical Free ranges.
        style = self._style(state)
        free, names = style is GroupAddressStyle.FREE, self.range_names()
        # How often each of the new addresses is in use, per installation.
        in_use: dict[int, Counter[int]] = {}
        for numbers in portions({number for _, number in addresses}):
            for installation_id, number in (
                state.session.query(GroupRange.installation_id, GroupAddress.address)
                .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
                .filter(GroupAddress.address.in_(numbers))
            ):
                in_use.setdefault(installation_id, Counter())[number] += 1
        # Per installation and the start addresses of the levels.
        places: dict[
            tuple[int, tuple[int, ...]], tuple[list[list[Any]], GroupRange | None]
        ] = {}
        events: list[Event] = []
        for index, (ga_id, new_address) in enumerate(addresses):
            if (ga := rows.get(ga_id)) is None:
                raise ValueError(f"unknown group address {ga_id}")
            if new_address == ga.address:
                continue  # changing nothing must not append an event (would drop the redo branch)
            if not (1 <= new_address <= 0xFFFF):
                raise ValueError(
                    f"address {new_address} is outside the valid range 1..65535"
                )
            installation_id = ga.group_range.installation_id
            used = in_use.setdefault(installation_id, Counter())
            used[ga.address] -= 1
            if used[new_address] > 0:
                at_address = (
                    state.session.query(GroupAddress)
                    .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
                    .filter(
                        GroupRange.installation_id == installation_id,
                        GroupAddress.address == new_address,
                    )
                )
                # Those before this one in the step count with their new address.
                changed = dict(addresses[:index])
                user = next(
                    other
                    for other in [*at_address, *rows.values()]
                    if changed.get(other.id, other.address) == new_address
                    and other.group_range.installation_id == installation_id
                )
                raise GroupAddressInUseError(
                    format_ga(new_address, style), user.id, user.name
                )
            used[new_address] += 1
            stored: list[list[Any]] = []
            if not free:
                levels = ranges_for(new_address, style, names)
                key = installation_id, tuple(start for start, _, _ in levels)
                if key not in places:
                    stored = self._stored_levels(state, installation_id, levels)
                    places[key] = (
                        stored,
                        self._last_range(state.session, installation_id, stored),
                    )
                stored, place = places[key]
                self._check_new_place(state, ga, place, requires_security)
            events.append(
                SetGroupAddressAddress(
                    group_address_id=ga_id,
                    installation_id=installation_id,
                    address=new_address,
                    levels=[list(level) for level in stored],
                )
            )
        self._append_together(state, events)

    @staticmethod
    def _last_range(
        session: Session, installation_id: int, levels: Iterable[Sequence[Any]]
    ) -> GroupRange | None:
        """The last group range of the chain ``levels`` (see :meth:`_stored_levels`) that the
        project has; those a step would make below it leave its Security as it is."""
        found: GroupRange | None = None
        for start, *_ in levels:
            child = (
                session.query(GroupRange)
                .filter_by(
                    installation_id=installation_id,
                    parent_id=None if found is None else found.id,
                    range_start=start,
                )
                .first()
            )
            if child is None:
                break
            found = child
        return found

    def set_device_name(self, project_id: str, device_id: int, name: str) -> None:
        self._state(project_id).store.append(
            SetDeviceName(device_id=device_id, name=name)
        )

    def set_device_description(
        self, project_id: str, device_id: int, description: str
    ) -> None:
        self._state(project_id).store.append(
            SetDeviceDescription(device_id=device_id, description=description)
        )

    def set_topology_description(
        self, project_id: str, kind: str, element_id: int, description: str
    ) -> None:
        """The description of an area, a line or a segment (``kind`` "area", "line" or
        "segment"); undoable."""
        self._state(project_id).store.append(
            SetTopologyDescription(
                kind=kind, element_id=element_id, description=description
            )
        )

    def set_topology_address(
        self,
        project_id: str,
        kind: str,
        element_id: int,
        address: int,
        *,
        couplers: Collection[int] = (),
    ) -> None:
        """The address of an area or a line (``kind`` "area" or "line"), 0 to 15 and not that of
        another one beside it; its devices' individual addresses change with it and are no
        longer the downloaded ones (see :func:`_address_change_events`). One undo step.

        Raises ``ValueError`` for an address out of range or in use, ``KeyError`` for an unknown
        element."""
        state = self._state(project_id)
        if not 0 <= address <= 15:
            raise ValueError(f"address {address} is not between 0 and 15")
        if kind == "area":
            area = state.session.get(Area, element_id)
            if area is None:
                raise KeyError(f"No area {element_id}")
            siblings = [
                a.address
                for a in state.session.query(Area).filter(
                    Area.installation_id == area.installation_id, Area.id != area.id
                )
            ]
            lines = list(area.lines)
        elif kind == "line":
            line = state.session.get(Line, element_id)
            if line is None:
                raise KeyError(f"No line {element_id}")
            siblings = [
                ln.address
                for ln in state.session.query(Line).filter(
                    Line.area_id == line.area_id, Line.id != line.id
                )
            ]
            lines = [line]
        else:
            raise KeyError(f"No {kind} {element_id}")
        if address in siblings:
            raise ValueError(f"address {address} is in use")
        events: list[Event] = [
            SetTopologyAddress(kind=kind, element_id=element_id, address=address),
            *_address_change_events(
                (d for ln in lines for s in ln.segments for d in s.devices), couplers
            ),
        ]
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def set_group_description(
        self, project_id: str, kind: str, element_id: int, description: str
    ) -> None:
        """The description of a group range or a group address (``kind`` "group_range" or
        "group_address"); undoable. The description already set records nothing."""
        state = self._state(project_id)
        model = GroupRange if kind == "group_range" else GroupAddress
        element = state.session.get(model, element_id)
        if element is not None and element.description == description:
            return
        state.store.append(
            SetGroupDescription(
                kind=kind, element_id=element_id, description=description
            )
        )

    def set_group_range_number(
        self, project_id: str, range_id: int, number: int
    ) -> None:
        """Give a main group (0 to 31) or a middle group (0 to 7) another number; its group
        addresses move with it. Undoable.

        Raises ``ValueError`` for a number out of range, one in use by another group beside it, or
        a project in the Free style (its groups have no number), and
        :class:`ReservedGroupAddressError` when one of its group addresses would become 0/0/0;
        ``KeyError`` for an unknown range."""
        state = self._state(project_id)
        group_range = state.session.get(GroupRange, range_id)
        if group_range is None:
            raise KeyError(f"No group range {range_id}")
        style = self._style(state)
        if style is GroupAddressStyle.FREE:
            raise ValueError("groups of the Free style have no number")
        parent = group_range.parent
        if parent is None:
            if not 0 <= number <= 31:
                raise ValueError(f"main group {number} is not between 0 and 31")
            start = number << 11
        else:
            if not 0 <= number <= 7:
                raise ValueError(f"middle group {number} is not between 0 and 7")
            start = (parent.range_start & ~0x7FF) | (number << 8)
        offset = start - numbered_start(group_range.range_start)
        if offset == 0:
            return
        end = group_range.range_end + offset
        siblings = state.session.query(GroupRange).filter(
            GroupRange.installation_id == group_range.installation_id,
            GroupRange.parent_id == group_range.parent_id,
            GroupRange.id != group_range.id,
        )
        if any(s.range_start <= end and start <= s.range_end for s in siblings):
            raise GroupMoveError(
                GroupMoveRefusal.NUMBER_IN_USE,
                f"group {number} is in use",
                format_group_range(start, style, 0 if parent is None else 1),
            )
        if self._holds_address(group_range, -offset):
            raise ReservedGroupAddressError(
                format_ga(-offset, style), format_ga(0, style)
            )
        self._check_moved_addresses(state, group_range, offset)
        state.store.append(
            SetGroupRangeAddress(
                range_id=range_id,
                offset=offset,
                starts=moved_range_starts(group_range, offset, numbered=True),
            )
        )

    def _holds_address(self, group_range: GroupRange, address: int) -> bool:
        """Whether the group range, or one below it, has the group address ``address``."""
        return any(ga.address == address for ga in group_range.group_addresses) or any(
            self._holds_address(child, address) for child in group_range.children
        )

    def move_group_range(
        self,
        project_id: str,
        range_id: int,
        main_group_id: int | None,
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Put a middle group below another main group (three-level style), with its group
        addresses: it keeps its number when that is free there, else it gets the lowest free
        one; 0/0 is not free for a group whose first group address would become 0/0/0. In the
        Free style a range goes into any other range, or to the top with ``main_group_id`` None
        (see :meth:`_move_free_range`). Undoable.

        Raises ``ValueError`` when it is no middle group, the target no main group, no middle
        group is free there or a group address it moves to is taken, ``GroupAddressSecurityError``
        when the devices of a group address in it cannot take the Security there (see
        :meth:`move_group_address`); ``KeyError`` for an unknown range."""
        state = self._state(project_id)
        if self._style(state) is GroupAddressStyle.FREE:
            self._move_free_range(state, range_id, main_group_id, requires_security)
            return
        group_range = state.session.get(GroupRange, range_id)
        target = (
            state.session.get(GroupRange, main_group_id)
            if main_group_id is not None
            else None
        )
        if group_range is None or target is None:
            raise KeyError(f"No group range {range_id} or {main_group_id}")
        if self._style(state) is not GroupAddressStyle.THREE_LEVEL:
            raise ValueError("only the three-level style has middle groups")
        if group_range.parent is None or target.parent is not None:
            raise ValueError("only a middle group goes below a main group")
        if group_range.parent_id == target.id:
            return
        used = {(child.range_start >> 8) & 7 for child in target.children}
        old_start = numbered_start(group_range.range_start)
        if target.range_start <= 1 and self._holds_address(group_range, old_start):
            used.add(0)
        own = (group_range.range_start >> 8) & 7
        free = [own] if own not in used else [n for n in range(8) if n not in used]
        if not free:
            raise GroupMoveError(
                GroupMoveRefusal.NO_FREE_GROUP,
                "the main group has no free middle group",
            )
        start = (target.range_start & ~0x7FF) | (free[0] << 8)
        offset = start - old_start
        self._check_moved_addresses(state, group_range, offset)
        self._check_new_place(state, group_range, target, requires_security)
        state.store.append(
            MoveGroupRange(
                range_id=range_id,
                new_parent_id=target.id,
                offset=offset,
                starts=moved_range_starts(group_range, offset, numbered=True),
            )
        )

    def _move_free_range(
        self,
        state: _Open,
        range_id: int,
        parent_id: int | None,
        requires_security: Callable[[int], bool] | None,
    ) -> None:
        """Put a Free style range into the range ``parent_id`` (None: to the top), with the
        ranges and group addresses in it: it keeps its addresses when they fit there (within
        the new parent, beside its ranges), else it goes to the next place it fits (the lowest
        one when there is none after), its group addresses moving with it.

        Raises ``ValueError`` when it would go into itself or a range in it, or fits nowhere
        there, or a group address it moves to is taken; ``KeyError`` for an unknown range."""
        group_range = state.session.get(GroupRange, range_id)
        parent = (
            state.session.get(GroupRange, parent_id) if parent_id is not None else None
        )
        if group_range is None or (parent_id is not None and parent is None):
            raise KeyError(f"No group range {range_id} or {parent_id}")
        if group_range.parent_id == parent_id:
            return
        node = parent
        while node is not None:
            if node.id == range_id:
                raise GroupMoveError(
                    GroupMoveRefusal.INTO_ITSELF, "a group range cannot go into itself"
                )
            node = node.parent
        # A range can start at 0, but no group address is there.
        low, high = (
            (max(1, parent.range_start), parent.range_end)
            if parent is not None
            else (1, 0xFFFF)
        )
        old_start = max(1, group_range.range_start)
        siblings = state.session.query(
            GroupRange.range_start, GroupRange.range_end
        ).filter(
            GroupRange.installation_id == group_range.installation_id,
            GroupRange.parent_id.is_(None)
            if parent_id is None
            else GroupRange.parent_id == parent_id,
        )
        size = group_range.range_end - old_start + 1
        taken = list(siblings)
        start = place_range(
            low,
            high,
            taken,
            size,
            Allocation.START_WITH,
            old_start,
        )
        if start is None:
            raise GroupMoveError(
                GroupMoveRefusal.NO_ROOM, "the group range does not fit there"
            )
        offset = start - old_start
        self._check_moved_addresses(state, group_range, offset)
        self._check_new_place(state, group_range, parent, requires_security)
        state.store.append(
            MoveGroupRange(
                range_id=range_id,
                new_parent_id=parent_id,
                offset=offset,
                starts=moved_range_starts(group_range, offset, numbered=False),
            )
        )

    @staticmethod
    def _check_moved_addresses(
        state: _Open, group_range: GroupRange, offset: int
    ) -> None:
        """Raise ``ValueError`` when a group address of the range, or of one below it, cannot
        move by ``offset``. A range can hold one outside its span (in the Free style any address
        can be typed), or a range outside it (which earlier versions imported)."""
        if not offset:
            return
        moving: dict[int, int] = {}
        nodes = [group_range]
        while nodes:
            node = nodes.pop()
            moving.update((ga.id, ga.address + offset) for ga in node.group_addresses)
            nodes.extend(node.children)
        if not all(is_group_address(address) for address in moving.values()):
            raise GroupMoveError(
                GroupMoveRefusal.NO_ROOM, "the group range does not fit there"
            )
        used = {
            address
            for (ga_id, address) in state.session.query(
                GroupAddress.id, GroupAddress.address
            )
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(GroupRange.installation_id == group_range.installation_id)
            if ga_id not in moving
        }
        if not used.isdisjoint(moving.values()):
            raise GroupMoveError(
                GroupMoveRefusal.ADDRESS_TAKEN, "a group address it moves to is taken"
            )

    def move_group_address(
        self,
        project_id: str,
        group_address_id: int,
        range_id: int,
        *,
        requires_security: Callable[[int], bool] | None = None,
    ) -> None:
        """Put a group address into another group (a middle group, or a main group in the
        two-level style): it keeps its number within the group when that is free there (0/0/0
        never is), else it gets the lowest free one; its links move with it. In the Free style it
        goes into any range and keeps its address when the range spans it. Undoable.

        Raises ``ValueError`` when the group holds no group addresses or has none free,
        ``GroupAddressSecurityError`` when it would be secured there (Security ``On``) while a
        linked device is not commissioned securely, or put in the clear (``Off``) with a group
        object on it that requires security (``requires_security(com object id)``); ``KeyError``
        for an unknown group address or range."""
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        target = state.session.get(GroupRange, range_id)
        if ga is None or target is None:
            raise KeyError(f"No group address {group_address_id} or range {range_id}")
        style = self._style(state)
        if style is GroupAddressStyle.FREE:
            self._move_free_group_address(state, ga, target, requires_security)
            return
        holds = (
            style is GroupAddressStyle.THREE_LEVEL and target.parent is not None
        ) or (style is GroupAddressStyle.TWO_LEVEL and target.parent is None)
        if not holds:
            raise GroupMoveError(
                GroupMoveRefusal.HOLDS_NO_ADDRESSES,
                "this group holds no group addresses",
            )
        if ga.group_range_id == target.id:
            return
        used = {
            address
            for (address,) in state.session.query(GroupAddress.address)
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(
                GroupRange.installation_id == target.installation_id,
                GroupAddress.id != ga.id,
                # Only what the group can hold: several may be moved, one after the other.
                GroupAddress.address.between(target.range_start, target.range_end),
            )
        }
        own = (
            numbered_start(target.range_start)
            + ga.address
            - numbered_start(ga.group_range.range_start)
        )
        # First the address it has: it can lie in a main group, beside its middle group.
        candidates = [
            address
            for address in (ga.address, own)
            if target.range_start <= address <= target.range_end
            and is_group_address(address)
        ]
        candidates += range(max(target.range_start, 1), target.range_end + 1)
        address = next((a for a in candidates if a not in used), None)
        if address is None:
            raise GroupMoveError(
                GroupMoveRefusal.NO_FREE_ADDRESS, "the group has no free group address"
            )
        self._check_new_place(state, ga, target, requires_security)
        state.store.append(
            SetGroupAddressAddress(
                group_address_id=ga.id,
                installation_id=target.installation_id,
                address=address,
                group_range_id=target.id,
            )
        )

    def _move_free_group_address(
        self,
        state: _Open,
        ga: GroupAddress,
        target: GroupRange,
        requires_security: Callable[[int], bool] | None,
    ) -> None:
        """A group address into the Free style range ``target``: at its address when the range
        spans it, else at the range's lowest free one."""
        if ga.group_range_id == target.id:
            return
        used = {
            address
            for (address,) in state.session.query(GroupAddress.address)
            .join(GroupRange, GroupAddress.group_range_id == GroupRange.id)
            .filter(
                GroupRange.installation_id == target.installation_id,
                GroupAddress.id != ga.id,
                # Only what the group can hold: several may be moved, one after the other.
                GroupAddress.address.between(target.range_start, target.range_end),
            )
        }
        candidates = (
            [ga.address] if target.range_start <= ga.address <= target.range_end else []
        )
        candidates += range(max(target.range_start, 1), target.range_end + 1)
        address = next((a for a in candidates if a not in used), None)
        if address is None:
            raise GroupMoveError(
                GroupMoveRefusal.NO_FREE_ADDRESS, "the group has no free group address"
            )
        self._check_new_place(state, ga, target, requires_security)
        state.store.append(
            SetGroupAddressAddress(
                group_address_id=ga.id,
                installation_id=target.installation_id,
                address=address,
                group_range_id=target.id,
            )
        )

    def comment(
        self, project_id: str, kind: str, element_id: int, field: str = "comment"
    ) -> str | None:
        """An element's comment (RTF as stored), or a device's installation hints for ``field``
        "installation_hints"; ``kind`` is a ``COMMENT_KINDS`` name. None without such an element."""
        return stored_comment(self._state(project_id).session, kind, element_id, field)

    def set_comment(
        self,
        project_id: str,
        kind: str,
        element_id: int,
        comment: str,
        field: str = "comment",
    ) -> None:
        """Set an element's comment, or a device's installation hints (both RTF); undoable."""
        self._state(project_id).store.append(
            SetComment(kind=kind, element_id=element_id, comment=comment, field=field)
        )

    def completion_status(
        self, project_id: str, kind: str, element_id: int
    ) -> str | None:
        """An element's "Status" (``CompletionStatus``); ``kind`` is a ``STATUS_KINDS`` name. None
        without such an element."""
        return stored_completion_status(
            self._state(project_id).session, kind, element_id
        )

    def set_completion_status(
        self, project_id: str, kind: str, element_id: int, status: str
    ) -> None:
        """Set an element's "Status" to one of ``COMPLETION_STATUSES``; undoable."""
        if status not in COMPLETION_STATUSES:
            raise ValueError(f"unknown status {status!r}")
        if kind not in STATUS_KINDS:
            raise ValueError(f"no status for {kind!r}")
        self._state(project_id).store.append(
            SetCompletionStatus(kind=kind, element_id=element_id, status=status)
        )

    def sync_device_com_objects(
        self,
        project_id: str,
        device_id: int,
        target: list[tuple[str, str | None]],
        app_program_id: str = "",
    ) -> None:
        """Reconcile a device's com-object rows to ``target`` (the parameter-driven should-exist set
        of ``(ref_id, channel_id)``): add missing refs, remove obsolete ones (with links), keep
        survivors. Undoable. The caller computes ``target`` (the project package is ref-only).
        ``app_program_id`` resolves stored rows to the qualified per-instance ref the target speaks."""
        self._state(project_id).store.append(
            SyncDeviceComObjects(
                device_id=device_id,
                target=[[ref_id, channel_id] for ref_id, channel_id in target],
                app_program_id=app_program_id,
            )
        )

    def upsert_device_binary_data(
        self,
        project_id: str,
        device_id: int,
        name: str,
        data: bytes,
        *,
        ref_id: str = "",
        do_not_copy: bool = False,
        label: str | None = None,
    ) -> None:
        """Upsert a device's ``BinaryData`` row (keyed by ``name``) as one undo step.

        Used by DALI DCA write-backs that persist a channel's state blob into the project so
        a later .knxproj export carries what the user programmed. Replaces an existing row
        with the same ``name`` (preserving its id so an undo restores the previous content);
        creates a new row when none exists yet.
        """
        event = UpsertDeviceBinaryData(
            device_id=device_id,
            name=name,
            data=data,
            ref_id=ref_id,
            do_not_copy=do_not_copy,
        )
        store = self._state(project_id).store
        if label is None:
            store.append(event)
        else:
            store.append(CompositeEvent(events=[event], label=label))

    def edit_device_instances(
        self,
        project_id: str,
        device_id: int,
        reset: list[str],
        remove: list[str],
        modules: list[dict[str, Any]],
    ) -> None:
        self._state(project_id).store.append(
            EditDeviceInstances(device_id, reset, remove, modules)
        )

    def rebind_object_fields(
        self, project_id: str, device_id: int, fields: Mapping[int, dict[str, Any]]
    ) -> None:
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        if fields.keys() - {co.id for co in device.com_objects}:
            raise ValueError("Missing group object")
        targets = [
            {"source_id": co.id, "fields": fields.get(co.id, {})}
            for co in device.com_objects
        ]
        state.store.append(RebindDeviceComObjects(device_id, targets))

    def copy_device_binary_data(
        self,
        project_id: str,
        device_id: int,
        entries: Sequence[BinaryDataEntry],
        *,
        remove: Iterable[str] = (),
        parameters: Mapping[str, str] | None = None,
        objects: Mapping[ComObjectRef, Mapping[str, Any]] | None = None,
        keep_links: bool = True,
    ) -> None:
        """Give a device the ``BinaryData`` ``entries`` of another one, in place of its own of the
        same name and of those named in ``remove``, with the ``parameters`` that go with them, as
        one undo step. ``objects`` are the group objects the other device has, with the stored
        fields its configuration gives them, for a configuration that decides on them: the device
        gets these, keeps its own one of each with its other settings and its links (not with
        ``keep_links`` off), and has to be programmed again when something changed."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        present = {row.name: row for row in device.binary_data}
        events: list[Event] = [
            RemoveDeviceBinaryData(device_id=device_id, name=name)
            for name in remove
            if name in present
        ]
        for entry in entries:
            row = present.get(entry.name)
            if row is not None and BinaryDataEntry.of(row) == entry:
                continue
            events.append(
                UpsertDeviceBinaryData(
                    device_id=device_id,
                    name=entry.name,
                    data=entry.data,
                    ref_id=entry.ref_id,
                    do_not_copy=entry.do_not_copy,
                )
            )
        stored = {p.ref_id: p.value for p in device.parameters}
        events += [
            SetParameter(device_id=device_id, ref_id=ref, value=value)
            for ref, value in (parameters or {}).items()
            if stored.get(ref) != value
        ]
        if objects is not None:
            own = {ComObjectRef.of(co).key: co.id for co in device.com_objects}
            wanted = {ref.key: ref for ref in objects}
            if events or own.keys() != wanted.keys() or not keep_links:
                unlinked: dict[str, Any] = {"links": [], "replace_links": True}
                targets: list[dict[str, Any]] = [
                    {
                        "source_id": own.get(key),
                        "fields": {**ref._asdict(), **objects[ref]},
                        **({} if keep_links else unlinked),
                    }
                    for key, ref in wanted.items()
                ]
                events.append(RebindDeviceComObjects(device_id, targets))
        if events:
            state.store.append(CompositeEvent(events=events))

    def device_addin_data(
        self, project_id: str, device_id: int, app_id: str
    ) -> dict[str, bytes]:
        device = self._require_device(self._state(project_id), device_id)
        return {
            row.suffix: row.data for row in device.addin_data if row.app_id == app_id
        }

    def set_device_addin_data(
        self,
        project_id: str,
        device_id: int,
        app_id: str,
        entries: Mapping[str, bytes | None],
        *,
        label: str | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> None:
        """Persist app attachment changes together; None removes an entry."""
        import base64

        from .events import SetDeviceAddinData

        previous = self.device_addin_data(project_id, device_id, app_id)
        old_metadata = {
            r.suffix: r.metadata_xml
            for r in self._require_device(self._state(project_id), device_id).addin_data
            if r.app_id == app_id
        }
        changes = {
            key: base64.b64encode(value).decode("ascii") if value is not None else None
            for key, value in entries.items()
            if previous.get(key) != value
            or (
                value is not None
                and metadata is not None
                and key in metadata
                and old_metadata.get(key) != metadata[key]
            )
        }
        if changes:
            self._state(project_id).store.append(
                CompositeEvent(
                    events=[
                        SetDeviceAddinData(
                            device_id, app_id, changes, metadata=dict(metadata or {})
                        )
                    ],
                    label=label,
                )
            )

    def configure_native_device(
        self,
        project_id: str,
        device_id: int,
        name: str,
        data: bytes,
        parameters: Mapping[str, str],
        targets: list[dict[str, Any]],
        *,
        label: str | None = None,
        binary_data: Mapping[str, bytes] | None = None,
        label_as: Mapping[str, Any] | None = None,
    ) -> None:
        """Persist configuration, controls and an explicit object rebind atomically.
        ``label_as`` names the step in the history as that event (``{"type", "data"}``)."""
        from .events import RebindDeviceComObjects

        events: list[Event] = [
            RebindDeviceComObjects(device_id, targets),
            *(
                SetParameter(device_id=device_id, ref_id=ref, value=value)
                for ref, value in parameters.items()
            ),
        ]
        if binary_data is not None and name in binary_data:
            raise ValueError("Duplicate native configuration blob")
        device = self._state(project_id).session.get(Device, device_id)
        if device is None:
            raise ValueError("Device no longer exists")
        previous = {row.name: row for row in device.binary_data}
        for blob_name, payload in {name: data, **(binary_data or {})}.items():
            row = previous.get(blob_name)
            if row is not None and row.data == payload:
                continue
            events.append(
                UpsertDeviceBinaryData(
                    device_id=device_id,
                    name=blob_name,
                    data=payload,
                    ref_id=row.ref_id if row else "",
                    do_not_copy=row.do_not_copy if row else False,
                )
            )
        self._state(project_id).store.append(
            CompositeEvent(
                events=events,
                label=label,
                label_as=None if label_as is None else dict(label_as),
            )
        )

    def set_parameters(
        self,
        project_id: str,
        device_id: int,
        changes: Sequence[tuple[str, str]],
        com_object_target: list[tuple[str, str | None]] | None = None,
        app_program_id: str = "",
        label: str | None = None,
        module_instances: Sequence[tuple[str, str]] | None = None,
        removed_module_instances: Sequence[str] | None = None,
        binary_data: Mapping[str, bytes] | None = None,
        shown_as: tuple[str, str] | None = None,
    ) -> None:
        """Persist several parameter values, optionally with a com-object reconcile and the module
        instances the change created (``(instance_id, ref_id)``) and ended (saved instance ids), as
        one undo step. ``shown_as`` is the first parameter and its value as the history shows
        them."""
        parameters = [
            SetParameter(device_id=device_id, ref_id=ref_id, value=value)
            for ref_id, value in changes
        ]
        if parameters and shown_as is not None:
            parameters[0].target, parameters[0].detail = shown_as
        events: list[Event] = [*parameters]
        if module_instances or removed_module_instances:
            events.append(
                SyncDeviceModuleInstances(
                    device_id=device_id,
                    instances=[[i, r] for i, r in module_instances or ()],
                    remove=list(removed_module_instances or ()),
                )
            )
        if com_object_target is not None:
            events.append(
                SyncDeviceComObjects(
                    device_id=device_id,
                    target=[[r, c] for r, c in com_object_target],
                    app_program_id=app_program_id,
                )
            )
        if binary_data:
            device = self._require_device(self._state(project_id), device_id)
            events += self._binary_data_events(device, binary_data)
        if not events:
            return
        store = self._state(project_id).store
        if len(events) == 1 and label is None:
            store.append(events[0])
        else:
            store.append(CompositeEvent(events=events, label=label))

    def reset_device_parameters(
        self,
        project_id: str,
        device_id: int,
        values: Sequence[tuple[str, str]],
        *,
        com_object_target: Sequence[str] | None = None,
        app_program_id: str = "",
        module_instances: Sequence[tuple[str, str]] = (),
        removed_module_instances: Sequence[str] = (),
        target: str = "",
    ) -> None:
        """Take away every stored parameter value of a device and store ``values``, what its
        application calculates in a new device, as one undo step with the module instances and
        the group objects this makes and ends (as for :meth:`set_parameters`; the refs of all
        group objects the device then has, ``None``: they stay). ``target`` is the device as the
        history names it."""
        events: list[Event] = [
            ResetDeviceParameters(
                device_id=device_id, values=[list(row) for row in values], target=target
            )
        ]
        if module_instances or removed_module_instances:
            events.append(
                SyncDeviceModuleInstances(
                    device_id=device_id,
                    instances=[list(row) for row in module_instances],
                    remove=list(removed_module_instances),
                )
            )
        if com_object_target is not None:
            events.append(
                SyncDeviceComObjects(
                    device_id=device_id,
                    target=[[ref_id, None] for ref_id in com_object_target],
                    app_program_id=app_program_id,
                )
            )
        self._state(project_id).store.append(
            events[0] if len(events) == 1 else CompositeEvent(events=events)
        )

    @staticmethod
    def _binary_data_events(
        device: Device, binary_data: Mapping[str, bytes] | None
    ) -> list[Event]:
        """The events that give ``device`` the ``binary_data`` entries it lacks or holds with
        other data."""
        previous = {row.name: row for row in device.binary_data}
        events: list[Event] = []
        for name, data in (binary_data or {}).items():
            row = previous.get(name)
            if row is not None and row.data == data:
                continue
            events.append(
                UpsertDeviceBinaryData(
                    device_id=device.id,
                    name=name,
                    data=data,
                    ref_id=row.ref_id if row else "",
                    do_not_copy=row.do_not_copy if row else False,
                )
            )
        return events

    def set_parameter_and_sync_com_objects(
        self,
        project_id: str,
        device_id: int,
        ref_id: str,
        value: str,
        target: list[tuple[str, str | None]],
        app_program_id: str = "",
    ) -> None:
        """Set a parameter and reconcile the device's com-objects to ``target`` as ONE undo step (a
        function/mode change and the objects it activates/deactivates must revert together)."""
        self._state(project_id).store.append(
            CompositeEvent(
                events=[
                    SetParameter(device_id=device_id, ref_id=ref_id, value=value),
                    SyncDeviceComObjects(
                        device_id=device_id,
                        target=[[r, c] for r, c in target],
                        app_program_id=app_program_id,
                    ),
                ]
            )
        )

    def update_device_application(
        self,
        project_id: str,
        device_id: int,
        *,
        product_ref_id: str,
        hardware2program_ref_id: str | None,
        old_app_id: str,
        new_app_id: str,
        valid_ref_ids: list[str],
        order_number: str | None = None,
        hardware_name: str | None = None,
        product_name: str | None = None,
        manufacturer_name: str | None = None,
        description: str | None = None,
        additional_addresses: int = 0,
    ) -> tuple[int, int]:
        """Update a device to a newer version of the same application, keeping parameter values and
        group-address links (see :class:`UpdateDeviceApplication`). Returns ``(kept, dropped)``: how
        many parameter/com-object rows carried over and how many were dropped as incompatible.
        The device gets the additional addresses the new version has more of
        (``additional_addresses``) in the same undo step, see
        :meth:`_more_additional_addresses`."""
        state = self._state(project_id)
        event = UpdateDeviceApplication(
            device_id=device_id,
            new_product_ref_id=product_ref_id,
            new_hardware2program_ref_id=hardware2program_ref_id,
            old_app_id=old_app_id,
            new_app_id=new_app_id,
            valid_ref_ids=valid_ref_ids,
            new_order_number=order_number,
            new_hardware_name=hardware_name,
            new_product_name=product_name,
            new_manufacturer_name=manufacturer_name,
            new_description=description,
        )
        state.store.append(
            self._with_more_additional_addresses(
                state, device_id, event, additional_addresses
            )
        )
        dropped = len(event.deleted_params) + len(event.deleted_com_objects)
        device = state.session.get(Device, device_id)
        kept = (len(device.parameters) + len(device.com_objects)) if device else 0
        return kept, dropped

    def change_device_application(
        self,
        project_id: str,
        device_id: int,
        *,
        hardware2program_ref_id: str,
        new_app_id: str,
        com_objects: list[tuple[str, str | None]],
        module_instances: list[tuple[str, str]] | None = None,
        parameters: list[tuple[str, str]] | None = None,
        com_object_data: list[dict[str, Any] | None] | None = None,
        additional_addresses: int = 0,
        binary_data: Iterable[BinaryDataEntry] = (),
        bus_interfaces: Mapping[str, str] | None = None,
    ) -> None:
        """Switch a device to another application program of its hardware, starting from that
        application's defaults plus ``parameters`` and ``com_object_data`` (see
        :class:`ChangeDeviceApplication`), and the ``binary_data`` entries in place of the
        removed ones. The device gets the additional addresses the new application has more
        of (``additional_addresses``) in the same undo step, see
        :meth:`_more_additional_addresses`. ``bus_interfaces``: the ``@RefId`` of each bus
        interface in the new application, by the one it is stored with."""
        state = self._state(project_id)
        state.store.append(
            self._with_more_additional_addresses(
                state,
                device_id,
                ChangeDeviceApplication(
                    device_id=device_id,
                    new_hardware2program_ref_id=hardware2program_ref_id,
                    new_app_id=new_app_id,
                    com_objects=[[ref, channel] for ref, channel in com_objects],
                    module_instances=[list(row) for row in module_instances or []],
                    parameters=[list(row) for row in parameters or []],
                    com_object_data=list(com_object_data or []),
                    bus_interfaces=[
                        list(names) for names in (bus_interfaces or {}).items()
                    ],
                ),
                additional_addresses,
                *(
                    UpsertDeviceBinaryData(
                        device_id=device_id,
                        name=entry.name,
                        data=entry.data,
                        ref_id=entry.ref_id,
                        do_not_copy=entry.do_not_copy,
                    )
                    for entry in binary_data
                ),
            )
        )

    def _with_more_additional_addresses(
        self, state: _Open, device_id: int, event: Event, count: int, *after: Event
    ) -> Event:
        """``event`` and the events ``after`` it, together with the additional addresses that
        take the device to ``count`` entries when it has fewer (see
        :meth:`_more_additional_addresses`)."""
        more = self._more_additional_addresses(state, device_id, count)
        events = [event, *after, *(() if more is None else (more,))]
        return event if len(events) == 1 else CompositeEvent(events=events)

    def _more_additional_addresses(
        self, state: _Open, device_id: int, count: int
    ) -> SetDeviceAdditionalAddresses | None:
        """The entries that take the device to ``count`` additional addresses, the new ones with
        addresses as :meth:`assign_additional_addresses` picks them; ``None`` when it has as many
        already. When the line has too few free numbers the new entries stay without an address
        (assigning them reports it), so the application change itself still goes through."""
        device = self._require_device(state, device_id)
        entries = additional_address_entries(device)
        if len(entries) >= count:
            return None
        added = [_empty_additional_entry() for _ in range(count - len(entries))]
        if device.segment is not None:
            with contextlib.suppress(AdditionalAddressError):
                _fill_additional_entries(
                    added, self._line_numbers_in_use(state, device.segment.line_id)
                )
        return SetDeviceAdditionalAddresses(
            device_id=device_id, entries=entries + added
        )

    def move_device(
        self,
        project_id: str,
        device_id: int,
        segment_id: int,
        address: int | None,
        *,
        couplers: Collection[int] = (),
    ) -> None:
        """Move a device to ``segment_id`` with the device number ``address``. Moved to another
        line, its additional addresses are assigned again in the new line, in the same undo step;
        too few free numbers there raise :class:`AdditionalAddressError`. A new individual
        address is no longer the downloaded one (see :meth:`_address_change_events`)."""
        state = self._state(project_id)
        if address is not None:
            self._check_unique_address(state, segment_id, address, exclude=device_id)
        events: list[Event] = [
            MoveDevice(device_id=device_id, segment_id=segment_id, address=address)
        ]
        device = state.session.get(Device, device_id)
        target = state.session.get(Segment, segment_id)
        if device is not None and target is not None:
            other_line = (
                device.segment is None or device.segment.line_id != target.line_id
            )
            if device.additional_addresses and other_line:
                entries = additional_address_entries(device)
                for entry in entries:
                    entry["address"] = None
                used = self._line_numbers_in_use(
                    state, target.line_id, without_device=device_id
                )
                if address is not None:
                    used.add(address)
                _fill_additional_entries(entries, used)
                events.append(
                    SetDeviceAdditionalAddresses(device_id=device_id, entries=entries)
                )
            if other_line or device.address != address:
                events.extend(_address_change_events([device], couplers))
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def unlink_device(
        self, project_id: str, device_id: int, *, couplers: Collection[int] = ()
    ) -> None:
        """Take a device off its line ("Unlink" in the topology): it is on no line then and has
        no individual address, nor addresses for its additional addresses (the entries stay).
        One undo step; its individual address is no longer the downloaded one (see
        :meth:`_address_change_events`). Nothing happens for a device on no line. Raises
        ``KeyError`` for an unknown device."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        if device.segment_id is None:
            return
        events: list[Event] = [
            MoveDevice(device_id=device_id, segment_id=None, address=None)
        ]
        if device.additional_addresses:
            entries = additional_address_entries(device)
            for entry in entries:
                entry["address"] = None
            events.append(
                SetDeviceAdditionalAddresses(device_id=device_id, entries=entries)
            )
        events.extend(_address_change_events([device], couplers))
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def park_device(
        self, project_id: str, device_id: int, *, couplers: Collection[int] = ()
    ) -> None:
        """Clear a device's device number ("Park" in the topology): it stays on its line and
        segment ("1.5.-"), its additional addresses keep theirs. One undo step; its individual
        address is no longer the downloaded one (see :meth:`_address_change_events`). Nothing
        happens for a device without a device number or on no line. Raises ``KeyError`` for an
        unknown device."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        if device.segment_id is None or device.address is None:
            return
        events: list[Event] = [
            MoveDevice(device_id=device_id, segment_id=device.segment_id, address=None)
        ]
        events.extend(_address_change_events([device], couplers))
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))

    def move_line(
        self,
        project_id: str,
        line_id: int,
        area_id: int,
        *,
        coupler_of: CouplerOf | None = None,
        ip_routers: Collection[int] = (),
        line_names: Mapping[int, str] | None = None,
        couplers: Collection[int] = (),
    ) -> int:
        """Put a sub line into another area, one undo step; its devices' individual addresses are
        no longer the downloaded ones (``couplers``: see :func:`_address_change_events`). It keeps its number when that is
        free there, else gets the lowest free one; its devices keep their device numbers. Its
        main segment takes the domain address of the area's main line when it has its medium,
        none on TP or IP, else a new one. The couplers on the line (``coupler_of``: a device's
        coupler data and name, None for no coupler) are checked where they end up. Returns the
        line's number. Raises ``MediumError`` for a move the rules refuse, ``KeyError`` for an
        unknown line or area."""
        state = self._state(project_id)
        line = state.session.get(Line, line_id)
        area = state.session.get(Area, area_id)
        if line is None or area is None:
            raise KeyError(f"No line {line_id} or area {area_id}")
        lines = line_views(area.installation, line_names)
        view = next(v for v in lines if v.id == line_id)
        target_lines = [v for v in lines if v.area == area.address]
        check_line_move(view, target_lines, area.address)
        used = {v.address for v in target_lines}
        number = (
            line.address
            if line.address not in used
            else min(n for n in range(1, MAX_LINES) if n not in used)
        )
        moved = replace(view, area=area.address, address=number)
        after = [moved if v.id == line_id else v for v in lines]
        if coupler_of is not None:
            for segment in line.segments:
                for device in segment.devices:
                    self._check_moved_coupler(
                        after, segment.id, device, coupler_of, ip_routers
                    )
        events: list[Event] = [
            MoveLine(line_id=line_id, area_id=area_id, address=number)
        ]
        main = _main_segment(line)
        target_main = next((v for v in target_lines if v.address == 0), None)
        domain = _moved_line_domain(
            main.medium_type,
            target_main.main if target_main is not None else None,
            {
                s.domain_address
                for v in lines
                for s in v.segments
                if s.domain_address is not None and s.id != main.id
            },
        )
        if domain != main.domain_address:
            events.append(
                SetSegmentDomainAddress(segment_id=main.id, domain_address=domain)
            )
        events.extend(
            _address_change_events(
                (d for s in line.segments for d in s.devices), couplers
            )
        )
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))
        return number

    def move_segment(
        self,
        project_id: str,
        segment_id: int,
        line_id: int,
        *,
        coupler_of: CouplerOf | None = None,
        ip_routers: Collection[int] = (),
        line_names: Mapping[int, str] | None = None,
        couplers: Collection[int] = (),
    ) -> int:
        """Put a sub-segment onto another line, one undo step; it gets the line's lowest free
        segment number, and its devices' individual addresses are no longer the downloaded ones
        (``couplers``: see :func:`_address_change_events`). Its devices keep their device numbers unless one of them is taken in
        the line: then each whose number is taken gets the line's lowest free one (none when
        no number is left). Devices with additional addresses get them again in the line. The
        segment couplers on it (``coupler_of``) are checked where they end up. Returns the
        segment's number; nothing changes when it is on the line already. Raises
        ``MediumError`` for a move the rules refuse, :class:`AdditionalAddressError` when the
        line has too few free numbers for additional addresses, ``KeyError`` for an unknown
        segment or line."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        line = state.session.get(Line, line_id)
        if segment is None or line is None:
            raise KeyError(f"No segment {segment_id} or line {line_id}")
        lines = line_views(line.area.installation, line_names)
        source = next(v for v in lines if v.id == segment.line_id)
        target = next(v for v in lines if v.id == line_id)
        view = next(s for s in source.segments if s.id == segment_id)
        is_main = view.number == source.main.number
        if segment.line_id == line_id and not is_main:
            return segment.number
        check_segment_move(view, is_main, target)
        taken_numbers = {s.number for s in target.segments}
        number = min(n for n in range(1, MAX_SEGMENTS) if n not in taken_numbers)
        moved = replace(view, number=number)
        after = [
            replace(v, segments=(*v.segments, moved))
            if v.id == line_id
            else replace(v, segments=tuple(s for s in v.segments if s.id != segment_id))
            if v.id == source.id
            else v
            for v in lines
        ]
        devices = sorted(
            segment.devices, key=lambda d: (d.address is None, d.address, d.id)
        )
        if coupler_of is not None:
            for device in devices:
                self._check_moved_coupler(
                    after, segment_id, device, coupler_of, ip_routers
                )
        events: list[Event] = [
            MoveSegment(segment_id=segment_id, line_id=line_id, number=number)
        ]
        taken = {n for s in target.segments for _id, n in s.devices if n is not None}
        numbers = [d.address for d in devices]
        used = self._line_numbers_in_use(state, line_id) | {
            n for n in numbers if n is not None and n not in taken
        }
        renumber = (
            bool(taken)
            and any(n in taken for n in numbers if n is not None)
            and len(numbers) == len(set(numbers))
        )
        for device in devices:
            if device.address is None:
                continue
            if renumber and device.address in taken:
                new = next((n for n in range(1, 256) if n not in used), None)
                if new is not None:
                    used.add(new)
                events.append(
                    MoveDevice(device_id=device.id, segment_id=segment_id, address=new)
                )
            else:
                taken.add(device.address)
        for device in devices:
            if not device.additional_addresses:
                continue
            entries = additional_address_entries(device)
            for entry in entries:
                entry["address"] = None
            _fill_additional_entries(entries, used)
            used.update(cast(int, entry["address"]) for entry in entries)
            events.append(
                SetDeviceAdditionalAddresses(device_id=device.id, entries=entries)
            )
        events.extend(_address_change_events(devices, couplers))
        state.store.append(events[0] if len(events) == 1 else CompositeEvent(events))
        return number

    def _check_moved_coupler(
        self,
        lines: Sequence[LineView],
        segment_id: int,
        device: Device,
        coupler_of: CouplerOf,
        ip_routers: Collection[int],
    ) -> None:
        """Raise a ``MediumError`` when ``device`` is a coupler that may not be on the segment
        ``segment_id`` of the topology ``lines`` (as it is after a move)."""
        found = coupler_of(device.id, device.hardware2program_ref_id)
        if found is None:
            return
        coupler, label = found
        check_coupler(
            lines,
            segment_id,
            coupler,
            label,
            ip_routers=ip_routers,
            moving={device.id},
        )

    # --- undo / redo / history --------------------------------------------

    def undo(self, project_id: str) -> bool:
        return self._state(project_id).store.undo()

    def redo(self, project_id: str) -> bool:
        return self._state(project_id).store.redo()

    def require_unchanged(self, project_id: str) -> None:
        """Raise a :class:`ProjectWriteError` when another editor has changed the project since
        it was opened here: no edit can be made then until it is opened again."""
        self._state(project_id).store.require_unchanged()

    @contextlib.contextmanager
    def trial(self, project_id: str) -> Generator[set[int]]:
        """Try edits, undo or redo out: nothing done inside is kept. Yields the set of the
        devices whose group communication it changes (see :meth:`.EventStore.trial`)."""
        with self._state(project_id).store.trial() as affected:
            yield affected

    @contextlib.contextmanager
    def check_steps(
        self, project_id: str, refusal: Callable[[Collection[int]], str | None]
    ) -> Generator[None]:
        """Make each edit inside only when ``refusal`` allows it for the devices whose group
        communication it changes, else raise ``StepRefused`` (see
        :meth:`.EventStore.check_steps`)."""
        with self._state(project_id).store.check_steps(refusal):
            yield

    def keep_ids_unique(self, project_id: str) -> None:
        """From now on nothing new gets an id something had before (see
        :meth:`.EventStore.keep_ids_unique`)."""
        self._state(project_id).store.keep_ids_unique()

    @contextlib.contextmanager
    def grown_security_tables(self, project_id: str) -> Generator[set[int]]:
        """Collect the devices whose security tables can be larger after the edits made inside
        (see :meth:`.EventStore.grown_tables`)."""
        with self._state(project_id).store.grown_tables() as grown:
            yield grown

    def checks_steps(self, project_id: str) -> bool:
        """Whether :meth:`check_steps` runs."""
        return self._state(project_id).store.checks_steps

    @contextlib.contextmanager
    def keep_security_tables(self, project_id: str) -> Generator[None]:
        """For many edits in a row: faster with KNX Data Secure (see
        :meth:`.EventStore.keep_security_tables`)."""
        with self._state(project_id).store.keep_security_tables():
            yield

    @contextlib.contextmanager
    def as_one_event(
        self, project_id: str, *, label_as: str | None = None
    ) -> Generator[None]:
        """Make the edits inside one event of the history (see
        :meth:`.EventStore.as_one_event`)."""
        with self._state(project_id).store.as_one_event(label_as=label_as):
            yield

    def require_own_steps(self, project_id: str) -> None:
        """Raise ``NotAsOneEvent`` inside :meth:`as_one_event`."""
        self._state(project_id).store.require_own_steps()

    @contextlib.contextmanager
    def keep_used_addresses(self, project_id: str) -> Generator[None]:
        """For many edits in a row: :meth:`next_free_group_address` reads the group addresses in
        use only once, unless an edit other than the creation of one changes them."""
        with self._state(project_id).used_addresses.keep():
            yield

    def redo_branch(self, project_id: str) -> list[HistoryEntry]:
        """The undone steps ``redo`` would make again (see :meth:`restore_redo`)."""
        return self._state(project_id).store.redo_branch()

    def restore_redo(self, project_id: str, branch: Sequence[HistoryEntry]) -> None:
        """Drop the undone steps and put ``branch`` (a :meth:`redo_branch` taken at the
        current history position) back as the ones ``redo`` makes again."""
        self._state(project_id).store.restore_redo(branch)

    def peek_undo(self, project_id: str) -> tuple[str, dict[str, Any]] | None:
        """(type, data) of the event ``undo`` would revert next — lets a caller pick a cheaper
        refresh (e.g. an in-place parameter update) instead of a full rebuild."""
        return self._state(project_id).store.peek_undo()

    def peek_redo(self, project_id: str) -> tuple[str, dict[str, Any]] | None:
        return self._state(project_id).store.peek_redo()

    def can_undo(self, project_id: str) -> bool:
        return self._state(project_id).store.can_undo()

    def can_redo(self, project_id: str) -> bool:
        return self._state(project_id).store.can_redo()

    def set_history_listener(
        self, project_id: str, changed: Callable[[], None]
    ) -> None:
        """Signal after each committed history change, including undo and redo."""
        self._state(project_id).store.on_history_change = changed

    def history_steps(self, project_id: str) -> int:
        return self._state(project_id).store.history_steps

    def cursor(self, project_id: str) -> int:
        return self._state(project_id).store.cursor

    def group_since(
        self, project_id: str, start: int, label: str | None = None
    ) -> None:
        """Make the edits after the history position ``start`` (a :meth:`cursor`) one undo step,
        ``label`` naming it (see :meth:`.EventStore.group_since`)."""
        self._state(project_id).store.group_since(start, label)

    def jump_to(self, project_id: str, event_id: int) -> None:
        self._state(project_id).store.jump_to(event_id)

    def history_base(self, project_id: str) -> object:
        """See :meth:`EventStore.history_base`."""
        return self._state(project_id).store.history_base()

    def history(self, project_id: str, *, after: int = 0) -> list[HistoryEntry]:
        return self._state(project_id).store.history(after=after)

    # --- maintenance --------------------------------------------------------

    def analyse_compaction(
        self, project_id: str, progress: ProgressCallback | None = None
    ) -> CompactResult:
        """Dry run of :meth:`compact`: what would be removed and the estimated file size."""
        state = self._state(project_id)
        return analyse_compaction(state.session, self._path(state), progress)

    def compact(
        self,
        project_id: str,
        progress: ProgressCallback | None = None,
        cancelled: Callable[[], bool] | None = None,
        expected: ProductPruneReport | None = None,
    ) -> CompactResult:
        """Remove stored product data no device uses and ``VACUUM`` the file (not undoable). With
        ``expected`` (the report of :meth:`analyse_compaction`), only what that names."""
        state = self._state(project_id)
        return compact_project(
            state.session,
            state.engine,
            self._path(state),
            progress,
            cancelled,
            expected,
        )

    # --- product data -------------------------------------------------------

    def product_data_programs(self, project_id: str) -> set[str]:
        """The hardware programs the project's product data declares: its devices with one of these
        load from the project alone, without the product in the catalog."""
        return self.imported_product_programs(project_id) | set(
            self.stored_products(project_id)
        )

    def imported_product_programs(self, project_id: str) -> set[str]:
        """The hardware programs the imported product data declares."""
        blob = self.project(project_id).imported_product_members
        return defined_programs(_hardware_of(blob))

    def imported_products(self, project_id: str) -> set[str]:
        """The products the imported product data declares."""
        blob = self.project(project_id).imported_product_members
        return defined_products(_hardware_of(blob))

    def undeclared_products(
        self, project_id: str, programs: Collection[str]
    ) -> set[tuple[str, str]]:
        """The (hardware program, product) pairs :meth:`stored_products` names although their data
        lacks the product. Reads the data of ``programs``, which holds their application programs:
        ask only for those in doubt."""
        return undeclared_products(self._state(project_id).session, programs)

    def device_products(self, project_id: str) -> list[DeviceProduct]:
        """The product data refs of each device of the project."""
        return device_products(self._state(project_id).session)

    def stored_products(self, project_id: str) -> dict[str, frozenset[str]]:
        """Each hardware program with product data of its own, with the products it has."""
        return stored_products(self._state(project_id).session)

    def store_product_rows(self, project_id: str, rows: Mapping[str, Row]) -> None:
        """Store the product data of hardware programs (see :func:`product_rows`). Not an undoable
        step: the product data only grows here, and :meth:`compact` removes what no device uses."""
        state = self._state(project_id)
        store_rows(state.session, rows)
        state.session.commit()

    def add_import_note(self, project_id: str, note: ImportLoss) -> None:
        """Add ``note`` to what the import of the project could not take over. Not an undoable
        step."""
        state = self._state(project_id)
        project = self.project(project_id)
        project.import_notes = import_notes.dumps(
            [*import_notes.loads(project.import_notes), note]
        )
        state.session.commit()

    def add_product_data(self, project_id: str, sources: Mapping[str, bytes]) -> bool:
        """Store what the project's devices use from ``sources`` (the members of the product files
        they were added from) and the project does not carry yet. Returns whether anything was
        added."""
        missing = missing_programs(
            self.device_products(project_id),
            self.imported_product_programs(project_id),
            self.imported_products(project_id),
            self.stored_products(project_id),
        )
        rows = product_rows(sources, missing, self.product_data_programs(project_id))
        if rows:
            self.store_product_rows(project_id, rows)
        return bool(rows)

    def product_archives(
        self, project_id: str, master_xml: bytes | None
    ) -> list[bytes]:
        """The project's product data as product archives the catalog imports (the imported data,
        and the data stored per program), each with the project's own ``knx_master.xml`` or else
        ``master_xml``; empty without product data or a master."""
        project = self.project(project_id)
        master = project.knx_master_xml or master_xml
        if master is None:
            return []
        archives: list[bytes] = []
        if project.imported_product_members:
            archives.append(_with_master(project.imported_product_members, master))
        stored = stored_archive(self._state(project_id).session, master)
        if stored is not None:
            archives.append(stored)
        return archives

    # --- reads ------------------------------------------------------------

    def project(self, project_id: str) -> Project:
        project = self._state(project_id).session.get(Project, project_id)
        assert project is not None
        return project

    def security_digest(self, project_id: str) -> str:
        """A digest of the KNX Secure data that is stored directly, not as an undo step, so the
        history does not tell when it changes: the devices' ``<Security>``, ``<BusInterfaces>``
        and ``<LoadedKeys>``, the backbone security and key, and the keys of the group addresses.
        Taken from the values as stored (encrypted). Empty when there is none."""
        session = self._state(project_id).session
        found: list[tuple[str, int, str, str]] = []
        for device_id, subtrees in session.query(Device.id, Device.extra_subtrees):
            for name in SECURITY_SUBTREES:
                if xml := (subtrees or {}).get(name):
                    # An undo can put an attribute back in another place.
                    found.append(("device", device_id, name, ET.canonicalize(xml)))
        for installation_id, attributes in session.query(
            Installation.id, Installation.extra_attributes
        ):
            for name in ("IPRoutingBackboneSecurity", "IPRoutingBackboneKey"):
                if value := (attributes or {}).get(name):
                    found.append(("installation", installation_id, name, value))
        for address_id, key in session.query(
            GroupAddress.id, GroupAddress.security_key
        ).filter(GroupAddress.security_key.is_not(None)):
            found.append(("group address", address_id, "security_key", key or ""))
        if not found:
            return ""
        return hashlib.sha256(repr(sorted(found)).encode()).hexdigest()

    def ensure_guid(self, project_id: str) -> str:
        """The project's GUID. A project without one (an older project file) is given one;
        this is not an undoable step."""
        state = self._state(project_id)
        project = self.project(project_id)
        if not project.guid:
            project.guid = str(uuid4())
            state.session.commit()
        return project.guid

    def origin(self, project_id: str) -> str:
        """Which state the project's history starts from (see :class:`ProjectOrigin`): the same
        for two imports of the same file. Empty for a project of an earlier version that was not
        given one yet."""
        return read_origin(self._state(project_id).session, project_id)

    def ensure_origin(self, project_id: str) -> str:
        """The project's :meth:`origin`. A project without one is given a random one, so it is
        taken for no other state; this is not an undoable step."""
        session = self._state(project_id).session
        origin = read_origin(session, project_id)
        if not origin:
            origin = str(uuid4())
            try:
                store_origin(session, project_id, origin)
                session.commit()
            except Exception:
                session.rollback()
                raise
        return origin

    def reused_ids(
        self, project_id: str, other: ProjectService, other_id: str
    ) -> dict[str, set[int]]:
        """The ids that stand for different elements here and in ``other_id`` of ``other``, another
        file of the same project (see :func:`.reused_ids.reused_ids`)."""
        return reused_ids(
            self._state(project_id).session, other._state(other_id).session
        )

    def history_mark(self, project_id: str) -> HistoryMark:
        """The history as it is now, for :meth:`is_same_element` later."""
        return history_mark(self._state(project_id).session)

    def is_same_element(
        self, project_id: str, mark: HistoryMark, model: str, element_id: int
    ) -> bool:
        """Whether the element that had ``element_id`` at ``mark`` is still in the project, and
        the id not that of another one (see :func:`.reused_ids.is_same_element`)."""
        return is_same_element(self._state(project_id).session, mark, model, element_id)

    def devices_added(self, project_id: str) -> dict[int, datetime.datetime]:
        """When each device was added by a step of the history, by its id (see
        :func:`.reused_ids.devices_added`)."""
        return devices_added(self._state(project_id).session)

    def project_traces(self, project_id: str) -> list[tuple[str, str, str]]:
        """The project log entries as ``(date, user_name, comment)``, in document order: a project
        can have thousands, read without building an object for each."""
        rows = (
            self._state(project_id)
            .session.query(
                ProjectTrace.date, ProjectTrace.user_name, ProjectTrace.comment
            )
            .filter(ProjectTrace.project_id == project_id)
            .order_by(ProjectTrace.id)
            .all()
        )
        return [(date, user, comment) for date, user, comment in rows]

    def installations(
        self, project_id: str, *, with_contents: bool = False
    ) -> list[Installation]:
        """The project's installations; ``with_contents`` also loads their topology without the
        devices, their groups without the group addresses, and their building parts, functions
        and trades, each with its members, in the same go."""
        query = (
            self._state(project_id)
            .session.query(Installation)
            .order_by(Installation.index)
        )
        if with_contents:
            query = query.options(
                selectinload(Installation.areas)
                .selectinload(Area.lines)
                .selectinload(Line.segments),
                selectinload(Installation.group_ranges),
                selectinload(Installation.spaces)
                .selectinload(Space.functions)
                .selectinload(Function.group_addresses),
                selectinload(Installation.trades).selectinload(Trade.devices),
            )
        return query.all()

    def group_address_source_ids(self, project_id: str) -> dict[int, str]:
        """The ``@Id`` every group address has from an imported project, by its id (those
        without one are left out)."""
        session = self._state(project_id).session
        return {
            ga_id: source_id
            for ga_id, source_id in session.query(
                GroupAddress.id, GroupAddress.source_id
            )
            if source_id
        }

    def topology(self, project_id: str, installation: int) -> Installation:
        return self._installation(self._state(project_id), installation)

    def devices(self, project_id: str, *, with_contents: bool = False) -> list[Device]:
        """The project's devices; ``with_contents`` also loads their parameters, module instances,
        group objects, binary data and line in the same go (for building every device)."""
        query = self._state(project_id).session.query(Device).order_by(Device.id)
        if with_contents:
            query = query.options(
                selectinload(Device.parameters),
                selectinload(Device.module_instances),
                selectinload(Device.com_objects),
                selectinload(Device.binary_data),
                selectinload(Device.segment)
                .selectinload(Segment.line)
                .selectinload(Line.area),
            )
        return query.all()

    def product_texts(self, project_id: str) -> dict[int, ProductTexts]:
        """What the project knows of the product of each device, by device id: in one query."""
        return {
            device_id: ProductTexts(product_name, order_number, manufacturer_name)
            for device_id, product_name, order_number, manufacturer_name in self._state(
                project_id
            ).session.query(
                Device.id,
                Device.product_name,
                Device.order_number,
                Device.manufacturer_name,
            )
        }

    def device_row(self, project_id: str, device_id: int) -> Device | None:
        """One of :meth:`devices`, without reading the others."""
        return self._state(project_id).session.get(Device, device_id)

    def device_snapshots(self, project_id: str) -> dict[int, tuple[str, str]]:
        """The stored device snapshots: ``device id -> (key, data)``."""
        session = self._state(project_id).session
        return {
            device_id: (key, data)
            for device_id, key, data in session.query(
                DeviceSnapshot.device_id, DeviceSnapshot.key, DeviceSnapshot.data
            )
        }

    def store_device_snapshots(
        self, project_id: str, snapshots: Mapping[int, tuple[str, str]]
    ) -> None:
        """Store ``device id -> (key, data)`` snapshots, replacing a device's previous one. Not an
        undoable step: a snapshot only caches what the device's application derives."""
        self._store_device_cache(project_id, snapshots, DeviceSnapshot)

    def store_loaded_filter_tables(
        self, project_id: str, digests: Mapping[int, str]
    ) -> None:
        """Take ``device id -> digest`` as the filter tables the couplers hold. Not an undoable
        step: it notes what a download before had left in them."""
        session = self._state(project_id).session
        try:
            for device_id, digest in digests.items():
                device = session.get(Device, device_id)
                if device is not None:
                    device.filter_table_digest = digest
            session.commit()
        except Exception:
            session.rollback()
            raise

    def note_running_download(
        self, project_id: str, device_id: int, scope: str, *, medium_config: bool
    ) -> None:
        """Note that a download of ``scope`` (a DownloadScope value) writes the device from now
        on, until :meth:`drop_running_download`. Not an undoable step."""
        session = self._state(project_id).session
        try:
            _RUNNING_DOWNLOADS.create(session.connection(), checkfirst=True)
            session.merge(
                RunningDownload(
                    device_id=device_id, scope=scope, medium_config=medium_config
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise

    def drop_running_download(self, project_id: str, device_id: int) -> None:
        """The download of the device has ended, and the project knows how."""
        session = self._state(project_id).session
        if not inspect(session.connection()).has_table(_RUNNING_DOWNLOADS.name):
            return
        try:
            session.execute(
                delete(RunningDownload).where(RunningDownload.device_id == device_id)
            )
            session.commit()
        except Exception:
            session.rollback()
            raise

    def running_downloads(self, project_id: str) -> dict[int, tuple[str, bool]]:
        """By device id, the scope of each noted download and whether it loads the medium
        configuration too (see :meth:`note_running_download`)."""
        session = self._state(project_id).session
        if not inspect(session.connection()).has_table(_RUNNING_DOWNLOADS.name):
            return {}
        return {
            row.device_id: (row.scope, row.medium_config)
            for row in session.query(RunningDownload)
        }

    def device_export_input_snapshots(
        self, project_id: str
    ) -> dict[int, tuple[str, str]]:
        """The derived export input cache of the open project (empty before its first write)."""
        session = self._state(project_id).session
        if not inspect(session.connection()).has_table(
            DeviceExportInputSnapshot.__tablename__
        ):
            return {}
        return {
            device_id: (key, data)
            for device_id, key, data in session.query(
                DeviceExportInputSnapshot.device_id,
                DeviceExportInputSnapshot.key,
                DeviceExportInputSnapshot.data,
            )
        }

    def store_device_export_input_snapshots(
        self, project_id: str, snapshots: Mapping[int, tuple[str, str]]
    ) -> None:
        """Replace cached export inputs without recording a project edit."""
        self._store_device_cache(project_id, snapshots, DeviceExportInputSnapshot)

    def _store_device_cache(
        self,
        project_id: str,
        snapshots: Mapping[int, tuple[str, str]],
        table: type[DeviceSnapshot] | type[DeviceExportInputSnapshot],
    ) -> None:
        if not snapshots:
            return
        session = self._state(project_id).session
        existing = {device_id for (device_id,) in session.query(Device.id)}
        rows = [
            {"device_id": device_id, "key": key, "data": data}
            for device_id, (key, data) in snapshots.items()
            if device_id in existing
        ]
        if not rows:
            return
        statement = sqlite_insert(table)
        try:
            schema = Base.metadata.tables[table.__tablename__]
            if schema.info.get("created_on_write"):
                schema.create(session.connection(), checkfirst=True)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[table.device_id],
                    set_={
                        "key": statement.excluded.key,
                        "data": statement.excluded.data,
                    },
                ),
                rows,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise

    def device(self, project_id: str, device_id: int) -> DeviceInfo:
        """A display-ready device (assembled individual address plus catalog/program refs)."""
        state = self._state(project_id)
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        return self._device_info(device)

    def device_infos(self, project_id: str) -> dict[int, DeviceInfo]:
        """Every device as :meth:`device` gives it, by its id, in a fixed number of reads however
        many devices there are (``selectinload`` would read again for every 500)."""
        devices = (
            self._state(project_id)
            .session.query(Device)
            .options(
                joinedload(Device.segment)
                .joinedload(Segment.line)
                .joinedload(Line.area),
                subqueryload(Device.additional_addresses),
            )
            .order_by(Device.id)
        )
        return {device.id: self._device_info(device) for device in devices.all()}

    def _device_info(self, device: Device) -> DeviceInfo:
        return DeviceInfo(
            id=device.id,
            name=device.name,
            individual_address=self._compose_ia(device),
            product_ref_id=device.product_ref_id,
            hardware2program_ref_id=device.hardware2program_ref_id,
            description=device.description,
            order_number=device.order_number,
            hardware_name=device.hardware_name,
            product_name=device.product_name,
            manufacturer_name=device.manufacturer_name,
            ip_config=device.ip_config,
            serial_number=device.serial_number,
            last_download=device.last_download,
            individual_address_loaded=device.individual_address_loaded,
            application_program_loaded=device.application_program_loaded,
            communication_part_loaded=device.communication_part_loaded,
            medium_config_loaded=device.medium_config_loaded,
            parameters_loaded=device.parameters_loaded,
            additional_addresses=tuple(self._additional_infos(device)),
            last_modified=device.last_modified,
        )

    def com_object_links(self, project_id: str, com_object_id: int) -> list[LinkInfo]:
        """A com-object's group-address links, sender flagged."""
        return self._links(
            self._state(project_id)
            .session.query(ComObjectLink)
            .filter_by(com_object_id=com_object_id)
            .order_by(ComObjectLink.id)
            .all()
        )

    def com_object_links_with_device(
        self, project_id: str, com_object_id: int, whole_devices: Collection[int]
    ) -> tuple[int | None, dict[int, list[LinkInfo]]]:
        """The device of a com-object and, by com-object, the links as :meth:`com_object_links`
        gives them, read in one query: those of all com-objects of the device when it is one of
        ``whole_devices``, else only those of this one. ``None`` and nothing for an unknown id."""
        whole = (
            select(ComObject.device_id)
            .where(ComObject.id == com_object_id)
            .where(ComObject.device_id.in_(whole_devices))
            .scalar_subquery()
        )
        rows = (
            self._state(project_id)
            .session.query(
                ComObject.device_id,
                ComObject.id,
                ComObjectLink.id,
                ComObjectLink.group_address_id,
                ComObjectLink.is_sending,
            )
            .outerjoin(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
            .filter(or_(ComObject.id == com_object_id, ComObject.device_id == whole))
            .order_by(ComObjectLink.id)
            .all()
        )
        links: dict[int, list[LinkInfo]] = {}
        for _device_id, object_id, link_id, ga_id, sending in rows:
            of_object = links.setdefault(object_id, [])
            # A com-object without links has one row without a link.
            if cast(int | None, link_id) is not None:
                of_object.append(
                    LinkInfo(
                        id=link_id,
                        com_object_id=object_id,
                        group_address_id=ga_id,
                        is_sending=sending,
                    )
                )
        return (rows[0][0] if rows else None), links

    def linked_addresses_of_device(
        self, project_id: str, com_object_id: int
    ) -> dict[int, tuple[str, str]]:
        """The address (as text) and name of every group address linked to the device of a
        com-object, by id, read in one query."""
        state = self._state(project_id)
        device = select(ComObject.device_id).where(ComObject.id == com_object_id)
        linked = (
            select(ComObjectLink.group_address_id)
            .join(ComObject, ComObjectLink.com_object_id == ComObject.id)
            .where(ComObject.device_id == device.scalar_subquery())
        )
        rows = state.session.query(
            GroupAddress.id, GroupAddress.address, GroupAddress.name
        ).filter(GroupAddress.id.in_(linked))
        style = self._style(state)
        return {ga_id: (format_ga(raw, style), name) for ga_id, raw, name in rows}

    def group_address_links(
        self, project_id: str, group_address_id: int
    ) -> list[LinkInfo]:
        """Every com-object assigned to a group address, sender flagged."""
        return self._links(
            self._state(project_id)
            .session.query(ComObjectLink)
            .filter_by(group_address_id=group_address_id)
            .order_by(ComObjectLink.id)
            .all()
        )

    def group_addresses_of_devices(
        self, project_id: str, device_ids: Iterable[int]
    ) -> dict[int, set[int]]:
        """The ids of the group addresses the group objects of each of the devices link, by the
        device's id (only those with links); a query for every few hundred devices."""
        session = self._state(project_id).session
        linked: dict[int, set[int]] = {}
        for ids in itertools.batched(device_ids, 500, strict=False):
            rows = (
                session.query(ComObject.device_id, ComObjectLink.group_address_id)
                .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
                .filter(ComObject.device_id.in_(ids))
            )
            for device_id, ga_id in rows:
                linked.setdefault(device_id, set()).add(ga_id)
        return linked

    def device_links(self, project_id: str) -> list[DeviceLinkInfo]:
        """Every group-address link of the project with its device and flags, in one query; a
        flag the project leaves to the application is ``None``."""
        rows = (
            self._state(project_id)
            .session.query(
                ComObject.device_id,
                ComObjectLink.group_address_id,
                ComObjectLink.is_sending,
                ComObject.communication_flag,
                ComObject.read_flag,
                ComObject.write_flag,
                ComObject.transmit_flag,
                ComObject.update_flag,
                ComObject.id,
            )
            .join(ComObjectLink, ComObjectLink.com_object_id == ComObject.id)
            .order_by(ComObjectLink.id)
            .all()
        )
        return [
            DeviceLinkInfo(
                device_id=device_id,
                group_address_id=ga_id,
                is_sending=bool(sending),
                communication=communication,
                read=read,
                write=write,
                transmit=transmit,
                update=update,
                com_object_id=com_object_id,
            )
            for (
                device_id,
                ga_id,
                sending,
                communication,
                read,
                write,
                transmit,
                update,
                com_object_id,
            ) in rows
        ]

    def group_addresses(self, project_id: str) -> list[GroupAddressInfo]:
        """Every group address of the project, resolved for display, in the order of the ids."""
        return [ga for _range_id, ga in self.grouped_addresses(project_id)]

    def group_address_labels(self, project_id: str) -> dict[int, tuple[int, str]]:
        """The raw value and the name of every group address by its id, in the order of the
        ids: :meth:`group_addresses` without the rest, which takes much longer to resolve."""
        rows = (
            self._state(project_id)
            .session.query(GroupAddress.id, GroupAddress.address, GroupAddress.name)
            .order_by(GroupAddress.id)
        )
        return {ga_id: (address, name) for ga_id, address, name in rows}

    def grouped_addresses(self, project_id: str) -> list[tuple[int, GroupAddressInfo]]:
        """Every group address as :meth:`group_addresses` gives it, with the id of its group:
        :meth:`group_ranges` can build the tree from it without reading the addresses again.
        The entries an edit left as they are stay the same objects, and with all of them so does
        the list: neither is to be changed."""
        return self._ga_infos(self._state(project_id))

    def address_writes(self, project_id: str) -> int:
        """A count that rises with every write that can change :meth:`grouped_addresses` or
        :meth:`group_ranges` (see :mod:`.address_writes`): while it stays the same, so do they,
        as far as the project data goes. The security context (:meth:`set_security_context`)
        counts for them as well."""
        return self._state(project_id).address_writes.count

    def device_link_writes(self, project_id: str) -> int:
        """Writes of the open project that can change the rows returned by device_links."""
        return self._state(project_id).address_writes.links

    def data_secure_writes(self, project_id: str) -> int:
        """A count that rises with every write that can change what a connection to the bus has
        to know of KNX Data Secure (:meth:`connection_group_security` and
        :meth:`secure_senders`): those of :meth:`address_writes` and the ones to group objects,
        whose flags say whether a device sends. The security context counts as well."""
        writes = self._state(project_id).address_writes
        return writes.count + writes.objects

    def model_source(self, project_id: str) -> ModelSource:
        """The rows of the whole project, each kind in its stored order (see
        :class:`ModelSource`)."""
        state = self._state(project_id)
        session = state.session
        parameters: dict[int, dict[str, str]] = {}
        # Plain values: a project has tens of thousands of them.
        for device_id, ref_id, value in session.query(
            Parameter.device_id, Parameter.ref_id, Parameter.value
        ):
            parameters.setdefault(device_id, {})[ref_id] = value
        secured = secured_group_addresses(session)
        keyed = {
            ga.id
            for ga in session.query(GroupAddress).filter(
                GroupAddress.security_key.is_not(None)
            )
            if ga.security_key and exports_key(ga, ga.id in secured)
        }
        links: dict[int, list[ModelLink]] = {}
        for com_object_id, link_id, ga_id, is_sending in session.query(
            ComObjectLink.com_object_id,
            ComObjectLink.id,
            ComObjectLink.group_address_id,
            ComObjectLink.is_sending,
        ).order_by(ComObjectLink.id):
            links.setdefault(com_object_id, []).append(
                ModelLink(id=link_id, group_address_id=ga_id, is_sending=is_sending)
            )
        com_objects = [
            ModelComObject(*row, links=tuple(links[row[0]]))
            for row in session.query(
                ComObject.id,
                ComObject.device_id,
                ComObject.ref_id,
                ComObject.instance_ref_id,
                ComObject.channel_id,
                ComObject.read_flag,
                ComObject.write_flag,
                ComObject.communication_flag,
                ComObject.transmit_flag,
                ComObject.update_flag,
                ComObject.read_on_init_flag,
                ComObject.text_override,
                ComObject.function_text_override,
                ComObject.description_override,
                ComObject.datapoint_type_override,
            )
            .filter(ComObject.links.any())
            .order_by(ComObject.id)
        ]
        group_addresses = [
            ModelGroupAddress(*row)
            for row in session.query(
                GroupAddress.id,
                GroupAddress.group_range_id,
                GroupAddress.address,
                GroupAddress.name,
                GroupAddress.datapoint_type,
                GroupAddress.description,
                GroupAddress.comment,
                GroupAddress.puid,
                GroupAddress.source_id,
            ).order_by(GroupAddress.id)
        ]
        return ModelSource(
            project=self.project(project_id),
            areas=session.query(Area).order_by(Area.id).all(),
            lines=session.query(Line).order_by(Line.id).all(),
            segments=session.query(Segment).order_by(Segment.id).all(),
            devices=session.query(Device)
            .options(selectinload(Device.module_instances))
            .order_by(Device.id)
            .all(),
            com_objects=com_objects,
            parameters=parameters,
            group_ranges=session.query(GroupRange).order_by(GroupRange.id).all(),
            group_addresses=group_addresses,
            spaces=session.query(Space).order_by(Space.id).all(),
            functions=session.query(Function)
            .options(selectinload(Function.group_addresses))
            .order_by(Function.id)
            .all(),
            keyed=keyed,
            trades=session.query(Trade)
            .options(selectinload(Trade.devices))
            .order_by(Trade.id)
            .all(),
        )

    def group_ranges(
        self,
        project_id: str,
        installation: int,
        grouped: Sequence[tuple[int, GroupAddressInfo]] | None = None,
    ) -> list[GroupRangeInfo]:
        """The installation's group-address range tree (roots → children), resolved for display;
        with the addresses in ``grouped`` (the current :meth:`grouped_addresses`) when given."""
        state = self._state(project_id)
        style = self._style(state)
        inst = self._installation(state, installation)
        addresses: dict[int, list[GroupAddressInfo]] = {}
        if grouped is None:
            grouped = self._ga_infos(state)
        for range_id, ga in grouped:
            addresses.setdefault(range_id, []).append(ga)
        children: dict[int | None, list[GroupRange]] = {}
        # Of all installations: a group can be moved below one of another installation.
        for group_range in state.session.query(GroupRange).order_by(
            GroupRange.range_start, GroupRange.id
        ):
            children.setdefault(group_range.parent_id, []).append(group_range)
        return [
            self._range_info(root, style, children, addresses)
            for root in children.get(None, [])
            if root.installation_id == inst.id
        ]

    def space_tree(self, project_id: str, installation: int) -> list[SpaceInfo]:
        """The installation's building/location tree (roots → children), with devices and functions
        resolved for display. Spaces use natural name order, ignoring case and folding common Latin accents;
        the stored sibling order is unchanged."""
        state = self._state(project_id)
        style = self._style(state)
        inst = self._installation(state, installation)
        session = state.session
        # As plain values: the Buildings view reads the tree after every edit, and a database
        # object per space, device, function and group address takes several times as long.
        devices: dict[int | None, list[_PlacedDevice]] = {}
        for device in self._placed_devices(state, Device.space_id.is_not(None)):
            devices.setdefault(device.space_id, []).append(device)
        linked: dict[int, list[tuple[FunctionGroupAddressInfo, str | None]]] = {}
        for function_id, link_id, role, ga_id, address, name, datapoint_type in (
            session.query(
                FunctionGroupAddress.function_id,
                FunctionGroupAddress.id,
                FunctionGroupAddress.role,
                GroupAddress.id,
                GroupAddress.address,
                GroupAddress.name,
                GroupAddress.datapoint_type,
            )
            .join(
                GroupAddress, FunctionGroupAddress.group_address_id == GroupAddress.id
            )
            .order_by(FunctionGroupAddress.id)
        ):
            linked.setdefault(function_id, []).append(
                (
                    FunctionGroupAddressInfo(
                        id=link_id,
                        group_address_id=ga_id,
                        text=format_ga(address, style),
                        role=role,
                        name=name or "",
                    ),
                    datapoint_type,
                )
            )
        functions: dict[int, list[FunctionInfo]] = {}
        for row in session.query(
            Function.space_id,
            Function.id,
            Function.name,
            Function.function_type,
            Function.usage_text,
            Function.description,
            Function.source_id,
        ).order_by(Function.order, Function.id):
            functions.setdefault(row.space_id, []).append(
                FunctionInfo(
                    id=row.id,
                    name=row.name,
                    function_type=row.function_type,
                    usage_text=row.usage_text,
                    group_addresses=_with_effective_roles(
                        row.function_type, linked.get(row.id, [])
                    ),
                    description=row.description,
                    source_id=row.source_id,
                )
            )
        spaces = session.query(
            Space.id,
            Space.parent_id,
            Space.installation_id,
            Space.name,
            Space.space_type,
            Space.number,
            Space.usage_text,
            Space.description,
            Space.usage,
            Space.default_line_id,
            Space.order,
            Space.puid,
        ).all()
        roots: list[SpaceInfo] = []
        below: dict[int, list[SpaceInfo]] = {}
        for space in sorted(spaces, key=lambda s: _space_order(s.name, s.order, s.id)):
            info = SpaceInfo(
                id=space.id,
                name=space.name,
                space_type=space.space_type,
                number=space.number,
                usage_text=space.usage_text,
                description=space.description,
                children=below.setdefault(space.id, []),
                devices=[
                    device.info
                    for device in sorted(
                        devices.get(space.id, []), key=lambda d: d.order
                    )
                ],
                functions=functions.get(space.id, []),
                usage=space.usage,
                default_line_id=space.default_line_id,
                puid=space.puid,
            )
            if space.parent_id is not None:
                below.setdefault(space.parent_id, []).append(info)
            elif space.installation_id == inst.id:
                roots.append(info)
        return roots

    def unassigned_devices(
        self, project_id: str, installation: int
    ) -> list[SpaceDeviceInfo]:
        """Devices in the installation that are not placed in any space (``space_id IS NULL``)."""
        return self.space_devices(project_id, installation, unassigned_only=True)

    def space_devices(
        self, project_id: str, installation: int, *, unassigned_only: bool = False
    ) -> list[SpaceDeviceInfo]:
        """The installation's devices in address order (those without an address last), as the
        Buildings view lists them; only those placed in no space with ``unassigned_only``.

        A device on no line belongs to the installation of its space, one in no space either to
        the project's first installation: each device is in exactly one."""
        state = self._state(project_id)
        inst = self._installation(state, installation)
        of_space = (
            select(Space.installation_id)
            .where(Space.id == Device.space_id)
            .scalar_subquery()
        )
        first = (
            select(Installation.id)
            .order_by(Installation.index)
            .limit(1)
            .scalar_subquery()
        )
        placed = self._placed_devices(
            state,
            func.coalesce(Area.installation_id, of_space, first) == inst.id,
            *([Device.space_id.is_(None)] if unassigned_only else []),
        )
        return [device.info for device in sorted(placed, key=lambda d: d.order)]

    @staticmethod
    def _placed_devices(
        state: _Open, *where: ColumnElement[bool]
    ) -> list[_PlacedDevice]:
        """The devices (those ``where`` picks) for the Buildings view, in no order."""
        placed: list[_PlacedDevice] = []
        for (
            device_id,
            space_id,
            octet,
            line,
            area,
            name,
            description,
            product_name,
            hardware_name,
            manufacturer_name,
            order_number,
        ) in (
            state.session.query(
                Device.id,
                Device.space_id,
                Device.address,
                Line.address,
                Area.address,
                Device.name,
                Device.description,
                Device.product_name,
                Device.hardware_name,
                Device.manufacturer_name,
                Device.order_number,
            )
            .outerjoin(Segment, Device.segment_id == Segment.id)
            .outerjoin(Line, Segment.line_id == Line.id)
            .outerjoin(Area, Line.area_id == Area.id)
            .filter(*where)
        ):
            # No area: on no line, or its segment is missing in a damaged file.
            if octet is None or cast("int | None", area) is None:
                order, individual_address = (1, 0, 0, 0, device_id), None
            else:
                order = (0, area, line, octet, device_id)
                individual_address = format_ia(area, line, octet)
            placed.append(
                _PlacedDevice(
                    space_id,
                    order,
                    SpaceDeviceInfo(
                        id=device_id,
                        name=name,
                        individual_address=individual_address,
                        description=description,
                        product_name=product_name,
                        hardware_name=hardware_name,
                        manufacturer_name=manufacturer_name,
                        order_number=order_number,
                    ),
                )
            )
        return placed

    def coupler_pass_through(
        self, project_id: str, coupler_address: int, segment_id: int | None = None
    ) -> tuple[list[int], list[int]]:
        """The pass-through group addresses for the coupler at raw ``coupler_address``, or for the
        segment coupler of the segment ``segment_id``.

        Returns ``(unfiltered, additional)`` as raw 16-bit group-address values, ready for
        :func:`xknxeditor.download.filter_table.compute_coupler_filter_table`. Without these a
        computed filter table blocks addresses the project says must always cross the coupler.

        - ``unfiltered`` - addresses flagged ``Unfiltered`` (KNX PR #651), either on the address
          itself or on any group range that contains it. The flag is inherited down the range tree:
          marking a range unfiltered is how a whole span (e.g. central functions) is passed through,
          so a child range or address inside it inherits it.
        - ``additional`` - the ``AdditionalGroupAddresses`` of the segment the coupler feeds. A
          coupler at ``a.l.0`` is the coupler of line ``l`` in area ``a`` (an area/backbone coupler
          ``a.0.0`` is line 0 of its area, so the same lookup applies): those of the line's main
          segment. A project whose segments carry none of their own (project/14+20, where the list
          sits on the line) has them on the line. A segment coupler: those of its own segment.
        """
        key = (coupler_address, segment_id)
        return self.coupler_pass_throughs(project_id, [key])[key]

    def coupler_pass_throughs(
        self, project_id: str, couplers: Iterable[tuple[int, int | None]]
    ) -> dict[tuple[int, int | None], tuple[list[int], list[int]]]:
        """:meth:`coupler_pass_through` of several couplers, each given and returned by its
        ``(coupler_address, segment_id)``: in as many queries for many couplers as for one."""
        session = self._state(project_id).session

        parents: dict[int, int | None] = {}
        flagged: set[int] = set()
        for range_id, parent_id, is_unfiltered in session.query(
            GroupRange.id, GroupRange.parent_id, GroupRange.unfiltered
        ):
            parents[range_id] = parent_id
            if is_unfiltered:
                flagged.add(range_id)

        def _range_unfiltered(range_id: int | None) -> bool:
            seen: set[int] = set()
            while range_id is not None and range_id not in seen:
                if range_id in flagged:
                    return True
                seen.add(range_id)  # a malformed cycle must not hang the download
                range_id = parents.get(range_id)
            return False

        # Only the addresses that pass: a large project has tens of thousands of others, and the
        # filter-table hint asks for every coupler after each edit.
        unfiltered = sorted(
            {
                address
                for (address,) in session.query(GroupAddress.address).filter(
                    or_(
                        GroupAddress.unfiltered,
                        GroupAddress.group_range_id.in_(
                            [
                                range_id
                                for range_id in parents
                                if _range_unfiltered(range_id)
                            ]
                        ),
                    )
                )
            }
        )

        # Those of each segment, and the ones each line's coupler has to let through.
        of_segment: dict[int, str] = {}
        segments: dict[int, list[tuple[int, str]]] = {}
        for segment_id, line_id, number, listed in session.query(
            Segment.id,
            Segment.line_id,
            Segment.number,
            Segment.additional_group_addresses,
        ).order_by(Segment.id):
            of_segment[segment_id] = listed
            segments.setdefault(line_id, []).append((number, listed))
        of_line: dict[tuple[int, int], str] = {}
        for line_id, area_address, line_address, listed in (
            session.query(
                Line.id, Area.address, Line.address, Line.additional_group_addresses
            )
            .join(Area, Line.area_id == Area.id)
            .order_by(Line.id)
        ):
            own = segments.get(line_id, [])
            if any(text.strip() for _number, text in own):
                listed = min(own, key=lambda segment: segment[0])[1]
            # Even though the import de-duplicates the topology: of a stray duplicate area or
            # line, the one with the lowest id counts.
            of_line.setdefault((area_address, line_address), listed)

        result: dict[tuple[int, int | None], tuple[list[int], list[int]]] = {}
        for coupler_address, segment_id in couplers:
            if segment_id is not None:
                listed = of_segment.get(segment_id, "")
            else:
                listed = of_line.get(
                    ((coupler_address >> 12) & 0xF, (coupler_address >> 8) & 0xF), ""
                )
            result[coupler_address, segment_id] = (
                unfiltered,
                _listed_group_addresses(listed),
            )
        return result

    def find_group_address(self, project_id: str, address: int) -> int | None:
        """The id of the first group address with the raw value ``address``, or None."""
        return (
            self._state(project_id)
            .session.query(GroupAddress.id)
            .filter(GroupAddress.address == address)
            .order_by(GroupAddress.id)
            .limit(1)
            .scalar()
        )

    def group_address_ids(self, project_id: str, address: int) -> list[int]:
        """The ids of every group address with the raw value ``address``."""
        rows = (
            self._state(project_id)
            .session.query(GroupAddress.id)
            .filter(GroupAddress.address == address)
            .order_by(GroupAddress.id)
        )
        return [ga_id for (ga_id,) in rows]

    def has_group_address(self, project_id: str, group_address_id: int) -> bool:
        """Whether there is a group address with this id, without reading its details."""
        return (
            self._state(project_id)
            .session.query(GroupAddress.id)
            .filter(GroupAddress.id == group_address_id)
            .scalar()
            is not None
        )

    @contextlib.contextmanager
    def address_for_link(
        self, project_id: str, group_address_id: int, com_object_id: int
    ) -> Generator[LinkAddress | None]:
        """Keep the address, group object and device available for one link.

        The display view also computes security across all domains. Linking needs
        only the effective mode here. The table checks still resolve domains for
        securely commissioned devices.
        """
        session = self._state(project_id).session
        # Keep strong references until the event has run. The checks and event
        # can then use Session.get without loading the same rows again.
        ga = session.get(
            GroupAddress,
            group_address_id,
            options=(
                joinedload(GroupAddress.group_range).joinedload(GroupRange.parent),
            ),
        )
        if ga is None:
            yield None
            return
        obj = session.get(
            ComObject, com_object_id, options=(joinedload(ComObject.device),)
        )
        if obj is None:
            yield None
            return
        yield LinkAddress(
            id=ga.id,
            address=ga.address,
            datapoint_type=ga.datapoint_type,
            links=[link.com_object_id for link in ga.links],
            effective_security_mode=effective_mode(ga),
        )

    def group_address(self, project_id: str, group_address_id: int) -> GroupAddressInfo:
        state = self._state(project_id)
        ga = state.session.get(GroupAddress, group_address_id)
        if ga is None:
            raise KeyError(f"No group address with id {group_address_id}")
        # As much as the list needs, which is mostly read after the same edit.
        security = project_security(state.session, for_tables=True)
        return self._ga_info(ga, self._style(state), security.secured_anywhere)

    def group_address_datapoint_type(
        self, project_id: str, group_address_id: int
    ) -> str | None:
        """The data point type of the group address, None without one or for an unknown id. Read
        alone: :meth:`group_address` also decides whether it is secured."""
        return (
            self._state(project_id)
            .session.query(GroupAddress.datapoint_type)
            .filter(GroupAddress.id == group_address_id)
            .scalar()
        )

    def next_free_group_address(
        self, project_id: str, installation: int, *, start: int = 1, count: int = 1
    ) -> int:
        """Lowest free group-address value (>= ``start``) in the installation. Since address 0 is
        reserved, allocation starts at 1. With ``count``, the first of that many free ones in a
        row within one group (see :func:`free_block`)."""
        state = self._state(project_id)
        installation_id = self._installation(state, installation).id
        used = state.used_addresses.get(
            installation_id, lambda: self.used_group_addresses(project_id, installation)
        )
        address = free_block(used, start, count, self._style(state))
        if address is None:
            raise ValueError(
                "no free group address available"
                if count == 1
                else f"no {count} free group addresses in a row available"
            )
        return address

    # --- individual-address helpers ---------------------------------------

    def individual_address(self, project_id: str, device_id: int) -> str | None:
        """The device's ``area.line.device`` string, or ``None`` when its octet is unset."""
        state = self._state(project_id)
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        return self._compose_ia(device)

    def shares_individual_address(self, project_id: str, device_id: int) -> bool:
        """Whether another device has the device's individual address too, which an imported
        project can have. Raises ``KeyError`` for an unknown device."""
        state = self._state(project_id)
        device = self._require_device(state, device_id)
        if device.address is None or device.segment is None:
            return False
        line = device.segment.line
        return (
            state.session.query(Device.id)
            .join(Segment, Device.segment_id == Segment.id)
            .join(Line, Segment.line_id == Line.id)
            .join(Area, Line.area_id == Area.id)
            .filter(
                Area.address == line.area.address,
                Line.address == line.address,
                Device.address == device.address,
                Device.id != device_id,
            )
            .first()
            is not None
        )

    def line_numbers_in_use(self, project_id: str, line_id: int) -> set[int]:
        """The device numbers the line's devices and their additional addresses use."""
        return self._line_numbers_in_use(self._state(project_id), line_id)

    def next_free_individual_address(
        self, project_id: str, line_id: int, *, coupler: bool = False
    ) -> int:
        """Lowest free device octet (1-255) over all the line's segments, skipping the numbers its
        devices and their additional addresses use. For the line's ``coupler`` it is 0 when that
        is free; no other device gets 0, which makes a coupler of a device."""
        state = self._state(project_id)
        if state.session.get(Line, line_id) is None:
            raise KeyError(f"No line with id {line_id}")
        used = self._line_numbers_in_use(state, line_id)
        octet = 0 if coupler and 0 not in used else 1
        while octet in used:
            octet += 1
        if octet > 255:
            raise ValueError("no free individual address on this line")
        return octet

    def next_free_individual_address_for_segment(
        self, project_id: str, segment_id: int, *, coupler: bool = False
    ) -> int:
        """The lowest unused device octet on the line the segment belongs to (see
        :meth:`next_free_individual_address`)."""
        state = self._state(project_id)
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        return self.next_free_individual_address(
            project_id, segment.line_id, coupler=coupler
        )

    def set_individual_address(
        self,
        project_id: str,
        device_id: int,
        address: str,
        *,
        couplers: Collection[int] = (),
    ) -> None:
        """Assign a device an ``area.line.device`` address inside its installation.

        Looks up the line by its area/line numbers. A device staying in its line stays on its
        segment; one moving to another line goes on the line's main segment (a segment is a media
        grouping, not part of the address). Raises when no such line exists. The new address is
        no longer the downloaded one (``couplers``: see :func:`_address_change_events`)."""
        state = self._state(project_id)
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        area_no, line_no, octet = parse_ia(address)
        installation_id = (
            device.segment.line.area.installation_id
            if device.segment is not None
            else self._installation(state, 0).id
        )
        line = (
            state.session.query(Line)
            .join(Area, Line.area_id == Area.id)
            .filter(
                Area.installation_id == installation_id,
                Area.address == area_no,
                Line.address == line_no,
            )
            .first()
        )
        if line is None:
            raise KeyError(f"No line {area_no}.{line_no} in this installation")
        segment = (
            device.segment
            if device.segment is not None and device.segment.line_id == line.id
            else self._first_segment(state, line)
        )
        self.move_device(project_id, device_id, segment.id, octet, couplers=couplers)

    # --- internals --------------------------------------------------------

    def _links(self, rows: list[ComObjectLink]) -> list[LinkInfo]:
        return [
            LinkInfo(
                id=r.id,
                com_object_id=r.com_object_id,
                group_address_id=r.group_address_id,
                is_sending=r.is_sending,
            )
            for r in rows
        ]

    def _ga_info(
        self, ga: GroupAddress, style: GroupAddressStyle, secured: set[int]
    ) -> GroupAddressInfo:
        """The group address, ``secured`` being those a security table can hold that are
        secured (see :class:`.ga_security.ProjectSecurity`): any other is with ``On`` only."""
        mode = effective_mode(ga)
        return GroupAddressInfo(
            id=ga.id,
            address=ga.address,
            text=format_ga(ga.address, style),
            name=ga.name,
            datapoint_type=ga.datapoint_type,
            links=[link.com_object_id for link in ga.links],
            description=ga.description,
            comment=ga.comment,
            data_secure=mode == "On" or ga.id in secured,
            security_mode=ga.security_mode,
            effective_security_mode=mode,
            forced_by=_forced_by(ga.group_range),
            central=ga.central,
            unfiltered=ga.unfiltered,
            written_by_another_program=ga.written_by_another_program,
            written_by_another_program_from=_written_from(ga.group_range),
        )

    def _ga_infos(self, state: _Open) -> list[tuple[int, GroupAddressInfo]]:
        """Every group address as :meth:`_ga_info` gives it, with the id of its group, in the
        order of the ids. This runs after every edit, and few of them change with it: only those
        are read again that were written or are new, are linked to other group objects or are
        secured now and were not (or the other way round)."""
        session = state.session
        # Those left out of it are secured with Security ``On`` only, see _ga_info.
        secured = project_security(session, for_tables=True).secured_anywhere
        links: dict[int, list[int]] = {}
        for ga_id, com_object_id in session.query(
            ComObjectLink.group_address_id, ComObjectLink.com_object_id
        ).order_by(ComObjectLink.id):
            links.setdefault(ga_id, []).append(com_object_id)
        # What was waiting to be written has been by now. Should a read below fail, all are read
        # the next time.
        listed, state.listed = state.listed, None
        writes = state.address_writes
        changed, writes.changed = writes.changed, set()
        if listed is None or changed is None:
            infos = self._read_ga_infos(state, links, secured)
        else:
            if NEW_OR_GONE in changed:
                changed.remove(NEW_OR_GONE)
                # A new list also when only a group is new or gone: the tree is made anew then.
                listed = replace(listed, infos=listed.infos.copy())
                known = {info.id for _range_id, info in listed.infos}
                changed |= known ^ {
                    ga_id for (ga_id,) in session.query(GroupAddress.id)
                }
            changed |= secured ^ listed.secured
            changed |= {
                ga_id
                for ga_id in links.keys() | listed.links.keys()
                if links.get(ga_id) != listed.links.get(ga_id)
            }
            infos = self._renewed_ga_infos(state, listed.infos, changed, links, secured)
        state.listed = _ListedAddresses(infos, links, secured)
        return infos

    def _renewed_ga_infos(
        self,
        state: _Open,
        infos: list[tuple[int, GroupAddressInfo]],
        changed: Collection[int],
        links: Mapping[int, list[int]],
        secured: Collection[int],
    ) -> list[tuple[int, GroupAddressInfo]]:
        """``infos`` with the ``changed`` group addresses read again: those that are new are in it
        then, those that are gone are not."""
        if not changed:
            return infos
        renewed = infos.copy()
        new: list[tuple[int, GroupAddressInfo]] = []
        gone = set(changed)
        for entry in self._read_ga_infos(state, links, secured, changed):
            ga_id = entry[1].id
            gone.remove(ga_id)
            place = bisect_left(infos, ga_id, key=lambda known: known[1].id)
            if place < len(infos) and infos[place][1].id == ga_id:
                renewed[place] = entry
            else:
                new.append(entry)
        if gone:
            renewed = [entry for entry in renewed if entry[1].id not in gone]
        return (
            sorted([*renewed, *new], key=lambda entry: entry[1].id) if new else renewed
        )

    def _read_ga_infos(
        self,
        state: _Open,
        links: Mapping[int, list[int]],
        secured: Collection[int],
        ga_ids: Collection[int] | None = None,
    ) -> list[tuple[int, GroupAddressInfo]]:
        """The group addresses, or those with the ids, for :meth:`_ga_infos`. Only the groups are
        read as database objects, there are few of them: one per address and link would take
        several times as long."""
        session = state.session
        style = self._style(state)
        ranges = session.query(GroupRange).all()
        forced = {row.id: _forced_by(row) for row in ranges}
        written = {row.id: _written_from(row) for row in ranges}
        rows = session.query(
            GroupAddress.id,
            GroupAddress.group_range_id,
            GroupAddress.address,
            GroupAddress.name,
            GroupAddress.datapoint_type,
            GroupAddress.description,
            GroupAddress.comment,
            GroupAddress.security_mode,
            GroupAddress.central,
            GroupAddress.unfiltered,
            GroupAddress.written_by_another_program,
        ).order_by(GroupAddress.id)
        found = (
            [rows]
            if ga_ids is None
            else [rows.filter(GroupAddress.id.in_(ids)) for ids in portions(ga_ids)]
        )
        infos: list[tuple[int, GroupAddressInfo]] = []
        for (
            ga_id,
            range_id,
            address,
            name,
            datapoint_type,
            description,
            comment,
            security_mode,
            central,
            unfiltered,
            written_by_another_program,
        ) in itertools.chain.from_iterable(found):
            forced_by = forced[range_id]
            mode = forced_by.mode if forced_by is not None else security_mode
            info = GroupAddressInfo(
                id=ga_id,
                address=address,
                text=format_ga(address, style),
                name=name,
                datapoint_type=datapoint_type,
                links=links.get(ga_id, []),
                description=description,
                comment=comment,
                data_secure=mode == "On" or ga_id in secured,
                security_mode=security_mode,
                effective_security_mode=mode,
                forced_by=forced_by,
                central=central,
                unfiltered=unfiltered,
                written_by_another_program=written_by_another_program,
                written_by_another_program_from=written[range_id],
            )
            infos.append((range_id, info))
        return infos

    def _range_info(
        self,
        group_range: GroupRange,
        style: GroupAddressStyle,
        children: Mapping[int | None, list[GroupRange]],
        addresses: Mapping[int, list[GroupAddressInfo]],
        level: int = 0,
    ) -> GroupRangeInfo:
        """The group with everything below it, from the groups by the id of the group above
        them (in range order) and the group addresses by the id of their group."""
        return GroupRangeInfo(
            id=group_range.id,
            name=group_range.name,
            description=group_range.description,
            range_start=group_range.range_start,
            range_end=group_range.range_end,
            children=[
                self._range_info(child, style, children, addresses, level + 1)
                for child in children.get(group_range.id, [])
            ],
            group_addresses=sorted(
                addresses.get(group_range.id, []), key=lambda ga: ga.address
            ),
            address=format_group_range(group_range.range_start, style, level),
            security_mode=group_range.security_mode,
            forced_by=_forced_by(group_range.parent),
            written_by_another_program=group_range.written_by_another_program,
            written_by_another_program_from=_written_from(group_range.parent),
        )

    def _register(
        self,
        project_id: str,
        engine: Engine,
        session: Session,
        cipher: ProjectCipher | None = None,
        password: str | None = None,
    ) -> None:
        from .addin_data import normalize_addin_data

        project = session.get(Project, project_id)
        if project is not None and normalize_addin_data(session, project):
            session.commit()
        state = _Open(
            engine,
            session,
            EventStore(
                session,
                lambda: ProjectWriteError(
                    WriteProblem.CHANGED,
                    self.write_error_text(WriteProblem.CHANGED, self._path(state)),
                ),
            ),
            AddressWrites(engine),
            UsedAddresses(engine),
            cipher,
            password,
        )
        state.file_id = _file_id(self._path(state))
        self._projects[project_id] = state
        explain_write_errors(
            engine,
            self._path(state),
            lambda problem, path: self.write_error_text(problem, path),
        )

    @staticmethod
    def _path(state: _Open) -> Path:
        database = state.engine.url.database
        assert database is not None
        return Path(database)

    def _state(self, project_id: str) -> _Open:
        state = self._projects[project_id]
        if not state.session.is_active:
            # A change could not be written, by a method that leaves cleaning up to this: without
            # it nothing could be read any more.
            state.session.rollback()
        return state

    def _installation(self, state: _Open, index: int) -> Installation:
        inst = state.session.query(Installation).filter_by(index=index).first()
        if inst is None:
            raise KeyError(f"No installation with index {index}")
        return inst

    def _style(self, state: _Open) -> GroupAddressStyle:
        # Only the style column: the project row also holds the product archives (tens of MB).
        style = state.session.query(Project.group_address_style).limit(1).scalar()
        assert style is not None
        return GroupAddressStyle(style)

    def _compose_ia(self, device: Device) -> str | None:
        if device.address is None or device.segment is None:
            return None
        line = device.segment.line
        return format_ia(line.area.address, line.address, device.address)

    @staticmethod
    def _require_device(state: _Open, device_id: int) -> Device:
        device = state.session.get(Device, device_id)
        if device is None:
            raise KeyError(f"No device with id {device_id}")
        return device

    @staticmethod
    def _additional_infos(device: Device) -> list[AdditionalAddressInfo]:
        line = device.segment.line if device.segment is not None else None
        return [
            AdditionalAddressInfo(
                index=index,
                address=format_ia(line.area.address, line.address, row.address)
                if row.address is not None and line is not None
                else None,
                octet=row.address,
                name=row.name,
                description=row.description,
            )
            for index, row in enumerate(device.additional_addresses, start=1)
        ]

    @staticmethod
    def _line_numbers_in_use(
        state: _Open, line_id: int, *, without_device: int | None = None
    ) -> set[int]:
        """The device numbers the line's devices and their additional addresses use (the
        additional addresses of ``without_device`` left out)."""
        devices = (
            state.session.query(Device.address)
            .join(Segment, Device.segment_id == Segment.id)
            .filter(Segment.line_id == line_id, Device.address.is_not(None))
        )
        additional = (
            state.session.query(DeviceAdditionalAddress.address)
            .join(Device, DeviceAdditionalAddress.device_id == Device.id)
            .join(Segment, Device.segment_id == Segment.id)
            .filter(
                Segment.line_id == line_id,
                DeviceAdditionalAddress.address.is_not(None),
            )
        )
        if without_device is not None:
            additional = additional.filter(Device.id != without_device)
        return {n for (n,) in devices if n is not None} | {
            n for (n,) in additional if n is not None
        }

    def _first_segment(self, state: _Open, line: Line) -> Segment:
        segment = (
            state.session.query(Segment)
            .filter_by(line_id=line.id)
            .order_by(Segment.number, Segment.id)
            .first()
        )
        if segment is None:
            raise KeyError(f"Line {line.id} has no segment")
        return segment

    def _check_unique_address(
        self,
        state: _Open,
        segment_id: int,
        address: int,
        exclude: int | None = None,
    ) -> None:
        if not 0 <= address <= 255:
            raise ValueError(f"device number {address} is not between 0 and 255")
        segment = state.session.get(Segment, segment_id)
        if segment is None:
            raise KeyError(f"No segment with id {segment_id}")
        query = (
            state.session.query(Device)
            .join(Segment, Device.segment_id == Segment.id)
            .filter(Segment.line_id == segment.line_id, Device.address == address)
        )
        if exclude is not None:
            query = query.filter(Device.id != exclude)
        clash = query.first()
        if clash is not None:
            raise IndividualAddressInUseError(
                f"Individual address {address} already used on this line by device {clash.id}"
            )
        additional = (
            state.session.query(DeviceAdditionalAddress)
            .join(Device, DeviceAdditionalAddress.device_id == Device.id)
            .join(Segment, Device.segment_id == Segment.id)
            .filter(
                Segment.line_id == segment.line_id,
                DeviceAdditionalAddress.address == address,
            )
            .first()
        )
        if additional is not None:
            raise IndividualAddressInUseError(
                f"Individual address {address} already used on this line as an additional "
                f"address of device {additional.device_id}"
            )
