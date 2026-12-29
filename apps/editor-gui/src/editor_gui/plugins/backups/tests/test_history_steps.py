"""Going back in the history keeps the later steps in a backup, whatever the user does next."""

from __future__ import annotations

import json
import shutil
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from editor_gui.plugins.backups.tests.service_support import Env, _wait
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups.service import StepRestore, StepsChanged
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_HISTORY,
    Backup,
    BackupError,
    BackupInfo,
    check_backup,
)
from xknxeditor.app.plugins.backups.tests.secure_device import add_device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import ProjectWriteError

_NAMES = ["One", "Two", "Three", "Four"]


def _name(project: ProjectService) -> str:
    info = project.get_project_metadata()
    assert info is not None
    return info.name


def _steps(env: Env) -> list[int]:
    """Name the project one after the other: the step before, then the step of each name."""
    steps = [env.project.cursor]
    for name in _NAMES:
        env.project.set_project_name(name)
        steps.append(env.project.cursor)
    return steps


def _go(env: Env, event_id: int) -> StepRestore:
    step = env.backups.begin_step(event_id)
    if step.job is not None:
        step.job.future.result(timeout=30)
    assert env.backups.finish_step(step)
    env.later(minutes=5)
    return step


def _kept(env: Env) -> list[Backup]:
    return [b for b in env.made() if b.info.kind == KIND_HISTORY]


def _spoil(backup: Backup) -> None:
    """Damage the backup as a ZIP holds it: its project file is no project, while the ZIP and
    its backup information still read fine, so the backup is still listed."""
    with zipfile.ZipFile(backup.path) as z:
        members = [(i, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(backup.path, "w") as out:
        for info, data in members:
            if info.filename.lower().endswith(".xknx"):
                data = b"not a project"
            out.writestr(info.filename, data)


def _names_in(env: Env, backup: Backup) -> list[str]:
    """The names that the project of ``backup`` has once restored, from the first step on."""
    env.backups.restore(backup)
    while env.project.can_redo():
        env.project.redo()
    names: list[str] = []
    while (name := _name(env.project)) in _NAMES:
        names.insert(0, name)
        env.project.undo()
    return names


def _edit(project: ProjectService) -> None:
    project.set_project_name("Other")


def _record_download(project: ProjectService) -> None:
    (device,) = project.unloaded_devices
    project.record_download(device.node_id, DownloadScope.FULL.value)


def _record_serial(project: ProjectService) -> None:
    (device,) = project.unloaded_devices
    project.record_download(
        device.node_id,
        DownloadScope.INDIVIDUAL_ADDRESS.value,
        serial=bytes.fromhex("00FA12345678"),
    )


@pytest.mark.parametrize("change", [_edit, _record_download, _record_serial])
@pytest.mark.parametrize("reopened", [False, True])
def test_every_later_step_can_be_got_back(
    env: Env, change: Callable[[ProjectService], None], reopened: bool
) -> None:
    add_device(env.project, env.path)
    steps = _steps(env)
    _go(env, steps[1])
    assert _name(env.project) == "One"
    if reopened:
        env.project.close()
        env.project.open(env.path)
    # Never waits for a backup or asks.
    change(env.project)
    assert not env.project.can_redo()

    [backup] = _kept(env)
    assert backup.automatic
    assert _names_in(env, backup) == _NAMES


def test_made_also_when_automatic_backups_are_off(env: Env) -> None:
    settings = env.backups.settings
    assert not settings.on_close and not settings.interval
    _go(env, _steps(env)[0])
    assert len(_kept(env)) == 1


def test_one_backup_for_the_same_later_steps(env: Env) -> None:
    steps = _steps(env)
    first = _go(env, steps[3])
    assert first.job is not None
    # Back and forth, as long as the later steps are there.
    for step in (steps[1], steps[2], steps[0]):
        again = _go(env, step)
        assert again.kept == first.kept
    env.project.redo()
    _go(env, steps[0])
    assert len(_kept(env)) == 1
    # Also after it was opened again, when the backup has to be looked for.
    env.project.close()
    env.project.open(env.path)
    _go(env, steps[2])
    assert len(_kept(env)) == 1
    # Other later steps get their own.
    env.project.set_project_name("Other")
    _go(env, steps[0])
    assert len(_kept(env)) == 2


def test_another_backup_when_the_first_is_gone(env: Env) -> None:
    steps = _steps(env)
    _go(env, steps[3])
    env.backups.delete(_kept(env)[0])
    _go(env, steps[1])
    assert len(_kept(env)) == 1


def test_no_backup_when_no_step_is_left_behind(env: Env) -> None:
    steps = _steps(env)
    assert env.backups.begin_step(steps[4]).job is None  # where the project is
    env.project.undo()
    env.project.undo()
    _go(env, steps[4])
    assert _name(env.project) == "Four"
    assert env.made() == []


def test_nothing_changes_when_the_backup_is_gone_before_the_jump(env: Env) -> None:
    """A backup that holds the later steps must still exist when the jump happens."""
    steps = _steps(env)
    step = env.backups.begin_step(steps[1])
    env.backups.wait_idle(30)
    assert step.job is not None
    assert step.kept is not None and step.kept.path.is_file()
    step.kept.path.rename(env.path.with_name("gone.zip"))
    with pytest.raises(BackupError, match="no longer exists"):
        env.backups.finish_step(step)
    assert _name(env.project) == "Four"
    assert env.project.cursor == steps[4]
    # A retry without the confirmation does not get around it.
    with pytest.raises(BackupError, match="no longer exists"):
        env.backups.finish_step(step)
    assert _name(env.project) == "Four"
    # Once the user confirmed it.
    assert env.backups.finish_step(step, without_backup=True)
    assert _name(env.project) == "One"
    assert step.kept is None


def test_a_reused_backup_that_is_gone_stops_the_jump(env: Env) -> None:
    """A kept backup reused without a job is checked again before the jump."""
    steps = _steps(env)
    _go(env, steps[3])
    assert _name(env.project) == "Three"
    again = env.backups.begin_step(steps[1])
    # Checked in the background, then reused.
    assert again.job is not None
    again.job.future.result(timeout=30)
    assert again.kept is not None and again.kept.path.is_file()
    again.kept.path.rename(env.path.with_name("gone.zip"))
    with pytest.raises(BackupError, match="no longer exists"):
        env.backups.finish_step(again)
    assert _name(env.project) == "Three"
    # Once the user confirmed it.
    assert env.backups.finish_step(again, without_backup=True)
    assert _name(env.project) == "One"
    assert again.kept is None


def test_a_directory_at_the_kept_backup_path_is_not_reused(env: Env) -> None:
    """A directory at the kept backup's path is not the kept backup: a new one is made."""
    steps = _steps(env)
    _go(env, steps[3])
    (backup,) = _kept(env)
    backup.path.rename(env.path.with_name("gone.zip"))
    backup.path.mkdir()
    again = env.backups.begin_step(steps[1])
    assert again.job is not None
    env.backups.wait_idle(30)
    assert again.kept is not None and again.kept.path.is_file()
    assert env.backups.finish_step(again)
    assert _name(env.project) == "One"


def test_a_directory_in_the_place_of_the_backup_stops_the_jump(env: Env) -> None:
    """Not only a missing file: a directory at the backup's path is no backup either."""
    steps = _steps(env)
    step = env.backups.begin_step(steps[1])
    env.backups.wait_idle(30)
    assert step.kept is not None and step.kept.path.is_file()
    zip_path = step.kept.path
    zip_path.rename(zip_path.with_name("old.zip"))
    zip_path.mkdir()
    with pytest.raises(BackupError, match="no longer exists"):
        env.backups.finish_step(step)
    assert _name(env.project) == "Four"
    assert env.project.cursor == steps[4]
    # Once the user confirmed it.
    assert env.backups.finish_step(step, without_backup=True)
    assert _name(env.project) == "One"
    assert step.kept is None


def test_steps_undone_before_are_kept_too(env: Env) -> None:
    steps = _steps(env)
    env.project.undo()
    env.project.undo()
    # Forward, but not to the last one.
    _go(env, steps[3])
    env.project.set_project_name("Other")
    [backup] = _kept(env)
    assert _names_in(env, backup) == _NAMES


def test_undo_and_an_edit_make_no_backup(env: Env) -> None:
    _steps(env)
    for _ in range(3):
        env.project.undo()
    env.project.set_project_name("Other")
    assert env.made() == []


def test_nothing_changes_when_the_backup_cannot_be_written(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = _steps(env)
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    step = env.backups.begin_step(steps[1])
    env.backups.wait_idle(30)
    with pytest.raises(BackupError, match="damaged"):
        env.backups.finish_step(step)
    assert _name(env.project) == "Four"
    assert env.made() == []
    # Once the user confirmed it.
    assert env.backups.finish_step(step, without_backup=True)
    assert _name(env.project) == "One"


def test_a_change_meanwhile_stops_it(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The step to go to can be one that the change deleted."""
    steps = _steps(env)
    go_on = threading.Event()
    copy = service_mod.snapshot

    def slow(*args: object) -> None:
        assert go_on.wait(30)
        copy(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(service_mod, "snapshot", slow)
    step = env.backups.begin_step(steps[1])
    # The window goes on meanwhile, and an edit does not wait.
    assert not step.ready
    env.project.set_project_name("Other")
    go_on.set()
    env.backups.wait_idle(30)
    with pytest.raises(StepsChanged):
        env.backups.finish_step(step)
    assert _name(env.project) == "Other"


def test_a_project_opened_meanwhile_stops_it(env: Env, tmp_path: Path) -> None:
    step = env.backups.begin_step(_steps(env)[1])
    env.backups.wait_idle(30)
    env.project.new(tmp_path / "other.xknx", name="Garage")
    with pytest.raises(StepsChanged):
        env.backups.finish_step(step)
    assert _name(env.project) == "Garage"


def test_without_a_project(env: Env) -> None:
    env.project.close()
    with pytest.raises(BackupError):
        env.backups.begin_step(0)


def test_a_replaced_file_is_told_without_a_backup(env: Env) -> None:
    """Such a project cannot be changed, so no step is lost."""
    steps = _steps(env)
    aside = env.path.with_name("aside.xknx")
    aside.write_bytes(env.path.read_bytes())
    try:
        aside.replace(env.path)
    except PermissionError:
        pytest.skip("an open file cannot be replaced here")
    assert not env.project.file_in_place
    step = env.backups.begin_step(steps[2])
    with pytest.raises(ProjectWriteError, match="was renamed, moved or deleted"):
        env.backups.finish_step(step)
    assert _name(env.project) == "Four"
    assert env.made() == []


def test_a_backup_of_an_older_version_does_not_count(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It does not say which steps it has."""
    steps = _steps(env)
    to_json = BackupInfo.to_json

    def older(info: BackupInfo) -> str:
        data = json.loads(to_json(info))
        del data["steps"]
        return json.dumps(data)

    with monkeypatch.context() as patch:
        patch.setattr(BackupInfo, "to_json", older)
        env.backups.create().future.result(timeout=30)
    env.later(minutes=5)
    _go(env, steps[1])
    assert len(_kept(env)) == 1


def test_a_backup_made_by_hand_counts(env: Env) -> None:
    steps = _steps(env)
    made = env.backups.create().future.result(timeout=30)
    step = _go(env, steps[1])
    assert made is not None and step.kept is not None
    assert step.kept.path == made.path
    assert _kept(env) == []


def test_it_expires_like_the_others(env: Env) -> None:
    env.backups.set_settings(
        BackupSettings(folder=str(env.root), expire=True, expire_days=10, keep_newest=0)
    )
    steps = _steps(env)
    _go(env, steps[1])
    env.project.set_project_name("Other")
    env.later(days=11)
    env.backups.create().future.result(timeout=30)
    assert _kept(env) == []


def test_a_damaged_backup_is_not_reused_but_a_new_one_is_made(env: Env) -> None:
    steps = _steps(env)
    _go(env, steps[3])
    (damaged,) = _kept(env)
    _spoil(damaged)
    again = env.backups.begin_step(steps[1])
    assert again.job is not None  # the check runs in the background
    assert env.backups.finish_step(again)
    assert _name(env.project) == "One"
    assert again.kept is not None and again.kept.path != damaged.path
    assert check_backup(again.kept.path) is None
    assert damaged.path.is_file()  # the damaged backup is left alone
    assert _names_in(env, again.kept) == _NAMES


def test_an_intact_backup_with_the_same_steps_is_used_instead_of_a_damaged_one(
    env: Env,
) -> None:
    steps = _steps(env)
    _go(env, steps[3])
    (damaged,) = _kept(env)
    alternative = damaged.path.with_name("alternative.zip")
    shutil.copy(damaged.path, alternative)
    _spoil(damaged)
    again = env.backups.begin_step(steps[1])
    assert again.job is not None
    again.job.future.result(timeout=30)
    assert again.kept is not None and again.kept.path == alternative
    assert env.backups.finish_step(again)
    assert _name(env.project) == "One"
    assert len(_kept(env)) == 2
    assert _names_in(env, again.kept) == _NAMES


def test_no_jump_when_the_damaged_backup_is_not_replaced(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = _steps(env)
    _go(env, steps[3])
    (damaged,) = _kept(env)
    _spoil(damaged)
    monkeypatch.setattr(service_mod, "check_project_file", lambda _path: "damaged")
    again = env.backups.begin_step(steps[1])
    env.backups.wait_idle(30)
    assert again.kept is None
    with pytest.raises(BackupError, match="damaged"):
        env.backups.finish_step(again)
    assert _name(env.project) == "Three"
    assert env.project.cursor == steps[3]
    assert [b.path for b in _kept(env)] == [damaged.path]
    # Once the user confirmed it.
    assert env.backups.finish_step(again, without_backup=True)
    assert _name(env.project) == "One"
    assert again.kept is None


def test_an_older_intact_backup_at_the_kept_path_is_not_reused(env: Env) -> None:
    """The backup kept last can be replaced at its path by an intact one with fewer steps. That one
    lacks the later steps: it is not reused, a new backup with all of them is made."""
    older = _wait(env.backups.create())
    steps = _steps(env)
    _go(env, steps[3])
    (kept,) = _kept(env)
    shutil.copyfile(older.path, kept.path)
    again = env.backups.begin_step(steps[1])
    assert again.job is not None
    assert env.backups.finish_step(again)
    assert _name(env.project) == "One"
    assert again.kept is not None
    assert check_backup(again.kept.path) is None
    assert again.kept.info.steps != older.info.steps
    assert _names_in(env, again.kept) == _NAMES
