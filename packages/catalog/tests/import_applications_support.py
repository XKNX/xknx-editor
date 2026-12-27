from __future__ import annotations

import io
import re
import sqlite3
import zipfile
from pathlib import Path

_FIXTURES = Path(__file__).parents[3] / "packages/prod/tests/fixtures"
_APPLICATIONS = ("calculations", "download_invisible", "activation", "allocator")
_NS = 'xmlns="http://knx.org/xml/project/23"'
_MASTER = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX {_NS}>
  <MasterData Id="MD-1" Version="1" Signature="QUJD">
    <Manufacturers>
      <Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Test" DefaultLanguage="en-US" />
    </Manufacturers>
  </MasterData>
</KNX>"""
_PROGRAMS = {
    "M-00FA_H-1-0": {
        "M-00FA_H-1-0_HP-0001-01-0000": "M-00FA_A-0001-01-0000",
        "M-00FA_H-1-0_HP-0002-01-0000": "M-00FA_A-0002-01-0000",
    },
    "M-00FA_H-2-0": {"M-00FA_H-2-0_HP-0003-01-0000": "M-00FA_A-0003-01-0000"},
}


def _hardware_xml(media: str = ' MediumTypes="MT-0"') -> str:
    devices = ""
    for number, (hardware_id, programs) in enumerate(_PROGRAMS.items(), start=1):
        refs = "".join(
            f'<Hardware2Program Id="{program_id}"{media}>'
            f'<ApplicationProgramRef RefId="{app_id}" />'
            f'<RegistrationInfo RegistrationStatus="Registered" '
            f'RegistrationNumber="2026/{number}" RegistrationDate="2026-01-0{number}" />'
            "</Hardware2Program>"
            for program_id, app_id in programs.items()
        )
        devices += (
            f'<Hardware Id="{hardware_id}" Name="Device {number}" SerialNumber="{number}" '
            f'VersionNumber="1" BusCurrent="10" HasIndividualAddress="true" '
            f'HasApplicationProgram="true">'
            f'<Products><Product Id="{hardware_id}_P-{number}" Text="Device {number}" '
            f'OrderNumber="ORDER-{number}" IsRailMounted="true" DefaultLanguage="en-US" />'
            f"</Products><Hardware2Programs>{refs}</Hardware2Programs></Hardware>"
        )
    return (
        f'<?xml version="1.0" encoding="utf-8"?><KNX {_NS}><ManufacturerData>'
        f'<Manufacturer RefId="M-00FA"><Hardware>{devices}</Hardware></Manufacturer>'
        "</ManufacturerData></KNX>"
    )


def _catalog_xml() -> str:
    items = "".join(
        f'<CatalogItem Id="{program_id}_CI-{number}" Name="Device {number}" '
        f'Number="{number}" ProductRefId="{hardware_id}_P-{number}" '
        f'Hardware2ProgramRefId="{program_id}" DefaultLanguage="en-US" />'
        for number, (hardware_id, programs) in enumerate(_PROGRAMS.items(), start=1)
        for program_id in programs
    )
    return (
        f'<?xml version="1.0" encoding="utf-8"?><KNX {_NS}><ManufacturerData>'
        f'<Manufacturer RefId="M-00FA"><Catalog><CatalogSection Id="M-00FA_CS-1" '
        f'Name="Devices" Number="1" DefaultLanguage="en-US">{items}</CatalogSection>'
        "</Catalog></Manufacturer></ManufacturerData></KNX>"
    )


def _xmls() -> list[bytes]:
    return [
        (_FIXTURES / f"{name}_application.xml").read_bytes() for name in _APPLICATIONS
    ]


def _product(
    master: str = _MASTER, hardware: str | None = None, xmls: list[bytes] | None = None
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("knx_master.xml", master)
        archive.writestr("M-00FA/Hardware.xml", hardware or _hardware_xml())
        archive.writestr("M-00FA/Catalog.xml", _catalog_xml())
        for xml in xmls or _xmls():
            match = re.search(rb'<ApplicationProgram Id="([^"]+)"', xml)
            assert match is not None
            archive.writestr(f"M-00FA/{match.group(1).decode()}.xml", xml)
    return buffer.getvalue()


def _rows(db: Path, query: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(db) as connection:
        return sorted(connection.execute(query).fetchall())
