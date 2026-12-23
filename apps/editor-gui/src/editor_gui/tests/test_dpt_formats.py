"""Value formats and labels read from KNX master data."""

from editor_gui.dpt_formats import (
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
