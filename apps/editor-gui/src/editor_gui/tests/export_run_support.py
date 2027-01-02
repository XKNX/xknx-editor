"""The app with what an export of the open project uses, and a project whose devices need an
evaluation."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import export_snapshot, settings
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.project_model_integration_support import (
    _activate_tree_objects,
    _import,
    _reopen,
    _with_allocator_application,
    _with_tree_application,
)
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.proj.core import export_inputs
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.project_store import StoreFormat

# pyright: reportPrivateUsage=false

MODES = ("archive", "ets", "store")
_GUID = "8084aff1-f6d2-4368-b7f8-186ae9dadcaa"


class _App(KnxGuiApp):
    """Only what an export of the open project uses."""

    def __init__(self, project: ProjectService, folder: Path) -> None:
        self._project_service = project
        self._catalog_service = project._catalog
        self._ui_executor = MainThreadExecutor()
        self._myknx_thread = None
        self._log = MagicMock()
        self._flash_toast = MagicMock()
        self._show_export_failure = MagicMock()
        self._show_ets_result = MagicMock()
        self._add_recent = MagicMock()
        self._export_remove_unused = False
        self._export_schema = "23"
        self._export_for_editor = False
        self._ets_is5 = False
        self._projectstore_format = StoreFormat.ETS6
        self._progress_running = False
        self._progress_cancel = None
        self.folder = folder
        self.stages: list[tuple[float | None, str]] = []

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        self.stages.append((fraction, stage))

    def export(self, mode: str = "archive", name: str = "export") -> Path:
        """Click the export ``mode``; gives what it writes."""
        project = self._project_service
        session = project.download_generation
        if mode == "store":
            store = self.folder / name
            assert project.pid is not None
            self._export_to_ets6_projectstore(store, _GUID, session, create_copy=False)
            return store / project.pid
        dest = self.folder / f"{name}.knxproj"
        if mode == "ets":
            self._do_export_via_ets(str(dest), session, accept_untested=True)
        else:
            self._do_export_knxproj(str(dest), session)
        return dest

    def frame(self) -> None:
        self._ui_executor.drain()
        self._project_service.take_calculated_values()

    def finish(self) -> None:
        thread = self._myknx_thread
        assert thread is not None
        wait_until(
            lambda: not thread.is_alive(), "the end of the export", step=self.frame
        )
        self.frame()
        self.frame()

    def errors(self) -> list[Any]:
        return self._log.error.call_args_list


class _Evaluation:
    """Holds the evaluation of the devices until ``go``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started = threading.Event()
        self.go = threading.Event()
        self.on_ui_thread = False
        self.count = 0
        self.fail: Exception | None = None
        ui_thread = threading.current_thread()
        evaluate = export_inputs.group_object_tree_xml

        def held(*args: Any) -> str:
            self.count += 1
            if threading.current_thread() is ui_thread:
                self.on_ui_thread = True
            else:
                self.started.set()
                assert self.go.wait(60)
            if self.fail is not None:
                raise self.fail
            return evaluate(*args)

        monkeypatch.setattr(export_inputs, "group_object_tree_xml", held)


@pytest.fixture
def evaluation(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Evaluation]:
    held = _Evaluation(monkeypatch)
    yield held
    held.go.set()


@pytest.fixture
def folders(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The folders the exports copied the project to."""
    made: list[Path] = []
    copy = ProjectService.copy_to

    def copy_to(project: ProjectService, dest: Path) -> None:
        made.append(dest.parent)
        copy(project, dest)

    monkeypatch.setattr(ProjectService, "copy_to", copy_to)
    return made


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    """A project whose devices need both evaluated inputs: a tree and module arguments."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)

    def export(source: Path, dest: Path, **options: Any) -> Any:
        options.update(fetch_master=False)
        return export_knxproj(source, dest, **options)

    def sign(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(Path(staged).read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    patch_app_global(monkeypatch, "ets_local_sign", sign)
    source = _with_allocator_application(
        tmp_path, visible=True, base=_with_tree_application(tmp_path)
    )
    project = _import(tmp_path, source)
    _activate_tree_objects(project)
    # As right after opening it: no evaluation is stored.
    project.close()
    project = _reopen(tmp_path)
    made = _App(project, tmp_path)
    yield made
    if made._myknx_thread is not None:
        made._myknx_thread.join(60)
    project.close()


def _switch(app: _App) -> None:
    app._project_service.new(app.folder / "other.xknx", name="Other")


def _close(app: _App) -> None:
    app._project_service.close()


def _stored_evaluations(app: _App) -> int:
    return len(app._project_service.model_export_cache())
