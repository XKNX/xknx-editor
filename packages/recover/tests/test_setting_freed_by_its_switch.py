"""A setting a hidden ref with a fixed value writes over is read from the memory again once
another value of the switch no longer shows that ref.

A converted push button (Busch-Jaeger 6324) stores a rocker's operating mode in one byte through a
shown ref, and its switch shows, for some of its values, a hidden ref of the same parameter
with a fixed value written after it ("no function": 0). The search starts with the switch at
such a value, so the shown ref is guessed (the memory holds the fixed value, not its own).
Trying another value of the switch that shows no hidden ref has to read the shown ref from the
memory: kept at its guess, the trial wrote the guess and never fitted the device.
"""

from __future__ import annotations

import xknxeditor.recover.parameters as parameters
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters

_APP = "M-00FA_A-0006-01-0000"
_MODE = f"{_APP}_P-1_R-1"
_SWITCH = f"{_APP}_P-2_R-2"
_SEGMENT = f"{_APP}_AS-0000"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="6" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Freed setting"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="2"><Data>AAA=</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-Mode" Name="Mode">
                <TypeRestriction Base="Value" SizeInBit="8">
                  <Enumeration Text="no function" Value="0" Id="{_APP}_PT-Mode_EN-0" />
                  <Enumeration Text="no function" Value="90" Id="{_APP}_PT-Mode_EN-90" />
                  <Enumeration Text="dimming" Value="4" Id="{_APP}_PT-Mode_EN-4" />
                  <Enumeration Text="switching" Value="78" Id="{_APP}_PT-Mode_EN-78" />
                </TypeRestriction>
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-Mode" Text="Mode" Value="78">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
              <Parameter Id="{_APP}_P-2" Name="Switch" ParameterType="{_APP}_PT-Mode" Text="Switch" Value="0" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_MODE}" RefId="{_APP}_P-1" Tag="1" />
              <ParameterRef Id="{_SWITCH}" RefId="{_APP}_P-2" Tag="2" />
              <ParameterRef Id="{_APP}_P-1_R-11" RefId="{_APP}_P-1" Tag="11" Access="None" Value="0" />
              <ParameterRef Id="{_APP}_P-1_R-12" RefId="{_APP}_P-1" Tag="12" Access="None" Value="4" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="Rocker">
                <ParameterRefRef RefId="{_MODE}" />
                <ParameterRefRef RefId="{_SWITCH}" />
                <choose ParamRefId="{_SWITCH}">
                  <when test="0"><ParameterRefRef RefId="{_APP}_P-1_R-11" /></when>
                  <when test="4"><ParameterRefRef RefId="{_APP}_P-1_R-12" /></when>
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


def _application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def test_a_switch_value_without_the_hidden_ref_reads_the_setting_from_memory() -> None:
    """The device holds 90 ("no function" of the switch's second spelling): only the switch
    at a value without a hidden ref, with the shown setting read from the memory, fits."""
    result = recover_parameters(
        _application(),
        {_SEGMENT: bytes([90, 0])},
        effort=RecoveryEffort.MEDIUM,
    )

    assert result.complete
    assert result.values[_MODE] == "90"
    assert result.values[_SWITCH] not in {"0", "4"}


def test_a_trial_of_the_switch_reads_the_setting_it_no_longer_hides() -> None:
    """From the result with the switch at "no function" (its hidden ref writes 0 over the
    shown setting, which is guessed then), the trial of a switch value without a hidden ref
    reads the shown setting from the memory instead of keeping its guess."""
    stuck = parameters.RecoveredParameters(
        {_MODE: "0", _SWITCH: "0"}, [], differing_bytes=1
    )

    recovered = parameters._refine_pairs(
        _application(), {_SEGMENT: bytes([90, 0])}, {}, None, set(), {}, stuck, 1
    )

    assert recovered.complete
    assert recovered.values[_MODE] == "90"
    assert recovered.values[_SWITCH] not in {"0", "4"}
