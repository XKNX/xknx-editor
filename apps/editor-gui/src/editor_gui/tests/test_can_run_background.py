"""Whether a plugin can start a background task now (``PluginAPI.can_run_background``): the app
drops it while another one runs, and a dialog the task before asks for would be replaced."""

from __future__ import annotations

import collections
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import classic as main
from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.concurrency import MainThreadExecutor

# pyright: reportPrivateUsage=false


class _App:
    """The parts of the app that run background tasks, drawn frame by frame."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.popup = self.asked = self.file_dialog = self.free = False
        patch_app_global(monkeypatch, "_any_popup_open", lambda: self.popup)
        monkeypatch.setattr(main.file_dialogs, "any_open", lambda: self.file_dialog)
        monkeypatch.setattr(
            main.imgui.internal, "get_current_window", lambda: SimpleNamespace(flags=0)
        )
        self.app: Any = SimpleNamespace(
            _bg_thread=None,
            _bg_followups=collections.deque(),
            _short_tasks=collections.deque(),
            _import_thread=None,
            _after_edits=(),
            _ui_executor=MainThreadExecutor(),
            _idle_frames=0,
            _log=SimpleNamespace(debug=lambda *_a, **_k: None),
            _begin_progress=lambda _text: None,
            _catalog_plugin=SimpleNamespace(poll=self._catalog),
            _render_menu_separator=lambda: None,
            _render_menus=lambda: None,
            _handle_shortcuts=lambda: None,
            _poll_background=lambda: KnxGuiApp._poll_background(self.app),
            _poll_dialogs=lambda: KnxGuiApp._poll_bg(self.app),
            _count_idle_frames=lambda: KnxGuiApp._count_idle_frames(self.app),
        )

        self.app._frame_work = SimpleNamespace(
            requests=self.app._ui_executor.drain,
            master=lambda: None,
            integrations=lambda: None,
        )

    def _catalog(self) -> None:
        self.free = KnxGuiApp._can_run_bg(self.app)

    def run_task(self, work: Any) -> None:
        KnxGuiApp._run_bg(self.app, "Task", work)
        self.app._bg_thread.join(10)

    def frame(self) -> bool:
        """Draw a frame; whether the catalog can start a task in it."""
        self.free = False
        KnxGuiApp.gui_menu(self.app)
        free = self.free
        # The dialogs come last.
        if self.asked:
            self.popup, self.asked = True, False
        return free

    def ask(self) -> None:
        self.asked = True


def test_a_task_can_start_once_the_one_before_is_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _App(monkeypatch)
    assert [app.frame() for _ in range(2)] == [False, True]
    release = threading.Event()
    KnxGuiApp._run_bg(app.app, "Task", lambda: release.wait(10) and None)
    assert not KnxGuiApp._can_run_bg(app.app)
    assert [app.frame() for _ in range(3)] == [False] * 3
    release.set()
    app.app._bg_thread.join(10)
    assert [app.frame() for _ in range(2)] == [False, True]


def test_a_task_waits_for_the_question_of_the_one_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _App(monkeypatch)
    app.run_task(lambda: app.app._ui_executor.submit(app.ask) and None)
    # Asked in the first frame, open from the second on until the user answers.
    assert [app.frame() for _ in range(5)] == [False] * 5
    assert app.popup
    app.popup = False
    assert [app.frame() for _ in range(2)] == [False, True]


def test_a_task_waits_for_an_edit_whose_toast_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _App(monkeypatch)
    monkeypatch.setattr(main.imgui, "get_frame_count", lambda: 1)
    app.app._short_tasks.append((9, lambda: None))
    assert [app.frame() for _ in range(4)] == [False] * 4
    app.app._short_tasks.clear()
    assert [app.frame() for _ in range(3)][-1]


def test_a_task_waits_for_an_import(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _App(monkeypatch)
    app.app._import_thread = threading.current_thread()
    assert [app.frame() for _ in range(3)] == [False] * 3


def test_a_task_waits_for_a_question_behind_slow_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The UI thread runs one slow request per frame, so the question comes frames later.
    app = _App(monkeypatch)
    app.frame()
    app.frame()
    for _ in range(3):
        app.app._ui_executor.submit(lambda: time.sleep(0.01))
    app.app._ui_executor.submit(app.ask)
    assert [app.frame() for _ in range(6)] == [False] * 6
    assert app.popup


def test_a_task_waits_for_a_file_dialog(monkeypatch: pytest.MonkeyPatch) -> None:
    # The file chosen there starts a task of its own.
    app = _App(monkeypatch)
    app.file_dialog = True
    assert [app.frame() for _ in range(3)] == [False] * 3
    app.file_dialog = False
    assert [app.frame() for _ in range(2)] == [False, True]
