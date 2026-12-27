"""One SmartSensor configuration download: the plan of a compiler output, identification,
project ids, the BCU EEPROM, the bootloader memories and their fallback, against a device
simulated at byte level; the plan of the original compiler output when it is installed."""

import struct
from collections.abc import Mapping
from datetime import datetime
from itertools import pairwise

import pytest

from packages.vendor.tests.lkext_blob_support import ORIGINALS
from packages.vendor.tests.lkext_bootloader_support import (
    ERASED,
    FakeEcon1Device,
    Pauses,
)
from xknxeditor.download.errors import CompareMismatch
from xknxeditor.vendor.lkext.bootloader import BootloaderError, MemoryType
from xknxeditor.vendor.lkext.records import LkExtError
from xknxeditor.vendor.lkext.smartsensor.download import (
    BcuPlan,
    FirmwareError,
    IdentificationError,
    MemoryPlan,
    MemoryWrite,
    ModuleDriver,
    download,
    make_project_id,
    plan,
)
from xknxeditor.vendor.lkext.x19 import CompilerOutput, read_x19

GEOMETRY = "0000 00 {fill:02X} 0001 0100"
DRIVERS = (ModuleDriver(0x0010, 0, 9, 0xB000), ModuleDriver(0x0043, 0, 8, 0x8C80))
TREE = {
    "ListeDevice": ("Device1", "Device0"),
    "Device0": ("Device0Bcu", "Device0Firmware", "Device0Plugin", "Device0Application"),
    "Device0Bcu": ("Device0BcuEeprom",),
    "Device0Firmware": ("Device0FirmwareFlash",),
    "Device0Plugin": ("Device0PluginFlash",),
    "Device0Application": ("Device0ApplicationFlash", "Device0ApplicationEeprom"),
    "Device1": ("Device1Application",),
    "Device1Application": ("Device1ApplicationFlash",),
}


UNIQUE_ID_ADDRESS = 0x0006
UNIQUE_IDS = bytes(range(0x50))


def _driver_table(address: int, drivers: tuple[ModuleDriver, ...]) -> dict[int, bytes]:
    table = bytearray(b"\xff" * 0x34)
    table[0x04:0x08] = UNIQUE_ID_ADDRESS.to_bytes(4, "little")
    table[0x1C:0x20] = address.to_bytes(4, "little")
    entries = b"".join(
        struct.pack("<HBBH", d.module_type, d.byte2, d.version, d.address)
        for d in drivers
    )
    return {0x6000: bytes(table), address: len(drivers).to_bytes(2, "little") + entries}


MEMORIES: dict[str, tuple[int, int, int, dict[int, bytes]]] = {
    "Device0BcuEeprom": (
        0x0100,
        0x01FF,
        0xFF,
        {
            0x0100: b"\xff\x11\x22\x33\x44",
            0x0105: bytes(range(1, 9)),
            0x010D: b"\x77",
            0x0116: b"\x04\x12\x34\x00\x01",
            0x01FE: b"\xaa\xbb",
        },
    ),
    "Device0FirmwareFlash": (0x0000, 0x5FFF, 0xFF, {0x0000: b"\x01\x02"}),
    "Device0PluginFlash": (0x8400, 0x1DFFF, 0xFF, {0x8400: b"\x03"}),
    "Device0ApplicationFlash": (
        0x6000,
        0x62FF,
        0xFF,
        {
            **_driver_table(0x6080, DRIVERS),
            0x6110: bytes(range(0x20, 0x3E)),
            0x6150: b"\x99",
            0x6160: b"\xff",
            0x6200: b"\xff\xff",
        },
    ),
    "Device0ApplicationEeprom": (0x0002, 0x0055, 0xFF, {0x0010: b"\x10\x11"}),
    "Device1ApplicationFlash": (
        0x10000,
        0x101FF,
        0x00,
        {0x10005: b"\x05\x06", 0x10180: b"\x80"},
    ),
}


def _s2(address: int, data: bytes) -> list[str]:
    lines = []
    for offset in range(0, len(data), 16):
        chunk = data[offset : offset + 16]
        raw = bytes((len(chunk) + 4,)) + (address + offset).to_bytes(3, "big") + chunk
        lines.append(f"S2{(raw + bytes(((0xFF - sum(raw)) & 0xFF,))).hex().upper()}")
    return lines


def _output(
    memories: Mapping[str, tuple[int, int, int, dict[int, bytes]]],
    tree: Mapping[str, tuple[str, ...]] = TREE,
) -> bytes:
    lines: list[str] = []
    for tag, items in tree.items():
        lines += [f"<{tag}>", *items, f"</{tag}>", ""]
    for name, (start, end, fill, _) in memories.items():
        lines += [
            f"<{name}>",
            "#Data: dwStart dwEnd dwOffset eInit bInit dwPagePerCluster dwPageSize",
            f"Data: {start:04X} {end:04X} {GEOMETRY.format(fill=fill)}",
            f"{name}Data",
            f"</{name}>",
            "",
        ]
    for name, (*_, data) in memories.items():
        records = [
            line for address, chunk in data.items() for line in _s2(address, chunk)
        ]
        lines += [f"<{name}Data>", *records, "S9030000FC", f"</{name}Data>"]
    return "\r\n".join([*lines, ""]).encode("cp1252")


def _compiler_output() -> CompilerOutput:
    return read_x19(_output(MEMORIES))


def _image(name: str) -> dict[int, int]:
    result: dict[int, int] = {}
    for address, chunk in MEMORIES[name][3].items():
        result |= {address + i: value for i, value in enumerate(chunk)}
    return result


def _sensor(drivers: tuple[ModuleDriver, ...] = DRIVERS, **options) -> FakeEcon1Device:
    device = FakeEcon1Device(**options)
    for address, data in _driver_table(0x7AA8, drivers).items():
        device.store(0, MemoryType.FLASH, address, data)
    device.store(1, MemoryType.EEPROM, 0x0002, b"\x0d\x0c\x0b\x0a")
    device.store(0, MemoryType.EEPROM, UNIQUE_ID_ADDRESS, UNIQUE_IDS)
    return device


async def _download(device: FakeEcon1Device, output: CompilerOutput, **options):
    return await download(
        device, output, project_id=0x76B6E51A, sleep=Pauses(), **options
    )


def test_the_project_id_comes_from_the_date_and_time():
    assert make_project_id(datetime(2026, 12, 20, 22, 49, 50)) == 0x76B6E51A
    assert make_project_id(datetime(3000, 12, 31, 0, 0, 0)) == 0x10760001


def test_the_plan_follows_the_device_list_and_skips_firmware():
    planned = plan(_compiler_output())
    assert [device.device for device in planned.devices] == [1, 0]
    assert planned.skipped == ("Device0FirmwareFlash", "Device0PluginFlash")
    assert planned.module_drivers == DRIVERS
    names = [
        memory.name if isinstance(memory, BcuPlan) else memory.memory.name
        for device in planned.devices
        for memory in device.memories
    ]
    assert names == [
        "Device1ApplicationFlash",
        "Device0BcuEeprom",
        "Device0ApplicationFlash",
        "Device0ApplicationEeprom",
    ]
    flash = planned.devices[1].memories[1]
    assert isinstance(flash, MemoryPlan) and flash.memory_type is MemoryType.FLASH
    # The page of 0x6200 holds only the fill byte.
    assert [cluster.start for cluster in flash.clusters] == [0x6000, 0x6100]
    assert flash.clusters[1].pages[0].writes == (
        (0x10, bytes(range(0x20, 0x2B))),
        (0x1B, bytes(range(0x2B, 0x36))),
        (0x26, bytes(range(0x36, 0x3E))),
        (0x50, b"\x99"),
    )


def test_the_bcu_keeps_its_identity_and_holds_only_the_individual_address():
    bcu = plan(_compiler_output()).devices[1].memories[0]
    assert isinstance(bcu, BcuPlan)
    assert bcu.writes == (
        MemoryWrite(0x010D, b"\x00", verify=True),
        MemoryWrite(0x0116, b"\x01", verify=True),
        MemoryWrite(0x0100, b"\xff", verify=True),
        MemoryWrite(0x0105, bytes(range(1, 9)) + b"\x00", verify=True),
        MemoryWrite(0x0116, b"\x01", verify=True),
        MemoryWrite(0x0119, b"\x00\x01", verify=True),
        MemoryWrite(0x01FE, b"\xaa", verify=True),
        MemoryWrite(0x010D, b"\xff", verify=False),
    )


def test_bytes_outside_a_memory_are_refused():
    start, end, fill, data = MEMORIES["Device0ApplicationEeprom"]
    memories = {
        **MEMORIES,
        "Device0ApplicationEeprom": (start, end, fill, data | {0x56: b"\x01"}),
    }
    with pytest.raises(LkExtError, match="defines bytes outside"):
        plan(read_x19(_output(memories)))


def test_a_memory_offset_is_refused():
    text = _output(MEMORIES).replace(
        b"Data: 10000 101FF 0000", b"Data: 10000 101FF 0010"
    )
    with pytest.raises(LkExtError, match="unsupported offset"):
        plan(read_x19(text))


def _without(mapping, name):
    return {key: value for key, value in mapping.items() if key != name}


@pytest.mark.parametrize(
    ("tree", "memories", "message"),
    [
        ({**TREE, "ListeDevice": ("Device2",)}, MEMORIES, "Unknown device Device2"),
        ({**TREE, "Device1": ("Device0Application",)}, MEMORIES, "Unknown segment"),
        ({**TREE, "Device1": ("Device1Foo",)}, MEMORIES, "Unknown segment"),
        (
            {**TREE, "Device1Application": ("Device1ApplicationRam",)},
            MEMORIES,
            "has no memory Device1ApplicationRam",
        ),
        (
            {**TREE, "Device1Application": ("Device1ApplicationRom",)},
            {**MEMORIES, "Device1ApplicationRom": MEMORIES["Device1ApplicationFlash"]},
            "Unknown memory Device1ApplicationRom",
        ),
        ({**TREE, "ListeDevice": ()}, MEMORIES, "lists no device"),
        (
            {**TREE, "Device0Application": ("Device0ApplicationEeprom",)},
            _without(MEMORIES, "Device0ApplicationFlash"),
            "does not download Device0ApplicationFlash",
        ),
        (_without(TREE, "Device1"), MEMORIES, "has no list Device1"),
    ],
)
def test_a_malformed_compiler_output_is_refused(tree, memories, message):
    with pytest.raises(LkExtError, match=message):
        plan(read_x19(_output(memories, tree)))


def test_the_compiled_module_drivers_come_from_the_configuration_table():
    start, end, fill, data = MEMORIES["Device0ApplicationFlash"]
    table = bytearray(data[0x6000])
    table[0x1C:0x20] = b"\xff\xff\xff\xff"
    memories = {
        **MEMORIES,
        "Device0ApplicationFlash": (start, end, fill, {**data, 0x6000: bytes(table)}),
    }
    assert plan(read_x19(_output(memories))).module_drivers == ()
    memories["Device0ApplicationFlash"] = (
        start,
        end,
        fill,
        {**data, 0x6080: b"\x1a\x00"},
    )
    with pytest.raises(LkExtError, match="26 module drivers"):
        plan(read_x19(_output(memories)))


async def test_download_writes_the_configuration_and_never_the_firmware():
    device = _sensor()
    bcu_before = bytes(device.bcu)
    progress: list[tuple[int, int]] = []
    output = _compiler_output()
    identification = await _download(
        device, output, progress=lambda *p: progress.append(p)
    )

    assert identification.project_ids == (0x01020304, 0x0A0B0C0D)
    assert identification.module_drivers == DRIVERS
    assert identification.system.firmware == 0x020A
    assert identification.unique_ids == UNIQUE_IDS
    assert [frame.hex(" ") for frame in device.commands] == [
        # identification
        "aa 41",
        "aa 49 00 00",
        "aa 4a 03",
        "aa 40",
        "aa 4e",
        "aa 49 00 00",
        "aa 4a 03",
        "aa 49 00 01",
        "aa 4a 02",
        "aa 49 00 00",
        "aa 4a 02",
        "aa 43 ff",
        # device 1
        "aa 41",
        "aa 49 00 01",
        "aa 4a 02",
        "aa 43 ff",
        "aa 49 00 01",
        "aa 4a 03",
        "aa 45 01 00 00 00 01 00 01 00",
        "aa 46",
        "aa 44 01 00 00 00 01 00",
        "aa 45 01 01 00 00 01 00 01 00",
        "aa 46",
        "aa 44 01 01 00 00 01 00",
        "aa 49 00 01",
        "aa 4a 02",
        # device 0
        "aa 49 00 00",
        "aa 4f ff ff ff ff",
        "aa 43 ff",
        "aa 49 00 00",
        "aa 4a 03",
        "aa 45 00 60 00 00 01 00 01 ff",
        "aa 46",
        "aa 44 00 60 00 00 01 00",
        "aa 45 00 61 00 00 01 00 01 ff",
        "aa 46",
        "aa 44 00 61 00 00 01 00",
        "aa 43 ff",
        "aa 49 00 00",
        "aa 4a 02",
        "aa 45 00 00 02 00 00 54 01 ff",
        "aa 46",
        "aa 44 00 00 02 00 00 54",
        "aa 49 00 00",
        "aa 4f 76 b6 e5 1a",
        "aa 42",
    ]
    assert device.running
    assert device.project_ids == [0xFFFFFFFF, 0x76B6E51A]
    rbg_id_writes = [entry for entry in device.log if entry[:2] == ("write", 0x0002)]
    assert rbg_id_writes == [
        ("write", 0x0002, b"\xff\xff\xff\xff"),
        ("write", 0x0002, b"\x1a\xe5\xb6\x76"),
    ]

    flash = _image("Device0ApplicationFlash")
    assert device.memory_bytes(0, MemoryType.FLASH, 0x6000, 0x200) == bytes(
        flash.get(a, 0xFF) for a in range(0x6000, 0x6200)
    )
    assert device.memory_bytes(0, MemoryType.FLASH, 0x6200, 2) == bytes([ERASED]) * 2
    assert device.memory_bytes(0, MemoryType.FLASH, 0x0000, 2) == bytes([ERASED]) * 2
    assert device.memory_bytes(0, MemoryType.FLASH, 0x8400, 1) == bytes([ERASED])
    rbg = _image("Device1ApplicationFlash")
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10000, 0x200) == bytes(
        rbg.get(a, 0) for a in range(0x10000, 0x10200)
    )
    assert device.memory_bytes(0, MemoryType.EEPROM, 0x0010, 2) == b"\x10\x11"

    kept = (0x0101, 0x0102, 0x0103, 0x0104, 0x0117, 0x0118, 0x01FF)
    assert all(device.bcu[a] == bcu_before[a] for a in kept)
    assert device.bcu[0x010D] == 0xFF and device.bcu[0x0116] == 0x01
    assert device.bcu[0x0105:0x010D] == bytes(range(1, 9))
    assert device.bcu[0x0119:0x011B] == b"\x00\x01" and device.bcu[0x01FE] == 0xAA
    bcu_writes = [entry for entry in device.log if entry[0] == "memory write"]
    assert bcu_writes[0][1:] == (0x010D, b"\x00") and bcu_writes[-1][1:] == (
        0x010D,
        b"\xff",
    )

    total = plan(output).octets
    assert progress[0] == (0, total) and progress[-1] == (total, total)
    assert all(a[0] <= b[0] for a, b in pairwise(progress))


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"mask": 0x0701}, "mask version 0x0701"),
        ({"manufacturer": 0x83}, "manufacturer code 131"),
    ],
)
async def test_a_wrong_bcu_is_refused_before_the_bootloader(options, message):
    device = _sensor(**options)
    with pytest.raises(IdentificationError, match=message):
        await _download(device, _compiler_output())
    assert not device.commands


@pytest.mark.parametrize(
    ("system", "error", "message"),
    [
        ((0x0105, 0x0042, 0x020A), IdentificationError, "bootloader ID 0x0105"),
        ((0x0104, 0x0043, 0x020A), IdentificationError, "hardware ID 0x0043"),
        ((0x0104, 0x0042, 0x0209), FirmwareError, "runs firmware 0x0209"),
        ((0x0104, 0x0042, 0xFFFF), FirmwareError, "does not write firmware"),
    ],
)
async def test_a_wrong_controller_is_refused_and_started_again(system, error, message):
    device = _sensor(system=system)
    with pytest.raises(error, match=message):
        await _download(device, _compiler_output())
    assert [frame[1] for frame in device.commands] == [0x41, 0x49, 0x4A, 0x40, 0x42]
    assert device.running and not device.project_ids
    assert not any(entry[0] == "memory write" for entry in device.log)


@pytest.mark.parametrize(
    "drivers",
    [
        DRIVERS[:1],
        (DRIVERS[0], ModuleDriver(0x0043, 0, 7, 0x8C80)),
        (*DRIVERS, ModuleDriver(0x800F, 0, 1, 0x7480)),
    ],
)
async def test_other_module_drivers_are_refused(drivers):
    device = _sensor(drivers)
    with pytest.raises(FirmwareError, match="does not write module drivers"):
        await _download(device, _compiler_output())
    assert device.commands[-1] == b"\xaa\x42" and not device.project_ids
    assert not any(entry[0] == "memory write" for entry in device.log)


async def test_a_device_without_a_driver_table_is_refused():
    device = _sensor()
    device.store(0, MemoryType.FLASH, 0x601C, b"\xff\xff\xff\xff")
    with pytest.raises(FirmwareError, match=r"SmartSensor \(none\)"):
        await _download(device, _compiler_output())


async def test_too_many_module_drivers_are_refused():
    device = _sensor()
    device.store(0, MemoryType.FLASH, 0x7AA8, (26).to_bytes(2, "little"))
    with pytest.raises(IdentificationError, match="26 module drivers"):
        await _download(device, _compiler_output())
    assert device.running


async def test_a_failing_memory_is_sent_again_with_every_byte():
    device = _sensor()
    progress: list[tuple[int, int]] = []
    output = _compiler_output()
    # The first page of the RBG flash is lost in all three tries.
    device.drop_window_writes = 3
    await _download(device, output, progress=lambda *p: progress.append(p))
    starts = [frame[2:5] for frame in device.commands if frame[1] == 0x45]
    assert starts[:4] == [
        b"\x01\x00\x00",
        b"\x01\x00\x00",
        b"\x01\x01\x00",
        b"\x00\x60\x00",
    ]
    rbg = _image("Device1ApplicationFlash")
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10000, 0x200) == bytes(
        rbg.get(a, 0) for a in range(0x10000, 0x10200)
    )
    assert progress[-1][0] == progress[-1][1] == plan(output).octets + 0x200 - 3
    assert all(a[0] <= b[0] for a, b in pairwise(progress))
    assert device.project_ids[-1] == 0x76B6E51A


async def test_a_memory_that_fails_again_aborts_with_an_invalid_project_id():
    device = _sensor()
    device.drop_window_writes = 1000
    with pytest.raises(BootloaderError, match="Device1ApplicationFlash could not be"):
        await _download(device, _compiler_output())
    assert device.memory_bytes(1, MemoryType.EEPROM, 0x0002, 4) == b"\xff" * 4
    assert device.commands[-1] != b"\xaa\x42"


ORIGINAL = ORIGINALS / "Log" / "CompilerOutput.x19"


def _original() -> CompilerOutput:
    if not ORIGINAL.is_file():
        pytest.skip("Optional original compiler output is not installed")
    return read_x19(ORIGINAL.read_bytes())


def test_the_original_compiler_output_is_planned():
    planned = plan(_original())
    assert [device.device for device in planned.devices] == [1, 0]
    assert planned.skipped == ("Device0FirmwareFlash", "Device0PluginFlash")
    assert [driver.module_type for driver in planned.module_drivers] == [
        0x0010,
        0x0043,
        0x0011,
    ]
    for device in planned.devices:
        for memory in device.memories:
            if isinstance(memory, MemoryPlan):
                assert memory.clusters
                for cluster in memory.clusters:
                    for page in cluster.pages:
                        assert all(len(chunk) <= 11 for _, chunk in page.writes)
                        assert all(o + len(c) <= 0x100 for o, c in page.writes)


async def test_the_original_compiler_output_is_downloaded_into_a_simulated_device():
    output = _original()
    planned = plan(output)
    device = _sensor(planned.module_drivers)
    await _download(device, output)
    for memory in output.memories():
        if not memory.name.startswith(("Device0Application", "Device1Application")):
            continue
        image = output.data(memory)
        kind = MemoryType.FLASH if memory.name.endswith("Flash") else MemoryType.EEPROM
        sent = next(
            m
            for d in planned.devices
            for m in d.memories
            if isinstance(m, MemoryPlan) and m.memory.name == memory.name
        )
        for cluster in sent.clusters:
            assert device.memory_bytes(
                memory.device, kind, cluster.start, cluster.size
            ) == bytes(
                image.get(a, memory.b_init)
                for a in range(cluster.start, cluster.start + cluster.size)
            )
    assert device.project_ids[-1] == 0x76B6E51A and device.commands[-1] == b"\xaa\x42"


def test_a_missing_section_is_refused():
    text = (
        _output(MEMORIES)
        .replace(b"<Device1ApplicationFlashData>", b"<Other>")
        .replace(b"</Device1ApplicationFlashData>", b"</Other>")
    )
    with pytest.raises(
        LkExtError, match="names missing sections: Device1ApplicationFlashData"
    ):
        plan(read_x19(text))


@pytest.mark.parametrize("project_id", [-1, 0xFFFFFFFF, 0x100000000])
async def test_an_invalid_project_id_is_refused_before_the_bus(project_id):
    device = _sensor()
    with pytest.raises(ValueError, match="Invalid project id"):
        await download(
            device, _compiler_output(), project_id=project_id, sleep=Pauses()
        )
    assert not device.log and not device.commands


async def test_a_failed_identification_starts_the_application_again():
    device = _sensor()
    device.fail_reads = 3
    with pytest.raises(BootloaderError, match="SystemInfo response"):
        await _download(device, _compiler_output())
    assert device.commands[-1] == b"\xaa\x42" and device.running


async def test_a_later_cluster_failure_keeps_the_progress_consistent():
    device = _sensor()
    device.wrong_checksums = {0x10100}
    progress: list[tuple[int, int]] = []
    output = _compiler_output()
    await _download(device, output, progress=lambda *p: progress.append(p))
    starts = [frame[2:5] for frame in device.commands if frame[1] == 0x45]
    assert starts[:4] == [
        b"\x01\x00\x00",
        b"\x01\x01\x00",
        b"\x01\x00\x00",
        b"\x01\x01\x00",
    ]
    assert progress[-1][0] == progress[-1][1] == plan(output).octets + 0x200
    assert all(a[0] <= b[0] for a, b in pairwise(progress))
    # The memories after the fallback are sent as planned again.
    assert starts[4:6] == [b"\x00\x60\x00", b"\x00\x61\x00"]


async def test_a_failed_bcu_write_aborts_with_an_invalid_project_id():
    device = _sensor()
    device.stuck_bcu = {0x0105}
    with pytest.raises(CompareMismatch):
        await _download(device, _compiler_output())
    assert device.project_ids == [0xFFFFFFFF]
    assert device.commands[-1] != b"\xaa\x42"


async def test_the_configuration_is_compiled_again_with_the_module_ids_of_the_device():
    received: list[bytes] = []

    def recompile(ids: bytes) -> CompilerOutput:
        received.append(ids)
        return _compiler_output()

    await _download(_sensor(), _compiler_output(), recompile=recompile)
    assert received == [UNIQUE_IDS]

    with pytest.raises(LkExtError, match="other module drivers"):
        await _download(
            _sensor(),
            _compiler_output(),
            recompile=lambda ids: plan_free_output(),
        )


def plan_free_output() -> CompilerOutput:
    """An output whose configuration table lists no module drivers."""
    start, end, fill, data = MEMORIES["Device0ApplicationFlash"]
    table = bytearray(data[0x6000])
    table[0x1C:0x20] = b"\xff\xff\xff\xff"
    return read_x19(
        _output(
            {
                **MEMORIES,
                "Device0ApplicationFlash": (
                    start,
                    end,
                    fill,
                    {**data, 0x6000: bytes(table)},
                ),
            }
        )
    )
