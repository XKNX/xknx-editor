from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import application as applications
from xknxeditor.prod.application import Application

_NS = 'xmlns="http://knx.org/xml/project/20"'
OEM = 4
_PROGRAMS = {
    1: ((1, 1, ""), (1, 2, "1"), (1, 3, "1 2"), (1, 4, "3")),
    # The only version.
    2: ((2, 1, ""),),
    # A newer version that replaces none, and another application that names version 1.
    3: ((3, 1, ""), (3, 2, ""), (4, 5, "1")),
    # An OEM product: the ids of its programs end with the manufacturer who made them.
    OEM: ((5, 17, ""), (5, 64, "17")),
}
DEVICES = {
    "Several newer versions": (1, 1, 1, 3),
    "Not the first version": (1, 1, 2, 3),
    "Replaced by the newest only": (1, 1, 3, 4),
    "Newest version": (1, 1, 4, None),
    "Only version": (2, 2, 1, None),
    "Newer version that does not replace it": (3, 3, 1, None),
    "OEM product": (OEM, 5, 17, 64),
}


def _application_id(number: int, version: int) -> str:
    made_by = "-O00FB" if number == 5 else ""
    return f"M-00FA_A-{number:04X}-{version:02X}-0000{made_by}"


def _program_id(hardware: int, number: int, version: int) -> str:
    return f"M-00FA_H-{hardware}-1_HP-{number:04X}-{version:02X}-0000"


def _manufacturer(content: str) -> str:
    return (
        f"<KNX {_NS}><ManufacturerData><Manufacturer RefId='M-00FA'>{content}"
        "</Manufacturer></ManufacturerData></KNX>"
    )


def _application_xml(number: int, version: int, replaces: str) -> str:
    app = _application_id(number, version)
    replaced = f'ReplacesVersions="{replaces}"' if replaces else ""
    return _manufacturer(
        f"""<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="{number}"
    ApplicationVersion="{version}" {replaced} ProgramType="ApplicationProgram"
    MaskVersion="MV-07B0" Name="Application {number}" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
<Static><Code /><ParameterTypes /><Parameters /><ParameterRefs /></Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General" />
</ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms>"""
    )


def _write_product(path: Path) -> Path:
    """A .knxprod with the hardware, the programs and the applications of ``_PROGRAMS``."""
    hardware = items = ""
    for number, programs in _PROGRAMS.items():
        device = f"M-00FA_H-{number}-1"
        links = ""
        for application, version, _ in programs:
            program = _program_id(number, application, version)
            links += (
                f'<Hardware2Program Id="{program}" MediumTypes="MT-0"><ApplicationProgramRef'
                f' RefId="{_application_id(application, version)}" />'
                '<RegistrationInfo RegistrationStatus="Registered" /></Hardware2Program>'
            )
            items += (
                f'<CatalogItem Id="{program}_CI-{version}" Name="Device {number}"'
                f' Number="{number}" ProductRefId="{device}_P-1"'
                f' Hardware2ProgramRefId="{program}" DefaultLanguage="en-US" />'
            )
        hardware += (
            f'<Hardware Id="{device}" Name="Device {number}" SerialNumber="{number}"'
            ' VersionNumber="1" BusCurrent="10" HasIndividualAddress="true"'
            f' HasApplicationProgram="true"><Products><Product Id="{device}_P-1"'
            f' Text="Device {number}" OrderNumber="{number}" IsRailMounted="true"'
            ' DefaultLanguage="en-US" /></Products>'
            f"<Hardware2Programs>{links}</Hardware2Programs></Hardware>"
        )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "knx_master.xml",
            f'<KNX {_NS}><MasterData Id="MD-1" Version="1" Signature="QUJD"><Manufacturers>'
            '<Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Test"'
            ' DefaultLanguage="en-US" /></Manufacturers></MasterData></KNX>',
        )
        archive.writestr(
            "M-00FA/Hardware.xml", _manufacturer(f"<Hardware>{hardware}</Hardware>")
        )
        archive.writestr(
            "M-00FA/Catalog.xml",
            _manufacturer(
                '<Catalog><CatalogSection Id="M-00FA_CS-1" Name="Devices" Number="1"'
                f' DefaultLanguage="en-US">{items}</CatalogSection></Catalog>'
            ),
        )
        for programs in _PROGRAMS.values():
            for application, version, replaces in programs:
                archive.writestr(
                    f"M-00FA/{_application_id(application, version)}.xml",
                    _application_xml(application, version, replaces),
                )
    return path


def fill_project(
    tmp_path: Path, catalog: CatalogService, project: ProjectService
) -> None:
    """Imports the product and opens a project with ``DEVICES`` as in a new process: no program
    is in memory."""
    catalog.import_knxprod(_write_product(tmp_path / "product.knxprod"))
    path = tmp_path / "p.xknx"
    project.new(path)
    for name, (hardware, number, version, _) in DEVICES.items():
        app = catalog.get_application(_application_id(number, version))
        assert app is not None
        program = _program_id(hardware, number, version)
        assert project.add_device(f"M-00FA_H-{hardware}-1_P-1", program, name, app)
    project.close()
    applications.unload_idle_applications()
    project.open(path, "test")


def count_loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The programs loaded from now on, in order."""
    loaded: list[str] = []
    resolve = Application._resolve  # pyright: ignore[reportPrivateUsage]

    def counted(self: Application, *, with_tree: bool, pin: bool = False) -> object:
        if self._program is None:  # pyright: ignore[reportPrivateUsage]
            loaded.append(self.id)
        return resolve(self, with_tree=with_tree, pin=pin)

    monkeypatch.setattr(Application, "_resolve", counted)
    return loaded
