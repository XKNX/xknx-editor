"""The catalog keeps the product file of each variant of a hardware, not only that of the program
the variants share."""

from __future__ import annotations

import io
import os
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest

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
from xknxeditor.catalog import CatalogService
from xknxeditor.catalog.core.product_members import product_members

_OTHER_TEXT = (b'Name="Tasterschnittstelle', b'Name="Other Tasterschnittstelle')


@pytest.fixture
def svc(tmp_path: Path) -> CatalogService:
    return CatalogService(tmp_path / "cat.xknxcatalog")


def _file(svc: CatalogService, product: str) -> Path:
    source = svc.get_product_source(product, PROGRAM)
    assert source is not None and source[1] == "M-0008"
    return Path(source[0])


def _program_file(svc: CatalogService) -> Path:
    source = svc.get_program_source(PROGRAM)
    assert source is not None
    return Path(source[0])


def _sql(tmp_path: Path, statement: str) -> list[tuple[str, ...]]:
    with sqlite3.connect(tmp_path / "cat.xknxcatalog") as db:
        return db.execute(statement).fetchall()


def _much_later() -> float:
    return time.time() + 7200


@pytest.mark.parametrize("white_first", [True, False])
def test_each_variant_has_its_own_file(svc: CatalogService, white_first: bool) -> None:
    files = {WHITE: white(), BLACK: black(_OTHER_TEXT)}
    order = [WHITE, BLACK] if white_first else [BLACK, WHITE]
    stored = {product: svc.import_knxprod(files[product]) for product in order}
    for product, path in stored.items():
        assert _file(svc, product) == path
        assert path.read_bytes() == files[product]
    # The application is still that of the first file.
    assert _program_file(svc) == stored[order[0]]
    # The start of the editor removes neither file.
    svc.tidy_store(now=_much_later())
    assert all(path.exists() for path in stored.values())


def test_a_product_stays_with_its_first_file(svc: CatalogService) -> None:
    svc.import_knxprod(white())
    first = svc.import_knxprod(black())
    second = svc.import_knxprod(black(_OTHER_TEXT))
    assert second != first and _file(svc, BLACK) == first
    # Nothing refers to the second one: not stored.
    assert not second.exists()
    # Without the first file, it takes the other one.
    first.unlink()
    svc.import_knxprod(black(_OTHER_TEXT))
    assert _file(svc, BLACK) == second and second.exists()


def test_a_missing_file_of_a_product_is_brought_back(svc: CatalogService) -> None:
    first = svc.import_knxprod(white())
    second = svc.import_knxprod(black())
    second.unlink()
    # Until then its program's file is all there is.
    assert _file(svc, BLACK) == first
    svc.import_knxprod(black())
    assert _file(svc, BLACK) == second and second.exists()


@pytest.mark.parametrize("deleted", [WHITE, BLACK])
def test_deleting_one_variant_leaves_the_other_complete(
    svc: CatalogService, deleted: str
) -> None:
    program_file = svc.import_knxprod(white())
    black_file = svc.import_knxprod(black())
    plan = svc.plan_product_deletion(deleted)
    deletion = svc.delete_product(deleted)
    assert deletion is not None and deletion == plan
    assert deletion.removed_programs == []
    # The program still reads its application from the first file, also without its product.
    assert program_file.exists()
    assert black_file.exists() == (deleted == WHITE)
    assert deletion.removed_files == ([] if deleted == WHITE else [str(black_file)])
    left = BLACK if deleted == WHITE else WHITE
    assert _file(svc, left) == (black_file if left == BLACK else program_file)
    assert svc.get_application(APP) is not None
    svc.tidy_store(now=_much_later())
    assert _file(svc, left).exists() and program_file.exists()

    # With the last one everything goes.
    last = svc.delete_product(left)
    assert last is not None and last.removed_programs == [PROGRAM]
    assert not program_file.exists() and not black_file.exists()


def test_a_deleted_variant_comes_back(svc: CatalogService) -> None:
    svc.import_knxprod(white())
    path = svc.import_knxprod(black())
    svc.delete_product(BLACK)
    assert svc.import_knxprod(black()) == path
    assert _file(svc, BLACK) == path and path.exists()


def test_a_variant_a_device_uses_keeps_its_file(svc: CatalogService) -> None:
    """From a project, without a catalog item: its program stays for the devices that use it."""
    svc.import_knxprod(_without_catalog(white()), require_catalog=False)
    path = svc.import_knxprod(_without_catalog(black()), require_catalog=False)
    assert _file(svc, BLACK) == path
    deletion = svc.delete_product(BLACK, needed={PROGRAM})
    assert deletion is not None and deletion.removed_files == []
    assert _file(svc, BLACK) == path and path.exists()


def _without_catalog(content: bytes) -> bytes:
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in source.namelist():
            if not name.endswith("/Catalog.xml"):
                out.writestr(source.getinfo(name), source.read(name))
    return product_members(buffer.getvalue())


def test_a_project_brings_the_variant_the_catalog_lacks(svc: CatalogService) -> None:
    first = svc.import_knxprod(white())
    second = svc.import_knxprod(_without_catalog(black()), require_catalog=False)
    assert _program_file(svc) == first and _file(svc, BLACK) == second
    (found,) = [p for p in svc.list_products() if p.product_ref_id == BLACK]
    assert (found.name, found.order_number) == (BLACK_NAME, BLACK_NUMBER)
    # One with products the catalog has is still not stored.
    third = svc.import_knxprod(_without_catalog(white()), require_catalog=False)
    assert not third.exists() and _file(svc, WHITE) == first


def _as_older_version(tmp_path: Path) -> None:
    _sql(tmp_path, "DROP TABLE product_files")
    _sql(tmp_path, "DELETE FROM catalog_markers")


def test_a_catalog_of_an_older_version_keeps_its_data(tmp_path: Path) -> None:
    before = CatalogService(tmp_path / "cat.xknxcatalog")
    first = before.import_knxprod(white())
    second = before.import_knxprod(black())
    listed = before.list_products()
    _as_older_version(tmp_path)
    # That version did not keep the second file.
    second.unlink()

    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    assert svc.list_products() == listed
    assert _file(svc, WHITE) == _file(svc, BLACK) == first
    svc.tidy_store()
    # Noted is only what the file has.
    assert _sql(tmp_path, "SELECT product_ref_id, knxprod_path FROM product_files") == [
        (WHITE, str(first))
    ]
    # Importing the variant again completes the catalog.
    assert svc.import_knxprod(black()) == second
    assert _file(svc, BLACK) == second and second.exists()
    assert _program_file(svc) == first


def test_files_are_noted_with_the_file_of_their_program_first(tmp_path: Path) -> None:
    before = CatalogService(tmp_path / "cat.xknxcatalog")
    first = before.import_knxprod(white())
    _as_older_version(tmp_path)
    # Another file with the same product, that another program reads its data from.
    other = first.with_name("0" * 64 + ".knxprod")
    other.write_bytes(white())
    _sql(
        tmp_path,
        "INSERT INTO hardware_programs (id, hardware_id, knxprod_path)"
        f" SELECT 'M-0008_H-other', hardware_id, '{other}' FROM hardware_programs",
    )
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    svc.tidy_store()
    assert _file(svc, WHITE) == first


def test_a_file_that_cannot_be_read_now_is_noted_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.catalog.core import upload

    before = CatalogService(tmp_path / "cat.xknxcatalog")
    before.import_knxprod(white())
    _as_older_version(tmp_path)
    svc = CatalogService(tmp_path / "cat.xknxcatalog")
    read = upload.archive_versions

    def refused(*_args: object, **_kwargs: object) -> None:
        raise PermissionError

    monkeypatch.setattr(upload, "archive_versions", refused)
    svc.tidy_store()
    assert _sql(tmp_path, "SELECT * FROM product_files") == []
    monkeypatch.setattr(upload, "archive_versions", read)
    svc.tidy_store()
    assert len(_sql(tmp_path, "SELECT * FROM product_files")) == 1


def test_the_text_of_a_variant_is_read_from_its_own_file(svc: CatalogService) -> None:
    svc.import_knxprod(white())
    german = b'<Language Identifier="de-DE">'
    svc.import_knxprod(
        black(
            (b'<Language Identifier="en-US">', german),
            (b'Text="Button interface, black" />', b'Text="Schwarz" />'),
        )
    )
    assert svc.product_text(PROGRAM, BLACK, "de-DE") == "Schwarz"
    assert svc.product_text(PROGRAM, WHITE, "de-DE") is None


def test_the_names_of_a_variant_are_read_from_its_own_file(
    svc: CatalogService, tmp_path: Path
) -> None:
    svc.import_knxprod(white())
    path = svc.import_knxprod(
        black((b'<Language Identifier="en-US">', b'<Language Identifier="de-DE">'))
    )
    names = _sql(tmp_path, "SELECT ref_id, names FROM translated_names ORDER BY ref_id")
    assert any(ref == BLACK for ref, _ in names)
    _sql(tmp_path, "DELETE FROM translated_names")
    _sql(tmp_path, "DELETE FROM catalog_markers WHERE name LIKE 'names-read:%'")
    os.utime(path)
    svc.tidy_store()
    found = _sql(tmp_path, "SELECT ref_id, names FROM translated_names ORDER BY ref_id")
    assert found == names
