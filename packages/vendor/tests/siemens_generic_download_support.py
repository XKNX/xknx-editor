DESCRIPTION_ID = "M-0001_BG-982101-0001.5F9821.5F01.5FGenericPlugInAll.2Exml"


def setup_id(version: tuple[int, int, int] | None) -> str:
    """The baggage id of the plug-in's setup (or of another file, without a version)."""
    if version is None:
        return "M-0001_BG-982101-Readme.2Etxt"
    return "M-0001_BG-982101-PlugInSetup.5FV{}.5F{}.5F{}.2Emsi".format(*version)


def application_xml(version: tuple[int, int, int] | None = None) -> bytes:
    """The catalog application, with the plug-in's baggage."""
    extension = (
        f'<Extension><Baggage RefId="{DESCRIPTION_ID}"/>'
        f'<Baggage RefId="{setup_id(version)}"/></Extension>'
    )
    return APPLICATION.replace(b"</Static>", extension.encode() + b"</Static>")


APPLICATION = b"""<?xml version="1.0"?>
<KNX xmlns="http://knx.org/xml/project/14"><ManufacturerData><Manufacturer RefId="M-0001">
<ApplicationPrograms><ApplicationProgram Id="M-0001_A-9821-01-0000"
 ApplicationNumber="38945" ApplicationVersion="1" ProgramType="ApplicationProgram"
 MaskVersion="MV-07B0" Name="Demo" LoadProcedureStyle="MergedProcedure" PeiType="0"
 DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"><Static>
 <Code>
  <RelativeSegment Id="M-0001_A-9821-01-0000_RS-01-00000" Offset="0" Size="65536"
   LoadStateMachine="1"/>
  <RelativeSegment Id="M-0001_A-9821-01-0000_RS-02-00000" Offset="0" Size="65536"
   LoadStateMachine="2"/>
 </Code>
 <ComObjectTable><ComObject Id="M-0001_A-9821-01-0000_O-0" Name="Switch" Text="Switch"
  Number="0" FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled"
  CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"
  ReadOnInitFlag="Disabled" Priority="Low"/></ComObjectTable>
 <ComObjectRefs><ComObjectRef Id="M-0001_A-9821-01-0000_O-0_R-1"
  RefId="M-0001_A-9821-01-0000_O-0"/></ComObjectRefs>
 <LoadProcedures><LoadProcedure MergeId="1">
  <LdCtrlRelSegment LsmIdx="1" Size="65536" Mode="0" Fill="0"/>
  <LdCtrlRelSegment LsmIdx="2" Size="65536" Mode="0" Fill="0"/>
 </LoadProcedure></LoadProcedures>
</Static></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""


def description_xml(
    *,
    schema: str = "GenericPlugIn_4.xsd",
    segment: str = '<CodeSegment Id="s" Address="0x5000" AllocLength="64"/>',
    hardware: str = '<HwType Data="000000000052"/>',
    root: str = 'HardwareType="000000000051"',
    application_ids: str = "",
) -> bytes:
    """The plug-in's description of the application."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ApplicationProgram Id="id-0001_9821_01" {root}
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 xsi:noNamespaceSchemaLocation="{schema}"><Static>
 <DeviceDownloadCompatibility><HardwareTypes>{hardware}</HardwareTypes>
 {application_ids}</DeviceDownloadCompatibility>
 <CodeSegments>{segment}</CodeSegments>
 <ParameterTypes>
  <ParameterType Id="t_yn"><TypeRestriction Size="8">
   <Enumeration Id="e_no" Name="yn_No" Text="No" Value="0"/>
   <Enumeration Id="e_yes" Name="yn_Yes" Text="Yes" Value="1"/>
  </TypeRestriction></ParameterType>
  <ParameterType Id="t_byte"><TypeNumber Size="8"/></ParameterType>
  <ParameterType Id="t_name"><TypeText Size="80"/></ParameterType>
 </ParameterTypes>
 <Parameters>
  <Parameter Id="p_on" RefId="t_yn" Value="yn_No"><Memory CodeSegment="s" Offset="0"/></Parameter>
  <Parameter Id="p_keep" RefId="t_yn" Value="yn_Yes"><Memory CodeSegment="s" Offset="1"/></Parameter>
  <Parameter Id="p_scene" RefId="t_byte" Value="7" DownloadIfParameterRefId="r_keep">
   <Memory CodeSegment="s" Offset="2"/></Parameter>
  <Parameter Id="p_name" RefId="t_name" Value="Hall"><Memory CodeSegment="s" Offset="8"/></Parameter>
  <Parameter Id="p_level" RefId="t_byte" Value="1"><Memory CodeSegment="s" Offset="24"/></Parameter>
 </Parameters>
 <ParameterRefs>
  <ParameterRef Id="r_on" RefId="p_on"/>
  <ParameterRef Id="r_keep" RefId="p_keep"/>
  <ParameterRef Id="r_scene" RefId="p_scene"/>
  <ParameterRef Id="r_name" RefId="p_name"/>
  <ParameterRef Id="r_level" RefId="p_level"/>
 </ParameterRefs>
 <ComObjectTable><ComObject Id="o_switch" Number="0" Text="Switch" Size="1 Bit"
  CommunicationFlag="Enabled" WriteFlag="Enabled"/></ComObjectTable>
 <ComObjectRefs><ComObjectRef Id="or_switch" RefId="o_switch"/></ComObjectRefs>
 </Static><Dynamic>
 <ChannelIndependentBlock><ParameterBlock Id="b" Text="General">
  <ParameterRefRef RefId="r_on"/>
  <ParameterRefRef RefId="r_keep"/>
  <ParameterRefRef RefId="r_name"/>
  <ParameterRefRef RefId="r_level"/>
  <choose ParamRefId="r_on"><when test="1"><ParameterRefRef RefId="r_scene"/></when></choose>
  <ComObjectRefRef RefId="or_switch"/>
 </ParameterBlock></ChannelIndependentBlock>
 </Dynamic></ApplicationProgram>""".encode()
