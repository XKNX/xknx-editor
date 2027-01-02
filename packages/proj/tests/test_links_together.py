"""Links made as one step (:meth:`ProjectService.link_com_objects`), and links that follow each
other in a composite: the project is that of the single steps, with far fewer SQL statements."""

from __future__ import annotations

import random
import shutil
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from packages.proj.tests.loaded_secure_peers_support import _chain, _Site
from packages.proj.tests.loaded_secure_peers_support import site as site
from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.events import (
    CompositeEvent,
    Event,
    LinkComObject,
    SetGroupAddressDatapointType,
)
from xknxeditor.proj.models import ComObject, ComObjectLink, Device, GroupAddress
from xknxeditor.proj.models import Event as EventModel

_TIMES = {"last_modified", "last_download"}
_Links = list[tuple[int, int, bool]]


def _session(svc: ProjectService, pid: str) -> Session:
    return svc._state(pid).session  # pyright: ignore[reportPrivateUsage]


def _stored(svc: ProjectService, pid: str) -> dict[str, list[dict[str, Any]]]:
    """Every row of the project, without the history and the times."""
    session = _session(svc, pid)
    tables = session.scalars(
        text("SELECT name FROM sqlite_master WHERE type = 'table'")
    )
    return {
        table: sorted(
            (
                {key: value for key, value in row.items() if key not in _TIMES}
                for row in session.execute(text(f"SELECT * FROM {table}")).mappings()
            ),
            key=repr,
        )
        for table in set(tables) - {"events", "project_times"}
    }


def _single_steps(svc: ProjectService, pid: str, links: _Links) -> list[int | None]:
    """The links one after the other, as one undo step."""
    start, made = svc.cursor(pid), list[int | None]()
    for com_object, address, sending in links:
        try:
            made.append(svc.link_com_object(pid, com_object, address, sending=sending))
        except ValueError:
            made.append(None)
    svc.group_since(pid, start)
    return made


@contextmanager
def _statements(svc: ProjectService, pid: str) -> Generator[list[str]]:
    engine, found = _session(svc, pid).get_bind(), list[str]()

    def note(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        found.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    try:
        yield found
    finally:
        event.remove(engine, "before_cursor_execute", note)


_Place = tuple[ProjectService, str, dict[int, list[int]], list[int]]


def _place(path: Path) -> _Place:
    """Devices with four objects each and their ids, two of three commissioned securely, on group
    addresses of every Security, some with links and some objects with a sending link already."""
    svc = ProjectService()
    pid = svc.create(path, "P-SEC")
    svc.set_project_password(pid, "test-only")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    addresses = [
        svc.create_group_address(pid, 0, 0x0800 + number, f"G{number}")
        for number in range(1, 9)
    ]
    devices: dict[int, list[int]] = {}
    for number in range(1, 7):
        device = svc.add_device(
            pid,
            segment,
            "M-1_H-1_P-1",
            address=number,
            name=f"D{number}",
            com_objects=[(f"O-{at}_R-1", None) for at in range(4)],
            secure_commissioning=number % 3 != 0,
        )
        row = _session(svc, pid).get_one(Device, device)
        devices[device] = sorted(co.id for co in row.com_objects)
    ids = list(devices)
    for device, at, address in ((0, 0, 0), (1, 0, 0), (1, 1, 1), (2, 0, 2), (3, 0, 2)):
        svc.link_com_object(pid, devices[ids[device]][at], addresses[address])
    svc.link_com_object(pid, devices[ids[0]][1], addresses[3])
    svc.set_group_address_security(pid, addresses[3], "On")
    svc.set_group_address_security(pid, addresses[4], "Off")
    return svc, pid, devices, addresses


def _loaded(svc: ProjectService, pid: str, devices: list[int]) -> None:
    for device in devices:
        svc.set_device_commissioning(
            pid,
            device,
            application_program_loaded=True,
            communication_part_loaded=True,
            download=True,
        )


@pytest.mark.parametrize("seed", range(12))
def test_the_project_is_that_of_the_single_steps(tmp_path: Path, seed: int) -> None:
    """With what counts as loaded, the ids and who sends, also after a download in between."""
    states: list[list[Any]] = []
    svc, pid, devices, addresses = _place(tmp_path / "p.xknx")
    svc.close(pid)
    for way in (_single_steps, ProjectService.link_com_objects):
        chance = random.Random(seed)
        # Copies: every project has keys of its own.
        copy = shutil.copy(tmp_path / "p.xknx", tmp_path / f"{len(states)}.xknx")
        pid = svc.open(copy, password="test-only")
        ids = list(devices)
        _loaded(svc, pid, chance.sample(ids, 5))
        # Several links of one object, several of them sending, and all kinds of devices.
        links = [
            (chance.choice(devices[device]), address, chance.random() < 0.3)
            for device in chance.sample(ids, 3)
            for address in chance.sample(addresses, 4)
        ]
        before = _stored(svc, pid)
        made = way(svc, pid, links)
        after = _stored(svc, pid)
        assert svc.undo(pid)
        assert _stored(svc, pid) == before
        assert svc.redo(pid)
        assert _stored(svc, pid) == after
        downloaded = chance.sample(ids, 2)
        _loaded(svc, pid, downloaded)
        found = [made, before, after]
        for _ in downloaded:
            assert svc.undo(pid)
        assert svc.undo(pid)
        found.append(_stored(svc, pid))
        assert svc.redo(pid)
        found.append(_stored(svc, pid))
        assert svc.undo(pid)
        found.append(_stored(svc, pid))
        states.append(found)
        svc.close(pid)
    assert states[0] == states[1]


def test_a_refused_link_leaves_the_others(tmp_path: Path) -> None:
    svc, pid, devices, addresses = _place(tmp_path / "p.xknx")
    plain = list(devices.values())[5]
    steps = len(svc.history(pid))
    wanted = [(plain[0], addresses[3], True), (plain[0], addresses[5], False)]
    refused, made = svc.link_com_objects(pid, wanted)
    assert refused is None
    link = _session(svc, pid).get_one(ComObjectLink, made)
    # The first one of the object that is made sends.
    assert (link.group_address_id, link.is_sending) == (addresses[5], True)
    # One link is stored as it always was; none is no step.
    assert svc.history(pid)[0].event_type == "LinkComObject"
    assert svc.link_com_objects(pid, wanted[:1]) == [None]
    assert svc.link_com_objects(pid, []) == []
    assert len(svc.history(pid)) == steps + 1
    svc.close(pid)


@pytest.mark.parametrize("secure", [False, True])
def test_the_statements_do_not_grow_with_the_links(site: _Site, secure: bool) -> None:
    """Made, undone and redone."""
    svc, pid = site.svc, site.pid
    counts: list[list[int]] = []
    for number, size in enumerate((5, 60), start=1):
        device = svc.add_device(
            pid,
            site.segment,
            "M-1_H-1_P-1",
            address=number,
            com_objects=[(f"O-{at}_R-1", None) for at in range(size)],
            secure_commissioning=secure,
        )
        objects = [
            co.id for co in _session(svc, pid).get_one(Device, device).com_objects
        ]
        links = [
            (co, svc.create_group_address(pid, 0, number * 0x100 + at, ""), True)
            for at, co in enumerate(objects)
        ]
        counts.append([])
        steps: tuple[Callable[[], object], ...] = (
            lambda links=links: svc.link_com_objects(pid, links),
            lambda: svc.undo(pid),
            lambda: svc.redo(pid),
        )
        for step in steps:
            with _statements(svc, pid) as found:
                step()
            counts[-1].append(len(found))
    few, many = counts
    assert all(b - a <= 3 for a, b in zip(few, many, strict=True)), counts


def test_a_step_of_an_earlier_version_is_undone_and_redone(site: _Site) -> None:
    """Its links are one after the other in one composite, each with what it marked."""
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    before = _stored(svc, pid)
    a, b, c = (site.objects[name] for name in "ABC")
    g1, g2, g3 = (site.gas[name] for name in ("G1", "G2", "G3"))
    _single_steps(svc, pid, [(b, g1, True), (a, g3, False), (c, g3, False)])
    after = _stored(svc, pid)
    stored = _session(svc, pid).query(EventModel).order_by(EventModel.id.desc())
    data = stored.first()
    assert data is not None
    kinds = [inner["type"] for inner in data.data["events"]]
    assert kinds == ["LinkComObject"] * 3
    assert site.marked() == {"A", "B", "C"}
    assert svc.undo(pid)
    assert _stored(svc, pid) == before
    assert svc.redo(pid)
    assert _stored(svc, pid) == after
    assert g2  # linked already, it stays out of the step


def test_links_between_other_events_keep_their_order(site: _Site) -> None:
    """The second link takes the sending over from the first, with another event in between."""
    _chain(site)
    svc, pid = site.svc, site.pid
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    c, g1, g3 = site.objects["C"], site.gas["G1"], site.gas["G3"]
    before = _stored(svc, pid)
    events: list[Event] = [
        SetGroupAddressDatapointType(group_address_id=g1, datapoint_type="DPST-1-1"),
        LinkComObject(com_object_id=c, group_address_id=g3, is_sending=True),
        SetGroupAddressDatapointType(group_address_id=g3, datapoint_type="DPST-1-1"),
        LinkComObject(com_object_id=c, group_address_id=g1, is_sending=True),
    ]
    state.store.append(CompositeEvent(events=events))

    def sending() -> dict[int, bool]:
        links = _session(svc, pid).get_one(ComObject, c).links
        return {link.group_address_id: link.is_sending for link in links}

    assert sending() == {g3: False, g1: True}
    after = _stored(svc, pid)
    assert svc.undo(pid)
    assert _stored(svc, pid) == before
    assert svc.redo(pid)
    assert _stored(svc, pid) == after


def test_a_redo_forgets_what_was_loaded_before_the_first_time(site: _Site) -> None:
    """The links are a step in the step and have noted that A was loaded. When all is redone it
    is not, and the next undo does not say it is. The last event leaves the tables as they were,
    so the whole step notes nothing."""
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    start = svc.cursor(pid)
    links = [(site.objects["B"], site.gas[name], False) for name in ("G1", "G3")]
    for link in svc.link_com_objects(pid, links):
        assert link is not None
        svc.unlink_com_object(pid, link)
    svc.group_since(pid, start)
    assert site.marked() == {"A", "B"}
    assert svc.undo(pid)
    assert site.marked() == set()
    session = _session(svc, pid)
    for name in ("A", "B"):
        row = session.get_one(Device, site.devices[name])
        row.communication_part_loaded = False
    session.commit()
    assert svc.redo(pid) and svc.undo(pid)
    assert site.marked() == {"A", "B"}


def test_a_link_to_a_group_address_that_is_gone_changes_nothing(site: _Site) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    before = _stored(svc, pid)
    links = [
        (site.objects["C"], site.gas["G3"], False),
        (site.objects["C"], 999, False),
    ]
    with pytest.raises(Exception, match="FOREIGN KEY"):
        svc.link_com_objects(pid, links)
    assert _stored(svc, pid) == before
    assert _session(svc, pid).get(GroupAddress, 999) is None
    assert svc.link_com_objects(pid, links[:1]) != [None]


def test_linking_again_adds_no_second_link(site: _Site) -> None:
    """One after the other and in one step, also twice in the same step. It only lets the object
    send on the group address, where a new link would."""
    _chain(site)
    svc, pid = site.svc, site.pid
    c, g1, g3 = site.objects["C"], site.gas["G1"], site.gas["G3"]

    def links() -> dict[int, bool]:
        rows = _session(svc, pid).query(ComObjectLink).filter_by(com_object_id=c)
        found = [(row.group_address_id, row.is_sending) for row in rows]
        assert len(found) == len(dict(found))
        return dict(found)

    for link in _session(svc, pid).get_one(ComObject, c).links[:]:
        svc.unlink_com_object(pid, link.id)
    first, again, other = svc.link_com_objects(
        pid, [(c, g1, False), (c, g1, False), (c, g3, False)]
    )
    assert first == again != other
    assert links() == {g1: True, g3: False}
    steps = len(svc.history(pid))
    assert svc.link_com_object(pid, c, g1, sending=True) == first
    assert svc.link_com_object(pid, c, g3, derive_datapoint_type="DPST-1-1") == other
    assert svc.link_com_objects(pid, [(c, g3, False), (c, g1, True)]) == [other, first]
    assert len(svc.history(pid)) == steps
    assert svc.link_com_object(pid, c, g3, sending=True) == other
    assert links() == {g1: False, g3: True}
    assert svc.link_com_objects(pid, [(c, g1, True)]) == [first]
    assert links() == {g1: True, g3: False}
    assert len(svc.history(pid)) == steps + 2
    assert svc.undo(pid) and svc.undo(pid)
    assert links() == {g1: True, g3: False}
