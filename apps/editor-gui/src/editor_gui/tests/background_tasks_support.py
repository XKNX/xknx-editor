from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.widgets.toasts import Toasts
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService

from .project_switch_dialogs_support import _App

# pyright: reportPrivateUsage=false


class _RealTasks(_App):
    """The app with its own background tasks, and its own queue for the user interface's thread."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._ui_executor = MainThreadExecutor()
        self._frame_work = MagicMock(requests=self._ui_executor.drain)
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


def _toasts(app: _RealTasks) -> list[tuple[str, str]]:
    """What the app shows at the bottom right after the next frame."""
    app._log_service = app.log
    app._mirror_notice = app._read_only_notice = None
    app._toasts = Toasts()
    app._toasts.render = lambda: None
    app._render_toasts()
    return [(toast.level, toast.text) for toast in app._toasts.items]
