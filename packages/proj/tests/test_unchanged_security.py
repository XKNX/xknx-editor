"""KNX Data Secure: setting the Security mode a group address or a group has already records no
edit, unless a secured group address has no key yet."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from xknxeditor.proj import (
    GroupAddressSecurityError,
    ProjectPasswordRequired,
    ProjectService,
)
from xknxeditor.proj.models import ComObject, Device, GroupAddress

_TOOL_KEY = base64.b64encode(bytes(range(32, 48))).decode("ascii")


@dataclass
class _Site:
    """A device linked to the group address ``ga``, and the group with that address."""

    svc: ProjectService
    pid: str
    device: int
    ga: int
    group: int

    def row(self) -> GroupAddress:
        row = self.svc.row(self.pid, GroupAddress, self.ga)
        assert row is not None
        return row

    def store(self, **values: object) -> None:
        """Values of the group address as another program or an earlier version left them."""
        row = self.row()
        for name, value in values.items():
            setattr(row, name, value)
        self._commit()

    def commission(self, *, securely: bool) -> None:
        row = self.svc.row(self.pid, Device, self.device)
        assert row is not None
        row.extra_subtrees = (
            {"Security": f'<Security ToolKey="{_TOOL_KEY}" />'} if securely else {}
        )
        self._commit()

    def _commit(self) -> None:
        self.svc._state(self.pid).session.commit()  # pyright: ignore[reportPrivateUsage]

    def download(self) -> None:
        self.svc.set_device_commissioning(
            self.pid, self.device, communication_part_loaded=True, download=True
        )

    def loaded(self) -> bool:
        row = self.svc.row(self.pid, Device, self.device)
        assert row is not None
        return row.communication_part_loaded

    def steps(self) -> int:
        return len(self.svc.history(self.pid))

    def set(self, mode: str | None) -> None:
        self.svc.set_group_address_security(self.pid, self.ga, mode)


@pytest.fixture
def site(tmp_path: Path) -> Iterator[_Site]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    device = svc.add_device(
        pid, segment, "P-1", address=5, com_objects=[("O-1_R-1", None)]
    )
    ga = svc.create_group_address(pid, 0, 0x0901, "GA")
    row = svc.row(pid, Device, device)
    assert row is not None
    com_object: ComObject = row.com_objects[0]
    svc.link_com_object(pid, com_object.id, ga, sending=True)
    made = _Site(svc, pid, device, ga, svc.group_ranges(pid, 0)[0].id)
    made.download()
    yield made
    svc.close(pid)


@pytest.fixture
def secure(site: _Site) -> _Site:
    """The same with a password, and the device commissioned securely."""
    site.svc.set_project_password(site.pid, "Projekt-Passwort-9")
    site.commission(securely=True)
    return site


def test_auto_again_is_no_edit_and_keeps_redo(site: _Site) -> None:
    site.svc.rename_group_address(site.pid, site.ga, "Renamed")
    assert site.svc.undo(site.pid)
    steps = site.steps()
    for mode in ("Auto", None, "Auto"):
        site.set(mode)
    assert site.steps() == steps
    assert site.loaded()
    assert site.svc.redo(site.pid)
    assert site.row().name == "Renamed"


@pytest.mark.parametrize("mode", ["Auto", "On", "Off"])
def test_a_mode_already_set_is_no_edit(secure: _Site, mode: str) -> None:
    secure.set("On" if mode != "On" else "Off")
    secure.set(mode)
    secure.download()
    steps, key = secure.steps(), secure.row().security_key
    secure.set(mode)
    if mode == "Auto":
        secure.set(None)
    assert secure.steps() == steps
    assert secure.loaded()
    assert secure.row().security_key == key is not None


def test_another_mode_is_still_an_edit(secure: _Site) -> None:
    secure.set("On")
    for mode in ("Auto", "Off", None, "On"):
        secure.download()
        steps = secure.steps()
        secure.set(mode)
        assert secure.steps() == steps + 1
        assert not secure.loaded()


@pytest.mark.parametrize("mode", ["Auto", "On"])
def test_a_missing_key_is_made(secure: _Site, mode: str) -> None:
    secure.store(security_mode=mode, data_secure=True, security_key=None)
    steps = secure.steps()
    secure.set(mode)
    assert secure.steps() == steps + 1
    assert secure.row().security_key is not None
    assert not secure.loaded()
    assert secure.svc.undo(secure.pid)
    assert secure.row().security_key is None
    assert secure.loaded()


def test_a_missing_key_needs_a_password(site: _Site) -> None:
    site.commission(securely=True)
    for mode in ("Auto", "On"):
        site.store(security_mode=mode, data_secure=True)
        with pytest.raises(ProjectPasswordRequired):
            site.set(mode)


def test_the_own_mode_again_is_no_edit_below_a_group_that_forces_it(
    secure: _Site,
) -> None:
    """The group makes the key, but leaves the secured state stored with the address as it was."""
    secure.svc.set_group_range_security(secure.pid, secure.group, "On")
    assert secure.row().security_key is not None
    assert secure.svc.group_address(secure.pid, secure.ga).data_secure
    secure.download()
    steps = secure.steps()
    secure.set("Auto")
    assert secure.steps() == steps
    assert secure.loaded()


def test_on_again_is_refused_for_a_device_in_the_clear(secure: _Site) -> None:
    secure.set("On")
    secure.commission(securely=False)
    steps = secure.steps()
    with pytest.raises(GroupAddressSecurityError):
        secure.set("On")
    assert secure.steps() == steps


@pytest.mark.parametrize("mode", ["Auto", "On", "Off"])
def test_a_mode_a_group_has_already_is_no_edit(secure: _Site, mode: str) -> None:
    svc, pid, group = secure.svc, secure.pid, secure.group
    if mode != "Auto":
        svc.set_group_range_security(pid, group, mode)
    secure.download()
    steps = secure.steps()
    svc.set_group_range_security(pid, group, mode)
    if mode == "Auto":
        svc.set_group_range_security(pid, group, None)
    assert secure.steps() == steps
    assert secure.loaded()
