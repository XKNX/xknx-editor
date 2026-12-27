"""A damaged catalog is replaced, told and filled in the background; with one that cannot be opened
the editor uses an empty one."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from editor_gui.strings import S
from xknxeditor.app import running_tasks, settings
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.settings import SettingsProblem
from xknxeditor.catalog import CatalogService as Catalog
from xknxeditor.catalog import CatalogUnusableError, StoreTakenIn
from xknxeditor.prod.errors import ImportCancelled

_FIXTURE = (
    Path(__file__).parents[7]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A catalog with one product."""
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    path = tmp_path / "catalog.xknxcatalog"
    catalog = CatalogService(path)
    assert len(catalog.import_knxprod(_FIXTURE)) == 1
    catalog.close_snapshot_catalog()
    return path


def _tend(catalog: CatalogService) -> None:
    """Frames until the new catalog is filled."""
    catalog.tend()
    until = time.monotonic() + 60
    while catalog.filling:
        assert time.monotonic() < until
        time.sleep(0.01)
        catalog.tend()


def _damage_later(path: Path) -> None:
    raw = path.read_bytes()
    path.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))


def test_a_damaged_catalog_is_told_and_filled(path: Path) -> None:
    path.write_bytes(b"no database")
    catalog = CatalogService(path)
    filled: list[int] = []
    catalog.on_filled = lambda: filled.append(len(catalog.get_products()))
    _tend(catalog)
    kept = path.with_name(f"{path.name}.damaged")
    assert settings.take_problems() == [
        SettingsProblem("catalog_damaged", path, kept=kept)
    ]
    assert len(catalog.get_products()) == 1
    assert filled == [1]
    assert catalog.take_filled() == StoreTakenIn(1, 0)
    assert catalog.take_filled() is None
    # The next start has nothing to do.
    catalog.close_snapshot_catalog()
    catalog = CatalogService(path)
    catalog.tend()
    assert not catalog.filling
    assert settings.take_problems() == []


def test_damage_noticed_while_the_editor_runs(path: Path) -> None:
    catalog = CatalogService(path)
    assert len(catalog.get_products()) == 1
    catalog.close_snapshot_catalog()
    for number in ("", "-2"):
        _damage_later(path)
        catalog.refresh()
        assert catalog.get_products() == []
        _tend(catalog)
        assert [p.kept for p in settings.take_problems()] == [
            path.with_name(f"{path.name}.damaged{number}")
        ]
        assert catalog.take_filled() == StoreTakenIn(1, 0)
        assert len(catalog.get_products()) == 1
        catalog.close_snapshot_catalog()


def test_damage_a_copy_of_the_project_notices(path: Path) -> None:
    catalog = CatalogService(path)
    catalog.close_snapshot_catalog()
    _damage_later(path)
    copy = catalog.snapshot_catalog()()
    assert copy.get_products() == []
    copy.close_snapshot_catalog()
    _tend(catalog)
    assert [p.kind for p in settings.take_problems()] == ["catalog_damaged"]
    assert len(catalog.get_products()) == 1


def test_filling_goes_on_at_the_next_start(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = CatalogService(path)
    assert len(catalog.get_products()) == 1
    catalog.close_snapshot_catalog()
    _damage_later(path)
    assert catalog.product_facts("unknown") is None
    started = threading.Event()
    real = Catalog.take_in_store

    def slow(
        self: Catalog,
        *,
        cancel: threading.Event,
        taken_in: Callable[[], None] | None = None,
    ) -> StoreTakenIn:
        started.set()
        cancel.wait(30)
        raise ImportCancelled

    monkeypatch.setattr(Catalog, "take_in_store", slow)
    catalog.tend()
    assert started.wait(30)
    # What the old catalog had is not shown any more.
    assert catalog.get_products() == []
    # Known at the exit, but nothing would be lost.
    assert [(t.label, t.asks) for t in running_tasks.tasks()] == [
        (S.FILLING_CATALOG, False)
    ]
    catalog.stop_filling()
    assert not catalog.filling
    assert catalog.take_filled() is None
    catalog.close_snapshot_catalog()

    monkeypatch.setattr(Catalog, "take_in_store", real)
    catalog = CatalogService(path)
    _tend(catalog)
    assert len(catalog.get_products()) == 1


def test_a_locked_catalog_is_left_and_an_empty_one_used(path: Path) -> None:
    raw = path.read_bytes()
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        catalog = CatalogService(path)
        other.execute("ROLLBACK")
    (problem,) = settings.take_problems()
    assert (problem.kind, problem.path) == ("catalog_unusable", path)
    assert problem.detail == "database is locked"
    # A copy uses the empty one too.
    for used in (catalog, catalog.snapshot_catalog()()):
        assert used.get_products() == []
        used.close_snapshot_catalog()
    assert len(catalog.import_knxprod(_FIXTURE)) == 1
    catalog.tend()
    assert not catalog.filling
    catalog.close_snapshot_catalog()
    assert path.read_bytes() == raw
    assert sorted(p.name for p in path.parent.iterdir() if p.is_file()) == [path.name]
    # The next start has the user's again.
    assert len(CatalogService(path).get_products()) == 1
    assert settings.take_problems() == []


def test_an_import_into_a_locked_catalog_says_why(path: Path) -> None:
    catalog = CatalogService(path)
    product = catalog.get_products()[0]
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(CatalogUnusableError) as error:
            catalog.delete_product(product.product_ref_id)
        other.execute("ROLLBACK")
    assert str(error.value) == S.CATALOG_NOT_USABLE_NOW.format(
        error="database is locked"
    )
    assert len(catalog.get_products()) == 1
