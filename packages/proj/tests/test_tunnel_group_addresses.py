"""The group addresses assigned to a tunnel (a bus interface) of a KNX IP device: a visualisation
behind the tunnel uses them, and the couplers on the way have to let them through."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import (
    GroupAddressSecurityError,
    ProjectService,
    export_knxproj,
    import_knxproj,
)
from xknxeditor.proj.core.ga_export import read_group_address_file
from xknxeditor.proj.models import Device, GroupAddress

_ONE, _TWO = "M-1_A-1_BI-1", "M-1_A-1_BI-2"


@dataclass
class _Site:
    svc: ProjectService
    pid: str
    path: Path
    device: int
    coupler: int
    gas: list[int]

    @property
    def session(self) -> Session:
        return self.svc._state(self.pid).session  # pyright: ignore[reportPrivateUsage]

    def change(self, ref: str = _ONE, **change: Any) -> set[int] | None:
        return self.svc.change_bus_interface_group_addresses(
            self.pid, self.device, ref, **change
        )

    def assigned(self) -> dict[str, list[int]]:
        return self.svc.bus_interface_group_addresses(self.pid, self.device)

    def stored(self) -> str | None:
        device = self.session.get_one(Device, self.device)
        return (device.extra_subtrees or {}).get("BusInterfaces")


@pytest.fixture
def site(tmp_path: Path) -> Iterator[_Site]:
    """A project made in the editor: no group address has an id of an import, and the interface
    no ``<BusInterfaces>``."""
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-TUN")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    coupler = svc.add_device(pid, segment, "M-1_H-2_P-1", address=0, name="Coupler")
    device = svc.add_device(pid, segment, "M-1_H-1_P-1", address=1, name="Interface")
    gas = [
        svc.create_group_address(pid, 0, address, f"GA {address}")
        for address in (0x0801, 0x0802, 0x0901)
    ]
    yield _Site(svc, pid, path, device, coupler, gas)
    for opened in list(svc._projects):  # pyright: ignore[reportPrivateUsage]
        svc.close(opened)


def test_several_addresses_are_one_step(site: _Site) -> None:
    start = site.svc.cursor(site.pid)
    assert site.change(add=site.gas[:2]) is not None
    assert site.assigned() == {_ONE: [0x0801, 0x0802]}

    assert site.svc.undo(site.pid)
    assert site.svc.cursor(site.pid) == start
    assert site.assigned() == {}
    assert site.stored() is None
    assert {ga.source_id for ga in site.session.query(GroupAddress)} == {""}

    assert site.svc.redo(site.pid)
    assert site.assigned() == {_ONE: [0x0801, 0x0802]}


def test_each_tunnel_has_its_own_addresses(site: _Site) -> None:
    site.change(add=site.gas[:2])
    site.change(_TWO, add=site.gas[1:])
    site.change(add=[site.gas[2]], remove=[site.gas[0]])
    assert site.assigned() == {_ONE: [0x0802, 0x0901], _TWO: [0x0802, 0x0901]}
    assert site.svc.bus_interface_group_address_ids(site.pid, site.device) == {
        _ONE: site.gas[1:],
        _TWO: site.gas[1:],
    }
    assert site.svc.undo(site.pid)
    assert site.assigned() == {_ONE: [0x0801, 0x0802], _TWO: [0x0802, 0x0901]}


def test_nothing_to_change_is_no_step(site: _Site) -> None:
    site.change(add=[site.gas[0]])
    cursor = site.svc.cursor(site.pid)
    assert site.change(add=[site.gas[0]], remove=[site.gas[1]]) is None
    assert site.svc.cursor(site.pid) == cursor


def test_an_unknown_element_is_refused(site: _Site) -> None:
    with pytest.raises(KeyError, match="group address"):
        site.change(add=[site.gas[0], 999])
    with pytest.raises(KeyError, match="device"):
        site.svc.change_bus_interface_group_addresses(site.pid, 999, _ONE, add=site.gas)
    assert site.assigned() == {}


def test_a_group_gives_the_addresses_it_has_now(site: _Site) -> None:
    (main,) = site.svc.group_ranges(site.pid, 0)
    middle = main.children[0]
    below = site.svc.group_range_address_ids
    assert below(site.pid, main.id) == site.gas
    assert below(site.pid, middle.id) == site.gas[:2]
    with pytest.raises(KeyError, match="group range"):
        below(site.pid, 999)


@pytest.mark.parametrize("by_group", [False, True])
def test_a_secured_address_needs_a_secured_tunnel(site: _Site, by_group: bool) -> None:
    """Security ``On``, its own or forced by a group: as a link, it takes a device commissioned
    securely, and the tunnel itself has to be secured too."""
    svc, pid = site.svc, site.pid
    svc.set_project_password(pid, "test-only")
    if by_group:
        svc.set_group_range_security(pid, svc.group_ranges(pid, 0)[0].id, "On")
    else:
        svc.set_group_address_security(pid, site.gas[0], "On")
    cursor = svc.cursor(pid)

    def refused() -> None:
        with pytest.raises(GroupAddressSecurityError):
            site.change(add=site.gas)
        assert site.assigned() == {}

    refused()
    assert svc.cursor(pid) == cursor
    svc.set_secure_commissioning(pid, site.device, True)
    svc.set_ip_secrets(pid, site.device, bus_interface_passwords={_ONE: "one"})
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=False)
    refused()
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=True)
    assert site.change(add=site.gas) is not None


def _import_on(site: _Site, on_group: bool) -> None:
    group, address = (' Security="On"', "") if on_group else ("", ' Security="On"')
    path = site.path.with_name("groups.xml")
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="Main" RangeStart="2048" RangeEnd="4095">'
        f'<GroupRange Name="Middle" RangeStart="2048" RangeEnd="2303"{group}>'
        f'<GroupAddress Name="New" Address="1/0/1"{address} />'
        "</GroupRange></GroupRange></GroupAddress-Export>"
    )
    site.svc.import_group_addresses(site.pid, 0, read_group_address_file(path))


def _secured_group(site: _Site) -> int:
    """The middle group 2/0, below the main group 2 that has Security ``On``."""
    ranges = site.svc.group_ranges(site.pid, 0)
    return next(r for r in ranges if r.range_start >= 0x1000).children[0].id


_SECURING: dict[str, Callable[[_Site], object]] = {
    "address": lambda s: s.svc.set_group_address_security(s.pid, s.gas[0], "On"),
    "group": lambda s: s.svc.set_group_range_security(
        s.pid, s.svc.group_ranges(s.pid, 0)[0].id, "On"
    ),
    "import": lambda s: _import_on(s, False),
    "import group": lambda s: _import_on(s, True),
    "move": lambda s: s.svc.move_group_address(s.pid, s.gas[0], _secured_group(s)),
    "renumber": lambda s: s.svc.set_group_address_address(s.pid, s.gas[0], 0x1005),
}


@pytest.mark.parametrize("step", _SECURING)
def test_an_address_on_an_unsecured_tunnel_is_not_secured(
    site: _Site, step: str
) -> None:
    """However the group address would get Security ``On``: the other order of
    :func:`test_a_secured_address_needs_a_secured_tunnel`."""
    svc, pid = site.svc, site.pid
    svc.set_project_password(pid, "test-only")
    svc.create_group_address(pid, 0, 0x1001, "Other")
    main = next(r for r in svc.group_ranges(pid, 0) if r.range_start >= 0x1000)
    svc.set_group_range_security(pid, main.id, "On")
    site.change(add=[site.gas[0]])
    cursor = svc.cursor(pid)

    def refused() -> None:
        with pytest.raises(GroupAddressSecurityError) as error:
            _SECURING[step](site)
        assert error.value.bus_interface
        assert error.value.device_id == site.device
        assert error.value.group_address_id == site.gas[0]
        assert svc.cursor(pid) == cursor

    refused()
    svc.set_secure_commissioning(pid, site.device, True)
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=False)
    cursor = svc.cursor(pid)
    refused()
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=True)
    _SECURING[step](site)
    assert svc.cursor(pid) != cursor
    assert svc.group_address(pid, site.gas[0]).data_secure


def _secured_site(site: _Site) -> None:
    """Both tunnels secured: the first with the addresses 1 (``On``) and 2, the second with 1
    and 3."""
    svc, pid = site.svc, site.pid
    svc.set_project_password(pid, "test-only")
    svc.set_secure_commissioning(pid, site.device, True)
    svc.set_group_address_security(pid, site.gas[0], "On")
    site.change(_ONE, add=site.gas[:2])
    site.change(_TWO, add=[site.gas[0], site.gas[2]])


def test_deactivated_secure_commissioning_takes_the_secured_addresses_away(
    site: _Site,
) -> None:
    """As it removes links: the tunnels of a device in the clear cannot have them."""
    _secured_site(site)
    svc, pid = site.svc, site.pid
    cursor, before = svc.cursor(pid), site.assigned()
    impact = svc.secure_commissioning_impact(pid, site.device)
    assert impact.removed_assignments == [(_ONE, site.gas[0]), (_TWO, site.gas[0])]
    assert impact.removed_links == impact.removed_from == []
    svc.set_secure_commissioning(pid, site.device, False)
    assert site.assigned() == {_ONE: [0x0802], _TWO: [0x0901]}
    assert svc.undo(pid)
    assert svc.cursor(pid) == cursor
    assert site.assigned() == before
    assert svc.secure_commissioning(pid, site.device)
    assert svc.redo(pid)
    assert site.assigned() == {_ONE: [0x0802], _TWO: [0x0901]}


def test_unsecured_tunnels_lose_what_has_to_be_secured(site: _Site) -> None:
    """One undo step with the switch: the addresses with ``On`` and those with a group object
    that requires security, which the tunnel would put in the clear."""
    _secured_site(site)
    svc, pid = site.svc, site.pid
    linked = svc.add_device(
        pid,
        site.session.get_one(Device, site.device).segment_id or 0,
        "M-1_H-3_P-1",
        address=9,
        name="Sensor",
        com_objects=[("M-1_A-1_O-1_R-1", None)],
    )
    svc.set_secure_commissioning(pid, linked, True)
    (com_object,) = [
        co.id for d in svc.devices(pid) if d.id == linked for co in d.com_objects
    ]
    svc.link_com_object(pid, com_object, site.gas[2])
    svc.set_ip_secrets(pid, site.device, bus_interface_passwords={_ONE: "before"})
    cursor, before = svc.cursor(pid), site.assigned()

    def switch(secured: bool) -> None:
        svc.set_ip_secrets(
            pid,
            site.device,
            secure_tunnelling=secured,
            requires_security=lambda co: co == com_object,
        )

    def secured() -> list[bool]:
        return [svc.bus_interface_secured(pid, site.device, r) for r in (_ONE, _TWO)]

    removed = [(_ONE, site.gas[0]), (_TWO, site.gas[0]), (_TWO, site.gas[2])]
    assert (
        svc.secure_tunnelling_impact(pid, site.device, lambda co: co == com_object)
        == removed
    )
    switch(False)
    assert secured() == [False, False]
    assert site.assigned() == {_ONE: [0x0802]}
    # A password is no undo step: the undo leaves the newer one.
    svc.set_ip_secrets(pid, site.device, bus_interface_passwords={_ONE: "after"})
    assert svc.undo(pid)
    assert svc.cursor(pid) == cursor
    assert secured() == [True, True] and site.assigned() == before
    passwords = {
        b.ref_id: b.password for b in svc.ip_secrets(pid, site.device).bus_interfaces
    }
    assert passwords[_ONE] == "after"
    assert svc.redo(pid)
    assert secured() == [False, False] and site.assigned() == {_ONE: [0x0802]}

    # Without such an assignment the switch is no undo step, as before.
    cursor = svc.cursor(pid)
    assert svc.secure_tunnelling_impact(pid, site.device) == []
    switch(True)
    switch(False)
    assert svc.cursor(pid) == cursor
    assert secured() == [False, False]


def test_unsecured_tunnels_have_to_be_loaded(site: _Site) -> None:
    _secured_site(site)
    svc, pid = site.svc, site.pid

    def load() -> None:
        svc.set_device_commissioning(
            pid, site.device, medium_config_loaded=True, download=True
        )

    def loaded() -> bool:
        return bool(site.session.get_one(Device, site.device).medium_config_loaded)

    load()
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=False)
    assert not loaded()
    assert svc.undo(pid)
    assert loaded()
    assert svc.redo(pid)
    load()
    # The download, then the switch: the device holds the unsecured tunnels.
    assert svc.undo(pid) and svc.undo(pid)
    assert not loaded()


def test_an_address_no_longer_assigned_can_be_secured(site: _Site) -> None:
    svc, pid = site.svc, site.pid
    svc.set_project_password(pid, "test-only")
    site.change(add=site.gas[:2])
    site.change(remove=[site.gas[0]])
    svc.set_group_address_security(pid, site.gas[0], "On")
    with pytest.raises(GroupAddressSecurityError):
        svc.set_group_address_security(pid, site.gas[1], "On")
    # Off and Auto are free.
    svc.set_group_address_security(pid, site.gas[1], "Off")


def test_a_tunnel_is_secured_by_its_own_setting(site: _Site) -> None:
    """It is secured unless the project says otherwise, also of a device in the clear: that is
    what decides on a group address with Security ``Auto``."""
    svc, pid = site.svc, site.pid

    def secured(ref: str = _ONE) -> bool:
        return svc.bus_interface_secured(pid, site.device, ref)

    assert secured()
    svc.set_project_password(pid, "test-only")
    svc.set_ip_secrets(pid, site.device, bus_interface_passwords={_ONE: "one"})
    svc.set_ip_secrets(pid, site.device, secure_tunnelling=False)
    assert not secured()
    assert secured(_TWO)
    with pytest.raises(KeyError, match="device"):
        svc.bus_interface_secured(pid, 999, _ONE)


def test_the_passwords_stay(site: _Site) -> None:
    svc, pid = site.svc, site.pid
    svc.set_project_password(pid, "test-only")

    def passwords(first: str) -> None:
        svc.set_ip_secrets(
            pid, site.device, bus_interface_passwords={_ONE: first, _TWO: "second"}
        )

    def stored() -> dict[str, str | None]:
        secrets = svc.ip_secrets(pid, site.device)
        return {b.ref_id: b.password for b in secrets.bus_interfaces}

    passwords("before")
    tokens = [
        value for value in (site.stored() or "").split('"') if value.startswith("enc")
    ]
    assert len(tokens) == 4
    site.change(add=site.gas)
    assert stored() == {_ONE: "before", _TWO: "second"}
    # Passwords are no undo step: an undo leaves the newer one.
    passwords("after")
    assert svc.undo(pid)
    assert stored() == {_ONE: "after", _TWO: "second"}
    assert svc.redo(pid)
    assert stored() == {_ONE: "after", _TWO: "second"}
    assert site.assigned() == {_ONE: [0x0801, 0x0802, 0x0901]}
    history = json.dumps([entry.data for entry in svc.history(pid)])
    assert not any(token in history for token in tokens)
    assert "Password" not in history


def test_undo_keeps_what_the_import_had(site: _Site) -> None:
    device = site.session.get_one(Device, site.device)
    device.extra_subtrees = {
        "BusInterfaces": f'<BusInterfaces><BusInterface RefId="{_ONE}" Name="Office" />'
        f'<BusInterface RefId="{_TWO}" /></BusInterfaces>'
    }
    site.session.commit()
    before = site.stored()
    site.change(_TWO, add=site.gas)
    assert site.svc.undo(site.pid)
    assert site.stored() == before
    site.svc.redo(site.pid)
    site.change(_TWO, remove=site.gas)
    assert site.stored() == before


def test_a_new_address_does_not_take_the_place_of_a_deleted_one(site: _Site) -> None:
    site.change(add=[site.gas[0]])
    site.svc.remove_group_address(site.pid, site.gas[0])
    assert site.assigned() == {}
    # Gets an id of its own for the other tunnel, not the one tunnel 1 still names.
    site.change(_TWO, add=[site.gas[1]])
    assert site.assigned() == {_TWO: [0x0802]}
    assert site.svc.undo(site.pid) and site.svc.undo(site.pid)
    assert site.assigned() == {_ONE: [0x0801]}


def test_the_assignment_follows_a_new_address(site: _Site) -> None:
    site.change(add=[site.gas[0]])
    site.svc.set_group_address_address(site.pid, site.gas[0], 0x0A01)
    assert site.assigned() == {_ONE: [0x0A01]}


def test_a_deleted_device_comes_back_with_it(site: _Site) -> None:
    site.change(add=site.gas)
    site.svc.remove_device(site.pid, site.device)
    assert site.assigned() == {}
    assert site.svc.undo(site.pid)
    assert site.assigned() == {_ONE: [0x0801, 0x0802, 0x0901]}


@pytest.mark.parametrize("schema", ["20", "23"])
def test_the_exported_project_has_the_assignment(
    site: _Site, tmp_path: Path, schema: str
) -> None:
    site.change(_TWO, add=[site.gas[2], site.gas[0]])
    site.svc.close(site.pid)
    exported = tmp_path / "out.knxproj"
    export_knxproj(site.path, exported, schema=schema)
    back = tmp_path / "back.xknx"
    import_knxproj(exported, back)

    pid = site.svc.open(back)
    device = next(d.id for d in site.svc.devices(pid) if d.name == "Interface")
    assert site.svc.bus_interface_group_addresses(pid, device) == {
        _TWO: [0x0901, 0x0801]
    }
    # And it can be changed there: these addresses have the ids of the import.
    ga = next(g.id for g in site.svc.group_addresses(pid) if g.name == "GA 2050")
    site.svc.change_bus_interface_group_addresses(pid, device, _TWO, add=[ga])
    assert site.svc.bus_interface_group_addresses(pid, device) == {
        _TWO: [0x0901, 0x0801, 0x0802]
    }
