"""Low level device programming operations over a point-to-point connection.

The :class:`DeviceProgrammer` turns the primitive application layer services
provided by ``xknx`` into the operations a Load Procedure needs: chunked memory
writes, property writes, and driving a Load State Machine with read-back
verification. Those services are defined in KNX Standard v3.0.0, Chapter 3/3/7
"Application Layer": A_Memory_Read (section 3.5.3), A_Memory_Write (section 3.5.4),
A_PropertyValue_Read/A_PropertyValue_Write, and A_DeviceDescriptor_Read
(section 3.4.2.1). Memory reads/writes are split to the connection's maximum APDU
length.

It talks to any object implementing :class:`BusConnection`; at runtime this is
``xknx.management.P2PConnection``, in tests it is a fake.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, TypeVar

from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.profile.const import (
    PropertyDataType,
    ResourceDevicePropertyId,
    ResourceGenericPropertyId,
    ResourceObjectType,
)
from xknx.telegram.apci import (
    AuthorizeRequest,
    AuthorizeResponse,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    FilterTableOpen,
    FilterTableRead,
    FilterTableResponse,
    FilterTableWrite,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
    FunctionPropertyExtStateRead,
    FunctionPropertyExtStateResponse,
    FunctionPropertyStateRead,
    FunctionPropertyStateResponse,
    KeyResponse,
    KeyWrite,
    MemoryExtendedRead,
    MemoryExtendedReadResponse,
    MemoryExtendedWrite,
    MemoryExtendedWriteResponse,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyExtDescriptionRead,
    PropertyExtDescriptionResponse,
    PropertyExtValueRead,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    PropertyExtValueWriteUnCon,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    Restart,
    ReturnCode,
    UserMemoryRead,
    UserMemoryResponse,
    UserMemoryWrite,
)

from . import load_state
from .crc import segment_crc
from .errors import (
    RESOURCE_READ_PROTECTED_ERROR,
    RESOURCE_WRITE_PROTECTED_ERROR,
    CompareMismatch,
    DownloadError,
    ImageError,
    InsufficientApduLength,
    InterfaceObjectNotFound,
    LoadStateError,
    LoadStateMachineInError,
    ManagementAckTimeout,
    MemoryReadNotAnswered,
    MemoryWriteNotAcknowledged,
    PropertyAccessRejected,
    PropertyAddressVoid,
    PropertyDataTypeConflict,
    RestartUnconfirmed,
    SegmentNotAllocated,
    UnexpectedAnswer,
    UnknownLoadState,
    VerificationError,
)
from .log_text import data_text, payload_text
from .master_reset import MasterResetResult, request_master_reset

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from xknx.telegram import Telegram
    from xknx.telegram.apci import APCI

# Octets consumed by TPCI/APCI/count/address in a standard A_Memory_Write ASDU.
MEMORY_OVERHEAD = 3
# A_Memory_Write/Read encode the octet count in 6 bits. By default the chunk is sized
# from the negotiated APDU (fast). A device that rejects a long classic memory write
# (some firmwares advertise a large APDU yet only accept short memory services) is
# retried with a lowered cap set via ``max_memory_service_count``, and with frames no longer
# than that cap needs (see ``fallback_apdu_length``).
_MAX_MEMORY_CHUNK = 0x3F
# Fallback memory-service caps tried, in order, after a long frame got no answer. 52 octets
# fill APDU 55 (with the 3-octet memory header), the most many TP couplers forward in a long
# frame; 15 octets still need a long frame (an 18-octet APDU); 12 is the most a standard frame
# carries.
MEMORY_SERVICE_FALLBACKS = (52, 15, 12)
# A secured session keeps at least this APDU length: its own overhead and a 16-octet key do
# not fit much less, and a path that passes standard frames only does not carry it at all.
_SECURED_FALLBACK_APDU_LENGTH = 55
# Only response timeouts are retried here; transport ACK retries belong to the connection.
_TRANSIENT_RETRIES = 2
_TRANSIENT_RETRY_DELAY = 0.2
# A load state machine that has not reached its state yet is read again every 100 ms, until
# 30 s after the load event: a checksum or an unload can take a while, and each finished load
# step is seen within 100 ms.
LOAD_STATE_POLL_INTERVAL = 0.1
LOAD_STATE_TIMEOUT = 30.0
# A memory-mapped load control (M112) is given 100 ms before its status byte is read.
_MEMORY_LOAD_CONTROL_SETTLE = 0.1

_T = TypeVar("_T")
# Octets consumed by APCI/object/property/count/index in A_PropertyValue_Write.
_PROPERTY_OVERHEAD = 5
# A_PropertyExtValue_* frames: object type, 12 bit instance and PID, 8 bit count, 16 bit start.
_EXT_PROPERTY_OVERHEAD = 9
_MAX_EXT_PROPERTY_ELEMENTS = 0xFF
# A_PropertyValue_Write encodes the element count in 4 bits.
_MAX_PROPERTY_ELEMENTS = 0xF
# Most octets of a property value one frame takes here.
_MAX_PROPERTY_OCTETS = 250
# Default APDU length every KNX device has to support.
DEFAULT_MAX_APDU_LENGTH = 15
# Key that requests free access; a device with no access key set grants its
# highest level (0) for it. Used when no per-device access key is available.
FREE_ACCESS_KEY = 0xFFFFFFFF
# Largest maximum APDU length a device's PID_MAX_APDU_LENGTH is taken as; a larger one
# counts as the default.
MAX_NEGOTIATED_APDU_LENGTH = 254
# Upper bound for device communication through an interface.
MAX_COMMUNICATION_APDU_LENGTH = 239
PID_MAX_APDU_LENGTH = ResourceDevicePropertyId.PID_MAX_APDU_LENGTH
PID_OBJECT_TYPE = ResourceGenericPropertyId.PID_OBJECT_TYPE
PID_IO_LIST = ResourceDevicePropertyId.PID_IO_LIST
PID_TABLE_REFERENCE = ResourceGenericPropertyId.PID_TABLE_REFERENCE
PID_TABLE = ResourceGenericPropertyId.PID_TABLE
ASSOCIATION_TABLE_OBJECT_TYPE = ResourceObjectType.OBJECT_ASSOCIATION_TABLE
# Highest interface object index scanned when locating an object by type: the standard
# property services carry the object index in one octet.
_MAX_OBJECT_INDEX = 255
# The interface object types by index of every System B mask (MV-x7B0 master data).
_SYSTEM_B_OBJECT_TYPES = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
# The index of the second application program there. A device without one has no object at it, and
# its own objects from the next one on (``FirstAppObjectIdx`` of the mask).
_SECOND_PROGRAM_INDEX = 5
# Objects past the one-octet index are reachable by object type and instance only, over the
# extended property services (KNX 3/4/1 4.1, 3/3/7 3.4.5). ``locate_object`` gives such an
# object an index from here on, which the property methods address over those services.
_EXTENDED_OBJECT_BASE = _MAX_OBJECT_INDEX + 1
# The Security Interface Object. Some secure devices (seen on mask 0021) do not show it at any
# one-octet index and answer it over the extended property services only.
_SECURITY_OBJECT_TYPE = 17
# A_PropertyExt* frames carry the object instance in 12 bits.
_MAX_OBJECT_INSTANCE = 0xFFF


def fallback_apdu_length(memory_service_count: int, apdu_overhead: int = 0) -> int:
    """The longest APDU of a session with a lowered memory-service cap: what the cap needs, so
    the properties and their answers stay within it too."""
    length = memory_service_count + MEMORY_OVERHEAD
    return max(length, _SECURED_FALLBACK_APDU_LENGTH) if apdu_overhead else length


def swapped_key(key: int) -> int:
    """``key`` (4 octets) with its octets in reverse order."""
    return int.from_bytes(key.to_bytes(4, "big"), "little")


def extended_object_index(object_type: int, instance: int) -> int:
    """The index ``locate_object`` gives the ``instance``-th object (from 1) of a type that the
    one-octet object index does not reach: the same for every connection."""
    return _EXTENDED_OBJECT_BASE + ((object_type << 12) | instance)


def extended_object(index: int) -> tuple[int, int] | None:
    """The object type and instance of an index from :func:`extended_object_index`, ``None``
    for an object index of the standard property services."""
    if index < _EXTENDED_OBJECT_BASE:
        return None
    key = index - _EXTENDED_OBJECT_BASE
    return key >> 12, key & _MAX_OBJECT_INSTANCE


# A_Memory_Read/Write carry a 16-bit address, so they only reach the first 64
# KiB; at and above this boundary A_UserMemory_Read/Write (3-byte address) are
# used. Split transfers at this boundary so each block uses the correct service.
_USER_MEMORY_BOUNDARY = 0x10000
# A_UserMemory_Read/Write encode the octet count in 4 bits, after an APCI octet and an octet
# of count and address extension, ahead of a 16-bit address.
_MAX_USER_MEMORY_CHUNK = 0xF
USER_MEMORY_OVERHEAD = 4
# A_MemoryExtended_Read/Write (KNX 3/3/7 3.4.9): an 8-bit count and a 24-bit address after
# the APCI.
EXTENDED_MEMORY_OVERHEAD = 5
_MAX_EXTENDED_MEMORY_CHUNK = 0xFF
_EXTENDED_MEMORY_END = 0x1000000
_STANDARD_MEMORY_END = 0x100000
# Return codes of the extended memory responses: from 0x80 on an error, 1 a success with
# a CRC over the written count, address and data in the confirmation.
_RETURN_CODE_ERROR = 0x80
_RETURN_CODE_SUCCESS_WITH_CRC = 0x01
# A_FilterTable_Read/Write (KNX 3/3/7 3.6): a count and a 16-bit address after the APCI, which
# leaves this many octets of the table in a standard frame.
_FILTER_TABLE_BLOCK = 11
# An optimistic memory write (see DeviceProgrammer.write_memory_optimistic) compares blocks of
# at most this many octets with the standard memory services, and of at most 15 octets with
# the user memory services (the most an A_UserMemory service counts); either block is the
# APDU length less the 3 octets of a memory header, from the mandatory 15 on (12 octets).
_OPTIMISTIC_MEMORY_BLOCK = 63
_OPTIMISTIC_USER_MEMORY_BLOCK = _MAX_USER_MEMORY_CHUNK
# It writes the rest as a whole once at least this many octets were compared and more than a
# third of them differed, or once this many blocks in a row differed.
_OPTIMISTIC_MIN_COMPARED = 32
_OPTIMISTIC_MAX_DIFFERENT_BLOCKS = 4


def reported_max_apdu_length(data: bytes) -> int:
    """The maximum APDU length a ``PID_MAX_APDU_LENGTH`` value (one or two octets) gives: the
    value when it is a length from the mandatory 15 to 254 octets, else (no value, 0, a
    length below 15 or one of 255 and more) the mandatory 15."""
    length = int.from_bytes(data[:2], "big")
    if DEFAULT_MAX_APDU_LENGTH <= length <= MAX_NEGOTIATED_APDU_LENGTH:
        return length
    return DEFAULT_MAX_APDU_LENGTH


def negotiated_apdu_length(
    device_max_apdu_length: int, interface_max_apdu_length: int | None = None
) -> int:
    """APDU length to use with a device: its reported maximum, capped at what the
    connecting interface can carry (and the communication ceiling) and floored at the
    mandatory 15 octets.

    A frame longer than the interface accepts is dropped even when the device could take
    it, so a device reached through a tunnelling-v1 interface must stay at the interface
    limit. Applies the same ceiling as the download negotiation so bus recovery sizes
    frames the same way.
    """
    ceiling = MAX_COMMUNICATION_APDU_LENGTH
    if interface_max_apdu_length is not None:
        ceiling = min(ceiling, interface_max_apdu_length)
    return max(DEFAULT_MAX_APDU_LENGTH, min(device_max_apdu_length, ceiling))


class ApduRestriction(StrEnum):
    """What restricts the APDU length of a connection, as a message names it."""

    DEVICE = "capabilities of the device"
    INTERFACE = "capabilities of the bus interface"
    SETTINGS = "communication settings"


def apdu_restriction(
    device_max_apdu_length: int, interface_max_apdu_length: int | None = None
) -> ApduRestriction:
    """What restricts :func:`negotiated_apdu_length` for the same arguments: the device when
    it reports less than the interface carries, otherwise the interface, or the communication
    ceiling when the interface takes more."""
    ceiling = MAX_COMMUNICATION_APDU_LENGTH
    if interface_max_apdu_length is not None:
        ceiling = min(ceiling, interface_max_apdu_length)
    if device_max_apdu_length < ceiling:
        return ApduRestriction.DEVICE
    if ceiling < MAX_COMMUNICATION_APDU_LENGTH:
        return ApduRestriction.INTERFACE
    return ApduRestriction.SETTINGS


class BusConnection(Protocol):
    """Subset of ``xknx.management.P2PConnection`` used for programming."""

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        """Send a payload and, by default, wait for the transport layer ACK."""
        ...

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        """Send a payload and wait for the device's response telegram."""
        ...


class ConnectionManager(Protocol):
    """Opens and closes point-to-point connections for a Load Procedure.

    A Load Procedure opens the connection on a Connect control and closes it on
    a Disconnect (and after a Restart). Implementations map ``open`` to a fresh
    T_Connect and ``close`` to T_Disconnect.
    """

    async def open(self) -> BusConnection:
        """Open a connection to the device and return it."""
        ...

    async def close(self) -> None:
        """Close the currently open connection, if any."""
        ...


class DeviceProgrammer:
    """Perform programming operations over an open point-to-point connection."""

    def __init__(
        self,
        connection: BusConnection,
        *,
        max_apdu_length: int = DEFAULT_MAX_APDU_LENGTH,
        apdu_overhead: int = 0,
    ) -> None:
        """Initialize with a connected bus connection and the negotiated APDU length.

        ``apdu_overhead`` is the number of octets a lower layer adds around each
        APDU on the wire (13 for a KNX Data Secure session, 0 otherwise). It is
        subtracted from ``max_apdu_length`` when sizing chunks so the fully
        encoded frame still fits the device's APDU length.
        """
        self.connection = connection
        self.diagnostic_context = "control=direct"
        self.max_apdu_length = max_apdu_length
        # The negotiated length while ``max_apdu_length`` is a fallback's shorter one: what
        # shorter frames cannot carry (one long property element) still goes up to it.
        self.negotiated_apdu_length: int | None = None
        # Named when a service does not fit: a length given as it is comes from the settings.
        self.apdu_restricted_by = ApduRestriction.SETTINGS
        self.apdu_overhead = apdu_overhead
        self._object_index_cache: dict[tuple[int, int], int] = {}
        # Object type per interface object index as read so far; None past the last object.
        self._object_types: dict[int, int | None] = {}
        # Indexes whose type read failed with an error rather than an empty answer: an object not
        # found then may still be there, whatever the IO list or the mask tell.
        self._unclear_objects: dict[int, Exception] = {}
        self._io_list_read = False
        # Some devices cap an A_Memory_Read reply below the negotiated APDU. Once a
        # short reply reveals that cap, later reads request no more than it, so a
        # read never stalls re-asking oversized blocks.
        self._memory_read_cap: int | None = None
        self.memory_auto_verify = False
        self._memory_verify_known = False
        self._verify_mode_absent = False
        self.table_reference_width: int | None = None
        # Upper bound on the classic memory-service payload. Defaults to the protocol
        # maximum so the chunk follows the negotiated APDU; a no-ACK fallback lowers it.
        self.max_memory_service_count: int = _MAX_MEMORY_CHUNK
        # Called with the octets of each memory block written (a download's progress).
        self.memory_written: Callable[[int], None] | None = None
        # The device's application takes A_MemoryExtended_Read/Write (24-bit addresses):
        # writes always use them then, reads when the APDU is longer than 15 octets or the
        # range ends above 64 KiB (see ``memory_services``).
        self.extended_memory = False
        # A failed extended memory service switches to the standard ones for the rest of the
        # connection and is repeated with them (applications that ask for it).
        self.extended_memory_fallback = False
        # The device is to verify what the standard services write (its verify mode): a
        # fallback to them switches it on first.
        self.verify_mode_after_fallback = False

    def skip_property_verify_probe(self) -> None:
        """Treat memory auto-verify as off without reading PID 14.

        BCU1 has no property services. The probe would time out, and a classic
        memory write is checked by a following memory read instead.
        """
        self.memory_auto_verify = False
        self._memory_verify_known = True

    @property
    def _plain_apdu_length(self) -> int:
        """Usable plaintext APDU length after the wire overhead."""
        length = self.max_apdu_length - self.apdu_overhead
        if length <= 0:
            raise InsufficientApduLength(
                self.max_apdu_length, self.apdu_restricted_by, self.apdu_overhead + 1
            )
        return length

    @property
    def memory_chunk_size(self) -> int:
        """Largest classic memory payload per telegram, within the current cap."""
        return self._payload_budget(MEMORY_OVERHEAD, self.max_memory_service_count)

    @property
    def _user_memory_service_count(self) -> int:
        """Most octets one A_UserMemory service carries within the current cap: one octet
        less than the memory services (its header is one octet longer), at most 15."""
        return max(1, min(_MAX_USER_MEMORY_CHUNK, self.max_memory_service_count - 1))

    def _payload_budget(self, overhead: int, maximum: int) -> int:
        size = min(self._plain_apdu_length - overhead, maximum)
        if size < 1:
            raise InsufficientApduLength(
                self.max_apdu_length,
                self.apdu_restricted_by,
                self.apdu_overhead + overhead + 1,
            )
        return size

    @property
    def _longest_apdu_length(self) -> int:
        """The APDU length nothing may exceed, also what a fallback's one cannot carry."""
        return max(self.max_apdu_length, self.negotiated_apdu_length or 0)

    def _property_elements(self, element_size: int, overhead: int, most: int) -> int:
        """Elements of ``element_size`` per frame, at most ``most``. An element that does not
        fit one frame is refused: a value is split between elements only, so it needs an APDU
        of the element plus the frame's header (and a secured session's overhead)."""
        max_bytes = self._payload_budget(overhead, _MAX_PROPERTY_OCTETS)
        if element_size < 0:
            raise VerificationError(f"invalid property element size {element_size}")
        if element_size <= max_bytes:
            return min(most, max_bytes // element_size) if element_size else most
        required = element_size + overhead + self.apdu_overhead
        if element_size > _MAX_PROPERTY_OCTETS or required > self._longest_apdu_length:
            raise InsufficientApduLength(
                self._longest_apdu_length, self.apdu_restricted_by, required
            )
        return 1

    def property_chunk_size(self, element_size: int) -> int:
        """Elements that fit a property value frame, including its response."""
        return self._property_elements(
            element_size, _PROPERTY_OVERHEAD, _MAX_PROPERTY_ELEMENTS
        )

    def extended_property_chunk_size(self, element_size: int) -> int:
        """Elements that fit an extended property value frame."""
        return self._property_elements(
            element_size, _EXT_PROPERTY_OVERHEAD, _MAX_EXT_PROPERTY_ELEMENTS
        )

    def check_property_fits(self, element_size: int) -> None:
        """Raise :class:`InsufficientApduLength` when one element of a property of
        ``element_size`` does not fit a frame of this connection, before one is sent."""
        required = element_size + _PROPERTY_OVERHEAD + self.apdu_overhead
        if self._longest_apdu_length < required:
            raise InsufficientApduLength(
                self._longest_apdu_length, self.apdu_restricted_by, required
            )

    def fits_extended_property(self, element_size: int) -> bool:
        """Whether one element fits an extended property value frame. One that fits no
        property frame of a fallback's shorter APDU goes by the negotiated length."""
        length = self._plain_apdu_length
        if length < element_size + _PROPERTY_OVERHEAD:
            length = self._longest_apdu_length - self.apdu_overhead
        return length > element_size + _EXT_PROPERTY_OVERHEAD

    async def read_property_ext_element_size(
        self, object_type: int, instance: int, property_id: int
    ) -> int:
        """Element size of a property addressed by object type and instance
        (A_PropertyExtDescription_Read)."""
        size, _ = await self.read_property_ext_description(
            object_type, instance, property_id
        )
        return size

    async def read_property_ext_description(
        self, object_type: int, instance: int, property_id: int
    ) -> tuple[int, int]:
        """Element size and maximum number of elements of a property addressed by object
        type and instance (A_PropertyExtDescription_Read)."""
        from .property_layout import property_width

        telegram = await self.connection.request(
            PropertyExtDescriptionRead(
                interface_object_type=object_type,
                object_instance=instance,
                property_id=property_id,
            ),
            PropertyExtDescriptionResponse,
        )
        response = telegram.payload
        if (
            not isinstance(response, PropertyExtDescriptionResponse)
            or response.interface_object_type != object_type
            or response.object_instance != instance
            or response.property_id != property_id
            or response.max_nr_of_elem == 0
        ):
            raise UnexpectedAnswer(
                f"invalid property description for object type {object_type} "
                f"instance {instance} property {property_id}: {response!r}"
            )
        return property_width(response.pdt), response.max_nr_of_elem

    async def read_property_ext(
        self,
        object_type: int,
        instance: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
        require_nonzero: bool = False,
    ) -> bytes:
        """Read a property addressed by object type and instance
        (A_PropertyExtValue_Read)."""
        telegram = await self.connection.request(
            PropertyExtValueRead(
                interface_object_type=object_type,
                object_instance=instance,
                property_id=property_id,
                nr_of_elem=count,
                start_index=start_index,
            ),
            PropertyExtValueResponse,
        )
        response = telegram.payload
        target = f"object type {object_type} instance {instance} property {property_id}"
        if (
            not isinstance(response, PropertyExtValueResponse)
            or response.interface_object_type != object_type
            or response.object_instance != instance
            or response.property_id != property_id
            or response.start_index != start_index
        ):
            raise UnexpectedAnswer(f"unexpected property read response for {target}")
        if response.nr_of_elem == 0:
            if require_nonzero:
                raise PropertyAccessRejected(f"property read rejected for {target}")
            return b""
        if response.nr_of_elem != count:
            raise UnexpectedAnswer(
                f"property read for {target} returned {response.nr_of_elem} of "
                f"{count} elements"
            )
        return response.data

    async def write_property_ext(
        self,
        object_type: int,
        instance: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> None:
        """Write a property addressed by object type and instance.

        With ``verify`` each frame is A_PropertyExtValue_WriteCon and its result must be
        E_SUCCESS; otherwise A_PropertyExtValue_WriteUnCon is sent unconfirmed. A value that does
        not fit one frame is written in successive element ranges.
        """
        target = f"object type {object_type} instance {instance} property {property_id}"
        if count <= 0 or (count > 1 and len(data) % count):
            raise VerificationError(
                f"property data ({len(data)} octets) does not split into {count} "
                f"elements for {target}"
            )
        element_size = len(data) // count
        per_frame = self.extended_property_chunk_size(element_size)
        element = 0
        while element < count:
            frame_count = min(per_frame, count - element)
            frame = data[
                element * element_size : (element + frame_count) * element_size
            ]
            logger.debug(
                "property ext write: %s %s count=%d start-index=%d data=%s",
                self.diagnostic_context,
                target,
                frame_count,
                start_index + element,
                data_text(property_id, frame),
            )
            if not verify:
                await self.connection.send_data(
                    PropertyExtValueWriteUnCon(
                        interface_object_type=object_type,
                        object_instance=instance,
                        property_id=property_id,
                        nr_of_elem=frame_count,
                        start_index=start_index + element,
                        data=frame,
                    )
                )
            else:
                telegram = await self.connection.request(
                    PropertyExtValueWriteCon(
                        interface_object_type=object_type,
                        object_instance=instance,
                        property_id=property_id,
                        nr_of_elem=frame_count,
                        start_index=start_index + element,
                        data=frame,
                    ),
                    PropertyExtValueWriteConRes,
                )
                response = telegram.payload
                if (
                    not isinstance(response, PropertyExtValueWriteConRes)
                    or response.interface_object_type != object_type
                    or response.object_instance != instance
                    or response.property_id != property_id
                ):
                    raise UnexpectedAnswer(
                        f"unexpected property write response for {target}"
                    )
                if response.return_code != ReturnCode.E_SUCCESS:
                    rejection = {
                        ReturnCode.E_ADDRESS_VOID: PropertyAddressVoid,
                        ReturnCode.E_DATA_TYPE_CONFLICT: PropertyDataTypeConflict,
                    }.get(response.return_code, PropertyAccessRejected)
                    raise rejection(
                        f"property write rejected for {target}: "
                        f"{response.return_code.name}"
                    )
            element += frame_count

    async def read_device_descriptor(self) -> int:
        """Read device descriptor type 0 (the mask version)."""
        telegram = await self.connection.request(
            DeviceDescriptorRead(descriptor=0), DeviceDescriptorResponse
        )
        payload = telegram.payload
        if not isinstance(payload, DeviceDescriptorResponse):
            raise UnexpectedAnswer("no device descriptor response received")
        return payload.value

    async def read_max_apdu_length(self) -> int:
        """Read the device's maximum APDU length from the Device Object.

        PID_MAX_APDU_LENGTH (property 56 of the Device Object, interface object
        index 0) holds the largest APDU the device accepts, in octets. Falls back
        to the mandatory default when the device does not expose it or reports a
        length outside 15..254 (see :func:`reported_max_apdu_length`).
        """
        return reported_max_apdu_length(
            await self.read_property(0, PID_MAX_APDU_LENGTH)
        )

    async def authorize(self, key: int = FREE_ACCESS_KEY) -> int:
        """Authorize on the connection and return the granted access level.

        A_Authorize_Request presents a 4 octet key; the device answers with the
        access level it grants (0 = full access, 15 = none). Sent once per
        connection before writing, for masks that use access protection
        (KNX Standard v3.0.0, 3/3/7 A_Authorize; 3/5/2 DM_Authorize).
        """
        telegram = await self.connection.request(
            AuthorizeRequest(key=key), AuthorizeResponse
        )
        payload = telegram.payload
        if not isinstance(payload, AuthorizeResponse):
            raise UnexpectedAnswer("no authorize response received")
        return payload.level

    async def authorize_best(self, key: int, *, swapped: bool = False) -> int:
        """Authorize with the key that gets the best access level and return that level.

        The keys are presented in turn: ``key``, the free access key and, with ``swapped``,
        ``key`` with its octets in reverse order (some devices take their key so). The first
        one granting the lowest level wins; it is presented again when it was not the last,
        because the last authorization is the one the connection keeps.
        """
        keys = [key]
        for candidate in (FREE_ACCESS_KEY, *((swapped_key(key),) if swapped else ())):
            if candidate not in keys:
                keys.append(candidate)
        levels = [await self.authorize(candidate) for candidate in keys]
        best = min(range(len(keys)), key=levels.__getitem__)
        if best != len(keys) - 1:
            await self.authorize(keys[best])
        return levels[best]

    async def key_write(self, level: int, key: int) -> int:
        """Set the key of access ``level`` (A_Key_Write; the free access key removes it) and
        return the level the device set it for: 0xFF when it refused."""
        telegram = await self.connection.request(
            KeyWrite(level=level, key=key), KeyResponse
        )
        payload = telegram.payload
        if not isinstance(payload, KeyResponse):
            raise UnexpectedAnswer("no key response received")
        return payload.level

    def _block_count(self, address: int, remaining: int, *, user: bool = False) -> int:
        """Octets to transfer next: the APDU chunk, clamped to the 64 KiB boundary.

        A single A_Memory_/A_UserMemory_ transfer must not straddle the 64 KiB
        boundary (the address space and APCI change there), so a block that would
        cross it is cut at the boundary. The user memory (``user``) takes the
        A_UserMemory services at every address, so it has no such boundary.
        """
        count = min(self._standard_chunk_size(address, user=user), remaining)
        if not user and address < _USER_MEMORY_BOUNDARY < address + count:
            count = _USER_MEMORY_BOUNDARY - address
        return count

    def _standard_chunk_size(self, address: int, *, user: bool = False) -> int:
        """Most octets one A_Memory_ or A_UserMemory_ transfer at ``address`` carries."""
        if user or address >= _USER_MEMORY_BOUNDARY:
            return self._payload_budget(
                USER_MEMORY_OVERHEAD, self._user_memory_service_count
            )
        return self.memory_chunk_size

    def read_chunk_size(self, address: int, size: int, *, user: bool = False) -> int:
        """Most octets one telegram of a read of ``size`` octets from ``address`` carries, with
        the service :meth:`read_memory` takes and within the block size learned from empty
        replies."""
        if not user and self.reads_extended(address, size):
            return self._extended_chunk_size
        count = self._standard_chunk_size(address, user=user)
        if self._memory_read_cap is not None:
            count = min(count, self._memory_read_cap)
        return count

    def reads_extended(self, address: int, size: int) -> bool:
        """Whether a read takes A_MemoryExtended_Read: the device takes it, and the APDU is
        longer than a standard frame or the range ends above 64 KiB (a short read below it
        stays on A_Memory_Read)."""
        return self.extended_memory and (
            self.max_apdu_length > DEFAULT_MAX_APDU_LENGTH
            or address + size > _USER_MEMORY_BOUNDARY
        )

    async def _with_fallback(
        self,
        extended: Callable[[], Awaitable[_T]],
        standard: Callable[[], Awaitable[_T]],
    ) -> _T:
        """Run ``extended``; when it fails and the device asks for it, switch to the standard
        services for the rest of the connection, with the verify mode on where the device is
        to use it (``verify_mode_after_fallback``), and run ``standard`` instead."""
        try:
            return await extended()
        except (DownloadError, ManagementConnectionError) as exc:
            if not self.extended_memory_fallback:
                raise
            logger.warning(
                "extended memory service did not work, falling back to the standard "
                "memory services [%s]: %s",
                self.diagnostic_context,
                exc,
            )
            self.extended_memory = False
            if self.verify_mode_after_fallback:
                await self.enable_memory_auto_verify()
            return await standard()

    async def read_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bytes:
        """Read ``size`` octets starting at ``address``, chunked to the APDU length, with
        A_MemoryExtended_Read when the device takes it (see ``reads_extended``), else with
        A_Memory_Read below 64 KiB and A_UserMemory_Read above. The user memory (``user``,
        an address space of its own) is read with A_UserMemory_Read at every address
        (KNX 3/3/7 3.5.6.2)."""
        if user:
            return await self._read_standard(address, size, user=True)
        if self.reads_extended(address, size):
            return await self._with_fallback(
                lambda: self._read_extended(address, size),
                lambda: self._read_standard(address, size),
            )
        return await self._read_standard(address, size)

    async def read_memory_until_refused(self, address: int, size: int) -> bytes:
        """Read like :meth:`read_memory`, but only up to where the device refuses to answer.

        A device answers a read past the end of an allocated segment (a System B table
        loaded smaller than the one a download would write) with no octets; the octets
        before that are returned, so the result may be shorter than ``size``.
        """
        if self.reads_extended(address, size):
            with contextlib.suppress(VerificationError):
                return await self.read_memory(address, size)
        return await self._read_standard(address, size, until_refused=True)

    async def _read_extended(self, address: int, size: int) -> bytes:
        """Read with A_MemoryExtended_Read; a return code from 0x80 on is an error."""
        self._validate_memory_range(address, size, _EXTENDED_MEMORY_END)
        result = bytearray()
        offset = 0
        logger.debug("read_memory (extended): addr=%#08x size=%d", address, size)
        while offset < size:
            data = await self._read_extended_block(
                address + offset, min(self._extended_chunk_size, size - offset)
            )
            result.extend(data)
            offset += len(data)
        return bytes(result)

    async def _read_extended_block(self, address: int, count: int) -> bytes:
        """Read one block with A_MemoryExtended_Read: at least one and at most ``count``
        octets."""
        request = MemoryExtendedRead(count=count, address=address)
        telegram = await self._retry_transient(
            lambda: self.connection.request(request, MemoryExtendedReadResponse)
        )
        payload = telegram.payload
        if not isinstance(payload, MemoryExtendedReadResponse):
            raise UnexpectedAnswer(f"no memory response for address {address:#08x}")
        if payload.return_code >= _RETURN_CODE_ERROR:
            raise UnexpectedAnswer(
                f"memory read at {address:#08x} refused "
                f"(return code {payload.return_code:#04x})"
            )
        if payload.address != address:
            raise UnexpectedAnswer(
                f"memory response address mismatch at {address:#08x}"
            )
        if not payload.data or len(payload.data) > count:
            raise UnexpectedAnswer(
                f"memory response at {address:#08x}: asked {count} "
                f"got {len(payload.data)}"
            )
        return payload.data

    @property
    def _extended_chunk_size(self) -> int:
        return self._payload_budget(
            EXTENDED_MEMORY_OVERHEAD, _MAX_EXTENDED_MEMORY_CHUNK
        )

    async def _read_standard(
        self,
        address: int,
        size: int,
        *,
        until_refused: bool = False,
        user: bool = False,
    ) -> bytes:
        """Read with A_Memory_Read / A_UserMemory_Read.

        Tolerant of a device that answers an A_Memory_Read with fewer octets than
        requested (some cap the reply below the negotiated APDU): the returned
        octets are valid, so the read advances by however many came back and asks
        for the rest. A short reply costs no extra request, so its length is not
        remembered: the next request asks for full blocks again. Only the block size
        learned from empty replies (see below) carries over. A completely empty reply
        at one octet is an error, or with ``until_refused`` the end of the read.
        """
        self._validate_memory_range(address, size)
        result = bytearray()
        offset = 0
        cap_before = self._memory_read_cap
        logger.debug("read_memory: addr=%#06x size=%d", address, size)
        while offset < size:
            block_address = address + offset
            count = self._block_count(block_address, size - offset, user=user)
            if self._memory_read_cap is not None:
                count = min(count, self._memory_read_cap)
            data = await self._read_block(block_address, count, user=user)
            if not data:
                # Some devices (observed on BIM M112 / mask 0701) answer certain A_Memory_Read
                # counts with a zero-length reply while serving smaller counts fine. Back the block
                # size off and retry rather than aborting the whole read; only a genuine
                # no-response at the minimum count is fatal.
                while not data and count > 1:
                    count = max(1, count // 2)
                    self._memory_read_cap = count
                    data = await self._read_block(block_address, count, user=user)
                if not data:
                    # The end of what the device holds: the empty replies before it were
                    # that end too, not a block size the device cannot serve.
                    self._memory_read_cap = cap_before
                if not data and until_refused:
                    logger.debug("read_memory: refused from %#06x", block_address)
                    break
                if not data:
                    raise UnexpectedAnswer(
                        f"no memory response for address {block_address:#06x}"
                    )
            result.extend(data)
            offset += len(data)
        return bytes(result)

    async def _read_block(
        self, address: int, count: int, *, user: bool = False, repeat: bool = True
    ) -> bytes:
        """Read one block via A_Memory_Read or A_UserMemory_Read by address, always via
        A_UserMemory_Read in the user memory (``user``).

        Returns the response octets, which may be fewer than ``count`` (a valid
        short reply); the caller handles that. Only more octets than requested is
        a protocol violation. ``repeat`` asks again when no response came.
        """
        if user or address >= _USER_MEMORY_BOUNDARY:
            request: APCI = UserMemoryRead(address=address, count=count)
            expected: type[APCI] = UserMemoryResponse
        else:
            request = MemoryRead(address=address, count=count)
            expected = MemoryResponse

        def send() -> Awaitable[Telegram]:
            return self.connection.request(request, expected)

        try:
            telegram = await (self._retry_transient(send) if repeat else send())
        except ManagementConnectionError as exc:
            # A response longer than a standard frame can be dropped by the interface or a
            # coupler; the caller retries with standard-size blocks then.
            if count > DEFAULT_MAX_APDU_LENGTH - MEMORY_OVERHEAD:
                raise MemoryReadNotAnswered(
                    f"{exc} while reading memory {address:#06x} ({count} byte(s)) "
                    f"[{self.diagnostic_context}]"
                ) from exc
            raise
        payload = telegram.payload
        if not isinstance(payload, expected):
            raise UnexpectedAnswer(f"no memory response for address {address:#06x}")
        assert isinstance(payload, MemoryResponse | UserMemoryResponse)
        if payload.address != address or payload.count != len(payload.data):
            raise UnexpectedAnswer(
                f"memory response address/count mismatch at {address:#06x}"
            )
        if len(payload.data) > count:
            raise UnexpectedAnswer(
                f"over-long memory response at {address:#06x}: "
                f"asked {count} got {len(payload.data)}"
            )
        return payload.data

    async def write_memory(
        self, address: int, data: bytes, *, verify: bool = False, user: bool = False
    ) -> None:
        """Write ``data`` starting at ``address``, chunked to the APDU length, with
        A_MemoryExtended_Write when the device takes it, else with A_Memory_Write below
        64 KiB and A_UserMemory_Write above. The user memory (``user``, an address space of
        its own) is written with A_UserMemory_Write at every address (KNX 3/3/7 3.5.6.3)."""
        if user:
            await self._write_standard(address, data, verify=verify, user=True)
            return
        if self.extended_memory:
            await self._with_fallback(
                lambda: self._write_extended(address, data),
                lambda: self._write_standard(address, data, verify=verify),
            )
            return
        await self._write_standard(address, data, verify=verify)

    def _optimistic_block(self, address: int, *, user: bool = False) -> int:
        """Octets an optimistic write compares per read (see :meth:`write_memory_optimistic`)."""
        apdu_block = (
            max(DEFAULT_MAX_APDU_LENGTH, self.max_apdu_length) - MEMORY_OVERHEAD
        )
        if user:
            return min(_OPTIMISTIC_USER_MEMORY_BLOCK, apdu_block)
        if self.extended_memory:
            return max(1, self.max_apdu_length - EXTENDED_MEMORY_OVERHEAD)
        if address >= _USER_MEMORY_BOUNDARY:
            return min(_OPTIMISTIC_USER_MEMORY_BLOCK, apdu_block)
        return min(_OPTIMISTIC_MEMORY_BLOCK, apdu_block)

    async def write_memory_optimistic(
        self, address: int, data: bytes, *, user: bool = False
    ) -> bool:
        """Write ``data`` at ``address`` only where the device differs, verified.

        The memory is read block by block; a block that differs is written from its first
        to its last differing octet, a block that matches is not written. Once at least 32
        octets were compared and more than a third of them differed, or four blocks in a row
        differed, the rest is written as a whole. Returns whether the write stayed
        optimistic to the end (``False`` once the rest was written as a whole). ``user``: in
        the user memory (see :meth:`write_memory`)."""
        block = self._optimistic_block(address, user=user)
        matched = mismatched = different_blocks = 0
        offset = 0
        while offset < len(data):
            size = min(block, len(data) - offset)
            planned = data[offset : offset + size]
            current = await self.read_memory(address + offset, size, user=user)
            differs = [current[i] != planned[i] for i in range(size)]
            mismatched += sum(differs)
            matched += size - sum(differs)
            if any(differs):
                first = differs.index(True)
                last = size - differs[::-1].index(True)
                await self.write_memory(
                    address + offset + first,
                    planned[first:last],
                    verify=True,
                    user=user,
                )
                different_blocks += 1
            else:
                different_blocks = 0
            offset += size
            if offset >= len(data):
                break
            if (
                matched + mismatched >= _OPTIMISTIC_MIN_COMPARED
                and 2 * mismatched > matched
            ) or different_blocks >= _OPTIMISTIC_MAX_DIFFERENT_BLOCKS:
                logger.info(
                    "optimistic write at %#06x: %d of %d octets differ, writing the rest "
                    "[%s]",
                    address,
                    mismatched,
                    matched + mismatched,
                    self.diagnostic_context,
                )
                await self.write_memory(
                    address + offset, data[offset:], verify=True, user=user
                )
                return False
        return True

    async def _write_extended(self, address: int, data: bytes) -> None:
        """Write with A_MemoryExtended_Write. Each block is confirmed by the device: a return
        code from 0x80 on is an error, and a confirmation with a CRC must match the CRC over
        the block's count, address and data. Nothing is read back."""
        self._validate_memory_range(address, len(data), _EXTENDED_MEMORY_END)
        offset = 0
        logger.debug("write_memory (extended): addr=%#08x len=%d", address, len(data))
        while offset < len(data):
            block = data[offset : offset + self._extended_chunk_size]
            await self._write_extended_block(address + offset, block)
            offset += len(block)
            if self.memory_written is not None:
                self.memory_written(len(block))

    async def _write_extended_block(self, address: int, block: bytes) -> None:
        """Write one block with A_MemoryExtended_Write and check its confirmation."""
        request = MemoryExtendedWrite(address=address, data=block)
        try:
            telegram = await self._retry_transient(
                lambda: self.connection.request(request, MemoryExtendedWriteResponse)
            )
        except ManagementConnectionError as exc:
            raise MemoryWriteNotAcknowledged(
                f"{exc} while writing memory {address:#08x} "
                f"({len(block)} byte(s)) [{self.diagnostic_context}]"
            ) from exc
        response = telegram.payload
        if not isinstance(response, MemoryExtendedWriteResponse):
            raise UnexpectedAnswer(f"no memory write response at {address:#08x}")
        if response.return_code >= _RETURN_CODE_ERROR:
            raise UnexpectedAnswer(
                f"memory write at {address:#08x} refused "
                f"(return code {response.return_code:#04x})"
            )
        if response.address != address:
            raise UnexpectedAnswer(
                f"memory write response address mismatch at {address:#08x}"
            )
        if response.return_code == _RETURN_CODE_SUCCESS_WITH_CRC:
            expected = segment_crc(
                bytes([len(block)]) + address.to_bytes(3, "big") + block
            )
            received = int.from_bytes(response.confirmation_data[:2], "big")
            if received != expected:
                raise CompareMismatch(
                    f"memory verification failed at {address:#08x}: "
                    f"CRC {received:04X} instead of {expected:04X}"
                )

    async def _write_standard(
        self, address: int, data: bytes, *, verify: bool = False, user: bool = False
    ) -> None:
        """Write with A_Memory_Write / A_UserMemory_Write (only the latter in the user
        memory, ``user``).

        With memory auto-verify enabled, consume and validate every write echo.
        Otherwise ``verify`` reads each block back and compares it immediately.
        """
        self._validate_memory_range(address, len(data))
        if data:
            self._block_count(address, len(data), user=user)
            if not self._memory_verify_known:
                await self.read_property(0, 14)
        offset = 0
        logger.debug(
            "write_memory: addr=%#06x len=%d verify=%s", address, len(data), verify
        )
        while offset < len(data):
            block_address = address + offset
            count = self._block_count(block_address, len(data) - offset, user=user)
            block = data[offset : offset + count]
            await self._write_block(block_address, block, user=user)
            if verify and not self.memory_auto_verify:
                read_back = await self._read_standard(
                    block_address, len(block), user=user
                )
                if read_back != block:
                    raise CompareMismatch(
                        f"memory verification failed at {block_address:#06x}: "
                        f"wrote {block.hex()} read {read_back.hex()}"
                    )
            offset += count
            if self.memory_written is not None:
                self.memory_written(count)

    @staticmethod
    def _validate_memory_range(
        address: int, size: int, end: int = _STANDARD_MEMORY_END
    ) -> None:
        """Refuse a range past ``end``: the 20-bit address of A_UserMemory_Read/Write, or
        the 24-bit one of the extended memory services."""
        if address < 0 or size < 0 or address + size > end:
            bits = 24 if end == _EXTENDED_MEMORY_END else 20
            raise VerificationError(
                f"memory range {address:#x}+{size} exceeds the {bits}-bit address space"
                + (
                    ""
                    if bits == 24
                    else " (the device's application does not declare the extended "
                    "memory services)"
                )
            )

    async def _retry_transient(self, send: Callable[[], Awaitable[_T]]) -> _T:
        """Retry a missing response for operations whose repetition is safe."""
        for attempt in range(_TRANSIENT_RETRIES + 1):
            try:
                return await send()
            except ManagementConnectionTimeout as exc:
                if (
                    isinstance(exc, ManagementAckTimeout)
                    or attempt >= _TRANSIENT_RETRIES
                ):
                    raise
                logger.debug(
                    "management response timeout [%s]; retry %d/%d. Cause: %s",
                    self.diagnostic_context,
                    attempt + 1,
                    _TRANSIENT_RETRIES,
                    exc,
                )
                await asyncio.sleep(_TRANSIENT_RETRY_DELAY)
        raise AssertionError("unreachable")

    async def _write_block(
        self, address: int, block: bytes, *, user: bool = False
    ) -> None:
        """Write one block via A_Memory_Write or A_UserMemory_Write by address, always via
        A_UserMemory_Write in the user memory (``user``)."""
        user = user or address >= _USER_MEMORY_BOUNDARY
        request = (
            UserMemoryWrite(address=address, data=block)
            if user
            else MemoryWrite(address=address, data=block)
        )
        try:
            if not self.memory_auto_verify:
                await self._retry_transient(lambda: self.connection.send_data(request))
                return
            expected = UserMemoryResponse if user else MemoryResponse
            telegram = await self._retry_transient(
                lambda: self.connection.request(request, expected)
            )
        except ManagementConnectionError as exc:
            raise MemoryWriteNotAcknowledged(
                f"{exc} while writing memory {address:#06x} ({len(block)} byte(s)) "
                f"[{self.diagnostic_context}]"
            ) from exc
        response = telegram.payload
        if (
            not isinstance(response, expected)
            or response.address != address
            or response.count != len(block)
            or len(response.data) != len(block)
        ):
            raise UnexpectedAnswer(f"memory write echo mismatch at {address:#06x}")
        if response.data != block:
            raise CompareMismatch(f"memory write echo mismatch at {address:#06x}")

    async def enable_memory_auto_verify(self) -> None:
        """Enable PID14 bit 2 on this connection and consume every write echo.

        A device that has no PID 14 (no answer, an empty or wrong-sized one, a rejected write)
        or does not take the bit keeps the read-back of each written block; it is not asked
        again until it restarts."""
        if self.memory_auto_verify or self._verify_mode_absent:
            return
        try:
            status = await self.read_property(0, 14, require_nonzero=True)
            if len(status) != 1:
                raise UnexpectedAnswer("invalid PID14 verify-mode control width")
            await self.write_property(0, 14, bytes([status[0] | 4]))
        except (DownloadError, ManagementConnectionError) as exc:
            logger.info(
                "verify mode not available, reading written memory back [%s]: %s",
                self.diagnostic_context,
                exc,
            )
            self.memory_auto_verify = False
            self._memory_verify_known = True
        if not self.memory_auto_verify:
            self._verify_mode_absent = True

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
        require_nonzero: bool = False,
    ) -> bytes:
        """Read a property; required image captures reject absent elements.

        An object past the one-octet index (see :func:`extended_object_index`) is read with
        A_PropertyExtValue_Read."""
        target = extended_object(object_index)
        if target is not None:
            return await self.read_property_ext(
                *target,
                property_id,
                count=count,
                start_index=start_index,
                require_nonzero=require_nonzero
                or property_id == load_state.PID_LOAD_STATE_CONTROL,
            )
        telegram = await self.connection.request(
            PropertyValueRead(
                object_index=object_index,
                property_id=property_id,
                count=count,
                start_index=start_index,
            ),
            PropertyValueResponse,
        )
        if require_nonzero or property_id == load_state.PID_LOAD_STATE_CONTROL:
            self._log_property_response(telegram.payload, "read")
        response = _validate_property_response(
            telegram.payload,
            object_index,
            property_id,
            "read",
            start_index=start_index,
            count=count,
            require_nonzero=require_nonzero
            or property_id == load_state.PID_LOAD_STATE_CONTROL,
        )
        if object_index == 0 and property_id == 14 and start_index == count == 1:
            if response.count == 0 or not response.data:
                self.memory_auto_verify = False
            elif len(response.data) == 1:
                self.memory_auto_verify = bool(response.data[0] & 4)
            else:
                raise UnexpectedAnswer("invalid PID14 verify-mode control width")
            self._memory_verify_known = True
        return response.data

    async def read_property_element_size(
        self, object_index: int, property_id: int
    ) -> int:
        """Element size of a property (A_PropertyDescription_Read, or
        A_PropertyExtDescription_Read for an object past the one-octet index)."""
        size, _ = await self.read_property_description(object_index, property_id)
        return size

    async def read_property_description(
        self, object_index: int, property_id: int
    ) -> tuple[int, int]:
        """Element size and maximum number of elements of a property
        (A_PropertyDescription_Read, or A_PropertyExtDescription_Read for an object past
        the one-octet index)."""
        return await self._read_property_layout(object_index, property_id)

    async def lacks_property(self, object_index: int, property_id: int) -> bool:
        """Whether the device tells that it has no such property: it describes it
        (A_PropertyDescription_Read) with no element at all. A property it only does not let
        read has a description. ``False`` when that is not known, as for an object past the
        one-octet index, which is not asked."""
        if extended_object(object_index) is not None:
            return False
        telegram = await self.connection.request(
            PropertyDescriptionRead(object_index=object_index, property_id=property_id),
            PropertyDescriptionResponse,
        )
        response = telegram.payload
        return (
            isinstance(response, PropertyDescriptionResponse)
            and response.object_index == object_index
            and response.property_id == property_id
            and response.max_count == 0
        )

    async def lacks_object(self, object_type: int, occurrence: int = 0) -> bool:
        """Whether the device tells that it has no such object: :meth:`locate_object` does not
        find it, and the first index without a known type holds no object, rather than one that
        does not let its type be read."""
        try:
            await self.locate_object(object_type, occurrence)
        except LoadStateError:
            end = next(
                (
                    index
                    for index in range(_MAX_OBJECT_INDEX + 1)
                    if self._object_types.get(index) is None
                    and not self._is_second_program_gap(index)
                ),
                None,
            )
            if end is None or not await self.lacks_property(end, PID_OBJECT_TYPE):
                return False
            # The scan went past it: whether nothing is there, the device tells as well.
            return not self._is_second_program_gap(
                _SECOND_PROGRAM_INDEX
            ) or await self.lacks_property(_SECOND_PROGRAM_INDEX, PID_OBJECT_TYPE)
        return False

    async def _read_property_layout(
        self, object_index: int, property_id: int, *, association_format: bool = False
    ) -> tuple[int, int]:
        from .property_layout import property_width

        target = extended_object(object_index)
        if target is not None:
            return await self.read_property_ext_description(*target, property_id)
        telegram = await self.connection.request(
            PropertyDescriptionRead(object_index=object_index, property_id=property_id),
            PropertyDescriptionResponse,
        )
        response = telegram.payload
        if (
            not isinstance(response, PropertyDescriptionResponse)
            or response.object_index != object_index
            or response.property_id != property_id
            or (not association_format and response.max_count == 0)
            or (
                association_format
                and response.pdt
                not in (
                    PropertyDataType.PDT_GENERIC_02,
                    PropertyDataType.PDT_GENERIC_04,
                )
            )
        ):
            raise UnexpectedAnswer(
                f"invalid property description for object {object_index} property "
                f"{property_id}: {response!r}"
            )
        return property_width(response.type_), response.max_count

    async def read_association_table_format(self) -> bool:
        """Whether the association table holds two octets per TSAP and ASAP.

        A System B Group Object Association Table is format 0 (one octet each,
        PDT_GENERIC_02) or format 1 (two octets each, PDT_GENERIC_04); the device
        tells which through the description of its PID_TABLE (KNX 3/5/1 4.17.5.2.5).
        Raises :class:`ImageError` with what the device answered when it does not tell, and the
        connection's error when it does not answer.
        """
        object_type = int(ASSOCIATION_TABLE_OBJECT_TYPE)
        try:
            index = await self.locate_object(ASSOCIATION_TABLE_OBJECT_TYPE)
        except DownloadError as exc:
            raise ImageError(
                f"could not locate the association table object (interface object type "
                f"{object_type}): {str(exc) or type(exc).__name__}"
            ) from exc
        pid = int(PID_TABLE)
        try:
            width, count = await self._read_property_layout(
                index, PID_TABLE, association_format=True
            )
        except DownloadError as exc:
            raise ImageError(
                f"no usable description of PID_TABLE ({pid}) of the association table "
                f"(object {index}), format 0 needs type PDT_GENERIC_02 (18) and format 1 "
                f"PDT_GENERIC_04 (20): {str(exc) or type(exc).__name__}"
            ) from exc
        wide = width == 4
        logger.debug(
            "association table object %d: PID_TABLE %d-octet elements (up to %d), "
            "format %d",
            index,
            width,
            count,
            1 if wide else 0,
        )
        return wide

    async def read_association_table_wide(self) -> bool | None:
        """:meth:`read_association_table_format`, ``None`` when the device does not tell or does
        not answer."""
        try:
            return await self.read_association_table_format()
        except (ImageError, ManagementConnectionError) as exc:
            logger.debug("association table format not readable: %s", exc)
            return None

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
        resend: bool = True,
    ) -> bytes:
        """Write a property value and return the resulting value.

        A_PropertyValue_Write is confirmed by A_PropertyValue_Response carrying
        the resulting value, so this waits for that response (via ``request``)
        rather than only the transport ACK - otherwise the buffered response
        would be mistaken for the answer to the next request.

        The element count is encoded in four bits and the data must fit the APDU,
        so a value spanning more than 15 elements or one frame is written in
        successive element ranges; the last response is returned.

        Ordinary unverified writes may accept a zero-element confirmation. Load
        control (PID 5) always requires a nonempty state response, independent of
        ``verify``.

        A write whose answer got lost is sent again, unless ``resend`` is False: for a property
        that starts something each time it is written. The caller then finds out itself whether
        the device took it.

        An object past the one-octet index (see :func:`extended_object_index`) is written
        with A_PropertyExtValue_WriteCon (WriteUnCon without ``verify``), see
        :meth:`_write_extended_object`.
        """
        target = extended_object(object_index)
        if target is not None:
            return await self._write_extended_object(
                target,
                property_id,
                data,
                count=count,
                start_index=start_index,
                verify=verify,
            )
        if count <= 0:
            raise VerificationError(
                f"property write for object {object_index} property {property_id} "
                "has a non-positive element count (an unresolved wildcard count is "
                "not supported)"
            )
        if count > 1 and len(data) % count:
            raise VerificationError(
                f"property data ({len(data)} octets) is not divisible by the "
                f"element count {count} for object {object_index} property {property_id}"
            )
        element_size = (len(data) // count) if count > 1 else len(data)
        per_frame = self.property_chunk_size(element_size)

        result = b""
        element = 0
        while element < count:
            frame_count = min(per_frame, count - element)
            frame_data = (
                data[element * element_size : (element + frame_count) * element_size]
                if element_size
                else data
            )
            result = await self._write_property_frame(
                object_index,
                property_id,
                frame_data,
                frame_count,
                start_index + element,
                require_nonzero=verify,
                resend=resend,
            )
            element += frame_count
        return result

    async def _write_extended_object(
        self,
        target: tuple[int, int],
        property_id: int,
        data: bytes,
        *,
        count: int,
        start_index: int,
        verify: bool,
    ) -> bytes:
        """Write a property of the object ``target`` (type, instance) over the extended
        property services. Their confirmation carries a return code only, so the resulting
        state of a load state control (PID 5, always confirmed) is read back; any other
        write returns ``data``."""
        load_control = property_id == load_state.PID_LOAD_STATE_CONTROL
        await self.write_property_ext(
            *target,
            property_id,
            data,
            count=count,
            start_index=start_index,
            verify=verify or load_control,
        )
        if load_control:
            return await self.read_property_ext(
                *target, property_id, require_nonzero=True
            )
        return data

    async def _write_property_frame(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        count: int,
        start_index: int,
        *,
        require_nonzero: bool = True,
        resend: bool = True,
    ) -> bytes:
        """Send a single A_PropertyValue_Write and return the resulting value."""
        logger.debug(
            "property write: %s object-index=%d pid=%d count=%d start-index=%d data=%s",
            self.diagnostic_context,
            object_index,
            property_id,
            count,
            start_index,
            data_text(property_id, data),
        )
        request = PropertyValueWrite(
            object_index=object_index,
            property_id=property_id,
            count=count,
            start_index=start_index,
            data=data,
        )
        try:
            if resend and _resend_is_safe(property_id, data):
                telegram = await self._retry_transient(
                    lambda: self.connection.request(request, PropertyValueResponse)
                )
            else:
                telegram = await self.connection.request(request, PropertyValueResponse)
        except ManagementConnectionError as exc:
            # Name the operation, which xknx does not. The error stays the same object: its type
            # tells what went wrong.
            exc.args = (
                f"{exc} while writing object {object_index} property {property_id} "
                f"({len(data)} byte(s), {count} element(s)) [{self.diagnostic_context}]",
            )
            raise
        self._log_property_response(telegram.payload, "write")
        response = _validate_property_response(
            telegram.payload,
            object_index,
            property_id,
            "write",
            start_index=start_index,
            count=count,
            require_nonzero=require_nonzero
            or property_id == load_state.PID_LOAD_STATE_CONTROL,
        )
        if (
            require_nonzero
            and property_id != load_state.PID_LOAD_STATE_CONTROL
            and response.data != data
        ):
            error_type = (
                CompareMismatch
                if len(response.data) == len(data)
                else VerificationError
            )
            raise error_type(
                f"property verification failed for object {object_index} property "
                f"{property_id}: write echo mismatch, wrote "
                f"{data_text(property_id, data)} "
                f"read {data_text(property_id, response.data)} [{self.diagnostic_context}]"
            )
        if (
            object_index == 0
            and property_id == 14
            and response.count
            and len(response.data) == 1
        ):
            self.memory_auto_verify = bool(response.data[0] & 4)
            self._memory_verify_known = True
        if response.count == 0:
            # NoVerify permits an empty ordinary property confirmation; this is
            # not evidence that the data was stored.
            logger.debug(
                "unverified property write: %s object-index=%d pid=%d "
                "zero-element confirmation accepted; storage not verified",
                self.diagnostic_context,
                object_index,
                property_id,
            )
        return response.data

    def _log_property_response(self, payload: APCI | None, operation: str) -> None:
        if isinstance(payload, PropertyValueResponse):
            logger.debug(
                "property %s response: %s object-index=%d pid=%d count=%d start-index=%d data=%s",
                operation,
                self.diagnostic_context,
                payload.object_index,
                payload.property_id,
                payload.count,
                payload.start_index,
                data_text(payload.property_id, payload.data),
            )
        else:
            logger.debug(
                "property %s response: %s unexpected=%s",
                operation,
                self.diagnostic_context,
                payload_text(payload),
            )

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        """Call a Function Property and return the resulting state.

        A_FunctionPropertyCommand invokes a use-case specific function on an
        interface object and is confirmed by A_FunctionPropertyState_Response
        carrying a return code and the resulting state (KNX Standard v3.0.0,
        3/3/7 section 3.4.7.1). A non-zero return code means the device rejected
        the command. An object past the one-octet index (see
        :func:`extended_object_index`) takes A_FunctionPropertyExtCommand (3.4.8.1).
        """
        target = extended_object(object_index)
        if target is not None:
            return await self._extended_function_property(
                FunctionPropertyExtCommand(
                    interface_object_type=target[0],
                    object_instance=target[1],
                    property_id=property_id,
                    data=data,
                )
            )
        telegram = await self.connection.request(
            FunctionPropertyCommand(
                object_index=object_index, property_id=property_id, data=data
            ),
            FunctionPropertyStateResponse,
        )
        return self._function_property_result(telegram, object_index, property_id)

    async def read_function_property(
        self, object_index: int, property_id: int
    ) -> bytes:
        """Read a Function Property state and return it.

        A_FunctionPropertyState_Read reads the state of a function property and is
        answered by A_FunctionPropertyState_Response (KNX Standard v3.0.0, 3/3/7
        section 3.4.7.2). An object past the one-octet index (see
        :func:`extended_object_index`) takes A_FunctionPropertyExtState_Read (3.4.8.2).
        """
        target = extended_object(object_index)
        if target is not None:
            return await self._extended_function_property(
                FunctionPropertyExtStateRead(
                    interface_object_type=target[0],
                    object_instance=target[1],
                    property_id=property_id,
                )
            )
        telegram = await self.connection.request(
            FunctionPropertyStateRead(
                object_index=object_index, property_id=property_id
            ),
            FunctionPropertyStateResponse,
        )
        return self._function_property_result(telegram, object_index, property_id)

    async def _extended_function_property(
        self, request: FunctionPropertyExtCommand | FunctionPropertyExtStateRead
    ) -> bytes:
        """Send an extended Function Property command or state read and return the state of
        its A_FunctionPropertyExtState_Response; a return code other than E_SUCCESS means the
        device rejected it."""
        target = (
            f"object type {request.interface_object_type} instance "
            f"{request.object_instance} property {request.property_id}"
        )
        telegram = await self.connection.request(
            request, FunctionPropertyExtStateResponse
        )
        payload = telegram.payload
        if (
            not isinstance(payload, FunctionPropertyExtStateResponse)
            or payload.interface_object_type != request.interface_object_type
            or payload.object_instance != request.object_instance
            or payload.property_id != request.property_id
        ):
            raise UnexpectedAnswer(f"no function property response for {target}")
        if payload.return_code != ReturnCode.E_SUCCESS:
            code = payload.return_code
            # a code only this function defines comes as a number
            name = f"{code:#04x}" if isinstance(code, int) else code.name
            raise LoadStateError(f"function property {target} returned {name}")
        return payload.data

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        """Return the result octets unchanged, including an empty response. An object past the
        one-octet index (see :func:`extended_object_index`) takes A_FunctionPropertyExtCommand
        or A_FunctionPropertyExtState_Read; its return code comes first all the same."""
        target = extended_object(object_index)
        if target is not None:
            return await self._extended_function_property_raw(
                target, property_id, data, command=command
            )
        request: APCI = (
            FunctionPropertyCommand(
                object_index=object_index, property_id=property_id, data=data
            )
            if command
            else FunctionPropertyStateRead(
                object_index=object_index, property_id=property_id, data=data
            )
        )
        telegram = await self.connection.request(request, FunctionPropertyStateResponse)
        payload = telegram.payload
        if not isinstance(payload, FunctionPropertyStateResponse):
            raise UnexpectedAnswer(
                f"no function property response for object {object_index} "
                f"property {property_id}"
            )
        if payload.return_code is None:
            return b""
        return bytes([payload.return_code]) + payload.data

    async def _extended_function_property_raw(
        self, target: tuple[int, int], property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        """:meth:`function_property_raw` over the extended services, for object type and
        instance ``target``."""
        object_type, instance = target
        request: FunctionPropertyExtCommand | FunctionPropertyExtStateRead = (
            FunctionPropertyExtCommand(
                interface_object_type=object_type,
                object_instance=instance,
                property_id=property_id,
                data=data,
            )
            if command
            else FunctionPropertyExtStateRead(
                interface_object_type=object_type,
                object_instance=instance,
                property_id=property_id,
                data=data,
            )
        )
        telegram = await self.connection.request(
            request, FunctionPropertyExtStateResponse
        )
        payload = telegram.payload
        if (
            not isinstance(payload, FunctionPropertyExtStateResponse)
            or payload.interface_object_type != object_type
            or payload.object_instance != instance
            or payload.property_id != property_id
        ):
            raise UnexpectedAnswer(
                f"no function property response for object type {object_type} "
                f"instance {instance} property {property_id}"
            )
        # an enum member, or a function-specific code as an int
        raw = payload.return_code
        code: int = raw if isinstance(raw, int) else raw.value
        return bytes([code]) + payload.data

    async def read_user_memory(self, address: int, size: int) -> bytes:
        """Read ``size`` octets of the user memory with A_UserMemory_Read, whatever the
        address (see :meth:`read_memory`)."""
        return await self.read_memory(address, size, user=True)

    async def write_user_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        """Write ``data`` to the user memory with A_UserMemory_Write, whatever the address
        (see :meth:`write_memory`)."""
        await self.write_memory(address, data, verify=verify, user=True)

    async def read_filter_table(self, address: int, size: int) -> bytes:
        """Read ``size`` octets of a coupler's filter table from ``address``.

        The filter table is an address space of its own (``AddressSpace="LcFilter"``), reached
        with A_FilterTable_Open and then A_FilterTable_Read (KNX 3/3/7 3.6; DM_LCExtMemRead,
        KNX 3/5/2). The memory services do not reach it: a coupler answers an A_Memory_Read
        of these addresses with no octets.
        """
        logger.debug("read_filter_table: addr=%#06x size=%d", address, size)
        await self._open_filter_table()
        result = bytearray()
        while len(result) < size:
            block_address = address + len(result)
            count = min(_FILTER_TABLE_BLOCK, size - len(result))
            result.extend(await self._read_filter_table_block(block_address, count))
        return bytes(result)

    async def write_filter_table(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        """Write ``data`` to a coupler's filter table at ``address``: with
        A_MemoryExtended_Write when the coupler takes it, as ETS does, else with
        A_FilterTable_Open and then A_FilterTable_Write (see :meth:`read_filter_table`)."""
        if self.extended_memory:
            await self._with_fallback(
                lambda: self._write_extended(address, data),
                lambda: self._write_filter_table(address, data, verify=verify),
            )
            return
        await self._write_filter_table(address, data, verify=verify)

    async def _write_filter_table(
        self, address: int, data: bytes, *, verify: bool
    ) -> None:
        """Write ``data`` to a coupler's filter table with the A_FilterTable services.

        In verify mode (PID14 bit 2) the coupler answers each write with an
        A_FilterTable_Response echoing it, which is consumed and compared. Otherwise
        ``verify`` reads each block back and compares it."""
        logger.debug(
            "write_filter_table: addr=%#06x len=%d verify=%s",
            address,
            len(data),
            verify,
        )
        if data and not self._memory_verify_known:
            await self.read_property(0, 14)
        await self._open_filter_table()
        for offset in range(0, len(data), _FILTER_TABLE_BLOCK):
            block_address = address + offset
            block = data[offset : offset + _FILTER_TABLE_BLOCK]
            await self._write_filter_table_block(block_address, block)
            if verify and not self.memory_auto_verify:
                read_back = await self._read_filter_table_block(
                    block_address, len(block)
                )
                if read_back != block:
                    raise CompareMismatch(
                        f"filter table verification failed at {block_address:#06x}: "
                        f"wrote {block.hex()} read {read_back.hex()}"
                    )
            if self.memory_written is not None:
                self.memory_written(len(block))

    async def _write_filter_table_block(self, address: int, block: bytes) -> None:
        """Write one block of the filter table, taking the coupler's echo in verify mode
        (as :meth:`_write_block` does for memory)."""
        request = FilterTableWrite(filter_table_address=address, data=block)
        try:
            if not self.memory_auto_verify:
                await self._retry_transient(lambda: self.connection.send_data(request))
                return
            telegram = await self._retry_transient(
                lambda: self.connection.request(request, FilterTableResponse)
            )
        except ManagementConnectionError as exc:
            raise MemoryWriteNotAcknowledged(
                f"{exc} while writing the filter table at {address:#06x} "
                f"({len(block)} byte(s)) [{self.diagnostic_context}]"
            ) from exc
        response = telegram.payload
        if (
            not isinstance(response, FilterTableResponse)
            or response.filter_table_address != address
            or len(response.data) != len(block)
        ):
            raise UnexpectedAnswer(
                f"filter table write echo mismatch at {address:#06x}"
            )
        if response.data != block:
            raise CompareMismatch(f"filter table write echo mismatch at {address:#06x}")

    async def _open_filter_table(self) -> None:
        """Send A_FilterTable_Open, which a coupler needs before it serves its filter table.
        It has no response; the transport layer's acknowledgement is all there is."""
        await self._retry_transient(
            lambda: self.connection.send_data(FilterTableOpen())
        )

    async def _read_filter_table_block(self, address: int, count: int) -> bytes:
        """Read one block of the filter table. Unlike a memory read, a short reply is an
        error: the coupler answers a read it cannot serve with no octets."""
        request = FilterTableRead(filter_table_address=address, number=count)
        telegram = await self._retry_transient(
            lambda: self.connection.request(request, FilterTableResponse)
        )
        payload = telegram.payload
        if (
            not isinstance(payload, FilterTableResponse)
            or payload.filter_table_address != address
            or payload.number != len(payload.data)
        ):
            raise UnexpectedAnswer(
                f"no filter table response for address {address:#06x}"
            )
        if len(payload.data) != count:
            raise UnexpectedAnswer(
                f"filter table read refused at {address:#06x}: "
                f"asked {count} got {len(payload.data)}"
            )
        return payload.data

    @staticmethod
    def _function_property_result(
        telegram: Telegram, object_index: int, property_id: int
    ) -> bytes:
        """Validate a Function Property response and return its state data."""
        payload = telegram.payload
        if not isinstance(payload, FunctionPropertyStateResponse):
            raise UnexpectedAnswer(
                f"no function property response for object {object_index} "
                f"property {property_id}"
            )
        if payload.return_code is None:
            raise UnexpectedAnswer(
                f"no function property return code for object {object_index} "
                f"property {property_id}"
            )
        if payload.return_code != 0:
            raise LoadStateError(
                f"function property {property_id} on object {object_index} "
                f"returned error code {payload.return_code:#04x}"
            )
        return payload.data

    async def read_table_reference(self, object_index: int) -> int:
        """Read the base address of a loaded part's memory segment, for an access outside
        a load procedure (a preview, a read-back).

        A zero reference stands for no segment (an unloaded part, or a failed allocation,
        KNX 3/5/3 3.5.1.2) - unless the part is loaded: some devices place a segment at
        address 0 (the PEI program of an MV-07B0 switch actuator reports a zero reference
        with its segment loaded and listed in its memory control block). So a zero reference
        is the base 0 in the load state Loaded and raises :class:`SegmentNotAllocated` in
        any other, or when the object tells no load state.
        """
        reference = await self.read_relative_base(object_index)
        if reference:
            return reference
        try:
            state = await self.read_load_state(object_index)
        except (LoadStateError, VerificationError) as error:
            raise SegmentNotAllocated(
                f"object {object_index} reports a zero table reference and no load "
                "state (segment not allocated)"
            ) from error
        if state is not load_state.LoadState.LOADED:
            raise SegmentNotAllocated(
                f"object {object_index} reports a zero table reference in the load "
                f"state {state.name.lower()} (segment not allocated)"
            )
        return 0

    async def read_relative_base(self, object_index: int) -> int:
        """Read an object's table reference (PID_TABLE_REFERENCE) as the device reports it,
        zero included: the base of the relative memory a load procedure writes and reads.

        Whether an allocation succeeded is told by the load state machine (the allocation's
        load event checks it), not by the reference (the System B procedures of KNX 3/5/3
        3.9.3.4 to 3.9.3.6), so a zero reference is used as the base 0 it reports.

        The reference width depends on the realisation type - 2 octets for the
        memory-mapped BCU/System 7 families, 4 octets (PDT_GENERIC_04, KNX 3/5/1
        4.2.7) for System B - so the raw value is taken as-is rather than fixed
        to one width.
        """
        data = await self.read_property(
            object_index, PID_TABLE_REFERENCE, require_nonzero=True
        )
        if not data:
            raise UnexpectedAnswer(f"empty table reference for object {object_index}")
        if len(data) not in (2, 4) or (
            self.table_reference_width is not None
            and len(data) != self.table_reference_width
        ):
            raise UnexpectedAnswer(
                f"invalid table reference width {len(data)} for object {object_index}"
            )
        reference = int.from_bytes(data, "big")
        logger.debug("table reference: object=%d base=%#06x", object_index, reference)
        return reference

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int:
        """Resolve the object index of the ``occurrence``-th object of a type.

        ``occurrence`` is zero-based, matching the product application program XML (``Occurrence="0"``
        is the first instance). Scans interface objects reading ``PID_OBJECT_TYPE``
        until the requested occurrence is found. Cached per programmer instance.

        Each object tells its own type; the device object's ``PID_IO_LIST`` is only used
        from the first object whose type cannot be read on. A list that does not match
        the objects (e.g. one missing an entry) therefore never leads to a wrong object.
        A System B device whose device object tells neither has the objects of its mask. One
        without a second application program has nothing at that one's index; its other objects
        follow all the same.

        A device with an object at every one-octet index can hold more than that index
        reaches: an object of the type not found there is then looked for by object type and
        instance (``occurrence`` + 1) over the extended property services, and gets an index
        of :func:`extended_object_index` that the property methods address over those services.
        The Security Interface Object is looked for that way on every device whose one-octet
        indexes do not show it.
        """
        cached = self._object_index_cache.get((object_type, occurrence))
        if cached is not None:
            return cached
        index = await self._scan_objects(object_type, occurrence)
        if index is None and (
            self._object_types.get(_MAX_OBJECT_INDEX) is not None
            or object_type == _SECURITY_OBJECT_TYPE
        ):
            index = await self._locate_extended_object(object_type, occurrence + 1)
        if index is None:
            missing = (
                f"interface object type {object_type} occurrence {occurrence} not found"
            )
            for unclear, error in self._unclear_objects.items():
                raise LoadStateError(
                    f"{missing}: the type of object {unclear} could not be read ({error})"
                ) from error
            raise InterfaceObjectNotFound(missing)
        self._object_index_cache[(object_type, occurrence)] = index
        return index

    async def _locate_extended_object(
        self, object_type: int, instance: int
    ) -> int | None:
        """The index of :func:`extended_object_index` for the ``instance``-th object of a type,
        when the device has it: it answers the object's type over the extended property
        services."""
        if instance > _MAX_OBJECT_INSTANCE:
            return None
        try:
            data = await self.read_property_ext(object_type, instance, PID_OBJECT_TYPE)
        except (VerificationError, DownloadError) as error:
            raise LoadStateError(
                f"interface object type {object_type} instance {instance} could not be "
                f"looked for ({error})"
            ) from error
        if not data:
            return None
        if len(data) < 2 or int.from_bytes(data[:2], "big") != object_type:
            raise LoadStateError(
                f"interface object type {object_type} instance {instance} answered "
                f"with the type {data.hex()}"
            )
        return extended_object_index(object_type, instance)

    async def _scan_objects(self, object_type: int, occurrence: int) -> int | None:
        """The one-octet index of the ``occurrence``-th object of a type, ``None`` when no
        object up to the last index or the last object is one (see :meth:`locate_object`)."""
        ordinal = 0
        for index in range(_MAX_OBJECT_INDEX + 1):
            if index not in self._object_types and not await self._read_object_type(
                index
            ):
                # Past the last object, or an object without a readable type.
                if (
                    index == _SECOND_PROGRAM_INDEX
                    and await self.read_device_descriptor() & 0x0FFF == 0x07B0
                ):
                    await self._read_object_type(index + 1)
                await self._read_io_list()
                if index == 0 and 0 not in self._object_types:
                    await self._take_mask_object_types()
                self._object_types.setdefault(index, None)
            found_type = self._object_types[index]
            if found_type is None:
                if self._is_second_program_gap(index):
                    continue
                break
            if found_type == object_type:
                if ordinal == occurrence:
                    return index
                ordinal += 1
        return None

    async def _read_object_type(self, index: int) -> bool:
        """Read the type of the object at ``index``; ``False`` when it tells none."""
        try:
            data = await self.read_property(index, PID_OBJECT_TYPE)
        except (VerificationError, DownloadError) as error:
            self._unclear_objects[index] = error
            return False
        if not data:
            return False
        if len(data) < 2:
            self._unclear_objects[index] = UnexpectedAnswer(
                f"object {index} told its type in {len(data)} octet"
            )
            return False
        self._object_types[index] = int.from_bytes(data[:2], "big")
        return True

    def _is_second_program_gap(self, index: int) -> bool:
        """Whether ``index`` is that of a second application program which tells no type, while
        the objects go on after it: mostly the device has none."""
        return (
            index == _SECOND_PROGRAM_INDEX
            and self._object_types.get(index) is None
            and self._object_types.get(index + 1) is not None
        )

    async def _take_mask_object_types(self) -> None:
        """Take the object types of a System B mask, whose object indices are fixed.

        Used when the device object tells no type: such a device was seen to report each
        other object's index as its type (3 for the group object table, 4 for the
        application program), so those are not read either.
        """
        if await self.read_device_descriptor() & 0x0FFF == 0x07B0:
            self._object_types.update(_SYSTEM_B_OBJECT_TYPES)
            self._object_types[len(_SYSTEM_B_OBJECT_TYPES)] = None

    async def _read_io_list(self) -> None:
        """Take the object types from the device object's PID_IO_LIST, when it has one,
        for the objects whose type is not known yet.

        The list names the type of every interface object in index order, including
        objects whose PID_OBJECT_TYPE cannot be read, which would end the scan early.
        """
        if self._io_list_read:
            return
        self._io_list_read = True
        try:
            data = await self.read_property(0, PID_IO_LIST, start_index=0)
            if len(data) != 2:
                return
            total = int.from_bytes(data, "big")
            # Two octets per element after the six octet property response header.
            chunk = max(
                1, min(15, (self.max_apdu_length - self.apdu_overhead - 6) // 2)
            )
            types: list[int] = []
            for start in range(1, total + 1, chunk):
                count = min(chunk, total - start + 1)
                elements = await self.read_property(
                    0, PID_IO_LIST, count=count, start_index=start
                )
                if len(elements) != 2 * count:
                    return
                types.extend(
                    int.from_bytes(elements[i : i + 2], "big")
                    for i in range(0, len(elements), 2)
                )
        except (DownloadError, ManagementConnectionError) as exc:
            logger.debug("io list not readable: %s", exc)
            return
        logger.debug("io list: %s", [f"{t:#06x}" for t in types])
        listed: list[int | None] = [*types]
        if self._is_second_program_gap(_SECOND_PROGRAM_INDEX) and types[
            _SECOND_PROGRAM_INDEX : _SECOND_PROGRAM_INDEX + 1
        ] == [self._object_types[_SECOND_PROGRAM_INDEX + 1]]:
            # The list leaves the missing second application program out: the next object's
            # type follows at once.
            listed.insert(_SECOND_PROGRAM_INDEX, None)
        for index, listed_type in enumerate(listed):
            self._object_types.setdefault(index, listed_type)
        self._object_types.setdefault(len(listed), None)

    async def read_load_state(self, object_index: int) -> load_state.LoadState:
        """Read the current state of an object's Load State Machine."""
        data = await self.read_property(object_index, load_state.PID_LOAD_STATE_CONTROL)
        if not data:
            raise LoadStateError(f"empty load state for object {object_index}")
        state = _decode_load_state(data[0], object_index)
        logger.debug(
            "load state read: %s object-index=%d data=%s state=%s",
            self.diagnostic_context,
            object_index,
            data.hex(),
            state.name,
        )
        return state

    async def send_load_event(
        self,
        object_index: int,
        event: bytes,
        expected: load_state.LoadState,
        *,
        also_accept: load_state.LoadState | None = None,
        timeout: float | None = None,
        poll_interval: float | None = None,
    ) -> None:
        """Write a load event and verify the machine reaches ``expected``.

        ``LOAD_COMPLETE`` triggers a checksum calculation that can take a while,
        and a device may report a transient ``UNLOADING``/``LOAD_COMPLETING``
        state first, so the state is read again at once and then every
        ``poll_interval`` seconds, until ``timeout`` seconds after the event.
        ``also_accept`` permits an alternative result for a specific control,
        such as ``LOADED`` after ``LdCtrlLoad`` on devices that skip ``LOADING``.
        """
        accepted = (expected,) if also_accept is None else (expected, also_accept)
        target = " or ".join(state.name for state in accepted)
        logger.debug(
            "send_load_event: %s object-index=%d event=%s expected=%s",
            self.diagnostic_context,
            object_index,
            event.hex(),
            target,
        )
        deadline = time.monotonic() + (
            LOAD_STATE_TIMEOUT if timeout is None else timeout
        )
        resulting = await self.write_property(
            object_index, load_state.PID_LOAD_STATE_CONTROL, event
        )
        state = _decode_load_state(resulting[0], object_index)
        logger.debug(
            "send_load_event: %s object-index=%d target=%s initial=%s",
            self.diagnostic_context,
            object_index,
            target,
            state.name,
        )
        await self._poll_load_state(
            state,
            accepted,
            target,
            object_index,
            deadline=deadline,
            poll_interval=LOAD_STATE_POLL_INTERVAL
            if poll_interval is None
            else poll_interval,
            read=lambda: self.read_load_state(object_index),
            log_prefix="load state poll",
        )

    async def _poll_load_state(
        self,
        state: load_state.LoadState,
        accepted: tuple[load_state.LoadState, ...],
        target: str,
        object_index: int,
        *,
        deadline: float,
        poll_interval: float,
        read: Callable[[], Awaitable[load_state.LoadState]],
        log_prefix: str,
        read_at_once: bool = True,
    ) -> None:
        """Poll ``read`` until ``state`` reaches ``accepted``, shared by the property
        (``send_load_event``) and memory-mapped (``send_memory_load_event``) transports: every
        ``poll_interval`` seconds (the first time at once with ``read_at_once``), until the
        ``time.monotonic()`` ``deadline``."""
        poll = 0
        while state not in accepted:
            if state == load_state.LoadState.ERROR:
                raise LoadStateMachineInError(object_index, target)
            if time.monotonic() >= deadline:
                break
            if poll or not read_at_once:
                await asyncio.sleep(poll_interval)
            poll += 1
            state = await read()
            logger.debug(
                "%s: %s object-index=%d poll=%d state=%s expected=%s",
                log_prefix,
                self.diagnostic_context,
                object_index,
                poll,
                state.name,
                target,
            )
        if state not in accepted:
            raise LoadStateError(
                f"object {object_index} did not reach {target}, last state {state.name}"
            )

    async def read_memory_load_state(
        self, address: int, object_index: int, *, once: bool = False
    ) -> load_state.LoadState:
        """Read a memory-mapped Load State Machine status byte; with ``once`` in a single
        telegram, not asked again when no response comes."""
        if once:
            data = await self._read_block(address, 1, repeat=False)
        else:
            data = await self.read_memory(address, 1)
        if not data:
            raise LoadStateError(
                f"empty load state at {address:#06x} for object {object_index}"
            )
        state = _decode_load_state(data[0], object_index)
        logger.debug(
            "memory load state read: %s object-index=%d addr=%#06x data=%s state=%s",
            self.diagnostic_context,
            object_index,
            address,
            data.hex(),
            state.name,
        )
        return state

    async def send_memory_load_event(
        self,
        object_index: int,
        control_address: int,
        status_address: int | None,
        event: bytes,
        expected: load_state.LoadState,
        *,
        also_accept: load_state.LoadState | None = None,
        timeout: float | None = None,
        poll_interval: float | None = None,
        settle: float | None = None,
    ) -> None:
        """Write an 11-octet M112 load-control record and poll the status byte.

        The control address is write-only shared memory; do not use
        ``write_memory`` (PID 14 probe / optional read-back). The record must
        fit a single classic memory telegram. ``status_address`` is omitted when
        the mask has no LoadStatus resource for this LSM (PEI on MV-0701); the
        write is then taken as complete after the transport ACK. Otherwise the
        status byte is read ``settle`` seconds after the write, then every
        ``poll_interval`` seconds until ``timeout`` seconds after the write.
        """
        record = load_state.memory_mapped_control(object_index, event)
        if self.memory_chunk_size < len(record):
            raise VerificationError(
                f"memory-mapped load control ({len(record)} octets) does not fit "
                f"the memory chunk ({self.memory_chunk_size})"
            )
        accepted = (expected,) if also_accept is None else (expected, also_accept)
        target = " or ".join(state.name for state in accepted)
        logger.debug(
            "send_memory_load_event: %s object-index=%d addr=%#06x event=%s "
            "record=%s expected=%s",
            self.diagnostic_context,
            object_index,
            control_address,
            event.hex(),
            record.hex(),
            target,
        )
        deadline = time.monotonic() + (
            LOAD_STATE_TIMEOUT if timeout is None else timeout
        )
        await self._write_block(control_address, record)
        if status_address is None:
            return
        await asyncio.sleep(_MEMORY_LOAD_CONTROL_SETTLE if settle is None else settle)
        state = await self.read_memory_load_state(status_address, object_index)
        await self._poll_load_state(
            state,
            accepted,
            target,
            object_index,
            deadline=deadline,
            poll_interval=LOAD_STATE_POLL_INTERVAL
            if poll_interval is None
            else poll_interval,
            read=lambda: self.read_memory_load_state(status_address, object_index),
            log_prefix="memory load state poll",
            read_at_once=False,
        )

    async def restart(self) -> RestartUnconfirmed | None:
        """Restart the device (also closes the transport connection). Returns None when it
        restarted, else why that is not known.

        Sent without requiring a transport ACK on purpose: a Basic Restart has
        no application-layer response and the device tears the connection down
        immediately, so it often restarts before (or instead of) ACKing. The
        connection-oriented confirmation the standard mentions (3/3/7 3.4.2.2) is
        therefore not relied upon; the transport finds out whether the device got the
        restart, and :class:`.RestartNotTaken` is raised when it did not (see
        ``send_restart`` in :mod:`.management_transport`; without a transport connection,
        as on KNX RF, nothing tells). A Master Reset, which *is* application-layer
        confirmed, uses the response path.
        """
        logger.debug("restart: sending Basic Restart (no ACK)")
        unconfirmed: RestartUnconfirmed | None = None
        try:
            await self.connection.send_data(Restart(), wait_for_ack=False)
        except RestartUnconfirmed as exc:
            logger.warning("%s", exc)
            unconfirmed = exc
        self.memory_auto_verify = False
        self._memory_verify_known = False
        self._verify_mode_absent = False
        return unconfirmed

    async def master_reset(
        self, erase_code: int, channel_number: int, *, must_be_sent: bool = False
    ) -> int | None:
        """Perform a Master Reset and return the device's process time in seconds, or
        None when the device restarted without confirming it.

        A Master Reset is an A_Restart with restart_type = 1, carrying an erase
        code and channel number (KNX Standard v3.0.0, 3/3/7 section 3.4.2.2; the
        erase codes are defined with DM_Restart in 3/5/2). Unlike a Basic Restart
        it is confirmed at the application layer by A_Restart_Master_Reset_Response
        with an error code and the process time the device needs before it is
        reachable again. A non-zero error code means the device refused the reset.
        The device restarts afterwards, tearing down the connection.

        A device that does not confirm it (see :func:`.master_reset.request_master_reset`), or
        that the reset could not be sent to, is taken as restarting, and the load controls that
        follow verify it. With ``must_be_sent`` (an unload, where none do) one that could not be
        sent raises.
        """
        try:
            result = await request_master_reset(
                self.connection, erase_code, channel_number
            )
        except ManagementConnectionError as exc:
            if must_be_sent:
                raise
            logger.warning("master reset not sent: %s", exc)
            result = MasterResetResult(confirmed=False)
        self.memory_auto_verify = False
        self._memory_verify_known = False
        self._verify_mode_absent = False
        return result.process_time


def _resend_is_safe(property_id: int, data: bytes) -> bool:
    """Whether a property write may be sent again after its ACK or response got lost.

    A value written twice is the same value, and a load state event the device already
    took leaves its state where it is (unloading an unloaded part, completing a loaded
    one); the caller checks the resulting state either way. Only additional load controls
    act each time they arrive - a second segment allocation would allocate again - so
    they are sent once.
    """
    return not (
        property_id == load_state.PID_LOAD_STATE_CONTROL
        and data[:1] == bytes([load_state.LoadEvent.ADDITIONAL])
    )


def _validate_property_response(
    payload: APCI | None,
    object_index: int,
    property_id: int,
    operation: str,
    *,
    start_index: int,
    count: int,
    require_nonzero: bool = False,
) -> PropertyValueResponse:
    """Return the response, or raise if it is missing or mismatched.

    A response echoes the addressed object and property; a differing echo means a
    stale/buffered telegram was mistaken for the answer. With ``require_nonzero``
    a count (nr_of_elem) of 0 is treated as the device rejecting the access (KNX
    3/3/7 3.4.4.1/3.4.4.2). Ordinary reads leave it off: object location and
    APDU-length negotiation tolerate absent properties. PID 5 reads/writes always
    require a nonzero count and state data. Element addressing must match too.
    """
    if not isinstance(payload, PropertyValueResponse):
        raise UnexpectedAnswer(
            f"no property {operation} response for object {object_index} "
            f"property {property_id}, got {payload_text(payload)}"
        )
    if payload.object_index != object_index or payload.property_id != property_id:
        raise UnexpectedAnswer(
            f"property {operation} response addresses object "
            f"{payload.object_index} property {payload.property_id}, "
            f"expected object {object_index} property {property_id}"
        )
    if payload.start_index != start_index:
        raise UnexpectedAnswer(
            f"property {operation} response start index {payload.start_index}, "
            f"expected {start_index} for object {object_index} property {property_id}"
        )
    if payload.count != count and payload.count != 0:
        raise UnexpectedAnswer(
            f"property {operation} response element count {payload.count}, "
            f"expected {count} for object {object_index} property {property_id}"
        )
    if require_nonzero and payload.count == 0:
        raise PropertyAccessRejected(
            f"device rejected property {operation}: object {object_index} "
            f"property {property_id} returned 0 elements",
            error_code=RESOURCE_READ_PROTECTED_ERROR
            if operation == "read"
            else RESOURCE_WRITE_PROTECTED_ERROR,
        )
    if property_id == load_state.PID_LOAD_STATE_CONTROL:
        if not payload.data:
            raise LoadStateError(f"empty load state response for object {object_index}")
        _decode_load_state(payload.data[0], object_index)
    return payload


def _decode_load_state(value: int, object_index: int) -> load_state.LoadState:
    """Map a raw load state octet to :class:`LoadState`, erroring on unknowns."""
    try:
        return load_state.LoadState(value)
    except ValueError as exc:
        raise UnknownLoadState(value, object_index) from exc
