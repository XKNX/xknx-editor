from __future__ import annotations

import base64
from typing import Any

from xknxeditor.dali.gira import (
    MAX_CONTROL_DEVICES_PER_LINE,
    UNUSED_TYPE_BYTE,
    encode_ibn_b64,
)
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_CONTROL_DEVICE_INSTANCE_SUBINFO,
    PID_CONTROL_DEVICE_INSTANCE_TYPES,
    PID_DEVICETYPES,
    PID_DEVICETYPES_SUBINFO,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    PID_TEST,
    UNASSIGNED_LONG_ADDRESS,
    GiraCommissioningCommand,
    GiraFunctionState,
)


class _PanelFakeProgrammer:
    def __init__(self) -> None:
        odx = 11
        self.writes: list[tuple[int, int, bytes]] = []
        self.funcs: list[bytes] = []
        self._tables: dict[tuple[int, int], tuple[bytes, int]] = {
            (odx, PID_COMMISSIONING): (bytes([0, 0, 0, 0]), 4),
            (odx, PID_PROJECT_DEVICE_ID): (bytes([26, 10, 18, 12, 29, 49]), 6),
            (odx, PID_EVG_ADDRESSES): (
                encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63),
                3,
            ),
            (odx, PID_EVG_GROUP_ASSIGNMENTS): (
                encode_group_assignments({1: (0,)}),
                8,
            ),
            (odx, PID_DEVICETYPES): (
                encode_device_types_table([[8]] + [[]] * 63),
                10,
            ),
            (odx, PID_DEVICETYPES_SUBINFO): (
                encode_device_types_table([[2]] + [[]] * 63),
                10,
            ),
            (odx, PID_CONTROL_DEVICE_ADDRESSES): (
                encode_long_addresses(
                    [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
                ),
                3,
            ),
            (odx, PID_CONTROL_DEVICE_INSTANCE_TYPES): (
                bytes(
                    [UNUSED_TYPE_BYTE]
                    * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
                ),
                1,
            ),
            (odx, PID_CONTROL_DEVICE_INSTANCE_SUBINFO): (
                bytes(
                    MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2
                ),
                2,
            ),
        }
        self._last_func = 0
        self._last_cmd = b""

    def property_chunk_size(self, element_size: int) -> int:
        return 15

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        payload, size = self._tables[(object_index, property_id)]
        begin = (start_index - 1) * size
        return payload[begin : min(begin + count * size, len(payload))]

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
        resend: bool = True,
    ) -> bytes:
        self.writes.append((object_index, property_id, data))
        if property_id == PID_COMMISSIONING:
            cmd, arg1, arg2, state = data[0], data[1], data[2], data[3]
            if cmd == GiraCommissioningCommand.LOCK:
                next_state = bytes([cmd, 0, 0, 1 if state == 1 else 0])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_EVGS:
                next_state = bytes([cmd, 2, 1, GiraFunctionState.COMPLETE])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_CONTROL_DEVICES:
                next_state = bytes([cmd, 1, 1, GiraFunctionState.COMPLETE])
            else:
                next_state = bytes([cmd, arg1, arg2, GiraFunctionState.COMPLETE])
            self._tables[(object_index, PID_COMMISSIONING)] = (next_state, 4)
            return data
        payload, size = self._tables[(object_index, property_id)]
        buf = bytearray(payload)
        begin = (start_index - 1) * size
        buf[begin : begin + len(data)] = data
        self._tables[(object_index, property_id)] = (bytes(buf), size)
        return data

    async def function_property_raw(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        command: bool,
    ) -> bytes:
        assert property_id == PID_TEST
        if command:
            self._last_func = data[0]
            self._last_cmd = data
            self.funcs.append(data)
            return bytes([data[0]])
        if self._last_func in (2, 80):
            return self._last_cmd
        if self._last_func == 14:
            return bytes([14, 1, 0x04, GiraFunctionState.COMPLETE])
        if self._last_func == 13:
            return bytes([13, 1, 200, GiraFunctionState.COMPLETE])
        if self._last_func == 16:
            return bytes([16, 1, 4000 >> 8, 4000 & 0xFF, GiraFunctionState.COMPLETE])
        if self._last_func == 18:
            return bytes([18, 1, 1, 10, 20, 30, 40, GiraFunctionState.COMPLETE])
        return b""


def _gateway_app() -> Any:
    """A one-ECG gateway application with real parameters, to be edited in a real project.

    Its two single devices keep their short address as in the products: loaded into the device is
    a parameter of the application, and an Assign copies it to the module, which only shows it.
    The parameter "(Adr. 0)" has the same tag and stands for a device that is not there."""
    from xknxeditor.prod.application import parse_application_xml

    app_id = "M-0008_A-C030-22-0000"
    pid_b64 = encode_ibn_b64(bytes([26, 10, 18, 12, 29, 49]))
    la_b64 = encode_ibn_b64(
        encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63)
    )
    grp_b64 = encode_ibn_b64(encode_group_assignments({}))
    dt_b64 = encode_ibn_b64(encode_device_types_table([[8]] + [[]] * 63))
    sub_b64 = encode_ibn_b64(encode_device_types_table([[2]] + [[]] * 63))

    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-0008">
      <ApplicationPrograms>
        <ApplicationProgram Id="{app_id}" Name="DALI Gateway Colour"
            ApplicationNumber="49200" ApplicationVersion="34"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0"
            LoadProcedureStyle="MergedProcedure" PeiType="0"
            DefaultLanguage="en-US" DynamicTableManagement="false"
            Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code><AbsoluteSegment Id="{app_id}_AS-0000" Address="0" Size="204"><Data>{base64.b64encode(bytes(204)).decode()}</Data></AbsoluteSegment></Code>
            <ParameterTypes>
              <ParameterType Id="{app_id}_PT-Raw" Name="Raw"><TypeRawData MaxSize="640" /></ParameterType>
              <ParameterType Id="{app_id}_PT-Text" Name="Text"><TypeText SizeInBit="320" /></ParameterType>
              <ParameterType Id="{app_id}_PT-Num" Name="Num"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
              <ParameterType Id="{app_id}_PT-Bit" Name="_K_IBN Status Zuordnung"><TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1" /></ParameterType>
              <ParameterType Id="{app_id}_PT-SA" Name="_K_Kurzadresse"><TypeNumber SizeInBit="7" Type="unsignedInt" minInclusive="1" maxInclusive="64" /></ParameterType>
              <ParameterType Id="{app_id}_PT-SA0" Name="_K_Kurzadresse IBN"><TypeNumber SizeInBit="7" Type="unsignedInt" minInclusive="0" maxInclusive="64" /></ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{app_id}_P-1" Name="_IBN_S1_Projekt ID" Text="PID" Value="{pid_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-2" Name="_IBN_S1_Langadressen" Text="LA" Access="None" Value="{la_b64}" ParameterType="{app_id}_PT-Raw"><Memory CodeSegment="{app_id}_AS-0000" Offset="4" BitOffset="0" /></Parameter>
              <Parameter Id="{app_id}_P-3" Name="_IBN_S1_Gruppenzuordnungen" Text="GRP" Value="{grp_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-4" Name="_IBN_S1_Ger&#228;tetypen" Text="DT" Value="{dt_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-5" Name="_IBN_S1_Ger&#228;tetypen Sub" Text="SUB" Value="{sub_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-6" Name="_Allg_IBN Bezeichnung EVG" Text="EVG 0" Value="Mirror" ParameterType="{app_id}_PT-Text" />
              <Parameter Id="{app_id}_P-7" Name="_Allg_IBN Bezeichnung EVG" Text="EVG 5" Value="" ParameterType="{app_id}_PT-Text" />
              <Parameter Id="{app_id}_P-8" Name="_Allg_S1_Adressierungsart" Text="Mode" Value="3" ParameterType="{app_id}_PT-Num" />
              <Parameter Id="{app_id}_P-24" Name="_IBN_S1_E1_Status Zuordnung" Text="Status of the assignment" Access="None" Value="0" ParameterType="{app_id}_PT-Bit"><Memory CodeSegment="{app_id}_AS-0000" Offset="0" BitOffset="0" /></Parameter>
              <Parameter Id="{app_id}_P-25" Name="_IBN_S1_E2_Status Zuordnung" Text="Status of the assignment" Access="None" Value="0" ParameterType="{app_id}_PT-Bit"><Memory CodeSegment="{app_id}_AS-0000" Offset="1" BitOffset="0" /></Parameter>
              <Union SizeInBit="8">
                <Memory CodeSegment="{app_id}_AS-0000" Offset="0" BitOffset="1" />
                <Parameter Id="{app_id}_UP-20" Name="_Allg_S1_E1_Kurzadresse (Adr. 0)" Text="SA" Access="None" Value="0" ParameterType="{app_id}_PT-SA0" Offset="0" BitOffset="0" />
                <Parameter Id="{app_id}_UP-21" Name="_Allg_S1_E1_Kurzadresse" Text="SA" Value="1" ParameterType="{app_id}_PT-SA" Offset="0" BitOffset="0" />
              </Union>
              <Union SizeInBit="8">
                <Memory CodeSegment="{app_id}_AS-0000" Offset="1" BitOffset="1" />
                <Parameter Id="{app_id}_UP-22" Name="_Allg_S1_E2_Kurzadresse (Adr. 0)" Text="SA" Access="None" Value="0" ParameterType="{app_id}_PT-SA0" Offset="0" BitOffset="0" />
                <Parameter Id="{app_id}_UP-23" Name="_Allg_S1_E2_Kurzadresse" Text="SA" Value="2" ParameterType="{app_id}_PT-SA" Offset="0" BitOffset="0" />
              </Union>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{app_id}_P-1_R-1" RefId="{app_id}_P-1" />
              <ParameterRef Id="{app_id}_P-2_R-2" RefId="{app_id}_P-2" />
              <ParameterRef Id="{app_id}_P-3_R-3" RefId="{app_id}_P-3" />
              <ParameterRef Id="{app_id}_P-4_R-4" RefId="{app_id}_P-4" />
              <ParameterRef Id="{app_id}_P-5_R-5" RefId="{app_id}_P-5" />
              <ParameterRef Id="{app_id}_P-6_R-6" RefId="{app_id}_P-6" Tag="90114" />
              <ParameterRef Id="{app_id}_P-7_R-7" RefId="{app_id}_P-7" Tag="90614" />
              <ParameterRef Id="{app_id}_P-8_R-8" RefId="{app_id}_P-8" Tag="90074" />
              <ParameterRef Id="{app_id}_P-24_R-24" RefId="{app_id}_P-24" Tag="90105" />
              <ParameterRef Id="{app_id}_P-25_R-25" RefId="{app_id}_P-25" Tag="90205" />
              <ParameterRef Id="{app_id}_UP-20_R-20" RefId="{app_id}_UP-20" Tag="90101" />
              <ParameterRef Id="{app_id}_UP-21_R-21" RefId="{app_id}_UP-21" Tag="90101" />
              <ParameterRef Id="{app_id}_UP-22_R-22" RefId="{app_id}_UP-22" Tag="90201" />
              <ParameterRef Id="{app_id}_UP-23_R-23" RefId="{app_id}_UP-23" Tag="90201" />
            </ParameterRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{app_id}_MD-1" Name="ModuleDef_S1_GruppeGer&#228;t">
              <Arguments>
                <Argument Id="{app_id}_MD-1_A-3" Name="CHANNEL_NO" />
                <Argument Id="{app_id}_MD-1_A-7" Name="IS_SINGLE" />
              </Arguments>
              <Static>
                <Parameters>
                  <Parameter Id="{app_id}_MD-1_P-9" Name="_K_A_Bezeichnung" Text="Name" Value="Channel" ParameterType="{app_id}_PT-Text" />
                  <Parameter Id="{app_id}_MD-1_P-274" Name="_K_A_Ger&#228;tetyp_mit DT8" Text="Type" Value="6" ParameterType="{app_id}_PT-Num" />
                  <Parameter Id="{app_id}_MD-1_P-13" Name="_K_A_Kurzadresse" Text="SA" Access="Read" Value="1" ParameterType="{app_id}_PT-SA" />
                  <Parameter Id="{app_id}_MD-1_P-10" Name="_K_Base_Nummer" Text="No" Access="None" Value="0" BaseValue="{app_id}_MD-1_A-3" ParameterType="{app_id}_PT-Num" />
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{app_id}_MD-1_P-9_R-11" RefId="{app_id}_MD-1_P-9" />
                  <ParameterRef Id="{app_id}_MD-1_P-274_R-426" RefId="{app_id}_MD-1_P-274" />
                  <ParameterRef Id="{app_id}_MD-1_P-13_R-15" RefId="{app_id}_MD-1_P-13" />
                  <ParameterRef Id="{app_id}_MD-1_P-10_R-12" RefId="{app_id}_MD-1_P-10" />
                </ParameterRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{app_id}_MD-1_PB-1" Text="Single">
                  <ParameterRefRef RefId="{app_id}_MD-1_P-10_R-12" />
                  <choose ParamRefId="{app_id}_MD-1_P-10_R-12">
                    <when test="1"><Assign TargetParamRefRef="{app_id}_MD-1_P-13_R-15" SourceParamRefRef="{app_id}_UP-21_R-21" /></when>
                    <when test="2"><Assign TargetParamRefRef="{app_id}_MD-1_P-13_R-15" SourceParamRefRef="{app_id}_UP-23_R-23" /></when>
                  </choose>
                  <ParameterRefRef RefId="{app_id}_MD-1_P-9_R-11" />
                  <ParameterRefRef RefId="{app_id}_MD-1_P-274_R-426" />
                  <ParameterRefRef RefId="{app_id}_MD-1_P-13_R-15" />
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{app_id}_PB-1" Text="General">
                <ParameterRefRef RefId="{app_id}_P-1_R-1" />
                <ParameterRefRef RefId="{app_id}_P-2_R-2" />
                <ParameterRefRef RefId="{app_id}_P-3_R-3" />
                <ParameterRefRef RefId="{app_id}_P-4_R-4" />
                <ParameterRefRef RefId="{app_id}_P-5_R-5" />
                <ParameterRefRef RefId="{app_id}_P-6_R-6" />
                <ParameterRefRef RefId="{app_id}_P-7_R-7" />
                <ParameterRefRef RefId="{app_id}_P-8_R-8" />
                <ParameterRefRef RefId="{app_id}_P-24_R-24" />
                <ParameterRefRef RefId="{app_id}_P-25_R-25" />
                <ParameterRefRef RefId="{app_id}_UP-21_R-21" />
                <ParameterRefRef RefId="{app_id}_UP-23_R-23" />
              </ParameterBlock>
              <Module Id="{app_id}_MD-1_M-1" RefId="{app_id}_MD-1">
                <NumericArg RefId="{app_id}_MD-1_A-3" Value="1" />
                <NumericArg RefId="{app_id}_MD-1_A-7" Value="1" />
              </Module>
              <Module Id="{app_id}_MD-1_M-2" RefId="{app_id}_MD-1">
                <NumericArg RefId="{app_id}_MD-1_A-3" Value="2" />
                <NumericArg RefId="{app_id}_MD-1_A-7" Value="1" />
              </Module>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>""".encode()

    return parse_application_xml(xml, "M-0008")[0]
