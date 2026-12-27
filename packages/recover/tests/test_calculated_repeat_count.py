"""A shown setting the device keeps no copy of that a calculation turns into the hidden count of
a repeated module: the group objects the tables link tell it, though no instance there is yet
has their numbers.

"Number of channels" (no copy on the device) is computed into the hidden repeat count of the
channel module, one group object per channel. With one channel, the linked objects of the
second and the third have no reference at all: the repeat count of the channel's module, and
the setting it is computed from, make them.
"""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.errors import RecoverError
from xknxeditor.recover.parameters import (
    RecoveredParameters,
    RecoveryEffort,
    _shown_objects,  # pyright: ignore[reportPrivateUsage]
    recover_parameters,
)
from xknxeditor.recover.recover import seed_dynamic_ui

_APP = "M-00FA_A-0007-01-0000"
_CHANNELS = f"{_APP}_P-1_R-1"
_COUNT = f"{_APP}_P-2_R-2"
_CHANNEL = f"{_APP}_MD-1"
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="7" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Calculated repeat count"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="1" maxInclusive="8" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Channels" ParameterType="{_APP}_PT-N" Text="Number of channels" Value="1" />
              <Parameter Id="{_APP}_P-2" Name="Count" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="1" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_CHANNELS}" RefId="{_APP}_P-1" />
              <ParameterRef Id="{_COUNT}" RefId="{_APP}_P-2" />
            </ParameterRefs>
            <ParameterCalculations>
              <ParameterCalculation Id="{_APP}_PC-1" Name="Count" Language="JavaScript">
                <LRTransformation>n = c;</LRTransformation>
                <LParameters><ParameterRefRef RefId="{_CHANNELS}" AliasName="c" /></LParameters>
                <RParameters><ParameterRefRef RefId="{_COUNT}" AliasName="n" /></RParameters>
              </ParameterCalculation>
            </ParameterCalculations>
            <Allocators>
              <Allocator Id="{_APP}_L-1" Name="Objects" Start="1" maxInclusive="9" />
            </Allocators>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{_CHANNEL}" Name="Channel">
              <Arguments>
                <Argument Id="{_CHANNEL}_A-1" Name="ObjectBase" Allocates="1" />
              </Arguments>
              <Static>
                <ComObjects>
                  <ComObject Id="{_CHANNEL}_O-3-0" Name="Switch" Text="Switch" Number="0" FunctionText=""
                      ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
                      TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"
                      BaseNumber="{_CHANNEL}_A-1" />
                </ComObjects>
                <ComObjectRefs>
                  <ComObjectRef Id="{_CHANNEL}_O-3-0_R-1" RefId="{_CHANNEL}_O-3-0" />
                </ComObjectRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{_CHANNEL}_PB-1" Text="Channel">
                  <ComObjectRefRef RefId="{_CHANNEL}_O-3-0_R-1" />
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{_CHANNELS}" />
              </ParameterBlock>
              <Repeat Id="{_APP}_X-1" Name="Channels" ParameterRefId="{_COUNT}">
                <Module Id="{_CHANNEL}_M-1" RefId="{_CHANNEL}">
                  <NumericArg RefId="{_CHANNEL}_A-1" AllocatorRefId="{_APP}_L-1" />
                </Module>
              </Repeat>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


_SEGMENT = f"{_APP}_AS-0000"
_SMALL = _XML.replace('maxInclusive="9"', 'maxInclusive="2"')


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _objects(application: Application, channels: str) -> set[int]:
    ui = application.dynamic_ui()
    assert ui is not None
    ui.edit_parameter(_CHANNELS, channels)
    return _shown_objects(ui)


def test_each_channel_shows_its_object(application: Application) -> None:
    assert _objects(application, "1") == {1}
    assert _objects(application, "3") == {1, 2, 3}


def test_the_linked_objects_tell_the_number_of_channels(
    application: Application,
) -> None:
    recovered = recover_parameters(application, {}, linked_objects={1, 2, 3})
    assert recovered.complete
    assert recovered.values[_CHANNELS] == "3"
    ui = seed_dynamic_ui(application, recovered.values)
    assert ui is not None
    assert _shown_objects(ui) == {1, 2, 3}


def test_a_link_beyond_the_object_allocator_stays_unexplained() -> None:
    application = parse_application_xml(_SMALL.encode(), "M-00FA")[0]
    recovered = recover_parameters(application, {}, linked_objects={1, 2, 3})
    assert recovered.values[_CHANNELS] == "2"
    assert recovered.differing_objects == 1


def _marker(xml: str, selector: str, number: int, bit: int = 0) -> str:
    """One hidden field written with a different constant for each channel count."""
    parameter = f"{_APP}_P-{number}"
    width, first, second = (1, 0, 1) if bit else (8, 5, 6)
    return (
        xml.replace(
            "</ParameterTypes>",
            f"""
            <ParameterType Id="{_APP}_PT-M{number}" Name="Marker">
              <TypeNumber SizeInBit="{width}" Type="unsignedInt" minInclusive="0" maxInclusive="{second}" />
            </ParameterType></ParameterTypes>""",
        )
        .replace(
            "</Parameters>",
            f"""
            <Parameter Id="{parameter}" Name="Marker" Text="" Access="None" Value="{first}" ParameterType="{_APP}_PT-M{number}">
              <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="{bit}" />
            </Parameter></Parameters>""",
        )
        .replace(
            "</ParameterRefs>",
            f"""
            <ParameterRef Id="{parameter}_R-1" RefId="{parameter}" Value="{first}" />
            <ParameterRef Id="{parameter}_R-2" RefId="{parameter}" Value="{second}" />
            </ParameterRefs>""",
        )
        .replace(
            "</ParameterBlock>\n              <Repeat",
            f"""
            <choose ParamRefId="{selector}">
              <when test="1"><ParameterRefRef RefId="{parameter}_R-1" /></when>
              <when test="2"><ParameterRefRef RefId="{parameter}_R-2" /></when>
            </choose></ParameterBlock>
              <Repeat""",
        )
    )


@pytest.mark.parametrize("effort", list(RecoveryEffort))
@pytest.mark.parametrize(("byte", "links"), [(7, set[int]()), (5, {1, 2})])
def test_no_channel_count_fits_the_marker_and_links(
    effort: RecoveryEffort, byte: int, links: set[int]
) -> None:
    app = parse_application_xml(_marker(_SMALL, _CHANNELS, 3).encode(), "M-00FA")[0]
    result = recover_parameters(
        app, {_SEGMENT: bytes([byte, 0, 0, 0])}, linked_objects=links, effort=effort
    )
    assert not result.complete
    assert result.values.get(_COUNT, "1") == result.values.get(_CHANNELS, "1")
    assert result.values.get(_CHANNELS, "1") in {"1", "2"}


def _shared(*, markers: bool = False) -> Application:
    # Each count alone can grow to two, but there are only three object numbers.
    xml = _XML.replace('maxInclusive="9"', 'maxInclusive="3"').replace(
        'maxInclusive="8"', 'maxInclusive="2"'
    )
    xml = xml[: xml.index("<ParameterCalculations>")] + xml[xml.index("<Allocators>") :]
    xml = xml.replace('Text="" Access="None"', 'Text="Other channels"')
    xml = xml.replace(
        f'<ParameterRefRef RefId="{_CHANNELS}" />',
        f'<ParameterRefRef RefId="{_CHANNELS}" /><ParameterRefRef RefId="{_COUNT}" />',
    )
    repeat = xml[xml.index("<Repeat ") : xml.index("</Repeat>") + len("</Repeat>")]
    other = repeat.replace("_X-1", "_X-2").replace("_M-1", "_M-2")
    xml = xml.replace(repeat, repeat.replace(_COUNT, _CHANNELS) + other)
    if markers:
        xml = _marker(_marker(xml, _CHANNELS, 3, 1), _COUNT, 4, 2)
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def test_two_counts_share_three_object_numbers() -> None:
    result = recover_parameters(_shared(), {}, linked_objects={1, 2, 3})
    assert result.complete
    assert result.values[_CHANNELS] == "2"
    assert result.values.get(_COUNT, "1") == "1"


def test_markers_cannot_allocate_four_objects_in_three_slots() -> None:
    result = recover_parameters(_shared(markers=True), {_SEGMENT: b"\x60\0\0\0"})
    assert result.differing_bytes == 1
    assert result.values.get(_CHANNELS) != "2" or result.values.get(_COUNT) != "2"


@pytest.mark.parametrize(
    "effort", [RecoveryEffort.MEDIUM, RecoveryEffort.MAXIMUM, RecoveryEffort.UNLIMITED]
)
def test_switch_cannot_reveal_an_object_beyond_the_allocator(
    effort: RecoveryEffort,
) -> None:
    switch = f"{_APP}_P-3_R-3"
    xml = (
        _SMALL.replace(
            "</ParameterTypes>",
            f"""
        <ParameterType Id="{_APP}_PT-S" Name="Switch">
          <TypeNumber SizeInBit="1" Type="unsignedInt" minInclusive="0" maxInclusive="1" />
        </ParameterType></ParameterTypes>""",
        )
        .replace(
            "</Parameters>",
            f"""
        <Parameter Id="{_APP}_P-3" Name="Switch" ParameterType="{_APP}_PT-S" Text="Enable" Value="0" />
        </Parameters>""",
        )
        .replace(
            "</ParameterRefs>",
            f"""
        <ParameterRef Id="{switch}" RefId="{_APP}_P-3" /></ParameterRefs>""",
        )
    )
    shown = f'<ParameterRefRef RefId="{_CHANNELS}" />'
    xml = xml.replace(
        shown,
        f'<ParameterRefRef RefId="{switch}" /><choose ParamRefId="{switch}"><when test="1">{shown}</when></choose>',
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    result = recover_parameters(app, {}, linked_objects={5}, effort=effort)
    assert result.differing_objects == 1


def test_stored_channel_count_exceeds_object_capacity() -> None:
    xml = _SMALL.replace(
        'Text="Number of channels" Value="1" />',
        f'''Text="Number of channels" Value="1">
          <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" /></Parameter>''',
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    with pytest.raises(RecoverError, match="allocator"):
        recover_parameters(app, {_SEGMENT: b"\x03\0\0\0"})


def test_an_impossible_candidate_keeps_the_unexplained_link() -> None:
    app = parse_application_xml(_SMALL.encode(), "M-00FA")[0]
    result = recover_parameters(
        app,
        {},
        linked_objects={1, 5},
        parameter_candidates=({_CHANNELS: "3"}, {_CHANNELS: "1"}),
    )
    assert result.differing_objects == 1
    assert result.values.get(_CHANNELS, "1") == "1"


@pytest.mark.parametrize("candidates", [(), ({_CHANNELS: "4"},)])
def test_an_impossible_known_count_cannot_be_replaced_by_a_guess(
    candidates: tuple[dict[str, str], ...],
) -> None:
    app = parse_application_xml(_SMALL.encode(), "M-00FA")[0]
    with pytest.raises(RecoverError, match="allocator"):
        recover_parameters(
            app,
            {},
            linked_objects={1, 5},
            known_values={_CHANNELS: "3"},
            parameter_candidates=candidates,
        )


def test_a_later_candidate_can_supply_a_count_the_ui_does_not_show() -> None:
    xml = _SMALL.replace(f'<ParameterRefRef RefId="{_CHANNELS}" />', "")
    xml = xml.replace(f'ParameterRefId="{_COUNT}"', f'ParameterRefId="{_CHANNELS}"')
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    links = {1, 2}
    assert not recover_parameters(
        app, {}, linked_objects=links, effort=RecoveryEffort.FAST
    ).complete
    result = recover_parameters(
        app,
        {},
        linked_objects=links,
        effort=RecoveryEffort.FAST,
        parameter_candidates=({_CHANNELS: "3"}, {_CHANNELS: "2"}),
    )
    assert result.complete
    assert result.values[_CHANNELS] == "2"


def _two_modes(*, fixed: bool = False) -> Application:
    """The first byte is a channel count or a level. Both modes show object 1."""
    mode = f"{_APP}_P-3_R-3"
    level = f"{_APP}_P-4_R-4"
    xml = (
        _SMALL.replace(
            'Text="Number of channels" Value="1" />',
            f'''Text="Number of channels" Value="1">
          <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" /></Parameter>''',
        )
        .replace(
            "</ParameterTypes>",
            f"""
        <ParameterType Id="{_APP}_PT-M" Name="Mode">
          <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="2" />
        </ParameterType></ParameterTypes>""",
        )
        .replace(
            "</Parameters>",
            f"""
        <Parameter Id="{_APP}_P-3" Name="Mode" ParameterType="{_APP}_PT-M" Text="Mode" Value="0" />
        <Parameter Id="{_APP}_P-4" Name="Level" ParameterType="{_APP}_PT-N" Text="Level" Value="1">
          <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
        </Parameter></Parameters>""",
        )
        .replace(
            "</ParameterRefs>",
            f"""
        <ParameterRef Id="{mode}" RefId="{_APP}_P-3" />
        <ParameterRef Id="{level}" RefId="{_APP}_P-4" /></ParameterRefs>""",
        )
    )
    repeat = xml[xml.index("<Repeat ") : xml.index("</Repeat>") + len("</Repeat>")]
    module = repeat[
        repeat.index("<Module ") : repeat.index("</Module>") + len("</Module>")
    ]
    xml = xml.replace(
        f'<ParameterRefRef RefId="{_CHANNELS}" />',
        f"""
        <ParameterRefRef RefId="{mode}" />
        <choose ParamRefId="{mode}">
          <when test="1"><ParameterRefRef RefId="{_CHANNELS}" /></when>
          <when test="2"><ParameterRefRef RefId="{level}" /></when>
        </choose>""",
    ).replace(
        repeat,
        f"""
        <choose ParamRefId="{mode}">
          <when test="1">{repeat}</when>
          <when test="2">{module.replace("_M-1", "_M-2")}</when>
        </choose>""",
    )
    if fixed:
        xml = xml.replace(
            'Text="Mode" Value="0" />',
            f'Text="Mode" Access="None" Value="1"><Memory CodeSegment="{_SEGMENT}" Offset="1" BitOffset="0" /></Parameter>',
        )
    return parse_application_xml(xml.encode(), "M-00FA")[0]


@pytest.mark.parametrize("effort", list(RecoveryEffort))
def test_a_level_that_overflows_as_a_count_is_read_in_the_other_mode(
    effort: RecoveryEffort,
) -> None:
    app = _two_modes()
    settings = {f"{_APP}_P-3_R-3": "2", f"{_APP}_P-4_R-4": "8"}
    ui = seed_dynamic_ui(app, settings)
    assert ui is not None
    segments = ui.encode_to_memory()
    assert segments[_SEGMENT] == b"\x08\0\0\0"
    result = recover_parameters(app, segments, linked_objects={1}, effort=effort)
    assert result.complete
    assert settings.items() <= result.values.items()


def test_a_custom_decoder_cannot_exceed_the_allocator() -> None:
    app = parse_application_xml(_SMALL.encode(), "M-00FA")[0]
    with pytest.raises(RecoverError, match="allocator"):
        recover_parameters(
            app, {}, parameter_decoder=lambda *_: RecoveredParameters({_COUNT: "3"}, [])
        )


def test_a_calculated_count_must_follow_its_input_even_with_spare_capacity() -> None:
    app = parse_application_xml(_marker(_XML, _CHANNELS, 3).encode(), "M-00FA")[0]
    result = recover_parameters(app, {_SEGMENT: b"\x05\0\0\0"}, linked_objects={1, 2})
    assert not result.complete
    assert result.values.get(_COUNT, "1") == result.values.get(_CHANNELS, "1")


def test_a_fixed_mode_that_cannot_explain_the_image_keeps_a_partial_result() -> None:
    result = recover_parameters(
        _two_modes(fixed=True), {_SEGMENT: b"\x08\x02\0\0"}, linked_objects={1}
    )
    assert not result.complete
    assert result.values[f"{_APP}_P-4_R-4"] == "8"
