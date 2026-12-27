"""Parsing the application programs of a project before its product data goes into the catalog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from packages.catalog.tests.import_applications_support import _product, _rows
from xknxeditor.catalog import CatalogService
from xknxeditor.prod import parse_cache

_TABLES = ("applications", "hardware", "hardware_programs", "manufacturers")


@pytest.fixture(autouse=True)
def _helper_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """One helper process, also for application programs as small as these."""
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))


def test_the_import_only_stores_what_was_parsed_ahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _product()
    plain = CatalogService(tmp_path / "plain.xknxcatalog", tmp_path / "plain")
    plain.import_knxprod(content, require_catalog=False)

    db = tmp_path / "ahead.xknxcatalog"
    service = CatalogService(db, tmp_path / "cache")
    parsed = service.parse_ahead(content)
    assert len(parsed) == 4
    assert service.list_applications() == []

    def no_pool(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("parsed again")

    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", no_pool)
    service.import_knxprod(content, require_catalog=False, parsed=parsed)
    for table in _TABLES:
        query = f"SELECT * FROM {table}"
        rows = [
            [Path(v).name if str(v).endswith(".knxprod") else v for v in row]
            for row in _rows(db, query)
        ]
        assert rows == [
            [Path(v).name if str(v).endswith(".knxprod") else v for v in row]
            for row in _rows(tmp_path / "plain.xknxcatalog", query)
        ]
    app = service.get_application("M-00FA_A-0001-01-0000")
    assert app is not None and app.name == "Calc"


def test_nothing_is_parsed_that_the_catalog_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _product()
    service = CatalogService(tmp_path / "c.xknxcatalog", tmp_path / "cache")
    service.import_knxprod(content, require_catalog=False)

    def no_read(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("read again")

    from xknxeditor.prod.archive import Archive

    monkeypatch.setattr(Archive, "read_application_xml", no_read)
    assert service.parse_ahead(content) == {}
