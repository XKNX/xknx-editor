"""The bytes a result counts as differing from the device are listed with their place, both
values and what is stored there: a setting of the user, or a fixed value of the product. The
counts and ``complete`` stay what they are."""

from __future__ import annotations

import pytest

import xknxeditor.recover.parameters as parameters
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.parser_v2.allocator import AllocatorOverflow
from xknxeditor.recover.differences import DifferingByte
from xknxeditor.recover.parameters import RecoveredParameters, recover_parameters

_APP = "M-00FA_A-0101-01-0000"
_SEGMENT = f"{_APP}_AS-5000"
_MODULE = f"{_APP}_MD-1"


def _memory(number: int, name: str, text: str, size: int, value: int, at: str) -> str:
    """A hidden parameter stored at the offset and bit offset ``at``."""
    offset, bit = at.split(".")
    return (
        f'<Parameter Id="{_APP}_P-{number}" Name="{name}" ParameterType="{_APP}_PT-{size}"'
        f' Text="{text}" Access="None" Value="{value}"><Memory CodeSegment="{_SEGMENT}"'
        f' Offset="{offset}" BitOffset="{bit}" /></Parameter>'
    )


_PARAMETERS = (
    f'<Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-Mode" Text="Operating mode"'
    f' Value="0"><Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" /></Parameter>'
    # 1: a marker, 2: an identification, 3: two on bits of their own, 4: two for one another,
    # 5: a hidden one beside a setting.
    + _memory(2, "ETS-Download", "", 8, 255, "1.0")
    + _memory(3, "Ident", "Software", 8, 0x35, "2.0")
    + _memory(4, "High", "", 4, 5, "3.0")
    + _memory(5, "Low", "", 4, 6, "3.4")
    + _memory(6, "VariantA", "", 8, 0x11, "4.0")
    + _memory(7, "VariantB", "", 8, 0x22, "4.0")
    + _memory(8, "Marker", "", 4, 9, "5.0")
    + f'<Parameter Id="{_APP}_P-9" Name="Level" ParameterType="{_APP}_PT-Level" Text="Level"'
    f' Value="1"><Memory CodeSegment="{_SEGMENT}" Offset="5" BitOffset="4" /></Parameter>'
)
_REFS = "".join(
    f'<ParameterRef Id="{_APP}_P-{n}_R-{n}" RefId="{_APP}_P-{n}" />'
    for n in range(1, 10)
)
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="257" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-0701" Name="Differing bytes"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="20480" Size="8"><Data>AAAAAAAAAAA=</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-Mode" Name="Mode"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="1" /></ParameterType>
          <ParameterType Id="{_APP}_PT-Level" Name="Level"><TypeNumber SizeInBit="4" Type="unsignedInt" minInclusive="0" maxInclusive="3" /></ParameterType>
          <ParameterType Id="{_APP}_PT-8" Name="Byte"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
          <ParameterType Id="{_APP}_PT-4" Name="Nibble"><TypeNumber SizeInBit="4" Type="unsignedInt" minInclusive="0" maxInclusive="15" /></ParameterType>
        </ParameterTypes>
        <Parameters>{_PARAMETERS}</Parameters>
        <ParameterRefs>{_REFS}</ParameterRefs>
      </Static>
      <ModuleDefs>
        <ModuleDef Id="{_MODULE}" Name="Channel">
          <Arguments><Argument Id="{_MODULE}_A-1" Name="Offset" /><Argument Id="{_MODULE}_A-2" Name="Name" Type="Text" /></Arguments>
          <Static>
            <Parameters>
              <Parameter Id="{_MODULE}_P-1" Name="Delay" ParameterType="{_APP}_PT-Mode" Text="{{{{Name}}}}: delay" Value="0">
                <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" BaseOffset="{_MODULE}_A-1" />
              </Parameter>
            </Parameters>
            <ParameterRefs><ParameterRef Id="{_MODULE}_P-1_R-1" RefId="{_MODULE}_P-1" /></ParameterRefs>
          </Static>
          <Dynamic><ParameterBlock Id="{_MODULE}_PB-1" Text="Channel"><ParameterRefRef RefId="{_MODULE}_P-1_R-1" /></ParameterBlock></Dynamic>
        </ModuleDef>
      </ModuleDefs>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            {"".join(f'<ParameterRefRef RefId="{_APP}_P-{n}_R-{n}" />' for n in (1, 2, 3, 4, 5, 8, 9))}
            <choose ParamRefId="{_APP}_P-1_R-1">
              <when test="0"><ParameterRefRef RefId="{_APP}_P-6_R-6" /></when>
              <when test="1"><ParameterRefRef RefId="{_APP}_P-7_R-7" /></when>
            </choose>
          </ParameterBlock>
          <Module Id="{_MODULE}_M-1" RefId="{_MODULE}">
            <NumericArg RefId="{_MODULE}_A-1" Value="6" />
            <TextArg Id="{_MODULE}_M-1_TA-2" RefId="{_MODULE}_A-2" Value="Channel A" />
          </Module>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""
# What a download of the default values leaves there.
_FITS = bytes([0, 0xFF, 0x35, 0x56, 0x11, 0x91, 0, 0])


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _recover(
    application: Application, changed: dict[int, int] | None = None
) -> RecoveredParameters:
    memory = bytearray(_FITS)
    for offset, value in (changed or {}).items():
        memory[offset] = value
    return recover_parameters(application, {_SEGMENT: bytes(memory)})


def test_a_device_that_fits_lists_nothing(application: Application) -> None:
    recovered = _recover(application)
    assert recovered.complete
    assert recovered.differences == ()
    assert recovered.unlocated_bytes == 0


@pytest.mark.parametrize(
    ("offset", "device", "planned", "names", "setting"),
    [
        pytest.param(0, 7, 0, ("Operating mode",), True, id="no value of a setting"),
        pytest.param(1, 0, 0xFF, ("ETS-Download",), False, id="marker"),
        pytest.param(2, 0x36, 0x35, ("Software",), False, id="identification"),
        pytest.param(3, 0x5F, 0x56, ("High", "Low"), False, id="bits of their own"),
        pytest.param(4, 0x33, 0x11, ("VariantA", "VariantB"), True, id="variants"),
        pytest.param(5, 0xA1, 0x91, ("Marker", "Level"), True, id="beside a setting"),
        pytest.param(6, 9, 0, ("Channel A: delay",), True, id="module instance"),
    ],
)
def test_a_differing_byte_is_listed_with_what_is_stored_there(
    application: Application,
    offset: int,
    device: int,
    planned: int,
    names: tuple[str, ...],
    setting: bool,
) -> None:
    recovered = _recover(application, {offset: device})
    # The counts tell what they told before the places were kept.
    assert not recovered.complete
    assert (recovered.differing_bytes, recovered.differing_objects) == (1, 0)
    assert recovered.unlocated_bytes == 0
    assert recovered.differences == (
        DifferingByte(
            offset=offset,
            device=device,
            planned=planned,
            segment_id=_SEGMENT,
            address=0x5000 + offset,
            parameters=names,
            setting=setting,
        ),
    )


def test_several_bytes_are_listed_in_the_order_of_the_memory(
    application: Application,
) -> None:
    recovered = _recover(application, {6: 9, 1: 0, 2: 0})
    assert recovered.differing_bytes == 3
    assert [found.offset for found in recovered.differences] == [1, 2, 6]


def test_a_layout_that_cannot_be_compared_has_no_known_places(
    application: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    def overflow(*_args: object, **_kwargs: object) -> RecoveredParameters:
        raise AllocatorOverflow("too many", "L-1", None)

    monkeypatch.setattr(parameters, "_refine_fixed", overflow)
    recovered = _recover(application)
    assert not recovered.complete
    assert recovered.differing_bytes == 1
    assert recovered.differences == ()
    assert recovered.unlocated_bytes == 1
