"""Value formats and labels read from KNX master data."""

from types import SimpleNamespace

from xknxeditor.app.dpt_formats import (
    BitFormat,
    CompositeFormat,
    EnumFormat,
    FieldFormat,
    NumberFormat,
    SubtypeFormat,
    cached_master_formats,
    cached_master_names,
)
from xknxeditor.prod import parse_master_xml


def test_master_formats_and_referenced_fields() -> None:
    master = parse_master_xml(b"""
    <KNX xmlns="http://knx.org/xml/project/23">
      <MasterData Id="MD-1" Version="308" Signature="">
        <DatapointTypes>
          <DatapointType Id="DPT-99" Number="99" Name="99.xxx" Text="Mode" SizeInBit="8">
            <DatapointSubtypes>
              <DatapointSubtype Id="DPST-99-1" Number="1" Name="Mode" Text="fan mode">
                <Format>
                  <Enumeration Id="mode" Width="8">
                    <EnumValue Id="auto" Value="0" Text="auto"/>
                    <EnumValue Id="boost" Value="7" Text="boost"/>
                  </Enumeration>
                </Format>
              </DatapointSubtype>
              <DatapointSubtype Id="DPST-99-2" Number="2" Name="Speed">
                <Format><UnsignedInteger Id="speed" Width="8" Unit="%" Coefficient="0.5"/></Format>
              </DatapointSubtype>
            </DatapointSubtypes>
          </DatapointType>
          <DatapointType Id="DPT-100" Number="100" Name="100.xxx" SizeInBit="16">
            <DatapointSubtypes>
              <DatapointSubtype Id="DPST-100-1" Number="1" Name="Fan">
                <Format><RefType RefId="mode"/><RefType RefId="speed"/></Format>
              </DatapointSubtype>
            </DatapointSubtypes>
          </DatapointType>
        </DatapointTypes>
      </MasterData>
    </KNX>""")
    assert cached_master_names(master) == {"DPT-99": "Mode", "DPST-99-1": "fan mode"}
    formats = cached_master_formats(master)
    assert formats["DPST-99-1"] == EnumFormat({0: "auto", 7: "boost"})
    assert formats["DPST-99-2"] == NumberFormat("%", 0.5)
    assert formats["DPT-99"] == CompositeFormat((FieldFormat("unsigned", 8),))
    assert formats["DPT-100"] == SubtypeFormat("DPST-100-1")
    assert formats["DPST-100-1"] == CompositeFormat(
        (
            FieldFormat("enum", 8, texts=((0, "auto"), (7, "boost"))),
            FieldFormat("unsigned", 8, unit="%", coefficient=0.5),
        )
    )


def _master(number: int, content: str) -> object:
    return parse_master_xml(
        f"""
    <KNX xmlns="http://knx.org/xml/project/23">
      <MasterData Id="MD-1" Version="308" Signature="">
        <DatapointTypes>
          <DatapointType Id="DPT-{number}" Number="{number}" Name="x" Text="type {number}" SizeInBit="16">
            <DatapointSubtypes>{content}</DatapointSubtypes>
          </DatapointType>
        </DatapointTypes>
      </MasterData>
    </KNX>""".encode()
    )


def _subtype(number: int, content: str, *, default: bool = False) -> str:
    marked = ' Default="true"' if default else ""
    return (
        f'<DatapointSubtype Id="DPST-9{number // 10}-{number}" Number="{number}" '
        f'Name="s" Text="s{number}"{marked}><Format>{content}</Format></DatapointSubtype>'
    )


def test_every_kind_of_field() -> None:
    bit = '<Bit Id="b" Cleared="off" Set="on"/>'
    signed = (
        '<SignedInteger Id="s" Width="16" Unit="ms" Coefficient="10" '
        'MinInclusive="-5" MaxInclusive="5"/>'
    )
    number = '<Float Id="f" Width="16" Unit="K" MinValue="-1.5" MaxValue="2.5"/>'
    text = '<String Id="t" Width="112" Encoding="us-ascii"/>'
    contents = [bit, signed, number, text, f'{bit}<Reserved Width="7"/>{signed}']
    master = _master(
        90, "".join(_subtype(i, content) for i, content in enumerate(contents, 1))
    )
    formats = cached_master_formats(master)
    assert formats["DPST-90-1"] == BitFormat("off", "on")
    assert formats["DPST-90-2"] == NumberFormat("ms", 10.0, signed=True)
    assert formats["DPST-90-3"] == NumberFormat("K")
    string = FieldFormat("string", 112, encoding="us-ascii")
    assert formats["DPST-90-4"] == CompositeFormat((string,))
    assert formats["DPST-90-5"] == CompositeFormat(
        (
            FieldFormat("bit", 1, cleared="off", set="on"),
            FieldFormat("reserved", 7),
            FieldFormat(
                "signed", 16, unit="ms", coefficient=10.0, minimum=-5.0, maximum=5.0
            ),
        )
    )
    # The subtypes differ in their layout: a number of the main type's size.
    assert formats["DPT-90"] == CompositeFormat((FieldFormat("unsigned", 16),))


def test_a_main_type_is_like_its_default_subtype_or_what_all_share() -> None:
    ascii_text = '<String Id="a" Width="112" Encoding="us-ascii"/>'
    latin_text = '<String Id="l" Width="112" Encoding="iso-8859-1"/>'
    shared = _master(90, _subtype(1, ascii_text) + _subtype(2, latin_text))
    string = FieldFormat("string", 112, encoding="iso-8859-1")
    assert cached_master_formats(shared)["DPT-90"] == CompositeFormat((string,))
    default = _master(
        90, _subtype(1, ascii_text) + _subtype(2, latin_text, default=True)
    )
    assert cached_master_formats(default)["DPT-90"] == SubtypeFormat("DPST-90-2")


def test_a_field_that_refers_to_nothing_is_left_out() -> None:
    master = _master(90, _subtype(1, '<RefType RefId="missing"/>'))
    assert "DPST-90-1" not in cached_master_formats(master)


def test_no_master_data() -> None:
    assert cached_master_formats(None) == {}
    assert cached_master_names(None) == {}
    for master in (
        object(),
        SimpleNamespace(raw=SimpleNamespace(datapoint_types=None)),
    ):
        assert cached_master_formats(master) == {}
        assert cached_master_names(master) == {}


def test_other_master_data_replaces_what_was_read() -> None:
    # Each one is gone before the next is read, which may then lie where it was in memory.
    for number in range(20, 40):
        assert cached_master_names(_master(number, "")) == {
            f"DPT-{number}": f"type {number}"
        }
        assert set(cached_master_formats(_master(number, ""))) == {f"DPT-{number}"}
