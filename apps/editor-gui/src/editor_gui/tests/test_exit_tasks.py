"""Exiting while a task runs beside the user interface: an import, an export, a backup … The user is
asked first, Exit Anyway ends the task cleanly, and one that hangs does not keep the app open."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.app import instances
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets import dialog
from xknxeditor.app import running_tasks
from xknxeditor.app.plugins.backups.service import BackupJob, BackupService
from xknxeditor.app.plugins.backups.store import KIND_CLOSE, KIND_INTERVAL, KIND_MANUAL
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.errors import ImportCancelled

# pyright: reportPrivateUsage=false

_WAIT = 20.0


class _Clock:
    """The time an exit measures, moved on by the test."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


class _Exits:
    """The app with its own tasks and exit question; what it asks and does is recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.params = SimpleNamespace(app_shall_exit=False)
        self.watched: list[float] = []
        self.shown: list[str] = []
        self.clock = _Clock()
        self.button: int | None = None
        monkeypatch.setattr(
            "editor_gui.classic.hello_imgui.get_runner_params", lambda: self.params
        )
        patch_app_global(monkeypatch, "bring_to_front", lambda: None)
        monkeypatch.setattr(instances, "time", self.clock)
        monkeypatch.setattr(
            running_tasks,
            "end_process_if_stuck",
            lambda seconds, _finish: self.watched.append(seconds),
        )
        patch_app_global(
            monkeypatch, "dialog_buttons", lambda *_labels, **_options: self.button
        )
        text_wrapped = imgui.text_wrapped

        def record(text: str) -> None:
            self.shown.append(text)
            text_wrapped(text)

        monkeypatch.setattr(imgui, "text_wrapped", record)
        self.connection = ConnectionService()
        self.queue = ProgramQueue(is_busy=lambda: True, start=lambda _item: None)
        app = self.app = KnxGuiApp.__new__(KnxGuiApp)
        app._connection_service = self.connection
        app._operations = cast(Any, SimpleNamespace(program_queue=self.queue))
        app._backups_plugin = cast(Any, SimpleNamespace(shutdown=lambda: None))
        app._log = cast(
            Any,
            SimpleNamespace(
                **dict.fromkeys(
                    ("debug", "info", "warning", "error"), lambda *_a, **_k: None
                )
            ),
        )
        app._exit_requested = False
        app._bg_thread = app._import_thread = None
        app._progress_cancel = None
        app._bg_followups = cast(Any, [])

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.shown.clear()
            imgui.new_frame()
            self.app.render_exit_modal()
            imgui.end_frame()

    def click(self, button: int) -> None:
        self.button = button
        self.frames(1)
        self.button = None

    @property
    def question_open(self) -> bool:
        return S.EXIT_TASKS_TEXT in self.shown

    @property
    def exits(self) -> bool:
        return self.params.app_shall_exit


@pytest.fixture
def exits(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Exits]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    assert running_tasks.tasks() == []
    yield _Exits(monkeypatch)
    imgui.destroy_context(context)


@pytest.fixture
def release() -> Iterator[threading.Event]:
    """Lets the tasks of a test end, at its end at the latest."""
    event = threading.Event()
    yield event
    event.set()
    for _ in range(int(_WAIT / 0.01)):
        if not running_tasks.tasks():
            return
        threading.Event().wait(0.01)
    raise AssertionError("a task still runs")


def _until(event: threading.Event) -> Callable[[], None]:
    def work() -> None:
        event.wait(_WAIT)

    return work


def _run(label: str, release: threading.Event) -> threading.Thread:
    """A task that runs until ``release`` is set."""
    return running_tasks.start(label, _until(release), name="test")


def _join(thread: threading.Thread | None) -> None:
    assert thread is not None
    thread.join(_WAIT)
    assert not thread.is_alive()


@pytest.mark.parametrize("way", ["window", "menu", "update"])
def test_the_question_names_the_tasks_however_the_editor_exits(
    exits: _Exits, release: threading.Event, way: str, tmp_path: Path
) -> None:
    _run("Exporting House", release)
    _run("Importing Garden", release)
    if way == "window":
        assert not exits.app.confirm_exit()
    elif way == "menu":
        exits.app._exit()
    else:
        from xknxeditor.app import self_update

        setup = tmp_path / "update" / "setup.exe"
        exits.app._exit_for_update(
            self_update.PreparedUpdate(
                self_update.Installation("windows", scope="user"),
                staged=setup,
                cleanup_path=setup.parent,
            )
        )
    exits.frames()
    assert exits.question_open
    assert {"Exporting House", "Importing Garden"} <= set(exits.shown)
    # Nothing runs on the bus.
    assert S.EXIT_PENDING_TEXT not in exits.shown
    assert not exits.exits


def test_keep_working_leaves_the_task_alone(
    exits: _Exits, release: threading.Event
) -> None:
    canceled: list[bool] = []
    exits.app._progress_cancel = lambda: canceled.append(True)
    task = _run("Export", release)
    exits.app._exit()
    exits.frames()
    exits.click(1)
    exits.frames()
    assert not exits.question_open
    assert not exits.exits
    assert canceled == []
    assert task.is_alive()
    # The next exit asks again.
    exits.app._exit()
    exits.frames()
    assert exits.question_open


def test_the_question_closes_when_the_task_ends(
    exits: _Exits, release: threading.Event
) -> None:
    task = _run("Export", release)
    exits.app._exit()
    exits.frames()
    assert exits.question_open
    release.set()
    _join(task)
    exits.frames()
    assert exits.shown == []
    assert not exits.exits
    # Nothing is left to ask about.
    exits.app._exit()
    assert exits.exits


def test_bus_operations_and_tasks_are_asked_about_together(
    exits: _Exits, release: threading.Event
) -> None:
    item = QueueItem(1, "1.1.1", "D1", DownloadScope.FULL)
    exits.queue.enqueue(item)
    task = _run("Export", release)
    exits.app._exit()
    exits.frames()
    assert {S.EXIT_PENDING_TEXT, S.EXIT_TASKS_TEXT} <= set(exits.shown)
    release.set()
    _join(task)
    exits.frames()
    # The operation is still left.
    assert S.EXIT_PENDING_TEXT in exits.shown
    assert not exits.question_open
    exits.queue.cancel_item(item)
    exits.frames()
    assert exits.shown == []


def test_exit_anyway_cancels_and_exits_once_the_task_has_ended(
    exits: _Exits, release: threading.Event
) -> None:
    canceled = threading.Event()
    exits.app._progress_cancel = canceled.set
    task = _run("Export", release)
    exits.app._exit()
    exits.frames()
    exits.click(0)
    assert canceled.is_set()
    exits.frames()
    # It cleans up: the window stays and says so.
    assert not exits.exits
    assert {S.EXIT_ENDING_TEXT, "Export"} <= set(exits.shown)
    # Closing the window again changes nothing, it exits by itself.
    assert not exits.app.confirm_exit()
    exits.frames()
    assert S.EXIT_ENDING_TEXT in exits.shown
    release.set()
    _join(task)
    exits.frames(1)
    assert exits.exits
    # Nothing hangs, so nothing is watched.
    assert exits.watched == []


def test_a_task_with_its_own_cancel_gets_it(exits: _Exits) -> None:
    canceled = threading.Event()
    task = running_tasks.start(
        "Conversion",
        _until(canceled),
        name="t",
        cancel=canceled.set,
    )
    exits.app._exit()
    exits.frames()
    assert not canceled.is_set()
    exits.click(0)
    _join(task)
    exits.frames(1)
    assert canceled.is_set()
    assert exits.exits


def test_a_task_that_hangs_does_not_keep_the_editor_open(
    exits: _Exits, release: threading.Event
) -> None:
    _run("Hangs", release)
    exits.app._exit()
    exits.frames()
    exits.click(0)
    exits.clock.now = instances._TASK_END_SECONDS - 1
    exits.frames()
    assert not exits.exits
    exits.clock.now += 1
    exits.frames(1)
    assert exits.exits
    # The shutdown may wait for a lock it holds.
    assert exits.watched == [instances._TASK_END_SECONDS]


@pytest.mark.parametrize("way", ["window", "menu"])
def test_nothing_is_asked_when_nothing_is_lost(
    exits: _Exits, release: threading.Event, way: str
) -> None:
    exits.app._begin_progress = lambda _text: None  # type: ignore[method-assign]
    exits.app._run_bg("Opening", _until(release), ask_on_exit=False)
    if way == "window":
        assert exits.app.confirm_exit()
    else:
        exits.app._exit()
        assert exits.exits
    # It may hang all the same.
    assert exits.watched == [instances._TASK_END_SECONDS]


def test_a_background_task_is_asked_about_unless_told_otherwise(
    exits: _Exits, release: threading.Event
) -> None:
    exits.app._begin_progress = lambda _text: None  # type: ignore[method-assign]
    exits.app._run_bg("Compacting", _until(release))
    assert not exits.app.confirm_exit()
    release.set()
    _join(exits.app._bg_thread)
    assert exits.app.confirm_exit()


def test_a_failed_task_is_no_longer_asked_about(exits: _Exits) -> None:
    def fail() -> None:
        raise ValueError("broken")

    exits.app._begin_progress = lambda _text: None  # type: ignore[method-assign]
    exits.app._run_bg("Import", fail)
    _join(exits.app._bg_thread)
    assert running_tasks.tasks() == []


def test_a_thread_that_cannot_start_is_no_task(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_thread: threading.Thread) -> None:
        raise RuntimeError("no more threads")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    with pytest.raises(RuntimeError):
        running_tasks.start("Export", lambda: None, name="t")
    assert running_tasks.tasks() == []


@pytest.mark.parametrize(("button", "installs"), [(0, True), (1, False)])
def test_an_update_waits_for_the_answer_and_the_task(
    exits: _Exits,
    release: threading.Event,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    button: int,
    installs: bool,
) -> None:
    started: list[Path] = []
    folder = tmp_path / "update"
    folder.mkdir()
    exits.app._project_service = cast(Any, SimpleNamespace(is_open=False, path=None))
    monkeypatch.setattr(
        "editor_gui.app.updates.self_update.start_installer",
        lambda installer, _arguments: started.append(installer),
    )
    from xknxeditor.app import self_update

    task = _run("Export", release)
    exits.app._exit_for_update(
        self_update.PreparedUpdate(
            self_update.Installation("windows", scope="user"),
            staged=folder / "setup.exe",
            cleanup_path=folder,
        )
    )
    exits.frames()
    assert exits.question_open
    exits.click(button)
    exits.frames()
    # Not before the task has ended: the installer closes the app.
    assert started == []
    release.set()
    _join(task)
    exits.frames(1)
    assert started == ([folder / "setup.exe"] if installs else [])
    assert exits.exits is installs
    assert folder.exists() is installs


# --- the browser UI: its tray icon, and signals ---------------------------------


class _Hub:
    def __init__(self) -> None:
        self.exit_request = ""
        self.pages = 0

    def show_page(self) -> None:
        self.pages += 1


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> _Hub:
    made = _Hub()
    monkeypatch.setattr(web, "active_hub", made)
    return made


@pytest.mark.parametrize("how", ["ask", "now"])
def test_stopping_the_browser_ui_exits_at_once_without_tasks(
    exits: _Exits, hub: _Hub, how: str
) -> None:
    hub.exit_request = how
    exits.frames(1)
    assert exits.exits
    assert hub.pages == 0


def test_stop_in_the_tray_asks_in_the_browser(
    exits: _Exits, hub: _Hub, release: threading.Event
) -> None:
    task = _run("Export", release)
    hub.exit_request = "ask"
    exits.frames()
    assert exits.question_open
    assert hub.pages == 1
    # Stop once more is the answer, for who does not see the page.
    hub.exit_request = "ask"
    exits.frames()
    assert S.EXIT_ENDING_TEXT in exits.shown
    assert not exits.exits
    release.set()
    _join(task)
    exits.frames(1)
    assert exits.exits


def test_a_signal_ends_the_tasks_without_asking(
    exits: _Exits, hub: _Hub, release: threading.Event
) -> None:
    canceled = threading.Event()
    exits.app._progress_cancel = canceled.set
    _run("Export", release)
    hub.exit_request = "now"
    exits.frames()
    assert canceled.is_set()
    assert not exits.exits
    assert hub.pages == 0
    # A second one does not wait for the task any longer.
    hub.exit_request = "now"
    exits.frames(1)
    assert exits.exits
    assert exits.watched == [instances._TASK_END_SECONDS]


# --- a process that would hang ----------------------------------------------------


def test_the_process_ends_although_a_task_hangs(release: threading.Event) -> None:
    done: list[str] = []
    _run("Hangs", release)
    watch = running_tasks.end_process_if_stuck(
        0.0,
        lambda: done.append("backups written"),
        exit_process=lambda code: done.append(f"exit {code}"),
    )
    _join(watch)
    assert done == ["backups written", "exit 0"]


def test_a_shutdown_without_tasks_left_is_not_cut_off() -> None:
    done: list[str] = []
    watch = running_tasks.end_process_if_stuck(
        0.0,
        lambda: done.append("finish"),
        exit_process=lambda _code: done.append("exit"),
    )
    _join(watch)
    assert done == []


# --- which tasks are asked about ----------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "asks"), [(KIND_MANUAL, True), (KIND_INTERVAL, False), (KIND_CLOSE, False)]
)
def test_only_a_backup_asked_for_is_asked_about(
    exits: _Exits, release: threading.Event, kind: str, asks: bool
) -> None:
    service = BackupService(
        cast(Any, SimpleNamespace(subscribe=lambda *_a: None)),
        threading.RLock(),
        cast(Any, SimpleNamespace(error=lambda *_a, **_k: None)),
    )
    begun = threading.Event()

    def work(_job: BackupJob) -> None:
        begun.set()
        release.wait(_WAIT)

    job = service._submit(BackupJob(kind), work)
    assert begun.wait(_WAIT)
    assert exits.app.confirm_exit() is not asks
    release.set()
    job.future.result(_WAIT)
    assert exits.app.confirm_exit()


def test_exit_anyway_ends_a_project_import_without_half_a_project(
    exits: _Exits, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The import's own Cancel is used: it changes nothing until the new project is complete."""
    app = exits.app
    begun = threading.Event()
    ended: list[str] = []

    def import_knxproj(
        _source: Path, dest: Path, *, cancel: threading.Event, **_options: Any
    ) -> None:
        partial = dest.with_suffix(".part")
        partial.write_text("half")
        begun.set()
        assert cancel.wait(_WAIT)
        partial.unlink()
        ended.append("canceled")
        raise ImportCancelled

    app._project_service = cast(
        Any,
        SimpleNamespace(
            import_knxproj=import_knxproj, switching_project=threading.RLock
        ),
    )
    app._import_knxproj_source = str(tmp_path / "House.knxproj")
    app._import_knxproj_dest = str(tmp_path / "House.xknx")
    app._start_import(None)
    assert begun.wait(_WAIT)
    exits.app._exit()
    exits.frames()
    assert S.IMPORT_PROGRESS_TEXT in exits.shown
    exits.click(0)
    _join(app._import_thread)
    exits.frames(1)
    assert exits.exits
    assert ended == ["canceled"]
    assert list(tmp_path.iterdir()) == []
    app._poll_import()


def test_the_question_opens_above_the_progress_dialog_of_the_task(
    exits: _Exits, release: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dialog, "nested_content", exits.app.render_exit_modal)
    _run("Export", release)

    def frame() -> None:
        exits.shown.clear()
        imgui.new_frame()
        if imgui.get_frame_count() == 1:
            imgui.open_popup("Working")
        if dialog.begin_dialog("Working"):
            imgui.text("Export")
            dialog.end_dialog()
        exits.app.render_exit_modal()
        imgui.end_frame()

    for _ in range(3):
        frame()
    exits.app._exit()
    for _ in range(3):
        frame()
    assert exits.question_open
    assert len(imgui.get_current_context().open_popup_stack) == 2


def test_what_is_simply_done_again_is_not_asked_about(tmp_path: Path) -> None:
    """Opening a project, another language, what Compact Project would remove, an update."""
    app = KnxGuiApp.__new__(KnxGuiApp)
    started: dict[str, bool] = {}

    def run_bg(
        text: str,
        _work: Callable[[], None],
        *,
        cancel: threading.Event | None = None,
        ask_on_exit: bool = True,
    ) -> None:
        started[text] = ask_on_exit

    app._run_bg = run_bg  # type: ignore[method-assign]
    app._can_compact = lambda: True  # type: ignore[method-assign]
    app._maybe_consent_then = lambda _path, then: then()  # type: ignore[method-assign]
    from xknxeditor.app import self_update

    app._progress_running = False
    app._update_installation = self_update.Installation("windows", scope="user")
    app._project_service = cast(
        Any, SimpleNamespace(download_generation=1, read_only_notice=None)
    )
    for consented in (True, False):
        app._open_xknx(
            str(tmp_path / "House.xknx"), lambda *_: None, consented=consented
        )
        assert started.pop(S.PROGRESS_OPEN_PROJECT) is False
    app._rebuild_in_language(lambda: None)
    app._start_compact_analysis()
    app._install_update(cast(Any, SimpleNamespace(name="setup.exe", url="")), "2.0.0")
    assert started == {
        S.PROGRESS_LANGUAGE: False,
        S.PROGRESS_COMPACT_ANALYSE: False,
        S.PROGRESS_DOWNLOAD_UPDATE: False,
    }
    # Compacting itself rewrites the project file.
    app._compact_session = 1
    app._start_compact(cast(Any, None))
    assert started[S.PROGRESS_COMPACT] is True
