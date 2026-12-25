"""A calculation of a module definition belongs to every module instance: a change of a setting of the
application it reads (the button orientation of an MDT push button) gives each of them its result, also
where a project holds a value of its own for the instance, as ETS stores it."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.state import GlobalState

_APP = "M-00FA_A-0011-01-0000"
_SECOND_ON = f"{_APP}_P-1_R-1"
_ORIENTATION = f"{_APP}_P-2_R-2"
_FIRST, _SECOND = (f"{_APP}_MD-1_M-{n}_MI-1" for n in (1, 2))
_CALCULATED = "P-1_R-1"
_OFFSET = "P-2_R-2"
_SUM = "P-3_R-3"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="17" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-0705" Name="Module calculations"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="SecondOn" ParameterType="{_APP}_PT-N" Text="Second channel" Value="1" />
              <Parameter Id="{_APP}_P-2" Name="Orientation" ParameterType="{_APP}_PT-N" Text="Orientation" Value="0" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" />
              <ParameterRef Id="{_APP}_P-2_R-2" RefId="{_APP}_P-2" />
            </ParameterRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{_APP}_MD-1" Name="Channel">
              <Static>
                <Parameters>
                  <Parameter Id="{_APP}_MD-1_P-1" Name="Calculated" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="0" />
                  <Parameter Id="{_APP}_MD-1_P-2" Name="Offset" ParameterType="{_APP}_PT-N" Text="Offset" Value="10" />
                  <Parameter Id="{_APP}_MD-1_P-3" Name="Sum" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="10" />
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{_APP}_MD-1_P-1_R-1" RefId="{_APP}_MD-1_P-1" />
                  <ParameterRef Id="{_APP}_MD-1_P-2_R-2" RefId="{_APP}_MD-1_P-2" />
                  <ParameterRef Id="{_APP}_MD-1_P-3_R-3" RefId="{_APP}_MD-1_P-3" />
                </ParameterRefs>
                <ParameterCalculations>
                  <ParameterCalculation Id="{_APP}_MD-1_PC-1" Name="Orientation" Language="JavaScript">
                    <RLTransformation>result = 0</RLTransformation>
                    <LRTransformation>result = orientation</LRTransformation>
                    <LParameters><ParameterRefRef RefId="{_APP}_P-2_R-2" AliasName="orientation" /></LParameters>
                    <RParameters><ParameterRefRef RefId="{_APP}_MD-1_P-1_R-1" AliasName="result" /></RParameters>
                  </ParameterCalculation>
                  <ParameterCalculation Id="{_APP}_MD-1_PC-2" Name="Sum" Language="JavaScript">
                    <RLTransformation></RLTransformation>
                    <LRTransformation>sum = calculated + offset</LRTransformation>
                    <LParameters>
                      <ParameterRefRef RefId="{_APP}_MD-1_P-1_R-1" AliasName="calculated" />
                      <ParameterRefRef RefId="{_APP}_MD-1_P-2_R-2" AliasName="offset" />
                    </LParameters>
                    <RParameters><ParameterRefRef RefId="{_APP}_MD-1_P-3_R-3" AliasName="sum" /></RParameters>
                  </ParameterCalculation>
                </ParameterCalculations>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{_APP}_MD-1_PB-1" Text="Channel">
                  <ParameterRefRef RefId="{_APP}_MD-1_P-1_R-1" />
                  <ParameterRefRef RefId="{_APP}_MD-1_P-2_R-2" />
                  <ParameterRefRef RefId="{_APP}_MD-1_P-3_R-3" />
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{_APP}_P-1_R-1" />
                <ParameterRefRef RefId="{_APP}_P-2_R-2" />
              </ParameterBlock>
              <Module Id="{_APP}_MD-1_M-1" RefId="{_APP}_MD-1" Name="A" />
              <choose ParamRefId="{_APP}_P-1_R-1">
                <when test="1"><Module Id="{_APP}_MD-1_M-2" RefId="{_APP}_MD-1" Name="B" /></when>
              </choose>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


def _ui(values: dict[str, str] | None = None) -> DynamicUI:
    app = parse_application_xml(_XML.encode(), "M-00FA")[0]
    ui = DynamicUI(app.program, parameter_values=values)
    ui.ui()
    return ui


def _values(ui: DynamicUI, ref: str, *instances: str) -> list[str | None]:
    return [ui.get_value(f"{instance}_{ref}") for instance in instances]


def _stored_by_ets() -> dict[str, str]:
    """Orientation 1: ETS stores what it calculated at each instance."""
    return {
        _ORIENTATION: "1",
        **{f"{instance}_{_CALCULATED}": "1" for instance in (_FIRST, _SECOND)},
        **{f"{instance}_{_SUM}": "11" for instance in (_FIRST, _SECOND)},
    }


def test_each_instance_with_a_stored_value_takes_the_new_one() -> None:
    ui = _ui(_stored_by_ets())
    changes = ui.edit_parameter(_ORIENTATION, "0")
    assert _values(ui, _CALCULATED, _FIRST, _SECOND) == ["0", "0"]
    assert _values(ui, _SUM, _FIRST, _SECOND) == ["10", "10"]
    # Undone and stored with the edit.
    assert changes[_ORIENTATION] == ("1", "0")
    for instance in (_FIRST, _SECOND):
        assert changes[f"{instance}_{_CALCULATED}"] == ("1", "0")
        assert changes[f"{instance}_{_SUM}"] == ("11", "10")


def test_the_result_is_a_value_of_each_instance() -> None:
    """Where ETS reads it from an exported project."""
    ui = _ui()
    ui.edit_parameter(_ORIENTATION, "1")
    values = ui.explicit_values()
    for instance in (_FIRST, _SECOND):
        assert values[f"{instance}_{_CALCULATED}"] == "1"


def test_a_setting_of_the_instance_counts_in_its_calculation() -> None:
    ui = _ui({f"{_SECOND}_{_OFFSET}": "20", f"{_SECOND}_{_SUM}": "20"})
    ui.edit_parameter(_ORIENTATION, "3")
    assert _values(ui, _SUM, _FIRST, _SECOND) == ["13", "23"]


def test_an_edit_in_one_instance_leaves_the_others() -> None:
    ui = _ui(_stored_by_ets())
    changes = ui.edit_parameter(f"{_FIRST}_{_OFFSET}", "30")
    assert _values(ui, _SUM, _FIRST, _SECOND) == ["31", "11"]
    assert set(changes) == {f"{_FIRST}_{_OFFSET}", f"{_FIRST}_{_SUM}"}


@pytest.mark.parametrize("rebuilt", [False, True])
@pytest.mark.parametrize("stored", [True, False])
def test_an_instance_that_comes_back_has_the_result(
    stored: bool, rebuilt: bool
) -> None:
    """The orientation changed while the second channel was off."""
    ui = _ui(_stored_by_ets() if stored else None)
    old, new = ("1", "0") if stored else ("0", "1")
    assert ui.get_value(f"{_SECOND}_{_CALCULATED}") == old
    # What the project stores: the values it had, changed by each edit.
    project = _stored_by_ets() if stored else {}
    for ref, value in ((_SECOND_ON, "0"), (_ORIENTATION, new)):
        for changed, (_old, now) in ui.edit_parameter(ref, value).items():
            assert now is not None
            project[changed] = now
    if rebuilt:
        ui = _ui(project)
    ui.edit_parameter(_SECOND_ON, "1")
    assert _values(ui, _CALCULATED, _FIRST, _SECOND) == [new, new]


def test_several_edits_give_each_instance_the_result() -> None:
    ui = _ui(_stored_by_ets())
    ui.edit_parameters(
        [(_ORIENTATION, "2"), (f"{_SECOND}_{_OFFSET}", "40")], together=True
    )
    assert _values(ui, _CALCULATED, _FIRST, _SECOND) == ["2", "2"]
    assert _values(ui, _SUM, _FIRST, _SECOND) == ["12", "42"]


def test_calculating_again_gives_each_instance_the_result() -> None:
    ui = _ui({**_stored_by_ets(), _ORIENTATION: "0"})
    ui.recalculate([_ORIENTATION])
    assert _values(ui, _CALCULATED, _FIRST, _SECOND) == ["0", "0"]


def test_a_rejected_edit_leaves_every_instance_as_it_was() -> None:
    ui = _ui({**_stored_by_ets(), f"{_SECOND}_{_OFFSET}": "255"})
    before = ui.explicit_values()
    with pytest.raises(ValueError):
        ui.edit_parameter(_ORIENTATION, "2")
    assert ui.explicit_values() == before


def test_an_instance_whose_result_stays_keeps_it() -> None:
    """Not the result the definition's own settings give."""
    ui = _ui({f"{_SECOND}_{_OFFSET}": "9"})
    changes = ui.edit_parameter(_ORIENTATION, "1")
    assert _values(ui, _SUM, _FIRST, _SECOND) == ["11", "10"]
    # Stored, though it is the value the instance showed: it is one of its own now.
    assert changes[f"{_SECOND}_{_SUM}"] == ("10", "10")
    assert ui.explicit_values()[f"{_SECOND}_{_SUM}"] == "10"


def test_an_instance_that_is_not_there_rejects_no_edit() -> None:
    ui = _ui({_SECOND_ON: "0", f"{_SECOND}_{_OFFSET}": "250"})
    ui.edit_parameter(_ORIENTATION, "10")
    assert _values(ui, _SUM, _FIRST) == ["20"]


def test_an_instance_that_is_not_there_gets_no_value_it_had_none_of() -> None:
    ui = _ui({_SECOND_ON: "0", f"{_SECOND}_{_OFFSET}": "20"})
    changes = ui.edit_parameter(_ORIENTATION, "1")
    assert not any(ref.startswith(_SECOND) for ref in changes)


def test_values_of_an_instance_that_is_not_there_evaluate_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In the middle of a calculation, the tree would be that of half the values."""
    ui = _ui({**_stored_by_ets(), _SECOND_ON: "0"})
    evaluations: list[bool] = []
    build = DynamicUI._build_ui

    def counted(self: DynamicUI, *, capture_active: bool) -> None:
        evaluations.append(capture_active)
        build(self, capture_active=capture_active)

    monkeypatch.setattr(DynamicUI, "_build_ui", counted)
    written: list[str] = []
    changes = ui.carry_value(_ORIENTATION, "2", written.append)
    assert evaluations == []
    assert changes is not None
    assert changes[f"{_SECOND}_{_CALCULATED}"] == ("1", "2")
    assert changes[f"{_SECOND}_{_SUM}"] == ("11", "12")


@pytest.mark.parametrize("submodule_first", [True, False])
def test_a_value_of_a_submodule_instance_set_aside_is_found_in_it(
    submodule_first: bool,
) -> None:
    """A project stores it beside the instance it is in, whose id starts its own."""
    ref = f"{_FIRST}_SM-1_M-1_MI-1-1-1_SM-1_{_CALCULATED}"
    state = GlobalState.from_project(
        parameter_values={ref: "7", f"{_FIRST}_{_CALCULATED}": "1"}, app_id=_APP
    )
    # No evaluation has reached them; they are set aside in any order.
    state.trim_to_active()
    aside = state._dormant_children  # pyright: ignore[reportPrivateUsage]
    for key in sorted(aside, key=len, reverse=submodule_first):
        aside[key] = aside.pop(key)
    found = state.scope_set_aside(ref)
    assert found is not None
    assert found[0].explicit_value(found[1]) == "7"


def _with_submodules() -> str:
    """The channels with a submodule each, which calculates a setting from the channel's
    offset."""
    sub = f"{_APP}_MD-1_SM-1"
    xml = _XML.replace(
        f"""              </Static>
              <Dynamic>
                <ParameterBlock Id="{_APP}_MD-1_PB-1" """,
        f"""              </Static>
              <SubModuleDefs>
                <ModuleDef Id="{sub}" Name="Extra">
                  <Static>
                    <Parameters>
                      <Parameter Id="{sub}_P-1" Name="Extra" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="10" />
                    </Parameters>
                    <ParameterRefs><ParameterRef Id="{sub}_P-1_R-1" RefId="{sub}_P-1" /></ParameterRefs>
                    <ParameterCalculations>
                      <ParameterCalculation Id="{sub}_PC-1" Name="Extra" Language="JavaScript">
                        <LRTransformation>extra = offset</LRTransformation>
                        <LParameters><ParameterRefRef RefId="{_APP}_MD-1_P-2_R-2" AliasName="offset" /></LParameters>
                        <RParameters><ParameterRefRef RefId="{sub}_P-1_R-1" AliasName="extra" /></RParameters>
                      </ParameterCalculation>
                    </ParameterCalculations>
                  </Static>
                  <Dynamic>
                    <ParameterBlock Id="{sub}_PB-1" Text="Extra"><ParameterRefRef RefId="{sub}_P-1_R-1" /></ParameterBlock>
                  </Dynamic>
                </ModuleDef>
              </SubModuleDefs>
              <Dynamic>
                <Module Id="{sub}_M-1" RefId="{sub}" Name="Extra" />
                <ParameterBlock Id="{_APP}_MD-1_PB-1" """,
    )
    assert xml != _XML
    return xml


def test_a_submodule_takes_the_result_of_its_own_module_only() -> None:
    app = parse_application_xml(_with_submodules().encode(), "M-00FA")[0]
    ui = DynamicUI(app.program)
    ui.ui()
    extra = sorted(ref for ref in ui.active_parameter_ref_ids() if "_SM-1_P-1" in ref)
    assert [ref.partition("_SM-1")[0] for ref in extra] == [_FIRST, _SECOND]
    ui.edit_parameter(f"{_FIRST}_{_OFFSET}", "30")
    assert [ui.get_value(ref) for ref in extra] == ["30", "10"]
