"""Which parameters decide whether a device has a group object, from the outer to the inner one."""

from __future__ import annotations

import copy
from pathlib import Path

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.loader import load
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

_FIXTURES = Path(__file__).parents[1] / "fixtures"
_APP = "M-00FA_A-0009-01-0000"

# The object is on three pages: under Zone > Mode, under Alternative > Mode, and under Count alone.
# The selectors are declared in another order than they are nested. No page shows "Fixed",
# which the application sets itself.
_NAMES = ("Mode", "Zone", "Alternative", "Count", "Fixed")
_MODE, _ZONE, _ALTERNATIVE, _COUNT, _FIXED = (
    f"{_APP}_P-{n}_R-{n}" for n in range(1, len(_NAMES) + 1)
)
_OBJECT = f"{_APP}_O-1_R-1"


def _choose(ref_id: str, inner: str) -> str:
    return f'<choose ParamRefId="{ref_id}"><when test="1">{inner}</when></choose>'


def _application() -> DynamicUI:
    parameters = "".join(
        f'<Parameter Id="{_APP}_P-{n}" Name="{name}" Text="{name}" Value="{n == 5:d}"'
        f' ParameterType="{_APP}_PT-1"{' Access="None"' if n == 5 else ""} />'
        for n, name in enumerate(_NAMES, 1)
    )
    refs = "".join(
        f'<ParameterRef Id="{_APP}_P-{n}_R-{n}" RefId="{_APP}_P-{n}" />'
        for n in range(1, len(_NAMES) + 1)
    )
    shown = "".join(
        f'<ParameterRefRef RefId="{ref_id}" />'
        for ref_id in (_MODE, _ZONE, _ALTERNATIVE, _COUNT)
    )
    place = f'<ComObjectRefRef RefId="{_OBJECT}" />'
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="9" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Places"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{_APP}_PT-1" Name="N">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />
</ParameterType></ParameterTypes>
<Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs>
<ComObjectTable><ComObject Id="{_APP}_O-1" Name="O" Text="Switch" Number="1"
  FunctionText="On/Off" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled"
  CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"
  ReadOnInitFlag="Disabled" /></ComObjectTable>
<ComObjectRefs><ComObjectRef Id="{_OBJECT}" RefId="{_APP}_O-1" /></ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="Main">{shown}
{_choose(_ZONE, _choose(_MODE, _choose(_ZONE, place)))}
{_choose(_ALTERNATIVE, _choose(_MODE, place))}
<Assign TargetParamRefRef="{_FIXED}" Value="1" />
{_choose(_FIXED, _choose(_COUNT, place))}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)


def _set(ui: DynamicUI, *ref_ids: str) -> None:
    for ref_id in ref_ids:
        ui.set_parameter_ref(ref_id, "1")


def test_the_outer_parameter_comes_first_and_each_once() -> None:
    ui = _application()
    _set(ui, _MODE, _ZONE)
    assert ui.parameters_controlling(_OBJECT) == [_ZONE, _MODE]


def test_only_the_branches_taken_now_count() -> None:
    ui = _application()
    assert ui.parameters_controlling(_OBJECT) == []
    _set(ui, _MODE, _ALTERNATIVE)
    assert ui.parameters_controlling(_OBJECT) == [_ALTERNATIVE, _MODE]
    _set(ui, _ZONE)
    assert ui.parameters_controlling(_OBJECT) == [_ZONE, _MODE, _ALTERNATIVE]


def test_a_selector_no_page_shows_is_left_out() -> None:
    ui = _application()
    _set(ui, _COUNT)
    assert ui.parameters_controlling(_OBJECT) == [_COUNT]


def test_asking_changes_nothing() -> None:
    ui = _application()
    _set(ui, _MODE, _ZONE)
    shown = ui.ui()
    before = copy.deepcopy(shown), ui.active_parameter_ref_ids()
    first = ui.parameters_controlling(_OBJECT)
    assert ui.ui() is shown
    assert (shown, ui.active_parameter_ref_ids()) == before
    # The same from what an evaluation for the active objects recorded.
    assert ui.active_parameter_driven_com_object_ref_ids() == {_OBJECT}
    assert ui.parameters_controlling(_OBJECT) == first


def test_an_object_outside_every_choose_depends_on_nothing() -> None:
    app = "M-00FA_A-0005-01-0000"
    xml = (_FIXTURES / "object_tree_application.xml").read_bytes()
    ui = DynamicUI(parse_application_xml(xml, "M-00FA")[0].program)
    ui.set_parameter_ref(f"{app}_P-1_R-1", "1")
    assert ui.parameters_controlling(f"{app}_O-2_R-2") == []
    # In a block of a channel, and in a channel that is chosen itself.
    for com_object in (f"{app}_O-4_R-4", f"{app}_O-5_R-5"):
        assert ui.parameters_controlling(com_object) == [f"{app}_P-1_R-1"]


def test_the_parameters_are_those_of_the_same_module_instance() -> None:
    (app,) = load(
        _FIXTURES / "gira_2gang_button_interface.knxprod"
    ).applications.values()
    ui = DynamicUI(app.program)
    program = "M-0008_A-7072-21-5CC3-O000A"
    for module, selector in (("M-100", "P-7_R-3"), ("M-200", "P-8_R-4")):
        channel = f"{program}_MD-1_{module}_MI-1"
        assert ui.parameters_controlling(f"{channel}_O-2-1_R-2") == [
            f"{program}_{selector}",
            f"{channel}_P-149_R-142",
            f"{channel}_P-2_R-2",
            f"{channel}_UP-3_R-6",
        ]
