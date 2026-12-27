"""An allocator of the application gives every module of the device a place of its own, also the
modules placed inside the instances of another module; one of a module definition starts anew in
each of its instances."""

from __future__ import annotations

import copy

import pytest

from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.context import EvalContext, Explorer
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.state import ParameterState

_APP = "M-00FA_A-00F6-01-0000"
_ROOMS = f"{_APP}_P-1_R-1"
_EXTRA = f"{_APP}_P-2_R-2"
_MD = f"{_APP}_MD-1"
_SM = f"{_MD}_SM-1"
_SEGMENT = f"{_APP}_AS-0000"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="246" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Shared allocator"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="32" /></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Rooms" ParameterType="{_APP}_PT-B" Text="Rooms" Value="2" />
          <Parameter Id="{_APP}_P-2" Name="Extra" ParameterType="{_APP}_PT-B" Text="Extra" Value="0" />
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_ROOMS}" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_EXTRA}" RefId="{_APP}_P-2" />
        </ParameterRefs>
        <Allocators><Allocator Id="{_APP}_L-1" Name="Address" Start="4" maxInclusive="17" /></Allocators>
      </Static>
      <ModuleDefs>
        <ModuleDef Id="{_MD}" Name="Room">
          <SubModuleDefs>
            <ModuleDef Id="{_SM}" Name="Display">
              <Arguments>
                <Argument Id="{_SM}_A-1" Name="Offset" Allocates="2" />
                <Argument Id="{_SM}_A-2" Name="Number" Allocates="1" />
              </Arguments>
              <Static>
                <Parameters>
                  <Parameter Id="{_SM}_P-1" Name="Value" ParameterType="{_APP}_PT-B" Text="Value" Value="7">
                    <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" BaseOffset="{_SM}_A-1" />
                  </Parameter>
                </Parameters>
                <ParameterRefs><ParameterRef Id="{_SM}_P-1_R-1" RefId="{_SM}_P-1" /></ParameterRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{_SM}_PB-1" Text="Display"><ParameterRefRef RefId="{_SM}_P-1_R-1" /></ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </SubModuleDefs>
          <Static>
            <Allocators><Allocator Id="{_MD}_L-1" Name="Number" Start="1" maxInclusive="9" /></Allocators>
          </Static>
          <Dynamic>
            <Module Id="{_SM}_M-1" RefId="{_SM}">
              <NumericArg RefId="{_SM}_A-1" AllocatorRefId="{_APP}_L-1" />
              <NumericArg RefId="{_SM}_A-2" AllocatorRefId="{_MD}_L-1" />
            </Module>
            <choose ParamRefId="{_EXTRA}">
              <when test="1"><Module Id="{_SM}_M-2" RefId="{_SM}">
                <NumericArg RefId="{_SM}_A-1" AllocatorRefId="{_APP}_L-1" />
                <NumericArg RefId="{_SM}_A-2" AllocatorRefId="{_MD}_L-1" />
              </Module></when>
              <when test="2"><Module Id="{_SM}_M-3" RefId="{_SM}">
                <NumericArg RefId="{_SM}_A-1" AllocatorRefId="{_APP}_L-1" />
                <NumericArg RefId="{_SM}_A-2" AllocatorRefId="{_MD}_L-1" />
              </Module></when>
            </choose>
          </Dynamic>
        </ModuleDef>
      </ModuleDefs>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <ParameterRefRef RefId="{_ROOMS}" />
            <ParameterRefRef RefId="{_EXTRA}" />
          </ParameterBlock>
        </ChannelIndependentBlock>
        <Repeat Id="{_APP}_X-1" Name="" ParameterRefId="{_ROOMS}"><Module Id="{_MD}_M-1" RefId="{_MD}" /></Repeat>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


def _ui() -> DynamicUI:
    ui = parse_application_xml(_XML.encode(), "M-00FA")[0].dynamic_ui()
    assert ui is not None
    return ui


def _places(ui: DynamicUI) -> dict[str, tuple[int | None, int | None]]:
    ui.ui()
    return _places_of(ui._state)  # pyright: ignore[reportPrivateUsage]


def _places_of(state: ParameterState) -> dict[str, tuple[int | None, int | None]]:
    """The offset and the number of each display."""
    found: dict[str, tuple[int | None, int | None]] = {}
    for instance_id, _definition, arguments in state.module_instances():
        offset = arguments.get("MD-1_SM-1_A-1")
        number = arguments.get("MD-1_SM-1_A-2")
        if isinstance(offset, ModuleNumericArg) and isinstance(
            number, ModuleNumericArg
        ):
            found[instance_id.removeprefix(f"{_MD}_")] = (offset.value, number.value)
    return found


def test_the_displays_of_two_rooms_have_places_of_their_own() -> None:
    assert _places(_ui()) == {
        "M-1_MI-1_SM-1_M-1_MI-1-1": (4, 1),
        "M-1_MI-2_SM-1_M-1_MI-2-1": (6, 1),
    }


@pytest.mark.parametrize("extra", ["1", "2"])
def test_a_further_display_of_one_room_moves_those_of_the_next(extra: str) -> None:
    ui = _ui()
    ui.edit_parameter(_EXTRA, extra)
    assert list(_places(ui).values()) == [(4, 1), (6, 2), (8, 1), (10, 2)]
    ui.edit_parameter(_EXTRA, "0")
    assert list(_places(ui).values()) == [(4, 1), (6, 1)]


def test_the_allocator_ends_for_all_rooms_together() -> None:
    ui = _ui()
    ui.edit_parameter(_ROOMS, "7")
    assert [offset for offset, _number in _places(ui).values()] == list(range(4, 18, 2))
    with pytest.raises(ValueError):
        ui.edit_parameter(_ROOMS, "8")
    assert len(_places(ui)) == 7


def test_an_explore_pass_puts_what_replaces_one_another_at_one_place() -> None:
    """Only one of the branches is ever taken: the display of either follows the first one, and
    the next room starts behind them."""
    ui = _ui()
    ui.ui()
    state = copy.deepcopy(ui._state)  # pyright: ignore[reportPrivateUsage]
    state.reset_alloc_positions()
    ui._tree.eval(  # pyright: ignore[reportPrivateUsage]
        EvalContext(
            state,
            idx=ui._idx,  # pyright: ignore[reportPrivateUsage]
            union_suppress=False,
            explore=Explorer(),
        )
    )
    assert list(_places_of(state).values()) == [
        (4, 1),
        (6, 2),
        (6, 2),
        (8, 1),
        (10, 2),
        (10, 2),
    ]
