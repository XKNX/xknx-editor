"""The ``Puid`` of building parts and functions: given once and stored, it stays with its element
through export and import, and no other element ever gets it."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import random
import re
import shutil
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.event_store import EventStore
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.knxproj_import import import_knxproj
from xknxeditor.proj.core.service import SpaceInfo


class _Project:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC")
        self.building = self.svc.space_tree(self.pid, 0)[0].id
        # Every Puid a space or function was seen with, by its kind and name (used only once).
        self.seen: dict[int, str] = {}

    def add(self, name: str, parent: int | None = None) -> int:
        kind = "Room" if parent else "Floor"
        return self.svc.create_space(
            self.pid, 0, kind, name, parent_id=parent or self.building
        )

    def light(self, room: int, name: str) -> int:
        return self.svc.create_function(self.pid, room, "FT-1", name)

    def undo(self) -> bool:
        return self.svc.undo(self.pid)

    def redo(self) -> bool:
        return self.svc.redo(self.pid)

    def reopen(self) -> None:
        self.svc.close(self.pid)
        self.open()

    def open(self) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.open(self.path)

    def sql(self, statement: str) -> None:
        self.svc.connection(self.pid).execute(text(statement))
        self.svc._state(self.pid).session.commit()

    def puids(self) -> dict[str, int | None]:
        rows = self.svc.connection(self.pid).execute(
            text(
                "SELECT 'space ' || name, puid FROM spaces"
                " UNION ALL SELECT 'function ' || name, puid FROM functions"
            )
        )
        return {name: puid for name, puid in rows}

    def last_used(self) -> int | None:
        query = text("SELECT last_used_puid FROM projects")
        return self.svc.connection(self.pid).scalar(query)

    def check(self) -> None:
        """No element has the number of another, also not that of one that is gone."""
        for name, puid in self.puids().items():
            if puid is not None:
                assert self.seen.setdefault(puid, name) == name

    def export(self, folder: Path) -> Path:
        out = folder / "out.knxproj"
        self.svc.close(self.pid)
        export_knxproj(self.path, out, schema="23")
        self.open()
        return out


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


@contextmanager
def _earlier_version(project: _Project) -> Iterator[None]:
    """What is done inside, an earlier version of the editor does: it gives no numbers."""
    project.svc.close(project.pid)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(EventStore, "_give_puids", lambda *_args: None)
        patch.setattr(EventStore, "_keep_puid", lambda *_args: None)
        project.open()
        yield
        project.svc.close(project.pid)
    project.open()


def _written(exported: Path) -> tuple[dict[str, int], int]:
    """The Puids of the spaces and functions in a .knxproj, and its LastUsedPuid."""
    with zipfile.ZipFile(exported) as zf:
        names = zf.namelist()
        zero = zf.read(next(n for n in names if n.endswith("/0.xml"))).decode()
        info = zf.read(next(n for n in names if n.endswith("/project.xml"))).decode()
    found: dict[str, int] = {}
    puids: list[int] = [int(n) for n in re.findall(r'\bPuid="(\d+)"', zero)]
    assert len(puids) == len(set(puids))
    for tag, attributes in re.findall(r"<(Space|Function) ([^>]*)>", zero):
        name = re.search(r'\bName="([^"]*)"', attributes)
        puid = re.search(r'\bPuid="(\d+)"', attributes)
        assert name is not None and puid is not None
        found[f"{tag.lower()} {name[1]}"] = int(puid[1])
    last = re.search(r'LastUsedPuid="(\d+)"', info)
    assert last is not None and int(last[1]) >= max(puids)
    return found, int(last[1])


def test_the_export_writes_the_stored_number_and_the_import_keeps_it(
    project: _Project, tmp_path: Path
) -> None:
    floor = project.add("Up")
    room = project.add("Bath", floor)
    project.light(room, "Lamp")
    puids = project.puids()
    assert None not in puids.values()
    out = project.export(tmp_path)
    written, last = _written(out)
    assert written == puids
    assert project.puids() == puids

    import_knxproj(out, tmp_path / "again.xknx")
    again = _Project(tmp_path / "other.xknx")
    again.svc.close(again.pid)
    again.path = tmp_path / "again.xknx"
    again.open()
    assert again.puids() == written
    assert again.last_used() == last
    again.add("Attic")
    assert again.puids()["space Attic"] == last + 1
    again.svc.close(again.pid)


def test_the_tree_tells_the_number(project: _Project) -> None:
    project.add("Up")

    def spaces(tree: list[SpaceInfo]) -> dict[str, int | None]:
        return {f"space {s.name}": s.puid for s in tree for s in (s, *s.children)}

    assert spaces(project.svc.space_tree(project.pid, 0)) == project.puids()


@pytest.mark.parametrize("reopened", [False, True])
def test_a_removed_ones_number_is_not_given_again(
    project: _Project, reopened: bool
) -> None:
    floor = project.add("Up")
    bath = project.add("Bath", floor)
    project.light(bath, "Lamp")
    project.check()
    # With its function.
    project.svc.remove_space(project.pid, bath)
    if reopened:
        project.reopen()
    kitchen = project.add("Kitchen", floor)
    project.light(kitchen, "Spot")
    project.check()
    before = {puid: name for puid, name in project.seen.items()}
    # Undoing brings back the one removed with its own.
    for _ in range(3):
        assert project.undo()
    project.check()
    assert project.puids()["space Bath"] in before
    for _ in range(3):
        assert project.redo()
    project.check()
    assert set(project.seen) == set(before)


def test_undoing_and_redoing_the_step_that_added_one(project: _Project) -> None:
    floor = project.add("Up")
    project.light(project.add("Bath", floor), "Lamp")
    puids = project.puids()
    while project.undo():
        project.check()
    while project.redo():
        project.check()
    assert project.puids() == puids
    # An undone one that is dropped: its number is gone for good, also after opening it again.
    assert project.undo()
    assert project.undo()
    project.reopen()
    project.add("Kitchen", floor)
    project.check()
    assert "space Kitchen" in project.seen.values()


def test_random_edits_never_give_a_number_twice(project: _Project) -> None:
    rng = random.Random(1609)
    names = iter(range(10_000))
    floor = project.add("Up")

    def rooms() -> list[int]:
        def below(tree: list[SpaceInfo]) -> Iterator[int]:
            for space in tree:
                if space.space_type == "Room":
                    yield space.id
                yield from below(space.children)

        return list(below(project.svc.space_tree(project.pid, 0)))

    def add_room() -> None:
        project.add(f"R{next(names)}", floor)

    def add_light() -> None:
        if found := rooms():
            project.light(rng.choice(found), f"L{next(names)}")

    def remove() -> None:
        if found := rooms():
            project.svc.remove_space(project.pid, rng.choice(found))

    def undo() -> None:
        if project.svc.can_undo(project.pid) and "space Up" in project.puids():
            project.undo()
            if "space Up" not in project.puids():
                project.redo()

    steps: list[Callable[[], object]] = [
        add_room,
        add_room,
        add_light,
        remove,
        undo,
        undo,
        project.redo,
        project.reopen,
    ]
    for _ in range(250):
        rng.choice(steps)()
        project.check()
    assert len(project.seen) > 40


def test_a_project_changed_by_an_earlier_version_in_between(
    project: _Project, tmp_path: Path
) -> None:
    floor = project.add("Up")
    bath, hall = project.add("Bath", floor), project.add("Hall", floor)
    project.check()
    with _earlier_version(project):
        # Its steps can be undone and redone there.
        assert project.undo()
        assert project.redo()
        project.svc.remove_space(project.pid, bath)
        project.svc.remove_space(project.pid, hall)
        project.add("Kitchen", floor)
    assert project.puids()["space Kitchen"] is None
    project.add("Attic", floor)
    project.svc.give_missing_puids(project.pid)
    assert None not in project.puids().values()
    project.check()
    for _ in range(3):
        assert project.undo()
    project.check()


def test_an_earlier_version_exports_no_number_of_a_removed_one(
    project: _Project, tmp_path: Path
) -> None:
    floor = project.add("Up")
    project.svc.remove_space(project.pid, project.add("Bath", floor))
    project.check()
    with _earlier_version(project):
        project.add("Kitchen", floor)
    # It writes the numbers from the same rows; only then they are given to all.
    written, _ = _written(project.export(tmp_path))
    given = {puid: name for name, puid in written.items()}
    assert "space Kitchen" in written
    for puid, name in project.seen.items():
        assert given.get(puid, name) == name


def test_the_rows_of_an_older_project_get_theirs(project: _Project) -> None:
    floor = project.add("Up")
    project.light(project.add("Bath", floor), "Lamp")
    project.sql("UPDATE spaces SET puid = NULL")
    project.sql("UPDATE functions SET puid = NULL")
    project.reopen()
    steps = project.svc.history(project.pid)
    project.svc.give_missing_puids(project.pid)
    puids = project.puids()
    assert len(set(puids.values())) == 4 and None not in puids.values()
    # It is no step, and done once.
    assert project.svc.history(project.pid) == steps
    project.svc.give_missing_puids(project.pid)
    assert project.puids() == puids
    project.reopen()
    assert project.puids() == puids


def test_no_number_an_earlier_export_gave_another_one(
    project: _Project, tmp_path: Path
) -> None:
    with _earlier_version(project):
        floor = project.add("Up")
        # In turn: the export writes the lights with their rooms.
        rooms = [project.add(name, floor) for name in ("Bath", "Hall", "Office")]
        for number, room in enumerate(rooms):
            project.light(room, f"Lamp {number}")
    # The building has one from the start.
    project.sql("UPDATE spaces SET puid = NULL")
    project.reopen()
    exported, _ = _written(project.export(tmp_path))
    project.add("Attic", floor)
    project.svc.give_missing_puids(project.pid)
    now = project.puids()
    assert None not in now.values()
    # The export can be read in again, back from ETS.
    assert not set(now.values()) & set(exported.values())


def test_a_number_two_rooms_have_stays_with_the_first(project: _Project) -> None:
    floor = project.add("Up")
    first, second = project.add("Bath", floor), project.add("Hall", floor)
    puid = project.puids()["space Bath"]
    project.sql(f"UPDATE spaces SET puid = {puid} WHERE id = {second}")
    project.reopen()
    project.svc.give_missing_puids(project.pid)
    puids = project.puids()
    assert first < second and puids["space Bath"] == puid
    assert puids["space Hall"] not in (puid, None)


def test_the_export_of_an_untouched_project_stays_the_same(
    project: _Project, tmp_path: Path
) -> None:
    floor = project.add("Up")
    project.light(project.add("Bath", floor), "Lamp")
    source = project.export(tmp_path)
    with zipfile.ZipFile(source) as zf:
        before = {name: zf.read(name) for name in zf.namelist()}
    import_knxproj(source, tmp_path / "again.xknx")
    svc = ProjectService()
    pid = svc.open(tmp_path / "again.xknx")
    # Every one has its number: nothing to do, also when Home Assistant is linked.
    svc.give_missing_puids(pid)
    svc.close(pid)
    export_knxproj(tmp_path / "again.xknx", tmp_path / "out2.knxproj", schema="23")
    assert _written(tmp_path / "out2.knxproj") == _written(source)
    with zipfile.ZipFile(tmp_path / "out2.knxproj") as zf:
        zero = next(n for n in before if n.endswith("/0.xml"))
        assert zf.read(zero) == before[zero]


def test_what_was_given_since_a_backup_is_not_given_after_restoring_it(
    project: _Project, tmp_path: Path
) -> None:
    backup = tmp_path / "backup.xknx"
    shutil.copy(project.path, backup)
    project.add("Up")
    project.check()
    project.svc.carry_loaded_state(project.pid, backup)
    project.svc.close(project.pid)
    project.path = backup
    project.open()
    project.add("Down")
    project.check()
    assert {"space Up", "space Down"} < set(project.seen.values())


@pytest.mark.parametrize("table", ["function_group_addresses", "functions", "trades"])
def test_a_restore_reads_no_more_of_the_open_project_for_the_numbers(
    project: _Project, tmp_path: Path, table: str
) -> None:
    backup = tmp_path / "backup.xknx"
    shutil.copy(project.path, backup)
    project.add("Up")
    # One that is gone counts too, and only the project still tells its number.
    project.svc.remove_space(project.pid, project.add("Bath"))
    last = project.last_used()
    # Reading it fails, as that of a damaged one does.
    project.sql(f"DROP TABLE {table}")
    project.svc.carry_loaded_state(project.pid, backup)
    project.svc.close(project.pid)
    project.path = backup
    project.open()
    assert last is not None and project.last_used() == last
    project.add("Down")
    assert project.puids()["space Down"] == last + 1


def test_a_number_of_a_device_kept_aside_is_not_given(project: _Project) -> None:
    project.sql(
        "UPDATE installations SET unassigned_devices_xml ="
        """ '["<DeviceInstance Id=\\"P-1-0_DI-9\\" Puid=\\"70\\" />"]'"""
    )
    project.reopen()
    project.add("Up")
    assert project.puids()["space Up"] == 71


def _restored_with_the_keys_only(project: _Project, backup: Path) -> None:
    """Opens the backup after it took over what is read of a damaged project."""
    project.svc.carry_keys_only(project.pid, backup)
    project.svc.close(project.pid)
    project.path = backup
    project.open()


def test_what_a_damaged_project_gave_is_not_given_after_restoring_a_backup(
    project: _Project, tmp_path: Path
) -> None:
    backup = tmp_path / "backup.xknx"
    shutil.copy(project.path, backup)
    project.add("Up")
    # One that is gone counts too, and only the project still tells its number.
    project.svc.remove_space(project.pid, project.add("Bath"))
    project.check()
    last = project.last_used()
    # What was loaded cannot be read, so only the keys are taken over.
    project.sql("DROP TABLE IF EXISTS device_loads")
    project.sql("CREATE TABLE device_loads (damaged)")
    project.sql("INSERT INTO device_loads VALUES (1)")
    with pytest.raises(OperationalError):
        project.svc.carry_loaded_state(project.pid, backup)
    _restored_with_the_keys_only(project, backup)
    assert last is not None and project.last_used() == last
    project.add("Down")
    project.check()
    assert project.puids()["space Down"] == last + 1


def test_a_later_number_of_the_backup_stays(project: _Project, tmp_path: Path) -> None:
    backup = tmp_path / "backup.xknx"
    project.add("Up")
    last = project.last_used()
    shutil.copy(project.path, backup)
    project.sql("UPDATE projects SET last_used_puid = 1")
    _restored_with_the_keys_only(project, backup)
    assert last is not None and last > 1 and project.last_used() == last
