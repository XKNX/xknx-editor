"""Projects opened from the Finder: macOS hands them to the app as an event, not as arguments."""

from __future__ import annotations

import collections
import functools
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import classic as main
from editor_gui import mac_open
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global


def _app(*, started: bool, startup_file: str | None = None) -> SimpleNamespace:
    warned: list[str] = []
    return SimpleNamespace(
        warned=warned,
        _warn_toast=warned.append,
        _session_started=started,
        startup_file=startup_file,
        _finder_file=None,
        _file_told_waiting=None,
        _editor_requests=collections.deque[dict[str, Any]](),
    )


def _open(app: SimpleNamespace, files: list[str]) -> None:
    KnxGuiApp.open_files(app, files)  # type: ignore[arg-type]


def test_a_project_that_starts_the_app_is_opened_by_the_start():
    app = _app(started=False)
    _open(app, ["/Projects/Haus.xknx"])
    assert app.startup_file == "/Projects/Haus.xknx"
    assert app._finder_file is None


class _Frames:
    """A running app whose frames handle the requests, and what it opened."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.popup = False
        self.opened: list[Any] = []
        monkeypatch.setattr(main.web, "active_hub", None)
        patch_app_global(
            monkeypatch, "bring_to_front", lambda: self.opened.append("front")
        )
        patch_app_global(monkeypatch, "_any_popup_open", lambda: self.popup)
        self.app = _app(started=True)
        self.app._registry = None
        self.app._project_service = SimpleNamespace(path=None)
        self.app._bg_thread = self.app._import_thread = None
        self.app._short_tasks = collections.deque()
        self.file_dialog = False
        monkeypatch.setattr(main.file_dialogs, "any_open", lambda: self.file_dialog)
        self.app._do_open_project = lambda path, **options: self.opened.append(
            (path, options)
        )
        self.app._after_edits = ()
        self.app._idle_frames = 0
        self.app._ui_executor = SimpleNamespace(pending=False)
        self.operations = False
        self.app._operations_pending = lambda: self.operations
        for name in ("_can_open_sent_file", "_tell_file_waits"):
            method = getattr(KnxGuiApp, name)
            setattr(self.app, name, functools.partial(method, self.app))

    def run(self, count: int = 1) -> None:
        for _ in range(count):
            KnxGuiApp._count_idle_frames(self.app)  # type: ignore[arg-type]
            KnxGuiApp._handle_editor_requests(self.app)  # type: ignore[arg-type]

    @property
    def files(self) -> list[str]:
        """The files opened, without the calls to the front."""
        return [entry[0] for entry in self.opened if entry != "front"]


def test_a_running_app_opens_the_project_like_one_another_editor_sends(
    monkeypatch: pytest.MonkeyPatch,
):
    frames = _Frames(monkeypatch)
    _open(frames.app, ["/Projects/Haus.knxproj"])
    frames.run(3)
    assert frames.app.startup_file is None
    assert frames.opened == [
        ("/Projects/Haus.knxproj", {"password_file": None}),
        "front",
    ]


def test_a_project_from_the_finder_waits_until_the_user_answered_a_dialog(
    monkeypatch: pytest.MonkeyPatch,
):
    # Opened at once, its own dialog would replace the open one.
    frames = _Frames(monkeypatch)
    frames.popup = True
    _open(frames.app, ["/Haus.xknx"])
    frames.run(3)
    assert frames.opened == []
    frames.popup = False
    frames.run(3)
    assert frames.files == ["/Haus.xknx"]


@pytest.mark.parametrize("task", ["_bg_thread", "_import_thread"])
def test_a_project_from_the_finder_waits_for_a_task_and_what_it_asks_at_its_end(
    monkeypatch: pytest.MonkeyPatch, task: str
):
    # The task ends in the frame that handles the file; what it asks then (e.g. the password) is a
    # popup only at the end of that frame.
    frames = _Frames(monkeypatch)
    setattr(frames.app, task, object())
    _open(frames.app, ["/Haus.xknx"])
    frames.run(3)
    setattr(frames.app, task, None)
    frames.run()
    frames.popup = True
    frames.run(3)
    assert frames.opened == []
    frames.popup = False
    frames.run(3)
    assert frames.files == ["/Haus.xknx"]


def test_a_project_from_the_finder_waits_until_a_file_dialog_is_answered(
    monkeypatch: pytest.MonkeyPatch,
):
    # Its answer applies to the open project: Save As would save the other one. It is closed in one
    # frame, its owner takes the answer in the next and asks whether to overwrite the file, which is
    # a popup only at the end of that frame.
    frames = _Frames(monkeypatch)
    frames.file_dialog = True
    _open(frames.app, ["/Haus.xknx"])
    frames.run(3)
    frames.file_dialog = False
    frames.run(2)
    frames.popup = True
    frames.run(3)
    assert frames.opened == []
    frames.popup = False
    frames.run(3)
    assert frames.files == ["/Haus.xknx"]


def test_a_project_from_the_finder_waits_for_what_goes_on_after_an_edit(
    monkeypatch: pytest.MonkeyPatch,
):
    # A value being typed is stored first, then e.g. Save As goes on: it is about the open project.
    frames = _Frames(monkeypatch)
    frames.app._after_edits = (lambda: None,)
    _open(frames.app, ["/Haus.xknx"])
    frames.run(3)
    assert frames.opened == []
    frames.app._after_edits = ()
    frames.run(3)
    assert frames.files == ["/Haus.xknx"]


def test_a_project_from_the_finder_lets_another_editors_request_go_first(
    monkeypatch: pytest.MonkeyPatch,
):
    # In the same frame it would replace what that request asks, e.g. where to import a .knxproj.
    frames = _Frames(monkeypatch)
    _open(frames.app, ["/b.xknx"])
    frames.run(2)
    frames.app._editor_requests.append({"cmd": "activate", "file": "/a.knxproj"})
    frames.run()
    assert frames.files == ["/a.knxproj"]
    frames.file_dialog = True
    frames.run(3)
    assert frames.files == ["/a.knxproj"]
    frames.file_dialog = False
    frames.run(3)
    assert frames.files == ["/a.knxproj", "/b.xknx"]


def test_a_request_of_another_editor_does_not_wait_with_the_finder(
    monkeypatch: pytest.MonkeyPatch,
):
    frames = _Frames(monkeypatch)
    frames.popup = True
    _open(frames.app, ["/Haus.xknx"])
    frames.run()
    frames.app._editor_requests.append({"cmd": "activate"})
    frames.run()
    assert frames.opened == ["front"]


def test_of_two_projects_opened_one_after_the_other_the_last_is_opened(
    monkeypatch: pytest.MonkeyPatch,
):
    frames = _Frames(monkeypatch)
    frames.popup = True
    _open(frames.app, ["/a.xknx"])
    frames.run()
    _open(frames.app, ["/b.xknx"])
    frames.popup = False
    frames.run(3)
    assert frames.files == ["/b.xknx"]
    # The one it replaced is named.
    assert frames.app.warned == [S.FILES_NOT_OPENED.format(names="a.xknx")]


def test_a_project_from_the_finder_waits_for_bus_operations_and_says_so_once(
    monkeypatch: pytest.MonkeyPatch,
):
    frames = _Frames(monkeypatch)
    frames.operations = True
    _open(frames.app, ["/Haus.xknx"])
    frames.run(5)
    assert frames.opened == []
    assert frames.app.warned == [S.FILE_WAITS_FOR_BUS.format(name="Haus.xknx")]
    frames.operations = False
    frames.run()
    assert frames.files == ["/Haus.xknx"]


@pytest.mark.parametrize("started", [False, True])
def test_of_several_files_the_first_is_opened(started: bool):
    # One project is open at a time: the others would only replace it one after the other.
    app = _app(started=started)
    _open(app, ["/a.xknx", "/b.xknx"])
    assert (app.startup_file, app._finder_file) == (
        (None, "/a.xknx") if started else ("/a.xknx", None)
    )
    assert app.warned == [S.FILES_NOT_OPENED.format(names="b.xknx")]


@pytest.mark.parametrize("started", [False, True])
def test_no_file_changes_nothing(started: bool):
    app = _app(started=started, startup_file="/Haus.xknx")
    _open(app, [])
    assert app.startup_file == "/Haus.xknx"
    assert app._finder_file is None


def test_the_session_counts_as_started_once_the_startup_project_is_taken(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_app_global(monkeypatch, "load_settings", lambda _name: {})
    opened: list[str] = []
    app = _app(started=False, startup_file="/Haus.xknx")
    app._connection_session = SimpleNamespace(autostart=lambda: None)
    app.no_connect = True
    app.startup_password_file = None
    app._do_open_project = lambda path, **_options: opened.append(path)
    KnxGuiApp._start_session(app)  # type: ignore[arg-type]
    _open(app, ["/b.xknx"])
    assert opened == ["/Haus.xknx"]
    assert app._finder_file == "/b.xknx"


@pytest.mark.parametrize(
    ("platform", "frozen", "web", "expected"),
    [
        ("darwin", True, False, True),
        # From the sources, AppKit would also report the arguments of the Python interpreter.
        ("darwin", False, False, False),
        # The browser UI has no window and no GLFW.
        ("darwin", True, True, False),
        ("win32", True, False, False),
        ("linux", True, False, False),
    ],
)
def test_only_the_packaged_mac_app_with_a_window_takes_files_from_the_finder(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    frozen: bool,
    web: bool,
    expected: bool,
):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    assert mac_open.supported(web=web) is expected


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit's open event")
def test_the_files_of_the_open_event_are_passed_on_and_answered():
    import objc

    opened: list[list[str]] = []
    assert mac_open.install(opened.append)
    delegate = objc.lookUpClass("GLFWApplicationDelegate").alloc().init()
    replies: list[int] = []
    application = SimpleNamespace(replyToOpenOrPrint_=replies.append)
    delegate.application_openFiles_(application, ["/Projekte/Büro.xknx", "/b.xknx"])
    assert opened == [["/Projekte/Büro.xknx", "/b.xknx"]]
    assert replies == [0]  # NSApplicationDelegateReplySuccess


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit's open event")
def test_the_app_starts_without_the_finder_when_glfw_has_no_such_delegate(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setattr(mac_open, "_DELEGATE", "NoSuchDelegate")
    assert not mac_open.install(lambda _files: None)
    assert "NoSuchDelegate" in caplog.text


def test_a_value_left_out_of_the_command_line_is_passed_over_once(
    monkeypatch: pytest.MonkeyPatch,
):
    methods: list[Any] = []
    objc = SimpleNamespace(
        error=LookupError,
        lookUpClass=lambda _name: object,
        selector=lambda function, **_kinds: function,
        classAddMethods=lambda _delegate, added: methods.extend(added),
    )
    monkeypatch.setattr(mac_open.importlib, "import_module", lambda _name: objc)
    opened: list[list[str]] = []
    assert mac_open.install(opened.append, ["/x"])
    application = SimpleNamespace(replyToOpenOrPrint_=lambda _reply: None)
    methods[0](None, application, ["/x", "/Haus.xknx"])
    methods[0](None, application, ["/x"])
    assert opened == [["/Haus.xknx"], ["/x"]]
