"""A good backup restored over an open project whose file is damaged. Only made-up projects."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from editor_gui.plugins.backups.tests import service_support
from editor_gui.plugins.backups.tests.service_support import Env, _errors, _wait
from xknxeditor.app.plugins.backups.service import ProjectDamaged
from xknxeditor.app.plugins.backups.store import (
    Backup,
    BackupError,
    check_project_file,
)
from xknxeditor.app.plugins.backups.tests.damage import (
    damage,
    empty_table,
    halve_page,
)
from xknxeditor.app.plugins.backups.tests.secure_device import (
    PASSWORD,
    _add,
    add_device,
    give_key,
    held,
)
from xknxeditor.app.plugins.project import local_copy
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import ProjectService as CoreProjectService

env = service_support.env

# Its first page can be damaged without keeping the project from being opened.
_TABLE = "function_group_addresses"


def _name(env: Env) -> str:
    info = env.project.get_project_metadata()
    assert info is not None
    return info.name


def _changed_and_damaged(env: Env, table: str = _TABLE) -> tuple[Backup, bytes]:
    """A backup, and the project with a change since and a damaged page, open again."""
    backup = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    return backup, _damaged(env, table)


def _damaged(env: Env, table: str = _TABLE) -> bytes:
    password = env.project.project_password
    env.project.close()
    content = damage(env.path, table)
    env.project.open(env.path, password)
    env.later(minutes=5)
    # Opening can store something in it.
    return env.path.read_bytes() if table != _TABLE else content


def _question(env: Env, backup: Backup) -> ProjectDamaged:
    with pytest.raises(ProjectDamaged) as asked:
        env.backups.restore(backup)
    return asked.value


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.glob("*.xknx")}


def test_asked_and_restored_with_the_damaged_file_kept(env: Env) -> None:
    backup, damaged = _changed_and_damaged(env)
    question = _question(env, backup)
    assert (question.path, question.keys_lost) == (env.path, [])
    # Without the yes nothing has changed.
    assert _name(env) == "Changed"
    assert _files(env.path.parent) == {env.path.name: damaged}
    assert [b.path for b in env.made()] == [backup.path]

    done = env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)

    assert _name(env) == "Home"
    assert env.project.path == env.path
    assert done.kept.parent == env.path.parent
    assert done.kept.name.startswith("home (damaged ")
    assert done.kept.read_bytes() == damaged
    assert check_project_file(env.path) is None
    assert [b.path for b in env.made()] == [backup.path]
    # From now on as any other project.
    env.project.set_project_name("Later")
    env.later(minutes=5)
    env.backups.restore(backup)
    assert [b.info.kind for b in env.made()] == ["restore", "manual"]


def test_asked_also_when_the_backup_has_the_same_state(env: Env) -> None:
    """The damaged file would be gone without a word."""
    backup = _wait(env.backups.create())
    damaged = _damaged(env)
    question = _question(env, backup)
    done = env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)
    assert done.kept.read_bytes() == damaged


def test_the_state_of_the_damaged_project_cannot_be_told(env: Env) -> None:
    """Its backups are still found and restored."""
    backup, _content = _changed_and_damaged(env, "project_origins")
    with pytest.raises(Exception, match="malformed"):
        env.project.state_key()
    assert [b.path for b in env.backups.list_now()] == [backup.path]
    question = _question(env, backup)
    env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)
    assert _name(env) == "Home"


def test_a_damaged_backup_changes_nothing(env: Env) -> None:
    backup, damaged = _changed_and_damaged(env)
    backup.path.write_bytes(backup.path.read_bytes()[:-200])
    with pytest.raises(BackupError):
        env.backups.restore(backup)
    with pytest.raises(BackupError):
        env.backups.restore_over_damaged(backup)
    assert _name(env) == "Changed"
    assert _files(env.path.parent) == {env.path.name: damaged}


def _full(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_the_damaged_file_stays_when_the_disk_is_full(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, damaged = _changed_and_damaged(env)
    with monkeypatch.context() as patch:
        patch.setattr(local_copy.shutil, "copyfile", _full)
        with pytest.raises(BackupError, match="No space left"):
            env.backups.restore_over_damaged(backup)
    assert (_name(env), env.project.path) == ("Changed", env.path)
    assert _files(env.path.parent) == {env.path.name: damaged}
    assert _errors(env) == ["project not restored"]


def test_the_damaged_file_returns_when_the_backup_cannot_take_its_place(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It has its other name already then."""
    backup, damaged = _changed_and_damaged(env)
    real = os.replace

    def fail(src: Path, dst: Path) -> None:
        if ".writeback-" in str(src):
            assert not env.path.exists()
            raise OSError("in use")
        real(src, dst)

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(BackupError, match="in use"):
        env.backups.restore_over_damaged(backup)
    assert _name(env) == "Changed"
    assert _files(env.path.parent) == {env.path.name: damaged}


def test_the_damaged_file_returns_when_the_backup_does_not_open(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, damaged = _changed_and_damaged(env)
    real = CoreProjectService.open
    failed: list[int] = []

    def once(self: CoreProjectService, *args: object, **kwargs: object) -> str:
        if not failed:
            failed.append(1)
            raise ValueError("not readable")
        return real(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(CoreProjectService, "open", once)
    with pytest.raises(BackupError, match="not readable"):
        env.backups.restore_over_damaged(backup)
    assert _name(env) == "Changed"
    assert _files(env.path.parent) == {env.path.name: damaged}


def test_an_undamaged_project_is_not_replaced_this_way(env: Env) -> None:
    backup = _wait(env.backups.create())
    with pytest.raises(BackupError, match="not damaged"):
        env.backups.restore_over_damaged(backup)
    assert not env.project.file_damaged()
    env.project.close()
    assert not env.project.file_damaged()


def test_a_locked_file_is_not_damaged(env: Env) -> None:
    with closing(sqlite3.connect(env.path)) as other:
        other.execute("BEGIN EXCLUSIVE")
        assert not env.project.file_damaged()


# --- KNX Secure keys ----------------------------------------------------------


@pytest.mark.parametrize("table", [_TABLE, "device_loads"])
def test_a_key_loaded_since_is_kept(env: Env, table: str) -> None:
    """Also when the damaged file does not tell what else was loaded."""
    give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    if table == "device_loads":
        # The table of an earlier restore.
        give_key(env.project, env.path)
        env.later(minutes=5)
        env.backups.restore(backup)
        env.backups.wait_idle(30)
    key = give_key(env.project, env.path)
    _damaged(env, table)
    question = _question(env, backup)
    assert question.keys_lost == []
    env.backups.restore_over_damaged(backup, without_keys=[])
    assert held(env.project)[0] == key
    told = [r.event for r in env.log.get_records() if r.level == "warning"]
    unread = "what the devices hold could not be read from the damaged project"
    assert (unread in told) == (table != _TABLE)
    assert all(key not in str(record) for record in env.log.get_records())


def test_the_key_of_a_device_the_backup_does_not_have(env: Env) -> None:
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    damaged = _damaged(env)
    lost = _question(env, backup).keys_lost
    assert lost is not None
    assert [d.name for d in lost] == ["Sensor"]
    # Not without saying yes to that.
    with pytest.raises(ProjectDamaged) as again:
        env.backups.restore_over_damaged(backup)
    assert again.value.keys_lost == lost
    assert key not in str(again.value)
    assert held(env.project) == [key]

    done = env.backups.restore_over_damaged(backup, without_keys=lost)
    assert env.project.unloaded_devices == []
    # The only place that has the key now.
    assert done.kept.read_bytes() == damaged
    env.project.open(done.kept, PASSWORD)
    assert held(env.project) == [key]


def test_a_key_noted_while_the_project_closes(env: Env) -> None:
    """A download cut off by the restore notes the key it had sent."""
    give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    _damaged(env)
    noted: list[int] = []

    def note() -> None:
        if noted:
            return
        core, pid = env.project._svc, env.project.pid
        assert pid is not None
        noted.append(_add(core, pid, "New"))
        core.set_secure_commissioning(pid, noted[0], True)
        core.set_tool_key_loaded(pid, noted[0], b"0123456789abcdef")

    env.project.subscribe("closing", note)
    with pytest.raises(ProjectDamaged) as asked:
        env.backups.restore_over_damaged(backup)
    assert asked.value.keys_lost is not None
    assert [d.name for d in asked.value.keys_lost] == ["New"]
    assert list(_files(env.path.parent)) == [env.path.name]
    env.backups.restore_over_damaged(backup, without_keys=asked.value.keys_lost)
    assert [d.name for d in env.project.unloaded_devices] == ["Sensor"]


def test_the_keys_cannot_be_read(env: Env) -> None:
    before = give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    give_key(env.project, env.path)
    env.later(minutes=5)
    # It could not be opened any more, but it is open.
    damaged = damage(env.path, "devices")
    assert _question(env, backup).keys_lost is None
    with pytest.raises(ProjectDamaged):
        env.backups.restore_over_damaged(backup)
    assert _files(env.path.parent) == {env.path.name: damaged}

    done = env.backups.restore_over_damaged(backup, without_keys=None)
    assert done.kept.read_bytes() == damaged
    assert held(env.project) == [before]
    told = [r.event for r in env.log.get_records() if r.level == "warning"]
    assert "the keys could not be read from the damaged project" in told


def _many_devices(env: Env) -> Backup:
    """Devices on several pages: "First" has another key than in the backup returned, which does not
    have "Middle" and "Last" at all."""
    give_key(env.project, env.path, "First")
    backup = _wait(env.backups.create())
    add_device(env.project, env.path, *(f"Plain {i}" for i in range(34)))
    give_key(env.project, env.path, "Middle")
    add_device(env.project, env.path, *(f"Plain {i}" for i in range(34, 60)))
    give_key(env.project, env.path, "Last")
    return backup


def test_devices_missing_without_an_error(env: Env) -> None:
    """A page of the devices that was written only in part: SQLite returns fewer of them."""
    backup = _many_devices(env)
    key = give_key(env.project, env.path, "First")
    env.later(minutes=5)
    damaged = halve_page(env.path, "devices", "Middle")
    question = _question(env, backup)
    assert question.keys_lost is None
    assert [d.name for d in question.keys_known_lost] == ["Last"]
    # The devices that could be read are not all.
    with pytest.raises(ProjectDamaged):
        env.backups.restore_over_damaged(backup, without_keys=question.keys_known_lost)
    assert _files(env.path.parent) == {env.path.name: damaged}

    done = env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)
    assert done.kept.read_bytes() == damaged
    assert [d.name for d in env.project.unloaded_devices] == ["First"]
    assert held(env.project, "First")[0] == key


def test_a_changed_key_missing_without_an_error(env: Env) -> None:
    """The backup has the device, but only its key from before."""
    backup = _many_devices(env)
    give_key(env.project, env.path, "First")
    env.later(minutes=5)
    halve_page(env.path, "devices", "First")
    question = _question(env, backup)
    assert question.keys_lost is None
    assert [d.name for d in question.keys_known_lost] == ["Middle", "Last"]


def test_no_device_left_without_an_error(env: Env) -> None:
    before = give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    give_key(env.project, env.path)
    give_key(env.project, env.path, "New")
    env.later(minutes=5)
    damaged = empty_table(env.path, "devices")
    question = _question(env, backup)
    assert (question.keys_lost, question.keys_known_lost) == (None, [])
    done = env.backups.restore_over_damaged(backup, without_keys=None)
    assert done.kept.read_bytes() == damaged
    assert held(env.project) == [before]


@pytest.mark.parametrize("table", [_TABLE, "group_addresses"])
def test_another_damaged_table_leaves_the_exact_devices(env: Env, table: str) -> None:
    backup = _many_devices(env)
    env.later(minutes=5)
    damage(env.path, table)
    question = _question(env, backup)
    assert question.keys_lost is not None
    assert [d.name for d in question.keys_lost] == ["Middle", "Last"]
    env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)
    assert [d.name for d in env.project.unloaded_devices] == ["First"]


def test_keys_not_read_for_another_reason_are_no_question(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, damaged = _changed_and_damaged(env)

    def fail(*_args: object) -> None:
        error = sqlite3.OperationalError("database or disk is full")
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        raise error

    monkeypatch.setattr(CoreProjectService, "keys_lost_by", fail)
    with pytest.raises(BackupError, match="disk is full"):
        env.backups.restore(backup)
    with pytest.raises(BackupError, match="disk is full"):
        env.backups.restore_over_damaged(backup, without_keys=None)
    assert _files(env.path.parent) == {env.path.name: damaged}


# --- where the file is --------------------------------------------------------


def test_the_damaged_project_of_a_deleted_file_is_kept(env: Env) -> None:
    """Only the open connection still reads it."""
    backup, _content = _changed_and_damaged(env)
    try:
        env.path.unlink()
    except PermissionError:
        pytest.skip("an open file cannot be deleted here")
    question = _question(env, backup)
    done = env.backups.restore_over_damaged(backup, without_keys=question.keys_lost)
    assert _name(env) == "Home"
    with closing(sqlite3.connect(done.kept)) as db:
        assert db.execute("SELECT name FROM projects").fetchone()[0] == "Changed"
    assert check_project_file(done.kept) is not None


@pytest.fixture
def net(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project on a network drive, with a local copy."""
    folder, copies = tmp_path / "net", tmp_path / "copies"
    folder.mkdir()
    copies.mkdir()
    monkeypatch.setattr(ProjectService, "_mirror_dir", lambda _self: copies)

    def needs(_self: object, path: Path) -> bool:
        return path.parent == folder

    monkeypatch.setattr(ProjectService, "_needs_mirror", needs)
    env.project.close()
    home = folder / "house.xknx"
    env.project.new(home, name="Home")
    env.guid = env.project.ensure_guid()
    return home


@pytest.mark.parametrize("fails", [False, True])
def test_on_a_network_drive(
    env: Env, net: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    backup = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    working = env.project.working_path
    assert working is not None and working != net
    before = net.read_bytes() if net.exists() else None
    damaged = damage(working, _TABLE)
    env.later(minutes=5)
    question = _question(env, backup)
    assert question.path == net
    if fails:
        real = shutil.copyfile

        def full(src: Path, dst: Path) -> object:
            return _full() if Path(dst).parent == working.parent else real(src, dst)

        with monkeypatch.context() as patch:
            patch.setattr(local_copy.shutil, "copyfile", full)
            with pytest.raises(BackupError, match="No space left"):
                env.backups.restore_over_damaged(backup)
        assert _name(env) == "Changed"
        assert working.read_bytes() == damaged
        assert [p for p in net.parent.iterdir() if p != net] == []
        return

    done = env.backups.restore_over_damaged(backup)

    # The damaged local copy, not the file on the drive.
    assert done.kept.parent == net.parent
    assert done.kept.read_bytes() == damaged
    assert (net.read_bytes() if net.exists() else None) == before
    assert (env.project.path, env.project.working_path) == (net, working)
    assert _name(env) == "Home"
    env.project.close()
    assert check_project_file(net) is None
    with closing(sqlite3.connect(net)) as db:
        assert db.execute("SELECT name FROM projects").fetchone()[0] == "Home"


def test_on_a_network_drive_that_is_gone(env: Env, net: Path) -> None:
    backup = _wait(env.backups.create())
    env.project.set_project_name("Changed")
    working = env.project.working_path
    assert working is not None
    damaged = damage(working, _TABLE)
    net.parent.rename(net.parent.with_name("away"))
    done = env.backups.restore_over_damaged(backup)
    assert done.kept.parent == working.parent
    assert done.kept.read_bytes() == damaged
    assert _name(env) == "Home"
