"""A group address that would become secured by its new place, below a group with Security On, is
not put there while a device linked to it is commissioned in the clear, as such a device cannot be
linked to it there either. The same for a group object that requires security, below a group with
Security Off."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.proj import GroupAddressSecurityError, ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo
from xknxeditor.proj.models import Device

_PASSWORD = "Projekt-Passwort-9"
_PROXY = "M-1_H-PROXY_HP-1"


def _ga(main: int, middle: int, sub: int) -> int:
    return (main << 11) | (middle << 8) | sub


class _Project:
    """A device commissioned securely and a plain one, on a line behind a coupler used as Security
    Proxy with ``proxy``."""

    def __init__(
        self,
        path: Path,
        style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
        *,
        proxy: bool = False,
    ) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path / "p.xknx", "P-1", group_address_style=style)
        self.svc.set_project_password(self.pid, _PASSWORD)
        area = self.svc.create_area(self.pid, 0, 2, "A")
        line = self.svc.create_line(self.pid, area, 1, "L")
        self.segment = next(
            ln.segments[0].id
            for a in self.svc.topology(self.pid, 0).areas
            for ln in a.lines
            if ln.id == line
        )
        if proxy:
            self.device(0, secure=True, program=_PROXY)
        self.secure = self.device(5, secure=True)
        self.plain = self.device(6, secure=False)

    def device(
        self, address: int, *, secure: bool, program: str = "M-1_H-1_HP-1"
    ) -> int:
        device = self.svc.add_device(
            self.pid,
            self.segment,
            "M-1_H-1_P-1",
            address=address,
            hardware2program_ref_id=program,
            com_objects=[("M-1_A-1_O-1_R-1", None)],
        )
        if secure:
            self.svc.set_secure_commissioning(self.pid, device, True)
        return device

    def com_object(self, device: int) -> int:
        return next(
            co.id
            for d in self.svc.devices(self.pid)
            if d.id == device
            for co in d.com_objects
        )

    def link(self, ga: int, *devices: int) -> None:
        for device in devices:
            self.svc.link_com_object(self.pid, self.com_object(device), ga)

    def address(self, raw: int, *devices: int) -> int:
        ga = self.svc.create_group_address(self.pid, 0, raw, f"GA {raw}")
        self.link(ga, *devices)
        return ga

    def info(self, ga: int) -> GroupAddressInfo:
        return self.svc.group_address(self.pid, ga)

    def main(self, number: int) -> GroupRangeInfo:
        return next(
            r
            for r in self.svc.group_ranges(self.pid, 0)
            if r.range_start >> 11 == number
        )

    def middle(self, main: int, number: int) -> GroupRangeInfo:
        return next(
            r for r in self.main(main).children if (r.range_start >> 8) & 7 == number
        )

    def force(self, group: int, mode: str) -> None:
        self.svc.set_group_range_security(self.pid, group, mode)

    def move(self, ga: int, group: int, **options: Callable[[int], bool]) -> None:
        self.svc.move_group_address(self.pid, ga, group, **options)

    def renumber(self, ga: int, raw: int, **options: Callable[[int], bool]) -> None:
        self.svc.set_group_address_address(self.pid, ga, raw, **options)

    def move_group(
        self, group: int, parent: int | None, **options: Callable[[int], bool]
    ) -> None:
        self.svc.move_group_range(self.pid, group, parent, **options)

    def state(self) -> tuple[object, ...]:
        """Everything a refused step has to leave as it is."""
        return (
            self.svc.group_ranges(self.pid, 0),
            self.svc.group_addresses(self.pid),
            self.svc.history(self.pid),
            self.svc.can_redo(self.pid),
        )

    def refused(self, step: Callable[[], None], ga: int, device: int) -> None:
        """``step`` is refused because of the device on the group address, and changes nothing."""
        before = self.state()
        with pytest.raises(GroupAddressSecurityError) as error:
            step()
        assert (error.value.group_address_id, error.value.device_id) == (ga, device)
        assert self.state() == before


@pytest.fixture(params=[GroupAddressStyle.THREE_LEVEL, GroupAddressStyle.TWO_LEVEL])
def numbered(request: pytest.FixtureRequest, tmp_path: Path) -> _Project:
    """A project of a style whose groups have numbers; main group 2 has Security On."""
    project = _Project(tmp_path, request.param)
    project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "On")
    return project


def _holder(project: _Project, main: int) -> int:
    """The group of the main group ``main`` that holds its group addresses."""
    group = project.main(main)
    return group.children[0].id if group.children else group.id


def test_a_plain_device_keeps_its_address_out_of_a_secured_group(
    numbered: _Project,
) -> None:
    ga = numbered.address(_ga(1, 0, 5), numbered.secure, numbered.plain)
    # A step undone before stays there to be redone.
    numbered.address(_ga(1, 0, 6))
    numbered.svc.undo(numbered.pid)
    numbered.refused(
        lambda: numbered.move(ga, _holder(numbered, 2)), ga, numbered.plain
    )
    numbered.refused(lambda: numbered.renumber(ga, _ga(2, 0, 9)), ga, numbered.plain)
    # Middle group 2/3 is not there yet: it would be below main group 2.
    numbered.refused(lambda: numbered.renumber(ga, _ga(2, 3, 9)), ga, numbered.plain)
    assert numbered.svc.can_redo(numbered.pid)


def test_a_secured_group_takes_what_only_secure_devices_use(numbered: _Project) -> None:
    linked = numbered.address(_ga(1, 0, 5), numbered.secure)
    unlinked = numbered.address(_ga(1, 0, 6))
    for ga in (linked, unlinked):
        numbered.move(ga, _holder(numbered, 2))
        assert numbered.info(ga).data_secure
    keys, _senders = numbered.svc.group_security(numbered.pid, numbered.secure)
    assert set(keys) == {numbered.info(linked).address}


def test_an_address_leaves_a_secured_group_with_its_key(numbered: _Project) -> None:
    """The way out stays open: every device on it is commissioned securely, so it stays secured,
    and its key comes back with it."""
    ga = numbered.address(_ga(2, 0, 5), numbered.secure)
    numbered.address(_ga(1, 0, 1))

    def key() -> bytes:
        keys = numbered.svc.secured_group_keys(numbered.pid)
        return keys[numbered.info(ga).address]

    before = key()
    numbered.move(ga, _holder(numbered, 1))
    assert numbered.info(ga).data_secure and key() == before
    # In the clear, because of a plain device: the key is kept for later.
    numbered.link(ga, numbered.plain)
    assert not numbered.info(ga).data_secure
    numbered.svc.undo(numbered.pid)
    numbered.svc.undo(numbered.pid)
    assert numbered.info(ga).address == _ga(2, 0, 5) and key() == before
    numbered.svc.redo(numbered.pid)
    numbered.renumber(ga, _ga(2, 0, 7))
    assert key() == before


def test_the_groups_new_number_changes_no_security(numbered: _Project) -> None:
    ga = numbered.address(_ga(1, 0, 5), numbered.plain)
    numbered.svc.set_group_range_number(numbered.pid, numbered.main(1).id, 3)
    assert numbered.info(ga).address == _ga(3, 0, 5)
    secured = numbered.address(_ga(2, 0, 5), numbered.secure)
    numbered.svc.set_group_range_number(numbered.pid, numbered.main(2).id, 1)
    assert numbered.info(secured).effective_security_mode == "On"


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


def test_a_middle_group_goes_below_a_secured_main_group_as_a_whole(
    project: _Project,
) -> None:
    project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "On")
    first = project.address(_ga(1, 1, 1), project.secure)
    second = project.address(_ga(1, 1, 2), project.plain)
    middle, target = project.middle(1, 1).id, project.main(2).id
    project.refused(lambda: project.move_group(middle, target), second, project.plain)
    # Its own Security Off counts there too, so nothing changes.
    project.force(middle, "Off")
    project.move_group(middle, target)
    assert [project.info(ga).data_secure for ga in (first, second)] == [False, False]
    project.svc.undo(project.pid)
    project.force(middle, "Auto")
    # Without the plain device the group moves.
    project.svc.remove_group_address(project.pid, second)
    project.move_group(middle, target)
    assert project.info(first).address == _ga(2, 1, 1)
    assert project.info(first).effective_security_mode == "On"


def test_the_nearest_group_decides_on_the_target(project: _Project) -> None:
    project.address(_ga(2, 0, 1))
    project.address(_ga(2, 1, 1))
    project.force(project.main(2).id, "On")
    project.force(project.middle(2, 1).id, "Off")
    ga = project.address(_ga(1, 0, 5), project.plain)
    project.move(ga, project.middle(2, 1).id)
    # Within main group 2, out of the middle group that kept it in the clear.
    project.refused(
        lambda: project.move(ga, project.middle(2, 0).id), ga, project.plain
    )
    project.refused(lambda: project.renumber(ga, _ga(2, 0, 5)), ga, project.plain)


@pytest.mark.parametrize("own", ["Auto", "Off"])
def test_the_groups_security_overrides_the_address_own(
    project: _Project, own: str
) -> None:
    project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "On")
    ga = project.address(_ga(1, 0, 5), project.plain)
    project.svc.set_group_address_security(project.pid, ga, own)
    project.refused(
        lambda: project.move(ga, project.middle(2, 0).id), ga, project.plain
    )


def test_the_address_own_on_counts_once_no_group_forces_another(
    project: _Project,
) -> None:
    ga = project.address(_ga(1, 0, 5))
    project.address(_ga(3, 0, 1))
    project.force(project.main(1).id, "Off")
    # Kept, and without effect below the group with Security Off.
    project.svc.set_group_address_security(project.pid, ga, "On")
    project.link(ga, project.plain)
    middle = project.middle(1, 0).id
    project.refused(
        lambda: project.move(ga, project.middle(3, 0).id), ga, project.plain
    )
    project.refused(lambda: project.renumber(ga, _ga(4, 0, 5)), ga, project.plain)
    project.refused(
        lambda: project.move_group(middle, project.main(3).id), ga, project.plain
    )


def test_an_address_secured_already_is_not_held_back(project: _Project) -> None:
    """A project can have a plain device on an address with Security On (an earlier version moved
    it there): it can still be renumbered and put elsewhere."""
    ga = project.address(_ga(1, 0, 5), project.plain)
    project.address(_ga(2, 0, 1))
    project.address(_ga(3, 0, 1))
    session = project.svc._state(project.pid).session  # pyright: ignore[reportPrivateUsage]
    for main in (2, 1):
        project.force(project.main(main).id, "Off")
    from xknxeditor.proj.models import GroupRange

    for main in (2, 1):
        group = session.get(GroupRange, project.main(main).id)
        assert group is not None
        group.security_mode = "On"
    session.commit()
    project.renumber(ga, _ga(1, 0, 6))
    project.move(ga, project.middle(2, 0).id)
    project.move_group(project.middle(2, 0).id, project.main(1).id)
    project.move(ga, project.middle(3, 0).id)
    assert not project.info(ga).data_secure


def test_steps_made_by_an_earlier_version_are_undone_and_redone(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "On")
    ga = project.address(_ga(1, 1, 5), project.plain)
    svc, pid = project.svc, project.pid
    steps: list[Callable[[], None]] = [
        lambda: project.move(ga, project.middle(2, 0).id),
        lambda: project.renumber(ga, _ga(2, 0, 9)),
        lambda: project.move_group(project.middle(1, 1).id, project.main(2).id),
    ]
    for step in steps:
        with monkeypatch.context() as earlier:
            earlier.setattr(svc, "_check_new_place", lambda *_a, **_k: None)
            step()
        moved = project.info(ga).address
        assert moved >> 11 == 2
        svc.undo(pid)
        assert project.info(ga).address == _ga(1, 1, 5)
        svc.redo(pid)
        assert project.info(ga).address == moved
        svc.undo(pid)


def test_a_free_style_range_and_address_go_into_a_secured_range(tmp_path: Path) -> None:
    project = _Project(tmp_path, GroupAddressStyle.FREE)
    svc, pid = project.svc, project.pid
    secured = svc.create_free_group_range(pid, 0, None, "Secured", 1000, 2999)
    inner = svc.create_free_group_range(pid, 0, secured, "Inner", 1000, 1099)
    hall = svc.create_free_group_range(pid, 0, None, "Hall", 100, 199)
    room = svc.create_free_group_range(pid, 0, hall, "Room", 100, 149)
    project.force(secured, "On")
    ga = svc.create_group_address_in(pid, room, 110, "Light")
    project.link(ga, project.plain)
    project.refused(lambda: project.move(ga, secured), ga, project.plain)
    project.refused(lambda: project.move(ga, inner), ga, project.plain)
    project.refused(lambda: project.move_group(room, secured), ga, project.plain)
    # The address is in a range of the one that moves.
    project.refused(lambda: project.move_group(hall, secured), ga, project.plain)
    # A new number leaves it in its range, whatever range spans that number.
    project.renumber(ga, 1050)
    assert not project.info(ga).data_secure
    # Out of a secured range to the top.
    project.move_group(inner, None)


def test_a_security_proxy_does_not_make_an_exception(tmp_path: Path) -> None:
    """Security On holds in every security domain, on either side of a Security Proxy: a plain
    device cannot be on such an address, wherever it is."""

    class Products(SecurityContext):
        def coupler(self, device: Device) -> tuple[bool, bool]:
            proxy = device.hardware2program_ref_id == _PROXY
            return proxy, proxy

    project = _Project(tmp_path, proxy=True)
    svc, pid = project.svc, project.pid
    svc.set_security_context(pid, Products())
    # The proxy secures its line, so the main line in the clear is another security domain.
    area = svc.topology(pid, 0).areas
    line = svc.create_line(pid, next(a.id for a in area if a.address == 2), 2, "L2")
    project.segment = next(
        ln.segments[0].id
        for a in svc.topology(pid, 0).areas
        for ln in a.lines
        if ln.id == line
    )
    beyond = project.device(7, secure=False)
    secured = project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "On")
    ga = project.address(_ga(1, 0, 5), project.secure, beyond)
    # Secured on the proxy's line, translated for the device beyond it.
    assert svc.group_address_security(pid, ga)["state"] == "mixed"
    target = project.middle(2, 0).id
    with pytest.raises(GroupAddressSecurityError):
        project.link(secured, beyond)
    project.refused(lambda: project.move(ga, target), ga, beyond)
    project.refused(lambda: project.renumber(ga, _ga(2, 0, 9)), ga, beyond)


def test_an_object_that_requires_security_stays_out_of_a_group_in_the_clear(
    project: _Project,
) -> None:
    project.address(_ga(2, 0, 1))
    project.force(project.main(2).id, "Off")
    ga = project.address(_ga(1, 1, 5), project.secure)
    middle, target = project.middle(1, 1).id, project.middle(2, 0).id

    def requires(com_object: int) -> bool:
        return com_object == project.com_object(project.secure)

    before = project.state()
    steps: list[Callable[[], None]] = [
        lambda: project.move(ga, target, requires_security=requires),
        lambda: project.renumber(ga, _ga(2, 0, 9), requires_security=requires),
        lambda: project.move_group(
            middle, project.main(2).id, requires_security=requires
        ),
    ]
    for step in steps:
        with pytest.raises(GroupAddressSecurityError) as error:
            step()
        assert error.value.mode == "Off"
        assert error.value.device_id == project.secure
        assert project.state() == before
    # Without such an object it goes there.
    project.move(ga, target, requires_security=lambda _id: False)
    assert not project.info(ga).data_secure
