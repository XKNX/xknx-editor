"""Interpret a Load Procedure and execute it over a device connection.

A Load Procedure is an ordered list of Load Controls parsed from the application
program (Load Controls are described in KNX Standard v3.0.0, Volume 2 Cookbook,
02_03_01 "Load Controls"). :class:`LoadProcedureRunner` walks that list and turns
each control into the corresponding bus operation, reading bulk data from the
:class:`DownloadImage` where a control refers to it. The download procedures
themselves - complete download, partial download and unload - follow Chapter 3/5/3
"Configuration Procedures", sections 3.5.2, 3.5.3 and 3.5.4.

Load State Machine control follows the property based Realisation Type 1 (writing
load events to ``PID_LOAD_STATE_CONTROL`` of the addressed interface object, see
Chapter 3/5/1 "Resources", section 4.23) when the mask's ``PropertyMappedLsms``
feature is set. That includes MV-0705, which also lists a standard-memory
``LoadControl_M112`` address; ETS still writes the property. Masks that leave the
feature unset (BIM M112 MV-0701) write the 11-octet record at the shared control
address and poll the matching LoadStatus byte.

Connection handling follows the point-to-point management connection lifecycle: the transport connection is
opened on a Connect control and closed on Disconnect; a Restart tears it down
(after a cooldown the next control reconnects); and any bus control encountered
without an open connection opens one first (auto-connect). This lifecycle is only
active when the runner is given a :class:`ConnectionManager`; with a fixed
programmer the connection is assumed to stay open (Connect/Disconnect are no-ops).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionTimeout,
    XKNXException,
)
from xknx.profile.const import ResourceGenericPropertyId, ResourceObjectType

from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_features_feature_name import (
    HawkConfigurationDataFeaturesFeatureName as MaskFeature,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_base_t import LdCtrlBase
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_base_t import LdCtrlCompareBase
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_mem_t import LdCtrlCompareMem
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_rel_mem_t import (
    LdCtrlCompareRelMem,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_control_variable_t import (
    LdCtrlControlVariable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_declare_prop_desc_t import (
    LdCtrlDeclarePropDesc,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_delay_t import LdCtrlDelay
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_error_cause_t import LdCtrlErrorCause
from xknxeditor.namespaces.intermediate.ld_ctrl_invoke_function_prop_t import (
    LdCtrlInvokeFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_mem_t import (
    LdCtrlLoadImageMem,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_prop_t import (
    LdCtrlLoadImageProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_rel_mem_t import (
    LdCtrlLoadImageRelMem,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_map_error_t import LdCtrlMapError
from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import LdCtrlMasterReset
from xknxeditor.namespaces.intermediate.ld_ctrl_max_length_t import LdCtrlMaxLength
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_merge_t import LdCtrlMerge
from xknxeditor.namespaces.intermediate.ld_ctrl_read_function_prop_t import (
    LdCtrlReadFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_set_control_variable_t import (
    LdCtrlSetControlVariable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_task_ctrl1_t import LdCtrlTaskCtrl1
from xknxeditor.namespaces.intermediate.ld_ctrl_task_ctrl2_t import LdCtrlTaskCtrl2
from xknxeditor.namespaces.intermediate.ld_ctrl_task_ptr_t import LdCtrlTaskPtr
from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import LdCtrlTaskSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from . import gaps, load_state
from .conditions import (
    ConditionalRead,
    ConditionalWrite,
    DeviceRoutine,
    FinalPropertyRead,
    PropertyAlternatives,
)
from .errors import (
    RESOURCE_READ_PROTECTED_ERROR,
    RESOURCE_WRITE_PROTECTED_ERROR,
    CompareMismatch,
    DownloadError,
    ImageError,
    InterfaceObjectNotFound,
    LoadStateError,
    LoadStateMachineInError,
    PropertyAccessRejected,
    PropertyAddressVoid,
    PropertyDataTypeConflict,
    RestartDoubt,
    RestartNotTaken,
    SegmentNotAllocated,
    ToolKeyNotTaken,
    TooManyEntries,
    UnexpectedAnswer,
    UnsupportedProcedureError,
    VerificationError,
    product_message,
)
from .factory_image import FactoryLocation, FactorySegment, FactoryStamp, PropertyStamp
from .filter_table import writes_filter_table
from .group_communication import materialize_group_communication_controls
from .image import merge_device_bits
from .ip_config import IP_PARAMETER_OBJECT, IP_PROPERTY_WIDTHS
from .log_text import data_text
from .long_frames import LongFrames
from .master_reset import UNCONFIRMED_MASTER_RESET_COOLDOWN
from .merge import SECOND_PROGRAM_LSM, device_mask_version, resolve_download_controls
from .preflight import (
    FunctionCall,
    LoadablePart,
    PartLoadState,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
    memory_key,
)
from .programmer import (
    DEFAULT_MAX_APDU_LENGTH,
    FREE_ACCESS_KEY,
    MEMORY_OVERHEAD,
    MEMORY_SERVICE_FALLBACKS,
    PID_OBJECT_TYPE,
    PID_TABLE_REFERENCE,
    ApduRestriction,
    DeviceProgrammer,
    apdu_restriction,
    extended_object,
    fallback_apdu_length,
    negotiated_apdu_length,
)
from .property_layout import STANDARD_WRITE_WIDTHS, property_width
from .resources import (
    bundled_mask_resources,
    property_group_tables,
    property_mapped_lsms,
)
from .scope import (
    GROUP_COMMUNICATION_OBJECTS,
    DownloadScope,
    control_in_scope,
    target_object_type,
)
from .secure_config import (
    FLAGS_PER_WRITE,
    PID_GO_SECURITY_FLAGS,
    PID_SECURITY_INDIVIDUAL_ADDRESS_TABLE,
    PID_TOOL_KEY,
    SECURITY_OBJECT,
    SECURITY_PROPERTY_WIDTHS,
    sequence_number_control,
)
from .tables import COMMUNICATION_FLAG
from .tables_system300 import (
    ADDRESS_TABLE,
    ASSOCIATION_TABLE,
    GROUP_OBJECT_ELEMENT_SIZE,
    GROUP_OBJECT_REFERENCE_SIZE,
    GROUP_OBJECT_REFERENCES,
    GROUP_OBJECT_TABLE,
    PropertyTables,
)

if TYPE_CHECKING:
    from xknxeditor.prod import Application, MasterData

    from .image import DownloadImage, PackedGroupTables, PropertyValue
    from .manufacturer_check import ManufacturerCheck
    from .mask_check import DeviceMaskCheck
    from .programmer import ConnectionManager
    from .serial_check import SerialNumberCheck

logger = logging.getLogger(__name__)

# Default cooldown (seconds) to wait after a Restart before reconnecting.
DEFAULT_RESTART_COOLDOWN = 3.0

# Memory Control Block table property and its per-segment entry layout (KNX
# Standard v3.0.0, Chapter 3/5/1 "Resources", section 4.2.27 "PID_MCB_TABLE"):
# an 8 octet entry per segment, CRC-protected when bit 0 of octet 4 is clear, with
# the segment CRC in octets 6..7 (big-endian).
_PID_MCB_TABLE = ResourceGenericPropertyId.PID_MCB_TABLE
_MCB_ENTRY_SIZE = 8
# The memory type bits of an EEPROM segment, the one an allocation writes its data into.
_EEPROM_MEMORY = 0x03

# After a Master Reset that resets them, a device showing its factory stamp holds the factory
# image: of everything but the group object table after erase code 5 (parameters) or 7 (factory
# reset without the individual address), of the group object table after 6 (links) or 7.
_FACTORY_OTHER = "other"
_FACTORY_TABLE = "group object table"
_FACTORY_ERASE_CODES = {_FACTORY_OTHER: (5, 7), _FACTORY_TABLE: (6, 7)}
# A run of bytes that already hold the factory contents inside a write is left out only from
# this length on (and never longer than the frame budget): shorter gaps cost more frames than
# they save.
_FACTORY_MIN_GAP = 31

# The Router object's relative memory holds the group-address filter table (System B), carried
# as the image's dedicated filter-table field.
_ROUTER_OBJECT_TYPE = ResourceObjectType.OBJECT_ROUTER
# The interface objects of the parts a preview tells the load state of.
_LOADABLE_PARTS: dict[int, LoadablePart] = {
    ResourceObjectType.OBJECT_APPLICATION_PROGRAM: LoadablePart.APPLICATION_PROGRAM,
    ResourceObjectType.OBJECT_ADDRESS_TABLE: LoadablePart.ADDRESS_TABLE,
    ResourceObjectType.OBJECT_ASSOCIATION_TABLE: LoadablePart.ASSOCIATION_TABLE,
    ResourceObjectType.OBJECT_GROUP_OBJECT_TABLE: LoadablePart.GROUP_OBJECT_TABLE,
    _ROUTER_OBJECT_TYPE: LoadablePart.FILTER_TABLE,
}
# The mask whose load states are read from memory (0xB6EA to 0xB6EC): real devices answer that
# read. Mask 0700 lists the same addresses, but was not tried on a device.
_MEMORY_LOAD_STATES_MASK = "MV-0701"
# The Router object's function property that clears the filter table (data 00 01).
_PID_FILTER_TABLE_CLEAR = 56

# Top bit of a load-procedure error value (the Original/Mapped fields of
# LdCtrlMapError): set means failure, clear means success. Mapping an error to a
# value with this bit clear turns a rejected access into a tolerated one. These
# 32-bit values and the flag convention are the tool's load-procedure
# representation, not a bus error code.
_ERROR_FLAG = 0x80000000


def _inline_memory_data(data: bytes, size: int) -> bytes:
    if size < 0 or len(data) < size:
        raise ImageError(
            f"inline memory data has {len(data)} bytes for declared size {size}"
        )
    return data[:size]


def _bytes_match(
    read_back: bytes, expected: bytes, mask: bytes | None, length: int
) -> bool:
    """Whether the first ``length`` octets of ``read_back`` equal ``expected``.

    With a ``mask`` only the set bits of each octet have to match (KNX Standard v3.0.0, 3/5/1
    Compare controls); without a mask it is a plain equality over ``length``."""
    if mask:
        mask = mask.ljust(length, b"\xff")
        return all(
            read_back[i] & mask[i] == expected[i] & mask[i] for i in range(length)
        )
    return read_back[:length] == expected[:length]


_RANGE = re.compile(r"([\[(])(-?\d+)?,(-?\d+)?([\])])([su]?)")


def _value_in_range(text: str, read_back: bytes, mask: bytes | None) -> bool:
    """Whether ``read_back`` (masked) lies in the compare's ``Range``.

    The range is an interval as the product data writes it: ``[`` / ``]`` include a bound,
    ``(`` / ``)`` exclude it, a missing bound is open, and an ``s`` suffix reads the data as a
    signed number (``u`` or none: unsigned). The data is read most significant octet first."""
    match = _RANGE.fullmatch(text.strip())
    if match is None:
        raise UnsupportedProcedureError(f"invalid compare range {text!r}")
    opening, low, high, closing, kind = match.groups()
    data = bytes(read_back)
    if mask:
        mask = mask.ljust(len(data), b"\xff")
        data = bytes(octet & mask[i] for i, octet in enumerate(data))
    value = int.from_bytes(data, "big", signed=kind == "s")
    if low is not None and (value < int(low) or (opening == "(" and value == int(low))):
        return False
    return not (
        high is not None
        and (value > int(high) or (closing == ")" and value == int(high)))
    )


def _significant_octets(expected: bytes, mask: bytes | None, *, start: int) -> int:
    """How many octets from ``start`` onwards the compare would actually have checked.

    Used to tell a device's zero padding apart from a truncated response. An octet past the end of
    a short reply is only ignorable when it carries nothing the compare cares about: a zero (the
    procedure padding a property to its maximum element size) or, with a mask, an octet whose
    checked bits are all clear. Anything else means the reply cut off real data.
    """
    if start >= len(expected):
        return 0
    if mask:
        return sum(
            1
            for i in range(start, len(expected))
            if expected[i] & (mask[i] if i < len(mask) else 0)
        )
    return sum(1 for octet in expected[start:] if octet)


def _unsupported_compare_reason(control: object) -> str | None:
    """A reason string if a Compare control uses a semantic this engine does not implement, else None.

    Plain (optionally masked) equality compares are executed, a property compare with a Range,
    and all of them inverted or polled (Invert, RetryInterval/TimeOut). A Range on other compares
    is NOT, so such a control is rejected up front rather than silently verified with the wrong
    result."""
    if not isinstance(control, LdCtrlCompareBase):
        return None
    unsupported: list[str] = []
    if control.range is not None and not isinstance(control, LdCtrlCompareProp):
        unsupported.append("Range (value-in-interval compare)")
    if not unsupported:
        return None
    return (
        f"compare control {type(control).__name__!r} uses "
        + ", ".join(unsupported)
        + "; only plain (optionally masked) equality compares are implemented, so this would "
        "verify with the wrong result and is not executed"
    )


# Load Controls handled entirely on the client side, without any bus effect.
# DeclarePropDesc updates the property layout cache without sending telegrams.
_CLIENT_SIDE = (
    "LdCtrlProgressText",
    "LdCtrlClearCachedObjectTypes",
    "LdCtrlDeclarePropDesc",
)

# Load Controls this engine executes on the bus (the isinstance branches of
# :meth:`LoadProcedureRunner._execute`). Used to pre-validate a resolved,
# scoped procedure before touching the device, so an unsupported control is
# reported up front instead of after earlier controls have already unloaded or
# written the device.
_SUPPORTED_CONTROLS = frozenset(
    {
        "PropertyAlternatives",
        "ConditionalWrite",
        "ConditionalRead",
        "FinalPropertyRead",
        "DeviceRoutine",
        "LdCtrlConnect",
        "LdCtrlDisconnect",
        "LdCtrlDelay",
        "LdCtrlRestart",
        "LdCtrlMasterReset",
        "LdCtrlUnload",
        "LdCtrlLoad",
        "LdCtrlLoadCompleted",
        "LdCtrlWriteMem",
        "LdCtrlLoadImageMem",
        "LdCtrlCompareMem",
        "LdCtrlWriteRelMem",
        "LdCtrlCompareRelMem",
        "LdCtrlLoadImageRelMem",
        "LdCtrlWriteProp",
        "LdCtrlLoadImageProp",
        "LdCtrlCompareProp",
        "LdCtrlInvokeFunctionProp",
        "LdCtrlReadFunctionProp",
        "LdCtrlAbsSegment",
        "LdCtrlRelSegment",
        "LdCtrlTaskSegment",
        "LdCtrlTaskPtr",
        "LdCtrlTaskCtrl1",
        "LdCtrlTaskCtrl2",
        # Arms/resets error tolerance around a bracketed access (see _execute).
        "LdCtrlMapError",
        "LdCtrlMaxLength",
        "LdCtrlSetControlVariable",
        # xsdata class name (type(control).__name__), not the XML "LdCtrlClearLCFilterTable".
        "LdCtrlClearLcfilterTable",
        # A merge point left inside a merged fragment does nothing (see _execute).
        "LdCtrlMerge",
    }
)

# Controls that change device state - a memory/property write, a segment
# allocation, a task write, or a Load State Machine transition. The remaining
# supported controls only read (Compare*/Read*/LoadImage*), set up the transport
# (Connect/Disconnect/Delay) or arm client-side tolerance (MapError). Once one of
# these has run, a procedure that then fails may have left the device with
# partially rewritten (or unloaded) tables.
_STATE_MUTATING_CONTROLS = frozenset(
    {
        "DeviceRoutine",
        "LdCtrlRestart",
        "LdCtrlUnload",
        "LdCtrlLoad",
        "LdCtrlLoadCompleted",
        "LdCtrlWriteMem",
        "LdCtrlWriteRelMem",
        "LdCtrlWriteProp",
        "LdCtrlInvokeFunctionProp",
        "LdCtrlAbsSegment",
        "LdCtrlRelSegment",
        "LdCtrlTaskSegment",
        "LdCtrlTaskPtr",
        "LdCtrlTaskCtrl1",
        "LdCtrlTaskCtrl2",
        "LdCtrlMaxLength",
        "LdCtrlClearLcfilterTable",
    }
)


# The controls that allocate something for an object while it is loading.
_LOADING_STEPS = (
    LdCtrlMaxLength,
    LdCtrlRelSegment,
    LdCtrlAbsSegment,
    LdCtrlTaskSegment,
    LdCtrlTaskPtr,
    LdCtrlTaskCtrl1,
    LdCtrlTaskCtrl2,
)
# The controls that write data of an object they name.
_OBJECT_WRITES = (LdCtrlWriteRelMem, LdCtrlWriteProp)


def _supports_extended_properties(application: Application) -> bool:
    """Whether the device takes the extended property services: the application says so,
    or it is a secure application."""
    program = getattr(application, "program", None)
    options = getattr(getattr(program, "static", None), "options", None)
    return bool(
        getattr(options, "supports_extended_property_services", False)
        or getattr(program, "is_secure_enabled", False)
    )


# Applications whose devices fall back to the standard memory services when an extended one
# fails (by application id prefix).
_EXTENDED_MEMORY_FALLBACK = ("M-0071",)
# Applications whose devices take at most 12 octets per standard memory service: manufacturer
# and application numbers.
_SHORT_MEMORY_SERVICES = {"M-0083": frozenset({100, 101, 102, 103, 106, 107})}
_SHORT_MEMORY_SERVICE_COUNT = 12


@dataclass(frozen=True)
class MemoryServices:
    """How a device's memory is read and written, from its application: with the extended
    memory services (A_MemoryExtended_Read/Write) when it takes them, falling back to the
    standard ones when an extended one fails (``fallback``), and with at most ``max_count``
    octets per standard memory service (None: as the APDU allows)."""

    extended: bool = False
    fallback: bool = False
    max_count: int | None = None

    def cap(self, count: int | None) -> int | None:
        """A standard memory service count (None: as the APDU allows) within ``max_count``."""
        if self.max_count is None:
            return count
        return min(count or self.max_count, self.max_count)

    def apply(self, programmer: DeviceProgrammer) -> None:
        """Set up a programmer of a new connection."""
        programmer.extended_memory = self.extended
        programmer.extended_memory_fallback = self.fallback
        if self.max_count is not None:
            programmer.max_memory_service_count = min(
                programmer.max_memory_service_count, self.max_count
            )


def memory_services(
    application: Application, master: MasterData | None = None
) -> MemoryServices:
    """The memory services of a device of ``application``: extended when the application says
    so or is a secure one; the fallback for the applications that need it; short standard ones
    for the applications that need them and for the devices that may not take long ones (see
    :func:`long_memory_services`, with the mask's resources from ``master`` or the bundled
    table)."""
    program = getattr(application, "program", None)
    options = getattr(getattr(program, "static", None), "options", None)
    extended = bool(
        getattr(options, "supports_extended_memory_services", False)
        or getattr(program, "is_secure_enabled", False)
    )
    app_id = getattr(application, "id", "") or getattr(program, "id", "") or ""
    manufacturer = getattr(application, "manufacturer_id", "") or app_id[:6]
    short = getattr(program, "application_number", None) in _SHORT_MEMORY_SERVICES.get(
        manufacturer, frozenset()
    )
    return MemoryServices(
        extended=extended,
        fallback=app_id.startswith(_EXTENDED_MEMORY_FALLBACK),
        max_count=_SHORT_MEMORY_SERVICE_COUNT
        if short or not long_memory_services(application, master)
        else None,
    )


# The mask version of a device whose mask is not known: it may take anything.
_UNKNOWN_MASK = 0xFFFF
# Masks of the powerline medium (PL110), whose frames are short.
_POWERLINE_MASKS = 0x1000
# Masks that may take long frames but not memory services of more than 12 octets.
_SHORT_MEMORY_MASKS = frozenset({0x0912, 0x091A})


def _mask_number(mask_version_id: str) -> int:
    """The mask version of a mask version id such as "MV-07B0" (unknown: 0xFFFF)."""
    try:
        return int(mask_version_id[3:7], 16)
    except (TypeError, ValueError):
        return _UNKNOWN_MASK


def supports_interface_objects(mask: int) -> bool:
    """Whether a device of the mask version ``mask`` has interface objects: not BCU 1 (and
    the other x01xh masks), the BIM M112 0700h, the couplers 0900h-0911h and 1900h."""
    if mask & 0x0FF0 == 0x0010:
        return False
    if mask < 0x0900:
        return mask != 0x0700
    return mask > 0x0911 and mask != 0x1900


def long_memory_services(
    application: Application, master: MasterData | None = None
) -> bool:
    """Whether a device of ``application`` may take memory services of more than 12 octets
    (when its APDU allows them): a secure one, else one that may take long frames (an unknown
    mask, or a non-powerline one with interface objects or a MaxApduLength resource), except
    the masks 0912h and 091Ah."""
    from .merge import device_mask_version
    from .resources import mask_resources

    program = getattr(application, "program", None)
    if (
        program is None
        or getattr(program, "is_secure_enabled", False)
        or not getattr(program, "mask_version", None)
    ):
        return True
    mask_id = device_mask_version(application)
    mask = _mask_number(mask_id)
    if mask == _UNKNOWN_MASK:
        return True
    if mask & 0xF000 == _POWERLINE_MASKS:
        return False
    if not supports_interface_objects(mask):
        resources = mask_resources(master, mask_id)
        if (
            resources is None
            or resources.location(ResourceName.MAX_APDU_LENGTH) is None
        ):
            return False
    return mask not in _SHORT_MEMORY_MASKS


# Devices that may take the access key with its octets in reverse order: the manufacturer of
# their application and their mask version.
_SWAPPED_ACCESS_KEY = ("M-0001", "MV-07B0")


def swapped_access_key(application: Application) -> bool:
    """Whether a device of ``application`` may take the access key with its octets in reverse
    order (see :meth:`.programmer.DeviceProgrammer.authorize_best`)."""
    from .merge import device_mask_version

    program = getattr(application, "program", None)
    app_id = getattr(application, "id", "") or getattr(program, "id", "") or ""
    manufacturer = getattr(application, "manufacturer_id", "") or app_id[:6]
    if program is None or manufacturer != _SWAPPED_ACCESS_KEY[0]:
        return False
    return device_mask_version(application) == _SWAPPED_ACCESS_KEY[1]


def _application_id(application: Application) -> bytes:
    """Assemble the 5 octet application id (manufacturer, type, version), with the
    application's own manufacturer (see ``program_manufacturer``)."""
    from .partial import application_id

    return application_id(application, 5)


#: A Sequence Number Sending above this is close to the end of its 48 bits (3/5/3 1.5.4.1).
SEQUENCE_NUMBER_WARNING = 0xFF0000000000


# Adds what it reads from the device to a preview's report: gets a function that gives the
# connection, opened again when the procedure ended it, and the report.
type ReadMore = Callable[
    [Callable[[], Awaitable[DeviceProgrammer]], PreflightReport],
    Awaitable[PreflightReport],
]


class LoadProcedureRunner:
    """Execute an application's Load Procedure over a device connection."""

    def __init__(
        self,
        application: Application,
        image: DownloadImage,
        programmer: DeviceProgrammer | None = None,
        *,
        connection_manager: ConnectionManager | None = None,
        max_apdu_length: int = DEFAULT_MAX_APDU_LENGTH,
        restart_cooldown: float = DEFAULT_RESTART_COOLDOWN,
        controls: Sequence[object] | None = None,
        scope: DownloadScope = DownloadScope.FULL,
        object_types: Mapping[int, int] | None = None,
        expected_descriptor: int | None = None,
        mask_check: DeviceMaskCheck | None = None,
        manufacturer_check: ManufacturerCheck | None = None,
        serial_check: SerialNumberCheck | None = None,
        negotiate_apdu: bool = False,
        apdu_overhead: int = 0,
        authorize_levels: int = 0,
        memory_service_count: int | None = None,
        property_services: bool = True,
        application_loaded: bool = False,
        application2: Application | None = None,
        access_key: int = FREE_ACCESS_KEY,
        full_controls: Sequence[object] | None = None,
    ) -> None:
        """Initialize the runner.

        Provide either a fixed ``programmer`` (the connection stays open for the
        whole run; Connect/Disconnect are no-ops) or a ``connection_manager``
        (the runner opens/closes the connection per Connect/Disconnect and after
        a Restart, and auto-connects before any bus control). ``controls`` is the
        resolved Load Control list; when omitted the application's own procedure
        is flattened. ``scope`` selects a full or partial download. Pass the
        mask's ``InterfaceObjects`` as ``object_types`` for indexed controls:
        classification and table-image lookup require that mapping before I/O.

        With a ``connection_manager``, when ``expected_descriptor`` is given the
        device's mask version (device descriptor type 0) is read once on the first
        connection and must match, guarding against programming the wrong device;
        ``mask_check`` compares it with the application's mask, unless it has read it
        before; ``manufacturer_check`` then compares the manufacturer with the application's and
        ``serial_check`` the serial number with the project's, unless they have done so before;
        when ``negotiate_apdu`` is set the device's maximum APDU length is read once
        and used for the rest of the run (chunked writes then use larger telegrams). All are skipped for a fixed ``programmer``.

        ``application_loaded`` runs a full procedure on a device that already has
        the application loaded (``PreferPartialDownloadIfApplicationLoaded``): the
        segments' code seed is not written, only the tables and the parameters.

        ``application2`` is the product's second application program: its id is the one
        written to the second program's object. ``access_key`` is the project's key a device
        with access protection is authorized with.

        ``full_controls`` is the application's full procedure when ``controls`` is a part of
        it (a partial one): a preflight tells the steps of the procedure from it (see
        :func:`_procedure_steps`), which the part alone may write only once.

        ``memory_service_count`` caps the octets per standard memory service and with them the
        APDU length of the whole session (see :func:`~.programmer.fallback_apdu_length`), for a
        path that loses longer frames.
        """
        if programmer is None and connection_manager is None:
            raise DownloadError("provide a programmer or a connection manager")
        self.application = application
        self.application2 = application2
        self._access_key = access_key
        self.image = image
        self.scope = scope
        self.application_loaded = application_loaded
        self._full_controls = list(full_controls) if full_controls is not None else None
        self._object_types = dict(object_types or {})
        self._active_control: object | None = None
        # LoadImageProp fills missing runtime-image data; later CompareProp
        # controls overlay it onto InlineData. Key by resolved object, PID and element so
        # index/type addressing and overlapping ranges refer to the same bytes.
        # Keep this separate from the caller's immutable download image.
        self._property_captures: dict[tuple[int, int, int], bytes] = {}
        self.property_reads: dict[tuple[int, int, int], bytes] = {}
        self._memory_captures: dict[
            tuple[LdCtrlMemAddrSpace | int | None, int], int
        ] = {}
        # What a failed attempt of the same download captured (see repeats).
        self._earlier_memory_captures: dict[
            tuple[LdCtrlMemAddrSpace | int | None, int], int
        ] = {}
        self._enable_segment_write = True
        # Inline WriteMem (ADM1 WriteDirect) is read back when this stays true.
        # Procedures that never set the variable keep today's Verify behaviour.
        self._enable_verify_on_write_direct = True
        # A verified memory write compares the device first and writes only what differs
        # (see DeviceProgrammer.write_memory_optimistic) while this stays true.
        self._enable_optimistic_write = True
        # EnableMemoryAutoVerify as the procedure set it; None leaves it to the mask.
        self._memory_auto_verify: bool | None = None
        # The coupler cleared its filter table (LdCtrlClearLCFilterTable): a filter table
        # written after it needs only its octets that are not zero.
        self._filter_table_cleared = False
        self._property_widths: dict[tuple[int, int], int] = {}
        # Property controls addressed by object type use the extended property services when
        # the application supports them; they get a negative key in place of an object index,
        # mapped here to (object type, instance).
        self._extended_properties = _supports_extended_properties(application)
        self._extended_targets: dict[int, tuple[int, int]] = {}
        # Object type of each object a control addressed by type.
        self._index_types: dict[int, int] = {}
        self.restarted = False
        # Why the device may still need the restart at the end of the procedure, when it does.
        self.restart_doubt: RestartDoubt | None = None
        # The controls behind the one being executed.
        self._following: Sequence[object] = ()
        # A Master Reset the device did not confirm: it may have been reset or not.
        self.reset_unconfirmed = False
        # A Master Reset is on its way to the device or was answered: it can't be called back.
        self.reset_sent = False
        # Set once a state-changing control has run, so a caller can tell a
        # failure that touched nothing from one that may have left the device
        # with partially rewritten or unloaded tables.
        self.state_mutated = False
        # Set once the device has confirmed the new Tool Key, or uses it already; and once the
        # key is on its way.
        self.tool_key_loaded = False
        self.tool_key_sent = False
        self._programmer = programmer
        self._manager = connection_manager
        self._max_apdu_length = (
            programmer.max_apdu_length if programmer is not None else max_apdu_length
        )
        self._apdu_overhead = (
            programmer.apdu_overhead if programmer is not None else apdu_overhead
        )
        self._restart_cooldown = restart_cooldown
        self._restart_at: float | None = None
        # A one-shot cooldown that overrides the default for the next reconnect
        # (used when a Master Reset reports a longer device process time).
        self._pending_cooldown: float | None = None
        self._expected_descriptor = expected_descriptor
        self._mask_check = mask_check
        self._manufacturer_check = manufacturer_check
        self._serial_check = serial_check
        self._negotiate_apdu = negotiate_apdu
        self._descriptor_checked = False
        self._negotiated_apdu: int | None = None
        self._apdu_restricted_by = ApduRestriction.SETTINGS
        self._authorize_levels = authorize_levels
        # BCU1 has no interface-object properties. Leave this on for every other mask.
        self._property_services = property_services
        # Optional lowered cap on the classic memory-service payload (a no-ACK
        # fallback); None keeps the programmer's APDU-derived default. Devices that take only
        # short memory services never get more.
        self._memory_services = memory_services(application)
        self._fallback_count = memory_service_count
        self._memory_service_count = self._memory_services.cap(memory_service_count)
        self._long_frames = LongFrames(self._apdu_overhead)
        # (legacy control filter, original error) -> mapped error; 0 is wildcard.
        self._error_mappings: dict[tuple[int, int], int] = {}
        self._unloaded: set[int] = set()
        # The controls the run has carried out (see _lost_by_unload).
        self._executed: list[object] = []
        self._controls = (
            list(controls)
            if controls is not None
            else resolve_download_controls(
                application,
                scope=scope,
                parameter_values=image.procedure_parameters,
                module_controls=image.module_load_controls,
            )
        )
        # Position of the control currently being executed, for diagnostics.
        self._position: tuple[int, int] | None = None
        # Memoized result of _packed_group_tables(): every AbsSegment and task
        # control on a packed mask asks for the same placement, computed from
        # the (unchanging) application and image for this run.
        self._packed_group_tables_computed = False
        self._packed_group_tables_cache: PackedGroupTables | None = None
        # Absolute addresses a preflight found the device rewriting at runtime.
        self._device_written: set[int] = set()
        # The factory image segments a Master Reset left in place (see _register_factory):
        # _FACTORY_TABLE for the group object table, _FACTORY_OTHER for the rest.
        self._factory_registered: set[str] = set()
        # The relative segments allocated with a fill (``LdCtrlRelSegment`` with mode 1), by
        # object index: ``(size, fill)``. A later write there leaves out runs of the fill.
        self._fill_registered: dict[int, tuple[int, int]] = {}
        # The properties and memory ranges a preflight previews as procedure steps (see
        # _procedure_steps and _memory_procedure_steps).
        self._procedure_steps: set[_PropertyKey] = set()
        self._memory_steps: set[tuple[bool, int, int]] = set()
        # What a preflight left unwritten so far: (object index, PID) of properties and
        # (user memory, start, end) ranges of memory. A later compare there checks the
        # device's reaction to the write, which a preview cannot see.
        self._preview_properties: set[tuple[int, int]] = set()
        self._preview_memory: list[tuple[bool, int, int]] = []
        # The function properties the preview left uncalled, each once and in their order.
        self._preview_calls: dict[FunctionCall, None] = {}
        # What the preview's first compare of each property element range expected (see
        # _expects_a_change).
        self._preview_compares: dict[
            tuple[int, int, int, int], tuple[bytes | None, bytes | None, str | None]
        ] = {}
        # The octets of the memory a control writes, reported while it runs (see run).
        self._memory_progress: Callable[[int, int], None] | None = None

    def repeats(self, earlier: LoadProcedureRunner) -> None:
        """This run repeats the download ``earlier`` failed in: what that read of the device's
        memory to write it back stays, as the device may hold by now what ``earlier`` wrote in
        between. The masks of BCU 1 and BCU 2 read the length of the address table, set it to 1
        while they load, and write back what they read: read again, a length of 1 would stay,
        and the device had no group addresses left."""
        self._earlier_memory_captures = dict(earlier._memory_captures)

    async def run(
        self,
        progress: Callable[[int, int], None] | None = None,
        memory_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Execute the Load Procedure, honouring the selected download scope.

        ``progress`` (optional) is called ``progress(done, total)`` after each executed
        control, where ``total`` is the number of in-scope controls, so a UI can show
        download progress. ``memory_progress`` (optional) is called ``(done, total)`` in
        octets while a control writes memory: at its start and after each block, so a long
        write (a large segment in small blocks) shows movement.
        """
        self._memory_progress = memory_progress
        in_scope = self.prevalidate()
        self._property_captures.clear()
        self.property_reads.clear()
        self._memory_captures = dict(self._earlier_memory_captures)
        self._factory_registered.clear()
        self._fill_registered.clear()
        self._enable_segment_write = True
        self._enable_verify_on_write_direct = True
        self._enable_optimistic_write = True
        self._memory_auto_verify = None
        self._filter_table_cleared = False
        self._error_mappings.clear()
        self._unloaded.clear()
        self._executed.clear()
        await self._check_property_capacities(in_scope)
        await self._check_tool_key_fits(in_scope)
        total = len(in_scope)
        logger.info(
            "download run start: %s, %d of %d load controls in scope",
            self._target(),
            total,
            len(self._controls),
        )
        for done, control in enumerate(in_scope, start=1):
            self._position = (done, total)
            self._following = in_scope[done:]
            self._active_control = control
            if type(control).__name__ in _STATE_MUTATING_CONTROLS:
                self.state_mutated = True
            try:
                await self._execute(control)
            except LoadStateMachineInError as error:
                if error.object_index in self._unloaded or not isinstance(
                    control,
                    (LdCtrlLoad, LdCtrlRelSegment, LdCtrlAbsSegment, LdCtrlTaskSegment),
                ):
                    raise
                # The recovery steps are not subject to the error mappings.
                await self._recover_load(error.object_index, control)
                self._executed.append(control)
            except (
                CompareMismatch,
                PropertyAccessRejected,
                InterfaceObjectNotFound,
            ) as error:
                if not self._handle_control_error(
                    control, error
                ) and not await self._zero_fixed_security_flags(control, error):
                    raise
            else:
                self._executed.append(control)
            if progress is not None:
                progress(done, total)
        self._position = None

    async def _zero_fixed_security_flags(
        self,
        control: object,
        error: CompareMismatch | PropertyAccessRejected | InterfaceObjectNotFound,
    ) -> bool:
        """Empty a Group Object Security Flags table whose length the device does not let reset.

        Some devices (seen on mask 0021) reject the reset of this array to 0 elements; it only
        grows as flags are written. Every flag is set to 0 (not secured) instead, so none of
        an earlier download stays; the flags of this one follow. ``False`` for any other
        control or when the device does not tell the array's length."""
        if not (
            isinstance(error, PropertyDataTypeConflict)
            and isinstance(control, LdCtrlWriteProp)
            and control.obj_type == SECURITY_OBJECT
            and control.prop_id == PID_GO_SECURITY_FLAGS
            and control.start_element == 0
            and control.inline_data == b"\x00\x00"
        ):
            return False
        programmer = await self._bus()
        instance = control.occurrence + 1
        answer = await programmer.read_property_ext(
            SECURITY_OBJECT, instance, PID_GO_SECURITY_FLAGS, start_index=0
        )
        if not answer:
            return False  # the device does not tell its length
        # 0: the table is empty already (a device never given flags rejects the reset too).
        length = int.from_bytes(answer, "big")
        for start in range(1, length + 1, FLAGS_PER_WRITE):
            count = min(FLAGS_PER_WRITE, length + 1 - start)
            await programmer.write_property_ext(
                SECURITY_OBJECT,
                instance,
                PID_GO_SECURITY_FLAGS,
                bytes(count),
                count=count,
                start_index=start,
            )
        logger.info(
            "download: %s does not reset its %d group object security flags; all set to 0",
            self._target(),
            length,
        )
        return True

    async def _check_property_capacities(self, controls: Sequence[object]) -> None:
        """Refuse, before anything is written, a write past the number of elements the
        device holds in one of the image's ``capacity_properties``. A property the device
        describes with no usable maximum is written unchecked."""
        capacities: dict[tuple[int, int], int | None] = {}
        for control in controls:
            if not isinstance(control, LdCtrlWriteProp) or control.obj_idx is None:
                continue
            key = (control.obj_idx, control.prop_id)
            if key not in self.image.capacity_properties:
                continue
            if key not in capacities:
                programmer = await self._bus()
                try:
                    _, capacities[key] = await programmer.read_property_description(
                        *key
                    )
                except VerificationError as exc:
                    logger.warning(
                        "download: %s: %s; its writes are not checked",
                        self._target(),
                        exc,
                    )
                    capacities[key] = None
            capacity = capacities[key]
            last = control.start_element + control.count - 1
            if capacity is not None and last > capacity:
                raise TooManyEntries(
                    f"{self._target()} holds at most {capacity} elements in "
                    f"object {key[0]} property {key[1]}, the download writes {last}"
                )

    async def _check_tool_key_fits(self, controls: Sequence[object]) -> None:
        """Refuse, before the run writes anything, to give a device a Tool Key that does not fit a
        frame of the connection. The Security Mode is switched on before the key is written, and a
        device that got the one without the other takes no plain access any more, but still has
        its factory key."""
        key = next(
            (
                control.inline_data
                for control in controls
                if isinstance(control, LdCtrlWriteProp)
                and control.obj_type == SECURITY_OBJECT
                and control.prop_id == PID_TOOL_KEY
            ),
            None,
        )
        if key is None:
            return
        programmer = await self._bus()
        # One that has the key already does not get it again.
        if getattr(self._manager, "active_key", None) != key:
            programmer.check_property_fits(SECURITY_PROPERTY_WIDTHS[PID_TOOL_KEY])

    def _handle_control_error(
        self,
        control: object,
        error: CompareMismatch | PropertyAccessRejected | InterfaceObjectNotFound,
    ) -> bool:
        """Continue only when this control explicitly handles the typed failure.

        Nested handlers take precedence over legacy mappings, even when no cause
        matches. The first matching handler decides whether to continue at the
        next control or fail with an optional application message.
        """
        # Some devices omit the security IA table. Only its empty reset can be
        # skipped, and only if the device explicitly reports a missing resource.
        if (
            isinstance(error, PropertyAddressVoid)
            and isinstance(control, LdCtrlWriteProp)
            and control.obj_type == SECURITY_OBJECT
            and control.prop_id == PID_SECURITY_INDIVIDUAL_ADDRESS_TABLE
            and control.start_element == 0
            and control.inline_data == b"\x00\x00"
            and not control.on_error
            and not any(
                isinstance(step, LdCtrlWriteProp)
                and step.obj_type == SECURITY_OBJECT
                and step.prop_id == control.prop_id
                and step.start_element != 0
                for step in self._controls
            )
        ):
            return True
        handlers = control.on_error if isinstance(control, LdCtrlBase) else []
        if handlers:
            cause = None
            if isinstance(error, CompareMismatch):
                cause = LdCtrlErrorCause.COMPARE_MISMATCH
            elif isinstance(error, InterfaceObjectNotFound) or error.error_code in (
                RESOURCE_READ_PROTECTED_ERROR,
                RESOURCE_WRITE_PROTECTED_ERROR,
                0xC0042B28,
            ):
                cause = LdCtrlErrorCause.RESOURCE_NOT_FOUND
            handler = next((h for h in handlers if h.cause == cause), None)
            if handler is None:
                return False
            if not handler.ignore:
                static = getattr(self.application.program, "static", None)
                messages = static.messages if static is not None else None
                message = (
                    next(
                        (
                            m.text
                            for m in messages.message
                            if m.id == handler.message_ref
                        ),
                        None,
                    )
                    if messages is not None and handler.message_ref
                    else None
                )
                if message is not None:
                    # The product's own text, in the language its data has, marked as such
                    # beside the editor's details.
                    quoted = product_message(message)
                    if isinstance(error, PropertyAccessRejected):
                        raise PropertyAccessRejected(
                            quoted,
                            error_code=error.error_code,
                            product_text=message,
                        ) from error
                    if isinstance(error, InterfaceObjectNotFound):
                        raise InterfaceObjectNotFound(f"{quoted} {error}") from error
                    details = error.details
                    raise error.with_message(
                        f"{quoted} {details}" if details else quoted, message
                    ) from error
                return False
            logger.info(
                "continuing after OnError Ignore=true: %s cause=%s error=%s",
                self._diagnostic_context(),
                handler.cause.value,
                error,
            )
            return True
        if isinstance(error, InterfaceObjectNotFound):
            return False

        code = 5 if isinstance(control, LdCtrlUnload) else -1
        mapped = next(
            (
                mapped
                for (control_filter, original), mapped in self._error_mappings.items()
                if control_filter in (0, code) and original == error.error_code
            ),
            None,
        )
        if mapped is None:
            if self._unloads_m112_second_program(control):
                # A device without an object for a second program has none to unload.
                logger.info(
                    "continuing without a second program: %s error=%s",
                    self._diagnostic_context(),
                    error,
                )
                return True
            return False
        if mapped & _ERROR_FLAG:
            error.error_code = mapped
            return False
        logger.info(
            "continuing under an active error mapping: %s error=%s",
            self._diagnostic_context(),
            error,
        )
        return True

    def _unloads_m112_second_program(self, control: object) -> bool:
        resources = bundled_mask_resources(device_mask_version(self.application))
        return (
            isinstance(control, LdCtrlUnload)
            and resources is not None
            and control.lsm_idx is not None
            and control.lsm_idx == resources.m112_second_program()
        )

    async def preflight(
        self,
        read_more: ReadMore | None = None,
    ) -> PreflightReport:
        """Report what the download would change, without changing anything.

        Walks the same scoped Load Controls as :meth:`run` but performs no write
        and drives no Load State Machine: for each control that would write, the
        device's current bytes are read and compared against the data the download
        would write. Compare controls (the application fingerprint gate) still run
        - they only read - except a compare of what the preview left unwritten before:
        it checks the device's reaction to that write (e.g. the load state after an
        unload), not its configuration; likewise a compare that expects other data of a
        property than an earlier one (the device changes it in between). The connection is
        opened read-only and closed again. ``read_more`` gets the finished report before
        the connection is closed, to add what it reads from the device itself.
        """
        segments: list[SegmentDiff] = []
        properties: list[PropertyDiff] = []
        self._device_written = set()
        in_scope = self.prevalidate()
        self._property_captures.clear()
        self.property_reads.clear()
        self._memory_captures.clear()
        self._factory_registered.clear()
        self._fill_registered.clear()
        self._procedure_steps = _procedure_steps(in_scope)
        self._memory_steps = _memory_procedure_steps(in_scope)
        if self._full_controls is not None:
            self._procedure_steps |= _procedure_steps(self._full_controls)
            self._memory_steps |= _memory_procedure_steps(self._full_controls)
        self._preview_properties = set()
        self._preview_memory = []
        self._preview_compares = {}
        self._preview_calls = {}
        self._enable_segment_write = True
        self._enable_verify_on_write_direct = True
        self._enable_optimistic_write = True
        self._memory_auto_verify = None
        self._filter_table_cleared = False
        self._error_mappings.clear()
        logger.info(
            "download preflight start: %s, %d of %d load controls in scope",
            self._target(),
            len(in_scope),
            len(self._controls),
        )
        try:
            for done, control in enumerate(in_scope, start=1):
                self._position = (done, len(in_scope))
                self._active_control = control
                try:
                    await self._preflight_control(control, segments, properties)
                except (
                    CompareMismatch,
                    PropertyAccessRejected,
                    InterfaceObjectNotFound,
                ) as error:
                    if not self._handle_control_error(control, error):
                        raise
            report = PreflightReport(
                segments=tuple(_final_memory_steps(segments)),
                properties=tuple(properties),
                device_written=frozenset(self._device_written)
                | self._load_status_addresses(),
                load_states=await self._read_load_states(),
                planned_tables=self.image.group_table_contents,
                function_calls=tuple(self._preview_calls),
            )
            if read_more is not None:
                report = await read_more(self._bus, report)
        finally:
            self._position = None
            await self._close()
        return report

    async def _read_load_states(self) -> tuple[PartLoadState, ...]:
        """The load states of the parts the full download loads, read where it checks them
        itself: at the object of each part's load completion, on mask 0701 in memory. Only
        read, and only from these masks; what the device does not tell is unknown."""
        if self.scope in (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL):
            return ()
        controls = (
            self._controls if self._full_controls is None else self._full_controls
        )
        mask = device_mask_version(self.application)
        in_memory = (
            bundled_mask_resources(mask) if mask == _MEMORY_LOAD_STATES_MASK else None
        )
        asking = in_memory is not None or property_mapped_lsms(mask)
        parts = dict(_LOADABLE_PARTS)
        if not any(writes_filter_table(control) for control in controls):
            # An interface with the mask of a coupler, or a repeater.
            del parts[_ROUTER_OBJECT_TYPE]
        states: dict[LoadablePart, load_state.LoadState | None] = {}
        for control in controls:
            if not isinstance(control, LdCtrlLoadCompleted):
                continue
            object_type = target_object_type(control, self._object_types)
            state: load_state.LoadState | None = None
            if in_memory is not None:
                # The load state machines have the numbers of the types of their objects.
                if object_type is None:
                    object_type = control.lsm_idx
                if object_type not in parts or parts[object_type] in states:
                    continue
            if asking and (object_type is None or object_type in parts):
                try:
                    if in_memory is not None and object_type is not None:
                        address = in_memory.memory_mapped_lsm_status(object_type)
                        if address is not None:
                            programmer = await self._bus()
                            state = await programmer.read_memory_load_state(
                                address, object_type, once=True
                            )
                    else:
                        index = await self._resolve_index(control)
                        programmer = await self._bus()
                        if object_type is None:
                            # No master data: the device tells what the object is.
                            data = await programmer.read_property(
                                index, PID_OBJECT_TYPE
                            )
                            object_type = int.from_bytes(data[:2], "big")
                        if object_type in parts:
                            state = await programmer.read_load_state(index)
                except DownloadError as exc:
                    logger.debug("preflight: load state not told: %s", exc)
                except XKNXException as exc:
                    # A device that stopped answering is not waited for once per part.
                    asking = False
                    logger.debug("preflight: load states not answered: %s", exc)
            if object_type in parts:
                states.setdefault(parts[object_type], state)
        return tuple(
            PartLoadState(part, states[part]) for part in LoadablePart if part in states
        )

    def _load_status_addresses(self) -> frozenset[int]:
        """The memory where a memory-mapped mask shows the state of its load state machines
        (BIM M112: 0xB6EA to 0xB6EC on MV-0701): the device keeps it itself, whatever a
        download's code segment over it holds, so a preview's difference there is the
        device's (device-managed), not a setting."""
        if not self._memory_mapped_mask():
            return frozenset()
        resources = bundled_mask_resources(device_mask_version(self.application))
        if resources is None:
            return frozenset()
        return frozenset(
            address
            for index in range(1, 6)
            if (address := resources.memory_mapped_lsm_status(index)) is not None
        )

    def _in_scope(self, control: object) -> bool:
        """Whether a control participates in the requested download scope."""
        return control_in_scope(control, self.scope, self._object_types)

    def _memory_runs(
        self,
        address: int,
        size: int,
        space: LdCtrlMemAddrSpace = LdCtrlMemAddrSpace.STANDARD,
        *,
        include_initialized: bool | None = None,
        whole: bool | None = None,
    ) -> list[tuple[int, bytes]] | None:
        """The ``(address, data)`` runs the download writes in ``[address, size)``;
        ``include_initialized`` (default: :meth:`_writes_seed`) with the product's seed,
        ``whole`` (default: :meth:`_writes_whole`) that of a full download."""
        if include_initialized is None:
            include_initialized = self._writes_seed()
        if whole is None:
            whole = self._writes_whole()
        runs = self.image.masked_writes(
            address,
            size,
            include_initialized=include_initialized,
            partial=not self._writes_seed(),
            user=space is LdCtrlMemAddrSpace.USER,
            group_tables=self._writes_group_tables(
                include_initialized=include_initialized
            ),
            parameters=self._writes_parameters(),
            whole=whole,
        )
        if (
            space is LdCtrlMemAddrSpace.LC_FILTER
            and self.image.filter_table is not None
        ):
            runs = [(address, self.image.filter_table[:size])]
        return self._overlay_memory_capture(space, address, size, runs)

    def _overlay_memory_capture(
        self,
        index: LdCtrlMemAddrSpace | int | None,
        address: int,
        size: int,
        runs: list[tuple[int, bytes]] | None,
    ) -> list[tuple[int, bytes]] | None:
        """Fill missing image bytes from LoadImage without replacing supplied data."""
        values = {
            offset: value
            for (obj, offset), value in self._memory_captures.items()
            if obj == index and address <= offset < address + size
        }
        if not values:
            return runs
        for start, data in runs or []:
            values.update({start + n: value for n, value in enumerate(data)})
        result: list[tuple[int, bytes]] = []
        for offset in sorted(values):
            if result and result[-1][0] + len(result[-1][1]) == offset:
                start, data = result[-1]
                result[-1] = (start, data + bytes([values[offset]]))
            else:
                result.append((offset, bytes([values[offset]])))
        return result

    def _capture_memory(
        self, index: LdCtrlMemAddrSpace | int, address: int, data: bytes
    ) -> None:
        for offset, value in enumerate(data, address):
            self._memory_captures.setdefault((index, offset), value)

    def _memory_write_runs(
        self, control: LdCtrlWriteMem | LdCtrlWriteRelMem, index: int | None = None
    ) -> list[tuple[int, bytes]] | None:
        """What ``control`` writes, as ``(address, data)`` runs. A memory write with inline
        data writes that data as it is: neither the image nor a LoadImage capture is laid
        over it (only a property write takes the image's bits over its inline data). So the
        stop and start octets a procedure writes (BCU 1 RunError at 010Dh: 00, then FF) stay
        the procedure's in every download, also where the product places a parameter."""
        if control.inline_data is not None:
            inline = _inline_memory_data(control.inline_data, control.size)
            address = (
                control.offset
                if isinstance(control, LdCtrlWriteRelMem)
                else control.address
            )
            runs: list[tuple[int, bytes]] | None = [(address, inline)]
        elif isinstance(control, LdCtrlWriteRelMem):
            runs = self._relative_runs(control, index=index)
        else:
            runs = self._memory_runs(
                control.address, control.size, control.address_space
            )
        if isinstance(control, LdCtrlWriteRelMem) and index is not None:
            runs = self._leave_fill_memory(control, index, runs)
        return self._leave_factory_memory(control, index, runs)

    def prevalidate(self) -> list[object]:
        """The controls the run carries out, checked before anything is sent to the bus (see
        :meth:`_prevalidate`)."""
        in_scope = materialize_group_communication_controls(
            self.image,
            self._controls,
            self._object_types,
            self.scope,
            property_tables=self._property_tables(),
        )
        self._prevalidate(in_scope)
        return in_scope

    def _prevalidate(self, in_scope: list[object]) -> None:
        """Reject an unsupported control before any device state is changed.

        Scans the resolved, scoped controls up front so a procedure containing a
        control this engine cannot execute fails before the connection is opened
        or any Load State Machine is unloaded, rather than partway through
        (leaving the device unloaded). Client-side no-ops are accepted.
        """
        captured_objects: set[int | None] = set()
        for position, control in enumerate(in_scope, start=1):
            if isinstance(control, PropertyAlternatives):
                self._prevalidate(list(control.comparisons))
            elif isinstance(control, ConditionalWrite):
                self._prevalidate([*control.conditions, control.write])
            elif isinstance(control, ConditionalRead):
                self._prevalidate([*control.conditions, control.read])
            elif isinstance(control, FinalPropertyRead):
                self._prevalidate([control.read])
                if control.size <= 0 or control.read.count != 1:
                    raise ImageError("Invalid required property read")
            if (
                isinstance(control, LdCtrlWriteProp)
                and control.prop_id == PID_TABLE_REFERENCE
            ):
                raise UnsupportedProcedureError(
                    "PID7 is a read-only runtime table reference"
                )
            if isinstance(control, LdCtrlDeclarePropDesc):
                property_width(control.prop_type)
            if isinstance(control, LdCtrlMapError) and control.ld_ctrl_filter not in (
                0,
                5,
            ):
                raise UnsupportedProcedureError(
                    f"unsupported MapError control filter {control.ld_ctrl_filter}"
                )
            if isinstance(control, LdCtrlLoadImageRelMem):
                captured_objects.add(control.obj_idx)
            if (
                isinstance(control, (LdCtrlWriteMem, LdCtrlWriteRelMem))
                and control.inline_data is not None
            ):
                _inline_memory_data(control.inline_data, control.size)
            if (
                isinstance(control, LdCtrlWriteMem)
                and control.address_space is LdCtrlMemAddrSpace.LC_FILTER
                and control.inline_data is None
                and self._memory_runs(
                    control.address, control.size, control.address_space
                )
                is None
            ):
                # The filter table is computed for the line the coupler couples; without it the
                # download would stop at this write, after the ones before it.
                raise ImageError(
                    "no filter table for this coupler: a filter table is computed for a coupler "
                    "at a coupler address (x.y.0)"
                )
            if (
                isinstance(control, (LdCtrlCompareMem, LdCtrlCompareRelMem))
                and control.inline_data
            ):
                _inline_memory_data(control.inline_data, control.size)
            if isinstance(control, LdCtrlLoadImageProp) and (
                not 1 <= control.count <= 15
                or (control.start_element == 0 and control.count != 1)
            ):
                raise UnsupportedProcedureError(
                    f"LoadImageProp at control {position} requires a fixed range "
                    "of 1..15 elements (element zero must be read separately)"
                )
            if (
                isinstance(control, LdCtrlWriteRelMem)
                and control.inline_data is None
                and control.obj_idx not in captured_objects
            ):
                self._relative_runs(control)
            name = type(control).__name__
            if name in _SUPPORTED_CONTROLS or name in _CLIENT_SIDE:
                # A supported control may still use a compare semantic (Invert/Range/Retry) this
                # engine does not implement; reject it up front rather than mis-verify on the bus.
                reason = _unsupported_compare_reason(control)
                if reason is None:
                    continue
                self._position = (position, len(in_scope))
                error = self._unsupported(control, reason=reason)
                self._position = None
                raise error
            self._position = (position, len(in_scope))
            error = self._unsupported(control)
            self._position = None
            raise error

    def _target(self) -> str:
        """A short, log-friendly identity of the download target for diagnostics."""
        try:
            app = _application_id(self.application).hex()
        except (ValueError, AttributeError):
            app = "unknown"
        return f"app={app} scope={self.scope.name}"

    def _unsupported(
        self, control: object, *, reason: str | None = None
    ) -> UnsupportedProcedureError:
        """Build (and log) a diagnostic error for a control this engine can't run.

        The message names the KNX Standard service the control maps to (via
        :mod:`xknxeditor.download.gaps`), the position in the procedure and the
        target, so a bug report shows immediately what is still missing.
        """
        name = type(control).__name__
        detail = reason if reason is not None else gaps.describe_missing(name)
        where = ""
        if self._position is not None:
            where = f" at in-scope load control {self._position[0]}/{self._position[1]}"
        message = (
            f"{detail}{where} [{self._target()}]. Please file a bug report with this "
            f"message, the device order number and the mask version so the missing "
            f"step can be implemented."
        )
        logger.warning("unsupported load control: %s", message)
        return UnsupportedProcedureError(message)

    def _diagnostic_context(self) -> str:
        control = self._active_control
        index = getattr(control, "obj_idx", None)
        if index is None:
            index = getattr(control, "lsm_idx", None)
        object_type = getattr(control, "obj_type", None)
        if object_type is None and index is not None:
            object_type = self._object_types.get(index)
        return (
            f"control={self._position} kind={type(control).__name__} "
            f"target-index={index} target-type={object_type} "
            f"occurrence={getattr(control, 'occurrence', 0)}"
        )

    @property
    def lost_frame(self) -> int:
        """The length of the long frame the run ended at because it got no answer, when shorter
        ones carry the same, else 0 (see :class:`~.long_frames.LongFrames`)."""
        return self._long_frames.lost

    @property
    def lost_long_frames(self) -> bool:
        """Whether any long frame of the run got no answer, also when the run went on with
        shorter ones."""
        return self._long_frames.ever_lost

    @property
    def longest_frame(self) -> int:
        """The longest APDU that got through to the device or back."""
        return self._long_frames.longest

    @property
    def shortened(self) -> bool:
        """Whether the run's ``memory_service_count`` made its frames shorter."""
        return self._frame_sizes(self._fallback_count) != self._frame_sizes(None)

    def shorter_memory_service_count(self, lost: int) -> int | None:
        """The next of :data:`~.programmer.MEMORY_SERVICE_FALLBACKS` that makes frames shorter
        than those of this run and than the ``lost`` one, ``None`` when none does."""
        used = self._frame_sizes(self._fallback_count)
        for count in MEMORY_SERVICE_FALLBACKS:
            apdu, memory = self._frame_sizes(count)
            # A secured session keeps its length, only its memory services get shorter.
            longest = memory if self._apdu_overhead else apdu
            if longest < lost and (apdu, memory) < used:
                return count
        return None

    def _frame_sizes(self, count: int | None) -> tuple[int, int]:
        """The APDU length of a session with the memory-service cap ``count`` and of its longest
        memory service. The extended ones follow the session's length alone, unless the
        device may fall back to the standard ones."""
        apdu = self._session_apdu_length(count)
        cap = self._memory_services.cap(count)
        services = self._memory_services
        if cap is None or (services.extended and not services.fallback):
            return apdu, apdu
        return apdu, min(apdu, cap + MEMORY_OVERHEAD + self._apdu_overhead)

    def _session_apdu_length(self, count: int | None) -> int:
        """The negotiated APDU length, lowered to what the memory-service cap ``count`` needs."""
        length = self._negotiated_apdu or self._max_apdu_length
        if count is None:
            return length
        return min(length, fallback_apdu_length(count, self._apdu_overhead))

    async def _bus(self) -> DeviceProgrammer:
        """Return the connected programmer, opening a connection if needed."""
        if self._programmer is not None:
            self._programmer.diagnostic_context = self._diagnostic_context()
            if self.application.program.mask_version == "MV-07B0":
                self._programmer.table_reference_width = 4
            if self._memory_service_count is not None:
                self._programmer.max_memory_service_count = self._memory_service_count
            return self._programmer
        if self._manager is None:
            raise DownloadError("no connection available")
        await self._await_restart_cooldown()
        logger.debug("opening device connection")
        connection = self._long_frames.watch(await self._manager.open())
        self._programmer = DeviceProgrammer(
            connection,
            max_apdu_length=self._session_apdu_length(self._fallback_count),
            apdu_overhead=self._apdu_overhead,
        )
        self._programmer.negotiated_apdu_length = self._max_apdu_length
        self._programmer.diagnostic_context = self._diagnostic_context()
        if self.application.program.mask_version == "MV-07B0":
            self._programmer.table_reference_width = 4
        if self._memory_service_count is not None:
            self._programmer.max_memory_service_count = self._memory_service_count
        # Per connection: a fallback turns the extended services off until the next one.
        self._memory_services.apply(self._programmer)
        if not self._property_services:
            self._programmer.skip_property_verify_probe()
        await self._prepare_device(self._programmer)
        return self._programmer

    async def _prepare_device(self, programmer: DeviceProgrammer) -> None:
        """Guard the device mask, negotiate the APDU length, and authorize.

        Runs on the first opened connection: reads the device descriptor to
        confirm the mask matches ``expected_descriptor`` or fits the application
        (``mask_check``, guarding against programming the wrong device), compares the
        manufacturer (``manufacturer_check``) and the serial number (``serial_check``) and
        reads the device's maximum APDU length to use larger telegrams. The
        negotiated length is remembered and reapplied
        after a reconnect, so it is read only once. When the mask uses access
        protection (``authorize_levels`` greater than zero) an A_Authorize
        handshake runs on every connection, before any write.
        """
        if self._expected_descriptor is not None and not self._descriptor_checked:
            actual = await programmer.read_device_descriptor()
            if actual != self._expected_descriptor:
                raise VerificationError(
                    f"device mask mismatch: expected descriptor "
                    f"{self._expected_descriptor:#06x}, device reports {actual:#06x}. "
                    f"Refusing to program - check the individual address points at "
                    f"the intended device."
                )
            self._descriptor_checked = True
            logger.info("device mask confirmed: descriptor %#06x", actual)
            if self._mask_check is not None:
                self._mask_check.check(actual)
        if self._mask_check is not None:
            await self._mask_check.read(programmer)
        for check in (self._manufacturer_check, self._serial_check):
            if check is not None and not await check.compare(programmer):
                # Prepares the new connection, which takes the place of this one, and asks
                # there once more.
                await self._reconnect()
                return
        if self._negotiate_apdu:
            if self._negotiated_apdu is None:
                if self._property_services:
                    device_max = await programmer.read_max_apdu_length()
                    self._negotiated_apdu = negotiated_apdu_length(
                        device_max, self._max_apdu_length
                    )
                    self._apdu_restricted_by = apdu_restriction(
                        device_max, self._max_apdu_length
                    )
                    logger.info(
                        "negotiated APDU length: %d (device reports %d)",
                        self._negotiated_apdu,
                        device_max,
                    )
                else:
                    # BCU1 APDU length is the classic 15 octets. Property 56
                    # does not exist there; reading it times out.
                    self._negotiated_apdu = DEFAULT_MAX_APDU_LENGTH
                    self._apdu_restricted_by = ApduRestriction.DEVICE
            programmer.max_apdu_length = self._session_apdu_length(self._fallback_count)
            programmer.negotiated_apdu_length = self._negotiated_apdu
            programmer.apdu_restricted_by = self._apdu_restricted_by
        if self._authorize_levels > 0:
            # Access protection is per connection, so authorize on every open (a
            # Restart drops the connection and the next control reconnects), with the
            # key that gets the best access: the project's, the free one or, for the
            # devices that may take it so, the project's with its octets reversed. A device
            # with no key set grants full access (level 0) for any key.
            level = await programmer.authorize_best(
                self._access_key, swapped=swapped_access_key(self.application)
            )
            if level == 0:
                logger.debug("authorized with full access (level 0)")
            else:
                logger.warning(
                    "device granted only access level %d for the project's access key; "
                    "it may be locked with another key and refuse writes",
                    level,
                )

    async def _reconnect(self) -> DeviceProgrammer:
        """Open the connection again (when the runner manages it) and return its programmer."""
        await self._close()
        return await self._bus()

    async def _close(self) -> None:
        """Close the current connection when the runner manages the lifecycle."""
        if self._manager is not None and self._programmer is not None:
            logger.debug("closing device connection")
            await self._manager.close()
            self._programmer = None

    async def _await_restart_cooldown(self) -> None:
        """Wait out the restart cooldown before reconnecting, if one is pending."""
        if self._restart_at is None:
            return
        cooldown = (
            self._pending_cooldown
            if self._pending_cooldown is not None
            else self._restart_cooldown
        )
        elapsed = time.monotonic() - self._restart_at
        remaining = cooldown - elapsed
        if remaining > 0:
            logger.debug("restart cooldown: waiting %.2fs before reconnect", remaining)
            await asyncio.sleep(remaining)
        self._restart_at = None
        self._pending_cooldown = None

    async def _resolve_index(self, control: object, *, extended: bool = False) -> int:
        """Resolve the interface object index a control addresses.

        A control identifies its object by explicit ``obj_idx``, by
        ``obj_type`` + zero-based ``occurrence`` (resolved on the device), or by
        ``lsm_idx`` which, for property based management, is the object index: the
        device's object of that load state machine where the mask keeps it elsewhere
        than the image numbers it (see :meth:`MaskResources.lsm_object`). With
        ``extended``, an object addressed by type gets a key for the extended
        property services instead (instance = occurrence + 1) when the application
        supports them; the device's object list is not read then. It gets one too
        when the device has the object past the one-octet object index (see
        :meth:`DeviceProgrammer.locate_object`), so its property controls address it
        over those services alike.
        """
        obj_idx = getattr(control, "obj_idx", None)
        if obj_idx is not None:
            return obj_idx
        obj_type = getattr(control, "obj_type", None)
        if obj_type is not None:
            occurrence = getattr(control, "occurrence", 0)
            if extended and self._extended_properties:
                return self._extended_key(obj_type, occurrence + 1)
            programmer = await self._bus()
            index = await programmer.locate_object(obj_type, occurrence)
            target = extended_object(index)
            if extended and target is not None:
                return self._extended_key(*target)
            self._index_types[index] = obj_type
            return index
        lsm_idx = getattr(control, "lsm_idx", None)
        if lsm_idx is not None:
            resources = bundled_mask_resources(device_mask_version(self.application))
            return lsm_idx if resources is None else resources.lsm_object(lsm_idx)
        raise self._unsupported(
            control,
            reason=(
                f"load control {type(control).__name__!r} addresses no interface "
                f"object (neither obj_idx, obj_type nor lsm_idx is set)"
            ),
        )

    def _extended_key(self, object_type: int, instance: int) -> int:
        """The key of the ``instance``-th object of a type for the extended property
        services (see :meth:`_resolve_index`)."""
        key = -1 - ((object_type << 12) | instance)
        self._extended_targets[key] = (object_type, instance)
        self._index_types[key] = object_type
        return key

    def _memory_mapped_mask(self) -> bool:
        """Whether this mask's product procedure places tables through absolute
        segments it reallocates on almost every load.

        True when the mask publishes a memory-mapped load control: MV-0700,
        MV-0701, MV-0705 and MV-5705. A partial download's parameter mask alone
        can then leave a reallocated segment empty or stale, so an AbsSegment
        write flushes the full code seed even outside a full or application
        download. MV-2705 is property-mapped M112 and publishes no memory
        load-control address, so this returns false. With dynamic table
        management it still packs its association table
        (``AssociationTable_M112``). MV-2705, System B and
        BCU2 keep the scope-based rule (:meth:`_memory_runs`'s default): only a
        full/application download writes the seed, a parameter download touches
        only the changed bytes.
        """
        resources = bundled_mask_resources(device_mask_version(self.application))
        return resources is not None and resources.memory_mapped_lsm() is not None

    def _writes_seed(self, *, segment: bool = False) -> bool:
        """Whether memory writes carry the code seed (the segments' initialized bytes).

        A full or application download writes it, an AbsSegment of a memory-mapped
        mask (``segment``) in any scope (see :meth:`_memory_mapped_mask`). With
        ``application_loaded`` the device holds the seed already: only the tables
        and the parameters are written.
        """
        if self.application_loaded:
            return False
        if segment and self._memory_mapped_mask():
            return True
        return self.scope in (DownloadScope.FULL, DownloadScope.APPLICATION)

    def _writes_whole(self) -> bool:
        """Whether memory writes carry the seed of a full download: a code segment the
        product gives no Mask for written whole (see ``MemorySegment.whole_mask``). Only a
        full or application download does; a partial one writes what it always wrote."""
        return not self.application_loaded and self.scope in (
            DownloadScope.FULL,
            DownloadScope.APPLICATION,
        )

    def _writes_group_tables(self, *, include_initialized: bool) -> bool:
        """Whether memory writes carry the group communication tables in memory.

        A download of the parameters alone leaves them as the device holds them, the
        object count of a group object table too: the tables are formatted only for a
        download that loads the group communication. A write that carries the code seed
        (``include_initialized``, e.g. a BIM M112 segment allocated again) writes them
        over the seed, or the seed's own table would be written.
        """
        return include_initialized or self.scope is not DownloadScope.PARAMETERS

    def _writes_parameters(self) -> bool:
        """Whether writes carry the parameters: memory, an object's relative memory and
        properties.

        A download of the group communication alone leaves them as the device holds them:
        the parameters are applied only for a download that loads them, and the code
        segments that hold them are left out with their seed, also where a segment of a
        memory-mapped mask is allocated again (its seed is written for the group tables
        only; a product procedure that applies to partial downloads too, allocating the
        parameters' segment again, M-0234 on MV-0705). Inline data of the procedure is
        written all the same.
        """
        return self.scope is not DownloadScope.GROUP_COMMUNICATION

    def _memory_lsm(self, index: int) -> tuple[int, int | None] | None:
        """Return ``(control_address, status_address)`` for a memory-mapped LSM.

        BIM M112 shares one load-control address. ``status_address`` is ``None``
        when the mask has no LoadStatus resource for ``index`` (PEI on MV-0701);
        the control write still goes through memory, without a status poll.
        Property-mapped masks (MV-0705 included; it also lists the memory
        address), LSM index 0 and an object addressed over the extended property
        services return ``None``.
        """
        if index < 1 or extended_object(index) is not None:
            return None
        if property_mapped_lsms(device_mask_version(self.application)):
            return None
        resources = bundled_mask_resources(device_mask_version(self.application))
        if resources is None:
            return None
        mapped = resources.memory_mapped_lsm()
        if mapped is None:
            return None
        control, _status_lsm1 = mapped
        return control, resources.memory_mapped_lsm_status(index)

    def _packed_group_tables(self) -> PackedGroupTables | None:
        """ETS placement of the address and association tables, if this mask packs them.

        Memoized: every ``AbsSegment`` and task-segment control on a packed mask
        asks for the same placement, computed from this run's unchanging
        application and image.
        """
        if self._packed_group_tables_computed:
            return self._packed_group_tables_cache
        self._packed_group_tables_computed = True
        self._packed_group_tables_cache = self._compute_packed_group_tables()
        return self._packed_group_tables_cache

    def _compute_packed_group_tables(self) -> PackedGroupTables | None:
        from .image import packed_group_tables

        static = getattr(self.application.program, "static", None)
        address_table = getattr(static, "address_table", None)
        code = getattr(static, "code", None)
        if address_table is None or code is None or address_table.code_segment is None:
            return None
        segments = {segment.id: segment for segment in code.absolute_segment}
        address_segment = segments.get(address_table.code_segment)
        if address_segment is None:
            return None
        base = address_segment.address + (address_table.offset or 0)
        # The address table the image built: its count and entries are written, the two
        # own-address octets after the count are left to individual-address programming.
        tables = [
            segment
            for segment in self.image.segments
            if segment.address == base
            and segment.mask is not None
            and segment.mask[:1] == b"\xff"
            and all(segment.mask[3:])
        ]
        if not tables:
            return None
        table = min(tables, key=lambda segment: len(segment.data))
        return packed_group_tables(self.application, len(table.data))

    def _segment_placement(self, control: LdCtrlAbsSegment) -> tuple[int, int]:
        """Address and length allocated for an absolute segment.

        A property-mapped mask declares the address table and association table
        at full capacity. The allocation uses the encoded address table and
        starts the association table on the next octet. A BCU2 download that places
        the tables allocates the address table (load state machine 1) at its length,
        plus the checksum octet of a checksummed segment, and moves the start of the
        association table's segment (load state machine 2).
        """
        address, size = control.address, control.size
        moved = getattr(self.image, "moved_tables", None)
        if moved is not None and control.lsm_idx == 1:
            checksum = 1 if control.seg_flags & 0x80 else 0
            return address, moved.address_length + checksum
        if moved is not None and control.lsm_idx == 2:
            return (
                moved.association_address,
                address + size - moved.association_address,
            )
        packed = self._packed_group_tables()
        if packed is None:
            return address, size
        if address == packed.address_address and size == packed.declared_address_size:
            return address, packed.address_length
        if (
            address == packed.declared_association_address
            and size == packed.declared_association_size
        ):
            return packed.association_address, packed.association_length
        return address, size

    def _task_address(self, control: LdCtrlTaskSegment) -> int:
        """Task-segment address, moved with the association table when the download
        packs or places it."""
        address = control.address
        moved = getattr(self.image, "moved_tables", None)
        if moved is not None and control.lsm_idx == 2:
            return moved.association_address
        packed = self._packed_group_tables()
        if packed is not None and address == packed.declared_association_address:
            return packed.association_address
        return address

    async def _emit_load_event(
        self,
        index: int,
        event: bytes,
        expected: load_state.LoadState,
        *,
        also_accept: load_state.LoadState | None = None,
    ) -> None:
        """Write a load event through the mask's LSM realisation."""
        resources = bundled_mask_resources(device_mask_version(self.application))
        if resources is not None and resources.omits_load_event(index):
            return
        programmer = await self._bus()
        mapped = self._memory_lsm(index)
        if mapped is not None:
            control_addr, status_addr = mapped
            await programmer.send_memory_load_event(
                index,
                control_addr,
                status_addr,
                event,
                expected,
                also_accept=also_accept,
            )
            return
        await programmer.send_load_event(
            index, event, expected, also_accept=also_accept
        )

    async def _unload(self, index: int) -> None:
        self._unloaded.add(index)
        await self._emit_load_event(
            index, load_state.unload(), load_state.LoadState.UNLOADED
        )

    async def _start_loading(self, index: int) -> None:
        # Some devices keep reporting LOADED after accepting START_LOADING.
        await self._emit_load_event(
            index,
            load_state.start_loading(),
            load_state.LoadState.LOADING,
            also_accept=load_state.LoadState.LOADED,
        )

    async def _recover_load(
        self,
        index: int,
        control: LdCtrlLoad | LdCtrlRelSegment | LdCtrlAbsSegment | LdCtrlTaskSegment,
    ) -> None:
        if isinstance(control, LdCtrlLoad):
            step = "start loading"
        elif isinstance(control, LdCtrlRelSegment):
            step = (
                f"relative allocation (size={control.size}, "
                f"mode={control.mode}, fill={control.fill})"
            )
        elif isinstance(control, LdCtrlAbsSegment):
            step = f"absolute allocation (size={self._segment_placement(control)[1]})"
        else:
            step = "task allocation"
        logger.warning(
            "Object %d entered ERROR during %s. Unloading and loading it again.",
            index,
            step,
        )
        repeated = (
            [] if isinstance(control, LdCtrlLoad) else await self._lost_by_unload(index)
        )
        await self._unload(index)
        try:
            await self._start_loading(index)
            for earlier in repeated:
                await self._execute(earlier)
            if not isinstance(control, LdCtrlLoad):
                await self._execute(control)
        except LoadStateError as error:
            raise LoadStateError(
                f"{error}. Loading failed again after the unload."
            ) from error
        except PropertyAccessRejected as error:
            raise PropertyAccessRejected(
                f"{error}. Loading failed again after the unload.",
                error_code=error.error_code,
            ) from error

    async def _lost_by_unload(self, index: int) -> list[object]:
        """What the object ``index`` got since its last ``LdCtrlLoad`` and loses when it is
        unloaded, in order: its allocations, and the data written into them. A write before the
        first allocation is not lost, nor is anything of another object."""
        since_load: list[object] = []
        for control in reversed(self._executed):
            if isinstance(control, _LOADING_STEPS + _OBJECT_WRITES + (LdCtrlWriteMem,)):
                since_load.insert(0, control)
            elif (
                isinstance(control, LdCtrlLoad)
                and await self._resolve_index(control) == index
            ):
                break
        else:
            return []
        lost: list[object] = []
        allocated: list[tuple[int, int]] = []
        for control in since_load:
            if isinstance(control, LdCtrlWriteMem):
                start, end = control.address, control.address + control.size
                if any(start < high and low < end for low, high in allocated):
                    lost.append(control)
                continue
            if not lost and isinstance(control, _OBJECT_WRITES):
                continue
            if await self._resolve_index(control) != index:
                continue
            lost.append(control)
            if isinstance(control, LdCtrlAbsSegment):
                address, size = self._segment_placement(control)
                allocated.append((address, address + size))
        return lost

    async def _execute(self, control: object) -> None:
        """Dispatch a single Load Control to the matching bus operation."""
        if isinstance(control, FinalPropertyRead):
            index = await self._resolve_index(control.read, extended=True)
            key = (index, control.read.prop_id, control.read.start_element)
            self.property_reads.pop(key, None)
            await self._load_image_prop(control.read)
            if len(self.property_reads.get(key, b"")) != control.size:
                raise UnexpectedAnswer(
                    "Required property read returned incomplete data"
                )
            return
        if isinstance(control, PropertyAlternatives):
            for comparison in control.comparisons:
                try:
                    await self._compare_prop(comparison, literal=True)
                    return
                except CompareMismatch:
                    if comparison is control.comparisons[-1]:
                        raise
            return
        if isinstance(control, ConditionalWrite):
            for comparison in control.conditions:
                try:
                    await self._compare_prop(comparison, literal=True)
                except CompareMismatch:
                    return
            self.state_mutated = True
            await self._write_prop(control.write)
            return
        if isinstance(control, ConditionalRead):
            for comparison in control.conditions:
                try:
                    await self._compare_prop(comparison, literal=True)
                except CompareMismatch:
                    return
            await self._execute(control.read)
            return
        if isinstance(control, DeviceRoutine):
            self.state_mutated = True
            await control.run(await self._bus(), self._reconnect, self._memory_progress)
            return
        where = f" [{self._position[0]}/{self._position[1]}]" if self._position else ""
        logger.debug("execute load control: %s%s", type(control).__name__, where)
        if isinstance(control, LdCtrlDeclarePropDesc):
            # Keyed as the property controls of the object address it.
            index = await self._resolve_index(control, extended=True)
            self._property_widths[index, control.prop_id] = property_width(
                control.prop_type
            )
            return
        if isinstance(control, LdCtrlSetControlVariable):
            if control.name is LdCtrlControlVariable.ENABLE_VERIFY_ON_WRITE_DIRECT:
                self._enable_verify_on_write_direct = control.value
            elif control.name is LdCtrlControlVariable.ENABLE_OPTIMISTIC_WRITE:
                self._enable_optimistic_write = control.value
            elif control.name is LdCtrlControlVariable.ENABLE_MEMORY_AUTO_VERIFY:
                self._memory_auto_verify = control.value
            else:
                self._enable_segment_write = control.value
            return
        if isinstance(control, LdCtrlMaxLength):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index,
                load_state.relative_allocation(control.size),
                load_state.LoadState.LOADING,
            )
            return
        if isinstance(control, LdCtrlConnect):
            await self._bus()
            return
        if isinstance(control, LdCtrlDisconnect):
            await self._close()
            return
        if isinstance(control, LdCtrlDelay):
            await asyncio.sleep(control.milli_seconds / 1000)
            return
        if isinstance(control, LdCtrlRestart):
            programmer = await self._bus()
            try:
                self.restart_doubt = await programmer.restart()
                self.restarted = True
            except RestartNotTaken as exc:
                # What comes behind it relies on the restart; at the end everything is written.
                if any(
                    type(control).__name__ in _STATE_MUTATING_CONTROLS
                    or isinstance(control, LdCtrlMasterReset)
                    for control in self._following
                ):
                    raise
                self.restart_doubt = exc
            # A Restart tears down the connection device-side; drop it and
            # arm the cooldown so the next control reconnects after a pause.
            await self._close()
            self._restart_at = time.monotonic()
            return
        if isinstance(control, LdCtrlMasterReset):
            unload = self.scope in (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL)
            programmer = await self._bus()
            try:
                process_time = await programmer.master_reset(
                    control.erase_code,
                    control.channel_number,
                    must_be_sent=unload,
                )
            except asyncio.CancelledError:
                self.reset_sent = self.reset_unconfirmed = self.state_mutated = True
                raise
            # One that was refused or could not be sent changed nothing.
            self.reset_sent = self.state_mutated = True
            self.reset_unconfirmed = process_time is None
            self.restart_doubt = None
            self.restarted = True
            # Like a Restart, the device drops the connection; additionally it
            # reports how long it stays unreachable, so honour that as the
            # one-shot reconnect cooldown when it exceeds the default.
            await self._close()
            self._restart_at = time.monotonic()
            # Process Time is a 2 octet unsigned value in *seconds* (DPT 7.005,
            # KNX 3/5/2 3.7.1.2.2), so use it directly - not milliseconds. A device
            # that restarted without confirming the reset reported none.
            if process_time is None:
                process_time = UNCONFIRMED_MASTER_RESET_COOLDOWN
            self._pending_cooldown = max(self._restart_cooldown, process_time)
            if not unload:
                await self._register_factory(control.erase_code)
            return
        if isinstance(control, LdCtrlUnload):
            await self._unload(await self._resolve_index(control))
            return
        if isinstance(control, LdCtrlLoad):
            await self._start_loading(await self._resolve_index(control))
            return
        if isinstance(control, LdCtrlLoadCompleted):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index, load_state.load_complete(), load_state.LoadState.LOADED
            )
            return
        if isinstance(control, LdCtrlWriteMem):
            await self._write_mem(control)
            return
        if isinstance(control, LdCtrlLoadImageMem):
            # LoadImageMem reads device memory into the image (read-back /
            # compare), it does not write.
            programmer = await self._bus()
            self._capture_memory(
                control.address_space,
                control.address,
                await programmer.read_memory(
                    control.address, control.size, user=_user_memory(control)
                ),
            )
            return
        if isinstance(control, LdCtrlCompareMem):
            await self._polled_compare(
                control,
                lambda: self._compare_mem(
                    control.address,
                    self._memory_compare_data(control),
                    control.mask,
                    user=_user_memory(control),
                ),
            )
            return
        if isinstance(control, LdCtrlWriteRelMem):
            await self._write_rel_mem(control)
            return
        if isinstance(control, LdCtrlCompareRelMem):
            index = await self._resolve_index(control)
            programmer = await self._bus()
            base = await programmer.read_relative_base(index)
            await self._polled_compare(
                control,
                lambda: self._compare_mem(
                    base + control.offset,
                    self._memory_compare_data(control, index),
                    control.mask,
                ),
            )
            return
        if isinstance(control, LdCtrlLoadImageRelMem):
            # Read-back into the image (see LoadImageMem); it does not write.
            index = await self._resolve_index(control)
            programmer = await self._bus()
            await self._load_image_rel_mem(
                control, index, await programmer.read_relative_base(index)
            )
            return
        if isinstance(control, LdCtrlWriteProp):
            await self._write_prop(control)
            return
        if isinstance(control, LdCtrlLoadImageProp):
            await self._load_image_prop(control)
            return
        if isinstance(control, LdCtrlCompareProp):
            await self._polled_compare(control, lambda: self._compare_prop(control))
            return
        if isinstance(control, LdCtrlInvokeFunctionProp):
            index = await self._resolve_index(control)
            programmer = await self._bus()
            await programmer.invoke_function_property(
                index, control.prop_id, control.inline_data or b""
            )
            return
        if isinstance(control, LdCtrlReadFunctionProp):
            index = await self._resolve_index(control)
            programmer = await self._bus()
            await programmer.read_function_property(index, control.prop_id)
            return
        if isinstance(control, LdCtrlAbsSegment):
            await self._abs_segment(control)
            return
        if isinstance(control, LdCtrlRelSegment):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index,
                load_state.data_relative_allocation(
                    control.size, mode=control.mode, fill=control.fill
                ),
                load_state.LoadState.LOADING,
            )
            self._register_fill(control, index)
            return
        if isinstance(control, LdCtrlTaskSegment):
            await self._task_segment(control)
            return
        if isinstance(control, LdCtrlTaskPtr):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index,
                load_state.task_pointer(
                    control.init_ptr, control.save_ptr, control.serial_ptr
                ),
                load_state.LoadState.LOADING,
            )
            return
        if isinstance(control, LdCtrlTaskCtrl1):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index,
                load_state.task_control_1(control.address, control.count),
                load_state.LoadState.LOADING,
            )
            return
        if isinstance(control, LdCtrlTaskCtrl2):
            index = await self._resolve_index(control)
            await self._emit_load_event(
                index,
                load_state.task_control_2(
                    control.callback, control.address, control.seg0, control.seg1
                ),
                load_state.LoadState.LOADING,
            )
            return
        if isinstance(control, LdCtrlClearLcfilterTable):
            # Clear the line-coupler filter table. With UseFunctionProp the Router object's
            # function property 56 does it; the filter table written next then needs only its
            # octets that are not zero (see _write_filter_table_runs). Without it, or when the
            # coupler does not clear, nothing is done here: the write that follows covers the
            # whole table, zero octets included. The filter-table bytes themselves must be
            # supplied in the image (see GroupCommunication.filter_table); otherwise the
            # following WriteRelMem/WriteMem fails with "no filter table".
            self._filter_table_cleared = (
                bool(control.use_function_prop) and await self._clear_filter_table()
            )
            return
        if isinstance(control, LdCtrlMerge):
            # A merge point inside a merged fragment that no module instance fills: fragments
            # are merged one level deep (a fragment may name its own merge id), the point left
            # over does nothing.
            return
        if isinstance(control, LdCtrlMapError):
            # Arm or reset tolerance of a specific error. The mapped value carries
            # the error flag in its top bit; mapping an error to a value with that
            # bit clear (0) turns the following access into a success, so the
            # bracketed access becomes optional. Mapping an error to itself removes
            # that mapping; a different error retains failure with the new code. The
            # bracketed access reports its rejection as a PropertyAccessRejected,
            # matched by both control filter and error identity in run().
            key = (control.ld_ctrl_filter, control.original_error)
            self._error_mappings.pop(key, None)
            if control.mapped_error != control.original_error:
                self._error_mappings[key] = control.mapped_error
            return
        if type(control).__name__ in _CLIENT_SIDE:
            return
        raise self._unsupported(control)

    async def _clear_filter_table(self) -> bool:
        """Clear the coupler's filter table with function property 56 of its Router object
        (data ``00 01``) and return whether it did. A coupler that does not (no answer, or a
        return code other than success) keeps its table, which the write that follows then
        covers whole."""
        # Outside: a new connection may find that this is not the project's device.
        programmer = await self._bus()
        try:
            index = await programmer.locate_object(_ROUTER_OBJECT_TYPE, 0)
            await programmer.invoke_function_property(
                index, _PID_FILTER_TABLE_CLEAR, bytes((0, 1))
            )
        except (DownloadError, ManagementConnectionError) as exc:
            logger.warning(
                "filter table not cleared, writing it whole [%s]: %s",
                self._target(),
                exc,
            )
            return False
        logger.debug("filter table cleared [%s]", self._target())
        return True

    def _direct_memory_verify(self, control: LdCtrlWriteMem) -> bool:
        """Whether this WriteMem is read back after the write.

        ``EnableVerifyOnWriteDirect`` gates inline writes only (ADM1 WriteDirect).
        Image-backed writes keep the control's own Verify attribute. The flag
        defaults to enabled, so a procedure that never sets it still verifies.
        """
        if control.inline_data is not None and not self._enable_verify_on_write_direct:
            return False
        return bool(control.verify)

    async def _write_mem(self, control: LdCtrlWriteMem) -> None:
        """Write a WriteMem control to memory.

        Inline data is written as it is; without it, the image (and captured) bytes within
        Size (see :meth:`_memory_write_runs`). A write in
        the user memory (``AddressSpace="User"``) takes the A_UserMemory services, one in a
        coupler's filter table (``AddressSpace="LcFilter"``) the services of
        :meth:`.DeviceProgrammer.write_filter_table`.
        """
        programmer = await self._memory_programmer(user=_user_memory(control))
        runs = self._memory_write_runs(control)
        if runs is None:
            raise ImageError(
                f"no image data for address range {control.address:#06x}.."
                f"{control.address + control.size:#06x}"
            )
        verify = self._direct_memory_verify(control)
        logger.debug(
            "write_mem image-backed: space=%s addr=%#06x size=%d runs=%d verify=%s",
            control.address_space.value,
            control.address,
            control.size,
            len(runs),
            verify,
        )
        if control.address_space is LdCtrlMemAddrSpace.LC_FILTER:
            # No optimistic write and no octets of only some bits: the table is written whole,
            # after a clear only its octets that are not zero.
            if self._filter_table_cleared:
                runs = _non_zero_runs(runs)
            with self._reporting_memory(programmer, runs) as run_done:
                for address, data in runs:
                    await programmer.write_filter_table(address, data, verify=verify)
                    run_done(len(data))
            return
        await self._write_memory_runs(
            programmer, runs, verify=verify, user=_user_memory(control)
        )

    async def _write_memory_runs(
        self,
        programmer: DeviceProgrammer,
        runs: list[tuple[int, bytes]],
        *,
        verify: bool,
        user: bool = False,
    ) -> None:
        """Write the runs of one WriteMem or segment allocation. A verified write compares
        the device first and writes only what differs (``EnableOptimisticWrite``, on unless
        the procedure turns it off), except where the device verifies its memory writes
        itself; once a run turns out mostly different, it and the runs after it are written
        whole. ``user``: the runs are in the user memory (A_UserMemory services), where the
        image keeps no octets of only some bits."""
        optimistic = (
            verify and self._enable_optimistic_write and not self._uses_auto_verify()
        )
        with self._reporting_memory(programmer, runs) as run_done:
            for address, data in runs:
                if not user:
                    data = await self._with_device_bits(programmer, address, data)
                if optimistic:
                    optimistic = await programmer.write_memory_optimistic(
                        address, data, user=user
                    )
                else:
                    await programmer.write_memory(
                        address, data, verify=verify, user=user
                    )
                run_done(len(data))

    async def _with_device_bits(
        self, programmer: DeviceProgrammer, address: int, data: bytes
    ) -> bytes:
        """``data`` for ``address`` with the octets the product data gives only some bits of
        (``DownloadImage.bit_masks``) merged into what the device holds: read first, its other
        bits kept."""
        masks = self.image.bit_masks
        inside = [a for a in range(address, address + len(data)) if a in masks]
        if not inside:
            return data
        start, end = inside[0], inside[-1] + 1
        held = await programmer.read_memory(start, end - start)
        return merge_device_bits(masks, address, data, start, held)

    def _planned_with(self, address: int, planned: bytes, current: bytes) -> bytes:
        """What the download writes at ``address`` on a device holding ``current`` there (see
        :meth:`_with_device_bits`)."""
        if not self.image.bit_masks:
            return planned
        return merge_device_bits(
            self.image.bit_masks, address, planned, address, current
        )

    async def _write_rel_mem(self, control: LdCtrlWriteRelMem) -> None:
        """Write a WriteRelMem control relative to the object's table base.

        The image mirrors a relative segment in its own relative address space
        (the segment sits at its relative base, e.g. ``0``); only the device write
        adds the table base read from the object at run time. So the image is
        looked up at ``control.offset`` and each run is written at ``base + run``.
        """
        index = await self._resolve_index(control)
        programmer = await self._bus()
        base = await programmer.read_relative_base(index)
        logger.debug(
            "write_rel_mem: obj-index=%d table-base=%#06x offset=%#06x size=%d",
            index,
            base,
            control.offset,
            control.size,
        )
        runs = self._memory_write_runs(control, index=index)
        if runs is None:
            # No segment of the image at that range and no inline data: nothing to write,
            # e.g. an application without parameter memory whose procedure still allocates
            # and writes a few octets of it (the allocation's fill stays).
            logger.info(
                "write_rel_mem: no image data for relative range %#06x..%#06x of object "
                "%d, nothing written",
                control.offset,
                control.offset + control.size,
                index,
            )
            return
        if (
            self._filter_table_cleared
            and target_object_type(control, self._object_types) == _ROUTER_OBJECT_TYPE
        ):
            # The Router object's memory is the filter table: once cleared, only its octets
            # that are not zero are written.
            runs = _non_zero_runs(runs)
        if runs:
            programmer = await self._memory_programmer()
        with self._reporting_memory(programmer, runs) as run_done:
            for run_offset, data in runs:
                await programmer.write_memory(
                    base + run_offset, data, verify=control.verify
                )
                run_done(len(data))

    async def _load_image_rel_mem(
        self, control: LdCtrlLoadImageRelMem, index: int, base: int
    ) -> None:
        """Read the relative memory of object ``index`` at ``base`` into the image."""
        programmer = await self._bus()
        self._capture_memory(
            index,
            control.offset,
            await programmer.read_memory(base + control.offset, control.size),
        )

    @contextlib.contextmanager
    def _reporting_memory(
        self, programmer: DeviceProgrammer, runs: Sequence[tuple[int, bytes]]
    ) -> Generator[Callable[[int], None]]:
        """Report the octets of ``runs`` written to ``memory_progress``, block by block.

        Yields the call that ends a run: a run written only in part (an optimistic write
        skips what the device holds) still counts whole.
        """
        report = self._memory_progress
        if report is None or not runs:
            yield lambda _length: None
            return
        total = sum(len(data) for _, data in runs)
        finished = 0
        current = 0
        reported = 0

        def tell(done: int) -> None:
            nonlocal reported
            if done != reported:
                reported = done
                report(done, total)

        def block_written(count: int) -> None:
            nonlocal current
            current += count
            tell(min(finished + current, total))

        def run_done(length: int) -> None:
            nonlocal finished, current
            finished += length
            current = 0
            tell(finished)

        report(0, total)
        programmer.memory_written = block_written
        try:
            yield run_done
        finally:
            programmer.memory_written = None

    def _uses_auto_verify(self) -> bool:
        """Whether the device is to verify memory writes itself (its verify mode, PID 14 bit
        2: it answers each write with what it stored): as ``EnableMemoryAutoVerify`` says,
        else where the mask offers it (its feature ``VerifyMode``) and the application does
        not ask for the read-back (``LegacyNoMemoryVerifyMode``). The feature decides, not the
        management model: the line couplers MV-0912 and MV-091A are managed like a BCU 1 but
        take the verify mode. A device that has no verify mode after all is read back (see
        :meth:`DeviceProgrammer.enable_memory_auto_verify`)."""
        if self._memory_auto_verify is not None:
            return self._memory_auto_verify
        program = getattr(self.application, "program", None)
        options = getattr(getattr(program, "static", None), "options", None)
        if options is not None and options.legacy_no_memory_verify_mode:
            return False
        resources = bundled_mask_resources(device_mask_version(self.application))
        return bool(
            resources is not None and resources.feature(MaskFeature.VERIFY_MODE)
        )

    async def _memory_programmer(self, *, user: bool = False) -> DeviceProgrammer:
        """The programmer for a memory write (``user``: in the user memory), with the verify
        mode on where the device is to use it.

        ETS leaves it off for a device that takes the extended memory services, as their
        response already confirms each write. The user memory has no such service, and a
        device that falls back to the standard ones gets it then (see
        ``DeviceProgrammer.verify_mode_after_fallback``)."""
        programmer = await self._bus()
        programmer.verify_mode_after_fallback = self._uses_auto_verify()
        if programmer.verify_mode_after_fallback and (
            user or not programmer.extended_memory
        ):
            await programmer.enable_memory_auto_verify()
        return programmer

    def _relative_runs(
        self,
        control: LdCtrlWriteRelMem,
        *,
        index: int | None = None,
        allow_missing: bool = False,
        settings_only: bool = False,
    ) -> list[tuple[int, bytes]] | None:
        """Return the relative ``(offset, data)`` runs a WriteRelMem writes; with
        ``settings_only`` without what only the product data says.

        Resolve indexed controls through the same mask mapping used by scoping.
        Known tables require their own image. Only other objects may use the flat
        parameter image at ``control.offset``.
        """
        object_type = target_object_type(control, self._object_types)
        if index is None:
            index = control.obj_idx
        if index is None:
            indices = sorted(
                i for i, t in self._object_types.items() if t == object_type
            )
            if 0 <= control.occurrence < len(indices):
                index = indices[control.occurrence]
        if (
            self.image.application_segments
            and object_type not in GROUP_COMMUNICATION_OBJECTS
            and object_type != _ROUTER_OBJECT_TYPE
        ):
            if index is None:
                raise ImageError(f"cannot resolve image object type {object_type}")
            from .image import DownloadImage

            memory = tuple(
                s.memory
                for s in self.image.application_segments
                if s.object_index == index
            )
            runs = DownloadImage(memory, ()).masked_writes(
                control.offset,
                control.size,
                include_initialized=self._writes_seed() and not settings_only,
                parameters=self._writes_parameters(),
                whole=self._writes_whole() and not settings_only,
            )
            return self._overlay_memory_capture(
                index, control.offset, control.size, runs
            )
        # A coupler's filter table (Router object type 6) is carried as its own image field.
        if object_type == _ROUTER_OBJECT_TYPE and self.image.filter_table is not None:
            return self._overlay_memory_capture(
                index,
                control.offset,
                control.size,
                [
                    (
                        control.offset,
                        self.image.filter_table[
                            control.offset : control.offset + control.size
                        ],
                    )
                ],
            )
        if object_type is not None:
            segment = self.image.relative_segment(object_type)
            if segment is not None:
                start, end = control.offset, control.offset + control.size
                runs = [
                    (max(offset, start), data[max(0, start - offset) : end - offset])
                    for offset, data in segment.masked_runs()
                    if offset < end and offset + len(data) > start
                ]
                return self._overlay_memory_capture(
                    index, control.offset, control.size, runs
                )
        if object_type == _ROUTER_OBJECT_TYPE and not allow_missing:
            captured = self._overlay_memory_capture(
                index, control.offset, control.size, None
            )
            if captured is not None:
                return captured
            # The filter table is computed for the line the coupler couples; a download
            # without it would leave the coupler's table as it was.
            raise ImageError(
                "no filter table for this coupler: a filter table is computed for a coupler "
                "at a coupler address (x.y.0)"
            )
        if object_type in GROUP_COMMUNICATION_OBJECTS:
            captured = self._overlay_memory_capture(
                index, control.offset, control.size, None
            )
            if captured is not None or allow_missing:
                return captured
            raise ImageError(f"missing table image for object type {object_type}")
        runs = self.image.masked_writes(
            control.offset,
            control.size,
            include_initialized=self._writes_seed(),
            partial=not self._writes_seed(),
            group_tables=self._writes_group_tables(
                include_initialized=self._writes_seed()
            ),
            parameters=self._writes_parameters(),
            whole=self._writes_whole(),
        )
        return self._overlay_memory_capture(index, control.offset, control.size, runs)

    async def _polled_compare(
        self,
        control: LdCtrlCompareBase,
        compare: Callable[[], Awaitable[None]],
        *,
        poll: bool = True,
    ) -> None:
        """Run ``compare`` as ``control`` says: ``Invert`` passes on a mismatch; with a
        ``TimeOut`` (seconds) a failed compare is read again every ``RetryInterval``
        milliseconds until it passes or the time is up, e.g. a device that finishes a step
        of its own before the procedure goes on. A preview (``poll`` false) reads once."""
        started = time.monotonic()
        while True:
            try:
                await compare()
            except CompareMismatch as mismatch:
                if control.invert:
                    return
                failure: CompareMismatch = mismatch
            else:
                if not control.invert:
                    return
                failure = CompareMismatch(
                    f"inverted compare failed: {type(control).__name__} read the value "
                    "it must differ from"
                )
            timeout = (control.time_out or 0) * 1000
            if not poll or not timeout or (time.monotonic() - started) * 1000 > timeout:
                raise failure
            await asyncio.sleep((control.retry_interval or 0) / 1000)

    async def _compare_mem(
        self,
        address: int,
        expected: bytes | None,
        mask: bytes | None = None,
        *,
        user: bool = False,
    ) -> None:
        """Read memory and compare it against expected data (mask-aware, like _compare_prop);
        ``None``: there is nothing to compare. ``user``: in the user memory."""
        if expected is None:
            logger.info(
                "download: %s compares memory %#06x without data to compare; not checked",
                self._target(),
                address,
            )
            return
        programmer = await self._bus()
        read_back = await programmer.read_memory(address, len(expected), user=user)
        matched = _bytes_match(read_back, expected, mask, len(expected))
        logger.debug(
            "compare_mem: user=%s addr=%#06x len=%d masked=%s -> %s",
            user,
            address,
            len(expected),
            mask is not None,
            "match" if matched else "MISMATCH",
        )
        if not matched:
            raise CompareMismatch(
                f"{'user ' if user else ''}memory compare failed at {address:#06x}: "
                f"expected {expected.hex()} read {read_back.hex()}"
            )

    def _property_write_plan(
        self, index: int, control: LdCtrlWriteProp
    ) -> tuple[bytes, bytes | None]:
        """The data ``control`` writes and the bits of it to write, ``None`` for all of it.

        Image elements are laid over inline data. Every
        download, a full one too, writes only the bits the inline data, captured elements and
        parameters cover, and the device keeps the rest. A download of the group
        communication alone writes nothing of a property the parameters set, its inline data
        neither (the inline data is the base the parameters are laid over): the device keeps
        its parameters.
        """
        if not self._writes_parameters() and self._parameter_property(index, control):
            size = 2 * control.count if control.start_element == 0 else control.count
            return bytes(size), bytes(size)
        if control.start_element == 0:
            # Element 0 of an array property is its number of valid elements, 2 octets; writing
            # 0 clears the array.
            return (control.inline_data or b"").ljust(2 * control.count, b"\x00")[
                : 2 * control.count
            ], None
        object_type = (
            control.obj_type
            if control.obj_idx is None and control.obj_type is not None
            else self._object_types.get(index)
        )
        if control.prop_id == 13 and object_type in (3, 4):
            if control.start_element != 1 or control.count != 1:
                raise ImageError("application identity requires element 1, count 1")
            # The second program's object (type 4) holds that program's id.
            if object_type == 4 and self.application2 is not None:
                return _application_id(self.application2), None
            return _application_id(self.application), None
        width = self._property_widths.get(
            (index, control.prop_id), STANDARD_WRITE_WIDTHS.get(control.prop_id)
        )
        if width is None:
            raise ImageError(
                f"missing element width for object {self._object_label(index)} property {control.prop_id}"
            )
        size = control.count * width
        if (
            control.count <= 0
            or width <= 0
            or control.start_element < 0
            or control.start_element + control.count > 0x1000
        ):
            raise ImageError("invalid property element range")
        if control.prop_id == PID_TABLE_REFERENCE:
            raise UnsupportedProcedureError(
                "PID7 is a read-only runtime table reference"
            )
        data, covered = self._property_image_data(
            index, object_type, control, width, size
        )
        inline = control.inline_data or b""
        if len(inline) >= size:
            # Inline data that fills the write is the property's data where nothing in the
            # image covers it, and the whole property is written. Shorter inline data is not
            # used.
            data = bytearray(
                (byte & ~bits) | (image & bits)
                for byte, image, bits in zip(inline[:size], data, covered, strict=True)
            )
            covered = bytearray(b"\xff" * size)
        if control.prop_id != _PID_MCB_TABLE:
            data, covered = self._leave_factory_property(
                index, object_type, control, width, data, covered
            )
        if control.prop_id == _PID_MCB_TABLE:
            # The MCB takes its bytes from the inline data or a capture, as they are (no size,
            # access or CRC is computed); without either it is not written.
            size = control.count * _MCB_ENTRY_SIZE
            data, covered = data[:size], covered[:size]
            if len(data) != size:
                raise ImageError("incomplete MCB entry")
        if all(bits == 0xFF for bits in covered):
            return bytes(data), None
        return bytes(data), bytes(covered)

    def _fixed_property(self, index: int, control: LdCtrlWriteProp) -> bool:
        """Whether ``control`` writes the procedure's own fixed value: inline data filling the
        write, of which no parameter and no captured element covers a bit (see
        :attr:`PropertyDiff.fixed`). The number of elements (element 0), the application's
        identity, the MCB and the IP settings of the KNXnet/IP parameter object (the project's,
        e.g. the additional individual addresses and the friendly name) are not settings of
        that kind."""
        object_type = (
            control.obj_type
            if control.obj_idx is None and control.obj_type is not None
            else self._object_types.get(index)
        )
        if (
            not control.inline_data
            or control.start_element <= 0
            or control.count <= 0
            or control.prop_id == _PID_MCB_TABLE
            or (control.prop_id == 13 and object_type in (3, 4))
            or (
                object_type == IP_PARAMETER_OBJECT
                and control.prop_id in IP_PROPERTY_WIDTHS
            )
        ):
            return False
        width = self._property_widths.get(
            (index, control.prop_id), STANDARD_WRITE_WIDTHS.get(control.prop_id)
        )
        if not width or len(control.inline_data) < control.count * width:
            return False
        _, covered = self._property_image_data(
            index, object_type, control, width, control.count * width
        )
        return not any(covered)

    def _property_image_data(
        self,
        index: int,
        object_type: int | None,
        control: LdCtrlWriteProp,
        width: int,
        size: int,
    ) -> tuple[bytearray, bytearray]:
        """The data the image holds for the elements ``control`` writes, and the bits of it
        something covers (captured elements, parameters)."""
        start = (control.start_element - 1) * width
        # The property's base: what the device leaves the factory with, else zeros. The
        # parameters' bits are laid over it; bytes no parameter writes keep it.
        base = self._factory_property(index, object_type, control)
        data = bytearray((base or b"")[start : start + size].ljust(size, b"\x00"))
        covered = bytearray(size)
        for n in range(control.count):
            captured = self._property_captures.get(
                (index, control.prop_id, control.start_element + n)
            )
            if captured is not None:
                if len(captured) != width:
                    raise ImageError("captured property element width mismatch")
                data[n * width : (n + 1) * width] = captured
                covered[n * width : (n + 1) * width] = b"\xff" * width
        # A download of the group communication alone writes no parameter: nothing of the
        # image's parameters covers the property then.
        for prop in self.image.properties if self._writes_parameters() else ():
            if prop.property_id == control.prop_id and self._image_property_applies(
                prop, index, control
            ):
                overlay = prop.data[start : start + size]
                mask = (
                    prop.mask[start : start + size]
                    if prop.mask is not None
                    else b"\xff" * len(overlay)
                )
                for i, (value, bits) in enumerate(zip(overlay, mask, strict=False)):
                    data[i] = (data[i] & ~bits) | (value & bits)
                cover = (
                    prop.covered[start : start + size]
                    if prop.covered is not None
                    else b"\xff" * len(overlay)
                )
                for i, bits in enumerate(cover):
                    covered[i] |= bits
                break
        tables = self.image.property_tables
        if tables is not None and self._property_tables():
            self._lay_table(tables, (object_type, control.prop_id), control, width)(
                data, covered
            )
        return data, covered

    def _property_tables(self) -> bool:
        """Whether the device holds its group communication tables as properties."""
        if (
            getattr(getattr(self.application, "program", None), "mask_version", None)
            is None
        ):
            return False
        return property_group_tables(device_mask_version(self.application))

    def _lay_table(
        self,
        tables: PropertyTables,
        target: tuple[int | None, int],
        control: LdCtrlWriteProp,
        width: int,
    ) -> Callable[[bytearray, bytearray], None]:
        """How the table ``control`` writes (object type, PID) is laid over the data the image
        holds for it: the group addresses and the links replace it; the group objects' flags
        go into octet 1 of each element, and a download with parameters also writes the octets
        no parameter covers (as zeros), one without them leaves them to the device."""
        start = (control.start_element - 1) * width

        def replace_all(table: bytes) -> Callable[[bytearray, bytearray], None]:
            def apply(data: bytearray, covered: bytearray) -> None:
                data[:] = table[start : start + len(data)].ljust(len(data), b"\x00")
                covered[:] = b"\xff" * len(covered)

            return apply

        if target == ADDRESS_TABLE:
            if width != 2:
                raise ImageError(
                    f"group address table elements of {width} octets are not supported"
                )
            return replace_all(tables.address_data)
        if target == ASSOCIATION_TABLE:
            return replace_all(tables.association_data(width))
        if target == GROUP_OBJECT_TABLE:
            parameters = self.scope in (
                DownloadScope.FULL,
                DownloadScope.APPLICATION,
                DownloadScope.PARAMETERS,
                DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
            )

            def objects(data: bytearray, covered: bytearray) -> None:
                covered[:] = (b"\xff" if parameters else b"\x00") * len(covered)
                tables.lay_object_flags(data, covered, control.start_element)

            return objects
        return lambda data, covered: None

    def _factory_property(
        self,
        index: int,
        object_type: int | None,
        control: LdCtrlWriteProp,
    ) -> bytes | None:
        """The factory contents of the property ``control`` writes (from element 1), if the
        product has a factory image holding it."""
        factory = self.image.factory_image
        if factory is None:
            return None
        resources = bundled_mask_resources(device_mask_version(self.application))
        first_app_object = (
            resources.feature(MaskFeature.FIRST_APP_OBJECT_IDX)
            if resources is not None
            else None
        )
        return factory.property_data(
            index,
            object_type,
            control.occurrence,
            control.prop_id,
            first_app_object,
        )

    async def _register_factory(self, erase_code: int) -> None:
        """After a Master Reset with ``erase_code``, take the device to hold its factory image
        where that code resets it, if it shows the product's factory stamp (or the product has
        none). Writes of what the factory image already holds are then left out."""
        factory = self.image.factory_image
        if factory is None:
            return
        kinds = {
            kind for kind, codes in _FACTORY_ERASE_CODES.items() if erase_code in codes
        }
        if not kinds or kinds <= self._factory_registered:
            return
        if factory.stamp is not None and not await self._stamp_matches(factory.stamp):
            logger.warning(
                "download: %s does not show its factory stamp after the Master Reset with "
                "erase code %d; the factory contents are written too",
                self._target(),
                erase_code,
            )
            return
        self._factory_registered |= kinds
        logger.info(
            "download: %s holds its factory image (%s) after the Master Reset with erase "
            "code %d; writes of it are left out",
            self._target(),
            ", ".join(sorted(kinds)),
            erase_code,
        )

    async def _stamp_matches(self, stamp: FactoryStamp) -> bool:
        """Whether the device shows ``stamp``: its property values, or the CRCs in the memory
        control blocks of its objects."""
        programmer = await self._bus()
        try:
            for prop in stamp.properties:
                index = await self._stamp_object(prop)
                if index is None:
                    return False
                width = await programmer.read_property_element_size(
                    index, prop.property_id
                )
                offset = prop.address & 0xFFFFFF
                if width <= 0 or len(prop.data) % width or offset % width:
                    return False
                value = await programmer.read_property(
                    index,
                    prop.property_id,
                    count=len(prop.data) // width,
                    start_index=offset // width + 1,
                )
                if value != prop.data:
                    return False
            for obj in stamp.objects:
                if not obj.segments:
                    continue
                blocks = await programmer.read_property(
                    obj.object_index,
                    _PID_MCB_TABLE,
                    count=len(obj.segments),
                    start_index=1,
                )
                if len(blocks) != _MCB_ENTRY_SIZE * len(obj.segments):
                    return False
                for n, (counts, crc) in enumerate(obj.segments):
                    block = blocks[n * _MCB_ENTRY_SIZE : (n + 1) * _MCB_ENTRY_SIZE]
                    if (not block[4] & 1) != counts or (
                        counts and int.from_bytes(block[6:8], "big") != crc
                    ):
                        return False
        except (PropertyAccessRejected, VerificationError) as error:
            logger.info(
                "download: factory stamp of %s not readable: %s", self._target(), error
            )
            return False
        return True

    async def _stamp_object(self, prop: PropertyStamp) -> int | None:
        """The index of the object a stamped property belongs to."""
        if prop.location is FactoryLocation.PROPERTY:
            return prop.object_ref
        if prop.location is FactoryLocation.APP_PROPERTY:
            resources = bundled_mask_resources(device_mask_version(self.application))
            first = (
                resources.feature(MaskFeature.FIRST_APP_OBJECT_IDX)
                if resources is not None
                else None
            )
            return None if first is None else first + prop.object_ref
        if prop.location is FactoryLocation.PROPERTY_BY_TYPE:
            programmer = await self._bus()
            return await programmer.locate_object(prop.object_ref, prop.address >> 24)
        return None

    def _factory_gap(self) -> int:
        """From which length a run of factory contents inside a write is left out."""
        apdu = self._session_apdu_length(self._fallback_count)
        return max(1, min(_FACTORY_MIN_GAP, apdu - 7))

    def _leave_factory_property(
        self,
        index: int,
        object_type: int | None,
        control: LdCtrlWriteProp,
        width: int,
        data: bytearray,
        covered: bytearray,
    ) -> tuple[bytearray, bytearray]:
        """``data`` and the bits of it to write once a Master Reset left the factory image in
        place: nothing where every covered byte already holds it, otherwise the property in one
        piece, partly covered bytes and short gaps completed from the factory contents."""
        if _FACTORY_OTHER not in self._factory_registered:
            return data, covered
        base = self._factory_property(index, object_type, control)
        start = (control.start_element - 1) * width
        size = len(data)
        if base is None or len(base) < start + size:
            return data, covered
        factory = base[start : start + size]
        if all(
            not bits or byte == held
            for byte, held, bits in zip(data, factory, covered, strict=True)
        ):
            logger.info(
                "download: object %s property %d of %s holds its factory contents; "
                "not written",
                self._object_label(index),
                control.prop_id,
                self._target(),
            )
            return data, bytearray(size)
        data, covered = bytearray(data), bytearray(covered)
        for i, bits in enumerate(covered):
            if bits and bits != 0xFF:
                data[i] = (data[i] & bits) | (factory[i] & ~bits & 0xFF)
                covered[i] = 0xFF
        if width > 1:
            # Whole elements: an element partly written gets the rest from the factory.
            for element in range(0, size, width):
                part = range(element, min(element + width, size))
                if any(covered[i] for i in part):
                    for i in part:
                        if not covered[i]:
                            data[i], covered[i] = factory[i], 0xFF
            return data, covered
        gap, i = self._factory_gap(), 0
        while i < size:
            if covered[i]:
                i += 1
                continue
            end = i
            while end < size and not covered[end]:
                end += 1
            # A short gap before more written bytes is filled; a long or trailing one is not.
            if end < size and end - i < gap:
                data[i:end] = factory[i:end]
                covered[i:end] = b"\xff" * (end - i)
            i = end
        return data, covered

    def _leave_factory_memory(
        self,
        control: LdCtrlWriteMem | LdCtrlWriteRelMem,
        index: int | None,
        runs: list[tuple[int, bytes]] | None,
    ) -> list[tuple[int, bytes]] | None:
        """``runs`` without the runs that only write what a Master Reset left in place."""
        if not runs or not self._factory_registered:
            return runs
        references = self._factory_memory(control, index)
        if not references:
            return runs
        result = _leave_held_runs(runs, references, self._factory_gap())
        if _shortened(result, runs):
            logger.info(
                "download: %s holds part of %s's memory as it left the factory; "
                "those bytes are not written",
                self._target(),
                type(control).__name__,
            )
        return result

    def _register_fill(self, control: LdCtrlRelSegment, index: int) -> None:
        """Remember the fill of a relative segment ``control`` allocates for object ``index``
        with mode 1, where the image holds the object's memory: the device holds the fill in
        the whole segment, so the writes there leave out runs of it."""
        if control.mode != 1:
            return
        if not any(s.object_index == index for s in self.image.application_segments):
            object_type = self._object_types.get(index)
            if object_type is None or self.image.relative_segment(object_type) is None:
                return
        self._fill_registered[index] = (control.size, control.fill)

    def _leave_fill_memory(
        self,
        control: LdCtrlWriteRelMem,
        index: int,
        runs: list[tuple[int, bytes]] | None,
    ) -> list[tuple[int, bytes]] | None:
        """``runs`` (relative to object ``index``'s memory) without the runs of the fill the
        allocation of the object's segment left there (see :meth:`_register_fill`): the fill
        at the start and the end of the segment, and runs of it inside that are at least as
        long as a write of its own costs (shorter gaps are written with the rest)."""
        registered = self._fill_registered.get(index)
        if not runs or registered is None:
            return runs
        size, fill = registered
        result = _leave_held_runs(
            runs, [(0, bytes([fill]) * size)], self._factory_gap()
        )
        if _shortened(result, runs):
            logger.info(
                "download: %s holds the fill %#04x of object %s's memory after the "
                "allocation; those bytes of %s are not written",
                self._target(),
                fill,
                self._object_label(index),
                type(control).__name__,
            )
        return result

    def _factory_memory(
        self, control: LdCtrlWriteMem | LdCtrlWriteRelMem, index: int | None
    ) -> list[tuple[int, bytes]]:
        """The registered factory contents a memory write covers, as ``(address, data)`` in the
        write's own addresses (relative to the object's table for a WriteRelMem)."""
        factory = self.image.factory_image
        if factory is None:
            return []
        relative = isinstance(control, LdCtrlWriteRelMem)
        location = (
            FactoryLocation.USER_MEMORY
            if not relative and _user_memory(control)
            else FactoryLocation.MEMORY
        )
        found: list[tuple[int, bytes]] = []
        for segment in factory.segments:
            if segment.data is None:
                continue
            if relative:
                if index is None or not self._factory_relative_hit(segment, index):
                    continue
            elif segment.location is not location:
                continue
            kind = (
                _FACTORY_TABLE
                if self._factory_group_object_table(segment)
                else _FACTORY_OTHER
            )
            if kind in self._factory_registered:
                found.append((segment.offset, segment.data))
        return found

    def _factory_relative_hit(self, segment: FactorySegment, index: int) -> bool:
        """Whether a relative factory segment belongs to the object at ``index``."""
        if segment.location is FactoryLocation.RELATIVE_MEMORY:
            return segment.object_ref == index
        if segment.location is FactoryLocation.RELATIVE_MEMORY_BY_TYPE:
            object_type = self._object_types.get(index)
            if object_type != segment.object_ref:
                return False
            same_type = sorted(
                i for i, t in self._object_types.items() if t == object_type
            )
            return same_type.index(index) == segment.occurrence
        return False

    def _factory_group_object_table(self, segment: FactorySegment) -> bool:
        """Whether a factory segment is the group object table: at the mask's location of it,
        or at the application's table address in memory."""
        resources = bundled_mask_resources(device_mask_version(self.application))
        location = (
            resources.location(ResourceName.GROUP_OBJECT_TABLE) if resources else None
        )
        if (
            location is not None
            and location.address_space is ResourceAddrSpace.RELATIVE_MEMORY
            and segment.location is FactoryLocation.RELATIVE_MEMORY
        ):
            return (
                segment.object_ref == location.interface_object_ref
                and segment.property_id == location.property_id
                and segment.address == (location.start_address or 0)
            )
        if segment.location is not FactoryLocation.MEMORY:
            return False
        if (
            location is not None
            and location.address_space is ResourceAddrSpace.STANDARD_MEMORY
            and segment.address == location.start_address
        ):
            return True
        return segment.address == self._group_object_table_address()

    def _group_object_table_address(self) -> int | None:
        """The memory address of the application's group object table, if it has one."""
        static = getattr(self.application.program, "static", None)
        table = getattr(static, "com_object_table", None)
        code = getattr(static, "code", None)
        if table is None or table.code_segment is None or code is None:
            return None
        for segment in code.absolute_segment:
            if segment.id == table.code_segment and segment.address is not None:
                return segment.address + (table.offset or 0)
        return None

    def _parameter_property(self, index: int, control: LdCtrlWriteProp) -> bool:
        """Whether the image's parameters set the property ``control`` writes (a group
        communication table's property is the table's, not a parameter's)."""
        object_type = (
            control.obj_type
            if control.obj_idx is None and control.obj_type is not None
            else self._object_types.get(index)
        )
        if object_type in GROUP_COMMUNICATION_OBJECTS:
            return False
        return any(
            prop.property_id == control.prop_id
            and self._image_property_applies(prop, index, control)
            for prop in self.image.properties
        )

    def _parameter_place(
        self, index: int, control: LdCtrlWriteProp
    ) -> tuple[tuple[int | None, int | None, int, int], int] | None:
        """Where the parameters have the value ``control`` writes (see
        :attr:`PropertyDiff.parameter_place`): the image's property it takes the octets of (see
        :meth:`_property_image_data`)."""
        if control.start_element <= 0 or not self._writes_parameters():
            return None
        width = self._property_widths.get(
            (index, control.prop_id), STANDARD_WRITE_WIDTHS.get(control.prop_id)
        )
        if width is None:
            return None
        for prop in self.image.properties:
            if prop.property_id == control.prop_id and self._image_property_applies(
                prop, index, control
            ):
                return (
                    prop.object_index,
                    prop.object_type,
                    prop.property_id,
                    prop.occurrence,
                ), (control.start_element - 1) * width
        return None

    def _image_property_applies(
        self,
        prop: PropertyValue,
        index: int,
        control: LdCtrlWriteProp | LdCtrlCompareProp | LdCtrlLoadImageProp,
    ) -> bool:
        """Whether an image property belongs to the object ``control`` addresses at ``index``.

        A property of an object addressed by type matches the same occurrence of that type; an
        object whose type is not known is not excluded.
        """
        if prop.object_index is not None:
            return prop.object_index == index
        if prop.occurrence != control.occurrence:
            return False
        if prop.object_type is None:
            return True
        object_type = (
            control.obj_type
            if control.obj_idx is None and control.obj_type is not None
            else self._object_types.get(index)
        )
        return object_type is None or object_type == prop.object_type

    def captured_property(self, object_type: int, property_id: int) -> bytes | None:
        """The first element a LoadImageProp captured from ``property_id`` of an object of
        ``object_type``, or ``None``."""
        for (index, pid, element), data in self._property_captures.items():
            if (
                pid == property_id
                and element == 1
                and self._index_types.get(index) == object_type
            ):
                return data
        return None

    async def _object_index(self, index: int) -> int:
        """The device's object index for ``index``, locating an extended target."""
        target = self._extended_targets.get(index)
        if target is None:
            return index
        programmer = await self._bus()
        return await programmer.locate_object(target[0], target[1] - 1)

    def _preview_wrote_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bool:
        """Whether the preflight left a write into ``size`` bytes at ``address`` (of the user
        memory with ``user``) out before, so a compare there is not checked (see
        :meth:`preflight`)."""
        end = address + size
        if not any(
            space == user and start < end and address < stop
            for space, start, stop in self._preview_memory
        ):
            return False
        logger.info(
            "preflight: %s compares %smemory %#06x..%#06x after a write the preview left "
            "out; not checked",
            self._target(),
            "user " if user else "",
            address,
            end,
        )
        return True

    def _expects_a_change(self, index: int, control: LdCtrlCompareProp) -> bool:
        """Whether a compare expects other data of a property than an earlier compare of the
        preview did: the device cannot hold both at once, so the procedure changes it in
        between (a Hager TR131N reports another hardware type after a write to object 9),
        which a preview cannot see. Inverted compares (data the device must not hold) are
        never in conflict."""
        if control.invert:
            return False
        key = (index, control.prop_id, control.start_element, control.count)
        expected = (control.inline_data, control.mask, control.range)
        first = self._preview_compares.setdefault(key, expected)
        return first != expected

    def _object_label(self, index: int) -> str:
        """``index`` as messages show it: object type and instance for a key of the extended
        property services (see :meth:`_resolve_index`), otherwise the object index."""
        target = self._extended_targets.get(index) or extended_object(index)
        if target is None:
            return str(index)
        return f"type {target[0]} instance {target[1]}"

    def _property_width(self, index: int, property_id: int) -> int | None:
        return self._property_widths.get(
            (index, property_id), STANDARD_WRITE_WIDTHS.get(property_id)
        )

    async def _extended_fits(self, index: int, property_id: int) -> bool:
        """Whether ``index`` is an extended target whose elements fit an extended frame;
        otherwise the standard services are used with the located object index."""
        if index not in self._extended_targets:
            return False
        width = self._property_width(index, property_id)
        programmer = await self._bus()
        return programmer.fits_extended_property(width or 0)

    async def _read_property(
        self,
        index: int,
        control: LdCtrlCompareProp | LdCtrlLoadImageProp,
        *,
        required: bool = True,
    ) -> bytes:
        """Read every element, splitting a range that would not fit one APDU; without
        ``required`` a part the device answers with no elements ends the read with what came.

        A device answers an oversized property read with zero elements. The
        Weinzierl application captures seven 8-octet MCB entries in one control;
        at an APDU of 55 that response is 61 octets and the device rejects it.
        """
        programmer = await self._bus()
        if index in self._extended_targets:
            await self._ensure_property_width(index, control)
        elif self.shortened and control.count > 1:
            # Without the width of its elements the range is not split.
            with contextlib.suppress(DownloadError, ManagementConnectionTimeout):
                await self._ensure_property_width(index, control)
        width = self._property_width(index, control.prop_id) or 0
        extended = await self._extended_fits(index, control.prop_id)
        per_frame = (
            (
                programmer.extended_property_chunk_size(width)
                if extended
                else programmer.property_chunk_size(width)
            )
            if width
            else control.count
        )
        parts: list[bytes] = []
        remaining = control.count
        start = control.start_element
        while remaining:
            frame = min(per_frame, remaining)
            part = await self._read_property_frame(
                programmer,
                index,
                control,
                count=frame,
                start_index=start,
                extended=extended,
                required=required,
            )
            if not part:
                break
            parts.append(part)
            remaining -= frame
            start += frame
        return b"".join(parts)

    async def _read_property_frame(
        self,
        programmer: DeviceProgrammer,
        index: int,
        control: LdCtrlCompareProp | LdCtrlLoadImageProp,
        *,
        count: int,
        start_index: int,
        extended: bool,
        required: bool = True,
    ) -> bytes:
        if extended:
            object_type, instance = self._extended_targets[index]
            return await programmer.read_property_ext(
                object_type,
                instance,
                control.prop_id,
                count=count,
                start_index=start_index,
                require_nonzero=required,
            )
        return await programmer.read_property(
            await self._object_index(index),
            control.prop_id,
            count=count,
            start_index=start_index,
            require_nonzero=required,
        )

    async def _ensure_property_width(
        self,
        index: int,
        control: LdCtrlWriteProp | LdCtrlCompareProp | LdCtrlLoadImageProp,
    ) -> None:
        key = (index, control.prop_id)
        if key in self._property_widths:
            return
        if (
            control.obj_idx is None
            and control.obj_type == SECURITY_OBJECT
            and control.prop_id in SECURITY_PROPERTY_WIDTHS
        ):
            # Before the standard widths: PID 56 is the Tool Key here, not the maximum APDU length.
            self._property_widths[key] = SECURITY_PROPERTY_WIDTHS[control.prop_id]
            return
        if control.prop_id in STANDARD_WRITE_WIDTHS:
            return
        if self._property_tables() and isinstance(control, LdCtrlWriteProp):
            object_type = (
                control.obj_type
                if control.obj_idx is None and control.obj_type is not None
                else self._object_types.get(index)
            )
            # The group object table's properties have one property type each.
            known = {
                GROUP_OBJECT_TABLE: GROUP_OBJECT_ELEMENT_SIZE,
                GROUP_OBJECT_REFERENCES: GROUP_OBJECT_REFERENCE_SIZE,
            }.get((object_type, control.prop_id))  # type: ignore[arg-type]
            if known is not None:
                self._property_widths[key] = known
                return
        if (
            control.obj_idx is None
            and control.obj_type == IP_PARAMETER_OBJECT
            and control.prop_id in IP_PROPERTY_WIDTHS
        ):
            self._property_widths[key] = IP_PROPERTY_WIDTHS[control.prop_id]
            return
        for prop in self.image.properties:
            if (
                prop.property_id == control.prop_id
                and self._image_property_applies(prop, index, control)
                and prop.element_size is not None
            ):
                self._property_widths[key] = prop.element_size
                return
        programmer = await self._bus()
        target = self._extended_targets.get(index)
        if target is not None and programmer.max_apdu_length > DEFAULT_MAX_APDU_LENGTH:
            self._property_widths[
                key
            ] = await programmer.read_property_ext_element_size(
                target[0], target[1], control.prop_id
            )
            return
        self._property_widths[key] = await programmer.read_property_element_size(
            await self._object_index(index), control.prop_id
        )

    async def _write_prop(self, control: LdCtrlWriteProp) -> None:
        """Write addressed image elements and verify each property response."""
        index = await self._resolve_index(control, extended=True)
        if _writes_no_elements(control):
            logger.info(
                "download: %s writes no element of object %s property %d; not written",
                self._target(),
                self._object_label(index),
                control.prop_id,
            )
            return
        await self._ensure_property_width(index, control)
        data, covered = self._property_write_plan(index, control)
        if covered is not None:
            if not any(covered):
                logger.info(
                    "download: no parameter of %s covers object %s property %d; not written",
                    self._target(),
                    self._object_label(index),
                    control.prop_id,
                )
                return
            current = await self._read_property_elements(
                index, control.prop_id, control.count, control.start_element, data
            )
            data = _keep_uncovered(current, data, covered)
        programmer = await self._bus()
        tool_key = (
            control.obj_idx is None
            and control.obj_type == SECURITY_OBJECT
            and control.prop_id == PID_TOOL_KEY
        )
        if tool_key and not await self._announce_tool_key(data):
            return
        if await self._extended_fits(index, control.prop_id):
            object_type, instance = self._extended_targets[index]
            await programmer.write_property_ext(
                object_type,
                instance,
                control.prop_id,
                data,
                count=control.count,
                start_index=control.start_element,
                verify=control.verify,
            )
        else:
            await programmer.write_property(
                await self._object_index(index),
                control.prop_id,
                data,
                count=control.count,
                start_index=control.start_element,
                # The Tool Key is write-only: its response carries no elements (3/5/1 6.3.10).
                verify=control.verify and not tool_key,
            )
        if tool_key:
            self._check_tool_key_taken(data)

    def _check_tool_key_taken(self, key: bytes) -> None:
        """The device secures its answer to the write with the key it uses from then on (3/5/1
        6.3.10.4). Only its answer with the new one shows that it gave up the one before."""
        if getattr(self._manager, "active_key", None) != key:
            raise ToolKeyNotTaken(
                "The device did not take its new Tool Key. It still uses the one before."
            )
        self.tool_key_loaded = True

    async def _announce_tool_key(self, key: bytes) -> bool:
        """Prepare the secured connection for a Tool Key write; ``False`` when the device already
        uses ``key``, so there is nothing to write."""
        if getattr(self._manager, "active_key", None) == key:
            logger.info("download: %s already uses its Tool Key", self._target())
            self.tool_key_loaded = True
            return False
        change = getattr(self._manager, "change_tool_key", None)
        if change is None:
            raise DownloadError(
                "the Tool Key can only be written over a secured connection"
            )
        await self._initialize_sequence_number()
        change(key)
        self.tool_key_sent = True
        logger.info("download: writing the Tool Key of %s", self._target())
        return True

    async def _initialize_sequence_number(self) -> None:
        """On the initial secure configuration (the device does not use its Tool Key yet), set a
        Sequence Number Sending below the current timestamp to it, and warn about one close to
        its end (3/5/3 1.5.4.1)."""
        from .data_secure import sequence_number_timestamp

        current = getattr(self._manager, "device_sequence_number", None)
        if not isinstance(current, int):
            return
        if current > SEQUENCE_NUMBER_WARNING:
            logger.warning(
                "download: the Sequence Number of %s is close to its end (%#014x)",
                self._target(),
                current,
            )
        now = sequence_number_timestamp()
        if current >= now:
            return
        logger.info("download: initialising the Sequence Number of %s", self._target())
        await self._write_prop(sequence_number_control(now))

    async def _load_image_prop(self, control: LdCtrlLoadImageProp) -> None:
        """Capture property elements for subsequent image-backed comparisons.

        Capture the wire bytes without converting their width or byte order.
        Repeated captures fill only missing elements. Allocation and writes must not replace this
        baseline: the par procedure uses it to detect a moved table reference.
        """
        index = await self._resolve_index(control, extended=True)
        mcb = control.prop_id == _PID_MCB_TABLE
        data = await self._read_property(index, control, required=not mcb)
        if mcb and len(data) < control.count * _MCB_ENTRY_SIZE:
            # The device keeps the MCB itself: after a download it can hold fewer entries than
            # the procedure wrote (one for the whole segment), and answers entries it does not
            # hold with no elements. Only the entries it answers with are captured.
            logger.info(
                "property capture: %s object=%s pid=%d: %d of %d element(s) held",
                self._diagnostic_context(),
                self._object_label(index),
                control.prop_id,
                len(data) // _MCB_ENTRY_SIZE,
                control.count,
            )
            if len(data) < _MCB_ENTRY_SIZE:
                return
            control = replace(control, count=len(data) // _MCB_ENTRY_SIZE)
            data = data[: control.count * _MCB_ENTRY_SIZE]
        logger.debug(
            "property capture: %s object=%s pid=%d count=%d start-index=%d "
            "octets=%d data=%s",
            self._diagnostic_context(),
            self._object_label(index),
            control.prop_id,
            control.count,
            control.start_element,
            len(data),
            data_text(control.prop_id, data),
        )
        if not data or len(data) % control.count:
            raise UnexpectedAnswer(
                f"property capture for object {self._object_label(index)} property {control.prop_id}: "
                f"received {len(data)} octet(s) for {control.count} element(s)"
            )
        width = len(data) // control.count
        if (
            control.prop_id == PID_TABLE_REFERENCE
            and control.start_element > 0
            and width not in (2, 4)
        ):
            raise UnexpectedAnswer(
                f"invalid table reference capture for object {self._object_label(index)}: "
                f"expected 2 or 4 octets per element, received {width}"
            )
        for offset in range(control.count):
            key = (index, control.prop_id, control.start_element + offset)
            element = data[offset * width : (offset + 1) * width]
            previous = self._property_captures.get(key)
            if previous is not None and len(previous) != width:
                raise VerificationError(
                    f"property capture width changed for object {self._object_label(index)} "
                    f"property {control.prop_id} element {key[2]}"
                )
            self._property_captures.setdefault(key, element)
            self.property_reads[key] = element

    def _property_compare_data(
        self, index: int, control: LdCtrlCompareProp
    ) -> tuple[bytes, int | None, str]:
        """Overlay runtime and supplied image bytes onto the inline placeholder.

        Supplied image bytes take precedence over captured bytes, except for
        PID_TABLE_REFERENCE, whose value is allocated by the device. PropertyValue
        images begin at element one; element zero is a separate count resource.
        The returned width is authoritative only when an element was captured.
        """
        expected = bytearray(control.inline_data or b"")
        captured = [
            self._property_captures.get((index, control.prop_id, element))
            for element in range(
                control.start_element, control.start_element + control.count
            )
        ]
        widths = {len(data) for data in captured if data is not None}
        if len(widths) > 1:
            raise VerificationError(
                f"inconsistent captured element widths for object {self._object_label(index)} "
                f"property {control.prop_id}"
            )
        captured_width = next(iter(widths), None)
        width = captured_width or (
            len(expected) // control.count if control.count else 0
        )
        sources = ["inline"]
        if captured_width is not None:
            expected.extend(b"\x00" * max(0, width * control.count - len(expected)))
            for offset, data in enumerate(captured):
                if data is not None:
                    expected[offset * width : (offset + 1) * width] = data
            sources.append("captured")
        if (
            control.start_element > 0
            and width
            and control.prop_id != PID_TABLE_REFERENCE
        ):
            for prop in self.image.properties:
                if prop.property_id == control.prop_id and self._image_property_applies(
                    prop, index, control
                ):
                    start = (control.start_element - 1) * width
                    data = prop.data[
                        start : start + min(len(expected), width * control.count)
                    ]
                    # The image's bytes count where a parameter covers them; elsewhere the
                    # inline data stays (e.g. a parameter in the last octets of the hardware
                    # type).
                    covered = (
                        prop.covered[start : start + len(data)]
                        if prop.covered is not None
                        else b"\xff" * len(data)
                    )
                    if any(covered):
                        for i, (value, bits) in enumerate(
                            zip(data, covered, strict=False)
                        ):
                            expected[i] = (expected[i] & ~bits & 0xFF) | (value & bits)
                        sources.append("image")
                    break
        return bytes(expected), captured_width, "+".join(sources)

    def _memory_compare_data(
        self, control: LdCtrlCompareMem | LdCtrlCompareRelMem, index: int | None = None
    ) -> bytes | None:
        """The data ``control`` compares: its inline data, whatever the image has at the address
        (only a property compare takes the image's bits over its inline data). So the start
        octet a procedure writes last (BCU 2 RunError at 010Dh: FF) is compared with the
        procedure's, also where the product's data has another one. Octets past the inline
        data are the image's. Without inline data the image's own data, as far as the image
        goes from the address; ``None`` when it has none there (nothing to compare)."""
        if isinstance(control, LdCtrlCompareRelMem):
            address = control.offset
            runs = self._relative_runs(
                LdCtrlWriteRelMem(
                    obj_idx=control.obj_idx,
                    obj_type=control.obj_type,
                    occurrence=control.occurrence,
                    offset=address,
                    size=control.size,
                    verify=False,
                ),
                index=index,
                allow_missing=True,
            )
        else:
            address = control.address
            runs = self._memory_runs(address, control.size, control.address_space)
        values: dict[int, int] = {}
        for start, data in runs or []:
            values.update({start + n: value for n, value in enumerate(data)})
        values.update(
            {
                address + n: value
                for n, value in enumerate((control.inline_data or b"")[: control.size])
            }
        )
        # Typed bytes, but a control without the attribute carries None.
        inline = cast("bytes | None", control.inline_data)
        if inline is None:
            size = 0
            while size < control.size and address + size in values:
                size += 1
            return bytes(values[address + n] for n in range(size)) or None
        if any(address + n not in values for n in range(control.size)):
            raise ImageError("incomplete memory comparison image")
        return bytes(values[address + n] for n in range(control.size))

    async def _compare_prop(
        self, control: LdCtrlCompareProp, *, literal: bool = False
    ) -> None:
        """Read a property and compare it against expected data.

        PID_TABLE_REFERENCE is a runtime descriptor: compare it only against a
        preceding LoadImageProp capture, never a static inline/image value.

        The compare is mask driven when the control carries a ``mask`` (only the
        marked bits of each octet have to match, e.g. the application-number bytes
        of the application id while manufacturer and version are ignored). The
        device's property length is authoritative: a procedure often carries the
        property's maximum element size padded with trailing zeros while the device
        reports only its actual length, so only the overlapping prefix is compared - but only when
        the octets past the response are genuinely padding (zero, or excluded by the mask). A
        response that cuts off octets the compare was meant to check is a failure, not a shorter
        property: otherwise a truncated reply would pass this gate on a prefix.
        """
        index = await self._resolve_index(control, extended=True)
        if control.range is not None:
            await self._compare_prop_range(index, control, control.range)
            return
        from_image = (
            control if literal else await self._compare_from_image(index, control)
        )
        if from_image is None:
            return
        control = from_image
        expected, captured_width, source = (
            (control.inline_data, None, "literal")
            if literal
            else self._property_compare_data(index, control)
        )
        read_back = await self._read_property(index, control)
        logger.debug(
            "property compare: %s object=%s pid=%d count=%d start-index=%d "
            "source=%s captured-element-width=%s inline=%s expected=%s read=%s mask=%s",
            self._diagnostic_context(),
            self._object_label(index),
            control.prop_id,
            control.count,
            control.start_element,
            source,
            captured_width,
            data_text(control.prop_id, control.inline_data or b""),
            data_text(control.prop_id, expected),
            data_text(control.prop_id, read_back),
            control.mask.hex() if control.mask is not None else "none",
        )
        # A device that returns no data (absent property / rejected read) must
        # not pass the compare vacuously - the overlapping-prefix rule below
        # would otherwise match against an empty prefix.
        if not read_back:
            raise UnexpectedAnswer(
                f"property compare for object {self._object_label(index)} property {control.prop_id} "
                "read no data from the device"
            )
        if (
            captured_width is not None
            and len(read_back) != captured_width * control.count
        ):
            raise UnexpectedAnswer(
                f"property compare for object {self._object_label(index)} property {control.prop_id}: "
                f"device returned {len(read_back)} octet(s), captured range requires "
                f"{captured_width * control.count}; expected "
                f"{data_text(control.prop_id, expected)} "
                f"read {data_text(control.prop_id, read_back)}"
            )

        if control.prop_id == PID_TABLE_REFERENCE and control.start_element > 0:
            if not control.count or len(read_back) not in (
                2 * control.count,
                4 * control.count,
            ):
                raise UnexpectedAnswer(
                    f"invalid table reference for object {self._object_label(index)}: "
                    f"expected 2 or 4 octets per element, received {len(read_back)} "
                    f"for {control.count} element(s)"
                )
            # The MV-07B0 ap1 capture reads 00003804 from object 4 PID7
            # despite the application's 00000000 placeholder. Only a prior
            # runtime capture provides a baseline (e.g. par detects relocation).
            if captured_width is None:
                logger.debug(
                    "runtime table reference: %s object=%s pid=%d data=%s; "
                    "no captured baseline, skipping static compare",
                    self._diagnostic_context(),
                    self._object_label(index),
                    control.prop_id,
                    read_back.hex(),
                )
                return
        mask = control.mask
        if control.start_element > 0 and captured_width is None:
            # The compare checks ``count`` elements of the property's element size (declared, or
            # as the device describes the property): inline data past them is not compared (a
            # hardware type compare carrying 9 octets for the 6-octet PID 78).
            await self._ensure_property_width(index, control)
            width = self._property_width(index, control.prop_id)
            if width:
                expected = expected[: width * control.count]
                if mask is not None:
                    mask = mask[: width * control.count]
        if mask is not None and len(mask) < len(expected):
            # An omitted mask suffix checks every bit; only the supplied prefix
            # limits the comparison.
            mask += b"\xff" * (len(expected) - len(mask))
        # Shortening the compare to the overlap is only safe when the octets the response does not
        # cover carry nothing the compare was meant to check - i.e. the procedure's own trailing
        # padding, or octets the mask excludes anyway. Otherwise a truncated response would satisfy
        # the gate on a prefix: a device answering one octet of a five octet application id would
        # pass the very check that exists to stop us programming the wrong device.
        uncovered = _significant_octets(expected, mask, start=len(read_back))
        if uncovered:
            raise UnexpectedAnswer(
                f"property compare for object {self._object_label(index)} property {control.prop_id}: "
                f"device returned {len(read_back)} octet(s) but {len(expected)} were expected "
                f"and {uncovered} octet(s) beyond the response still carry data to check. "
                f"Expected {data_text(control.prop_id, expected)}, "
                f"read {data_text(control.prop_id, read_back)}"
            )
        length = min(len(read_back), len(expected))
        matched = _bytes_match(read_back, expected, mask, length)
        logger.debug(
            "property compare result: %s object=%s pid=%d -> %s",
            self._diagnostic_context(),
            self._object_label(index),
            control.prop_id,
            "match" if matched else "MISMATCH",
        )
        if not matched:
            raise CompareMismatch(
                f"property compare failed for object {self._object_label(index)} property "
                f"{control.prop_id}: expected {data_text(control.prop_id, expected)} "
                f"read {data_text(control.prop_id, read_back)}",
                object_index=index,
                property_id=control.prop_id,
                expected=expected,
                read=read_back,
                mask=mask,
                object_label=self._object_label(index),
            )

    async def _compare_from_image(
        self, index: int, control: LdCtrlCompareProp
    ) -> LdCtrlCompareProp | None:
        """``control`` as it compares when its inline data is shorter than its elements and
        the image holds the property: the image's data, as far as the image goes, and only
        the bits a parameter covers (``None``: none, nothing to compare). A compare without
        inline data, image or captured value has nothing to compare either. Otherwise
        ``control`` itself."""
        prop = next(
            (
                p
                for p in self.image.properties
                if p.property_id == control.prop_id
                and self._image_property_applies(p, index, control)
            ),
            None,
        )
        captured = any(
            (index, control.prop_id, element) in self._property_captures
            for element in range(
                control.start_element, control.start_element + control.count
            )
        )
        # Typed bytes, but a control without the attribute carries None.
        inline = cast("bytes | None", control.inline_data)
        if inline is None and prop is None and not captured:
            logger.info(
                "download: %s compares object %s property %d without data to compare; "
                "not checked",
                self._target(),
                self._object_label(index),
                control.prop_id,
            )
            return None
        if control.start_element == 0 or control.prop_id == PID_TABLE_REFERENCE:
            return control
        if prop is None:
            return control
        await self._ensure_property_width(index, control)
        width = self._property_width(index, control.prop_id)
        if not width or len(control.inline_data or b"") >= width * control.count:
            return control
        start = (control.start_element - 1) * width
        count = min(control.count, (len(prop.data) - start) // width)
        data = prop.data[start : start + count * width]
        covered = (
            prop.covered[start : start + len(data)]
            if prop.covered is not None
            else b"\xff" * len(data)
        )
        bits = (control.mask or b"").ljust(len(data), b"\xff")
        mask = bytes(c & m for c, m in zip(covered, bits, strict=False))
        if count <= 0 or not any(mask):
            logger.info(
                "download: %s compares object %s property %d without data to compare; "
                "not checked",
                self._target(),
                self._object_label(index),
                control.prop_id,
            )
            return None
        return replace(control, inline_data=data, count=count, mask=mask)

    async def _compare_prop_range(
        self, index: int, control: LdCtrlCompareProp, value_range: str
    ) -> None:
        """Read a property and check that its value lies in ``value_range`` (e.g. a minimum
        firmware version, ``[2216203124736,]``)."""
        read_back = await self._read_property(index, control)
        if not read_back:
            raise UnexpectedAnswer(
                f"property compare for object {self._object_label(index)} property {control.prop_id} "
                "read no data from the device"
            )
        matched = _value_in_range(value_range, read_back, control.mask)
        logger.debug(
            "property range compare: %s object=%s pid=%d range=%s read=%s -> %s",
            self._diagnostic_context(),
            self._object_label(index),
            control.prop_id,
            value_range,
            data_text(control.prop_id, read_back),
            "match" if matched else "MISMATCH",
        )
        if not matched:
            raise CompareMismatch(
                f"property compare failed for object {self._object_label(index)} property "
                f"{control.prop_id}: read {data_text(control.prop_id, read_back)} is outside {value_range}",
                object_index=index,
                property_id=control.prop_id,
                read=read_back,
                mask=control.mask,
                object_label=self._object_label(index),
            )

    async def _abs_segment(self, control: LdCtrlAbsSegment) -> None:
        """Allocate an absolute segment, then write the image data for its range.

        A procedure may carry no explicit memory-write controls (property based
        System B products): the download image is written into the segments the
        procedure allocates. So after allocating the segment we write the image
        slice that covers it - the segment address and size match an image
        segment exactly. Segments the image does not cover are only allocated.
        """
        segment_type = load_state.SegmentType(control.seg_type)
        index = await self._resolve_index(control)
        address, size = self._segment_placement(control)
        if self._skips_code_only_segment(control, index, address, size):
            logger.info(
                "skipping code-only segment without checksum: %s address=%#06x size=%d",
                self._diagnostic_context(),
                address,
                size,
            )
            return
        event = load_state.alloc_absolute_segment(
            segment_type,
            address,
            size,
            access_attributes=control.access,
            memory_type=control.mem_type,
            memory_attributes=control.seg_flags,
        )
        await self._emit_load_event(
            index,
            event,
            load_state.LoadState.LOADING,
        )
        # Per the KNX Load Controls (KNX Standard v3.0.0, 2/3/1) an AbsSegment
        # allocation is followed by a verified memory write of the segment data -
        # but only the bytes the image actually produced (its mask). Bytes the
        # encoder did not write stay at their current device value.
        # A memory-mapped mask (BIM M112) reallocates that range on almost every
        # load, so flush the full seed there even outside a full/application
        # download (a partial download allocates only group communication tables;
        # it writes a loaded program's segments, see scoped_controls). Other masks
        # keep the scope-based default (see :meth:`_memory_runs`), or a parameter
        # download would cost as much bus time as a full one on a large
        # application. A device that
        # has the application loaded keeps its seed (see :meth:`_writes_seed`).
        runs = (
            self._memory_runs(
                address, size, include_initialized=self._writes_seed(segment=True)
            )
            if self._writes_segment_data(control)
            else []
        )
        if runs:
            programmer = await self._memory_programmer()
            await self._write_memory_runs(programmer, runs, verify=True)

    def _skips_code_only_segment(
        self, control: LdCtrlAbsSegment, index: int, address: int, size: int
    ) -> bool:
        """Whether a download leaves the segment ``control`` allocates as the device holds it.

        A checksum-less segment of a memory-mapped LSM whose image holds only the code seed
        has no parameter bytes, and is not allocated (the Merten 5701 segment at 0x5100 is
        25856 bytes, and the device does not ACK that record). The seed stays as it already is
        on the device. A checksummed segment still allocates, so the code seed is written into
        the range the device checks. The download and its preview decide alike."""
        return bool(
            self._memory_lsm(index) is not None
            and self._enable_segment_write
            and not ((control.seg_flags or 0) & 0x80)
            and self._memory_runs(address, size, include_initialized=False) == []
            and self._memory_runs(address, size, include_initialized=True, whole=False)
        )

    def _writes_segment_data(self, control: LdCtrlAbsSegment) -> bool:
        """Whether the image data of an allocated segment is written: only into EEPROM (memory
        type 3); a RAM segment (1, 2) or one of another type is only allocated."""
        return (
            self._enable_segment_write
            and (control.mem_type or 0) & _EEPROM_MEMORY == _EEPROM_MEMORY
        )

    def _task_program(self, control: LdCtrlTaskSegment) -> Application:
        """The program whose id and PEI type a task segment carries: with a second program,
        that one for the task segment on the object of its id, or, when the procedure has
        none there, on LSM 4 (where product data converted from older data loads it); the
        application otherwise."""
        second = self.application2
        lsm = control.lsm_idx
        if second is None or lsm is None:
            return self.application
        resources = bundled_mask_resources(device_mask_version(self.application))
        location = resources.location(ResourceName.PEIPROG_ID) if resources else None
        own = (
            location.interface_object_ref
            if location is not None
            and location.address_space is ResourceAddrSpace.SYSTEM_PROPERTY
            else None
        )
        if own is not None and lsm == own:
            return second
        controls = (
            self._full_controls if self._full_controls is not None else self._controls
        )
        on_own = own is not None and any(
            isinstance(other, LdCtrlTaskSegment) and other.lsm_idx == own
            for other in controls
        )
        return second if lsm == SECOND_PROGRAM_LSM and not on_own else self.application

    async def _task_segment(self, control: LdCtrlTaskSegment) -> None:
        """Allocate the task segment via a load event."""
        index = await self._resolve_index(control)
        mapped = self._memory_lsm(index)
        # MV-0701 has no PEI LoadStatus; ETS skips this AllocAbsTask (LSM 5
        # would otherwise remap the group-object table at 0x4400).
        if mapped is not None and mapped[1] is None:
            return
        program = self._task_program(control)
        application_id = _application_id(program)
        static = getattr(self.application.program, "static", None)
        options = getattr(static, "options", None) if static is not None else None
        # Only applications that ask for it (LegacyPatchManufacturerIdInTaskSegment)
        # replace the manufacturer with 0x0002. BIM M112 product procedures such as
        # the Berker 8014 keep their own id; ETS writes 0006 E052 12 there.
        patch = (
            options is not None and options.legacy_patch_manufacturer_id_in_task_segment
        )
        if patch:
            application_id = (0x0002).to_bytes(2, "big") + application_id[2:]
        event = load_state.alloc_task_segment(
            self._task_address(control),
            program.program.pei_type,
            application_id,
        )
        await self._emit_load_event(
            index,
            event,
            load_state.LoadState.LOADING,
        )

    async def _preflight_control(
        self,
        control: object,
        segments: list[SegmentDiff],
        properties: list[PropertyDiff],
    ) -> None:
        """Read-only preview of a single control (see :meth:`preflight`).

        Controls with a write effect are previewed by reading current bytes and
        recording a diff. Property-image captures and compare gates still run.
        Load state events, restart, delays and other read-back controls have no
        write to preview and are ignored.
        """
        if isinstance(control, (FinalPropertyRead, DeviceRoutine)):
            return
        if isinstance(control, PropertyAlternatives):
            await self._execute(control)
            return
        if isinstance(control, ConditionalWrite):
            for comparison in control.conditions:
                try:
                    await self._compare_prop(comparison, literal=True)
                except CompareMismatch:
                    return
            await self._preflight_control(control.write, segments, properties)
            return
        if isinstance(control, ConditionalRead):
            for comparison in control.conditions:
                try:
                    await self._compare_prop(comparison, literal=True)
                except CompareMismatch:
                    return
            await self._preflight_control(control.read, segments, properties)
            return
        if isinstance(control, LdCtrlConnect):
            await self._bus()
            return
        if isinstance(control, LdCtrlSetControlVariable):
            await self._execute(control)
            return
        if isinstance(control, LdCtrlMapError):
            await self._execute(control)
            return
        if isinstance(control, LdCtrlDeclarePropDesc):
            await self._execute(control)
            return
        if isinstance(control, LdCtrlDisconnect):
            await self._close()
            return
        if isinstance(control, LdCtrlMasterReset):
            # No reset in a preview: whether the device shows its factory stamp now decides
            # which writes the download would leave out.
            await self._register_factory(control.erase_code)
            return
        if isinstance(control, LdCtrlWriteMem):
            runs = self._memory_write_runs(control)
            if runs is None:
                raise ImageError(
                    f"no image data for address range {control.address:#06x}"
                )
            user = _user_memory(control)
            step = (
                control.inline_data is not None
                and (user, control.address, control.size) in self._memory_steps
            )
            if control.address_space is LdCtrlMemAddrSpace.LC_FILTER:
                # Not in ``_preview_memory``: that keeps standard and user memory addresses,
                # and no later control reads the filter table.
                programmer = await self._bus()
                for address, planned in runs:
                    segments.append(
                        SegmentDiff(
                            address=address,
                            current=await programmer.read_filter_table(
                                address, len(planned)
                            ),
                            planned=bytes(planned),
                            configuration=True,
                            filter_table=True,
                        )
                    )
                return
            for address, planned in runs:
                await self._diff_memory(
                    address, planned, segments, procedure_step=step, user=user
                )
                self._preview_memory.append((user, address, address + len(planned)))
            return
        if isinstance(control, LdCtrlWriteRelMem):
            index = await self._resolve_index(control)
            base = await self._preview_base(index)
            await self._diff_masked_rel(base, control, segments, index=index)
            if base is not None:
                start = base + control.offset
                self._preview_memory.append((False, start, start + control.size))
            return
        if isinstance(control, LdCtrlAbsSegment):
            # An allocation whose range the image covers is an image backed write;
            # preview only the bytes the image actually writes (its mask). A range the
            # image does NOT cover (a RAM/system segment) is allocated and left unwritten
            # by _abs_segment, so it is a clean allocate-only preview here too, not an error.
            if self._writes_segment_data(control):
                address, size = self._segment_placement(control)
                index = await self._resolve_index(control)
                if self._skips_code_only_segment(control, index, address, size):
                    # The download leaves it as the device holds it (see _abs_segment).
                    return
                await self._diff_masked(
                    address,
                    size,
                    segments,
                    missing_ok=True,
                    include_initialized=self._writes_seed(segment=True),
                )
                self._preview_memory.append((False, address, address + size))
            return
        if isinstance(control, LdCtrlWriteProp):
            index = await self._resolve_index(control, extended=True)
            if _writes_no_elements(control):
                return
            await self._ensure_property_width(index, control)
            planned, covered = self._property_write_plan(index, control)
            if covered is not None and not any(covered):
                return
            await self._diff_property(
                index,
                control.prop_id,
                control.count,
                control.start_element,
                planned,
                properties,
                covered=covered,
                # The MCB is the device's own record of the segments loaded: it computes their
                # CRCs and may merge their entries, so it never holds what the writes plan.
                procedure_step=_property_key(control) in self._procedure_steps
                or control.prop_id == _PID_MCB_TABLE,
                fixed=self._fixed_property(index, control),
                parameter_place=self._parameter_place(index, control),
            )
            self._preview_properties.add((index, control.prop_id))
            return
        if isinstance(control, LdCtrlCompareMem):
            user = _user_memory(control)
            if self._preview_wrote_memory(control.address, control.size, user=user):
                return
            await self._polled_compare(
                control,
                lambda: self._compare_mem(
                    control.address,
                    self._memory_compare_data(control),
                    control.mask,
                    user=user,
                ),
                poll=False,
            )
            return
        if isinstance(control, LdCtrlCompareRelMem):
            index = await self._resolve_index(control)
            base = await self._preview_base(index)
            if base is None:
                logger.info(
                    "preflight: %s compares memory of object %s the download allocates "
                    "first; not checked",
                    self._target(),
                    self._object_label(index),
                )
                return
            if self._preview_wrote_memory(base + control.offset, control.size):
                return
            await self._polled_compare(
                control,
                lambda: self._compare_mem(
                    base + control.offset,
                    self._memory_compare_data(control, index),
                    control.mask,
                ),
                poll=False,
            )
            return
        if isinstance(control, LdCtrlCompareProp):
            index = await self._resolve_index(control, extended=True)
            if (index, control.prop_id) in self._preview_properties:
                logger.info(
                    "preflight: %s compares object %s property %d after a write the "
                    "preview left out; not checked",
                    self._target(),
                    self._object_label(index),
                    control.prop_id,
                )
                return
            if self._expects_a_change(index, control):
                logger.info(
                    "preflight: %s compares object %s property %d with other data than "
                    "before, a change the procedure causes; not checked",
                    self._target(),
                    self._object_label(index),
                    control.prop_id,
                )
                return
            await self._polled_compare(
                control, lambda: self._compare_prop(control), poll=False
            )
            return
        if isinstance(control, LdCtrlLoadImageProp):
            await self._load_image_prop(control)
            return
        if isinstance(control, LdCtrlLoadImageMem):
            await self._execute(control)
            return
        if isinstance(control, LdCtrlRelSegment):
            # Nothing is allocated, but the writes after it are previewed as the download
            # makes them: without the runs of the fill, except for settings (see
            # :meth:`_diff_masked_rel`).
            if control.mode == 1:
                self._register_fill(control, await self._resolve_index(control))
            return
        if isinstance(control, LdCtrlLoadImageRelMem):
            index = await self._resolve_index(control)
            base = await self._preview_base(index)
            # Without a segment there is nothing loaded to read.
            if base is not None:
                await self._load_image_rel_mem(control, index, base)
            return
        if isinstance(control, LdCtrlInvokeFunctionProp):
            # Not called, as a call can change the device, and the object is named as the
            # procedure has it: looking for its index would only cost telegrams.
            by_index = control.obj_idx is not None
            call = FunctionCall(
                control.prop_id,
                object_index=control.obj_idx,
                object_type=None if by_index else control.obj_type,
                occurrence=0 if by_index else control.occurrence,
            )
            self._preview_calls[call] = None
            return
        # Anything left is either a control with no write to preview (fine) or a
        # step this engine does not implement. Do not fail the read-only preview,
        # but log the gap so a bug report shows the preview was incomplete.
        name = type(control).__name__
        if name not in gaps.PREFLIGHT_NO_WRITE:
            logger.warning(
                "preflight cannot preview %s [%s]: %s",
                name,
                self._target(),
                gaps.describe_missing(name),
            )

    async def _note_device_written(
        self,
        programmer: DeviceProgrammer,
        address: int,
        current: bytes,
        planned: bytes,
        *,
        user: bool = False,
    ) -> None:
        """Flag changed bytes the device rewrites itself at runtime.

        A changed byte whose device value differs again on a second read is written
        by the firmware, not a real configuration difference. Only the bytes that
        differ from ``planned`` are re-read, so an in-sync device costs no extra I/O.
        A byte of the user memory (``user``) is flagged by its :func:`memory_key`.
        """
        changed = [
            i
            for i in range(min(len(current), len(planned)))
            if current[i] != planned[i]
        ]
        if not changed:
            return
        spans = _merge_spans(
            [(i, i + 1) for i in changed],
            programmer.read_chunk_size(address, len(current), user=user),
        )
        if not user and any(
            programmer.reads_extended(address + start, end - start)
            != programmer.reads_extended(address, len(current))
            for start, end in spans
        ):
            # The run is read again with the service that read it.
            spans = [(0, len(current))]
        pending = iter(changed)
        for start, end in spans:
            again = await programmer.read_memory(
                address + start, end - start, user=user
            )
            for i in pending:
                if i - start < len(again) and again[i - start] != current[i]:
                    self._device_written.add(memory_key(address + i, user=user))
                if i + 1 >= end:
                    break

    async def _diff_memory(
        self,
        address: int,
        planned: bytes,
        segments: list[SegmentDiff],
        *,
        procedure_step: bool = False,
        user: bool = False,
    ) -> None:
        """Read current memory at ``address`` (of the user memory with ``user``) and record a
        diff against ``planned``; ``procedure_step`` marks it as a step of the procedure (see
        :attr:`SegmentDiff.procedure_step`)."""
        programmer = await self._bus()
        current = await programmer.read_memory(address, len(planned), user=user)
        if user:
            # The user memory has no group tables, octets of only some bits or corrected
            # octets: those are kept by standard memory address.
            await self._note_device_written(
                programmer, address, current, bytes(planned), user=True
            )
            segments.append(
                SegmentDiff(
                    address=address,
                    current=current,
                    planned=bytes(planned),
                    procedure_step=procedure_step,
                    user_memory=True,
                )
            )
            return
        planned = self._planned_with(address, bytes(planned), current)
        await self._note_device_written(programmer, address, current, bytes(planned))
        segments.append(
            SegmentDiff(
                address=address,
                current=current,
                planned=bytes(planned),
                procedure_step=procedure_step,
                table_bytes=self._table_bytes(address, len(planned)),
                unused_object_flags=self._unused_object_flags(
                    address, current, bytes(planned)
                ),
                corrected_bytes=self._corrected_bytes(address, len(planned)),
            )
        )

    def _unused_object_flags(
        self, address: int, current: bytes, planned: bytes
    ) -> frozenset[int]:
        """The offsets of the group objects' flag bytes in ``planned`` (written at
        ``address``) whose communication bit is off there and in ``current``, as the device
        holds them: objects not in use either way."""
        flags = self.image.group_object_flag_memory
        if not flags:
            return frozenset()
        return frozenset(
            i
            for i in range(min(len(current), len(planned)))
            if address + i in flags
            and not (current[i] | planned[i]) & COMMUNICATION_FLAG
        )

    def _corrected_bytes(self, address: int, size: int) -> frozenset[int]:
        """The offsets of ``[address, address + size)`` a full and a partial download write
        differently (``MemorySegment.partial_octets``): after either one, the other changes
        them."""
        corrected = {
            segment.address + offset
            for segment in self.image.segments
            for offset, _value in segment.partial_octets
        }
        return frozenset(i for i in range(size) if address + i in corrected)

    def _table_bytes(self, address: int, size: int) -> frozenset[int]:
        """The offsets of ``[address, address + size)`` in a group communication table at an
        absolute address."""
        if not self.image.group_table_memory:
            return frozenset()
        return frozenset(
            i for i in range(size) if self.image.in_group_tables(address + i)
        )

    async def _diff_masked(
        self,
        address: int,
        size: int,
        segments: list[SegmentDiff],
        *,
        missing_ok: bool = False,
        include_initialized: bool | None = None,
    ) -> None:
        """Diff each masked write run the image would apply within ``[address, size)``.

        ``masked_writes`` returns ``None`` when no segment covers the range at all (the programming
        data is missing) and an empty list when a segment covers it but writes nothing there. Those
        mean opposite things, so they must not be collapsed: :meth:`_write_mem` raises ``ImageError``
        on ``None``, and a preflight that quietly recorded nothing would report a clean, no-change
        preview for a download that cannot run.

        ``missing_ok`` mirrors the caller's write path: an ``LdCtrlWriteMem`` write raises on missing
        data, but an ``LdCtrlAbsSegment`` allocation only writes the image slice *if there is one*
        (:meth:`_abs_segment` uses ``if runs:``) - a RAM/system segment the image never fills is
        allocated and left unwritten, not an error. So the AbsSegment diff passes ``missing_ok=True``
        and a ``None`` there is a clean, allocate-only preview, exactly as the download behaves.
        """
        runs = self._memory_runs(address, size, include_initialized=include_initialized)
        if runs is None:
            if missing_ok:
                return
            raise ImageError(
                f"no image data for address range {address:#06x}..{address + size:#06x}"
            )
        if not runs:
            return
        programmer = await self._bus()
        for run_address, planned in runs:
            current = await programmer.read_memory(run_address, len(planned))
            planned = self._planned_with(run_address, bytes(planned), current)
            await self._note_device_written(
                programmer, run_address, current, bytes(planned)
            )
            segments.append(
                SegmentDiff(
                    address=run_address,
                    current=current,
                    planned=bytes(planned),
                    table_bytes=self._table_bytes(run_address, len(planned)),
                    unused_object_flags=self._unused_object_flags(
                        run_address, current, bytes(planned)
                    ),
                    corrected_bytes=self._corrected_bytes(run_address, len(planned)),
                )
            )

    async def _preview_base(self, index: int) -> int | None:
        """The base of object ``index``'s memory segment as the device holds it now, ``None``
        when it holds none (see :meth:`DeviceProgrammer.read_table_reference`): the download
        allocates the segment before it writes there."""
        programmer = await self._bus()
        try:
            return await programmer.read_table_reference(index)
        except SegmentNotAllocated as error:
            logger.info(
                "preflight: %s %s; compared with an empty segment",
                self._target(),
                error,
            )
            return None

    async def _diff_masked_rel(
        self,
        base: int | None,
        control: LdCtrlWriteRelMem,
        segments: list[SegmentDiff],
        *,
        index: int,
    ) -> None:
        """Diff a relative segment: image at ``offset``, device at ``base + run``.

        Mirrors :meth:`_write_rel_mem` - the image holds the segment in its own
        relative address space, and the device address adds the run-time table base.
        A range without image data writes nothing there, so it has nothing to compare
        here either.

        The download allocates the segment anew, so the device's current one may be
        smaller than the planned data: it is read as far as the device answers. A device
        without a segment there (``base`` ``None``) holds nothing of it: each run is
        compared with no octets, at its relative address.

        A setting the allocation's fill already holds is written by no run, but the device has
        its earlier value until the download allocates the segment: it is compared too.
        """
        runs = self._memory_write_runs(control, index=index)
        if index in self._fill_registered and control.inline_data is None:
            settings = self._relative_runs(control, index=index, settings_only=True)
            if settings:
                # Without references this only joins the runs.
                runs = _leave_held_runs([*(runs or []), *settings], [], 1)
        if not runs:
            return
        programmer = await self._bus()
        object_type = target_object_type(control, self._object_types)
        table = object_type in GROUP_COMMUNICATION_OBJECTS
        for run_offset, planned in runs:
            if base is None:
                address, current = run_offset, b""
            else:
                address = base + run_offset
                current = await programmer.read_memory_until_refused(
                    address, len(planned)
                )
                await self._note_device_written(
                    programmer, address, current, bytes(planned)
                )
            segments.append(
                SegmentDiff(
                    address=address,
                    current=current,
                    planned=bytes(planned),
                    table_bytes=frozenset(range(len(planned)))
                    if table
                    else frozenset(),
                    relative_address=(index, run_offset),
                    object_type=object_type,
                )
            )

    async def _diff_property(
        self,
        object_index: int,
        property_id: int,
        count: int,
        start_element: int,
        planned: bytes,
        properties: list[PropertyDiff],
        *,
        covered: bytes | None = None,
        procedure_step: bool = False,
        fixed: bool = False,
        parameter_place: tuple[tuple[int | None, int | None, int, int], int]
        | None = None,
    ) -> None:
        """Read the current property value and record a diff against ``planned``, of which
        only the ``covered`` bits are written (``None``: all); ``procedure_step`` marks it as a
        step of the procedure (see :attr:`PropertyDiff.procedure_step`), ``fixed`` as the
        procedure's own fixed value (:attr:`PropertyDiff.fixed`), ``parameter_place`` is where
        the parameters have it (:attr:`PropertyDiff.parameter_place`)."""
        current = await self._read_property_elements(
            object_index, property_id, count, start_element, planned
        )
        if covered is not None:
            planned = _keep_uncovered(current, planned, covered)
        target = (
            self._extended_targets.get(object_index)
            if await self._extended_fits(object_index, property_id)
            else None
        )
        device_index = (
            object_index
            if target is not None
            else await self._object_index(object_index)
        )
        # An object past the one-octet index is shown by its type too.
        target = target or extended_object(device_index)
        properties.append(
            PropertyDiff(
                object_index=device_index,
                property_id=property_id,
                current=current,
                planned=bytes(planned),
                object_type=target[0] if target is not None else None,
                procedure_step=procedure_step,
                fixed=fixed,
                parameter_place=parameter_place,
            )
        )

    async def _read_property_elements(
        self,
        object_index: int,
        property_id: int,
        count: int,
        start_element: int,
        planned: bytes,
    ) -> bytes:
        """The device's current value of the ``count`` elements from ``start_element`` that
        ``planned`` is written to, read in frames that fit one APDU."""
        programmer = await self._bus()
        width = len(planned) // count
        current = bytearray()
        target = (
            self._extended_targets.get(object_index)
            if await self._extended_fits(object_index, property_id)
            else None
        )
        per_frame = (
            programmer.extended_property_chunk_size(width)
            if target is not None
            else programmer.property_chunk_size(width)
        )
        device_index = (
            object_index
            if target is not None
            else await self._object_index(object_index)
        )
        for offset in range(0, count, per_frame):
            frame_count = min(per_frame, count - offset)
            current.extend(
                await programmer.read_property_ext(
                    target[0],
                    target[1],
                    property_id,
                    count=frame_count,
                    start_index=start_element + offset,
                )
                if target is not None
                else await programmer.read_property(
                    device_index,
                    property_id,
                    count=frame_count,
                    start_index=start_element + offset,
                )
            )
        return bytes(current)


# A property as a load control addresses it: object index, object type, occurrence, PID and
# start element.
_PropertyKey = tuple[int | None, int | None, int, int, int]


def _property_key(control: LdCtrlWriteProp) -> _PropertyKey:
    return (
        control.obj_idx,
        control.obj_type,
        control.occurrence,
        control.prop_id,
        control.start_element,
    )


def _procedure_steps(controls: Sequence[object]) -> set[_PropertyKey]:
    """The properties ``controls`` write more than once with different inline data: steps of
    the procedure (a download handshake such as ``01`` at the start and ``02`` before the
    restart), not a setting the device keeps. Parameters give every write of a property the
    same value, so only inline data can differ."""
    values: dict[_PropertyKey, set[bytes]] = {}
    for control in controls:
        if isinstance(control, LdCtrlWriteProp) and control.inline_data is not None:
            values.setdefault(_property_key(control), set()).add(control.inline_data)
    return {key for key, data in values.items() if len(data) > 1}


def _writes_no_elements(control: LdCtrlWriteProp) -> bool:
    """Whether ``control`` writes no element: a count of 0 from element 1 on, without
    inline data (element 0, the number of elements, is a write of its own)."""
    return control.count == 0 and control.start_element > 0 and not control.inline_data


def _memory_procedure_steps(controls: Sequence[object]) -> set[tuple[bool, int, int]]:
    """The ``(user memory, address, size)`` ranges ``controls`` write more than once with
    different inline data, or with inline data a later write without it (the image's) writes
    again: steps of the procedure, as :func:`_procedure_steps` for properties (BCU 1: 01 at
    0116h while it loads, the address table's length at the end)."""
    writes = [
        control
        for control in controls
        if isinstance(control, LdCtrlWriteMem)
        and control.address_space is not LdCtrlMemAddrSpace.LC_FILTER
    ]
    values: dict[tuple[bool, int, int], set[bytes]] = {}
    steps: set[tuple[bool, int, int]] = set()
    for position, control in enumerate(writes):
        if control.inline_data is None:
            continue
        key = (_user_memory(control), control.address, control.size)
        values.setdefault(key, set()).add(control.inline_data)
        if any(
            later.inline_data is None
            and _user_memory(later) == key[0]
            and later.address < control.address + control.size
            and control.address < later.address + later.size
            for later in writes[position + 1 :]
        ):
            steps.add(key)
    return steps | {key for key, data in values.items() if len(data) > 1}


def _final_memory_steps(segments: Sequence[SegmentDiff]) -> list[SegmentDiff]:
    """``segments`` with each step of the procedure planned as the procedure leaves the memory:
    a byte that a later write writes again is planned with that later value, so a device
    holding what the last write leaves (e.g. 00 written at the start, FF at the end) shows no
    change."""
    final: dict[int, int] = {}
    out: list[SegmentDiff] = []
    for segment in reversed(segments):
        if segment.procedure_step:
            planned = bytes(
                final.get(segment.memory_key(offset), value)
                for offset, value in enumerate(segment.planned)
            )
            if planned != segment.planned:
                segment = replace(segment, planned=planned)
        for offset, value in enumerate(segment.planned):
            final.setdefault(segment.memory_key(offset), value)
        out.append(segment)
    out.reverse()
    return out


def _user_memory(
    control: LdCtrlWriteMem | LdCtrlWriteRelMem | LdCtrlCompareMem | LdCtrlLoadImageMem,
) -> bool:
    """Whether ``control`` accesses the user memory (``AddressSpace="User"``): an address
    space of its own, read and written with A_UserMemory_Read/Write at every address (KNX
    3/3/7 3.5.6). A coupler's filter table (``LcFilter``) is another space of its own, which
    ``LdCtrlWriteMem`` handles where it is written and previewed. The standard space is flat
    absolute memory of A_Memory_Read/Write (KNX 3/5/1); ``LcSlave`` is still treated as that,
    though it has the A_RouterMemory services (KNX 3/3/7 3.6)."""
    return (
        not isinstance(control, LdCtrlWriteRelMem)
        and control.address_space is LdCtrlMemAddrSpace.USER
    )


def _leave_factory_runs(
    data: bytearray, written: bytearray, offset: int, held: bytes, min_run: int
) -> None:
    """Clear ``written`` where ``data`` from ``offset`` on already equals ``held``: at the start
    and the end of the range, and inside it for runs of at least ``min_run`` bytes. A byte not
    written does not interrupt a run."""
    leading, run_start = True, -1
    for i, value in enumerate(held):
        pos = offset + i
        if written[pos] and data[pos] != value:
            leading, run_start = False, -1
            continue
        if leading or min_run <= 1:
            written[pos] = 0
            continue
        if run_start < 0:
            run_start = i
        if i - run_start + 1 >= min_run:
            written[offset + run_start : pos + 1] = bytes(pos + 1 - offset - run_start)
            leading, run_start = True, -1
    if run_start >= 0:
        written[offset + run_start : offset + len(held)] = bytes(len(held) - run_start)


def _leave_held_runs(
    runs: Sequence[tuple[int, bytes]],
    references: Sequence[tuple[int, bytes]],
    min_run: int,
) -> list[tuple[int, bytes]]:
    """``runs`` (``(address, data)``) without what the device already holds as
    ``references`` (``(address, held)``) says, by the rule of :func:`_leave_factory_runs`."""
    start = min(address for address, _ in runs)
    end = max(address + len(data) for address, data in runs)
    buffer, written = bytearray(end - start), bytearray(end - start)
    for address, data in runs:
        buffer[address - start : address - start + len(data)] = data
        written[address - start : address - start + len(data)] = b"\x01" * len(data)
    for held_at, held in references:
        lo, hi = max(start, held_at), min(end, held_at + len(held))
        if lo < hi:
            _leave_factory_runs(
                buffer, written, lo - start, held[lo - held_at : hi - held_at], min_run
            )
    result: list[tuple[int, bytes]] = []
    i = 0
    while i < len(written):
        if not written[i]:
            i += 1
            continue
        run_end = i
        while run_end < len(written) and written[run_end]:
            run_end += 1
        result.append((start + i, bytes(buffer[i:run_end])))
        i = run_end
    return result


def _merge_spans(spans: Sequence[tuple[int, int]], block: int) -> list[tuple[int, int]]:
    """``spans`` (``(start, end)``) in ascending order, a span joined to the one before it
    where reading both at once takes fewer telegrams of ``block`` octets than reading each.
    A join at equal cost is left out: it can make the next one cost more."""

    def telegrams(size: int) -> int:
        return (size + block - 1) // block

    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged:
            first, last = merged[-1]
            joined = max(last, end)
            if telegrams(joined - first) < telegrams(last - first) + telegrams(
                end - start
            ):
                merged[-1] = (first, joined)
                continue
        merged.append((start, end))
    return merged


def _shortened(
    result: Sequence[tuple[int, bytes]], runs: Sequence[tuple[int, bytes]]
) -> bool:
    """Whether ``result`` writes less than ``runs`` (see :func:`_leave_held_runs`)."""
    return len(result) != len(runs) or sum(len(d) for _, d in result) != sum(
        len(d) for _, d in runs
    )


def _non_zero_runs(runs: Sequence[tuple[int, bytes]]) -> list[tuple[int, bytes]]:
    """The parts of ``runs`` that are not zero, as ``(address, data)`` runs: what a cleared
    filter table still needs written."""
    result: list[tuple[int, bytes]] = []
    for address, data in runs:
        start: int | None = None
        for offset, value in enumerate([*data, 0]):
            if value and start is None:
                start = offset
            elif not value and start is not None:
                result.append((address + start, data[start:offset]))
                start = None
    return result


def _keep_uncovered(current: bytes, planned: bytes, covered: bytes) -> bytes:
    """``planned`` with the bits outside ``covered`` taken from the device's ``current`` value
    (a byte the device did not return keeps ``planned``)."""
    merged = bytearray(planned)
    for i, (value, bits) in enumerate(zip(current, covered, strict=False)):
        merged[i] = (value & ~bits & 0xFF) | (planned[i] & bits)
    return bytes(merged)
