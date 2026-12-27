"""Part 10 of the SmartSensor compiler: the push buttons and rockers of the display unit and
of the push-button modules.

The synthetic expectations are written out from the descriptor layouts, not produced by the
code under test; the original compiler output of one device is optional local test data.
"""

import zipfile
from collections.abc import Sequence

import pytest
from lkext_smartsensor_compiler_rtr_support import claim, compile_parts, timer_module
from lkext_smartsensor_compiler_support import (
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
    communication,
    compile_device,
    system,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import TS
from xknxeditor.vendor.lkext.smartsensor.compiler.push_buttons import push_buttons
from xknxeditor.vendor.lkext.smartsensor.compiler.rtr import rtr
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

GENERAL, KEYS = "UserParameterRBGTastenAllg", "UserParameterRBGTastenFkt"
FILLER = "FF 00" + " 00" * 10 + " FF FF"
Objects = Sequence[tuple[int, int]]


def display(
    *extra: Record,
    device: Record | None = None,
    system_record: Record | None = None,
    lock: Record | None = None,
) -> list[Record]:
    """System record 1, display unit 2 (module 0) with its push-button record 10 (8 keys)
    and lock record 11."""
    return [
        system_record or rec(1, T.SYSTEM),
        rec(2, T.ROOM_CONTROL_UNIT),
        device or rec(10, T.DEVICE_ROCKERS, 2, params={6: 8}),
        lock or rec(11, T.PUSH_BUTTON_DISABLE, 2),
        *extra,
    ]


def module(*extra: Record, record: Record | None = None) -> list[Record]:
    """System record 1, a controller (module 0) and push-button module 50 (module 1, 8 keys)
    whose first register has position 1."""
    return [
        rec(1, T.SYSTEM),
        rec(200, T.CONTROLLER_FUNCTION),
        record or rec(50, T.MODULE_ROCKERS, params={1: 1, 6: 8}),
        rec(90, T.REGISTER, 200, params={4: 3, 16: 1}),
        rec(91, T.REGISTER, 50, params={4: 9, 16: 1}),
        rec(92, T.REGISTER, 50, params={4: 2, 16: 1}),
        *extra,
    ]


def objects(parent: int, kinds: Objects) -> list[Record]:
    """Objects (function, number) of ``parent``; object n is record 100 + n."""
    return [obj(100 + number, number, parent, p9=kind) for kind, number in kinds]


def key(
    number: int,
    record_type: int,
    params: dict[int, int] | None = None,
    bools: tuple[int, ...] = (),
    kinds: Objects = (),
    parent: int = 10,
) -> list[Record]:
    """Key ``number`` (record 20 + number) with its function record (40 + number)."""
    button = 20 + number
    return [
        rec(button, T.BUTTON, parent, params={5: number}),
        rec(40 + number, record_type, button, params=params, bools=bools),
        *objects(button, kinds),
    ]


def rocker(
    number: int,
    record_type: int,
    params: dict[int, int] | None = None,
    bools: tuple[int, ...] = (),
    *,
    mode: int | None = 0,
    kinds: Objects = (),
    status: Objects = (),
    parent: int = 10,
) -> list[Record]:
    """Rocker ``number`` (record 60 + number), its function record (70 + number) and its
    status record (80 + number, display ``mode``; none for None)."""
    handle = 60 + number
    records = [
        rec(handle, T.ROCKER, parent, params={5: number}),
        rec(70 + number, record_type, handle, params=params, bools=bools),
        *objects(handle, kinds),
    ]
    if mode is not None:
        records.append(rec(80 + number, T.ROCKER_STATUS, handle, params={3: mode}))
        records += objects(80 + number, status)
    return records


def timer(handle: int, kind: int, parent: int = 2) -> Record:
    return rec(handle, T.MEMORY_TIMER, parent, params={4: kind, 15: 4})


def variable(handle: int, kind: int, parent: int = 2) -> Record:
    return rec(handle, T.VARIABLE, parent, params={4: kind})


def compile_keys(records: Sequence[Record]) -> Context:
    return compile_parts(records, push_buttons)


def vendor_text(records: Sequence[Record]) -> str:
    with pytest.raises(CompilerError) as error:
        compile_keys(records)
    return error.value.vendor_text


def data(ctx: Context, name: str) -> bytes:
    return bytes(ctx.blocks[name].data)


def slots(ctx: Context, name: str) -> list[str]:
    block = data(ctx, name)
    return [block[14 * i : 14 * i + 14].hex(" ").upper() for i in range(8)]


def claim_value(value: int, module: int = 0) -> str:
    """The claim bytes of an object without Param12."""
    return f"{module:02x}00{value >> 4 & 0xF0:02x}{value & 0xFF:02x}"


def test_display_unit() -> None:
    records = display(
        *objects(11, [(0x1E, 1)]),
        *objects(1, [(0x19, 2)]),
        *key(1, T.BUTTON_NONE, {3: 5}, kinds=[(0x20, 3)]),
        *key(2, T.BUTTON_SWITCH, {3: 2, 4: 1, 5: 6}, kinds=[(0x03, 5), (0x20, 6)]),
        *key(
            3,
            T.BUTTON_DIM,
            {3: 1, 4: 1, 5: 0, 6: 4, 7: 2, 8: 5, 9: 1, 10: 0x134, 11: 6},
            kinds=[(0x1F, 7), (0x08, 8), (0x20, 9)],
        ),
        *key(
            4,
            T.BUTTON_BLIND,
            {3: 0, 4: 1, 5: 3, 6: 4, 7: 0x56, 8: 1, 9: 0x78},
            kinds=[(0x0B, 10), (0x0C, 11), (0x20, 12)],
        ),
        *key(
            5,
            T.BUTTON_ANALOG_VALUE,
            {3: 1, 4: 0, 5: 2, 6: 1, 8: 0x5555, 10: 0x1234, 12: 0x6666},
            kinds=[(0x13, 13), (0x20, 14)],
        ),
        *key(
            6, T.BUTTON_SCENE_EXTENSION, {4: 1, 5: 64}, (3,), [(0x14, 15), (0x20, 16)]
        ),
        *key(
            7,
            T.BUTTON_VALUE,
            {3: 0, 4: 9, 5: 6, 6: 3, 7: 0x1A, 8: 0x1C8},
            kinds=[(0x09, 17), (0x20, 18)],
        ),
        *key(
            8, T.BUTTON_CONTROLLER, {3: 5, 4: 9, 5: 3}, kinds=[(0x4E, 19), (0x20, 20)]
        ),
        timer(300, 7, parent=99),
        timer(301, 2),
        timer(302, 4),
        timer(303, 6),
        timer(304, 8),
        variable(400, 0x103),
        variable(401, 0x106),
        variable(402, 0x108),
        device=rec(10, T.DEVICE_ROCKERS, 2, params={5: 1, 6: 8}, bools=(6,)),
        system_record=rec(1, T.SYSTEM, params={7: 0x99}, bools=(3, 5, 6)),
        # Rockers 2 and 4 are locked.
        lock=rec(11, T.PUSH_BUTTON_DISABLE, 2, bools=(5, 7)),
    )
    ctx = compile_keys(records)
    assert data(ctx, GENERAL) == bytes.fromhex("1B E7 55 01 0100 0200 0200 0400")
    assert slots(ctx, KEYS) == [
        "FF 05 00 00 00 00 00 00 00 00 00 00 03 00",
        "01 96 00 00 00 00 05 00 00 00 00 00 06 00",
        "02 74 D2 0F 34 FF 07 00 08 00 01 00 09 00",
        "03 43 21 00 78 56 0A 00 0B 00 00 00 0C 00",
        "06 B2 21 12 34 02 00 0D 00 FF FF 0E 00 00",
        "04 11 00 3F 00 00 0F 00 00 00 00 00 10 00",
        "05 46 3A C8 00 00 11 00 01 00 03 00 12 00",
        "08 55 00 00 00 00 13 00 00 00 00 00 14 00",
    ]
    values = {1: 0, 2: 0x301, 3: 0x310, 5: 0x321, 6: 0x320, 7: 0x331, 8: 0x332}
    values |= {9: 0x330, 10: 0x341, 11: 0x342, 12: 0x340, 13: 0x351, 14: 0x350}
    values |= {15: 0x361, 16: 0x360, 17: 0x371, 18: 0x370, 19: 0x381, 20: 0x380}
    assert {n: claim(ctx, n) for n in values} == {
        n: claim_value(v) for n, v in values.items()
    }


@pytest.mark.parametrize(
    ("params", "descriptor"),
    [
        (
            {4: 1, 6: 2, 8: 0xABCD, 10: 1, 12: 2},
            "06 20 31 AB CD 00 00 FF FF FF FF FF FF 00",
        ),
        (
            {4: 2, 6: 3, 8: 1, 10: 1, 11: 11, 12: 0xFEDC},
            "06 50 0B FE DC 00 00 FF FF FF FF FF FF 00",
        ),
    ],
)
def test_analog_value_kinds(params: dict[int, int], descriptor: str) -> None:
    records = display(*key(1, T.BUTTON_ANALOG_VALUE, params), timer(300, 0))
    assert slots(compile_keys(records), KEYS)[0] == descriptor


@pytest.mark.parametrize(
    ("params", "bools", "flags"),
    [
        ({3: 1}, (3,), 0x60),
        ({3: 2}, (), 0x1F),
        ({3: 3, 4: 2}, (3,), 0x24),
        ({3: 3, 4: 3}, (), 0x38),
        ({3: 0}, (3, 4, 5, 6, 7), 0x40),
    ],
)
def test_lock_modes(params: dict[int, int], bools: tuple[int, ...], flags: int) -> None:
    lock = rec(11, T.PUSH_BUTTON_DISABLE, 2, params=params, bools=bools)
    assert data(compile_keys(display(lock=lock)), GENERAL)[2] == flags


def test_without_lock_record() -> None:
    records = [r for r in display() if r.record_type != T.PUSH_BUTTON_DISABLE]
    assert data(compile_keys(records), GENERAL)[2] == 0x5F


def test_alarm_value_of_the_display_unit() -> None:
    records = display(system_record=rec(1, T.SYSTEM, params={7: 0x1C3}, bools=(4,)))
    assert data(compile_keys(records), GENERAL)[2:4] == b"\xdf\xc3"


def test_push_button_module() -> None:
    records = module(
        rec(51, T.PUSH_BUTTON_DISABLE, 50, params={3: 1}, bools=(3,)),
        *objects(51, [(0x1E, 1)]),
        *objects(50, [(0x19, 2)]),
        timer(300, 8, 50),
        variable(400, 0x108, 50),
        record=rec(
            50,
            T.MODULE_ROCKERS,
            params={1: 1, 3: 1, 4: 0x1A5, 5: 2, 6: 4},
            bools=(3, 5, 6),
        ),
    )
    ctx = compile_keys(records)
    (ts,) = ctx.modules_of(TS)
    assert bytes(ts.blocks["UserParameterTSAllgemein"].data) == bytes.fromhex(
        "0F80 00 01 0100 19 E8 E0 A5 0100 0200 0000 0000"
    )
    functions = ts.blocks["UserParameterTSFunktionen"].data
    assert bytes(functions) == bytes.fromhex(FILLER * 8)
    assert [claim(ctx, 1), claim(ctx, 2)] == [
        claim_value(0x300, 1),
        claim_value(0x301, 1),
    ]
    assert timer_module(ctx, 0) == 1
    assert ctx.variables[0].module_index == 1


def test_alarm_switch_value_of_a_module() -> None:
    record = rec(50, T.MODULE_ROCKERS, params={1: 1, 4: 0x1A5, 6: 8}, bools=(4,))
    (ts,) = compile_keys(module(record=record)).modules_of(TS)
    assert bytes(ts.blocks["UserParameterTSAllgemein"].data[8:10]) == b"\x5f\x01"


def test_modules_in_order_with_own_blocks() -> None:
    records = [
        rec(1, T.SYSTEM),
        rec(200, T.CONTROLLER_FUNCTION),
        rec(50, T.MODULE_ROCKERS, params={1: 2, 6: 2}),
        rec(51, T.MODULE_ROCKERS, params={1: 1, 6: 6}),
        rec(90, T.REGISTER, 200, params={4: 3, 16: 1}),
        rec(91, T.REGISTER, 50, params={4: 9, 16: 1}),
        rec(92, T.REGISTER, 51, params={4: 2, 16: 1}),
        *key(1, T.BUTTON_SWITCH, {5: 1}, kinds=[(0x03, 5)], parent=50),
        rec(131, T.BUTTON, 51, params={5: 1}),
        rec(141, T.BUTTON_CONTROLLER, 131, params={3: 2, 5: 1}),
        *objects(131, [(0x4E, 6)]),
    ]
    ctx = compile_keys(records)
    modules = ctx.modules_of(TS)
    assert [m.handle for m in modules] == [51, 50]
    general = [bytes(m.blocks["UserParameterTSAllgemein"].data[4:7]) for m in modules]
    assert general == [b"\x01\x00\x1a", b"\x02\x00\x18"]
    functions = [bytes(m.blocks["UserParameterTSFunktionen"].data) for m in modules]
    assert functions == [
        bytes.fromhex("08 32 00 00 00 00 06 00 00 00 00 00 FF FF" + FILLER * 7),
        bytes.fromhex("01 01 00 00 00 00 05 00 00 00 00 00 FF FF" + FILLER * 7),
    ]
    assert [claim(ctx, 5), claim(ctx, 6)] == [
        claim_value(0x311, 2),
        claim_value(0x311, 1),
    ]


def test_rockers() -> None:
    records = module(
        *rocker(
            1,
            T.ROCKER_SWITCH,
            {3: 1},
            (3,),
            mode=4,
            kinds=[(0x03, 5)],
            status=[(0x20, 6)],
            parent=50,
        ),
        *rocker(
            2,
            T.ROCKER_DIM,
            {3: 1, 4: 0, 5: 0, 6: 0, 7: 6, 8: 1, 9: 0x2C, 10: 3},
            (3,),
            mode=6,
            kinds=[(0x1F, 7), (0x08, 8)],
            status=[(0x20, 9)],
            parent=50,
        ),
        *rocker(
            3,
            T.ROCKER_BLIND,
            {3: 1, 4: 4, 5: 0x33, 6: 1, 7: 1, 8: 0x44},
            mode=7,
            kinds=[(0x0B, 10), (0x0C, 11)],
            status=[(0x20, 12)],
            parent=50,
        ),
        # A controller rocker reads neither its status record nor objects.
        *rocker(
            4,
            T.ROCKER_CONTROLLER,
            {3: 0},
            mode=4,
            kinds=[(0x03, 13)],
            status=[(0x20, 14)],
            parent=50,
        ),
        timer(300, 8, 50),
        timer(301, 2, 50),
        timer(302, 3, 50),
        variable(400, 0x108, 50),
        variable(401, 0x104, 50),
        variable(402, 0x105, 50),
    )
    ctx = compile_keys(records)
    (ts,) = ctx.modules_of(TS)
    descriptors = bytes(ts.blocks["UserParameterTSFunktionen"].data)
    assert [descriptors[14 * i : 14 * i + 14].hex(" ").upper() for i in range(8)] == [
        "01 CB 00 80 00 00 05 00 00 00 00 00 06 00",
        "01 48 00 80 00 00 05 00 00 00 00 00 06 00",
        "02 19 F1 9C 2C 00 07 00 08 00 01 00 09 00",
        "02 39 F1 9C 2C 00 07 00 08 00 02 00 09 00",
        "03 18 12 00 33 44 0A 00 0B 00 01 00 0C 00",
        "03 08 12 00 33 44 0A 00 0B 00 02 00 0C 00",
        "08 FA 00 02 00 00 00 00 00 00 00 00 00 00",
        "08 FA 00 02 00 00 00 00 00 00 00 00 00 00",
    ]
    # Both halves of a rocker give its objects the value of its first slot.
    values = {5: 0x311, 6: 0x310, 7: 0x331, 8: 0x332, 9: 0x330}
    values |= {10: 0x351, 11: 0x352, 12: 0x350}
    assert {n: claim(ctx, n) for n in values} == {
        n: claim_value(v, 1) for n, v in values.items()
    }
    assert [claim(ctx, 13), claim(ctx, 14)] == ["0" * 8] * 2
    assert [timer_module(ctx, i) for i in range(3)] == [1, 1, 1]
    assert [v.module_index for v in ctx.variables] == [1, 1, 1]


@pytest.mark.parametrize("rocker_first", [False, True])
def test_rocker_replaces_two_keys(rocker_first: bool) -> None:
    keys = [
        *key(1, T.BUTTON_SWITCH, kinds=[(0x03, 4)]),
        *key(2, T.BUTTON_SWITCH, kinds=[(0x03, 5)]),
    ]
    rockers = rocker(1, T.ROCKER_NONE, mode=2, status=[(0x20, 3)])
    ctx = compile_keys(
        display(*rockers, *keys) if rocker_first else display(*keys, *rockers)
    )
    assert slots(ctx, KEYS)[:3] == [
        "00 08 00 00 00 00 00 00 00 00 00 00 03 00",
        "00 0A 00 00 00 00 00 00 00 00 00 00 03 00",
        FILLER,
    ]
    assert [claim(ctx, n) for n in (3, 4, 5)] == [claim_value(0x310), "0" * 8, "0" * 8]


@pytest.mark.parametrize(
    ("mode", "leds"),
    [
        (0, (2, 2)),
        (1, (2, 0)),
        (2, (0, 2)),
        (3, (3, 3)),
        (4, (3, 0)),
        (5, (0, 3)),
        (6, (1, 1)),
        (7, (0, 0)),
    ],
)
def test_rocker_status_led(mode: int, leds: tuple[int, int]) -> None:
    block = data(compile_keys(display(*rocker(2, T.ROCKER_NONE, mode=mode))), KEYS)
    assert (block[2 * 14 + 1], block[3 * 14 + 1]) == (0x08 | leds[0], 0x08 | leds[1])


@pytest.mark.parametrize(
    ("command", "pressed"),
    [(0, (0, 0)), (1, (3, 1)), (2, (1, 3)), (3, (2, 2)), (4, (3, 3)), (5, (1, 1))],
)
def test_rocker_switch_command(command: int, pressed: tuple[int, int]) -> None:
    records = display(*rocker(1, T.ROCKER_SWITCH, {3: command}, mode=7))
    block = data(compile_keys(records), KEYS)
    assert (block[1], block[15]) == (pressed[0] << 6 | 0x08, pressed[1] << 6 | 0x08)


def test_empty_slots_claim_objects_without_parent() -> None:
    ctx = compile_keys(display(*objects(0, [(0x20, 3)])))
    assert slots(ctx, KEYS) == [FILLER.replace("FF FF", "03 00")] * 8
    assert claim(ctx, 3) == "ffff3010"


def test_without_push_buttons() -> None:
    assert push_buttons(compile_parts([])) == {}


def test_key_function_follows_its_record_handle() -> None:
    # The first record with the function record's handle leads to the module, here to the
    # push-button module and its timers.
    records = [
        rec(43, T.CONTINUATION, 50),
        *display(*key(3, T.BUTTON_DIM)),
        rec(50, T.MODULE_ROCKERS, params={1: 1, 6: 8}),
        *(timer(300 + i, i, 50) for i in range(13)),
    ]
    assert vendor_text(records) == "Zu viele Timer für Tastenfunktion Dimmen"


GENERAL_ERRORS = [
    (
        display(*objects(11, [(0x1E, 1)]), *objects(1, [(0x19, 2), (0x19, 3)])),
        "Zu viele Objekte für allg. TastsensorParameter RBG",
    ),
    (
        module(
            rec(51, T.PUSH_BUTTON_DISABLE, 50),
            *objects(51, [(0x1E, 1), (0x1E, 2)]),
            *objects(50, [(0x19, 3)]),
        ),
        "Zu viele Objekte für allg. TastsensorParameter",
    ),
    (display(*objects(11, [(0x20, 1)])), "Ungültiger Objekttyp!"),
    (
        display(*(timer(300 + i, 8) for i in range(13))),
        "Zu viele Timer für Raumbediengerät ",
    ),
    (
        display(*(variable(400 + i, 0x108) for i in range(22))),
        "Zu viele Variablen für Raumbediengerät",
    ),
    (
        [r for r in module() if r.record_type != T.REGISTER],
        "Kein Startregister für Modul 1 (UP-Ba) gefunden",
    ),
    (
        display(device=rec(10, T.DEVICE_ROCKERS, 2, params={6: 3})),
        "Ungültige Tastenanzahl",
    ),
    (
        [r for r in display() if r.record_type != T.DEVICE_ROCKERS],
        "Ungültige Tastenanzahl",
    ),
    (
        display(device=rec(10, T.DEVICE_ROCKERS, 2, params={5: 0xFF, 6: 8})),
        "Dieses enum 'TEnumBetaetigungsanzeigeLeuchtdauer = -1 wird nicht unterstützt!",
    ),
    (
        module(record=rec(50, T.MODULE_ROCKERS, params={3: 2, 6: 8})),
        "Dieses enum 'TEnumAlarmDatenformat = 2 wird nicht unterstützt!",
    ),
    (
        display(lock=rec(11, T.PUSH_BUTTON_DISABLE, 2, params={3: 4})),
        "Dieses enum 'TEnumSperrverhalten = 4 wird nicht unterstützt!",
    ),
    (
        display(lock=rec(11, T.PUSH_BUTTON_DISABLE, 2, params={3: 3, 4: 4})),
        "Dieses enum 'TEnumVerhaltenWieWippe = 4 wird nicht unterstützt!",
    ),
    (display()[1:], "Suchfehler: Src->Find<int>(typ, ncIopSystem)"),
    (
        display(device=rec(10, T.DEVICE_ROCKERS, 2, next=999, params={6: 8})),
        "Suchfehler: Src->Find<int>('Handle', pDs->Next, Ds)",
    ),
    (
        display(rec(12, T.PUSH_BUTTON_ACTUATION, 2, next=999)),
        "Suchfehler: Src->Find<int>('Handle', pDs->Next, Ds)",
    ),
    (
        display(system_record=rec(1, T.SYSTEM, next=999)),
        "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds)",
    ),
]


@pytest.mark.parametrize(("records", "text"), GENERAL_ERRORS)
def test_general_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


def test_continuation_loop() -> None:
    records = display(device=rec(10, T.DEVICE_ROCKERS, 2, next=10, params={6: 8}))
    assert vendor_text(records) == ""


READING_ERRORS = [
    (key(0, T.BUTTON_NONE), "DsTaste->TTS2TASTE_DS0_TastenNummer < 1"),
    (
        key(9, T.BUTTON_NONE),
        "DsTaste->TTS2TASTE_DS0_TastenNummer > MAX_TASTEN_FUNKTIONEN",
    ),
    (rocker(0, T.ROCKER_NONE), "DsTaste->TTS2WIPPE_DS0_WippenNummer < 1"),
    (
        rocker(5, T.ROCKER_NONE),
        "DsTaste->TTS2WIPPE_DS0_WippenNummer > (MAX_TASTEN_FUNKTIONEN/2)",
    ),
    (key(1, T.BUTTON_SCENE_EXTENSION, {5: 0}), "nSzenenNummer < 1"),
    (key(1, T.BUTTON_SCENE_EXTENSION, {5: 65}), "nSzenenNummer > 64"),
    (
        rocker(1, T.ROCKER_SWITCH, mode=None),
        'Suchfehler: Find<int>("Typ", ncTs2WippeStatus)',
    ),
    (
        [rec(41, T.CONTINUATION, 999), *key(1, T.BUTTON_NONE)],
        "Suchfehler: Src->Find<int>(Handle, iParent)",
    ),
    (
        [rec(41, T.CONTINUATION), *key(1, T.BUTTON_NONE)],
        "Kein Modul für Datensatz gefunden",
    ),
    (
        [rec(71, T.CONTINUATION), *rocker(1, T.ROCKER_NONE)],
        "Kein Modul für Datensatz gefunden",
    ),
]


@pytest.mark.parametrize(("records", "text"), READING_ERRORS)
def test_reading_errors(records: list[Record], text: str) -> None:
    assert vendor_text(display(*records)) == text


def test_module_lookup_loop() -> None:
    records = display(rec(41, T.CONTINUATION, 42), rec(42, T.CONTINUATION, 41))
    assert vendor_text([*records, *key(1, T.BUTTON_NONE)]) == ""


def _many(record_type: int, count: int, rocker_type: bool = False) -> list[Record]:
    kinds = [(0x20, n) for n in range(1, count + 1)]
    if rocker_type:
        return rocker(1, record_type, kinds=kinds)
    return key(1, record_type, {5: 1}, kinds=kinds)


OBJECT_ERRORS = [
    (_many(T.BUTTON_NONE, 2), "Zu viele Objekte für Tastenfunktion keine Funktion"),
    (_many(T.BUTTON_SWITCH, 3), "Zu viele Objekte für Tastenfunktion Schalten"),
    (_many(T.BUTTON_DIM, 4), "Zu viele Objekte für Tastenfunktion Dimmen"),
    (_many(T.BUTTON_BLIND, 4), "Zu viele Objekte für Tastenfunktion Jalousie"),
    (
        _many(T.BUTTON_ANALOG_VALUE, 3),
        "Zu viele Objekte für Tastenfunktion Wert EIS5 oder EIS10",
    ),
    (
        _many(T.BUTTON_SCENE_EXTENSION, 3),
        "Zu viele Objekte für Tastenfunktion Lichtszenennebenstelle",
    ),
    (_many(T.BUTTON_VALUE, 3), "Zu viele Objekte für Tastenfunktion Wert EIS6"),
    (
        _many(T.BUTTON_CONTROLLER, 3),
        "Zu viele Objekte für Tastenfunktion Reglerbedienung",
    ),
    (
        _many(T.ROCKER_NONE, 2, True),
        "Zu viele Objekte für Tastenfunktion keine Funktion",
    ),
    (_many(T.ROCKER_SWITCH, 3, True), "Zu viele Objekte für Wippenfunktion Schalten"),
    (_many(T.ROCKER_DIM, 4, True), "Zu viele Objekte für Tastenfunktion Dimmen"),
    (_many(T.ROCKER_BLIND, 4, True), "Zu viele Objekte für Tastenfunktion Jalousie"),
    (key(1, T.BUTTON_SWITCH, kinds=[(0x13, 1)]), "Ungültiger Objekttyp!"),
    (
        rocker(1, T.ROCKER_DIM, kinds=[(0x1F, 1)], status=[(0x03, 2)]),
        "Ungültiger Objekttyp!",
    ),
    (key(1, T.BUTTON_DIM), "Keinen Timer für Tastenfunktion Dimmen gefunden!"),
    (
        key(1, T.BUTTON_ANALOG_VALUE),
        "Keinen Timer für Tastenfunktion Analogwertgeber EIS5 / EIS10 gefunden!",
    ),
    (
        key(1, T.BUTTON_VALUE),
        "Keinen Timer für Tastenfunktion Wertgeber EIS6 gefunden!",
    ),
    (
        [*key(1, T.BUTTON_VALUE), timer(300, 0)],
        "Keine Variable für Tastenfunktion Wertgeber gefunden!",
    ),
    (key(1, T.BUTTON_BLIND), "Keine Variable für Tastenfunktion Jalousie gefunden!"),
    (
        [*rocker(1, T.ROCKER_DIM), timer(300, 0)],
        "Keinen Timer für Tastenfunktion Dimmen gefunden!",
    ),
    (
        [*rocker(1, T.ROCKER_BLIND), variable(400, 0x100)],
        "Keine Variable für Tastenfunktion Jalousie gefunden!",
    ),
    (key(1, T.BUTTON_NONE, {3: 7}), "unbekannte 'TEnumFktStatusLed'"),
    # The status LED is checked before byte 2.
    (
        [*key(1, T.BUTTON_ANALOG_VALUE, {5: 7, 6: 4}), timer(300, 0)],
        "unbekannte 'TEnumFktStatusLed'",
    ),
    (
        [*key(1, T.BUTTON_VALUE, {5: 7, 6: 4}), timer(300, 0), variable(400, 0x100)],
        "unbekannte 'TEnumFktStatusLed'",
    ),
    (
        rocker(1, T.ROCKER_NONE, mode=8),
        "Dieses enum 'TEnumStatusObjektAnzeigenUeber' wird nicht unterstuetzt!",
    ),
]


@pytest.mark.parametrize(("records", "text"), OBJECT_ERRORS)
def test_function_errors(records: list[Record], text: str) -> None:
    assert vendor_text(display(*records)) == text


@pytest.mark.parametrize(
    ("record_type", "params", "name"),
    [
        (T.BUTTON_SWITCH, {3: 4}, "TEnumFktTasteGedrueckt"),
        (T.BUTTON_SWITCH, {4: 4}, "TEnumFktTasteLosgelassen"),
        (T.BUTTON_DIM, {4: 2}, "TEnumBool"),
        (T.BUTTON_DIM, {5: 3}, "TEnumDimmenTastenFunktion"),
        (T.BUTTON_DIM, {7: 7}, "TEnumHellerDimmen"),
        (T.BUTTON_DIM, {8: 7}, "TEnumDunklerDimmen"),
        (T.BUTTON_DIM, {9: 2}, "TEnumSchaltenDimmenBasis"),
        (T.BUTTON_DIM, {3: 2}, "TEnumTelegrammWiederholung"),
        (T.BUTTON_DIM, {11: 7}, "TEnumZeitZwischenDimmtelegrammen"),
        (T.BUTTON_BLIND, {3: 2}, "TEnumBedienKonzept"),
        (T.BUTTON_BLIND, {4: 2}, "TEnumJalousieTastenFunktion"),
        (T.BUTTON_BLIND, {6: 2}, "TEnumLamellenverstellzeitBasis"),
        (T.BUTTON_BLIND, {8: 3}, "TEnumStepMoveZeitBasis"),
        (T.BUTTON_ANALOG_VALUE, {3: 2}, "TEnumWerteVerstellungLang"),
        (T.BUTTON_ANALOG_VALUE, {4: 3}, "TEnumAnalogWertgeberFunktion"),
        (T.BUTTON_ANALOG_VALUE, {6: 4}, "TEnumZeitZwTelegrammen"),
        (T.BUTTON_ANALOG_VALUE, {4: 2, 11: 12}, "eSchrittweiteWertgeberEis10"),
        (T.BUTTON_VALUE, {3: 2}, "TEnumWerteVerstellungLang"),
        (T.BUTTON_VALUE, {6: 4}, "TEnumZeitZwTelegrammen"),
        (T.BUTTON_CONTROLLER, {5: 4}, "TEnumBetriebsmodus"),
        (T.ROCKER_SWITCH, {3: 6}, "TEnumBefehlDrueckenWippe"),
        (T.ROCKER_DIM, {5: 3}, "TEnumBefehlDrueckenWippe"),
        (T.ROCKER_DIM, {4: 2}, "TEnumBool"),
        (T.ROCKER_DIM, {8: 2}, "TEnumSchaltenDimmenBasis"),
        (T.ROCKER_BLIND, {6: 2}, "TEnumBefehlDrueckenWippe"),
        (T.ROCKER_BLIND, {3: 2}, "TEnumBedienKonzept"),
        (T.ROCKER_BLIND, {7: 3}, "TEnumLamellenverstellzeitBasis"),
    ],
)
def test_function_enum_checks(
    record_type: int, params: dict[int, int], name: str
) -> None:
    function = (rocker if record_type >= T.ROCKER else key)(1, record_type, params)
    records = display(
        *function,
        timer(300, 0),
        timer(301, 1),
        variable(400, 0x100),
        variable(401, 0x101),
    )
    assert vendor_text(records) == f"Dieses enum '{name}' wird nicht unterstuetzt!"


@pytest.mark.parametrize(("command", "printed"), [(1, "1"), (0xFF, "-1")])
def test_rocker_controller_command(command: int, printed: str) -> None:
    records = display(*rocker(1, T.ROCKER_CONTROLLER, {3: command}, mode=None))
    expected = (
        f"Dieses enum 'TEnumBefehlDrueckenWippe = {printed} wird nicht unterstützt!"
    )
    assert vendor_text(records) == expected


def test_original_push_buttons() -> None:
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
        parts=(communication, system, rtr, push_buttons, probe),
    )
    ctx = probe.ctx
    assert ctx is not None

    def original(name: str, start: int, length: int) -> bytes:
        origin = ctx.blocks[name].origin
        return bytes(expected[origin + i] for i in range(start, start + length))

    for name, length in ((GENERAL, 0x0C), (KEYS, 0x70)):
        block = ctx.blocks[name].data
        assert len(block) == length
        assert bytes(block) == original(name, 0, length), name
    source = ctx.source
    lock = source.of_type(T.PUSH_BUTTON_DISABLE)
    owners = {r.handle for r in (*lock, *source.of_type(T.SYSTEM))}
    for record_type in (T.BUTTON, T.ROCKER, T.ROCKER_STATUS):
        owners |= {r.handle for r in source.of_type(record_type)}
    claimed = [o.number for o in ctx.objects if o.record.parent in owners]
    assert claimed
    for number in claimed:
        assert (
            claim(ctx, number) == original("UserObjectTabelle", 4 + 8 * number, 4).hex()
        )
    timers = ctx.blocks["UserTimerTabelle"].data
    assert len(timers) == 2 + 6 * len(ctx.timers)
    assert bytes(timers) == original("UserTimerTabelle", 0, len(timers))
