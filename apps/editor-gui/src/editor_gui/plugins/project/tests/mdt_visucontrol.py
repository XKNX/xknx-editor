"""A made-up VisuControl device and its configuration files.

The application only shares its id and the numbering of its parameters with the product:
P-1 is the version, P-2 to P-4 hold the parts of the configuration, and P-(2n+14) and
P-(2n+15) the size and datapoint type of group object n.
"""

from typing import Any

from xknxeditor.namespaces.intermediate.application_program_t import ApplicationProgram
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.mdt.visucontrol import (
    Configuration,
    create_configuration,
    pack_json,
)

APP_ID = "M-0083_A-0180-10-0000"
CAPACITY = 4  # group objects
BLOB_SIZE = 1024
_SIZES = {1: "1 Bit", 8: "1 Byte"}


def visucontrol_application() -> ApplicationProgram:
    segment = f"{APP_ID}_RS-04-00000"
    blobs = 3 * (BLOB_SIZE + 4)
    size = 2 + blobs + 4 * CAPACITY
    parameters: list[tuple[int, str, int]] = [(1, "N", 0)]
    parameters += [(n, "B", 2 + (n - 2) * (BLOB_SIZE + 4)) for n in (2, 3, 4)]
    parameters += [(16 + i, "N", 2 + blobs + 2 * i) for i in range(2 * CAPACITY)]
    declared = refs = shown = objects = object_refs = ""
    for n, kind, offset in parameters:
        value = "" if kind == "B" else "0"
        declared += (
            f'<Parameter Id="{APP_ID}_P-{n}" Name="P{n}" Text="P{n}" '
            f'ParameterType="{APP_ID}_PT-{kind}" Value="{value}">'
            f'<Memory CodeSegment="{segment}" Offset="{offset}" BitOffset="0" />'
            "</Parameter>"
        )
        refs += f'<ParameterRef Id="{APP_ID}_P-{n}_R-{n}" RefId="{APP_ID}_P-{n}" />'
        shown += f'<ParameterRefRef RefId="{APP_ID}_P-{n}_R-{n}" />'
    for n in range(1, CAPACITY + 1):
        objects += (
            f'<ComObject Id="{APP_ID}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}" '
            'FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" '
            'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
            'UpdateFlag="Enabled" ReadOnInitFlag="Disabled" />'
        )
        choices = ""
        for bits, object_size in _SIZES.items():
            ref = f"{APP_ID}_O-{n}_R-{10 * n + bits}"
            object_refs += (
                f'<ComObjectRef Id="{ref}" RefId="{APP_ID}_O-{n}" '
                f'ObjectSize="{object_size}" />'
            )
            choices += f'<when test="{bits}"><ComObjectRefRef RefId="{ref}" /></when>'
        number = 2 * n + 14
        shown += (
            f'<choose ParamRefId="{APP_ID}_P-{number}_R-{number}">{choices}</choose>'
        )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
 <ManufacturerData><Manufacturer RefId="M-0083"><ApplicationPrograms>
  <ApplicationProgram Id="{APP_ID}" ApplicationNumber="384" ApplicationVersion="16"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Visu"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
   <Static>
    <Code><RelativeSegment Id="{segment}" Offset="0" Size="{size}" LoadStateMachine="4" /></Code>
    <ParameterTypes>
     <ParameterType Id="{APP_ID}_PT-N" Name="N">
      <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="65535" />
     </ParameterType>
     <ParameterType Id="{APP_ID}_PT-B" Name="B"><TypeRawData MaxSize="{BLOB_SIZE}" /></ParameterType>
    </ParameterTypes>
    <Parameters>{declared}</Parameters>
    <ParameterRefs>{refs}</ParameterRefs>
    <ComObjectTable>{objects}</ComObjectTable>
    <ComObjectRefs>{object_refs}</ComObjectRefs>
    <AddressTable MaxEntries="128" />
    <AssociationTable MaxEntries="128" />
    <LoadProcedures>
     <LoadProcedure MergeId="2">
      <LdCtrlRelSegment LsmIdx="4" Size="{size}" Mode="0" Fill="0" AppliesTo="full,par" />
     </LoadProcedure>
     <LoadProcedure MergeId="4">
      <LdCtrlWriteRelMem ObjIdx="4" Offset="0" Size="{size}" Verify="true" AppliesTo="full,par" />
     </LoadProcedure>
    </LoadProcedures>
   </Static>
   <Dynamic><ChannelIndependentBlock>
    <ParameterBlock Id="{APP_ID}_PB-1" Text="Main">{shown}</ParameterBlock>
   </ChannelIndependentBlock></Dynamic>
  </ApplicationProgram>
 </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return parse_application_xml(xml.encode(), "M-0083")[0]


def item(number: int, name: str, dpt: int = 1, subtype: int = 1) -> dict[str, Any]:
    """A datapoint of the visualization that uses group object ``number``: it
    communicates and may be written, nothing else."""
    return {
        "id_driver": "knx",
        "name": name,
        "type": f"dtp_{dpt}",
        "typeformat": str(subtype),
        "command": str(number),
        "flags": 1 << 2 | 1 << 10,
    }


def configuration(
    *items: dict[str, Any], scheduler: bytes = b"scheduler", scenes: bytes = b"scenes"
) -> Configuration:
    database = {
        "versions": {"database": "3.0.0", "dca_api": "1"},
        "items": {"objects_list": {str(i): v for i, v in enumerate(items, 1)}},
        "elements": {"objects_list": {}},
    }
    return create_configuration(
        (pack_json(database), scheduler, scenes), b"##01" + pack_json({}), {}
    )
