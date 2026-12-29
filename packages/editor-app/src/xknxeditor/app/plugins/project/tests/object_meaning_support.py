"""A made-up application whose group object 1 is something else in each mode of a parameter."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0007-01-0000"
MODE = f"{APP}_P-1_R-1"
NAME = f"{APP}_P-2_R-2"

# The modes: text, function, datapoint type, whether it sends (else it receives).
SWITCH, WORDING, BLINDS, SENDS, CHANNEL_F, NO_TYPE, SENDS_F = range(7)
_OBJECTS = {
    SWITCH: ("{{0:Channel A}}", "Switch", "DPST-1-1", False),
    WORDING: ("Output 1", "On/Off", "DPST-1-1", False),
    BLINDS: ("Channel A", "Up/Down", "DPST-1-8", False),
    SENDS: ("Channel A", "Status", "DPST-1-1", True),
    CHANNEL_F: ("Channel F", "Switch", "DPST-1-1", False),
    NO_TYPE: ("Channel A", "Switch", None, False),
    SENDS_F: ("Channel F", "Status", "DPST-1-8", True),
}


def _com_object(
    mode: int, text: str, function: str, dpt: str | None, sends: bool
) -> str:
    write, transmit = ("Disabled", "Enabled") if sends else ("Enabled", "Disabled")
    dpt_attribute = f'DatapointType="{dpt}"' if dpt else ""
    return (
        f'<ComObject Id="{APP}_O-{mode}" Name="Object" Text="{text}" Number="1" '
        f'FunctionText="{function}" ObjectSize="1 Bit" ReadFlag="Disabled" '
        f'WriteFlag="{write}" CommunicationFlag="Enabled" TransmitFlag="{transmit}" '
        f'UpdateFlag="Disabled" ReadOnInitFlag="Disabled" {dpt_attribute} />'
    )


_COM_OBJECTS = "".join(_com_object(mode, *what) for mode, what in _OBJECTS.items())
_COM_OBJECT_REFS = "".join(
    f'<ComObjectRef Id="{APP}_O-{mode}_R-{mode}" RefId="{APP}_O-{mode}" '
    f'TextParameterRefId="{NAME}" />'
    for mode in _OBJECTS
)
_WHENS = "".join(
    f'<when test="{mode}"><ComObjectRefRef RefId="{APP}_O-{mode}_R-{mode}" /></when>'
    for mode in _OBJECTS
)

XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{APP}" ApplicationNumber="7" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Modes"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{APP}_AS-0000" Address="0" Size="32" />
            </Code>
            <ParameterTypes>
              <ParameterType Id="{APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
              <ParameterType Id="{APP}_PT-T" Name="T"><TypeText SizeInBit="160" /></ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{APP}_P-1" Name="Mode" ParameterType="{APP}_PT-N" Text="Mode" Value="0">
                <Memory CodeSegment="{APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
              <Parameter Id="{APP}_P-2" Name="Name" ParameterType="{APP}_PT-T" Text="Name" Value="">
                <Memory CodeSegment="{APP}_AS-0000" Offset="1" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{MODE}" RefId="{APP}_P-1" />
              <ParameterRef Id="{NAME}" RefId="{APP}_P-2" />
            </ParameterRefs>
            <ComObjectTable CodeSegment="{APP}_AS-0000" Offset="30">{_COM_OBJECTS}</ComObjectTable>
            <ComObjectRefs>{_COM_OBJECT_REFS}</ComObjectRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{MODE}" />
                <ParameterRefRef RefId="{NAME}" />
              </ParameterBlock>
              <choose ParamRefId="{MODE}">{_WHENS}</choose>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


def modes_project(tmp_path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    return project


def device_of(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def add_in_mode(project: ProjectService, mode: int) -> int:
    """A device of the application in ``mode``."""
    app = parse_application_xml(XML.encode(), "M-00FA")[0]
    node_id = project.add_device("P-1", "HP-1", f"Mode {mode}", app)
    assert node_id is not None
    if mode:
        project.set_param(device_of(project, node_id), MODE, str(mode))
    return node_id


def object_of(project: ProjectService, node_id: int) -> ComObject:
    """The group object shown."""
    (shown,) = device_of(project, node_id).get_visible_com_objects()
    return shown


def link(project: ProjectService, node_id: int, address: str) -> None:
    com_object = object_of(project, node_id).db_id
    ga = project.create_group_address(address, "Light")
    assert com_object is not None and ga is not None
    assert project.link_com_object_to_ga(com_object, ga)
