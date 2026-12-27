from __future__ import annotations

import zipfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj

_MID = "M-00FA"
_NAMES = {1: "Push Button", 2: "Dimmer", 3: "Sensor"}


def _app(number: int) -> str:
    return f"{_MID}_A-000{number}-01-0000"


def _program(number: int) -> str:
    return f"{_MID}_H-{number}_HP-1"


def _knx(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<KNX xmlns="http://knx.org/xml/project/23">{body}</KNX>'
    )


def _product_data(body: str) -> str:
    return _knx(
        f'<ManufacturerData><Manufacturer RefId="{_MID}">{body}</Manufacturer>'
        "</ManufacturerData>"
    )


def _application(number: int) -> str:
    app = _app(number)
    return _product_data(
        f'<ApplicationPrograms><ApplicationProgram Id="{app}" '
        f'ApplicationNumber="{number}" ApplicationVersion="1" '
        'ProgramType="ApplicationProgram" MaskVersion="MV-0701" Name="App" '
        'LoadProcedureStyle="DefaultProcedure" PeiType="0" DefaultLanguage="en-US" '
        'DynamicTableManagement="false" Linkable="false"><Static><Code />'
        f'<ParameterTypes><ParameterType Id="{app}_PT-N" Name="N"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />'
        f'</ParameterType></ParameterTypes><Parameters><Parameter Id="{app}_P-1" '
        f'Name="Delay" ParameterType="{app}_PT-N" Text="Delay" Value="5" />'
        f'</Parameters><ParameterRefs><ParameterRef Id="{app}_P-1_R-1" '
        f'RefId="{app}_P-1" /></ParameterRefs><ComObjectTable><ComObject '
        f'Id="{app}_O-1" Name="A" Text="Switch" Number="1" FunctionText="Switch" '
        'ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
        'ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" /></ComObjectTable>'
        f'<ComObjectRefs><ComObjectRef Id="{app}_O-1_R-1" RefId="{app}_O-1" />'
        '</ComObjectRefs><AddressTable MaxEntries="10" /><AssociationTable '
        'MaxEntries="10" /><LoadProcedures /></Static><Dynamic>'
        f'<ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Name="Main" '
        f'Text="Main"><ParameterRefRef RefId="{app}_P-1_R-1" /><ComObjectRefRef '
        f'RefId="{app}_O-1_R-1" /></ParameterBlock></ChannelIndependentBlock>'
        "</Dynamic></ApplicationProgram></ApplicationPrograms>"
    )


def _hardware(number: int) -> str:
    hardware = f"{_MID}_H-{number}"
    return (
        f'<Hardware Id="{hardware}" Name="{_NAMES[number]}" SerialNumber="{number}" '
        'VersionNumber="1" BusCurrent="10" HasIndividualAddress="true" '
        f'HasApplicationProgram="true"><Products><Product Id="{hardware}_P-1" '
        f'Text="{_NAMES[number]}" OrderNumber="ORDER-{number}" IsRailMounted="false" '
        'DefaultLanguage="en-US" /></Products><Hardware2Programs>'
        f'<Hardware2Program Id="{_program(number)}" MediumTypes="MT-0">'
        f'<ApplicationProgramRef RefId="{_app(number)}" /></Hardware2Program>'
        "</Hardware2Programs></Hardware>"
    )


def _catalog_item(number: int) -> str:
    return (
        f'<CatalogItem Id="{_program(number)}_CI-1" Name="{_NAMES[number]}" '
        f'Number="{number}" ProductRefId="{_MID}_H-{number}_P-1" '
        f'Hardware2ProgramRefId="{_program(number)}" DefaultLanguage="en-US" />'
    )


_MASTER = _knx(
    '<MasterData Id="MD-1" Version="1" Signature="AA=="><MediumTypes><MediumType '
    'Id="MT-0" Number="0" Name="TP" Text="TP" DomainAddressLength="0" /></MediumTypes>'
    '<MaskVersions><MaskVersion Id="MV-0701" MaskVersion="1793" Name="7.1" '
    'MediumTypeRefId="MT-0" ManagementModel="Bcu2" /></MaskVersions><Manufacturers>'
    f'<Manufacturer Id="{_MID}" KnxManufacturerId="250" Name="Test" /></Manufacturers>'
    "</MasterData>"
)


def product_file(dest: Path, *numbers: int) -> Path:
    """A ``.knxprod`` with the products ``numbers``."""
    items = "".join(map(_catalog_item, numbers))
    with zipfile.ZipFile(dest, "w") as archive:
        archive.writestr("knx_master.xml", _MASTER)
        for number in numbers:
            archive.writestr(f"{_MID}/{_app(number)}.xml", _application(number))
        hardware = "".join(map(_hardware, numbers))
        archive.writestr(
            f"{_MID}/Hardware.xml", _product_data(f"<Hardware>{hardware}</Hardware>")
        )
        archive.writestr(
            f"{_MID}/Catalog.xml",
            _product_data(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="All" Number="1" '
                f'DefaultLanguage="en-US">{items}</CatalogSection></Catalog>'
            ),
        )
    return dest


def _service(catalog: Path) -> ProjectService:
    service = ProjectService(CatalogService(catalog))
    service.set_logger(Logger(LogService(), "project"))
    return service


def _changed(source: Path, dest: Path, change: Callable[[str, bytes], bytes]) -> Path:
    """``source`` written to ``dest`` with every file as ``change`` returns it."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(dest, "w") as new:
        for name in old.namelist():
            new.writestr(name, change(name, old.read(name)))
    return dest


def broken(source: Path, dest: Path, *numbers: int) -> Path:
    """The project ``source`` with an element no schema knows in the programs ``numbers``."""
    names = {f"{_MID}/{_app(number)}.xml" for number in numbers}

    def change(name: str, data: bytes) -> bytes:
        if name not in names:
            return data
        assert b"</Dynamic>" in data
        return data.replace(b"</Dynamic>", b"<NoSuchElement /></Dynamic>")

    return _changed(source, dest, change)


def exported_project(tmp_path: Path) -> Path:
    """A ``.knxproj`` with a device of the first and third product, and two of the second; each
    with a value of its own, and its group object linked."""
    service = _service(tmp_path / "own.xknxcatalog")
    catalog = service._catalog  # pyright: ignore[reportPrivateUsage]
    catalog.import_knxprod(product_file(tmp_path / "all.knxprod", 1, 2, 3))
    path = tmp_path / "own.xknx"
    service.new(path)
    ga = service.create_group_address("1/2/3", "Light")
    assert ga is not None
    for index, (number, name) in enumerate(
        ((1, "Door"), (2, "Hall"), (2, "Kitchen"), (3, "Garden")), start=1
    ):
        node_id = service.add_device(
            f"{_MID}_H-{number}_P-1",
            _program(number),
            name,
            catalog.get_application(_app(number)),
        )
        assert node_id is not None
        device = service.find_device_by_node_id(node_id)
        assert device is not None
        service.set_param(device, f"{_app(number)}_P-1_R-1", str(40 + index))
        device = service.find_device_by_node_id(node_id)
        assert device is not None
        (co,) = device.com_objects
        assert co.db_id is not None
        assert service.link_com_object_to_ga(co.db_id, ga, True) is not None
    service.close()
    dest = tmp_path / "source.knxproj"
    export_knxproj(
        path,
        dest,
        schema="23",
        catalog_sources=partial(catalog_export_sources, catalog=catalog),
        master_xml=_MASTER.encode(),
    )
    return dest
