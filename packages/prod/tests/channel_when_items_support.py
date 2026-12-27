from __future__ import annotations

APP = "M-00FA_A-0003-01-0000"


def _parameter(number: int, value: str = "0") -> str:
    return (
        f'<Parameter Id="{APP}_P-{number}" Name="P{number}" ParameterType="{APP}_PT-N" '
        f'Text="Parameter {number}" Value="{value}" />'
    )


def _xml(channel_when: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">'
        '<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{APP}" ApplicationNumber="3" ApplicationVersion="1" '
        'ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Loose" '
        'LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" '
        'DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">'
        "<Static><ParameterTypes>"
        f'<ParameterType Id="{APP}_PT-N" Name="N">'
        '<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />'
        "</ParameterType></ParameterTypes><Parameters>"
        + "".join(_parameter(n) for n in (1, 2, 3, 4))
        + "</Parameters><ParameterRefs>"
        + "".join(
            f'<ParameterRef Id="{APP}_P-{n}_R-{n}" RefId="{APP}_P-{n}" />'
            for n in (1, 2, 3, 4)
        )
        + "</ParameterRefs></Static><Dynamic>"
        f'<Channel Id="{APP}_CH-1" Name="Channel" Text="Channel" Number="1">'
        f'<ParameterBlock Id="{APP}_PB-1" Text="Main">'
        f'<ParameterRefRef RefId="{APP}_P-1_R-1" /></ParameterBlock>'
        f'<choose ParamRefId="{APP}_P-1_R-1"><when test="1">{channel_when}</when></choose>'
        "</Channel></Dynamic></ApplicationProgram>"
        "</ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"
    ).encode()
