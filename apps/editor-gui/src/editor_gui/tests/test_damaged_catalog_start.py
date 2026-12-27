"""The editor starts with a damaged or a locked product catalog, and without a log file: projects
open, products are imported, and the user is told. Each script runs in the whole app (see
:mod:`editor_gui.tests._touch_app`)."""

from __future__ import annotations

import multiprocessing
import sqlite3
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui import web
from editor_gui.app.frame import FrameMixin
from editor_gui.strings import S
from editor_gui.tests._touch_app import Phone, Steps, run_app
from xknxeditor.app.settings import SettingsProblem, report_problem
from xknxeditor.catalog import StoreTakenIn

# pyright: reportPrivateUsage=false


def _start(folder: Path, script: Any, log_blocked: bool = False) -> None:
    from xknxeditor.app import log_file

    logs = folder / "logs"
    if log_blocked:
        logs.write_text("no folder", encoding="utf-8")
    log_file.log_dir = lambda: logs
    run_app(folder, script)


def _run(folder: Path, script: Any, *, log_blocked: bool = False) -> None:
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as process:
        process.submit(_start, folder, script, log_blocked).result()


def _nothing(_phone: Phone) -> Steps:
    yield 5


def _use(phone: Phone, told: list[str]) -> Steps:
    """What the user is told, a project with its devices, and an import."""
    from xknxeditor.app.settings import config_dir

    # Nobody sees the app yet: what there is to tell waits.
    yield 30
    assert phone.app._toasts.items == []
    type(phone.hub).connected = property(lambda _self: True)  # type: ignore[assignment]

    def shown() -> str:
        return "\n".join(toast.text for toast in phone.app._toasts.items)

    yield from phone.until(lambda: all(text in shown() for text in told), "the toasts")
    phone.app._do_open_project(str(config_dir() / "files" / "house.xknx"))
    yield from phone.until(
        lambda: phone.project.is_open and not phone.app._progress_running,
        "the project",
    )
    yield 20
    assert len(phone.project.devices) == 2
    assert phone.project.unloaded_devices == []
    assert len(phone.app._catalog_service.get_products()) == 1
    phone.app._load_product(str(config_dir() / "files" / "product.knxprod"))
    yield from phone.until(lambda: not phone.app._progress_running, "the import")
    log = {r.event: r.payload for r in phone.app._log_service.get_records()}
    assert log["added applications to catalog"]["count"] == "1"


def _prepare(folder: Path) -> Path:
    """A start that makes the data folder, and the catalog in it."""
    from editor_gui.tests._touch_app import _product

    _run(folder, _nothing)
    (path,) = folder.rglob("catalog.xknxcatalog")
    (path.parent / "files" / "product.knxprod").write_bytes(_product()[0])
    return path


def _half(raw: bytes) -> bytes:
    return raw[: len(raw) // 2]


def _zeros(raw: bytes) -> bytes:
    return bytes(len(raw))


def _text(_raw: bytes) -> bytes:
    return b"This is no database.\n" * 100


def _pages(raw: bytes) -> bytes:
    return raw[:4096] + b"\xa5" * (len(raw) - 4096)


@pytest.mark.parametrize("damage", [_half, _zeros, _text, _pages])
def test_the_editor_starts_with_a_damaged_catalog(
    tmp_path: Path, damage: Callable[[bytes], bytes]
) -> None:
    path = _prepare(tmp_path)
    raw = damage(path.read_bytes())
    path.write_bytes(raw)
    kept = path.with_name(f"{path.name}.damaged")
    told = [
        S.CATALOG_DAMAGED.format(file=path.name, kept=kept.name),
        S.CATALOG_FILLED(1),
    ]
    _run(tmp_path, partial(_use, told=told))
    assert kept.read_bytes() == raw
    # Told once.
    _run(tmp_path, partial(_use, told=[]))


def test_the_editor_starts_with_a_locked_catalog_and_without_a_log(
    tmp_path: Path,
) -> None:
    path = _prepare(tmp_path)
    raw = path.read_bytes()
    logs = tmp_path / "logs"
    for file in logs.iterdir():
        file.unlink()
    logs.rmdir()
    told = [
        S.CATALOG_UNUSABLE.format(file=path.name, error="database is locked"),
        S.LOG_FILE_NOT_WRITTEN.split("{", maxsplit=1)[0] + str(logs),
    ]
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        _run(tmp_path, partial(_use, told=told), log_blocked=True)
        other.execute("ROLLBACK")
    assert path.read_bytes() == raw


def _frame_app(filled: StoreTakenIn | None, filling: bool) -> tuple[Any, list[Any]]:
    shown: list[Any] = []
    app = SimpleNamespace(
        _mirror_notice=None,
        _read_only_notice=None,
        _catalog_service=SimpleNamespace(take_filled=lambda: filled, filling=filling),
        _project_service=SimpleNamespace(take_notices=list),
        _log_service=SimpleNamespace(take_new=list),
        _log=SimpleNamespace(warning=lambda *_, **__: None, info=lambda *_, **__: None),
        _toasts=SimpleNamespace(
            add_records=lambda _records: None,
            add=lambda text, level, _seconds: shown.append((text, level)),
            render=lambda: None,
        ),
    )
    return cast(Any, app), shown


def test_the_user_reads_what_happened_to_the_catalog(tmp_path: Path) -> None:
    app, shown = _frame_app(StoreTakenIn(3, 1), filling=True)
    path = tmp_path / "catalog.xknxcatalog"
    report_problem(
        SettingsProblem("catalog_damaged", path, kept=tmp_path / "c.damaged")
    )
    FrameMixin._render_toasts(app)
    damaged = S.CATALOG_DAMAGED.format(file=path.name, kept="c.damaged")
    assert shown == [
        (f"{damaged} {S.CATALOG_BEING_FILLED}", "warning"),
        (S.CATALOG_FILLED(3), "success"),
        (S.CATALOG_NOT_FILLED(1), "warning"),
    ]


def test_it_waits_until_a_browser_shows_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, shown = _frame_app(StoreTakenIn(1), filling=False)
    hub = SimpleNamespace(connected=False)
    monkeypatch.setattr(web, "active_hub", hub)
    report_problem(SettingsProblem("no_log", tmp_path, detail="full"))
    FrameMixin._render_toasts(app)
    assert shown == []
    hub.connected = True
    FrameMixin._render_toasts(app)
    assert [text for text, _level in shown] == [
        S.LOG_FILE_NOT_WRITTEN.format(folder=tmp_path, error="full"),
        S.CATALOG_FILLED(1),
    ]
