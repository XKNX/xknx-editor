"""The SmartSensor configuration compiler: the framework and parts 7 and 8.

The synthetic expectations are written out from the table layouts, not produced by the code
under test. The original compiler output of one device and its project are optional local
test data.
"""

import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import Record, RecordType, read_blob
from xknxeditor.vendor.lkext.asm import AssemblerError
from xknxeditor.vendor.lkext.smartsensor.charset import convert_charset
from xknxeditor.vendor.lkext.smartsensor.compiler import (
    MODULE_DRIVERS_5012,
    PARTS,
    UNIQUE_ID_SIZE,
    CompilerError,
    Context,
    Descriptor,
    Part,
    Step,
    communication,
    compile_device,
    system,
)
from xknxeditor.vendor.lkext.x19 import CompilerOutput, parse_hex, read_x19

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
ORACLE = ORIGINALS / "Log" / "CompilerOutput.x19"
DEVICE = "P-044D/BinaryData/P-044D-0_DI-9_244.5FInfo.dat"

T = RecordType
UPC = "UserSoftwareUPC"


def rec(
    handle: int,
    record_type: int,
    parent: int = 0,
    *,
    next: int = 0,
    params: Mapping[int, int] | None = None,
    bools: tuple[int, ...] = (),
) -> Record:
    """A record; ``params`` by column number (4 is Param4), ``bools`` the true columns."""
    values = [0] * 19
    for column, value in (params or {}).items():
        values[column - 1] = value
    flags = tuple(column in bools for column in range(1, 11))
    return Record(handle, "", int(record_type), parent, 1, next, tuple(values), flags)


def obj(handle: int, number: int, parent: int = 0, **params: int) -> Record:
    """A communication object of size 1; ``params`` as ``p15=...``."""
    columns = {4: number, 8: 1} | {int(k[1:]): v for k, v in params.items()}
    return rec(handle, T.COM_OBJECT, parent, params=columns)


def build(
    records: Sequence[Record],
    *parts: Part,
    physical_address: int = 0x1109,
    unique_ids: bytes = b"\xff" * UNIQUE_ID_SIZE,
    descriptors: Sequence[Descriptor] = MODULE_DRIVERS_5012,
) -> CompilerOutput:
    """Compiles with parts 7 and 8 and ``parts``."""
    return compile_device(
        records,
        physical_address=physical_address,
        unique_ids=unique_ids,
        descriptors=descriptors,
        parts=(communication, system, *parts),
    )


def table(output: CompilerOutput, section: str, start: int, length: int) -> bytes:
    data = parse_hex(output.section(section))
    return bytes(data[start + i] for i in range(length))


def vendor_text(records: Sequence[Record]) -> str:
    """The plug-in message of the error compiling ``records`` raises."""
    with pytest.raises(CompilerError) as error:
        build(records)
    return error.value.vendor_text


class Probe:
    """A part that keeps the context and provides ``steps``."""

    def __init__(self, **steps: Step) -> None:
        self.steps = steps
        self.ctx: Context | None = None

    def __call__(self, ctx: Context) -> Mapping[str, Step]:
        self.ctx = ctx
        return self.steps


def test_group_address_and_connection_tables() -> None:
    records = [
        rec(50, T.INTERNAL_ADDRESS, params={10: 2}),
        rec(10, T.COM_OBJECT, next=11, params={4: 0, 8: 1, 15: 0x0902}),
        rec(11, T.CONTINUATION, params={15: 0x0801}),
        rec(20, T.COM_OBJECT, params={4: 1, 8: 1, 15: 0x0902, 19: 50}, bools=(10,)),
        obj(30, 2),
    ]
    output = build(records)
    bcu = output.section("BcuSoftware")
    assert (bcu[0], bcu[-1]) == ("S00600004844521B", "S9030000FC")
    # Count with the individual address, the address, the sorted bus group addresses.
    assert table(output, "BcuSoftware", 0x116, 7) == bytes.fromhex("03 1109 0801 0902")
    # The first address of every object, then the others; internal groups flagged 0x8000.
    assert table(output, UPC, 0x63F6, 2 + 4 * 4) == bytes.fromhex(
        "0400 0200 0000 0380 0100 0100 0000 0200 0100"
    )
    assert table(output, "UserKonfigTabelle", 0x6032, 1) == b"\x03"


def test_internal_group_zero_has_no_internal_flag() -> None:
    records = [rec(50, T.INTERNAL_ADDRESS), obj(10, 0, p19=50)]
    output = build(records)
    assert table(output, "BcuSoftware", 0x116, 3) == bytes.fromhex("01 1109")
    assert table(output, UPC, 0x63F6, 6) == bytes.fromhex("0100 0100 0000")


def test_object_table() -> None:
    records = [
        rec(
            10,
            T.COM_OBJECT,
            next=11,
            params={4: 0, 8: 0, 11: 0x1234, 12: 0x15},
            bools=(3, 4, 5, 6, 7),
        ),
        rec(11, T.CONTINUATION, params={1: 3}),
        rec(20, T.COM_OBJECT, params={4: 3, 8: 9, 11: 0x20}, bools=(4,)),
    ]
    assert table(build(records), UPC, 0x6034, 2 + 4 * 8) == (
        bytes.fromhex("0400 8412 0000 05 00 DF FF")
        + b"\xff" * 16
        + bytes.fromhex("2000 0000 00 00 07 08")
    )


@pytest.mark.parametrize(
    ("records", "text"),
    [
        (
            [rec(10, T.COM_OBJECT, next=11), rec(11, T.CONTINUATION, params={1: 4})],
            "Dieses enum 'TEnumMemoryDirection = 4 wird nicht unterstützt!",
        ),
        ([obj(10, 0, p8=17)], "Dieses enum 'TEnumObjectType' wird nicht unterstuetzt!"),
        (
            [rec(10, T.COM_OBJECT, next=99)],
            "Suchfehler: Src->Find<int>('Handle', Ds.Next, Ds)",
        ),
        ([obj(10, 0, p19=99)], "Suchfehler: Src->Find<int>(Handle, wHandleInternGA)"),
    ],
)
def test_object_errors(records: list[Record], text: str) -> None:
    assert vendor_text(records) == text


def test_continuation_loop() -> None:
    records = [rec(10, T.COM_OBJECT, next=11), rec(11, T.CONTINUATION, next=10)]
    with pytest.raises(CompilerError, match="loops"):
        build(records)


def test_group_address_table_capacity() -> None:
    def chain(count: int) -> list[Record]:
        head = rec(1, T.COM_OBJECT, next=2, params={8: 1, 15: 1})
        rest = [
            rec(h, T.CONTINUATION, next=h + 1 if h < count else 0, params={15: h})
            for h in range(2, count + 1)
        ]
        return [head, *rest]

    assert len(parse_hex(build(chain(113)).section("BcuSoftware"))) == 0xE5
    with pytest.raises(AssemblerError) as error:
        build(chain(114))
    assert error.value.vendor_text == "Block: 'BcuGrpAddrTabelle'"


def test_register_table() -> None:
    records = [
        rec(100, T.ROOM_CONTROL_UNIT),
        rec(200, T.CONTROLLER_FUNCTION),
        rec(150, T.DISPLAY, 100),
        rec(101, T.REGISTER, 150, params={4: 5, 11: 0x30, 16: 1, 8: 22}, bools=(3,)),
        rec(102, T.REGISTER, params={4: 2, 10: 3, 11: 0x40, 16: 3, 8: 1}),
        rec(103, T.REGISTER, params={4: 1, 16: 2}),
        rec(104, T.REGISTER, 200, params={4: 7, 10: 4, 11: 0x50, 16: 1}),
    ]
    output = build(records)
    # Count of all registers, then by module offset and number; target 2 has no entry.
    assert table(output, UPC, 0x6BF8, 2 + 3 * 10) == bytes.fromhex(
        "0400"
        "00 02 9000 0000 0200 23 01"
        "00 07 5000 0100 0700 23 00"
        "10 05 3000 0000 0500 83 16"
    )


@pytest.mark.parametrize(
    ("params", "text"),
    [
        (
            {16: 4},
            "Dieser Wert für TDbIOPRegister:nZielsystem wird nicht unterstuetzt!",
        ),
        ({16: 1, 8: 15}, "Dieses enum 'TEnumSizeType = 15 wird nicht unterstützt!"),
        (
            {16: 1, 10: 1},
            "Dieses enum 'TEnumMemoryDirection = 1 wird nicht unterstützt!",
        ),
    ],
)
def test_register_errors(params: dict[int, int], text: str) -> None:
    assert vendor_text([rec(1, T.REGISTER, params=params)]) == text


def test_timer_table() -> None:
    records = [
        rec(1, T.MEMORY_TIMER, params={4: 0x0302, 11: 0x100, 15: 12}),
        rec(2, T.MEMORY_TIMER, params={10: 3, 11: 0x10, 15: 19}),
    ]
    assert table(build(records), UPC, 0x78C6, 2 + 2 * 6) == bytes.fromhex(
        "0200 0001 0000 19 02 6000 0000 02 00"
    )
    text = vendor_text([rec(1, T.MEMORY_TIMER, params={15: 5})])
    assert text == "Dieses enum 'TEnumTime' wird nicht unterstuetzt!"


def test_variable_table() -> None:
    variable = rec(
        1, T.VARIABLE, params={4: 0x0108, 8: 33, 10: 3, 11: 0x22, 14: 2}, bools=(5,)
    )
    assert table(build([variable]), UPC, 0x75F4, 8) == bytes.fromhex(
        "0100 7200 0801 2A 21"
    )
    # Without variables the count is 1.
    empty = parse_hex(build([]).section(UPC))
    assert (empty[0x75F4], empty[0x75F5]) == (1, 0)
    assert 0x75F6 not in empty


@pytest.mark.parametrize(
    ("params", "text"),
    [
        ({10: 4}, "Dieses enum 'TEnumMemoryDirection = 4 wird nicht unterstützt!"),
        ({14: 4}, "Dieses enum 'TEnumTransmissionPriority = 4 wird nicht unterstützt!"),
        ({8: 23}, "Dieses enum 'TEnumSizeType = 23 wird nicht unterstützt!"),
    ],
)
def test_variable_errors(params: dict[int, int], text: str) -> None:
    assert vendor_text([rec(1, T.VARIABLE, params=params)]) == text


def test_module_tables_and_layout() -> None:
    records = [
        rec(400, T.MODULE_ROCKERS, params={1: 2}),
        rec(410, T.MODULE_ROCKERS, params={1: 1}),
        rec(300, T.LOGIC_FOLDER),
        rec(200, T.CONTROLLER_FUNCTION),
        rec(100, T.ROOM_CONTROL_UNIT),
        rec(401, T.REGISTER, 400, params={16: 1}),
    ]
    probe = Probe()
    output = build(records, probe)
    # Drivers: controllers, display units, link controllers, the first push-button module.
    assert table(output, UPC, 0x7AA8, 2 + 4 * 6) == bytes.fromhex(
        "0400 1000 00 09 00B0 4300 00 08 808C 1100 00 01 00EE 0F80 00 01 8074"
    )
    # Modules: display units, controllers, link controllers, push-button modules by Param1.
    assert table(output, UPC, 0x7AE6, 2 + 5 * 2) == bytes.fromhex(
        "0500 833D 0341 8341 0342 4542"
    )
    assert table(output, UPC, 0x8306, 4) == bytes.fromhex("1100 00 01")
    # The register belongs to the second push-button module.
    assert table(output, UPC, 0x6BFA, 1) == b"\x30"
    assert probe.ctx is not None
    ts = [m for m in probe.ctx.modules if m.module_type == 0x800F]
    assert [m.handle for m in ts] == [410, 400]
    assert [m.blocks["UserParameterTSFunktionen"].origin for m in ts] == [
        0x8418,
        0x849C,
    ]
    blocks = probe.ctx.blocks
    assert blocks["UserParameterRBGTastenFkt"].origin == 0x7B06 + 0x5D0
    assert blocks["UserRBGeTexteEnum"].origin == 0x16100
    assert blocks["UserParameterRBGeHeizungsUhrEEPROM"].origin == 0x029A
    plugin = [b.tag for b in output.blocks if b.tag.startswith("UserFirmware")]
    assert plugin == [
        "UserFirmwareBios",
        "UserFirmwareRTR",
        "UserFirmwareRBG",
        "UserFirmwareVK",
        "UserFirmwareTS",
    ]
    assert output.section("Device0PluginFlash")[1:] == (
        "Data: 8400 1DFFF 0000 00 FF 0001 0100",
        "UserFirmwareRTR",
        "UserFirmwareRBG",
        "UserFirmwareVK",
        "UserFirmwareTS",
    )


def test_output_of_a_device_without_modules() -> None:
    output = build([])
    assert [b.tag for b in output.blocks] == [
        "ListeDevice",
        "Device0",
        "Device0Bcu",
        "Device0BcuEeprom",
        "Device0Firmware",
        "Device0FirmwareFlash",
        "Device0Application",
        "Device0ApplicationFlash",
        "Device0ApplicationEeprom",
        "Device1",
        "Device1Application",
        "Device1ApplicationFlash",
        "Device1ApplicationEeprom",
        "BcuFirmware",
        "BcuSoftware",
        "UserKonfigTabelle",
        "UserFirmwareBios",
        "UserSoftwareUPC",
        "UserSoftwareUPCEEPROM",
        "UserSoftwareRBG",
        "UserSoftwareRBGEEPROM",
    ]
    assert output.section("Device0") == (
        "Device0Bcu",
        "Device0Firmware",
        "Device0Application",
    )
    assert output.section("Device1ApplicationEeprom") == (
        "#Data: dwStart dwEnd dwOffset eInit bInit dwPagePerCluster dwPageSize",
        "Data: 0100 02F4 0000 00 00 0001 0100",
        "UserSoftwareRBGEEPROM",
    )
    assert output.section("BcuFirmware")[0] == "S1040100FFFB"
    assert output.section("UserFirmwareBios") == ()
    assert output.section("UserSoftwareRBG") == (":00000001FF",)
    assert all(b.blank for b in output.blocks[:13])
    assert not any(b.blank for b in output.blocks[13:])


def test_konfig_table() -> None:
    records = [obj(1, 5), *(rec(10 + i, T.REGISTER, params={16: 2}) for i in range(3))]
    assert table(build(records), "UserKonfigTabelle", 0x6000, 0x34) == bytes.fromhex(
        "00080000 06000000 34600000 F6630000 F86B0000 F4750000 C6780000 A87A0000"
        "E67A0000 FD100000 F9100000 0000 0000 0000 01 14"
    )


def test_project_and_unique_ids() -> None:
    ids = bytes(range(0x50))
    eeprom = parse_hex(build([], unique_ids=ids).section("UserSoftwareUPCEEPROM"))
    assert bytes(eeprom[a] for a in range(2, 0x56)) == b"\xff" * 4 + ids
    with pytest.raises(ValueError, match="80 bytes"):
        build([], unique_ids=b"\x00")


def link_controller(*extra: Record) -> list[Record]:
    """A controller and a link controller with one AND gate: a disable object, two inputs
    (the first inverted), an inverted output, one variable of gate 1."""
    return [
        rec(200, T.CONTROLLER_FUNCTION),
        rec(300, T.LOGIC_FOLDER),
        rec(310, T.LOGIC_GATE, 300, params={5: 1, 6: 1, 9: 2}),
        rec(320, T.LOGIC_GATE_INPUT, 310, params={1: 1, 5: 2}),
        rec(321, T.LOGIC_GATE_INPUT, 310, params={1: 2, 5: 1}),
        rec(330, T.LOGIC_GATE_OUTPUT, 310, params={5: 2}),
        obj(1, 0, 310, p9=0x19),
        obj(2, 1, 320, p9=0x1A),
        obj(3, 2, 321, p9=0x1A),
        obj(4, 3, 330, p9=0x1B),
        rec(5, T.VARIABLE, 300, params={4: 0x0105}),
        *extra,
    ]


# Positions in link_controller().
GATE, INPUT_1, INPUT_2, OUTPUT, DISABLE_OBJECT, INPUT_OBJECT = 2, 3, 4, 5, 6, 7


def test_link_controller() -> None:
    probe = Probe()
    output = build(link_controller(), probe)
    assert table(output, UPC, 0x8306, 4 + 26) == bytes.fromhex(
        "1100 00 01 22 01 03 00 0100 0200" + "FFFF" * 6 + "0300 0000 FFFF"
    )
    # Bytes 2 to 5 of the object descriptors: module index, then the object's value (gate
    # number << 8 plus the input's position, 8 for the output, 9 for the disable object).
    descriptors = table(output, UPC, 0x6036, 4 * 8)
    assert [descriptors[8 * k + 2 : 8 * k + 6].hex() for k in range(4)] == [
        "01000009",
        "01001000",
        "01001001",
        "01001008",
    ]
    assert probe.ctx is not None
    assert probe.ctx.variables[0].module_index == 1


@pytest.mark.parametrize(
    ("replace", "extra", "text"),
    [
        (
            {INPUT_OBJECT: obj(2, 1, 320, p9=0x10)},
            (),
            "Kein passendes Eingangsobjekt für Eingang gefunden ",
        ),
        ({}, (obj(6, 4, 320, p9=0x1A),), "Zu viele Objekte für einen Eingang"),
        ({}, (obj(6, 4, 330, p9=0x1B),), "Zu viele Objekte für einen Ausgang"),
        ({}, (obj(6, 4, 310, p9=0x19),), "Zu viele Objekte für eine Verknüpfung"),
        (
            {DISABLE_OBJECT: obj(1, 0, 310, p9=0x10)},
            (),
            "Kein passendes Sperrobjekt für Verknuepfung gefunden ",
        ),
        (
            {
                INPUT_1: rec(320, T.LOGIC_GATE_INPUT, 999),
                INPUT_2: rec(321, T.LOGIC_GATE_INPUT, 999),
            },
            (),
            "Keinen Eingang für Verknüpfung gefunden",
        ),
        (
            {INPUT_1: rec(320, T.LOGIC_GATE_INPUT, 310, params={1: 1, 5: 3})},
            (),
            "Dieses enum 'TEnumVerhaltenEingang' wird nicht unterstuetzt!",
        ),
        (
            {OUTPUT: rec(330, T.LOGIC_GATE_OUTPUT, 999)},
            (),
            "Keinen Ausgang für Verknüpfung gefunden",
        ),
        (
            {},
            tuple(rec(6 + i, T.VARIABLE, 300) for i in range(4)),
            "Zu viele Variablen für Verknüpfung",
        ),
        (
            {GATE: rec(310, T.LOGIC_GATE, 300, params={5: 4, 9: 2})},
            (),
            "Dieses enum 'TEnumArtDerVerknuepfung' wird nicht unterstuetzt!",
        ),
        (
            {GATE: rec(310, T.LOGIC_GATE, 300, params={5: 1, 9: 3})},
            (),
            "Dieses enum 'TEnumSendenBei' wird nicht unterstuetzt!",
        ),
    ],
)
def test_link_controller_errors(
    replace: dict[int, Record], extra: tuple[Record, ...], text: str
) -> None:
    records = link_controller(*extra)
    for position, record in replace.items():
        records[position] = record
    assert vendor_text(records) == text


def test_link_gate_takes_eight_inputs() -> None:
    inputs = [
        rec(340 + i, T.LOGIC_GATE_INPUT, 310, params={1: 3 + i, 5: 1}) for i in range(7)
    ]
    objects = [obj(40 + i, 10 + i, 340 + i, p9=0x1A) for i in range(7)]
    output = build(link_controller(*inputs[:6], *objects[:6]))
    assert table(output, UPC, 0x830A, 1) == b"\x82"
    text = vendor_text(link_controller(*inputs, *objects))
    assert text == "Zu viele Eingänge für Verknüpfung gefunden"


def test_module_limits_and_profile() -> None:
    records = [rec(h, T.CONTROLLER_FUNCTION) for h in range(1, 52)]
    assert vendor_text(records) == "Zu viele Raumtemperaturreglermodule"
    with pytest.raises(CompilerError) as error:
        build([rec(1, T.CONTROLLER_FUNCTION)], descriptors=())
    assert (
        error.value.vendor_text == "Keine Modulinformation für Modultyp 0010 gefunden"
    )


def test_parts_run_in_step_order() -> None:
    seen: list[str] = []
    probe = Probe()

    def rtr() -> None:
        assert probe.ctx is not None
        probe.ctx.objects[0].module_index = 2
        probe.ctx.objects[0].value = 0x345
        seen.append("rtr")

    def call_system() -> None:
        assert probe.ctx is not None
        register = probe.ctx.registers[0]
        register.datapoint, register.number = 0x13A, 0x3A
        seen.append("rbg_call_system")

    def rbge() -> None:
        assert probe.ctx is not None
        blocks = probe.ctx.blocks
        assert blocks["UserRegisterTabelle"].data
        assert not blocks["UserObjectTabelle"].data
        seen.append("rbge")

    probe.steps = {"rbge": rbge, "rbg_call_system": call_system, "rtr": rtr}
    output = build([obj(1, 0), rec(2, T.REGISTER, params={4: -3, 16: 1})], probe)
    assert seen == ["rtr", "rbg_call_system", "rbge"]
    assert table(output, UPC, 0x6038, 4) == bytes.fromhex("0200 30 45")
    assert table(output, UPC, 0x6BFA, 10) == bytes.fromhex("00 3A 0000 0000 3A01 03 00")


def test_parts_declare_known_steps_once() -> None:
    with pytest.raises(ValueError, match="unknown or provided twice"):
        build([], Probe(rtr=lambda: None, unknown=lambda: None))
    with pytest.raises(ValueError, match="unknown or provided twice"):
        build([], Probe(objects=lambda: None))


def test_default_parts_need_a_display_unit() -> None:
    assert PARTS[:2] == (communication, system)
    with pytest.raises(CompilerError, match="6331"):
        compile_device([], physical_address=0)


def _oracle() -> tuple[CompilerOutput, CompilerOutput, Context]:
    """The original output and the compile of its device by parts 7 and 8."""
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    # The unique ids are read from the device; the run had the individual address 0.
    eeprom = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom[0x6 + i] for i in range(UNIQUE_ID_SIZE))
    probe = Probe()
    output = build(stream.records, probe, physical_address=0, unique_ids=ids)
    assert probe.ctx is not None
    return oracle, output, probe.ctx


def test_original_tree_and_sections() -> None:
    oracle, output, _ = _oracle()
    assert [b.tag for b in output.blocks] == [b.tag for b in oracle.blocks]
    for tag in (
        *(b.tag for b in oracle.blocks if b.blank),
        "BcuSoftware",
        "UserKonfigTabelle",
        "UserFirmwareBios",
        "UserFirmwareRTR",
        "UserFirmwareRBG",
        "UserFirmwareVK",
        "UserSoftwareUPCEEPROM",
    ):
        assert output.block(tag) == oracle.block(tag), tag


# Bytes of the table entries that parts 9 to 13 set: (header size, entry size, bytes).
_PART_OWNED: dict[str, tuple[int, int, tuple[int, ...]]] = {
    "UserObjectTabelle": (2, 8, (2, 3, 4, 5)),
    "UserRegisterTabelle": (2, 10, (1, 4, 5, 6, 7)),
    "UserTimerTabelle": (2, 6, (2, 3)),
}


@pytest.mark.parametrize(
    "name",
    [
        "UserModulTreiberTabelle",
        "UserModulTabelle",
        "UserObjectTabelle",
        "UserRegisterTabelle",
        "UserTimerTabelle",
        "UserVariablenTabelle",
        "UserVerbindungsTabelle",
        "UserParameterVK",
    ],
)
def test_original_main_controller_tables(name: str) -> None:
    oracle, _, ctx = _oracle()
    expected = parse_hex(oracle.section(UPC))
    block = ctx.blocks[name]
    header, size, owned = _PART_OWNED.get(name, (0, 1, ()))
    assert block.data
    assert all(block.origin + i in expected for i in range(len(block.data)))
    compared = [
        i
        for i in range(len(block.data))
        if i < header or (i - header) % size not in owned
    ]
    assert [block.data[i] for i in compared] == [
        expected[block.origin + i] for i in compared
    ]


def test_original_full_output() -> None:
    """All parts together compile the original device to the original output; only the
    BcuFirmware section's comment line (the vendor file it came from) is not written."""
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    oracle = read_x19(ORACLE.read_bytes())
    eeprom = parse_hex(oracle.section("UserSoftwareUPCEEPROM"))
    ids = bytes(eeprom[0x6 + i] for i in range(UNIQUE_ID_SIZE))
    charset = stream.section("CharSet")
    assert charset is not None
    output = compile_device(
        stream.records,
        physical_address=0,
        unique_ids=ids,
        charset=convert_charset(charset.content),
    )
    assert [b.tag for b in output.blocks] == [b.tag for b in oracle.blocks]
    for block in oracle.blocks:
        lines = block.lines
        if block.tag == "BcuFirmware":
            lines = tuple(line for line in lines if not line.startswith("SX "))
        assert output.block(block.tag) == replace(block, lines=lines), block.tag
