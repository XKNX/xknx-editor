from __future__ import annotations

from collections.abc import Mapping

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile
from xknxeditor.prod import Application, parse_application_xml


def synthetic_application(
    extra: Mapping[int, str] | None = None,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
    objects: bool = False,
    object_size: str = "1 Byte",
    conditional_object: bool = False,
    dummy_page: bool = False,
) -> Application:
    manufacturer = f"M-{profile.manufacturer:04X}"
    app_id = (
        f"{manufacturer}_A-{profile.application_number:04X}-{profile.version:02X}-1234"
    )

    def reference(n: int) -> str:
        return f"{app_id}_P-{n}_R-{n}"

    defaults = {
        65014: "4",
        65015: "255",
        1123: "1",
        2123: "0",
        1163: "0",
        2163: "0",
        1100: "0",
        1300: "0",
        700: "0",
        735: "0",
        65046: "0",
        1301: "0",
        1302: "0",
        1303: "5",
        1313: "256",
        1314: "3",
        1315: "135",
        65221: "1",
        65212: "1",
        65301: "0",
        65024: "0",
        65026: "0",
        65047: "0",
        1602: "0",
        1609: "0",
        1642: "0",
        301033: "0",
        1610: "173",
        301001: "2700",
        741: "1",
    }
    defaults.update(GiraGatewayEcg(1).parameters())
    defaults.update(GiraGatewayEcg(2).parameters())
    defaults[1101] = "Desk"
    defaults.update(extra or {})
    if not profile.tunable_white:
        defaults = {n: v for n, v in defaults.items() if n < 65100}
    if profile.classic:
        defaults = {
            n: v
            for n, v in defaults.items()
            if n < 33000
            and n not in (1163, 2163, 1597, 2597, 1598, 2598)
            and not 26700 < n < 28800
        }
    if dummy_page:
        defaults[700] = ""
    text_ids = {
        n
        for n in defaults
        if 400 < n <= 464
        or 15700 < n <= 15716
        or (n > 1000 and n % 1000 in (101, 141, 601))
    }
    params, refs = [], []
    for n, value in defaults.items():
        kind = "D" if dummy_page and n == 700 else "T" if n in text_ids else "N"
        hidden = n in (700, 1100, 1300, 735, 65046, 1313, 1314, 1315)
        memory = (
            f'<Memory CodeSegment="{app_id}_AS-0000" Offset="{(n - 1313) * 4}" BitOffset="0" />'
            if n in (1313, 1314, 1315)
            else ""
        )
        params.append(
            f'<Parameter Id="{app_id}_P-{n}" Name="Field{n}" Text="Field {n}" Value="{value}" ParameterType="{app_id}_PT-{kind}" Access="{"None" if hidden else "ReadWrite"}">{memory}</Parameter>'
        )
        refs.append(f'<ParameterRef Id="{reference(n)}" RefId="{app_id}_P-{n}" />')
    visible = "".join(
        f'<ParameterRefRef RefId="{reference(n)}" />'
        for n in defaults
        if n not in (700, 1100, 1300, 735, 65046)
    )
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
      <ApplicationProgram Id="{app_id}" ApplicationNumber="{profile.application_number}" ApplicationVersion="{profile.version}" ProgramType="ApplicationProgram" MaskVersion="MV-{profile.mask_version:04X}" Name="Test" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static><Code><AbsoluteSegment Id="{app_id}_AS-0000" Name="Data" Address="0" Size="12" /></Code>
      <ParameterTypes><ParameterType Id="{app_id}_PT-N" Name="Number"><TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType><ParameterType Id="{app_id}_PT-T" Name="Text"><TypeText SizeInBit="160" /></ParameterType></ParameterTypes>
      <Parameters>{"".join(params)}</Parameters><ParameterRefs>{"".join(refs)}</ParameterRefs>
      <Options DownloadInvisibleParameters="Background" /></Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1" ParamRefId="{reference(700)}">{visible}</ParameterBlock></ChannelIndependentBlock></Dynamic>
      </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    if objects:
        xml = xml.replace(
            "<Options ",
            f'''<ComObjectTable><ComObject Id="{app_id}_O-17" Name="Light" Text="Light" FunctionText="Value" Number="17" ObjectSize="{object_size}" CommunicationFlag="Enabled" ReadFlag="Enabled" WriteFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-5-1" /></ComObjectTable><ComObjectRefs><ComObjectRef Id="{app_id}_O-17_R-17" RefId="{app_id}_O-17" /></ComObjectRefs><Options ''',
        )
        object_ref = f'<ComObjectRefRef RefId="{app_id}_O-17_R-17" />'
        if conditional_object:
            object_ref = f'<choose ParamRefId="{reference(735)}"><when test="0">{object_ref}</when></choose>'
        xml = xml.replace(
            "</ChannelIndependentBlock>",
            object_ref + "</ChannelIndependentBlock>",
        )
    if dummy_page:
        xml = xml.replace(
            "</ParameterTypes>",
            f'<ParameterType Id="{app_id}_PT-D" Name="Page"><TypeNone /></ParameterType></ParameterTypes>',
        )
    return parse_application_xml(xml.encode(), manufacturer)[0]


def add_device(project: ProjectService) -> Device:
    node_id = project.add_device("P-1", "HP-1", "TW", synthetic_application())
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def r3_application() -> Application:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        set_effect,
        set_scene_member,
    )
    from xknxeditor.dali.profiles import GIRA_R3

    extra = {
        65026: "2",
        65024: "1",
        65028: "1",
        65029: "1",
        65031: "2",
        65030: "12",
        65048: "1",
        1602: "1",
        3163: "1",
        3141: "0",
        3597: "1",
        3274: "1",
        775: "4",
        776: "12",
        777: "45",
        2163: "1",
        65057: "1",
    }
    extra.update(
        GiraGatewayEcg(
            2, device_type=6, long_address=0x123456, assigned=True
        ).parameters()
    )
    extra.update(
        GiraGatewayEcg(
            3, device_type=1, long_address=0x234567, assigned=True
        ).parameters()
    )
    extra.update(
        set_scene_member(
            extra,
            1,
            34,
            included=True,
            brightness=110,
            save_brightness=True,
            profile=GIRA_R3,
        )
    )
    extra.update(
        set_effect(
            extra,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 81),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(34, 45),)),
            ],
            profile=GIRA_R3,
        )
    )
    return synthetic_application(extra, objects=True, profile=GIRA_R3)
