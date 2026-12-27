from __future__ import annotations

_APP = "M-00FA_A-00F7-01-0000"
_MD = f"{_APP}_MD-1"
_SEGMENT = f"{_APP}_AS-0000"
_GENERAL = f"{_APP}_P-1_R-1"


def _kind(instance: int) -> str:
    return f"{_MD}_M-{instance}_MI-1_P-1_R-1"


def _low(instance: int) -> str:
    return f"{_MD}_M-{instance}_MI-1_UP-2_R-2"


def _high(instance: int) -> str:
    return f"{_MD}_M-{instance}_MI-1_UP-3_R-3"


def _module(instance: int) -> str:
    return (
        f'<Module Id="{_MD}_M-{instance}" RefId="{_MD}" Name="Channel {instance}">'
        f'<NumericArg RefId="{_MD}_A-1" Value="{2 * (instance - 1)}" /></Module>'
    )


_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="247" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Channels with a kind"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="9"><Data>AAAAAAAAAAAA</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-Kind" Name="Kind">
            <TypeRestriction Base="Value" SizeInBit="8">
              <Enumeration Text="Low" Value="0" Id="{_APP}_PT-Kind_EN-0" />
              <Enumeration Text="High" Value="1" Id="{_APP}_PT-Kind_EN-1" />
            </TypeRestriction>
          </ParameterType>
          <ParameterType Id="{_APP}_PT-Low" Name="Low"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" /></ParameterType>
          <ParameterType Id="{_APP}_PT-High" Name="High"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="10" maxInclusive="99" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="General" ParameterType="{_APP}_PT-Low" Text="General" Value="0">
            <Memory CodeSegment="{_SEGMENT}" Offset="8" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs><ParameterRef Id="{_GENERAL}" RefId="{_APP}_P-1" /></ParameterRefs>
      </Static>
      <ModuleDefs>
        <ModuleDef Id="{_MD}" Name="Channel">
          <Arguments><Argument Id="{_MD}_A-1" Name="Offset" /></Arguments>
          <Static>
            <Parameters>
              <Parameter Id="{_MD}_P-1" Name="Kind" ParameterType="{_APP}_PT-Kind" Text="Kind" Value="0" />
              <Parameter Id="{_MD}_P-4" Name="Delay" ParameterType="{_APP}_PT-Low" Text="Delay" Value="0">
                <Memory CodeSegment="{_SEGMENT}" Offset="1" BitOffset="0" BaseOffset="{_MD}_A-1" />
              </Parameter>
              <Union SizeInBit="8">
                <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" BaseOffset="{_MD}_A-1" />
                <Parameter Id="{_MD}_UP-2" Name="Low" ParameterType="{_APP}_PT-Low" Offset="0" BitOffset="0" Text="Low" Value="0" DefaultUnionParameter="true" />
                <Parameter Id="{_MD}_UP-3" Name="High" ParameterType="{_APP}_PT-High" Offset="0" BitOffset="0" Text="High" Value="10" />
              </Union>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_MD}_P-1_R-1" RefId="{_MD}_P-1" />
              <ParameterRef Id="{_MD}_UP-2_R-2" RefId="{_MD}_UP-2" />
              <ParameterRef Id="{_MD}_UP-3_R-3" RefId="{_MD}_UP-3" />
              <ParameterRef Id="{_MD}_P-4_R-4" RefId="{_MD}_P-4" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ParameterBlock Id="{_MD}_PB-1" Text="Channel">
              <ParameterRefRef RefId="{_MD}_P-1_R-1" />
              <ParameterRefRef RefId="{_MD}_P-4_R-4" />
              <choose ParamRefId="{_MD}_P-1_R-1">
                <when test="0"><ParameterRefRef RefId="{_MD}_UP-2_R-2" /></when>
                <when test="1"><ParameterRefRef RefId="{_MD}_UP-3_R-3" /></when>
              </choose>
            </ParameterBlock>
          </Dynamic>
        </ModuleDef>
      </ModuleDefs>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General"><ParameterRefRef RefId="{_GENERAL}" /></ParameterBlock>
        </ChannelIndependentBlock>
        {_module(1)}{_module(2)}{_module(3)}{_module(4)}
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""

_SEGMENTS = {_SEGMENT: bytes([42, 1, 42, 2, 42, 3, 5, 4, 1])}
