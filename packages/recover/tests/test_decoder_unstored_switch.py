"""A decoder for an application's own layout tells what the device stores. A switch the device
keeps no copy of is taken from the group objects it links, as in the search without a decoder."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import pytest

from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.encode import TypedPropertyKey
from xknxeditor.recover.parameters import RecoveredParameters, recover_parameters

_APP = "M-00FA_A-00F7-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_STORED = f"{_APP}_P-1_R-1"
_SWITCH = f"{_APP}_P-2_R-2"
_NAME = f"{_APP}_P-3_R-3"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="247" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Unstored switch"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="1"><Data>AA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" /></ParameterType>
          <ParameterType Id="{_APP}_PT-S" Name="S"><TypeRestriction Base="Value" SizeInBit="1">
            <Enumeration Text="No" Value="0" Id="{_APP}_PT-S_EN-0" />
            <Enumeration Text="Yes" Value="1" Id="{_APP}_PT-S_EN-1" />
          </TypeRestriction></ParameterType>
          <ParameterType Id="{_APP}_PT-T" Name="T"><TypeText SizeInBit="80" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Stored" ParameterType="{_APP}_PT-B" Text="Stored" Value="0">
            <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="Switch" ParameterType="{_APP}_PT-S" Text="Send Status" Value="0" />
          <Parameter Id="{_APP}_P-3" Name="Name" ParameterType="{_APP}_PT-T" Text="Name" Value="Lamp" />
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_STORED}" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_SWITCH}" RefId="{_APP}_P-2" />
          <ParameterRef Id="{_NAME}" RefId="{_APP}_P-3" />
        </ParameterRefs>
        <ComObjectTable>
          <ComObject Id="{_APP}_O-1" Name="Switching" Text="Switching" Number="1" FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />
          <ComObject Id="{_APP}_O-5" Name="Status" Text="Status" Number="5" FunctionText="" ObjectSize="1 Bit" ReadFlag="Enabled" WriteFlag="Disabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />
        </ComObjectTable>
        <ComObjectRefs>
          <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
          <ComObjectRef Id="{_APP}_O-5_R-5" RefId="{_APP}_O-5" />
        </ComObjectRefs>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <ParameterRefRef RefId="{_STORED}" />
            <ParameterRefRef RefId="{_SWITCH}" />
            <ParameterRefRef RefId="{_NAME}" />
            <ComObjectRefRef RefId="{_APP}_O-1_R-1" />
            <choose ParamRefId="{_SWITCH}"><when test="1"><ComObjectRefRef RefId="{_APP}_O-5_R-5" /></when></choose>
          </ParameterBlock>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


def _decode(
    application: Application,
    segments: Mapping[str, bytes],
    properties: Mapping[TypedPropertyKey, bytes],
    encoding: str | None,
    cancel: Callable[[], bool] | None,
) -> RecoveredParameters:
    return RecoveredParameters(
        {_STORED: str(segments[_SEGMENT][0])}, [f"{_APP}_P-2", f"{_APP}_P-3"]
    )


def _recover(linked: set[int]) -> RecoveredParameters:
    app = parse_application_xml(_XML.encode(), "M-00FA")[0]
    return recover_parameters(
        app, {_SEGMENT: b"\x07"}, linked_objects=linked, parameter_decoder=_decode
    )


def test_a_linked_object_switches_on_the_setting_that_shows_it() -> None:
    result = _recover({1, 5})
    assert result.values == {_STORED: "7", _SWITCH: "1"}
    assert result.complete
    # The name is stored nowhere: nothing tells it.
    assert result.unknown == [f"{_APP}_P-3"]


@pytest.mark.parametrize(
    ("linked", "missing"), [({1}, 0), ({1, 9}, 1)], ids=["all shown", "shown by none"]
)
def test_what_no_linked_object_tells_stays_unknown(
    linked: set[int], missing: int
) -> None:
    result = _recover(linked)
    assert result.values == {_STORED: "7"}
    assert result.unknown == [f"{_APP}_P-2", f"{_APP}_P-3"]
    assert result.differing_objects == missing


def test_a_link_cannot_select_a_switch_that_changes_the_decoded_byte() -> None:
    xml = _XML.replace(
        '<when test="1">',
        f'<when test="1"><Assign TargetParamRefRef="{_STORED}" Value="9" />',
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    result = recover_parameters(
        app, {_SEGMENT: b"\x07"}, linked_objects={1, 5}, parameter_decoder=_decode
    )
    assert result.values == {_STORED: "7"}
    assert f"{_APP}_P-2" in result.unknown
    assert result.differing_objects == 1


def test_a_decoder_without_a_dynamic_section_cannot_verify_the_image() -> None:
    xml = (
        _XML[: _XML.index("<Dynamic>")]
        + _XML[_XML.index("</Dynamic>") + len("</Dynamic>") :]
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    result = recover_parameters(app, {_SEGMENT: b"\x07"}, parameter_decoder=_decode)
    assert result.values == {_STORED: "7"}
    assert not result.complete
