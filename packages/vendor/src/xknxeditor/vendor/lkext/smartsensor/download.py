"""One configuration download of the SmartSensor: the configuration memories of the compiler
output through the econ1 bootloader of its two controllers, and the BCU EEPROM with standard
memory writes.

Firmware and module drivers are never written. A device whose firmware or module drivers
differ from the ones the configuration needs is refused before anything is written.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from xknxeditor.download.errors import DownloadError
from xknxeditor.vendor.lkext.bootloader import (
    Bootloader,
    BootloaderError,
    Cluster,
    MemoryType,
    SystemInfo,
    Transport,
    plan_clusters,
    runs,
)
from xknxeditor.vendor.lkext.records import LkExtError
from xknxeditor.vendor.lkext.x19 import CompilerOutput, Memory

__all__ = [
    "BOOTLOADER_ID",
    "FIRMWARE",
    "HARDWARE_ID",
    "MANUFACTURER",
    "MASK",
    "MAX_MODULE_DRIVERS",
    "UNIQUE_ID_SIZE",
    "BcuPlan",
    "DevicePlan",
    "DownloadPlan",
    "FirmwareError",
    "Identification",
    "IdentificationError",
    "MemoryPlan",
    "MemoryWrite",
    "ModuleDriver",
    "download",
    "identify",
    "make_project_id",
    "plan",
]

logger = logging.getLogger(__name__)

MASK = 0x0012
MANUFACTURER = 0x08
BOOTLOADER_ID = 0x0104
HARDWARE_ID = 0x0042
FIRMWARE = 0x020A
MAX_MODULE_DRIVERS = 25

_MANUFACTURER_ADDRESS = 0x0104
_CONFIGURATION_TABLE = 0x6000
_CONFIGURATION_TABLE_SIZE = 0x34
_DRIVER_TABLE_FIELD = 0x1C
_UNIQUE_ID_FIELD = 0x04
UNIQUE_ID_SIZE = 0x50
_LAST_TABLE_ADDRESS = 0x1FFFF
_DRIVER_SIZE = 6
_DRIVER_MEMORY = "Device0ApplicationFlash"
# The project id of device 1 lives in its EEPROM, the one of device 0 in the bootloader.
_RBG_PROJECT_ID = 0x0002
_INVALID_PROJECT_ID = 0xFFFFFFFF
# Manufacturer and application id, individual address and the last EEPROM byte stay.
_BCU_KEPT = frozenset({0x0101, 0x0102, 0x0103, 0x0104, 0x0117, 0x0118, 0x01FF})
_RUN_ERROR = 0x010D
_ADDRESS_TABLE_LENGTH = 0x0116
_SEGMENTS = ("Bcu", "Firmware", "Plugin", "Application", "Parameter")
_SKIPPED_SEGMENTS = ("Firmware", "Plugin")


class IdentificationError(DownloadError):
    """The device is not a SmartSensor this download can configure."""


class FirmwareError(IdentificationError):
    """The firmware or the module drivers of the device are not the ones the configuration
    needs; only the manufacturer's software installs them."""


@dataclass(frozen=True, slots=True)
class ModuleDriver:
    """An entry of the module driver table: the module type, a byte of unknown meaning,
    the driver version and its flash word address."""

    module_type: int
    byte2: int
    version: int
    address: int

    def __str__(self) -> str:
        return f"{self.module_type:#06x} version {self.version}"


@dataclass(frozen=True, slots=True)
class Identification:
    system: SystemInfo
    # Of device 0 and device 1, as they were before the download.
    project_ids: tuple[int, int]
    module_drivers: tuple[ModuleDriver, ...]
    # The module ids the configuration writes back; all 0xFF when they could not be read.
    unique_ids: bytes = b"\xff" * UNIQUE_ID_SIZE


@dataclass(frozen=True, slots=True)
class MemoryWrite:
    """A write of the standard memory (A_Memory_Write), read back when ``verify``."""

    address: int
    data: bytes
    verify: bool


@dataclass(frozen=True, slots=True)
class BcuPlan:
    name: str
    writes: tuple[MemoryWrite, ...]

    @property
    def octets(self) -> int:
        return sum(len(write.data) for write in self.writes)


@dataclass(frozen=True, slots=True)
class MemoryPlan:
    """A configuration memory, sent through the bootloader."""

    memory: Memory
    memory_type: MemoryType
    clusters: tuple[Cluster, ...]

    @property
    def octets(self) -> int:
        return sum(cluster.octets for cluster in self.clusters)


@dataclass(frozen=True, slots=True)
class DevicePlan:
    device: int
    memories: tuple[BcuPlan | MemoryPlan, ...]


@dataclass(frozen=True, slots=True)
class DownloadPlan:
    devices: tuple[DevicePlan, ...]
    # The firmware and module driver memories, never sent.
    skipped: tuple[str, ...]
    # The module drivers the configuration needs in the device.
    module_drivers: tuple[ModuleDriver, ...]

    @property
    def octets(self) -> int:
        return sum(
            memory.octets for device in self.devices for memory in device.memories
        )


def plan(output: CompilerOutput) -> DownloadPlan:
    """What a download of ``output`` sends, device by device in the order of the device
    list: the bytes that differ from the memory's fill byte, page by page."""
    memories = {memory.name: memory for memory in output.memories()}
    devices: list[DevicePlan] = []
    skipped: list[str] = []
    for device_name in _names(output, "ListeDevice"):
        if device_name not in ("Device0", "Device1"):
            raise LkExtError(f"Unknown device {device_name} in the compiler output")
        items: list[BcuPlan | MemoryPlan] = []
        for segment_name in _names(output, device_name):
            segment = segment_name.removeprefix(device_name)
            if segment == segment_name or segment not in _SEGMENTS:
                raise LkExtError(
                    f"Unknown segment {segment_name} in the compiler output"
                )
            for memory_name in _names(output, segment_name):
                memory = memories.get(memory_name)
                if memory is None or not memory_name.startswith(segment_name):
                    raise LkExtError(f"The compiler output has no memory {memory_name}")
                if segment in _SKIPPED_SEGMENTS:
                    skipped.append(memory_name)
                elif segment == "Bcu":
                    items.append(_bcu_plan(output, memory))
                else:
                    suffix = memory_name.removeprefix(segment_name).upper()
                    if suffix not in MemoryType.__members__:
                        raise LkExtError(f"Unknown memory {memory_name}")
                    items.append(_memory_plan(output, memory, MemoryType[suffix]))
        devices.append(DevicePlan(int(device_name[-1]), tuple(items)))
    if not devices:
        raise LkExtError("The compiler output lists no device")
    memory = next(
        (
            item.memory
            for device in devices
            for item in device.memories
            if isinstance(item, MemoryPlan) and item.memory.name == _DRIVER_MEMORY
        ),
        None,
    )
    if memory is None:
        raise LkExtError(f"The compiler output does not download {_DRIVER_MEMORY}")
    return DownloadPlan(
        tuple(devices), tuple(skipped), _compiled_drivers(output, memory)
    )


def make_project_id(moment: datetime) -> int:
    """A new project id, from the date and time of the download."""
    return (
        ((moment.day * moment.year * moment.month) << 12)
        + (moment.hour + 1) * (moment.minute + 1) * (moment.second + 1)
    ) & 0xFFFFFFFF


async def identify(
    bootloader: Bootloader, module_drivers: Sequence[ModuleDriver]
) -> Identification:
    """Check that the device is a SmartSensor with the expected firmware and
    ``module_drivers``, and read its project ids.

    The application of the device is stopped; it is started again when the identification
    fails.
    """
    transport = bootloader.transport
    mask = await transport.read_device_descriptor()
    if mask != MASK:
        raise IdentificationError(
            f"The device has mask version {mask:#06x}, a SmartSensor {MASK:#06x}. "
            "Check the individual address."
        )
    (manufacturer,) = await transport.read_memory(_MANUFACTURER_ADDRESS, 1)
    if manufacturer != MANUFACTURER:
        raise IdentificationError(
            f"The device has manufacturer code {manufacturer}, a SmartSensor "
            f"{MANUFACTURER}. Check the individual address."
        )
    await bootloader.application_stop()
    try:
        await bootloader.select_device(0)
        await bootloader.select_memory(MemoryType.FLASH)
        system = await bootloader.system_info()
        _check_system(system)
        device0_id = await bootloader.read_project_id()
        await bootloader.select_device(0)
        await bootloader.select_memory(MemoryType.FLASH)
        table = await bootloader.read(_CONFIGURATION_TABLE, _CONFIGURATION_TABLE_SIZE)
        drivers = await _device_drivers(bootloader, table)
        await bootloader.select_device(1)
        await bootloader.select_memory(MemoryType.EEPROM)
        device1_id = int.from_bytes(await bootloader.read(_RBG_PROJECT_ID, 4), "little")
        unique_ids = await _unique_ids(bootloader, table)
        if drivers != tuple(module_drivers):
            raise FirmwareError(
                f"The module drivers of the SmartSensor ({_listed(drivers)}) are not the "
                f"ones the configuration needs ({_listed(module_drivers)}). Install them "
                "with the manufacturer's software first: this download does not write "
                "module drivers."
            )
        await bootloader.watchdog_retrigger()
    except DownloadError:
        with contextlib.suppress(BootloaderError):
            await bootloader.application_start()
        raise
    logger.info(
        "smartsensor: bootloader %#06x, hardware %#06x, firmware %#06x, project ids "
        "%#010x / %#010x, module drivers %s",
        system.bootloader,
        system.hardware,
        system.firmware,
        device0_id,
        device1_id,
        _listed(drivers),
    )
    return Identification(system, (device0_id, device1_id), drivers, unique_ids)


async def download(
    transport: Transport,
    output: CompilerOutput,
    *,
    project_id: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    reconnect: Callable[[], Awaitable[Transport]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    recompile: Callable[[bytes], CompilerOutput] | None = None,
) -> Identification:
    """Download the configuration of ``output`` into the SmartSensor on ``transport``.

    ``recompile`` builds the output again with the module ids read from the device (see
    ``Identification.unique_ids``); it must need the same module drivers. Per device, its project id is invalidated first and set to ``project_id`` (by default
    one from the current time) after all its memories; at the end the application is
    started. A memory that fails is sent once more with every byte. ``progress`` is called
    ``(done, total)`` in octets; ``reconnect`` and ``sleep`` are those of the
    :class:`Bootloader`.
    """
    new_id = make_project_id(datetime.now()) if project_id is None else project_id
    if not 0 <= new_id < _INVALID_PROJECT_ID:
        raise ValueError(f"Invalid project id {new_id:#x}")
    planned = plan(output)
    bootloader = Bootloader(transport, reconnect=reconnect, sleep=sleep)
    identification = await identify(bootloader, planned.module_drivers)
    if recompile is not None:
        output = recompile(identification.unique_ids)
        drivers = planned.module_drivers
        planned = plan(output)
        if planned.module_drivers != drivers:
            raise LkExtError("The recompiled configuration needs other module drivers")
    meter = _Meter(planned.octets, progress)
    meter.advance(0)
    await bootloader.application_stop()
    for device in planned.devices:
        await _write_project_id(bootloader, device.device, _INVALID_PROJECT_ID)
        for memory in device.memories:
            if isinstance(memory, BcuPlan):
                await _write_bcu(bootloader.transport, memory, meter)
            else:
                await _download_memory(bootloader, output, memory, meter)
        await _write_project_id(bootloader, device.device, new_id)
    await bootloader.application_start()
    logger.info("smartsensor: configuration downloaded, project id %#010x", new_id)
    return identification


@dataclass(slots=True)
class _Meter:
    total: int
    report: Callable[[int, int], None] | None
    done: int = 0

    def advance(self, octets: int) -> None:
        self.done += octets
        if self.report is not None:
            self.report(self.done, self.total)


def _names(output: CompilerOutput, tag: str) -> list[str]:
    block = output.block(tag)
    if block is None:
        raise LkExtError(f"The compiler output has no list {tag}")
    return [line for line in block.lines if line]


def _image(output: CompilerOutput, memory: Memory) -> dict[int, int]:
    if memory.offset:
        raise LkExtError(f"{memory.name} has an unsupported offset {memory.offset:#x}")
    missing = [tag for tag in memory.sections if output.block(tag) is None]
    if missing:
        raise LkExtError(f"{memory.name} names missing sections: {', '.join(missing)}")
    data = output.data(memory)
    if any(not memory.start <= address <= memory.end for address in data):
        raise LkExtError(
            f"{memory.name} defines bytes outside {memory.start:#x}..{memory.end:#x}"
        )
    return data


def _memory_plan(
    output: CompilerOutput,
    memory: Memory,
    memory_type: MemoryType,
    *,
    every_byte: bool = False,
) -> MemoryPlan:
    clusters = plan_clusters(
        _image(output, memory),
        memory.start,
        memory.end,
        memory.b_init,
        memory.pages_per_cluster,
        memory.page_size,
        every_byte=every_byte,
    )
    return MemoryPlan(memory, memory_type, clusters)


def _bcu_plan(output: CompilerOutput, memory: Memory) -> BcuPlan:
    """RunError and the address table length (only the individual address) first, then
    every defined byte, then RunError 0xFF."""
    data = {a: v for a, v in _image(output, memory).items() if a not in _BCU_KEPT}
    data |= {_RUN_ERROR: 0x00, _ADDRESS_TABLE_LENGTH: 0x01}
    writes = (
        MemoryWrite(_RUN_ERROR, b"\x00", verify=True),
        MemoryWrite(_ADDRESS_TABLE_LENGTH, b"\x01", verify=True),
        *(MemoryWrite(a, chunk, verify=True) for a, chunk in runs(data)),
        MemoryWrite(_RUN_ERROR, b"\xff", verify=False),
    )
    return BcuPlan(memory.name, writes)


def _driver_table_address(table: bytes) -> int | None:
    (address,) = struct.unpack_from("<I", table, _DRIVER_TABLE_FIELD)
    return address if address <= _LAST_TABLE_ADDRESS else None


def _drivers(entries: bytes) -> tuple[ModuleDriver, ...]:
    return tuple(
        ModuleDriver(*struct.unpack_from("<HBBH", entries, offset))
        for offset in range(0, len(entries), _DRIVER_SIZE)
    )


def _compiled_drivers(
    output: CompilerOutput, memory: Memory
) -> tuple[ModuleDriver, ...]:
    image: Mapping[int, int] = output.data(memory)

    def read(address: int, size: int) -> bytes:
        return bytes(image.get(address + i, memory.b_init) for i in range(size))

    address = _driver_table_address(
        read(_CONFIGURATION_TABLE, _CONFIGURATION_TABLE_SIZE)
    )
    if address is None:
        return ()
    count = int.from_bytes(read(address, 2), "little")
    if count > MAX_MODULE_DRIVERS:
        raise LkExtError(f"The configuration has {count} module drivers")
    return _drivers(read(address + 2, count * _DRIVER_SIZE))


async def _device_drivers(
    bootloader: Bootloader, table: bytes
) -> tuple[ModuleDriver, ...]:
    address = _driver_table_address(table)
    if address is None:
        return ()
    count = int.from_bytes(await bootloader.read(address, 2), "little")
    if count > MAX_MODULE_DRIVERS:
        raise IdentificationError(
            f"The SmartSensor reports {count} module drivers, at most "
            f"{MAX_MODULE_DRIVERS} are possible."
        )
    table = await bootloader.read(address, count * _DRIVER_SIZE + 2)
    return _drivers(table[2:])


async def _unique_ids(bootloader: Bootloader, table: bytes) -> bytes:
    """The module ids of device 0's EEPROM at the address of the configuration table; all
    0xFF when they cannot be read."""
    (address,) = struct.unpack_from("<I", table, _UNIQUE_ID_FIELD)
    try:
        await bootloader.select_device(0)
        await bootloader.select_memory(MemoryType.EEPROM)
        return await bootloader.read(address, UNIQUE_ID_SIZE)
    except DownloadError as exc:
        logger.warning("smartsensor: module ids not readable at %#x: %s", address, exc)
        return b"\xff" * UNIQUE_ID_SIZE


def _check_system(system: SystemInfo) -> None:
    if system.bootloader != BOOTLOADER_ID:
        raise IdentificationError(
            f"The device has bootloader ID {system.bootloader:#06x}, a SmartSensor "
            f"{BOOTLOADER_ID:#06x}."
        )
    if system.hardware != HARDWARE_ID:
        raise IdentificationError(
            f"The device has hardware ID {system.hardware:#06x}, a SmartSensor "
            f"{HARDWARE_ID:#06x}."
        )
    if system.firmware != FIRMWARE:
        raise FirmwareError(
            f"The SmartSensor runs firmware {system.firmware:#06x}, the configuration "
            f"needs {FIRMWARE:#06x}. Update it with the manufacturer's software first: "
            "this download does not write firmware."
        )


def _listed(drivers: Sequence[ModuleDriver]) -> str:
    return ", ".join(str(driver) for driver in drivers) or "none"


async def _write_project_id(bootloader: Bootloader, device: int, value: int) -> None:
    await bootloader.select_device(device)
    if device == 1:
        await bootloader.select_memory(MemoryType.EEPROM)
        await bootloader.write(_RBG_PROJECT_ID, value.to_bytes(4, "little"))
    else:
        await bootloader.write_project_id(value)


async def _write_bcu(transport: Transport, bcu: BcuPlan, meter: _Meter) -> None:
    logger.info("smartsensor: %s, %d write(s)", bcu.name, len(bcu.writes))
    for write in bcu.writes:
        await transport.write_memory(write.address, write.data, verify=write.verify)
        meter.advance(len(write.data))


async def _send(bootloader: Bootloader, memory: MemoryPlan, meter: _Meter) -> None:
    logger.info(
        "smartsensor: %s, %d cluster(s), %d byte(s)",
        memory.memory.name,
        len(memory.clusters),
        memory.octets,
    )
    await bootloader.watchdog_retrigger()
    await bootloader.select_device(memory.memory.device)
    await bootloader.select_memory(memory.memory_type)
    await bootloader.transfer(
        memory.clusters, memory.memory.b_init, lambda page: meter.advance(page.octets)
    )


async def _download_memory(
    bootloader: Bootloader, output: CompilerOutput, memory: MemoryPlan, meter: _Meter
) -> None:
    before = meter.done
    try:
        await _send(bootloader, memory, meter)
    except BootloaderError as exc:
        logger.warning(
            "smartsensor: %s failed, sending every byte of it again: %s",
            memory.memory.name,
            exc,
        )
        full = _memory_plan(output, memory.memory, memory.memory_type, every_byte=True)
        unsent = memory.octets - (meter.done - before)
        meter.total += full.octets - unsent
        try:
            await _send(bootloader, full, meter)
        except BootloaderError as again:
            raise BootloaderError(
                f"The download of {memory.memory.name} could not be completed: {again}"
            ) from again
