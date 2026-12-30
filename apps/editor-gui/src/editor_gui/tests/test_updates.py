"""Checking for an update and installing it, as the user does it in the window: only what the user
wants is installed, only once it is downloaded completely, and never by ending bus operations
without asking. Nothing here reaches the internet or starts a program."""

from __future__ import annotations

import hashlib
import io
import json
import locale
import os
import sys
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
from editor_gui import host, start_options, web
from editor_gui.app import updates
from editor_gui.classic import KnxGuiApp
from editor_gui.host import HostOptions
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.text_selection import TextSelection
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app import instances, self_update, settings, update_check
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
_MACOS_NAME = "XKNX-Editor-macos.zip"
_LINUX_NAME = "XKNX-Editor-x86_64.AppImage"
_PAGE = "https://github.com/xknx/xknx-editor/releases/tag/v2.0.0"


def _release(
    version: str = "2.0.0",
    digest: str | None = _DIGEST,
    size: int = len(_PAYLOAD),
    name: str = _NAME,
) -> dict[str, Any]:
    asset: dict[str, Any] = {
        "name": name,
        "browser_download_url": f"https://example.org/{name}",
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
    """The Windows installers started, with their arguments and what the file held then."""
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
        self._update_installation = self_update.Installation("windows", scope="user")
        self._update_other_editors = False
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
    from editor_gui.app import instances as gui_instances

    made = _App(Clicks(monkeypatch, updates, gui_instances), params)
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


@pytest.mark.parametrize(
    "installation",
    [
        self_update.Installation("windows", scope="user"),
        self_update.Installation("windows", scope="machine"),
        "macos",
        "linux",
        None,
    ],
)
def test_an_installation_removes_leftovers_of_an_earlier_update(
    app: _App,
    downloads: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    installation: self_update.Installation | str | None,
) -> None:
    _stub_setup(monkeypatch)
    app.install()
    (folder,) = downloads.iterdir()
    os.utime(folder, (0, 0))
    staging: Path | None = None
    if installation == "macos":
        apps_dir = tmp_path / "mac"
        apps_dir.mkdir()
        staging = apps_dir / ".xknx-update-old"
        staging.mkdir()
        os.utime(staging, (0, 0))
        app._update_installation = self_update.Installation(
            "macos", target=apps_dir / "XKNX-Editor.app"
        )
    elif installation == "linux":
        apps_dir = tmp_path / "lin"
        apps_dir.mkdir()
        staging = apps_dir / ".xknx-update-old"
        staging.write_bytes(b"old")
        os.utime(staging, (0, 0))
        app._update_installation = self_update.Installation(
            "linux", target=apps_dir / "XKNX-Editor-x86_64.AppImage"
        )
    else:
        app._update_installation = installation
    app.setup()
    app.finish()
    assert folder.exists() is (installation is None)
    if staging is not None:
        assert not staging.exists()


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


# --- downloading and installing (Windows) -------------------------------------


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


# --- macOS and Linux in-place updates -----------------------------------------


def _fake_instance() -> instances.Instance:
    return instances.Instance(99999, instances.DESKTOP, "", 12345, "tok", "", 1.0)


def test_macos_other_editors_running_offers_release_page_and_checks_once_on_open(
    app: _App,
    internet: _Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    opened: list[str],
) -> None:
    bundle = tmp_path / "XKNX-Editor.app"
    bundle.mkdir()
    app._update_installation = self_update.Installation("macos", target=bundle)
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()

    calls = 0

    def fake_others() -> list[instances.Instance]:
        nonlocal calls
        calls += 1
        return [_fake_instance()]

    monkeypatch.setattr(instances, "others", fake_others)

    app.check()
    # Render several extra frames: must not poll instances.others() every frame.
    app.frames(5)
    assert calls == 1
    assert S.UPDATE_INSTALL_HINT not in texts
    app.click(S.UPDATE_DOWNLOAD)
    app.finish()
    assert opened == [_PAGE]
    assert not app.params.app_shall_exit


def test_macos_rechecks_running_editors_right_before_swap_and_cleans_up(
    app: _App,
    internet: _Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = tmp_path / "XKNX-Editor.app"
    bundle.mkdir()
    app._update_installation = self_update.Installation("macos", target=bundle)
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()

    running: list[instances.Instance] = []
    monkeypatch.setattr(instances, "others", lambda: list(running))

    staging = tmp_path / ".xknx-update-staged"

    def fake_prepare(
        inst: self_update.Installation, downloaded: Path, version: str
    ) -> self_update.PreparedUpdate:
        staging.mkdir()
        staged_app = staging / "XKNX-Editor.app"
        staged_app.mkdir()
        downloaded.unlink()
        return self_update.PreparedUpdate(inst, staged=staged_app, cleanup_path=staging)

    monkeypatch.setattr(self_update, "prepare_update", fake_prepare)
    swaps: list[Any] = []
    monkeypatch.setattr(
        self_update, "start_swap_helper", lambda *a, **kw: swaps.append((a, kw))
    )

    # Hold at exit question, then another editor starts before the user confirms.
    app.wait_for_download()
    app.install()
    assert staging.exists()
    running.append(_fake_instance())
    app.click(S.EXIT_ANYWAY)
    app.frames()

    assert swaps == []
    assert not app.params.app_shall_exit
    assert not staging.exists()
    assert any("another XKNX Editor is running" in t for t in app.toasts)


def test_macos_prepare_failure_cleans_up_and_shows_toast(
    app: _App,
    internet: _Internet,
    downloads: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = tmp_path / "XKNX-Editor.app"
    bundle.mkdir()
    app._update_installation = self_update.Installation("macos", target=bundle)
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()
    monkeypatch.setattr(instances, "others", list)

    def bad_signature(
        _inst: self_update.Installation, _downloaded: Path, _version: str
    ) -> self_update.PreparedUpdate:
        raise ValueError("code signature check failed: invalid signature")

    monkeypatch.setattr(self_update, "prepare_update", bad_signature)
    app.install()
    assert not app.params.app_shall_exit
    assert list(downloads.iterdir()) == []
    (toast,) = app.toasts
    assert "update could not be prepared" in toast and "invalid signature" in toast


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
@pytest.mark.parametrize("install", [True, False], ids=["exit", "keep working"])
def test_linux_appimage_stages_and_respects_exit_question(
    app: _App,
    internet: _Internet,
    downloads: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    install: bool,
) -> None:
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    image = apps_dir / "XKNX-Editor-x86_64.AppImage"
    image.write_bytes(b"old")
    os.chmod(image, 0o755)

    app._update_installation = self_update.Installation("linux", target=image)
    monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
    internet.releases = lambda: json.dumps([_release(name=_LINUX_NAME)]).encode()

    swaps: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        self_update,
        "start_swap_helper",
        lambda mode, target, staged, cleanup, project, *, options=(): swaps.append(
            (mode, target, staged, cleanup, project, tuple(options))
        ),
    )

    app.project.is_open, app.project.path = True, Path("/tmp/Haus.xknx")
    app.wait_for_download()
    app.install()
    staged_files = list(apps_dir.glob(".xknx-update-*"))
    assert len(staged_files) == 1
    assert list(downloads.iterdir()) == []

    app.click(S.EXIT_ANYWAY if install else S.EXIT_KEEP_WORKING)
    app.frames()
    assert app.params.app_shall_exit is install
    if install:
        ((mode, target, staged, cleanup, project, options),) = swaps
        assert (mode, target, staged, cleanup, project, options) == (
            "linux",
            image,
            staged_files[0],
            staged_files[0],
            "/tmp/Haus.xknx",
            (),
        )
        assert staged_files[0].exists()
    else:
        assert swaps == []
        assert not staged_files[0].exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
@pytest.mark.parametrize("kind", ["macos", "linux"])
@pytest.mark.parametrize("no_writes", [False, True])
@pytest.mark.parametrize("no_conn", [False, True])
@pytest.mark.parametrize("project", [None, "/tmp/Haus.xknx"])
def test_restart_passes_no_bus_writes_and_no_connect_and_parses_cleanly(
    app: _App,
    internet: _Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    no_writes: bool,
    no_conn: bool,
    project: str | None,
) -> None:
    import subprocess

    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    if kind == "macos":
        target = apps_dir / "XKNX-Editor.app"
        (target / "Contents" / "MacOS").mkdir(parents=True)
        (target / "Contents" / "MacOS" / "XKNX-Editor").write_text("old", "utf-8")
        staging = apps_dir / ".xknx-update-opts"
        staged = staging / "new" / "XKNX-Editor.app"
        (staged / "Contents" / "MacOS").mkdir(parents=True)
        (staged / "Contents" / "MacOS" / "XKNX-Editor").write_text("new", "utf-8")
        app._update_installation = self_update.Installation("macos", target=target)
        monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
        internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()
        monkeypatch.setattr(instances, "others", list)
        monkeypatch.setattr(
            self_update,
            "prepare_update",
            lambda inst, downloaded, _ver: self_update.PreparedUpdate(
                inst, staged=staged, cleanup_path=staging
            ),
        )
    else:
        target = apps_dir / "XKNX-Editor-x86_64.AppImage"
        target.write_bytes(b"old")
        os.chmod(target, 0o755)
        app._update_installation = self_update.Installation("linux", target=target)
        monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
        internet.releases = lambda: json.dumps([_release(name=_LINUX_NAME)]).encode()

    app.no_connect = no_conn
    if no_writes:
        app.block_bus_writes_this_start()
    if project is not None:
        app.project.is_open, app.project.path = True, Path(project)

    record = tmp_path / "recorded.json"
    recorder = tmp_path / "record.py"
    recorder.write_text(
        f"import json, sys; from pathlib import Path; "
        f"Path({str(record)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    dummy = subprocess.Popen([sys.executable, "-c", "pass"])
    dummy.wait(timeout=10)
    real_helper = self_update.start_swap_helper
    helpers: list[subprocess.Popen[bytes]] = []

    def run_helper(
        mode: Any,
        tgt: Path,
        stg: Path,
        cln: Path,
        proj: str | None = None,
        *,
        options: Any = (),
    ) -> subprocess.Popen[bytes]:
        proc = real_helper(
            mode,
            tgt,
            stg,
            cln,
            proj,
            options=options,
            pid=dummy.pid,
            max_tries=20,
            start_command=[sys.executable, str(recorder)],
        )
        helpers.append(proc)
        return proc

    monkeypatch.setattr(self_update, "start_swap_helper", run_helper)
    app.install()
    assert app.params.app_shall_exit
    (helper,) = helpers
    assert helper.wait(timeout=10) == 0

    recorded: list[str] = json.loads(record.read_text("utf-8"))
    assert recorded[0] == str(target)
    if kind == "macos":
        passed = recorded[2:] if len(recorded) > 1 and recorded[1] == "--args" else []
        assert (len(recorded) > 1) is bool(no_writes or no_conn or project)
    else:
        passed = recorded[1:]

    # The restarted editor parses the exact argv produced by the helper without warnings.
    checked = start_options.check(["XKNX-Editor", *passed])
    assert checked.messages == [] and checked.left_out == []
    assert main.no_bus_writes(checked.argv) is no_writes
    assert main.no_connect(checked.argv) is no_conn
    assert main.startup_file(checked.argv) == (
        os.path.abspath(project) if project is not None else None
    )


def test_swap_helper_failing_to_start_cleans_up_staged_files(
    app: _App,
    internet: _Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    image = apps_dir / "XKNX-Editor-x86_64.AppImage"
    image.write_bytes(b"old")
    app._update_installation = self_update.Installation("linux", target=image)
    monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
    internet.releases = lambda: json.dumps([_release(name=_LINUX_NAME)]).encode()

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("cannot spawn sh")

    monkeypatch.setattr(self_update, "start_swap_helper", refuse)
    app.install()
    assert not app.params.app_shall_exit
    assert list(apps_dir.glob(".xknx-update-*")) == []
    (toast,) = app.toasts
    assert "could not start the update" in toast and "cannot spawn sh" in toast


# --- what each system offers ----------------------------------------------------


@pytest.mark.parametrize(
    "way",
    [
        "no installation",
        "browser UI",
        "browser UI on macOS",
        "browser UI on Linux",
        "no installer for this system",
        "macOS Intel",
        "Linux arm64",
        "no digest",
    ],
)
def test_where_the_app_cannot_update_itself_the_release_page_is_offered(
    app: _App,
    internet: _Internet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    texts: list[str],
    opened: list[str],
    started: list[Any],
    way: str,
) -> None:
    monkeypatch.setattr(instances, "others", list)
    if way == "no installation":
        app._update_installation = None  # portable ZIP, Linux tar.gz, source run
    elif way == "browser UI":
        monkeypatch.setattr(web, "active_hub", MagicMock(exit_request=""))
    elif way == "browser UI on macOS":
        app._update_installation = self_update.Installation(
            "macos", target=tmp_path / "X.app"
        )
        monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
        internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()
        monkeypatch.setattr(web, "active_hub", MagicMock(exit_request=""))
    elif way == "browser UI on Linux":
        app._update_installation = self_update.Installation(
            "linux", target=tmp_path / "X.AppImage"
        )
        monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
        internet.releases = lambda: json.dumps([_release(name=_LINUX_NAME)]).encode()
        monkeypatch.setattr(web, "active_hub", MagicMock(exit_request=""))
    elif way == "macOS Intel":
        app._update_installation = self_update.Installation(
            "macos", target=tmp_path / "X.app"
        )
        monkeypatch.setattr(updates.platform, "machine", lambda: "x86_64")
        internet.releases = lambda: json.dumps([_release(name=_MACOS_NAME)]).encode()
    elif way == "Linux arm64":
        app._update_installation = self_update.Installation(
            "linux", target=tmp_path / "X.AppImage"
        )
        monkeypatch.setattr(updates.platform, "machine", lambda: "aarch64")
        internet.releases = lambda: json.dumps([_release(name=_LINUX_NAME)]).encode()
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
