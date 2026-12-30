"""Adding the devices read to a project, to a new one too, and importing a snapshot run on a worker
thread: the window goes on, nothing else can be started meanwhile, and what comes of it is the same
as without one. Run with the app's own background tasks and progress dialog."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui
from sqlalchemy.exc import OperationalError

from editor_gui import classic as main
from editor_gui.app import background
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.recover.strings import S as UI
from editor_gui.strings import S as APP_S
from editor_gui.tests.short_tasks_support import _Tasks
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.tests.waiting import wait_until

from ._window import KNOWN, Window, files, window

# pyright: reportPrivateUsage=false

__all__ = ["files", "window"]


class _App:
    """The Recover window in the app, with project A open and the devices 1.1.3 and 1.1.4 read."""

    def __init__(self, window: Window, tasks: _Tasks) -> None:
        self.window = window
        self.tasks = tasks
        self.project = window.project
        self.service = window.service
        window.open("A")
        window.read(d3=KNOWN, d4=KNOWN)
        tasks._project_service.close()
        tasks._project_service = window.project
        tasks._catalog_service = window.catalog
        window.service._api.run_short = tasks._run_short
        panel = window._render

        def render() -> None:
            tasks.gui_menu()
            panel()
            tasks._render_progress_modal()

        window._render = render

    def finish(self) -> None:
        wait_until(
            lambda: not self.service.busy and self.tasks._bg_thread is None,
            "the end of the task",
            step=self.window.frame,
            pause=0.002,
        )
        self.window.frame(2)

    def steps(self) -> int:
        return len([step for step in self.project.history() if not step.reverted])


@pytest.fixture
def app(
    window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_App]:
    params = SimpleNamespace(fps_idling=SimpleNamespace(fps_idle=0.0, fps_max=0.0))
    monkeypatch.setattr(background.hello_imgui, "get_runner_params", lambda: params)
    # The progress dialog comes at once.
    monkeypatch.setattr(background, "_SHORT_TASK", 0.01)
    (tmp_path / "app").mkdir()
    made = _App(window, _Tasks(tmp_path / "app", Clicks(monkeypatch, main)))
    yield made
    made.finish()


class _Gate:
    """Lets the work go on when the test says so. On the thread that draws it fails: nothing
    could open it there."""

    def __init__(self, real: Callable[..., Any]) -> None:
        self._real = real
        self.reached = threading.Event()
        self.open = threading.Event()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        assert threading.current_thread() is not threading.main_thread()
        self.reached.set()
        assert self.open.wait(60)
        return self._real(*args, **kwargs)


def _hold(app: _App, monkeypatch: pytest.MonkeyPatch, name: str) -> _Gate:
    gate = _Gate(getattr(app.project, name))
    monkeypatch.setattr(app.project, name, gate)
    return gate


def _dialog_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


def test_the_window_goes_on_while_devices_are_added(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _hold(app, monkeypatch, "add_device")
    before = app.steps()
    app.window.click(UI.BTN_ADD_MERGE)
    app.window.wait(gate.reached.is_set)
    app.window.frame(3)
    # Only the progress dialog can be used, and the scan's Stop is not offered.
    assert _dialog_open() and UI.BTN_STOP not in app.window._places
    assert app.tasks._progress_text == S.ADDING_DEVICES
    assert not app.service.entries[0].applied
    gate.open.set()
    app.finish()
    assert not _dialog_open()
    assert app.window.in_project() == ["1.1.3", "1.1.4"]
    status = S.APPLY_MERGED(2) % {"count": 2, "target": "A.xknx"}
    assert status in app.window.texts and not app.service.apply_error
    # One step per device, as before.
    assert app.steps() == before + 2
    assert app.project.undo()
    assert app.window.in_project() == ["1.1.3"]
    assert app.project.undo()
    assert app.window.in_project() == []


def test_the_window_goes_on_while_a_project_is_created(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _hold(app, monkeypatch, "new")
    app.window.answer(UI.BTN_ADD_NEW, app.window.folder / "House")
    app.window.wait(gate.reached.is_set)
    app.window.frame(3)
    assert _dialog_open() and app.tasks._progress_text == S.CREATING_PROJECT
    gate.open.set()
    app.finish()
    assert app.project.path == app.window.folder / "House.xknx"
    assert app.window.in_project() == ["1.1.3", "1.1.4"]
    assert S.APPLY_NEW(2) % {"count": 2, "target": "House.xknx"} in app.window.texts


def test_the_window_goes_on_while_a_snapshot_is_imported(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = app.window.folder / "site.json"
    path.write_text(app.service.snapshot_text(), encoding="utf-8")
    app.service.entries = []
    gate = _Gate(app.service._identify_catalog)
    monkeypatch.setattr(app.service, "_identify_catalog", gate)
    app.window.answer(UI.BTN_IMPORT_SNAPSHOT, [str(path)])
    app.window.wait(gate.reached.is_set)
    app.window.frame(3)
    assert _dialog_open() and app.service.entries == []
    assert app.tasks._progress_text == S.IMPORTING_SNAPSHOT
    gate.open.set()
    app.finish()
    assert app.window.recovered() == ["1.1.3", "1.1.4"]
    assert S.SNAPSHOT_IMPORTED(2) % {"count": 2, "file": path.name} in app.window.texts


def test_a_file_that_is_no_snapshot_is_told(app: _App) -> None:
    path = app.window.folder / "site.json"
    path.write_text("{", encoding="utf-8")
    app.window.answer(UI.BTN_IMPORT_SNAPSHOT, [str(path)])
    app.finish()
    assert path.name in app.service.apply_error
    assert app.service.apply_error in app.window.texts
    assert app.window.recovered() == ["1.1.3", "1.1.4"]


@pytest.mark.parametrize(
    "error",
    [
        OSError("disk full"),
        OperationalError("INSERT", {}, sqlite3.OperationalError("disk full")),
    ],
    ids=["OSError", "SQLAlchemyError"],
)
def test_a_project_that_cannot_be_created_is_told_in_the_window(
    app: _App, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    on: list[threading.Thread] = []

    def full(*_args: object, **_kwargs: object) -> None:
        on.append(threading.current_thread())
        raise error

    monkeypatch.setattr("xknxeditor.proj.core.service.seed_new_project", full)
    app.service.apply_status = "of an earlier add"
    app.window.answer(UI.BTN_ADD_NEW, app.window.folder / "House")
    app.finish()
    assert on and on[0] is not threading.main_thread()
    assert S.NEW_FAILED % {"error": error} in app.window.texts
    assert not app.service.apply_status
    assert app.project.path == app.window.folder / "A.xknx"
    assert app.tasks.toasts() == []


def test_nothing_can_be_clicked_until_it_is_over(app: _App) -> None:
    waiting: list[Callable[[], None]] = []
    app.service._api.run_short = lambda _text, work: waiting.append(work)
    app.window.click(UI.BTN_ADD_MERGE)
    # The toast shows, the work has not begun.
    for control in (UI.BTN_ADD_MERGE, UI.BTN_ADD_NEW, UI.BTN_IMPORT_SNAPSHOT, "##sel0"):
        app.window.click(control)
    assert len(waiting) == 1 and app.window.asked == []
    assert app.window.entry("1.1.3").selected
    assert UI.BTN_STOP not in app.window._places
    waiting[0]()
    app.window.frame()
    assert app.window.in_project() == ["1.1.3", "1.1.4"]
    # Usable again.
    app.window.click("##sel0")
    assert not app.window.entry("1.1.3").selected


def test_the_project_is_held_until_its_views_are_read(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else what is read off the bus meanwhile would be written in the middle of it, and the next
    frame would read the views on the thread that draws."""
    gate = _hold(app, monkeypatch, "prepare_views")
    app.window.click(UI.BTN_ADD_MERGE)
    app.window.wait(gate.reached.is_set)
    assert app.project.loading and app.service.entries[1].applied
    gate.open.set()
    app.finish()
    assert not app.project.loading


def _choose(app: _App, dialog: str, path: Path) -> None:
    """The file dialog opened before is closed with ``path``: the system's does not keep the
    window behind it from being used."""
    chosen: Any = [str(path)] if dialog == "_import_dialog" else str(path)
    setattr(
        app.window.plugin._panel,
        dialog,
        SimpleNamespace(ready=lambda: True, result=lambda: chosen),
    )


def test_a_file_chosen_meanwhile_waits_for_the_devices(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _hold(app, monkeypatch, "add_device")
    app.window.click(UI.BTN_ADD_MERGE)
    app.window.wait(gate.reached.is_set)
    _choose(app, "_save_dialog", app.window.folder / "House")
    app.window.frame(3)
    gate.open.set()
    app.finish()
    app.finish()
    assert app.project.path == app.window.folder / "House.xknx"
    assert app.window.in_project() == ["1.1.3", "1.1.4"]
    app.window.open("A")
    assert app.window.in_project() == ["1.1.3", "1.1.4"]


def test_a_file_chosen_during_a_search_waits_for_its_result(app: _App) -> None:
    search: Future[Any] = Future()
    app.service._search = search
    _choose(app, "_save_dialog", app.window.folder / "House")
    app.window.frame(6)
    assert not app.service.working
    assert app.project.path == app.window.folder / "A.xknx"
    search.set_result([])
    app.window.frame(2)
    app.finish()
    assert app.project.path == app.window.folder / "House.xknx"


def test_two_files_chosen_at_once_are_both_used(app: _App) -> None:
    path = app.window.folder / "site.json"
    path.write_text(app.service.snapshot_text(), encoding="utf-8")
    _choose(app, "_save_dialog", app.window.folder / "House")
    _choose(app, "_import_dialog", path)
    app.window.frame()
    app.finish()
    app.finish()
    assert app.project.path == app.window.folder / "House.xknx"
    assert S.SNAPSHOT_IMPORTED(2) % {"count": 2, "file": path.name} in app.window.texts


def test_the_devices_are_not_added_to_a_project_opened_meanwhile(app: _App) -> None:
    app.service.start_add_to_open_project()
    # Over MCP, before the work begins.
    app.window.open("B")
    app.finish()
    assert "1.1.3" not in app.window.in_project()
    assert not app.service.apply_status
    app.window.open("A")
    assert app.window.in_project() == []


def test_an_unexpected_error_is_told_and_the_window_can_be_used_again(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(app.project, "new", broken)
    app.window.answer(UI.BTN_ADD_NEW, app.window.folder / "House")
    app.finish()
    assert not app.service.busy
    (record,) = [r for r in app.tasks.log.get_records() if r.level == "error"]
    assert record.event == "background task failed"


def test_the_overwrite_question_leads_to_the_same_work(app: _App) -> None:
    app.window.answer(UI.BTN_ADD_NEW, app.window.folder / "B.xknx")
    app.window.click(APP_S.BTN_OVERWRITE)
    app.finish()
    assert app.project.path == app.window.folder / "B.xknx"
    assert app.window.in_project() == ["1.1.3", "1.1.4"]
