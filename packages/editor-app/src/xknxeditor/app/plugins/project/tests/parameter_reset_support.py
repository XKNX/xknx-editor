"""A made-up application for resetting the parameters of a device: a function that swaps group
objects, a calculated value, two values that limit each other, a text, a value the application
copies, and two channels made of modules, the second one switched off by default."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0007-01-0000"


def ref(number: int) -> str:
    return f"{APP}_P-{number}_R-{number}"


FUNCTION = ref(1)  # 0: the objects 1 and 2; 1: the objects 1 and 3, and HIDDEN
SOURCE = ref(2)
CALCULATED = ref(3)  # SOURCE * 2 + 1 after an edit, 2 in a new device
TEXT = ref(4)
FIRST_ON = ref(5)
HIDDEN = ref(6)
LOWER = ref(7)  # stays below UPPER
UPPER = ref(8)
SECOND_ON = ref(9)
COPIED = ref(10)  # the application writes SOURCE into it
FIRST = f"{APP}_MD-1_M-1_MI-1"
SECOND = f"{APP}_MD-1_M-2_MI-1"
CHANNEL_MODE = "P-1_R-1"  # 0: the object 1 of the channel; 4: the object 2


def object_ref(number: int) -> str:
    return f"{APP}_O-{number}_R-{number}"


_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
    'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)
_PARAMETERS = (
    (1, "Function", "N", "0"),
    (2, "Source", "N", "1"),
    (3, "Calculated", "N", "2"),
    (4, "Text", "T", "Lamp"),
    (5, "First on", "N", "1"),
    (6, "Hidden", "N", "6"),
    (7, "Lower", "N", "10"),
    (8, "Upper", "N", "20"),
    (9, "Second on", "N", "0"),
    (10, "Copied", "N", "0"),
)
_LF = "\n"
_PARAMETER_XML = _LF.join(
    f'<Parameter Id="{APP}_P-{n}" Name="{name}" ParameterType="{APP}_PT-{kind}" '
    f'Text="{name}" Value="{value}" />'
    for n, name, kind, value in _PARAMETERS
)
_REF_XML = _LF.join(
    f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}" />' for n, *_ in _PARAMETERS
)
_OBJECT_XML = _LF.join(
    f'<ComObject Id="{APP}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}" '
    f'FunctionText="Switch" ObjectSize="1 Bit" {_FLAGS} />'
    for n in (1, 2, 3)
)
_OBJECT_REF_XML = _LF.join(
    f'<ComObjectRef Id="{object_ref(n)}" RefId="{APP}_O-{n}" />' for n in (1, 2, 3)
)
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{APP}" ApplicationNumber="7" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Reset"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <ParameterTypes>
              <ParameterType Id="{APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="1000" />
              </ParameterType>
              <ParameterType Id="{APP}_PT-T" Name="T"><TypeText SizeInBit="160" /></ParameterType>
            </ParameterTypes>
            <Parameters>{_PARAMETER_XML}</Parameters>
            <ParameterRefs>{_REF_XML}</ParameterRefs>
            <ParameterCalculations>
              <ParameterCalculation Id="{APP}_PC-1" Name="PC-1" Language="JavaScript"
                  LRTransformationFunc="double" RLTransformationFunc="nothing">
                <LParameters><ParameterRefRef RefId="{SOURCE}" AliasName="a" /></LParameters>
                <RParameters><ParameterRefRef RefId="{CALCULATED}" AliasName="b" /></RParameters>
              </ParameterCalculation>
            </ParameterCalculations>
            <ParameterValidations>
              <ParameterValidation Id="{APP}_PV-1" Name="Limits" ValidationFunc="limits">
                <Parameters>
                  <ParameterRefRef RefId="{LOWER}" AliasName="lower" />
                  <ParameterRefRef RefId="{UPPER}" AliasName="upper" />
                </Parameters>
              </ParameterValidation>
            </ParameterValidations>
            <Script>
function double(input, output) {{ output.b = input.a * 2 + 1; }}
function nothing(input, output) {{}}
function limits(input) {{ return input.lower &lt; input.upper; }}
            </Script>
            <ComObjectTable>{_OBJECT_XML}</ComObjectTable>
            <ComObjectRefs>{_OBJECT_REF_XML}</ComObjectRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{APP}_MD-1" Name="Channel">
              <Static>
                <Parameters>
                  <Parameter Id="{APP}_MD-1_P-1" Name="Mode" ParameterType="{APP}_PT-N" Text="Mode" Value="0" />
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{APP}_MD-1_P-1_R-1" RefId="{APP}_MD-1_P-1" />
                </ParameterRefs>
                <ComObjects>
                  <ComObject Id="{APP}_MD-1_O-1" Name="Switch" Text="Switch" Number="11" FunctionText="Switch" ObjectSize="1 Bit" {_FLAGS} />
                  <ComObject Id="{APP}_MD-1_O-2" Name="Dim" Text="Dim" Number="12" FunctionText="Dim" ObjectSize="4 Bit" {_FLAGS} />
                </ComObjects>
                <ComObjectRefs>
                  <ComObjectRef Id="{APP}_MD-1_O-1_R-1" RefId="{APP}_MD-1_O-1" />
                  <ComObjectRef Id="{APP}_MD-1_O-2_R-2" RefId="{APP}_MD-1_O-2" />
                </ComObjectRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{APP}_MD-1_PB-1" Text="Channel">
                  <ParameterRefRef RefId="{APP}_MD-1_P-1_R-1" />
                  <choose ParamRefId="{APP}_MD-1_P-1_R-1">
                    <when test="0"><ComObjectRefRef RefId="{APP}_MD-1_O-1_R-1" /></when>
                    <when test="4"><ComObjectRefRef RefId="{APP}_MD-1_O-2_R-2" /></when>
                  </choose>
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{FUNCTION}" />
                <ParameterRefRef RefId="{SOURCE}" />
                <ParameterRefRef RefId="{CALCULATED}" />
                <ParameterRefRef RefId="{TEXT}" />
                <ParameterRefRef RefId="{LOWER}" />
                <ParameterRefRef RefId="{UPPER}" />
                <ParameterRefRef RefId="{FIRST_ON}" />
                <ParameterRefRef RefId="{SECOND_ON}" />
                <ParameterRefRef RefId="{COPIED}" />
                <Assign TargetParamRefRef="{COPIED}" SourceParamRefRef="{SOURCE}" />
                <ComObjectRefRef RefId="{object_ref(1)}" />
                <choose ParamRefId="{FUNCTION}">
                  <when test="0"><ComObjectRefRef RefId="{object_ref(2)}" /></when>
                  <when test="1">
                    <ParameterRefRef RefId="{HIDDEN}" />
                    <ComObjectRefRef RefId="{object_ref(3)}" />
                  </when>
                </choose>
              </ParameterBlock>
              <choose ParamRefId="{FIRST_ON}">
                <when test="1"><Module Id="{APP}_MD-1_M-1" RefId="{APP}_MD-1" Name="First" /></when>
              </choose>
              <choose ParamRefId="{SECOND_ON}">
                <when test="1"><Module Id="{APP}_MD-1_M-2" RefId="{APP}_MD-1" Name="Second" /></when>
              </choose>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


def reset_application(
    *changes: tuple[str, str], language: str | None = None
) -> Application:
    """The application, with each ``(old, new)`` of ``changes`` replaced in its XML, in the
    product language ``language``."""
    xml = _XML
    for old, new in changes:
        assert xml.count(old) == 1, old
        xml = xml.replace(old, new)
    return parse_application_xml(xml.encode(), "M-00FA", language=language)[0]


def open_project(folder: Path) -> ProjectService:
    """A new project whose catalog is empty: its devices are of applications given to it."""
    service = ProjectService(CatalogService(folder / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(folder / "p.xknx")
    return service


def add_device(project: ProjectService, app: Application, name: str = "Lamp") -> int:
    node_id = project.add_device("P-1", "HP-1", name, app)
    assert node_id is not None
    return node_id


def device_of(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def set_value(project: ProjectService, node_id: int, ref_id: str, value: str) -> None:
    project.set_param(device_of(project, node_id), ref_id, value)


def link(project: ProjectService, node_id: int, ref_id: str, address: int) -> int:
    """Link the group object ``ref_id`` with a new group address."""
    co = device_of(project, node_id).find_com_object(ref_id)
    assert co is not None and co.db_id is not None
    group_address = project.create_group_address_value(address, f"Group {address}")
    assert group_address is not None
    assert project.link_com_object_to_ga(co.db_id, group_address) is not None
    return co.db_id


def values_of(project: ProjectService, node_id: int) -> dict[str, str | None]:
    """Every parameter of the device, hidden ones too, with its value."""
    ui = device_of(project, node_id).dynamic_ui
    assert ui is not None
    return {ref_id: ui.get_value(ref_id) for ref_id in ui.parameter_ref_ids()}


def objects_of(project: ProjectService, node_id: int) -> set[str]:
    return {co.id for co in device_of(project, node_id).get_visible_com_objects()}


def modules_of(project: ProjectService, node_id: int) -> list[tuple[str, str]]:
    return device_of(project, node_id).get_module_instances()


def _columns(row: Any) -> dict[str, Any]:
    return {
        column.key: getattr(row, column.key)
        for column in row.__table__.columns
        if column.key != "last_modified"
    }


def rows_of(project: ProjectService, node_id: int) -> list[dict[str, Any]]:
    """All the project stores of the device, its links and the ids of the rows included."""
    pid = project.pid
    assert pid is not None
    device = project._svc.device_row(pid, node_id)  # pyright: ignore[reportPrivateUsage]
    assert device is not None
    tables = (
        device.parameters,
        device.module_instances,
        device.com_objects,
        [ln for co in device.com_objects for ln in co.links],
    )
    return [
        _columns(device),
        *(
            _columns(row)
            for table in tables
            for row in sorted(table, key=lambda row: row.id)
        ),
    ]
