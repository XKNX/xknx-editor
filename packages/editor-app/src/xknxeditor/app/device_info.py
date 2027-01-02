"""Read a device's identity, load states and programmed group communication over the bus.

All reads are read-only and best-effort: a property the device does not expose (or a read that
fails) leaves its field ``None`` instead of failing the whole readout. Only a device that no
longer keeps a connection fails it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import functools
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknx.dpt.dpt_217 import DPTVersion
from xknx.dpt.payload import DPTArray
from xknx.exceptions import ManagementConnectionRefused, XKNXException
from xknx.profile.const import (
    ResourceDevicePropertyId,
    ResourceGenericPropertyId,
    ResourceObjectType,
)

from xknxeditor.app.device import flag_letter, object_size_text
from xknxeditor.download.errors import DownloadError, MemoryReadNotAnswered
from xknxeditor.download.load_state import LoadState

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from xknx import XKNX

    from xknxeditor.app.device import Device
    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.programmer import BusConnection, ConnectionManager
    from xknxeditor.prod import Application
    from xknxeditor.recover import AppId, RawGroupCommunication
    from xknxeditor.recover.tables_decode import DecodedGroupObject

_APPLICATION_ID = re.compile(r"(M-[0-9A-F]{4})_A-([0-9A-F]{4})-([0-9A-F]{2})")
# Group object flags in display order: read, write, communication, transmit, update, init.
_FLAG_ORDER = ("read", "write", "communication", "transmit", "update", "read_on_init")
# After so many new connections in a row that gave no value, the device is taken to end them all. A
# device may lack four of the device object's properties in a row.
_CONNECTIONS_IN_VAIN = 5


@dataclass(frozen=True, slots=True)
class GroupObjectInfo:
    number: int
    size: str | None
    flags: str | None
    group_addresses: tuple[int, ...]


@dataclass(slots=True)
class DeviceInfo:
    individual_address: str
    mask_version: int | None = None
    manufacturer_id: int | None = None
    order_number: bytes | None = None
    serial_number: bytes | None = None
    hardware_type: bytes | None = None
    firmware_version: int | None = None
    programming_mode: bool | None = None
    error_code: int | None = None
    application: AppId | None = None
    application_load_state: LoadState | None = None
    address_table_load_state: LoadState | None = None
    association_table_load_state: LoadState | None = None
    group_object_table_load_state: LoadState | None = None
    # Only of a coupler.
    filter_table_load_state: LoadState | None = None
    group_objects: list[GroupObjectInfo] = field(default_factory=list[GroupObjectInfo])
    # The group communication tables were read: ``group_objects`` holds every linked object.
    group_objects_read: bool = False
    group_communication_error: str | None = None
    # The tables were not read: the device's application is unknown and it is not System B.
    application_unknown: bool = False


def application_of_id(application_id: str) -> AppId | None:
    """The application a catalog application id (``M-00FA_A-A012-51-9712``) names, as a device
    reports it; None when it is no such id."""
    from xknxeditor.recover import AppId

    match = _APPLICATION_ID.match(application_id)
    if match is None:
        return None
    manufacturer, number, version = match.groups()
    return AppId(manufacturer, int(number, 16), int(version, 16))


def same_application(application_id: str, app_id: AppId) -> bool:
    """Whether a catalog application id is the one a device reports."""
    return application_of_id(application_id) == app_id


def hex_value(data: bytes | None) -> str | None:
    """Raw property bytes as ``$`` followed by upper-case hex."""
    return f"${data.hex().upper()}" if data else None


def serial_text(data: bytes | None) -> str | None:
    """A serial number as ``MMMM:SSSSSSSS`` (manufacturer part, then the rest)."""
    if not data:
        return None
    text = data.hex().upper()
    return f"{text[:4]}:{text[4:]}" if len(data) == 6 else text


def parse_serial_text(text: str) -> bytes | None:
    """A serial number typed as 12 hex digits, optionally ``MMMM:SSSSSSSS``; ``None`` if invalid."""
    digits = re.sub(r"[\s:]", "", text)
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", digits):
        return None
    return bytes.fromhex(digits)


def serial_from_project(value: str) -> bytes | None:
    """A project's serial number (base64, as in the project file) as its six octets."""
    if not value:
        return None
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if len(data) == 6 else None


def serial_to_project(data: bytes) -> str:
    """Six serial number octets in the project file's base64 form."""
    return base64.b64encode(data).decode("ascii")


def application_version_text(version: int) -> str:
    """An application program version as ``major.minor`` (``0x75`` -> ``7.5``)."""
    return f"{version >> 4}.{version & 0x0F}"


def application_program_label(name: str, version: int) -> str:
    """An application program as ``name Vmajor.minor``; the name alone when it shows the
    version already."""
    text = application_version_text(version)
    return name if text in name else f"{name} V{text}"


def device_app_version(device: Device) -> int | None:
    """The program version from the app id (``...-26-...`` is 38), or from the program when the id
    does not tell it (that of an OEM product), None without an application.

    ``device.app.version`` is the XML schema version, not the program version.
    """
    from xknxeditor.prod.app_id import parse_app_id

    if device.app is None:
        return None
    parsed = parse_app_id(device.app.id)
    return (
        parsed.version if parsed is not None else device.app.facts.application_version
    )


def device_app_version_text(device: Device) -> str:
    """:func:`device_app_version` as it is shown, empty without an application."""
    version = device_app_version(device)
    return "" if version is None else application_version_text(version)


def firmware_text(version: int | None) -> str | None:
    """A PID_VERSION value (DPT 217.001) as ``[magic] version.revision``."""
    if version is None:
        return None
    knx_version = DPTVersion.from_knx(DPTArray((version & 0xFFFF).to_bytes(2, "big")))
    return (
        f"[{knx_version.magic_number}] "
        f"{knx_version.version_number}.{knx_version.revision_number}"
    )


def size_text(object_size: str | None) -> str | None:
    """A ``ComObjectSize`` (``"1 Bit"``, ``"2 Bytes"``) as ``"1 bit"`` / ``"2 Byte"``, the
    variable-length one as ``"Variable"``."""
    if object_size is None:
        return None
    count, _, unit = object_size.partition(" ")
    if not unit:
        return object_size_text(object_size)
    return f"{count} {'bit' if unit.lower() == 'bit' else 'Byte'}"


def flags_text(group_object: DecodedGroupObject) -> str:
    """The flags as ``RWCTUI`` with ``-`` for each flag that is not set."""
    states = (
        group_object.read,
        group_object.write,
        group_object.communication,
        group_object.transmit,
        group_object.update,
        group_object.read_on_init,
    )
    return "".join(
        flag_letter(attr) if state else "-"
        for attr, state in zip(_FLAG_ORDER, states, strict=True)
    )


class _Readout:
    """The connection a device is read over, opened again when the device ended it.

    Some devices end the connection over a property they do not have and are read over the next
    one. One that does not keep the next one either, or ends one after the other without giving a
    value, can't be read: an error is raised."""

    def __init__(
        self, manager: ConnectionManager, connection: BusConnection, overhead: int
    ) -> None:
        from xknxeditor.download import DeviceProgrammer

        self._manager = manager
        self._connection = connection
        self._overhead = overhead
        self.programmer = DeviceProgrammer(connection, apdu_overhead=overhead)
        self._in_vain = 0
        # Whether reading a value again over a new connection may help: not once it did not.
        self.read_again = True

    async def value[T](
        self, read: Callable[[DeviceProgrammer], Awaitable[T | None]]
    ) -> T | None:
        """What ``read`` gives, read once more when the device ended the connection."""
        value = await read(self.programmer)
        if await self.opened_again() and value is None and self.read_again:
            value = await read(self.programmer)
            self.read_again = value is not None
            await self.opened_again()
        if value is not None:
            self._in_vain = 0
        return value

    async def opened_again(self) -> bool:
        """Whether the device had ended the connection and there is a new one it keeps."""
        from xknxeditor.download import DeviceProgrammer
        from xknxeditor.download.data_secure import KeysNotAccepted
        from xknxeditor.download.session import is_closed

        if not is_closed(self._connection):
            return False
        if self._in_vain == _CONNECTIONS_IN_VAIN:
            raise ManagementConnectionRefused("The device ends every connection.")
        self._in_vain += 1
        with contextlib.suppress(Exception):
            await self._manager.close()
        try:
            self._connection = await self._manager.open()
        except KeysNotAccepted as exc:
            # The device took the key for the first connection: it ends the new ones.
            raise ManagementConnectionRefused(
                "The device ended the connection."
            ) from exc
        self.programmer = DeviceProgrammer(
            self._connection, apdu_overhead=self._overhead
        )
        # It told its descriptor before. Asked twice, as two devices with one address may both
        # answer once before they end the connection over each other's acknowledgements.
        for _ in range(2):
            await self.programmer.read_device_descriptor()
        return True


async def _property(
    programmer: DeviceProgrammer, object_index: int, property_id: int
) -> bytes | None:
    for attempt in range(3):
        try:
            return await programmer.read_property(object_index, property_id) or None
        except (DownloadError, XKNXException):
            if attempt < 2:
                await asyncio.sleep(0.1)
    return None


async def _load_state(
    programmer: DeviceProgrammer, object_type: int, occurrence: int = 0
) -> LoadState | None:
    try:
        return await programmer.read_load_state(
            await programmer.locate_object(object_type, occurrence)
        )
    except (DownloadError, XKNXException):
        return None


class _MemoryLoadStates:
    """Reads the load states a device keeps in memory, each in a single telegram. ``answered``
    tells whether the device answered the last one: if not, it is not asked for the others, as
    it would be waited for once per state."""

    def __init__(self) -> None:
        self.answered = True

    async def read(
        self, programmer: DeviceProgrammer, address: int, object_type: int
    ) -> LoadState | None:
        self.answered = True
        try:
            return await programmer.read_memory_load_state(
                address, object_type, once=True
            )
        except DownloadError:
            return None
        except XKNXException:
            self.answered = False
            return None


def _number(value: bytes) -> int:
    return int.from_bytes(value, "big")


# The device object's properties: the field of ``DeviceInfo``, the property and what its value means.
_DEVICE_OBJECT: tuple[tuple[str, int, Callable[[bytes], object]], ...] = (
    ("manufacturer_id", ResourceGenericPropertyId.PID_MANUFACTURER_ID, _number),
    ("order_number", ResourceGenericPropertyId.PID_ORDER_INFO, bytes),
    ("serial_number", ResourceGenericPropertyId.PID_SERIAL_NUMBER, bytes),
    ("hardware_type", ResourceDevicePropertyId.PID_HARDWARE_TYPE, bytes),
    (
        "firmware_version",
        ResourceGenericPropertyId.PID_VERSION,
        lambda v: _number(v[:2]),
    ),
    (
        "programming_mode",
        ResourceDevicePropertyId.PID_PROGMODE,
        lambda v: bool(v[0] & 1),
    ),
    ("error_code", ResourceGenericPropertyId.PID_ERROR_CODE, lambda v: v[0]),
)


async def _read_application(
    readout: _Readout, info: DeviceInfo, *, coupler: bool
) -> None:
    """The application program and the load states, of a ``coupler`` also its filter table's.

    The load states are read where the mask keeps them: in memory on mask 0701, else in a
    property of their object."""
    from xknxeditor.download.filter_table import filter_table_load_state_occurrence
    from xknxeditor.download.resources import memory_load_states
    from xknxeditor.recover import read_application_id

    def load_state(
        object_type: int, occurrence: int = 0
    ) -> Callable[[DeviceProgrammer], Awaitable[object]]:
        return lambda programmer: _load_state(programmer, object_type, occurrence)

    in_memory = (
        memory_load_states(f"MV-{info.mask_version:04X}")
        if info.mask_version is not None
        else None
    )
    memory = _MemoryLoadStates()
    reads: list[tuple[str, Callable[[DeviceProgrammer], Awaitable[object]]]] = [
        (
            "application",
            lambda p: read_application_id(p, mask_version=info.mask_version),
        )
    ]
    # The fields of ``info`` read from memory.
    from_memory: set[str] = set()
    if not _is_bcu1(info.mask_version):
        for name, object_type in (
            ("application_load_state", ResourceObjectType.OBJECT_APPLICATION_PROGRAM),
            ("address_table_load_state", ResourceObjectType.OBJECT_ADDRESS_TABLE),
            (
                "association_table_load_state",
                ResourceObjectType.OBJECT_ASSOCIATION_TABLE,
            ),
            (
                "group_object_table_load_state",
                ResourceObjectType.OBJECT_GROUP_OBJECT_TABLE,
            ),
        ):
            # The load state machines have the numbers of the types of their objects.
            address = (
                in_memory.memory_mapped_lsm_status(object_type)
                if in_memory is not None
                else None
            )
            if address is None:
                reads.append((name, load_state(object_type)))
            else:
                from_memory.add(name)
                reads.append(
                    (
                        name,
                        functools.partial(
                            memory.read, address=address, object_type=object_type
                        ),
                    )
                )
    router = filter_table_load_state_occurrence(info.mask_version) if coupler else None
    if router is not None:
        reads.append(
            (
                "filter_table_load_state",
                load_state(ResourceObjectType.OBJECT_ROUTER, router),
            )
        )
    readout.read_again = True
    for name, read in reads:
        if name in from_memory and not memory.answered:
            continue
        setattr(info, name, await readout.value(read))


def group_objects(tables: RawGroupCommunication) -> list[GroupObjectInfo]:
    """The group objects that have group addresses, with the addresses in table order."""
    addresses: dict[int, list[int]] = {}
    for link in tables.links:
        addresses.setdefault(link.group_object_number, []).append(link.group_address)
    result: list[GroupObjectInfo] = []
    for number in sorted(addresses):
        decoded = tables.group_objects.get(number)
        result.append(
            GroupObjectInfo(
                number=number,
                size=size_text(decoded.object_size) if decoded else None,
                flags=flags_text(decoded) if decoded else None,
                group_addresses=tuple(addresses[number]),
            )
        )
    return result


def is_system_b(mask_version: int | None) -> bool:
    """Whether a mask version is a System B profile (``x7B0``), which keeps table locations."""
    return mask_version is not None and mask_version & 0x0FFF == 0x07B0


def _is_bcu1(mask_version: int | None) -> bool:
    """Whether a mask version is a BCU 1 of any medium (``x01x``)."""
    return mask_version is not None and mask_version & 0x0FF0 == 0x0010


# The tables a device's links are in, as the lists of unread parts name them.
_LINK_TABLES = ("group address table", "association table")


async def _group_communication_tables(
    manager: ConnectionManager,
    programmer: DeviceProgrammer,
    application: Application | None,
    overhead: int,
) -> RawGroupCommunication:
    """Read the device's group communication tables. A table read in long frames that gets no
    response (the interface or a coupler drops frames that long) is read again over a new
    connection in standard frames."""
    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.recover import read_group_communication

    try:
        return await read_group_communication(
            programmer, application, linked_objects_only=True
        )
    except MemoryReadNotAnswered:
        with contextlib.suppress(Exception):
            await manager.close()
        connection = await manager.open()
        standard = DeviceProgrammer(connection, apdu_overhead=overhead)
        return await read_group_communication(
            standard, application, linked_objects_only=True
        )


async def read_device_info(
    xknx: XKNX,
    address: str,
    resolve_application: Callable[[AppId], Application | None],
    *,
    group_communication: bool,
    security: DeviceSecurity | None = None,
    key_if_secured: DeviceSecurity | None = None,
    interface_max_apdu: int | None = None,
    coupler: bool = False,
) -> DeviceInfo:
    """Read what a device reports about itself; with ``group_communication`` also its tables.

    The tables are located through the application the device reports, as resolved by
    ``resolve_application``. System B devices are read without one when it cannot be resolved.
    With ``security`` (the device's tool key) every request is sent secured. ``key_if_secured`` is a
    key it is not known to hold: it is first asked for its descriptor in the clear, and read with
    that key only when it takes nothing but secured management. A ``coupler`` is also asked for the
    load state of its filter table.

    Raises :class:`~xknxeditor.download.data_secure.KeyRequired` when the device only takes secured
    management and there is no key: it is asked nothing more, as it would refuse nearly every read,
    and may log each as an unauthorized access.
    """
    from xknx.telegram import IndividualAddress

    from xknxeditor.download.data_secure import KeyRequired
    from xknxeditor.download.mask_check import NO_MASK
    from xknxeditor.download.programmer import (
        DEFAULT_MAX_APDU_LENGTH,
        MAX_COMMUNICATION_APDU_LENGTH,
    )
    from xknxeditor.download.session import apdu_overhead, management_session

    info = DeviceInfo(individual_address=address)
    manager = management_session(xknx, IndividualAddress(address), security)
    connection = await manager.open()
    try:
        readout = _Readout(manager, connection, apdu_overhead(security))
        info.mask_version = await readout.programmer.read_device_descriptor()
        if info.mask_version == NO_MASK and security is None:
            if key_if_secured is None:
                raise KeyRequired(f"{address} only answers with KNX Secure.")
            with contextlib.suppress(Exception):
                await manager.close()
            security = key_if_secured
            manager = management_session(xknx, IndividualAddress(address), security)
            connection = await manager.open()
            readout = _Readout(manager, connection, apdu_overhead(security))
            info.mask_version = await readout.programmer.read_device_descriptor()
        # A BCU 1 has no properties: it leaves each read unanswered for 6 s.
        if not _is_bcu1(info.mask_version):
            for name, property_id, meaning in _DEVICE_OBJECT:
                value = await readout.value(
                    functools.partial(
                        _property, object_index=0, property_id=property_id
                    )
                )
                if value is not None:
                    setattr(info, name, meaning(value))
        await _read_application(readout, info, coupler=coupler)
        if group_communication:
            application = (
                resolve_application(info.application)
                if info.application is not None
                else None
            )
            if application is None and not is_system_b(info.mask_version):
                info.application_unknown = True
                return info
            # Larger frames only pay off for the table reads.
            limit = MAX_COMMUNICATION_APDU_LENGTH
            if interface_max_apdu is not None:
                limit = min(limit, interface_max_apdu)
            if not _is_bcu1(info.mask_version):
                with contextlib.suppress(DownloadError, XKNXException):
                    device_max = await readout.programmer.read_max_apdu_length()
                    readout.programmer.max_apdu_length = max(
                        DEFAULT_MAX_APDU_LENGTH, min(device_max, limit)
                    )
            await readout.opened_again()
            try:
                tables = await _group_communication_tables(
                    manager, readout.programmer, application, apdu_overhead(security)
                )
            except Exception as exc:
                info.group_communication_error = str(exc) or type(exc).__name__
            else:
                info.group_objects = group_objects(tables)
                # Without its links, the device would seem to have no group address.
                missing = [name for name in tables.unread if name in _LINK_TABLES]
                info.group_objects_read = not missing
                if missing:
                    info.group_communication_error = (
                        f"the device did not give its {' and '.join(missing)}"
                    )
    finally:
        with contextlib.suppress(Exception):
            await manager.close()
    return info
