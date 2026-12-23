"""``edit_parameters(together=True)``: edits that do not depend on each other, such as the same
parameter of many channels, evaluate the tree once and give what they give one after another."""

from __future__ import annotations

import zipfile
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

_TESTS = Path(__file__).parents[1]
_ABB = "M-0002_A-A066-14-550B_"
# "Operation mode" of the four channels of a shutter actuator: it decides which pages they show.
_MODES = [f"{_ABB}P-{n}_R-{n}" for n in (214, 594, 1112, 1630)]
_ALLOCATOR = "M-00FA_A-0004-01-0000_"
_VARIANT = f"{_ALLOCATOR}P-1_R-1"
_FIRST, _SECOND, _SPARE = (
    f"{_ALLOCATOR}MD-1_{module}_P-1_R-1"
    for module in ("M-1_MI-1", "M-1_MI-2", "M-2_MI-1")
)


@cache
def _abb() -> Application:
    project = (
        _TESTS.parents[1] / "proj/tests/fixtures/xknx_test_project_no_password.knxproj"
    )
    with zipfile.ZipFile(project) as archive:
        xml = archive.read("M-0002/M-0002_A-A066-14-550B.xml")
    return parse_application_xml(xml, "M-0002")[0]


def _allocators() -> DynamicUI:
    xml = (_TESTS / "fixtures" / "allocator_application.xml").read_bytes()
    return DynamicUI(parse_application_xml(xml, "M-00FA")[0].program)


def _state(ui: DynamicUI) -> tuple[object, ...]:
    return (
        ui.explicit_values(),
        ui.active_parameter_ref_ids(),
        ui.active_parameter_driven_com_object_ref_ids(),
    )


def test_the_tree_is_evaluated_once_with_the_result_of_single_edits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    single = DynamicUI(_abb().program)
    for ref_id in _MODES:
        single.edit_parameters([(ref_id, "1")])

    ui = DynamicUI(_abb().program)
    ui.ui()
    evaluations: list[bool] = []
    build = DynamicUI._build_ui

    def counted(self: DynamicUI, *, capture_active: bool) -> None:
        evaluations.append(capture_active)
        build(self, capture_active=capture_active)

    monkeypatch.setattr(DynamicUI, "_build_ui", counted)
    changes = ui.edit_parameters([(ref_id, "1") for ref_id in _MODES], together=True)
    assert len(evaluations) == 1
    assert changes == dict.fromkeys(_MODES, ("0", "1"))
    assert _state(ui) == _state(single)


def test_one_rejected_value_leaves_everything_as_it_was() -> None:
    ui = _allocators()
    ui.edit_parameters([(_FIRST, "3")])
    before = _state(ui)
    with pytest.raises(ValueError, match="101"):
        ui.edit_parameters([(_FIRST, "4"), (_SECOND, "101")], together=True)
    assert _state(ui) == before


def test_edits_that_hide_one_of_their_parameters_are_rejected_together() -> None:
    # Variant 1 has no spare module: edited in turn that ends its instance, together it is an
    # edit of a parameter that is not shown any more.
    ui = _allocators()
    before = _state(ui)
    with pytest.raises(ValueError, match="hides"):
        ui.edit_parameters([(_SPARE, "5"), (_VARIANT, "1")], together=True)
    assert _state(ui) == before
    ui.edit_parameters([(_SPARE, "5"), (_VARIANT, "1")])
    assert _SPARE not in ui.active_parameter_ref_ids()


def test_a_rejected_batch_takes_back_the_value_of_a_module_it_ended() -> None:
    ui = _allocators()
    before = _state(ui)
    with pytest.raises(ValueError, match="101"):
        ui.edit_parameters(
            [(_SPARE, "5"), (_VARIANT, "1"), (_FIRST, "1"), (_SECOND, "101")]
        )
    assert _state(ui) == before


_SYN = "M-00FA_A-0009-01-0000"
_LOADS = [f"{_SYN}_P-{n}_R-{n}" for n in (1, 2, 3, 4)]
_ALL_LOADS = "".join(
    f'<ParameterRefRef RefId="{ref}" AliasName="p{n}" />'
    for n, ref in enumerate(_LOADS, 1)
)
_CALCULATED = "<ParameterCalculations>{}</ParameterCalculations>"
_CALCULATION = (
    f'<ParameterCalculation Id="{_SYN}_PC-1" Name="C" Language="JavaScript" '
    'LRTransformationFunc="{function}" RLTransformationFunc="nothing">'
    "<LParameters>{left}</LParameters><RParameters>{right}</RParameters>"
    "</ParameterCalculation>"
)


def _ref(n: int, alias: str) -> str:
    return f'<ParameterRefRef RefId="{_SYN}_P-{n}_R-{n}" AliasName="{alias}" />'


def _loads(sections: str = "", dynamic: str = "") -> DynamicUI:
    """Four channels with a "Load" (P-1 to P-4), and a "Total" (P-5) and "Lock" (P-6).
    Channel 3 is shown only while "Lock" is 0."""
    names = ["Load"] * 4 + ["Total", "Lock"]
    parameters = "".join(
        f'<Parameter Id="{_SYN}_P-{n}" Name="P{n}" ParameterType="{_SYN}_PT-N" '
        f'Text="{name}" Value="0" />'
        for n, name in enumerate(names, 1)
    )
    refs = "".join(
        f'<ParameterRef Id="{_SYN}_P-{n}_R-{n}" RefId="{_SYN}_P-{n}" />'
        for n in range(1, 7)
    )
    shown = [f'<ParameterRefRef RefId="{_SYN}_P-{n}_R-{n}" />' for n in range(1, 7)]
    shown[2] = (
        f'<choose ParamRefId="{_SYN}_P-6_R-6"><when test="0">{shown[2]}</when></choose>'
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_SYN}" ApplicationNumber="9" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Loads"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes><ParameterType Id="{_SYN}_PT-N" Name="N">
          <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" />
        </ParameterType></ParameterTypes>
        <Parameters>{parameters}</Parameters>
        <ParameterRefs>{refs}</ParameterRefs>
        {sections}
        <Script>
function total(input, output) {{
  output.t = Number(input.p1) + Number(input.p2) + Number(input.p3) + Number(input.p4);
}}
function limit(input, changed, value) {{
  return Number(input.t) - Number(value) + Number(input.p) &lt;= 20 ? true : "too much";
}}
function other(input, output) {{ output.b = input.a == 8 ? 1 : output.b; }}
function nothing(input, output) {{}}
        </Script>
      </Static>
      <Dynamic><ChannelIndependentBlock>
        <ParameterBlock Id="{_SYN}_PB-1" Text="Loads">{"".join(shown)}{dynamic}</ParameterBlock>
      </ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)


def _calculation(function: str, left: str, right: str) -> str:
    return _CALCULATED.format(
        _CALCULATION.format(function=function, left=left, right=right)
    )


_LIMITED_TOTAL = (
    _calculation("total", _ALL_LOADS, _ref(5, "t"))
    + "<ParameterValidations>"
    + "".join(
        f'<ParameterValidation Id="{_SYN}_PV-{n}" Name="V{n}" ValidationFunc="limit">'
        f"<Parameters>{_ref(n, 'p')}{_ref(5, 't')}</Parameters></ParameterValidation>"
        for n in range(1, 5)
    )
    + "</ParameterValidations>"
)
_ASSIGN = (
    f'<choose ParamRefId="{_LOADS[1]}"><when test="8">'
    f'<Assign TargetParamRefRef="{_LOADS[2]}" Value="1" /></when></choose>'
)


@pytest.mark.parametrize(
    ("sections", "dynamic", "problem"),
    [
        (_LIMITED_TOTAL, "", "allows"),
        (_calculation("other", _ref(2, "a"), _ref(3, "b")), "", "changes"),
        ("", _ASSIGN, "changes"),
        (_calculation("other", _ref(2, "a"), _ref(6, "b")), "", "hides"),
    ],
    ids=["limit of a total", "calculation", "assign", "hidden by a calculation"],
)
def test_channels_that_depend_on_each_other_are_not_edited_together(
    sections: str, dynamic: str, problem: str
) -> None:
    # One after another, the edit of channel 2 is seen by those of channels 3 and 4.
    ui = _loads(sections, dynamic)
    before = _state(ui)
    with pytest.raises(ValueError, match=problem):
        ui.edit_parameters([(ref_id, "8") for ref_id in _LOADS], together=True)
    assert _state(ui) == before


def test_channels_that_only_share_a_calculated_value_are_edited_together() -> None:
    ui = _loads(_calculation("total", _ALL_LOADS, _ref(5, "t")))
    ui.edit_parameters([(ref_id, "8") for ref_id in _LOADS], together=True)
    assert ui.get_parameter_ref(f"{_SYN}_P-5_R-5") == "32"
