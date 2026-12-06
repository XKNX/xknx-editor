"""SmartTouch test data: the optional local product file and a small synthetic application."""

import os
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.namespaces.intermediate import ApplicationProgram
from xknxeditor.prod import Application, load, parse_application_xml
from xknxeditor.prod.parser_v2.calculation import ChangeSet
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.vendor.smarttouch import Edits, SmartTouch

PRODUCT = "6136_07_8xx_XX_V3_2_9AKK107991A5303.knxprod"
APP = "M-0007_A-6136-32-8B05"


def fixture_path(name: str) -> Path:
    override = os.environ.get("XKNX_SMARTTOUCH_FIXTURES")
    root = (
        Path(override)
        if override is not None
        else Path(__file__).resolve().parent / "fixtures" / "smarttouch"
    )
    return root / name


@cache
def _product() -> Application | None:
    path = fixture_path(PRODUCT)
    return load(path).applications[APP] if path.is_file() else None


def product() -> Application:
    """The SmartTouch 7 application of the local product file (skips without it)."""
    found = _product()
    if found is None:
        pytest.skip(f"Local SmartTouch product file unavailable: {PRODUCT}")
    return found


class Device:
    """A device's parameter state, edited the way the editor edits it."""

    def __init__(self, application: Application) -> None:
        program, tree, pin = application.resolved(pin=True)
        self.program: ApplicationProgram = program
        self.ui = DynamicUI(
            program, tree_builder=tree, program_pin=pin, keep_assigned=True
        )

    def touch(self) -> SmartTouch:
        active = self.ui.active_parameter_ref_ids()
        return SmartTouch(self.program, self.ui.get_parameter_ref, active.__contains__)

    def apply(self, edits: Edits) -> ChangeSet:
        return self.ui.edit_parameters(edits, validate=False)

    def delete(self, item_id: int) -> None:
        """Delete an item: its edits are set as they are, as the editor sets them."""
        self.ui.apply_parameter_values(dict(self.touch().delete(item_id)))

    def value(self, ref_id: str) -> str | None:
        return self.ui.get_parameter_ref(ref_id)

    def active(self, ref_id: str) -> bool:
        return ref_id in self.ui.active_parameter_ref_ids()

    def instances(self) -> set[str]:
        return {instance for instance, _ in self.ui.get_module_instances()}


# -- the synthetic application ------------------------------------------------------------

S = "M-00FA_A-6136-99-0000"
CONTROL, ROOM, FLOOR, ALARM, LOGIC = (f"{S}_MD-{n}" for n in range(1, 6))
SLOTS = 3
PAGES = (1000, 10100, 10200, 10300)
MODULE_CHANNELS = {
    3000: (FLOOR, 2),
    10000: (ROOM, 3),
    5200: (ALARM, 2),
    5100: (LOGIC, 2),
}

_TYPES = f"""
  <ParameterType Id="{S}_PT-FRP" Name="Ext-PT-FRPFunctionCode">
    <TypeRestriction Base="Value" SizeInBit="16">
      <Enumeration Text="inactive" Value="0" Id="{S}_PT-FRP_EN-0" />
      <Enumeration Text="Page settings" Value="1" Id="{S}_PT-FRP_EN-1" />
    </TypeRestriction>
  </ParameterType>
  <ParameterType Id="{S}_PT-CTRL" Name="Ext-PT-CtrlFunctionCode">
    <TypeRestriction Base="Value" SizeInBit="16">
      <Enumeration Text="inactive" Value="0" Id="{S}_PT-CTRL_EN-0" />
      <Enumeration Text="Switch" Value="1" Id="{S}_PT-CTRL_EN-1" />
      <Enumeration Text="Dimmer slider" Value="4" Id="{S}_PT-CTRL_EN-4" />
      <Enumeration Text="Scene" Value="9" Id="{S}_PT-CTRL_EN-9" />
    </TypeRestriction>
  </ParameterType>
  <ParameterType Id="{S}_PT-SIZE" Name="Ext-PT-CtrlDefaultSize">
    <TypeRestriction Base="BinaryValue" SizeInBit="16">
      <Enumeration Text="inactive" Value="0" Id="{S}_PT-SIZE_EN-0" BinaryValue="AAA=" />
      <Enumeration Text="Switch" Value="1" Id="{S}_PT-SIZE_EN-1" BinaryValue="ARE=" />
      <Enumeration Text="Dimmer slider" Value="4" Id="{S}_PT-SIZE_EN-4" BinaryValue="ARI=" />
      <Enumeration Text="Scene" Value="9" Id="{S}_PT-SIZE_EN-9" BinaryValue="BCE=" />
    </TypeRestriction>
  </ParameterType>
  <ParameterType Id="{S}_PT-LOGIC" Name="Ext-PT-LogicFunctions">
    <TypeRestriction Base="Value" SizeInBit="16">
      <Enumeration Text="inactive" Value="0" Id="{S}_PT-LOGIC_EN-0" />
      <Enumeration Text="Logic gates" Value="1" Id="{S}_PT-LOGIC_EN-1" />
      <Enumeration Text="Gate" Value="2" Id="{S}_PT-LOGIC_EN-2" />
    </TypeRestriction>
  </ParameterType>
  <ParameterType Id="{S}_PT-COLS" Name="Columns">
    <TypeRestriction Base="Value" SizeInBit="2">
      <Enumeration Text="1 column" Value="0" Id="{S}_PT-COLS_EN-0" />
      <Enumeration Text="2 columns" Value="1" Id="{S}_PT-COLS_EN-1" />
    </TypeRestriction>
  </ParameterType>
  <ParameterType Id="{S}_PT-BIT" Name="Bit">
    <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="1" />
  </ParameterType>
  <ParameterType Id="{S}_PT-N" Name="Number">
    <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="65535" />
  </ParameterType>
  <ParameterType Id="{S}_PT-T60" Name="str60Bytes"><TypeText SizeInBit="480" /></ParameterType>
  <ParameterType Id="{S}_PT-T26" Name="26ByTxt"><TypeText SizeInBit="208" /></ParameterType>
"""


class _Params:
    """Parameters and refs of one static section, numbered as they come."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.count = 0
        self.parameters: list[str] = []
        self.refs: list[str] = []

    def declare(
        self, name: str, kind: str, value: str, *, text: str = "", access: str = ""
    ) -> str:
        self.count += 1
        pid = f"{self.prefix}_P-{self.count}"
        acc = f' Access="{access}"' if access else ""
        self.parameters.append(
            f'<Parameter Id="{pid}" Name="{name}" ParameterType="{S}_PT-{kind}" '
            f'Text="{text or name}" Value="{value}"{acc} />'
        )
        return pid

    def add(
        self, name: str, kind: str, value: str, *, text: str = "", access: str = ""
    ) -> str:
        return self.ref(self.declare(name, kind, value, text=text, access=access))

    def ref(self, pid: str, name: str = "") -> str:
        rid = f"{pid}_R-{len(self.refs) + 1}"
        attr = f' Name="{name}"' if name else ""
        self.refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}"{attr} />')
        return rid

    def static(self) -> str:
        return (
            f"<Parameters>{''.join(self.parameters)}</Parameters>"
            f"<ParameterRefs>{''.join(self.refs)}</ParameterRefs>"
        )


def _rr(*refs: str) -> str:
    return "".join(f'<ParameterRefRef RefId="{r}" />' for r in refs)


def _choose(ref: str, *branches: tuple[str, str]) -> str:
    whens = "".join(f'<when test="{t}">{body}</when>' for t, body in branches)
    return f'<choose ParamRefId="{ref}">{whens}</choose>'


def _control_def() -> str:
    p = _Params(CONTROL)
    fc = p.add("P-0001-FunctionCode", "CTRL", "0", access="None")
    branches: list[tuple[str, str]] = []
    for code, name, sized in (
        (1, "Switch", True),
        (4, "Dimmerslider", True),
        (9, "Scene", False),
    ):
        refs = [
            p.add("P-0001-ControlId", "N", "0", access="None"),
            p.add("P-0001-ParentId", "N", "1000", access="None"),
            p.add("P-0001-Position", "N", "0", access="None"),
            p.add("P-0001-ControlName", "T60", name),
            p.add("P-0001-oPtr_ControlName", "N", "0", access="None"),
            p.add("P-0001-NumberDatapoint", "N", "4", access="None"),
        ]
        if sized:
            refs.append(p.add("P-0001-ControlSize", "COLS", "0"))
        if code == 1:
            refs += [
                p.add("P-0001-Val_Min", "N", "10"),
                p.add("P-0001-Val_Max", "N", "20"),
                # An object range and a displayed range, paired by their names.
                p.add("P-0001-Miobva_Min", "N", "0"),
                p.add("P-0001-Maobva_Max", "N", "100"),
                p.add("P-0001-Midiva_Min", "N", "0"),
                p.add("P-0001-Madiva_Max", "N", "100"),
            ]
        branches.append((str(code), _rr(*refs)))
    dynamic = f'<ParameterBlock Id="{CONTROL}_PB-1" Text="Control">{_rr(fc)}{_choose(fc, *branches)}</ParameterBlock>'
    return f'<ModuleDef Id="{CONTROL}" Name="Control"><Static>{p.static()}</Static><Dynamic>{dynamic}</Dynamic></ModuleDef>'


def _structure_def(md: str, prefix: str, kind: str) -> str:
    p = _Params(md)
    fc = p.add(f"{prefix}-FunctionCode", "FRP", "0", access="None")
    refs = [
        p.add(f"{prefix}-ControlId", "N", "0", access="None"),
        p.add(f"{prefix}-ParentId", "N", "1000", access="None"),
        p.add(f"{prefix}-Position", "N", "0", access="None"),
        p.add(f"{prefix}-ControlName", "T60", kind),
    ]
    dynamic = f'<ParameterBlock Id="{md}_PB-1" Text="{kind}">{_rr(fc)}{_choose(fc, ("1", _rr(*refs)))}</ParameterBlock>'
    return f'<ModuleDef Id="{md}" Name="{kind}"><Static>{p.static()}</Static><Dynamic>{dynamic}</Dynamic></ModuleDef>'


def _function_def(
    md: str, prefix: str, name: str, name_kind: str, fc_kind: str, kinds: bool = False
) -> str:
    """A function module; ``kinds``: with a parameter of each function code (1 and 2)."""
    p = _Params(md)
    access = "Read" if name == "ControlName" else ""
    refs = [
        p.add(f"{prefix}-{name}", name_kind, "Message 1", access=access),
        p.add(f"{prefix}-FunctionCode", fc_kind, "0"),
        p.add(f"{prefix}-ControlId", "N", "0", access="None"),
        p.add(f"{prefix}-ParentId", "N", "1000", access="None"),
    ]
    branches = ""
    if kinds:
        branches = _choose(
            refs[1],
            ("1", _rr(p.add(f"{prefix}-Operation", "BIT", "0"))),
            ("2", _rr(p.add(f"{prefix}-Inputs", "N", "2"))),
        )
    dynamic = f'<ParameterBlock Id="{md}_PB-1" Text="Function">{_rr(*refs)}{branches}</ParameterBlock>'
    return f'<ModuleDef Id="{md}" Name="Function"><Static>{p.static()}</Static><Dynamic>{dynamic}</Dynamic></ModuleDef>'


def synthetic_xml() -> bytes:
    """An application laid out like a SmartTouch: a main page and three pool pages of three
    control slots, two floors, three rooms, two alarms, two logic functions and two plain
    channels."""
    p = _Params(S)
    exists = p.declare(
        "P-1450-ModuleExists", "BIT", "0", text="Module Condition", access="None"
    )
    channels: list[str] = []
    module = 0
    for page in PAGES:
        hx = f"{page:04X}"
        fc = p.add(f"P-{hx}-FunctionCode", "FRP", "0", text="Application")
        own = [
            p.add(f"P-{hx}-ControlId", "N", "0", access="None"),
            p.add(f"P-{hx}-ParentId", "N", "1000", access="None"),
            p.add(f"P-{hx}-Position", "N", "0", access="None"),
            p.add(f"P-{hx}-ControlName", "T60", "Page"),
            p.add(f"P-{hx}-oPtr_ControlName", "N", "0", access="None"),
        ]
        gates = [p.ref(exists, f"P-{hx}-ModuleExists{n}") for n in range(1, SLOTS + 1)]
        modules = ""
        for gate in gates:
            module += 1
            modules += _choose(
                gate, ("1", f'<Module Id="{CONTROL}_M-{module}" RefId="{CONTROL}" />')
            )
        block = f'<ParameterBlock Id="{S}_PB-{page}" Text="Page">{_rr(fc)}{_choose(fc, ("1", _rr(*own, *gates)))}</ParameterBlock>'
        channels.append(
            f'<Channel Id="{S}_CH-{page}" Name="Ch-{hx}" Text="Page" Number="{page}">'
            f"{block}{_choose(fc, ('1', modules))}</Channel>"
        )
    use_alarms = p.add("P-1450-UseAlarmmessages", "BIT", "0", text="Use alarms")
    for number, (md, count) in MODULE_CHANNELS.items():
        hx = f"{number:04X}"
        gates = [p.ref(exists, f"P-{hx}-ModuleExists{n}") for n in range(1, count + 1)]
        modules = "".join(
            _choose(g, ("1", f'<Module Id="{md}_M-{n}" RefId="{md}" />'))
            for n, g in enumerate(gates, 1)
        )
        body = f'<ParameterBlock Id="{S}_PB-{number}" Text="Modules">{_rr(*gates)}</ParameterBlock>{modules}'
        if number == 5200:
            body = f'<ParameterBlock Id="{S}_PB-5201" Text="Alarms">{_rr(use_alarms)}</ParameterBlock>{_choose(use_alarms, ("1", body))}'
        channels.append(
            f'<Channel Id="{S}_CH-{number}" Name="Ch-{hx}" Text="Ch {number}" Number="{number}">{body}</Channel>'
        )
    door = p.add("P-1068-Usdoco", "BIT", "1", text="Use door communication")
    clock = p.add("P-1130-Clock", "BIT", "0", text="Clock")
    for number, ref in ((4200, door), (4400, clock)):
        channels.append(
            f'<Channel Id="{S}_CH-{number}" Name="Ch-{number}" Text="Settings {number}" Number="{number}">'
            f'<ParameterBlock Id="{S}_PB-{number}" Text="Settings">{_rr(ref)}</ParameterBlock></Channel>'
        )
    module_defs = (
        _control_def()
        + _structure_def(ROOM, "P-2710", "Room")
        + _structure_def(FLOOR, "P-0BB8", "Floor")
        + _function_def(ALARM, "P-1451", "ControlName", "T60", "FRP")
        + _function_def(LOGIC, "P-13EC", "ChannelName", "T26", "LOGIC", kinds=True)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{S}" ApplicationNumber="1" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="SmartTouch test"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static><ParameterTypes>{_TYPES}</ParameterTypes>{p.static()}</Static>
      <ModuleDefs>{module_defs}</ModuleDefs>
      <Dynamic>{"".join(channels)}</Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


@cache
def synthetic() -> Application:
    return parse_application_xml(synthetic_xml(), "M-00FA")[0]
