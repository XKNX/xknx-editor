"""A setting marked LegacyPatchAlways behind a switch that hides it: a download writes its value
all the same, so the device holds it, and reading the device back gives it again (a result
without it would write other bytes)."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters
from xknxeditor.recover.recover import seed_dynamic_ui

_APP = "M-00FA_A-0C03-01-0000"
_SWITCH = f"{_APP}_P-1_R-1"
_MINUTES = f"{_APP}_P-2_R-2"
_PLAIN = f"{_APP}_P-3_R-3"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="195" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Hidden patched setting"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="3"><Data>AAAA</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-Mode" Name="Mode">
                <TypeRestriction Base="Value" SizeInBit="8">
                  <Enumeration Text="Fixed time" Value="0" Id="{_APP}_PT-Mode_EN-0" />
                  <Enumeration Text="Astro" Value="1" Id="{_APP}_PT-Mode_EN-1" />
                </TypeRestriction>
              </ParameterType>
              <ParameterType Id="{_APP}_PT-Minutes" Name="Minutes">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="59" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-Mode" Text="Mode" Value="0">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
              <Parameter Id="{_APP}_P-2" Name="Minutes" ParameterType="{_APP}_PT-Minutes" Text="Minutes" Value="0" LegacyPatchAlways="1">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="1" BitOffset="0" />
              </Parameter>
              <Parameter Id="{_APP}_P-3" Name="Offset" ParameterType="{_APP}_PT-Minutes" Text="Offset" Value="0">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="2" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_SWITCH}" RefId="{_APP}_P-1" />
              <ParameterRef Id="{_MINUTES}" RefId="{_APP}_P-2" />
              <ParameterRef Id="{_PLAIN}" RefId="{_APP}_P-3" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="Times">
                <ParameterRefRef RefId="{_SWITCH}" />
                <choose ParamRefId="{_SWITCH}">
                  <when test="0">
                    <ParameterRefRef RefId="{_MINUTES}" />
                    <ParameterRefRef RefId="{_PLAIN}" />
                  </when>
                </choose>
              </ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _hidden_segments(application: Application) -> dict[str, bytes]:
    """The memory after a download of minutes 59 and offset 7 set, then hidden by the switch."""
    ui = application.dynamic_ui()
    assert ui is not None
    ui.edit_parameter(_MINUTES, "59")
    ui.edit_parameter(_PLAIN, "7")
    ui.edit_parameter(_SWITCH, "1")
    segments = ui.encode_to_memory()
    # The patched setting is written though hidden; the plain one is not.
    assert next(iter(segments.values())) == bytes([1, 59, 0])
    return segments


@pytest.mark.parametrize("effort", [RecoveryEffort.FAST, RecoveryEffort.MEDIUM])
def test_a_hidden_patched_setting_reads_back(
    application: Application, effort: RecoveryEffort
) -> None:
    recovered = recover_parameters(
        application, _hidden_segments(application), effort=effort
    )
    assert recovered.complete
    assert recovered.differing_bytes == 0
    assert recovered.values[_SWITCH] == "1"
    assert recovered.values[_MINUTES] == "59"
    # A hidden setting a download does not write is not read.
    assert _PLAIN not in recovered.values
    seeded = seed_dynamic_ui(application, recovered.values)
    assert seeded is not None
    assert seeded.encode_to_memory() == _hidden_segments(application)


def test_decoding_reads_a_hidden_patched_setting(application: Application) -> None:
    seeded = seed_dynamic_ui(application, {_SWITCH: "1"})
    assert seeded is not None
    segments = _hidden_segments(application)
    parameter = f"{_APP}_P-2"
    assert seeded.decode_stored_parameters(segments, {})[parameter] == "59"
    assert seeded.decode_memory_values(segments, {parameter}) == {parameter: "59"}
    # The plain hidden setting is decoded by neither.
    assert f"{_APP}_P-3" not in seeded.decode_stored_parameters(segments, {})
    assert seeded.decode_memory_values(segments, {f"{_APP}_P-3"}) == {}
