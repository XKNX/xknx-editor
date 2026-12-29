"""Several files of the same project (saved from one another, or imported from the same
``.knxproj``) keep their backups in one folder. Work on one of them counts as work on that file
only: it deletes no newest backup of another file and does not take one for its own."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from editor_gui.plugins.backups.tests.service_support import Env, _errors, _wait
from editor_gui.plugins.backups.tests.service_support import env as env
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_HISTORY,
    KIND_INTERVAL,
    KIND_MANUAL,
    KIND_RESTORE,
    Backup,
    delete_backup,
    write_backup,
)
from xknxeditor.app.plugins.project.service import ProjectService

_KNXPROJ = (
    Path(__file__).resolve().parents[7]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)

# Makes the second file of the project open in the env and returns it, with that file open.
Second = Callable[[Env], Path]


def _saved_as(env: Env) -> Path:
    path = env.path.with_name("second.xknx")
    assert env.project.save_as(path) == path
    return path


def _imported_twice(env: Env) -> Path:
    path = env.path.with_name("second.xknx")
    env.project.import_knxproj(_KNXPROJ, path)
    return path


@pytest.fixture(params=[_saved_as, _imported_twice])
def second(request: pytest.FixtureRequest, env: Env) -> Second:
    """How the second file is made; the first one is open."""
    if request.param is _imported_twice:
        env.project.import_knxproj(_KNXPROJ, env.path)
        env.guid = env.project.ensure_guid()

    def make(env: Env) -> Path:
        path = request.param(env)
        assert env.project.path == path
        assert env.project.ensure_guid() == env.guid
        return path

    return make


def _set(env: Env, **settings: bool | int) -> None:
    values: dict[str, bool | int] = {"on_close": False, **settings}
    env.backups.set_settings(BackupSettings(str(env.root), **values))  # pyright: ignore[reportArgumentType]


def _of(env: Env, path: Path) -> list[Backup]:
    return [b for b in env.made() if b.info.source == str(path)]


def _work(env: Env, path: Path, days: int) -> None:
    """Change the project file ``path`` and close it, on each of ``days`` days."""
    for _day in range(days):
        env.later(days=1)
        if env.project.path != path:
            env.project.open(path)
        env.project.set_project_name(f"{path.stem} {env.now[0]:%Y-%m-%d}")
        env.project.close()
        env.backups.wait_idle(30)


def test_work_on_a_file_leaves_the_newest_backups_of_the_other(
    env: Env, second: Second
) -> None:
    _set(env)
    other = second(env)
    env.project.close()
    _set(env, on_close=True)
    _work(env, env.path, 5)
    first = [b.path for b in _of(env, env.path)]
    assert len(first) == 5

    env.later(days=100)
    _work(env, other, 3)
    assert [b.path for b in _of(env, env.path)] == first[:3]
    assert len(_of(env, other)) == 3

    # They stay when more is done, and work on the first file deletes none of the second either.
    env.later(days=100)
    _work(env, other, 2)
    assert [b.path for b in _of(env, env.path)] == first[:3]
    newest = [b.path for b in _of(env, other)]
    env.later(days=100)
    _work(env, env.path, 4)
    assert [b.path for b in _of(env, other)] == newest[:3]
    assert _errors(env) == []


def test_three_files_keep_their_own_newest_backups(env: Env) -> None:
    files = [env.path, env.path.with_name("b.xknx"), env.path.with_name("c.xknx")]
    for path in files[1:]:
        env.project.save_as(path)
    env.project.close()
    _set(env, on_close=True, keep_newest=2, expire_days=10)
    for path in files:
        _work(env, path, 3)
        env.later(days=50)
    _work(env, files[2], 1)
    # The one just made, and of those before only the newest.
    assert [len(_of(env, path)) for path in files] == [2, 2, 2]


@pytest.mark.parametrize("gone", ["renamed", "deleted"])
def test_a_file_that_is_gone_keeps_its_newest_backups(env: Env, gone: str) -> None:
    _set(env, on_close=True)
    _work(env, env.path, 5)
    first = [b.path for b in _of(env, env.path)]
    new = env.path.with_name("renamed.xknx")
    if gone == "renamed":
        env.path.rename(new)
    else:
        env.project.open(env.path)
        env.project.save_as(new)
        env.project.close()
        env.backups.wait_idle(30)
        env.path.unlink()
    env.later(days=100)
    _work(env, new, 4)
    assert [b.path for b in _of(env, env.path)] == first[:3]


def test_a_backup_on_close_of_each_file(env: Env, second: Second) -> None:
    """The newest backup, of the other file, holds the same state."""
    _set(env, on_close=True)
    other = second(env)
    env.project.close()
    # Save As closes the first file, and the import does too.
    assert [b.info.kind for b in _of(env, env.path)] == [KIND_CLOSE]
    [backup] = _of(env, other)
    assert backup.info.kind == KIND_CLOSE

    # Closed again without a change, each file has its newest state in a backup.
    for path in (env.path, other, env.path):
        env.later(hours=1)
        env.project.open(path)
        env.project.close()
    assert len(env.made()) == 2


def test_the_interval_counts_from_the_newest_backup_of_the_file(
    env: Env, second: Second
) -> None:
    def tick(minutes: int) -> None:
        env.later(minutes=minutes)
        env.clock[0] += minutes * 60
        env.backups.tick()
        env.backups.wait_idle(30)

    _set(env, interval=True, interval_minutes=60)
    other = second(env)
    env.backups.tick()
    env.backups.wait_idle(30)
    tick(50)
    # A backup of the first file, with the state this file has too.
    _backup_of(env, env.path)
    tick(15)
    assert [b.info.kind for b in _of(env, other)] == [KIND_INTERVAL]
    # Nothing changed in this file since.
    tick(61)
    assert len(_of(env, other)) == 1
    env.project.set_project_name("Changed")
    tick(61)
    assert len(_of(env, other)) == 2


def _backup_of(env: Env, source: Path) -> Backup:
    """A backup made now of the open project, which says it is of the file ``source``."""
    made = _wait(env.backups.create())
    env.backups.wait_idle(30)
    path = env.project.path
    assert path is not None
    info = replace(made.info, source=str(source))
    delete_backup(made)
    return write_backup(path, made.path.parent, info)


def test_a_restore_saves_the_state_that_only_the_other_file_has_in_a_backup(
    env: Env,
) -> None:
    before = _wait(env.backups.create())
    env.later(minutes=1)
    env.project.set_project_name("Later")
    _wait(env.backups.create())
    env.later(minutes=1)
    other = _saved_as(env)
    env.backups.restore(before)
    [saved] = _of(env, other)
    assert saved.info.kind == KIND_RESTORE
    assert saved.info.project_name == "Later"


def test_the_later_steps_are_saved_when_only_the_other_file_has_them_in_a_backup(
    env: Env,
) -> None:
    first = env.project.cursor
    env.project.set_project_name("Later")
    _wait(env.backups.create())
    # The backup is known to have all steps, and is looked for again after Save As.
    step = env.backups.begin_step(first)
    assert step.job is not None and step.job.future.result(timeout=30) is None
    assert env.backups.finish_step(step)
    env.project.redo()
    env.later(minutes=1)

    other = _saved_as(env)
    step = env.backups.begin_step(first)
    assert step.job is not None
    _wait(step.job)
    assert env.backups.finish_step(step)
    assert [b.info.kind for b in _of(env, other)] == [KIND_HISTORY]
    assert [b.info.kind for b in _of(env, env.path)] == [KIND_MANUAL]


def test_files_on_a_network_drive_are_told_apart_by_their_own_path(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    net, copies = tmp_path / "net", tmp_path / "mirrors"
    copies.mkdir()
    # Two files of the same name; the editor works on a local copy of each.
    files = [net / "one" / "house.xknx", net / "two" / "house.xknx"]
    for path in files:
        path.parent.mkdir(parents=True)
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: str(path).startswith(str(net) + os.sep),
    )
    monkeypatch.setattr(env.project, "_mirror_dir", lambda: copies)
    for path in files:
        env.project.save_as(path)
        assert env.project.working_path != path
    env.project.close()

    _set(env, on_close=True)
    _work(env, files[0], 5)
    first = [b.path for b in _of(env, files[0])]
    assert len(first) == 5
    env.later(days=100)
    _work(env, files[1], 3)
    assert [b.path for b in _of(env, files[0])] == first[:3]
    # Closed without a change: the newest backup of the file on the drive has this state.
    env.project.open(files[0])
    env.project.close()
    assert [b.path for b in _of(env, files[0])] == first[:3]
    assert {b.info.source for b in env.made()} == {str(p) for p in files}


def test_nothing_is_deleted_before_a_new_backup_is_made(env: Env) -> None:
    """Also of a backup folder with more old backups than are kept now."""
    _set(env, on_close=True, expire=False)
    _work(env, env.path, 5)
    _set(env, on_close=True)
    env.later(days=100)
    env.project.open(env.path)
    env.backups.backups()
    env.project.close()
    made = [b.path for b in env.made()]
    assert len(made) == 5
    assert {path.parent for path in made} == {made[0].parent}
