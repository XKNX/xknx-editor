from __future__ import annotations

APP = "M-00FA_A-0006-01-0000"
ON = f"{APP}_P-1_R-1"
INSTANCE = f"{APP}_MD-1_M-1_MI-1"
SWITCH = f"{INSTANCE}_O-1_R-1"

_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
    'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{APP}" ApplicationNumber="6" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Module objects"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{APP}_AS-0000" Address="0" Size="8"><Data>AAAAAAAAAAA=</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{APP}_PT-B" Name="B">
                <TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1" UIHint="CheckBox" />
              </ParameterType>
              <ParameterType Id="{APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{APP}_P-1" Name="On" ParameterType="{APP}_PT-B" Text="Channel on" Value="1">
                <Memory CodeSegment="{APP}_AS-0000" Offset="0" BitOffset="7" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{APP}_P-1_R-1" RefId="{APP}_P-1" />
            </ParameterRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{APP}_MD-1" Name="Channel">
              <Static>
                <Parameters>
                  <Parameter Id="{APP}_MD-1_P-1" Name="Mode" ParameterType="{APP}_PT-N" Text="Mode" Value="0">
                    <Memory CodeSegment="{APP}_AS-0000" Offset="1" BitOffset="0" />
                  </Parameter>
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{APP}_MD-1_P-1_R-1" RefId="{APP}_MD-1_P-1" />
                </ParameterRefs>
                <ComObjects>
                  <ComObject Id="{APP}_MD-1_O-1" Name="Switch" Text="Switch" Number="1" FunctionText="Switch" ObjectSize="1 Bit" {_FLAGS} />
                  <ComObject Id="{APP}_MD-1_O-2" Name="Dim" Text="Dim" Number="2" FunctionText="Dim" ObjectSize="4 Bit" {_FLAGS} />
                </ComObjects>
                <ComObjectRefs>
                  <ComObjectRef Id="{APP}_MD-1_O-1_R-1" RefId="{APP}_MD-1_O-1" />
                  <ComObjectRef Id="{APP}_MD-1_O-2_R-2" RefId="{APP}_MD-1_O-2" />
                </ComObjectRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{APP}_MD-1_PB-1" Text="Channel">
                  <ParameterRefRef RefId="{APP}_MD-1_P-1_R-1" />
                  <choose ParamRefId="{APP}_MD-1_P-1_R-1">
                    <when test="0"><ComObjectRefRef RefId="{APP}_MD-1_O-1_R-1" /></when>
                    <when test="4"><ComObjectRefRef RefId="{APP}_MD-1_O-2_R-2" /></when>
                  </choose>
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{APP}_P-1_R-1" />
              </ParameterBlock>
              <choose ParamRefId="{APP}_P-1_R-1">
                <when test="1">
                  <Module Id="{APP}_MD-1_M-1" RefId="{APP}_MD-1" Name="A" />
                </when>
              </choose>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""
