"""After an edit only the group addresses it can have changed are read again, and the list is the
same as one read anew: whatever is not known to leave the others alone has all of them read."""

from __future__ import annotations

import random
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from loaded_secure_peers_support import _chain, _closed, _Site, site
from security_steps_support import _Products, _random_event, _random_project, project
from security_table_reads_support import _rows_read
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, SAWarning
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService, ProjectWriteError
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.core.address_writes import (
    NEW_OR_GONE,
    READ_EACH_TIME,
    changed_addresses,
)
from xknxeditor.proj.core.event_store import EventStore
from xknxeditor.proj.core.ga_security import ProjectSecurity
from xknxeditor.proj.core.service import GroupAddressInfo
from xknxeditor.proj.models import (
    Base,
    Device,
    GroupAddress,
    GroupRange,
    ModuleInstance,
)

__all__ = ["_closed", "project", "site"]

type _Listed = list[tuple[int, GroupAddressInfo]]


def _session(svc: ProjectService, pid: str) -> Session:
    return svc._state(pid).session  # type: ignore[attr-defined]


def _one_by_one(svc: ProjectService, pid: str) -> _Listed:
    """The list put together from a read of each group address of its own, secured as the
    whole project decides it."""
    session = _session(svc, pid)
    session.expire_all()
    rows = session.query(GroupAddress.id, GroupAddress.group_range_id)
    read = [
        (range_id, svc.group_address(pid, ga_id))
        for ga_id, range_id in rows.order_by(GroupAddress.id).all()
    ]
    secured = ProjectSecurity(session).secured_anywhere
    assert {info.id for _range, info in read if info.data_secure} == secured
    return read


def _check(svc: ProjectService, pid: str, step: str = "") -> _Listed:
    listed = svc.grouped_addresses(pid)
    assert listed == _one_by_one(svc, pid), step
    return listed


@pytest.fixture
def evaluated(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """How often the security was decided, of what."""
    found: Counter[str] = Counter()
    init = ProjectSecurity.__init__

    def counted(self: ProjectSecurity, session: Session, *, for_tables: bool = False):
        found["for the tables" if for_tables else "whole project"] += 1
        init(self, session, for_tables=for_tables)

    monkeypatch.setattr(ProjectSecurity, "__init__", counted)
    return found


def _plain(site: _Site) -> tuple[ProjectService, str, int, int]:
    """Two devices in the clear with a free group object, and a free group address."""
    for number, name in enumerate(("P1", "P2")):
        site.add(name, 20 + number, secure=False)
    free = [
        site.svc.create_group_address(site.pid, 0, 0x3000 + n, f"Free {n}")
        for n in range(3)
    ]
    return site.svc, site.pid, site.objects["P1"], free[0]


_EDITS: dict[str, Callable[[ProjectService, str, int, int], object]] = {
    "link": lambda svc, pid, co, ga: svc.link_com_object(pid, co, ga, sending=True),
    "renumber": lambda svc, pid, _co, ga: svc.set_group_address_address(
        pid, ga, 0x3080
    ),
    "rename": lambda svc, pid, _co, ga: svc.rename_group_address(pid, ga, "Renamed"),
}


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("edit", _EDITS)
def test_one_changed_group_address_has_one_read(
    site: _Site, evaluated: Counter[str], edit: str, secured: bool
) -> None:
    if secured:
        _chain(site)
    svc, pid, com_object, ga = _plain(site)
    session = _session(svc, pid)
    before = svc.grouped_addresses(pid)
    read: list[int] = []
    for more in (0, 400):
        group = session.get_one(GroupAddress, ga).group_range_id
        session.add_all(
            GroupAddress(group_range_id=group, address=0x3100 + number)
            for number in range(more)
        )
        session.commit()
        before = svc.grouped_addresses(pid)
        steps: list[Callable[[], object]] = [
            lambda: _EDITS[edit](svc, pid, com_object, ga),
            lambda: svc.undo(pid),
            lambda: svc.redo(pid),
            lambda: svc.undo(pid),
        ]
        for step in steps:
            step()
            evaluated.clear()
            with _rows_read(session, "group_addresses.central") as addresses:
                after = svc.grouped_addresses(pid)
            assert addresses == [1]
            assert evaluated["whole project"] == 0
            assert evaluated["for the tables"] <= 1
            # The others are the same objects.
            changed = [
                new[1].id
                for old, new in zip(before, after, strict=True)
                if old is not new
            ]
            assert changed == [ga]
            before = after
        _EDITS[edit](svc, pid, com_object, ga)
        with _rows_read(session) as rows:
            svc.grouped_addresses(pid)
        read.append(sum(rows))
        svc.undo(pid)
        _check(svc, pid)
    # However many group addresses the project has.
    assert read[1] == read[0]


def _grown(session: Session, ga: int, more: int) -> None:
    """``more`` group addresses in the group of ``ga``."""
    group = session.get_one(GroupAddress, ga).group_range_id
    session.add_all(
        GroupAddress(group_range_id=group, address=0x3100 + number)
        for number in range(more)
    )
    session.commit()


def test_new_and_deleted_group_addresses_leave_the_others_unread(site: _Site) -> None:
    """However many group addresses the project has, only those created are read."""
    svc, pid, com_object, ga = _plain(site)
    svc.link_com_object(pid, com_object, ga, sending=True)
    session = _session(svc, pid)
    _grown(session, ga, 400)
    before = svc.grouped_addresses(pid)

    def read_after(step: Callable[[], object]) -> list[int]:
        """The group addresses read for the list after ``step``; the others stay the same
        objects."""
        nonlocal before
        step()
        with _rows_read(session, "group_addresses.central") as addresses:
            after = svc.grouped_addresses(pid)
        kept = {id(entry) for entry in before}
        assert sum(id(entry) not in kept for entry in after) == sum(addresses)
        before = _check(svc, pid)
        return addresses

    assert read_after(lambda: svc.create_group_address(pid, 0, 0x30F0, "New")) == [1]
    assert read_after(lambda: svc.undo(pid)) in ([], [0])
    assert read_after(lambda: svc.redo(pid)) == [1]
    # A linked one, which comes back with its link.
    assert read_after(lambda: svc.remove_group_address(pid, ga)) in ([], [0])
    assert read_after(lambda: svc.undo(pid)) == [1]

    def several() -> None:
        """The id of the one deleted last is given to the next one created, as another program
        with the project open can do: this one gives it to no other."""
        newest = max(info.id for _range_id, info in before)
        svc.remove_group_address(pid, newest)
        svc._state(pid).store._highest_removed_address = 0
        assert svc.create_group_address(pid, 0, 0x30F1, "Same id") == newest
        svc.create_group_address(pid, 0, 0x30F2, "One more")

    assert read_after(several) == [2]

    # A new group, and a group deleted with what is in it.
    assert read_after(lambda: svc.create_group_address(pid, 0, 0x3801, "Else")) == [1]
    group = next(g for g in svc.group_ranges(pid, 0) if g.address == "7")
    assert read_after(lambda: svc.remove_group_range(pid, group.id)) in ([], [0])
    assert read_after(lambda: svc.undo(pid)) == [1]


def test_a_device_that_comes_or_goes_has_only_its_group_addresses_read(
    site: _Site,
) -> None:
    """However many group addresses the project has: those linked to the device."""
    svc, pid, com_object, ga = _plain(site)
    svc.link_com_object(pid, com_object, ga, sending=True)
    session = _session(svc, pid)
    _grown(session, ga, 400)
    device = site.devices["P1"]
    segment = session.get_one(Device, device).segment_id
    assert segment is not None
    session.add(
        ModuleInstance(
            device_id=device, instance_id="MD-1_M-1_MI-1", ref_id="M-1_A-1_MD-1_M-1"
        )
    )
    session.commit()
    _check(svc, pid)

    def read_after(step: Callable[[], object]) -> int:
        step()
        with _rows_read(session, "group_addresses.central") as addresses:
            svc.grouped_addresses(pid)
        _check(svc, pid)
        return sum(addresses)

    modules = [("MD-1_M-1_MI-1", "M-1_A-1_MD-1_M-1")]
    assert read_after(lambda: svc.remove_device(pid, device)) == 1
    assert read_after(lambda: svc.undo(pid)) == 1
    added = lambda: svc.add_device(  # noqa: E731
        pid, segment, "M-1_H-1_P-1", address=99, module_instances=modules
    )
    assert read_after(added) == 0


@pytest.mark.parametrize("secured", [False, True])
def test_the_list_and_a_group_address_have_the_security_decided_once(
    site: _Site, evaluated: Counter[str], secured: bool
) -> None:
    """An open window reads its group addresses one by one after each edit."""
    if secured:
        _chain(site)
    svc, pid, com_object, ga = _plain(site)
    for edit in _EDITS.values():
        edit(svc, pid, com_object, ga)
        evaluated.clear()
        listed = dict((info.id, info) for _range, info in svc.grouped_addresses(pid))
        assert {ident: svc.group_address(pid, ident) for ident in listed} == listed
        assert evaluated["whole project"] == 0
        assert evaluated["for the tables"] <= 1


def test_an_edit_that_changes_no_entry_keeps_the_list(site: _Site) -> None:
    svc, pid, _com_object, _ga = _plain(site)
    listed = svc.grouped_addresses(pid)
    count = svc.address_writes(pid)
    device = _session(svc, pid).get_one(Device, site.devices["P1"])
    assert device.segment_id is not None
    svc.move_device(pid, device.id, device.segment_id, 77)
    assert svc.address_writes(pid) > count
    assert svc.grouped_addresses(pid) is listed
    _check(svc, pid)


def test_a_list_once_given_stays_as_it_was(site: _Site) -> None:
    svc, pid, com_object, ga = _plain(site)
    listed = svc.grouped_addresses(pid)
    before = [(range_id, info, list(info.links)) for range_id, info in listed]
    svc.link_com_object(pid, com_object, ga, sending=True)
    assert svc.grouped_addresses(pid) is not listed
    assert [(r, info, info.links) for r, info in listed] == before


@pytest.mark.parametrize("seed", range(24))
def test_the_list_is_the_one_read_anew(
    project: tuple[ProjectService, str], seed: int
) -> None:
    """After random steps, their undo and redo, steps that fail, and with none, some or all
    devices commissioned securely."""
    rng = random.Random(seed)
    svc, pid = project
    areas = _random_project(
        svc,
        pid,
        rng,
        secure=rng.choice([0, 0.4, 0.8, 1.0]),
        forced=rng.choice([0, 0.33]),
    )
    session = _session(svc, pid)
    if seed % 3 == 0:
        # Nothing can be secured.
        for device in session.query(Device):
            device.extra_subtrees = None
        session.query(GroupAddress).update({"security_mode": None})
        session.commit()
    svc.set_security_context(pid, _Products())
    store: EventStore = svc._state(pid).store  # type: ignore[attr-defined]

    def some(model: Any) -> int:
        ids = [i for (i,) in session.query(model.id).order_by(model.id)]
        return rng.choice(ids or [0])

    def edit() -> object:
        """Of what the list shows, beside what the security depends on."""
        ga, group = some(GroupAddress), some(GroupRange)
        raw = rng.randrange(0x800, 0x7FFF)
        return rng.choice(
            [
                lambda: svc.rename_group_address(pid, ga, str(raw)),
                lambda: svc.set_group_address_address(pid, ga, raw),
                lambda: svc.create_group_address(pid, 0, raw, "New"),
                lambda: svc.remove_group_address(pid, ga),
                lambda: svc.create_group_range(pid, 0, None, "New"),
                lambda: svc.create_group_range(pid, 0, group, "New"),
                lambda: svc.remove_group_range(pid, group),
                lambda: svc.move_group_range(pid, group, some(GroupRange)),
                lambda: svc.move_group_address(pid, ga, group),
                lambda: svc.set_comment(pid, "group_address", ga, str(raw)),
                lambda: svc.rename_group_range(pid, group, str(raw)),
                lambda: svc.set_group_range_security(
                    pid, group, rng.choice(["Auto", "On", "Off"])
                ),
                lambda: svc.set_group_range_written_by_another_program(
                    pid, group, rng.random() < 0.5
                ),
                lambda: svc.remove_device(pid, some(Device)),
                lambda: svc.set_secure_commissioning(
                    pid, some(Device), rng.random() < 0.5
                ),
            ]
        )()

    _check(svc, pid, "start")
    for number in range(50):
        events = [
            _random_event(session, rng, areas) for _ in range(rng.choice([1, 1, 3]))
        ]
        step = events[0] if len(events) == 1 else ev.CompositeEvent(events=events)
        name = f"{number} {step!r}"
        try:
            if rng.random() < 0.5:
                name = f"{number} edit"
                edit()
            else:
                store.append(step)
        except (IntegrityError, SAWarning, ValueError, KeyError):
            _check(svc, pid, f"failed {name}")
            continue
        if rng.random() < 0.8:
            _check(svc, pid, name)
        if rng.random() < 0.4:
            store.undo()
            _check(svc, pid, f"undo {name}")
            store.redo()
            _check(svc, pid, f"redo {name}")
        elif rng.random() < 0.2:
            store.undo()
    _check(svc, pid, "end")


def test_what_is_taken_back_is_read_again(site: _Site) -> None:
    svc, pid, _com_object, ga = _plain(site)
    session = _session(svc, pid)
    names = lambda: {info.id: info.name for _range, info in svc.grouped_addresses(pid)}  # noqa: E731
    assert names()[ga] == "Free 0"
    row = session.get_one(GroupAddress, ga)
    nested = session.begin_nested()
    row.name = "Lost"
    assert names()[ga] == "Lost"
    nested.rollback()
    assert names()[ga] == "Free 0"
    row.name = "Lost"
    assert names()[ga] == "Lost"
    session.rollback()
    assert names()[ga] == "Free 0"
    _check(svc, pid)


def test_nothing_is_lost_when_a_read_fails(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, pid, _com_object, ga = _plain(site)
    svc.grouped_addresses(pid)
    svc.rename_group_address(pid, ga, "Renamed")

    def locked(*_args: object) -> object:
        raise OSError("locked")

    with monkeypatch.context() as patched:
        patched.setattr(ProjectService, "_style", locked)
        with pytest.raises(OSError, match="locked"):
            svc.grouped_addresses(pid)
    assert "Renamed" in {info.name for _range, info in _check(svc, pid)}


def test_a_group_address_of_another_program_shows_with_its_link(site: _Site) -> None:
    """It wrote past the history, so the next edit is not refused."""
    svc, pid, com_object, ga = _plain(site)
    path = Path(_session(svc, pid).get_bind().url.database)  # type: ignore[union-attr]
    svc.grouped_addresses(pid)
    with closing(sqlite3.connect(path)) as db, db:
        columns = [
            name
            for _n, name, *_ in db.execute("PRAGMA table_info(group_addresses)")
            if name != "id"
        ]
        db.execute(
            f"INSERT INTO group_addresses (id, {', '.join(columns)}) "
            f"SELECT 9000, {', '.join(columns)} FROM group_addresses WHERE id = ?",
            (ga,),
        )
        db.execute(
            "INSERT INTO com_object_links (com_object_id, group_address_id, is_sending) "
            "VALUES (?, 9000, 0)",
            (com_object,),
        )
    svc.link_com_object(pid, com_object, ga, sending=True)
    assert 9000 in {info.id for _range, info in _check(svc, pid)}


def test_what_a_second_editor_changed_shows_after_the_refused_step(
    site: _Site,
) -> None:
    svc, pid, com_object, ga = _plain(site)
    svc.grouped_addresses(pid)
    second = ProjectService()
    path = Path(_session(svc, pid).get_bind().url.database)  # type: ignore[union-attr]
    other = second.open(path, "test-only")
    second.rename_group_address(other, ga, "Theirs")
    with pytest.raises(ProjectWriteError):
        svc.link_com_object(pid, com_object, ga, sending=True)
    assert "Theirs" in {info.name for _range, info in _check(svc, pid)}


def test_two_projects_keep_their_own(site: _Site, tmp_path: Path) -> None:
    svc, pid, _com_object, ga = _plain(site)
    other = svc.create(tmp_path / "other.xknx", "P-OTHER")
    first = svc.create_group_address(other, 0, 0x0801, "Other")
    listed = _check(svc, pid)
    assert len(_check(svc, other)) == 1
    svc.rename_group_address(other, first, "Renamed")
    assert svc.grouped_addresses(pid) is listed
    assert [info.name for _range, info in _check(svc, other)] == ["Renamed"]
    svc.rename_group_address(pid, ga, "Mine")
    _check(svc, pid)
    svc.close(other)


@pytest.mark.parametrize(
    ("statement", "parameters", "many", "changed"),
    [
        (
            "UPDATE group_addresses SET name=? WHERE group_addresses.id = ?",
            ("x", 7),
            False,
            {7},
        ),
        (
            "UPDATE group_addresses SET group_range_id=?, address=? "
            "WHERE group_addresses.id = ?",
            [(3, 1, 7), (3, 2, 8)],
            True,
            {7, 8},
        ),
        ("DELETE FROM com_object_links WHERE id = ?", (1,), False, set()),
        ("INSERT INTO com_object_links (id) VALUES (?)", (1,), False, set()),
        ("UPDATE devices SET address=? WHERE devices.id = ?", (1, 2), False, set()),
        # Which ones is not clear.
        ("UPDATE group_addresses SET name=?", ("x",), False, None),
        ("UPDATE group_addresses SET name=? WHERE address = ?", ("x", 7), False, None),
        (
            "UPDATE group_addresses SET name=? WHERE group_addresses.id != ?",
            ("x", 7),
            False,
            None,
        ),
        (
            "UPDATE group_addresses SET name=? WHERE group_addresses.id = ? OR id = ?",
            ("x", 7, 8),
            False,
            None,
        ),
        (
            "UPDATE group_addresses SET name=? WHERE group_addresses.id IN (?, ?)",
            ("x", 7, 8),
            False,
            None,
        ),
        ("INSERT INTO group_addresses (id) VALUES (?)", (7,), False, {NEW_OR_GONE}),
        (
            "INSERT INTO group_addresses (address, name) VALUES (?, ?), (?, ?)",
            (1, "x", 2, "y"),
            False,
            {NEW_OR_GONE},
        ),
        ("DELETE FROM group_addresses WHERE group_addresses.id = ?", (7,), False, {7}),
        (
            "DELETE FROM group_addresses WHERE group_addresses.id = ?",
            [(7,), (8,)],
            True,
            {7, 8},
        ),
        ("INSERT INTO group_addresses SELECT * FROM old", (), False, None),
        (
            "INSERT INTO group_addresses (id, name) VALUES (?, ?) "
            "ON CONFLICT (id) DO UPDATE SET name = excluded.name",
            (7, "x"),
            False,
            None,
        ),
        ("INSERT INTO group_ranges (id) VALUES (?)", (7,), False, {NEW_OR_GONE}),
        (
            "DELETE FROM group_ranges WHERE group_ranges.id = ?",
            (7,),
            False,
            {NEW_OR_GONE},
        ),
        ("DELETE FROM group_ranges WHERE parent_id = ?", (7,), False, None),
        (
            "DELETE FROM group_addresses WHERE group_addresses.group_range_id = ?",
            (7,),
            False,
            None,
        ),
        ("DELETE FROM group_addresses", (), False, None),
        (
            "UPDATE group_ranges SET name=? WHERE group_ranges.id = ?",
            ("x", 7),
            False,
            None,
        ),
        ("UPDATE projects SET group_address_style=?", ("Free",), False, None),
        ("INSERT INTO something_new (id) VALUES (?)", (7,), False, None),
        ("VACUUM", (), False, None),
    ],
)
def test_the_group_addresses_a_write_can_change(
    statement: str, parameters: Any, many: bool, changed: set[int] | None
) -> None:
    assert changed_addresses(statement, parameters, many) == changed


def test_the_entries_read_no_table_that_is_read_each_time(site: _Site) -> None:
    """So a write of one of those tables alone changes no entry but by its links and security,
    which are read each time."""
    svc, pid, _com_object, _ga = _plain(site)
    state = svc._state(pid)  # type: ignore[attr-defined]
    read: list[str] = []

    def record(*args: Any) -> None:
        read.append(str(args[2]))

    event.listen(state.engine, "before_cursor_execute", record)
    try:
        assert svc._read_ga_infos(state, {}, set())  # type: ignore[attr-defined]
    finally:
        event.remove(state.engine, "before_cursor_execute", record)
    assert read
    assert not [s for s in read for table in READ_EACH_TIME if table in s]
    assert set(Base.metadata.tables) >= READ_EACH_TIME


def test_a_statement_past_the_objects_counts(site: _Site) -> None:
    svc, pid, _com_object, _ga = _plain(site)
    svc.grouped_addresses(pid)
    session = _session(svc, pid)
    session.execute(text("UPDATE group_addresses SET name = 'All'"))
    session.commit()
    assert {info.name for _range, info in _check(svc, pid)} == {"All"}
