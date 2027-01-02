"""Pasting, duplicating and Save As run on a worker. A toast tells at once what the app is doing,
the window waits a moment, and only a task that takes longer shows the progress dialog."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.app import background
from editor_gui.app.instances import _tasks_to_ask_about
from editor_gui.plugins.project import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui.comment import CommentPanel
from editor_gui.strings import S as APP
from editor_gui.tests.short_tasks_support import _Tasks
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogRecord
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService, _write_error_text
from xknxeditor.proj import ProjectStorageError, ProjectWriteError, WriteProblem
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import PasteOptions

from .background_tasks_support import _toasts

# pyright: reportPrivateUsage=false


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Tasks]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    params = SimpleNamespace(fps_idling=SimpleNamespace(fps_idle=0.0, fps_max=0.0))
    monkeypatch.setattr(background.hello_imgui, "get_runner_params", lambda: params)
    made = _Tasks(tmp_path, Clicks(monkeypatch, main))
    yield made
    made.finish_tasks()
    made._project_service.close()
    imgui.destroy_context(context)


def test_a_task_over_at_once_shows_no_dialog(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "_SHORT_TASK", 20.0)
    threads: list[threading.Thread] = []
    app._run_short("Pasting", lambda: threads.append(threading.current_thread()))
    # Two frames show first that the click arrived, the one of the click among them: a new window
    # is hidden in its first one.
    app.frames(1)
    assert threads == [] and app.toasts() == ["Pasting"]
    app.frames(3)
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert not any(app.dialogs)
    assert app._bg_thread is None and not app._progress_running
    assert app.toasts() == []


def test_a_longer_task_shows_it_until_it_is_over(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "_SHORT_TASK", 0.01)
    over = threading.Event()
    app._run_short("Pasting", lambda: over.wait(60) and None)
    assert app.toasts() == ["Pasting"]
    app.frames(4)
    assert app.dialogs[-1] and app._progress_text == "Pasting"
    assert app.toasts() == []
    over.set()
    app.finish_tasks()
    app.frames(2)
    assert not app.dialogs[-1]


def test_it_waits_for_the_task_that_runs(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dropped, a paste would be lost without a word."""
    monkeypatch.setattr(background, "_SHORT_TASK", 0.01)
    over = threading.Event()
    done: list[str] = []
    app._run_bg("Import", lambda: over.wait(60) and done.append("import"))
    app._run_short("Pasting", lambda: done.append("paste"))
    app.frames(3)
    assert done == []
    over.set()
    app.finish_tasks()
    assert done == ["import", "paste"]


def _history(app: _Tasks) -> list[str]:
    """The steps of the project that count, the newest first."""
    return [
        step.display_text
        for step in app._project_service.history()
        if not step.reverted
    ]


def test_undo_waits_for_the_edits_asked_for_before_it(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the middle of a paste it would take back a part of it, from a second thread."""
    monkeypatch.setattr(background, "_SHORT_TASK", 0.01)
    project = app._project_service
    halfway, over = threading.Event(), threading.Event()

    def edit() -> None:
        with project.io_lock:
            halfway.set()
            over.wait(60)
            project.set_project_name("Pasted")

    before, revision = _history(app), project.revision
    app._run_short("Pasting", edit)
    # While its toast shows, and while it works.
    app._undo()
    app.frames(4)
    assert halfway.wait(60)
    app._redo()
    app._undo()
    app.frames(2)
    # A step would raise it, whatever becomes of the paste.
    assert project.revision == revision
    over.set()
    app.finish_tasks()
    assert app.open_project == "A" and _history(app) == before
    assert len(project.history()) == len(before) + 1
    app._redo()
    assert app.open_project == "Pasted"


def test_undo_during_a_task_is_not_for_the_project_it_opened(app: _Tasks) -> None:
    app._project_service.set_project_name("Changed")
    app._run_bg("Opening", lambda: app._project_service.open(app.file("B")))
    app._undo()
    app.finish_tasks()
    app.switch("A")
    assert app.open_project == "Changed"


def test_a_project_file_that_cannot_be_written_is_told_in_plain_words(
    app: _Tasks,
) -> None:
    def refused() -> None:
        raise ProjectWriteError(WriteProblem.READ_ONLY, "write-protected")

    app._run_short("Pasting", refused)
    app.frames(3)
    app.finish_tasks()
    assert app.toasts() == ["write-protected"]


def _logged_errors(app: _Tasks) -> list[LogRecord]:
    """The errors in the app's log, which the Logs panel lists."""
    return [record for record in app.log.get_records() if record.level == "error"]


@pytest.mark.parametrize(
    ("action", "name"),
    [
        ("paste", "Pasting"),
        ("paste configuration", "Pasting"),
        ("duplicate", "Duplicating the device"),
        ("save as", "Saving the project"),
    ],
)
def test_an_unexpected_error_names_the_action_and_is_in_the_log(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch, action: str, name: str
) -> None:
    def fails(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("broken")

    project = app._project_service
    app.api.operations = OperationsService(app.api)
    plugin: Any = ProjectPlugin(app.api)
    if action == "paste":
        monkeypatch.setattr(plugin, "_paste", fails)
        plugin._start_paste("device", [1], PasteTarget("space", None), PasteOptions())
    elif action == "paste configuration":
        monkeypatch.setattr(project, "paste_device_config", fails)
        plugin._device_config_clipboard = SimpleNamespace()
        monkeypatch.setattr(
            plugin, "_paste_config_targets_in_buildings", lambda node: [node]
        )
        plugin._on_paste_config_in_buildings(1, True, True)
    elif action == "duplicate":
        monkeypatch.setattr(project, "clone_device", fails)
        plugin._on_duplicate_config(1, True, True)
    else:
        monkeypatch.setattr(project, "save_as", fails)
        session = project.download_generation
        app._run_short(
            APP.PROGRESS_SAVE_AS, lambda: app._do_save_as("other.xknx", session)
        )
    app.frames(3)
    app.finish_tasks()
    (record,) = _logged_errors(app)
    assert record.event == "background task failed"
    assert "in fails" in record.traceback and "RuntimeError: broken" in record.traceback
    assert _toasts(app) == [("error", f"“{name}” failed: RuntimeError: broken")]


def test_a_new_project_over_another_one_waits_for_its_backup_on_a_worker(
    app: _Tasks,
) -> None:
    project, house = app._project_service, app.file("B")
    before = house.read_bytes()
    threads: list[threading.Thread] = []

    def refuse(_file: Path, source: Path, _network: bool) -> Path:
        threads.append(threading.current_thread())
        raise ProjectStorageError(f"{source} was not replaced")

    project.back_up_replaced = refuse
    app._new_project_name = "New"
    app._new_project_style = GroupAddressStyle.THREE_LEVEL
    app._maybe_consent_then = lambda _path, then, _again=None: then()  # type: ignore[method-assign]
    app._do_new_project(str(house))
    assert app.toasts() == [APP.PROGRESS_CREATE_PROJECT]
    app.frames(4)
    app.finish_tasks()
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    # The reason is told, and nothing has changed.
    assert any("was not replaced" in text for text in app.toasts())
    assert app.open_project == "A" and house.read_bytes() == before


@contextmanager
def _held(lock: threading.RLock) -> Generator[None]:
    """Another thread holds ``lock``."""
    held, over = threading.Event(), threading.Event()

    def hold() -> None:
        with lock:
            held.set()
            over.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(60)
    try:
        yield
    finally:
        over.set()
        thread.join()


def test_a_comment_is_neither_read_nor_stored_beside_another_thread(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads on one database connection end the paste, or the app."""
    project = app._project_service
    area = project.get_areas()[0].id
    line = project.create_line(area, 9, "Line")
    assert line is not None
    project.select_comment_target("line", line)
    panel = CommentPanel(project)
    used: list[str] = []
    for name in ("comment", "set_comment", "project_traces"):
        monkeypatch.setattr(
            project._svc, name, lambda *_a, _name=name, **_k: used.append(_name)
        )
    with _held(project.io_lock):
        imgui.new_frame()
        imgui.begin("Comment")
        panel.render()
        panel.tick()
        imgui.end()
        imgui.end_frame()
        assert project.comment("line", line) is None
        assert project.get_project_traces() == []
    assert used == []


def test_text_being_typed_is_stored_before_the_task(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saved with Ctrl+S while the field still has the keyboard: once the project is read again,
    the text would be gone."""
    monkeypatch.setattr(background, "_SHORT_TASK", 20.0)
    project = app._project_service
    shown = ""

    def field() -> None:
        nonlocal shown
        _, shown = imgui.input_text("Name", shown)
        if imgui.is_item_deactivated_after_edit():
            project.set_project_name(shown)

    def focused_field() -> None:
        imgui.set_keyboard_focus_here()
        field()

    app.panel = focused_field
    app.frames(2)
    app.panel = field
    imgui.get_io().add_input_characters_utf8("Typed")
    app.frames(2)
    assert shown == "Typed" and app.open_project == "A"
    saved: list[str | None] = []
    app._run_short("Saving", lambda: saved.append(app.open_project))
    app.frames(4)
    assert saved == ["Typed"]


def test_exiting_asks_about_an_edit_that_has_not_started_yet(app: _Tasks) -> None:
    done: list[bool] = []
    app._run_short("Pasting", lambda: done.append(True))
    assert [task.label for task in _tasks_to_ask_about()] == ["Pasting"]
    # Exit Anyway goes on with the frames until it is over.
    app.frames(4)
    app.finish_tasks()
    assert done == [True] and _tasks_to_ask_about() == []


def test_a_value_from_the_bus_waits_for_the_project_and_the_window_does_not(
    app: _Tasks,
) -> None:
    """An import can hold the project for minutes."""
    project = app._project_service
    operations = OperationsService(app.api)
    app.panel = operations.tick
    stored: list[str] = []
    submit = operations._online_runner._submit
    with _held(project.io_lock):
        submit(lambda: stored.append("script"))
        submit(lambda: project.set_project_name("From the bus"))
        submit(lambda: stored.append("end"))
        started = time.monotonic()
        app.frames(3)
        # Another thread holds the project for as long as this block lasts.
        assert time.monotonic() - started < 10
        assert stored == []
    app.frames(1)
    assert stored == ["script", "end"]
    assert app.open_project == "From the bus"


def test_one_value_that_cannot_be_stored_does_not_stop_the_next(app: _Tasks) -> None:
    def fails() -> None:
        raise RuntimeError("broken")

    operations = OperationsService(app.api)
    stored: list[bool] = []
    operations._when_project_free(fails)
    operations._when_project_free(lambda: stored.append(True))
    # A frame may leave the second request for the next one.
    app.frames(2)
    assert stored == [True]
    (record,) = _logged_errors(app)
    assert record.event == "a value from the bus was not stored"
    assert "in fails" in record.traceback
    assert _toasts(app) == [
        ("error", "[app] a value from the bus was not stored: RuntimeError: broken")
    ]


def test_a_value_from_the_bus_the_file_does_not_take_is_told_as_for_an_edit(
    app: _Tasks,
) -> None:
    project = app._project_service
    app.api.not_saved = app._show_not_saved
    operations = OperationsService(app.api)
    operations._when_project_free(lambda: project.set_project_name("From the bus"))
    session = project._svc._state(project._pid or "").session
    session.connection().exec_driver_sql("PRAGMA busy_timeout = 0")
    session.commit()
    other = sqlite3.connect(app.file("A"))
    try:
        other.execute("BEGIN IMMEDIATE")
        app.frames(2)
    finally:
        other.close()
    (toast,) = app.toasts()
    assert toast == _write_error_text(WriteProblem.IN_USE, app.file("A"))
    assert app.open_project == "A"
    # In the log too, whose record gets no toast of its own.
    (record,) = _logged_errors(app)
    assert record.payload["error"] == toast and _toasts(app) == []


@pytest.mark.parametrize("value", ["master reset", "IP address"])
def test_what_a_device_answered_meanwhile_is_recorded_afterwards(
    app: _Tasks, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    project = app._project_service
    answer: Future[Any] = Future()
    operations = OperationsService(app.api)
    app.panel = operations._run_waiting
    connection = app.api.connection
    monkeypatch.setattr(connection, "master_reset_device", lambda *_, **__: answer)
    monkeypatch.setattr(connection, "find_device_ip", lambda _serial: answer)
    recorded: list[object] = []
    monkeypatch.setattr(project, "serial_to_find_ip", lambda _node: b"123456")
    monkeypatch.setattr(project, "record_found_ip", lambda *args: recorded.append(args))
    monkeypatch.setattr(
        project, "record_master_reset", lambda *args, **_: recorded.append(args)
    )
    device = cast(Any, SimpleNamespace(node_id=7))
    expected: object
    if value == "IP address":
        operations._find_ip_after_download(7)
        result: object = "192.0.2.5"
        expected = (7, "192.0.2.5")
    else:
        operations._start_master_reset(device, 7)
        result = SimpleNamespace(confirmed=True)
        expected = (device, 7)
    with _held(project.io_lock):
        answer.set_result(result)
        app.frames(2)
        assert recorded == []
    app.frames(1)
    assert recorded == [expected]


class _Editor:
    """The project plugin, whose edits run on a worker that starts when the test says so."""

    def __init__(self, folder: Path) -> None:
        catalog, self.project, _ = _project_with_device(folder)
        self.device = self.project.devices[0].node_id
        self.folder = folder
        self.told: list[str] = []
        self.waiting: list[tuple[str, Callable[[], None]]] = []
        from xknxeditor.app.plugins.base import API_VERSION, PluginAPI
        from xknxeditor.app.plugins.connection.service import ConnectionService
        from xknxeditor.app.plugins.logger.service import LogService

        api = PluginAPI(
            API_VERSION,
            self.project,
            catalog,
            ConnectionService(),
            LogService(),
            warn=self.told.append,
            run_short=lambda text, work: self.waiting.append((text, work)),
        )
        api.operations = OperationsService(api)
        self.plugin: Any = ProjectPlugin(api)

    def work(self) -> str:
        """Run the edit that waits, on a worker; its progress text."""
        ((text, work),) = self.waiting
        self.waiting.clear()
        failed: list[BaseException] = []

        def run() -> None:
            try:
                work()
            except BaseException as error:
                failed.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(60)
        assert not failed
        return text

    def names(self) -> list[str]:
        return sorted(device.name for device in self.project.devices)


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[_Editor]:
    made = _Editor(tmp_path)
    yield made
    made.project.close()


def test_a_device_is_duplicated_on_the_worker_in_one_step(editor: _Editor) -> None:
    steps = len(editor.project.history())
    editor.plugin._on_duplicate_config(editor.device, True, True)
    assert editor.names() == ["Button"]
    assert editor.work() == S.DUPLICATING_DEVICE
    assert editor.names() == ["Button", "Button (copy)"]
    assert len(editor.project.history()) == steps + 1
    assert editor.project.undo() and editor.names() == ["Button"]


def test_the_reason_a_paste_is_refused_is_told(editor: _Editor) -> None:
    paste = editor.plugin._paste_dialog("test")._on_paste
    building = PasteTarget("space", editor.project.get_space_tree()[0].id)
    assert paste("device", [999], building, PasteOptions()) is None
    assert editor.told == []
    assert editor.work() == S.PASTING
    assert editor.told == [M.ELEMENT_DELETED]
    assert editor.names() == ["Button"]


def test_nothing_is_pasted_into_a_project_opened_meanwhile(editor: _Editor) -> None:
    editor.plugin._on_duplicate_config(editor.device, True, True)
    editor.project.close()
    editor.project.open(editor.folder / "p.xknx")
    editor.work()
    assert editor.names() == ["Button"]


def test_what_the_views_show_next_is_read_on_the_worker(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    readers: set[bool] = set()
    build = ProjectService._reuse_device

    def reuse(self: ProjectService, *args: Any) -> Any:
        readers.add(threading.current_thread() is threading.main_thread())
        return build(self, *args)

    editor.plugin._on_duplicate_config(editor.device, True, True)
    monkeypatch.setattr(ProjectService, "_reuse_device", reuse)
    editor.work()
    assert len(editor.project.devices) == 2 and editor.project.group_addresses == []
    assert readers == {False}


def test_save_as_on_a_worker_goes_on_with_the_session(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project is closed and opened again meanwhile: seen by the window, that would end the
    selection, open dialogs and what was copied."""
    project = editor.project
    session = project.download_generation
    seen: list[int] = []
    for event in ("closing", "closed"):
        project.subscribe(event, lambda *_: seen.append(project.download_generation))
    prepared = ProjectService._import_product_data

    def importing(self: ProjectService) -> None:
        seen.append(self.download_generation)
        prepared(self)

    monkeypatch.setattr(ProjectService, "_import_product_data", importing)
    assert project.save_as(editor.folder / "B.xknx") is not None
    assert set(seen) == {session} == {project.download_generation} and len(seen) == 3
    project.open(editor.folder / "p.xknx")
    assert project.download_generation != session


def test_a_save_as_that_fails_ends_the_session_as_before(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = editor.project
    session = project.download_generation

    def fails(*_args: Any, **_kwargs: Any) -> None:
        project.close()
        raise OSError("gone")

    with monkeypatch.context() as patched:
        patched.setattr(project, "open", fails)
        with pytest.raises(OSError, match="gone"):
            project.save_as(editor.folder / "B.xknx")
    assert project.download_generation != session
