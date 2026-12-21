"""The resource gauges of the SmartSensor plug-in's status bar.

The synthetic expectations are worked out from the plug-in's formulas, not produced by the code
under test. The original compiler output of one device and its project are optional local
test data.
"""

import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import DBStream, Record, RecordType, read_blob
from xknxeditor.vendor.lkext.smartsensor import catalog
from xknxeditor.vendor.lkext.smartsensor.compiler.system import KONFIG
from xknxeditor.vendor.lkext.smartsensor.model import Device
from xknxeditor.vendor.lkext.smartsensor.resources import (
    CONNECTIONS,
    EEPROM,
    GROUP_ADDRESSES,
    LABELS,
    OBJECTS,
    RAM,
    TIMERS,
    Resource,
    resources,
)
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
ORACLE = ORIGINALS / "Log" / "CompilerOutput.x19"
DEVICE = "P-044D/BinaryData/P-044D-0_DI-9_244.5FInfo.dat"

T = RecordType


def rec(
    handle: int,
    record_type: int,
    *,
    next: int = 0,
    params: Mapping[int, int] | None = None,
) -> Record:
    """A record; ``params`` by column number (4 is Param4)."""
    values = [0] * 19
    for column, value in (params or {}).items():
        values[column - 1] = value
    return Record(handle, "", int(record_type), 1, 1, next, tuple(values))


def obj(handle: int, number: int, object_type: int = 1, *, next: int = 0) -> Record:
    return rec(handle, T.COM_OBJECT, next=next, params={4: number, 8: object_type})


def data(handle: int, record_type: int, size: int, area: int = 0) -> Record:
    """A register, timer or variable of ``size`` bytes in memory area ``area``."""
    return rec(handle, record_type, params={8: size, 10: area})


def used(records: Sequence[Record]) -> dict[str, int]:
    device = Device(DBStream(version=(), header=None, records=tuple(records)), {})
    return {resource.label.english: resource.used for resource in resources(device)}


def test_labels_and_maxima_in_status_bar_order() -> None:
    result = resources(Device(DBStream(version=(), header=None, records=()), {}))
    assert result == (
        Resource(RAM, 0, 1280),
        Resource(EEPROM, 0, 3584),
        Resource(GROUP_ADDRESSES, 0, 112),
        Resource(CONNECTIONS, 0, 200),
        Resource(OBJECTS, 0, 102),
        Resource(TIMERS, 0, 80),
    )
    assert tuple(resource.label for resource in result) == LABELS


def test_labels_are_translated() -> None:
    labels = catalog.labels()
    assert {label.english: labels[label.english] for label in LABELS} == {
        "Memory status RAM": "Speicherauslastung RAM",
        "Memory status EEPROM": "Speicherauslastung EEPROM",
        "Parametered group addresses": "Parametrierte Gruppenadressen",
        "Parametered connections": "Parametrierte Verbindungen",
        "Objects": "Objekte",
        "Timer": "Timer",
    }


def test_ram_objects_count_bits_and_flags() -> None:
    # 1 + 1 + 4 + 16 bits = 2.75 bytes, rounded up to 3; flag bytes for numbers 0..5: 7 / 2.
    records = [obj(1, 0, 1), obj(2, 1, 1), obj(3, 2, 4), obj(4, 5, 9)]
    assert used(records)[RAM.english] == 3 + 3
    # Two more bits fill the third byte, three more need a fourth.
    assert used([*records, obj(5, 3, 2)])[RAM.english] == 3 + 3
    assert used([*records, obj(5, 3, 3)])[RAM.english] == 4 + 3


@pytest.mark.parametrize("object_type", range(1, 8))
def test_bit_objects(object_type: int) -> None:
    # With a second object the bits fill exactly one byte or need a second; object numbers
    # 0 and 1 take one flag byte.
    filled = [obj(1, 0, object_type), obj(2, 1, 8 - object_type)]
    assert used(filled)[RAM.english] == 1 + 1
    crossing = [obj(1, 0, object_type), obj(2, 1, 9 - object_type)]
    assert used(crossing)[RAM.english] == 2 + 1


@pytest.mark.parametrize(
    ("object_type", "size"),
    [(8, 1), (9, 2), (10, 3), (11, 4), (12, 6), (13, 8), (14, 10), (15, 14)],
)
def test_byte_objects(object_type: int, size: int) -> None:
    # Object number 0 takes one flag byte.
    assert used([obj(1, 0, object_type)])[RAM.english] == size + 1


def test_object_flags_start_at_object_number_0() -> None:
    assert used([obj(1, -3, 8)])[RAM.english] == 1 + 0


def test_object_area_is_param1_of_the_first_continuation() -> None:
    def placed(handle: int, number: int, object_type: int, area: int) -> list[Record]:
        return [
            obj(handle, number, object_type, next=handle + 100),
            rec(handle + 100, T.CONTINUATION, params={1: area}),
        ]

    # Flag bytes for numbers 0..3: 2.
    records = [
        *placed(1, 0, 1, 3),
        *placed(2, 1, 9, 3),
        *placed(3, 2, 2, 4),
        *placed(4, 3, 8, 4),
    ]
    result = used(records)
    # 17 bits rounded up, 10 bits without the 2 left over.
    assert result[EEPROM.english] == 3 + 1
    assert result[RAM.english] == 2
    # One bit rounds up in one EEPROM area and is dropped in the other.
    assert used(placed(1, 0, 1, 3))[EEPROM.english] == 1
    assert used(placed(1, 0, 1, 4))[EEPROM.english] == 0
    # Only the low byte of the first continuation counts.
    second = rec(201, T.CONTINUATION, params={1: 4})
    first = rec(101, T.CONTINUATION, next=201, params={1: 0x103})
    result = used([obj(1, 0, 9, next=101), first, second])
    assert (result[EEPROM.english], result[RAM.english]) == (2, 1)


def test_registers_timers_and_variables() -> None:
    records = [
        data(1, T.REGISTER, 2),
        data(2, T.REGISTER, 33),
        data(3, T.MEMORY_TIMER, 2),
        data(4, T.VARIABLE, 22),
        data(5, T.VARIABLE, 4, area=3),
        data(6, T.REGISTER, 8, area=4),
        data(7, T.REGISTER, 24),
    ]
    result = used(records)
    # Four registers: two flag bytes.
    assert result[RAM.english] == 2 + 33 + 2 + 22 + 24 + 2
    assert result[EEPROM.english] == 4 + 8
    assert result[TIMERS.english] == 1


def test_values_the_plug_in_rejects_count_nothing() -> None:
    records = [
        obj(1, 0, 0),
        obj(2, 1, 16),
        data(3, T.REGISTER, 1, area=2),
        data(4, T.VARIABLE, 15),
        data(5, T.VARIABLE, 21, area=3),
    ]
    result = used(records)
    # Flag bytes for object numbers 0 and 1 and for one register.
    assert (result[RAM.english], result[EEPROM.english]) == (1 + 1, 0)


def test_data_bytes_complete_the_bits_of_objects() -> None:
    # 3 bits of objects plus a 1-byte register: 1.375 bytes, rounded up; one register flag
    # byte and one object flag byte.
    records = [obj(1, 0, 3), data(2, T.REGISTER, 1)]
    assert used(records)[RAM.english] == 2 + 1 + 1


def test_group_addresses_and_connections() -> None:
    records = [
        # Sub-group ids 10 and 11 and two internal groups.
        rec(1, T.COM_OBJECT, next=2, params={14: 10, 15: 0x0901}),
        rec(2, T.CONTINUATION, next=3, params={14: 11, 15: 0x0902, 19: 50}),
        rec(3, T.CONTINUATION, params={19: 51}),
        # Sub-group id 10 again and one without a sub-group id.
        rec(4, T.COM_OBJECT, next=5, params={14: 10, 15: 0x0901}),
        rec(5, T.CONTINUATION, params={15: 0x0903}),
        rec(6, T.COM_OBJECT, params={14: -1, 19: -1}),
        # Links of other records count nothing.
        rec(7, T.INTERNAL_OBJECT, params={14: 12, 19: 52}),
    ]
    result = used(records)
    assert result[GROUP_ADDRESSES.english] == 2
    assert result[CONNECTIONS.english] == 3 + 2
    assert result[OBJECTS.english] == 3


def test_original_device_matches_its_compiler_output() -> None:
    """The counts against the original compiler's tables; RAM and EEPROM against the sums
    worked out by hand from the device's records."""
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    bcu = parse_hex(oracle.section("BcuSoftware"))
    upc = parse_hex(oracle.section("UserSoftwareUPC"))

    def word(name: str) -> int:
        start = KONFIG[name][0]
        return upc[start] | upc[start + 1] << 8

    descriptors = [
        bytes(upc[KONFIG["UserObjectTabelle"][0] + 2 + 8 * i + k] for k in range(8))
        for i in range(word("UserObjectTabelle"))
    ]
    result = {r.label.english: r.used for r in resources(Device.read(stream))}
    assert result == {
        GROUP_ADDRESSES.english: bcu[0x116] - 1,
        CONNECTIONS.english: word("UserVerbindungsTabelle"),
        OBJECTS.english: sum(1 for d in descriptors if d != b"\xff" * 8),
        TIMERS.english: word("UserTimerTabelle"),
        # 366 bits of objects, 542 bytes of registers, timers and variables, 52 flag bytes.
        RAM.english: 640,
        EEPROM.english: 78,
    }
    assert result[CONNECTIONS.english] == 10
