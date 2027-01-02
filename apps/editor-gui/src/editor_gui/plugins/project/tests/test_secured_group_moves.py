"""Putting a group address with a device commissioned in the clear below a group with Security On is
refused with the reason of linking it there, naming the device, however it is done."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.secured_group_moves_support import _group, _shift
from editor_gui.plugins.project.ui.paste_special import PasteTarget
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.rebuild_cancel_support import (
    _project_with_device,
)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    """Group address 1/1/1 with a device commissioned in the clear, and the empty middle group
    2/0; main group 2 has Security On."""
    proj = _project_with_device(tmp_path)
    proj.set_project_password("test")
    light = proj.create_group_address("1/1/1", "Light")
    assert light is not None and proj.create_group_address("2/0/1", "Other")
    com_object = next(
        c.db_id
        for c in proj.devices[0].get_visible_com_objects()
        if c.db_id is not None
    )
    assert proj.link_com_object_to_ga(com_object, light) is not None
    assert proj.set_element_security("group_range", _group(proj, "2"), "On") is None
    yield proj
    proj.close()


def _light(proj: ProjectService) -> int:
    return next(ga.id for ga in proj.group_addresses if ga.name == "Light")


_STEPS: dict[str, Callable[[ProjectService], str | None]] = {
    "move": lambda p: p.move_group_address(_light(p), _group(p, "2/0")),
    "renumber": lambda p: p.set_element_address("group_address", _light(p), "2/0/9"),
    "cut": lambda p: p.move_pasted(
        "group_address", [_light(p)], PasteTarget("group_range", _group(p, "2/0"))
    ),
    "move group": lambda p: p.move_group_range(_group(p, "1/1"), _group(p, "2")),
    "cut group": lambda p: p.move_pasted(
        "group_range", [_group(p, "1/1")], PasteTarget("group_range", _group(p, "2"))
    ),
    "shift": lambda p: _shift(p, _light(p)),
}


@pytest.mark.parametrize("step", _STEPS)
def test_a_plain_device_keeps_the_address_out_of_a_secured_group(
    project: ProjectService, step: str
) -> None:
    device = project.devices[0]
    before = project.history()
    reason = _STEPS[step](project)
    name = f"{device.individual_address or '-'} {device.display_name}"
    assert reason == f"{name}, 1/1/1: {S.GA_SECURE_LINK_REFUSED}"
    assert project.history() == before
    assert [ga.address for ga in project.group_addresses] == ["1/1/1", "2/0/1"]


@pytest.mark.parametrize("step", _STEPS)
def test_a_secure_device_takes_its_address_there(
    project: ProjectService, step: str
) -> None:
    project.set_secure_commissioning(project.devices[0], True)
    assert _STEPS[step](project) is None
    moved = project.get_group_address(_light(project))
    assert moved is not None and moved.address.startswith("2/") and moved.data_secure
    assert project.undo()
    moved = project.get_group_address(_light(project))
    assert moved is not None and moved.address == "1/1/1"


def test_a_shift_with_one_refused_address_moves_none(project: ProjectService) -> None:
    blind = project.create_group_address("1/1/2", "Blind")
    assert blind is not None
    before = project.history()
    reason = _shift(project, _light(project), blind)
    assert reason is not None and reason.endswith(
        f", 1/1/1: {S.GA_SECURE_LINK_REFUSED}"
    )
    assert project.history() == before
    assert {ga.address for ga in project.group_addresses} == {"1/1/1", "1/1/2", "2/0/1"}


@pytest.mark.parametrize("step", _STEPS)
def test_an_object_that_requires_security_is_not_put_in_the_clear(
    project: ProjectService, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = _group(project, "2")
    assert project.set_element_security("group_range", main, "Off") is None
    monkeypatch.setattr(project, "com_object_requires_security", lambda _id: True)
    reason = _STEPS[step](project)
    assert reason is not None and reason.endswith(f", 1/1/1: {S.GA_SECURE_REQUIRED}")
    monkeypatch.setattr(project, "com_object_requires_security", lambda _id: False)
    assert _STEPS[step](project) is None


def test_other_reasons_stay_as_they_are(project: ProjectService) -> None:
    light = _light(project)
    taken = next(ga for ga in project.group_addresses if ga.address == "2/0/1")
    assert project.set_element_address("group_address", light, "2/0/1") == (
        S.TOPOLOGY_ADDRESS_IN_USE.format(address=f"2/0/1 {taken.name}".strip())
    )
    for address in ("2/9/1", "x"):
        assert project.set_element_address("group_address", light, address) == (
            S.RANGE_ALLOWED.format(field=S.GA_ADDRESS, low="0/0/1", high="31/7/255")
        )


def test_a_device_without_product_data_is_named_too(project: ProjectService) -> None:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    segment = next(
        s.id
        for area in svc.topology(pid, 0).areas
        if area.address == 1
        for line in area.lines
        if line.address == 1
        for s in line.segments
    )
    device = svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=9,
        name="Old sensor",
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[("M-1_A-1_O-1_R-1", None)],
    )
    blind = project.create_group_address("1/2/1", "Blind")
    assert blind is not None
    com_object = next(
        co.id for d in svc.devices(pid) if d.id == device for co in d.com_objects
    )
    svc.link_com_object(pid, com_object, blind)
    project._bump()  # pyright: ignore[reportPrivateUsage]
    assert [d.node_id for d in project.unloaded_devices] == [device]
    assert project.move_group_address(blind, _group(project, "2/0")) == (
        f"1.1.9 Old sensor, 1/2/1: {S.GA_SECURE_LINK_REFUSED}"
    )


def test_off_is_kept_for_later_below_a_group_that_secures(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security "Off" of an address or the main group changes nothing while the middle group
    secures them; the middle group cannot stop securing then."""
    project.set_secure_commissioning(project.devices[0], True)
    monkeypatch.setattr(project, "com_object_requires_security", lambda _id: True)
    main, middle, light = (
        _group(project, "1"),
        _group(project, "1/1"),
        _light(project),
    )
    assert project.set_element_security("group_range", middle, "On") is None
    for kind, element, above in (
        ("group_address", light, None),
        ("group_range", main, "Off"),
    ):
        assert project.set_element_security(kind, element, "Off") is None
        ga = project.get_group_address(light)
        assert ga is not None and ga.data_secure
        before = project.history()
        for mode in ("Auto", "Off"):
            reason = project.set_element_security("group_range", middle, mode)
            assert reason == S.GA_SECURE_REQUIRED, (above, mode)
        assert project.history() == before
        assert project.undo()
    assert project.set_element_security("group_range", middle, "Auto") is None
    assert project.set_element_security("group_address", light, "Off") == (
        S.GA_SECURE_REQUIRED
    )


def test_a_group_that_gives_back_an_on_names_the_device_that_cannot_take_it(
    project: ProjectService,
) -> None:
    main, device = _group(project, "1"), project.devices[0]
    assert project.set_element_security("group_range", main, "Off") is None
    light = _light(project)
    assert project.set_element_security("group_address", light, "On") is None
    before = project.history()
    name = f"{device.individual_address or '-'} {device.display_name}"
    assert project.set_element_security("group_range", main, "Auto") == (
        f"{name}, 1/1/1: {S.GA_SECURE_LINK_REFUSED}"
    )
    assert project.set_element_security("group_range", main, "On") == (
        S.GROUP_SECURE_ON_REFUSED
    )
    assert project.history() == before
