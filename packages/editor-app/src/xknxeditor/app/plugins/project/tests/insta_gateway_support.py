"""A Gira / Insta DALI gateway without lamps, as a new one is, with parameters of its products."""

from __future__ import annotations

from typing import Any

from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    UNASSIGNED_LONG_ADDRESS,
    UNUSED_TYPE_BYTE,
)

SINGLES = 3
GROUPS = 3
_SENSOR_INSTANCES = MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE


def long_addresses(addresses: dict[int, int] | None = None) -> str:
    """The stored table with these long addresses by short address, the others free."""
    table = [UNASSIGNED_LONG_ADDRESS] * 64
    for short_address, address in (addresses or {}).items():
        table[short_address] = address
    return encode_ibn_b64(encode_long_addresses(table))


def device_types(types: dict[int, list[int]] | None = None) -> str:
    return encode_ibn_b64(
        encode_device_types_table([(types or {}).get(sa, []) for sa in range(64)])
    )


def group_members(groups: dict[int, tuple[int, ...]] | None = None) -> str:
    return encode_ibn_b64(encode_group_assignments(groups or {}))


def _line(app_id: str, line: int, *, switched: bool) -> tuple[str, str, str, str, str]:
    """Parameters, references, module definition, shown parameters and modules of a DALI line. With
    ``switched`` the short address of a single device is only shown while the device is on."""
    s = f"S{line + 1}"
    base = 1000 * (line + 1)
    parameters: list[str] = []
    refs: list[str] = []
    shown: list[str] = []

    def add(
        number: int, name: str, kind: str, value: str, tag: str = "", access: str = ""
    ) -> str:
        parameters.append(
            f'<Parameter Id="{app_id}_P-{number}" Name="{name}" Text="{name}" '
            f'Value="{value}" ParameterType="{app_id}_PT-{kind}" {access}/>'
        )
        ref = f"{app_id}_P-{number}_R-{number}"
        refs.append(
            f'<ParameterRef Id="{ref}" RefId="{app_id}_P-{number}" Tag="{tag}"/>'
        )
        shown.append(f'<ParameterRefRef RefId="{ref}"/>')
        return ref

    add(base + 1, f"_IBN_{s}_Projekt ID", "Raw", encode_ibn_b64(bytes(6)))
    add(base + 2, f"_IBN_{s}_Langadressen", "Raw", long_addresses())
    add(base + 3, f"_IBN_{s}_Gruppenzuordnungen", "Raw", group_members())
    add(base + 4, f"_IBN_{s}_Gerätetypen", "Raw", device_types())
    add(base + 5, f"_IBN_{s}_Gerätetypen Sub", "Raw", device_types())
    add(base + 6, f"_IBN_{s}_Sensoren Langadressen", "Raw", long_addresses())
    unused = encode_ibn_b64(bytes([UNUSED_TYPE_BYTE]) * _SENSOR_INSTANCES)
    add(base + 7, f"_IBN_{s}_Sensoren Instanztypen", "Raw", unused)
    subinfo = encode_ibn_b64(bytes(2 * _SENSOR_INSTANCES))
    add(base + 8, f"_IBN_{s}_Sensoren Subinfo", "Raw", subinfo)
    # Beside the tables, but a setting of the line.
    add(base + 9, f"_IBN_{s}_Mehrfachgruppen", "Num", "0", ("90025", "120025")[line])
    add(base + 10, f"_Allg_{s}_Adressierungsart", "Num", "3")
    singles = add(base + 11, f"_Allg_{s}_Anzahl Geräte", "Num", "2")
    groups = add(base + 12, f"_Allg_{s}_Anzahl Gruppen", "Num", "2")
    for slot in range(1, 4):
        ecg, sensor = ("9", "12")[line], ("41", "51")[line]
        add(
            base + 20 + slot,
            "_Allg_IBN Bezeichnung EVG",
            "Text",
            "",
            f"{ecg}{slot:02}14",
        )
        add(
            base + 30 + slot,
            "_IBN_Sensoren Bezeichnung",
            "Text",
            "",
            f"{sensor}{slot:02}05",
        )
    for device in range(1, SINGLES + 1):
        before = len(shown)
        name = f"_Allg_{s}_E{device}_Kurzadresse"
        add(base + 40 + device, name, "SA", str(device))
        add(base + 50 + device, f"{name} (Adr. 0)", "SA0", "0")
        # The highest bit of the octet with the short address.
        status = f"_IBN_{s}_E{device}_Status Zuordnung"
        add(base + 60 + device, status, "Num", "0", access='Access="None" ')
        if switched:
            shown[before:] = [
                f'<choose ParamRefId="{singles}"><when test="&gt;={device}">'
                f"{''.join(shown[before:])}</when></choose>"
            ]

    md = f"{app_id}_MD-{line + 1}"
    assigns = "".join(
        f'<when test="{device}"><Assign TargetParamRefRef="{md}_P-3_R-3" '
        f'SourceParamRefRef="{app_id}_P-{base + 40 + device}_R-{base + 40 + device}"/></when>'
        for device in range(1, SINGLES + 1)
    )
    module = f"""<ModuleDef Id="{md}" Name="ModuleDef_{s}_GruppeGerät">
      <Arguments><Argument Id="{md}_A-3" Name="NO"/><Argument Id="{md}_A-7" Name="SINGLE"/><Argument Id="{md}_A-9" Name="OBJECT"/></Arguments>
      <Static>
        <Parameters>
          <Parameter Id="{md}_P-1" Name="_K_A_Bezeichnung" Text="Name" Value="" ParameterType="{app_id}_PT-Text"/>
          <Parameter Id="{md}_P-2" Name="_K_A_Gruppentyp" Text="Scope" Value="0" ParameterType="{app_id}_PT-Num"/>
          <Parameter Id="{md}_P-3" Name="_K_A_Kurzadresse" Text="SA" Access="Read" Value="1" ParameterType="{app_id}_PT-SA"/>
          <Parameter Id="{md}_P-4" Name="_K_No" Text="No" Access="None" Value="0" BaseValue="{md}_A-3" ParameterType="{app_id}_PT-Num"/>
          <Parameter Id="{md}_P-5" Name="_K_Single" Text="Single" Access="None" Value="0" BaseValue="{md}_A-7" ParameterType="{app_id}_PT-Num"/>
          <Parameter Id="{md}_P-6" Name="_K_A_Kurzadresse Text" Text="SA text" Access="None" Value="1" ParameterType="{app_id}_PT-Text"/>
          <Parameter Id="{md}_P-7" Name="_K_A_Bezeichnung zusammengesetzt" Text="Full name" Access="None" Value="1 " ParameterType="{app_id}_PT-Text"/>
        </Parameters>
        <ParameterRefs>
          {"".join(f'<ParameterRef Id="{md}_P-{n}_R-{n}" RefId="{md}_P-{n}"/>' for n in range(1, 8))}
        </ParameterRefs>
        <ComObjects><ComObject Id="{md}_O-0-1" Name="Switch" Text="Switch" Number="0"
          BaseNumber="{md}_A-9" FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled"
          WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Disabled"
          UpdateFlag="Disabled" ReadOnInitFlag="Disabled"/></ComObjects>
        <ComObjectRefs><ComObjectRef Id="{md}_O-0-1_R-1" RefId="{md}_O-0-1"
          Text="Switch {{{{0}}}}" TextParameterRefId="{md}_P-7_R-7"/></ComObjectRefs>
        <ParameterCalculations>
          <ParameterCalculation Id="{md}_PC-1" Name="Texts" Language="JavaScript">
            <RLTransformation></RLTransformation>
            <LRTransformation>text = "" + address; full = address + " " + name</LRTransformation>
            <LParameters>
              <ParameterRefRef RefId="{md}_P-3_R-3" AliasName="address"/>
              <ParameterRefRef RefId="{md}_P-1_R-1" AliasName="name"/>
            </LParameters>
            <RParameters>
              <ParameterRefRef RefId="{md}_P-6_R-6" AliasName="text"/>
              <ParameterRefRef RefId="{md}_P-7_R-7" AliasName="full"/>
            </RParameters>
          </ParameterCalculation>
        </ParameterCalculations>
      </Static>
      <Dynamic>
        <ParameterBlock Id="{md}_PB-1" Text="Channel">
          {"".join(f'<ParameterRefRef RefId="{md}_P-{n}_R-{n}"/>' for n in range(1, 8))}
          <choose ParamRefId="{md}_P-5_R-5"><when test="1">
            <choose ParamRefId="{md}_P-4_R-4">{assigns}</choose>
          </when></choose>
          <ComObjectRefRef RefId="{md}_O-0-1_R-1"/>
        </ParameterBlock>
      </Dynamic>
    </ModuleDef>"""

    def channels(count_ref: str, first: int, count: int, single: int) -> str:
        return "".join(
            f'<choose ParamRefId="{count_ref}"><when test="&gt;={n}">'
            f'<Module Id="{md}_M-{first + n}" RefId="{md}">'
            f'<NumericArg RefId="{md}_A-3" Value="{n}"/>'
            f'<NumericArg RefId="{md}_A-7" Value="{single}"/>'
            f'<NumericArg RefId="{md}_A-9" Value="{100 * line + first + n}"/></Module></when></choose>'
            for n in range(1, count + 1)
        )

    modules = channels(singles, 0, SINGLES, 1) + channels(groups, 32, GROUPS, 0)
    return "".join(parameters), "".join(refs), module, "".join(shown), modules


def _exchange(app_id: str) -> tuple[str, str, str, str]:
    """Parameters, references, calculation and shown parameters of the texts about the first
    single device, as on the page to exchange one."""
    names = ("_Allg_Ex_Kurzadresse Text", "_Allg_Bezeichnung zusammengesetzt")
    texts = {8001: (names[0], "1"), 8002: (names[1], "1 ")}
    calculation = f"""<ParameterCalculation Id="{app_id}_PC-1" Name="Texts" Language="JavaScript">
      <RLTransformation></RLTransformation>
      <LRTransformation>text = "" + address; full = address + " " + name</LRTransformation>
      <LParameters>
        <ParameterRefRef RefId="{app_id}_P-1041_R-1041" AliasName="address"/>
        <ParameterRefRef RefId="{app_id}_P-1021_R-1021" AliasName="name"/>
      </LParameters>
      <RParameters>
        <ParameterRefRef RefId="{app_id}_P-8001_R-8001" AliasName="text"/>
        <ParameterRefRef RefId="{app_id}_P-8002_R-8002" AliasName="full"/>
      </RParameters>
    </ParameterCalculation>"""
    return (
        "".join(
            f'<Parameter Id="{app_id}_P-{n}" Name="{name}" Text="{name}" Access="None" '
            f'Value="{value}" ParameterType="{app_id}_PT-Text"/>'
            for n, (name, value) in texts.items()
        ),
        "".join(
            f'<ParameterRef Id="{app_id}_P-{n}_R-{n}" RefId="{app_id}_P-{n}"/>'
            for n in texts
        ),
        calculation,
        "".join(f'<ParameterRefRef RefId="{app_id}_P-{n}_R-{n}"/>' for n in texts),
    )


def _scene_module(app_id: str) -> str:
    """Another module with a composed name, here one the user enters."""
    md = f"{app_id}_MD-9"
    return f"""<ModuleDef Id="{md}" Name="ModuleDef_Szene">
      <Static>
        <Parameters><Parameter Id="{md}_P-1" Name="_K_A_Bezeichnung zusammengesetzt" Text="Name"
            Value="" ParameterType="{app_id}_PT-Text"/></Parameters>
        <ParameterRefs><ParameterRef Id="{md}_P-1_R-1" RefId="{md}_P-1"/></ParameterRefs>
      </Static>
      <Dynamic><ParameterBlock Id="{md}_PB-1" Text="Scene">
        <ParameterRefRef RefId="{md}_P-1_R-1"/>
      </ParameterBlock></Dynamic>
    </ModuleDef>"""


def insta_gateway_app(lines: int, *, switched: bool = False) -> Any:
    """The application of the Gira 2111 (one DALI line) or 2112 (two), ``switched`` as in
    :func:`_line`."""
    from xknxeditor.prod.application import parse_application_xml

    app_id = f"M-0008_A-{'C031' if lines == 1 else 'C030'}-22-0000"
    parts = [_line(app_id, line, switched=switched) for line in range(lines)]
    parameters, refs, modules, shown, instances = map("".join, zip(*parts, strict=True))
    ex_parameters, ex_refs, calculation, ex_shown = _exchange(app_id)

    def number(name: str, low: int, high: int) -> str:
        return (
            f'<ParameterType Id="{app_id}_PT-{name}" Name="{name}"><TypeNumber SizeInBit="8" '
            f'Type="unsignedInt" minInclusive="{low}" maxInclusive="{high}"/></ParameterType>'
        )

    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1"><ManufacturerData>
<Manufacturer RefId="M-0008"><ApplicationPrograms>
<ApplicationProgram Id="{app_id}" Name="DALI Gateway Colour" ApplicationNumber="49200"
    ApplicationVersion="34" ProgramType="ApplicationProgram" MaskVersion="MV-07B0"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
  <Static>
    <Code/>
    <ParameterTypes>
      <ParameterType Id="{app_id}_PT-Raw" Name="Raw"><TypeRawData MaxSize="2048"/></ParameterType>
      <ParameterType Id="{app_id}_PT-Text" Name="Text"><TypeText SizeInBit="320"/></ParameterType>
      {number("Num", 0, 255)}{number("SA", 1, 64)}{number("SA0", 0, 64)}
    </ParameterTypes>
    <Parameters>{parameters}{ex_parameters}</Parameters>
    <ParameterRefs>{refs}{ex_refs}</ParameterRefs>
    <ParameterCalculations>{calculation}</ParameterCalculations>
  </Static>
  <ModuleDefs>{modules}{_scene_module(app_id)}</ModuleDefs>
  <Dynamic><ChannelIndependentBlock>
    <ParameterBlock Id="{app_id}_PB-1" Text="General">{shown}{ex_shown}</ParameterBlock>{instances}
    <Module Id="{app_id}_MD-9_M-1" RefId="{app_id}_MD-9"/>
  </ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-0008")[0]
