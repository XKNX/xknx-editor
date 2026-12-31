"""The interval backup goes on after the clock of the computer was wrong, and tells a fault once
until a backup worked again."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from editor_gui.plugins.backups.plugin import BackupsPlugin
from editor_gui.plugins.backups.tests.service_support import Env, _errors, _wait
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_INTERVAL,
    KIND_MANUAL,
    BackupError,
)
from xknxeditor.app.plugins.project.service import ProjectService


def _turn_on(env: Env, root: Path | None = None, *, on_close: bool = False) -> None:
    folder = str(root or env.root)
    env.backups.set_settings(
        BackupSettings(
            folder=folder, interval=True, interval_minutes=60, on_close=on_close
        )
    )
    _look(env)


def _look(env: Env) -> None:
    """Let the interval backup look whether one is due, and wait for what it does. Three frames, as
    a project whose file was replaced is copied in the frame after."""
    env.clock[0] += 61
    for _ in range(3):
        env.backups.tick()
        assert env.backups.wait_idle(30)


def _pass(env: Env, minutes: int) -> None:
    """Let ``minutes`` pass, with a look every minute."""
    for _ in range(minutes):
        env.later(minutes=1)
        _look(env)


def _change(env: Env, name: str) -> None:
    env.project.set_project_name(name)


def _kinds(env: Env) -> list[str]:
    return [b.info.kind for b in env.made()]


# --- the clock was wrong ---------------------------------------------------------------


@pytest.mark.parametrize("reopened", [False, True])
def test_backups_go_on_after_the_clock_was_ahead(env: Env, reopened: bool) -> None:
    _turn_on(env)
    env.later(days=30)
    _change(env, "Ahead")
    _look(env)
    (ahead,) = env.made()
    env.later(days=-30)
    if reopened:
        env.project.close()
        env.project.open(env.path)
        _look(env)

    for hour in range(3):
        _change(env, f"Right {hour}")
        _pass(env, 61)
    made = env.made()
    assert [b.info.project_name for b in made] == [
        "Ahead",
        "Right 2",
        "Right 1",
        "Right 0",
    ]
    # The one of the wrong date is as it was, and still the first of the list.
    assert made[0] == ahead


def test_a_state_only_a_later_backup_has_is_saved_once(env: Env) -> None:
    _turn_on(env)
    env.later(days=30)
    _look(env)
    assert len(env.made()) == 1
    env.later(days=-30)
    _pass(env, 200)
    # Unchanged since: the backup with the date of today has that state now.
    assert len(env.made()) == 2


def test_the_backup_on_close_does_not_count_a_later_one_either(env: Env) -> None:
    _turn_on(env, on_close=True)
    env.later(days=30)
    _look(env)
    env.later(days=-30)
    _change(env, "Right")
    for _ in range(3):
        env.project.close()
        env.later(minutes=1)
        env.project.open(env.path)
    assert _kinds(env) == [KIND_INTERVAL, KIND_CLOSE]


def test_the_clock_set_back_after_the_project_was_opened(env: Env) -> None:
    env.later(days=30)
    _turn_on(env)
    env.later(days=-30)
    _pass(env, 59)
    assert env.made() == []
    _pass(env, 3)
    assert _kinds(env) == [KIND_INTERVAL]


def test_a_later_backup_expires_by_its_own_date(env: Env) -> None:
    env.backups.set_settings(
        BackupSettings(
            folder=str(env.root),
            interval=True,
            interval_minutes=60,
            expire_days=10,
            keep_newest=0,
        )
    )
    _look(env)
    env.later(days=30)
    _look(env)
    (ahead,) = env.made()
    env.later(days=-30)
    _change(env, "Right")
    _pass(env, 61)
    assert ahead.path in [b.path for b in env.made()]
    env.later(days=41)
    _wait(env.backups.create())
    assert [b.info.kind for b in env.made()] == [KIND_MANUAL]


# --- a fault is told once ---------------------------------------------------------------


@pytest.fixture
def copied(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The files the project was copied to for a backup."""
    copies: list[Path] = []
    snapshot = service_mod.snapshot

    def counted(source: Path, dest: Path, *args: Any) -> None:
        copies.append(dest)
        snapshot(source, dest, *args)

    monkeypatch.setattr(service_mod, "snapshot", counted)
    return copies


class Drive:
    """A folder that cannot be made while a file is in the place of the one above it."""

    def __init__(self, place: Path) -> None:
        self.place = place
        self.root = place / "backups"
        self.unplug()

    def unplug(self) -> None:
        self.place.write_text("not a folder")

    def plug_in(self) -> None:
        self.place.unlink()


@pytest.fixture
def drive(tmp_path: Path) -> Drive:
    return Drive(tmp_path / "drive")


def _told(env: Env) -> list[str]:
    """The faults told in the window since the last call."""
    warned: list[str] = []
    api = SimpleNamespace(warn=warned.append, notify=Mock())
    plugin = SimpleNamespace(
        _service=env.backups, _creating=None, _step_job=None, _api=api
    )
    plugin._warn = lambda text: BackupsPlugin._warn(cast(Any, plugin), text)
    plugin._notify = lambda text: None
    BackupsPlugin._report_finished(cast(Any, plugin))
    return warned


def test_a_folder_that_cannot_be_reached_is_told_once(
    env: Env, drive: Drive, copied: list[Path]
) -> None:
    _turn_on(env, drive.root)
    _pass(env, 180)
    assert len(_told(env)) == 1
    assert _errors(env) == ["backup failed"]
    assert copied == []

    # It is tried again all the time, so the next one needs nothing of the user.
    drive.plug_in()
    _pass(env, 1)
    assert len(copied) == 1
    assert [b.kind for b in _infos(env, drive.root)] == [KIND_INTERVAL]
    assert _told(env) == []

    # A backup worked in between: the next fault is told again.
    drive.place.rename(drive.place.with_name("elsewhere"))
    drive.unplug()
    _change(env, "Changed")
    _pass(env, 120)
    assert len(_told(env)) == 1
    assert len(_errors(env)) == 2
    assert len(copied) == 1


def _infos(env: Env, root: Path) -> list[service_mod.BackupInfo]:
    return [b.info for b in service_mod.list_backups(root, env.guid)]


def test_a_fault_is_told_again_for_another_folder(env: Env, drive: Drive) -> None:
    _turn_on(env, drive.root)
    _pass(env, 70)
    assert len(_told(env)) == 1
    # Another setting is no other folder.
    env.backups.set_settings(
        BackupSettings(folder=str(drive.root), interval=True, interval_minutes=30)
    )
    _pass(env, 5)
    assert _told(env) == []

    _turn_on(env, drive.place / "other")
    _pass(env, 5)
    assert len(_told(env)) == 1
    # Another one and back, with no backup tried there: chosen anew, so told again.
    env.backups.set_settings(BackupSettings(folder=str(env.root), interval=True))
    _turn_on(env, drive.place / "other")
    assert len(_told(env)) == 1


def test_a_fault_is_told_again_for_another_project(
    env: Env, drive: Drive, tmp_path: Path
) -> None:
    _turn_on(env, drive.root)
    _pass(env, 70)
    assert len(_told(env)) == 1
    env.project.new(tmp_path / "other.xknx", name="Other")
    _pass(env, 70)
    assert len(_told(env)) == 1
    env.project.open(env.path)
    _pass(env, 70)
    assert len(_told(env)) == 1


def test_a_backup_by_hand_and_on_close_tell_every_fault(env: Env, drive: Drive) -> None:
    _turn_on(env, drive.root, on_close=True)
    _pass(env, 70)
    assert len(_told(env)) == 1
    for _ in range(2):
        with pytest.raises(BackupError):
            env.backups.create().future.result(timeout=30)
        assert env.backups.wait_idle(30)
        assert len(_told(env)) == 1
    # They do not make the interval backup tell its fault again.
    _pass(env, 5)
    assert _told(env) == []
    for _ in range(2):
        env.project.close()
        assert env.backups.wait_idle(30)
        assert len(_told(env)) == 1
        env.project.open(env.path)


def test_a_project_that_cannot_be_copied_is_told_once(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project whose file is gone is copied by its own connection, in the next frame."""

    def fail(*_args: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(ProjectService, "copy_to", fail)
    monkeypatch.setattr(ProjectService, "file_in_place", property(lambda _self: False))
    _turn_on(env)
    _pass(env, 70)
    (told,) = _told(env)
    assert "disk full" in told
    assert _errors(env) == ["backup failed"]


def test_a_project_of_a_replaced_file_is_not_copied_without_the_folder(
    env: Env, drive: Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy_to: Callable[[ProjectService, Path], None] = ProjectService.copy_to
    copies: list[Path] = []

    def counted(project: ProjectService, dest: Path) -> None:
        copies.append(dest)
        copy_to(project, dest)

    monkeypatch.setattr(ProjectService, "copy_to", counted)
    monkeypatch.setattr(ProjectService, "file_in_place", property(lambda _self: False))
    _turn_on(env, drive.root)
    _pass(env, 70)
    assert len(_told(env)) == 1
    assert copies == []
    drive.plug_in()
    _pass(env, 1)
    assert len(copies) == 1
    assert len(_infos(env, drive.root)) == 1
