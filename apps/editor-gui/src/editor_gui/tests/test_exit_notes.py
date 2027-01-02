"""What fails while the editor ends (writing the project back to its network drive, the backup on
close) is told once at the next start."""

from __future__ import annotations

import multiprocessing
import os
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import draw_guard, web
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.backups.plugin import BackupsPlugin
from editor_gui.plugins.backups.strings import S as BACKUP_S
from editor_gui.strings import S
from editor_gui.tests._touch_app import Phone, Steps, run_app
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets import dialog
from xknxeditor.app import exit_notes, settings
from xknxeditor.app.exit_notes import ExitNote
from xknxeditor.app.plugins.backups.messages import S as BACKUP_M
from xknxeditor.app.plugins.backups.service import BackupJob
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import KIND_CLOSE, Backup
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.plugins.project.tests._damage import damaged_page

# pyright: reportPrivateUsage=false


class _App(KnxGuiApp):
    """An editor with the real project, backups and log; its other parts do nothing. The projects
    it opens at its start are recorded in ``opened``, what it shows in ``texts``."""

    def __init__(self, tmp_path: Path) -> None:
        self.log = LogService()
        catalog = CatalogService(tmp_path / "c.xknxcatalog")
        project = ProjectService(catalog)
        project.set_logger(Logger(self.log, "project"))
        cast(Any, project)._mirror_dir = lambda: _made(tmp_path / "copies")
        self.warnings: list[str] = []
        self._project_service = project
        self._catalog_service = catalog
        self._backups_plugin = BackupsPlugin(
            PluginAPI(
                api_version=API_VERSION,
                project=project,
                catalog=catalog,
                connection=ConnectionService(),
                log=self.log,
                warn=self.warnings.append,
            )
        )
        self._log = Logger(self.log, "app")
        self._fresh_untitled = None
        self._bg_thread = self._import_thread = None
        self.running_editors = []
        self.no_connect = True
        self.startup_file = self.startup_password_file = None
        self._exit_notes = []
        self._open_after_exit_notes = None
        self.opened: list[str] = []

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _save_layout_state(self) -> None:
        pass

    def _do_open_project(self, path: str, **_: Any) -> None:
        self.opened.append(path)

    def logged(self, event: str) -> list[dict[str, str]]:
        return [r.payload for r in self.log.get_records() if r.event == event]


def _made(folder: Path) -> Path:
    folder.mkdir(exist_ok=True)
    return folder


class _Screen:
    """The user in front of the next start: what the dialog says, and the button they click."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        self.click: int | None = None
        real = imgui.text_wrapped

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            real(text)

        monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
        patch_app_global(monkeypatch, "dialog_buttons", lambda *_labels: self.click)

    def frames(self, app: KnxGuiApp, count: int = 4) -> list[str]:
        """The texts of the last of ``count`` frames."""
        for _ in range(count):
            self.texts = []
            imgui.new_frame()
            app._render_exit_notes_modal()
            imgui.end_frame()
            imgui.render()
        return self.texts

    def confirm(self, app: KnxGuiApp) -> None:
        self.click = 0
        self.frames(app, 1)
        self.click = None


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Screen]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Screen(monkeypatch)
    imgui.destroy_context(ctx)


@pytest.fixture
def net(tmp_path: Path) -> Path:
    return _made(tmp_path / "net")


@pytest.fixture
def start(
    tmp_path: Path, net: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], _App]]:
    """Starts the editor. Its data folder is one of the test; what is below ``net`` lies on a
    network drive."""
    data = _made(tmp_path / "data")
    monkeypatch.setattr(settings, "config_dir", lambda: data)
    monkeypatch.setattr(project_file, "config_dir", lambda: data)
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: str(path).startswith(str(net)),
    )
    patch_app_global(monkeypatch, "others", list)
    apps: list[_App] = []

    def make() -> _App:
        apps.append(_App(tmp_path))
        return apps[-1]

    yield make
    for app in apps:
        app._project_service.close()
        app._backups_plugin.service.wait_idle(30)


def _edit(app: KnxGuiApp, address: str = "1/2/3") -> None:
    app._project_service.create_group_address(address=address, name="new")


def _back_up(app: KnxGuiApp, folder: Path) -> None:
    app._backups_plugin.service.set_settings(
        BackupSettings(folder=str(folder), on_close=True)
    )


def _unreachable(tmp_path: Path) -> Path:
    """A backup folder nothing can be written to."""
    (tmp_path / "file").write_text("no folder")
    return tmp_path / "file" / "backups"


def _exit_without_the_drive(app: _App, net: Path) -> Path:
    """Exit with an edited project while its network drive is away; returns its path."""
    home = net / "house.xknx"
    app._project_service.new(home)
    app._project_service.close()
    app._project_service.open(home)
    _edit(app)
    net.rename(net.with_name("unplugged"))
    app.shutdown()
    return home


# --- the project on a network drive -------------------------------------------------------


def test_a_failed_write_back_is_told_once_before_a_project_opens(
    start: Callable[[], _App], screen: _Screen, net: Path
) -> None:
    home = _exit_without_the_drive(start(), net)

    app = start()
    app.startup_file = str(home)
    app._start_session()
    (text,) = screen.frames(app)
    error = PROJECT_S.LOCAL_COPY_NOT_WRITTEN.format(home=home, error="").split("\n")
    assert text.startswith(error[0]) and text.endswith(error[1])
    assert f"{net} is not available" in text
    # It does not go away by itself.
    assert screen.frames(app, 100) == [text]
    assert app.opened == []

    screen.confirm(app)
    assert app.opened == [str(home)]
    assert screen.frames(app) == []
    later = start()
    later._start_session()
    assert screen.frames(later) == []


def test_a_damaged_local_copy_is_told_with_its_place(
    start: Callable[[], _App], screen: _Screen, net: Path
) -> None:
    app = start()
    project = app._project_service
    home = net / "house.xknx"
    project.new(home)
    _edit(app)
    copy = project.working_path
    assert copy is not None and copy != home
    damaged_page(copy)
    home.unlink(missing_ok=True)
    app.shutdown()
    assert not home.exists()

    later = start()
    later._start_session()
    assert screen.frames(later) == [
        PROJECT_S.LOCAL_COPY_DAMAGED_NOT_WRITTEN.format(home=home, path=copy)
    ]


def test_a_file_changed_elsewhere_is_told_too(
    start: Callable[[], _App], screen: _Screen, net: Path
) -> None:
    app = start()
    home = net / "house.xknx"
    app._project_service.new(home)
    app._project_service.close()
    app._project_service.open(home)
    _edit(app)
    home.write_bytes(home.read_bytes() + b"changed")
    app.shutdown()
    assert app._project_service.last_write_back == "conflict"
    following = start()
    following._start_session()
    assert screen.frames(following) == [PROJECT_S.LOCAL_COPY_CONFLICT.format(home=home)]


def test_nothing_is_told_once_the_project_was_written_back(
    start: Callable[[], _App], screen: _Screen, net: Path
) -> None:
    home = _exit_without_the_drive(start(), net)
    net.with_name("unplugged").rename(net)
    waiting = start()
    waiting._start_session()
    # Another editor, before the first one drew its dialog.
    other = start()
    other._project_service.open(home)
    other._project_service.close()
    assert other._project_service.last_write_back == "written"
    assert screen.frames(waiting) == []
    assert exit_notes.load() == []


def test_a_project_opened_meanwhile_stays_open(
    start: Callable[[], _App], screen: _Screen, net: Path, tmp_path: Path
) -> None:
    home = _exit_without_the_drive(start(), net)
    app = start()
    app.startup_file = str(home)
    app._start_session()
    screen.frames(app)
    # As an MCP client does.
    app._project_service.new(tmp_path / "other.xknx")
    screen.confirm(app)
    assert app.opened == []


def test_opening_another_project_tells_it_at_once_and_not_again(
    start: Callable[[], _App], net: Path, tmp_path: Path
) -> None:
    app = start()
    home = net / "house.xknx"
    app._project_service.new(home)
    app._project_service.close()
    app._project_service.open(home)
    _edit(app)
    net.rename(tmp_path / "unplugged")
    app._project_service.new(tmp_path / "other.xknx")
    assert [level for level, _text in app._project_service.take_notices()] == ["error"]
    app.shutdown()
    assert exit_notes.load() == []


# --- the backup on close --------------------------------------------------------------


def test_a_failed_backup_is_told_with_project_folder_and_reason(
    start: Callable[[], _App], screen: _Screen, tmp_path: Path
) -> None:
    app = start()
    path, folder = tmp_path / "home.xknx", _unreachable(tmp_path)
    _back_up(app, folder)
    app._project_service.new(path)
    app.shutdown()
    (logged,) = app.logged("backup failed")
    assert logged["project"] == str(path)
    assert logged["folder"] == str(folder)
    assert logged["error"]

    following = start()
    following._start_session()
    assert screen.frames(following) == [
        BACKUP_M.NOT_BACKED_UP.format(
            project=path, folder=folder, error=logged["error"]
        )
    ]


@pytest.mark.parametrize("changed", [True, False])
def test_nothing_is_told_once_the_project_was_backed_up(
    start: Callable[[], _App], tmp_path: Path, changed: bool
) -> None:
    path, good = tmp_path / "home.xknx", tmp_path / "backups"
    app = start()
    app._project_service.new(path)
    if not changed:
        # The newest backup in the good folder has the same state then.
        _back_up(app, good)
        app._project_service.close()
        app._backups_plugin.service.wait_idle(30)
        app._project_service.open(path)
    _back_up(app, _unreachable(tmp_path))
    app.shutdown()
    assert [note.kind for note in exit_notes.load()] == ["backup"]

    other = start()
    _back_up(other, good)
    other._project_service.open(path)
    other._project_service.close()
    assert other._backups_plugin.service.wait_idle(30)
    assert exit_notes.load() == []


def test_a_backup_that_does_not_end_is_told(
    start: Callable[[], _App], tmp_path: Path
) -> None:
    """The folder is on a drive that does not answer: the exit waits only so long."""
    app = start()
    plugin, go_on = app._backups_plugin, threading.Event()

    def hangs(_job: BackupJob) -> Backup | None:
        go_on.wait(60)
        return None

    path = tmp_path / "home.xknx"
    plugin.service._submit(BackupJob(KIND_CLOSE, path, tmp_path / "nas"), hangs)
    plugin.shutdown(0.05)
    go_on.set()
    (note,) = exit_notes.load()
    assert (note.kind, note.project) == ("backup", str(path))
    assert (note.error, note.folder) == (BACKUP_S.NOT_FINISHED, str(tmp_path / "nas"))


def test_a_failure_the_user_saw_is_not_told_again(
    start: Callable[[], _App], screen: _Screen, tmp_path: Path
) -> None:
    app = start()
    _back_up(app, _unreachable(tmp_path))
    app._project_service.new(tmp_path / "home.xknx")
    app._project_service.close()
    app._backups_plugin.service.wait_idle(30)
    imgui.new_frame()
    app._backups_plugin.render_window()
    imgui.end_frame()
    assert len(app.warnings) == 1
    # Not a second time, as a message of the log.
    assert all(payload["shown"] for payload in app.logged("backup failed"))
    app.shutdown()
    assert exit_notes.load() == []


def test_an_untitled_project_without_changes_is_not_missed(
    start: Callable[[], _App], tmp_path: Path
) -> None:
    app = start()
    _back_up(app, _unreachable(tmp_path))
    app._new_untitled_project()
    path = app._project_service.path
    app.shutdown()
    assert path is not None and not path.exists()
    assert exit_notes.load() == []


# --- the message ----------------------------------------------------------------------


def test_in_the_browser_ui_it_waits_for_a_browser(
    start: Callable[[], _App],
    screen: _Screen,
    net: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _exit_without_the_drive(start(), net)
    hub = SimpleNamespace(connected=False)
    monkeypatch.setattr(web, "active_hub", hub)
    app = start()
    app.startup_file = str(home)
    app._start_session()
    # The project does not wait: Home Assistant and MCP clients need it without a browser.
    assert app.opened == [str(home)]
    assert screen.frames(app, 20) == []
    assert len(exit_notes.load()) == 1
    hub.connected = True
    assert len(screen.frames(app)) == 1
    # Nor does the project open again.
    screen.confirm(app)
    assert app.opened == [str(home)]


def test_it_comes_back_after_another_dialog(
    start: Callable[[], _App], screen: _Screen, net: Path
) -> None:
    _exit_without_the_drive(start(), net)
    app = start()
    app._start_session()
    imgui.new_frame()
    imgui.open_popup("other")
    if imgui.begin_popup_modal("other")[0]:
        imgui.end_popup()
    app._render_exit_notes_modal()
    assert not imgui.is_popup_open(f"{S.EXIT_NOTES_TITLE}###exit-notes")
    imgui.end_frame()
    imgui.render()
    # The other dialog is not drawn any more, so imgui closes it.
    imgui.new_frame()
    imgui.internal.close_popup_to_level(0, False)
    imgui.end_frame()
    imgui.render()
    assert len(screen.frames(app)) == 1


def test_a_message_that_cannot_be_drawn_does_not_block_the_start(
    start: Callable[[], _App],
    screen: _Screen,
    net: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its button is never reached then: it closes, once, and the editor goes on."""
    monkeypatch.setattr(dialog, "_failures", {})
    monkeypatch.setattr(dialog, "_closed_by_error", set[str]())
    home = _exit_without_the_drive(start(), net)
    app = start()
    app.startup_file = str(home)
    app._start_session()

    def fails(_note: ExitNote) -> str:
        raise KeyError("boom")

    render = draw_guard.guarded("overlays", app._render_exit_notes_modal)
    shown: list[bool] = []
    with monkeypatch.context() as broken:
        broken.setattr(exit_notes, "text", fails)
        for _ in range(12):
            imgui.new_frame()
            render()
            imgui.end_frame()
            imgui.render()
            shown.append(bool(imgui.get_current_context().open_popup_stack))
    assert any(shown)
    assert not any(shown[6:])
    assert app.opened == [str(home)]
    # Nobody has read it: the next start tells it.
    later = start()
    later._start_session()
    assert len(screen.frames(later)) == 1


# --- the exit -------------------------------------------------------------------------


def test_a_note_that_cannot_be_stored_does_not_stop_the_exit(
    start: Callable[[], _App], net: Path, tmp_path: Path
) -> None:
    app = start()
    _back_up(app, _unreachable(tmp_path))
    # A file is where the folder of the notes would be.
    settings.settings_file("exit_notes").with_suffix("").write_text("")
    _exit_without_the_drive(app, net)
    assert not app._project_service.is_open
    assert exit_notes.load() == []
    events = {r.event for r in app.log.get_records() if "for the next start" in r.event}
    assert len(events) == 2


def test_the_notes_do_not_touch_the_drive(
    start: Callable[[], _App], net: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may not answer, and the exit would hang."""
    start()
    asked: list[str] = []
    for name in ("stat", "lstat", "open", "scandir", "listdir"):
        real = getattr(os, name)

        def record(
            path: Any = ".", *args: Any, _real: Any = real, **kwargs: Any
        ) -> Any:
            asked.append(str(path))
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, record)
    home = net / "house.xknx"
    assert exit_notes.add("not_written", home, "away")
    assert exit_notes.add("backup", home, "away", net / "backups")
    for note in exit_notes.load():
        exit_notes.seen(note)
    exit_notes.settled(home, backup=True)
    exit_notes.settled(home, backup=False)
    monkeypatch.undo()
    assert asked
    assert [path for path in asked if path.startswith(str(net))] == []


def test_a_data_folder_that_is_gone_does_not_stop_the_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone() -> Path:
        raise OSError("no space left")

    with monkeypatch.context() as patched:
        patched.setattr(settings, "config_dir", gone)
        assert not exit_notes.add("backup", tmp_path / "home.xknx", "away", tmp_path)
        exit_notes.settled(tmp_path / "home.xknx", backup=True)
        assert exit_notes.load() == []


# --- the whole editor -------------------------------------------------------------------


def _open_the_project(phone: Phone) -> Steps:
    yield 5
    phone.app._do_open_project(str(settings.config_dir() / "files" / "house.xknx"))
    yield from phone.until(
        lambda: phone.project.is_open and not phone.app._progress_running,
        "the project",
    )
    yield 5


def _exit_with_an_unreachable_backup_folder(phone: Phone) -> Steps:
    yield from _open_the_project(phone)
    file = settings.config_dir() / "files" / "house.xknx"
    phone.app._backups_plugin.service.set_settings(
        BackupSettings(folder=str(file / "backups"), on_close=True)
    )


def _read_the_message(phone: Phone) -> Steps:
    phone.app._backups_plugin.service.set_settings(BackupSettings())
    # Without the Welcome screen, which has a Close button too.
    yield from _open_the_project(phone)
    assert len(exit_notes.load()) == 1
    assert _popups() == []
    # The page of these tests is no connected browser so far.
    type(phone.hub).connected = property(lambda _hub: True)  # type: ignore[assignment,method-assign]
    title = f"{S.EXIT_NOTES_TITLE}###exit-notes"
    yield from phone.until(lambda: _popups() == [title], "the message")
    yield 10
    yield from phone.tap(S.BTN_CLOSE)
    yield from phone.until(lambda: _popups() == [], "the end of the message")


def _no_message(phone: Phone) -> Steps:
    type(phone.hub).connected = property(lambda _hub: True)  # type: ignore[assignment,method-assign]
    yield from _open_the_project(phone)
    assert _popups() == []


def _popups() -> list[str]:
    """The titles of the open dialogs."""
    stack = imgui.get_current_context().open_popup_stack
    return [popup.window.name for popup in stack if popup.window is not None]  # pyright: ignore[reportUnnecessaryComparison]


def test_the_next_start_of_the_real_editor_tells_it_once(tmp_path: Path) -> None:
    for script in (
        _exit_with_an_unreachable_backup_folder,
        _read_the_message,
        _no_message,
    ):
        # In a process of its own: the app leaves too much behind for another test.
        with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as process:
            process.submit(run_app, tmp_path, script).result()


# --- the stored notes ------------------------------------------------------------------


def test_the_newest_failure_of_a_project_is_kept(tmp_path: Path) -> None:
    project = tmp_path / "home.xknx"
    exit_notes.add("backup", project, "first", tmp_path)
    (shown,) = exit_notes.load()
    exit_notes.add("backup", project, "second", tmp_path)
    exit_notes.add("not_written", project, "away")
    # Read is the first one only.
    exit_notes.seen(shown)
    assert [note.error for note in exit_notes.load()] == ["second", "away"]
    exit_notes.settled(project, backup=True)
    assert [note.kind for note in exit_notes.load()] == ["not_written"]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"[]",
        b"\xff",
        b"{}",
        b'{"kind": "newer", "project": "p", "error": "", "folder": "", "at": ""}',
        b'{"kind": "backup", "project": "p", "error": 1, "folder": "", "at": ""}',
    ],
)
def test_a_damaged_note_is_left_out(tmp_path: Path, content: bytes) -> None:
    exit_notes.add("backup", tmp_path / "home.xknx", "away", tmp_path)
    folder = settings.settings_file("exit_notes/any").parent
    (folder / "damaged.json").write_bytes(content)
    assert [note.error for note in exit_notes.load()] == ["away"]


def test_a_note_without_a_time_is_shown_without_it() -> None:
    assert ExitNote("backup", "p", at="yesterday").when is None
