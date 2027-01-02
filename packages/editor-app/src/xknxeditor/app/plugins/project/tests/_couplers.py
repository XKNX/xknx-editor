"""Couplers, repeaters and KNXnet/IP routers in a catalog of their own, for the tests of the
individual addresses they get. The products are made up; their applications are loaded with the
procedures of their mask in the KNX master data."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import NamedTuple

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.master import MasterData, parse_master_xml

_MID = "M-00FA"
_LOAD_NOTHING = (
    "<LoadProcedures><LoadProcedure>"
    "<LdCtrlConnect /><LdCtrlRestart /><LdCtrlDisconnect />"
    "</LoadProcedure></LoadProcedures>"
)


class Product(NamedTuple):
    """A product: its application's ``mask``, the ``media`` and coupler ``capabilities`` of its
    hardware program, and the attributes of its hardware. ``own_procedure``: its application
    has a load procedure of its own, which writes no filter table."""

    mask: str
    media: str = "MT-0"
    capabilities: str = ""
    hardware: str = 'IsCoupler="true"'
    own_procedure: bool = False
    # The kinds of its bus interfaces ("Routing", "Tunneling"); with any, its application supports
    # KNX Secure.
    secure: tuple[str, ...] = ()


PRODUCTS = {
    "line coupler": Product("MV-0912"),
    # The same hardware with the manufacturer's repeater application.
    "repeater": Product("MV-0912", own_procedure=True),
    "segment coupler": Product("MV-2920", capabilities="SegmentCoupler SecurityProxy"),
    "media coupler": Product("MV-2920", "MT-2", "SegmentCoupler RfReady"),
    "powerline coupler": Product("MV-1900", "MT-1"),
    "ip router": Product("MV-091A", hardware='IsCoupler="true" IsIPEnabled="true"'),
    # Only an interface: the same mask, but no coupler.
    "ip interface": Product("MV-091A", hardware='IsIPEnabled="true"'),
    "sensor": Product("MV-0705", hardware=""),
    "secure ip router": Product(
        "MV-091A",
        hardware='IsCoupler="true" IsIPEnabled="true"',
        secure=("Routing", "Tunneling"),
    ),
    # As most routers: its product data lists its tunnels only, its routing can be secured too.
    "secure tunnel router": Product(
        "MV-091A",
        hardware='IsCoupler="true" IsIPEnabled="true"',
        secure=("Tunneling",),
    ),
    "secure ip interface": Product(
        "MV-091A", hardware='IsIPEnabled="true"', secure=("Tunneling",)
    ),
    "actuator": Product("MV-0705", hardware='BusCurrent="350"'),
    "power supply": Product(
        "MV-0705", hardware='BusCurrent="640" IsPowerSupply="true"'
    ),
    # Its product data tells the current it needs itself, or none.
    "own need supply": Product(
        "MV-0705", hardware='BusCurrent="10" IsPowerSupply="true"'
    ),
    "no value supply": Product("MV-0705", hardware='IsPowerSupply="true"'),
}


def _xml(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        f'<Manufacturer RefId="{_MID}">{body}</Manufacturer></ManufacturerData></KNX>'
    )


def _application(number: int, name: str, product: Product) -> str:
    style = "ProductProcedure" if product.own_procedure else "DefaultProcedure"
    app = f"{_MID}_A-{number:04X}-10-0000"
    interfaces = "".join(
        f'<BusInterface Id="{app}_BI-{n}" AddressIndex="{n}" AccessType="{access}"'
        f' Text="{access}" />'
        for n, access in enumerate(product.secure)
    )
    return _xml(
        f'<ApplicationPrograms><ApplicationProgram Id="{_MID}_A-{number:04X}-10-0000"'
        f' ApplicationNumber="{number}" ApplicationVersion="16"'
        f' ProgramType="ApplicationProgram" MaskVersion="{product.mask}" Name="{name}"'
        f' LoadProcedureStyle="{style}" PeiType="0" DefaultLanguage="en-US"'
        ' DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0"'
        f"{' IsSecureEnabled="true"' if product.secure else ''}>"
        "<Static><Code />"
        f"{f'<BusInterfaces>{interfaces}</BusInterfaces>' if interfaces else ''}"
        f"{_LOAD_NOTHING if product.own_procedure else ''}"
        "</Static></ApplicationProgram></ApplicationPrograms>"
    )


def _ids(name: str) -> tuple[str, str, str]:
    number = list(PRODUCTS).index(name) + 1
    hardware = f"{_MID}_H-{number}-1"
    return (
        f"{hardware}_P-{number}",
        f"{hardware}_HP-{number:04X}-10-0000",
        f"{_MID}_A-{number:04X}-10-0000",
    )


def write_products(path: Path) -> None:
    """The products as a ``.knxprod``."""
    hardware: list[str] = []
    items: list[str] = []
    with (
        zipfile.ZipFile(_fixture()) as fixture,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for number, (name, product) in enumerate(PRODUCTS.items(), 1):
            product_id, program, application = _ids(name)
            capabilities = (
                f' CouplerCapabilities="{product.capabilities}"'
                if product.capabilities
                else ""
            )
            hardware.append(
                f'<Hardware Id="{_MID}_H-{number}-1" Name="{name}" SerialNumber="{number}"'
                f' VersionNumber="1" HasIndividualAddress="true"'
                f' HasApplicationProgram="true" {product.hardware}>'
                f'<Products><Product Id="{product_id}" Text="{name}" OrderNumber="{number}"'
                ' IsRailMounted="true" DefaultLanguage="en-US" /></Products>'
                f'<Hardware2Programs><Hardware2Program Id="{program}"'
                f' MediumTypes="{product.media}"{capabilities}>'
                f'<ApplicationProgramRef RefId="{application}" /></Hardware2Program>'
                "</Hardware2Programs></Hardware>"
            )
            items.append(
                f'<CatalogItem Id="{program}_CI-{number}-1" Name="{name}" Number="{number}"'
                f' ProductRefId="{product_id}" Hardware2ProgramRefId="{program}"'
                ' DefaultLanguage="en-US" />'
            )
            out.writestr(
                f"{_MID}/{application}.xml", _application(number, name, product)
            )
        out.writestr(
            f"{_MID}/Hardware.xml", _xml(f"<Hardware>{''.join(hardware)}</Hardware>")
        )
        out.writestr(
            f"{_MID}/Catalog.xml",
            _xml(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="All" Number="1"'
                f' DefaultLanguage="en-US">{"".join(items)}</CatalogSection></Catalog>'
            ),
        )
        out.writestr("knx_master.xml", fixture.read("knx_master.xml"))


def master_data() -> MasterData:
    """The KNX master data of the product fixture, with the procedures of the masks."""
    with zipfile.ZipFile(_fixture()) as fixture:
        return parse_master_xml(fixture.read("knx_master.xml"))


def open_project(tmp_path: Path) -> ProjectService:
    """A new project (backbone and main line 1.0 on IP, line 1.1 on TP) with the products in
    its catalog."""
    path = tmp_path / "couplers.knxprod"
    write_products(path)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(path)
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    return project


def reopen_project(tmp_path: Path, path: Path) -> ProjectService:
    """The project at ``path`` as after a restart of the editor, with the same catalog."""
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(path)
    return project


def segment_of(project: ProjectService, area: int, line: int) -> int:
    """The main segment of a line."""
    return next(
        ln.main_segment_id
        for a in project.get_areas()
        if a.area_number == area
        for ln in project.get_lines(a.id)
        if ln.line_number == line and ln.main_segment_id is not None
    )


def add(
    project: ProjectService,
    product: str,
    segment_id: int | None = None,
    address: int | None = None,
) -> int:
    """Add a product as the catalog does and return its node id."""
    product_id, program, application = _ids(product)
    app = project._catalog.get_application(application)
    assert app is not None
    node_id = project.add_device(
        product_id, program, product, app, segment_id=segment_id, address=address
    )
    assert node_id is not None
    return node_id


def address_of(project: ProjectService, node_id: int) -> str:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device.individual_address
