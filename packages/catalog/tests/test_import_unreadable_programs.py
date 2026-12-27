"""The product data of a project with an application program that cannot be read: it is left out with
its hardware program, everything else gets into the catalog, and a later import adds it."""

from __future__ import annotations

from pathlib import Path

import pytest

from packages.catalog.tests.import_applications_support import _product, _rows, _xmls
from xknxeditor.catalog import CatalogService
from xknxeditor.catalog.db import knxprod_dir_for

# The program of the third application, the only one of the second device.
_BROKEN_APP = "M-00FA_A-0003-01-0000"
_BROKEN = "M-00FA_H-2-0_HP-0003-01-0000"
_READABLE = ["M-00FA_H-1-0_HP-0001-01-0000", "M-00FA_H-1-0_HP-0002-01-0000"]


def _broken(*, everything: bool = False) -> bytes:
    """The product archive with the third (or every) application program that cannot be read."""
    return _product(
        xmls=[
            xml.replace(b"<Dynamic>", b"<Dynamic><NoSuchElement />")
            if everything or _BROKEN_APP.encode() in xml
            else xml
            for xml in _xmls()
        ]
    )


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "cat.xknxcatalog"


@pytest.fixture
def catalog(db: Path) -> CatalogService:
    return CatalogService(db)


def _imported(catalog: CatalogService, content: bytes) -> list[str]:
    """Import ``content`` as the product data of a project: the programs missing."""
    missing: list[str] = []
    catalog.import_knxprod(content, require_catalog=False, unreadable=missing.append)
    return missing


def _programs(db: Path) -> dict[object, object]:
    return {
        program: application
        for program, application in _rows(
            db, "SELECT id, application_id FROM hardware_programs"
        )
    }


def test_the_others_are_in_the_catalog(catalog: CatalogService, db: Path) -> None:
    assert _imported(catalog, _broken()) == [_BROKEN]
    assert list(_programs(db)) == _READABLE
    for program in _READABLE:
        assert catalog.get_application_detail(program) is not None
    # Not as a product that has no application, as a power supply.
    assert not catalog.is_program_without_application(_BROKEN)
    # The catalog entries of the archive are there too, but for the program left out.
    assert {p.hardware2program_ref_id for p in catalog.list_products()} == set(
        _READABLE
    )


def test_none_can_be_read(catalog: CatalogService, db: Path) -> None:
    assert _imported(catalog, _broken(everything=True)) == [*_READABLE, _BROKEN]
    assert _programs(db) == {}
    assert _rows(db, "SELECT id FROM applications") == []


@pytest.mark.parametrize("project", [True, False], ids=["project", "knxprod"])
def test_a_later_import_adds_it(
    catalog: CatalogService, db: Path, project: bool
) -> None:
    _imported(catalog, _broken())
    # Again the same file: still not there, and still told.
    assert _imported(catalog, _broken()) == [_BROKEN]
    if project:
        assert _imported(catalog, _product()) == []
    else:
        catalog.import_knxprod(_product())
    assert _programs(db)[_BROKEN] == _BROKEN_APP
    assert catalog.get_application_detail(_BROKEN) is not None
    assert _BROKEN in {p.hardware2program_ref_id for p in catalog.list_products()}


def test_one_the_catalog_has_is_not_missing(catalog: CatalogService, db: Path) -> None:
    catalog.import_knxprod(_product())
    before = _programs(db)
    # The archive brings a program the catalog lacks, else nothing of it would be read.
    assert catalog.delete_product("M-00FA_H-1-0_P-1", _READABLE[0])
    assert _imported(catalog, _broken()) == []
    assert _programs(db) == before
    assert catalog.get_application_detail(_BROKEN) is not None


def test_a_knxprod_still_ends_with_the_error(catalog: CatalogService, db: Path) -> None:
    missing: list[str] = []
    with pytest.raises(Exception, match="NoSuchElement"):
        catalog.import_knxprod(_broken(), unreadable=missing.append)
    assert missing == []
    assert _programs(db) == {}
    assert list(knxprod_dir_for(db).glob("*.knxprod")) == []
