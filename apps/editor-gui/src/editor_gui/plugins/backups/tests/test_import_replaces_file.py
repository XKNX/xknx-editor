"""An import or a new project that replaces a project file saves the project in it as a backup first."""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import zipfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.backups.strings import S
from editor_gui.plugins.backups.tests.service_support import Env, _wait
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_IMPORT,
    KIND_MANUAL,
    KIND_RESTORE,
    KINDS,
    Backup,
    list_backups,
)
from xknxeditor.app.plugins.backups.tests.damage import damage
from xknxeditor.app.plugins.backups.tests.secure_device import (
    SERIAL_NUMBERS,
    scan_certificates,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.project_file import KeysLost
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj import ProjectPasswordRequired, ProjectStorageError

_KNXPROJ = (
    Path(__file__).resolve().parents[7]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)

# Puts another project into the file it is given.
Import = Callable[[Env, Path], None]


def _knxproj(env: Env, dest: Path) -> None:
    env.project.import_knxproj(_KNXPROJ, dest)


def _ga_table(env: Env, dest: Path) -> None:
    source = env.path.with_name("table.csv")
    source.write_text("Name;Address\nLamp;1/0/1\n", encoding="utf-8")
    env.project.import_ga_export(source, dest)


def _new(env: Env, dest: Path) -> None:
    env.project.new(dest)


@pytest.fixture(params=[_knxproj, _ga_table, _new])
def do_import(request: pytest.FixtureRequest) -> Import:
    return request.param


def _work(env: Env, count: int = 25) -> None:
    for number in range(count):
        env.project.create_group_address(f"9/1/{number + 1}", f"mine {number}")


def _mine(project: ProjectService) -> int:
    return sum(ga.name.startswith("mine") for ga in project.group_addresses)


def _replaced(env: Env) -> list[Backup]:
    env.backups.wait_idle(30)
    return [b for b in env.backups.list_now() if b.info.kind == KIND_IMPORT]


def _files(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir() if p.is_file()}


@pytest.mark.parametrize("opened", [True, False])
def test_the_project_replaced_is_a_backup_that_can_be_restored(
    env: Env, do_import: Import, opened: bool
) -> None:
    """The case of the issue. Automatic backups are off."""
    env.project.close()
    env.path.unlink()
    _knxproj(env, env.path)
    _work(env)
    env.project.undo()
    if not opened:
        env.project.close()
    do_import(env, env.path)

    assert _mine(env.project) == 0
    [backup] = _replaced(env)
    assert backup.automatic and not backup.pinned
    assert env.backups.of_open_file(backup)
    assert env.project.replaced_backups == (backup.path,)
    # The list of the window, read in the background, has it too.
    env.backups.backups()
    env.backups.wait_idle(30)
    assert backup.path in [b.path for b in env.backups.backups()]
    assert env.backups.folder() == backup.path.parent
    [(level, text)] = env.project.take_notices()
    assert level == "success"
    assert str(backup.path) in text and "File > Backups" in text

    env.later(minutes=1)
    env.backups.restore(env.backups.find(str(backup.path)))
    assert _mine(env.project) == 24
    # The step that was undone is there as well.
    env.project.redo()
    assert _mine(env.project) == 25


def test_undone_steps_are_kept_although_a_backup_has_the_same_state(
    env: Env, do_import: Import
) -> None:
    _wait(env.backups.create())
    env.later(minutes=1)
    _work(env, 1)
    env.project.undo()
    do_import(env, env.path)
    [backup] = _replaced(env)
    env.backups.restore(backup)
    env.project.redo()
    assert _mine(env.project) == 1


def test_with_backups_on_close_there_is_one_backup(env: Env, do_import: Import) -> None:
    env.backups.set_settings(BackupSettings(str(env.root), on_close=True))
    _work(env, 1)
    do_import(env, env.path)
    assert [b.info.kind for b in env.backups.list_now()] == [KIND_IMPORT]
    # The next close makes one again.
    env.project.close()
    env.backups.wait_idle(30)
    every = [b for folder in env.root.iterdir() for b in folder.glob("*.zip")]
    assert len(every) == 2


def test_another_open_project_gets_its_backup_on_close(
    env: Env, do_import: Import
) -> None:
    other = env.path.with_name("other.xknx")
    env.project.save_as(other)
    env.backups.set_settings(BackupSettings(str(env.root), on_close=True))
    do_import(env, env.path)
    env.backups.wait_idle(30)
    kinds = {b.info.source: b.info.kind for b in list_backups(env.root, env.guid)}
    assert kinds == {str(env.path): KIND_IMPORT, str(other): KIND_CLOSE}


@pytest.mark.parametrize("opened", [True, False])
def test_without_a_backup_nothing_is_replaced(
    env: Env, tmp_path: Path, do_import: Import, opened: bool
) -> None:
    _work(env, 1)
    if not opened:
        env.project.close()
    before = env.path.read_bytes()
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    env.backups.set_settings(BackupSettings(str(blocked)))
    with pytest.raises(ProjectStorageError, match="was not replaced") as error:
        do_import(env, env.path)
    assert str(blocked) in str(error.value)
    assert env.project.is_open == opened
    if opened:
        assert _mine(env.project) == 1
        env.project.close()
    assert env.path.read_bytes() == before
    assert not [name for name in _files(tmp_path) if ".tmp" in name]
    assert env.project.replaced_backups == ()
    assert env.project.take_notices() == []
    # The import tells it, not a second message about a failed backup.
    assert env.backups.take_finished() == []


def test_a_project_with_a_password_is_kept(env: Env, do_import: Import) -> None:
    _work(env, 2)
    env.project.set_project_password("secret")
    env.project.close()
    do_import(env, env.path)
    [backup] = _replaced(env)
    with pytest.raises(ProjectPasswordRequired):
        env.backups.restore(backup)
    env.backups.restore(backup, "secret")
    assert _mine(env.project) == 2


def _other_knxproj(path: Path, old: str, new: str) -> Path:
    """The project of the fixture with another name for something in it."""
    with zipfile.ZipFile(_KNXPROJ) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name.startswith("P-"):
                data = data.replace(old.encode(), new.encode())
            target.writestr(name.replace(old, new), data)
    return path


def _load(project: ProjectService, serial: str, key: bytes | None) -> int:
    [device] = project.devices
    project.set_device_commissioning(
        device.node_id,
        serial_number=serial,
        download=True,
        application_program_loaded=True,
        parameters_loaded=True,
    )
    if key:
        project.set_tool_key_loaded(device, key)
    return device.node_id


# Another project, and a newer export of the same one, whose only device is another one.
@pytest.mark.parametrize("change", [("P-01D2", "P-01D3"), ("_DI-1", "_DI-2")])
@pytest.mark.parametrize("password", ["secret", None], ids=["password", "none"])
def test_a_restored_project_gets_nothing_of_the_devices_of_the_imported_one(
    env: Env, change: tuple[str, str], password: str | None
) -> None:
    """The devices of both have the same number in the project file."""
    env.project.close()
    env.path.unlink()
    _knxproj(env, env.path)
    if password:
        env.project.set_project_password(password)
    key = b"\x11" * 16 if password else None
    mine = _load(env.project, "APoSNFZ4", key)

    other = _other_knxproj(env.path.with_name("other.knxproj"), *change)
    env.project.import_knxproj(other, env.path)
    env.project.set_project_password("other")
    assert _load(env.project, "APqHZUMh", b"\x22" * 16) == mine

    [backup] = _replaced(env)
    env.later(minutes=1)
    # The key of the other device cannot be kept, so the user is asked first.
    with pytest.raises(KeysLost) as asked:
        env.backups.restore(backup, password)
    assert [device.node_id for device in asked.value.devices] == [mine]
    env.backups.restore(backup, password, without_keys=asked.value.devices)
    [device] = env.project.devices
    info = env.project.get_device_info(mine)
    assert info is not None and info.serial_number == "APoSNFZ4"
    keys = env.project.device_keys(device)
    assert (keys.held if keys else ()) == ((key,) if key else ())
    assert bool(env.project.project_password) is bool(password)


def test_the_key_of_a_device_removed_since_the_import_is_asked_about(env: Env) -> None:
    env.project.close()
    env.path.unlink()
    _knxproj(env, env.path)
    other = _other_knxproj(env.path.with_name("other.knxproj"), "P-01D2", "P-01D3")
    env.project.import_knxproj(other, env.path)
    env.project.set_project_password("other")
    device = _load(env.project, "APqHZUMh", b"\x22" * 16)
    env.project.remove_device(device)

    [backup] = _replaced(env)
    env.later(minutes=1)
    with pytest.raises(KeysLost) as asked:
        env.backups.restore(backup)
    assert [lost.node_id for lost in asked.value.devices] == [device]
    assert env.project.devices == []
    env.backups.restore(backup, without_keys=asked.value.devices)
    assert len(env.project.devices) == 1
    # Nothing else has the key now, so the state with it is kept for good.
    [before] = [b for b in env.backups.list_now() if b.info.kind == KIND_RESTORE]
    assert before.pinned


def test_the_certificates_of_an_imported_project_are_asked_about(env: Env) -> None:
    env.project.close()
    env.path.unlink()
    _knxproj(env, env.path)
    other = _other_knxproj(env.path.with_name("other.knxproj"), "P-01D2", "P-01D3")
    env.project.import_knxproj(other, env.path)
    scan_certificates(env.project)

    [backup] = _replaced(env)
    env.later(minutes=1)
    with pytest.raises(KeysLost) as asked:
        env.backups.restore(backup)
    assert [lost.label for lost in asked.value.devices] == list(SERIAL_NUMBERS)
    env.backups.restore(backup, without_keys=asked.value.devices)
    # Nothing of the other project, not its password either.
    assert env.project.device_certificate_list() == []
    assert env.project.project_password is None
    [before] = [b for b in env.backups.list_now() if b.info.kind == KIND_RESTORE]
    assert before.pinned


def test_the_question_does_not_name_the_device_that_has_the_id_now(env: Env) -> None:
    env.project.close()
    env.path.unlink()
    _knxproj(env, env.path)
    other = _other_knxproj(env.path.with_name("other.knxproj"), "P-01D2", "P-01D3")
    env.project.import_knxproj(other, env.path)
    env.project.set_project_password("other")
    device = _load(env.project, "APqHZUMh", b"\x22" * 16)
    [node] = env.project.devices
    env.project.set_device_name(device, node.name, "")
    env.project.remove_device(device)
    env.project.add_device("P-1", None, "Newcomer", None)
    # Without product data.
    assert [d.node_id for d in env.project.unloaded_devices] == [device]

    [backup] = _replaced(env)
    with pytest.raises(KeysLost) as asked:
        env.backups.restore(backup)
    [lost] = asked.value.devices
    assert (lost.name, lost.individual_address) == ("", "")
    assert lost.serial_number
    assert lost.id_reused


@pytest.mark.parametrize("older", [False, True], ids=["no number", "older version"])
def test_a_project_without_a_number_is_kept(
    env: Env, do_import: Import, older: bool
) -> None:
    _work(env, 2)
    env.project.close()
    with closing(sqlite3.connect(env.path)) as db:
        db.execute("UPDATE projects SET guid = ''")
        if older:
            db.execute("ALTER TABLE projects DROP COLUMN guid")
        db.commit()
    do_import(env, env.path)
    [backup] = _replaced(env)
    env.backups.restore(backup)
    assert _mine(env.project) == 2
    if not older:
        assert env.project.ensure_guid() == backup.info.project_guid
    assert backup.path in [b.path for b in env.backups.list_now()]


def _damaged(path: Path) -> None:
    damage(path, "group_addresses")


def _letter(path: Path) -> None:
    path.write_bytes(b"This is a letter, not a project." * 50)


def _other_database(path: Path) -> None:
    path.unlink()
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE letters (text)")


@pytest.mark.parametrize("spoil", [_damaged, _letter, _other_database])
@pytest.mark.parametrize("on_close", [False, True])
def test_a_file_without_an_intact_project_stays_beside_the_new_one(
    env: Env, do_import: Import, spoil: Callable[[Path], None], on_close: bool
) -> None:
    env.project.close()
    env.backups.set_settings(BackupSettings(str(env.root), on_close=on_close))
    spoil(env.path)
    before = env.path.read_bytes()
    do_import(env, env.path)
    assert env.project.path == env.path
    assert _replaced(env) == []
    [kept] = env.path.parent.glob("home (damaged *).xknx")
    assert kept.read_bytes() == before
    [(level, text)] = env.project.take_notices()
    assert level == "warning" and str(kept) in text


def test_a_damaged_open_project_stays_beside_the_new_one(
    env: Env, do_import: Import
) -> None:
    _work(env, 1)
    env.backups.set_settings(BackupSettings(str(env.root), on_close=True))
    _damaged(env.path)
    do_import(env, env.path)
    assert env.project.path == env.path
    assert len(list(env.path.parent.glob("home (damaged *).xknx"))) == 1
    # No message about a backup that failed.
    env.backups.wait_idle(30)
    assert env.backups.take_finished() == []


def test_a_damaged_file_that_cannot_be_kept_is_not_replaced(
    env: Env, do_import: Import, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    env.project.close()
    _letter(env.path)
    before = env.path.read_bytes()

    def refuse(path: Path, kept: Path) -> None:
        raise OSError("no room")

    monkeypatch.setattr(project_file, "_keep_file", refuse)
    with pytest.raises(OSError, match="no room"):
        do_import(env, env.path)
    assert env.path.read_bytes() == before
    assert not list(env.path.parent.glob("home (damaged *"))


def test_when_the_new_project_does_not_open_the_old_file_is_back(
    env: Env, do_import: Import, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.project.close()
    _letter(env.path)
    before = env.path.read_bytes()

    def refuse(*_args: object, **_options: object) -> None:
        raise ValueError("not opened")

    monkeypatch.setattr(env.project, "open", refuse)
    with pytest.raises(ValueError, match="not opened"):
        do_import(env, env.path)
    assert env.path.read_bytes() == before
    assert not list(env.path.parent.glob("home (damaged *"))
    assert env.project.take_notices() == []


@pytest.mark.parametrize("empty", [False, True])
def test_a_new_name_needs_no_backup(env: Env, do_import: Import, empty: bool) -> None:
    dest = env.path.with_name("new.xknx")
    if empty:
        dest.touch()  # as some file dialogs do
    do_import(env, dest)
    assert env.project.path == dest
    assert not env.root.exists()
    assert env.project.replaced_backups == ()
    assert env.project.take_notices() == []
    assert not list(env.path.parent.glob("*damaged*"))


def test_a_cancelled_import_makes_no_backup(env: Env) -> None:
    before = env.path.read_bytes()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ImportCancelled):
        env.project.import_knxproj(_KNXPROJ, env.path, cancel=cancel)
    assert env.path.read_bytes() == before
    assert not env.root.exists()


def test_a_project_whose_file_was_deleted_is_kept(env: Env, do_import: Import) -> None:
    """Only the editor still has it. On Windows an open file cannot be deleted."""
    _work(env, 3)
    try:
        env.path.unlink()
    except PermissionError:
        pytest.skip("an open file cannot be deleted here")
    do_import(env, env.path)
    [backup] = _replaced(env)
    env.backups.restore(backup)
    assert _mine(env.project) == 3
    assert not [name for name in _files(env.path.parent) if ".tmp" in name]


def test_a_deleted_project_is_told_about_when_the_import_fails(
    env: Env, do_import: Import, monkeypatch: pytest.MonkeyPatch
) -> None:
    _work(env, 1)
    try:
        env.path.unlink()
    except PermissionError:
        pytest.skip("an open file cannot be deleted here")

    def refuse(*_args: object, **_options: object) -> None:
        raise ValueError("not opened")

    monkeypatch.setattr(env.project, "open", refuse)
    with pytest.raises(ValueError, match="not opened"):
        do_import(env, env.path)
    [backup] = list_backups(env.root, env.guid)
    [(_level, text)] = env.project.take_notices()
    assert str(backup.path) in text


def test_the_window_goes_on_while_the_backup_is_written(
    env: Env, do_import: Import, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window imports on a thread of its own; what it reads each frame must not wait."""
    reached, go_on = threading.Event(), threading.Event()
    write = service_mod.write_backup

    def held(*args: Any, **options: Any) -> Backup:
        reached.set()
        assert go_on.wait(60)
        return write(*args, **options)

    monkeypatch.setattr(service_mod, "write_backup", held)
    worker = threading.Thread(target=do_import, args=(env, env.path))
    worker.start()
    try:
        assert reached.wait(60)
        # Would never return if one of them waited for the backup.
        assert env.project.loading
        assert env.backups.meta() is None
        env.backups.backups()
        env.backups.tick()
        assert env.project.take_notices() == []
    finally:
        go_on.set()
        worker.join(60)
    assert len(_replaced(env)) == 1


def _crash_while_writing(path: Path) -> None:
    """Leave ``path`` half written, with the journal that undoes that write."""
    crashed = path.with_name("crashed.db")
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA cache_size = 5")
        db.execute("CREATE TABLE filler (content TEXT)")
        db.executemany("INSERT INTO filler VALUES (?)", [("a" * 1000,)] * 300)
        db.execute("BEGIN")
        db.execute("UPDATE filler SET content = replace(content, 'a', 'b')")
        shutil.copyfile(path, crashed)
        shutil.copyfile(f"{path}-journal", f"{crashed}-journal")
        db.execute("ROLLBACK")
    crashed.replace(path)
    Path(f"{crashed}-journal").replace(f"{path}-journal")


def test_a_project_half_written_by_a_crash_is_kept_whole(
    env: Env, do_import: Import, tmp_path: Path
) -> None:
    _work(env, 2)
    env.project.close()
    _crash_while_writing(env.path)
    do_import(env, env.path)
    [backup] = _replaced(env)
    out = tmp_path / "out.xknx"
    env.backups.export(backup, out)
    with closing(sqlite3.connect(out)) as db:
        texts = db.execute("SELECT DISTINCT substr(content, 1, 1) FROM filler")
        assert texts.fetchall() == [("a",)]


def test_the_backups_expire_as_the_others(env: Env, do_import: Import) -> None:
    """Also those of a project with another number, which was in the file before."""
    env.backups.set_settings(
        BackupSettings(str(env.root), expire_days=10, keep_newest=2)
    )
    manual = _wait(env.backups.create())
    for _ in range(4):
        env.later(days=20)
        do_import(env, env.path)
    backups = env.backups.list_now()
    assert [b.info.kind for b in backups] == [KIND_IMPORT, KIND_IMPORT, KIND_MANUAL]
    assert backups[-1].path == manual.path


@pytest.mark.parametrize("opened", [True, False])
def test_a_project_on_a_network_drive_is_kept(
    env: Env,
    do_import: Import,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened: bool,
) -> None:
    net, copies = tmp_path / "net", tmp_path / "mirrors"
    net.mkdir()
    copies.mkdir()
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: str(path).startswith(str(net) + os.sep),
    )
    monkeypatch.setattr(env.project, "_mirror_dir", lambda: copies)
    path = net / "house.xknx"
    env.project.save_as(path)
    _work(env, 3)
    if not opened:
        env.project.close()
    do_import(env, path)
    [backup] = _replaced(env)
    assert backup.info.source == str(path)
    env.backups.restore(backup)
    assert _mine(env.project) == 3


def test_every_kind_has_a_name() -> None:
    assert set(S.KIND) == set(KINDS)
