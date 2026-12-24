"""The members of a union that are hidden while another one is shown: a download writes their
octets with the segment's data, as it does for a hidden parameter of its own and for a union
with no member shown. Otherwise the values of the operating mode shown before stay in the
device after a partial download."""

from __future__ import annotations

import re

import pytest

from xknxeditor.prod.application import Application, parse_application_xml

APP = "M-00FA_A-00F6-01-0000"
MD = f"{APP}_MD-1"
SEGMENT = f"{APP}_RS-04-00000"


def _static(prefix: str, base: str = "") -> str:
    """ "Mode" at 0; a union at 1 with "Wide" (2 octets, mode 0) and "Narrow" (the first
    octet, mode 1). The third member has no ParameterRef."""
    return f"""
          <Parameter Id="{prefix}_P-1" Name="Mode" ParameterType="{APP}_PT-B" Text="Mode" Value="0">
            <Memory CodeSegment="{SEGMENT}" Offset="0" BitOffset="0"{base} />
          </Parameter>
          <Union SizeInBit="24">
            <Memory CodeSegment="{SEGMENT}" Offset="1" BitOffset="0"{base} />
            <Parameter Id="{prefix}_UP-2" Name="Wide" ParameterType="{APP}_PT-W" Offset="0" BitOffset="0" Text="Wide" Value="4660" DefaultUnionParameter="true" />
            <Parameter Id="{prefix}_UP-3" Name="Narrow" ParameterType="{APP}_PT-B" Offset="0" BitOffset="0" Text="Narrow" Value="7" />
            <Parameter Id="{prefix}_UP-4" Name="Unused" ParameterType="{APP}_PT-B" Offset="2" BitOffset="0" Text="Unused" Value="9" />
          </Union>"""


def _refs(prefix: str) -> str:
    return "".join(
        f'<ParameterRef Id="{prefix}_{parameter}_R-{number}" RefId="{prefix}_{parameter}" />'
        for number, parameter in enumerate(("P-1", "UP-2", "UP-3"), 1)
    )


def _block(prefix: str) -> str:
    return f"""<ParameterRefRef RefId="{prefix}_P-1_R-1" />
            <choose ParamRefId="{prefix}_P-1_R-1">
              <when test="0"><ParameterRefRef RefId="{prefix}_UP-2_R-2" /></when>
              <when test="1"><ParameterRefRef RefId="{prefix}_UP-3_R-3" /></when>
            </choose>"""


def _application(
    *, module: bool, behavior: str, in_property: bool = False
) -> Application:
    modules, dynamic = "", _block(APP)
    static, refs = _static(APP), _refs(APP)
    if module:
        modules = f"""
      <ModuleDefs><ModuleDef Id="{MD}" Name="Channel">
        <Arguments><Argument Id="{MD}_A-1" Name="Base" /></Arguments>
        <Static><Parameters>{_static(MD, f' BaseOffset="{MD}_A-1"')}</Parameters>
          <ParameterRefs>{_refs(MD)}</ParameterRefs></Static>
        <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{MD}_PB-1" Text="Channel">{_block(MD)}</ParameterBlock></ChannelIndependentBlock></Dynamic>
      </ModuleDef></ModuleDefs>"""
        dynamic = f"""<Module Id="{MD}_M-1" RefId="{MD}"><NumericArg RefId="{MD}_A-1" Value="0" /></Module>"""
        static, refs = "", ""
    body = (
        dynamic
        if module
        else f'<ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="General">{dynamic}</ParameterBlock></ChannelIndependentBlock>'
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="246" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Hidden members"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><RelativeSegment Id="{SEGMENT}" Offset="0" Size="4" LoadStateMachine="4"><Data>AKqqqg==</Data></RelativeSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{APP}_PT-B" Name="B"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
          <ParameterType Id="{APP}_PT-W" Name="W"><TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="65535" /></ParameterType>
        </ParameterTypes>
        <Parameters>{static}</Parameters>
        <ParameterRefs>{refs}</ParameterRefs>
        <Options DownloadInvisibleParameters="{behavior}" />
      </Static>{modules}
      <Dynamic>{body}</Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""
    if in_property:
        xml = re.sub(
            r'<Memory CodeSegment="[^"]*" Offset="1" BitOffset="0"( BaseOffset="[^"]*")? />',
            r'<Property ObjectIndex="4" PropertyId="201" Offset="0" BitOffset="0"\1 />',
            xml,
        )
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _mode_1(application: Application, *, module: bool) -> tuple[bytes, bytes]:
    ui = application.dynamic_ui()
    assert ui is not None
    prefix = f"{MD}_M-1_MI-1" if module else APP
    ui.set_parameter_ref(f"{prefix}_P-1_R-1", "1")
    return ui.encode_to_memory_masked()[SEGMENT]


@pytest.mark.parametrize("module", [False, True])
def test_the_octets_of_a_hidden_member_are_written_from_the_data(module: bool) -> None:
    data, mask = _mode_1(
        _application(module=module, behavior="Background"), module=module
    )
    # "Narrow" holds the first octet, the second one is that of "Wide" alone. No
    # ParameterRef refers to the third member, so its octet is not written.
    assert data == bytes.fromhex("0107aaaa")
    assert mask == bytes.fromhex("ffffff00")


@pytest.mark.parametrize("module", [False, True])
@pytest.mark.parametrize("behavior", ["None", "DefaultValue"])
def test_only_the_background_writes_them(behavior: str, module: bool) -> None:
    data, mask = _mode_1(_application(module=module, behavior=behavior), module=module)
    assert data == bytes.fromhex("0107aaaa")
    assert mask == bytes.fromhex("ffff0000")


@pytest.mark.parametrize("module", [False, True])
def test_a_property_covers_the_octets_of_a_hidden_member(module: bool) -> None:
    """They keep the property's base, as those of a hidden parameter of its own."""
    ui = _application(
        module=module, behavior="Background", in_property=True
    ).dynamic_ui()
    assert ui is not None
    ui.set_parameter_ref(f"{f'{MD}_M-1_MI-1' if module else APP}_P-1_R-1", "1")
    ((_key, value),) = ui.encode_to_typed_properties_masked().items()
    assert (value.data, value.mask, value.covered) == (
        b"\x07\x00",
        b"\xff\x00",
        b"\xff\xff",
    )
