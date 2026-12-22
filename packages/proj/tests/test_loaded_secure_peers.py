"""KNX Data Secure: a device's security tables hold the keys of its secured group addresses and
who sends on them. A step at one device changes the tables of others; these are marked as not
loaded too, and undo and redo follow."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from xknxeditor.proj import GroupAddressSecurityError, ProjectService
from xknxeditor.proj.core.ga_export import read_group_address_file
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.models import ComObject, Device, GroupAddress

_COMMUNICATION = "communication_part_loaded"


@pytest.fixture(autouse=True)
def _closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Close the projects a test leaves open: their connections would be reported in whatever
    test runs when they are collected."""
    made: list[ProjectService] = []
    init = ProjectService.__init__

    def tracked(self: ProjectService) -> None:
        init(self)
        made.append(self)

    monkeypatch.setattr(ProjectService, "__init__", tracked)
    yield
    for svc in made:
        for pid in list(svc._projects):  # pyright: ignore[reportPrivateUsage]
            svc.close(pid)


class _Flags(SecurityContext):
    """The flags the project sets (an object without them only receives), and couplers by
    their name."""

    def coupler(self, device: Device) -> tuple[bool, bool]:
        return device.name.startswith("Coupler"), False

    def can_send(self, com_object: ComObject) -> bool:
        return bool(com_object.communication_flag is not False) and bool(
            com_object.transmit_flag
            or com_object.read_flag
            or com_object.read_on_init_flag
        )


@dataclass
class _Site:
    svc: ProjectService
    pid: str
    segment: int
    line: int
    area: int
    devices: dict[str, int] = field(default_factory=dict[str, int])
    objects: dict[str, int] = field(default_factory=dict[str, int])
    gas: dict[str, int] = field(default_factory=dict[str, int])

    def add(self, name: str, address: int, *, secure: bool = True) -> int:
        device = self.svc.add_device(
            self.pid,
            self.segment,
            "M-1_H-1_P-1",
            address=address,
            name=name,
            com_objects=[("O-1_R-1", None)],
            secure_commissioning=secure,
        )
        self.devices[name] = device
        self.objects[name] = next(
            co.id
            for d in self.svc.devices(self.pid)
            if d.id == device
            for co in d.com_objects
        )
        return device

    def link(self, name: str, ga: str) -> int:
        return self.svc.link_com_object(self.pid, self.objects[name], self.gas[ga])

    def loaded(self, *names: str) -> None:
        """A download of the devices (all of them by default)."""
        for name in names or self.devices:
            self.svc.set_device_commissioning(
                self.pid,
                self.devices[name],
                individual_address_loaded=True,
                application_program_loaded=True,
                parameters_loaded=True,
                communication_part_loaded=True,
                medium_config_loaded=True,
                download=True,
            )

    def marked(self) -> set[str]:
        """The devices whose group communication is not loaded."""
        session = self.svc._state(self.pid).session  # type: ignore[attr-defined]
        return {
            name
            for name, ident in self.devices.items()
            if (row := session.get(Device, ident)) is not None
            and not row.communication_part_loaded
        }

    def check(self, step: Callable[[], object], expected: set[str]) -> None:
        """``step`` marks ``expected``; undo and redo follow, and an undo after a download of
        them all leaves them marked."""
        self.loaded()
        start = self.svc.cursor(self.pid)
        step()
        assert self.marked() == expected & set(self.devices)
        assert self.svc.undo(self.pid)
        assert self.svc.cursor(self.pid) == start  # one step
        assert self.marked() == set()
        assert self.svc.redo(self.pid)
        assert self.marked() == expected
        session = self.svc._state(self.pid).session  # type: ignore[attr-defined]
        there = [n for n, i in self.devices.items() if session.get(Device, i)]
        self.loaded(*there)
        while self.svc.cursor(self.pid) > start:
            assert self.svc.undo(self.pid)
        assert self.marked() >= expected & set(there)


@pytest.fixture
def site(tmp_path: Path) -> _Site:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-SEC")
    svc.set_project_password(pid, "test-only")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    result = _Site(svc, pid, line.segments[0].id, line.id, area.id)
    for index, name in enumerate(("G1", "G2", "G3"), start=1):
        result.gas[name] = svc.create_group_address(pid, 0, 0x0800 + index, name)
    return result


def _chain(site: _Site) -> None:
    """A links G1 and G2 with one object, B is on G2 only, C (in the clear) on none yet."""
    site.add("A", 1)
    site.add("B", 2)
    site.add("C", 3, secure=False)
    site.link("A", "G1")
    site.link("A", "G2")
    site.link("B", "G2")


def test_a_plain_link_reaches_the_other_group_addresses_of_the_object(
    site: _Site,
) -> None:
    _chain(site)
    site.check(lambda: site.link("C", "G1"), {"A", "B", "C"})


def test_the_last_plain_link_goes(site: _Site) -> None:
    _chain(site)
    link = site.link("C", "G1")
    site.check(lambda: site.svc.unlink_com_object(site.pid, link), {"A", "B", "C"})


def test_a_plain_project_marks_only_the_device(tmp_path: Path, site: _Site) -> None:
    for number, name in enumerate(("A", "B"), start=1):
        site.add(name, number, secure=False)
    site.link("A", "G1")
    site.check(lambda: site.link("B", "G1"), {"B"})
    site.check(
        lambda: site.svc.set_com_object_flag(
            site.pid, site.objects["B"], "transmit_flag", True
        ),
        {"B"},
    )


@pytest.mark.parametrize("how", ["remove", "park", "off the line"])
def test_the_last_plain_device_goes(site: _Site, how: str) -> None:
    _chain(site)
    site.link("C", "G1")
    plain = site.devices["C"]
    step = {
        "remove": lambda: site.svc.remove_device(site.pid, plain),
        "park": lambda: site.svc.park_device(site.pid, plain),
        "off the line": lambda: site.svc.unlink_device(site.pid, plain),
    }[how]
    site.check(step, {"A", "B"})


@pytest.mark.parametrize("what", ["segment", "line", "area"])
def test_the_last_plain_device_goes_with_its_line(site: _Site, what: str) -> None:
    svc, pid = site.svc, site.pid
    svc.set_security_context(pid, _Flags())

    def segment_of(line: int) -> int:
        return next(
            ln.segments[0].id
            for a in svc.topology(pid, 0).areas
            for ln in a.lines
            if ln.id == line
        )

    # Lines are in one security domain while each has a coupler that is no Security Proxy.
    home = site.segment
    site.add("Coupler 1", 0, secure=False)
    site.add("A", 1)
    site.add("B", 2)
    if what == "segment":
        element = site.segment = svc.add_segment(pid, site.line)
        site.add("Coupler 2", 20, secure=False)
        remove = svc.remove_segment
    elif what == "line":
        element = svc.create_line(pid, site.area, 7, "Seven")
        site.segment = segment_of(element)
        site.add("Coupler 2", 0, secure=False)
        remove = svc.remove_line
    else:
        lines = next(a.lines for a in svc.topology(pid, 0).areas if a.id == site.area)
        site.segment = next(ln for ln in lines if ln.address == 0).segments[0].id
        site.add("Coupler 2", 0, secure=False)
        element = svc.create_area(pid, 0, 4, "Four", medium_type="MT-0")
        area = next(a for a in svc.topology(pid, 0).areas if a.id == element)
        site.segment = area.lines[0].segments[0].id
        site.add("Coupler 3", 0, secure=False)
        remove = svc.remove_area
    site.add("C", 33, secure=False)
    site.segment = home
    for name in "ABC":
        site.link(name, "G1")
    assert svc.group_security(pid, site.devices["A"])[0] == {}
    site.check(lambda: remove(pid, element), {"A", "B"})
    assert svc.redo(pid)
    assert svc.group_security(pid, site.devices["A"])[0] != {}


@pytest.mark.parametrize("flag", ["transmit_flag", "read_flag", "read_on_init_flag"])
def test_a_flag_makes_a_new_sender(site: _Site, flag: str) -> None:
    for number, name in enumerate(("A", "B", "C"), start=1):
        site.add(name, number)
        site.link(name, "G1")
    site.svc.set_security_context(site.pid, _Flags())

    def on() -> object:
        return site.svc.set_com_object_flag(site.pid, site.objects["A"], flag, True)

    site.check(on, {"A", "B", "C"})
    on()
    # It sends already: another flag changes no table but its own.
    site.check(
        lambda: site.svc.set_com_object_flag(
            site.pid, site.objects["A"], "write_flag", True
        ),
        {"A"},
    )
    # Switched off again, it is a sender no more.
    site.check(
        lambda: site.svc.set_com_object_flag(
            site.pid, site.objects["A"], "communication_flag", False
        ),
        {"A", "B", "C"},
    )


def test_a_new_individual_address(site: _Site) -> None:
    for number, name in enumerate(("A", "B"), start=1):
        site.add(name, number)
        site.link(name, "G1")
    site.add("Elsewhere", 9)
    site.link("Elsewhere", "G2")
    device = site.devices["A"]
    site.check(lambda: site.svc.move_device(site.pid, device, site.segment, 7), {"B"})
    site.check(lambda: site.svc.park_device(site.pid, device), {"B"})
    # The whole line gets another number.
    site.check(
        lambda: site.svc.set_topology_address(site.pid, "line", site.line, 9),
        {"A", "B"},
    )


def test_an_object_a_parameter_switches_off(site: _Site) -> None:
    for number, name in enumerate(("A", "B"), start=1):
        site.add(name, number)
        site.link(name, "G1")
    device = site.devices["A"]
    site.check(
        lambda: site.svc.set_parameters(
            site.pid, device, [("P-1", "1")], com_object_target=[]
        ),
        {"A", "B"},
    )


# -- import of group addresses ----------------------------------------------------------------


def _export(tmp_path: Path, address: str = "", group: str = "") -> Path:
    path = tmp_path / "groups.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="Main" RangeStart="2048" RangeEnd="4095">'
        f'<GroupRange Name="Middle" RangeStart="2048" RangeEnd="2303"{group}>'
        f'<GroupAddress Name="Renamed" Address="1/0/1"{address} />'
        "</GroupRange></GroupRange></GroupAddress-Export>"
    )
    return path


@pytest.mark.parametrize("on_group", [False, True])
@pytest.mark.parametrize("mode", ["On", "Off"])
def test_an_import_changes_the_security(
    site: _Site, tmp_path: Path, mode: str, on_group: bool
) -> None:
    for number, name in enumerate(("A", "B"), start=1):
        site.add(name, number)
    site.link("A", "G1")
    site.link("B", "G2")
    security = f' Security="{mode}"'
    path = (
        _export(tmp_path, group=security) if on_group else _export(tmp_path, security)
    )
    export = read_group_address_file(path)
    site.check(
        lambda: site.svc.import_group_addresses(site.pid, 0, export),
        {"A", "B"} if on_group else {"A"},
    )


def test_an_import_without_security_marks_nothing(site: _Site, tmp_path: Path) -> None:
    site.add("A", 1)
    site.link("A", "G1")
    export = read_group_address_file(_export(tmp_path))
    site.check(lambda: site.svc.import_group_addresses(site.pid, 0, export), set())


@pytest.mark.parametrize("on_group", [False, True])
def test_an_import_of_on_needs_secure_devices(
    site: _Site, tmp_path: Path, on_group: bool
) -> None:
    site.add("A", 1, secure=False)
    site.link("A", "G1")
    security = ' Security="On"'
    path = (
        _export(tmp_path, group=security) if on_group else _export(tmp_path, security)
    )
    before = site.svc.history(site.pid)
    with pytest.raises(GroupAddressSecurityError) as refused:
        site.svc.import_group_addresses(site.pid, 0, read_group_address_file(path))
    assert (refused.value.mode, refused.value.by_group) == ("On", on_group)
    # Nothing of the file was taken over.
    assert site.svc.history(site.pid) == before
    assert site.svc.group_address(site.pid, site.gas["G1"]).name == "G1"


def test_an_import_of_off_keeps_objects_that_require_security(
    site: _Site, tmp_path: Path
) -> None:
    site.add("A", 1)
    site.link("A", "G1")
    export = read_group_address_file(_export(tmp_path, ' Security="Off"'))
    before = site.svc.history(site.pid)
    with pytest.raises(GroupAddressSecurityError) as refused:
        site.svc.import_group_addresses(
            site.pid, 0, export, requires_security=lambda _: True
        )
    assert refused.value.mode == "Off"
    assert site.svc.history(site.pid) == before
    site.svc.import_group_addresses(
        site.pid, 0, export, requires_security=lambda _: False
    )
    assert site.marked() == {"A"}


def test_what_the_project_has_already_does_not_refuse_an_import(
    site: _Site, tmp_path: Path
) -> None:
    """The file repeats a mode the group address has: it is not what puts the device there."""
    site.add("A", 1)
    site.link("A", "G1")
    site.svc.set_group_address_security(site.pid, site.gas["G1"], "On")
    session = site.svc._state(site.pid).session  # type: ignore[attr-defined]
    device = session.get(Device, site.devices["A"])
    device.extra_subtrees = None
    session.commit()
    export = read_group_address_file(_export(tmp_path, ' Security="On"'))
    assert site.svc.import_group_addresses(site.pid, 0, export).updated == 1


# -- a dry run of a step ------------------------------------------------------------------------


def test_a_trial_names_the_devices_and_keeps_nothing(site: _Site) -> None:
    _chain(site)
    site.loaded("A", "C")
    before, cursor = site.svc.history(site.pid), site.svc.cursor(site.pid)
    marked = site.marked()
    with site.svc.trial(site.pid) as touched:
        site.link("C", "G1")
    # Also a device that was not loaded: its download may be on its way.
    assert touched == {site.devices[n] for n in "ABC"}
    assert site.svc.history(site.pid) == before
    assert site.svc.cursor(site.pid) == cursor
    assert site.marked() == marked
    assert site.svc.com_object_links(site.pid, site.objects["C"]) == []
    site.link("C", "G1")
    for step in (site.svc.undo, site.svc.redo):
        cursor = site.svc.cursor(site.pid)
        can = site.svc.can_undo(site.pid), site.svc.can_redo(site.pid)
        with site.svc.trial(site.pid) as touched:
            assert step(site.pid)
        assert touched == {site.devices[n] for n in "ABC"}
        assert site.svc.cursor(site.pid) == cursor
        assert (site.svc.can_undo(site.pid), site.svc.can_redo(site.pid)) == can
        assert step(site.pid)


# -- changes without an undo step ---------------------------------------------------------------


def test_a_calculation_that_removes_an_object(site: _Site) -> None:
    """It marks the same devices as an edit does, and the undo of an earlier edit does not take
    that back."""
    _chain(site)
    site.link("C", "G1")
    site.loaded()
    start = site.svc.cursor(site.pid)
    for name in "AB":
        site.svc.set_com_object_priority(site.pid, site.objects[name], "High")
    site.svc.store_calculated_parameters(
        site.pid, site.devices["C"], [("P-1", None, "1")], com_object_target=[]
    )
    assert site.marked() == {"A", "B", "C"}
    while site.svc.cursor(site.pid) > start:
        assert site.svc.undo(site.pid)
    assert site.marked() == {"A", "B", "C"}


class _Tunnels(_Flags):
    """Every bus interface is on the first additional address."""

    def interface_index(self, device: Device, ref_id: str) -> int:
        return 1


def _tunnel(site: _Site) -> None:
    """The secure IP interface I with a tunnel G1 is assigned to; A is linked to G1."""
    svc, pid = site.svc, site.pid
    svc.set_security_context(pid, _Tunnels())
    site.add("I", 1)
    site.add("A", 2)
    site.link("A", "G1")
    svc.set_additional_address(pid, site.devices["I"], 1, 100)
    session = svc._state(pid).session  # type: ignore[attr-defined]
    session.get(GroupAddress, site.gas["G1"]).source_id = "P-1_GA-1"
    interface = session.get(Device, site.devices["I"])
    interface.extra_subtrees = {
        **interface.extra_subtrees,
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    session.commit()


def test_a_tunnel_is_a_sender_like_any_other(site: _Site) -> None:
    _tunnel(site)
    svc, pid, interface = site.svc, site.pid, site.devices["I"]
    site.check(lambda: svc.set_additional_address(pid, interface, 1, 101), {"A"})
    # One commissioned in the clear has no secured tunnel.
    assert svc.secure_commissioning(pid, interface)
    site.loaded()
    svc.set_secure_commissioning(pid, interface, False)
    assert site.marked() == {"A", "I"}
    site.loaded()
    svc.set_secure_commissioning(pid, interface, True)
    assert site.marked() == {"A", "I"}


def test_secure_tunnelling_decides_for_the_group_addresses(site: _Site) -> None:
    _tunnel(site)
    svc, pid, interface = site.svc, site.pid, site.devices["I"]
    for secure in (False, True):
        site.loaded()
        start = svc.cursor(pid)
        svc.set_com_object_priority(
            pid, site.objects["A"], "High" if secure else "Alert"
        )
        site.loaded("A")
        with svc.trial(pid) as touched:
            svc.set_ip_secrets(pid, interface, secure_tunnelling=secure)
        assert site.devices["A"] in touched
        assert site.marked() == set()
        keys = svc.group_security(pid, site.devices["A"])[0]
        svc.set_ip_secrets(pid, interface, secure_tunnelling=secure)
        assert bool(svc.group_security(pid, site.devices["A"])[0]) is not bool(keys)
        assert site.marked() == {"A"}
        while svc.cursor(pid) > start:
            assert svc.undo(pid)
        assert site.marked() == {"A"}


@pytest.mark.parametrize("edits", ["one", "single", "grouped"])
def test_an_undo_after_secured_tunnelling_was_switched_on(
    site: _Site, edits: str
) -> None:
    """A plain device keeps G1 in the clear, so the switch changes nothing for A yet; the undo
    of the edit that brought that device does."""
    svc, pid = site.svc, site.pid
    _tunnel(site)
    plain = site.add("C", 3, secure=False)
    if edits != "one":
        svc.unlink_device(pid, plain)
        site.link("C", "G1")
    svc.set_ip_secrets(pid, site.devices["I"], secure_tunnelling=False)
    site.loaded()
    start = svc.cursor(pid)
    assert not svc.group_security(pid, site.devices["A"])[0]
    if edits == "one":
        site.link("C", "G1")
    else:
        svc.move_device(pid, plain, site.segment, 33)
        site.link("A", "G2")
        if edits == "grouped":
            svc.group_since(pid, start)
    svc.set_ip_secrets(pid, site.devices["I"], secure_tunnelling=True)
    while svc.cursor(pid) > start:
        assert svc.undo(pid)
    assert svc.group_security(pid, site.devices["A"])[0]
    assert "A" in site.marked()


def test_passwords_keep_what_an_undo_brings_back(site: _Site) -> None:
    """They change no group communication, also given with the tunnelling as it is."""
    svc, pid = site.svc, site.pid
    _tunnel(site)
    site.loaded()
    site.link("A", "G2")
    svc.set_ip_secrets(
        pid,
        site.devices["I"],
        bus_interface_passwords={"BI-1": "tunnel-1"},
        secure_tunnelling=True,
    )
    assert svc.undo(pid)
    assert "A" not in site.marked()


def test_steps_that_would_change_a_device_are_not_made(site: _Site) -> None:
    from xknxeditor.proj.core.event_store import StepRefused

    _chain(site)
    svc, pid = site.svc, site.pid
    svc.set_device_name(pid, site.devices["A"], "Undone")
    assert svc.undo(pid)
    site.loaded()
    held = site.devices["A"]
    svc.set_device_name(pid, site.devices["B"], "Undone")
    assert svc.undo(pid)
    before = svc.history(pid)
    assert not svc.checks_steps(pid)
    with svc.check_steps(pid, lambda nodes: "busy" if held in nodes else None):
        assert svc.checks_steps(pid)
        with pytest.raises(StepRefused, match="busy"):
            site.link("C", "G1")
        assert svc.history(pid) == before  # the undone step is there too
        assert site.marked() == set()
        with svc.trial(pid) as touched:  # a trial tells instead
            site.link("C", "G1")
        assert held in touched
        assert svc.redo(pid) and svc.undo(pid)
        site.link("C", "G3")
    assert not svc.checks_steps(pid)
    assert site.marked() == {"C"}
    site.link("C", "G1")
    assert site.marked() == {"A", "B", "C"}


def test_a_security_proxy_knows_the_senders_too(tmp_path: Path) -> None:
    from test_project_security import _Products, _project

    svc, pid, devices = _project(tmp_path)
    svc.set_security_context(pid, _Products())
    proxy, actuator = devices["proxy"], devices["actuator"]
    for device in devices.values():
        svc.set_device_commissioning(
            pid, device, communication_part_loaded=True, download=True
        )

    def loaded(device: int) -> bool:
        return next(
            d.communication_part_loaded for d in svc.devices(pid) if d.id == device
        )

    svc.set_individual_address(pid, actuator, "2.1.200")
    assert not loaded(proxy)
    assert svc.undo(pid)
    assert loaded(proxy)
    svc.close(pid)


# -- Several edits as one step ------------------------------------------------------------------


@pytest.mark.parametrize("secure", [False, True])
@pytest.mark.parametrize("first", ["address", "application"])
def test_a_step_that_clears_a_device_before_it_links_it(
    site: _Site, first: str, secure: bool
) -> None:
    """The link finds the device's group communication not loaded any more; the undo of the
    whole step still brings back what was loaded before it."""
    svc, pid = site.svc, site.pid
    device = site.add("A", 1, secure=secure)
    site.add("B", 2, secure=secure)
    site.link("B", "G1")

    def step() -> None:
        start = svc.cursor(pid)
        if first == "address":
            svc.set_individual_address(pid, device, "1.1.9", couplers={device})
        else:
            svc.change_device_application(
                pid,
                device,
                hardware2program_ref_id="HP-2",
                new_app_id="A-2",
                com_objects=[("O-1_R-1", None)],
            )
            site.objects["A"] = next(
                co.id
                for d in svc.devices(pid)
                if d.id == device
                for co in d.com_objects
            )
        site.link("A", "G1")
        svc.group_since(pid, start)

    site.check(step, {"A", "B"} if secure else {"A"})


def _counted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts how often the security tables are computed."""
    from xknxeditor.proj.core import event_store

    calls: list[int] = []
    compute = event_store.device_security_tables

    def counting(session: Session) -> Any:
        calls.append(1)
        return compute(session)

    monkeypatch.setattr(event_store, "device_security_tables", counting)
    return calls


def test_a_step_of_many_links_computes_the_tables_once_per_link(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    start = svc.cursor(pid)
    calls = _counted(monkeypatch)
    with svc.keep_security_tables(pid):
        site.link("B", "G3")
        assert site.marked() == {"B"}
        site.link("A", "G3")
        assert site.marked() == {"A", "B"}
        site.link("B", "G1")
    assert len(calls) == 4  # before the first, and after each of them
    svc.group_since(pid, start)
    assert svc.undo(pid)
    assert site.marked() == set()
    assert len(calls) == 6


@pytest.mark.parametrize(
    "between", ["edit", "direct", "bulk", "sql", "undo", "trial", "failed"]
)
def test_kept_tables_follow_what_changes_between_two_steps(
    site: _Site, monkeypatch: pytest.MonkeyPatch, between: str
) -> None:
    """They are computed again, so that the next step marks only what it changes itself."""
    _chain(site)
    svc, pid = site.svc, site.pid
    session = svc._state(pid).session  # type: ignore[attr-defined]
    with svc.keep_security_tables(pid):
        site.link("B", "G1")
        if between == "edit":
            with svc.keep_security_tables(pid):  # one inside another
                svc.set_device_name(pid, site.devices["A"], "Other")
        elif between == "direct":
            session.get_one(Device, site.devices["B"]).address = 77
        elif between == "bulk":
            session.query(Device).filter(Device.id == site.devices["B"]).update(
                {Device.address: 77}
            )
        elif between == "sql":
            session.execute(
                text("UPDATE devices SET address = 77 WHERE id = :id"),
                {"id": site.devices["B"]},
            )
        elif between == "undo":
            assert svc.undo(pid)
        elif between == "trial":
            with svc.trial(pid):
                site.link("C", "G1")
        else:
            with pytest.raises(IntegrityError):
                svc.link_com_object(pid, site.objects["A"], 9999)
        session.expire_all()
        site.loaded()
        calls = _counted(monkeypatch)
        site.add("D", 4)
        assert site.marked() == {"D"}
        assert calls
        site.link("D", "G3")
        assert site.marked() == {"D"}
    # Nothing is kept once the step is over.
    calls = _counted(monkeypatch)
    site.link("A", "G3")
    assert len(calls) == 2


# -- KNX IP Secure ------------------------------------------------------------------------------


def _medium_loaded(site: _Site, name: str) -> bool:
    return next(
        d.medium_config_loaded
        for d in site.svc.devices(site.pid)
        if d.id == site.devices[name]
    )


def test_secure_commissioning_brought_back_after_a_plain_download(site: _Site) -> None:
    """The passwords are not in the device then."""
    svc, pid = site.svc, site.pid
    interface = site.add("I", 1)
    site.loaded()
    start = svc.cursor(pid)
    svc.set_secure_commissioning(pid, interface, False, ip_secure=True)
    assert _medium_loaded(site, "I")
    assert svc.undo(pid)
    assert _medium_loaded(site, "I")
    assert svc.redo(pid)
    site.loaded()
    while svc.cursor(pid) > start:
        assert svc.undo(pid)
    assert svc.secure_commissioning(pid, interface)
    assert not _medium_loaded(site, "I")


def test_an_application_change_undone_keeps_the_passwords(site: _Site) -> None:
    """They are stored without an undo step."""
    svc, pid = site.svc, site.pid
    interface = site.add("I", 1)
    svc.ensure_ip_secrets(pid, interface, ["BI-1"])
    site.loaded()
    svc.change_device_application(
        pid, interface, hardware2program_ref_id="HP-2", new_app_id="A-2", com_objects=[]
    )
    svc.set_ip_secrets(pid, interface, bus_interface_passwords={"BI-1": "tunnel-9"})
    assert svc.undo(pid)
    (stored,) = svc.ip_secrets(pid, interface).bus_interfaces
    assert stored.password == "tunnel-9"
