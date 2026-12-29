"""Restoring a backup: a part of a device counts as loaded only while the device holds what the
backup has (see ``xknxeditor.proj.core.carry_loaded``)."""

from __future__ import annotations

import itertools
import json
import os
import shutil
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.carry_loaded import Carried
from xknxeditor.proj.core.events import (
    LOADED_FIELDS,
    CompositeEvent,
    RemoveDevice,
)
from xknxeditor.proj.core.modified import project_timestamp
from xknxeditor.proj.models import (
    ComObject,
    Device,
    DeviceLoad,
    Event,
    GroupAddress,
    Installation,
)

IA = "individual_address_loaded"
APP = "application_program_loaded"
GRP = "communication_part_loaded"
MEDIUM = "medium_config_loaded"
PAR = "parameters_loaded"
ALL = frozenset(LOADED_FIELDS)
_PASSWORD = "Projekt-Passwort-9"
NOTHING = Carried({}, frozenset())


class Site:
    """A project that is backed up and restored as the editor does it: the backup is copied, takes
    over what the open project knows, and is opened in its place."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.svc = ProjectService()
        self._numbers = itertools.count()
        self.pid = self.svc.create(folder / "p.xknx", "P-0C01")
        self.area = next(
            a.id for a in self.svc.topology(self.pid, 0).areas if a.address == 1
        )
        self.segment = self.segment_of(1)
        self.gas = {
            name: self.svc.create_group_address(self.pid, 0, address, name)
            for name, address in (("a", 0x0801), ("b", 0x0802))
        }
        self.dev = self.add(5)
        self.carried = NOTHING

    def new_line(self, number: int, medium: str = "MT-0") -> int:
        """Returns its segment."""
        self.svc.create_line(self.pid, self.area, number, "New", medium_type=medium)
        return self.segment_of(number)

    def segment_of(self, line: int) -> int:
        return next(
            ln.segments[0].id
            for a in self.svc.topology(self.pid, 0).areas
            if a.address == 1
            for ln in a.lines
            if ln.address == line
        )

    def session(self) -> Any:
        return self.svc._state(self.pid).session  # type: ignore[attr-defined]

    def add(self, address: int, **more: Any) -> int:
        values: dict[str, Any] = {"com_objects": [("O-1_R-1", None)], **more}
        device = self.svc.add_device(
            self.pid,
            values.pop("segment", self.segment),
            "P-1",
            address=address,
            hardware2program_ref_id="HP-1",
            application_program_ref_id="A-1",
            **values,
        )
        self.svc.set_parameter(self.pid, device, "P-1_R-1", "1")
        return device

    def object_of(self, device: int) -> int:
        return self.session().query(ComObject).filter_by(device_id=device).one().id

    def link(self, name: str, device: int | None = None) -> int:
        return self.svc.link_com_object(
            self.pid, self.object_of(device or self.dev), self.gas[name]
        )

    def value(self, value: str, device: int | None = None) -> None:
        self.svc.set_parameter(self.pid, device or self.dev, "P-1_R-1", value)

    def load(
        self, *parts: str, device: int | None = None, at: str = "", **more: Any
    ) -> None:
        """A download of the parts, of all by default."""
        self.svc.set_device_commissioning(
            self.pid,
            device or self.dev,
            download=True,
            last_download=at or project_timestamp(),
            **dict.fromkeys(parts or LOADED_FIELDS, True),  # type: ignore[arg-type]
            **more,
        )

    def unload(self, *parts: str, device: int | None = None) -> None:
        """An unload or a download that was cut off."""
        self.svc.set_device_commissioning(
            self.pid,
            device or self.dev,
            download=True,
            clear_load_data=True,
            **dict.fromkeys(parts, False),  # type: ignore[arg-type]
        )

    def row(self, device: int | None = None) -> Device:
        return self.session().get_one(Device, device or self.dev)

    def loaded(self, device: int | None = None) -> set[str]:
        row = self.row(device)
        return {part for part in LOADED_FIELDS if getattr(row, part)}

    def pair(self, device: int | None = None) -> tuple[int, str | None]:
        row = self.row(device)
        return row.loaded_revision, row.last_download

    def move(self, address: int, device: int | None = None) -> None:
        self.svc.move_device(self.pid, device or self.dev, self.segment, address)

    def replace(self, address: int = 5, **more: Any) -> int:
        """Remove the device, add another one and load it."""
        self.svc.remove_device(self.pid, self.dev)
        # It gets the id of the removed one, the next one does not.
        self.add(6)
        other = self.add(address)
        self.load(device=other, **more)
        return other

    def undo(self, steps: int = 1) -> None:
        for _ in range(steps):
            assert self.svc.undo(self.pid)

    def undo_adding(self, device: int) -> None:
        while self.session().get(Device, device) is not None:
            self.undo()

    def redo_all(self) -> None:
        while self.svc.redo(self.pid):
            pass

    def backup(self) -> Path:
        path = self.folder / f"backup-{next(self._numbers)}.xknx"
        self.svc.copy_to(self.pid, path)
        return path

    def carry(self, backup: Path) -> tuple[Carried, bool]:
        """Try a restore on a copy. Returns also whether the file was changed."""
        path = Path(shutil.copy(backup, self.folder / "copy.xknx"))
        carried = self.svc.carry_loaded_state(self.pid, path)
        return carried, path.read_bytes() != backup.read_bytes()

    def restore(self, backup: Path) -> Path:
        """Returns the state before, which the editor keeps as a backup."""
        kept = self.backup()
        path = self.folder / f"p-{next(self._numbers)}.xknx"
        shutil.copy(backup, path)
        self.carried = self.svc.carry_loaded_state(self.pid, path)
        assert not list(self.folder.glob("*-journal"))
        self.svc.close(self.pid)
        self.pid = self.svc.open(path)
        return kept

    def everything_undone_and_redone(self, *devices: int) -> set[str]:
        """The parts of the devices that were loaded at some point while all steps were undone
        and redone, twice."""
        seen: set[str] = set()

        def look() -> None:
            for device in devices or (self.dev,):
                if self.session().get(Device, device) is not None:
                    seen.update(self.loaded(device))

        look()
        for _ in range(2):
            while self.svc.undo(self.pid):
                look()
            while self.svc.redo(self.pid):
                look()
        return seen

    def table(self) -> list[tuple[Any, ...]]:
        path = self.backup()
        with closing(sqlite3.connect(path)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'device_loads'"
            ).fetchall():
                return []
            return db.execute(
                "SELECT device_id, loaded_revision, last_download FROM device_loads "
                "WHERE NOT raised"
            ).fetchall()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    site = Site(tmp_path)
    yield site
    for pid in site.svc.list():
        site.svc.close(pid)


# -- nothing loaded since --------------------------------------------------------------------------


def test_a_device_only_edited_since_stays_loaded(site: Site) -> None:
    site.load()
    backup = site.backup()
    site.value("7")
    site.link("a")
    assert site.loaded() == ALL - {PAR, GRP}
    pair = site.pair()
    assert site.carry(backup) == (NOTHING, False)
    site.restore(backup)
    assert site.loaded() == ALL
    assert site.pair() == pair
    assert site.table() == []


def test_an_edit_is_undone_to_loaded_after_the_restore(site: Site) -> None:
    site.load()
    site.value("7")
    backup = site.backup()
    site.value("8")
    site.restore(backup)
    assert site.loaded() == ALL - {PAR}
    site.undo()
    assert site.loaded() == ALL


def test_a_device_never_loaded(site: Site) -> None:
    backup = site.backup()
    site.value("7")
    assert site.carry(backup) == (NOTHING, False)
    site.load()
    site.restore(backup)
    assert site.loaded() == set()
    assert site.carried.parts == {}
    # It holds something now.
    assert site.pair()[0] == 1 and site.pair()[1]


# -- loaded since ----------------------------------------------------------------------------------


def _new_application(site: Site) -> None:
    row = site.row()
    row.application_program_ref_id = "A-2"
    row.application_program_loaded = False
    site.session().commit()


@pytest.mark.parametrize(
    ("edit", "part", "lost"),
    [
        (lambda site: site.move(9), IA, {IA}),
        (lambda site: site.value("7"), PAR, {PAR}),
        (lambda site: site.link("a"), GRP, {GRP}),
        (
            lambda site: site.svc.set_com_object_flag(
                site.pid, site.object_of(site.dev), "transmit_flag", True
            ),
            GRP,
            {GRP},
        ),
        (
            lambda site: site.svc.set_com_object_priority(
                site.pid, site.object_of(site.dev), "High"
            ),
            GRP,
            {GRP},
        ),
        (
            lambda site: site.svc.upsert_device_binary_data(
                site.pid, site.dev, "blob", b"new"
            ),
            PAR,
            {PAR},
        ),
        (_new_application, APP, {APP, PAR, GRP}),
    ],
    ids=("address", "parameter", "link", "flag", "priority", "binary", "application"),
)
def test_a_part_loaded_since_with_other_content(
    site: Site, edit: Any, part: str, lost: set[str]
) -> None:
    site.load()
    backup = site.backup()
    edit(site)
    site.load(part)
    assert part in site.loaded()
    pair = site.pair()
    site.restore(backup)
    assert site.loaded() == ALL - lost
    assert set(site.carried.parts[site.dev]) == lost
    assert site.pair() == pair
    assert not site.everything_undone_and_redone() & lost


def test_the_order_and_the_sender_of_the_links_count(site: Site) -> None:
    site.link("a")
    second = site.link("b")
    site.load()
    backup = site.backup()
    site.svc.set_com_object_sending(site.pid, second)
    site.load(GRP)
    site.restore(backup)
    assert site.loaded() == ALL - {GRP}


def test_the_number_of_a_group_address_counts_not_its_row(site: Site) -> None:
    site.link("a")
    site.load()
    backup = site.backup()
    site.svc.set_group_address_address(site.pid, site.gas["a"], 0x0805)
    site.load(GRP)
    site.restore(backup)
    assert site.loaded() == ALL - {GRP}
    # Another group address that has the number.
    site.load()
    backup = site.backup()
    site.svc.remove_group_address(site.pid, site.gas["a"])
    site.gas["a"] = site.svc.create_group_address(site.pid, 0, 0x0801, "Again")
    site.link("a")
    assert GRP not in site.loaded()
    site.load(GRP)
    site.restore(backup)
    assert site.loaded() == ALL


def test_the_same_content_loaded_again_stays(site: Site) -> None:
    """A part the backup has as not loaded is not marked either."""
    site.link("a")
    site.load(IA, APP, GRP)
    backup = site.backup()
    site.load()
    site.restore(backup)
    assert site.loaded() == {IA, APP, GRP}
    assert site.carried.parts == {}


def test_the_part_not_loaded_before_either(site: Site) -> None:
    """The parameters were changed and only the group communication loaded: the device still has
    the old ones, but the project before does not know which."""
    site.load()
    backup = site.backup()
    site.value("7")
    site.link("a")
    site.load(GRP)
    site.restore(backup)
    assert site.loaded() == ALL - {PAR, GRP}


@pytest.mark.parametrize(
    "parts", [(APP, GRP, PAR), LOADED_FIELDS, (APP, PAR)], ids=("part", "all", "cut")
)
def test_an_unload_or_a_download_cut_off(site: Site, parts: tuple[str, ...]) -> None:
    site.load()
    row = site.row()
    row.extra_attributes = {"LoadedImage": "old", "CheckSums": "old", "Other": "1"}
    site.session().commit()
    backup = site.backup()
    site.unload(*parts)
    site.restore(backup)
    assert site.loaded() == ALL - set(parts)
    assert set(site.carried.parts[site.dev]) == set(parts)
    assert site.row().extra_attributes == {"Other": "1"}
    assert not site.everything_undone_and_redone() & set(parts)


def test_the_load_data_of_a_loaded_application_stays(site: Site) -> None:
    site.load()
    site.row().extra_attributes = {"LoadedImage": "old"}
    site.session().commit()
    backup = site.backup()
    site.value("7")
    site.load(PAR)
    site.restore(backup)
    assert site.row().extra_attributes == {"LoadedImage": "old"}


def test_another_number_of_the_line(site: Site) -> None:
    site.load()
    backup = site.backup()
    line = site.row().segment.line_id
    # Its own row stays the same: the line has another number.
    site.svc.set_topology_address(site.pid, "line", line, 9)
    site.load()
    site.restore(backup)
    assert site.loaded() == ALL - {IA}


@pytest.mark.parametrize(
    ("medium", "first", "lost"),
    [("MT-2", 0x000200000001, {IA}), ("MT-1", 1, {IA, GRP})],
    ids=("radio", "powerline has it in the tables"),
)
def test_a_new_domain_address(
    site: Site, medium: str, first: int, lost: set[str]
) -> None:
    segment = site.new_line(6, medium)
    site.svc.set_domain_address(site.pid, segment, first)
    device = site.add(5, segment=segment)
    site.load(device=device)
    backup = site.backup()
    site.svc.set_domain_address(site.pid, segment, first + 1)
    site.load(device=device)
    site.restore(backup)
    assert site.loaded(device) == ALL - lost


def test_a_device_on_no_line_has_no_address(site: Site) -> None:
    site.load()
    site.row().segment_id = None
    site.row().address = None
    site.session().commit()
    backup = site.backup()
    site.load()
    site.restore(backup)
    assert site.loaded() == ALL - {IA}


# -- back and forth --------------------------------------------------------------------------------


def test_back_to_the_state_before(site: Site) -> None:
    """Nothing is loaded between the two restores: everything the state had is loaded again, also
    of a device added since."""
    site.load()
    backup = site.backup()
    site.value("7")
    site.link("a")
    site.load()
    added = site.add(6)
    site.load(device=added)
    kept = site.restore(backup)
    assert site.loaded() == ALL - {PAR, GRP}
    assert site.session().get(Device, added) is None
    assert [entry[0] for entry in site.table()] == [added]
    old = site.restore(kept)
    assert site.loaded() == site.loaded(added) == ALL
    assert site.carried == NOTHING
    # And once more.
    kept = site.restore(old)
    assert site.loaded() == ALL - {PAR, GRP}
    site.restore(kept)
    assert site.loaded() == site.loaded(added) == ALL


def test_back_after_a_state_with_nothing_loaded(site: Site) -> None:
    """The restored state says that the application is not loaded, as after an unload that was
    not counted."""
    backup = site.backup()
    site.load()
    kept = site.restore(backup)
    assert site.loaded() == set()
    site.restore(kept)
    assert site.loaded() == ALL
    site.restore(backup)
    site.unload(APP, PAR, GRP)
    site.restore(kept)
    assert site.loaded() == set()


def test_two_histories_with_the_same_count(site: Site) -> None:
    """The restored backup is loaded again: both states have counted the same number of loads."""
    site.load()
    backup = site.backup()
    site.value("7")
    site.load()
    kept = site.restore(backup)
    site.load()
    count = site.pair()[0]
    other = site.restore(kept)
    assert site.loaded() == ALL - {PAR}
    assert site.pair()[0] >= count
    site.restore(other)
    assert site.loaded() == ALL
    # Also when it was unloaded.
    site.unload(APP, PAR, GRP)
    site.restore(kept)
    assert site.loaded() == {IA, MEDIUM}


def test_an_older_state_after_two_restores(site: Site) -> None:
    """What was loaded in between is not forgotten by a restore of a state without the device."""
    before = site.backup()
    added = site.add(6)
    site.load(device=added)
    first = site.backup()
    site.value("7", added)
    site.load(device=added)
    site.restore(before)
    site.restore(first)
    assert site.loaded(added) == set()
    assert not site.everything_undone_and_redone(added)


def test_a_state_that_was_forgotten_by_an_undo(site: Site) -> None:
    """The device was loaded again, then its adding was undone and dropped by another edit: the
    project before knows nothing of it, also not from what an older backup noted."""
    before = site.backup()
    added = site.add(6)
    site.load(device=added)
    first = site.backup()
    site.restore(before)
    second = site.backup()
    assert site.table()
    site.restore(first)
    site.value("7", added)
    site.load(device=added)
    site.undo_adding(added)
    site.svc.create_group_address(site.pid, 0, 0x0901, "New")
    site.restore(second)
    site.restore(first)
    assert site.loaded(added) == set()


@pytest.mark.parametrize("dropped", [False, True])
@pytest.mark.parametrize("unloaded", [False, True])
def test_a_load_forgotten_by_the_project_restored_before(
    site: Site, unloaded: bool, dropped: bool
) -> None:
    """The restored project had the device itself and could load it: what the restore noted of it
    does not tell alone that nothing was loaded since."""
    added = site.add(6)
    backup = site.backup()
    site.load(device=added)
    kept = site.restore(backup)
    if unloaded:
        site.unload(APP, PAR, GRP, device=added)
    else:
        site.value("7", added)
        site.load(device=added)
    site.undo_adding(added)
    if dropped:
        site.svc.create_group_address(site.pid, 0, 0x0901, "New")
    site.restore(kept)
    assert site.loaded(added) == set()
    assert not site.everything_undone_and_redone(added)


# -- devices that were removed or added ------------------------------------------------------------


def test_a_device_removed_since(site: Site) -> None:
    site.load(filter_table_digest="old")
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    assert site.carry(backup)[0] == NOTHING
    # With another load before there is nothing to compare with.
    site.undo()
    site.load(filter_table_digest="new")
    revision = site.pair()[0]
    site.svc.remove_device(site.pid, site.dev)
    site.restore(backup)
    assert site.loaded() == set()
    assert set(site.carried.parts[site.dev]) == ALL
    assert site.pair()[0] >= revision
    assert site.row().filter_table_digest == ""
    assert not site.everything_undone_and_redone()


def test_an_import_without_the_time_of_the_download(site: Site) -> None:
    """The id in the imported file tells that it is the same device."""

    def imported(source_id: str) -> None:
        row = site.row()
        row.source_id = source_id
        row.last_download, row.loaded_revision = None, 0
        for part in LOADED_FIELDS:
            setattr(row, part, True)
        site.session().commit()

    imported("P-0C01-0_DI-7")
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.restore(backup)
    assert site.loaded() == ALL
    imported("P-0C01-0_DI-8")
    site.value("7")
    site.restore(backup)
    # Another one, whose content decides.
    assert site.loaded() == ALL - {PAR}


def test_a_removal_undone_does_not_count(site: Site) -> None:
    site.load()
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.undo()
    site.unload(APP, PAR, GRP)
    site.restore(backup)
    assert site.loaded() == {IA, MEDIUM}


def test_a_device_the_project_before_does_not_know(site: Site) -> None:
    before = site.backup()
    added = site.add(6)
    site.load(device=added)
    backup = site.backup()
    # As if the older file was opened without a restore.
    site.svc.close(site.pid)
    site.pid = site.svc.open(before)
    site.restore(backup)
    assert site.loaded(added) == set()
    assert site.pair(added) == (2, None)
    assert not site.everything_undone_and_redone(added)


@pytest.mark.parametrize("again", [False, True])
def test_a_row_id_given_to_another_device(site: Site, again: bool) -> None:
    first = site.add(6)
    site.load(device=first)
    backup = site.backup()
    if again:
        site.value("7", first)
        site.load(device=first)
    site.svc.remove_device(site.pid, first)
    second = site.add(7)
    assert second == first
    site.value("8", second)
    site.load(device=second)
    kept = site.restore(backup)
    assert site.row(first).address == 6
    # Both still hold what they were loaded with. The other one's content tells nothing.
    assert site.loaded(first) == (set() if again else ALL)
    site.restore(kept)
    assert site.loaded(second) == ALL
    assert site.row(second).address == 7


def test_a_row_id_given_to_a_device_with_the_same_content(site: Site) -> None:
    """The adding of the first one was undone, so its last load is forgotten."""
    first = site.add(6)
    site.load(device=first)
    backup = site.backup()
    site.value("7", first)
    site.load(PAR, device=first)
    site.undo_adding(first)
    second = site.add(7)
    assert second == first
    site.load(device=second)
    kept = site.restore(backup)
    assert site.loaded(first) == set()
    site.restore(kept)
    assert site.loaded(second) == ALL


def test_another_device_at_the_address(site: Site) -> None:
    site.load()
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.add(6)
    other = site.add(5)
    # Not loaded yet, the first one is still there.
    assert site.carry(backup)[0] == NOTHING
    site.load(device=other)
    kept = site.restore(backup)
    assert site.loaded() == {IA}
    assert site.everything_undone_and_redone() == {IA}
    # Back again without a load in between.
    site.restore(kept)
    assert site.loaded(other) == ALL
    site.restore(backup)
    # The address may not be known any more after that, which is the safe side.
    assert site.loaded() <= {IA}


@pytest.mark.parametrize("wiped", ["cut off", "unloaded", "removed"])
@pytest.mark.parametrize("between", [False, True])
def test_the_replacement_did_not_work(site: Site, wiped: str, between: bool) -> None:
    """The first download of another device at the address was cut off, or it was unloaded with
    its address: the bus device holds nothing of the first one any more."""
    empty = site.backup()
    site.load()
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.add(6)
    other = site.add(5)
    if wiped == "cut off":
        site.unload(APP, PAR, GRP, MEDIUM, device=other)
    else:
        site.load(device=other)
        site.unload(*LOADED_FIELDS, device=other)
    if wiped == "removed":
        site.svc.remove_device(site.pid, other)
    if between:
        site.restore(empty)
    kept = site.restore(backup)
    assert site.loaded() == set()
    # Only the restore marked it as not loaded: nothing was written over the other one.
    site.restore(kept)
    assert site.carried.parts == {}


def test_another_device_only_planned_at_the_address(site: Site) -> None:
    other = site.add(9)
    site.load(device=other)
    site.load()
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.move(5, other)
    site.restore(backup)
    assert site.loaded() == site.loaded(other) == ALL


@pytest.mark.parametrize("known", [False, True])
def test_another_device_moved_to_the_address_and_all_undone(
    site: Site, known: bool
) -> None:
    other = site.add(9) if known else None
    site.load()
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    if other is None:
        site.add(6)
        other = site.add(9)
    site.move(5, other)
    site.load(device=other)
    while site.svc.undo(site.pid):
        pass
    site.restore(backup)
    assert site.loaded() == set()


@pytest.mark.parametrize("then", ["moved", "loaded", "removed"])
@pytest.mark.parametrize("between", [False, True])
def test_another_device_was_at_the_address(
    site: Site, then: str, between: bool
) -> None:
    """It was loaded there and got a new address since, which takes the bus device along."""
    empty = site.backup()
    site.load()
    backup = site.backup()
    other = site.replace()
    site.move(8, other)
    if then != "moved":
        site.load(IA, device=other)
    if then == "removed":
        site.svc.remove_device(site.pid, other)
    if between:
        site.restore(empty)
    kept = site.restore(backup)
    assert site.loaded() == set()
    # Loaded again, it holds what a later backup has.
    site.load()
    backup = site.backup()
    site.value("7")
    site.restore(backup)
    assert site.loaded() == ALL
    site.restore(kept)
    if then == "loaded" and not between:
        assert site.loaded(other) == ALL


def test_another_device_was_at_the_address_before_the_backup(site: Site) -> None:
    site.load()
    site.move(8)
    site.load()
    other = site.add(5)
    site.load(device=other)
    backup = site.backup()
    site.value("7")
    site.load(PAR)
    site.restore(backup)
    assert site.loaded() == ALL - {PAR}
    assert site.loaded(other) == ALL


def test_another_device_at_the_address_before_a_new_one(site: Site) -> None:
    """The new address is not loaded in the backup, so the device is still at the old one."""
    site.load()
    site.move(8)
    backup = site.backup()
    other = site.add(5)
    site.load(device=other)
    site.restore(backup)
    assert site.loaded() == set()
    site.undo()
    assert site.loaded() == set()


def test_a_forgotten_load_of_another_device_at_the_address(site: Site) -> None:
    """The undone step that added it still tells that it was loaded."""
    first = site.add(6)
    backup = site.backup()
    site.undo_adding(first)
    second = site.add(6)
    site.load(device=second)
    kept = site.restore(backup)
    site.load(device=first)
    site.undo_adding(first)
    site.restore(kept)
    assert not site.loaded(second) & {APP, PAR, GRP}


def test_the_device_at_the_address_unloaded_before_going_back(site: Site) -> None:
    site.load()
    backup = site.backup()
    other = site.replace()
    kept = site.restore(backup)
    site.unload(APP, PAR, GRP)
    site.restore(kept)
    assert site.loaded(other) == {IA}


@pytest.mark.parametrize("restored", [False, True])
def test_another_device_at_the_address_that_is_gone_too(
    site: Site, restored: bool
) -> None:
    """It was removed, or the project before knows it only from an earlier restore."""
    empty = site.backup()
    site.load()
    backup = site.backup()
    other = site.replace()
    if restored:
        site.restore(empty)
    else:
        site.svc.remove_device(site.pid, other)
    site.restore(backup)
    assert site.loaded() <= {IA}


def test_a_device_replaced_before_the_backup(site: Site) -> None:
    """The removed one was loaded at the address before: that tells nothing."""
    site.load()
    other = site.replace()
    backup = site.backup()
    site.value("7", other)
    site.restore(backup)
    assert site.loaded(other) == ALL
    assert site.carried.parts == {}


def test_the_same_address_in_another_installation(site: Site) -> None:
    site.load()
    backup = site.backup()
    second = site.svc.add_installation(site.pid, "Second")
    area = site.svc.create_area(site.pid, second, 1, "One", medium_type="MT-0")
    line = site.svc.create_line(site.pid, area, 1, "One")
    segment = next(
        ln.segments[0].id
        for a in site.svc.topology(site.pid, second).areas
        for ln in a.lines
        if ln.id == line
    )
    other = site.add(5, segment=segment)
    site.load(device=other)
    site.restore(backup)
    assert site.loaded() == ALL


@pytest.mark.parametrize(("address", "left"), [(7, set[str]()), (5, {IA})])
def test_another_device_with_the_serial_number(
    site: Site, address: int, left: set[str]
) -> None:
    site.load(serial_number="AAAA")
    backup = site.backup()
    site.svc.remove_device(site.pid, site.dev)
    site.add(6)
    other = site.add(address)
    # Only typed in: nothing was loaded into it yet.
    site.svc.set_device_commissioning(site.pid, other, serial_number="AAAA")
    assert site.carry(backup)[0] == NOTHING
    site.load(device=other)
    kept = site.restore(backup)
    assert site.loaded() == left
    site.restore(kept)
    assert site.loaded(other) == ALL


# -- the history of the backup ---------------------------------------------------------------------


@pytest.mark.parametrize("composite", [False, True])
def test_a_device_the_backup_removed(site: Site, composite: bool) -> None:
    """Its undo brings it back as loaded only while nothing was loaded since."""
    site.load()
    if composite:
        other = site.add(6)
        store = site.svc._state(site.pid).store  # type: ignore[attr-defined]
        removals: list[Any] = [
            RemoveDevice(target_id=device) for device in (site.dev, other)
        ]
        store.append(CompositeEvent(events=[CompositeEvent(events=removals)]))
    else:
        site.svc.remove_device(site.pid, site.dev)
    backup = site.backup()
    site.undo()
    assert site.loaded() == ALL
    assert site.carry(backup) == (NOTHING, False)

    site.value("7")
    site.load()
    revision = site.pair()[0]
    kept = site.restore(backup)
    site.undo()
    assert site.loaded() == set()
    assert site.pair() == (revision, None)
    assert not site.everything_undone_and_redone()
    site.restore(kept)
    assert not site.loaded() & {PAR}


def test_a_device_the_backup_removed_with_its_line(site: Site) -> None:
    segment = site.new_line(6)
    device = site.add(5, segment=segment)
    site.load(device=device)
    site.svc.remove_line(site.pid, site.row(device).segment.line_id)
    backup = site.backup()
    assert site.carry(backup) == (NOTHING, False)
    # Another line with the number, and another device at the address.
    other = site.add(5, segment=site.new_line(6))
    site.load(device=other)
    site.restore(backup)
    site.undo()
    assert site.loaded(device) == set()


def test_a_removed_device_does_not_get_the_load_of_the_next_one(site: Site) -> None:
    """The next one got its id: only one of them holds what was loaded."""
    first = site.add(6)
    site.svc.remove_device(site.pid, first)
    second = site.add(7)
    assert second == first
    site.load(device=second)
    backup = site.backup()
    site.value("7", second)
    site.load(device=second)
    kept = site.restore(backup)
    site.unload(APP, PAR, GRP, device=second)
    site.restore(kept)
    assert not site.loaded(second) & {APP, PAR, GRP}


def test_a_device_whose_adding_was_undone(site: Site) -> None:
    """A redo does not tell what the device holds, so nothing counts as loaded."""
    start = site.svc.cursor(site.pid)
    added = site.add(6)
    site.load(device=added)
    site.undo(site.svc.cursor(site.pid) - start)
    backup = site.backup()
    site.redo_all()
    assert site.loaded(added) == ALL
    site.value("7", added)
    site.load(device=added)
    revision = site.pair(added)[0]
    kept = site.restore(backup)
    site.redo_all()
    assert site.loaded(added) == set()
    assert site.pair(added)[0] >= revision
    assert not site.everything_undone_and_redone(added)
    # What it holds since the redo is not known.
    site.restore(kept)
    assert site.loaded(added) == set()


def test_an_undone_adding_the_project_before_does_not_know(site: Site) -> None:
    start = site.svc.cursor(site.pid)
    added = site.add(6)
    never = site.backup()
    site.load(device=added)
    site.undo(site.svc.cursor(site.pid) - start)
    backup = site.backup()
    site.svc.create_group_address(site.pid, 0, 0x0901, "New")
    site.restore(backup)
    site.redo_all()
    assert site.loaded(added) == set()
    # Without a load there is nothing to change.
    site.restore(never)
    site.undo(2)
    assert not site.carry(site.backup())[1]


def test_the_undone_steps_of_the_backup_mark_nothing(site: Site) -> None:
    site.load()
    site.value("7")
    site.load()
    site.undo(2)
    assert site.loaded() == ALL - {PAR}
    backup = site.backup()
    site.redo_all()
    site.value("8")
    site.load()
    site.restore(backup)
    assert PAR not in site.everything_undone_and_redone()


# -- files of version 0.18 -------------------------------------------------------------------------


def _as_of_0_18(path: Path) -> Path:
    """The file without the counts, which that version did not keep."""
    with closing(sqlite3.connect(path)) as db, db:
        for ident, raw in db.execute("SELECT id, data FROM events").fetchall():
            data = json.loads(raw)
            for part in (data, *data.get("rows", ())):
                for name in ("loaded_revision", "revision"):
                    part.pop(name, None)
            db.execute(
                "UPDATE events SET data = ? WHERE id = ?", (json.dumps(data), ident)
            )
        db.execute("ALTER TABLE devices DROP COLUMN loaded_revision")
    return path


def _open(site: Site, path: Path) -> None:
    site.svc.close(site.pid)
    site.pid = site.svc.open(path)


def test_files_without_counts(site: Site) -> None:
    site.load()
    backup = _as_of_0_18(site.backup())
    site.value("7")
    edited = _as_of_0_18(site.backup())
    site.load()
    loaded = _as_of_0_18(site.backup())
    _open(site, edited)
    assert site.pair()[0] == 0
    site.restore(shutil.copy(backup, site.folder / "again.xknx"))
    assert site.loaded() == ALL
    _open(site, loaded)
    site.restore(backup)
    assert site.loaded() == ALL - {PAR}
    assert PAR not in site.everything_undone_and_redone()


@pytest.mark.parametrize("removed", [False, True])
def test_an_unload_that_was_not_counted(site: Site, removed: bool) -> None:
    site.load()
    backup = _as_of_0_18(site.backup())
    site.unload(APP, PAR, GRP)
    if removed:
        site.svc.remove_device(site.pid, site.dev)
    _open(site, _as_of_0_18(site.backup()))
    site.restore(backup)
    assert site.loaded() <= {IA, MEDIUM}
    assert site.pair()[0] == 1


# -- filter tables ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "since", "kept"),
    [
        ("one", "two", "two"),
        (None, "two", "two"),
        ("one", None, "one"),
        (None, None, ""),
    ],
)
def test_the_filter_table_the_coupler_holds(
    site: Site, before: str | None, since: str | None, kept: str
) -> None:
    """One that is not known counts as outdated."""
    site.load(filter_table_digest=before)
    backup = site.backup()
    site.load(filter_table_digest=since)
    site.restore(backup)
    assert site.loaded() == ALL
    assert site.row().filter_table_digest == kept


def test_a_filter_table_noted_since(site: Site) -> None:
    site.load()
    backup = site.backup()
    site.svc.store_loaded_filter_tables(site.pid, {site.dev: "noted"})
    site.restore(backup)
    assert site.row().filter_table_digest == "noted"
    assert site.carried.tables == {site.dev}


# -- KNX Data Secure ---------------------------------------------------------------------------------


def _secured(site: Site, address: int = 6) -> int:
    """A securely commissioned device linked to group address "b"."""
    if not site.svc.is_password_protected(site.pid):
        site.svc.set_project_password(site.pid, _PASSWORD)
    device = site.add(address, secure_commissioning=True)
    site.link("b", device)
    return device


def _new_key(site: Site, key: str) -> None:
    """A key as it is stored, which is compared without decrypting it."""
    site.session().get_one(GroupAddress, site.gas["b"]).security_key = f"enc1:{key}"
    site.session().commit()


def _reopen(site: Site, backup: Path) -> None:
    path = site.folder / "secure.xknx"
    shutil.copy(backup, path)
    site.carried = site.svc.carry_loaded_state(site.pid, path)
    site.svc.close(site.pid)
    site.pid = site.svc.open(path, _PASSWORD)


def test_a_secured_group_address_with_another_key(site: Site) -> None:
    device = _secured(site)
    _new_key(site, "AAAA")
    site.load()
    site.load(device=device)
    backup = site.backup()
    site.load(device=device)
    # The sequence numbers and keys a download notes are no difference.
    assert site.carry(backup)[0].parts == {}
    _new_key(site, "BBBB")
    site.load(device=device)
    _reopen(site, backup)
    assert site.loaded(device) == ALL - {GRP}
    assert site.carried.parts == {device: (GRP,)}


def test_another_sender_on_a_secured_group_address(site: Site) -> None:
    device = _secured(site)
    sender = _secured(site, 7)
    site.load(device=device)
    site.load(device=sender)
    backup = site.backup()
    site.move(8, sender)
    site.load(device=device)
    site.load(device=sender)
    _reopen(site, backup)
    assert site.loaded(device) == ALL - {GRP}
    assert IA not in site.loaded(sender)


def test_a_coupler_with_a_secured_group_address(site: Site) -> None:
    coupler = site.add(0)
    site.load(device=coupler)
    plain = site.backup()
    site.load(device=coupler)
    site.restore(plain)
    assert site.loaded(coupler) == ALL
    _secured(site)
    site.load(device=coupler)
    backup = site.backup()
    site.load(device=coupler)
    _reopen(site, backup)
    assert site.loaded(coupler) == ALL - {GRP}


def _with_subtrees(site: Site, device: int, subtrees: Mapping[str, str]) -> None:
    site.row(device).extra_subtrees = dict(subtrees)
    site.session().commit()


@pytest.mark.parametrize(
    ("after", "same"),
    [
        ('<Security ToolKey="enc1:AAAA" LoadedToolKey="x" SequenceNumber="9"/>', True),
        ('<Security ToolKey="enc1:BBBB"/>', False),
        ("<Security", False),
    ],
)
def test_the_security_data_without_what_a_download_notes(
    site: Site, after: str, same: bool
) -> None:
    _with_subtrees(
        site,
        site.dev,
        {"Security": '<Security ToolKey="enc1:AAAA" SequenceNumber="1"/>'},
    )
    site.load()
    backup = site.backup()
    _with_subtrees(site, site.dev, {"Security": after, "LoadedKeys": "<LoadedKeys/>"})
    site.load()
    site.restore(backup)
    assert (GRP in site.loaded()) is same


def test_a_partner_of_a_point_to_point_link(site: Site) -> None:
    site.row().source_id = "P-0C01-0_DI-7"
    installation = site.session().query(Installation).one()
    other = site.add(6)
    site.load()
    site.load(device=other)
    backup = site.backup()
    installation.p2p_links_xml = '<P2PLinks><X Ref="P-0C01-0_DI-7"/></P2PLinks>'
    site.session().commit()
    site.load()
    site.load(device=other)
    site.restore(backup)
    assert site.loaded() == ALL - {GRP}
    assert site.loaded(other) == ALL


# -- the medium configuration -----------------------------------------------------------------------


def test_a_new_name_is_not_in_a_tp_device(site: Site) -> None:
    site.load()
    backup = site.backup()
    site.svc.set_device_name(site.pid, site.dev, "Renamed")
    site.svc.set_ip_routing(site.pid, multicast_address="239.0.0.7")
    site.load()
    site.restore(backup)
    assert site.loaded() == ALL


def _attribute(name: str, value: str) -> Any:
    def change(site: Site) -> None:
        row = site.session().query(Installation).one()
        row.extra_attributes = {**(row.extra_attributes or {}), name: value}
        site.session().commit()

    return change


@pytest.mark.parametrize(
    ("change", "same"),
    [
        (lambda s: s.svc.set_device_name(s.pid, s.dev, "Renamed"), False),
        (
            lambda s: s.svc.set_device_ip_config(
                s.pid, s.dev, assign="Fixed", ip_address="10.0.0.8"
            ),
            False,
        ),
        (lambda s: s.load(mac_address="70:B3:D5:DC:8E:11"), True),
        (lambda s: s.svc.set_additional_address(s.pid, s.dev, 1, 78), False),
        (_attribute("IPRoutingMulticastAddress", "239.0.0.7"), False),
        (_attribute("IPRoutingBackboneKey", "enc1:AAAA"), False),
        (_attribute("IPSyncLatencyFraction", "0.2"), False),
        (_attribute("Name", "Other"), True),
        (
            lambda s: _with_subtrees(
                s,
                s.dev,
                {
                    "BusInterfaces": '<BusInterfaces><BusInterface RefId="1"/></BusInterfaces>'
                },
            ),
            False,
        ),
    ],
    ids=(
        "name",
        "fixed address",
        "MAC address",
        "tunnel",
        "multicast",
        "backbone key",
        "sync latency",
        "another attribute",
        "interfaces",
    ),
)
def test_the_settings_of_an_ip_device(site: Site, change: Any, same: bool) -> None:
    site.svc.set_device_ip_config(
        site.pid, site.dev, assign="Fixed", ip_address="10.0.0.7"
    )
    site.svc.set_additional_address(site.pid, site.dev, 1, 77)
    site.load()
    backup = site.backup()
    change(site)
    site.load()
    site.restore(backup)
    assert (MEDIUM in site.loaded()) is same


def test_an_assigned_address_is_no_setting(site: Site) -> None:
    site.svc.set_device_ip_config(site.pid, site.dev, assign="Auto")
    site.load()
    backup = site.backup()
    site.load(ip_address="10.0.0.9")
    site.restore(backup)
    assert site.loaded() == ALL


@pytest.mark.parametrize("tunnel", [True, False])
def test_an_ip_device_on_another_line(site: Site, tunnel: bool) -> None:
    """Only its tunnels have the number of the line in the medium configuration."""
    segment = site.new_line(7)
    site.svc.set_device_ip_config(site.pid, site.dev, assign="Auto")
    if tunnel:
        site.svc.set_additional_address(site.pid, site.dev, 1, 77)
    site.load()
    backup = site.backup()
    site.svc.move_device(site.pid, site.dev, segment, 5)
    site.load()
    site.restore(backup)
    assert site.loaded() == ALL - ({IA, MEDIUM} if tunnel else {IA})


def test_the_group_address_of_a_tunnel_gets_another_number(site: Site) -> None:
    site.session().get_one(GroupAddress, site.gas["a"]).source_id = "P-0C01-0_GA-1"
    _with_subtrees(
        site,
        site.dev,
        {
            "BusInterfaces": '<BusInterfaces><BusInterface RefId="1"><Connectors>'
            '<Connector GroupAddressRefId="P-0C01-0_GA-1"/>'
            "</Connectors></BusInterface></BusInterfaces>"
        },
    )
    site.load()
    backup = site.backup()
    site.svc.set_group_address_address(site.pid, site.gas["a"], 0x0805)
    site.load()
    site.restore(backup)
    assert site.loaded() == ALL - {GRP, MEDIUM}


# -- the service ---------------------------------------------------------------------------------------


def test_the_open_project_is_only_read(site: Site) -> None:
    """What it knows counts, not the file that is at its path now."""
    site.load()
    backup = site.backup()
    site.value("7")
    site.load()
    path = site.folder / "p.xknx"
    before = path.read_bytes()
    assert site.carry(backup)[0].parts == {site.dev: (PAR,)}
    assert path.read_bytes() == before
    assert site.loaded() == ALL
    # It still works.
    site.value("8")
    site.undo()
    if os.name != "nt":  # Windows does not delete an open file.
        path.unlink()
    assert site.carry(backup)[0].parts == {site.dev: (PAR,)}


def test_nothing_is_an_undo_step(site: Site) -> None:
    site.load()
    backup = site.backup()
    steps = [entry.id for entry in site.svc.history(site.pid)]
    site.value("7")
    site.load()
    site.restore(backup)
    assert [entry.id for entry in site.svc.history(site.pid)] == steps


def test_a_missing_backup(site: Site) -> None:
    missing = site.folder / "missing.xknx"
    with pytest.raises(FileNotFoundError):
        site.svc.carry_loaded_state(site.pid, missing)
    assert not missing.exists()


def test_a_backup_that_cannot_be_written_stays_as_it_was(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj.core import carry_loaded as module

    site.load()
    backup = site.backup()
    site.value("7")
    site.load()
    before = backup.read_bytes()

    def fail(_self: object) -> None:
        raise RuntimeError("no")

    monkeypatch.setattr(cast(Any, module)._Carry, "note", fail)
    with pytest.raises(RuntimeError):
        site.svc.carry_loaded_state(site.pid, backup)
    assert backup.read_bytes() == before
    assert not list(site.folder.glob("*-journal"))


# -- another project, imported over the one of the backup -------------------------------------------


@pytest.fixture
def imported(tmp_path: Path) -> Iterator[Site]:
    """The project that was imported over the one of the backup. Its device has the same id."""
    folder = tmp_path / "imported"
    folder.mkdir()
    site = Site(folder)
    yield site
    for pid in site.svc.list():
        site.svc.close(pid)


def _as_imported(site: Site, source_id: str) -> None:
    """No step added the device, as after the import of a .knxproj."""
    site.row().source_id = source_id
    site.session().query(Event).delete()
    site.session().commit()
    path = site.backup()
    site.svc.close(site.pid)
    site.pid = site.svc.open(path)


_THIS, _OTHER = "P-0C01-0_DI-7", "P-0C09-0_DI-7"
_EARLY, _LATE = "2026-03-01T10:00:00Z", "2026-04-01T10:00:00Z"


@pytest.mark.parametrize("source_id", [_THIS, _OTHER])
def test_the_device_of_another_import_is_another_one(
    site: Site, imported: Site, source_id: str
) -> None:
    """At the same address and with the same content: only the id in the file tells them apart."""
    site.load(at=_EARLY)
    _as_imported(site, _THIS)
    backup = site.backup()
    imported.load(at=_LATE)
    _as_imported(imported, source_id)
    imported.restore(backup)
    if source_id == _THIS:
        assert imported.loaded() == ALL
        assert imported.row().last_download == _LATE
    else:
        # Another device was loaded at the address since, and its download is not this one's.
        assert imported.loaded() == set()
        assert imported.row().last_download is None


def test_another_import_at_another_address_takes_nothing(
    site: Site, imported: Site
) -> None:
    site.load(at=_EARLY)
    _as_imported(site, _THIS)
    backup = site.backup()
    imported.move(9)
    imported.load(at=_LATE)
    _as_imported(imported, _OTHER)
    imported.restore(backup)
    assert imported.row().last_download != _LATE


@pytest.mark.parametrize("time", [None, _EARLY], ids=["no time", "the same time"])
def test_the_same_load_of_another_import_is_not_the_same(
    site: Site, imported: Site, time: str | None
) -> None:
    for each, source_id in ((site, _THIS), (imported, _OTHER)):
        each.load(at=_EARLY)
        each.row().last_download, each.row().loaded_revision = time, 0
        _as_imported(each, source_id)
    backup = site.backup()
    imported.restore(backup)
    assert not imported.loaded() & {APP, PAR, GRP}


def test_a_moved_device_of_an_import_is_still_the_same(site: Site) -> None:
    """The step that moved it does not tell its id in the file."""
    site.load(at=_EARLY)
    _as_imported(site, _THIS)
    backup = site.backup()
    site.move(9)
    site.undo()
    assert site.loaded() == ALL
    site.restore(backup)
    assert site.loaded() == ALL
    site.move(9)
    site.load(IA, at=_LATE)
    site.move(5)
    site.load(IA)
    site.restore(backup)
    assert site.loaded() == ALL


def test_the_notes_of_another_import_are_not_shared(site: Site, imported: Site) -> None:
    """A restore in the imported project noted a load of its device, which has the same id."""
    _as_imported(imported, _OTHER)
    older = imported.backup()
    imported.load(at=_LATE)
    imported.restore(older)
    assert [n.shared for n in imported.session().query(DeviceLoad) if not n.raised] == [
        True
    ]
    site.load(at=_EARLY)
    _as_imported(site, _THIS)
    backup = site.backup()
    imported.restore(backup)
    assert not imported.loaded() & {APP, PAR, GRP}
    notes = imported.session().query(DeviceLoad).filter_by(last_download=_LATE)
    assert {note.shared for note in notes} == {False}
