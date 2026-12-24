"""The fields a download writes tell the setting and the value of each bit: what a programming
test names its differences with."""

from __future__ import annotations

from packages.prod.tests.parser_v2.test_stored_cells import (
    _FIRST,  # pyright: ignore[reportPrivateUsage]
    _OWN,  # pyright: ignore[reportPrivateUsage]
    _SECOND,  # pyright: ignore[reportPrivateUsage]
    _SEGMENT,  # pyright: ignore[reportPrivateUsage]
    _SWITCH,  # pyright: ignore[reportPrivateUsage]
    _ui,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.encode import MemWrite, WrittenField, WrittenFields


def _places(written: WrittenFields) -> dict[tuple[str, ...], tuple[str, int, str]]:
    result: dict[tuple[str, ...], tuple[str, int, str]] = {}
    for field in written.fields:
        assert isinstance(field.write, MemWrite) and field.property_key is None
        result[field.ref_ids] = (
            field.write.seg_id,
            field.start_bit,
            field.write.value,
        )
    return result


def test_the_fields_are_those_of_the_settings_in_use() -> None:
    ui = _ui()
    assert _places(ui.written_fields()) == {
        (_OWN,): (_SEGMENT, 16, "4"),
        (_SWITCH,): (_SEGMENT, 8, "0"),
        (_FIRST,): (_SEGMENT, 0, "0"),
    }
    ui.set_parameter_ref(_SWITCH, "1")
    ui.set_parameter_ref(_SECOND, "7")
    places = _places(ui.written_fields())
    assert places[(_SECOND,)] == (_SEGMENT, 0, "7")
    assert (_FIRST,) not in places


def test_the_fields_stay_as_they_were_when_a_setting_is_edited() -> None:
    ui = _ui()
    written = ui.written_fields()
    before = _places(written)
    ui.set_parameter_ref(_SWITCH, "1")
    assert _places(written) == before


def test_the_encoded_fields_are_what_a_download_writes() -> None:
    ui = _ui()
    ui.set_parameter_ref(_OWN, "200")
    written = ui.written_fields()
    memory = ui.encode_to_memory()[_SEGMENT]
    for field in written.fields:
        raw = memory[field.start_bit // 8]
        assert (field.size_in_bit, field.written_bits) == (8, 8)
        assert written.encoded(field) == raw
        assert written.decoded(field, raw) == field.write.value


def test_a_union_member_shares_its_memory() -> None:
    written = _ui().written_fields()
    shared = {f.ref_ids[0]: written.shares_memory(f) for f in written.fields}
    assert shared == {_OWN: False, _SWITCH: False, _FIRST: True}


_APP = "M-00FA_A-00F8-01-0000"
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="248" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Raw"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_APP}_AS-0" Address="0" Size="12"><Data>AAAA</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-R" Name="R"><TypeRawData MaxSize="6" /></ParameterType>
          <ParameterType Id="{_APP}_PT-N" Name="N"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Raw" ParameterType="{_APP}_PT-R" Text="" Value="AQI=">
            <Memory CodeSegment="{_APP}_AS-0" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="Number" ParameterType="{_APP}_PT-N" Text="Number" Value="">
            <Memory CodeSegment="{_APP}_AS-0" Offset="11" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-3" Name="Level" ParameterType="{_APP}_PT-N" Text="Level" SuffixText="%" Value="5">
            <Property ObjectIndex="4" PropertyId="201" Offset="1" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_APP}_P-2_R-2" RefId="{_APP}_P-2" />
          <ParameterRef Id="{_APP}_P-3_R-3" RefId="{_APP}_P-3" Text="Dimming level" />
        </ParameterRefs>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
          <ParameterRefRef RefId="{_APP}_P-1_R-1" />
          <ParameterRefRef RefId="{_APP}_P-2_R-2" />
          <ParameterRefRef RefId="{_APP}_P-3_R-3" />
        </ParameterBlock></ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


def _raw() -> tuple[WrittenFields, WrittenField, WrittenField]:
    ui = DynamicUI(parse_application_xml(_XML.encode(), "M-00FA")[0].program)
    written = ui.written_fields()
    # The number without a value is not written.
    raw, level = written.fields
    return written, raw, level


def test_raw_data_fills_only_the_start_of_its_field() -> None:
    written, raw, _level = _raw()
    # Four octets for the length, then the data; the field has room for six.
    assert (raw.size_in_bit, raw.written_bits) == (80, 48)
    assert written.encoded(raw) == 0x00000002_0102
    assert written.decoded(raw, 0x00000003_010203_000000) == "AQID"
    # More than the field holds is no value.
    assert written.decoded(raw, 0x00000009_010203_000000) is None


def test_a_setting_in_a_property_and_how_it_is_shown() -> None:
    written, raw, level = _raw()
    assert level.property_key == (4, None, 201, 0)
    assert (level.start_bit, written.encoded(level)) == (8, 5)
    assert written.decoded(level, 101) is None
    shown = written.ui_parameter(level)
    assert (shown.label, shown.suffix, shown.value) == ("Dimming level", "%", "5")
    # Its name for one without a text.
    assert written.ui_parameter(raw).label == "Raw"
