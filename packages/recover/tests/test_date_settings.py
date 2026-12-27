"""Dates in device memory may be incomplete or contain impossible calendar values."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import recover_parameters

_APP = "M-00FA_A-0007-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_DATE = f"{_APP}_P-1"
_REF = f"{_DATE}_R-1"
_COUNT = f"{_APP}_P-2_R-2"


def _application(*, year: bool = True) -> Application:
    xml = f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="7" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Schedule"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-D" Name="Date">
            <TypeDate Encoding="DPT 11" DisplayTheYear="{str(year).lower()}" />
          </ParameterType>
          <ParameterType Id="{_APP}_PT-N" Name="Count">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
          </ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_DATE}" Name="Start" ParameterType="{_APP}_PT-D" Text="Start" Value="2024-01-01">
            <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="Count" ParameterType="{_APP}_PT-N" Text="Count" Value="0">
            <Memory CodeSegment="{_SEGMENT}" Offset="3" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_REF}" RefId="{_DATE}" />
          <ParameterRef Id="{_COUNT}" RefId="{_APP}_P-2" />
        </ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="Schedule">
        <ParameterRefRef RefId="{_REF}" />
        <ParameterRefRef RefId="{_COUNT}" />
      </ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _device(application: Application, date: str) -> dict[str, bytes]:
    ui = application.dynamic_ui()
    assert ui is not None
    ui.set_parameter_ref(_REF, date)
    ui.set_parameter_ref(_COUNT, "7")
    return ui.encode_to_memory()


@pytest.mark.parametrize("year", [23, 100])
def test_invalid_date_is_not_recovered(year: int) -> None:
    application = _application()
    segments = _device(application, "2024-02-29")
    image = bytearray(segments[_SEGMENT])
    image[2] = year
    segments[_SEGMENT] = bytes(image)
    recovered = recover_parameters(application, segments)
    assert _REF not in recovered.values
    assert recovered.not_found == [_DATE]
    assert recovered.values[_COUNT] == "7"
    assert not recovered.complete


def test_leap_day_round_trips() -> None:
    application = _application()
    segments = _device(application, "2024-02-29")
    recovered = recover_parameters(application, segments)
    assert recovered.complete
    assert recovered.values[_REF] == "2024-02-29"
    assert _device(application, recovered.values[_REF]) == segments
