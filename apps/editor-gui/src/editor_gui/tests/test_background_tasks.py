"""A background task that starts another one when it is done: setting the project password before a
secure device is added, or restoring a damaged project before it is opened again. The app runs one
at a time, so the second one has to wait until the first one's worker is gone. Run with the app's
own frame order, worker threads and queue."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import main, settings
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.backups import settings as backup_settings
from editor_gui.plugins.backups.plugin import BackupsPlugin
from editor_gui.plugins.base.api import API_VERSION, PluginAPI
from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.catalog import ProductSummary

from .test_project_switch_dialogs import _PASSWORD, _App, _type_password

# pyright: reportPrivateUsage=false


class _RealTasks(_App):
    """The app with its own background tasks, and its own queue for the user interface's thread."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._ui_executor = MainThreadExecutor()
        self.api = PluginAPI(
            API_VERSION,
            self._project_service,
            self._catalog_service,
            ConnectionService(),
            self.log,
            main_thread=self._ui_executor,
            run_background=self._run_bg,
            after_background=self._after_bg,
            request_project_password=self._ask_project_password,
        )

    _run_bg = KnxGuiApp._run_bg

    def _render_menu_separator(self) -> None: ...

    def _render_menus(self) -> None: ...

    def _handle_shortcuts(self) -> None: ...

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self.gui_menu()
            self._render_new_password_modal()
            imgui.end()
            imgui.end_frame()

    def finish_tasks(self) -> None:
        """Draw frames until no task runs, each one after the worker running then has ended."""
        for _ in range(5):
            if self._bg_thread is not None:
                self._bg_thread.join(20)
            self.frames(1)
        assert self._bg_thread is None


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_RealTasks]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _RealTasks(tmp_path, Clicks(monkeypatch, main))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    yield made
    made.finish_tasks()
    made._project_service.close()
    imgui.destroy_context(context)


@pytest.mark.parametrize(
    ("button", "password", "secure"),
    [("BTN_OK", _PASSWORD, True), ("BTN_CANCEL", None, False)],
    ids=["password", "declined"],
)
def test_a_secure_device_is_added_once_the_password_is_answered(
    app: _RealTasks,
    monkeypatch: pytest.MonkeyPatch,
    button: str,
    password: str | None,
    secure: bool,
) -> None:
    program = SimpleNamespace(name="App", facts=SimpleNamespace(is_secure_enabled=True))
    monkeypatch.setattr(app._catalog_service, "get_application", lambda _id: program)
    added: list[tuple[bool, str | None]] = []

    def add_device(**kwargs: Any) -> int:
        added.append(
            (kwargs["secure_commissioning"], app._project_service.project_password)
        )
        return 0

    monkeypatch.setattr(app._project_service, "add_device", add_device)
    product = ProductSummary("P", "H", "Dimmer", None, "M-1_A-1", "M-1", None)
    CatalogPlugin(app.api)._on_select(product)
    app.finish_tasks()
    assert added == []
    _type_password(app)
    assert app.press(getattr(S, button))
    app.finish_tasks()
    assert added == [(secure, password)]


def test_a_restored_project_is_opened_again(
    app: _RealTasks, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Not the user's own backup settings and folder, nor their running editors.
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(backup_settings, "config_dir", lambda: tmp_path)
    patch_app_global(monkeypatch, "others", list)
    app._project_service.close()
    plugin = BackupsPlugin(app.api, open_project=app._do_open_project)
    monkeypatch.setattr(plugin._service, "restore_file", lambda _backup, _path: None)
    plugin._restore_damaged(app.file("A"), cast(Any, None))
    app.finish_tasks()
    assert app.open_project == "A"
    plugin.shutdown(30)


def test_a_followup_waits_until_the_worker_is_gone(app: _RealTasks) -> None:
    handed_over, end = threading.Event(), threading.Event()
    ran: list[str] = []

    def first() -> None:
        app._after_bg(lambda: app._run_bg("Second", lambda: ran.append("second")))
        app._after_bg(lambda: app._run_bg("Third", lambda: ran.append("third")))
        handed_over.set()
        end.wait(20)

    app._run_bg("First", first)
    assert handed_over.wait(20)
    app.frames()
    assert ran == []
    end.set()
    app.finish_tasks()
    assert ran == ["second", "third"]


def test_a_followup_without_a_running_task_runs_in_the_next_frame(
    app: _RealTasks,
) -> None:
    ran: list[int] = []
    app._after_bg(lambda: ran.append(1))
    app.frames(1)
    assert ran == [1]
