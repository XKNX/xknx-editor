"""Carel gateway test data: the optional local product file and a small synthetic application
laid out like the gateway's (general settings, string tables, objects with six group objects)."""

import os
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, load, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.vendor.carel.gateway import Plan, parameter_key

PRODUCT = "M-018A_A-0002-11.knxprod"
APP = "M-018A_A-0002-11-E925"
S = "M-018A_A-0002-11-0000"
OBJECTS = 4


def fixture_path(name: str) -> Path:
    override = os.environ.get("XKNX_CAREL_FIXTURES")
    root = (
        Path(override)
        if override is not None
        else Path(__file__).resolve().parent / "fixtures" / "carel"
    )
    return root / name


@cache
def _product() -> Application | None:
    path = fixture_path(PRODUCT)
    return load(path).applications[APP] if path.is_file() else None


def product() -> Application:
    """The gateway application of the local product file (skips without it)."""
    found = _product()
    if found is None:
        pytest.skip(f"Local Carel product file unavailable: {PRODUCT}")
    return found


def _enum(name: str, size: int, values: list[tuple[int, str]]) -> str:
    items = "".join(
        f'<Enumeration Text="{text}" Value="{v}" Id="{S}_PT-{name}_EN-{v}" />'
        for v, text in values
    )
    return (
        f'<ParameterType Id="{S}_PT-{name}" Name="{name}">'
        f'<TypeRestriction Base="Value" SizeInBit="{size}">{items}</TypeRestriction>'
        "</ParameterType>"
    )


def _number(name: str, size: int, low: int, high: int, signed: bool = False) -> str:
    kind = "signedInt" if signed else "unsignedInt"
    return (
        f'<ParameterType Id="{S}_PT-{name}" Name="{name}"><TypeNumber SizeInBit="{size}" '
        f'Type="{kind}" minInclusive="{low}" maxInclusive="{high}" /></ParameterType>'
    )


def _text(name: str, size: int) -> str:
    return f'<ParameterType Id="{S}_PT-{name}" Name="{name}"><TypeText SizeInBit="{size}" /></ParameterType>'


KNX_TYPES = (
    0,
    1,
    2,
    4,
    201,
    200,
    5,
    6,
    7,
    8,
    9,
    12,
    13,
    14,
    16,
    17,
    18,
    20,
    21,
    22,
    23,
    27,
)

_TYPES = "".join(
    (
        _enum("en_enable", 8, [(0, "disable"), (1, "enable")]),
        _enum("en_YesNo", 1, [(0, "No"), (1, "Yes")]),
        _enum(
            "en_baud",
            16,
            [
                (v, f"{v * 100} Baud")
                for v in (3, 6, 12, 24, 48, 96, 192, 384, 576, 768, 1152)
            ],
        ),
        _enum("en_KnxType", 8, [(v, f"DPT{v}") for v in KNX_TYPES]),
        _enum(
            "en_modbusType",
            2,
            [
                (0, "Coil"),
                (1, "Discrete Input"),
                (2, "Holding Register"),
                (3, "Input Register"),
            ],
        ),
        _enum(
            "en_modbusValueType",
            2,
            [
                (0, "boolean"),
                (1, "integer, signed"),
                (2, "integer, unsigned"),
                (3, "floating point"),
            ],
        ),
        _enum(
            "en_rounding",
            3,
            [
                (0, "To nearest"),
                (1, "Down"),
                (2, "Up"),
                (3, "Towards zero"),
                (4, "Away from zero"),
            ],
        ),
        _enum(
            "en_tableIndex",
            8,
            [(255, "not used"), *((t, f"Table {t + 1}") for t in range(8))],
        ),
        _enum(
            "en_endianType",
            2,
            [
                (0, "big (4,3,2,1)"),
                (1, "little (1,2,3,4)"),
                (2, "big swapped (3,4,1,2)"),
                (3, "little swapped (2,1,4,3)"),
            ],
        ),
        _enum("en_endianType_1Reg", 2, [(0, "big (2,1)"), (2, "little (1,2)")]),
        _number("ui_1", 1, 0, 1),
        _number("ui_2", 2, 0, 3),
        _number("ui_8", 8, 0, 255),
        _number("ui_16", 16, 0, 65535),
        _number("ui_32", 32, 0, 4294967295),
        _number("ui_32_div", 32, 1, 4294967295),
        _number("si_16", 16, -1, 32767, signed=True),
        _number("si_32", 32, -2147483648, 2147483647, signed=True),
        _number("ui_slaveAddr", 8, 1, 247),
        _number("ui_maxMultipleCoils", 16, 1, 2000),
        _number("ui_maxMultipleRegs", 8, 1, 125),
        _number("ui_maxNoOfTelegrams", 8, 0, 50),
        _number("ui_transmissionDelay", 16, 1, 60),
        _number("ui_CycleSend", 16, 1, 65535),
        _text("st_dummy16", 512),
        _text("st_112", 112),
        _text("st_50", 256),
    )
)

# Object parameters: field, type, default, access.
_OBJECT = (
    ("enable", "en_enable", "0", "None"),
    ("varname", "st_dummy16", "", "Read"),
    ("name", "st_dummy16", "0", ""),
    ("accessType", "ui_2", "0", "None"),
    ("accessTypeDisable", "ui_2", "0", "None"),
    ("description", "st_dummy16", "", ""),
    ("modBusType", "en_modbusType", "0", "Read"),
    ("addressRead", "ui_16", "0", "Read"),
    ("addressWrite", "ui_16", "0", "Read"),
    ("numOfRegs", "ui_8", "0", "Read"),
    ("numOfRegsDiscr", "ui_8", "1", "Read"),
    ("endiannType", "en_endianType", "0", ""),
    ("endiannType1", "en_endianType_1Reg", "0", ""),
    ("dummy", "ui_8", "0", "None"),
    ("knxType", "en_KnxType", "1", "Read"),
    ("nextConnectedObj", "si_16", "0", "None"),
    ("modBusValueType", "en_modbusValueType", "0", "Read"),
    ("bitPosition", "ui_8", "0", "Read"),
    ("numOfbits", "ui_8", "0", "Read"),
    ("sendCond", "ui_2", "0", "None"),
    ("boolMatchValue", "ui_32", "1", "Read"),
    ("boolMatchInvert", "en_YesNo", "0", ""),
    ("stringTableIndex", "en_tableIndex", "255", ""),
    ("a", "si_32", "1", ""),
    ("b", "si_32", "0", ""),
    ("c", "ui_32_div", "1", "Read"),
    ("skipForReading", "ui_1", "0", "None"),
    ("dimension", "ui_32", "1", "None"),
    ("sendingDifference", "ui_32", "1", "None"),
    ("rounding", "en_rounding", "0", ""),
    ("enableCyclicSend", "en_YesNo", "0", ""),
    ("intervalCyclicSend", "ui_CycleSend", "1", ""),
    ("intervalCyclicSendDis", "ui_16", "0", "None"),
)

_GENERAL = (
    ("d_setInvisible", "ui_8", "0", "None"),
    ("d_isInvisible", "ui_1", "0", "None"),
    ("d_version_set_automatic", "st_dummy16", "invisible in Release", "None"),
    ("d_enableNote", "en_enable", "1", "None"),
    ("d_enableTimestamp", "en_enable", "0", "None"),
    ("GEN_slaveAddress", "ui_slaveAddr", "1", ""),
    ("GEN_maxMultipleCoils", "ui_maxMultipleCoils", "2000", "Read"),
    ("GEN_numOfLastObjectFilledByEts", "si_16", "-1", "None"),
    ("GEN_maxMultipleRegs", "ui_maxMultipleRegs", "125", "Read"),
    ("GEN_transmissionDelay", "ui_transmissionDelay", "2", ""),
    ("GEN_maxNumOfTelegramsPerSecond", "ui_maxNoOfTelegrams", "0", ""),
    ("GEN_uartBaud", "en_baud", "96", ""),
    ("GEN_dummy_11", "ui_8", "0", "None"),
    ("GEN_mapChoiceInGeneral", "ui_8", "0", "None"),
)

_SIZES = ("1 Bit", "2 Bit", "1 Byte", "2 Bytes", "4 Bytes", "14 Bytes")
_DPTS = ("DPST-1-1", "DPST-2-1", "DPST-4-1", "DPST-7-1", "DPST-12-1", "DPST-16-0")


class _Params:
    def __init__(self) -> None:
        self.count = 0
        self.parameters: list[str] = []
        self.refs: list[str] = []

    def add(self, name: str, kind: str, value: str, access: str = "") -> str:
        self.count += 1
        pid = f"{S}_P-{self.count}"
        acc = f' Access="{access}"' if access else ""
        self.parameters.append(
            f'<Parameter Id="{pid}" Name="{name}" ParameterType="{S}_PT-{kind}" '
            f'Text="{name}" Value="{value}"{acc} />'
        )
        rid = f"{pid}_R-{self.count}"
        self.refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}" />')
        return rid


def _rr(*refs: str) -> str:
    return "".join(f'<ParameterRefRef RefId="{r}" />' for r in refs)


def _co(*refs: str) -> str:
    return "".join(f'<ComObjectRefRef RefId="{r}" />' for r in refs)


def _when(test: str, body: str) -> str:
    return f'<when test="{test}">{body}</when>'


def _choose(ref: str, *whens: str) -> str:
    return f'<choose ParamRefId="{ref}">{"".join(whens)}</choose>'


def synthetic_xml(objects: int = OBJECTS) -> bytes:
    p = _Params()
    g = {
        name: p.add(name, kind, value, access) for name, kind, value, access in _GENERAL
    }
    hidden = [
        p.add(f"stringTableTxt_{t}_{e}", "st_112", "", "None")
        for t in range(8)
        for e in range(16)
    ]
    hidden += [
        p.add(f"stringTableValue_{t}_{e}", "si_16", "-1", "None")
        for t in range(8)
        for e in range(16)
    ]
    hidden += [
        p.add(f"stringTableName_{t}", "st_50", f"Table {t + 1}", "None")
        for t in range(8)
    ]
    com_objects: list[str] = []
    com_refs: list[str] = []
    pages: list[str] = []
    enables: list[str] = []
    for i in range(objects):
        n = i + 1
        r: dict[str, str] = {}
        for field, kind, value, access in _OBJECT:
            name = "endiannType" if field == "endiannType1" else field
            r[field] = p.add(f"objParam_{name}_{i}", kind, value, access)
        enables.append(r["enable"])
        com_objects.append(
            f'<ComObject Id="{S}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}" '
            'FunctionText="" ObjectSize="14 Bytes" ReadFlag="Enabled" WriteFlag="Enabled" '
            'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Enabled" '
            'ReadOnInitFlag="Disabled" />'
        )
        cors = []
        for k in range(6):
            tag = 10000 + 6 * i + k
            cor = f"{S}_O-{n}_R-{tag}"
            cors.append(cor)
            com_refs.append(
                f'<ComObjectRef Id="{cor}" RefId="{S}_O-{n}" Text="{{{{0}}}}" Tag="{tag}" '
                f'FunctionText="" Priority="Low" ObjectSize="{_SIZES[k]}" ReadFlag="Disabled" '
                'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
                f'UpdateFlag="Enabled" DatapointType="{_DPTS[k]}" '
                f'TextParameterRefId="{r["name"]}" />'
            )
        body = (
            _rr(r["varname"], r["name"], r["accessType"], r["description"])
            + _rr(r["modBusType"], r["addressRead"], r["addressWrite"])
            + _choose(
                r["modBusType"],
                _when(
                    "2 3",
                    _rr(r["numOfRegs"])
                    + _choose(
                        r["numOfRegs"],
                        _when(">1", _rr(r["endiannType"])),
                        _when("1", _rr(r["endiannType1"])),
                    ),
                ),
                _when("0 1", _rr(r["numOfRegsDiscr"])),
            )
            + _rr(r["dummy"], r["knxType"], r["nextConnectedObj"], r["modBusValueType"])
            + _rr(r["bitPosition"], r["numOfbits"], r["sendCond"])
            + _choose(
                r["knxType"],
                _when(
                    "1", _rr(r["boolMatchValue"], r["boolMatchInvert"]) + _co(cors[0])
                ),
                _when("2 23", _co(cors[1])),
                _when("4 5 6 17 18 20 21 200 201", _co(cors[2])),
                _when("7 8 9 22", _co(cors[3])),
                _when("12 13 14 27", _co(cors[4])),
                _when("16", _rr(r["stringTableIndex"]) + _co(cors[5])),
                _when(
                    "2 4 5 200 201 6 7 8 9 12 13 14 16 17 18 20 21 22 23 27",
                    _rr(r["a"], r["b"], r["c"]),
                ),
            )
            + _rr(r["skipForReading"], r["dimension"])
            + _choose(r["sendCond"], _when("2", _rr(r["sendingDifference"])))
            + _rr(r["rounding"], r["enableCyclicSend"])
            + _choose(
                r["enableCyclicSend"],
                _when("1", _rr(r["intervalCyclicSend"])),
                _when("0", _rr(r["intervalCyclicSendDis"])),
            )
        )
        page = (
            f'<ParameterBlock Id="{S}_PB-{100 + i}" Name="objParam_page_{i}" Text="{{{{0}}}}" '
            f'TextParameterRefId="{r["varname"]}">'
            + _choose(
                r["enable"], _when("1", body), _when("0", _rr(r["accessTypeDisable"]))
            )
            + "</ParameterBlock>"
        )
        pages.append(_choose(r["enable"], _when("1", page)))
    general = (
        f'<ParameterBlock Id="{S}_PB-2" Name="p_General" Text="General Setting">'
        + _rr(g["d_setInvisible"], g["d_enableTimestamp"])
        + _choose(g["d_enableTimestamp"], _when("1", _rr(g["d_version_set_automatic"])))
        + _rr(
            g["GEN_slaveAddress"],
            g["GEN_uartBaud"],
            g["GEN_maxMultipleCoils"],
            g["GEN_numOfLastObjectFilledByEts"],
            g["GEN_maxMultipleRegs"],
            g["GEN_mapChoiceInGeneral"],
            g["GEN_dummy_11"],
            g["GEN_transmissionDelay"],
            g["GEN_maxNumOfTelegramsPerSecond"],
            *enables,
        )
        + "</ParameterBlock>"
    )
    note = _choose(
        g["d_enableNote"],
        _when(
            "1",
            f'<ParameterBlock Id="{S}_PB-3" Name="p_Note" Text="Note">'
            + _choose(
                g["d_enableNote"],
                _when(
                    "1",
                    f'<ParameterSeparator Id="{S}_PS-1" Text="Please download DCA" />',
                ),
            )
            + "</ParameterBlock>",
        ),
    )
    dummy = (
        f'<ParameterBlock Id="{S}_PB-1" Name="p_dummy" Text="hidden" Access="None">'
        + _rr(g["d_enableNote"], *hidden)
        + "</ParameterBlock>"
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/14" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-018A"><ApplicationPrograms>
    <ApplicationProgram Id="{S}" ApplicationNumber="2" ApplicationVersion="17"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Modbus-KNX Gateway test"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes>{_TYPES}</ParameterTypes>
        <Parameters>{"".join(p.parameters)}</Parameters>
        <ParameterRefs>{"".join(p.refs)}</ParameterRefs>
        <ComObjectTable>{"".join(com_objects)}</ComObjectTable>
        <ComObjectRefs>{"".join(com_refs)}</ComObjectRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock>{dummy}{note}{general}{"".join(pages)}</ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


@cache
def synthetic() -> Application:
    return parse_application_xml(synthetic_xml(), "M-018A")[0]


class Gateway:
    """A gateway's parameter state, set the way the editor sets it."""

    def __init__(self, application: Application) -> None:
        program, tree, pin = application.resolved(pin=True)
        self.program = program
        self.ui = DynamicUI(
            program, tree_builder=tree, program_pin=pin, keep_assigned=True
        )
        indexer = self.ui.indexer
        self.refs: dict[str, str] = {}
        for ref_id in indexer.parameter_refs:
            base = indexer.parameters.get(indexer.parameter_refs[ref_id].ref_id)
            name = indexer.parameter_name(ref_id)
            if base is None or name is None:
                continue
            pt = indexer.parameter_types.get(base.parameter_type)
            self.refs[parameter_key(name, pt.name if pt is not None else None)] = ref_id

    def value(self, k: str) -> str | None:
        ref = self.refs.get(k)
        return None if ref is None else self.ui.get_parameter_ref(ref)

    def plan(self) -> Plan:
        return Plan(self.value)

    def apply(self, plan: Plan) -> None:
        self.ui.apply_parameter_values({self.refs[k]: v for k, v in plan.edits()})

    def active_com_objects(self) -> set[str]:
        return self.ui.active_parameter_driven_com_object_ref_ids()
