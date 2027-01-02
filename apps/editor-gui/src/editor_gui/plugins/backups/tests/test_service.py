"""Backups of the open project: made on request, on close and at an interval only when the
project changed, restored (the state before kept as a backup), exported, and expired."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import zipfile
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import OperationalError

from editor_gui.plugins.backups.tests.service_support import _START, Env, _errors, _wait
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.device import Device
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_IMPORT,
    KIND_INTERVAL,
    KIND_MANUAL,
    KIND_RESTORE,
    Backup,
    BackupError,
    BackupInfo,
    extract_project,
    list_backups,
)
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _two_lines,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired
from xknxeditor.proj import ProjectService as CoreProjectService


def _name(env: Env) -> str:
    info = env.project.get_project_metadata()
    assert info is not None
    return info.name


def test_a_backup_is_made_on_request(env: Env) -> None:
    backup = _wait(env.backups.create("Before the new floor"))
    info = backup.info
    assert info.kind == KIND_MANUAL
    assert info.comment == "Before the new floor"
    assert info.project_name == "Home"
    assert info.source == str(env.path)
    assert info.state == env.project.state_key()
    assert info.created == _START
    assert backup.path.parent.name.startswith("Home (")
    assert [b.path for b in env.made()] == [backup.path]
    finished = env.backups.take_finished()
    assert [job.kind for job in finished] == [KIND_MANUAL]
    assert env.backups.take_finished() == []


def test_the_window_list_is_read_in_the_background(env: Env) -> None:
    assert env.backups.backups() == []
    backup = _wait(env.backups.create())
    env.backups.wait_idle(30)
    env.backups.backups()
    env.backups.wait_idle(30)
    assert [b.path for b in env.backups.backups()] == [backup.path]
    assert env.backups.folder() == backup.path.parent


def test_no_backup_without_a_project(env: Env) -> None:
    env.project.close()
    with pytest.raises(BackupError):
        env.backups.create()
    assert env.backups.backups() == []
    assert env.backups.folder() == env.root


def test_a_damaged_project_gets_no_backup(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    job = env.backups.create()
    with pytest.raises(BackupError, match="damaged"):
        job.future.result(timeout=60)
    assert env.made() == []


def test_on_close_only_when_turned_on_and_changed(env: Env) -> None:
    env.project.close()
    assert env.made() == []

    env.backups.set_settings(BackupSettings(folder=str(env.root), on_close=True))
    env.project.open(env.path)
    env.project.close()
    first = env.made()
    assert [b.info.kind for b in first] == [KIND_CLOSE]

    # Nothing changed since: no second backup.
    env.later(hours=1)
    env.project.open(env.path)
    env.project.close()
    assert len(env.made()) == 1

    env.later(hours=1)
    env.project.open(env.path)
    env.project.set_project_name("Renamed")
    env.project.close()
    made = env.made()
    assert [b.info.kind for b in made] == [KIND_CLOSE, KIND_CLOSE]
    assert made[0].info.project_name == "Renamed"
    # The renamed project's backups stay in its folder.
    assert made[0].path.parent == made[1].path.parent


def test_interval_backups_when_due_and_changed(env: Env) -> None:
    env.backups.tick()
    assert env.made() == []

    env.backups.set_settings(
        BackupSettings(folder=str(env.root), interval=True, interval_minutes=60)
    )
    env.backups.tick()
    # The interval counts from when the project was opened.
    assert env.made() == []
    env.clock[0] += 61
    env.later(minutes=61)
    env.backups.tick()
    assert [b.info.kind for b in env.made()] == [KIND_INTERVAL]

    # Changed, but the newest backup is younger than the interval.
    env.project.set_project_name("Renamed")
    env.later(minutes=10)
    env.clock[0] += 61
    env.backups.tick()
    assert len(env.made()) == 1
    env.clock[0] += 61
    env.later(minutes=55)
    env.backups.tick()
    env.backups.wait_idle(30)
    made = env.made()
    assert len(made) == 2
    assert made[0].info.project_name == "Renamed"

    # Looked at again only after a minute; unchanged, none is made.
    env.clock[0] += 61
    env.later(minutes=70)
    env.backups.tick()
    assert len(env.made()) == 2


def test_restore_keeps_the_state_before(env: Env) -> None:
    backup = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    changed = env.project.state_key()
    env.later(minutes=5)

    env.backups.restore(backup)
    assert env.project.is_open
    assert env.project.path == env.path
    assert _name(env) == "Home"
    made = env.made()
    before = next(b for b in made if b.info.kind == KIND_RESTORE)
    assert before.info.state == changed

    # The restore is taken back by restoring the state before it.
    env.later(minutes=5)
    env.backups.restore(before)
    assert _name(env) == "Changed"


def test_restore_without_a_change_saves_nothing_before(env: Env) -> None:
    backup = _wait(env.backups.create())
    env.backups.restore(backup)
    assert [b.info.kind for b in env.made()] == [KIND_MANUAL]


def _damage(backup: Backup) -> None:
    """Damage the project in ``backup``; the ZIP and its information still read fine, so the backup
    is listed as before."""
    with zipfile.ZipFile(backup.path) as z:
        members = [(i.filename, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(backup.path, "w") as out:
        for name, data in members:
            out.writestr(name, b"no project" if name.endswith(".xknx") else data)


def test_restore_saves_the_state_when_the_newest_backup_of_it_is_damaged(
    env: Env,
) -> None:
    older = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    env.later(minutes=5)
    damaged = _wait(env.backups.create())
    _damage(damaged)
    env.later(minutes=5)

    env.backups.restore(older)
    assert _name(env) == "Home"
    [before] = _before_restore(env)
    assert damaged.path.is_file()

    env.later(minutes=5)
    env.backups.restore(before)
    assert _name(env) == "Changed"


def test_restore_reads_the_newest_backup_on_the_backup_thread(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    env.later(minutes=5)
    newest = _wait(env.backups.create())
    read: list[tuple[Path, str]] = []
    check = service_mod.check_backup

    def checked(path: Path) -> str | None:
        read.append((path, threading.current_thread().name))
        return check(path)

    monkeypatch.setattr(service_mod, "check_backup", checked)
    env.backups.restore(older)
    assert read == [(newest.path, "backups")]
    assert _before_restore(env) == []


def test_a_failed_check_before_a_restore_is_told_by_the_restore_alone(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = _wait(env.backups.create())
    env.backups.take_finished()

    def fails(_path: Path) -> str | None:
        raise OSError("no space")

    monkeypatch.setattr(service_mod, "check_backup", fails)
    with pytest.raises(OSError, match="no space"):
        env.backups.restore(backup)
    assert env.project.is_open
    env.backups.wait_idle(30)
    assert env.backups.take_finished() == []


def _name_undone(env: Env, *names: str) -> None:
    """Name the project ``names`` one after the other and go back to before the first."""
    project = env.project
    at = project.cursor
    for name in names:
        project.set_project_name(name)
    project.jump_to(at)
    assert project.can_redo()


def _before_restore(env: Env) -> list[Backup]:
    return [b for b in env.made() if b.info.kind == KIND_RESTORE]


def test_restore_keeps_undone_steps(env: Env) -> None:
    """The backup restored holds the same earlier state, but not the steps undone since."""
    backup = _wait(env.backups.create())
    _name_undone(env, "One", "Two", "Three")
    assert env.project.state_key() == backup.info.state
    env.later(minutes=5)

    env.backups.restore(backup)
    assert not env.project.can_redo()
    [before] = _before_restore(env)

    env.later(minutes=5)
    env.backups.restore(before)
    assert _name(env) == "Home"
    names: list[str] = []
    while env.project.can_redo():
        env.project.redo()
        names.append(_name(env))
    assert names == ["One", "Two", "Three"]


def test_restore_keeps_other_undone_steps_than_the_newest_backup_has(env: Env) -> None:
    _name_undone(env, "One")
    backup = _wait(env.backups.create())
    _name_undone(env, "Two")
    assert env.project.state_key() == backup.info.state
    env.later(minutes=5)

    env.backups.restore(backup)
    [before] = _before_restore(env)
    env.later(minutes=5)
    env.backups.restore(before)
    env.project.redo()
    assert _name(env) == "Two"


def test_restore_saves_undone_steps_only_once(env: Env) -> None:
    """The newest backup holds the undone steps already, or there are none any more."""
    _name_undone(env, "One")
    backup = _wait(env.backups.create())
    env.later(minutes=5)
    env.backups.restore(backup)
    assert env.project.can_redo()
    env.backups.restore(backup)
    assert _before_restore(env) == []


def test_restore_without_undone_steps_saves_no_state_twice(env: Env) -> None:
    """Also when the newest backup of the same state has undone steps."""
    backup = _wait(env.backups.create())
    _name_undone(env, "One")
    env.later(minutes=5)
    env.backups.restore(backup)
    assert not env.project.can_redo()
    env.later(minutes=5)
    env.backups.restore(backup)
    assert len(_before_restore(env)) == 1


def test_restore_keeps_undone_steps_beside_a_backup_of_an_older_version(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a backup does not say which undone steps it has."""
    _name_undone(env, "One")
    to_json = BackupInfo.to_json

    def older(info: BackupInfo) -> str:
        data = json.loads(to_json(info))
        del data["undone"]
        return json.dumps(data)

    with monkeypatch.context() as patch:
        patch.setattr(BackupInfo, "to_json", older)
        backup = _wait(env.backups.create())
    assert env.made()[0].info.undone == ""
    env.later(minutes=5)
    env.backups.restore(backup)
    assert len(_before_restore(env)) == 1


def test_undone_steps_alone_make_no_backup_on_close(env: Env) -> None:
    """The project file keeps them."""
    env.backups.set_settings(BackupSettings(folder=str(env.root), on_close=True))
    _wait(env.backups.create())
    _name_undone(env, "One")
    env.later(minutes=5)
    env.project.close()
    assert len(env.made()) == 1
    env.project.open(env.path)
    assert env.project.can_redo()


def test_restore_of_a_backup_with_another_password(env: Env) -> None:
    env.project.set_project_password("old")
    backup = _wait(env.backups.create())
    env.project.set_project_password("new")
    env.later(minutes=5)

    with pytest.raises(InvalidProjectPassword):
        env.backups.restore(backup)
    with pytest.raises(InvalidProjectPassword):
        env.backups.restore(backup, "wrong")
    assert env.project.project_password == "new"

    env.backups.restore(backup, "old")
    assert env.project.project_password == "old"


def test_restore_of_a_protected_backup_into_an_open_project(env: Env) -> None:
    env.project.set_project_password("secret")
    backup = _wait(env.backups.create())
    env.project.set_project_password(None)
    env.later(minutes=5)
    with pytest.raises(ProjectPasswordRequired):
        env.backups.restore(backup)
    env.backups.restore(backup, "secret")
    assert env.project.project_password == "secret"


def test_a_restore_during_a_download_counts_the_device_as_not_loaded(
    env: Env, tmp_path: Path
) -> None:
    """The download is cut off for the project when the restore closes it, after the state before
    was saved."""
    (tmp_path / "two").mkdir()
    lines = _two_lines(tmp_path / "two")
    project = env.project
    project.close()
    project.open(lines.path)
    backup = _wait(env.backups.create())
    connection = Mock(identifying=Identifying())
    connection.busy_for_queue.return_value = False
    connection.connection_label.return_value = "USB"
    connection.program_device.return_value = Future[Any]()
    operations = OperationsService(PluginAPI(1, project, Mock(), connection, Mock()))
    item = operations.enqueue_program(
        lines.inside, DownloadScope.PARAMETERS, origin=ORIGIN_MCP
    )
    assert item is not None
    connection.program_device.assert_called_once()
    assert project.pending_downloads() == {}

    assert env.backups.restore(backup) == (lines.inside,)

    assert project.pending_downloads() == {
        lines.inside: ("application_program", "parameters")
    }


@pytest.mark.parametrize(
    ("error", "told"),
    [
        (OSError("No space left on device"), "No space left on device"),
        (
            OperationalError("SELECT x", {}, Exception("disk I/O error")),
            "disk I/O error",
        ),
        (KeyError("segment"), "'segment'"),
        (AssertionError(), "AssertionError"),
    ],
    ids=["storage", "database", "content", "no message"],
)
def test_the_project_stays_when_the_devices_cannot_be_compared(
    env: Env, monkeypatch: pytest.MonkeyPatch, error: Exception, told: str
) -> None:
    project = env.project
    project.set_project_password("old")
    backup = _wait(env.backups.create())
    project.set_project_password("new")
    project.set_project_name("Changed")
    before = project.state_key()
    env.later(minutes=5)

    def fail(*_args: object) -> None:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(CoreProjectService, "carry_loaded_state", fail)
        with pytest.raises(BackupError) as failed:
            env.backups.restore(backup, "old")

    assert str(failed.value) == told
    assert (project.path, project.project_password) == (env.path, "new")
    assert _name(env) == "Changed"
    assert project.state_key() == before
    assert _errors(env) == ["project not restored"]
    # The next try works.
    assert env.backups.restore(backup, "old") == ()
    assert _name(env) == "Home"


def test_a_damaged_project_file_is_restored(env: Env) -> None:
    backup = _wait(env.backups.create())
    env.project.close()
    env.path.write_bytes(b"damaged")

    assert env.backups.backups_of_file(env.path)[0].path == backup.path
    kept = env.backups.restore_file(backup, env.path)
    assert kept is not None
    assert kept.read_bytes() == b"damaged"
    env.project.open(env.path)
    assert _name(env) == "Home"


def test_a_missing_project_file_is_restored(env: Env) -> None:
    backup = _wait(env.backups.create())
    env.project.close()
    env.path.unlink()
    assert env.backups.restore_file(backup, env.path) is None
    assert env.path.exists()


def _crash_during_write(path: Path) -> bytes:
    """Leave the project file ``path`` half written, with the journal that undoes that write, as a
    crash does. Returns that journal."""
    crashed = path.with_name("crashed")
    journal = Path(f"{path}-journal")
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        # A tiny cache, so SQLite writes to the file before the transaction ends.
        db.execute("PRAGMA cache_size = 5")
        db.execute("CREATE TABLE filler (content TEXT)")
        db.executemany("INSERT INTO filler VALUES (?)", [("a" * 1000,)] * 300)
        db.execute("BEGIN")
        db.execute("UPDATE filler SET content = replace(content, 'a', 'b')")
        shutil.copyfile(path, crashed)
        left = journal.read_bytes()
        db.execute("ROLLBACK")
    crashed.replace(path)
    journal.write_bytes(left)
    return left


@pytest.mark.parametrize("missing", [True, False])
def test_a_journal_left_by_a_crash_does_not_get_into_the_restored_file(
    env: Env, missing: bool
) -> None:
    backup = _wait(env.backups.create())
    env.project.close()
    left = _crash_during_write(env.path)
    if missing:
        env.path.unlink()

    kept = env.backups.restore_file(backup, env.path)
    with closing(sqlite3.connect(env.path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    env.project.open(env.path)
    assert _name(env) == "Home"

    [journal] = env.path.parent.glob("*damaged*-journal")
    assert journal.read_bytes() == left
    assert (kept is None) == missing
    if kept is not None:
        # Beside the old file, which SQLite still restores with it.
        assert journal == Path(f"{kept}-journal")
        with closing(sqlite3.connect(kept)) as db:
            assert db.execute("SELECT count(*) FROM filler").fetchone()[0] == 300
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


@pytest.mark.parametrize("missing", [True, False])
def test_the_journal_is_back_when_the_backup_cannot_be_written(
    env: Env, missing: bool
) -> None:
    backup = _wait(env.backups.create())
    env.project.close()
    left = _crash_during_write(env.path)
    if missing:
        env.path.unlink()
    backup.path.write_bytes(b"no ZIP")
    before = sorted(env.path.parent.iterdir())

    with pytest.raises(BackupError):
        env.backups.restore_file(backup, env.path)
    assert sorted(env.path.parent.iterdir()) == before
    assert Path(f"{env.path}-journal").read_bytes() == left


def test_export_writes_a_project_file_but_not_over_the_open_one(
    env: Env, tmp_path: Path
) -> None:
    backup = _wait(env.backups.create())
    with pytest.raises(BackupError):
        env.backups.export(backup, env.path)
    dest = tmp_path / "exported.xknx"
    env.backups.export(backup, dest)
    with closing(sqlite3.connect(dest)) as db:
        assert db.execute("SELECT name FROM projects").fetchone()[0] == "Home"
    assert env.backups.check(backup) is None


def test_pin_and_delete(env: Env) -> None:
    # One made by hand is never deleted automatically: it is not pinned.
    manual = _wait(env.backups.create())
    with pytest.raises(BackupError):
        env.backups.set_pinned(manual, True)
    assert not env.backups.set_pinned(manual, False).pinned
    env.backups.delete(manual)

    backup = _wait(env.backups.create(kind=KIND_INTERVAL))
    assert env.backups.set_pinned(backup, True).pinned
    assert env.backups.find(str(backup.path)).pinned
    env.backups.delete(backup)
    assert env.made() == []
    with pytest.raises(BackupError):
        env.backups.find(str(backup.path))


def test_old_automatic_backups_are_deleted_after_a_new_one(env: Env) -> None:
    env.backups.set_settings(
        BackupSettings(
            folder=str(env.root), on_close=True, expire_days=10, keep_newest=1
        )
    )
    manual = _wait(env.backups.create())
    for name in ("One", "Two", "Three"):
        env.later(days=20)
        env.project.set_project_name(name)
        env.project.close()
        env.backups.wait_idle(30)
        env.project.open(env.path)
    made = env.made()
    # The manual backup stays; of the automatic ones, the newest (and none younger than ten
    # days) is kept.
    assert [b.info.kind for b in made] == [KIND_CLOSE, KIND_MANUAL]
    assert made[0].info.project_name == "Three"
    assert made[1].path == manual.path


def test_expired_backups_stay_with_expiry_turned_off(env: Env) -> None:
    env.backups.set_settings(
        BackupSettings(folder=str(env.root), on_close=True, expire=False, keep_newest=0)
    )
    for name in ("One", "Two"):
        env.later(days=400)
        env.project.set_project_name(name)
        env.project.close()
        env.backups.wait_idle(30)
        env.project.open(env.path)
    assert len(env.made()) == 2


def test_the_state_key_follows_edits_and_undo(env: Env) -> None:
    first = env.project.state_key()
    assert first == env.project.state_key()
    env.project.set_project_name("Renamed")
    renamed = env.project.state_key()
    assert renamed != first
    env.project.undo()
    assert env.project.state_key() == first
    env.project.set_project_password("secret")
    assert env.project.state_key() != first


# --- the project imported again -----------------------------------------------------------

_KNXPROJ = (
    Path(__file__).resolve().parents[7]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


def _knxproj(dest: Path, name: str) -> Path:
    """The test project named ``name``, as another state of the same project (same GUID)."""
    with (
        zipfile.ZipFile(_KNXPROJ) as source,
        zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for member in source.namelist():
            data = source.read(member)
            if member.endswith("/project.xml"):
                data, changed = re.subn(
                    rb'(<ProjectInformation [^>]*?\bName=")[^"]*',
                    rb"\g<1>" + name.encode(),
                    data,
                )
                assert changed == 1
            archive.writestr(member, data)
    return dest


@pytest.fixture
def imported(env: Env, tmp_path: Path) -> Env:
    """The project imported in its state "First", nothing edited since."""
    env.project.import_knxproj(_knxproj(tmp_path / "first.knxproj", "First"), env.path)
    env.guid = env.project.ensure_guid()
    return env


def _import_second(env: Env, tmp_path: Path) -> None:
    env.later(minutes=5)
    env.project.import_knxproj(
        _knxproj(tmp_path / "second.knxproj", "Second"), env.path
    )
    assert env.project.ensure_guid() == env.guid


def _drop_origin(path: Path) -> None:
    """Make the project file ``path`` one of a version that did not store the origin."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE project_origins")
        db.commit()


def test_two_states_imported_have_different_keys(imported: Env, tmp_path: Path) -> None:
    first = imported.project.state_key()
    _import_second(imported, tmp_path)
    second = imported.project.state_key()
    assert second != first

    # An edit and its undo lead back to the imported state, and so does opening it again.
    imported.project.set_project_name("Edited")
    assert imported.project.state_key() not in (first, second)
    imported.project.undo()
    assert imported.project.state_key() == second
    imported.project.close()
    imported.project.open(imported.path)
    assert imported.project.state_key() == second


def test_restore_keeps_the_state_imported_before(imported: Env, tmp_path: Path) -> None:
    backup = _wait(imported.backups.create())
    _import_second(imported, tmp_path)

    imported.backups.restore(backup)
    assert _name(imported) == "First"
    assert imported.project.state_key() == backup.info.state
    before = next(b for b in imported.made() if b.info.kind == KIND_RESTORE)
    imported.later(minutes=5)
    imported.backups.restore(before)
    assert _name(imported) == "Second"


def test_an_import_is_backed_up_on_close_once(imported: Env, tmp_path: Path) -> None:
    _wait(imported.backups.create())
    imported.later(minutes=1)
    _import_second(imported, tmp_path)
    imported.later(minutes=1)
    imported.backups.set_settings(
        BackupSettings(folder=str(imported.root), on_close=True)
    )
    imported.project.close()
    made = imported.made()
    assert [b.info.kind for b in made] == [KIND_CLOSE, KIND_IMPORT, KIND_MANUAL]
    assert [_saved_name(b, tmp_path) for b in made[:2]] == ["Second", "First"]

    # Opened and closed without a change.
    imported.later(minutes=5)
    imported.project.open(imported.path)
    imported.project.close()
    assert len(imported.made()) == 3
    # The same file imported once more: what it replaces is always kept.
    imported.project.import_knxproj(tmp_path / "second.knxproj", imported.path)
    imported.later(minutes=1)
    imported.project.close()
    kinds = [b.info.kind for b in imported.made()]
    assert kinds[:2] == [KIND_CLOSE, KIND_IMPORT] and len(kinds) == 5


def test_an_import_gets_an_interval_backup(imported: Env, tmp_path: Path) -> None:
    _wait(imported.backups.create())
    imported.later(minutes=1)
    _import_second(imported, tmp_path)
    imported.backups.set_settings(
        BackupSettings(folder=str(imported.root), interval=True, interval_minutes=60)
    )
    imported.backups.tick()
    assert len(imported.made()) == 2
    imported.clock[0] += 61
    imported.later(minutes=61)
    imported.backups.tick()
    made = imported.made()
    assert [b.info.kind for b in made] == [KIND_INTERVAL, KIND_IMPORT, KIND_MANUAL]
    assert _saved_name(made[0], tmp_path) == "Second"


def test_projects_and_backups_of_an_older_version(
    imported: Env, tmp_path: Path
) -> None:
    """Both states were imported by a version that did not store which one it was."""
    _drop_origin(imported.path)
    old = _wait(imported.backups.create())
    _import_second(imported, tmp_path)
    imported.project.close()
    _drop_origin(imported.path)

    # The project is given an origin of its own when opened, and keeps it.
    imported.project.open(imported.path)
    key = imported.project.state_key()
    imported.project.close()
    imported.project.open(imported.path)
    assert imported.project.state_key() == key

    imported.backups.restore(old)
    assert _name(imported) == "First"
    before = next(b for b in imported.made() if b.info.kind == KIND_RESTORE)
    assert before.info.state == key
    imported.later(minutes=5)
    imported.backups.restore(before)
    assert _name(imported) == "Second"
    # The state of the old backup was no longer the newest one, so it was saved too.
    assert _saved_name(imported.made()[0], tmp_path) == "First"


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a user the write protection holds for",
)
def test_a_write_protected_project_without_an_origin_opens(imported: Env) -> None:
    imported.project.close()
    _drop_origin(imported.path)
    imported.path.chmod(0o444)
    try:
        imported.project.open(imported.path)
        assert _name(imported) == "First"
        assert imported.project.state_key()
        assert _errors(imported) == []
        imported.project.close()
    finally:
        imported.path.chmod(0o644)


# --- another program put a file in the place of the open project's ------------------------

_not_on_windows = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows keeps an open file in its place"
)


def _change_and_replace(env: Env) -> str:
    """Rename the project to "Changed", then put its file of before in the place of the open one,
    as a sync service does; returns the state key of the open project."""
    older = env.path.with_name("older.xknx")
    shutil.copyfile(env.path, older)
    env.project.set_project_name("Changed")
    older.replace(env.path)
    assert not env.project.file_in_place
    return env.project.state_key()


def _saved_name(backup: Backup, tmp_path: Path) -> str:
    """The name of the project in the file that ``backup`` holds."""
    file = tmp_path / "saved.xknx"
    extract_project(backup.path, file)
    with closing(sqlite3.connect(file)) as db:
        return db.execute("SELECT name FROM projects").fetchone()[0]


@pytest.fixture
def temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder the temporary files are made in, empty at first."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(service_mod.tempfile, "tempdir", str(folder))
    return folder


@_not_on_windows
def test_a_backup_of_a_replaced_file_holds_the_open_project(
    env: Env, tmp_path: Path, temporary: Path
) -> None:
    state = _change_and_replace(env)
    backup = _wait(env.backups.create())
    assert list(temporary.iterdir()) == []
    assert backup.info.state == state
    assert _saved_name(backup, tmp_path) == "Changed"
    assert env.backups.check(backup) is None


@_not_on_windows
def test_a_backup_of_a_deleted_file_holds_the_open_project(
    env: Env, tmp_path: Path
) -> None:
    env.project.set_project_name("Changed")
    env.path.unlink()
    assert _saved_name(_wait(env.backups.create()), tmp_path) == "Changed"
    assert not env.path.exists()


@_not_on_windows
def test_an_interval_backup_of_a_replaced_file_holds_the_open_project(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copies: list[Path] = []
    copy_to = ProjectService.copy_to

    def counted(project: ProjectService, dest: Path) -> None:
        copies.append(dest)
        copy_to(project, dest)

    monkeypatch.setattr(ProjectService, "copy_to", counted)
    env.backups.set_settings(
        BackupSettings(folder=str(env.root), interval=True, interval_minutes=60)
    )
    env.backups.tick()
    env.backups.wait_idle(30)
    _change_and_replace(env)

    def frames(minutes: int) -> list[Backup]:
        env.later(minutes=minutes)
        env.clock[0] += 61
        for _ in range(3):
            env.backups.tick()
            env.backups.wait_idle(30)
        return env.made()

    # The project is only copied once a backup is due.
    assert frames(10) == []
    assert copies == []
    made = frames(60)
    assert [b.info.kind for b in made] == [KIND_INTERVAL]
    assert _saved_name(made[0], tmp_path) == "Changed"
    assert len(frames(61)) == 1
    assert len(copies) == 1


@_not_on_windows
def test_a_due_interval_backup_is_not_made_of_the_next_project(
    env: Env, tmp_path: Path
) -> None:
    env.backups.set_settings(
        BackupSettings(folder=str(env.root), interval=True, interval_minutes=60)
    )
    env.backups.tick()
    env.backups.wait_idle(30)
    _change_and_replace(env)
    env.later(minutes=61)
    env.clock[0] += 61
    env.backups.tick()
    env.backups.wait_idle(30)
    # Due, but another project is opened before the next frame.
    env.project.new(tmp_path / "other.xknx", name="Other")
    for _ in range(2):
        env.backups.tick()
        env.backups.wait_idle(30)
    assert list_backups(env.root, env.project.ensure_guid()) == []
    assert env.backups.take_finished()[-1].future.exception() is None


@_not_on_windows
def test_another_project_opened_meanwhile_is_not_copied(
    env: Env, tmp_path: Path, temporary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _change_and_replace(env)
    meta = env.backups.meta()
    env.project.new(tmp_path / "other.xknx", name="Other")
    monkeypatch.setattr(env.backups, "meta", lambda: meta)
    monkeypatch.setattr(ProjectService, "file_in_place", False)
    with pytest.raises(BackupError, match="closed"):
        env.backups.create()
    assert list(temporary.iterdir()) == []


@_not_on_windows
def test_a_restore_keeps_the_open_project_of_a_replaced_file(
    env: Env, tmp_path: Path
) -> None:
    backup = _wait(env.backups.create())
    env.later(minutes=5)
    state = _change_and_replace(env)
    env.backups.restore(backup)
    assert _name(env) == "Home"
    before = next(b for b in env.made() if b.info.kind == KIND_RESTORE)
    assert before.info.state == state
    assert _saved_name(before, tmp_path) == "Changed"


@_not_on_windows
def test_restore_keeps_undone_steps_of_a_replaced_file(env: Env) -> None:
    backup = _wait(env.backups.create())
    older = env.path.with_name("older.xknx")
    shutil.copyfile(env.path, older)
    _name_undone(env, "One")
    older.replace(env.path)
    assert not env.project.file_in_place
    env.later(minutes=5)

    env.backups.restore(backup)
    [before] = _before_restore(env)
    env.later(minutes=5)
    env.backups.restore(before)
    env.project.redo()
    assert _name(env) == "One"


@_not_on_windows
def test_a_backup_on_close_of_a_replaced_file_holds_the_open_project(
    env: Env, tmp_path: Path, temporary: Path
) -> None:
    env.backups.set_settings(BackupSettings(folder=str(env.root), on_close=True))
    state = _change_and_replace(env)
    env.project.close()
    (backup,) = env.made()
    assert list(temporary.iterdir()) == []
    assert backup.info.kind == KIND_CLOSE
    assert backup.info.state == state
    assert _saved_name(backup, tmp_path) == "Changed"


@_not_on_windows
def test_save_as_over_the_file_in_its_place_makes_its_backup_on_close(
    env: Env, tmp_path: Path
) -> None:
    env.backups.set_settings(BackupSettings(folder=str(env.root), on_close=True))
    state = _change_and_replace(env)
    env.project.save_as(env.path)
    made = {backup.info.kind: backup for backup in env.made()}
    # The other file, which is replaced, is kept too.
    assert _saved_name(made.pop(KIND_IMPORT), tmp_path) != "Changed"
    ((kind, backup),) = made.items()
    assert kind == KIND_CLOSE
    assert backup.info.state == state
    assert _saved_name(backup, tmp_path) == "Changed"
    assert _name(env) == "Changed"
    assert _errors(env) == []


@_not_on_windows
@pytest.mark.parametrize("deleted", [False, True], ids=["replaced", "deleted"])
def test_no_backup_of_a_file_replaced_while_it_is_copied(
    env: Env, monkeypatch: pytest.MonkeyPatch, deleted: bool
) -> None:
    snapshot = service_mod.snapshot
    older = env.path.with_name("older.xknx")
    shutil.copyfile(env.path, older)
    env.project.set_project_name("Changed")

    def replaced_before(source: Path, *args: Any) -> None:
        os.replace(older, source)
        snapshot(source, *args)
        if deleted:
            source.unlink()

    monkeypatch.setattr(service_mod, "snapshot", replaced_before)
    job = env.backups.create()
    with pytest.raises(BackupError, match=r"home\.xknx was replaced"):
        job.future.result(timeout=60)
    assert env.made() == []


@_not_on_windows
@pytest.mark.parametrize("step", ["folder", "copy"])
def test_a_replaced_file_that_cannot_be_copied_is_reported(
    env: Env, temporary: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    earlier = _wait(env.backups.create())
    # The backup is there a moment before its thread ends, and a tick until then does nothing.
    env.backups.wait_idle(30)
    env.later(minutes=5)

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise (OSError if step == "folder" else sqlite3.OperationalError)("disk full")

    env.backups.set_settings(
        BackupSettings(
            folder=str(env.root), interval=True, interval_minutes=60, on_close=True
        )
    )
    env.backups.tick()
    env.backups.wait_idle(30)
    _change_and_replace(env)
    if step == "copy":
        monkeypatch.setattr(ProjectService, "copy_to", fail)
    else:
        monkeypatch.setattr(service_mod.tempfile, "mkdtemp", fail)
    with pytest.raises(BackupError, match="disk full"):
        env.backups.create()
    if step == "copy":
        # The project is only left in the open connection: it stays open.
        with pytest.raises(BackupError, match="disk full"):
            env.backups.restore(earlier)
        assert _name(env) == "Changed"

    env.later(minutes=61)
    env.clock[0] += 61
    for _ in range(2):
        env.backups.tick()
        env.backups.wait_idle(30)
    interval = env.backups.take_finished()[-1]
    assert interval.kind == KIND_INTERVAL
    assert isinstance(interval.future.exception(), BackupError)

    env.project.close()
    assert _errors(env)[-1] == "backup failed"
    (close,) = env.backups.take_finished()
    assert close.kind == KIND_CLOSE
    assert isinstance(close.future.exception(), BackupError)
    assert [b.path for b in env.made()] == [earlier.path]
    assert list(temporary.iterdir()) == []


@pytest.mark.parametrize("step", ["folder", "copy", "read"])
def test_the_project_closes_when_its_backup_cannot_be_prepared(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    env.backups.set_settings(BackupSettings(folder=str(env.root), on_close=True))
    if step == "folder":
        monkeypatch.setattr(service_mod.tempfile, "mkdtemp", fail)
    elif step == "copy":
        monkeypatch.setattr(service_mod.shutil, "copyfile", fail)
    else:
        monkeypatch.setattr(ProjectService, "state_key", fail)
    env.project.close()
    assert not env.project.is_open
    (job,) = env.backups.take_finished()
    assert (job.kind, job.project, job.folder) == (KIND_CLOSE, env.path, env.root)
    assert "disk full" in str(job.future.exception())
    (logged,) = [r for r in env.log.get_records() if r.event == "backup failed"]
    assert "disk full" in logged.payload["error"]
    assert logged.payload["project"] == str(env.path)
    monkeypatch.undo()
    # Nothing of it is left open: another project can be used.
    env.project.new(tmp_path / "other.xknx")
    env.project.create_group_address(address="1/2/3", name="works")


@pytest.mark.parametrize("kind", [KIND_INTERVAL, KIND_RESTORE])
def test_every_failed_automatic_backup_is_logged_once_with_its_reason(
    env: Env, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    earlier = _wait(env.backups.create())
    env.backups.wait_idle(30)
    env.project.create_group_address(address="1/2/3", name="new")
    monkeypatch.setattr(service_mod, "check_project_file", _damaged_after(kind))
    if kind == KIND_INTERVAL:
        env.backups.set_settings(BackupSettings(folder=str(env.root), interval=True))
        env.backups.tick()
        env.backups.wait_idle(30)
        env.later(minutes=61)
        env.clock[0] += 61
        env.backups.tick()
        env.backups.wait_idle(30)
    else:
        with pytest.raises(BackupError, match="page 7"):
            env.backups.restore(earlier)
    (logged,) = [r.payload for r in env.log.get_records() if r.level == "error"]
    assert (logged["kind"], logged["error"]) == (kind, "page 7 is damaged")
    assert (logged["project"], logged["folder"]) == (str(env.path), str(env.root))


def _damaged_after(kind: str) -> Callable[[Path], str | None]:
    """A check of project files that finds the open project damaged; a restore checks the backup
    first."""
    answers = iter([None] if kind == KIND_RESTORE else [])
    return lambda _path: next(answers, "page 7 is damaged")


# --- changes that are stored directly, not as an undo step -------------------------------

_PASSWORD = "project password"
_TUNNEL = "M-1_A-1_BI-1"


@dataclass
class SecureEnv:
    """A project with a securely commissioned KNX IP Secure device, linked to a group address
    that has no key yet."""

    env: Env
    device_id: int

    @property
    def project(self) -> ProjectService:
        return self.env.project

    @property
    def device(self) -> Device:
        # Its product is not in the catalog, so the project builds no device for it.
        return cast(Device, SimpleNamespace(node_id=self.device_id))

    def core(self) -> tuple[CoreProjectService, str]:
        project = self.project
        assert project._pid is not None
        return project._svc, project._pid

    def secrets(self) -> tuple[str | None, str | None, str | None, bool]:
        svc, pid = self.core()
        secrets = svc.ip_secrets(pid, self.device_id)
        tunnel = secrets.bus_interfaces[0]
        return (
            secrets.device_authentication_code,
            secrets.management_password,
            tunnel.password,
            tunnel.secure,
        )

    def turn_on(self, **settings: Any) -> None:
        self.env.backups.set_settings(
            BackupSettings(folder=str(self.env.root), **settings)
        )

    def reopen(self) -> None:
        self.project.close()
        self.env.backups.wait_idle(30)
        self.env.later(hours=1)
        self.project.open(self.env.path, _PASSWORD)


@pytest.fixture
def secure(env: Env) -> SecureEnv:
    project = env.project
    project.set_project_password(_PASSWORD)
    assert project._pid is not None
    svc, pid = project._svc, project._pid
    area = svc.create_area(pid, 0, 2, "Area")
    line = svc.create_line(pid, area, 1, "Line")
    segment = next(
        entry.segments[0].id
        for found in svc.topology(pid, 0).areas
        for entry in found.lines
        if entry.id == line
    )
    device = svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=5,
        name="IP interface",
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[("M-1_A-1_O-1_R-1", None)],
    )
    svc.ensure_ip_secrets(pid, device, [_TUNNEL])
    svc.set_secure_commissioning(pid, device, True)
    com_object = next(
        c.id for d in svc.devices(pid) if d.id == device for c in d.com_objects
    )
    address = svc.create_group_address(pid, 0, 0x0901, "Secured")
    svc.link_com_object(pid, com_object, address)
    project._bump()
    return SecureEnv(env, device)


def _set_ip(**settings: Any) -> Callable[[SecureEnv], None]:
    return lambda s: s.project.set_ip_secure_settings(s.device, **settings)


def _make_group_keys(s: SecureEnv) -> None:
    svc, pid = s.core()
    assert svc.secured_group_keys(pid)


_DIRECT_CHANGES = {
    "authentication code": _set_ip(authentication_code="new-code"),
    "commissioning password": _set_ip(commissioning_password="new-commissioning"),
    "tunnel password": _set_ip(interface_password=(_TUNNEL, "new-tunnel")),
    "secure tunnelling": _set_ip(secure_tunnelling=False),
    "backbone security on": lambda s: s.project.set_backbone_security("On"),
    "backbone security off": lambda s: s.project.set_backbone_security("Off"),
    "coupler blocking": lambda s: s.project.set_unicast_broadcast_blocking(
        s.device, "On"
    ),
    # Made when first needed, without a new revision of the project.
    "group address keys": _make_group_keys,
}

_direct_change = pytest.mark.parametrize(
    "change", _DIRECT_CHANGES.values(), ids=_DIRECT_CHANGES.keys()
)


@_direct_change
def test_a_change_without_an_undo_step_is_backed_up_on_close(
    secure: SecureEnv, change: Callable[[SecureEnv], None]
) -> None:
    secure.turn_on(on_close=True)
    secure.reopen()
    assert len(secure.env.made()) == 1

    before = secure.project.state_key()
    change(secure)
    changed = secure.project.state_key()
    assert changed != before
    secure.reopen()
    made = secure.env.made()
    assert [b.info.kind for b in made] == [KIND_CLOSE, KIND_CLOSE]
    assert made[0].info.state == changed

    # Opened again, the same file has the same key: no further backup.
    assert secure.project.state_key() == changed
    secure.reopen()
    assert len(secure.env.made()) == 2


@_direct_change
def test_a_change_without_an_undo_step_gets_an_interval_backup(
    secure: SecureEnv, change: Callable[[SecureEnv], None]
) -> None:
    env = secure.env
    secure.turn_on(interval=True, interval_minutes=60)
    env.backups.tick()
    env.backups.wait_idle(30)

    def after_an_hour() -> int:
        env.later(minutes=61)
        env.clock[0] += 61
        env.backups.tick()
        return len(env.made())

    assert after_an_hour() == 1
    assert after_an_hour() == 1
    change(secure)
    assert after_an_hour() == 2
    assert after_an_hour() == 2


def test_ip_secure_values_are_kept_before_a_restore(secure: SecureEnv) -> None:
    env = secure.env
    old = secure.secrets()
    backup = _wait(env.backups.create())
    env.later(minutes=5)
    secure.project.set_ip_secure_settings(
        secure.device,
        authentication_code="new-code",
        commissioning_password="new-commissioning",
        interface_password=(_TUNNEL, "new-tunnel"),
        secure_tunnelling=False,
    )
    secure.project.set_backbone_security("On")
    svc, pid = secure.core()
    backbone_key = svc.ip_backbone_key(pid)
    assert backbone_key is not None

    env.backups.restore(backup)
    svc, pid = secure.core()
    assert secure.secrets() == old
    assert svc.ip_backbone_key(pid) is None
    before = next(b for b in env.made() if b.info.kind == KIND_RESTORE)

    env.later(minutes=5)
    env.backups.restore(before)
    svc, pid = secure.core()
    assert secure.secrets() == ("new-code", "new-commissioning", "new-tunnel", False)
    assert svc.ip_backbone_key(pid) == backbone_key


def test_the_state_key_is_the_same_after_undoing_secure_commissioning(
    secure: SecureEnv,
) -> None:
    svc, pid = secure.core()
    svc.set_tool_key_loaded(pid, secure.device_id, bytes(range(16)))
    secure.project._bump()
    before = secure.project.state_key()
    svc.set_secure_commissioning(pid, secure.device_id, False)
    secure.project._bump()
    assert secure.project.state_key() != before
    secure.project.undo()
    assert secure.project.state_key() == before


def test_a_backup_and_the_log_name_no_secret(secure: SecureEnv) -> None:
    secure.project.set_ip_secure_settings(
        secure.device, authentication_code="new-code", secure_tunnelling=True
    )
    secure.project.set_backbone_security("On")
    svc, pid = secure.core()
    backbone_key = svc.ip_backbone_key(pid)
    assert backbone_key is not None
    backup = _wait(secure.env.backups.create())

    assert re.fullmatch(r"[0-9a-f]{64}", backup.info.state)
    with zipfile.ZipFile(backup.path) as archive:
        described = archive.read("backup.json").decode()
    logged = " ".join(f"{r.event} {r.payload}" for r in secure.env.log.get_records())
    code, commissioning, tunnel, _secure = secure.secrets()
    keys = (base64.b64encode(backbone_key).decode(), backbone_key.hex())
    for secret in (code, commissioning, tunnel, *keys, "enc1:"):
        assert secret
        assert secret not in described
        assert secret not in logged
