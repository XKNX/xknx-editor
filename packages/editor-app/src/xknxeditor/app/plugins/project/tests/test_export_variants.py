"""Color variants of a hardware share its program and come in a product file each: every device is
exported with its own product, whichever file the catalog imported first."""

from __future__ import annotations

import sqlite3
import threading
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Collection
from functools import partial
from pathlib import Path

import pytest

import xknxeditor.app.master_data
from packages.catalog.tests.variants_support import (
    APP,
    BLACK,
    BLACK_NAME,
    BLACK_NUMBER,
    PROGRAM,
    WHITE,
    black,
    white,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.product_data import unzip_members
from xknxeditor.proj.core.service import ProjectService as CoreProjectService

_FILES = {WHITE: white, BLACK: black}
_APP_XML = f"M-0008/{APP}.xml"


@pytest.fixture(autouse=True)
def _master_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "white.knxprod"
    path.write_bytes(white())
    with zipfile.ZipFile(path) as zf:
        master = zf.read("knx_master.xml")
    monkeypatch.setattr(xknxeditor.app.master_data, "master_xml_bytes", lambda: master)


def _service(catalog: CatalogService) -> ProjectService:
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    return project


def _catalog(tmp_path: Path, *contents: bytes, name: str = "c") -> CatalogService:
    folder = tmp_path / name
    folder.mkdir()
    catalog = CatalogService(folder / "c.xknxcatalog")
    for number, content in enumerate(contents):
        file = folder / f"{number}.knxprod"
        file.write_bytes(content)
        catalog.import_knxprod(file)
    return catalog


def _add(project: ProjectService, catalog: CatalogService, product: str) -> None:
    app = catalog.get_application(APP)
    assert app is not None
    assert project.add_device(product, PROGRAM, "Button", app) is not None


def _project(tmp_path: Path, catalog: CatalogService, *products: str) -> Path:
    path = tmp_path / "p.xknx"
    project = _service(catalog)
    project.new(path)
    for product in products:
        _add(project, catalog, product)
    project.close()
    return path


def _forget_product_data(path: Path) -> None:
    """As a project of a version that did not store it: the export asks the catalog."""
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM product_data")


def _export(path: Path, catalog: CatalogService) -> tuple[ExportResult, Path]:
    dest = path.with_suffix(".knxproj")
    result = export_knxproj(
        path, dest, catalog_sources=partial(catalog_export_sources, catalog=catalog)
    )
    return result, dest


def _ids(archive: Path, file: str, tag: str, attribute: str = "Id") -> list[str]:
    with zipfile.ZipFile(archive) as zf:
        root = ET.fromstring(zf.read(f"M-0008/{file}.xml"))
    return [
        element.get(attribute, "")
        for element in root.iter()
        if element.tag.rpartition("}")[2] == tag
    ]


@pytest.mark.parametrize("stored", [True, False], ids=["project", "catalog"])
@pytest.mark.parametrize("devices", [(BLACK,), (WHITE,), (WHITE, BLACK)])
@pytest.mark.parametrize("order", [(WHITE, BLACK), (BLACK, WHITE)])
def test_each_device_is_exported_with_its_product(
    tmp_path: Path, order: tuple[str, ...], devices: tuple[str, ...], stored: bool
) -> None:
    catalog = _catalog(tmp_path, *(_FILES[p]() for p in order))
    path = _project(tmp_path, catalog, *devices)
    if not stored:
        _forget_product_data(path)
    result, dest = _export(path, catalog)
    assert result.missing_products == [] and result.missing_references == []
    assert _ids(dest, "Hardware", "Product") == sorted(devices)
    assert _ids(dest, "Catalog", "CatalogItem", "ProductRefId") == sorted(devices)
    # One hardware program, with its one application.
    assert _ids(dest, "Hardware", "Hardware2Program") == [PROGRAM]
    assert _ids(dest, "Hardware", "ApplicationProgramRef", "RefId") == [APP]


@pytest.mark.parametrize("stored", [True, False], ids=["project", "catalog"])
def test_the_application_of_the_first_file_counts(tmp_path: Path, stored: bool) -> None:
    other = (b"<ApplicationProgram Id=", b"<ApplicationProgram  Id=")
    catalog = _catalog(tmp_path, white(), black(other))
    path = _project(tmp_path, catalog, BLACK)
    if not stored:
        _forget_product_data(path)
    _result, dest = _export(path, catalog)
    with (
        zipfile.ZipFile(dest) as out,
        zipfile.ZipFile(tmp_path / "white.knxprod") as source,
        zipfile.ZipFile(tmp_path / "c" / "1.knxprod") as second,
    ):
        assert out.read(_APP_XML) == source.read(_APP_XML) != second.read(_APP_XML)


@pytest.mark.parametrize("import_white_first", [True, False])
@pytest.mark.parametrize("kind", ["knxproj", "xknx"])
def test_another_computer_knows_the_product(
    tmp_path: Path, kind: str, import_white_first: bool
) -> None:
    catalog = _catalog(tmp_path, white(), black())
    path = _project(tmp_path, catalog, BLACK)
    # That catalog may know the program already, from the other variant.
    known = [white()] if import_white_first else []
    other = _catalog(tmp_path, *known, name="other")
    if kind == "xknx":
        project = _service(other)
        project.open(path)
        assert [d.app.id for d in project.devices if d.app] == [APP]
        project.close()
    else:
        _result, dest = _export(path, catalog)
        other.import_project_archive(dest.read_bytes())
    (product,) = [p for p in other.get_products() if p.product_ref_id == BLACK]
    assert (product.name, product.order_number) == (BLACK_NAME, BLACK_NUMBER)


def _stored(path: Path) -> tuple[list[str], bytes]:
    import json

    with sqlite3.connect(path) as db:
        ((products, data),) = db.execute(
            "SELECT product_ref_ids, data FROM product_data"
        ).fetchall()
    return json.loads(products), unzip_members(data)["M-0008/Hardware.xml"]


def test_a_product_no_file_has_is_told(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path, white(), black())
    path = _project(tmp_path, catalog, WHITE, BLACK)
    _forget_product_data(path)
    source = catalog.get_product_source(BLACK, PROGRAM)
    assert source is not None
    Path(source[0]).unlink()
    catalog.refresh()

    # The project does not claim to have it either.
    project = _service(catalog)
    project.open(path)
    project.close()
    products, hardware = _stored(path)
    assert products == [WHITE] and BLACK.encode() not in hardware

    result, _dest = _export(path, catalog)
    assert result.missing_references == []
    (missing,) = result.missing_products
    assert missing.product_ref_id == BLACK
    assert "Button" in missing.device and "Button" in str(missing)

    # Imported again, the catalog has it, and the project takes it over.
    again = tmp_path / "again.knxprod"
    again.write_bytes(black())
    catalog.import_knxprod(again)
    project = _service(catalog)
    project.open(path)
    project.close()
    products, hardware = _stored(path)
    assert products == [WHITE, BLACK] and BLACK.encode() in hardware
    assert _export(path, catalog)[0].missing_products == []


def test_product_data_of_an_older_version_is_completed(tmp_path: Path) -> None:
    """That version noted the product of the device although the file it read lacks it."""
    catalog = _catalog(tmp_path, white())
    path = _project(tmp_path, catalog, WHITE)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE devices SET product_ref_id = ?", (BLACK,))
        db.execute("UPDATE product_data SET product_ref_ids = ?", (f'["{BLACK}"]',))
    file = tmp_path / "black.knxprod"
    file.write_bytes(black())
    catalog.import_knxprod(file)

    project = _service(catalog)
    project.open(path)
    project.close()
    products, hardware = _stored(path)
    assert products == [BLACK] and BLACK.encode() in hardware


def test_a_variant_added_to_an_imported_project_is_stored(tmp_path: Path) -> None:
    """The imported data has the program, but only with the other product."""
    catalog = _catalog(tmp_path, white(), black())
    path = _project(tmp_path, catalog, WHITE)
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE projects SET imported_product_members ="
            " (SELECT data FROM product_data)"
        )
        db.execute("DELETE FROM product_data")
    project = _service(catalog)
    project.open(path)
    _add(project, catalog, BLACK)
    project.close()
    products, hardware = _stored(path)
    # Only what the imported data lacks.
    assert products == [BLACK] and WHITE.encode() not in hardware

    # Complete without a catalog.
    dest = tmp_path / "alone.knxproj"
    assert export_knxproj(path, dest).missing_products == []
    assert _ids(dest, "Hardware", "Product") == [WHITE, BLACK]


def test_what_the_export_asks_the_project_does_not_wait_for_the_lock(
    tmp_path: Path,
) -> None:
    """Another thread, e.g. a product import, holds it: both answer at once, with nothing."""
    catalog = _catalog(tmp_path, white())
    path = _project(tmp_path, catalog, WHITE)
    project = _service(catalog)
    project.open(path)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with project.io_lock:
            held.set()
            release.wait(60)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(60)
        assert (project.program_refs(), project.product_refs()) == (set(), set())
    finally:
        release.set()
        holder.join()
    assert project.program_refs() == {PROGRAM}
    assert project.product_refs() == {(WHITE, PROGRAM)}
    project.close()


def test_opening_reads_no_product_data_without_a_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The data holds the application programs: only what can be incomplete is read, and once."""
    asked: list[set[str]] = []
    real = CoreProjectService.undeclared_products

    def undeclared(
        core: CoreProjectService, pid: str, programs: Collection[str]
    ) -> set[tuple[str, str]]:
        asked.append(set(programs))
        return real(core, pid, programs)

    monkeypatch.setattr(CoreProjectService, "undeclared_products", undeclared)
    catalog = _catalog(tmp_path, white())
    path = _project(tmp_path, catalog, WHITE)
    project = _service(catalog)
    project.open(path)
    project.close()
    assert asked == []

    # The catalog has the black one in another file than the program.
    file = tmp_path / "black.knxprod"
    file.write_bytes(black())
    catalog.import_knxprod(file)
    project.open(path)
    _add(project, catalog, BLACK)
    project.close()
    asked.clear()
    project.open(path)
    project.set_device_name(project.devices[0].node_id, "Button", "Renamed")
    project.close()
    assert asked == [{PROGRAM}]


def test_opening_asks_the_catalog_once_per_product(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not once per device, also when Save As opens the new file."""
    catalog = _catalog(tmp_path, white(), black())
    path = _project(tmp_path, catalog, WHITE, BLACK, WHITE, BLACK, WHITE)
    asked: list[str] = []
    real = catalog.has_product

    def has_product(product_id: str) -> bool:
        asked.append(product_id)
        return real(product_id)

    monkeypatch.setattr(catalog, "has_product", has_product)
    project = _service(catalog)
    project.open(path)
    assert len(project.devices) == 5
    assert sorted(asked) == sorted([WHITE, BLACK])

    asked.clear()
    project.save_as(tmp_path / "copy.xknx")
    assert len(project.devices) == 5
    assert sorted(asked) == sorted([WHITE, BLACK])
    project.close()
