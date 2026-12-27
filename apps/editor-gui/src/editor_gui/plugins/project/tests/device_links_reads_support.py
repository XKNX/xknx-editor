from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import ComObjectLink

APP = "M-00FA_A-0036-01-0000"
MODE = f"{APP}_P-1_R-1"

ADDRESSES = ("1/1/1", "1/1/2", "1/1/3", "1/1/4")


def _application(objects: int) -> bytes:
    """An application with ``objects`` group objects; the last one is there while Mode is 0."""
    numbers = range(1, objects + 1)
    com_objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}"'
        ' FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled"'
        ' WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled"'
        ' UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
        for n in numbers
    )
    refs = "".join(
        f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />' for n in numbers
    )
    *shown, last = (f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" />' for n in numbers)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="54" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Many objects"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{APP}_PT-N" Name="N">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />
</ParameterType></ParameterTypes>
<Parameters><Parameter Id="{APP}_P-1" Name="Mode" ParameterType="{APP}_PT-N"
  Text="Mode" Value="0" /></Parameters>
<ParameterRefs><ParameterRef Id="{MODE}" RefId="{APP}_P-1" /></ParameterRefs>
<ComObjectTable>{com_objects}</ComObjectTable>
<ComObjectRefs>{refs}</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Main">
<ParameterRefRef RefId="{MODE}" />{"".join(shown)}
<choose ParamRefId="{MODE}"><when test="0">{last}</when></choose>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


@pytest.fixture
def new_project(tmp_path: Path) -> Iterator[Callable[..., ProjectService]]:
    opened: list[ProjectService] = []

    def new(objects: int, devices: int = 1) -> ProjectService:
        """A project whose devices have ``objects`` group objects each. Of three in a row, the
        first has two links, the second one and the third none."""
        folder = tmp_path / str(len(opened))
        folder.mkdir()
        project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        opened.append(project)
        project.set_logger(Logger(LogService(), "project"))
        project.new(folder / "p.xknx")
        app = parse_application_xml(_application(objects), "M-00FA")[0]
        for n in range(devices):
            assert project.add_device("P-1", "HP-1", f"Device {n}", app) is not None
        for address in ADDRESSES:
            assert project.create_group_address(address, f"GA {address}") is not None
        first, second, third, _ = (_address(project, a) for a in ADDRESSES)
        assert project.pid is not None
        session = project._svc._state(project.pid).session
        for position, com_object in enumerate(_object_ids(project)):
            links = [[(second, False), (first, True)], [(third, True)], []]
            for address, sending in links[position % 3]:
                session.add(
                    ComObjectLink(
                        com_object_id=com_object,
                        group_address_id=address,
                        is_sending=sending,
                    )
                )
        session.commit()
        project._bump()
        return project

    yield new
    for project in opened:
        project.close()


def _address(project: ProjectService, address: str) -> int:
    (ga_id,) = project.group_address_ids(address)
    return ga_id


def _object_ids(project: ProjectService) -> list[int]:
    return [
        co.db_id
        for device in sorted(project.devices, key=lambda device: device.node_id)
        for co in device.com_objects
        if co.db_id is not None
    ]
