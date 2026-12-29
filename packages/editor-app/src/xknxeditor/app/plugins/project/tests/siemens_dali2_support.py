from __future__ import annotations

import json
from typing import Any

from xknxeditor.dali.siemens_dali2 import Device, Instance, Scan
from xknxeditor.prod import parse_application_xml

APP = "M-0001_A-9A1C-30-B1F5"


def inventory(sensors=False, line=0):
    return Scan(
        line,
        sensors,
        1,
        (Device(7, 0x123456, 0, 2, (6, 8), 24, (Instance(3, 4, 12),)),),
        b"\x08\x01",
    )


def build_siemens_dali2_app(
    *,
    twin: bool = False,
    version: str = "30",
    ecg_slots: int = 8,
    sensor_slots: int = 4,
    key_slots: int | None = None,
    channel_count: int = 4,
    brightness_count: int = 2,
    presence_count: int = 2,
    key_pair_count: int = 2,
    line_config: int = 1,
) -> Any:
    """Build a minimal Siemens DALI-2 application XML with real mapping parameter names & memory."""
    if key_slots is None:
        key_slots = 0 if version == "01" else 6
    app_id = f"M-0001_A-9A1{'C' if twin else 'B'}-{version}-ABCD"
    params: list[str] = []
    refs: list[str] = []
    ref_refs: list[str] = []
    offset = 0
    pid_num = 1

    def add_param(
        name: str,
        ptype: str,
        value: int,
        size_bytes: int,
        *,
        access: str = "ReadWrite",
    ) -> None:
        nonlocal offset, pid_num
        pid = f"{app_id}_P-{pid_num}"
        rid = f"{pid}_R-{pid_num}"
        pid_num += 1
        params.append(
            f'<Parameter Id="{pid}" Name="{name}" Text="{name}" '
            f'ParameterType="{app_id}_{ptype}" Value="{value}">'
            f'<Memory CodeSegment="{app_id}_RS-04-00000" Offset="{offset}" BitOffset="0" />'
            f"</Parameter>"
        )
        refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}" Access="{access}" />')
        ref_refs.append(f'<ParameterRefRef RefId="{rid}" />')
        offset += size_bytes

    for line in range(2 if twin else 1):
        add_param(f"DaliLine.{line}.LineConfig", "PT-U8", line_config, 1)
        add_param(f"DaliLine.{line}.ChannelCount", "PT-U8", channel_count, 1)
        add_param(f"DaliLine.{line}.BrightnessSensCount", "PT-U8", brightness_count, 1)
        add_param(f"DaliLine.{line}.PresenceSensCount", "PT-U8", presence_count, 1)
        if key_slots > 0:
            add_param(f"DaliLine.{line}.KeyPairCount", "PT-U8", key_pair_count, 1)
        for slot in range(ecg_slots):
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.EcgMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(sensor_slots):
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.BSensMapping.{slot}.Resolution",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(sensor_slots):
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.PSensMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )
        for slot in range(key_slots):
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.ShortAddress",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.InstanceNumber",
                "PT-U8",
                255,
                1,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.Rnd",
                "PT-RND",
                16777215,
                4,
                access="None",
            )
            add_param(
                f"DaliLine.{line}.KeyMapping.{slot}.ChannelIdx",
                "PT-U8",
                255,
                1,
                access="None",
            )

    xml = f"""<KNX xmlns="http://knx.org/xml/project/20">
      <ManufacturerData><Manufacturer RefId="M-0001"><ApplicationPrograms>
        <ApplicationProgram Id="{app_id}" Name="DALI-2" ApplicationNumber="39452"
          ApplicationVersion="{int(version, 16)}" ProgramType="ApplicationProgram"
          MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0"
          DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
          MinEtsVersion="5.0">
          <Static>
            <Code><RelativeSegment Id="{app_id}_RS-04-00000" Name="Parameters"
              LoadStateMachine="4" Offset="0" Size="{offset}" /></Code>
            <ParameterTypes>
              <ParameterType Id="{app_id}_PT-U8" Name="U8">
                <TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="255" />
              </ParameterType>
              <ParameterType Id="{app_id}_PT-RND" Name="RND">
                <TypeNumber Type="unsignedInt" SizeInBit="32" minInclusive="0" maxInclusive="16777215" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>{"".join(params)}</Parameters>
            <ParameterRefs>{"".join(refs)}</ParameterRefs>
          </Static>
          <Dynamic><ChannelIndependentBlock>
            <ParameterBlock Id="{app_id}_PB-1" Name="Settings" Text="Settings">
              {"".join(ref_refs)}
            </ParameterBlock>
          </ChannelIndependentBlock></Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms></Manufacturer></ManufacturerData>
    </KNX>"""
    return parse_application_xml(xml.encode(), "M-0001")[0]


def cached_blob() -> bytes:
    payload = {
        "RuntimeDataEcgLine1": {
            "2": {
                "EcgName": "Desk",
                "MinDimmValue": "5",
                "TypeOfEcgList": [6],
                "SearchFlags": 0,
            }
        },
        "RuntimeDataSensorLine1": {
            "LineIndex": 0,
            "InterfaceId": 1,
            "FoundSensorsWithInstancesSortedByShortAddress": {
                "0": {
                    "ShortAddress": 0,
                    "Random": 0x123456,
                    "SearchFlags": 0,
                    "Version": 2,
                    "NameFromEts": "Multi",
                    "HasUnlinkedInstances": True,
                    "ListOfInstances": {
                        "0": {
                            "InstanceNumber": 0,
                            "InstanceType": {"InstanceNumber": 3},
                            "InstanceResolution": 1,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                        "1": {
                            "InstanceNumber": 1,
                            "InstanceType": {"InstanceNumber": 4},
                            "InstanceResolution": 12,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                        "2": {
                            "InstanceNumber": 2,
                            "InstanceType": {"InstanceNumber": 1},
                            "InstanceResolution": 1,
                            "NameFromEts": "",
                            "LinkedToSensorNumber": 255,
                            "PhysicalSensorNumber": 64,
                            "PhysicalSensorRandomAddress": 0x123456,
                            "PhysicalSensorSearchFlags": 0,
                        },
                    },
                }
            },
        },
    }
    return json.dumps(payload).encode()
