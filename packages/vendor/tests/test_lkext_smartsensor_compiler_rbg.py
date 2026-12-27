"""The SmartSensor configuration compiler, part 11: the display unit's parameter blocks in the
main controller.

The synthetic expectations are written out from the block layouts, not produced by the code
under test. The original compiler output of one device and its project are optional local
test data.
"""

import zipfile
from collections.abc import Mapping, Sequence

import pytest
from lkext_smartsensor_compiler_support import DEVICE, ORACLE, PROJECT, Probe, rec

from xknxeditor.vendor.lkext import Record, RecordType, read_blob
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    UNIQUE_ID_SIZE,
    CompilerError,
    Context,
    communication,
    compile_device,
    system,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.rbg import rbg
from xknxeditor.vendor.lkext.x19 import CompilerOutput, parse_hex, read_x19

T = RecordType
UPC = "UserSoftwareUPC"
GENERAL, LINES, SCENES = 0x7B06, 0x7B46, 0x8046
ALARMS, CALL, TEMPERATURE = 0x8078, 0x809E, 0x80B0
OBJECTS, REGISTERS, TIMERS = 0x6034, 0x6BF8, 0x78C6

# Handles of the display unit built by unit().
SYS, UNIT, DISPLAY, MORE, LEVEL0, ROOM, CALLS = 1, 2, 3, 4, 5, 6, 7
# Variables 20.. have the kinds 0..11 (and the numbers 0..11), timers 40.. the kinds
# 0x10, 0x11, 0x12 (and the numbers 0, 1, 2).
VARIABLE = 20
TIMER = 40


def obj(handle: int, number: int, parent: int, function: int, size: int = 1) -> Record:
    """A communication object with the function code ``function`` (Param9) and the data
    format ``size`` (Param8)."""
    params = {4: number, 8: size, 9: function}
    return rec(handle, T.COM_OBJECT, parent, params=params)


def register(handle: int, parent: int, number: int) -> Record:
    return rec(handle, T.REGISTER, parent, params={4: number, 16: 1})


def unit(
    *extra: Record, replace: Mapping[int, Record | None] | None = None
) -> list[Record]:
    """A display unit with every record, variable and timer its blocks need; ``replace``
    swaps (or with None drops) records by handle."""
    base = [
        rec(SYS, T.SYSTEM),
        rec(UNIT, T.ROOM_CONTROL_UNIT, SYS),
        rec(DISPLAY, T.DISPLAY, UNIT, next=MORE),
        rec(MORE, T.CONTINUATION, DISPLAY),
        rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY),
        rec(ROOM, T.ROOM_TEMPERATURE, UNIT),
        rec(CALLS, T.CALL_SYSTEM, UNIT),
        *(rec(VARIABLE + k, T.VARIABLE, UNIT, params={4: k}) for k in range(12)),
        *(
            rec(TIMER + i, T.MEMORY_TIMER, UNIT, params={4: kind, 15: 4})
            for i, kind in enumerate((0x10, 0x11, 0x12))
        ),
    ]
    changes = replace or {}
    kept = [changes.get(r.handle, r) for r in base]
    return [r for r in kept if r is not None] + list(extra)


def build(records: Sequence[Record]) -> CompilerOutput:
    return compile_device(
        records, physical_address=0x1109, parts=(communication, system, rbg)
    )


def upc(output: CompilerOutput, start: int, length: int) -> bytes:
    data = parse_hex(output.section(UPC))
    return bytes(data[start + i] for i in range(length))


def object_fields(output: CompilerOutput, number: int) -> bytes:
    """Bytes 2 to 5 of the object descriptor: module index, then the value (12 bits) beside
    Param12 (0 here)."""
    return upc(output, OBJECTS + 2 + 8 * number + 2, 4)


def register_fields(output: CompilerOutput, position: int) -> tuple[int, int]:
    """Number and data point of the register descriptor at ``position``."""
    entry = upc(output, REGISTERS + 2 + 10 * position, 10)
    return entry[1], int.from_bytes(entry[6:8], "little", signed=True)


def vendor_text(records: Sequence[Record]) -> str:
    with pytest.raises(CompilerError) as error:
        build(records)
    return error.value.vendor_text


def enum(name: str, value: int) -> str:
    return f"Dieses enum '{name} = {value} wird nicht unterstützt!"


def without(*handles: int) -> dict[int, Record | None]:
    return dict.fromkeys(handles)


def test_general_block_of_a_bare_display_unit() -> None:
    assert upc(build(unit()), GENERAL, 0x40) == bytes.fromhex(
        "4300 00 08 0000 EF E0 00 00 FFFF FFFF 00 00" + "FFFF" * 22 + "0B00 FFFF"
    )


def test_general_block() -> None:
    records = unit(
        rec(200, T.CONTROLLER_FUNCTION),
        register(210, 200, 0),
        register(211, UNIT, 0),
        obj(100, 7, UNIT, 0x3E, size=8),
        obj(101, 3, DISPLAY, 0x2C, size=8),
        obj(102, 9, LEVEL0, 0x3D),
        obj(103, 4, SYS, 0x1E),
        obj(104, 0, DISPLAY, 0x0D),
        obj(105, 1, DISPLAY, 0x26),
        obj(106, 2, DISPLAY, 0x38),
        replace={
            DISPLAY: rec(
                DISPLAY,
                T.DISPLAY,
                UNIT,
                next=MORE,
                params={5: 1, 7: 2, 10: 1, 16: 1, 18: 1},
            ),
            MORE: rec(MORE, T.CONTINUATION, DISPLAY, params={5: 2, 6: 1, 13: 1}),
            SYS: rec(SYS, T.SYSTEM, params={7: 0x42}, bools=(3, 4)),
            LEVEL0: rec(
                LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, params={8: 1, 9: 0x33}, bools=(7, 9)
            ),
        },
    )
    output = build(records)
    # Register index 1: the controller's register sorts first. Polarities: zero Display
    # Param9/13/17, brightness object of 1 byte; Param19 and continuation Param11 zero,
    # master object of 1 byte, System Bool3 and Bool4. Knob lighting 2, backlight 2, Display
    # level 0 Bool9 and Bool7, continuation Param13. Master value Display level 0 Param9,
    # alarm value System Param7.
    assert upc(output, GENERAL, 0x40) == bytes.fromhex(
        "4300 00 08 0100 5A AD 00 DA 0700 0400 33 42"
        "0000 0100" + "FFFF" * 3 + "0300" + "FFFF" * 10 + "0900" + "FFFF" * 4 + "0200"
        "0B00 FFFF"
    )
    assert object_fields(output, 7) == bytes.fromhex("0000 0000")
    assert object_fields(output, 9) == bytes.fromhex("0000 0012")
    assert object_fields(output, 2) == bytes.fromhex("0000 0017")


def lines() -> list[Record]:
    """Level 0 lines 50 (id 2, a value) and 51 (id 0, none), a menu 60 with level 1 lines
    61 (id 5, value), 62 (id 4, light scene), 63 (id 6, none), 66 (id 7, text with feedback),
    67 (id 8) and, on the page of line 63, line 65 (id 40, access control)."""
    return [
        rec(50, T.DISPLAY_LEVEL_0_LINE, LEVEL0, params={1: 3, 5: 1}),
        obj(150, 10, 50, 0x03),
        obj(151, 11, 50, 0x0C),
        register(152, 50, 5),
        rec(51, T.DISPLAY_LEVEL_0_LINE, LEVEL0, params={1: 1, 5: 4}),
        rec(60, T.DISPLAY_LEVEL_1, DISPLAY),
        rec(61, T.LINE, 60, params={1: 2, 4: 4}),
        rec(70, T.FUNCTION_VALUE, 61, params={12: 4, 13: 6, 16: 0x1234}),
        rec(62, T.LINE, 60, params={1: 1, 4: 0x0A}),
        rec(71, T.FUNCTION_SCENE, 62, params={9: 5}),
        rec(63, T.LINE, 60, params={1: 3}),
        rec(64, T.DISPLAY_LEVEL_1, 63),
        rec(65, T.LINE, 64, params={1: 1, 4: 0x0D}),
        rec(72, T.FUNCTION_ACCESS_CONTROL, 65, params={9: 1, 10: 6}),
        rec(66, T.LINE, 60, params={1: 4, 4: 9}),
        rec(73, T.FUNCTION_ASCII, 66, params={10: 1}),
        rec(67, T.LINE, 60, params={1: 5, 4: 0x0B}),
    ]


def test_lines_block() -> None:
    output = build(unit(*lines()))
    # Code, line id, position, main object, status object; data points 1.. by line id.
    assert upc(output, LINES, 6 * 8) == bytes.fromhex(
        "04 02 FFFF 0A00 0B00"
        "13 04 0400 FFFF FFFF"
        "07 05 3412 FFFF FFFF"
        "11 07 FFFF FFFF FFFF"
        "14 08 FFFF FFFF FFFF"
        "19 28 FFFF FFFF FFFF"
    )
    assert LINES + 6 * 8 not in parse_hex(output.section(UPC))
    assert object_fields(output, 10) == bytes.fromhex("0000 0020")
    assert object_fields(output, 11) == bytes.fromhex("0000 0021")
    # The line's register carries data point 1 + 0x39.
    assert register_fields(output, 0) == (0x3A, 0x3A)


@pytest.mark.parametrize(
    ("function", "element", "code"),
    [
        (5, None, 0x0D),
        (6, None, 0x0E),
        (7, None, 0x0F),
        (8, None, 0x10),
        (0x0B, None, 0x14),
        (9, None, 0x12),
        (0x0D, None, 0x16),
        (0x0D, rec(70, T.FUNCTION_ACCESS_CONTROL, 61, params={9: 1, 10: 4}), 0x17),
        (0x0D, rec(70, T.FUNCTION_ACCESS_CONTROL, 61, params={9: 1, 10: 7}), 0x1A),
        *(
            (4, rec(70, T.FUNCTION_VALUE, 61, params={12: 5, 13: eis}), code)
            for eis, code in (
                (2, 4),
                (3, 5),
                (4, 6),
                (7, 8),
                (9, 9),
                (0x0A, 0x0A),
                (0x0D, 0x0B),
                (0x0E, 0x0C),
            )
        ),
    ],
)
def test_line_codes(function: int, element: Record | None, code: int) -> None:
    records = unit(
        rec(60, T.DISPLAY_LEVEL_1, DISPLAY),
        rec(61, T.LINE, 60, params={1: 1, 4: function}),
        *((element,) if element else ()),
    )
    assert upc(build(records), LINES, 8) == bytes((code, 4)) + b"\xff" * 6


def test_alarms_block() -> None:
    records = unit(
        rec(78, T.SOFTWARE_MODULE_FOLDER, UNIT),
        rec(79, T.SOFTWARE_MODULE_FOLDER, UNIT),
        rec(80, T.ALARM_MESSAGE, 78),
        rec(81, T.ALARM_MESSAGE, 79, params={16: 1}),
        obj(180, 20, 78, 0x18),
        obj(181, 22, 79, 0x10),
        obj(182, 21, 79, 0x18),
        register(183, 78, -2),
    )
    output = build(records)
    # Acknowledge objects, data points minus 1, flags of the alarms whose Param16 is 0.
    assert upc(output, ALARMS, 0x26) == bytes.fromhex(
        "1400 1500" + "0000" * 10 + "00 01" + "00" * 10 + "01 00"
    )
    assert object_fields(output, 20) == bytes.fromhex("0000 2030")
    assert object_fields(output, 21) == bytes.fromhex("0000 2031")
    assert register_fields(output, 0) == (0x3A, 0x3A)


def test_alarms_block_without_alarms() -> None:
    assert upc(build(unit()), ALARMS, 0x26) == b"\x00" * 0x26


def test_call_system_block() -> None:
    records = unit(
        obj(190, 30, CALLS, 0x90),
        obj(191, 31, CALLS, 0x91),
        obj(192, 32, CALLS, 0x18),
        *(register(193 + i, UNIT, -3) for i in range(4)),
    )
    output = build(records)
    assert upc(output, CALL, 0x12) == bytes.fromhex(
        "1E00 1F00 2000 01 FF 0500 0600 0700 0800 0A00"
    )
    assert [object_fields(output, n) for n in (30, 31, 32)] == [
        bytes.fromhex("0000 2040"),
        bytes.fromhex("0000 2041"),
        bytes.fromhex("0000 2042"),
    ]
    # The four text registers carry the text's data points 1 to 4 (+ 0x39).
    assert [register_fields(output, k) for k in range(4)] == [
        (n, n) for n in (0x3A, 0x3B, 0x3C, 0x3D)
    ]


def test_call_system_block_without_text() -> None:
    output = build(unit(register(193, UNIT, -3)))
    assert upc(output, CALL, 0x12) == bytes.fromhex(
        "FFFF FFFF FFFF FF FF 0500 0600 0700 0800 0A00"
    )
    assert register_fields(output, 0) == (0xFF, -1)


def test_data_points_run_from_lines_over_alarms_to_the_call_system() -> None:
    records = unit(
        rec(50, T.DISPLAY_LEVEL_0_LINE, LEVEL0, params={1: 1, 5: 1}),
        rec(78, T.SOFTWARE_MODULE_FOLDER, UNIT),
        rec(80, T.ALARM_MESSAGE, 78),
        obj(180, 20, 78, 0x18),
        obj(191, 31, CALLS, 0x91),
    )
    output = build(records)
    assert upc(output, ALARMS + 0x18, 1) == b"\x01"
    assert upc(output, CALL + 6, 1) == b"\x03"


def test_light_scenes_block() -> None:
    records = unit(
        rec(90, T.SCENE_FUNCTION, UNIT, params={3: 0x21}),
        obj(140, 0x28, 90, 0x93, size=8),
        obj(141, 0x29, 90, 0xAA),
        obj(142, 0x2A, 90, 0xB8, size=8),
        obj(143, 0x2B, 90, 0x14),
        rec(91, T.SCENE, 90, params={1: 3}),
        obj(144, 0x2C, 91, 0x01),
        rec(92, T.SCENE, 90, params={1: 1, 4: 1}),
    )
    output = build(records)
    # Param3, polarity of scene 3 (Param4 0), data formats of slots 0 and 11, the function
    # objects, the scene objects, the extra object, status variable 9, delay timer 2.
    assert upc(output, SCENES, 0x32) == bytes.fromhex(
        "21 04 01 08 2800"
        + "FFFF" * 9
        + "2900 2A00 FFFF FFFF 2C00"
        + "FFFF" * 5
        + "2B00 0900 0200"
    )
    assert [object_fields(output, n) for n in (0x28, 0x29, 0x2A, 0x2B, 0x2C)] == [
        bytes.fromhex("0000 2000"),
        bytes.fromhex("0000 200A"),
        bytes.fromhex("0000 200B"),
        bytes.fromhex("0000 2020"),
        bytes.fromhex("0000 2012"),
    ]


def test_temperature_block() -> None:
    room = rec(
        ROOM,
        T.ROOM_TEMPERATURE,
        UNIT,
        params={3: 2, 4: 3, 5: -5, 6: 7, 7: 10, 8: 4, 9: 0x2AAB},
    )
    records = unit(
        obj(160, 0x32, ROOM, 0x48), obj(161, 0x33, ROOM, 0x49), replace={ROOM: room}
    )
    output = build(records)
    # Objects, 40 % internal weighting, offsets, change, cyclic times * 6 (16 bits),
    # timers 0x10 and 0x11, variables 0 to 4.
    assert upc(output, TEMPERATURE, 0x1A) == bytes.fromhex(
        "3300 3200 66 FB 07 04 0200 3C00 0000 0100 0000 0100 0200 0300 0400"
    )
    assert object_fields(output, 0x33) == bytes.fromhex("0000 2050")
    assert object_fields(output, 0x32) == bytes.fromhex("0000 2051")


@pytest.mark.parametrize(("sensing", "weight"), [(0, 0xFF), (1, 0x00)])
def test_temperature_with_one_sensor(sensing: int, weight: int) -> None:
    room = rec(ROOM, T.ROOM_TEMPERATURE, UNIT, params={3: sensing, 4: 99})
    assert upc(build(unit(replace={ROOM: room})), TEMPERATURE + 4, 1) == bytes(
        (weight,)
    )


def test_the_last_variable_of_a_kind_wins() -> None:
    output = build(unit(rec(VARIABLE + 12, T.VARIABLE, UNIT, params={4: 9})))
    assert upc(output, SCENES + 0x2E, 2) == b"\x0c\x00"


def scene_function(*objects: Record) -> list[Record]:
    return unit(rec(90, T.SCENE_FUNCTION, UNIT), *objects)


def line(function: int, *extra: Record) -> list[Record]:
    return unit(
        rec(60, T.DISPLAY_LEVEL_1, DISPLAY),
        rec(61, T.LINE, 60, params={1: 1, 4: function}),
        *extra,
    )


def alarm(*extra: Record, flag: int = 0) -> list[Record]:
    return unit(
        rec(78, T.SOFTWARE_MODULE_FOLDER, UNIT),
        rec(80, T.ALARM_MESSAGE, 78, params={16: flag}),
        *extra,
    )


ACK = obj(180, 20, 78, 0x18)


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            unit(replace=without(UNIT)),
            "Suchfehler: Src->Find<int>(Typ, ncIopRaumbediengeraet)",
            id="unit",
        ),
        pytest.param(
            unit(replace=without(DISPLAY, MORE)),
            "Suchfehler: Src->Find<int>(Typ, ncIopDisplay)",
            id="display",
        ),
        pytest.param(
            unit(replace=without(SYS)),
            "Suchfehler: Src->Find<int>(typ, ncIopSystem)",
            id="system",
        ),
        pytest.param(
            unit(replace=without(CALLS)),
            "dmParent->Find<int>(ncIOPRufsystem)",
            id="call",
        ),
        pytest.param(
            unit(rec(8, T.CALL_SYSTEM_MESSAGE, CALLS, next=99)),
            "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds2)",
            id="message",
        ),
        pytest.param(
            unit(replace=without(ROOM)),
            "Find<int>(Typ,ncIopRaumTempMessung)",
            id="temperature",
        ),
        pytest.param(
            unit(
                rec(60, T.LINE, UNIT),
                replace={UNIT: rec(UNIT, T.ROOM_CONTROL_UNIT)},
            ),
            "Suchfehler: Src->Find<int>(Handle, nParent)",
            id="line-parent",
        ),
        pytest.param(
            unit(rec(80, T.ALARM_MESSAGE, UNIT, next=99)),
            "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds)",
            id="chain",
        ),
        pytest.param(
            unit(replace={DISPLAY: rec(DISPLAY, T.DISPLAY, UNIT), MORE: None}),
            "",
            id="display-continuation",
        ),
        pytest.param(unit(replace=without(LEVEL0)), "", id="level0"),
    ],
)
def test_reading_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            unit(*(obj(100 + n, n, DISPLAY, 0x0D) for n in range(24))),
            "Zu viele Objekte für allg. Raumbediengeräteparameter",
            id="objects",
        ),
        pytest.param(
            unit(obj(100, 0, UNIT, 0x3E, size=9)),
            "Ungültiger Objekttyp für allgemeine Raumbediengerät-Parameter gefunden ",
            id="master-format",
        ),
        pytest.param(
            unit(obj(100, 0, DISPLAY, 0x2C, size=4)),
            "Ungültiger Objekttyp für allgemeine Raumbediengerät-Parameter gefunden ",
            id="brightness-format",
        ),
        pytest.param(
            unit(obj(100, 0, DISPLAY, 0x40)),
            enum("TEnumObjectIdentifier", 64),
            id="object-function",
        ),
        pytest.param(
            unit(obj(100, 0, LEVEL0, 0x93)),
            enum("TEnumObjectIdentifier", 147),
            id="object-function-unsigned",
        ),
        pytest.param(
            unit(replace=without(VARIABLE + 11)),
            "Keine Variable für wNrMerkerReglerStatVar gefunden!",
            id="status-variable",
        ),
        pytest.param(
            unit(replace={MORE: rec(MORE, T.CONTINUATION, DISPLAY, params={5: 200})}),
            enum("TEnumDrehknopfBeleuchtung", -56),
            id="knob",
        ),
        pytest.param(
            unit(
                replace={
                    DISPLAY: rec(DISPLAY, T.DISPLAY, UNIT, next=MORE, params={7: 4})
                }
            ),
            enum("TEnumHintergrundBeleuchtung", 4),
            id="backlight",
        ),
        pytest.param(
            unit(
                replace={
                    MORE: rec(MORE, T.CONTINUATION, DISPLAY, params={12: 7, 13: 2})
                }
            ),
            enum("TEnumBool", 7),
            id="continuation-flag",
        ),
        pytest.param(
            unit(
                replace={LEVEL0: rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, params={8: 2})}
            ),
            enum("TEnumDatenformat", 2),
            id="data-format",
        ),
    ],
)
def test_general_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            unit(rec(50, T.DISPLAY_LEVEL_0_LINE, LEVEL0, params={5: 5})),
            enum("TEnumZeilenFunktion", 5),
            id="level0-function",
        ),
        pytest.param(line(0x0E), enum("TEnumFunktion", 14), id="level1-function"),
        pytest.param(
            line(4, rec(70, T.FUNCTION_VALUE, 61, params={12: 6})),
            enum("TEnumEis6AnzeigeFormat", 6),
            id="value-format",
        ),
        pytest.param(line(4), enum("TEnumEISTyp", 0), id="value-missing"),
        pytest.param(
            line(4, rec(70, T.FUNCTION_VALUE, 61, params={13: 5})),
            enum("TEnumEISTyp", 5),
            id="value-type",
        ),
        pytest.param(
            line(9, rec(70, T.FUNCTION_ASCII, 61, params={10: 2})),
            enum("TEnumRueckmeldeArt", 2),
            id="feedback",
        ),
        pytest.param(
            line(0x0D, rec(70, T.FUNCTION_ACCESS_CONTROL, 61, params={9: 1, 10: 3})),
            enum("TEnumStatusByte", 3),
            id="access-status",
        ),
        pytest.param(
            line(0x0D, rec(70, T.FUNCTION_ACCESS_CONTROL, 61, params={9: 2})),
            enum("TEnumAnzeigeArt", 2),
            id="access-display",
        ),
        pytest.param(
            line(5, *(obj(160 + n, n, 61, 0x03) for n in range(3))),
            "Zu viele Objekte für eine Zeile",
            id="objects",
        ),
        pytest.param(
            line(5, obj(160, 0, 61, 0x14)),
            "Ungültiger Objekttyp für Zeile gefunden ",
            id="object-function",
        ),
        pytest.param(
            line(5, register(160, 61, 0), register(161, 61, 1)),
            "Zu viele Register für eine Zeile",
            id="registers",
        ),
    ],
)
def test_line_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


def test_lines_without_data_point_take_no_objects_or_registers() -> None:
    records = line(0, *(obj(160 + n, n, 61, 0x14) for n in range(3)))
    output = build(records)
    assert LINES not in parse_hex(output.section(UPC))


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            scene_function(*(obj(100 + n, n, 90, 0x14) for n in range(22))),
            "Zu viele Objekte für die Lichtszenenfkt",
            id="objects",
        ),
        pytest.param(
            scene_function(obj(100, 0, 90, 0x9F)),
            "Ungültiger Objekttyp für Lichtszenenfunktion gefunden ",
            id="object-function",
        ),
        pytest.param(
            scene_function(obj(100, 0, 90, 0x93, size=2)),
            "Ungültiger Objekttyp für Lichtszenenfunktion gefunden ",
            id="object-format",
        ),
        pytest.param(
            scene_function(rec(91, T.SCENE, 90, params={1: 1, 4: 2})),
            enum("TEnumPolaritaetObjekt", 2),
            id="polarity",
        ),
        pytest.param(
            scene_function(rec(91, T.SCENE, 90, params={1: 9})), "", id="scene-number"
        ),
        pytest.param(
            unit(
                *(
                    rec(TIMER + 3 + i, T.MEMORY_TIMER, UNIT, params={15: 4})
                    for i in range(10)
                )
            ),
            "Zu viele Timer für Raumbediengerät",
            id="timers",
        ),
        pytest.param(
            unit(replace=without(TIMER + 2)),
            "Keine Variable für wNrLichtszVerzTimer gefunden!",
            id="delay-timer",
        ),
        pytest.param(
            unit(replace=without(VARIABLE + 9)),
            "Keine Variable für wNrLichtszStatusVar gefunden!",
            id="status-variable",
        ),
    ],
)
def test_light_scene_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            alarm(*(obj(180 + n, 20 + n, 78, 0x18) for n in range(3))),
            "Zu viele Objekte für eine Verknüpfung",
            id="objects",
        ),
        pytest.param(
            alarm(obj(180, 20, 78, 0x10)),
            "Kein passendes Quittierungsobjekt für Alarm gefunden ",
            id="acknowledge",
        ),
        pytest.param(
            alarm(ACK, register(181, 78, -2), register(182, 78, -2)),
            "Zu viele Register für einen Alarm",
            id="registers",
        ),
        pytest.param(alarm(ACK, flag=2), enum("TEnumBool", 2), id="flag"),
        pytest.param(
            unit(
                rec(78, T.SOFTWARE_MODULE_FOLDER, UNIT),
                ACK,
                *(rec(80 + n, T.ALARM_MESSAGE, 78) for n in range(13)),
            ),
            "",
            id="alarms",
        ),
    ],
)
def test_alarm_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            unit(*(obj(190 + n, n, CALLS, 0x90) for n in range(4))),
            "Zu viele Objekte für Rufsystem",
            id="objects",
        ),
        pytest.param(
            unit(obj(190, 0, CALLS, 0x92)),
            "Ungültiger Objekttyp!",
            id="object-function",
        ),
        pytest.param(
            unit(*(rec(VARIABLE + 12 + i, T.VARIABLE, UNIT) for i in range(10))),
            "Zu viele Variablen für Raumbediengerät",
            id="variables",
        ),
        *(
            pytest.param(
                unit(replace=without(VARIABLE + kind)),
                f"Keine Variable für {name} gefunden!",
                id=name,
            )
            for kind, name in (
                (5, "wNrZwSpeicherTextZ1Var"),
                (6, "wNrZwSpeicherTextZ2Var"),
                (7, "wNrZwSpeicherTextZ3Var"),
                (8, "wNrZwSpeicherTextZ4Var"),
                (10, "wNrSchreibPosTextVar"),
            )
        ),
        pytest.param(
            unit(*(register(193 + i, UNIT, -3) for i in range(5))),
            "Zu viele Register für einen Ruftext",
            id="registers",
        ),
    ],
)
def test_call_system_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


def room(**params: int) -> dict[int, Record | None]:
    columns = {int(k[1:]): v for k, v in params.items()}
    return {ROOM: rec(ROOM, T.ROOM_TEMPERATURE, UNIT, params=columns)}


@pytest.mark.parametrize(
    ("records", "text"),
    [
        pytest.param(
            unit(*(obj(160 + n, n, ROOM, 0x48) for n in range(3))),
            "Zu viele Objekte für Temperaturerfassung",
            id="objects",
        ),
        pytest.param(
            unit(obj(160, 0, ROOM, 0x4A)), "Ungültiger Objekttyp!", id="object-function"
        ),
        *(
            pytest.param(
                unit(replace=without(TIMER + i)),
                f"Keine Variable für {name} gefunden!",
                id=name,
            )
            for i, name in enumerate(
                ("wNrZyklischSendenTimer", "wNrZyklischAbfragenTimer")
            )
        ),
        *(
            pytest.param(
                unit(replace=without(VARIABLE + kind)),
                f"Keine Variable für {name} gefunden!",
                id=name,
            )
            for kind, name in enumerate(
                (
                    "wNrExtTempVar",
                    "wNrIntTempVar",
                    "wNrMittelTempVar",
                    "wNrAbwBisSendenVar",
                    "wNrZaehlerMittelwBildVar",
                )
            )
        ),
        pytest.param(
            unit(replace=room(p3=2, p4=9)),
            enum("TEnumMesswertbildungInternExtern", 9),
            id="weighting",
        ),
        pytest.param(
            unit(replace=room(p3=2, p4=-1)),
            enum("TEnumMesswertbildungInternExtern", -1),
            id="weighting-negative",
        ),
        pytest.param(
            unit(replace=room(p3=3)), enum("TEnumTemperaturErfassung", 3), id="sensing"
        ),
        pytest.param(
            unit(replace=room(p3=0x80)),
            enum("TEnumTemperaturErfassung", -128),
            id="sensing-negative",
        ),
    ],
)
def test_temperature_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


def _oracle() -> tuple[dict[int, int], CompilerOutput, Context]:
    """The original main controller flash and the compile of its device by parts 7, 8 and 11."""
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    eeprom = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom[0x6 + i] for i in range(UNIQUE_ID_SIZE))
    probe = Probe()
    output = compile_device(
        stream.records,
        physical_address=0,
        unique_ids=ids,
        parts=(communication, system, rbg, probe),
    )
    assert probe.ctx is not None
    return parse_hex(oracle.section(UPC)), output, probe.ctx


@pytest.mark.parametrize(
    "name",
    [
        "UserParameterRBGAllgemein",
        "UserParameterRBGZeilen",
        "UserParameterRBGLichtszenen",
        "UserParameterRBGAlarm",
        "UserParameterRBGRufsystem",
        "UserParameterRBGTemperatur",
    ],
)
def test_original_blocks(name: str) -> None:
    expected, _, ctx = _oracle()
    block = ctx.blocks[name]
    memory = block.memory_class
    original = [a for a in range(memory.start, memory.end + 1) if a in expected]
    assert original == list(range(block.origin, block.origin + len(block.data)))
    assert bytes(block.data) == bytes(expected[a] for a in original)


# The records whose objects part 11 numbers.
_OWNERS = frozenset(
    (
        T.ROOM_CONTROL_UNIT,
        T.DISPLAY,
        T.DISPLAY_LEVEL_0,
        T.SYSTEM,
        T.ROOM_TEMPERATURE,
        T.CALL_SYSTEM,
        T.SCENE_FUNCTION,
        T.SCENE,
        T.DISPLAY_LEVEL_0_LINE,
        T.LINE,
    )
)


def test_original_object_fields() -> None:
    expected, output, ctx = _oracle()
    types = {r.handle: r.record_type for r in ctx.source.records}
    numbers = [o.number for o in ctx.objects if types.get(o.record.parent) in _OWNERS]
    assert numbers
    for number in numbers:
        start = OBJECTS + 2 + 8 * number
        assert object_fields(output, number) == bytes(
            expected[start + i] for i in range(2, 6)
        ), number


def test_original_register_table_and_display_unit_timers() -> None:
    expected, output, ctx = _oracle()
    block = ctx.blocks["UserRegisterTabelle"]
    assert bytes(block.data) == bytes(
        expected[block.origin + i] for i in range(len(block.data))
    )
    unit_handle = ctx.source.of_type(T.ROOM_CONTROL_UNIT)[0].handle
    owned = [t.index for t in ctx.timers if t.record.parent == unit_handle]
    assert owned
    for index in owned:
        start = TIMERS + 2 + 6 * index
        assert upc(output, start, 6) == bytes(expected[start + i] for i in range(6))
