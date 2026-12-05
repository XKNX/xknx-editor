"""Reading a device back: a stored value no settings give back is told for the settings the
search returns, not for the settings it tried on the way (a mode it did not keep, which shows a
stored value the memory holds nothing of)."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.parser_v2 import calculation
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters

_APP = "M-00FA_A-00F6-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_MODE = f"{_APP}_P-1_R-1"
_LEVEL = f"{_APP}_P-2_R-2"
_LEVEL_VALUE = f"{_APP}_P-3_R-3"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="246" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Tried mode"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="1"><Data>AA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-Mode" Name="Mode">
            <TypeRestriction Base="Value" SizeInBit="8">
              <Enumeration Text="Level" Value="0" Id="{_APP}_PT-Mode_EN-0" />
              <Enumeration Text="Switch" Value="1" Id="{_APP}_PT-Mode_EN-1" />
            </TypeRestriction>
          </ParameterType>
          <ParameterType Id="{_APP}_PT-Level" Name="Level">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="1" maxInclusive="20" />
          </ParameterType>
          <ParameterType Id="{_APP}_PT-Byte" Name="Byte">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
          </ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-Mode" Text="Mode" Value="0" />
          <Parameter Id="{_APP}_P-2" Name="Level" ParameterType="{_APP}_PT-Level" Text="Level" Value="2" />
          <Parameter Id="{_APP}_P-3" Name="LevelValue" ParameterType="{_APP}_PT-Byte" Text="" Access="None" Value="25">
            <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_MODE}" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_LEVEL}" RefId="{_APP}_P-2" />
          <ParameterRef Id="{_LEVEL_VALUE}" RefId="{_APP}_P-3" />
        </ParameterRefs>
        <ParameterCalculations>
          <!-- No level gives a stored value below 15. -->
          <ParameterCalculation Id="{_APP}_PC-1" Name="Level" Language="JavaScript">
            <RLTransformation>level = (value - 5) / 10;</RLTransformation>
            <LRTransformation>value = level * 10 + 5;</LRTransformation>
            <LParameters><ParameterRefRef RefId="{_LEVEL}" AliasName="level" /></LParameters>
            <RParameters><ParameterRefRef RefId="{_LEVEL_VALUE}" AliasName="value" /></RParameters>
          </ParameterCalculation>
        </ParameterCalculations>
        <ComObjectTable>
          <ComObject Id="{_APP}_O-1" Name="Switch" Text="Switch" Number="1" FunctionText=""
              ObjectSize="1 Bit" ReadFlag="Enabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
              TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" />
        </ComObjectTable>
        <ComObjectRefs>
          <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
        </ComObjectRefs>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <ParameterRefRef RefId="{_MODE}" />
            <choose ParamRefId="{_MODE}">
              <when test="0">
                <ParameterRefRef RefId="{_LEVEL}" />
                <ParameterRefRef RefId="{_LEVEL_VALUE}" />
              </when>
              <when test="1"><ComObjectRefRef RefId="{_APP}_O-1_R-1" /></when>
            </choose>
          </ParameterBlock>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


@pytest.fixture
def application(monkeypatch: pytest.MonkeyPatch) -> Application:
    monkeypatch.setattr(calculation, "_failures_logged", set())
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def test_a_tried_mode_is_not_reported(
    application: Application, caplog: pytest.LogCaptureFixture
) -> None:
    # The switch mode: the level is not downloaded, the memory holds 0 where it would be.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        result = recover_parameters(
            application,
            {_SEGMENT: b"\x00"},
            linked_objects={1},
            object_sizes={1: "1 Bit"},
            effort=RecoveryEffort.FAST,
        )
    assert result.values.get(_MODE) == "1"
    assert result.complete
    assert caplog.records == []


def test_the_returned_settings_are_reported(
    application: Application, caplog: pytest.LogCaptureFixture
) -> None:
    # The level mode, with a stored value no level gives back.
    with caplog.at_level("WARNING", logger=calculation.__name__):
        result = recover_parameters(
            application, {_SEGMENT: b"\x07"}, effort=RecoveryEffort.FAST
        )
    assert result.values.get(_MODE, "0") == "0"
    assert [r.getMessage() for r in caplog.records] == [
        f"parameter calculation {_APP}_PC-1 gives no settings for the stored values "
        f"{_LEVEL_VALUE}=7"
    ]


def test_a_stored_value_a_setting_gives_back_is_found(
    application: Application, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger=calculation.__name__):
        result = recover_parameters(
            application, {_SEGMENT: b"\x41"}, effort=RecoveryEffort.FAST
        )
    assert result.values.get(_LEVEL) == "6"
    assert result.complete
    assert caplog.records == []
