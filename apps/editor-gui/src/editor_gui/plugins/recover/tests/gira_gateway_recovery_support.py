from __future__ import annotations

from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    dimming_time,
    set_effect,
    set_scene_member,
)
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile
from xknxeditor.prod import Application, parse_application_xml


def program_id(profile: GiraGatewayProfile) -> str:
    return (
        f"M-{profile.manufacturer:04X}_A-{profile.application_number:04X}"
        f"-{profile.version:02X}-1234"
    )


def ref(number: int, profile: GiraGatewayProfile = GIRA_TW) -> str:
    return f"{program_id(profile)}_P-{number}_R-{number}"


def sample(
    *, gated: bool = False, profile: GiraGatewayProfile = GIRA_TW
) -> tuple[Application, dict[int, str]]:
    app_id = program_id(profile)
    manufacturer = f"M-{profile.manufacturer:04X}"

    def reference(n: int) -> str:
        return ref(n, profile)

    values = {
        65014: "4",
        65015: "47",
        737: "2147483649",
        65000: "16909060",
        65001: "4294967295",
        799: "0",
        798: "1",
        220: "305419896",
        224: "2309737967",
        228: "19",
        720: "5",
        721: "12",
        722: "258",
        723: "2026",
        1123: "1",
        2163: "1",
        1597: "8",
        2597: "8",
        1598: "1",
        2598: "2",
        26701: "8",
        26702: "8",
        27701: "1",
        27702: "1",
        501: str(0x123456),
        502: str(0xABCDEF),
        601: str(0x01000000),
        602: "0",
        1602: "1",
        65221: "1",
        65212: "1",
        65024: "1",
        65047: "1",
        65031: "2",
        65028: "1",
        65029: "1",
        65030: "12",
        65026: "0",
        65049: "5",
        1274: "0",
        2274: "0",
        101006: "123",
        101007: "5",
        101008: "127",
        101010: "456",
        101011: "7",
        101012: "93",
        65301: "1",
        65334: "1",
    }
    if not profile.tunable_white:
        values = {n: v for n, v in values.items() if n < 65100}
        values.update(
            {
                1597: "6",
                2597: "6",
                26701: "6",
                26702: "6",
                65026: "2",
                65048: "1",
                3163: "1",
                3597: "1",
                3274: "1",
                775: "4",
                776: "12",
                777: "45",
            }
        )
    values.update({1313 + i: str(v) for i, v in enumerate(dimming_time(0, 0, 30))})
    values.update(
        set_scene_member(
            values,
            1,
            34,
            included=True,
            brightness=110,
            kelvin=900,
            save_brightness=True,
            save_colour=profile.tunable_white,
            profile=profile,
        )
    )
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 81, 3700),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(34, 0, 900),)),
            ],
            profile=profile,
        )
    )
    controls = {
        401: "Lost name",
        1101: "Lost group name",
        1301: "0",
        1302: "0",
        1303: "5",
        28701: "0",
        28702: "0",
    }
    if gated:
        values.update({2123: "0", 2102: "73"})
        controls.update({716: "1"})
        if profile.tunable_white:
            controls.update({65225: "0", 65226: "0"})
    params = []
    for i, (n, value) in enumerate((values | controls).items()):
        kind = "T" if n in (401, 1101) else "N"
        if n in values:
            value = "0" if value != "0" else "1"
        memory = (
            '<Property ObjectIndex="0" PropertyId="78" Offset="0" BitOffset="0" />'
            if n == 720
            else (
                f'<Memory CodeSegment="{app_id}_AS-1000" Offset="{i * 4}" BitOffset="0" />'
                if n in values
                else ""
            )
        )
        params.append(
            f'<Parameter Id="{app_id}_P-{n}" Name="Field{n}" Text="Field {n}" ParameterType="{app_id}_PT-{kind}" Value="{value}" Access="None">{memory}</Parameter>'
        )
    refs = "".join(
        f'<ParameterRef Id="{reference(n)}" RefId="{app_id}_P-{n}" />'
        for n in values | controls
    )
    dynamic = []
    for n in values | (
        {n: "" for n in (716, 65225, 65226) if n in controls} if gated else {}
    ):
        node = f'<ParameterRefRef RefId="{reference(n)}" />'
        gate = None
        if gated:
            if 25700 <= n < 26700:
                gate = 65225 if profile.tunable_white else 716
            elif 700000 <= n < 710000:
                gate = 65226
            elif n == 2102:
                gate = 2123
        if gate is not None:
            node = f'<choose ParamRefId="{reference(gate)}"><when test="{0 if gate == 716 else 1}">{node}</when></choose>'
        dynamic.append(node)
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
    <ApplicationProgram Id="{app_id}" ApplicationNumber="{profile.application_number}" ApplicationVersion="18" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Sample" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
    <Static><Code><AbsoluteSegment Id="{app_id}_AS-1000" Name="Data" Address="4096" Size="{4 * len(values)}" /></Code>
    <ParameterTypes><ParameterType Id="{app_id}_PT-N" Name="Number"><TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType><ParameterType Id="{app_id}_PT-T" Name="Text"><TypeText SizeInBit="160" /></ParameterType></ParameterTypes>
    <Parameters>{"".join(params)}</Parameters><ParameterRefs>{refs}</ParameterRefs><Options DownloadInvisibleParameters="Background" /></Static>
    <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1">{"".join(dynamic)}</ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    return parse_application_xml(xml.encode(), manufacturer)[0], values
