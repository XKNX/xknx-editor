from __future__ import annotations

_APP = "M-00FA_A-0005-01-0000"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="5" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Comes back"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="8"><Data>AAAAAAAAAAA=</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-B" Name="B">
                <TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1" UIHint="CheckBox" />
              </ParameterType>
              <ParameterType Id="{_APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="On" ParameterType="{_APP}_PT-B" Text="Channel on" Value="1">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="7" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" />
            </ParameterRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{_APP}_MD-1" Name="Channel">
              <Static>
                <Parameters>
                  <Parameter Id="{_APP}_MD-1_P-1" Name="Mode" ParameterType="{_APP}_PT-N" Text="Mode" Value="0">
                    <Memory CodeSegment="{_APP}_AS-0000" Offset="1" BitOffset="0" />
                  </Parameter>
                  <Parameter Id="{_APP}_MD-1_P-3" Name="Fast" ParameterType="{_APP}_PT-N" Text="Fast setting" Value="0">
                    <Memory CodeSegment="{_APP}_AS-0000" Offset="2" BitOffset="0" />
                  </Parameter>
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{_APP}_MD-1_P-1_R-1" RefId="{_APP}_MD-1_P-1" />
                  <ParameterRef Id="{_APP}_MD-1_P-3_R-3" RefId="{_APP}_MD-1_P-3" />
                </ParameterRefs>
              </Static>
              <SubModuleDefs>
                <ModuleDef Id="{_APP}_MD-1_SM-1" Name="Extra">
                  <Static>
                    <Parameters>
                      <Parameter Id="{_APP}_MD-1_SM-1_P-2" Name="SubMode" ParameterType="{_APP}_PT-N" Text="Sub mode" Value="0">
                        <Memory CodeSegment="{_APP}_AS-0000" Offset="3" BitOffset="0" />
                      </Parameter>
                    </Parameters>
                    <ParameterRefs>
                      <ParameterRef Id="{_APP}_MD-1_SM-1_P-2_R-2" RefId="{_APP}_MD-1_SM-1_P-2" />
                    </ParameterRefs>
                  </Static>
                  <Dynamic>
                    <ParameterBlock Id="{_APP}_MD-1_SM-1_PB-1" Text="Extra">
                      <ParameterRefRef RefId="{_APP}_MD-1_SM-1_P-2_R-2" />
                    </ParameterBlock>
                  </Dynamic>
                </ModuleDef>
              </SubModuleDefs>
              <Dynamic>
                <ParameterBlock Id="{_APP}_MD-1_PB-1" Text="Channel">
                  <ParameterRefRef RefId="{_APP}_MD-1_P-1_R-1" />
                  <choose ParamRefId="{_APP}_MD-1_P-1_R-1">
                    <when test="4"><ParameterRefRef RefId="{_APP}_MD-1_P-3_R-3" /></when>
                  </choose>
                </ParameterBlock>
                <Module Id="{_APP}_MD-1_SM-1_M-1" RefId="{_APP}_MD-1_SM-1" Name="Extra" />
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{_APP}_P-1_R-1" />
              </ParameterBlock>
              <choose ParamRefId="{_APP}_P-1_R-1">
                <when test="1">
                  <Module Id="{_APP}_MD-1_M-1" RefId="{_APP}_MD-1" Name="A" />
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
