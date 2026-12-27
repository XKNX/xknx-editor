"""The same project gives the same files in every export: not depending on the order of a set, on
where the product files are, or on the order they were imported into the catalog."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    ManufacturerBundle,
    read_manufacturer_bundle,
)
from xknxeditor.proj import import_knxproj
from xknxeditor.proj.core.service import ProjectService

_MID = "M-00FA"
_NS = "http://knx.org/xml/project/20"
# The product files of one manufacturer: which products each has. 3 is in two of them.
_FILES = {"a": (5, 3), "b": (4, 3, 1), "c": (2,), "d": (6,)}
# Other manufacturers their master data knows: the merged one has all of them.
_KNOWN = {"a": "M-0001", "b": "M-0002", "c": "M-0003", "d": "M-0004"}


def _xml(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<KNX xmlns="{_NS}"><ManufacturerData><Manufacturer RefId="{_MID}">\n{body}\n'
        "</Manufacturer></ManufacturerData></KNX>"
    )


def _refs(number: int) -> tuple[str, str, str]:
    hardware = f"{_MID}_H-{number}"
    return f"{hardware}_P-1", f"{hardware}_HP-1", f"{_MID}_A-{number}"


def _product_file(path: Path, name: str) -> None:
    hardware = catalog = units = baggages = ""
    # The files are not laid out alike, and do not name the section they share alike.
    end = "\n" if name in "ac" else "\n      "
    with zipfile.ZipFile(path, "w") as archive:
        for number in _FILES[name]:
            product, program, application = _refs(number)
            hardware += (
                f'<Hardware Id="{_MID}_H-{number}" Name="Device {number}" SerialNumber="{number}"'
                ' VersionNumber="1" HasIndividualAddress="true" HasApplicationProgram="true">'
                f'<Products><Product Id="{product}" Text="Device {number}"'
                f' OrderNumber="{number}" IsRailMounted="false"'
                ' DefaultLanguage="en-US" /></Products>'
                f'<Hardware2Programs><Hardware2Program Id="{program}" MediumTypes="MT-0">'
                f'<ApplicationProgramRef RefId="{application}" /></Hardware2Program>'
                f"</Hardware2Programs></Hardware>{end}"
            )
            catalog += (
                f'<CatalogItem Id="{program}_CI-1" Name="Device {number}" Number="1"'
                f' ProductRefId="{product}" Hardware2ProgramRefId="{program}"'
                f' DefaultLanguage="en-US" />{end}'
            )
            units += (
                f'<TranslationUnit RefId="{product}"><TranslationElement RefId="{product}">'
                f'<Translation AttributeName="Text" Text="Gerät {number}" />'
                "</TranslationElement></TranslationUnit>\n"
            )
            baggage = f"{_MID}_BG-{number}"
            baggages += f'<Baggage Id="{baggage}" Name="{number}.png" />\n'
            archive.writestr(f"{_MID}/Baggages/{number}.png", bytes([number]))
            archive.writestr(
                f"{_MID}/{application}.xml",
                _xml(
                    f'<ApplicationPrograms><ApplicationProgram Id="{application}"'
                    f' Name="Device {number}" ApplicationNumber="{number}"'
                    ' ApplicationVersion="1" ProgramType="ApplicationProgram"'
                    ' MaskVersion="MV-0701" LoadProcedureStyle="DefaultProcedure"'
                    f' PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false"'
                    f' Linkable="false" IconFile="{baggage}">'
                    "<Static><Code /><ParameterTypes /><Parameters /><ParameterRefs />"
                    '<ComObjectTable /><ComObjectRefs /><AddressTable MaxEntries="1" />'
                    '<AssociationTable MaxEntries="1" /><LoadProcedures /></Static>'
                    "<Dynamic /></ApplicationProgram></ApplicationPrograms>"
                ),
            )
        languages = (
            f'<Languages><Language Identifier="de-DE">{units}</Language></Languages>'
        )
        archive.writestr(
            f"{_MID}/Hardware.xml", _xml(f"<Hardware>{hardware}</Hardware>{languages}")
        )
        archive.writestr(
            f"{_MID}/Catalog.xml",
            _xml(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="All of {name}" Number="1">'
                f'{catalog}</CatalogSection><CatalogSection Id="{_MID}_CS-{name}"'
                f' Name="{name}" Number="2" /></Catalog>'
            ),
        )
        archive.writestr(
            f"{_MID}/Baggages.xml", _xml(f"<Baggages>{baggages}</Baggages>")
        )
        known = "".join(
            f'<Manufacturer Id="{mid}" KnxManufacturerId="{int(mid[2:], 16)}" Name="{mid}" />'
            for mid in (_KNOWN[name], _MID)
        )
        archive.writestr(
            "knx_master.xml",
            f'<KNX xmlns="{_NS}"><MasterData Id="MD-1" Version="1" Signature="AA==">'
            '<MediumTypes><MediumType Id="MT-0" Number="0" Name="TP" Text="TP" DomainAddressLength="0" /></MediumTypes>'
            '<MaskVersions><MaskVersion Id="MV-0701" MaskVersion="1793" Name="7.1"'
            ' MediumTypeRefId="MT-0" ManagementModel="Bcu2" /></MaskVersions>'
            f"<Manufacturers>{known}</Manufacturers></MasterData></KNX>",
        )


def _catalog(folder: Path, order: str) -> Path:
    """A catalog that imported the product files, lying in ``folder``, in this order."""
    folder.mkdir()
    database = folder / "catalog.xknxcatalog"
    catalog = CatalogService(database)
    for position, name in enumerate(order):
        # Another name in each folder, and so another order of the paths.
        path = folder / f"{position}.knxprod"
        _product_file(path, name)
        catalog.import_knxprod(path)
    for number in {n for numbers in _FILES.values() for n in numbers}:
        assert catalog.get_program_source(_refs(number)[1]) is not None
    return database


@pytest.fixture(name="project")
def _project(tmp_path: Path) -> Path:
    path = tmp_path / "project.xknx"
    service = ProjectService()
    pid = service.create(path)
    for number in (4, 1, 6, 3, 5, 2):
        product, program, application = _refs(number)
        service.add_device(
            pid,
            None,
            product,
            hardware2program_ref_id=program,
            application_program_ref_id=application,
        )
    service.ensure_guid(pid)
    service.close(pid)
    return path


def _exports(project: Path, catalogs: list[Path], folder: Path) -> list[Path]:
    """One export per catalog, each in a process with another order of sets."""
    script = Path(__file__).with_name("export_in_process.py")
    processes: list[tuple[Path, subprocess.Popen[bytes]]] = []
    for seed, catalog in enumerate(catalogs):
        dest = folder / f"{seed}.knxproj"
        arguments = [sys.executable, str(script), str(project), str(catalog), str(dest)]
        environment = {**os.environ, "PYTHONHASHSEED": str(seed)}
        processes.append((dest, subprocess.Popen(arguments, env=environment)))
    assert [process.wait(120) for _, process in processes] == [0] * len(processes)
    return [dest for dest, _ in processes]


def _files(path: Path) -> dict[str, bytes]:
    """The files of the archive in their order. The time of the export, which a project without
    one of its own gets, is left out, and with it the signature over it."""
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    for name in files:
        if name.endswith("/project.xml"):
            files[name], times = re.subn(rb'LastModified="[^"]*"', b"", files[name])
            assert times == 1, name
            files[f"{name.partition('/')[0]}.signature"] = b""
    return files


def _same(exports: list[Path]) -> dict[str, bytes]:
    first, *others = [_files(path) for path in exports]
    for other in others:
        assert [name for name in first if first[name] != other.get(name)] == []
        assert list(other) == list(first)
    return first


def test_every_process_writes_the_same_files(tmp_path: Path, project: Path) -> None:
    catalog = _catalog(tmp_path / "catalog", "abcd")
    _same(_exports(project, [catalog] * 4, tmp_path))


def test_every_process_writes_an_imported_project_the_same(tmp_path: Path) -> None:
    """A project with functions, links, product data and much else of its own."""
    root = next(p for p in Path(__file__).parents if (p / "packages/proj").exists())
    project = tmp_path / "imported.xknx"
    import_knxproj(
        root / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj",
        project,
    )
    _same(_exports(project, [tmp_path / "empty.xknxcatalog"] * 3, tmp_path))


def test_a_single_product_file_keeps_its_bytes(tmp_path: Path) -> None:
    """Nothing is sorted where nothing was merged: the manufacturer's own signature stays valid."""
    path = tmp_path / "a.knxprod"
    _product_file(path, "a")
    bundle = read_manufacturer_bundle({str(path): {_MID}})
    with zipfile.ZipFile(path) as archive:
        assert bundle.extra_files == {
            name: archive.read(name)
            for name in archive.namelist()
            if name.startswith(_MID)
        }


def test_the_names_of_the_product_files_make_no_difference(tmp_path: Path) -> None:
    """Both name the section they share, and only one of the names can be kept."""
    bundles: list[ManufacturerBundle] = []
    for order in ("ab", "ba"):
        needed: dict[str, set[str]] = {}
        for position, name in enumerate(order):
            path = tmp_path / f"{order}-{position}.knxprod"
            _product_file(path, name)
            needed[str(path)] = {_MID}
        bundles.append(read_manufacturer_bundle(needed))
    assert bundles[0] == bundles[1]
    assert list(bundles[0].extra_files) == list(bundles[1].extra_files)


def test_several_manufacturers_of_one_file_are_in_a_fixed_order(tmp_path: Path) -> None:
    path = tmp_path / "many.knxprod"
    manufacturers = [f"M-{number:04X}" for number in range(12)]
    with zipfile.ZipFile(path, "w") as archive:
        for manufacturer in manufacturers:
            archive.writestr(f"{manufacturer}/Hardware.xml", b"<KNX/>")
    bundle = read_manufacturer_bundle({str(path): set(manufacturers)})
    assert list(bundle.extra_files) == [f"{m}/Hardware.xml" for m in manufacturers]


def test_the_files_do_not_depend_on_the_catalog(tmp_path: Path, project: Path) -> None:
    """Another order of import, other paths, and product 3 from another file."""
    catalogs = [_catalog(tmp_path / order, order) for order in ("abcd", "dcba", "bdac")]
    files = _same(_exports(project, catalogs, tmp_path))

    hardware = ET.fromstring(files[f"{_MID}/Hardware.xml"])
    assert [
        element.get("Id")
        for element in hardware.iter(f"{{{_NS}}}Hardware")
        if element.get("Id")
    ] == [f"{_MID}_H-{number}" for number in range(1, 7)]
    master = ET.fromstring(files["knx_master.xml"])
    assert {element.get("Id") for element in master.iter(f"{{{_NS}}}Manufacturer")} == {
        _MID,
        *_KNOWN.values(),
    }


def test_the_export_is_complete_and_can_be_imported(
    tmp_path: Path, project: Path
) -> None:
    (export,) = _exports(project, [_catalog(tmp_path / "catalog", "abcd")], tmp_path)
    files = _files(export)
    for number in range(1, 7):
        assert f"{_MID}/{_refs(number)[2]}.xml" in files
        assert files[f"{_MID}/Baggages/{number}.png"] == bytes([number])
    copy = tmp_path / "copy.xknx"
    import_knxproj(export, copy)
    devices: list[list[tuple[str, str | None]]] = []
    for path in (project, copy):
        service = ProjectService()
        pid = service.open(path)
        devices.append(
            sorted(
                (d.product, d.hardware2program) for d in service.device_products(pid)
            )
        )
        service.close(pid)
    assert devices[0] == devices[1] and len(devices[0]) == 6
