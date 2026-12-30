"""Save As over the file of another project saves the project in it as a backup first."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from editor_gui.plugins.backups.tests.service_support import Env
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import KIND_IMPORT, Backup
from xknxeditor.app.plugins.backups.tests.damage import damage
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.proj import ProjectStorageError


def _names(project: ProjectService) -> list[str]:
    return [ga.name for ga in project.group_addresses]


def _replaced(env: Env) -> list[Backup]:
    env.backups.wait_idle(30)
    return [b for b in env.backups.list_now() if b.info.kind == KIND_IMPORT]


def _another_project(env: Env) -> Path:
    """Leave the project "Home" with an address and an undone step in its file, and open another."""
    env.project.create_group_address("1/1/1", "home")
    env.project.create_group_address("1/1/2", "undone")
    env.project.undo()
    other = env.path.with_name("other.xknx")
    env.project.new(other)
    env.project.create_group_address("2/2/2", "other")
    assert env.project.take_notices() == []
    return other


def _leftovers(folder: Path) -> list[str]:
    return [p.name for p in folder.iterdir() if ".tmp" in p.name]


def test_the_project_replaced_is_a_backup_that_can_be_restored(env: Env) -> None:
    """Automatic backups are off."""
    _another_project(env)
    assert env.project.save_as(env.path) == env.path
    assert env.project.path == env.path and _names(env.project) == ["other"]

    [backup] = _replaced(env)
    assert env.project.replaced_backups == (backup.path,)
    assert backup.info.source == str(env.path)
    [(level, text)] = env.project.take_notices()
    assert level == "success"
    assert str(backup.path) in text and "File > Backups" in text

    env.later(minutes=1)
    env.backups.restore(backup)
    assert _names(env.project) == ["home"]
    env.project.redo()
    assert _names(env.project) == ["home", "undone"]


def test_an_older_copy_of_the_same_project_is_kept(env: Env) -> None:
    """Work may have been done in it that the open project does not have."""
    env.project.create_group_address("1/1/1", "both")
    copy = env.path.with_name("copy.xknx")
    env.project.save_as(copy)
    env.project.open(env.path)
    env.project.create_group_address("1/1/2", "only in the older copy")
    env.project.open(copy)
    env.project.create_group_address("1/1/3", "newer")
    assert env.project.take_notices() == []

    env.project.save_as(env.path)
    assert _names(env.project) == ["both", "newer"]
    [backup] = _replaced(env)
    assert backup.info.project_guid == env.guid
    assert env.project.replaced_backups == (backup.path,)
    [(level, text)] = env.project.take_notices()
    assert level == "success" and str(backup.path) in text

    env.later(minutes=1)
    env.backups.restore(backup)
    assert _names(env.project) == ["both", "only in the older copy"]


def test_without_a_backup_nothing_is_replaced(env: Env, tmp_path: Path) -> None:
    other = _another_project(env)
    before = env.path.read_bytes()
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder", encoding="utf-8")
    env.backups.set_settings(BackupSettings(str(blocked)))
    with pytest.raises(ProjectStorageError, match="was not replaced") as error:
        env.project.save_as(env.path)
    assert str(blocked) in str(error.value)
    assert env.project.path == other and _names(env.project) == ["other"]
    assert env.path.read_bytes() == before
    assert env.project.replaced_backups == ()
    assert env.project.take_notices() == []
    assert _leftovers(tmp_path) == []


def test_its_own_file_is_only_saved(env: Env) -> None:
    env.project.create_group_address("1/1/1", "home")
    assert env.project.save_as(env.path) == env.path
    assert _names(env.project) == ["home"]
    assert not env.root.exists()
    assert env.project.take_notices() == []


@pytest.mark.parametrize("empty", [False, True])
def test_a_new_name_needs_no_backup(env: Env, empty: bool) -> None:
    dest = env.path.with_name("new.xknx")
    if empty:
        dest.touch()  # as some file dialogs do
    env.project.save_as(dest)
    assert env.project.path == dest
    assert not env.root.exists()
    assert env.project.replaced_backups == ()
    assert env.project.take_notices() == []


def test_an_untitled_project_needs_no_backup(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env.project, "_untitled_dir", lambda: tmp_path / "untitled")
    path = env.project.new_untitled()
    assert env.project.path == path
    assert not env.root.exists()
    assert env.project.replaced_backups == ()
    assert env.project.take_notices() == []


def test_a_file_that_took_the_place_of_the_open_one_is_kept(env: Env) -> None:
    """On Windows an open file cannot be replaced."""
    other = _another_project(env)
    try:
        os.replace(env.path, other)
    except PermissionError:
        pytest.skip("an open file cannot be replaced here")
    env.project.save_as(other)
    assert _names(env.project) == ["other"]
    [backup] = _replaced(env)
    env.backups.restore(backup)
    assert _names(env.project) == ["home"]


@pytest.mark.parametrize("letter", [False, True])
def test_a_file_without_an_intact_project_stays_beside_the_new_one(
    env: Env, letter: bool
) -> None:
    _another_project(env)
    if letter:
        env.path.write_bytes(b"This is a letter, not a project." * 50)
    else:
        damage(env.path, "group_addresses")
    before = env.path.read_bytes()
    env.project.save_as(env.path)
    assert _names(env.project) == ["other"]
    assert _replaced(env) == [] and env.project.replaced_backups == ()
    [kept] = env.path.parent.glob("home (damaged *).xknx")
    assert kept.read_bytes() == before
    [(level, text)] = env.project.take_notices()
    assert level == "warning" and str(kept) in text


def test_when_the_file_cannot_be_replaced_it_stays_alone(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _another_project(env)
    env.path.write_bytes(b"This is a letter, not a project." * 50)
    before = env.path.read_bytes()
    replace = os.replace

    def refuse(source: Path, dest: Path) -> None:
        if dest == env.path:
            raise PermissionError("in use")
        replace(source, dest)

    monkeypatch.setattr(project_file.os, "replace", refuse)
    with pytest.raises(PermissionError, match="in use"):
        env.project.save_as(env.path)
    assert env.project.path == other
    assert env.path.read_bytes() == before
    assert not list(env.path.parent.glob("home (damaged *"))
    assert env.project.take_notices() == []


def test_the_backup_is_told_also_when_the_new_file_does_not_open(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _another_project(env)

    def refuse(*_args: object, **_options: object) -> None:
        raise ValueError("not opened")

    monkeypatch.setattr(env.project, "open", refuse)
    with pytest.raises(ValueError, match="not opened"):
        env.project.save_as(env.path)
    [path] = env.project.replaced_backups
    [(_level, text)] = env.project.take_notices()
    assert str(path) in text


@pytest.mark.parametrize("unwritten", [False, True])
def test_a_project_on_a_network_drive_is_kept(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unwritten: bool
) -> None:
    """The one on the drive, and what only the local copy of it has."""
    net, copies = tmp_path / "net", tmp_path / "mirrors"
    net.mkdir()
    copies.mkdir()
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: str(path).startswith(str(net) + os.sep),
    )
    monkeypatch.setattr(env.project, "_mirror_dir", lambda: copies)
    house = net / "house.xknx"
    env.project.save_as(house)
    env.project.create_group_address("1/1/1", "on the drive")
    env.project.close()
    if unwritten:
        env.project.open(house)
        env.project.create_group_address("1/1/2", "only here")
        env.project.close(write_back=False)
    env.project.new(tmp_path / "other.xknx")
    env.project.create_group_address("2/2/2", "other")
    env.project.take_notices()

    env.project.save_as(house)
    assert _names(env.project) == ["other"]
    [backup] = _replaced(env)
    assert backup.info.source == str(house)
    texts = [text for _level, text in env.project.take_notices()]
    assert any(str(backup.path) in text for text in texts)
    kept = list(net.glob("house (local copy*")) + list(copies.glob("*local copy*"))
    assert len(kept) == unwritten
    assert all(any(str(file) in text for text in texts) for file in kept)

    env.backups.restore(backup)
    assert _names(env.project) == ["on the drive"]
    env.project.close()
    if kept:
        env.project.open(kept[0])
        assert _names(env.project) == ["on the drive", "only here"]
