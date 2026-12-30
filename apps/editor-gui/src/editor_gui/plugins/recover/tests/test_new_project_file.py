"""Create New Project… and Export Snapshot… replace a file only when the user confirms it, and
never the open project."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.recover.strings import S
from editor_gui.plugins.recover.ui import RecoverPanel
from editor_gui.strings import S as APP_S
from editor_gui.widgets import replace_file
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.logger.service import LogService

from .project_switch_support import Recovery, files

__all__ = ["files"]


class _Chosen:
    """A save dialog the user has closed with ``path``."""

    def __init__(self, path: Path) -> None:
        self._path = str(path)

    def ready(self, timeout: int = 20) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self._path


def _devices(path: Path) -> int:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT count(*) FROM devices").fetchone()[0]


class _Window:
    """The Recover window with project A open and a device read back. ``Haus.xknx`` is a project
    with a device of its own."""

    def __init__(self, recovery: Recovery, clicks: Clicks) -> None:
        self.recovery = recovery
        self.service = recovery.service
        self.panel = RecoverPanel(recovery.service)
        self.clicks = clicks
        self.house = recovery.folder / "Haus.xknx"
        (recovery.folder / "B.xknx").rename(self.house)
        assert _devices(self.house) == 1
        # What the question of the last frames said.
        self.texts: list[str] = []

    def choose(self, name: str) -> None:
        """Close the save dialog of Create New Project… with ``name``."""
        self.panel._save_dialog = _Chosen(self.recovery.folder / name)
        self.frames()

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Recover")
            self.panel._poll_save_dialog()
            self.panel._render_replace_question()
            imgui.end()
            imgui.end_frame()

    def press(self, button: str) -> bool:
        """Press ``button`` of the question and return whether it was shown."""
        self.clicks.button = button
        self.frames()
        pressed = self.clicks.button is None
        self.clicks.button = None
        return pressed

    def open_name(self) -> str | None:
        path = self.recovery.project.path
        return path.name if path is not None else None


@pytest.fixture
def window(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    made = _Window(Recovery(files, tmp_path), Clicks(monkeypatch, replace_file))
    wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        made.texts.append(text)
        wrapped(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    yield made
    made.recovery.project.close()
    imgui.destroy_context(context)


@pytest.mark.parametrize("name", ["Haus", "Haus.xknx"])
def test_an_existing_project_is_kept_until_the_user_confirms(
    window: _Window, name: str
) -> None:
    window.choose(name)
    assert window.open_name() == "A.xknx"
    assert window.press(APP_S.BTN_CANCEL)
    assert window.open_name() == "A.xknx" and _devices(window.house) == 1
    assert not window.press(APP_S.BTN_OVERWRITE)

    window.choose(name)
    assert any("File > Backups" in text for text in window.texts)
    assert window.press(APP_S.BTN_OVERWRITE)
    assert window.open_name() == "Haus.xknx"
    assert [name for _id, name, _value in window.recovery.devices()] == ["Recovered"]


def test_the_extension_is_added_to_a_name_with_a_dot(window: _Window) -> None:
    window.choose("Haus.neu")
    assert window.open_name() == "Haus.neu.xknx"
    assert _devices(window.house) == 1


@pytest.mark.parametrize("name", ["A", "A.xknx", "link.xknx"])
def test_the_open_project_is_never_replaced(window: _Window, name: str) -> None:
    folder = window.recovery.folder
    try:
        (folder / "link.xknx").symlink_to(folder / "A.xknx")
    except OSError:
        pytest.skip("no symbolic links here")
    assert window.service.apply_to_open_project() == 1
    window.choose(name)
    assert not window.press(APP_S.BTN_OVERWRITE)
    assert window.service.apply_error == S.NEW_IS_OPEN % {
        "name": Path(name).stem + ".xknx"
    }
    assert window.open_name() == "A.xknx" and len(window.recovery.devices()) == 1


def test_a_project_opened_during_the_question_is_not_replaced(
    window: _Window,
) -> None:
    window.choose("Haus")
    window.recovery.project.open(window.house)
    assert window.press(APP_S.BTN_OVERWRITE)
    assert window.service.apply_error == S.NEW_IS_OPEN % {"name": "Haus.xknx"}
    assert _devices(window.house) == 1


def test_a_failure_is_shown_and_keeps_the_file(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("xknxeditor.proj.core.service.seed_new_project", full)
    window.choose("Haus")
    assert window.press(APP_S.BTN_OVERWRITE)
    assert "No space left" in window.service.apply_error
    assert window.open_name() == "A.xknx" and _devices(window.house) == 1


def test_the_project_replaced_is_a_backup_that_can_be_restored(
    window: _Window, tmp_path: Path
) -> None:
    project = window.recovery.project
    backups = BackupService(project, project.io_lock, Logger(LogService(), "backups"))
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    backups.set_settings(BackupSettings(str(blocked)))
    window.choose("Haus")
    assert window.press(APP_S.BTN_OVERWRITE)
    assert "was not replaced" in window.service.apply_error
    assert window.open_name() == "A.xknx" and _devices(window.house) == 1

    backups.set_settings(BackupSettings(str(tmp_path / "backups")))
    window.choose("Haus")
    assert window.press(APP_S.BTN_OVERWRITE)
    assert [name for _id, name, _value in window.recovery.devices()] == ["Recovered"]
    [path] = project.replaced_backups
    assert any(str(path) in text for _level, text in project.take_notices())
    backups.restore(backups.find(str(path)))
    assert [name for _id, name, _value in window.recovery.devices()] == ["B device"]


def test_a_snapshot_never_lands_on_a_file_nobody_was_asked_about(
    window: _Window,
) -> None:
    folder = window.recovery.folder
    (folder / "Haus.json").write_text("old")
    for name in ("Haus", "Haus.neu"):
        window.panel._snapshot_dialog = _Chosen(folder / name)
        window.frames(1)
    assert (folder / "Haus.json").read_text() == "old"
    assert (folder / "Haus").is_file()  # as typed
    assert (folder / "Haus.neu.json").is_file()
