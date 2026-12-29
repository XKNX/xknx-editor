from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.tests._clicks import Clicks

from .background_tasks_support import _RealTasks

# pyright: reportPrivateUsage=false


class _Tasks(_RealTasks):
    """The app with its own progress dialog."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._progress_requested = self._progress_running = False
        self._progress_text = self._progress_stage = self._progress_note = ""
        self._progress_fraction = self._progress_cancel = None
        self._progress_started_at = 0.0
        self.api.run_short = self._run_short
        # Drawn in each frame, after the menus.
        self.panel: Callable[[], None] = lambda: None
        # Whether the progress dialog was open at the end of each frame.
        self.dialogs: list[bool] = []

    _run_short = KnxGuiApp._run_short
    _render_progress_modal = KnxGuiApp._render_progress_modal

    def toasts(self) -> list[str]:
        """The toasts the next frame shows."""
        return [
            toast.text for toast in self._toasts.items if toast.expires > time.time()
        ]

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self.gui_menu()
            self.panel()
            self._render_progress_modal()
            imgui.end()
            imgui.end_frame()
            self.dialogs.append(bool(imgui.get_current_context().open_popup_stack))
