"""A recent project in a folder that cannot be looked into, such as on a server that is off: the
editor starts without it, and picking it in Open Recent tells why it does not open."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import settings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.plugins.project.tests._no_access import HOW, no_access

# pyright: reportPrivateUsage=false


class _App(KnxGuiApp):
    """The app with the real project service, settings and log; its other parts do nothing."""

    def __init__(self, data: Path) -> None:
        self.log = LogService()
        self._log = Logger(self.log, "app")
        self._catalog_service = CatalogService(data / "c.xknxcatalog")
        self._project_service = ProjectService(self._catalog_service)
        self._project_service.set_logger(Logger(self.log, "project"))
        self._bg_thread = self._import_thread = None
        self.no_connect = True
        self.startup_file = self.startup_password_file = None
        self._backups_plugin = self.backups = MagicMock()

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _run_bg(self, text: str, fn: Callable[[], None], **_options: Any) -> None:
        fn()

    def logged(self, level: str) -> list[tuple[str, str]]:
        """What the app logged at ``level``: the message and its error."""
        return [
            (r.event, r.payload.get("error", ""))
            for r in self.log.get_records()
            if r.plugin == "app" and r.level == level
        ]


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: data)
    monkeypatch.setattr(project_file, "config_dir", lambda: data)
    patch_app_global(monkeypatch, "others", list)
    app = _App(data)
    yield app
    app._project_service.close()


@pytest.fixture
def home(app: _App, tmp_path: Path) -> Path:
    """The project of the last session, with Open Last Project on Startup on."""
    home = tmp_path / "share" / "house.xknx"
    home.parent.mkdir()
    app._project_service.new(home)
    app._project_service.close()
    app._add_recent(str(home))
    app._set_open_last_project_enabled(True)
    return home


def test_the_last_project_opens_at_the_start(app: _App, home: Path) -> None:
    app._start_session()
    assert app._project_service.path == home


@pytest.mark.parametrize("how", HOW)
def test_the_editor_starts_without_a_last_project_it_cannot_access(
    app: _App, home: Path, how: str
) -> None:
    with no_access(home.parent, how):
        app._start_session()
    assert not app._project_service.is_open
    # As for a missing file: only the log tells it, and why.
    app.backups.offer_restore.assert_not_called()
    assert app.logged("error") == []
    (error,) = [
        error for event, error in app.logged("info") if "cannot be accessed" in event
    ]
    assert home.name in error
    assert app._recent_files() == [str(home)]


@pytest.mark.parametrize("name", ["house.xknx", "house"])
@pytest.mark.parametrize("how", HOW)
def test_open_recent_tells_that_the_project_cannot_be_accessed(
    app: _App, home: Path, how: str, name: str
) -> None:
    picked = str(home.with_name(name))
    app._add_recent(picked)
    recent = app._recent_files()
    with no_access(home.parent, how):
        app._do_open_project(picked)
    app.backups.offer_restore.assert_called_once_with(str(home))
    ((event, error),) = app.logged("error")
    assert event == "project file cannot be accessed"
    assert home.name in error
    # It is there again once the server is on.
    assert app._recent_files() == recent


def test_a_missing_project_leaves_open_recent(app: _App, home: Path) -> None:
    home.unlink()
    app._do_open_project(str(home))
    app.backups.offer_restore.assert_called_once_with(str(home))
    assert app.logged("error") == [("project file no longer exists", "")]
    assert app._recent_files() == []


@pytest.mark.parametrize("step", ["_last_project_to_reopen", "_do_open_project"])
def test_no_error_with_the_last_project_stops_the_start(
    app: _App, home: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def fail(*_args: object, **_options: object) -> None:
        raise ValueError("embedded null byte")

    monkeypatch.setattr(app, step, fail)
    app._start_session()
    assert not app._project_service.is_open
    ((_event, error),) = app.logged("error")
    assert error == "ValueError: embedded null byte"
