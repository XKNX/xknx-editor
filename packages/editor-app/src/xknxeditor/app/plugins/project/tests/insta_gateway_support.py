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


def _line(app_id: str, line: int) -> tuple[str, str, str, str, str]:
    """Parameters, references, module definition, shown parameters and modules of a DALI line."""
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
        name = f"_Allg_{s}_E{device}_Kurzadresse"
        add(base + 40 + device, name, "SA", str(device))
        add(base + 50 + device, f"{name} (Adr. 0)", "SA0", "0")

    md = f"{app_id}_MD-{line + 1}"
    assigns = "".join(
        f'<when test="{device}"><Assign TargetParamRefRef="{md}_P-3_R-3" '
        f'SourceParamRefRef="{app_id}_P-{base + 40 + device}_R-{base + 40 + device}"/></when>'
        for device in range(1, SINGLES + 1)
    )
    module = f"""<ModuleDef Id="{md}" Name="ModuleDef_{s}_GruppeGerät">
      <Arguments><Argument Id="{md}_A-3" Name="NO"/><Argument Id="{md}_A-7" Name="SINGLE"/></Arguments>
      <Static>
        <Parameters>
          <Parameter Id="{md}_P-1" Name="_K_A_Bezeichnung" Text="Name" Value="" ParameterType="{app_id}_PT-Text"/>
          <Parameter Id="{md}_P-2" Name="_K_A_Gruppentyp" Text="Scope" Value="0" ParameterType="{app_id}_PT-Num"/>
          <Parameter Id="{md}_P-3" Name="_K_A_Kurzadresse" Text="SA" Access="Read" Value="1" ParameterType="{app_id}_PT-SA"/>
          <Parameter Id="{md}_P-4" Name="_K_No" Text="No" Access="None" Value="0" BaseValue="{md}_A-3" ParameterType="{app_id}_PT-Num"/>
          <Parameter Id="{md}_P-5" Name="_K_Single" Text="Single" Access="None" Value="0" BaseValue="{md}_A-7" ParameterType="{app_id}_PT-Num"/>
        </Parameters>
        <ParameterRefs>
          {"".join(f'<ParameterRef Id="{md}_P-{n}_R-{n}" RefId="{md}_P-{n}"/>' for n in range(1, 6))}
        </ParameterRefs>
      </Static>
      <Dynamic>
        <ParameterBlock Id="{md}_PB-1" Text="Channel">
          {"".join(f'<ParameterRefRef RefId="{md}_P-{n}_R-{n}"/>' for n in range(1, 6))}
          <choose ParamRefId="{md}_P-5_R-5"><when test="1">
            <choose ParamRefId="{md}_P-4_R-4">{assigns}</choose>
          </when></choose>
        </ParameterBlock>
      </Dynamic>
    </ModuleDef>"""

    def channels(count_ref: str, first: int, count: int, single: int) -> str:
        return "".join(
            f'<choose ParamRefId="{count_ref}"><when test="&gt;={n}">'
            f'<Module Id="{md}_M-{first + n}" RefId="{md}">'
            f'<NumericArg RefId="{md}_A-3" Value="{n}"/>'
            f'<NumericArg RefId="{md}_A-7" Value="{single}"/></Module></when></choose>'
            for n in range(1, count + 1)
        )

    modules = channels(singles, 0, SINGLES, 1) + channels(groups, 32, GROUPS, 0)
    return "".join(parameters), "".join(refs), module, "".join(shown), modules


def insta_gateway_app(lines: int) -> Any:
    """The application of the Gira 2111 (one DALI line) or 2112 (two)."""
    from xknxeditor.prod.application import parse_application_xml

    app_id = f"M-0008_A-{'C031' if lines == 1 else 'C030'}-22-0000"
    parts = [_line(app_id, line) for line in range(lines)]
    parameters, refs, modules, shown, instances = map("".join, zip(*parts, strict=True))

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
    <Parameters>{parameters}</Parameters>
    <ParameterRefs>{refs}</ParameterRefs>
  </Static>
  <ModuleDefs>{modules}</ModuleDefs>
  <Dynamic><ChannelIndependentBlock>
    <ParameterBlock Id="{app_id}_PB-1" Text="General">{shown}</ParameterBlock>{instances}
  </ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-0008")[0]
