"""A project's security domains: a Security Proxy secures a group address on one side only."""

from __future__ import annotations

import base64
import gc
import json
import random
import sqlite3
import weakref
from collections.abc import Iterator, Sequence
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.ga_security import (
    AUTO_MODES,
    ProjectSecurity,
    SecurityContext,
    is_secured,
    linked_devices,
    project_security,
)
from xknxeditor.proj.core.medium import MEDIUM_IP
from xknxeditor.proj.core.security_domains import (
    PLAIN,
    SECURE,
    GroupSecurity,
    SecurityContradiction,
)
from xknxeditor.proj.db import make_engine
from xknxeditor.proj.models import (
    Area,
    Base,
    ComObject,
    ComObjectLink,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Segment,
)
from xknxeditor.proj.models import Device as DeviceRow

_TOOL_KEY = base64.b64encode(bytes(range(32, 48))).decode("ascii")
_PASSWORD = "Projekt-Passwort-9"
_PROXY = "M-1_H-PROXY_HP-1"


class _Products(SecurityContext):
    """Couplers by their hardware program; the one with ``_PROXY`` has the security
    extensions."""

    def coupler(self, device: DeviceRow) -> tuple[bool, bool]:
        program = device.hardware2program_ref_id or ""
        return "PROXY" in program or "COUPLER" in program, program == _PROXY


def _project(tmp_path: Path) -> tuple[ProjectService, str, dict[str, int]]:
    """Lines 2.1 and 2.2 with a coupler each (2.1.0 commissioned securely, with the security
    extensions; 2.2.0 a plain one), an actuator 2.1.5 commissioned securely and a sensor 2.2.5
    commissioned in the clear, both on group address 1/0/1."""
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-DOM")
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    segments = {}
    for number in (1, 2):
        line_id = svc.create_line(pid, area_id, number, f"Line {number}")
        segments[number] = next(
            line.segments[0].id
            for area in svc.topology(pid, 0).areas
            for line in area.lines
            if line.id == line_id
        )
    devices: dict[str, int] = {}
    for name, line, address, program in (
        ("proxy", 1, 0, _PROXY),
        ("actuator", 1, 5, "M-1_H-1_HP-1"),
        ("coupler", 2, 0, "M-1_H-COUPLER_HP-1"),
        ("sensor", 2, 5, "M-1_H-1_HP-1"),
    ):
        devices[name] = svc.add_device(
            pid,
            segments[line],
            "M-1_H-1_P-1",
            address=address,
            name=name,
            hardware2program_ref_id=program,
            com_objects=[("M-1_A-1_O-1_R-1", None)],
        )
    group_address = svc.create_group_address(pid, 0, 0x0801, "Shared")
    for name in ("actuator", "sensor"):
        com_object = next(
            co.id
            for d in svc.devices(pid)
            if d.id == devices[name]
            for co in d.com_objects
        )
        svc.link_com_object(pid, com_object, group_address, sending=True)
    svc.close(pid)
    with closing(sqlite3.connect(path)) as db, db:
        for name in ("proxy", "actuator"):
            db.execute(
                "UPDATE devices SET extra_subtrees = ? WHERE id = ?",
                (
                    json.dumps({"Security": f'<Security ToolKey="{_TOOL_KEY}" />'}),
                    devices[name],
                ),
            )
    pid = svc.open(path)
    svc.set_project_password(pid, _PASSWORD)
    return svc, pid, devices


def test_an_evaluation_no_longer_used_is_freed_without_a_collection(
    tmp_path: Path,
) -> None:
    """Every edit replaces it, and it holds an entry per device and link of the project."""
    svc, pid, _devices = _project(tmp_path)
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    gc.disable()
    try:
        security = ProjectSecurity(session)
        assert security.modes
        evaluation = weakref.ref(security)
        del security
        assert evaluation() is None
    finally:
        gc.enable()
    svc.close(pid)


def test_a_security_proxy_secures_its_side(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    svc.set_security_context(pid, _Products())
    keys, senders = svc.group_security(pid, devices["actuator"])
    # Secured behind the Security Proxy: the actuator holds the key; the proxy translates the
    # sensor's telegrams, so it is the sender.
    assert set(keys) == {0x0801}
    assert senders == [(0x2100, 0)]
    keys, _senders = svc.group_security(pid, devices["sensor"])
    assert keys == {}
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    security = project_security(session)
    assert security.secured_anywhere == {1}
    assert security.domain_of(devices["actuator"]) != security.domain_of(
        devices["sensor"]
    )
    svc.close(pid)


def test_without_the_security_extensions_one_domain(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    # No product knowledge: both couplers count as plain couplers, the lines share a domain and
    # the sensor commissioned in the clear keeps the group address in the clear.
    keys, _senders = svc.group_security(pid, devices["actuator"])
    assert keys == {}
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    assert project_security(session).secured_anywhere == set()
    svc.close(pid)


def test_a_line_without_a_coupler_has_its_own_domain(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    svc.remove_device(pid, devices["coupler"])
    # Nothing tells that line 2.2 is coupled transparently: the actuator's side is secured.
    keys, senders = svc.group_security(pid, devices["actuator"])
    assert set(keys) == {0x0801}
    assert senders == []
    svc.close(pid)


def test_the_security_proxy_group_key_table(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    svc.set_security_context(pid, _Products())
    table = svc.security_proxy_table(pid, devices["proxy"], [0x0801, 0x0802])
    assert table is not None
    entries, senders = table
    # Secured on the secondary side (behind the proxy) only; its sender there is the actuator.
    assert [(address, primary) for address, _key, primary in entries] == [
        (0x0801, False)
    ]
    assert len(entries[0][1]) == 16
    assert senders == [(0x2105, 0)]
    # A device feeding no domain of its own translates nothing.
    assert svc.security_proxy_table(pid, devices["coupler"], [0x0801]) is None
    svc.close(pid)


def test_no_entry_for_a_group_address_alike_on_both_sides(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    # Without the security extensions known, the proxy's line shares the domain above it.
    assert svc.security_proxy_table(pid, devices["proxy"], [0x0801]) is None
    svc.set_security_context(pid, _Products())
    # A group address linked nowhere is in the clear on both sides.
    plain = svc.create_group_address(pid, 0, 0x0803, "Unlinked")
    assert plain
    assert svc.security_proxy_table(pid, devices["proxy"], [0x0803]) == ([], [])
    svc.close(pid)


def test_secured_on_one_side_and_plain_on_the_other(tmp_path: Path) -> None:
    svc, pid, devices = _project(tmp_path)
    svc.set_security_context(pid, _Products())
    # Secured behind the Security Proxy, in the clear on the sensor's line: a connection sends
    # secured on line 2.1 only, in the clear where its line is unknown.
    keys, secured = svc.connection_group_security(pid, 0x21FF)
    assert set(keys) == {0x0801} and secured == {0x0801}
    assert svc.connection_group_security(pid, 0x22FF)[1] == set()
    assert svc.connection_group_security(pid, None)[1] == set()
    ga_id = next(g.id for g in svc.group_addresses(pid) if g.address == 0x0801)
    report = svc.group_address_security(pid, ga_id)
    assert report["security"] == report["effective_security"] == "Auto"
    assert report["forced_by"] is None
    assert report["secured"] and report["state"] == "mixed"
    assert not report["contradiction"]
    states = {
        tuple(s["line"] for s in d["segments"]): (d["state"], d["security_proxy"])
        for d in report["domains"]
    }
    assert states == {("2.1",): ("secured", "2.1.0"), ("2.2",): ("plain", None)}
    links = {
        link["device_address"]: (link["device_secure"], link["sending"])
        for link in report["group_objects"]
    }
    assert links == {"2.1.5": (True, True), "2.2.5": (False, True)}
    by_address = {
        link["device_address"]: link["domain"] for link in report["group_objects"]
    }
    assert by_address["2.1.5"] != by_address["2.2.5"]
    assert report["bus_interfaces"] == []
    # Only the actuator sends it secured: the sensor's line has it in the clear.
    [candidate] = svc.secure_sender_candidates(pid, 0x0801)
    assert (candidate.device_id, candidate.address) == (devices["actuator"], 0x2105)
    assert not candidate.rf and not candidate.individual_address_loaded
    assert svc.secure_sender_candidates(pid, 0x0803) == []
    # A device on a KNX IoT segment sends nothing for a connection.
    from xknxeditor.proj.core.medium import MEDIUM_IOT

    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    segment = session.get(DeviceRow, devices["actuator"]).segment  # type: ignore[union-attr]
    medium, segment.medium_type = segment.medium_type, MEDIUM_IOT
    assert svc.secure_sender_candidates(pid, 0x0801) == []
    segment.medium_type = medium
    session.flush()
    # Without the sensor it is secured wherever it is used: sent secured from anywhere.
    svc.remove_device(pid, devices["sensor"])
    assert svc.connection_group_security(pid, None)[1] == {0x0801}
    assert svc.group_address_security(pid, ga_id)["state"] == "secure"
    svc.close(pid)


def test_plain_in_its_only_domain(tmp_path: Path) -> None:
    svc, pid, _devices = _project(tmp_path)
    # One domain: the sensor commissioned in the clear keeps the group address in the clear;
    # it has no key either.
    assert svc.connection_group_security(pid, 0x2101) == ({}, set())
    ga_id = next(g.id for g in svc.group_addresses(pid) if g.address == 0x0801)
    report = svc.group_address_security(pid, ga_id)
    assert not report["secured"] and report["state"] == "plain"
    assert [d["state"] for d in report["domains"]] == ["plain"]
    with pytest.raises(KeyError):
        svc.group_address_security(pid, ga_id + 100)
    # Linked nowhere, it takes part in no domain and is sent in the clear.
    unlinked = svc.create_group_address(pid, 0, 0x0803, "Unlinked")
    assert svc.group_address_security(pid, unlinked)["state"] == "none"
    assert svc.group_address_security(pid, unlinked)["domains"] == []
    svc.close(pid)


def test_a_secured_bus_interface_on_a_line_of_its_own(tmp_path: Path) -> None:
    """The layout of issue #334: a sensor commissioned in the clear on line 2.2, whose coupler is
    not in the project, and a secured bus interface on line 2.1 the group address is assigned
    to."""
    from xknxeditor.proj.db import url_for

    svc, pid, devices = _project(tmp_path)
    for name in ("actuator", "coupler"):
        svc.remove_device(pid, devices[name])
    path = tmp_path / "p.xknx"
    svc.close(pid)
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            for ga in session.query(GroupAddress):
                ga.source_id = f"P-DOM-0_GA-{ga.address}"
            device = session.get(DeviceRow, devices["proxy"])
            assert device is not None
            device.extra_subtrees = {
                **(device.extra_subtrees or {}),
                "BusInterfaces": '<BusInterfaces><BusInterface RefId="M-1_A-1_BI-1">'
                '<Connectors><Connector GroupAddressRefId="P-DOM-0_GA-2049" />'
                "</Connectors></BusInterface></BusInterfaces>",
            }
            session.commit()
    finally:
        engine.dispose()
    pid = svc.open(path, _PASSWORD)
    # Secured on the interface's side, in the clear on the sensor's: sent secured from the
    # interface's line only.
    keys, secured = svc.connection_group_security(pid, 0x21FF)
    assert set(keys) == {0x0801} and secured == {0x0801}
    assert svc.connection_group_security(pid, 0x22FF)[1] == set()
    ga_id = next(g.id for g in svc.group_addresses(pid) if g.address == 0x0801)
    report = svc.group_address_security(pid, ga_id)
    assert report["secured"] and report["state"] == "mixed"
    assert [
        (link["device_address"], link["secure"]) for link in report["bus_interfaces"]
    ] == [("2.1.0", True)]
    assert [link["device_address"] for link in report["group_objects"]] == ["2.2.5"]
    states = {
        segment["line"]: d["state"]
        for d in report["domains"]
        for segment in d["segments"]
    }
    assert states == {"2.1": "secured", "2.2": "plain"}

    # An internal bus interface is secured as the application supports security, whatever its
    # own flag says: one of an application without security keeps it in the clear.
    class _Internal(SecurityContext):
        def interface_secure(
            self, device: DeviceRow, ref_id: str, stored: bool
        ) -> bool:
            assert ref_id == "M-1_A-1_BI-1" and stored
            return False

    svc.set_security_context(pid, _Internal())
    assert svc.group_address_security(pid, ga_id)["state"] == "plain"
    svc.set_security_context(pid, None)
    # Forced off, it is in the clear everywhere; its key stays, to decrypt what still comes
    # secured.
    svc.set_group_address_security(pid, ga_id, "Off")
    keys, secured = svc.connection_group_security(pid, 0x21FF)
    assert set(keys) == {0x0801} and secured == set()
    report = svc.group_address_security(pid, ga_id)
    assert report["effective_security"] == "Off" and not report["secured"]
    assert report["state"] == "plain"
    assert {d["state"] for d in report["domains"]} == {"plain"}
    svc.close(pid)


# -- group addresses without links --------------------------------------------------------------


@pytest.fixture
def session() -> Iterator[Session]:
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _lines(session: Session, *media: str) -> list[int]:
    """The main segments (ids) of lines without a coupler: a domain each, on IP a common one."""
    area = Area(installation=Installation(index=0), address=1)
    segments = [
        Segment(line=Line(area=area, address=number), medium_type=medium)
        for number, medium in enumerate(media, start=1)
    ]
    session.add_all(segments)
    session.flush()
    return [segment.id for segment in segments]


def _addresses(session: Session, modes: Sequence[str | None]) -> list[int]:
    """Group addresses (ids) with these Security modes, 1/0/1 and up."""
    group = GroupRange(
        installation=session.query(Installation).one(), range_start=1, range_end=0xFFFF
    )
    addresses = [
        GroupAddress(
            group_range=group,
            address=0x0800 + number,
            security_mode=mode,
            source_id=f"P-0_GA-{number}",
        )
        for number, mode in enumerate(modes, start=1)
    ]
    session.add_all(addresses)
    session.flush()
    return [address.id for address in addresses]


def _device(
    session: Session,
    segment: int | None,
    address: int | None,
    *,
    secure: bool,
    objects: Sequence[Sequence[int]] = (),
    interface: Sequence[int] = (),
) -> None:
    """A device with a group object for each list of group addresses (ids) in ``objects``, and
    a secured bus interface assigned to those in ``interface``."""
    subtrees: dict[str, str] = {}
    if secure:
        subtrees["Security"] = f'<Security ToolKey="{_TOOL_KEY}" />'
    if interface:
        connectors = "".join(
            f'<Connector GroupAddressRefId="{session.get_one(GroupAddress, ga).source_id}" />'
            for ga in interface
        )
        subtrees["BusInterfaces"] = (
            '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
            f"{connectors}</Connectors></BusInterface></BusInterfaces>"
        )
    device = DeviceRow(
        segment_id=segment,
        address=address,
        product_ref_id="P",
        extra_subtrees=subtrees,
    )
    session.add(device)
    session.flush()
    for linked in objects:
        com_object = ComObject(device_id=device.id, ref_id="O")
        session.add(com_object)
        session.flush()
        for ga in linked:
            session.add(ComObjectLink(com_object_id=com_object.id, group_address_id=ga))
    session.flush()


def test_an_unlinked_address_is_secured_by_mode_on_only(session: Session) -> None:
    [line] = _lines(session, "MT-0")
    on, off, auto, default, linked = _addresses(
        session, ["On", "Off", "Auto", None, None]
    )
    _device(session, line, 5, secure=True, objects=[[linked]])
    security = ProjectSecurity(session)
    assert security.secured_anywhere == {on, linked}
    states = {ga: security.state(ga) for ga in (on, off, auto, default, linked)}
    assert states == {
        on: "secure",
        off: "plain",
        auto: "none",
        default: "none",
        linked: "secure",
    }
    # Looking a group address up leaves no entry for it.
    assert not security.interfaces
    assert set(security._objects) == {linked}  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("on_line", [False, True])
def test_a_device_without_an_address_secures_nothing(
    session: Session, on_line: bool
) -> None:
    """It takes part in no security domain, even commissioned securely."""
    [line] = _lines(session, "MT-0")
    on, off, auto, default = _addresses(session, ["On", "Off", "Auto", None])
    segment = line if on_line else None
    _device(session, segment, None, secure=True, objects=[[on, off, auto], [default]])
    security = ProjectSecurity(session)
    assert security.secured_anywhere == {on}
    assert [security.state(ga) for ga in (on, off, auto, default)] == [
        "secure",
        "plain",
        "none",
        "none",
    ]


def test_a_bus_interface_alone_secures_an_address(session: Session) -> None:
    [line] = _lines(session, "MT-0")
    off, auto, default, unlinked = _addresses(session, ["Off", "Auto", None, None])
    _device(session, line, 5, secure=True, interface=[off, auto, default])
    security = ProjectSecurity(session)
    assert security.secured_anywhere == {auto, default}
    assert [security.state(ga) for ga in (off, auto, default, unlinked)] == [
        "plain",
        "secure",
        "secure",
        "none",
    ]


def test_only_linked_addresses_are_decided_from_links(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Most group addresses of a large project can be unlinked, and each evaluation decides
    all."""
    [line] = _lines(session, "MT-0")
    unlinked = _addresses(session, [None] * 20)
    linked, assigned = unlinked.pop(3), unlinked.pop(7)
    _device(session, line, 5, secure=True, objects=[[linked]], interface=[assigned])
    asked: set[int] = set()
    states = GroupSecurity.states

    def record(self: GroupSecurity, ga: int) -> dict[int, int]:
        asked.add(ga)
        return states(self, ga)

    monkeypatch.setattr(GroupSecurity, "states", record)
    security = ProjectSecurity(session)
    assert {security.state(ga) for ga in unlinked} == {"none"}
    assert asked == {linked, assigned}


def test_every_address_is_decided_as_its_links_say(session: Session) -> None:
    """Random projects: the same answers as asking :class:`GroupSecurity` for every address,
    with and without links, contradictions included."""
    rng = random.Random(7)
    seen: set[str] = set()
    for _ in range(150):
        lines = _lines(session, *rng.choices(["MT-0", MEDIUM_IP], k=3))
        forced = rng.choice([0.0, 0.3])
        addresses = _addresses(
            session,
            [
                rng.choice(["On", "Off"])
                if rng.random() < forced
                else rng.choice(["Auto", None])
                for _ in range(10)
            ],
        )
        secure_share = rng.choice([0.6, 1.0])
        for number in range(1, rng.randint(2, 7)):
            _device(
                session,
                rng.choice(lines),
                number if rng.random() < 0.7 else None,
                secure=rng.random() < secure_share,
                objects=[
                    rng.sample(addresses, rng.randint(1, 3))
                    for _ in range(rng.randint(0, 2))
                ],
                interface=rng.sample(addresses, rng.choice([0, 0, 1])),
            )
        security = ProjectSecurity(session)
        linked = linked_devices(session)
        expected: dict[int, str] = {}
        for ga in addresses:
            mode = security.modes[ga]
            if mode not in AUTO_MODES:
                expected[ga] = "secure" if mode == "On" else "plain"
                continue
            try:
                states = set(security.security.states(ga).values())
            except SecurityContradiction:
                seen.add("contradiction")
                alone = is_secured(mode, linked.get(ga, ()), security.commissioned)
                expected[ga] = "secure" if alone else "plain"
                continue
            expected[ga] = {
                frozenset[int](): "none",
                frozenset({PLAIN}): "plain",
                frozenset({SECURE}): "secure",
                frozenset({PLAIN, SECURE}): "mixed",
            }[frozenset(states)]
            seen.add(expected[ga])
            if ga in linked and expected[ga] == "none":
                seen.add("linked by devices without an address only")
        assert {ga: security.state(ga) for ga in addresses} == expected
        assert security.secured_anywhere == {
            ga for ga, state in expected.items() if state in ("secure", "mixed")
        }
        session.rollback()
    assert seen == {
        "none",
        "plain",
        "secure",
        "mixed",
        "contradiction",
        "linked by devices without an address only",
    }
