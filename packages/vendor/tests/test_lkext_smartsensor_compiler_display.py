"""The SmartSensor configuration compiler, parts 12 and 13: the display controller's blocks.

The synthetic expectations are written out from the block layouts, not produced by the code
under test. The original compiler output of one device and its project are optional local
test data.
"""

import zipfile
from collections.abc import Mapping, Sequence

import pytest
from test_lkext_smartsensor_compiler import DEVICE, ORACLE, PROJECT, Probe

from xknxeditor.vendor.lkext import Record, RecordType, read_blob
from xknxeditor.vendor.lkext.asm import Block, MemoryClass
from xknxeditor.vendor.lkext.blob import DBStream, Section
from xknxeditor.vendor.lkext.smartsensor.charset import convert_charset
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    UNIQUE_ID_SIZE,
    CompilerError,
    Context,
    Step,
    background_image,
    communication,
    compile_device,
    system,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.display import display
from xknxeditor.vendor.lkext.smartsensor.compiler.display_tables import (
    Datapoint,
    Texts,
    add_datapoint,
    scan_unsigned,
    str_to_float,
    str_to_int,
    write_datapoints,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import RBG
from xknxeditor.vendor.lkext.smartsensor.recover_base import View
from xknxeditor.vendor.lkext.smartsensor.recover_room import _background_image
from xknxeditor.vendor.lkext.x19 import CompilerOutput, parse_hex, read_x19

T = RecordType
SYS, UNIT, DISPLAY, MORE, LEVEL0, CALLS, SCENES = 1, 2, 3, 4, 5, 7, 8
OUTPUT = 100  # the records continuing the scene function: name and texts of each output
CHARSET = bytes(range(256)) * 8

LINES, DATAPOINTS, TEXTS, ENUMS = 0x10C29, 0x113A9, 0x12800, 0x16100
SECOND_TEXTS, ALARM_TEXTS, CALL_TEXTS = 0x14200, 0x12800 + 0x14A0, 0x12800 + 0x15A8
FILLER = bytes.fromhex("00000000 00ff0000")
ONE = "0000803f"


def rec(
    handle: int,
    record_type: int,
    parent: int = 0,
    *,
    next: int = 0,
    params: Mapping[int, int] | None = None,
    bools: tuple[int, ...] = (),
    strings: Mapping[int, str] | None = None,
) -> Record:
    """A record; ``params`` and ``strings`` by column number (4 is Param4), ``bools`` the
    true columns."""
    values = [0] * 19
    for column, value in (params or {}).items():
        values[column - 1] = value
    texts = [""] * 5
    for column, text in (strings or {}).items():
        texts[column - 1] = text
    flags = tuple(column in bools for column in range(1, 11))
    return Record(
        handle,
        "",
        int(record_type),
        parent,
        1,
        next,
        tuple(values),
        flags,
        tuple(texts),
    )


def outputs(*kinds: tuple[int, int]) -> list[Record]:
    """The scene function's outputs: data type and value type of the first ones, switch
    outputs after them; output ``j`` is named ``Outj`` / ``outj``."""
    kinds = kinds + ((1, 0),) * (12 - len(kinds))
    records: list[Record] = []
    for index, (data_type, value_type) in enumerate(kinds):
        name = OUTPUT + 2 * index
        last = index == len(kinds) - 1
        records += [
            rec(
                name,
                T.CONTINUATION,
                next=name + 1,
                params={4: data_type, 5: value_type},
                strings={2: f"Out{index}", 3: f"out{index}"},
            ),
            rec(name + 1, T.CONTINUATION, next=0 if last else name + 2),
        ]
    return records


def unit(
    *extra: Record,
    replace: Mapping[int, Record | None] | None = None,
    scene_outputs: Sequence[Record] | None = None,
) -> list[Record]:
    """A display unit with the records its blocks need; ``replace`` swaps (or with None drops)
    records by handle."""
    base = [
        rec(SYS, T.SYSTEM),
        rec(UNIT, T.ROOM_CONTROL_UNIT, SYS),
        rec(DISPLAY, T.DISPLAY, UNIT, next=MORE),
        rec(MORE, T.CONTINUATION, DISPLAY),
        rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY),
        rec(CALLS, T.CALL_SYSTEM, UNIT),
        rec(SCENES, T.SCENE_FUNCTION, UNIT, next=OUTPUT),
    ]
    changes = replace or {}
    kept = [changes.get(r.handle, r) for r in base]
    chain = outputs() if scene_outputs is None else scene_outputs
    return [r for r in kept if r is not None] + list(chain) + list(extra)


def build(
    records: Sequence[Record], *, charset: bytes | None = CHARSET
) -> CompilerOutput:
    return compile_device(
        records, physical_address=0x1109, parts=(display,), charset=charset
    )


def flash(output: CompilerOutput, start: int, length: int) -> bytes:
    data = parse_hex(output.section("UserSoftwareRBG"))
    return bytes(data[start + i] for i in range(length))


def eeprom(output: CompilerOutput, start: int, length: int) -> bytes:
    data = parse_hex(output.section("UserSoftwareRBGEEPROM"))
    return bytes(data[start + i] for i in range(length))


def line(output: CompilerOutput, slot: int) -> bytes:
    return flash(output, LINES + 8 * slot, 8)


def datapoint(output: CompilerOutput, number: int) -> bytes:
    return flash(output, DATAPOINTS + 26 * (number - 1), 26)


def text(output: CompilerOutput, slot: int, start: int = TEXTS) -> bytes:
    return flash(output, start + 22 * slot, 22).rstrip(b"\0")


def vendor_text(records: Sequence[Record]) -> str:
    with pytest.raises(CompilerError) as error:
        build(records)
    return error.value.vendor_text


def enum(name: str, value: int) -> str:
    return f"Dieses enum '{name} = {value} wird nicht unterstützt!"


def invalid(handle: int, name: str, value: str) -> str:
    return (
        "Parameter enthält ungültige Zeichen!\r\n"
        f'Handle: {handle}\r\nParameter: {name}\r\nWert: "{value}"'
    )


def hexes(*parts: str) -> bytes:
    return bytes.fromhex("".join(parts))


def test_a_device_without_display_unit_has_no_step() -> None:
    probe = Probe()
    compile_device([], physical_address=0, parts=(probe,))
    assert probe.ctx is not None
    assert display(probe.ctx) == {}


def _stream(records: Sequence[Record], *pictures: Section) -> DBStream:
    """A data stream with an ``Image`` section in the form the plug-in saves."""
    body = b"".join(
        b"<" + p.tag.encode() + b">" + p.body + b"</" + p.tag.encode() + b">\r\n"
        for p in pictures
    )
    image = Section("Image", b"\r\n" + body + b"\r\n")
    return DBStream((), None, tuple(records), (image,))


def _picture(tag: str, name: str, value: str) -> Section:
    return Section(tag, f"\r\nName={name}\r\nValue={value}\r\n\r\n".encode())


def test_background_picture_read_back_compiles_to_the_same_pixels() -> None:
    """The bitmap the reconstruction makes of a device's picture compiles to its pixels."""
    pages = bytes((i * 37 + i // 133) & 0xFF for i in range(0x31E))
    read_back = _background_image(View(b"\x85\x30\x06" + pages, 0x108FD))
    assert read_back is not None
    picture = read_back.sections()[0]
    records = unit(
        replace={
            LEVEL0: rec(
                LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, strings={3: "RecoBckGndImage"}
            )
        }
    )
    bitmap = background_image(DBStream((), None, tuple(records), (read_back,)))
    assert bitmap is not None
    assert bitmap.hex().upper() == dict(picture.pairs())["Value"]
    output = compile_device(
        records,
        physical_address=0x1109,
        parts=(display,),
        charset=CHARSET,
        image=bitmap,
    )
    assert flash(output, 0x108EF, 0x32F) == b"\0LCD-Image 1.0\x85\x30\x06" + pages


def test_background_picture_is_found_by_its_name() -> None:
    named = unit(
        replace={LEVEL0: rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, strings={3: "Logo"})}
    )
    assert background_image(_stream(named)) is None
    assert background_image(_stream(unit(), _picture("Image0", "Logo", "00"))) is None
    other = _picture("Image0", "Other", "01")
    assert (
        background_image(_stream(named, other, _picture("Image3", "Logo", "0a0B")))
        == b"\x0a\x0b"
    )
    # Only Image0 to Image9 are read.
    assert background_image(_stream(named, _picture("Image10", "Logo", "00"))) is None
    with pytest.raises(CompilerError, match="no bitmap"):
        background_image(_stream(named, _picture("Image1", "Logo", "0x")))


@pytest.mark.parametrize(
    "bitmap", [b"BM", b"BM" + bytes(8) + (54).to_bytes(4, "little") + bytes(40 + 959)]
)
def test_a_background_picture_needs_every_row(bitmap: bytes) -> None:
    with pytest.raises(CompilerError, match="background picture"):
        compile_device(
            unit(),
            physical_address=0x1109,
            parts=(display,),
            charset=CHARSET,
            image=bitmap,
        )


def test_fixed_blocks_of_a_bare_display_unit() -> None:
    output = build(unit())
    assert flash(output, 0x1004B, 8) == hexes("1e05000003 0a050a")
    assert flash(output, 0x10053, 0x14) == hexes("e803010000" * 4)
    curve = flash(output, 0x10067, 0x6F)
    assert curve[:11] == hexes("00000a00701704 5cf8 0cfe")
    assert curve[-4:] == hexes("3e44 9411")
    assert flash(output, 0x100D6, 0x819) == (
        hexes("0005001400006400") + b"LCDFont 1.0\0" + hexes("000108060a") + CHARSET
    )
    image = flash(output, 0x108EF, 0x32F)
    assert image == b"\0LCD-Image 1.0" + bytes(3 + 0x31E)
    assert flash(output, 0x10C1E, 0x0B) == hexes("08000001 80e803e803 0902")
    assert flash(output, 0x125F1, 1) == b"\0"
    assert flash(output, 0x126FA, 0x24) == hexes("2001ffffffff" * 6)
    assert flash(output, 0x1271E, 1) == b"\0"
    assert eeprom(output, 0x298, 3) == hexes("d204 ff")
    assert 0x100 not in parse_hex(output.section("UserSoftwareRBGEEPROM"))


def test_display_settings() -> None:
    display_record = rec(
        DISPLAY,
        T.DISPLAY,
        UNIT,
        next=MORE,
        params={4: 1, 6: 4, 7: 2, 8: 5, 11: 1, 15: 2},
    )
    settings = rec(
        MORE,
        T.CONTINUATION,
        DISPLAY,
        params={4: 5, 7: 0x11, 8: 0x22, 9: 2, 10: 1},
        bools=(4, 5),
        strings={3: "$10"},
    )
    room = rec(
        UNIT,
        T.ROOM_CONTROL_UNIT,
        SYS,
        params={4: 3, 5: 1, 6: 2, 7: 3, 8: 0x14, 9: 0x15, 10: 1, 11: 2, 12: 0x24}
        | {13: 0x25, 14: 0, 15: 1, 16: 0x34, 17: 0x35},
        bools=(4,),
    )
    lighting = rec(60, T.COM_OBJECT, DISPLAY, params={4: 0, 8: 1, 9: 0x2D})
    replace = {DISPLAY: display_record, MORE: settings, UNIT: room}
    output = build(unit(replace=replace))
    assert flash(output, 0x1004B, 8) == hexes("1e05112201 0a050a")
    # The fourth tone repeats the third one and ends in 0.
    assert flash(output, 0x10053, 0x14) == hexes(
        "b80b031415", "d007022425", "e803013435", "e803013400"
    )
    assert flash(output, 0x100D6, 8) == hexes("0005013c3c3c6403")
    assert flash(output, 0x10C1E, 0x0B) == hexes("0800023c a0e803e803 2a07")
    with_lighting = build(unit(lighting, replace=replace))
    assert flash(with_lighting, 0x10C20, 1) == b"\x05"
    assert eeprom(output, 0x298, 2) == hexes("1000")


def test_system_lines() -> None:
    output = build(unit())
    assert line(output, 0x9F) == FILLER
    assert line(output, 0xA0) == hexes("2022000000ff0000")
    assert line(output, 0xA1) == hexes("2401000000ff0000")
    assert line(output, 0xAA) == hexes("0420b40012ff0200")
    assert line(output, 0xAB) == hexes("042095000fff0600")
    assert line(output, 0xB6) == hexes("0420a0000fff0600")
    assert line(output, 0xB7) == FILLER
    assert line(output, 0xEB) == hexes("0021000006ff0000")
    assert line(output, 0xEC) == hexes("0020000000ff0000")
    assert line(output, 0xEE) == hexes("fc22000300ff1000")
    assert line(output, 0xEF) == hexes("0520f10000ff1600")
    assert text(output, 0xA0) == "zurück".encode("cp1252")
    assert text(output, 0xEE, SECOND_TEXTS) == b"enter Password  "
    # Datapoint 180 shows the texts OK / ok of the save line.
    assert datapoint(output, 180) == hexes("00 06610101", "00" * 12, "01", ONE * 2)
    # Each switch output of the scene function adds four empty texts.
    assert flash(output, ENUMS, 14 + 48) == b"NN\0nn\0OK\0ok\0\0\0" + bytes(48)


def test_system_texts_from_the_display_records() -> None:
    texts = [
        rec(MORE, T.CONTINUATION, DISPLAY, next=10),
        rec(10, T.CONTINUATION, next=11, strings={1: "PIN", 2: "Code", 3: "*", 4: "#"}),
        rec(11, T.CONTINUATION, next=12, strings={1: "Ja", 2: "Yes", 3: "AA", 4: "BB"}),
        rec(12, T.CONTINUATION, next=13, strings={1: "Z", 2: "B", 3: "Sp", 4: "Sv"}),
        rec(13, T.CONTINUATION, strings={1: "Alarme", 2: "Al", 3: "leer", 4: "none"}),
    ]
    output = build(unit(*texts[1:], replace={MORE: texts[0]}))
    # Of the password and alarm list titles the shorter one is centered on the longer one.
    assert text(output, 0xEE) == b" PIN"
    assert text(output, 0xEE, SECOND_TEXTS) == b"Code"
    assert text(output, 0xEB, SECOND_TEXTS) == b"  Al"
    assert text(output, 0xEF) == b"*"
    assert text(output, 0xAA) == b"Sp"
    assert text(output, 0xED, SECOND_TEXTS) == b"B"
    assert flash(output, ENUMS, 15) == b"AA\0BB\0Ja\0Yes\0\0\0"
    assert line(output, 0xEB)[4] == (22 - 6) // 2


def level0(handle: int, *, text: str = "", **params: int) -> list[Record]:
    """A display level 0 line and its continuation; ``params`` as ``p5=...``."""
    columns = {int(k[1:]): v for k, v in params.items()}
    return [
        rec(
            handle,
            T.DISPLAY_LEVEL_0_LINE,
            LEVEL0,
            next=handle + 1,
            params=columns,
            strings={4: text},
        ),
        rec(handle + 1, T.CONTINUATION, strings={4: text.lower()}),
    ]


def test_level_0_lines() -> None:
    flag = rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY, bools=(4,))
    records = [
        *level0(20, text="Temp", p1=1, p4=3, p5=1, p7=5, p8=1, p12=2, p13=1),
        *level0(22, p1=2, p4=1, p5=4, p8=2, p10=4, p11=2),
        *level0(24, p1=3, p4=1, p5=2, p11=3),
        *level0(26, p1=4, p4=1),
    ]
    output = build(unit(*records, replace={LEVEL0: flag}))
    # Height 1 doubles bytes 3 and 4; the value line has datapoint 1.
    assert line(output, 0) == hexes("0532010408ff0401")
    # Height 2 quadruples bytes 3, 4 and (for the time range) 7.
    assert line(output, 1) == hexes("123200000cff0804")
    assert line(output, 2) == hexes("0c32000002ff0d00")
    assert line(output, 3) == hexes("fc12000000ff0000")
    assert line(output, 4) == FILLER
    assert datapoint(output, 1) == hexes(
        "07 00007ac4 00007a44 00000000", ONE, "01 00000000 00000000"
    )
    assert text(output, 0) == b"Temp"
    assert text(output, 0, SECOND_TEXTS) == b"temp"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"p5": 5}, enum("TEnumZeilenFunktion", 5)),
        ({"p5": 1, "p6": 2}, enum("TEnumArtDesWertes", 2)),
        ({"p8": 3}, enum("TEnumZeilenHoehe", 3)),
        ({"p8": 0xFF}, enum("TEnumZeilenHoehe", -1)),
    ],
)
def test_level_0_line_errors(params: dict[str, int], expected: str) -> None:
    assert vendor_text(unit(*level0(20, p1=1, **params))) == expected


LINE = 30  # a level 1 line below the display level 0 record, in slot 4


def level1(function: int, *records: Record, **params: int) -> list[Record]:
    columns = {1: 1, 4: function, 6: 1} | {int(k[1:]): v for k, v in params.items()}
    return [
        rec(
            LINE,
            T.LINE,
            LEVEL0,
            next=LINE + 1,
            params=columns,
            bools=(4,),
            strings={4: "Licht"},
        ),
        rec(LINE + 1, T.CONTINUATION, strings={4: "Light"}),
        *records,
    ]


def function(
    record_type: int, *, more: Sequence[Mapping[int, str]] = (), **values: int
) -> list[Record]:
    """The function record of the line (``p4=`` knob function, ``p7=`` position + 1, other
    ``pN=``) and the records continuing it; ``more`` holds the strings of the function record
    and then of each record continuing it."""
    strings = list(more) or [{}]
    handle = 40
    records = [
        rec(
            handle,
            record_type,
            LINE,
            next=handle + 1 if len(strings) > 1 else 0,
            params={7: 1} | {int(k[1:]): v for k, v in values.items()},
            strings=strings[0],
        )
    ]
    for index, texts in enumerate(strings[1:], 1):
        last = index == len(strings) - 1
        records.append(
            rec(
                handle + index,
                T.CONTINUATION,
                next=0 if last else handle + index + 1,
                strings=texts,
            )
        )
    return records


def test_switch_line() -> None:
    switch = function(
        T.FUNCTION_SWITCH, more=({3: "Aus", 4: "Ein"}, {3: "Off"}), p4=3, p7=4
    )
    output = build(unit(*level1(5, *switch, p6=2)))
    assert line(output, 4) == hexes("0422010103ff0300")
    # The value texts: on (both languages), then off; an empty text becomes a blank.
    assert flash(output, ENUMS + 6, 14) == b"Ein\0 \0Aus\0Off\0"
    assert datapoint(output, 1) == hexes("00 06610101", "00" * 8, ONE, "01", "00" * 8)
    assert datapoint(output, 180)[1:4] == hexes("146101")
    assert text(output, 4) == b"Licht"
    assert text(output, 4, SECOND_TEXTS) == b"Light"


def test_line_without_its_function_record() -> None:
    output = build(unit(*level1(5)))
    assert line(output, 4) == hexes("0422010000ff0000")
    # Four empty texts are added, but the text address stays where it was.
    assert flash(output, ENUMS + 6, 12) == b"\0\0\0\0OK\0ok\0\0\0"
    assert datapoint(output, 1)[1:4] == hexes("066101")
    assert datapoint(output, 180)[1:4] == hexes("066101")


def test_brightness_line() -> None:
    brightness = function(T.FUNCTION_BRIGHTNESS, more=({3: "10", 4: "90", 5: "2,5"},))
    output = build(unit(*level1(6, *brightness)))
    assert line(output, 4) == hexes("0422010000ff0300")
    # Limits in percent, divided by 100/255 as float32 (slightly above 0.39215686).
    assert datapoint(output, 1) == hexes(
        "01 19000000 e5000000 00000000 c9c8c83e 01 00002040 00002040"
    )


def test_value_lines() -> None:
    texts = {1: "-5", 2: "21"}
    signed = function(
        T.FUNCTION_VALUE,
        more=({}, texts),
        p11=0x3FF00000,
        p13=5,
        p14=3,
        p15=1,
        p18=0x3FE00000,
    )
    output = build(unit(*level1(4, *signed)))
    assert line(output, 4) == hexes("0422010000ff0501")
    assert datapoint(output, 1) == hexes(
        "04 fbffffff 15000000 00000000", ONE, "01 0000003f 0000003f"
    )
    scaled = function(T.FUNCTION_VALUE, more=({}, texts), p11=0x40000000, p12=1, p13=3)
    output = build(unit(*level1(4, *scaled)))
    # Format 1: the limits divided by the factor (2.0), rounded half up.
    assert datapoint(output, 1) == hexes(
        "01 feffffff 0b000000 00000000 00000040 01 00000000 00000000"
    )
    words = function(
        T.FUNCTION_VALUE,
        more=({3: "a", 4: "b"}, {1: "0", 2: "1", 3: "A"}),
        p12=4,
        p13=3,
    )
    output = build(unit(*level1(4, *words)))
    assert flash(output, ENUMS + 6, 8) == b"a\0A\0b\0 \0"
    assert datapoint(output, 1)[:5] == hexes("00 06610101")


def test_menu_line() -> None:
    menu = function(T.FUNCTION_MENU_ITEM, p4=3, p7=2)
    output = build(
        unit(
            *level1(12, *menu),
            rec(41, T.FUNCTION_MENU_ITEM, LINE, bools=(4,), params={4: 4, 7: 3}),
        )
    )
    # The last function record counts: knob function 4 is code 7, bit 0 its Bool4.
    assert line(output, 4) == hexes("1c23000002ff0000")


@pytest.mark.parametrize(
    ("line_function", "records", "expected"),
    [
        (14, (), enum("TEnumFunktion", 14)),
        (4, (), enum("TEnumEISTyp", 15)),
        (4, function(T.FUNCTION_VALUE, more=({}, {})), enum("TEnumEISTyp", 0)),
        (
            4,
            function(T.FUNCTION_VALUE, more=({}, {1: "0", 2: "0"}), p12=3, p13=3),
            enum("T_DB_EnumFunktionWert::TEnumEis6AnzeigeFormat", 3),
        ),
        (
            4,
            function(T.FUNCTION_VALUE, more=({}, {1: "x", 2: "0"}), p13=10),
            invalid(40, "sWertMinWf", "x"),
        ),
        (
            6,
            function(T.FUNCTION_BRIGHTNESS, more=({3: "1", 4: "?", 5: "1"},)),
            invalid(40, "sMaxWert", "?"),
        ),
        (
            12,
            function(T.FUNCTION_MENU_ITEM, p4=1),
            enum("TEnumFktDrueckenDesDrehknopfes", 1),
        ),
        (
            5,
            function(T.FUNCTION_SWITCH, more=({}, {}), p4=7),
            enum("TEnumFktDrueckenDesDrehknopfes", 7),
        ),
        (
            10,
            function(T.FUNCTION_SCENE, more=({}, {}), p10=2),
            enum("TEnumLichtszene", 2),
        ),
        (
            13,
            function(T.FUNCTION_ACCESS_CONTROL, more=({}, {}), p9=1, p10=3),
            enum("T_DB_EnumIopFktZugangskontrolle::TEnumStatusByte", 3),
        ),
        (
            13,
            function(T.FUNCTION_ACCESS_CONTROL, more=({}, {}), p9=2),
            enum("T_DB_EnumIopFktZugangskontrolle::TEnumAnzeigeArt", 2),
        ),
    ],
)
def test_level_1_line_errors(
    line_function: int, records: Sequence[Record], expected: str
) -> None:
    assert vendor_text(unit(*level1(line_function, *records))) == expected


def scene(number: int, *steps: tuple[int, int, int, tuple[int, ...]]) -> list[Record]:
    """A scene and its 12 steps (percent, raw value, blind position, true Bool columns)."""
    steps = steps + ((0, 0, 0, ()),) * (12 - len(steps))
    handle = 50
    records = [
        rec(
            handle,
            T.SCENE,
            UNIT,
            next=handle + 1,
            params={1: number},
            strings={4: "Szene", 5: "Scene"},
        )
    ]
    for index, (percent, raw, position, bools) in enumerate(steps, 1):
        records.append(
            rec(
                handle + index,
                T.CONTINUATION,
                next=0 if index == 12 else handle + index + 1,
                params={3: percent, 4: raw, 5: position},
                bools=bools,
            )
        )
    return records


def test_scenes() -> None:
    scene_outputs = outputs((1, 0), (2, 1), (2, 2), (3, 0))
    steps = ((0, 0, 0, (3, 4)), (20, 0, 0, (3,)), (0, 0x1FF, 0, ()), (0, 0, 1, (3,)))
    function_record = rec(SCENES, T.SCENE_FUNCTION, UNIT, next=OUTPUT, params={3: 7})
    output = build(
        unit(
            *scene(2, *steps),
            replace={SCENES: function_record},
            scene_outputs=scene_outputs,
        )
    )
    assert flash(output, 0x125F1, 1) == b"\x07"
    # Scene 2 takes the second slot; 20 % is 50 (truncated) of 255.
    assert eeprom(output, 0x100, 0x33) == b"\xff" * 0x33
    assert eeprom(output, 0x133, 0x33) == hexes(
        "01 01000000 32000000 ff000000 01000000", "00" * 32, "0b00"
    )
    assert line(output, 0xA2) == hexes("2821000000ff0000")
    assert text(output, 0xA2) == b"Szene"
    assert text(output, 0xA2, SECOND_TEXTS) == b"Scene"
    assert text(output, 0xAB + 1) == b"Out1"
    assert datapoint(output, 0x96) == hexes(
        "01 00000000 ff000000 00000000 c9c8c83e 01", ONE * 2
    )
    assert datapoint(output, 0x97)[13:17] == bytes.fromhex(ONE)
    # A text output points at its four texts, after the texts of the save line.
    assert datapoint(output, 0x95)[:5] == hexes("00 0e610101")


def test_percent_scene_values_are_truncated() -> None:
    steps = tuple((percent, 0, 0, ()) for percent in (100, 40, 1))
    output = build(unit(*scene(1, *steps), scene_outputs=outputs(*((2, 1),) * 3)))
    assert eeprom(output, 0x101, 12) == hexes("fe000000 65000000 02000000")


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (((4, 0),), enum("TEnumDatentypAusgang", 4)),
        (((2, 3),), enum("TEnumWerteTyp", 3)),
    ],
)
def test_scene_errors(kinds: tuple[tuple[int, int], ...], expected: str) -> None:
    assert vendor_text(unit(scene_outputs=outputs(*kinds))) == expected


def test_scene_function_is_required() -> None:
    records = unit(replace={SCENES: None}, scene_outputs=[])
    assert vendor_text(records) == enum("TEnumDatentypAusgang", 0)


def alarm(**params: int) -> list[Record]:
    """A value line (datapoint 1) with an acknowledge object and an alarm (datapoint 2)."""
    values = {10: 3, 11: 0, 12: 2, 13: 1, 14: 0x1E} | {
        int(k[1:]): v for k, v in params.items()
    }
    return [
        *level0(20, p1=1, p5=1),
        rec(60, T.COM_OBJECT, 20, params={4: 0, 8: 1, 9: 0x18}),
        rec(
            61,
            T.ALARM_MESSAGE,
            20,
            next=62,
            params=values,
            strings={3: "Alarm", 4: "alarm", 5: "21.5"},
        ),
        rec(62, T.CONTINUATION, params={7: 1}),
    ]


def test_alarm() -> None:
    output = build(unit(*alarm()))
    assert flash(output, 0x125F2, 22) == hexes(
        "09 01 00000000 0000ac41 12 000000000000 a2 03 b80b 02"
    )
    assert datapoint(output, 2) == hexes(
        "00 00000001 ff000000 00000000 01000000 01 00000000 00000000"
    )
    assert text(output, 0, ALARM_TEXTS) == b"Alarm"
    assert text(output, 0, ALARM_TEXTS + SECOND_TEXTS - TEXTS) == b"alarm"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"p10": 13}, "Ungültige Priorität"),
        ({"p10": 0}, "Ungültige Priorität"),
        ({"p14": 0x1C}, enum("TEnumTime", 28)),
        ({"p11": 3}, enum("TEnumLcdBeleuchtung", 3)),
        ({"p12": 4}, enum("TEnumAktustischerAlarm", 4)),
        ({"p13": 2}, enum("TEnumBool", 2)),
    ],
)
def test_alarm_errors(params: dict[str, int], expected: str) -> None:
    assert vendor_text(unit(*alarm(**params))) == expected


def test_alarm_value_must_be_a_number() -> None:
    records = alarm()
    records[3] = rec(
        61, T.ALARM_MESSAGE, 20, next=62, params={10: 1, 14: 0x1B}, strings={5: "x"}
    )
    assert vendor_text(unit(*records)) == invalid(61, "pA->sWert", "x")


def call_system(**params: int) -> list[Record]:
    """The call system with five messages and its text object."""
    columns = {int(k[1:]): v for k, v in params.items()}
    records = [rec(CALLS, T.CALL_SYSTEM, UNIT, params=columns)]
    for index in range(5):
        texts = {q: f"M{index}{q}" for q in range(2, 6)}
        records += [
            rec(
                70 + index,
                T.CALL_SYSTEM_MESSAGE,
                CALLS,
                next=80 + index,
                params={1: 5 - index},
                strings=texts,
            ),
            rec(
                80 + index,
                T.CONTINUATION,
                strings={q: f"m{index}{q}" for q in range(2, 6)},
            ),
        ]
    return [*records, rec(90, T.COM_OBJECT, CALLS, params={4: 0, 8: 1, 9: 0x91})]


def test_call_system() -> None:
    records = call_system(p4=2, p5=3)
    output = build(unit(*records[1:], replace={CALLS: records[0]}))
    assert flash(output, 0x126FA, 0x24) == hexes("4301ffffffff" * 5, "430101020304")
    assert datapoint(output, 3) == hexes(
        "08 00000000 ff000000 00000000 01000000 01 00000000 00000000"
    )
    # Message number 1 is the last record; its texts are the first four.
    assert text(output, 0, CALL_TEXTS) == b"M42"
    assert text(output, 3, CALL_TEXTS) == b"M45"
    assert text(output, 19, CALL_TEXTS + SECOND_TEXTS - TEXTS) == b"m05"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"p5": 4}, enum("TEnumCAkustischesSignal", 4)),
        ({"p4": 3}, enum("TEnumCLcdBeleuchtung", 3)),
    ],
)
def test_call_system_errors(params: dict[str, int], expected: str) -> None:
    records = call_system(**params)
    assert vendor_text(unit(*records[1:], replace={CALLS: records[0]})) == expected


def test_call_system_needs_five_messages() -> None:
    records = call_system()
    with pytest.raises(CompilerError, match="fewer than 5"):
        build(unit(*records[1:5], replace={CALLS: records[0]}))


@pytest.mark.parametrize(
    ("replace", "expected"),
    [
        ({DISPLAY: None}, "Suchfehler: Src->Find<int>(Typ, ncIopDisplay)"),
        ({CALLS: None}, "dmParent->Find<int>(ncIOPRufsystem)"),
    ],
)
def test_missing_records(replace: dict[int, Record | None], expected: str) -> None:
    assert vendor_text(unit(replace=replace)) == expected


def test_character_set_is_required() -> None:
    with pytest.raises(CompilerError, match="character set"):
        build(unit(), charset=None)
    with pytest.raises(CompilerError, match="character set"):
        build(unit(), charset=CHARSET[:-1])


def register(handle: int, number: int, size: int, target: int = 3) -> Record:
    return rec(handle, T.REGISTER, UNIT, params={4: number, 8: size, 16: target})


def test_register_table() -> None:
    registers = [
        register(200, 0x3A, 0x17),
        register(201, 0x2F, 3),
        register(202, 0x2E, 2),
        register(203, 0x05, 2),
        register(204, 0x01, 1),
        register(205, 0x00, 1),
        register(206, 0x02, 1, target=1),
    ]
    output = build(unit(*registers))
    assert flash(output, 0x15C00, 36) == hexes(
        "0102f4df0100",
        "010100000000",
        "0200020b0000",
        "02003a0b0000",
        "03003c0b0000",
        "17006b0b0000",
    )


@pytest.mark.parametrize(
    ("registers", "expected"),
    [
        (
            [register(200, 0x200, 1)],
            "Ungültiger Wert für Registerwert-Speicherart! Wert: 512",
        ),
        ([register(200, 0x05, 15)], enum("TEnumSizeType", 15)),
        (
            [register(200 + k, 0x3A + k, 23) for k in range(62)],
            "Nicht genügend RAM für Zeilenregisterwerte!",
        ),
    ],
)
def test_register_table_errors(registers: list[Record], expected: str) -> None:
    assert vendor_text(unit(*registers)) == expected


def test_datapoint_table() -> None:
    block = Block("test", MemoryClass("test", 0, 0x1247))
    points = [
        Datapoint(3, 8, 0, 0, [1, 2, 3, 4, 5, 6]),
        Datapoint(181, 0, 0, 0, [0] * 6),
    ]
    write_datapoints(block, points)
    # Numbers above 180 are left out, gaps are zero filled.
    assert block.data == bytes(52) + hexes(
        "08 01000000 02000000 03000000 04000000 01 05000000 06000000"
    )
    full = [Datapoint(1, 0, 0, 0, [0] * 6) for _ in range(180)]
    with pytest.raises(CompilerError) as error:
        add_datapoint(full, Datapoint(1, 0, 0, 0, [0] * 6))
    assert error.value.vendor_text == (
        "Zu viele Datenpunke im Raumbediengerät\r\n\r\nLöschen Sie einige Zeilen oder "
        "Funktionen"
    )


def test_text_slots() -> None:
    texts = Texts("NN", "nn")
    with pytest.raises(CompilerError) as error:
        texts.set_line(240, "", "")
    assert error.value.vendor_text == "Index überschreitet das Listenende"
    assert texts.add_enums("ab", "") == 0x16106
    assert texts.address == 0x16106 + 4


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" -12", -12),
        ("$1F", 31),
        ("-$10", -16),
        ("2147483648", None),
        ("1.5", None),
        ("", None),
    ],
)
def test_str_to_int(value: str, expected: int | None) -> None:
    assert str_to_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2,5", 2.5), (" -1.25e1 ", -12.5), (".5", 0.5), ("1e999", None), ("1a", None)],
)
def test_str_to_float(value: str, expected: float | None) -> None:
    assert str_to_float(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(" 12x", 12), ("-1", 0xFFFFFFFF), ("x", None)],
)
def test_scan_unsigned(value: str, expected: int | None) -> None:
    assert scan_unsigned(value) == expected


def _steps(*names: str):
    def part(ctx: Context) -> Mapping[str, Step]:
        return dict.fromkeys(names, lambda: None)

    return part


def _call_text_registers(ctx: Context) -> Mapping[str, Step]:
    """Gives the call text registers their datapoints like part 11; the call text of this
    device takes the first four datapoints."""

    def step() -> None:
        module = ctx.modules_of(RBG)[0]
        registers = [
            r
            for r in ctx.registers
            if r.record.parent == module.handle and r.datapoint == -3
        ]
        for offset, r in enumerate(registers):
            r.datapoint = 1 + offset + 0x39
            r.number = r.datapoint & 0xFF
            r.module_index = module.index

    return {"rbg_call_system": step}


def test_original_display_blocks() -> None:
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    eeprom_data = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom_data[0x6 + i] for i in range(UNIQUE_ID_SIZE))
    parts = (
        communication,
        system,
        _steps("rtr", "display_keys", "push_button_modules"),
        _call_text_registers,
        display,
    )
    output = compile_device(
        stream.records,
        physical_address=0,
        unique_ids=ids,
        parts=parts,
        charset=convert_charset(stream.section("CharSet").content),
    )
    for section, start, end in (
        ("UserSoftwareRBG", 0x10000, 0x1DE00),
        ("UserSoftwareRBGEEPROM", 0x100, 0x2F4),
    ):
        expected = {
            a: v
            for a, v in parse_hex(oracle.section(section)).items()
            if start <= a < end
        }
        actual = {
            a: v
            for a, v in parse_hex(output.section(section)).items()
            if start <= a < end
        }
        assert actual == expected, section
