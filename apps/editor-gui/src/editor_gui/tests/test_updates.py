"""Checking for an update and installing it, as the user does it in the window: only what the user
wants is installed, only once it is downloaded completely, and never by ending bus operations
without asking. Nothing here reaches the internet or starts a program."""

from __future__ import annotations

import hashlib
import io
import json
import locale
import os
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui import host, web
from editor_gui.app import updates
from editor_gui.classic import KnxGuiApp
from editor_gui.host import HostOptions
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.text_selection import TextSelection
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app import self_update, settings, update_check
from xknxeditor.app.cache import repeat_index_dir
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
from xknxeditor.download.scope import DownloadScope

# pyright: reportPrivateUsage=false

_PAYLOAD = b"installer bytes" * 100_000
_DIGEST = hashlib.sha256(_PAYLOAD).hexdigest()
_NAME = "XKNX-Editor-windows-installer-x64.exe"
_PAGE = "https://github.com/xknx/xknx-editor/releases/tag/v2.0.0"


def _release(
    version: str = "2.0.0", digest: str | None = _DIGEST, size: int = len(_PAYLOAD)
) -> dict[str, Any]:
    asset: dict[str, Any] = {
        "name": _NAME,
        "browser_download_url": f"https://example.org/{_NAME}",
        "size": size,
    }
    if digest is not None:
        asset["digest"] = f"sha256:{digest}"
    return {"tag_name": f"v{version}", "body": "- Better", "assets": [asset]}


class _Response(io.BytesIO):
    """An answer that ends where ``data`` ends, whatever length it announced."""

    def __init__(self, data: bytes, length: int | None = None) -> None:
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length": str(length)}


class _BrokenOff(_Response):
    def read(self, size: int | None = -1, /) -> bytes:
        if self.tell() > 0:
            raise ConnectionResetError("connection lost")
        return super().read(size)


class _Internet:
    """What GitHub answers; each address asked for is noted."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.releases: Callable[[], bytes] = lambda: json.dumps([_release()]).encode()
        self.installer: Callable[[], _Response] = lambda: _Response(
            _PAYLOAD, len(_PAYLOAD)
        )
        # Cleared to hold every answer back.
        self.answers = threading.Event()
        self.answers.set()

    def urlopen(self, request: Any, timeout: float) -> _Response:
        self.asked.append(request.full_url)
        assert self.answers.wait(20)
        if request.full_url == update_check._RELEASES_API:
            return _Response(self.releases())
        return self.installer()


@pytest.fixture(autouse=True)
def internet(monkeypatch: pytest.MonkeyPatch) -> _Internet:
    fake = _Internet()
    # The same module in update_check and self_update.
    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake.urlopen)
    return fake


@pytest.fixture(autouse=True)
def started(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, list[str], bytes]]:
    """The installers started, with their arguments and what the file held then."""
    calls: list[tuple[Path, list[str], bytes]] = []
    monkeypatch.setattr(
        self_update,
        "start_installer",
        lambda path, args: calls.append((path, args, path.read_bytes())),
    )
    return calls


@pytest.fixture(autouse=True)
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The pages opened in the browser."""
    calls: list[str] = []
    monkeypatch.setattr(updates, "open_url", calls.append)
    return calls


@pytest.fixture(autouse=True)
def standalone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: folder)
    monkeypatch.setattr(updates, "__version__", "1.0.0")
    monkeypatch.setattr(updates.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(web, "active_hub", None)
    host.set_current(HostOptions())
    yield
    host.set_current(HostOptions())


@pytest.fixture(autouse=True)
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The temporary folder of the downloads."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


class _App(KnxGuiApp):
    """The app with its own update check, background tasks and exit question. Every other part does
    nothing."""

    def __init__(self, clicks: Clicks, params: SimpleNamespace) -> None:
        self.clicks = clicks
        self.params = params
        self.log = LogService()
        self._log = Logger(self.log, "app")
        self._ui_executor = MainThreadExecutor()
        self._bg_thread = self._import_thread = None
        self._bg_followups.clear()
        self._progress_requested = self._progress_running = False
        self._about_requested = False
        self._update_scope = "user"
        self._update_info = None
        self._update_notes_selection = TextSelection("update_notes")
        self._update_prompt_requested = False
        self._update_thread = None
        self._update_manual = False
        self._update_check_state = None
        self._update_check_error = ""
        self._update_check_open_requested = False
        self._exit_requested = False
        self._progress_cancel = None
        self._connection_service = ConnectionService()
        self.queue = ProgramQueue(is_busy=lambda: True, start=lambda _item: None)
        self._operations = cast(Any, SimpleNamespace(program_queue=self.queue))
        self.project = SimpleNamespace(is_open=False, path=None)
        self._project_service = cast(Any, self.project)
        # A dialog of another part of the app, below the ones of the update.
        self.below: Callable[[], None] = lambda: None

    def __getattr__(self, name: str) -> Any:
        if name == "_bg_followups":
            part: Any = deque[Callable[[], None]]()
        else:
            part = MagicMock()
        setattr(self, name, part)
        return part

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            self._ui_executor.drain()
            self._poll_bg()
            self.below()
            self._render_progress_modal()
            self._render_about_modal()
            self._render_update_check_modal()
            self._render_update_modal()
            self.render_exit_modal()
            imgui.end_frame()

    def finish(self) -> None:
        """Draw frames until no check and no download is running and their results are shown."""
        for thread in (self._update_thread, self._bg_thread):
            if thread is not None:
                thread.join(20)
                assert not thread.is_alive()
        self.frames()

    def check(self) -> None:
        """Help > Check for Updates, until it has its answer."""
        self._start_update_check(manual=True)
        self.finish()

    def click(self, label: str) -> None:
        self.clicks.button = label
        self.frames(1)
        assert self.clicks.button is None, f"no button {label!r}"

    def install(self) -> None:
        self.check()
        self.click(S.UPDATE_INSTALL)
        self.finish()

    def wait_for_download(self) -> QueueItem:
        item = QueueItem(1, "1.1.1", "D1", DownloadScope.FULL)
        self.queue.enqueue(item)
        return item

    @property
    def dialogs(self) -> list[str]:
        """The open dialogs, the topmost last."""
        stack = imgui.get_current_context().open_popup_stack
        return [popup.window.name for popup in stack]

    @property
    def toasts(self) -> list[str]:
        """What the log makes the window tell about failures."""
        found = [
            log_toast(r.level, r.plugin, r.event, r.payload)
            for r in self.log.get_records()
        ]
        return [text for text in found if text is not None]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, internet: _Internet) -> Iterator[_App]:
    context = imgui.create_context()
    display = imgui.get_io()
    display.display_size = imgui.ImVec2(1000, 800)
    display.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    params = SimpleNamespace(
        app_shall_exit=False, fps_idling=SimpleNamespace(fps_idle=6.0, fps_max=60.0)
    )
    monkeypatch.setattr(main.hello_imgui, "get_runner_params", lambda: params)
    patch_app_global(monkeypatch, "bring_to_front", lambda: None)
    from editor_gui.app import instances

    made = _App(Clicks(monkeypatch, updates, instances), params)
    yield made
    internet.answers.set()
    for thread in (made._update_thread, made._bg_thread):
        if thread is not None:
            thread.join(20)
    imgui.destroy_context(context)


@pytest.fixture
def texts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The wrapped texts drawn."""
    drawn: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        drawn.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    return drawn


def _fail(error: Exception) -> Callable[[], bytes]:
    def answer() -> bytes:
        raise error

    return answer


# --- the check ---------------------------------------------------------------


@pytest.mark.parametrize("manual", [True, False])
def test_a_newer_version_is_offered(app: _App, texts: list[str], manual: bool) -> None:
    app._start_update_check(manual=manual)
    app.finish()
    assert app.dialogs == [S.UPDATE_TITLE]
    assert S.UPDATE_AVAILABLE.format(latest="2.0.0", current="1.0.0") in texts


@pytest.mark.parametrize("version", ["1.0.0", "0.9.0"])
def test_without_a_newer_version_only_the_menu_answers(
    app: _App, internet: _Internet, texts: list[str], version: str
) -> None:
    internet.releases = lambda: json.dumps([_release(version)]).encode()
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == [] and app.toasts == []
    app.check()
    assert app.dialogs == [S.MENU_CHECK_UPDATES]
    assert S.UPDATE_UP_TO_DATE.format(version="1.0.0") in texts
    app.click(S.BTN_OK)
    assert app.dialogs == []


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (_fail(OSError("no connection")), "no connection"),
        # An error without a text is no success.
        (_fail(TimeoutError()), "TimeoutError"),
        (lambda: b"<html>", None),
        (lambda: b'{"message": "rate limit"}', "unexpected answer from GitHub"),
    ],
    ids=["no connection", "no text", "no JSON", "no list"],
)
def test_a_failed_check_is_told_only_from_the_menu(
    app: _App,
    internet: _Internet,
    texts: list[str],
    answer: Callable[[], bytes],
    reason: str | None,
) -> None:
    internet.releases = answer
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == [] and app.toasts == []
    app.check()
    assert app.dialogs == [S.MENU_CHECK_UPDATES]
    assert app._update_check_error
    if reason is not None:
        assert app._update_check_error == reason
    assert S.UPDATE_CHECK_FAILED.format(error=app._update_check_error) in texts
    assert S.UPDATE_UP_TO_DATE.format(version="1.0.0") not in texts


def test_the_menu_also_answers_while_the_check_at_the_start_runs(
    app: _App, internet: _Internet, texts: list[str]
) -> None:
    internet.releases = lambda: b"[]"
    internet.answers.clear()
    app._start_update_check(manual=False)
    app._start_update_check(manual=True)
    app.frames()
    assert app.dialogs == [S.MENU_CHECK_UPDATES]
    assert texts == [] and app._update_check_state == "checking"
    internet.answers.set()
    app.finish()
    assert S.UPDATE_UP_TO_DATE.format(version="1.0.0") in texts
    assert len(internet.asked) == 1


def test_a_canceled_check_tells_no_failure(app: _App, internet: _Internet) -> None:
    internet.releases = _fail(OSError("no connection"))
    internet.answers.clear()
    app._start_update_check(manual=True)
    app.frames()
    app.click(S.BTN_CANCEL)
    internet.answers.set()
    app.finish()
    assert app.dialogs == [] and app.toasts == []


def test_a_skipped_version_is_offered_only_from_the_menu(
    app: _App, internet: _Internet
) -> None:
    app.check()
    app.click(S.UPDATE_SKIP)
    # Kept for the next start.
    assert settings.load_settings("app")["skipped_update_version"] == "2.0.0"
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == []
    app.check()
    assert app.dialogs == [S.UPDATE_TITLE]
    app.click(S.UPDATE_LATER)
    # The version after it is a new one.
    internet.releases = lambda: json.dumps([_release("2.0.1")]).encode()
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == [S.UPDATE_TITLE]


def test_later_asks_again_at_the_next_start(app: _App, started: list[Any]) -> None:
    app.check()
    app.click(S.UPDATE_LATER)
    app.finish()
    assert app.dialogs == [] and started == []
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == [S.UPDATE_TITLE]


def _stub_setup(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    """Without what ``setup`` changes for the whole process, by its name."""
    stubs = {
        name: MagicMock()
        for name in (
            "signing_key_store",
            "trace_key_store",
            "keep_long_lived",
            "set_tree_code",
            "repeat_index_cache",
        )
    }
    for name, stub in stubs.items():
        patch_app_global(monkeypatch, name, stub)
    for name in (
        "_register_editor",
        "_start_session",
        "_can_launch_file_dialog",
        "_apply_memory_use",
    ):
        monkeypatch.setattr(KnxGuiApp, name, MagicMock())
    return stubs


def test_exports_keep_what_they_computed_in_the_cache_folder(
    app: _App, internet: _Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    stubs = _stub_setup(monkeypatch)
    app.setup()
    app.finish()
    assert stubs["repeat_index_cache"].folder == repeat_index_dir()


def test_number_fields_take_the_decimal_separator_of_the_system(
    app: _App, internet: _Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_setup(monkeypatch)
    monkeypatch.setattr(locale, "localeconv", lambda: {"decimal_point": ","})
    app.setup()
    app.finish()
    assert imgui.get_platform_io().platform_locale_decimal_point == ord(",")


@pytest.mark.parametrize("enabled", [None, True, False])
def test_nothing_is_asked_at_the_start_when_the_check_is_off(
    app: _App,
    internet: _Internet,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool | None,
) -> None:
    _stub_setup(monkeypatch)
    if enabled is not None:
        app._set_update_check_enabled(not enabled)
        app._set_update_check_enabled(enabled)
        assert settings.load_settings("app")["update_check_enabled"] is enabled
    app.setup()
    app.finish()
    # On without a choice.
    assert len(internet.asked) == (0 if enabled is False else 1)


@pytest.mark.parametrize("scope", ["user", "machine", None])
def test_an_installation_removes_the_installer_of_an_earlier_update(
    app: _App, downloads: Path, monkeypatch: pytest.MonkeyPatch, scope: str | None
) -> None:
    _stub_setup(monkeypatch)
    app.install()
    (folder,) = downloads.iterdir()
    os.utime(folder, (0, 0))
    app._update_scope = scope
    app.setup()
    app.finish()
    # Only the Windows installation downloads installers.
    assert folder.exists() is (scope is None)


def test_the_offer_waits_for_an_open_dialog(app: _App) -> None:
    """The check at the start ends while the user types the password of the project."""
    closing = [False]

    def password() -> None:
        if imgui.get_frame_count() == 1:
            imgui.open_popup("Password")
        if imgui.begin_popup_modal("Password")[0]:
            if closing[0]:
                imgui.close_current_popup()
            imgui.end_popup()

    app.below = password
    app.frames()
    app._start_update_check(manual=False)
    app.finish()
    assert app.dialogs == ["Password"]
    closing[0] = True
    app.frames()
    assert app.dialogs == [S.UPDATE_TITLE]


def test_the_check_from_about_answers_on_top_of_it(app: _App) -> None:
    app._about_requested = True
    app.frames()
    app.click(S.MENU_CHECK_UPDATES)
    app.finish()
    assert app.dialogs == [S.ABOUT_TITLE, S.UPDATE_TITLE]


# --- downloading and installing -----------------------------------------------


@pytest.mark.parametrize("project", [None, "Home.xknx"])
def test_the_installer_runs_once_it_is_complete(
    app: _App,
    internet: _Internet,
    downloads: Path,
    started: list[tuple[Path, list[str], bytes]],
    project: str | None,
) -> None:
    app.check()
    assert len(internet.asked) == 1 and started == []
    internet.answers.clear()
    app.click(S.UPDATE_INSTALL)
    app.frames()
    assert app.dialogs == [S.PROGRESS_TITLE]
    assert started == [] and not app.params.app_shall_exit
    if project is not None:
        # Opened while the download runs, by an MCP client.
        app.project.is_open, app.project.path = True, Path(project)
    internet.answers.set()
    app.finish()
    ((path, args, data),) = started
    assert path.is_relative_to(downloads) and path.name == _NAME
    assert data == _PAYLOAD
    assert [a for a in args if a.startswith("/OPEN=")] == (
        [f"/OPEN={project}"] if project is not None else []
    )
    assert app.params.app_shall_exit
    assert path.exists()  # it is running
    assert app.toasts == []


def test_the_progress_is_shown(app: _App, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[float | None, str]] = []
    monkeypatch.setattr(
        app, "set_progress", lambda part, stage="": seen.append((part, stage))
    )
    app.install()
    parts = [part for part, _stage in seen if part is not None]
    assert len(parts) == len(seen) > 2
    assert parts == sorted(parts) and parts[0] < 0.5 and parts[-1] == 1.0
    assert seen[-1][1] == S.UPDATE_DOWNLOAD_PROGRESS.format(done=1, total=1)


_SHORT = _PAYLOAD[:-1]
_FAILURES: dict[str, tuple[dict[str, Any], Callable[[], _Response], str]] = {
    "broken off": ({}, lambda: _BrokenOff(_PAYLOAD, len(_PAYLOAD)), "connection lost"),
    "incomplete": ({}, lambda: _Response(_SHORT, len(_PAYLOAD)), "incomplete"),
    "incomplete, no length sent": ({}, lambda: _Response(_SHORT), "incomplete"),
    "another size": ({}, lambda: _Response(_SHORT, len(_SHORT)), "size"),
    "another content": (
        {},
        lambda: _Response(b"?" + _PAYLOAD[1:], len(_PAYLOAD)),
        "SHA-256",
    ),
}


@pytest.mark.parametrize(
    ("release", "answer", "reason"), _FAILURES.values(), ids=_FAILURES.keys()
)
def test_a_bad_download_is_not_installed_and_told(
    app: _App,
    internet: _Internet,
    downloads: Path,
    started: list[Any],
    release: dict[str, Any],
    answer: Callable[[], _Response],
    reason: str,
) -> None:
    internet.releases = lambda: json.dumps([_release(**release)]).encode()
    internet.installer = answer
    app.install()
    assert started == [] and not app.params.app_shall_exit
    assert list(downloads.iterdir()) == []
    (toast,) = app.toasts
    assert "update could not be downloaded" in toast and reason in toast
    assert app.dialogs == []
    # It can be tried again.
    internet.installer = lambda: _Response(_PAYLOAD, len(_PAYLOAD))
    app.install()
    assert len(started) == 1


def test_no_room_for_the_download_is_told(
    app: _App, monkeypatch: pytest.MonkeyPatch, started: list[Any]
) -> None:
    def full(prefix: str) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(tempfile, "mkdtemp", full)
    app.install()
    assert started == []
    (toast,) = app.toasts
    assert "disk full" in toast


def test_an_installer_that_does_not_start_keeps_the_app(
    app: _App, downloads: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_path: Path, _args: list[str]) -> None:
        raise OSError("blocked by policy")

    monkeypatch.setattr(self_update, "start_installer", refuse)
    app.install()
    assert not app.params.app_shall_exit
    assert list(downloads.iterdir()) == []
    (toast,) = app.toasts
    assert "could not start the installer" in toast and "blocked by policy" in toast


# --- bus operations, as with Exit ----------------------------------------------


@pytest.mark.parametrize("running", [True, False], ids=["running", "waiting"])
@pytest.mark.parametrize("install", [True, False], ids=["exit", "keep working"])
def test_bus_operations_are_asked_about_before_the_update(
    app: _App, downloads: Path, started: list[Any], running: bool, install: bool
) -> None:
    if running:
        assert app._connection_service.begin_operation("recover", "1.1.1")
    else:
        app.wait_for_download()
    app.install()
    (question,) = app.dialogs
    assert question.startswith(S.EXIT_PENDING_TITLE)
    assert started == [] and not app.params.app_shall_exit
    app.click(S.EXIT_ANYWAY if install else S.EXIT_KEEP_WORKING)
    app.frames()
    assert app.dialogs == []
    assert len(started) == install
    assert app.params.app_shall_exit is install
    assert (list(downloads.iterdir()) != []) is install
    if not install:
        # A later Exit is only an exit.
        app._exit()
        app.frames()
        app.click(S.EXIT_ANYWAY)
        assert app.params.app_shall_exit and started == []


def test_the_update_is_dropped_when_the_operations_end_before_the_answer(
    app: _App, downloads: Path, started: list[Any]
) -> None:
    item = app.wait_for_download()
    app.install()
    app.queue.cancel_item(item)
    app.frames()
    assert app.dialogs == []
    assert started == [] and not app.params.app_shall_exit
    assert list(downloads.iterdir()) == []
    (toast,) = app.toasts
    assert "update not installed" in toast


# --- what each system offers ----------------------------------------------------


@pytest.mark.parametrize(
    "way",
    ["no installation", "browser UI", "no installer for this system", "no digest"],
)
def test_where_the_app_cannot_update_itself_the_release_page_is_offered(
    app: _App,
    internet: _Internet,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    opened: list[str],
    started: list[Any],
    way: str,
) -> None:
    if way == "no installation":
        app._update_scope = None  # macOS, Linux, the portable ZIP
    elif way == "browser UI":
        monkeypatch.setattr(web, "active_hub", MagicMock(exit_request=""))
    elif way == "no digest":
        internet.releases = lambda: json.dumps([_release(digest=None)]).encode()
    else:
        monkeypatch.setattr(updates.platform, "machine", lambda: "ARM64")
    app.check()
    assert S.UPDATE_INSTALL_HINT not in texts
    app.click(S.UPDATE_DOWNLOAD)
    app.finish()
    assert opened == [_PAGE]
    assert started == [] and len(internet.asked) == 1
    assert not app.params.app_shall_exit


def test_home_assistant_only_tells(
    app: _App, texts: list[str], opened: list[str], started: list[Any]
) -> None:
    host.set_current(HostOptions(home_assistant=True))
    app.check()
    assert S.UPDATE_HOME_ASSISTANT_INTEGRATION in texts
    assert S.UPDATE_INSTALL_HINT not in texts
    app.click(S.BTN_CLOSE)
    assert opened == [] and started == []
    assert app._skipped_update_version() == "2.0.0"
