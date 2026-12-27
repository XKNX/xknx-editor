from __future__ import annotations

import base64

from xknxeditor.prod import Application, parse_application_xml

_APP = "M-00FA_A-00FB-01-0000"
_SEGMENT = f"{_APP}_AS-4000"


def _absolute(
    mask: bytes | None = None, *, data: bytes | None = b"\x07\x08"
) -> Application:
    """An MV-0705 application with an absolute code segment of 8 octets at 0x4000 (the mask
    keeps 0x4001-0x4002 for itself), its Data the first two octets (none with ``data`` None),
    a parameter of 9 at 0x4005."""
    masked = f"<Mask>{base64.b64encode(mask).decode()}</Mask>" if mask else ""
    given = f"<Data>{base64.b64encode(data).decode()}</Data>" if data else ""
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="251" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-0705" Name="Whole"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="4.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="16384" Size="8">{given}{masked}</AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-V" Name="V"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Value" ParameterType="{_APP}_PT-V" Text="Value" Value="9">
            <Memory CodeSegment="{_SEGMENT}" Offset="5" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs><ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" /></ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
        <ParameterRefRef RefId="{_APP}_P-1_R-1" />
      </ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]
