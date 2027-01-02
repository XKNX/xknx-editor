"""A project on a network drive and its local copy, when another computer changes the file too.

The drive is a folder treated as a network location; every computer has its own service and its own
folder for local copies.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import SQLAlchemyError

from xknxeditor.app.plugins.backups.store import check_project_file, snapshot
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import local_copy
from xknxeditor.app.plugins.project.local_copy import LocalCopy, LocalCopyConflict
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._damage import (
    damaged_page,
    damaged_text,
    garbage,
    undecodable_schema,
)
from xknxeditor.app.plugins.project.tests._no_access import HOW, no_access
from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired
from xknxeditor.proj.db import ProjectStorageError

Computer = Callable[[str], ProjectService]


@pytest.fixture
def net(tmp_path: Path) -> Path:
    folder = tmp_path / "net"
    folder.mkdir()
    return folder


@pytest.fixture
def home(net: Path) -> Path:
    return net / "house.xknx"


@pytest.fixture
def computer(tmp_path: Path, net: Path, monkeypatch: pytest.MonkeyPatch) -> Computer:
    """An editor started on the computer of that name."""
    monkeypatch.setattr(
        ProjectService,
        "_needs_mirror",
        lambda _self, path: str(path).startswith(str(net)),
    )

    def start(name: str) -> ProjectService:
        copies = tmp_path / name / "mirrors"
        copies.mkdir(parents=True, exist_ok=True)
        project = ProjectService(CatalogService(tmp_path / f"{name}.xknxcatalog"))
        project.set_logger(Logger(LogService(), "project"))
        monkeypatch.setattr(project, "_mirror_dir", lambda: copies)
        return project

    return start


def _add(project: ProjectService, name: str) -> None:
    number = len(project.group_addresses) + 1
    project.create_group_address(address=f"1/1/{number}", name=name)


def _names(path: Path) -> list[str]:
    db = sqlite3.connect(path)
    try:
        return [r[0] for r in db.execute("SELECT name FROM group_addresses ORDER BY 1")]
    finally:
        db.close()


def _open_names(project: ProjectService) -> list[str]:
    return sorted(ga.name for ga in project.group_addresses)


def _edit(project: ProjectService, home: Path, name: str) -> None:
    """Open the project on the drive, add a group address and close it."""
    project.open(home)
    _add(project, name)
    project.close()


def _create(project: ProjectService, home: Path) -> None:
    project.new(home)
    _add(project, "first")
    project.close()


def _others(home: Path) -> list[Path]:
    return sorted(p for p in home.parent.iterdir() if p != home)


def _crash(computer: Computer, home: Path) -> None:
    """On computer A: an edit the editor never wrote back."""
    crashed = computer("A")
    crashed.open(home)
    _add(crashed, "A")
    # The end of a process closes its files, and Windows replaces no open one.
    assert crashed.pid is not None
    crashed._svc.close(crashed.pid)  # pyright: ignore[reportPrivateUsage]


def _copy_of(tmp_path: Path, name: str) -> Path:
    """The local copy on the computer of that name."""
    (copy,) = (tmp_path / name / "mirrors").glob("*.xknx")
    return copy


def _tear(copy: Path) -> None:
    """End a process while SQLite writes to ``copy``: only the journal beside it restores it."""
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sqlite3, sys\n"
            "db = sqlite3.connect(sys.argv[1])\n"
            "db.execute('PRAGMA cache_size = 1')\n"
            "db.execute(\"UPDATE group_addresses SET name = 'torn' || hex(zeroblob(9000))\")\n"
            "os._exit(0)\n",
            str(copy),
        ],
        check=True,
    )
    assert Path(f"{copy}-journal").exists()


def _other_name(project: ProjectService, net: Path) -> Path:
    """Another path of house.xknx, with a local copy of its own for ``project``: as on a drive that
    ignores case, where ``resolve()`` keeps the spelling."""
    alias = net.parent / "alias"
    alias.symlink_to(net, target_is_directory=True)
    other = alias / "house.xknx"
    key = project._mirror_path  # pyright: ignore[reportPrivateUsage]
    needs = project._needs_mirror  # pyright: ignore[reportPrivateUsage]
    project._mirror_path = lambda home: key(  # pyright: ignore[reportPrivateUsage]
        net / "other-key" if home == other else home
    )
    project._needs_mirror = lambda home: (  # pyright: ignore[reportPrivateUsage]
        home == other or needs(home)
    )
    return other


# --- opening -------------------------------------------------------------------


def test_a_newer_file_on_the_drive_is_taken(computer: Computer, home: Path) -> None:
    _create(computer("A"), home)
    _edit(computer("B"), home, "B")
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["B", "first"]
    a.close()
    assert _names(home) == ["B", "first"]
    assert _others(home) == []


def test_the_time_of_the_file_does_not_matter(computer: Computer, home: Path) -> None:
    _create(computer("A"), home)
    _edit(computer("B"), home, "B")
    os.utime(home, (0, 0))
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["B", "first"]


def test_a_copy_not_written_back_is_taken_and_written(
    computer: Computer, home: Path
) -> None:
    _create(computer("A"), home)
    _crash(computer, home)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["A", "first"]
    a.close()
    assert _names(home) == ["A", "first"]
    assert a.last_write_back == "written"
    assert _others(home) == []


@pytest.fixture
def conflict(computer: Computer, home: Path) -> ProjectService:
    """Computer A, with a copy not written back and a file on the drive that B changed."""
    _create(computer("A"), home)
    _crash(computer, home)
    _edit(computer("B"), home, "B")
    return computer("A")


def test_two_changed_versions_are_a_question(
    conflict: ProjectService, home: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other.xknx"
    conflict.new(other)
    with pytest.raises(LocalCopyConflict) as error:
        conflict.open(home)
    assert error.value.home == home
    assert conflict.path == other  # still open
    assert _names(home) == ["B", "first"]
    assert _others(home) == []


def test_choosing_the_local_copy_keeps_the_other_version(
    conflict: ProjectService, home: Path
) -> None:
    conflict.open(home, on_conflict="local")
    assert _open_names(conflict) == ["A", "first"]
    (kept,) = _others(home)
    assert kept.name.startswith("house (network file ") and kept.suffix == ".xknx"
    assert _names(kept) == ["B", "first"]
    assert any(str(kept) in text for _level, text in conflict.take_notices())
    conflict.close()
    assert _names(home) == ["A", "first"]
    assert _names(kept) == ["B", "first"]


def test_choosing_the_network_file_keeps_the_local_version(
    conflict: ProjectService, home: Path
) -> None:
    conflict.open(home, on_conflict="network")
    assert _open_names(conflict) == ["B", "first"]
    (kept,) = _others(home)
    assert kept.name.startswith("house (local copy ")
    assert _names(kept) == ["A", "first"]
    conflict.close()
    assert _names(home) == ["B", "first"]
    conflict.open(home)  # settled, no question again


def test_the_kept_version_goes_to_the_data_folder_when_the_drive_refuses_it(
    conflict: ProjectService,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copy = local_copy.copy_atomic

    def refuse(src: Path, dst: Path, **kwargs: Callable[[], None]) -> None:
        if dst.parent == home.parent:
            raise PermissionError("read-only")
        copy(src, dst, **kwargs)

    monkeypatch.setattr(local_copy, "copy_atomic", refuse)
    conflict.open(home, on_conflict="network")
    (kept,) = (tmp_path / "A" / "mirrors").glob("house (local copy *.xknx")
    assert _names(kept) == ["A", "first"]


@pytest.mark.parametrize("replace", ["choose", "new"])
def test_a_kept_version_is_whole_after_a_crash_while_writing(
    computer: Computer, home: Path, tmp_path: Path, replace: str
) -> None:
    """The copy is half written then, and only its journal restores it."""
    a = computer("A")
    a.new(home)
    for main in range(1, 4):
        a.create_group_address(address=f"{main}/0/1", name=f"{main} " + "x" * 5000)
    a.close()
    _crash(computer, home)
    expected = _names(_copy_of(tmp_path, "A"))
    _tear(_copy_of(tmp_path, "A"))
    _edit(computer("B"), home, "B")
    a = computer("A")
    if replace == "choose":
        a.open(home, on_conflict="network")
    else:
        a.new(home)
    (kept,) = _others(home)
    assert check_project_file(kept) is None
    assert _names(kept) == expected


def test_a_second_kept_version_replaces_none(
    conflict: ProjectService,
    computer: Computer,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_copy, "_now", lambda: "2026-01-02 03-04-05")
    conflict.open(home, on_conflict="local")
    _edit(computer("B"), home, "B2")
    conflict.close()
    conflict.open(home, on_conflict="local")
    assert [_names(p) for p in _others(home)] == [["B", "B2", "first"], ["B", "first"]]


def test_a_copy_of_an_earlier_version_with_other_content_is_a_question(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    (record,) = (tmp_path / "A" / "mirrors").glob("*.json")
    record.unlink()  # as left by an editor that did not note where a copy came from
    a = computer("A")
    a.open(home)  # the same content: nothing to ask
    assert _open_names(a) == ["first"]
    a.close()
    record.write_text("damaged")
    _edit(computer("B"), home, "B")
    with pytest.raises(LocalCopyConflict):
        a.open(home)
    a.open(home, on_conflict="network")
    (kept,) = _others(home)
    assert _names(kept) == ["first"]


def test_a_damaged_file_on_the_drive_does_not_replace_the_copy(
    computer: Computer, home: Path
) -> None:
    _create(computer("A"), home)
    home.write_bytes(home.read_bytes()[:5000])
    a = computer("A")
    with pytest.raises(LocalCopyConflict):
        a.open(home)
    a.open(home, on_conflict="local")
    a.close()
    assert _names(home) == ["first"]


def _empty(path: Path) -> None:
    path.write_bytes(b"")


def _unknown_format(path: Path) -> None:
    """SQLite reports a wrong schema format number in the header as an operational error."""
    with path.open("r+b") as file:
        file.seek(47)
        file.write(b"\x05")


@pytest.mark.parametrize(
    "damage", [garbage, damaged_page, undecodable_schema, _empty, _unknown_format]
)
def test_a_damaged_copy_gives_way_to_the_intact_file_on_the_drive(
    computer: Computer, home: Path, tmp_path: Path, damage: Callable[[Path], None]
) -> None:
    _create(computer("A"), home)
    _crash(computer, home)  # the copy has a change that is not on the drive
    copy = _copy_of(tmp_path, "A")
    damage(copy)
    damaged, intact = copy.read_bytes(), home.read_bytes()
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["first"]
    (kept,) = _others(home)
    assert kept.name.startswith("house (damaged local copy ")
    assert kept.read_bytes() == damaged
    assert a.take_notices() == [
        ("warning", S.LOCAL_COPY_DAMAGED.format(home=home, path=kept))
    ]
    a.close()
    assert home.read_bytes() == intact
    _edit(a, home, "A2")  # settled: the next edit is written to the drive again
    assert _names(home) == ["A2", "first"]
    assert _others(home) == [kept]
    assert a.take_notices() == []


def test_a_damaged_copy_is_kept_also_without_changes_to_the_project(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    copy = _copy_of(tmp_path, "A")
    with sqlite3.connect(copy) as db:
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        root = db.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'device_snapshots'"
        ).fetchone()[0]
    db.close()
    with copy.open("r+b") as file:
        file.seek((root - 1) * page_size)
        file.write(b"x" * page_size)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["first"]
    assert len(_others(home)) == 1
    assert len(a.take_notices()) == 1


def test_a_damaged_copy_is_kept_as_it_is_when_the_file_is_damaged_too(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    garbage(home)
    a = computer("A")
    a.open(home, on_conflict="local")  # the damaged file is the common state now
    a._svc.close(a.pid or 0)  # pyright: ignore[reportPrivateUsage]
    copy = _copy_of(tmp_path, "A")
    damaged_page(copy)
    damaged, others = copy.read_bytes(), _others(home)
    a = computer("A")
    with pytest.raises((ValueError, SQLAlchemyError)):
        a.open(home)
    if a.pid is not None:
        a._svc.close(a.pid)  # pyright: ignore[reportPrivateUsage]
    assert copy.read_bytes() == damaged
    assert _others(home) == others
    assert a.take_notices() == []


def test_a_copy_its_journal_restores_is_not_damaged(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    a = computer("A")
    a.new(home)
    for main in range(1, 4):
        a.create_group_address(address=f"{main}/0/1", name=f"{main} " + "x" * 5000)
    a.close()
    _crash(computer, home)
    copy = _copy_of(tmp_path, "A")
    expected = _names(copy)
    _tear(copy)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == expected
    assert _others(home) == []
    a.close()
    assert _names(home) == expected


def test_a_locked_copy_is_not_taken_for_damaged(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    _crash(computer, home)
    copy = _copy_of(tmp_path, "A")
    connect = sqlite3.connect

    def impatient(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        return connect(*args, **{"timeout": 0, **kwargs})

    monkeypatch.setattr(sqlite3, "connect", impatient)
    other = connect(copy, isolation_level=None)
    try:
        other.execute("BEGIN EXCLUSIVE")
        a = computer("A")
        with pytest.raises(ProjectStorageError):
            a.open(home)
    finally:
        other.close()
    assert _others(home) == []
    assert a.take_notices() == []


def test_a_copy_locked_during_the_check_is_not_taken_for_damaged(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another editor starts to write once the copy was read for the first time."""
    _create(computer("A"), home)
    _crash(computer, home)
    copy = _copy_of(tmp_path, "A")
    connect = sqlite3.connect
    other = connect(copy, isolation_level=None, timeout=0)
    checks = local_copy.project_damage

    def locked(db: sqlite3.Connection) -> str | None:
        with contextlib.suppress(sqlite3.OperationalError):
            other.execute("BEGIN EXCLUSIVE")
        try:
            return checks(db)
        finally:
            if other.in_transaction:
                other.execute("ROLLBACK")

    monkeypatch.setattr(local_copy, "project_damage", locked)
    a = computer("A")
    try:
        a.open(home)
    finally:
        other.close()
    assert _open_names(a) == ["A", "first"]
    assert _others(home) == []


def test_the_file_on_the_drive_can_be_chosen_when_only_the_copy_changed(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    """The way out when the copy cannot be opened, but SQLite finds it intact."""
    _create(computer("A"), home)
    copy = _copy_of(tmp_path, "A")
    damaged_text(copy)
    assert check_project_file(copy) is None
    damaged = copy.read_bytes()
    a = computer("A")
    a.open(home, on_conflict="network")
    assert _open_names(a) == ["first"]
    (kept,) = _others(home)
    assert kept.name.startswith("house (local copy ")
    assert kept.read_bytes() == damaged
    assert a.take_notices() == [("warning", S.LOCAL_COPY_KEPT.format(path=kept))]


def test_a_damaged_copy_is_found_once_the_folder_takes_the_project(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    undecodable_schema(_copy_of(tmp_path, "A"))
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: False)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["first"]
    assert len(_others(home)) == 1
    a.close()
    a.open(home)
    assert not a.mirroring_active


# --- closing -------------------------------------------------------------------


def test_nothing_changed_is_not_written(
    computer: Computer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    before = home.stat()
    a = computer("A")
    a.open(home)
    a.close()
    after = home.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert a.last_write_back == "unchanged"


def test_what_the_editor_only_derives_from_the_project_is_no_change(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    """How the editor evaluated the devices is kept in the file too, and differs between computers
    with other products in their catalogs."""
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    assert a.working_path is not None
    with sqlite3.connect(a.working_path) as db:
        db.execute("INSERT INTO device_snapshots VALUES (1, 'key', 'data')")
    db.close()
    before = home.read_bytes()
    a.close()
    assert a.last_write_back == "unchanged"
    assert home.read_bytes() == before
    _edit(computer("B"), home, "B")
    a.open(home)
    assert _open_names(a) == ["B", "first"]
    assert _others(home) == []


def test_every_other_change_is_one(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    """Also one that is no step of the history, such as what was downloaded to a device."""
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    assert a.working_path is not None
    with sqlite3.connect(a.working_path) as db:
        db.execute("UPDATE projects SET comment = 'changed'")
    db.close()
    a.close()
    assert a.last_write_back == "written"
    with sqlite3.connect(home) as db:
        assert db.execute("SELECT comment FROM projects").fetchone() == ("changed",)
    db.close()


def test_an_unchanged_project_leaves_a_file_changed_meanwhile(
    computer: Computer, home: Path
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _edit(computer("B"), home, "B")
    a.close()
    assert _names(home) == ["B", "first"]
    a.open(home)
    assert _open_names(a) == ["B", "first"]


def test_a_file_changed_while_the_project_was_open_is_not_overwritten(
    computer: Computer, home: Path
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    _edit(computer("B"), home, "B")
    a.close()
    assert _names(home) == ["B", "first"]
    assert _others(home) == []
    assert a.last_write_back == "conflict"
    assert [level for level, _text in a.take_notices()] == ["error"]
    with pytest.raises(LocalCopyConflict):
        a.open(home)
    a.open(home, on_conflict="local")
    assert _open_names(a) == ["A", "first"]


def test_a_file_that_appeared_while_a_new_project_was_open_is_not_overwritten(
    computer: Computer, home: Path
) -> None:
    a = computer("A")
    a.new(home)
    _add(a, "A")
    _create(computer("B"), home)
    a.close()
    assert a.last_write_back == "conflict"
    assert _names(home) == ["first"]


def test_a_file_changed_while_the_copy_is_sent_is_not_overwritten(
    computer: Computer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    b = computer("B")
    copyfile = shutil.copyfile

    def slow(src: Path, dst: Path) -> None:
        copyfile(src, dst)
        monkeypatch.setattr(shutil, "copyfile", copyfile)
        _edit(b, home, "B")

    monkeypatch.setattr(shutil, "copyfile", slow)
    a.close()
    assert _names(home) == ["B", "first"]
    assert a.last_write_back == "conflict"


def test_switching_to_another_project_keeps_both_versions(
    computer: Computer, home: Path, net: Path
) -> None:
    _create(computer("A"), home)
    _create(computer("A"), net / "flat.xknx")
    a = computer("A")
    a.open(home)
    _add(a, "A")
    _edit(computer("B"), home, "B")
    a.open(net / "flat.xknx")
    assert a.path == net / "flat.xknx"
    assert _names(home) == ["B", "first"]
    with pytest.raises(LocalCopyConflict):
        a.open(home)


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("local", ["A", "first"]), ("network", ["B", "first"])],
)
def test_opening_the_open_project_again_settles_it(
    computer: Computer, home: Path, choice: local_copy.Choice, expected: list[str]
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    _edit(computer("B"), home, "B")
    with pytest.raises(LocalCopyConflict):
        a.open(home)
    assert _open_names(a) == ["A", "first"]  # still open
    a.open(home, on_conflict=choice)
    assert _open_names(a) == expected
    assert [level for level, _text in a.take_notices()] == ["warning"]
    assert len(_others(home)) == 1
    a.close()
    assert _names(home) == expected


def test_the_open_project_opened_by_another_name_keeps_its_last_changes(
    computer: Computer, home: Path, net: Path
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    other = _other_name(a, net)
    a.open(other)
    assert _open_names(a) == ["A", "first"]
    assert a.take_notices() == []


# --- the drive cannot be reached ------------------------------------------------


def test_the_copy_is_used_while_the_drive_is_away(
    computer: Computer, home: Path, net: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    net.rename(tmp_path / "unplugged")
    a = computer("A")
    a.open(home)
    assert [level for level, _text in a.take_notices()] == ["warning"]
    a.open(home, on_conflict="local")  # also told when the copy was asked for
    assert [level for level, _text in a.take_notices()] == ["warning"]
    a.close()  # nothing changed, nothing to report
    assert a.last_write_back == "unchanged"
    assert a.take_notices() == []
    a.open(home)
    _add(a, "A")
    a.take_notices()
    a.close()
    assert a.last_write_back == "failed"
    assert [level for level, _text in a.take_notices()] == ["error"]
    (tmp_path / "unplugged").rename(net)
    a.open(home)
    assert _open_names(a) == ["A", "first"]
    a.close()
    assert _names(home) == ["A", "first"]


@pytest.mark.parametrize("how", HOW)
def test_the_copy_is_used_while_the_drive_cannot_be_accessed(
    computer: Computer, home: Path, net: Path, how: str
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    with no_access(net, how):
        assert a.can_open(home)
        assert a.can_open(home.with_suffix(""))
        a.open(home)
        assert _open_names(a) == ["first"]
        assert a.take_notices() == [("warning", S.LOCAL_COPY_ONLY.format(home=home))]
        # Another computer has no copy.
        b = computer("B")
        assert not b.can_open(home)
        assert b.why_not_opened(home) == "inaccessible"
        assert isinstance(b.access_error(home), OSError)
        a.close()


def test_an_unchanged_copy_is_not_reported_while_the_server_is_off(
    computer: Computer, home: Path, net: Path
) -> None:
    a = computer("A")
    _create(a, home)
    a.open(home)
    with no_access(net):
        a.close()
    assert a.last_write_back == "unchanged"
    assert a.take_notices() == []


def test_a_changed_copy_is_reported_while_the_server_is_off(
    computer: Computer, home: Path, net: Path
) -> None:
    a = computer("A")
    _create(a, home)
    a.open(home)
    _add(a, "A")
    with no_access(net):
        a.close()
        assert a.last_write_back == "failed"
        a.open(home)
        assert _open_names(a) == ["A", "first"]
        a.close()


def test_a_missing_file_is_not_called_inaccessible(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    a = computer("A")
    in_a_file = tmp_path / "file" / "house.xknx"
    in_a_file.parent.write_bytes(b"")
    for path in (home, home.parent / "gone" / "house.xknx", in_a_file):
        assert not a.can_open(path)
        assert a.access_error(path) is None
        assert a.why_not_opened(path) == "missing"


def test_a_file_that_cannot_be_read_is_not_overwritten(
    computer: Computer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    digest = local_copy.digest

    def unreadable(path: Path) -> str | None:
        if path == home:
            raise OSError("timed out")
        return digest(path)

    monkeypatch.setattr(local_copy, "digest", unreadable)
    a.close()
    assert a.last_write_back == "failed"
    assert _names(home) == ["first"]
    assert _others(home) == []


def test_an_empty_mount_point_is_not_the_drive(
    computer: Computer, home: Path, net: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Linux the folder of an unmounted drive stays, empty and on the local disk."""
    mounted = True
    monkeypatch.setattr(ProjectService, "_is_network_fs", lambda _self, _path: mounted)
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: mounted)
    a = computer("A")
    _create(a, home)
    content = home.read_bytes()
    home.unlink()
    mounted = False
    a.open(home)
    assert _open_names(a) == ["first"]
    _add(a, "A")
    a.close()
    assert a.last_write_back == "failed"
    assert not home.exists()
    mounted = True
    home.write_bytes(content)
    a.open(home)
    assert _open_names(a) == ["A", "first"]


def test_no_version_is_kept_in_an_empty_mount_point(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It would be hidden once the drive is mounted again."""
    mounted = True
    monkeypatch.setattr(ProjectService, "_is_network_fs", lambda _self, _path: mounted)
    a = computer("A")
    _create(a, home)
    a.open(home)
    _add(a, "A")
    home.unlink()
    mounted = False
    a.new(home)
    assert _others(home) == []
    (kept,) = (tmp_path / "A" / "mirrors").glob("house (local copy *.xknx")
    assert _names(kept) == ["A", "first"]


def test_a_copy_written_to_an_empty_mount_point_is_not_taken_for_the_drive(
    computer: Computer,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copy of an earlier version does not tell that its project was on a network drive."""
    mounted = True
    monkeypatch.setattr(ProjectService, "_is_network_fs", lambda _self, _path: mounted)
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: mounted)
    a = computer("A")
    _create(a, home)
    (record,) = (tmp_path / "A" / "mirrors").glob("*.json")
    record.unlink()
    content = home.read_bytes()
    home.unlink()
    mounted = False
    a.open(home)
    _add(a, "A")
    a.close()
    mounted = True
    home.write_bytes(content)
    with pytest.raises(LocalCopyConflict):
        a.open(home)


def test_the_file_chosen_is_not_replaced_by_the_copy_when_the_drive_is_away(
    conflict: ProjectService, home: Path, net: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other.xknx"
    conflict.new(other)
    net.rename(tmp_path / "unplugged")
    with pytest.raises(FileNotFoundError):
        conflict.open(home, on_conflict="network")
    assert conflict.path == other  # still open


def test_two_editors_with_the_same_process_number_write_different_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such as two containers that write to one drive."""
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_text("content")
    temporary: set[Path] = set()
    copyfile = shutil.copyfile

    def record(src: Path, dst: Path) -> None:
        temporary.add(dst)
        copyfile(src, dst)

    monkeypatch.setattr(shutil, "copyfile", record)
    local_copy.copy_atomic(source, target)
    local_copy.copy_atomic(source, target)
    assert len(temporary) == 2
    assert sorted(tmp_path.iterdir()) == [source, target]


def test_a_missing_file_is_written_again(computer: Computer, home: Path) -> None:
    _create(computer("A"), home)
    home.unlink()
    a = computer("A")
    a.open(home)
    a.close()
    assert _names(home) == ["first"]


def test_a_copy_not_written_back_is_used_once_the_folder_takes_the_project(
    computer: Computer, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    _crash(computer, home)
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: False)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == ["A", "first"]
    a.close()
    assert _names(home) == ["A", "first"]
    a.open(home)
    assert not a.mirroring_active  # written back: the file itself from now on


def test_a_copy_of_an_earlier_version_is_not_forgotten_once_the_folder_takes_the_project(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    _crash(computer, home)
    (record,) = (tmp_path / "A" / "mirrors").glob("*.json")
    record.unlink()
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: False)
    a = computer("A")
    with pytest.raises(LocalCopyConflict):
        a.open(home)
    a.open(home, on_conflict="network")
    a.close()
    a.open(home)
    assert not a.mirroring_active


# --- damage found when closing ---------------------------------------------------


def test_a_copy_damaged_while_open_does_not_replace_the_file_on_the_drive(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    intact = home.read_bytes()
    a = computer("A")
    a.open(home)
    _add(a, "A")
    damaged_page(_copy_of(tmp_path, "A"))
    a.close()
    assert a.last_write_back == "failed"
    assert home.read_bytes() == intact
    ((level, text),) = a.take_notices()
    assert level == "error"
    assert "damaged" in text
    a.open(home)
    assert _open_names(a) == ["first"]
    assert len(_others(home)) == 1


def test_a_damaged_copy_opened_while_the_drive_was_away_does_not_replace_the_file(
    computer: Computer, home: Path, net: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    intact = home.read_bytes()
    damaged_page(_copy_of(tmp_path, "A"))
    net.rename(tmp_path / "unplugged")
    a = computer("A")
    with pytest.raises(SQLAlchemyError):
        a.open(home)
    (tmp_path / "unplugged").rename(net)
    a.close()
    assert home.read_bytes() == intact
    a.open(home)
    assert _open_names(a) == ["first"]


def test_a_damaged_copy_does_not_take_the_place_of_a_deleted_file(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    copy = _copy_of(tmp_path, "A")
    damaged_page(copy)
    home.unlink()
    a.close()
    assert a.last_write_back == "failed"
    assert not home.exists()
    assert copy.exists()
    assert a.damaged_copy == copy
    assert a.take_notices() == [
        ("error", S.LOCAL_COPY_DAMAGED_NOT_WRITTEN.format(home=home, path=copy))
    ]


# --- a crash while the file on the drive was written --------------------------------


def _torn_on_the_drive(computer: Computer, home: Path) -> list[str]:
    """A project another program was writing on the drive when it crashed; the names in its last
    complete state."""
    a = computer("A")
    a.new(home)
    for main in range(1, 4):
        a.create_group_address(address=f"{main}/0/1", name=f"{main} " + "x" * 5000)
    a.close()
    expected = _names(home)
    _tear(home)
    return expected


@pytest.mark.parametrize("name", ["A", "B"])  # with a local copy, and without one
def test_a_file_half_written_on_the_drive_opens_in_its_last_complete_state(
    computer: Computer, home: Path, tmp_path: Path, name: str
) -> None:
    expected = _torn_on_the_drive(computer, home)
    journal = Path(f"{home}-journal")
    before = home.read_bytes(), journal.read_bytes()
    project = computer(name)
    project.open(home)
    assert _open_names(project) == expected
    assert check_project_file(_copy_of(tmp_path, name)) is None
    project.close()
    assert project.last_write_back == "unchanged"
    # Opening it changed nothing there.
    assert (home.read_bytes(), journal.read_bytes()) == before
    project.open(home)
    assert _open_names(project) == expected
    assert project.take_notices() == []
    _add(project, "new")
    project.close()
    assert project.last_write_back == "written"
    assert not journal.exists()
    assert _names(home) == sorted([*expected, "new"])
    assert _others(home) == []
    assert not list((tmp_path / name / "mirrors").glob("*.tmp*"))


def test_a_changed_copy_is_written_over_a_half_written_file(
    computer: Computer, home: Path
) -> None:
    """The complete state there is the one the copy came from: nothing to ask."""
    expected = _torn_on_the_drive(computer, home)
    _crash(computer, home)
    a = computer("A")
    a.open(home)
    assert _open_names(a) == sorted([*expected, "A"])
    a.close()
    assert a.last_write_back == "written"
    assert _names(home) == sorted([*expected, "A"])
    assert _others(home) == []


def test_a_half_written_file_is_not_taken_without_its_journal(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = _torn_on_the_drive(computer, home)
    copy = shutil.copyfile

    def refuse(src: Path | str, dst: Path) -> Any:
        if str(src).endswith("-journal"):
            raise PermissionError("no access")
        return copy(src, dst)

    monkeypatch.setattr(shutil, "copyfile", refuse)
    a = computer("A")
    a.open(home)  # from its local copy
    assert _open_names(a) == expected
    a.close()
    with pytest.raises(OSError, match="no access"):
        computer("B").open(home)
    assert not list((tmp_path / "B" / "mirrors").iterdir())


# --- replacing the project at a place --------------------------------------------


def _new(project: ProjectService, home: Path, tmp_path: Path) -> None:
    project.new(home)


def _save_as(project: ProjectService, home: Path, tmp_path: Path) -> None:
    project.new(tmp_path / "local.xknx")
    project.save_as(home)


def _import(project: ProjectService, home: Path, tmp_path: Path) -> None:
    source = tmp_path / "ga.xml"
    project.new(tmp_path / "local.xknx")
    project.export_ga_export(source)
    project.import_ga_export(source, home)


@pytest.mark.parametrize("replace", [_new, _save_as, _import])
def test_replacing_the_project_at_a_place(
    conflict: ProjectService,
    computer: Computer,
    home: Path,
    tmp_path: Path,
    replace: Callable[[ProjectService, Path, Path], None],
) -> None:
    """The file there is replaced, as confirmed. The copy nobody knew of is kept."""
    replace(conflict, home, tmp_path)
    assert _open_names(conflict) == []
    (kept,) = _others(home)
    assert _names(kept) == ["A", "first"]
    conflict.close()
    assert _names(home) == []
    b = computer("B")
    b.open(home)
    assert _open_names(b) == []


@pytest.mark.parametrize("replace", [_save_as, _import])
def test_a_project_new_on_the_drive_needs_no_message(
    computer: Computer,
    home: Path,
    tmp_path: Path,
    replace: Callable[[ProjectService, Path, Path], None],
) -> None:
    a = computer("A")
    replace(a, home, tmp_path)
    a.close()
    assert a.take_notices() == []
    assert home.exists()


def test_an_import_replaces_the_open_project_once_the_folder_takes_it(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "ga.xml"
    b = computer("B")
    b.new(tmp_path / "local.xknx")
    _add(b, "imported")
    b.export_ga_export(source)
    _create(computer("A"), home)
    _crash(computer, home)
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: False)
    a = computer("A")
    a.open(home)
    assert a.mirroring_active
    a.import_ga_export(source, home)
    assert _open_names(a) == ["imported"]
    a.close()
    assert _names(home) == ["imported"]


def test_an_import_over_the_open_project_by_another_name(
    computer: Computer, home: Path, net: Path, tmp_path: Path
) -> None:
    source = tmp_path / "ga.xml"
    b = computer("B")
    b.new(tmp_path / "local.xknx")
    _add(b, "imported")
    b.export_ga_export(source)
    a = computer("A")
    a.new(home)
    _add(a, "A")
    a.import_ga_export(source, _other_name(a, net))
    assert _open_names(a) == ["imported"]
    a.close()
    assert _names(home) == ["imported"]


def test_restoring_the_state_on_the_drive_keeps_no_second_file(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    a = computer("A")
    a.open(home)
    assert a.working_path is not None
    backup = tmp_path / "backup.xknx"
    snapshot(a.working_path, backup)
    with sqlite3.connect(backup) as db:
        db.execute("VACUUM")  # the same project in other bytes
    db.close()
    _add(a, "A")
    a.replace_with(backup, None)
    assert _open_names(a) == ["first"]
    assert _others(home) == []
    assert a.take_notices() == []


def test_the_only_version_left_is_kept(computer: Computer, home: Path) -> None:
    """The file on the drive was deleted, or the drive is away."""
    _create(computer("A"), home)
    home.unlink()
    a = computer("A")
    a.new(home)
    (kept,) = _others(home)
    assert _names(kept) == ["first"]


def test_a_backup_that_cannot_be_put_in_place_leaves_the_project_open(
    computer: Computer, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create(computer("A"), home)
    backup = tmp_path / "backup.xknx"
    shutil.copyfile(home, backup)
    a = computer("A")
    a.open(home)
    _add(a, "A")

    def full(_self: LocalCopy, _source: Path) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(LocalCopy, "replace", full)
    with pytest.raises(OSError, match="No space left on device"):
        a.replace_with(backup, None)
    # With the change that is not on the drive yet, written there when it is closed.
    assert a.path == home
    assert _open_names(a) == ["A", "first"]
    a.close()
    assert _names(home) == ["A", "first"]
    assert _others(home) == []


def test_restoring_a_backup_keeps_a_file_changed_meanwhile(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    backup = tmp_path / "backup.xknx"
    shutil.copyfile(home, backup)
    a = computer("A")
    a.open(home)
    _add(a, "A")
    _edit(computer("B"), home, "B")
    a.replace_with(backup, None)
    assert _open_names(a) == ["first"]
    (kept,) = _others(home)
    assert _names(kept) == ["B", "first"]
    a.close()
    assert _names(home) == ["first"]


# --- project password --------------------------------------------------------------


def test_the_password_of_the_version_that_is_opened_counts(
    computer: Computer, home: Path, tmp_path: Path
) -> None:
    _create(computer("A"), home)
    b = computer("B")
    b.open(home)
    b.set_project_password("secret")
    b.close()
    a = computer("A")
    other = tmp_path / "other.xknx"
    a.new(other)
    with pytest.raises(ProjectPasswordRequired):
        a.open(home)
    with pytest.raises(InvalidProjectPassword):
        a.open(home, "wrong")
    assert a.path == other  # still open
    a.open(home, "secret")
    assert _open_names(a) == ["first"]
    assert not list((tmp_path / "A" / "mirrors").glob("*.tmp"))


def test_a_wrong_password_settles_nothing(computer: Computer, home: Path) -> None:
    a = computer("A")
    a.new(home)
    a.set_project_password("secret")
    a.close()
    a.open(home, "secret")
    _add(a, "A")
    b = computer("B")
    b.open(home, "secret")
    _add(b, "B")
    b.close()
    a.close()
    for choice in ("local", "network"):
        with pytest.raises(InvalidProjectPassword):
            a.open(home, "wrong", on_conflict=choice)
    assert _others(home) == []
    with pytest.raises(LocalCopyConflict):
        a.open(home, "secret")
