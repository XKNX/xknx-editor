"""An export into the project store of ETS, as every user interface starts it: from the copy of the
project to the folder in the store."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock
from xml.etree import ElementTree as ET

import pytest

from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app import export_snapshot
from xknxeditor.app.export_snapshot import ExportSnapshot, capture_export
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.tests.export_evaluation_support import _content
from xknxeditor.proj.core.project_store import StoreFormat

# pyright: reportPrivateUsage=false


@pytest.fixture
def prepared(tmp_path: Path) -> Iterator[ExportSnapshot]:
    """A project with the product data it was imported with."""
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx")
    made = capture_export(project, project._catalog, project.download_generation)
    yield made
    made.cleanup()
    project.close()


def _write(
    prepared: ExportSnapshot,
    store: Path,
    *,
    copy_suffix: str | None = None,
    log: MagicMock | None = None,
) -> Path:
    built = prepared.write_to_store(
        store,
        prepared.evaluate(Event(), lambda _done, _text: None),
        installer_guid="8084aff1-f6d2-4368-b7f8-186ae9dadcaa",
        store_format=StoreFormat.ETS6,
        copy_suffix=copy_suffix,
        log=log or MagicMock(),
    )
    return store / built.pid


def _name(folder: Path) -> str | None:
    info = ET.fromstring((folder / "P").read_text("utf-8-sig")).find("ProjInfo")
    assert info is not None
    return info.get("Name")


def test_a_copy_goes_beside_the_project_under_a_free_id(
    prepared: ExportSnapshot, tmp_path: Path
) -> None:
    store = tmp_path / "store"
    first = _write(prepared, store)
    assert first.name == prepared.project.pid
    before = _content(first)

    copy = _write(prepared, store, copy_suffix="Copy")

    assert copy != first
    assert _name(copy) == f"{_name(first)} (Copy)"
    assert _content(first) == before
    # Without the suffix it takes the place of the project's folder.
    assert _write(prepared, store) == first
    assert {f.name for f in store.iterdir()} == {first.name, copy.name}


def test_a_project_with_its_product_data_does_not_need_the_catalog(
    prepared: ExportSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _content(_write(prepared, tmp_path / "with"))
    monkeypatch.setattr(
        export_snapshot,
        "collect_manufacturer_bundle",
        MagicMock(side_effect=OSError("archive unreadable")),
    )
    log = MagicMock()
    written = _write(prepared, tmp_path / "without", log=log)

    assert _content(written) == expected
    assert any(name.startswith("M-") for name in expected)
    log.warning.assert_called_once_with(
        "manufacturer bundle failed", error="OSError: archive unreadable"
    )
