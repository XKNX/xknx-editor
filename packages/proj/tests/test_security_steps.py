"""KNX Data Secure: steps that cannot change a security table compare none (see
:mod:`xknxeditor.proj.core.security_steps`)."""

from __future__ import annotations

import random
from collections.abc import Callable, Collection

import pytest
from loaded_secure_peers_support import _chain, _counted, _Flags, _Site, site
from sqlalchemy.exc import IntegrityError, SAWarning
from sqlalchemy.orm import Session

from packages.proj.tests.security_steps_support import (
    _Products,
    _random_event,
    _random_project,
    _session,
)
from packages.proj.tests.security_steps_support import project as project
from packages.proj.tests.security_steps_support import proxied as proxied
from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.event_store import EventStore, StepRefused
from xknxeditor.proj.core.events import (
    CompositeEvent,
    LinkComObject,
    SetGroupAddressDatapointType,
)
from xknxeditor.proj.core.ga_security import (
    CONTEXT_KEY,
    device_security_tables,
)
from xknxeditor.proj.core.medium import MEDIUM_TP
from xknxeditor.proj.models import (
    Device,
    GroupAddress,
)

__all__ = ["site"]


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
