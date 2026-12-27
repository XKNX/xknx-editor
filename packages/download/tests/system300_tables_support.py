"""Applications of System 300 devices whose group tables are properties, or lie in memory."""

from __future__ import annotations

_APP = "M-00FD_A-4301-10-0000"
_MASK = "MV-0300-01000001000000000000"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FD">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="17153" ApplicationVersion="16"
            ProgramType="ApplicationProgram" MaskVersion="{_MASK}" Name="System 300"
            LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-DPT" Name="DPT">
                <TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Object 1 type" ParameterType="{_APP}_PT-DPT" Text="Type" Access="None" Value="65537">
                <Property ObjectType="9" PropertyId="51" Offset="2" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" />
            </ParameterRefs>
            <ComObjectTable>
              <ComObject Id="{_APP}_O-1" Name="Switch" Text="Switch" Number="1" FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Enabled" DatapointType="DPST-1-1" />
              <ComObject Id="{_APP}_O-3" Name="Status" Text="Status" Number="3" FunctionText="Status" ObjectSize="1 Bit" ReadFlag="Enabled" WriteFlag="Disabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" />
            </ComObjectTable>
            <ComObjectRefs>
              <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
              <ComObjectRef Id="{_APP}_O-3_R-3" RefId="{_APP}_O-3" />
            </ComObjectRefs>
            <AddressTable MaxEntries="40" />
            <AssociationTable MaxEntries="40" />
            <LoadProcedures>
              <LoadProcedure>
                <LdCtrlUnload ObjType="1" />
                <LdCtrlUnload ObjType="2" />
                <LdCtrlUnload ObjType="9" />
                <LdCtrlLoad ObjType="1" />
                <LdCtrlWriteProp ObjType="1" PropId="23" Count="0" Verify="false" InlineData="00000000000000" />
                <LdCtrlLoadCompleted ObjType="1" />
                <LdCtrlLoad ObjType="2" />
                <LdCtrlWriteProp ObjType="2" PropId="23" Count="0" Verify="false" InlineData="00000000000000" />
                <LdCtrlLoadCompleted ObjType="2" />
                <LdCtrlLoad ObjType="9" />
                <LdCtrlWriteProp ObjType="9" PropId="51" Count="0" Verify="false" InlineData="00000000000000" AppliesTo="all" />
                <LdCtrlWriteProp ObjType="9" PropId="52" Count="0" Verify="false" InlineData="00000000000000" AppliesTo="all" />
                <LdCtrlLoadCompleted ObjType="9" />
                <LdCtrlRestart />
              </LoadProcedure>
            </LoadProcedures>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="Objects">
                <ParameterRefRef RefId="{_APP}_P-1_R-1" />
              </ParameterBlock>
              <ComObjectRefRef RefId="{_APP}_O-1_R-1" />
              <ComObjectRefRef RefId="{_APP}_O-3_R-3" />
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""

_LEGACY = "M-00FD_A-9001-10-0000"
_LEGACY_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FD">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_LEGACY}" ApplicationNumber="36865" ApplicationVersion="16"
            ProgramType="ApplicationProgram" MaskVersion="MV-0300-01000000000000000000"
            Name="System 300 memory" LoadProcedureStyle="ProductProcedure" PeiType="0"
            DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
            MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_LEGACY}_AS-0100" Address="256" Size="23"><Data>AQIDBAUGBwgJCgsMDQ4PEBESExQVFhc=</Data></AbsoluteSegment>
              <AbsoluteSegment Id="{_LEGACY}_AS-0124" Address="292" Size="8"><Data>AgAAAAAAAAA=</Data></AbsoluteSegment>
            </Code>
            <ComObjectTable CodeSegment="{_LEGACY}_AS-0124" Offset="0">
              <ComObject Id="{_LEGACY}_O-1" Name="Switch" Text="Switch" Number="1" FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" />
            </ComObjectTable>
            <ComObjectRefs>
              <ComObjectRef Id="{_LEGACY}_O-1_R-1" RefId="{_LEGACY}_O-1" />
            </ComObjectRefs>
            <AddressTable MaxEntries="2" />
            <AssociationTable MaxEntries="2" />
            <LoadProcedures>
              <LoadProcedure>
                <LdCtrlUnload LsmIdx="1" />
                <LdCtrlUnload LsmIdx="4" />
                <LdCtrlLoad LsmIdx="1" />
                <LdCtrlAbsSegment LsmIdx="1" SegType="0" Address="278" Size="8" Access="51" MemType="2" SegFlags="129" />
                <LdCtrlLoadCompleted LsmIdx="1" />
                <LdCtrlLoad LsmIdx="4" />
                <LdCtrlAbsSegment LsmIdx="4" SegType="0" Address="256" Size="23" Access="51" MemType="3" SegFlags="131" />
                <LdCtrlLoadCompleted LsmIdx="4" />
                <LdCtrlTaskSegment LsmIdx="5" Address="292" />
                <LdCtrlRestart />
              </LoadProcedure>
            </LoadProcedures>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ComObjectRefRef RefId="{_LEGACY}_O-1_R-1" />
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""
