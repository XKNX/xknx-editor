"""Small product files for the import tests, and an import that ends with its process."""

from __future__ import annotations

import io
import os
import struct
import zipfile
import zlib
from functools import cache
from pathlib import Path

from xknxeditor.prod.openknx import monolithic_to_knxprod
from xknxeditor.prod.vd import archive

MASTER = (
    b'<KNX xmlns="http://knx.org/xml/project/20">'
    b'<MasterData Id="MD-1" Version="1" Signature="AA=="><Manufacturers>'
    b'<Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Demo Maker"/>'
    b"</Manufacturers></MasterData></KNX>"
)


def product_xml(*numbers: int, items: int = 1) -> bytes:
    """A KNX product XML with the products ``numbers``, each listed by ``items`` catalog items."""
    entries = programs = hardware = ""
    for n in numbers:
        app = f"M-00FA_A-A0{n:02X}-01-0000"
        device = f"M-00FA_H-demo{n}-1"
        product = f"{device}_P-demo{n}"
        program = f"{device}_HP-A0{n:02X}-01-0000"
        for i in range(items):
            entries += (
                f'<CatalogItem Id="{program}_CI-demo{n}-{i}" Name="Demo {n}, text {i}"'
                f' Number="{i}" ProductRefId="{product}" Hardware2ProgramRefId="{program}"/>'
            )
        programs += (
            f'<ApplicationProgram Id="{app}" ApplicationNumber="{0xA000 + n}"'
            ' ApplicationVersion="1" ProgramType="ApplicationProgram" MaskVersion="MV-07B0"'
            f' Name="App {n}" LoadProcedureStyle="MergedProcedure" PeiType="0"'
            ' DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false">'
            "<Static><Code/><ParameterTypes/><Parameters/><ParameterRefs/><ComObjectTable/>"
            '<ComObjectRefs/><AddressTable MaxEntries="1"/><AssociationTable MaxEntries="1"/>'
            "<LoadProcedures/><Options/></Static><Dynamic/></ApplicationProgram>"
        )
        hardware += (
            f'<Hardware Id="{device}" Name="HW {n}" SerialNumber="{n}" VersionNumber="1"'
            ' HasIndividualAddress="true" HasApplicationProgram="true"><Products>'
            f'<Product Id="{product}" Text="Demo {n}" OrderNumber="demo{n}"'
            ' IsRailMounted="false" DefaultLanguage="en-US"/></Products><Hardware2Programs>'
            f'<Hardware2Program Id="{program}" MediumTypes="MT-0">'
            f'<ApplicationProgramRef RefId="{app}"/></Hardware2Program></Hardware2Programs>'
            "</Hardware>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<KNX xmlns="http://knx.org/xml/project/20">'
        '<ManufacturerData><Manufacturer RefId="M-00FA"><Catalog>'
        f'<CatalogSection Id="M-00FA_CS-1" Name="Demo" Number="1">{entries}</CatalogSection>'
        f"</Catalog><ApplicationPrograms>{programs}</ApplicationPrograms>"
        f"<Hardware>{hardware}</Hardware></Manufacturer></ManufacturerData></KNX>"
    ).encode()


@cache
def knxprod(number: int, *, items: int = 1) -> bytes:
    """A ``.knxprod`` with the product ``number``, the same bytes on every call (a ZIP holds the
    time it was written)."""
    return monolithic_to_knxprod(product_xml(number, items=items), MASTER)


def zip_of(entries: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    """A ZIP with ``entries``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def release_zip(number: int) -> bytes:
    """An OpenKNX release with the product ``number``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "data/content.xml", '<Content><ETSapp XmlFile="Demo.xml"/></Content>'
        )
        zf.writestr("data/Demo.xml", product_xml(number))
    return buffer.getvalue()


def vd_file(content: bytes, password: str | bytes) -> bytes:
    """A product database whose table dump is ``content``, encrypted with ``password`` (which
    zipfile cannot write: the encrypted bytes are stored, then marked as such)."""
    crc = zlib.crc32(content)
    if isinstance(password, str):
        password = password.encode()
    keys = archive._keys(password)  # pyright: ignore[reportPrivateUsage]
    stream = archive._STREAM  # pyright: ignore[reportPrivateUsage]
    encrypted = bytearray()
    for byte in bytes(11) + bytes([crc >> 24]) + content:
        encrypted.append(byte ^ stream[keys[2] & 0xFFFF])
        archive._decrypt_into(bytes([byte]), keys, encrypt=True)  # pyright: ignore[reportPrivateUsage]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("Ets/ets.vd_", bytes(encrypted))
    data = bytearray(buffer.getvalue())
    entry = data.rfind(b"PK\x01\x02")
    struct.pack_into("<H", data, entry + 8, 1)  # encrypted
    struct.pack_into("<I", data, entry + 16, crc)
    return bytes(data)


def import_and_die(catalog: Path, number: int, at: str) -> None:
    """Import product ``number`` in a process that ends during it, as closing the editor ends a
    running import: while the product file is ``"written"``, once it is ``"stored"``, or when the
    database is about to be ``"committed"``."""
    from sqlalchemy.orm import Session

    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.catalog.core import upload

    def die(*_: object, **__: object) -> None:
        os._exit(7)

    service = CatalogService(catalog)
    write_stored = upload.write_stored
    if at == "written":
        replace = Path.replace

        def dying_replace(self: Path, target: Path) -> Path:
            if target.suffix == ".knxprod":
                die()
            return replace(self, target)

        Path.replace = dying_replace
    elif at == "stored":

        def dying_write(path: Path, content: bytes) -> None:
            write_stored(path, content)
            die()

        upload.write_stored = dying_write
    else:
        Session.commit = die
    service.import_product_source_contents(product_xml(number), MASTER)
