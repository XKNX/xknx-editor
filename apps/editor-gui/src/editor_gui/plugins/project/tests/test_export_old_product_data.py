"""A project with a product of schema 11 opens completely again from its export, on a computer
whose catalog has never seen the product. The program is written for this test."""

from __future__ import annotations

import zipfile
from functools import partial
from pathlib import Path

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.knxproj_manufacturer import catalog_export_sources
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiParameterBlock, UiTab
from xknxeditor.proj import export_knxproj

_MID = "M-00FA"
_APP = f"{_MID}_A-0011-01-0000"
_HARDWARE = f"{_MID}_H-1"
_PRODUCT = f"{_HARDWARE}_P-1"
_PROGRAM = f"{_HARDWARE}_HP-1"
_MODE = f"{_APP}_P-1_R-1"
_DELAY = f"{_APP}_P-2_R-2"


def _knx(schema: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<KNX xmlns="http://knx.org/xml/project/{schema}">{body}</KNX>'
    )


def _product_data(body: str) -> str:
    return _knx(
        "11",
        f'<ManufacturerData><Manufacturer RefId="{_MID}">{body}</Manufacturer>'
        "</ManufacturerData>",
    )


_OBJECT = (
    'FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
    'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
    'ReadOnInitFlag="Disabled" DatapointType="DPST-1-1"'
)
# With mode 1 the page is called "Dimmer", and has the delay and the second object.
_APPLICATION = _product_data(
    f'<ApplicationPrograms><ApplicationProgram Id="{_APP}" ApplicationNumber="17" '
    'ApplicationVersion="1" ProgramType="ApplicationProgram" MaskVersion="MV-0701" '
    'Name="Push Button" LoadProcedureStyle="DefaultProcedure" PeiType="0" '
    'DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false">'
    '<Static><Code /><ParameterTypes><ParameterType Id="'
    f'{_APP}_PT-N" Name="N"><TypeNumber SizeInBit="8" Type="unsignedInt" '
    'minInclusive="0" maxInclusive="255" /></ParameterType></ParameterTypes>'
    f'<Parameters><Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-N" '
    f'Text="Mode" Value="0" /><Parameter Id="{_APP}_P-2" Name="Delay" '
    f'ParameterType="{_APP}_PT-N" Text="Delay" Value="5" /></Parameters>'
    f'<ParameterRefs><ParameterRef Id="{_MODE}" RefId="{_APP}_P-1" />'
    f'<ParameterRef Id="{_DELAY}" RefId="{_APP}_P-2" /></ParameterRefs>'
    f'<ComObjectTable><ComObject Id="{_APP}_O-1" Name="A" Text="Channel A" Number="1" '
    f'{_OBJECT} /><ComObject Id="{_APP}_O-2" Name="B" Text="Channel B" Number="2" '
    f"{_OBJECT} /></ComObjectTable>"
    f'<ComObjectRefs><ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />'
    f'<ComObjectRef Id="{_APP}_O-2_R-2" RefId="{_APP}_O-2" /></ComObjectRefs>'
    '<AddressTable MaxEntries="10" /><AssociationTable MaxEntries="10" />'
    "<LoadProcedures /></Static><Dynamic>"
    f'<Channel Id="{_APP}_CH-1" Name="Channel" Text="Channel" Number="1">'
    f'<ParameterBlock Id="{_APP}_PB-1" Name="Main" Text="Switch">'
    f'<ParameterRefRef RefId="{_MODE}" /><ComObjectRefRef RefId="{_APP}_O-1_R-1" />'
    f'<choose ParamRefId="{_MODE}"><when test="1"><ParameterRefRef RefId="{_DELAY}" />'
    f'<ComObjectRefRef RefId="{_APP}_O-2_R-2" /></when></choose></ParameterBlock>'
    f'<choose ParamRefId="{_MODE}"><when test="1"><ParameterBlockRename '
    f'Id="{_APP}_PBR-1" RefId="{_APP}_PB-1" Name="Renamed" Text="Dimmer" /></when></choose>'
    "</Channel></Dynamic></ApplicationProgram></ApplicationPrograms>"
)
_HARDWARE_XML = _product_data(
    f'<Hardware><Hardware Id="{_HARDWARE}" Name="Push Button" SerialNumber="1" '
    'VersionNumber="1" BusCurrent="10" HasIndividualAddress="true" '
    'HasApplicationProgram="true"><Products>'
    f'<Product Id="{_PRODUCT}" Text="Push Button" OrderNumber="1" IsRailMounted="false" '
    'DefaultLanguage="en-US" /></Products><Hardware2Programs>'
    f'<Hardware2Program Id="{_PROGRAM}" MediumTypes="MT-0"><ApplicationProgramRef '
    f'RefId="{_APP}" /></Hardware2Program></Hardware2Programs></Hardware></Hardware>'
)
_CATALOG_XML = _product_data(
    f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="Buttons" Number="1" '
    f'DefaultLanguage="en-US"><CatalogItem Id="{_PROGRAM}_CI-1" Name="Push Button" '
    f'Number="1" ProductRefId="{_PRODUCT}" Hardware2ProgramRefId="{_PROGRAM}" '
    'DefaultLanguage="en-US" /></CatalogSection></Catalog>'
)


def _master(schema: str) -> str:
    return _knx(
        schema,
        '<MasterData Id="MD-1" Version="1" Signature="AA=="><MediumTypes><MediumType '
        'Id="MT-0" Number="0" Name="TP" Text="TP" DomainAddressLength="0" /></MediumTypes>'
        '<MaskVersions><MaskVersion Id="MV-0701" MaskVersion="1793" Name="7.1" '
        'MediumTypeRefId="MT-0" ManagementModel="Bcu2" /></MaskVersions><Manufacturers>'
        f'<Manufacturer Id="{_MID}" KnxManufacturerId="250" Name="Test" /></Manufacturers>'
        "</MasterData>",
    )


def _service(catalog: Path) -> ProjectService:
    service = ProjectService(CatalogService(catalog))
    service.set_logger(Logger(LogService(), "project"))
    return service


def _titles(service: ProjectService) -> list[str]:
    """The titles of the pages the device shows."""
    (device,) = service.devices
    ui = device.dynamic_ui
    assert ui is not None
    pending, titles = list(ui.ui()), list[str]()
    while pending:
        node = pending.pop(0)
        if isinstance(node, (UiTab, UiParameterBlock)):
            titles.append(node.text)
            pending += node.children
    return titles


def _content(service: ProjectService) -> dict[str, object]:
    """What the device shows: its pages, values, and group objects with their links."""
    assert service.unloaded_devices == []
    (device,) = service.devices
    ui = device.dynamic_ui
    assert ui is not None
    addresses = {ga.id: ga.raw for ga in service.group_addresses}
    objects: list[tuple[int, list[tuple[int, bool]]]] = []
    for co in device.com_objects:
        assert co.db_id is not None
        links = service.get_links_for_com_object(co.db_id)
        objects.append(
            (
                co.number,
                [(addresses[ln.group_address_id], ln.is_sending) for ln in links],
            )
        )
    return {
        "titles": _titles(service),
        "values": {ref: ui.get_value(ref) for ref in (_MODE, _DELAY)},
        "shown": sorted(ui.active_parameter_ref_ids()),
        "objects": sorted(objects),
    }


@pytest.fixture(name="project")
def _project(tmp_path: Path) -> tuple[Path, Path, dict[str, object]]:
    """A project with one device of the product, the catalog it is from, and its content."""
    product = tmp_path / "product.knxprod"
    with zipfile.ZipFile(product, "w") as archive:
        archive.writestr("knx_master.xml", _master("11"))
        archive.writestr(f"{_MID}/{_APP}.xml", _APPLICATION)
        archive.writestr(f"{_MID}/Hardware.xml", _HARDWARE_XML)
        archive.writestr(f"{_MID}/Catalog.xml", _CATALOG_XML)
    catalog = tmp_path / "own.xknxcatalog"
    service = _service(catalog)
    service._catalog.import_knxprod(product)  # pyright: ignore[reportPrivateUsage]
    app = service._catalog.get_application(_APP)  # pyright: ignore[reportPrivateUsage]
    path = tmp_path / "p.xknx"
    service.new(path)
    node_id = service.add_device(_PRODUCT, _PROGRAM, "Button", app)
    assert node_id is not None
    device = service.find_device_by_node_id(node_id)
    assert device is not None
    service.set_param(device, _MODE, "1")
    service.set_param(device, _DELAY, "42")
    for number, address in ((1, "1/2/3"), (2, "1/2/4")):
        ga = service.create_group_address(address, f"Light {number}")
        assert ga is not None
        (device,) = service.devices
        co = next(co for co in device.com_objects if co.number == number)
        assert co.db_id is not None
        assert service.link_com_object_to_ga(co.db_id, ga, True) is not None
    content = _content(service)
    service.close()
    return path, catalog, content


def _export(project: Path, catalog: Path, dest: Path, schema: str) -> None:
    export_knxproj(
        project,
        dest,
        schema=schema,
        catalog_sources=partial(
            catalog_export_sources, catalog=CatalogService(catalog)
        ),
        master_xml=_master(schema).encode(),
    )


@pytest.mark.parametrize("schema", ["14", "20", "22", "23"])
@pytest.mark.parametrize("exported", ["now", "with the old name"])
def test_the_exported_project_opens_completely_with_an_empty_catalog(
    project: tuple[Path, Path, dict[str, object]],
    tmp_path: Path,
    schema: str,
    exported: str,
) -> None:
    path, catalog, content = project
    dest = tmp_path / "out.knxproj"
    _export(path, catalog, dest, schema)
    with zipfile.ZipFile(dest) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    application = members[f"{_MID}/{_APP}.xml"]
    assert f"project/{schema}".encode() in application
    assert b"<Rename " in application
    assert b"ParameterBlockRename" not in application
    if exported != "now":
        # As the editor wrote it before.
        members[f"{_MID}/{_APP}.xml"] = application.replace(
            b"<Rename ", b"<ParameterBlockRename "
        )
        with zipfile.ZipFile(dest, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)

    other = _service(tmp_path / "other.xknxcatalog")
    other.import_knxproj(dest, tmp_path / "again.xknx")
    try:
        assert _content(other) == content
    finally:
        other.close()

    # Exported once more, the file has the new name in both cases.
    once_more = tmp_path / "once_more.knxproj"
    empty = tmp_path / "empty.xknxcatalog"
    _export(tmp_path / "again.xknx", empty, once_more, schema)
    with zipfile.ZipFile(once_more) as archive:
        application = archive.read(f"{_MID}/{_APP}.xml")
    assert b"<Rename " in application
    assert b"ParameterBlockRename" not in application


def test_the_project_shows_what_the_program_renames(
    project: tuple[Path, Path, dict[str, object]],
) -> None:
    """The content compared above is not empty."""
    _path, _catalog, content = project
    titles = content.pop("titles")
    assert isinstance(titles, list) and "Dimmer" in titles and "Switch" not in titles
    assert content == {
        "values": {_MODE: "1", _DELAY: "42"},
        "shown": [_MODE, _DELAY],
        "objects": [(1, [(0x0A03, True)]), (2, [(0x0A04, True)])],
    }
