"""Part 9 of the SmartSensor compiler: the room temperature controller parameters.

The synthetic expectations are written out from the block layout, not produced by the code
under test; the original compiler output of one device is optional local test data.
"""

import zipfile
from collections.abc import Sequence

import pytest
from test_lkext_smartsensor_compiler import (
    DEVICE,
    ORACLE,
    PROJECT,
    UPC,
    Probe,
    T,
    obj,
    rec,
)

from xknxeditor.vendor.lkext import Record, read_blob
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    UNIQUE_ID_SIZE,
    CompilerError,
    Context,
    Part,
    communication,
    compile_device,
    system,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import RTR
from xknxeditor.vendor.lkext.smartsensor.compiler.rtr import encode_dpt9, rtr
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

# Handle, record type, parameters by column and true bool columns of each controller record.
ROLES: dict[str, tuple[int, int, dict[int, int], tuple[int, ...]]] = {
    "function": (
        200,
        T.CONTROLLER_FUNCTION,
        {3: 1, 4: 5, 5: 2, 6: 1, 8: 1, 9: 2, 10: 1, 11: 5, 12: 30, 14: 60, 15: 1}
        | {16: 2, 18: 1},
        (3, 4),
    ),
    "extra": (
        201,
        T.CONTINUATION,
        {2: 40, 3: 150, 4: 6, 5: 45, 6: 240, 7: 7, 8: -6, 9: -8},
        (),
    ),
    "setpoints": (
        202,
        T.CONTROLLER_SETPOINTS,
        {3: 215, 4: 2, 6: 7, 7: 35, 8: 1, 9: 20, 10: 3, 11: 4, 12: 3, 13: -3}
        | {14: -20, 15: -40, 16: 20, 17: 40, 18: 3, 19: 2},
        (3, 4),
    ),
    "functionality": (203, T.CONTROLLER_FUNCTIONALITY, {3: 3, 4: 1, 5: 30, 6: 1}, (3,)),
    "output": (
        204,
        T.CONTROLLER_OUTPUT_STATUS,
        {3: 10, 4: 15, 5: 12, 7: 1, 8: 2, 9: 7},
        (4,),
    ),
}
# Bytes 0x50 to 0x9F of the block for ROLES.
PARAMETERS = (
    bytes.fromhex(
        "B6 1E 00 6B 3C 27 E6 28 96 2D F0 FA 06 F8 07 0F"
        "0C 0A 06 01 00 00 00 00 00 04 03 33 E2 1E 0C 33"
        "F1 EC 14 D8 28 FF 02 BC 0E D6 14"
    )
    + bytes(36)
    + b"\xff"
)


def controller(
    changes: dict[tuple[str, int], int] | None = None,
    *extra: Record,
    omit: Sequence[str] = (),
    bools: dict[str, tuple[int, ...]] | None = None,
) -> list[Record]:
    """A display unit (module 0) and the controller of ROLES (module 1); ``changes`` by
    (role, column), ``bools`` replaces the true bool columns of a role."""
    records = [rec(100, T.ROOM_CONTROL_UNIT)]
    for role, (handle, record_type, params, true) in ROLES.items():
        if role in omit:
            continue
        values = params | {c: v for (r, c), v in (changes or {}).items() if r == role}
        parent = 0 if role == "function" else 200
        flags = (bools or {}).get(role, true)
        records.append(rec(handle, record_type, parent, params=values, bools=flags))
    return [*records, *extra]


def compile_parts(records: Sequence[Record], *parts: Part) -> Context:
    """The context after compiling ``records`` with parts 7, 8 and ``parts``."""
    probe = Probe()
    compile_device(
        records, physical_address=0, parts=(communication, system, *parts, probe)
    )
    assert probe.ctx is not None
    return probe.ctx


def claim(ctx: Context, number: int) -> str:
    """Bytes 2 to 5 of the descriptor of object ``number``: module index and value."""
    data = ctx.blocks["UserObjectTabelle"].data
    return bytes(data[4 + 8 * number : 8 + 8 * number]).hex()


def timer_module(ctx: Context, index: int) -> int:
    data = ctx.blocks["UserTimerTabelle"].data
    return int.from_bytes(data[4 + 6 * index : 6 + 6 * index], "little")


def block(records: Sequence[Record]) -> bytes:
    return bytes(compile_parts(records, rtr).blocks["UserParameterRTR"].data)


def vendor_text(records: Sequence[Record]) -> str:
    with pytest.raises(CompilerError) as error:
        compile_parts(records, rtr)
    return error.value.vendor_text


@pytest.mark.parametrize(
    ("value", "encoded"),
    [
        (21.5, 0x0C33),
        (21.0, 0x0C1A),
        (7, 0x02BC),
        (35, 0x0ED6),
        (0, 0x0000),
        (0.25, 0x0019),
        # 100 * value is moved 0.3 away from zero, then truncated.
        (1.0065, 0x0064),
        (1.0075, 0x0065),
        (-1, 0x879C),
        (-21.5, 0x8BCD),
        (-20.48, 0x8000),
        # Halving truncates toward zero: -2049 becomes -1024.
        (-20.49, 0x8C00),
        (1e6, 0x7FFE),
        (-1e6, 0xF801),
    ],
)
def test_dpt9_encoder(value: float, encoded: int) -> None:
    assert encode_dpt9(value) == encoded


def test_block_layout_and_claims() -> None:
    records = controller(
        None,
        obj(1, 4, 200, p9=143),
        obj(2, 5, 202, p9=80),
        obj(3, 6, 204, p9=142),
        obj(4, 7, 203, p9=96),
        obj(5, 8, 200, p9=78),
        obj(6, 9, 999, p9=1),
        rec(10, T.MEMORY_TIMER, 999, params={15: 4}),
        rec(11, T.MEMORY_TIMER, 200, params={4: 11, 15: 4}),
        rec(12, T.MEMORY_TIMER, 200, params={15: 4}),
        rec(20, T.VARIABLE, 200, params={4: 25}),
        rec(21, T.VARIABLE, 200, params={4: 3}),
    )
    ctx = compile_parts(records, rtr)
    objects = ["FFFF"] * 31
    objects[0], objects[3], objects[17], objects[30] = "0400", "0800", "0700", "0600"
    assert bytes(ctx.blocks["UserParameterRTR"].data) == bytes.fromhex(
        "1000 00 09"
        "0200" + "FFFF" * 10 + "0100"
        "FFFF FFFF FFFF 0100" + "FFFF" * 21 + "0000"
    ) + PARAMETERS + bytes.fromhex("".join(objects))
    # Object 5 lost slot 3 to object 8 but keeps its claim.
    assert [claim(ctx, n) for n in range(4, 10)] == [
        "01000000",
        "01000003",
        "0100001e",
        "01000011",
        "01000003",
        "00000000",
    ]
    assert [timer_module(ctx, i) for i in range(3)] == [0, 1, 1]
    assert [v.module_index for v in ctx.variables] == [1, 1]


@pytest.mark.parametrize(
    ("function", "output", "byte"),
    [((3, 4), (4,), 0xE6), ((3,), (4,), 0x66), ((4,), (), 0x86), ((), (5,), 0x16)],
)
def test_flag_byte(
    function: tuple[int, ...], output: tuple[int, ...], byte: int
) -> None:
    records = controller(bools={"function": function, "output": output})
    assert block(records)[0x56] == byte


# Object slot by object function, written out from the slot table.
SLOTS = [
    (0, (143,)),
    (1, (75,)),
    (2, (76,)),
    (3, (78, 80)),
    (4, (81,)),
    (5, (82,)),
    (6, (83,)),
    (7, (79,)),
    (8, (84,)),
    (9, (85,)),
    (10, (86, 87)),
    (11, (88, 89)),
    (12, (90,)),
    (13, (91,)),
    (14, (92,)),
    (15, (93,)),
    (16, (94,)),
    (17, (96, 97, 98, 99, 100, 101, 102, 103, 104, 105, 106, 107)),
    (18, (108, 109, 110, 111, 112, 113)),
    (19, (114, 115, 116, 117, 118, 119)),
    (20, (120, 121, 122)),
    (21, (123, 124, 125, 126, 127, 128, 129)),
    (22, (130, 131)),
    (23, (132, 133, 134, 135, 136)),
    (24, (137,)),
    (25, (138,)),
    (26, (139,)),
    (27, (77,)),
    (28, (140,)),
    (29, (141,)),
    (30, (142,)),
]


@pytest.mark.parametrize(("slot", "functions"), SLOTS)
def test_object_slots(slot: int, functions: tuple[int, ...]) -> None:
    for function in functions:
        ctx = compile_parts(controller(None, obj(1, 2, 200, p9=function)), rtr)
        data = ctx.blocks["UserParameterRTR"].data
        objects = [
            int.from_bytes(data[i : i + 2], "little") for i in range(0xA0, 0xDE, 2)
        ]
        assert objects == [2 if i == slot else 0xFFFF for i in range(31)], function
        assert claim(ctx, 2) == f"0100{slot >> 4 & 0xF0:02x}{slot:02x}"


def test_settings_use_the_low_byte() -> None:
    data = block(controller({("function", 4): 0x105, ("output", 9): 0x307}))
    assert (data[0x50], data[0x55]) == (0xB6, 0x27)


@pytest.mark.parametrize(
    ("upper", "lower", "byte"),
    [(0, 0, 0x00), (10, 0, 0xA0), (0, -10, 0x0A), (3, -3, 0x33)],
)
def test_base_setpoint_adjustment(upper: int, lower: int, byte: int) -> None:
    records = controller({("setpoints", 12): upper, ("setpoints", 13): lower})
    assert block(records)[0x6B] == byte


@pytest.mark.parametrize(
    ("changes", "byte"),
    [
        # Operating mode after reset 0 sets bit 3 and the low bits to 7.
        ({("functionality", 3): 0}, 0xEF),
        ({("functionality", 3): 1}, 0xE0),
        ({("functionality", 3): 4}, 0xE3),
        ({("functionality", 4): 0, ("functionality", 6): 9}, 0xC2),
        ({("functionality", 6): 0}, 0xD2),
        ({("function", 3): 0}, 0xA2),
    ],
)
def test_operating_mode_byte(changes: dict[tuple[str, int], int], byte: int) -> None:
    assert block(controller(changes))[0x6C] == byte


def test_comfort_extension_needs_its_flag() -> None:
    records = controller({("functionality", 5): 300}, bools={"functionality": ()})
    assert block(records)[0x6D] == 0
    text = vendor_text(controller({("functionality", 5): 300}))
    assert text == "nDauerKomfortVerlaengerung=300 > 255"


def test_missing_records_read_as_zero() -> None:
    # Without them their handle is 0, so objects without a parent belong to the controller.
    records = controller(
        {("output", 4): 1}, obj(1, 2, 0, p9=75), omit=("setpoints", "functionality")
    )
    ctx = compile_parts(records, rtr)
    data = ctx.blocks["UserParameterRTR"].data
    assert bytes(data[0x69:0x7B]) == bytes.fromhex(
        "00 00 00 4F 00 00 00 00 00 00 00 00 FF 00 00 00 00 00"
    )
    assert bytes(data[0xA2:0xA4]) == b"\x02\x00"
    assert claim(ctx, 2) == "01000001"


def test_first_record_last_block() -> None:
    records = controller(
        None,
        rec(300, T.CONTROLLER_FUNCTION),
        obj(1, 2, 300, p9=75),
        rec(10, T.MEMORY_TIMER, 300, params={15: 4}),
        rec(20, T.VARIABLE, 300),
    )
    ctx = compile_parts(records, rtr)
    modules = ctx.modules_of(RTR)
    assert [m.handle for m in modules] == [200, 300]
    assert ctx.blocks["UserParameterRTR"] is modules[1].blocks["UserParameterRTR"]
    assert not modules[0].blocks["UserParameterRTR"].data
    data = ctx.blocks["UserParameterRTR"].data
    assert bytes(data[0x50:0xA0]) == PARAMETERS
    # The second controller's objects, timers and variables stay unclaimed.
    assert bytes(data[4:6] + data[0x1C:0x1E] + data[0xA2:0xA4]) == b"\xff" * 6
    assert (claim(ctx, 2), timer_module(ctx, 0)) == ("00000000", 0)
    assert ctx.variables[0].module_index == 0


def test_without_controller() -> None:
    assert rtr(compile_parts([])) == {}


RANGES = [
    ("nVerzoegerungFensterstatus", "function", 12, 0, 255, 0x51),
    ("nZyklischesSendenUmschaltung", "function", 14, 0, 255, 0x54),
    ("nProportionalbereichHeizen", "extra", 2, 10, 127, 0x57),
    ("nNachstellzeitHeizen", "extra", 3, 0, 255, 0x58),
    ("nProportionalbereichKuehlen", "extra", 5, 10, 127, 0x59),
    ("nNachstellzeitKuehlen", "extra", 6, 0, 255, 0x5A),
    ("nUntereHysteresegrenze2PunktReglerHeizen", "extra", 8, -128, -5, 0x5B),
    ("nObereHysteresegrenze2PunktReglerHeizen", "extra", 4, 5, 127, 0x5C),
    ("nUntereHysteresegrenze2PunktReglerKuehlen", "extra", 9, -128, -5, 0x5D),
    ("nObereHysteresegrenze2PunktReglerKuehlen", "extra", 7, 5, 127, 0x5E),
    ("nZykluszeitSchaltendeStellgroesse", "output", 4, 1, 255, 0x5F),
    ("nZykluszeitAutoSenden", "output", 5, 0, 255, 0x60),
    ("nAutoSendenAenderungUm", "output", 3, 0, 100, 0x61),
    ("nZyklischesSendenSolltemp", "setpoints", 11, 0, 255, 0x69),
    ("nSendenSolltempAenderungUm", "setpoints", 10, 0, 255, 0x6A),
    ("nDauerKomfortVerlaengerung", "functionality", 5, 0, 255, 0x6D),
    ("nAbsenkenSolltempStandbyHeizen", "setpoints", 14, -128, 127, 0x71),
    ("nAnhebenSolltempStandbyKuehlen", "setpoints", 16, -128, 127, 0x72),
    ("nAbsenkenSolltempNachtHeizen", "setpoints", 15, -128, 127, 0x73),
    ("nAnhebenSolltempNachtKuehlen", "setpoints", 17, -128, 127, 0x74),
    ("nTotzoneHeizenKuehlen", "setpoints", 9, 0, 127, 0x7A),
]


@pytest.mark.parametrize(("name", "role", "column", "low", "high", "offset"), RANGES)
def test_range_checks(
    name: str, role: str, column: int, low: int, high: int, offset: int
) -> None:
    for value in (low, high):
        assert block(controller({(role, column): value}))[offset] == value & 0xFF
    text = vendor_text(controller({(role, column): low - 1}))
    assert text == f"{name}={low - 1} < {low}"
    text = vendor_text(controller({(role, column): high + 1}))
    assert text == f"{name}={high + 1} > {high}"


@pytest.mark.parametrize(
    ("name", "column", "low", "high"),
    [
        ("nVerstellungBasisSolltempOben", 12, 0, 10),
        ("nVerstellungBasisSolltempUnten", 13, -10, 0),
    ],
)
def test_base_setpoint_adjustment_checks(
    name: str, column: int, low: int, high: int
) -> None:
    text = vendor_text(controller({("setpoints", column): low - 1}))
    assert text == f"{name}={low - 1} < {low}"
    text = vendor_text(controller({("setpoints", column): high + 1}))
    assert text == f"{name}={high + 1} > {high}"


@pytest.mark.parametrize(
    ("name", "role", "column", "value"),
    [
        ("TEnumReglerBedienungSperrbar", "function", 5, 3),
        ("TEnumReglerAbschalten", "function", 6, 2),
        ("TEnumRegelkreise", "function", 15, 2),
        ("TEnumReglerBetriebsart", "function", 4, 6),
        ("TEnumFrostschutzAutomatik", "function", 11, 6),
        ("TEnumBetriebsartHeizenKuehlenReset", "function", 9, 3),
        ("TEnumHeizenKuehlenUmschaltung", "function", 8, 2),
        ("TEnumAutoSendUmschaltung", "function", 10, 2),
        ("TEnumStatusRegler", "output", 8, 3),
        ("TEnumEinzelStatus", "output", 9, 0x1FF),
        ("TEnumArtRegelung", "function", 18, 3),
        ("TEnumArtRegelung", "function", 16, -1),
        ("TEnumTempAenderung", "setpoints", 19, 1),
        ("TEnumPolaritaet", "output", 6, 2),
        ("TEnumPolaritaet", "output", 7, 2),
        ("TEnumBetriebsmodusUmschaltung", "function", 3, 2),
        ("TEnumArtPraesenz", "functionality", 6, 2),
        ("TEnumAnwesenheitsErfassung", "functionality", 4, 2),
        ("TEnumBetriebsmodusNachReset", "functionality", 3, 5),
        ("TEnumAenderungSollwertBasisTemp", "setpoints", 18, 4),
        ("TEnumTotzonenPosition", "setpoints", 8, 2),
        ("TEnumTempAenderung", "setpoints", 5, 1),
        ("TEnumTempAenderung", "setpoints", 4, 3),
    ],
)
def test_enum_checks(name: str, role: str, column: int, value: int) -> None:
    printed = (value & 0xFF) - (0x100 if value & 0x80 else 0)
    text = vendor_text(controller({(role, column): value}))
    assert text == f"Dieses enum '{name} = {printed} wird nicht unterstützt!"


@pytest.mark.parametrize(
    ("extra", "text"),
    [
        (
            tuple(obj(10 + i, i, 200, p9=75) for i in range(28)),
            "Zu viele Objekte für Regler allgemein",
        ),
        ((obj(10, 0, 202, p9=95),), "Ungültiger Objekttyp!"),
        ((obj(10, 0, 203, p9=74),), "Ungültiger Objekttyp!"),
        ((obj(10, 0, 204, p9=144),), "Ungültiger Objekttyp!"),
        (
            tuple(rec(10 + i, T.MEMORY_TIMER, 200, params={15: 4}) for i in range(13)),
            "Zu viele Timer für Regler allgemein",
        ),
        (
            (rec(10, T.MEMORY_TIMER, 200, params={4: 12, 15: 4}),),
            "Ungültige TimerFunktionID!",
        ),
        (
            tuple(rec(10 + i, T.VARIABLE, 200) for i in range(27)),
            "Zu viele Variablen für Regler allgemein",
        ),
        ((rec(10, T.VARIABLE, 200, params={4: 26}),), "Ungültige VariablenFunktionID!"),
    ],
)
def test_slot_errors(extra: tuple[Record, ...], text: str) -> None:
    assert vendor_text(controller(None, *extra)) == text


def test_slot_limits() -> None:
    records = controller(
        None,
        *(obj(10 + i, i, 200, p9=75) for i in range(27)),
        *(rec(40 + i, T.MEMORY_TIMER, 200, params={4: i, 15: 4}) for i in range(12)),
        *(rec(60 + i, T.VARIABLE, 200, params={4: i}) for i in range(26)),
    )
    data = block(records)
    numbers = (*range(12), *range(26))
    assert data[4:0x50] == b"".join(i.to_bytes(2, "little") for i in numbers)
    # The last object of a slot wins.
    assert data[0xA2:0xA4] == b"\x1a\x00"


def test_additional_record_is_required() -> None:
    text = vendor_text(controller(omit=("extra",)))
    assert text == "dmParent->Find<int>(ncNebenDatensatz)"


def test_original_controller() -> None:
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    expected = parse_hex(oracle.section(UPC))
    eeprom = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom[0x6 + i] for i in range(UNIQUE_ID_SIZE))
    probe = Probe()
    compile_device(
        stream.records,
        physical_address=0,
        unique_ids=ids,
        parts=(communication, system, rtr, probe),
    )
    ctx = probe.ctx
    assert ctx is not None

    def original(name: str, start: int, length: int) -> bytes:
        origin = ctx.blocks[name].origin
        return bytes(expected[origin + i] for i in range(start, start + length))

    data = ctx.blocks["UserParameterRTR"].data
    assert len(data) == 0xDE
    assert bytes(data) == original("UserParameterRTR", 0, 0xDE)
    assert len(ctx.blocks["UserTimerTabelle"].data) == 2 + 6 * len(ctx.timers)
    module = ctx.modules_of(RTR)[0]
    owners = {module.handle, *(r.handle for r in ctx.source.children(module.handle))}
    claimed = [o.number for o in ctx.objects if o.record.parent in owners]
    assert claimed
    for number in claimed:
        assert (
            claim(ctx, number) == original("UserObjectTabelle", 4 + 8 * number, 4).hex()
        )
    timers = ctx.blocks["UserTimerTabelle"].data
    owned = [t.index for t in ctx.timers if t.record.parent == module.handle]
    assert owned
    for i in owned:
        entry = bytes(timers[2 + 6 * i : 8 + 6 * i])
        assert entry == original("UserTimerTabelle", 2 + 6 * i, 6), i
