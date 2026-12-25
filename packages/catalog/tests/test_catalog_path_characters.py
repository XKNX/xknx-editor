"""The catalog's path is taken as it is, while ``DATABASE_URL`` stays an address."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from xknxeditor.catalog import CatalogService, db, default_db_url
from xknxeditor.catalog.db import make_engine

_NAMES = [
    "Haus%201",
    "50%fertig",
    "EG #1",
    "Licht & Co",
    *([] if sys.platform == "win32" else ["Haus?mode=ro"]),
]


@pytest.mark.parametrize("name", _NAMES)
def test_the_catalog_lies_in_the_folder_named(tmp_path: Path, name: str) -> None:
    folder = tmp_path / name
    folder.mkdir()
    service = CatalogService(folder / f"{name}.xknxcatalog")
    service.close()
    assert (folder / f"{name}.xknxcatalog").is_file()
    assert [p.name for p in tmp_path.iterdir()] == [name]


def test_the_default_catalog_is_found_in_any_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    folder = tmp_path / "Haus%201"
    (folder / "data").mkdir(parents=True)
    monkeypatch.setattr(db, "_PACKAGE_DIR", folder)
    make_engine(default_db_url()).dispose()
    assert (folder / "data" / "catalog.db").is_file()


def test_database_url_is_an_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path.as_posix()}/my%20catalog.db?timeout=5"
    monkeypatch.setenv("DATABASE_URL", url)
    assert default_db_url() == url
    make_engine(default_db_url()).dispose()
    assert [p.name for p in tmp_path.iterdir()] == [
        Path(make_url(url).database or "").name
    ]
