"""Two editors on one computer, seen in the window: what is asked at a second start and before a
project another editor has open is opened, files sent while something is in progress, and the exit
with work left. The other editor is this process under another process number: no second one is
started."""

from __future__ import annotations

import collections
import json
import os
import socket
import threading
from collections.abc import Callable, Iterator
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs, web
from editor_gui.app import instances as instances_ui
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import instances
from xknxeditor.app.instances import (
    BROWSER,
    DESKTOP,
    Instance,
    Registry,
    others,
    request,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.scope import DownloadScope

# pyright: reportPrivateUsage=false


class _App(KnxGuiApp):
    """The parts of the app that the questions about other editors, sent files and the exit use,
    with a real project service, operations queue and connection. What it opened is recorded."""

    def __init__(self, folder: Path) -> None:
        log = LogService()
        self._log = Logger(log, "app")
        self._catalog_service = CatalogService(folder / "c.xknxcatalog")
        self._project_service = ProjectService(self._catalog_service)
        self._project_service.set_logger(Logger(log, "project"))
        self._connection_service = ConnectionService()
        self.queue = ProgramQueue(
            is_busy=lambda: self._connection_service.busy_operation is not None,
            start=lambda _item: None,
            generation=lambda: self._project_service.download_generation,
        )
        self._operations: Any = SimpleNamespace(program_queue=self.queue)
        self._ui_executor: Any = SimpleNamespace(pending=False)
        self._registry = None
        self._editor_requests = collections.deque()
        self._finder_file = self._file_told_waiting = None
        self._bg_thread = self._import_thread = None
        self._short_tasks = collections.deque()
        self._files = file_dialogs.Asked()
        self._import_knxproj_source = None
        self._idle_frames = 0
        self._session_started = True
        self._exit_requested = False
        self._progress_cancel = None
        self._elsewhere = None
        self.running_editors = []
        self.startup_file = self.startup_password_file = None
        self.warned: list[str] = []
        # The projects opened, each with its password.
        self.opened: list[tuple[str, str | None]] = []
        self.sessions = 0

    def _warn_toast(self, text: str) -> None:
        self.warned.append(text)

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        return True

    def _start_session(self) -> None:
        self.sessions += 1

    def _open_xknx(
        self, path: str, _report: Any, password: Any = None, **_: Any
    ) -> None:
        self.opened.append((path, password))

    def frames(self, count: int = 4, below: Callable[[], None] | None = None) -> None:
        """Draw frames in the app's order: the menu counts, then what others sent, then the
        dialogs."""
        for _ in range(count):
            imgui.new_frame()
            self._count_idle_frames()
            self._handle_editor_requests()
            if below is not None:
                below()
            self._render_running_editors_modal()
            self._render_project_elsewhere_modal()
            self.render_exit_modal()
            imgui.end_frame()


class _Other:
    """Another editor: its registry in ``folder``, listed under the process that started the
    tests."""

    def __init__(self, folder: Path, mode: str = DESKTOP, url: str = "") -> None:
        self.received: list[dict[str, Any]] = []
        self.registry = Registry(mode, url, self.received.append, folder)
        (folder / f"{os.getpid()}.json").unlink()
        self.entry = folder / f"{os.getppid()}.json"

    def open(self, project: Path) -> Instance:
        return self.write(replace(self.registry.entry, project=str(project)))

    def write(self, entry: Instance) -> Instance:
        listed = replace(entry, pid=os.getppid())
        fields = asdict(listed)
        del fields["bus_writes_blocked"]
        self.entry.write_text(json.dumps(fields), encoding="utf-8")
        return listed


@pytest.fixture
def entries(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The folder editors register in, one of the test."""
    folder = tmp_path / "instances"
    folder.mkdir()
    monkeypatch.setattr(instances, "_folder", lambda: folder)
    # An editor that hangs never answers, however long it is waited for.
    monkeypatch.setattr(instances, "_TIMEOUT", 0.3)
    return folder


@pytest.fixture
def other(entries: Path) -> Iterator[_Other]:
    editor = _Other(entries)
    yield editor
    editor.registry.close()


@pytest.fixture
def silent() -> Iterator[int]:
    """The port of an editor that hangs: connections are made, nothing answers."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock.getsockname()[1]


@pytest.fixture
def front(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """How often this editor's window came to the front."""
    calls: list[str] = []
    patch_app_global(monkeypatch, "bring_to_front", lambda: calls.append("front"))
    patch_app_global(monkeypatch, "allow_foreground", lambda _pid: None)
    return calls


@pytest.fixture
def exits(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    params = SimpleNamespace(app_shall_exit=False)
    monkeypatch.setattr(
        "editor_gui.classic.hello_imgui.get_runner_params", lambda: params
    )
    return params


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> Clicks:
    return Clicks(monkeypatch, instances_ui)


@pytest.fixture
def app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    entries: Path,
    front: list[str],
    exits: SimpleNamespace,
) -> Iterator[_App]:
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(file_dialogs, "_shown", [])
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    editor = _App(tmp_path)
    yield editor
    editor._project_service.close()
    imgui.destroy_context(context)


def _project(folder: Path, name: str = "Haus.xknx") -> Path:
    path = folder / name
    path.write_bytes(b"")
    return path


def _dialogs() -> list[str]:
    """The ids of the open dialogs, the topmost last."""
    stack = imgui.get_current_context().open_popup_stack
    return [popup.window.name.partition("###")[2] for popup in stack]


# --- opening a project that is open elsewhere ----------------------------


def test_switching_to_the_editor_that_has_the_project_opens_nothing_here(
    app: _App, other: _Other, clicks: Clicks, tmp_path: Path
) -> None:
    path = _project(tmp_path)
    other.open(path)
    app._do_open_project(str(path))
    app.frames()
    assert _dialogs() == ["project-elsewhere"]
    assert app.opened == []
    clicks.items = {S.EDITOR_SWITCH}
    app.frames(2)
    assert [command["cmd"] for command in other.received] == ["activate"]
    assert _dialogs() == [] and app._elsewhere is None
    assert app.opened == [] and app.warned == []


def test_opening_anyway_keeps_the_password_and_cancel_opens_nothing(
    app: _App, other: _Other, clicks: Clicks, tmp_path: Path
) -> None:
    path = _project(tmp_path)
    other.open(path)
    for button, opened in ((S.BTN_CANCEL, []), (S.PROJECT_OPEN_ANYWAY, ["geheim"])):
        app._do_open_project(str(path), password="geheim")
        app.frames()
        clicks.button = button
        app.frames(2)
        assert _dialogs() == [] and app._elsewhere is None
        assert app.opened == [(str(path), password) for password in opened]
    assert other.received == []


def test_an_editor_that_hangs_still_has_its_project_open(
    app: _App, other: _Other, silent: int, clicks: Clicks, tmp_path: Path
) -> None:
    path = _project(tmp_path)
    other.write(replace(other.registry.entry, port=silent, project=str(path)))
    # It may answer again later, so its entry stays, however often it is asked.
    for _ in range(2):
        app._do_open_project(str(path))
        assert app._elsewhere is not None
    assert other.entry.exists()
    app.frames()
    clicks.items = {S.EDITOR_SWITCH}
    app.frames(2)
    # It cannot be switched to: the choice stays.
    assert app.warned == [S.EDITOR_NO_ANSWER]
    assert _dialogs() == ["project-elsewhere"]
    clicks.button = S.PROJECT_OPEN_ANYWAY
    app.frames(2)
    assert app.opened == [(str(path), None)]


def test_an_editor_that_ended_while_the_question_was_open(
    app: _App,
    other: _Other,
    clicks: Clicks,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _project(tmp_path)
    other.open(path)
    app._do_open_project(str(path))
    app.frames()
    other.registry.close()

    def ended(pid: int) -> None:
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", ended)
    clicks.items = {S.EDITOR_SWITCH}
    app.frames(2)
    assert app.warned == [S.EDITOR_GONE]
    assert _dialogs() == ["project-elsewhere"]
    clicks.button = S.PROJECT_OPEN_ANYWAY
    app.frames(2)
    assert app.opened == [(str(path), None)]


# --- the start while other editors run -----------------------------------


def _start(app: _App, project: Path | None = None) -> None:
    app._session_started = False
    app.startup_file = str(project) if project is not None else None
    app.startup_password_file = "pw.txt" if project is not None else None
    app.running_editors = others()
    app.frames()
    assert _dialogs() == ["editor-running"]
    assert app.sessions == 0


def test_a_start_hands_its_project_to_the_editor_switched_to(
    app: _App, other: _Other, clicks: Clicks, exits: SimpleNamespace, tmp_path: Path
) -> None:
    other.write(other.registry.entry)
    path = _project(tmp_path)
    _start(app, path)
    clicks.items = {S.EDITOR_SWITCH}
    app.frames(2)
    (command,) = other.received
    assert (command["file"], command["password_file"]) == (str(path), "pw.txt")
    assert exits.app_shall_exit
    assert app.sessions == 0


@pytest.mark.parametrize(
    ("button", "sessions"), [(S.EDITOR_START_ANOTHER, 1), (S.BTN_CANCEL, 0)]
)
def test_a_start_goes_on_or_ends_as_answered(
    app: _App,
    other: _Other,
    clicks: Clicks,
    exits: SimpleNamespace,
    button: str,
    sessions: int,
) -> None:
    other.write(other.registry.entry)
    _start(app)
    clicks.button = button
    app.frames(2)
    assert app.sessions == sessions
    assert exits.app_shall_exit is (sessions == 0)
    assert _dialogs() == [] and other.received == []


def test_a_start_does_not_end_for_an_editor_that_hangs(
    app: _App,
    other: _Other,
    silent: int,
    clicks: Clicks,
    exits: SimpleNamespace,
    tmp_path: Path,
) -> None:
    # Else the project it was started with would open nowhere.
    other.write(replace(other.registry.entry, port=silent))
    _start(app, _project(tmp_path))
    clicks.items = {S.EDITOR_SWITCH}
    app.frames(2)
    assert app.warned == [S.EDITOR_NO_ANSWER]
    assert not exits.app_shall_exit
    assert _dialogs() == ["editor-running"]
    clicks.button = S.EDITOR_START_ANOTHER
    app.frames(2)
    assert app.sessions == 1


# --- files sent while something is in progress ---------------------------


def _send(app: _App, path: Path) -> None:
    app._editor_requests.append({"cmd": "activate", "file": str(path)})


def test_a_sent_project_waits_for_the_answer_of_an_open_question(
    app: _App, front: list[str], tmp_path: Path
) -> None:
    showing = [True]

    def question() -> None:
        if showing[0] and not imgui.is_popup_open("Question"):
            imgui.open_popup("Question")
        if imgui.begin_popup_modal("Question")[0]:
            if not showing[0]:
                imgui.close_current_popup()
            imgui.end_popup()

    app.frames(below=question)
    path = _project(tmp_path)
    _send(app, path)
    app.frames(6, below=question)
    # The window shows at once what the project waits for.
    assert app.opened == [] and front == ["front"]
    showing[0] = False
    app.frames(6, below=question)
    assert app.opened == [(str(path), None)]
    assert front == ["front"]


@pytest.mark.parametrize("task", ["_bg_thread", "_import_thread"])
def test_a_sent_project_waits_for_a_running_task(
    app: _App, tmp_path: Path, task: str
) -> None:
    path = _project(tmp_path)
    app.frames()
    setattr(app, task, threading.current_thread())
    # Also in the frame the task starts in, before the frames without one are counted anew.
    assert not app._can_open_sent_file()
    _send(app, path)
    app.frames(6)
    assert app.opened == []
    setattr(app, task, None)
    app.frames(6)
    assert app.opened == [(str(path), None)]


def test_a_sent_project_waits_for_bus_operations_and_says_so_once(
    app: _App, tmp_path: Path
) -> None:
    app._project_service.new(tmp_path / "Offen.xknx")
    assert app._connection_service.begin_operation("recover", "1.1.1")
    waiting = QueueItem(1, "1.1.1", "D1", DownloadScope.FULL)
    app.queue.enqueue(waiting)
    path = _project(tmp_path)
    app.frames()
    _send(app, path)
    app.frames(6)
    assert app.opened == []
    assert app.warned == [S.FILE_WAITS_FOR_BUS.format(name="Haus.xknx")]
    # The one that runs has ended, the one for the open project still waits.
    app._connection_service.end_operation()
    app.frames(6)
    assert app.opened == []
    assert waiting.state is OperationState.WAITING
    app.queue.cancel_item(waiting)
    app.frames(6)
    assert app.opened == [(str(path), None)]
    assert len(app.warned) == 1


def test_the_project_already_open_does_not_wait(
    app: _App, front: list[str], tmp_path: Path
) -> None:
    app._project_service.new(tmp_path / "Offen.xknx")
    app.queue.enqueue(QueueItem(1, "1.1.1", "D1", DownloadScope.FULL))
    _send(app, tmp_path / "Offen.xknx")
    app.frames(1)
    assert front == ["front"]
    assert not app._editor_requests
    assert app.opened == [] and app.warned == []


def test_what_opens_nothing_does_not_wait_behind_a_sent_project(
    app: _App, front: list[str], tmp_path: Path
) -> None:
    app._project_service.new(tmp_path / "Offen.xknx")
    assert app._connection_service.begin_operation("recover", "1.1.1")
    first, second = _project(tmp_path), _project(tmp_path, "Büro.xknx")
    _send(app, first)
    app.frames()
    assert front == ["front"]
    # "Switch to It" without a file, then with the one that is open.
    app._editor_requests.append({"cmd": "activate"})
    app.frames(1)
    assert front == ["front"] * 2
    _send(app, tmp_path / "Offen.xknx")
    app.frames(1)
    assert front == ["front"] * 3
    # Another project waits as well, but the window shows.
    _send(app, second)
    app.frames()
    assert front == ["front"] * 4
    assert app.opened == []
    assert app.warned == [S.FILE_WAITS_FOR_BUS.format(name="Haus.xknx")]
    app._connection_service.end_operation()
    app.frames(8)
    assert app.opened == [(str(first), None), (str(second), None)]
    assert front == ["front"] * 4


def test_of_two_sent_projects_the_second_waits_for_the_question_of_the_first(
    app: _App, other: _Other, clicks: Clicks, tmp_path: Path
) -> None:
    first, second = _project(tmp_path), _project(tmp_path, "Büro.xknx")
    other.open(first)
    app.frames()
    _send(app, first)
    _send(app, second)
    app.frames(6)
    assert app._elsewhere is not None and app._elsewhere[0] == str(first)
    assert app.opened == []
    clicks.button = S.PROJECT_OPEN_ANYWAY
    app.frames(6)
    assert app.opened == [(str(first), None), (str(second), None)]


def test_a_second_sent_import_waits_until_the_first_has_its_place(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = [False]
    shown = SimpleNamespace(ready=lambda _timeout=0: closed[0], result=lambda: "")
    asked: list[str] = []

    def save_file(_title: str, name: str, *_args: Any) -> Any:
        asked.append(name)
        return shown

    monkeypatch.setattr(file_dialogs.pfd, "save_file", save_file)
    app.frames()
    for name in ("a.knxproj", "b.knxproj"):
        _send(app, tmp_path / name)
    app.frames(6)
    assert asked == ["a.xknx"]
    closed[0] = True
    app.frames(6)
    assert asked == ["a.xknx", "b.xknx"]


# --- exit ----------------------------------------------------------------


@pytest.mark.parametrize("answer", [S.EXIT_KEEP_WORKING, S.EXIT_ANYWAY])
def test_an_exit_with_everything_at_once_is_asked_and_cancel_keeps_it_all(
    app: _App,
    other: _Other,
    clicks: Clicks,
    exits: SimpleNamespace,
    tmp_path: Path,
    answer: str,
) -> None:
    # A running operation, a waiting one, a sent project and a question that is open.
    open_project = tmp_path / "Offen.xknx"
    app._project_service.new(open_project)
    assert app._connection_service.begin_operation("program", "1.1.2")
    waiting = QueueItem(1, "1.1.1", "D1", DownloadScope.FULL)
    app.queue.enqueue(waiting)
    elsewhere = _project(tmp_path)
    other.open(elsewhere)
    app._do_open_project(str(elsewhere))
    app.frames()
    _send(app, _project(tmp_path, "Büro.xknx"))
    app.frames()
    # The question about the exit opens inside the dialog that is open, as in the app.
    from editor_gui.widgets import dialog

    with pytest.MonkeyPatch.context() as nested:
        nested.setattr(dialog, "nested_content", app.render_exit_modal)
        assert not app.confirm_exit()
        app.frames()
        assert _dialogs() == ["project-elsewhere", "exit-pending"]
        assert not exits.app_shall_exit
        clicks.button = answer
        app.frames(2)
    assert exits.app_shall_exit is (answer == S.EXIT_ANYWAY)
    # Nothing is dropped by the question itself.
    assert _dialogs() == ["project-elsewhere"]
    assert app._elsewhere is not None and len(app._editor_requests) == 1
    assert app._connection_service.busy_operation == ("program", "1.1.2")
    assert app.queue.active == [waiting]
    assert app._project_service.path == open_project


def test_an_exit_stores_what_is_still_being_typed(app: _App, tmp_path: Path) -> None:
    """Edits are stored as they are made, a text being typed when the project closes: nothing is
    asked."""
    service = app._project_service
    path = tmp_path / "Offen.xknx"
    service.new(path)
    service.subscribe("storing", lambda: service.create_group_address("1/1/1", "typed"))
    assert app.confirm_exit()
    calls: list[str] = []
    mcp = SimpleNamespace(stop=lambda: calls.append(f"mcp {service.is_open}"))
    app._mcp = mcp  # type: ignore[assignment]
    for name in ("catalog", "connection", "monitor", "backups"):
        parts = {
            method: lambda name=name: calls.append(f"{name} {service.is_open}")
            for method in ("stop_alternative", "shutdown", "flush_current")
        }
        owner = "session" if name == "connection" else "plugin"
        setattr(app, f"_{name}_{owner}", SimpleNamespace(**parts))
    app._keep_awake = SimpleNamespace(hold=lambda _on: None)  # type: ignore[assignment]
    app._save_layout_state = lambda: None  # type: ignore[method-assign]
    app._fresh_untitled = None
    app.shutdown()
    assert calls[0] == "mcp True"
    # The recording of the Group Monitor belongs to the open project, the backup to the closed one.
    assert "monitor True" in calls and "backups False" in calls
    reopened = ProjectService(app._catalog_service)
    reopened.set_logger(Logger(LogService(), "project"))
    reopened.open(path)
    try:
        assert [address.name for address in reopened.group_addresses] == ["typed"]
    finally:
        reopened.close()


# --- desktop and browser UI together --------------------------------------


def test_the_list_says_what_an_editor_says_about_itself(
    app: _App, other: _Other, tmp_path: Path
) -> None:
    other.write(other.registry.entry)
    (listed,) = others()
    assert app._editor_label(listed) == "Window: No project open"
    browser = replace(listed, mode=BROWSER, url="http://nas:8080/", project="/x/B.xknx")
    assert app._editor_label(browser) == "Browser UI (http://nas:8080/): B.xknx"


@pytest.mark.parametrize("here", [DESKTOP, BROWSER])
def test_switching_to_a_browser_ui_shows_its_page(
    app: _App,
    entries: Path,
    monkeypatch: pytest.MonkeyPatch,
    here: str,
) -> None:
    other = _Other(entries, BROWSER, "http://localhost:8081/")
    shown: list[tuple[str, str]] = []
    # From a browser UI the user's own page goes there: a link opened by the editor would open on
    # the computer it runs on.
    if here == BROWSER:
        hub = SimpleNamespace(go_to=lambda url: shown.append((BROWSER, url)))
        monkeypatch.setattr(web, "active_hub", hub)
    patch_app_global(monkeypatch, "open_url", lambda url: shown.append((DESKTOP, url)))
    try:
        listed = other.write(other.registry.entry)
        assert app._switch_to(listed, None)
    finally:
        other.registry.close()
    assert shown == [(here, "http://localhost:8081/")]


@pytest.mark.parametrize("mode", [DESKTOP, BROWSER])
def test_this_editor_registers_and_wakes_for_a_request(
    app: _App,
    entries: Path,
    front: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
) -> None:
    woken = threading.Event()
    if mode == BROWSER:
        monkeypatch.setattr(
            web, "active_hub", SimpleNamespace(wake=woken, exit_request="")
        )
        monkeypatch.setattr(web, "page_url", "http://nas:8080/")
    patch_app_global(monkeypatch, "wake", woken.set)
    app._register_editor()
    registry = app._registry
    assert registry is not None
    try:
        app._project_service.new(tmp_path / "Offen.xknx")
        app.frames(1)
        entry = json.loads((entries / f"{os.getpid()}.json").read_text("utf-8"))
        assert entry["mode"] == mode
        assert entry["url"] == ("http://nas:8080/" if mode == BROWSER else "")
        assert entry["project"] == str(tmp_path / "Offen.xknx")
        path = _project(tmp_path)
        answer = request(registry.entry, {"cmd": "activate", "file": str(path)})
        assert answer is not None and answer["ok"]
        assert woken.is_set()
        app.frames(6)
        assert app.opened == [(str(path), None)]
        # The browser UI has no window to bring to the front.
        assert front == (["front"] if mode == DESKTOP else [])
    finally:
        registry.close()


# --- leftovers of editors that crashed ------------------------------------


def _serve_once(answer: bytes) -> tuple[int, threading.Thread]:
    """A port on which another program answers with ``answer``."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()

    def serve() -> None:
        with sock:
            conn, _address = sock.accept()
            with conn, conn.makefile("rb") as lines:
                lines.readline()
                conn.sendall(answer)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return sock.getsockname()[1], thread


@pytest.mark.parametrize(
    "answer",
    [b"\xff\xfe\x80\n", b"HTTP/1.1 400 Bad Request\n", b"[1]\n", b'{"ok": false}\n'],
    ids=["binary", "text", "a list", "another editor"],
)
def test_a_leftover_whose_port_something_else_has_now_is_dropped(
    app: _App, other: _Other, tmp_path: Path, answer: bytes
) -> None:
    path = _project(tmp_path)
    port, thread = _serve_once(answer)
    other.write(replace(other.registry.entry, port=port, project=str(path)))
    app._do_open_project(str(path))
    thread.join(60)
    assert app.opened == [(str(path), None)] and app._elsewhere is None
    assert not other.entry.exists()


def test_a_leftover_whose_process_number_is_used_again_is_dropped(
    app: _App, other: _Other, silent: int, tmp_path: Path
) -> None:
    path = _project(tmp_path)
    # Registered before the process that has the number now was started.
    other.write(
        replace(other.registry.entry, port=silent, project=str(path), started=1.0)
    )
    app._do_open_project(str(path))
    assert app.opened == [(str(path), None)]
    assert not other.entry.exists()


def test_a_damaged_entry_hides_no_running_editor(entries: Path, other: _Other) -> None:
    for name, content in (("1", b""), ("2", b'{"pid": '), ("3", b"\xff"), ("4", b"[]")):
        (entries / f"{name}.json").write_bytes(content)
    listed = other.write(other.registry.entry)
    assert others() == [listed]


def test_an_editor_answers_on_after_a_token_that_is_no_ascii(other: _Other) -> None:
    listed = other.write(other.registry.entry)
    forged = request(replace(listed, token="ü"), {"cmd": "activate"})
    assert forged is not None and forged["ok"] is False
    assert others() == [listed]
    assert other.received == []
