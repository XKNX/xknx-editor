"""KNX Data Secure: comparing the security tables reads and decides only what can be in one, with
the same result as from every group address (see ``ProjectSecurity``'s ``for_tables``)."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, SAWarning
from sqlalchemy.orm import Session
from test_loaded_secure_peers import _chain, _Site, site
from test_security_steps import _random_event, _random_project, project, proxied

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import ga_security
from xknxeditor.proj.core.event_store import EventStore
from xknxeditor.proj.core.events import CompositeEvent
from xknxeditor.proj.core.ga_security import (
    ProjectSecurity,
    SecurityContext,
    device_security_tables,
    project_security,
    secured_group_addresses,
    set_security_context,
)
from xknxeditor.proj.models import (
    ComObject,
    Device,
    DeviceAdditionalAddress,
    GroupAddress,
    Line,
    Segment,
)

__all__ = ["project", "proxied", "site"]


class _Asked(SecurityContext):
    """Couplers by their name and an interface on the first additional address, a tunnel. Counts
    what it is asked."""

    def __init__(self) -> None:
        self.asked: Counter[tuple[object, ...]] = Counter()

    def product(self, device: Device) -> str:
        return device.name

    def coupler(self, device: Device) -> tuple[bool, bool]:
        self.asked["coupler", device.name] += 1
        return device.name in ("Coupler", "Proxy"), device.name == "Proxy"

    def interface_index(self, device: Device, ref_id: str) -> int:
        self.asked["index", device.name, ref_id] += 1
        return 1 if ref_id == "BI-2" else 0

    def is_tunnel(self, device: Device, ref_id: str) -> bool:
        self.asked["tunnel", device.name, ref_id] += 1
        return ref_id == "BI-2"

    def can_send(self, com_object: ComObject) -> bool:
        self.asked["object", com_object.id] += 1
        return com_object.transmit_flag is not False


def _session(svc: ProjectService, pid: str) -> Session:
    return svc._state(pid).session  # type: ignore[attr-defined]


@contextmanager
def _rows_read(session: Session, having: str = "") -> Iterator[list[int]]:
    """The number of rows each query inside (of those ``having`` this) gives."""
    asked: list[tuple[str, Any]] = []
    rows: list[int] = []

    def note(_connection: Any, _cursor: Any, statement: str, given: Any, *_: Any):
        if having in " ".join(statement.split()):
            asked.append((statement, given))

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield rows
    finally:
        event.remove(engine, "before_cursor_execute", note)
    connection = session.connection()
    rows += [len(connection.exec_driver_sql(*query).all()) for query in asked]


def _assign(
    session: Session, device: Device, assigned: dict[str, list[int]], address: int
) -> None:
    """Assigns group addresses to the bus interfaces of the device, by their id."""
    interfaces = "".join(
        f'<BusInterface RefId="{ref_id}"><Connectors>'
        + "".join(f'<Connector GroupAddressRefId="GA-{ga}" />' for ga in ids)
        + "</Connectors></BusInterface>"
        for ref_id, ids in assigned.items()
    )
    device.extra_subtrees = {
        **(device.extra_subtrees or {}),
        "BusInterfaces": f"<BusInterfaces>{interfaces}</BusInterfaces>",
    }
    device.additional_addresses = [DeviceAdditionalAddress(address=address)]
    session.commit()


def _tables(session: Session) -> dict[int, frozenset[Any]]:
    session.expire_all()
    session.info.pop("_project_security", None)
    return device_security_tables(session)


def test_free_group_addresses_are_not_read(site: _Site) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    session = _session(svc, pid)
    for ga in session.query(GroupAddress):
        ga.source_id = f"P-1_GA-{ga.id}"
    _assign(
        session,
        session.get_one(Device, site.devices["A"]),
        {"BI-1": [site.gas["G1"]]},
        40,
    )
    with _rows_read(session) as before:
        tables = _tables(session)
    assert tables
    for number in range(300):
        svc.create_group_address(pid, 0, 0x4000 + number, "")
    for ga in session.query(GroupAddress):
        ga.source_id = f"P-1_GA-{ga.id}"
    session.commit()
    with _rows_read(session) as after:
        assert _tables(session) == tables
    # A new main and middle group.
    assert sum(after) <= sum(before) + 4


def test_devices_in_the_clear_have_no_objects_read(site: _Site) -> None:
    _chain(site)
    session = _session(site.svc, site.pid)
    context = _Asked()
    set_security_context(session, context)
    tables = _tables(session)
    senders = {key for key in context.asked if key[0] == "object"}
    assert senders
    for number in range(20):
        name = f"Plain {number}"
        site.add(name, 100 + number, secure=False)
        site.gas[name] = site.svc.create_group_address(
            site.pid, 0, 0x4000 + number, name
        )
        site.link(name, name)
    context.asked.clear()
    with _rows_read(session, "FROM com_objects") as read:
        assert _tables(session) == tables
    assert sum(read) == len(senders)
    # Each one once, however many tables hold it.
    asked = {key: n for key, n in context.asked.items() if key[0] == "object"}
    assert asked == dict.fromkeys(senders, 1)


def test_a_product_is_asked_about_once(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    _random_project(svc, pid, random.Random(1))
    session = _session(svc, pid)
    context = _Asked()
    set_security_context(session, context)
    for device in session.query(Device).filter(Device.name == "Device"):
        _assign(session, device, {"BI-1": [1], "BI-2": [2, 3]}, 40 + device.id)
    context.asked.clear()
    assert _tables(session)
    asked = {k: n for k, n in context.asked.items() if k[0] != "object"}
    assert {key[0] for key in asked} == {"coupler", "index", "tunnel"}
    assert set(asked.values()) == {1}


def test_each_product_is_asked_about(site: _Site) -> None:
    """A coupler and a Security Proxy at once: neither is taken for the other."""
    svc, pid = site.svc, site.pid
    session = _session(svc, pid)
    set_security_context(session, _Asked())
    feeding = {"Coupler": site.add("Coupler", 0)}
    line = svc.create_line(pid, site.area, 9, "Other")
    site.segment = session.get_one(Line, line).segments[0].id
    feeding["Proxy"] = site.add("Proxy", 0)
    domains = ProjectSecurity(session).domains
    assert {domain.proxy for domain in domains.domains} >= {feeding["Proxy"]}
    assert feeding["Coupler"] not in {domain.proxy for domain in domains.domains}


@pytest.mark.parametrize("seed", range(16))
def test_the_tables_are_those_of_all_group_addresses(
    project: tuple[ProjectService, str], monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """After random steps, their undo and redo: what is left out changes no table, and nothing
    :meth:`ProjectService.security_table_sizes` counts."""
    rng = random.Random(seed)
    svc, pid = project
    areas = _random_project(svc, pid, rng, secure=rng.choice([0.4, 0.8, 1.0]))
    session = _session(svc, pid)
    store: EventStore = svc._state(pid).store  # type: ignore[attr-defined]
    set_security_context(session, _Asked())
    for device in rng.sample(session.query(Device).order_by(Device.id).all(), 3):
        ids = {
            ref: rng.sample(range(1, 9), rng.randint(0, 2)) for ref in ("BI-1", "BI-2")
        }
        _assign(session, device, ids, 40 + device.id)
    held = 0

    def compare(step: str) -> None:
        nonlocal held
        # Also when there are too many values for one statement.
        with monkeypatch.context() as patch:
            patch.setattr(ga_security, "_IN_ONE_STATEMENT", 2)
            tables, sizes = _tables(session), svc.security_table_sizes(pid)
        session.info.pop("_project_security", None)
        whole = project_security(session)
        assert not whole.for_tables
        assert device_security_tables(session) == tables, step
        assert svc.security_table_sizes(pid) == sizes, step
        # The other one is not taken for the whole project.
        session.info["_project_security"] = ProjectSecurity(session, for_tables=True)
        assert project_security(session).secured_anywhere == whole.secured_anywhere
        # Those with Security "On" that no table can hold are added to the smaller one.
        session.info.pop("_project_security", None)
        assert secured_group_addresses(session) == whole.secured_anywhere, step
        assert session.info["_project_security"].for_tables
        for line in (None, 0x1100, 0x1200, 0x2100):
            domain = None if line is None else whole.local_domain(line)
            sent = {
                ga.address
                for ga in session.query(GroupAddress)
                if whole.sent_secured(ga.id, domain)
            }
            keys, secured = svc.connection_group_security(pid, line)
            assert secured == sent & keys.keys(), step
            assert session.info["_project_security"].for_tables
        held += bool(tables)

    compare("start")
    for _ in range(30):
        events = [
            _random_event(session, rng, areas) for _ in range(rng.choice([1, 1, 3]))
        ]
        step = events[0] if len(events) == 1 else CompositeEvent(events=events)
        text = repr(step)
        try:
            store.append(step)
        except (IntegrityError, SAWarning):
            continue  # what one event removed, the other needs
        compare(text)
        if rng.random() < 0.4:
            store.undo()
            compare(f"undo {text}")
            store.redo()
            compare(f"redo {text}")
    assert held


def test_the_sizes_of_a_device_in_the_clear(site: _Site) -> None:
    """Asked for one, all group addresses count: with Security ``On`` its own are secured."""
    _chain(site)
    site.add("Plain", 90, secure=False)
    site.link("Plain", "G3")
    session = _session(site.svc, site.pid)
    session.get_one(GroupAddress, site.gas["G3"]).security_mode = "On"
    session.commit()
    plain = site.devices["Plain"]
    assert site.svc.security_table_sizes(site.pid, [plain])[plain][0] == 1


@pytest.fixture
def forced(site: _Site) -> tuple[_Site, Session]:
    """A chain beside a group address with Security ``On`` that nothing uses: it is secured, but
    in no table."""
    _chain(site)
    session = _session(site.svc, site.pid)
    session.get_one(GroupAddress, site.gas["G3"]).security_mode = "On"
    session.commit()
    return site, session


def test_what_is_enough_for_the_tables_is_not_taken_for_all(
    forced: tuple[_Site, Session],
) -> None:
    site, session = forced
    for_tables = project_security(session, for_tables=True)
    assert site.gas["G3"] not in for_tables.secured_anywhere
    assert project_security(session, for_tables=True) is for_tables

    whole = project_security(session)
    assert whole is not for_tables
    assert whole.state(site.gas["G3"]) == "secure"
    # The whole one is enough for both, and is not replaced by the smaller one.
    assert project_security(session, for_tables=True) is whole
    assert device_security_tables(session)
    assert project_security(session) is whole


@pytest.mark.parametrize("by", ["comparison", "sizes"])
def test_all_group_addresses_count_after_the_tables_were_computed(
    forced: tuple[_Site, Session], by: str
) -> None:
    site, session = forced
    if by == "comparison":
        assert device_security_tables(session)
    else:
        assert site.svc.security_table_sizes(site.pid)
    # Nothing was written in between, so what they computed is still there.
    assert session.info["_project_security"].for_tables
    assert site.gas["G3"] in secured_group_addresses(session)
    _keys, sent_secured = site.svc.connection_group_security(site.pid, None)
    assert session.get_one(GroupAddress, site.gas["G3"]).address in sent_secured


def test_a_group_forces_security_on_a_group_address_nothing_uses(
    forced: tuple[_Site, Session],
) -> None:
    site, session = forced
    unused = session.get_one(GroupAddress, site.gas["G3"])
    unused.security_mode = "Auto"
    session.commit()
    assert unused.id not in secured_group_addresses(session)
    assert unused.group_range is not None
    unused.group_range.security_mode = "On"
    session.commit()
    assert unused.id in secured_group_addresses(session)
    unused.security_mode = "On"
    unused.group_range.security_mode = "Off"
    session.commit()
    assert unused.id not in secured_group_addresses(session)


def test_what_a_group_forces_is_read_once(
    forced: tuple[_Site, Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """All group addresses are read for it: kept with the evaluation, and as long."""
    site, session = forced
    unused = session.get_one(GroupAddress, site.gas["G3"])
    unused.security_mode = "Auto"
    assert unused.group_range is not None
    unused.group_range.security_mode = "On"
    session.commit()
    read: list[None] = []
    modes = ga_security.effective_modes

    def counted(session: Session, ids: Any = None) -> dict[int, str | None]:
        if ids is None:
            read.append(None)
        return modes(session, ids)

    monkeypatch.setattr(ga_security, "effective_modes", counted)
    for _ in range(2):
        assert unused.id in secured_group_addresses(session)
    site.svc.connection_group_security(site.pid, None)
    session.info.pop("_project_security")
    read.clear()
    for _ in range(2):
        assert unused.id in secured_group_addresses(session)
    _keys, sent = site.svc.connection_group_security(site.pid, None)
    assert unused.address in sent
    assert len(read) == 1
    unused.group_range.security_mode = None
    session.commit()
    assert unused.id not in secured_group_addresses(session)


def test_a_project_without_keys_asks_nothing_more(site: _Site) -> None:
    """Most projects: nothing is secured, so a connection has nothing to know."""
    site.add("Plain", 90, secure=False)
    site.link("Plain", "G1")
    session = _session(site.svc, site.pid)
    session.expire_all()
    with _rows_read(session, "group_addresses.address AS") as read:
        assert site.svc.connection_group_security(site.pid, 0x1100) == ({}, set())
    assert sum(read) == 0


@pytest.mark.parametrize("for_tables", [True, False])
@pytest.mark.parametrize("change", ["written", "waiting", "taken back", "products"])
def test_nothing_is_reused_after_a_change(
    forced: tuple[_Site, Session], for_tables: bool, change: str
) -> None:
    site, session = forced
    linked = session.get_one(GroupAddress, site.gas["G1"])
    if change == "taken back":
        linked.security_mode = "Off"
        session.flush()
    before = project_security(session, for_tables=for_tables)
    if change == "taken back":
        session.rollback()
    elif change == "products":
        set_security_context(session, _Asked())
    else:
        linked.security_mode = "Off"
        if change == "written":
            session.flush()
    for wanted in (True, False):
        now = project_security(session, for_tables=wanted)
        assert now is not before
        secured = site.gas["G1"] in now.secured_anywhere
        assert secured == (change in ("taken back", "products"))


class _TwoProducts(SecurityContext):
    """Of the product "Two", the interface BI-1 is a tunnel on the second additional address; of
    any other it is on the first one and no tunnel."""

    def product(self, device: Device) -> str:
        return device.name.split()[0]

    def interface_index(self, device: Device, ref_id: str) -> int:
        return 2 if device.name.startswith("Two") else 1

    def is_tunnel(self, device: Device, ref_id: str) -> bool:
        return device.name.startswith("Two")


def test_devices_of_one_product_keep_what_is_their_own(site: _Site) -> None:
    """The line, the additional addresses and whether an interface is secured are the device's,
    only what the application tells is the product's."""
    svc, pid = site.svc, site.pid
    session = _session(svc, pid)
    set_security_context(session, _TwoProducts())
    ga = site.gas["G1"]
    session.get_one(GroupAddress, ga).source_id = f"P-1_GA-{ga}"
    first = site.add("Two A", 1)
    other = site.add("One", 3)
    line = svc.create_line(pid, site.area, 9, "Other")
    segments = [site.segment, session.get_one(Line, line).segments[0].id]
    site.segment = segments[1]
    second = site.add("Two B", 1)
    lines = [
        (segment.line.area.address << 12) | (segment.line.address << 8)
        for segment in (session.get_one(Segment, ident) for ident in segments)
    ]
    for number, ident in enumerate((first, other, second)):
        device = session.get_one(Device, ident)
        _assign(session, device, {"BI-1": [ga]}, 40)
        if ident != other:
            device.additional_addresses.append(
                DeviceAdditionalAddress(address=50 + number)
            )
        if ident == second:
            subtrees = dict(device.extra_subtrees or {})
            subtrees["BusInterfaces"] = subtrees["BusInterfaces"].replace(
                'RefId="BI-1"', 'RefId="BI-1" IsSecureEnabled="false"'
            )
            device.extra_subtrees = subtrees
    session.commit()

    security = ProjectSecurity(session, for_tables=True)
    assert {
        (device.id, link.segment, link.secure)
        for link, device in security.interfaces[ga]
    } == {
        (first, segments[0], True),
        (other, segments[0], True),
        (second, segments[1], False),
    }
    assert set(security.tunnels[ga]) == {
        (lines[0] | 50, first),
        (lines[1] | 52, second),
    }


@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("limit", [10_000, 2])
def test_an_assigned_group_address_is_found_by_the_end_of_its_id(
    site: _Site, monkeypatch: pytest.MonkeyPatch, limit: int, empty: bool
) -> None:
    monkeypatch.setattr(ga_security, "_IN_ONE_STATEMENT", limit)
    session = _session(site.svc, site.pid)
    # Ends of several lengths, one id without an underscore, one end used twice and an empty one.
    sources = ["P-1_GA-9", "P-1_GA-10", "GA-Ä", "P-1_", "P-1_GA-7", "P-2_GA-7", ""]
    ids = [
        site.svc.create_group_address(site.pid, 0, 0x4000 + number, "")
        for number in range(len(sources))
    ]
    for ga_id, source in zip(ids, sources, strict=True):
        session.get_one(GroupAddress, ga_id).source_id = source
    device = session.get_one(Device, site.add("A", 1))
    _assign(session, device, {"BI-1": []}, 40)
    refs = ["GA-9", "P-1_GA-10", "GA-Ä", "GA-7", "GA-99", *(["P-1_"] if empty else [])]
    subtrees = dict(device.extra_subtrees or {})
    subtrees["BusInterfaces"] = subtrees["BusInterfaces"].replace(
        "<Connectors>",
        "<Connectors>"
        + "".join(f'<Connector GroupAddressRefId="{ref}" />' for ref in refs),
    )
    device.extra_subtrees = subtrees
    session.commit()
    # The last one of an end counts.
    expected = {ids[0], ids[1], ids[2], ids[5]} | ({ids[3]} if empty else set())
    assert ProjectSecurity(session, for_tables=True).interfaces.keys() == expected


def test_a_new_address_of_what_only_a_tunnel_uses(proxied: _Site) -> None:
    """No link tells of it, but the Security Proxy translates it."""
    svc, pid = proxied.svc, proxied.pid
    session = _session(svc, pid)
    ga = proxied.gas["G1"]
    session.get_one(GroupAddress, ga).source_id = f"P-1_GA-{ga}"
    device = session.get_one(Device, proxied.devices["A"])
    _assign(session, device, {"BI-1": [ga]}, 40)
    proxied.check(lambda: svc.set_group_address_address(pid, ga, 0x4001), {"Proxy"})


def test_an_interface_is_no_longer_secured(site: _Site) -> None:
    """Of two devices of one product, only the one it is changed for."""
    svc, pid = site.svc, site.pid
    session = _session(svc, pid)
    site.add("S", 1)
    for name, ga in (("One A", "G1"), ("One B", "G2")):
        session.get_one(GroupAddress, site.gas[ga]).source_id = f"GA-{site.gas[ga]}"
        site.add(name, 10 + site.gas[ga])
        device = session.get_one(Device, site.devices[name])
        _assign(session, device, {"BI-1": [site.gas[ga]]}, 40 + site.gas[ga])
        site.link("S", ga)
    set_security_context(session, _TwoProducts())
    site.loaded()
    assert site.marked() == set()
    before = _tables(session)[site.devices["S"]]
    device = session.get_one(Device, site.devices["One B"])
    subtrees = dict(device.extra_subtrees or {})
    subtrees["BusInterfaces"] = subtrees["BusInterfaces"].replace(
        'RefId="BI-1"', 'RefId="BI-1" IsSecureEnabled="false"'
    )
    device.extra_subtrees = subtrees
    session.commit()
    assert _tables(session).get(site.devices["S"]) != before


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5, 7, 8])
def test_every_table_a_step_makes_larger_is_collected(
    project: tuple[ProjectService, str], seed: int
) -> None:
    rng = random.Random(seed)
    svc, pid = project
    areas = _random_project(svc, pid, rng, secure=rng.choice([0.6, 0.9]))
    session = _session(svc, pid)
    store: EventStore = svc._state(pid).store  # type: ignore[attr-defined]
    set_security_context(session, _Asked())
    larger, none = 0, 0
    for _ in range(40):
        before = svc.security_table_sizes(pid)
        with svc.grown_security_tables(pid) as all_steps:
            with svc.grown_security_tables(pid) as grown:
                event = _random_event(session, rng, areas)
                text = repr(event)
                try:
                    store.append(event)
                except (IntegrityError, SAWarning):
                    continue  # it needs what is gone
            # A step made inside another one's collection is in both.
            assert grown <= all_steps
        after = svc.security_table_sizes(pid)
        grew = {
            device_id
            for device_id, size in after.items()
            if any(
                new > old
                for new, old in zip(size, before.get(device_id, (0, 0)), strict=True)
            )
        }
        assert grew <= grown, text
        larger += bool(grew)
        none += not grown
    assert larger and none


def test_a_table_that_only_loses_entries_is_not_collected(site: _Site) -> None:
    svc, pid = site.svc, site.pid
    a, b = site.add("A", 1), site.add("B", 2)
    site.link("A", "G1")
    link = site.link("B", "G1")
    assert svc.security_table_sizes(pid) == {a: (1, 1), b: (1, 1)}
    with svc.grown_security_tables(pid) as grown:
        svc.unlink_com_object(pid, link)
    assert svc.security_table_sizes(pid) == {a: (1, 0), b: (0, 0)}
    assert not grown
