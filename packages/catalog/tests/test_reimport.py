"""Importing a file again: skipped only when the catalog has everything of it, and listing every
version the file provides, whichever file the catalog has it from."""

from __future__ import annotations

import io
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest

from xknxeditor.catalog import CatalogService, ProductSummary
from xknxeditor.catalog.core import upload
from xknxeditor.catalog.core.archive_versions import archive_versions
from xknxeditor.prod import Archive

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)

_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_PROGRAM = f"{_HW}_HP-7072-21-5CC3-O000A"
_PRODUCT = f"{_HW}_P-5192.2000"
_ITEM = f"{_PROGRAM}_CI-5192.2000-1"
# The second version two_versions() adds: another product on another hardware program.
_PROGRAM_2 = f"{_HW}_HP-7072-22-5CC3-O000A"
_PRODUCT_2 = f"{_HW}_P-5192.2001"
_ITEM_2 = f"{_PROGRAM_2}_CI-5192.2001-1"


def test_first_resolution_uses_the_imported_application_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "catalog.db"
    catalog = CatalogService(db)
    stored = catalog.import_knxprod(_FIXTURE.read_bytes())
    catalog.close()

    reads: list[str] = []
    read_application = Archive.get_application_xml

    def read(archive: Archive, manufacturer_id: str, app_id: str) -> bytes | None:
        reads.append(app_id)
        return read_application(archive, manufacturer_id, app_id)

    monkeypatch.setattr(Archive, "get_application_xml", read)
    catalog = CatalogService(db)
    app_id = "M-0008_A-7072-21-5CC3-O000A"
    application = catalog.get_application(app_id)
    assert application is not None and application.id == app_id
    assert reads == []

    stat = stored.stat()
    os.utime(stored, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert catalog.get_application(app_id) is not None
    assert reads == [app_id]
    catalog.close()


def two_versions(content: bytes) -> bytes:
    """The Gira fixture with a second version: product 5192 01 on its own hardware program (with
    the same application)."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = data.replace(
                    b"</Products>",
                    f'<Product Id="{_PRODUCT_2}" Text="Button interface 2" OrderNumber="5192 01"'
                    ' IsRailMounted="false" DefaultLanguage="en-US" /></Products>'.encode(),
                ).replace(
                    b"</Hardware2Programs>",
                    f'<Hardware2Program Id="{_PROGRAM_2}" MediumTypes="MT-0">'
                    '<ApplicationProgramRef RefId="M-0008_A-7072-21-5CC3-O000A" />'
                    "</Hardware2Program></Hardware2Programs>".encode(),
                )
            elif name.endswith("/Catalog.xml"):
                # Into the inner section, the first one to close.
                data = data.replace(
                    b"</CatalogSection>",
                    f'<CatalogItem Id="{_ITEM_2}" Name="Button interface 2" Number="1"'
                    f' ProductRefId="{_PRODUCT_2}" Hardware2ProgramRefId="{_PROGRAM_2}"'
                    ' DefaultLanguage="en-US" /></CatalogSection>'.encode(),
                    1,
                )
            out.writestr(name, data)
    return buffer.getvalue()


def _versions(products: list[ProductSummary]) -> set[tuple[str, str]]:
    return {(p.product_ref_id, p.hardware2program_ref_id) for p in products}


def test_the_versions_of_an_archive_are_read_from_its_lists() -> None:
    provided = archive_versions(two_versions(_FIXTURE.read_bytes()))
    assert provided.items == {_ITEM, _ITEM_2}
    assert provided.programs == {_PROGRAM, _PROGRAM_2}
    assert provided.versions == {(_PRODUCT, _PROGRAM), (_PRODUCT_2, _PROGRAM_2)}


def test_a_file_the_catalog_has_completely_is_not_loaded_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    content = two_versions(_FIXTURE.read_bytes())
    stored = svc.import_knxprod(content)

    def no_load(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the archive was loaded again")

    monkeypatch.setattr(upload, "load", no_load)
    assert svc.import_knxprod(content) == stored
    assert _versions(svc.products_for_archive(content)) == {
        (_PRODUCT, _PROGRAM),
        (_PRODUCT_2, _PROGRAM_2),
    }


def test_a_deleted_version_comes_back_from_the_same_file(tmp_path: Path) -> None:
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    content = two_versions(_FIXTURE.read_bytes())
    stored = svc.import_knxprod(content)
    deletion = svc.delete_product(_PRODUCT_2, _PROGRAM_2)
    assert deletion is not None and deletion.removed_programs == [_PROGRAM_2]
    # The other version still reads its data from the stored archive.
    assert stored.exists()
    assert _versions(svc.list_products()) == {(_PRODUCT, _PROGRAM)}

    assert svc.import_knxprod(content) == stored
    assert _versions(svc.list_products()) == {
        (_PRODUCT, _PROGRAM),
        (_PRODUCT_2, _PROGRAM_2),
    }
    assert svc.get_program_source(_PROGRAM_2) == (str(stored), "M-0008")


def test_versions_from_another_file_are_listed(tmp_path: Path) -> None:
    small = _FIXTURE.read_bytes()
    large = two_versions(small)
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    small_stored = svc.import_knxprod(small)
    svc.import_knxprod(large)
    # The shared version stays with the file it came from, and is listed for both files.
    assert svc.get_program_source(_PROGRAM) == (str(small_stored), "M-0008")
    assert _versions(svc.products_for_archive(large)) == {
        (_PRODUCT, _PROGRAM),
        (_PRODUCT_2, _PROGRAM_2),
    }
    assert _versions(svc.products_for_archive(small)) == {(_PRODUCT, _PROGRAM)}


def test_the_smaller_file_after_the_larger_one_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    small = _FIXTURE.read_bytes()
    large = two_versions(small)
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    large_stored = svc.import_knxprod(large)

    def no_load(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the archive was loaded")

    monkeypatch.setattr(upload, "load", no_load)
    small_stored = svc.import_knxprod(small)
    # Nothing refers to the smaller file, so it is not stored.
    assert not small_stored.exists()
    assert svc.get_program_source(_PROGRAM) == (str(large_stored), "M-0008")
    assert _versions(svc.products_for_archive(small)) == {(_PRODUCT, _PROGRAM)}


def converted_without_catalog(content: bytes) -> bytes:
    """``content`` as a product database converts whose products have no catalog entry: no
    ``Catalog.xml``, and its ``Hardware.xml`` written by the conversion."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Catalog.xml"):
                continue
            if name.endswith("/Hardware.xml"):
                data = data.replace(b'CreatedBy="CvNext"', b'CreatedBy="knxconv"', 1)
            out.writestr(name, data)
    return buffer.getvalue()


def test_a_product_database_converted_without_catalog_entries_is_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = converted_without_catalog(two_versions(_FIXTURE.read_bytes()))
    # Each product of the hardware with each of its hardware programs.
    provided = archive_versions(content)
    assert provided.items == frozenset()
    assert provided.programs == {_PROGRAM, _PROGRAM_2}
    assert provided.versions == {
        (_PRODUCT, _PROGRAM),
        (_PRODUCT, _PROGRAM_2),
        (_PRODUCT_2, _PROGRAM),
        (_PRODUCT_2, _PROGRAM_2),
    }

    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    stored = svc.import_knxprod(content)
    assert svc.get_program_source(_PROGRAM_2) == (str(stored), "M-0008")
    assert svc.get_program_application_id(_PROGRAM) == "M-0008_A-7072-21-5CC3-O000A"
    # No catalog item, but the application program came with it: in the catalog's list too.
    assert _versions(svc.list_products()) == provided.versions
    listed = svc.products_for_archive(content)
    assert _versions(listed) == provided.versions
    first = next(p for p in listed if p.hardware2program_ref_id == _PROGRAM)
    assert first.manufacturer_id == "M-0008"
    assert first.application_id == "M-0008_A-7072-21-5CC3-O000A"
    assert first.name

    # Imported again: the catalog has it all.
    def no_load(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the archive was loaded again")

    monkeypatch.setattr(upload, "load", no_load)
    assert svc.import_knxprod(content) == stored


def test_a_product_converted_without_catalog_exports_and_imports_again(
    tmp_path: Path,
) -> None:
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    svc.import_knxprod(converted_without_catalog(_FIXTURE.read_bytes()))
    exported = svc.product_archive(_PROGRAM)
    assert exported is not None
    again = CatalogService(tmp_path / "again.xknxcatalog")
    again.import_knxprod(exported)
    assert again.get_program_application_id(_PROGRAM) == "M-0008_A-7072-21-5CC3-O000A"
    assert _versions(again.products_for_archive(exported)) == {(_PRODUCT, _PROGRAM)}


def _order_numbers(products: list[ProductSummary]) -> dict[str, str | None]:
    return {p.product_ref_id: p.order_number for p in products}


def test_each_product_of_a_hardware_keeps_its_own_order_number(tmp_path: Path) -> None:
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    content = two_versions(_FIXTURE.read_bytes())
    svc.import_knxprod(content)
    expected = {_PRODUCT: "5192 00", _PRODUCT_2: "5192 01"}
    assert _order_numbers(svc.list_products()) == expected
    assert _order_numbers(svc.products_for_archive(content)) == expected
    found = svc.find_products_for_application(
        manufacturer_id="M-0008", application_number=0x7072
    )
    assert _order_numbers(found) == expected
    # Product data without catalog items: each version with its product's order number.
    bare = CatalogService(tmp_path / "bare.xknxcatalog")
    converted = converted_without_catalog(content)
    bare.import_knxprod(converted)
    listed = bare.products_for_archive(converted)
    assert {(p.product_ref_id, p.order_number) for p in listed} == set(expected.items())


def test_a_catalog_without_the_products_values_shows_the_hardwares(
    tmp_path: Path,
) -> None:
    # A catalog imported by an older version keeps the order number per hardware only.
    db = tmp_path / "cat.xknxcatalog"
    svc = CatalogService(db)
    svc.import_knxprod(two_versions(_FIXTURE.read_bytes()))
    svc.close()
    with sqlite3.connect(db) as connection:
        connection.execute("DELETE FROM hardware_products")
    svc = CatalogService(db)
    try:
        assert _order_numbers(svc.list_products()) == {
            _PRODUCT: "5192 00",
            _PRODUCT_2: "5192 00",
        }
    finally:
        svc.close()


def test_deleting_the_last_product_of_a_hardware_removes_its_products(
    tmp_path: Path,
) -> None:
    db = tmp_path / "cat.xknxcatalog"
    svc = CatalogService(db)
    svc.import_knxprod(two_versions(_FIXTURE.read_bytes()))
    assert svc.delete_product(_PRODUCT_2, _PROGRAM_2) is not None
    deletion = svc.delete_product(_PRODUCT, _PROGRAM)
    assert deletion is not None and deletion.removed_hardware == [_HW]
    svc.close()
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM hardware_products"
        ).fetchone() == (0,)
