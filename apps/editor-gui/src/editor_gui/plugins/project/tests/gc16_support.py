from contextlib import contextmanager

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.backup_store import BackupStore, dump_backup_store
from xknxeditor.prod import parse_application_xml

APP = "M-006C_A-C030-40-CD03"
NAME = "DaliGC16-Backup-Store"
SECOND = NAME + ".1"


def _module(number: int, name: str, parameters: str) -> str:
    """A module definition with the two arguments its instances are numbered by."""
    md = f"{APP}_MD-{number}"
    rows = [p.split("|") for p in parameters.split()]
    return (
        f'<ModuleDef Id="{md}" Name="{name}"><Arguments>'
        f'<Argument Id="{md}_A-1" Name="ParamOffsBase" /><Argument Id="{md}_A-2" Name="NO" />'
        "</Arguments><Static><Parameters>"
        + "".join(
            f'<Parameter Id="{md}_P-{i}" Name="{row[0]}" ParameterType="{APP}_PT-{row[1]}" Text="{row[0]}" Value="{row[2]}" />'
            for i, row in enumerate(rows, 1)
        )
        + "</Parameters><ParameterRefs>"
        + "".join(
            f'<ParameterRef Id="{md}_P-{i}_R-{i}" RefId="{md}_P-{i}"{" Access=" + chr(34) + "Read" + chr(34) if len(row) > 3 else ""} />'
            for i, row in enumerate(rows, 1)
        )
        + f'</ParameterRefs></Static><Dynamic><ParameterBlock Id="{md}_PB-1" Text="{name}">'
        + "".join(
            f'<ParameterRefRef RefId="{md}_P-{i}_R-{i}" />'
            for i in range(1, len(rows) + 1)
        )
        + "</ParameterBlock></Dynamic></ModuleDef>"
    )


def _instances(number: int, count: int) -> str:
    md = f"{APP}_MD-{number}"
    return "".join(
        f'<Module Id="{md}_M-{n}" RefId="{md}"><NumericArg RefId="{md}_A-1" Value="{n * 30}" />'
        f'<NumericArg RefId="{md}_A-2" Value="{n}" /></Module>'
        for n in range(1, count + 1)
    )


ECG = "DCE1-Description|1| DCE1-GroupAssign|2|32|read DCE1-ECGType|3|6"
XML = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="M-006C"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" Name="Gateway" ApplicationNumber="49200" ApplicationVersion="64" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static><ParameterTypes>
<ParameterType Id="{APP}_PT-1" Name="String30"><TypeText SizeInBit="240" /></ParameterType>
<ParameterType Id="{APP}_PT-2" Name="GroupAssign"><TypeRestriction Base="Value" SizeInBit="8">
{"".join(f'<Enumeration Text="{v}" Value="{v}" Id="{APP}_PT-2_EN-{v}" />' for v in (0, 1, 2, 16, 32, 255))}
</TypeRestriction></ParameterType>
<ParameterType Id="{APP}_PT-3" Name="Number"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="255" /></ParameterType>
<ParameterType Id="{APP}_PT-4" Name="Mode"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="2" /></ParameterType>
</ParameterTypes><Parameters>
<Parameter Id="{APP}_P-1" Name="1PROP-TEMPLATE_MODE.1" ParameterType="{APP}_PT-4" Text="Mode" Value="1" />
<Parameter Id="{APP}_P-2" Name="2PROP-TEMPLATE_MODE.1" ParameterType="{APP}_PT-4" Text="Mode" Value="1" />
</Parameters><ParameterRefs>
<ParameterRef Id="{APP}_P-1_R-1" RefId="{APP}_P-1" /><ParameterRef Id="{APP}_P-2_R-2" RefId="{APP}_P-2" />
</ParameterRefs></Static>
<ModuleDefs>{_module(1, "ModuleGRP_CH1", "DCA1-Description|1|")}{_module(2, "ModuleECG_CH1", ECG)}{_module(3, "ModuleECG_CH2", ECG)}</ModuleDefs>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Templates">
<ParameterRefRef RefId="{APP}_P-1_R-1" /><ParameterRefRef RefId="{APP}_P-2_R-2" /></ParameterBlock>
{_instances(1, 2)}{_instances(2, 2)}{_instances(3, 1)}
</ChannelIndependentBlock></Dynamic></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''


def _twice_named_xml() -> str:
    """The application as in its versions 1.0 and 1.1: the template modes of both channels have the
    names of the first one, so only their order tells them apart (here against their numbers).
    Each channel has a group object that is there while its first template is "Controlled"."""
    old = XML.replace("2PROP-", "1PROP-")
    old = old.replace(f"{APP}_P-1_R-1", f"{APP}_P-7_R-7").replace(
        f'"{APP}_P-1"', f'"{APP}_P-7"'
    )
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="Template {n}" Text="Template {n}" Number="{n}"'
        ' FunctionText="Control" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled"'
        ' CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled"'
        ' ReadOnInitFlag="Disabled" />'
        for n in (1, 2)
    )
    refs = "".join(
        f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />' for n in (1, 2)
    )
    old = old.replace(
        "</ParameterRefs></Static>\n<ModuleDefs>",
        f"</ParameterRefs><ComObjectTable>{objects}</ComObjectTable>"
        f"<ComObjectRefs>{refs}</ComObjectRefs></Static>\n<ModuleDefs>",
    )
    shown = "".join(
        f'<choose ParamRefId="{APP}_{mode}"><when test="2">'
        f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" /></when></choose>'
        for n, mode in ((1, "P-7_R-7"), (2, "P-2_R-2"))
    )
    return old.replace(
        f'<ParameterRefRef RefId="{APP}_P-2_R-2" />',
        f'<ParameterRefRef RefId="{APP}_P-2_R-2" />{shown}',
    )


TWICE_NAMED_XML = _twice_named_xml()


def _blob() -> bytes:
    store = BackupStore.defaults(individual_address="1.1.5", version="4.0.0.0")
    store.groups[1].description = "Hall"
    store.templates[0].mode = "Enabled"
    return dump_backup_store(store)


BLOB = _blob()


@contextmanager
def _gateway(tmp_path, monkeypatch, *names: str, app_id: str = APP, xml: str = XML):
    manufacturer = app_id.split("_", 1)[0]
    xml = xml.replace(APP, app_id).replace('RefId="M-006C"', f'RefId="{manufacturer}"')
    app = parse_application_xml(xml.encode(), manufacturer)[0]
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node = project.add_device("P-1", "HP-1", "Gateway", app)
    for name in names:
        project.persist_device_blob(project.find_device_by_node_id(node), name, BLOB)
    try:
        yield project, node
    finally:
        project.close()


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    with _gateway(tmp_path, monkeypatch, NAME, SECOND) as project_and_node:
        yield project_and_node


@pytest.fixture
def new_gateway(tmp_path, monkeypatch):
    """The gateway without saved DALI data."""
    with _gateway(tmp_path, monkeypatch) as project_and_node:
        yield project_and_node
