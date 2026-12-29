"""The Backups dialog and its dialogs, driven headless: a backup is created,
restored (asking for an older password), deleted, and offered for a project that could not be
opened; the settings are kept."""

from __future__ import annotations

import errno
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
from imgui_bundle import imgui
from sqlalchemy import event
from sqlalchemy.engine import Engine

from editor_gui import file_dialogs
from editor_gui.draw_guard import guarded
from editor_gui.plugins.backups.plugin import BackupsPlugin, when
from editor_gui.plugins.backups.strings import S
from editor_gui.plugins.backups.tests.screen import Screen
from editor_gui.plugins.logger import LogService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.strings import S as app_strings
from editor_gui.widgets import dialog
from xknxeditor.app import running_tasks
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups import settings as backup_settings
from xknxeditor.app.plugins.backups import store as store_mod
from xknxeditor.app.plugins.backups.messages import S as M
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_MANUAL,
    Backup,
    BackupInfo,
    project_folder,
    write_backup,
)
from xknxeditor.app.plugins.backups.tests.damage import damage, halve_page
from xknxeditor.app.plugins.backups.tests.secure_device import (
    PASSWORD,
    SERIAL_NUMBERS,
    add_device,
    give_key,
    scan_in_another_project,
)
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project import local_copy
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._damage import (
    damaged_page,
    damaged_text,
    undecodable_schema,
)
from xknxeditor.app.plugins.project.tests._no_access import HOW, no_access
from xknxeditor.app.settings_model import Setting

_needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)


@dataclass
class Env:
    plugin: BackupsPlugin
    project: ProjectService
    path: Path
    root: Path
    notes: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])
    opened: list[str] = field(default_factory=list[str])
    compared: list[tuple[str, str, str | None]] = field(
        default_factory=list[tuple[str, str, str | None]]
    )

    def frames(self, count: int = 4, key: imgui.Key | None = None) -> None:
        """Render ``count`` frames, ``key`` pressed in the third."""
        io = imgui.get_io()
        for frame in range(count):
            if key is not None and frame == 2:
                io.add_key_event(key, True)
            if key is not None and frame == 3:
                io.add_key_event(key, False)
            imgui.new_frame()
            self.plugin.render_window()
            imgui.end_frame()
            imgui.render()

    def backup(self, comment: str = "", kind: str = "manual") -> Backup:
        result = self.plugin.service.create(comment, kind).future.result(timeout=30)
        assert result is not None
        self.plugin.service.wait_idle(30)
        return result

    def name(self) -> str:
        info = self.project.get_project_metadata()
        assert info is not None
        return info.name

    def shown(self, popup: str) -> bool:
        """Whether the dialog ``popup`` is shown, after one more frame."""
        imgui.new_frame()
        self.plugin.render_window()
        shown = imgui.is_popup_open(popup)
        imgui.end_frame()
        imgui.render()
        return shown

    def list_shown(self) -> bool:
        """Whether the list of backups is shown, after one more frame."""
        imgui.new_frame()
        self.plugin.render_window()
        shown = self.plugin.list_shown
        imgui.end_frame()
        imgui.render()
        return shown


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    # Each test counts its frames from 0: a key press of an earlier test is not this one's.
    monkeypatch.setattr(dialog, "_enter_frame", [-1])
    monkeypatch.setattr(dialog, "_escape_frame", [-1])
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    log = LogService()
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    path = tmp_path / "home.xknx"
    holder: list[Env] = []
    api = PluginAPI(
        api_version=API_VERSION,
        project=project,
        catalog=catalog,
        connection=ConnectionService(),
        log=log,
        notify=lambda text: holder[0].notes.append(text),
        warn=lambda text: holder[0].warnings.append(text),
    )
    plugin = BackupsPlugin(
        api,
        open_project=lambda p: holder[0].opened.append(p),
        compare=lambda p, n, pw: holder[0].compared.append((p, n, pw)),
    )
    plugin.service.set_settings(BackupSettings(folder=str(tmp_path / "backups")))
    project.new(path, name="Home")
    holder.append(Env(plugin, project, path, tmp_path / "backups"))
    yield holder[0]
    if project.is_open:
        project.close()
    plugin.shutdown(30)
    imgui.destroy_context(ctx)


@pytest.fixture
def screen(env: Env, monkeypatch: pytest.MonkeyPatch) -> Screen:
    return Screen(monkeypatch, env.plugin.render_window, env.plugin)


@pytest.fixture
def folder_page(env: Env, monkeypatch: pytest.MonkeyPatch) -> Screen:
    """The Backup Folder setting, as its page of the Settings window draws it."""
    (setting,) = [s for s in env.plugin.settings() if s.key == "backup_folder"]
    assert setting.render is not None
    draw = setting.render

    def render() -> None:
        env.plugin.render_window()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(600, 200))
        imgui.begin("Settings")
        draw()
        imgui.end()

    # Ctrl+A selects everything, on a Mac too.
    imgui.get_io().config_mac_osx_behaviors = False
    return Screen(monkeypatch, render, env.plugin)


def _until(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_the_window_lists_the_backups(env: Env) -> None:
    env.plugin.show_window()
    env.frames()
    backup = env.backup("Before the new floor")
    env.frames()
    env.plugin.service.wait_idle(30)
    env.frames()
    assert [b.path for b in env.plugin.service.backups()] == [backup.path]
    # Only a backup made by hand is reported when it is done.
    assert env.notes == [S.CREATED.format(name=backup.path.name)]


def test_create_asks_for_a_comment(env: Env) -> None:
    env.plugin.ask_create()
    # The comment field has the keyboard focus once the dialog is shown.
    env.frames(3)
    env.frames(key=imgui.Key.enter)
    # Its progress shows in a dialog, which then tells it was made (no toast).
    assert env.shown("###backup_creating")
    env.plugin.service.wait_idle(30)
    env.frames()
    made = env.plugin.service.list_now()
    assert [b.info.kind for b in made] == ["manual"]
    assert env.notes == []
    assert env.shown("###backup_creating")
    env.frames(key=imgui.Key.escape)
    assert not env.shown("###backup_creating")


def test_a_failed_backup_asked_for_is_told_in_its_dialog(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    env.plugin.ask_create()
    env.frames(3)
    env.frames(key=imgui.Key.enter)
    env.plugin.service.wait_idle(30)
    env.frames()
    assert env.warnings == []
    job = env.plugin._creating  # pyright: ignore[reportPrivateUsage]
    assert job is not None
    assert str(job.future.exception()) == "damaged"


def test_a_failed_backup_is_reported(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    env.plugin.service.create()
    env.plugin.service.wait_idle(30)
    env.frames(1)
    assert env.warnings == [S.FAILED.format(error="damaged")]


def test_restore_after_confirming(env: Env) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    env.plugin._ask_restore(backup)  # pyright: ignore[reportPrivateUsage]
    env.frames(key=imgui.Key.enter)
    assert env.name() == "Home"
    assert len(env.notes) == 2


@pytest.mark.parametrize(
    ("devices", "told"),
    [
        ((), ""),
        (
            (7,),
            "\n1 device holds something other than this state and needs a download.",
        ),
        (
            (7, 9),
            "\n2 devices hold something other than this state and need a download.",
        ),
    ],
)
def test_a_restore_tells_how_many_devices_need_a_download(
    env: Env, monkeypatch: pytest.MonkeyPatch, devices: tuple[int, ...], told: str
) -> None:
    backup = env.backup()
    env.notes.clear()
    monkeypatch.setattr(env.plugin.service, "restore", lambda *_args, **_more: devices)
    env.plugin._restore(backup, None)  # pyright: ignore[reportPrivateUsage]
    restored = S.RESTORED.format(created=when(backup.info.created))
    assert env.notes == [restored + told]


def test_restore_asks_for_the_password_the_project_had(env: Env) -> None:
    env.project.set_project_password("old")
    backup = env.backup()
    env.project.set_project_password("new")
    env.plugin._ask_restore(backup)  # pyright: ignore[reportPrivateUsage]
    env.frames(key=imgui.Key.enter)
    assert env.project.project_password == "new"

    env.plugin._password = "old"  # pyright: ignore[reportPrivateUsage]
    env.frames(6, key=imgui.Key.enter)
    assert env.project.project_password == "old"


def test_delete_after_confirming(env: Env) -> None:
    backup = env.backup()
    env.plugin._target = backup  # pyright: ignore[reportPrivateUsage]
    env.plugin._request = "delete"  # pyright: ignore[reportPrivateUsage]
    env.frames(key=imgui.Key.enter)
    assert not backup.path.exists()


def test_compare_shows_project_diff(env: Env) -> None:
    env.project.set_project_password("secret")
    backup = env.backup()
    env.plugin.show_window()
    env.frames(2)
    assert env.list_shown()
    env.plugin._compare_with(backup)  # pyright: ignore[reportPrivateUsage]
    assert env.compared[0][0] == str(backup.path)
    assert env.compared[0][2] == "secret"
    # Project Diff shows in the Tools panel: the list (a dialog) closes for it.
    env.frames(1)
    assert not env.list_shown()


def test_the_list_is_a_dialog_closed_with_escape(env: Env) -> None:
    env.backup()
    env.plugin.show_window()
    env.frames(2)
    assert env.list_shown()
    env.frames(key=imgui.Key.escape)
    assert not env.list_shown()


def test_a_restore_asked_in_the_list_opens_on_top_of_it(env: Env) -> None:
    backup = env.backup("Before the new floor")
    env.project.set_project_name("Changed")
    env.plugin.show_window()
    env.frames(2)
    env.plugin._ask_restore(backup)  # pyright: ignore[reportPrivateUsage]
    env.frames(key=imgui.Key.enter)
    assert env.name() == "Home"
    # The list stays, now with the state before the restore kept too.
    env.plugin.service.wait_idle(30)
    assert env.list_shown()
    kinds = sorted(b.info.kind for b in env.plugin.service.list_now())
    assert kinds == ["manual", "restore"]


def _set(setting: Setting, value: object) -> None:
    assert setting.set is not None
    setting.set(value)


def _get(setting: Setting) -> object:
    assert setting.get is not None
    return setting.get()


def test_the_settings_are_a_page_of_the_settings_window(env: Env) -> None:
    # File > Backups > Settings… opens the Backups page of the Settings window.
    opened: list[str] = []
    env.plugin.open_settings = opened.append
    env.plugin.ask_settings()
    assert opened == ["backups"]


def test_a_setting_changed_on_its_page_is_kept_at_once(env: Env) -> None:
    settings = {s.key: s for s in env.plugin.settings()}
    _set(settings["backup_on_close"], True)
    _set(settings["backup_expire_days"], 30)
    assert env.plugin.service.settings.on_close
    assert env.plugin.service.settings.expire_days == 30
    assert _get(settings["backup_on_close"]) is True
    # A number follows its own setting: off while expiry is off.
    _set(settings["backup_expire"], False)
    assert settings["backup_expire_days"].read_only()
    assert settings["backup_keep_newest"].read_only()
    # The folder: "" is the default one.
    _set(settings["backup_folder"], str(env.path.parent / "elsewhere"))
    assert env.plugin.service.settings.root == env.path.parent / "elsewhere"
    _set(settings["backup_folder"], "")
    assert env.plugin.service.settings.folder == ""


def _offered(env: Env, path: Path, closed: Path | None = None) -> str:
    """What the dialog says about the project file ``path`` that could not be opened."""
    env.plugin.offer_restore(str(path), closed)
    _until(lambda: env.plugin._request == "damaged")  # pyright: ignore[reportPrivateUsage]
    damaged = env.plugin._damaged  # pyright: ignore[reportPrivateUsage]
    assert damaged is not None
    assert damaged[0] == path.with_suffix(".xknx")
    return damaged[1]


def test_a_project_that_cannot_be_opened_is_restored(env: Env) -> None:
    backup = env.backup()
    env.project.close()
    env.path.write_bytes(b"damaged")
    assert _offered(env, env.path).split("\n\n") == [
        S.DAMAGED_TEXT.format(name="home.xknx"),
        S.DAMAGED_OFFER.format(created=when(backup.info.created)),
    ]
    env.frames(key=imgui.Key.enter)
    assert env.opened == [str(env.path)]
    assert len(env.notes) == 2
    kept = [p for p in env.path.parent.glob("home (damaged *).xknx")]
    assert len(kept) == 1


def test_a_damaged_project_opened_without_its_suffix_is_restored(env: Env) -> None:
    env.backup()
    env.project.close()
    env.path.write_bytes(b"damaged")
    text = _offered(env, env.path.with_suffix(""))
    assert text.startswith(S.DAMAGED_TEXT.format(name="home.xknx"))
    env.frames(key=imgui.Key.enter)
    assert env.opened == [str(env.path)]


def test_a_missing_project_file_is_restored(env: Env) -> None:
    env.backup()
    env.project.close()
    env.path.unlink()
    assert _offered(env, env.path).startswith(M.MISSING_TEXT.format(name="home.xknx"))
    env.frames(key=imgui.Key.enter)
    assert env.opened == [str(env.path)]
    assert env.path.is_file()


@pytest.mark.parametrize("state", ["damaged", "undecodable", "missing", "intact"])
def test_a_project_without_a_backup_is_told_in_a_dialog(env: Env, state: str) -> None:
    env.project.close()
    if state == "damaged":
        env.path.write_bytes(b"damaged")
    elif state == "undecodable":
        undecodable_schema(env.path)
    elif state == "missing":
        env.path.unlink()
    reason = {
        "damaged": S.DAMAGED_TEXT,
        "undecodable": S.DAMAGED_TEXT,
        "missing": M.MISSING_TEXT,
        "intact": S.NOT_OPENED_TEXT,
    }[state]
    assert _offered(env, env.path).split("\n\n") == [
        reason.format(name="home.xknx"),
        S.NO_BACKUP_OF_FILE,
    ]
    popup = f"{S.DAMAGED_TITLE}###backup_damaged"
    assert env.shown(popup)
    env.frames(key=imgui.Key.escape)
    assert not env.shown(popup)
    assert env.opened == []
    assert env.notes == env.warnings == []


@pytest.mark.parametrize("how", HOW)
def test_no_backup_is_offered_for_a_file_that_cannot_be_accessed(
    env: Env, how: str
) -> None:
    home = env.path.with_name("share") / "home.xknx"
    home.parent.mkdir()
    env.project.new(home)
    env.backup()
    env.project.close()
    with no_access(home.parent, how):
        # Neither that it no longer exists nor that it has no backup.
        assert _offered(env, home) == S.INACCESSIBLE_TEXT.format(name="home.xknx")
    popup = f"{S.DAMAGED_TITLE}###backup_damaged"
    assert env.shown(popup)
    env.frames(key=imgui.Key.escape)
    assert not env.shown(popup)
    assert env.opened == env.warnings == []


@pytest.mark.parametrize("on_drive", [True, False])
@pytest.mark.parametrize(
    ("damage", "reason"),
    [(damaged_page, "Its local copy is damaged"), (damaged_text, "in the log")],
)
def test_the_dialog_tells_that_the_local_copy_could_not_be_opened(
    env: Env,
    monkeypatch: pytest.MonkeyPatch,
    damage: Callable[[Path], None],
    reason: str,
    on_drive: bool,
) -> None:
    copies = env.path.with_name("copies")
    copies.mkdir()
    env.project.close()
    monkeypatch.setattr(env.project, "_mirror_dir", lambda: copies)
    monkeypatch.setattr(env.project, "_needs_mirror", lambda path: path == env.path)
    env.project.open(env.path)
    copy = env.project.working_path
    assert copy is not None
    assert copy != env.path
    env.project.close()
    damage(copy)
    if not on_drive:
        env.path.unlink()
    assert reason in _offered(env, env.path)


def test_a_file_on_a_drive_that_never_came_here_is_not_called_damaged(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    # SQLite must not read it on the drive, where it may hang.
    env.project.close()
    env.path.write_bytes(b"damaged")
    monkeypatch.setattr(env.project, "_needs_mirror", lambda path: path == env.path)
    assert _offered(env, env.path).startswith(
        S.NOT_OPENED_TEXT.format(name="home.xknx")
    )


def test_the_dialog_names_the_project_closed_for_it(env: Env) -> None:
    other = env.path.with_name("other.xknx")
    text = _offered(env, other, env.path)
    assert text.split("\n\n")[-1] == S.PROJECT_CLOSED.format(name="home.xknx")


def test_a_backup_made_by_hand_is_not_pinned(env: Env) -> None:
    manual = env.backup()
    pin = env.plugin._actions(manual)[2]  # pyright: ignore[reportPrivateUsage]
    assert pin[0] == S.BTN_PIN
    assert pin[3] == S.PIN_NOT_NEEDED
    automatic = env.plugin.service.create(kind="interval").future.result(timeout=30)
    assert automatic is not None
    assert env.plugin._actions(automatic)[2][3] == ""  # pyright: ignore[reportPrivateUsage]


# --- the actions of the window, clicked as a user does ---------------------------------------


def _files(folder: Path) -> dict[str, bytes]:
    """Every file below ``folder`` with its content."""
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file()
    }


def _damage(backup: Backup) -> None:
    """Change bytes of the project in ``backup``: it stays in the list, but its project cannot be
    read any more."""
    data = bytearray(backup.path.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 16] = bytes(b ^ 0xFF for b in data[middle : middle + 16])
    backup.path.write_bytes(data)


def _disk_full(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


@contextmanager
def _write_protected(folder: Path) -> Generator[None]:
    folder.chmod(0o555)
    try:
        yield
    finally:
        folder.chmod(0o755)


class _FileDialog:
    """The system's file dialog: ``answer`` is what the user chose ("": canceled), None while it
    is still shown."""

    def __init__(self) -> None:
        self.answer: str | None = None
        self.suggested = ""

    def show(self, _title: str, suggested: str, *_filters: list[str]) -> _FileDialog:
        self.answer, self.suggested = None, suggested
        return self

    def ready(self, timeout: int = 0) -> bool:
        return self.answer is not None

    def result(self) -> str:
        assert self.answer is not None
        return self.answer


@pytest.fixture
def save(monkeypatch: pytest.MonkeyPatch) -> _FileDialog:
    shown = _FileDialog()
    monkeypatch.setattr(file_dialogs, "save_file", shown.show)
    return shown


@pytest.fixture
def choose_folder(monkeypatch: pytest.MonkeyPatch) -> _FileDialog:
    shown = _FileDialog()
    monkeypatch.setattr(file_dialogs, "select_folder", shown.show)
    return shown


def _project_name(path: Path) -> str:
    with closing(sqlite3.connect(path)) as db:
        return str(db.execute("SELECT name FROM projects").fetchone()[0])


def _starts(text: str) -> str:
    """The part of a message before its error."""
    return text.format(error="")


def test_restore_chosen_in_the_list(env: Env, screen: Screen) -> None:
    older = env.backup("older")
    env.project.set_project_name("Second")
    env.backup("newer")
    env.project.set_project_name("Third")
    screen.choose(older)
    screen.click(S.BTN_RESTORE)
    assert S.RESTORE_TEXT.format(created=when(older.info.created)) in screen.texts
    assert S.COMMENT_LINE.format(comment="older") in screen.texts
    assert env.name() == "Third"
    screen.click(S.BTN_RESTORE_OK)
    # The backup chosen, not the newest one.
    assert env.name() == "Home"
    assert env.notes[-1] == S.RESTORED.format(created=when(older.info.created))
    assert env.warnings == []


def test_a_double_click_asks_to_restore(env: Env, screen: Screen) -> None:
    backup = env.backup("this one")
    env.project.set_project_name("Changed")
    screen.open_list()
    screen.double_click(screen.row(backup))
    assert S.COMMENT_LINE.format(comment="this one") in screen.texts
    assert env.name() == "Changed"
    screen.click(S.BTN_RESTORE_OK)
    assert env.name() == "Home"


# --- the project file a backup was made from --------------------------------------------------


def _made_from(env: Env, source: str, age: int = 1) -> Backup:
    """A backup of the open project, made from the file ``source`` ``age`` hours ago."""
    meta = env.plugin.service.meta()
    assert meta is not None
    info = BackupInfo(
        project_guid=meta.guid,
        project_name="Home",
        created=datetime(2026, 10, 27, 12, tzinfo=UTC) - timedelta(hours=age),
        kind=KIND_MANUAL,
        source=source,
    )
    return write_backup(env.path, project_folder(env.root, meta.guid, "Home"), info)


def test_the_list_names_the_file_of_each_backup(env: Env, screen: Screen) -> None:
    env.backup()
    _made_from(env, r"C:\Users\anna\House new wing.xknx")
    _made_from(env, "", age=2)
    screen.open_list()
    # Another file is told in words, not by the color alone.
    assert [t for t in screen.texts if ".xknx" in t or t == S.FILE_UNKNOWN] == [
        "home.xknx",
        f"House new wing.xknx\n{S.ANOTHER_FILE}",
        S.FILE_UNKNOWN,
    ]


def test_the_row_of_another_file_is_as_high_as_its_two_lines(
    env: Env, screen: Screen
) -> None:
    own, other = env.backup(), _made_from(env, "/srv/old/House.xknx")
    screen.open_list()
    heights = [
        y1 - y0 for _, y0, _, y1 in (screen.rects[screen.row(b)] for b in (own, other))
    ]
    assert heights[1] - heights[0] == imgui.get_text_line_height()


def test_files_of_the_same_name_are_told_apart_in_the_list(
    env: Env, screen: Screen
) -> None:
    env.backup()
    _made_from(env, "/srv/old/home.xknx")
    screen.open_list()
    assert f"{env.path.parent.name}{os.sep}home.xknx" in screen.texts
    assert f"old/home.xknx\n{S.ANOTHER_FILE}" in screen.texts


def test_the_only_backup_of_another_file_is_told_from_the_open_one(
    env: Env, screen: Screen
) -> None:
    _made_from(env, "/srv/old/home.xknx")
    screen.open_list()
    assert f"old/home.xknx\n{S.ANOTHER_FILE}" in screen.texts


def test_the_chosen_backup_shows_the_whole_path(env: Env, screen: Screen) -> None:
    long = "/srv/" + "/".join(["a folder with a long name"] * 12) + "/House.xknx"
    other, unknown = _made_from(env, long), _made_from(env, "", age=2)
    screen.open_list()
    assert not any(long in text for text in screen.texts)
    before = screen.rects[S.BTN_CREATE], screen.rects[screen.row(unknown)]
    screen.click(screen.row(other))
    assert S.MADE_FROM.format(path=long) in screen.texts
    chosen = screen.rects[S.BTN_RESTORE]
    screen.click(screen.row(unknown))
    assert S.MADE_FROM_UNKNOWN in screen.texts
    assert not any(long in text for text in screen.texts)
    # Nothing else moves, so a double click hits the same row twice.
    assert (screen.rects[S.BTN_CREATE], screen.rects[screen.row(unknown)]) == before
    assert screen.rects[S.BTN_RESTORE][1] <= chosen[1]


def test_the_table_keeps_its_height_when_a_backup_is_chosen(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    heights: list[float] = []
    real = BackupsPlugin._render_table  # pyright: ignore[reportPrivateUsage]

    def table(self: BackupsPlugin, backups: list[Backup], height: float) -> None:
        heights.append(height)
        real(self, backups, height)

    monkeypatch.setattr(BackupsPlugin, "_render_table", table)
    other = _made_from(env, "/srv/" + "/".join(["a long name"] * 25) + "/House.xknx")
    unknown = _made_from(env, "", age=2)
    screen.open_list()
    for backup in (other, unknown):
        screen.click(screen.row(backup))
    assert len(set(heights[-60:])) == 1
    # The line about the longest path has its room above the buttons and does not push them out.
    screen.click(screen.row(other))
    assert screen.rects[S.BTN_DELETE][3] < screen.rects[app_strings.BTN_CLOSE][1]


def _question(screen: Screen) -> str:
    """The question about the restore, without what the list behind it shows."""
    texts = screen.texts
    first = next(i for i, t in enumerate(texts) if t.startswith(_RESTORE_START))
    return "\n".join(texts[first:])


_RESTORE_START = S.RESTORE_TEXT.split("{")[0]


def test_the_question_names_the_open_file_without_a_hint(
    env: Env, screen: Screen
) -> None:
    screen.choose(env.backup())
    screen.click(S.BTN_RESTORE)
    assert _question(screen).endswith(S.MADE_FROM.format(path=env.path))


def test_the_question_says_that_the_backup_is_of_another_file(
    env: Env, screen: Screen
) -> None:
    source = "/srv/old/home.xknx"
    backup = _made_from(env, source)
    env.project.set_project_name("Changed")
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    assert _question(screen).endswith(
        S.RESTORE_OTHER_FILE.format(
            backup_path=source,
            open_path=env.path,
            backup="old/home.xknx",
            open=f"{env.path.parent.name}{os.sep}home.xknx",
        )
    )
    # It is a hint only: the backup is restored all the same.
    screen.click(S.BTN_RESTORE_OK)
    assert env.name() == "Home"
    assert env.warnings == []


def test_a_backup_that_names_no_file_is_no_reason_to_warn(
    env: Env, screen: Screen
) -> None:
    screen.choose(_made_from(env, ""))
    screen.click(S.BTN_RESTORE)
    assert _question(screen).endswith(S.MADE_FROM_UNKNOWN)


def test_a_project_on_a_network_drive_is_compared_by_its_own_path(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copies, net = tmp_path / "copies", tmp_path / "net"
    copies.mkdir()
    net.mkdir()
    monkeypatch.setattr(env.project, "_mirror_dir", lambda: copies)
    monkeypatch.setattr(
        env.project, "_needs_mirror", lambda path: Path(path).parent == net
    )
    env.project.close()
    env.project.new(net / "home.xknx", name="Home")
    working = env.project.working_path
    assert working is not None
    assert working.parent == copies
    service = env.plugin.service
    assert service.of_open_file(env.backup()) is True
    assert service.of_open_file(_made_from(env, str(net / "home.xknx"))) is True
    assert service.of_open_file(_made_from(env, str(working))) is False


def test_the_list_and_the_question_on_a_phone(env: Env, screen: Screen) -> None:
    imgui.get_io().display_size = imgui.ImVec2(375, 700)
    backup = _made_from(env, "/srv/old/House new wing.xknx")
    cells: dict[str, tuple[float, float]] = {}
    real = imgui.text_colored

    def text_colored(color: imgui.ImVec4, text: str) -> None:
        real(color, text)
        cells[text] = imgui.get_item_rect_min().x, imgui.get_item_rect_max().x

    imgui.text_colored = text_colored
    try:
        screen.choose(backup)
    finally:
        imgui.text_colored = real
    # The file is next to the time: both are read without scrolling sideways.
    left, right = cells[f"House new wing.xknx\n{S.ANOTHER_FILE}"]
    assert 0 < left < right < 375
    screen.click(S.BTN_RESTORE)
    for button in (S.BTN_RESTORE_OK, S.BTN_CANCEL):
        x0, y0, x1, y1 = screen.rects[button]
        assert 0 < x0 < x1 < 375
        assert 0 < y0 < y1 < 700


def test_restore_canceled(env: Env, screen: Screen) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_CANCEL)
    assert S.BTN_RESTORE_OK not in screen.rects
    assert env.name() == "Changed"
    assert _files(env.root) == before


def test_restore_of_a_damaged_backup_changes_nothing(env: Env, screen: Screen) -> None:
    env.backup("intact")
    backup = env.backup("damaged")
    _damage(backup)
    env.project.set_project_name("Changed")
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    (warning,) = env.warnings
    assert warning.startswith(_starts(S.RESTORE_FAILED))
    assert env.name() == "Changed"
    assert _files(env.root) == before


def test_no_restore_when_the_state_before_cannot_be_kept(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    before = _files(env.root)
    real = store_mod.write_backup

    def full(*args: Any) -> Backup:
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", _disk_full)
            return real(*args)

    monkeypatch.setattr(service_mod, "write_backup", full)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    (warning,) = env.warnings
    assert "No space left on device" in warning
    assert env.name() == "Changed"
    assert _files(env.root) == before


def _damaged(env: Env, password: str | None = None) -> bytes:
    """Damage a page of the project, which opens all the same."""
    env.project.close()
    content = damage(env.path, "function_group_addresses")
    env.project.open(env.path, password)
    return content


def test_a_damaged_project_is_told_from_the_backup(env: Env, screen: Screen) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    damaged = _damaged(env)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    question = S.OPEN_DAMAGED_TEXT.format(
        name="home.xknx", created=when(backup.info.created)
    )
    assert question in screen.texts
    assert S.KEYS_MISSING_TEXT not in screen.texts
    assert S.KEYS_UNREADABLE not in screen.texts
    screen.click(S.BTN_CANCEL)
    assert S.BTN_RESTORE_ANYWAY not in screen.rects
    assert env.name() == "Changed"
    assert env.path.read_bytes() == damaged

    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.name() == "Home"
    (kept,) = env.path.parent.glob("home (damaged *.xknx")
    assert kept.read_bytes() == damaged
    # Shown until it is confirmed.
    (told,) = [t for t in screen.texts if kept.name in t]
    assert told.split("\n\n") == [
        S.RESTORED.format(created=when(backup.info.created)),
        S.DAMAGED_KEPT.format(name=kept.name),
        S.DOWNLOADS_NOT_KNOWN,
    ]
    assert env.warnings == []
    assert not any(S.DAMAGED_KEPT.format(name=kept.name) in note for note in env.notes)


def test_the_keys_only_the_damaged_project_has(env: Env, screen: Screen) -> None:
    backup = env.backup()
    key = give_key(env.project, env.path)
    _damaged(env, PASSWORD)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    (device,) = env.project.unloaded_devices
    shown = "\n".join(screen.texts)
    assert S.KEYS_MISSING_TEXT in screen.texts
    assert S.KEYS_NEEDED in screen.texts
    assert S.MISSING_ONLY_IN_DAMAGED in screen.texts
    # No backup is kept that could give them back.
    assert S.MISSING_KEPT not in screen.texts
    assert f"{device.individual_address} Sensor" in shown
    assert key not in shown
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.project.unloaded_devices == []


def test_the_keys_in_the_damaged_project_cannot_be_read(
    env: Env, screen: Screen
) -> None:
    backup = env.backup()
    give_key(env.project, env.path)
    screen.choose(backup)
    damage(env.path, "devices")
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    assert S.KEYS_UNREADABLE in screen.texts
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.project.unloaded_devices == []
    assert env.warnings == []


def test_the_keys_in_the_damaged_project_can_be_read_in_part(
    env: Env, screen: Screen
) -> None:
    backup = env.backup()
    give_key(env.project, env.path, "First")
    add_device(env.project, env.path, *(f"Plain {i}" for i in range(60)))
    give_key(env.project, env.path, "Last")
    screen.choose(backup)
    halve_page(env.path, "devices", "First")
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    assert S.KEYS_UNREADABLE in screen.texts
    assert S.KEYS_MISSING_TEXT in screen.texts
    assert any(text.endswith(" Last") for text in screen.texts)
    # One yes is enough.
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert S.BTN_RESTORE_ANYWAY not in screen.rects
    assert env.project.unloaded_devices == []
    assert env.warnings == []


def test_a_restore_over_a_damaged_project_that_fails(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    damaged = _damaged(env)
    monkeypatch.setattr(local_copy.shutil, "copyfile", _disk_full)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    screen.click(S.BTN_RESTORE_ANYWAY)
    (warning,) = env.warnings
    assert "No space left on device" in warning
    assert env.name() == "Changed"
    assert env.path.read_bytes() == damaged


def test_the_project_stays_open_when_the_restored_one_cannot_be_written(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.project.set_project_password("secret")
    backup = env.backup()
    env.project.set_project_name("Changed")
    monkeypatch.setattr(local_copy.shutil, "copyfile", _disk_full)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    (warning,) = env.warnings
    assert "No space left on device" in warning
    assert env.project.path == env.path
    assert env.name() == "Changed"
    assert env.project.project_password == "secret"
    # The state before was kept all the same.
    kinds = [b.info.kind for b in env.plugin.service.list_now()]
    assert kinds == ["restore", "manual"]


def test_a_wrong_password_for_a_backup_is_told_and_asked_again(
    env: Env, screen: Screen
) -> None:
    env.project.set_project_password("old")
    backup = env.backup()
    env.project.set_project_password("new")
    env.project.set_project_name("Changed")
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    assert S.RESTORE_PASSWORD in screen.texts
    assert S.WRONG_PASSWORD not in screen.texts
    # Nothing to try without a password.
    screen.click(S.BTN_RESTORE_OK)
    assert "##backup_password" in screen.rects

    screen.click("##backup_password")
    screen.type("wrong")
    screen.click(S.BTN_RESTORE_OK)
    assert S.WRONG_PASSWORD in screen.texts
    assert env.name() == "Changed"
    assert env.project.project_password == "new"
    assert _files(env.root) == before

    # The field is empty again: only what is typed now counts.
    screen.type("old")
    screen.click(S.BTN_RESTORE_OK)
    assert env.name() == "Home"
    assert env.project.project_password == "old"


def test_a_restore_that_leaves_a_key_behind_names_the_devices(
    env: Env, screen: Screen
) -> None:
    backup = env.backup()
    keys = [give_key(env.project, env.path, name) for name in ("Sensor", "Blinds")]
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    assert S.KEYS_MISSING_TEXT in screen.texts
    assert S.KEYS_NEEDED in screen.texts
    assert S.MISSING_KEPT in screen.texts
    assert S.CERTIFICATES_MISSING_TEXT not in screen.texts
    assert S.CERTIFICATES_NEEDED not in screen.texts
    shown = "\n".join(screen.texts)
    names = [d.individual_address for d in env.project.unloaded_devices]
    assert len(names) == 2
    assert all(name and f"{name} " in shown for name in names)
    assert not any(key in shown for key in keys)

    screen.click(S.BTN_CANCEL)
    assert S.BTN_RESTORE_ANYWAY not in screen.rects
    assert len(env.project.unloaded_devices) == 2
    assert _files(env.root) == before

    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.project.unloaded_devices == []
    env.plugin.service.wait_idle(30)
    kept = next(b for b in env.plugin.service.list_now() if b.info.kind == "restore")
    assert kept.pinned


@pytest.mark.parametrize("damaged", [False, True])
@pytest.mark.parametrize("with_key", [False, True])
def test_a_restore_that_leaves_certificates_behind_names_them(
    env: Env, screen: Screen, with_key: bool, damaged: bool
) -> None:
    """Of a project that was imported over the one of the backup."""
    backup = env.backup()
    scan_in_another_project(env.project, env.path)
    if with_key:
        give_key(env.project, env.path)
    if damaged:
        _damaged(env, PASSWORD)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    assert S.CERTIFICATES_MISSING_TEXT in screen.texts
    assert S.CERTIFICATES_NEEDED in screen.texts
    assert set(SERIAL_NUMBERS) <= set(screen.texts)
    assert (S.KEYS_MISSING_TEXT in screen.texts) is with_key
    assert (S.KEYS_NEEDED in screen.texts) is with_key
    assert (S.MISSING_KEPT in screen.texts) is not damaged
    assert (S.MISSING_ONLY_IN_DAMAGED in screen.texts) is damaged

    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.project.device_certificate_list() == []
    assert env.project.project_password is None
    if not damaged:
        env.plugin.service.wait_idle(30)
        backups = env.plugin.service.list_now()
        assert next(b for b in backups if b.info.kind == "restore").pinned


def test_the_whole_name_of_a_device_is_shown(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = env.backup()
    name = (
        "Blind actuator, first floor, distribution board north, row 3, channel A to H"
    )
    give_key(env.project, env.path, name)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    hidden: list[float] = []
    real = imgui.end_child

    def end_child() -> None:
        hidden.append(imgui.get_scroll_max_y())
        real()

    screen.click(S.BTN_RESTORE_OK)
    assert S.KEYS_MISSING_TEXT in screen.texts
    env.frames()
    monkeypatch.setattr(imgui, "end_child", end_child)
    env.frames()
    assert hidden and hidden[-1] == 0


def test_a_backup_with_another_password_is_asked_for_its_password_first(
    env: Env, screen: Screen
) -> None:
    give_key(env.project, env.path)
    backup = env.backup()
    give_key(env.project, env.path, "Blinds")
    env.project.set_project_password("new")
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    screen.type(PASSWORD)
    screen.click(S.BTN_RESTORE_OK)
    assert S.KEYS_MISSING_TEXT in screen.texts
    screen.click(S.BTN_RESTORE_ANYWAY)
    assert env.project.project_password == PASSWORD


def test_the_password_dialog_canceled(env: Env, screen: Screen) -> None:
    env.project.set_project_password("old")
    backup = env.backup()
    env.project.set_project_password("new")
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_RESTORE)
    screen.click(S.BTN_RESTORE_OK)
    screen.type("old")
    screen.click(S.BTN_CANCEL)
    assert "##backup_password" not in screen.rects
    assert env.project.project_password == "new"
    assert _files(env.root) == before


def test_export_writes_the_chosen_backup(
    env: Env, screen: Screen, save: _FileDialog, tmp_path: Path
) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    screen.choose(backup)
    screen.click(S.BTN_EXPORT)
    assert save.suggested == f"{backup.path.stem}.xknx"
    # A name without an extension gets the one of a project.
    save.answer = str(tmp_path / "exported")
    screen.frames(2)
    assert _project_name(tmp_path / "exported.xknx") == "Home"
    assert env.notes[-1] == S.EXPORTED.format(name="exported.xknx")
    assert env.warnings == []


def test_export_canceled(
    env: Env, screen: Screen, save: _FileDialog, tmp_path: Path
) -> None:
    backup = env.backup()
    screen.choose(backup)
    screen.click(S.BTN_EXPORT)
    before, notes = _files(tmp_path), list(env.notes)
    save.answer = ""
    screen.frames(2)
    assert _files(tmp_path) == before
    assert env.notes == notes
    assert env.warnings == []


def test_export_of_a_damaged_backup_keeps_the_file_there(
    env: Env, screen: Screen, save: _FileDialog, tmp_path: Path
) -> None:
    backup = env.backup()
    _damage(backup)
    folder = tmp_path / "exports"
    folder.mkdir()
    (folder / "home.xknx").write_bytes(b"another project")
    screen.choose(backup)
    screen.click(S.BTN_EXPORT)
    save.answer = str(folder / "home.xknx")
    screen.frames(2)
    (warning,) = env.warnings
    assert warning.startswith(_starts(S.FAILED))
    assert _files(folder) == {"home.xknx": b"another project"}


def test_export_over_the_open_project_is_refused(
    env: Env, screen: Screen, save: _FileDialog
) -> None:
    backup = env.backup()
    env.project.set_project_name("Changed")
    screen.choose(backup)
    screen.click(S.BTN_EXPORT)
    save.answer = str(env.path)
    screen.frames(2)
    assert env.warnings == [
        S.FAILED.format(error="the backup cannot replace the open project's file")
    ]
    assert _project_name(env.path) == "Changed"


@_needs_permissions
def test_export_into_a_write_protected_folder(
    env: Env, screen: Screen, save: _FileDialog, tmp_path: Path
) -> None:
    backup = env.backup()
    folder = tmp_path / "exports"
    folder.mkdir()
    screen.choose(backup)
    screen.click(S.BTN_EXPORT)
    with _write_protected(folder):
        save.answer = str(folder / "home.xknx")
        screen.frames(2)
    (warning,) = env.warnings
    assert "Permission denied" in warning
    assert _files(folder) == {}


def test_another_backup_deleted_while_the_save_dialog_is_shown(
    env: Env, screen: Screen, save: _FileDialog, tmp_path: Path
) -> None:
    # The system's save dialog is a window of its own: the list can be used meanwhile.
    exported = env.backup("exported")
    env.project.set_project_name("Second")
    deleted = env.backup("deleted")
    screen.choose(exported)
    screen.click(S.BTN_EXPORT)
    screen.click(screen.row(deleted))
    screen.click(S.BTN_DELETE)
    save.answer = str(tmp_path / "exported.xknx")
    screen.frames(2)
    assert _project_name(tmp_path / "exported.xknx") == "Home"
    screen.click(S.BTN_DELETE_OK)
    assert not deleted.path.exists()
    assert exported.path.exists()


def test_compare_chosen_in_the_list(env: Env, screen: Screen) -> None:
    backup = env.backup()
    env.project.set_project_name("Second")
    env.backup()
    screen.choose(backup)
    screen.click(S.BTN_COMPARE)
    name = S.COMPARE_NAME.format(created=when(backup.info.created))
    assert env.compared == [(str(backup.path), name, None)]
    assert not env.list_shown()


def test_keep_a_backup_and_no_longer_keep_it(env: Env, screen: Screen) -> None:
    backup = env.backup(kind="interval")
    screen.choose(backup)
    screen.click(S.BTN_PIN)
    assert [b.pinned for b in env.plugin.service.list_now()] == [True]
    env.plugin.service.wait_idle(30)
    screen.frames(2)
    # The list tells it, and offers the opposite.
    assert f"{S.KIND['interval']}, {S.PINNED}" in screen.texts
    assert S.BTN_PIN not in screen.rects
    screen.click(S.BTN_UNPIN)
    assert [b.pinned for b in env.plugin.service.list_now()] == [False]
    assert env.warnings == []


@_needs_permissions
def test_a_backup_in_a_write_protected_folder_is_neither_kept_nor_deleted(
    env: Env, screen: Screen
) -> None:
    backup = env.backup(kind="interval")
    before = _files(env.root)
    screen.choose(backup)
    with _write_protected(backup.path.parent):
        screen.click(S.BTN_PIN)
        assert len(env.warnings) == 1
        screen.click(S.BTN_DELETE)
        screen.click(S.BTN_DELETE_OK)
    assert len(env.warnings) == 2
    assert all("Permission denied" in text for text in env.warnings)
    assert _files(env.root) == before


def test_check_tells_whether_a_backup_is_intact(env: Env, screen: Screen) -> None:
    intact = env.backup("intact")
    damaged = env.backup("damaged")
    _damage(damaged)
    before = _files(env.root)
    screen.choose(intact)
    screen.click(S.BTN_CHECK)
    assert S.CHECK_OK in screen.texts
    screen.click(S.BTN_OK)
    assert S.BTN_OK not in screen.rects

    screen.click(screen.row(damaged))
    screen.click(S.BTN_CHECK)
    assert S.CHECK_OK not in screen.texts
    assert any(t.startswith(_starts(S.CHECK_FAILED)) for t in screen.texts)
    assert _files(env.root) == before


def test_no_other_action_starts_while_a_backup_is_checked(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui = MainThreadExecutor()
    env.plugin._api.main_thread = ui  # pyright: ignore[reportPrivateUsage]
    backup = env.backup()
    release = threading.Event()

    def check(_path: Path) -> None:
        release.wait(30)

    monkeypatch.setattr(service_mod, "check_backup", check)
    screen.choose(backup)
    screen.click(S.BTN_CHECK)
    try:
        screen.click(S.BTN_DELETE)
        assert S.BTN_DELETE_OK not in screen.rects
        # Exiting does not ask about it: nothing is lost.
        assert [task.asks for task in running_tasks.tasks()] == [False]
    finally:
        release.set()
    _until(lambda: not env.plugin._busy)  # pyright: ignore[reportPrivateUsage]
    ui.drain()
    screen.frames(2)
    assert S.CHECK_OK in screen.texts
    screen.click(S.BTN_OK)
    screen.click(S.BTN_DELETE)
    assert S.BTN_DELETE_OK in screen.rects


def test_exiting_asks_about_a_restore_and_an_export(
    env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env.plugin._api.main_thread = MainThreadExecutor()  # pyright: ignore[reportPrivateUsage]
    backup = env.backup()
    release = threading.Event()

    def wait(*_args: object, **_more: object) -> tuple[int, ...]:
        release.wait(30)
        return ()

    monkeypatch.setattr(env.plugin.service, "restore", wait)
    monkeypatch.setattr(env.plugin.service, "export", wait)
    env.plugin._restore(backup, None)  # pyright: ignore[reportPrivateUsage]
    env.plugin._export(backup, tmp_path / "copy.xknx")  # pyright: ignore[reportPrivateUsage]
    asked = [task.label for task in running_tasks.tasks() if task.asks]
    release.set()
    assert asked == [S.PROGRESS_RESTORE, S.PROGRESS_EXPORT]
    _until(lambda: not running_tasks.tasks())


def test_delete_only_the_chosen_backup(env: Env, screen: Screen) -> None:
    kept = env.backup("kept")
    backup = env.backup("deleted")
    before = _files(env.root)
    screen.choose(backup)
    screen.click(S.BTN_DELETE)
    assert S.COMMENT_LINE.format(comment="deleted") in screen.texts
    screen.click(S.BTN_CANCEL)
    assert S.BTN_DELETE_OK not in screen.rects
    assert _files(env.root) == before

    screen.click(S.BTN_DELETE)
    screen.click(S.BTN_DELETE_OK)
    assert [b.path for b in env.plugin.service.list_now()] == [kept.path]
    env.plugin.service.wait_idle(30)
    screen.frames(2)
    assert screen.row(backup) not in screen.rects
    assert screen.row(kept) in screen.rects


def test_create_canceled(env: Env, screen: Screen) -> None:
    screen.open_list()
    screen.click(S.BTN_CREATE)
    screen.type("not wanted")
    screen.click(S.BTN_CANCEL)
    env.plugin.service.wait_idle(30)
    assert S.BTN_CREATE_OK not in screen.rects
    assert env.plugin.service.list_now() == []


def test_create_tells_that_the_disk_is_full(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.backup("before")
    before = _files(env.root)
    screen.open_list()
    screen.click(S.BTN_CREATE)
    monkeypatch.setattr(os, "replace", _disk_full)
    screen.click(S.BTN_CREATE_OK)
    env.plugin.service.wait_idle(30)
    screen.frames(2)
    assert any("No space left on device" in text for text in screen.texts)
    # Nothing half-written stays behind.
    assert _files(env.root) == before
    assert env.name() == "Home"


# --- a project file that cannot be opened ----------------------------------------------------


def _offer(env: Env, screen: Screen) -> Backup:
    """Damage the project file and offer its backup, which is returned."""
    backup = env.backup()
    env.project.close()
    env.path.write_bytes(b"damaged")
    env.plugin.offer_restore(str(env.path))
    _until(lambda: env.plugin._damaged is not None)  # pyright: ignore[reportPrivateUsage]
    screen.frames(3)
    text = S.DAMAGED_TEXT.format(name=env.path.name)
    assert any(shown.startswith(text) for shown in screen.texts)
    return backup


def test_the_offer_for_a_damaged_project_canceled(env: Env, screen: Screen) -> None:
    _offer(env, screen)
    screen.click(S.BTN_CANCEL)
    assert S.BTN_RESTORE_OK not in screen.rects
    assert env.path.read_bytes() == b"damaged"
    assert env.opened == []


def test_a_damaged_project_keeps_its_place_when_its_backup_is_damaged_too(
    env: Env, screen: Screen
) -> None:
    _damage(_offer(env, screen))
    screen.click(S.BTN_RESTORE_OK)
    (warning,) = env.warnings
    assert warning.startswith(_starts(S.RESTORE_FAILED))
    assert env.opened == []
    assert env.path.read_bytes() == b"damaged"
    assert list(env.path.parent.glob("*home*")) == [env.path]


# --- the backup folder -----------------------------------------------------------------------


def test_choose_the_backup_folder(
    env: Env, folder_page: Screen, choose_folder: _FileDialog, tmp_path: Path
) -> None:
    earlier = env.backup()
    other = tmp_path / "other"
    folder_page.click(S.BTN_CHOOSE_FOLDER)
    assert choose_folder.suggested == str(env.root)
    choose_folder.answer = str(other)
    folder_page.frames(2)
    assert backup_settings.load().folder == str(other)
    assert env.backup().path.is_relative_to(other)
    # The backups made before stay where they are.
    assert earlier.path.exists()

    folder_page.click(S.BTN_DEFAULT_FOLDER)
    assert backup_settings.load().folder == ""
    assert env.backup().path.is_relative_to(backup_settings.default_folder())


def test_choosing_the_backup_folder_canceled(
    env: Env, folder_page: Screen, choose_folder: _FileDialog
) -> None:
    folder_page.click(S.BTN_CHOOSE_FOLDER)
    choose_folder.answer = ""
    folder_page.frames(2)
    assert backup_settings.load().folder == str(env.root)


def test_a_typed_backup_folder_is_kept_once_the_field_is_left(
    env: Env, folder_page: Screen, tmp_path: Path
) -> None:
    folder_page.click("##backup_folder")
    folder_page.type(f"  {tmp_path / 'typed'} ", replace=True)
    assert backup_settings.load().folder == str(env.root)
    folder_page.leave_field()
    assert backup_settings.load().folder == str(tmp_path / "typed")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder of the test's own; the editor was started from ``tmp_path``."""
    folder = tmp_path / "user"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.chdir(tmp_path)
    return folder


def test_a_backup_folder_typed_in_the_home_folder(
    env: Env, folder_page: Screen, home: Path, tmp_path: Path
) -> None:
    folder_page.click("##backup_folder")
    folder_page.type("~/Backups", replace=True)
    folder_page.leave_field()
    assert backup_settings.load().folder == str(home / "Backups")
    assert env.backup().path.is_relative_to(home / "Backups")
    assert not (tmp_path / "~").exists()


def test_a_typed_backup_folder_without_its_full_path_is_refused(
    env: Env, folder_page: Screen, home: Path
) -> None:
    folder_page.click("##backup_folder")
    folder_page.type("Backups", replace=True)
    folder_page.leave_field()
    folder_page.frames(2)
    reason = M.FOLDER_NOT_FULL.format(folder="Backups", current=env.root)
    assert reason in folder_page.texts
    assert backup_settings.load().folder == str(env.root)
    assert env.plugin.service.root == env.root

    # What was typed stays: typing goes on in it, where the click was.
    folder_page.click("##backup_folder")
    folder_page.type("2")
    folder_page.leave_field()
    folder_page.frames(2)
    more = M.FOLDER_NOT_FULL.format(folder="B2ackups", current=env.root)
    assert more in folder_page.texts

    folder_page.click("##backup_folder")
    folder_page.type("~/Backups", replace=True)
    folder_page.leave_field()
    folder_page.frames(2)
    assert backup_settings.load().folder == str(home / "Backups")
    assert more not in folder_page.texts


def test_the_backup_folder_as_settings_set_changes_it(env: Env, home: Path) -> None:
    (setting,) = [s for s in env.plugin.settings() if s.key == "backup_folder"]
    assert setting.set is not None and setting.get is not None
    with pytest.raises(ValueError, match="Backups is not a full path"):
        setting.set("Backups")
    assert setting.get() == str(env.root)
    setting.set("~/Backups")
    assert setting.get() == str(home / "Backups")


def test_the_default_folder_after_a_refused_one(
    env: Env, folder_page: Screen, home: Path
) -> None:
    env.plugin.service.set_settings(BackupSettings())
    folder_page.click("##backup_folder")
    folder_page.type("Backups", replace=True)
    folder_page.leave_field()
    folder_page.click(S.BTN_DEFAULT_FOLDER)
    folder_page.frames(2)
    assert backup_settings.load().folder == ""
    assert not [t for t in folder_page.texts if t.startswith("Backups ")]


def test_retyping_the_folder_in_use_keeps_it(env: Env, folder_page: Screen) -> None:
    folder_page.click("##backup_folder")
    folder_page.type("x", replace=True)
    folder_page.type(str(env.root), replace=True)
    folder_page.leave_field()
    assert backup_settings.load().folder == str(env.root)


def test_a_folder_stored_without_its_full_path_is_told(
    env: Env, folder_page: Screen, home: Path, tmp_path: Path
) -> None:
    """An earlier version kept "~/Backups" as it was typed and wrote into a folder "~"."""
    before = tmp_path / "~" / "Backups"
    env.plugin.service.set_settings(BackupSettings(folder=str(before)))
    earlier = env.backup()
    env.plugin.service.set_settings(BackupSettings(folder="~/Backups"))
    env.warnings.clear()

    plugin = BackupsPlugin(env.plugin._api)
    for _ in range(3):
        imgui.new_frame()
        plugin.render_window()
        imgui.end_frame()
        imgui.render()
    plugin.shutdown(30)
    notice = env.plugin.service.settings.folder_notice
    assert str(before) in notice
    assert env.warnings == [notice]
    # Also in the list and beside the setting.
    folder_page.frames(2)
    assert notice in folder_page.texts
    env.plugin.show_window()
    folder_page.frames(4)
    assert folder_page.texts.count(notice) == 2
    # Nothing was moved.
    assert earlier.path.exists()


def test_a_backup_folder_that_cannot_be_used(
    env: Env, folder_page: Screen, choose_folder: _FileDialog, tmp_path: Path
) -> None:
    earlier = env.backup()
    before = _files(env.root)
    blocked = tmp_path / "file"
    blocked.write_bytes(b"not a folder")
    folder_page.click(S.BTN_CHOOSE_FOLDER)
    choose_folder.answer = str(blocked)
    folder_page.frames(2)

    # No backups there, and making one says why it fails.
    folder_page.open_list()
    assert S.NO_BACKUPS in folder_page.texts
    folder_page.click(S.BTN_CREATE)
    folder_page.click(S.BTN_CREATE_OK)
    env.plugin.service.wait_idle(30)
    folder_page.frames(2)
    (error,) = [t for t in folder_page.texts if t.startswith(_starts(S.FAILED))]
    assert repr(str(blocked))[1:-1] in error
    assert blocked.read_bytes() == b"not a folder"
    assert _files(env.root) == before

    # Back in the folder from before, its backups are there again.
    env.plugin.service.set_settings(BackupSettings(folder=str(env.root)))
    assert [b.path for b in env.plugin.service.list_now()] == [earlier.path]


def test_the_list_closes_when_the_project_file_cannot_be_read(env: Env) -> None:
    """The drive with the project is gone: the content of the dialog fails in every frame, before
    its buttons."""

    def gone(*_args: object) -> None:
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR
        raise error

    told: list[Exception] = []
    draw = guarded("overlays", env.plugin.render_window, not_saved=told.append)

    def shown() -> bool:
        imgui.new_frame()
        draw()
        imgui.end_frame()
        imgui.render()
        return bool(imgui.get_current_context().open_popup_stack)

    event.listen(Engine, "do_execute", gone)
    try:
        env.plugin.show_window()
        assert shown()
        assert not any([shown() for _ in range(12)][3:])
    finally:
        event.remove(Engine, "do_execute", gone)
    # The file is there again: so is the list.
    env.plugin.show_window()
    assert all(shown() for _ in range(6))


# --- Restore in the History: the dialogs around the backup of the later steps ---

_STEP_POPUP = "###backup_step"


def _named_steps(env: Env) -> list[int]:
    steps = [env.project.cursor]
    for name in ("One", "Two", "Three"):
        env.project.set_project_name(name)
        steps.append(env.project.cursor)
    return steps


def _steps_saved(env: Env) -> None:
    assert env.plugin.service.wait_idle(30)
    env.frames(3)


def test_the_user_is_told_once_where_the_later_steps_are(env: Env) -> None:
    steps = _named_steps(env)
    env.plugin.restore_step(steps[2])
    _steps_saved(env)
    assert env.name() == "Two"
    assert not env.shown(_STEP_POPUP)
    (backup,) = env.plugin.service.list_now()
    told = S.STEPS_KEPT.format(created=when(backup.info.created))
    assert env.notes == [told]
    # The same later steps: reused once checked in the background, and nothing more to tell.
    env.plugin.restore_step(steps[1])
    _steps_saved(env)
    assert env.name() == "One"
    assert env.notes == [told]
    # Nothing is left behind.
    env.plugin.restore_step(steps[3])
    assert env.name() == "Three"
    assert env.notes == [told]
    assert S.KIND[backup.info.kind] == "Before going back in the history"


def test_the_window_shows_the_backup_being_made(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = _named_steps(env)
    go_on = threading.Event()
    copy = service_mod.snapshot

    def slow(*args: Any) -> None:
        assert go_on.wait(30)
        copy(*args)

    monkeypatch.setattr(service_mod, "snapshot", slow)
    env.plugin.restore_step(steps[1])
    screen.frames(4)
    assert env.shown(_STEP_POPUP)
    assert env.name() == "Three"
    # A second one does not start meanwhile.
    env.plugin.restore_step(steps[0])
    go_on.set()
    _steps_saved(env)
    assert env.name() == "One"
    assert not env.shown(_STEP_POPUP)

    # Canceled, the project stays as it is.
    env.project.set_project_name("Other")
    at = env.project.cursor
    go_on.clear()
    env.plugin.restore_step(steps[0])
    screen.click(S.BTN_CANCEL)
    go_on.set()
    _steps_saved(env)
    assert env.project.cursor == at
    assert not env.shown(_STEP_POPUP)


@pytest.mark.parametrize("anyway", [False, True])
def test_a_failed_backup_asks_before_anything_is_lost(
    env: Env, screen: Screen, monkeypatch: pytest.MonkeyPatch, anyway: bool
) -> None:
    steps = _named_steps(env)
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    env.plugin.restore_step(steps[1])
    assert env.plugin.service.wait_idle(30)
    screen.frames(4)
    assert S.STEPS_NOT_KEPT.format(error="damaged") in screen.texts
    assert env.name() == "Three"
    screen.click(S.BTN_RESTORE_ANYWAY if anyway else S.BTN_CANCEL)
    assert env.name() == ("One" if anyway else "Three")
    assert not env.shown(_STEP_POPUP)
    # The dialog told it, and no backup has the steps.
    assert env.warnings == []
    assert env.notes == []


def test_a_change_meanwhile_is_told(env: Env) -> None:
    steps = _named_steps(env)
    env.plugin.restore_step(steps[1])
    assert env.plugin.service.wait_idle(30)
    env.project.set_project_name("Other")
    env.frames(3)
    assert env.name() == "Other"
    assert env.warnings == [S.STEPS_CHANGED]


def test_a_missing_backup_while_going_back_is_told(env: Env) -> None:
    """The backup ZIP is gone before the jump: the plugin warns instead of reporting success."""
    steps = _named_steps(env)
    env.plugin.restore_step(steps[1])
    assert env.plugin.service.wait_idle(30)
    (backup,) = env.plugin.service.list_now()
    backup.path.rename(env.path.with_name("gone.zip"))
    env.frames(3)
    assert env.name() == "Three"
    assert env.warnings == [
        S.FAILED.format(error="the backup that holds the later steps no longer exists")
    ]


def test_without_a_project_it_is_told(env: Env) -> None:
    env.project.close()
    env.plugin.restore_step(0)
    assert env.warnings == [S.FAILED.format(error="no project is open")]


def test_the_history_panel_goes_through_the_backups() -> None:
    went: list[int] = []
    plugin = cast(ProjectPlugin, SimpleNamespace(restore_step=went.append))
    ProjectPlugin._handle_jump_to(plugin, 7)  # pyright: ignore[reportPrivateUsage]
    assert went == [7]


def test_the_app_connects_the_history_with_the_backups(tmp_path: Path) -> None:
    from editor_gui.classic import KnxGuiApp

    with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
        app: Any = KnxGuiApp(tmp_path / "c.xknxcatalog")
    assert app._project_plugin.restore_step == app._backups_plugin.restore_step
