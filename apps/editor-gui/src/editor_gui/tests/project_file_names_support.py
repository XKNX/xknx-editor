from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.app import lifecycle
from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.toasts import Toasts
from xknxeditor.app import settings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.proj.core.addressing import GroupAddressStyle

# pyright: reportPrivateUsage=false


_GA_EXPORT = """<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">
  <GroupRange Name="Licht" RangeStart="2048" RangeEnd="4095">
    <GroupRange Name="EG" RangeStart="2048" RangeEnd="2303">
      <GroupAddress Name="Wohnen" Address="1/0/1" DPTs="DPST-1-1" />
    </GroupRange>
  </GroupRange>
</GroupAddress-Export>"""


class _Answer:
    """A save dialog that was answered with ``path``."""

    def __init__(self, path: Path) -> None:
        self._path = str(path)

    def ready(self, _timeout: int = 0) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self._path


class _PortalAnswer(_Answer):
    """The portal's save dialog, which asked about replacing ``path`` itself."""

    error = ""
    selected_filter = ""


class _App(KnxGuiApp):
    """The app with only the parts these tests look at; the others do nothing."""

    def __init__(self) -> None:
        pass

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _run_bg(self, text: str, fn: Callable[[], None], **_options: Any) -> None:
        fn()

    def _run_short(self, text: str, fn: Callable[[], None]) -> None:
        fn()

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        return True


_DIALOGS = (
    "open_file",
    "url_folder",
    "url_files",
    "save_project",
    "save_as",
    "open_project",
    "export_knxproj",
    "export_ga_export",
    "projectstore",
    "installer_guid",
    "import_knxproj_save",
    "import_ga_export_save",
)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: data)
    monkeypatch.setattr(project_file, "config_dir", lambda: data)
    patch_app_global(monkeypatch, "others", list)
    monkeypatch.setattr(lifecycle, "PortalSaveDialog", _PortalAnswer)
    log = LogService()
    app = _App()
    app._log = Logger(log, "app")
    app._catalog_service = CatalogService(data / "c.xknxcatalog")
    app._project_service = ProjectService(app._catalog_service)
    app._project_service.set_logger(Logger(log, "project"))
    app._toasts = Toasts()
    app._bg_thread = app._import_thread = None
    app._bg_followups = deque()
    app._short_tasks = deque()
    app._overwrite_queue = []
    app._new_project_name = "Haus"
    app._new_project_style = GroupAddressStyle.THREE_LEVEL
    for name in _DIALOGS:
        setattr(app, f"_{name}_dialog", None)
    yield app
    app._project_service.close()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "projects"
    folder.mkdir()
    return folder
