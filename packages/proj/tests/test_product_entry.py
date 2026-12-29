"""What a variant (e.g. a color) adds to the product data of another one with the same program."""

from __future__ import annotations

from xknxeditor.proj.core.manufacturer_xml import DeviceProduct, product_entry
from xknxeditor.proj.core.product_data import product_rows

_M = "M-0083"


def _xml(body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        f'<Manufacturer RefId="{_M}">{body}</Manufacturer></ManufacturerData></KNX>'
    ).encode()


def _product(name: str, baggage: str) -> str:
    return (
        f'<Product Id="{_M}_H-1_P-{name}" Text="{name}"><Baggages>'
        f'<Baggage RefId="{_M}_BG-{baggage}"/></Baggages></Product>'
    )


def _item(name: str) -> str:
    return (
        f'<CatalogItem Id="{_M}_CI-{name}" ProductRefId="{_M}_H-1_P-{name}"'
        f' Hardware2ProgramRefId="{_M}_H-1_HP-1"/>'
    )


_MEMBERS = {
    f"{_M}/Hardware.xml": _xml(
        f'<Hardware><Hardware Id="{_M}_H-1"><Products>'
        + _product("white", "1")
        + _product("black", "2")
        + f'</Products><Hardware2Programs><Hardware2Program Id="{_M}_H-1_HP-1">'
        f'<ApplicationProgramRef RefId="{_M}_A-1"/></Hardware2Program>'
        "</Hardware2Programs></Hardware></Hardware><Languages>"
        '<Language Identifier="de-DE">'
        f'<TranslationUnit RefId="{_M}_H-1_HP-1"/>'
        f'<TranslationUnit RefId="{_M}_H-1_P-black"/></Language></Languages>'
    ),
    f"{_M}/Catalog.xml": _xml(
        f'<Catalog><CatalogSection Id="{_M}_CS-1">'
        + _item("white")
        + _item("black")
        + "</CatalogSection></Catalog>"
    ),
    f"{_M}/Baggages.xml": _xml(
        "<Baggages>"
        f'<Baggage Id="{_M}_BG-1" Name="white.png" TargetPath=""/>'
        f'<Baggage Id="{_M}_BG-2" Name="black.png" TargetPath="img\\a"/></Baggages>'
    ),
    f"{_M}/Baggages/white.png": b"white",
    f"{_M}/Baggages/img/a/black.png": b"black",
    f"{_M}/{_M}_A-1.xml": _xml("<ApplicationPrograms/>"),
}


def test_the_entry_has_only_the_product() -> None:
    entry = product_entry(_MEMBERS, f"{_M}_H-1_P-black", f"{_M}_H-1_HP-1")
    # Its picture comes along, the application program does not.
    assert set(entry) == {
        f"{_M}/Hardware.xml",
        f"{_M}/Catalog.xml",
        f"{_M}/Baggages.xml",
        f"{_M}/Baggages/img/a/black.png",
    }
    hardware = entry[f"{_M}/Hardware.xml"]
    assert b"P-black" in hardware and b"P-white" not in hardware
    # Nor the hardware program, with its translations.
    assert b"HP-1" not in hardware
    catalog = entry[f"{_M}/Catalog.xml"]
    assert b"CI-black" in catalog and b"CI-white" not in catalog
    baggages = entry[f"{_M}/Baggages.xml"]
    assert b"BG-2" in baggages and b"BG-1" not in baggages


def test_a_file_without_the_product_adds_nothing() -> None:
    assert not product_entry(_MEMBERS, f"{_M}_H-1_P-red", f"{_M}_H-1_HP-1")


def test_a_row_names_only_products_it_has() -> None:
    program = f"{_M}_H-1_HP-1"
    red = DeviceProduct(f"{_M}_H-1_P-red", program, f"{_M}_A-1", imported=False)
    ((products, _data),) = product_rows(_MEMBERS, {program: [red]}, ()).values()
    assert products == []
    # The project has the program already: nothing to add.
    assert product_rows(_MEMBERS, {program: [red]}, {program}) == {}
