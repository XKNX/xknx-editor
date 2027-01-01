"""HSV colours can reproduce the stored octets, decimal numbers come back as they were set. A date
missing its year cannot be recovered."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import recover_parameters
from xknxeditor.recover.recover import seed_dynamic_ui

_APP = "M-00FA_A-0007-01-0000"
_REF = f"{_APP}_P-1_R-1"
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="7" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Schedule"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-C" Name="Setting">
                <TypeColor Space="HSV" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Setting" ParameterType="{_APP}_PT-C" Text="Setting" Value="#000000">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_REF}" RefId="{_APP}_P-1" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{_REF}" />
              </ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _device(application: Application, value: str) -> dict[str, bytes]:
    ui = seed_dynamic_ui(application, {_REF: value})
    assert ui is not None
    return {key: bytes(data) for key, data in ui.encode_to_memory().items()}


@pytest.mark.parametrize("colour", ["#0029C8", "#02B87E", "#E6B180", "#FFFFFF"])
def test_the_colour_read_writes_the_octets_of_the_device(
    application: Application, colour: str
) -> None:
    device = _device(application, colour)
    recovered = recover_parameters(application, device)
    assert recovered.complete
    assert recovered.unknown == []
    assert _device(application, recovered.values[_REF]) == device


def test_a_date_without_a_year_stays_unrecoverable_when_the_image_differs() -> None:
    xml = _XML.replace(
        '<TypeColor Space="HSV" />',
        '<TypeDate Encoding="DPT 11" DisplayTheYear="false" />',
    ).replace("#000000", "2024-01-01")
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    segments = _device(app, "2024-02-29")
    assert segments == _device(app, "2020-02-29")
    recovered = recover_parameters(app, segments)
    assert _REF not in recovered.values
    assert recovered.unrecoverable == [f"{_APP}_P-1"]
    assert recovered.not_found == []
    assert not recovered.complete


@pytest.mark.parametrize(
    ("encoding", "value"),
    [
        ("DPT 9", "5.6"),
        ("DPT 9", "19.4"),
        ("DPT 9", "21.0"),
        ("IEEE-754 Single", "0.22"),
        ("IEEE-754 Single", "21.5"),
    ],
)
def test_a_decimal_number_is_read_back_as_it_was_set(encoding: str, value: str) -> None:
    xml = _XML.replace(
        '<TypeColor Space="HSV" />',
        f'<TypeFloat Encoding="{encoding}" minInclusive="0" maxInclusive="100" />',
    ).replace("#000000", "1.0")
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    device = _device(app, value)
    recovered = recover_parameters(app, device)
    assert recovered.values[_REF] == value
    assert recovered.complete
    assert _device(app, recovered.values[_REF]) == device
