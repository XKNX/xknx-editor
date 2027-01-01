"""Setting the Security of a group address or a group is refused only for what it changes: the
mode that counts for a group address before and after, not the one that is stored."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from packages.proj.tests.test_secured_group_moves import _ga, _Project
from xknxeditor.proj import GroupAddressSecurityError
from xknxeditor.proj.models import Device

_ONE = "M-1_A-1_BI-1"


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


@pytest.fixture
def forced(project: _Project) -> tuple[_Project, int]:
    """1/1/1 with a securely commissioned device, secured by the middle group 1/1."""
    ga = project.address(_ga(1, 1, 1), project.secure)
    project.force(project.middle(1, 1).id, "On")
    return project, ga


def _requires(project: _Project, *devices: int) -> Callable[[int], bool]:
    """Only the group objects of ``devices`` require security."""
    required = {project.com_object(device) for device in devices}
    return lambda com_object: com_object in required


def _set(project: _Project, ga: int, mode: str, *devices: int) -> None:
    project.svc.set_group_address_security(
        project.pid, ga, mode, requires_security=_requires(project, *devices)
    )


def _force(project: _Project, group: int, mode: str, *devices: int) -> None:
    project.svc.set_group_range_security(
        project.pid, group, mode, requires_security=_requires(project, *devices)
    )


def _off_reason(
    project: _Project, step: Callable[[], None], ga: int, device: int
) -> None:
    """``step`` is refused as it would put the device's group object in the clear."""
    before = project.state()
    with pytest.raises(GroupAddressSecurityError, match="requires secure") as error:
        step()
    found = error.value
    assert (found.mode, found.group_address_id, found.device_id) == ("Off", ga, device)
    assert project.state() == before


def _make_plain(project: _Project, device: int) -> None:
    """The device lost its Tool Key and kept its links, as an imported project can have it."""
    session = project.svc._state(project.pid).session  # pyright: ignore[reportPrivateUsage]
    session.get_one(Device, device).extra_subtrees = {}
    session.commit()


def test_a_stored_off_is_accepted_below_a_group_that_secures(
    forced: tuple[_Project, int],
) -> None:
    project, ga = forced
    _set(project, ga, "Off", project.secure)
    _force(project, project.main(1).id, "Off", project.secure)
    info = project.info(ga)
    assert (info.security_mode, info.effective_security_mode) == ("Off", "On")
    assert info.data_secure
    assert project.main(1).security_mode == "Off"
    assert project.svc.undo(project.pid) and project.svc.undo(project.pid)
    assert project.info(ga).security_mode is None
    assert project.main(1).security_mode is None


@pytest.mark.parametrize("mode", ["Auto", "Off"])
@pytest.mark.parametrize("stored", ["address", "main group"])
def test_the_group_that_secures_stays_while_an_off_is_stored(
    forced: tuple[_Project, int], stored: str, mode: str
) -> None:
    project, ga = forced
    if stored == "address":
        _set(project, ga, "Off", project.secure)
    else:
        _force(project, project.main(1).id, "Off", project.secure)
    middle = project.middle(1, 1).id
    _off_reason(
        project,
        lambda: _force(project, middle, mode, project.secure),
        ga,
        project.secure,
    )
    # Without an object that requires security it may.
    _force(project, middle, mode)
    assert not project.info(ga).data_secure


def test_without_a_group_that_secures_off_is_refused(project: _Project) -> None:
    ga = project.address(_ga(1, 1, 1), project.secure)
    secure = project.secure
    _off_reason(project, lambda: _set(project, ga, "Off", secure), ga, secure)
    for group in (project.main(1).id, project.middle(1, 1).id):
        _off_reason(
            project, lambda g=group: _force(project, g, "Off", secure), ga, secure
        )


def test_a_stored_on_secures_before_the_group_does_not(
    forced: tuple[_Project, int],
) -> None:
    """The way out: the address's own mode set back, the group may stop securing it."""
    project, ga = forced
    _set(project, ga, "Off", project.secure)
    _set(project, ga, "Auto", project.secure)
    _force(project, project.middle(1, 1).id, "Auto", project.secure)
    assert project.info(ga).data_secure


def test_one_address_below_the_group_in_the_clear_refuses_it(project: _Project) -> None:
    """Main group 1 to Off: 1/1 secures its address, 1/2 does not."""
    secured = project.address(_ga(1, 1, 1), project.secure)
    other = project.address(_ga(1, 2, 1), project.secure)
    project.force(project.middle(1, 1).id, "On")
    main = project.main(1).id
    _off_reason(
        project,
        lambda: _force(project, main, "Off", project.secure),
        other,
        project.secure,
    )
    project.svc.remove_group_address(project.pid, other)
    _force(project, main, "Off", project.secure)
    assert project.info(secured).data_secure


def test_a_group_gives_back_an_on_a_plain_device_cannot_take(project: _Project) -> None:
    ga = project.address(_ga(1, 1, 1), project.plain)
    main = project.main(1).id
    project.force(main, "Off")
    _set(project, ga, "On")  # kept for later
    project.refused(lambda: _force(project, main, "Auto"), ga, project.plain)
    with pytest.raises(GroupAddressSecurityError) as error:
        _force(project, main, "On")
    assert (error.value.mode, error.value.by_group) == ("On", True)
    _set(project, ga, "Auto")
    _force(project, main, "Auto")
    assert not project.info(ga).data_secure


def test_what_is_secured_already_does_not_refuse_the_group_above(
    forced: tuple[_Project, int],
) -> None:
    """An imported plain device on a secured address: nothing changes for it."""
    project, ga = forced
    _make_plain(project, project.secure)
    _force(project, project.main(1).id, "On")
    _set(project, ga, "On")
    assert project.info(ga).effective_security_mode == "On"


@pytest.mark.parametrize("by_group", [False, True])
def test_automatic_does_not_put_a_required_object_in_the_clear(
    project: _Project, by_group: bool
) -> None:
    """Automatic secures an address only while every linked device can take it."""
    other = project.device(7, secure=True)
    ga = project.address(_ga(1, 1, 1), project.secure, other)
    middle = project.middle(1, 1).id
    if by_group:
        project.force(middle, "On")
    else:
        _set(project, ga, "On")

    def release(*devices: int) -> None:
        if by_group:
            _force(project, middle, "Auto", *devices)
        else:
            _set(project, ga, "Auto", *devices)

    release(project.secure)
    assert project.info(ga).data_secure
    project.svc.undo(project.pid)
    _make_plain(project, other)
    _off_reason(project, lambda: release(project.secure), ga, project.secure)
    release()
    assert not project.info(ga).data_secure


def test_automatic_stays_possible_for_a_device_without_an_address(
    project: _Project,
) -> None:
    ga = project.address(_ga(1, 1, 1), project.secure)
    _set(project, ga, "On")
    session = project.svc._state(project.pid).session  # pyright: ignore[reportPrivateUsage]
    session.get_one(Device, project.secure).address = None
    session.commit()
    _set(project, ga, "Auto", project.secure)
    assert project.info(ga).security_mode == "Auto"
    _set(project, ga, "On")
    other = project.device(7, secure=True)
    project.link(ga, other)
    _make_plain(project, other)
    _off_reason(
        project, lambda: _set(project, ga, "Auto", project.secure), ga, project.secure
    )


def test_an_unsecured_tunnel_counts_only_for_an_address_that_gets_secured(
    project: _Project,
) -> None:
    svc, pid = project.svc, project.pid
    ga = project.address(_ga(1, 1, 1))
    svc.change_bus_interface_group_addresses(pid, project.plain, _ONE, add=[ga])
    main, middle = project.main(1).id, project.middle(1, 1).id
    project.force(middle, "Off")
    # Below the group both are only kept for later.
    _set(project, ga, "On")
    _force(project, main, "On")
    before = project.state()
    for mode in ("Auto", "On"):
        with pytest.raises(GroupAddressSecurityError) as error:
            _force(project, middle, mode)
        assert error.value.bus_interface and error.value.by_group
        assert error.value.group_address_id == ga
    assert project.state() == before


def test_unknown_elements_and_modes_stay_refused(project: _Project) -> None:
    for step in (_set, _force):
        with pytest.raises(KeyError):
            step(project, 999, "Off")
        with pytest.raises(ValueError, match="Unknown"):
            step(project, 999, "Maybe")
