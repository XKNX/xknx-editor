"""Reconstruction of the SmartSensor (application 5012): read its configuration memories
back from the bus and rebuild the plug-in's configuration records from them.

:func:`read_device` identifies the device and reads the memories into a
:class:`DeviceImage`; :func:`reconstruct` turns an image into records, the sections of the
data stream (the background image) and the parameters set to their defaults because the
device held a value without a meaning. Names, comments and group address names are not in
the device; a record gets the name of its part.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, replace

from xknx.exceptions import ManagementConnectionError

from xknxeditor.download.errors import DownloadError
from xknxeditor.vendor.lkext.blob import Section
from xknxeditor.vendor.lkext.bootloader import (
    COMMAND_BUFFER,
    MAX_DATA,
    MAX_REPEAT,
    RESPONSE_BUFFER,
    MemoryType,
    SystemInfo,
    Transport,
)
from xknxeditor.vendor.lkext.records import LkExtError, Record, RecordType
from xknxeditor.vendor.lkext.x19 import CompilerOutput

from .download import BOOTLOADER_ID, FIRMWARE, HARDWARE_ID, MASK
from .recover_base import Context, Db, Default, Failed, Objects, View, modules
from .recover_buttons import hardware_modules
from .recover_modules import software_modules
from .recover_room import room, system

__all__ = [
    "Default",
    "DeviceImage",
    "Expected",
    "Reconstruction",
    "ReconstructionError",
    "RecoverError",
    "read_device",
    "reconstruct",
]

logger = logging.getLogger(__name__)

_TRANSPORT_ERRORS = (DownloadError, ManagementConnectionError)
# A failed command or BCU read is tried again after this pause, a failed data read at once.
_ERROR_PAUSE = 5.0
_SYNC_RATE = 0x10A
_CONFIG_DES = 0x110
_RBG_MODULE = 0x0043
_UPC_START = 0x6000
_EEPROM_SIZE = 0x2F5
_FILL = 0xFF


@dataclass(frozen=True, slots=True)
class _Region:
    """A memory read back: its field in :class:`DeviceImage`, its addresses, where it is
    in the compiler output, the controller and its memory (None: the BCU's memory), the
    bytes per read and the plug-in's message when it cannot be read."""

    name: str
    start: int
    end: int
    memory: str
    controller: tuple[int, MemoryType] | None
    call: int
    vendor_text: str


_PARAMETERS = "Fehler beim Auslesen der Parameter aus dem Gerät."
_REGIONS = (
    _Region(
        "bcu",
        0x116,
        0x1FA,
        "Device0BcuEeprom",
        None,
        0xFF,
        "Fehler beim Auslesen der Gruppenadress-Tabelle aus der BCU.\n"
        "Speicher Bereich 0x0116 - 0x01FA",
    ),
    _Region(
        "konfig",
        0x6000,
        0x6033,
        "Device0ApplicationFlash",
        (0, MemoryType.FLASH),
        0x34,
        _PARAMETERS,
    ),
    _Region(
        "upc",
        0x6034,
        0x871D,
        "Device0ApplicationFlash",
        (0, MemoryType.FLASH),
        0xFF,
        _PARAMETERS,
    ),
    _Region(
        "flash",
        0x10000,
        0x1DDFF,
        "Device1ApplicationFlash",
        (1, MemoryType.FLASH),
        0x100,
        "Fehler beim Auslesen der Raumbediengerät-Parameter (Flash) aus dem Gerät.",
    ),
    _Region(
        "eeprom",
        0x100,
        0x299,
        "Device1ApplicationEeprom",
        (1, MemoryType.EEPROM),
        0x100,
        "Fehler beim Auslesen der Raumbediengerät-Parameter (EEPROM) aus dem Gerät.",
    ),
)


class RecoverError(DownloadError):
    """The device could not be read back; ``vendor_text`` is the plug-in's message."""

    def __init__(self, message: str, vendor_text: str) -> None:
        super().__init__(message)
        self.vendor_text = vendor_text


class ReconstructionError(LkExtError):
    """The image could not be reconstructed; ``vendor_text`` is the plug-in's message."""

    def __init__(self, message: str, vendor_text: str) -> None:
        super().__init__(message)
        self.vendor_text = vendor_text


@dataclass(frozen=True, slots=True)
class Expected:
    """The device the reconstruction accepts. The defaults are the values a download of
    this application leaves in the device; the plug-in reads its own from a profile."""

    mask: int = MASK
    sync_rate: int = 0xC0
    config_des: int = 0xEE
    bootloader: int = BOOTLOADER_ID
    hardware: int = HARDWARE_ID
    firmware: tuple[int, ...] = (FIRMWARE,)


@dataclass(frozen=True, slots=True)
class DeviceImage:
    """The configuration memories of a SmartSensor, as read back: the BCU's address
    table area (0x116..0x1FA), the UP controller's configuration table (0x6000..0x6033)
    and user software (0x6034..0x871D), and the room unit's flash (0x10000..0x1DDFF) and
    EEPROM (0x100..0x299)."""

    bcu: bytes
    konfig: bytes
    upc: bytes
    flash: bytes
    eeprom: bytes

    def __post_init__(self) -> None:
        for region in _REGIONS:
            size = region.end - region.start + 1
            if len(getattr(self, region.name)) != size:
                raise LkExtError(f"The image's {region.name} needs {size} bytes")

    @classmethod
    def from_output(cls, output: CompilerOutput) -> DeviceImage:
        """The memories a download of ``output`` leaves in the device, the bytes it does
        not define as the memory's fill byte."""
        memories = {memory.name: memory for memory in output.memories()}
        parts: dict[str, bytes] = {}
        for region in _REGIONS:
            memory = memories.get(region.memory)
            if memory is None:
                raise LkExtError(f"The compiler output has no {region.memory}")
            data = output.data(memory)
            parts[region.name] = bytes(
                data.get(address, memory.b_init)
                for address in range(region.start, region.end + 1)
            )
        return cls(**parts)

    def to_bytes(self) -> bytes:
        """The memories one after the other, as :meth:`from_bytes` reads them."""
        return b"".join(getattr(self, region.name) for region in _REGIONS)

    @classmethod
    def from_bytes(cls, data: bytes) -> DeviceImage:
        parts: dict[str, bytes] = {}
        offset = 0
        for region in _REGIONS:
            size = region.end - region.start + 1
            parts[region.name] = data[offset : offset + size]
            offset += size
        if offset != len(data):
            raise LkExtError(f"A SmartSensor image has {offset} bytes, not {len(data)}")
        return cls(**parts)


# The records the plug-in makes for every device and the device does not keep.
FRAMEWORK = frozenset(
    {RecordType.REGISTER, RecordType.MEMORY_TIMER, RecordType.VARIABLE}
)


def with_framework(
    reconstruction: Reconstruction, records: Iterable[Record]
) -> list[Record]:
    """The reconstructed records with what the device does not keep, from ``records`` (a
    device's, e.g. a new one's): its registers, timers and variables, each below the
    reconstructed record of the type its parent has, and the name, device id, compiler file
    and version of its system record."""
    original = list(records)
    by_handle = {r.handle: r for r in original}
    units = {r.record_type: r.handle for r in reconstruction.records}
    handle = max(r.handle for r in reconstruction.records)
    system = next((r for r in original if r.record_type == RecordType.SYSTEM), None)
    found = [
        _system_identity(r, system)
        if system is not None and r.record_type == RecordType.SYSTEM
        else r
        for r in reconstruction.records
    ]
    for r in original:
        if r.record_type in FRAMEWORK:
            handle += 1
            owner = by_handle[r.parent].record_type
            if owner not in units:
                name = RecordType(owner).name.lower().replace("_", " ")
                raise LkExtError(f"The device image is incomplete: it has no {name}")
            found.append(replace(r, handle=handle, parent=units[owner]))
    return found


def _system_identity(record: Record, source: Record) -> Record:
    params, bools, strings = (
        list(record.params),
        list(record.bools),
        list(record.strings),
    )
    for index in (0, 3, 4, 6):
        params[index] = source.params[index]
    bools[4] = source.bools[4]
    strings[1] = source.strings[1]
    return replace(
        record,
        name=source.name,
        params=tuple(params),
        bools=tuple(bools),
        strings=tuple(strings),
    )


@dataclass(frozen=True, slots=True)
class Reconstruction:
    """The records rebuilt from an image, the sections of the data stream that go with
    them and the parameters set to their defaults."""

    records: tuple[Record, ...]
    sections: tuple[Section, ...]
    defaults: tuple[Default, ...]


class _Reader:
    """The services of a read, tried :data:`MAX_REPEAT` times: after a failure, a pause
    (none for data reads) and a new connection."""

    def __init__(
        self,
        transport: Transport,
        reconnect: Callable[[], Awaitable[Transport]] | None,
        sleep: Callable[[float], Awaitable[None]],
        progress: Callable[[int, int], None] | None,
    ) -> None:
        self.transport = transport
        self._reconnect = reconnect
        self._sleep = sleep
        self._progress = progress
        self._done = 0
        self._total = sum(region.end - region.start + 1 for region in _REGIONS)

    async def retry[T](
        self, what: str, operation: Callable[[], Awaitable[T]], pause: float
    ) -> T:
        failure: Exception | None = None
        for attempt in range(MAX_REPEAT):
            if attempt:
                if pause:
                    await self._sleep(pause)
                if self._reconnect is not None:
                    self.transport = await self._reconnect()
            try:
                return await operation()
            except _TRANSPORT_ERRORS as exc:
                failure = exc
                logger.warning(
                    "smartsensor: %s failed (try %d of %d): %s",
                    what,
                    attempt + 1,
                    MAX_REPEAT,
                    exc,
                )
        raise DownloadError(f"{what} failed {MAX_REPEAT} times: {failure}") from failure

    async def command(self, what: str, code: int, payload: bytes = b"") -> None:
        frame = bytes((0xAA, code)) + payload
        await self.retry(
            what,
            lambda: self.transport.write_user_memory(COMMAND_BUFFER, frame),
            _ERROR_PAUSE,
        )

    async def memory(self, address: int, size: int) -> bytes:
        return await self.retry(
            f"Reading {address:#06x}",
            lambda: self.transport.read_memory(address, size),
            _ERROR_PAUSE,
        )

    async def system_info(self) -> SystemInfo:
        await self.command("SystemInfo", 0x40)
        response = await self.retry(
            "SystemInfo response",
            lambda: self.transport.read_user_memory(RESPONSE_BUFFER, 6),
            _ERROR_PAUSE,
        )
        return SystemInfo(*(int.from_bytes(response[i : i + 2]) for i in (0, 2, 4)))

    async def watchdog(self) -> None:
        await self.command("WatchdogRetrigger", 0x43, b"\xff")

    async def data(
        self, device: int, memory: MemoryType, address: int, size: int
    ) -> bytes:
        """One read of a controller's memory: its application stopped, the device and
        memory selected, the bytes in reads of at most :data:`MAX_DATA`."""
        await self.command("ApplicationStop", 0x41)
        await self.command(f"SelectDevice {device}", 0x49, device.to_bytes(2))
        await self.command(f"SelectMemory {memory.name}", 0x4A, bytes((memory,)))
        result = bytearray()
        while len(result) < size:
            at = address + len(result)
            count = min(MAX_DATA, size - len(result))
            result += await self._user_memory(at, count)
        await self.watchdog()
        self.advance(size)
        return bytes(result)

    async def _user_memory(self, address: int, size: int) -> bytes:
        return await self.retry(
            f"Reading {address:#07x}",
            lambda: self.transport.read_user_memory(address, size),
            0,
        )

    def advance(self, size: int) -> None:
        self._done += size
        if self._progress is not None:
            self._progress(self._done, self._total)


async def read_device(
    transport: Transport,
    *,
    expected: Expected = Expected(),
    progress: Callable[[int, int], None] | None = None,
    reconnect: Callable[[], Awaitable[Transport]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> DeviceImage:
    """Identify the SmartSensor and read its configuration memories.

    ``progress`` gets the bytes read and the bytes to read. A failed service is tried
    again with a new connection from ``reconnect``. The application of the device is
    started again at the end, also when a read fails.
    """
    reader = _Reader(transport, reconnect, sleep, progress)
    await _identify(reader, expected)
    try:
        parts: dict[str, bytes] = {}
        for region in _REGIONS:
            try:
                parts[region.name] = await _read_region(reader, region)
            except DownloadError as exc:
                raise RecoverError(
                    f"The memory {region.start:#x}..{region.end:#x} could not be read: "
                    f"{exc}",
                    region.vendor_text,
                ) from exc
        await reader.watchdog()
        await reader.command("ApplicationStart", 0x42)
    except DownloadError:
        with suppress(DownloadError):
            await reader.command("ApplicationStart", 0x42)
        raise
    return DeviceImage(**parts)


async def _read_region(reader: _Reader, region: _Region) -> bytes:
    result = bytearray()
    for address in range(region.start, region.end + 1, region.call):
        count = min(region.call, region.end + 1 - address)
        if region.controller is None:
            result += await reader.memory(address, count)
            reader.advance(count)
        else:
            result += await reader.data(*region.controller, address, count)
    return bytes(result)


async def _identify(reader: _Reader, expected: Expected) -> None:
    try:
        mask = await reader.retry(
            "Reading the mask version",
            lambda: reader.transport.read_device_descriptor(),
            _ERROR_PAUSE,
        )
    except DownloadError as exc:
        raise RecoverError(
            f"The mask version could not be read: {exc}",
            "Error reading mask version: reached max repeat.",
        ) from exc
    if mask != expected.mask:
        raise RecoverError(
            f"The device has mask version {mask:#06x}, a SmartSensor "
            f"{expected.mask:#06x}.",
            "Die BCU hat die falsche Maskenversion.",
        )
    await _check_byte(
        reader,
        _SYNC_RATE,
        expected.sync_rate,
        "SyncRate",
        ("Syncrate", "Das Gerät hat die falsche SyncRate."),
    )
    await reader.watchdog()
    await _check_byte(
        reader,
        _CONFIG_DES,
        expected.config_des,
        "ConfigDes",
        ("ConfigDes / configuration byte", "Das Gerät hat die falsche ConfigDes."),
    )
    info = await reader.system_info()
    if info.bootloader != expected.bootloader:
        raise RecoverError(
            f"The device has bootloader {info.bootloader:#06x}, the reconstruction "
            f"reads {expected.bootloader:#06x}.",
            "Die Rekonstruktion wird vom Gerät nicht unterstützt.\r\n"
            "Der Vorhgang wird abgebrochen."
            if info.bootloader < 0x105
            else "Die installierte Plugin Software unterstützt das vorhandene Gerät "
            "nicht.\r\nInstallieren Sie die neueste Plugin Software.",
        )
    if info.hardware != expected.hardware:
        raise RecoverError(
            f"The device has hardware {info.hardware:#06x}, a SmartSensor "
            f"{expected.hardware:#06x}.",
            "Falsche Geräte-Version",
        )
    if info.firmware not in expected.firmware:
        raise RecoverError(
            f"The device has firmware {info.firmware >> 8}.{info.firmware & 0xFF}, "
            "which the reconstruction does not read.",
            "Die Firmware des zu rekonstruierenden Gerätes wird von der Plugin-Software "
            "nicht unterstützt.\nBitte installieren Sie eine aktuelle Plugin-Software.",
        )


async def _check_byte(
    reader: _Reader,
    address: int,
    expected: int,
    name: str,
    vendor_texts: tuple[str, str],
) -> None:
    """The BCU byte ``name`` at ``address``; ``vendor_texts`` are what the plug-in calls
    it when it cannot read it, and its message when it is wrong."""
    read_name, wrong = vendor_texts
    try:
        (value,) = await reader.memory(address, 1)
    except DownloadError as exc:
        raise RecoverError(
            f"{name} could not be read: {exc}",
            f"Error reading {read_name}: reached max repeat.",
        ) from exc
    if value != expected:
        raise RecoverError(
            f"The device has {name} {value:#04x}, a SmartSensor {expected:#04x}.",
            wrong,
        )


def reconstruct(
    image: DeviceImage, *, system_name: str = "", line_names: int = 0
) -> Reconstruction:
    """The records of ``image``. ``system_name`` names the system record;
    ``line_names`` names the display lines: 0 "Zeile n", 1 or 2 their text in that
    language."""
    ctx = _context(image, line_names)
    system(ctx, system_name)
    try:
        room(ctx)
    except Failed as exc:
        raise ReconstructionError(
            f"The room unit could not be reconstructed: {exc}",
            "Bei der Rekonstruktion der Raumbediengerät-Parameter ist ein Fehler "
            "aufgetreten.",
        ) from exc
    # The modules are optional: what they rebuilt before a failure is kept.
    for module in (software_modules, hardware_modules):
        with suppress(Failed):
            module(ctx)
    return Reconstruction(
        tuple(rec.record() for rec in ctx.db.records),
        () if ctx.image is None else (ctx.image,),
        tuple(ctx.defaults),
    )


def _context(image: DeviceImage, line_names: int) -> Context:
    """The memories as the parts read them and the communication objects."""
    bcu = View(image.bcu, 0x116)
    konfig = View(image.konfig, _UPC_START)
    upc = View(bytes((_FILL,)) * len(image.konfig) + image.upc, _UPC_START)
    eeprom = View(
        bytes((_FILL,)) * 0x100
        + image.eeprom
        + bytes((_FILL,)) * (_EEPROM_SIZE - 0x100 - len(image.eeprom)),
        0,
    )
    db = Db()
    defaults: list[Default] = []
    try:
        count = bcu.byte(0x116 - bcu.start)
        addresses = View(bcu.block(0x116, 2 * count + 1), 0x116, big_endian=True)
        objects = Objects(
            db,
            defaults,
            upc.sub(konfig.dword(8), 0x3C2),
            upc.sub(konfig.dword(0xC), 0x802),
            addresses,
        )
    except Failed as exc:
        raise ReconstructionError(
            str(exc), "Der Daten-Manager für die Objekte konnte nicht erstellt werden."
        ) from exc
    try:
        base = next(modules(upc, konfig, _RBG_MODULE), None)
        if base is None:
            raise Failed("The UP controller has no room unit module")
        return Context(
            db,
            defaults,
            objects,
            upc,
            konfig,
            View(image.flash, 0x10000),
            eeprom,
            allg=upc.sub(base, 0x40),
            scenes=upc.sub(base + 0x540, 0xDE, 0x32),
            temperature=upc.sub(base + 0x5AA, 0x40, 0x1A),
            buttons=upc.sub(base + 0x5C4, 0xC),
            keys=upc.sub(base + 0x5D0, 0x70),
            call=upc.sub(base + 0x598, 0x40, 0x12),
            line_names=line_names,
        )
    except Failed as exc:
        raise ReconstructionError(
            str(exc),
            "Der Daten-Manager für die Raumbediengerät-Modulparameter im "
            "UP-Controller konnte nicht erstellt werden.",
        ) from exc
