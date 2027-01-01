from __future__ import annotations

from packages.vendor.tests.siemens_generic_download_support import (
    APPLICATION,
    DESCRIPTION_ID,
    setup_id,
)


def application_xml(app_id: str) -> bytes:
    """A made-up application of the Generic Plug-in, whose group object the plug-in chooses."""
    parameter = f"{app_id}_P-1"
    static = (
        f'<ParameterTypes><ParameterType Id="{app_id}_PT-1" Name="n"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255"/>'
        f'</ParameterType></ParameterTypes><Parameters><Parameter Id="{parameter}" '
        f'Name="p" ParameterType="{app_id}_PT-1" Text="p" Value="0" Access="None"/>'
        f'</Parameters><ParameterRefs><ParameterRef Id="{parameter}_R-1" '
        f'RefId="{parameter}"/></ParameterRefs><ComObjectTable>'
    )
    extension = (
        '<Extension EtsUiPlugin="{F31F098B-BCB7-469A-AF01-3B44AB8242CD}">'
        f'<Baggage RefId="{DESCRIPTION_ID}"/><Baggage RefId="{setup_id(None)}"/>'
        "</Extension></Static><Dynamic><ChannelIndependentBlock>"
        f'<ParameterBlock Id="{app_id}_PB-1" Text="G">'
        f'<ParameterRefRef RefId="{parameter}_R-1"/>'
        f'<choose ParamRefId="{parameter}_R-1"><when test="1">'
        f'<ComObjectRefRef RefId="{app_id}_O-0_R-1"/></when></choose>'
        "</ParameterBlock></ChannelIndependentBlock></Dynamic>"
    )
    xml = APPLICATION.decode().replace("<ComObjectTable>", static)
    return xml.replace("</Static>", extension).encode()
