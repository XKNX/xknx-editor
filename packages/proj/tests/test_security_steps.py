"""KNX Data Secure: steps that cannot change a security table compare none (see
:mod:`xknxeditor.proj.core.security_steps`)."""

from __future__ import annotations

import random
from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError, SAWarning
from sqlalchemy.orm import Session
from test_loaded_secure_peers import (  # pyright: ignore[reportPrivateUsage]
    _chain,
    _counted,
    _Flags,
    _Site,
    site,
)

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.event_store import EventStore, StepRefused
from xknxeditor.proj.core.events import (
    AddDevice,
    CompositeEvent,
    CreateLine,
    CreateSegment,
    Event,
    LinkComObject,
    RemoveGroupAddress,
    SetComObjectFlag,
    SetComObjectSending,
    SetFields,
    SetGroupAddressDatapointType,
    SetSegmentMedium,
    UnlinkComObject,
)
from xknxeditor.proj.core.ga_security import (
    CONTEXT_KEY,
    SecurityContext,
    device_security_tables,
)
from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_TP
from xknxeditor.proj.models import (
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    GroupRange,
    Line,
    Segment,
)

__all__ = ["site"]


def _session(site: _Site) -> Session:
    return site.svc._state(site.pid).session  # type: ignore[attr-defined]


def test_a_new_group_address_and_its_fields(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    calls = _counted(monkeypatch)
    ga = svc.create_group_address(pid, 0, 0x0900, "New")
    values = {
        "comment": "c",
        "description": "d",
        "datapoint_type": "DPST-1-1",
        "central": True,
        "security_mode": None,  # as it is
    }
    svc.set_fields(pid, [["group_address", ga, values]])
    assert svc.undo(pid)
    assert svc.redo(pid)
    assert not calls
    assert site.marked() == set()


def test_fields_that_change_who_is_secured(site: _Site) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    rows = [["group_address", site.gas["G2"], {"security_mode": "Off"}]]
    site.check(lambda: svc.set_fields(pid, rows), {"A", "B"})
    svc.set_security_context(pid, _Flags())
    site.svc.set_com_object_flag(pid, site.objects["B"], "transmit_flag", True)
    # B no longer sends: its flags are fields of the object, a copy sets them so.
    rows = [["com_object", site.objects["B"], {"communication_flag": False}]]
    site.check(lambda: svc.set_fields(pid, rows), {"A"})


def test_edits_of_devices_in_the_clear(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What has only plain links is in no table: its links, flags and group addresses."""
    _chain(site)
    svc, pid = site.svc, site.pid
    plain = site.objects["C"]
    calls = _counted(monkeypatch)
    site.check(lambda: site.link("C", "G3"), {"C"})
    site.check(
        lambda: svc.set_com_object_flag(pid, plain, "transmit_flag", True), {"C"}
    )
    link = site.link("C", "G3")
    again = svc.create_group_address(pid, 0, 0x0900, "Again")
    second = svc.link_com_object(
        pid, plain, again, derive_datapoint_type="DPST-1-1", sending=False
    )
    site.check(lambda: svc.set_com_object_sending(pid, second), {"C"})
    with svc.trial(pid) as affected:
        svc.unlink_com_object(pid, link)
    assert affected == {site.devices["C"]}
    assert not calls
    site.loaded()
    svc.remove_group_address(pid, site.gas["G3"])
    assert site.marked() == {"C"}
    assert not calls


def test_a_plain_link_to_what_a_secure_device_uses(site: _Site) -> None:
    _chain(site)
    site.check(lambda: site.link("C", "G2"), {"A", "B", "C"})
    svc, pid = site.svc, site.pid
    refused: list[set[int]] = []

    def refusal(devices: Collection[int]) -> str | None:
        refused.append(set(devices))
        return "busy"

    with svc.check_steps(pid, refusal), pytest.raises(StepRefused):
        site.link("C", "G2")
    assert refused == [set(site.devices.values())]


def test_a_new_device_and_empty_lines(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    calls = _counted(monkeypatch)
    line = svc.create_line(pid, site.area, 7, "Empty")
    svc.set_line_medium(pid, line, "MT-2")
    svc.add_segment(pid, site.line, medium_type=MEDIUM_TP, name="Empty")
    svc.create_area(pid, 0, 9, "Empty", medium_type=MEDIUM_TP)
    site.add("D", 4)
    assert not calls
    assert site.marked() == {"D"}
    site.add("Coupler", 0)  # feeds the line
    assert calls


def test_kept_tables_outlast_a_step_that_leaves_them(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    calls = _counted(monkeypatch)
    with svc.keep_security_tables(pid):
        site.link("B", "G1")
        site.link("C", "G3")
        svc.set_com_object_flag(pid, site.objects["C"], "transmit_flag", True)
        site.link("C", "G1")
    assert len(calls) == 3  # before the first, and after the first and the last


def test_a_secure_device_without_an_address_has_a_table(site: _Site) -> None:
    """On a line it knows who sends to it, so what it is linked to changes its table."""
    _chain(site)
    site.add("D", 4)
    svc, pid = site.svc, site.pid
    svc.set_fields(pid, [["device", site.devices["D"], {"address": None}]])
    site.loaded()
    with svc.keep_security_tables(pid):
        svc.set_group_address_security(pid, site.gas["G3"], "On")
        site.link("D", "G2")
        site.loaded()
        site.link("B", "G3")
    assert site.marked() == {"B"}


# -- Against the comparison, over random projects -------------------------------------------------


def _random_project(
    svc: ProjectService,
    pid: str,
    rng: random.Random,
    *,
    secure: float = 0.6,
    forced: float = 0.33,
) -> list[int]:
    """Two areas with lines, couplers, Security Proxies (missing ones too), devices secure and in
    the clear, a tunnel, forced modes and links. The areas."""
    areas = [svc.create_area(pid, 0, 2, "Area 2"), svc.create_area(pid, 0, 3, "Area 3")]
    session: Session = svc._state(pid).session  # type: ignore[attr-defined]
    for area in areas:
        for number in rng.sample(range(5), 3):
            medium = MEDIUM_IP if number == 0 and rng.random() < 0.5 else None
            line = svc.create_line(pid, area, number, "", medium_type=medium)
            segment = session.get_one(Line, line).segments[0].id
            if rng.random() < 0.8:
                svc.add_device(
                    pid,
                    segment,
                    "P",
                    address=0,
                    name=rng.choice(["Coupler", "Proxy"]),
                    com_objects=[("O-1_R-1", None)],
                    secure_commissioning=rng.random() < 0.8,
                )
            for address in range(1, rng.randint(2, 4)):
                svc.add_device(
                    pid,
                    segment if rng.random() < 0.9 else None,
                    "P",
                    address=address,
                    name="Device",
                    com_objects=[("O-1_R-1", None), ("O-2_R-1", None)],
                    secure_commissioning=rng.random() < secure,
                )
    for number in range(8):
        svc.create_group_address(pid, 0, 0x0800 + number * 200, "")
    for ga in session.query(GroupAddress):
        ga.security_mode = rng.choice(["On", "Off"]) if rng.random() < forced else None
        ga.source_id = f"P-1_GA-{ga.id}"
    tunnel = rng.choice(session.query(Device).order_by(Device.id).all())
    tunnel.extra_subtrees = {
        **(tunnel.extra_subtrees or {}),
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    for com_object in session.query(ComObject).order_by(ComObject.id):
        for number, ga_id in enumerate(rng.sample(range(1, 9), rng.randint(0, 2))):
            link = ComObjectLink(
                com_object_id=com_object.id,
                group_address_id=ga_id,
                is_sending=not number,
            )
            session.add(link)
    session.commit()
    return areas


class _Products(SecurityContext):
    def coupler(self, device: Device) -> tuple[bool, bool]:
        return device.name in ("Coupler", "Proxy"), device.name == "Proxy"

    def interface_index(self, device: Device, ref_id: str) -> int:
        return 0

    def can_send(self, com_object: ComObject) -> bool:
        return com_object.transmit_flag is not False


def _random_event(session: Session, rng: random.Random, areas: list[int]) -> Event:
    def some(model: Any) -> int:
        ids = [ident for (ident,) in session.query(model.id).order_by(model.id)]
        return rng.choice(ids or [0])

    def fields() -> SetFields:
        rows: dict[str, tuple[Any, dict[str, list[Any]]]] = {
            "device": (Device, {"comment": ["a", "b"], "address": [None, 9, 0]}),
            "group_address": (
                GroupAddress,
                {"central": [True, False], "security_mode": [None, "On", "Off"]},
            ),
            "group_range": (
                GroupRange,
                {"comment": ["a", "b"], "security_mode": [None, "On", "Off"]},
            ),
            "com_object": (
                ComObject,
                {"priority": ["Low", None], "transmit_flag": [None, True, False]},
            ),
        }
        kind, (model, names) = rng.choice(list(rows.items()))
        name = rng.choice(list(names))
        return SetFields([[kind, some(model), {name: rng.choice(names[name])}]])

    def medium() -> SetSegmentMedium:
        return SetSegmentMedium(some(Segment), rng.choice([MEDIUM_TP, MEDIUM_IP]))

    def line() -> CreateLine:
        media = [MEDIUM_TP, MEDIUM_IP]
        return CreateLine(rng.choice(areas), rng.randrange(6), "", rng.choice(media))

    def link() -> LinkComObject:
        return LinkComObject(some(ComObject), some(GroupAddress), rng.random() < 0.6)

    def device() -> AddDevice:
        name = rng.choice(["Coupler", "Proxy", "Device"])
        key = rng.choice([None, "enc1:key"])
        return AddDevice(
            some(Segment), rng.choice([None, 0, 7]), name, "P", None, tool_key=key
        )

    kinds: list[Callable[[], Event]] = [
        fields,
        medium,
        line,
        link,
        device,
        lambda: CreateSegment(some(Line), 5, rng.choice([MEDIUM_TP, MEDIUM_IP]), ""),
        lambda: UnlinkComObject(some(ComObjectLink)),
        lambda: RemoveGroupAddress(some(GroupAddress)),
        lambda: SetComObjectSending(some(ComObjectLink)),
        lambda: SetComObjectFlag(
            some(ComObject), "transmit_flag", rng.choice([None, True, False])
        ),
    ]
    return rng.choice(kinds)()


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[ProjectService, str]]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "random.xknx", "P-RND")
    svc.set_project_password(pid, "test-only")
    yield svc, pid
    svc.close(pid)


@pytest.mark.parametrize("seed", range(12))
def test_a_step_that_compares_no_tables_leaves_them(
    project: tuple[ProjectService, str], monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    rng = random.Random(seed)
    svc, pid = project
    areas = _random_project(svc, pid, rng)
    session: Session = svc._state(pid).session  # type: ignore[attr-defined]
    store: EventStore = svc._state(pid).store  # type: ignore[attr-defined]
    session.info[CONTEXT_KEY] = _Products()
    calls = _counted(monkeypatch)
    skipped = 0

    def watched(name: str, step: Callable[[], object]) -> None:
        nonlocal skipped
        before = device_security_tables(session)
        calls.clear()
        try:
            step()
        except (IntegrityError, SAWarning):
            return  # what one event removed, the other needs
        if not calls:
            skipped += 1
            assert device_security_tables(session) == before, name

    for _ in range(60):
        events = [
            _random_event(session, rng, areas) for _ in range(rng.choice([1, 1, 2]))
        ]
        if isinstance(events[0], LinkComObject):
            events.append(
                SetGroupAddressDatapointType(events[0].group_address_id, "DPST-1-1")
            )
        event = events[0] if len(events) == 1 else CompositeEvent(events=events)
        text = repr(event)
        watched(text, lambda event=event: store.append(event))
        if rng.random() < 0.5:
            watched(f"undo {text}", store.undo)
            watched(f"redo {text}", store.redo)
        if rng.random() < 0.3:
            store.undo()
    assert skipped > 5


@pytest.fixture
def proxied(site: _Site) -> _Site:
    """The Security Proxy P feeds the line with A and B; E is on another line. All are secure."""
    svc, pid = site.svc, site.pid
    svc.set_security_context(pid, _Products())
    proxy = site.add("Proxy", 0)
    site.add("A", 1)
    site.add("B", 2)
    line = svc.create_line(pid, site.area, 9, "Other")
    site.segment = _session(site).get_one(Line, line).segments[0].id
    site.add("E", 1)
    site.loaded()
    assert site.devices["Proxy"] == proxy
    return site


def test_a_group_address_only_a_tunnel_uses(proxied: _Site) -> None:
    """The proxy translates it while it is secured on the side of the tunnel."""
    svc, pid = proxied.svc, proxied.pid
    session = _session(proxied)
    session.get_one(GroupAddress, proxied.gas["G1"]).source_id = "P-1_GA-1"
    interface = session.get_one(Device, proxied.devices["A"])
    interface.extra_subtrees = {
        **(interface.extra_subtrees or {}),
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    assert interface.segment_id is not None
    proxied.segment = interface.segment_id
    session.commit()
    proxied.add("C", 3, secure=False)
    proxied.check(lambda: proxied.link("C", "G1"), {"Proxy", "C"})
    proxied.check(lambda: svc.remove_group_address(pid, proxied.gas["G1"]), {"Proxy"})
