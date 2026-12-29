from __future__ import annotations

from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.widgets.password_form import NewPasswordForm
from editor_gui.widgets.toasts import Toasts, log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

# pyright: reportPrivateUsage=false

_PASSWORD = "geheim"


class _FileDialog:
    """A save dialog that stays open until it is answered."""

    def __init__(self) -> None:
        self.answer: str | None = None

    def ready(self, _timeout: int = 0) -> bool:
        return self.answer is not None

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self.answer or ""


class _App(KnxGuiApp):
    """The app with project A open and only the parts these dialogs use. Background tasks run at
    once, or when the test says so (``tasks``)."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        log = LogService()
        self.folder = folder
        self.clicks = clicks
        self.log = log
        self._log = Logger(log, "app")
        self._catalog_service = CatalogService(folder / "c.xknxcatalog")
        self._project_service = ProjectService(self._catalog_service)
        self._project_service.set_logger(Logger(log, "project"))
        self._toasts = Toasts()
        self._bg_thread = self._import_thread = self._myknx_thread = None
        self._bg_followups = deque()
        self._short_tasks = deque()
        for name in (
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
        ):
            setattr(self, f"_{name}_dialog", None)
        self._overwrite_queue = []
        self._overwrite_popup_open = False
        self._new_password_requested = False
        self._new_password_action = self._new_password_cancel = None
        self._new_password_prompt = None
        self._new_password_form = NewPasswordForm()
        self._compact_analysis = None
        self._compact_confirm_requested = False
        self._export_summary = None
        self._export_summary_requested = False
        self._export_remove_unused = False
        self._export_schema = "20"
        self._export_for_editor = False
        self._ui_executor = MagicMock(submit=lambda work: work())
        # These write the settings of the user.
        self._add_recent = MagicMock()
        self._remove_recent = MagicMock()
        # What the dialogs of a plugin called.
        self.ran: list[str] = []
        self.later = False
        self.tasks: list[Callable[[], None]] = []
        for letter in "BA":
            self._project_service.new(self.file(letter), name=letter)

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        return True

    def _run_bg(self, text: str, fn: Callable[[], None], **_options: Any) -> None:
        if self.later:
            self.tasks.append(fn)
        else:
            fn()

    def _run_short(self, text: str, fn: Callable[[], None]) -> None:
        self._run_bg(text, fn)

    def file(self, letter: str) -> Path:
        return self.folder / f"{letter}.xknx"

    def switch(self, letter: str = "B") -> None:
        self._project_service.open(self.file(letter))

    @property
    def open_project(self) -> str | None:
        info = self._project_service.get_project_metadata()
        return info.name if info is not None else None

    def devices(self) -> list[str]:
        project = self._project_service
        return [d.name for d in (*project.devices, *project.unloaded_devices)]

    def wait_for_export(self) -> None:
        if self._myknx_thread is not None:
            self._myknx_thread.join(20)

    @property
    def told(self) -> list[str]:
        """The messages shown, with those the app makes from the log."""
        logged = (
            log_toast(r.level, r.plugin, r.event, r.payload)
            for r in self.log.get_records()
        )
        return [t.text for t in self._toasts.items] + [t for t in logged if t]

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self._render_new_password_modal()
            self._render_overwrite_modal()
            self._render_compact_modal()
            self._render_export_summary_modal()
            imgui.end()
            imgui.end_frame()

    def press(self, button: str) -> bool:
        """Press ``button`` of the open dialog; whether there was one."""
        self.clicks.button = button
        self.frames()
        pressed = self.clicks.button is None
        self.clicks.button = None
        return pressed


def _type_password(app: _App) -> None:
    # The field with the keyboard would keep its own text.
    imgui.internal.clear_active_id()
    app._new_password_form.password = app._new_password_form.repeat = _PASSWORD
