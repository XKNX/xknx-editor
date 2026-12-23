"""Whether a plugin can start a background task now (``PluginAPI.can_run_background``): the app
drops it while another one runs, and a dialog the task before asks for would be replaced."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import main
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.main import KnxGuiApp

# pyright: reportPrivateUsage=false


class _App:
    """The parts of the app that run background tasks, drawn frame by frame."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.popup = self.asked = False
        monkeypatch.setattr(main, "_any_popup_open", lambda: self.popup)
        self.app: Any = SimpleNamespace(
            _bg_thread=None,
            _import_thread=None,
            _ui_executor=MainThreadExecutor(),
            _idle_frames=0,
            _log=SimpleNamespace(debug=lambda *_a, **_k: None),
            _begin_progress=lambda _text: None,
        )

    def run_task(self, work: Any) -> None:
        KnxGuiApp._run_bg(self.app, "Task", work)
        self.app._bg_thread.join(10)

    def frame(self) -> bool:
        """Draw a frame; whether a panel in it can start a task."""
        self.app._ui_executor.drain()
        KnxGuiApp._poll_bg(self.app)
        KnxGuiApp._count_idle_frames(self.app)
        free = KnxGuiApp._can_run_bg(self.app)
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


def test_a_task_waits_for_what_is_still_queued_for_the_ui_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _App(monkeypatch)
    app.frame()
    app.frame()
    app.app._ui_executor.submit(app.ask)
    assert not KnxGuiApp._can_run_bg(app.app)


def test_a_task_waits_for_an_import(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _App(monkeypatch)
    app.app._import_thread = threading.current_thread()
    assert [app.frame() for _ in range(3)] == [False] * 3
