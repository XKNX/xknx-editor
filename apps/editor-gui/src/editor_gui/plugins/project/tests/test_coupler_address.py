"""The individual address a coupler gets by itself: a device whose hardware is a coupler gets
x.y.0 on the main segment of a line (x.0.0 on a main line) while that is free, however it gets
there. Everything else gets the next free number from 1."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from xknx import XKNX

import xknxeditor.download.commissioning as commissioning
from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    address_of,
    master_data,
    open_project,
    segment_of,
)
from xknxeditor.app.programming import download_device
from xknxeditor.download.errors import ManagementAckTimeout
from xknxeditor.proj.core.medium import MEDIUM_PL, MEDIUM_RF, MEDIUM_TP
from xknxeditor.proj.core.paste import PasteOptions


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = open_project(tmp_path)
    yield proj
    proj.close()


def _tp_everywhere(project: ProjectService) -> None:
    """The backbone and the main line 1.0 on TP, as TP couplers need them."""
    for area in sorted(project.get_areas(), key=lambda a: -a.area_number):
        for line in project.get_lines(area.id):
            if line.line_number == 0:
                project.set_line_medium(line.id, MEDIUM_TP)


def _new_line(project: ProjectService, number: int, medium: str = MEDIUM_TP) -> int:
    """A new line 1.``number``; its main segment."""
    area = next(a for a in project.get_areas() if a.area_number == 1)
    assert project.create_line(area.id, number, "", medium) is not None
    return segment_of(project, 1, number)


def _sub_segment(project: ProjectService) -> int:
    """A new TP segment of the line 1.1."""
    line = next(
        line
        for area in project.get_areas()
        for line in project.get_lines(area.id)
        if line.main_segment_id == segment_of(project, 1, 1)
    )
    segment = project.add_segment(line.id, medium_type=MEDIUM_TP)
    assert segment is not None
    return segment


def _plugin(project: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=project, log=log)  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


# -- adding ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "product", ["line coupler", "segment coupler", "repeater", "media coupler"]
)
def test_a_line_coupler_gets_the_coupler_address(
    project: ProjectService, product: str
) -> None:
    _tp_everywhere(project)
    segment = segment_of(project, 1, 1)
    sensor = add(project, "sensor", segment)
    assert address_of(project, sensor) == "1.1.1"
    assert address_of(project, add(project, product, segment)) == "1.1.0"
    # The address is taken now: the next free one, as before.
    assert address_of(project, add(project, "line coupler", segment)) == "1.1.2"


def test_also_below_an_ip_main_line(project: ProjectService) -> None:
    """The main line of a new project is on IP until it is changed."""
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    assert address_of(project, coupler) == "1.1.0"


def test_an_area_coupler_gets_the_address_of_the_area(project: ProjectService) -> None:
    _tp_everywhere(project)
    coupler = add(project, "line coupler", segment_of(project, 1, 0))
    assert address_of(project, coupler) == "1.0.0"


def test_only_a_router_whose_hardware_is_a_coupler_gets_it(
    project: ProjectService,
) -> None:
    segment = segment_of(project, 1, 1)
    # Same mask, but the hardware is no coupler: only an interface.
    assert address_of(project, add(project, "ip interface", segment)) == "1.1.1"
    assert address_of(project, add(project, "ip router", segment)) == "1.1.0"
    # On a line that has its coupler a router is only an interface.
    assert address_of(project, add(project, "ip router", segment)) == "1.1.2"


def test_a_taken_coupler_address_stays_with_its_device(project: ProjectService) -> None:
    segment = segment_of(project, 1, 1)
    sensor = add(project, "sensor", segment, address=0)
    assert address_of(project, add(project, "line coupler", segment)) == "1.1.1"
    assert address_of(project, sensor) == "1.1.0"


def test_couplers_in_a_sub_segment_get_the_next_free_number(
    project: ProjectService,
) -> None:
    _tp_everywhere(project)
    sub = _sub_segment(project)
    assert address_of(project, add(project, "line coupler", sub)) == "1.1.1"
    assert address_of(project, add(project, "segment coupler", sub)) == "1.1.2"


@pytest.mark.parametrize(
    ("product", "medium"),
    [("media coupler", MEDIUM_RF), ("powerline coupler", MEDIUM_PL)],
)
def test_a_coupler_of_another_medium_gets_it(
    project: ProjectService, product: str, medium: str
) -> None:
    _tp_everywhere(project)
    coupler = add(project, product, _new_line(project, 5, medium))
    assert address_of(project, coupler) == "1.5.0"


def test_a_router_on_a_tp_backbone_gets_it(project: ProjectService) -> None:
    _tp_everywhere(project)
    backbone = segment_of(project, 0, 0)
    assert address_of(project, add(project, "sensor", backbone)) == "0.0.1"
    assert address_of(project, add(project, "ip router", backbone)) == "0.0.0"


def test_an_address_that_was_chosen_stays(project: ProjectService) -> None:
    coupler = add(project, "ip router", segment_of(project, 1, 1), address=250)
    assert address_of(project, coupler) == "1.1.250"


def test_adding_is_one_undo_step(project: ProjectService) -> None:
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    project.undo()
    assert project.devices == []
    project.redo()
    assert address_of(project, coupler) == "1.1.0"


# -- moving, copying, replacing ----------------------------------------------------------------


def test_a_moved_coupler_couples_its_new_line(project: ProjectService) -> None:
    _tp_everywhere(project)
    other = _new_line(project, 2)
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    sensor = add(project, "sensor", segment_of(project, 1, 1))
    project.move_device_to_segment(sensor, other)
    assert address_of(project, sensor) == "1.2.1"
    project.move_device_to_segment(coupler, other)
    assert address_of(project, coupler) == "1.2.0"
    project.undo()
    assert address_of(project, coupler) == "1.1.0"
    # Where the number is taken, and in a sub-segment: the next free one.
    second = add(project, "line coupler", other)
    project.move_device_to_segment(coupler, other)
    assert (address_of(project, second), address_of(project, coupler)) == (
        "1.2.0",
        "1.2.2",
    )
    project.move_device_to_segment(second, _sub_segment(project))
    assert address_of(project, second) == "1.1.1"


def test_a_coupler_moved_to_the_main_segment_of_its_line(
    project: ProjectService,
) -> None:
    _tp_everywhere(project)
    main, sub = segment_of(project, 1, 1), _sub_segment(project)
    first, second, sensor = (
        add(project, product, sub)
        for product in ("line coupler", "segment coupler", "sensor")
    )
    for node_id in (sensor, first, second):
        project.move_device_to_segment(node_id, main)
    # A sensor keeps its number, and so does a coupler while the line has one at 1.1.0.
    assert address_of(project, sensor) == "1.1.3"
    assert address_of(project, first) == "1.1.0"
    assert address_of(project, second) == "1.1.2"
    # Address and segment are one undo step.
    project.undo()
    project.undo()
    assert address_of(project, first) == "1.1.1"
    assert project.device_segments()[first] == sub


def test_a_parked_coupler_stays_parked_within_its_line(
    project: ProjectService,
) -> None:
    _tp_everywhere(project)
    coupler = add(project, "line coupler", _sub_segment(project))
    project.park_device(coupler)
    project.move_device_to_segment(coupler, segment_of(project, 1, 1))
    assert address_of(project, coupler) == ""


def test_a_coupler_dropped_on_a_line(project: ProjectService) -> None:
    _tp_everywhere(project)
    _new_line(project, 2)
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    sensor = add(project, "sensor", segment_of(project, 1, 1))
    drop = _plugin(project)._on_move_device  # pyright: ignore[reportPrivateUsage]
    for node_id in (sensor, coupler):
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        drop(device, 1, 2)
    assert address_of(project, sensor) == "1.2.1"
    assert address_of(project, coupler) == "1.2.0"


def test_a_segment_coupler_dropped_on_its_own_line(project: ProjectService) -> None:
    """It stays in its segment then, so it does not become the coupler of the line."""
    _tp_everywhere(project)
    coupler = add(project, "segment coupler", _sub_segment(project))
    device = project.find_device_by_node_id(coupler)
    assert device is not None
    _plugin(project)._on_move_device(device, 1, 1)  # pyright: ignore[reportPrivateUsage]
    assert address_of(project, coupler) == "1.1.2"


def test_a_cut_coupler_pasted_on_a_line(project: ProjectService) -> None:
    _tp_everywhere(project)
    other = _new_line(project, 2)
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    target = PasteTarget("segment", other)
    assert project.move_pasted("device", [coupler], target) is None
    assert address_of(project, coupler) == "1.2.0"


def _paste(project: ProjectService, node_id: int, segment: int) -> str:
    """Copy and paste a device on a segment; the address of the copy."""
    (copy,) = project.paste(
        "device", [node_id], PasteTarget("segment", segment), PasteOptions()
    )
    return address_of(project, copy)


def test_a_pasted_coupler_couples_its_line(project: ProjectService) -> None:
    _tp_everywhere(project)
    main, other = segment_of(project, 1, 1), _new_line(project, 2)
    coupler = add(project, "line coupler", main)
    assert _paste(project, coupler, other) == "1.2.0"
    assert _paste(project, coupler, other) == "1.2.1"
    assert _paste(project, coupler, main) == "1.1.1"
    # Also one that did not have the coupler address itself.
    second = add(project, "line coupler", main, address=7)
    assert _paste(project, second, _new_line(project, 3)) == "1.3.0"
    # Where the number is taken a copy keeps its own, as every device does.
    assert _paste(project, second, other) == "1.2.7"


def test_a_pasted_device_takes_no_coupler_address(project: ProjectService) -> None:
    _tp_everywhere(project)
    area = add(project, "line coupler", segment_of(project, 1, 0))
    assert address_of(project, area) == "1.0.0"
    # In a sub-segment it repeats the line.
    assert _paste(project, area, _sub_segment(project)) == "1.1.1"
    # A device that is no coupler does not take a 0 along.
    source = add(project, "sensor", _new_line(project, 2), address=0)
    assert _paste(project, source, segment_of(project, 1, 1)) == "1.1.2"


def test_a_pasted_coupler_the_catalog_lacks_keeps_its_number(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An imported project can name a hardware program the catalog has under another id."""
    _tp_everywhere(project)
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    sensor = add(project, "sensor", _new_line(project, 2), address=0)
    monkeypatch.setattr(project._catalog, "program_media", lambda _p: None)
    monkeypatch.setattr(project._catalog, "program_roles", lambda _ids: {})
    line, sub = _new_line(project, 3), _sub_segment(project)
    assert _paste(project, coupler, sub) == "1.1.1"
    assert _paste(project, sensor, line) == "1.3.1"
    assert _paste(project, coupler, line) == "1.3.0"


def test_a_pasted_room_has_its_coupler(project: ProjectService) -> None:
    segment = _new_line(project, 2)
    line = next(
        line
        for area in project.get_areas()
        for line in project.get_lines(area.id)
        if line.main_segment_id == segment
    )
    house = project.create_space(None, "Building", "House")
    room = project.create_space(house, "Room", "Technics")
    target = project.create_space(None, "Building", "Annex")
    assert room is not None and target is not None
    project.set_space_default_line(target, line.id)
    first = segment_of(project, 1, 1)
    for node_id in (add(project, "sensor", first), add(project, "ip router", first, 0)):
        assert project.set_device_space(node_id, room) is None
    before = {d.node_id for d in project.devices}
    project.paste("space", [room], PasteTarget("space", target), PasteOptions())
    assert {
        d.display_name: d.individual_address
        for d in project.devices
        if d.node_id not in before
    } == {"ip router": "1.2.0", "sensor": "1.2.1"}


def test_a_duplicate_gets_the_next_free_number(project: ProjectService) -> None:
    coupler = add(project, "line coupler", segment_of(project, 1, 1))
    (copy,) = project.clone_device(coupler)
    assert address_of(project, copy) == "1.1.1"
    # A line without a coupler gets it as its coupler.
    project.remove_device(coupler)
    first, second = project.clone_device(copy, 2)
    assert (address_of(project, first), address_of(project, second)) == (
        "1.1.0",
        "1.1.2",
    )


@pytest.mark.parametrize("address", [0, 7])
def test_a_replacement_takes_the_address_over(
    project: ProjectService, address: int
) -> None:
    _tp_everywhere(project)
    template = add(project, "segment coupler", _new_line(project, 2))
    target = add(project, "line coupler", segment_of(project, 1, 1), address)
    _plugin(project).tools_replace_device(target, template)
    (replacement,) = [d for d in project.devices if d.node_id not in (target, template)]
    assert replacement.individual_address == f"1.1.{address}"


def test_an_extended_copy_leaves_the_coupler_its_address(
    project: ProjectService,
) -> None:
    _tp_everywhere(project)
    segment = segment_of(project, 1, 1)
    coupler = add(project, "line coupler", segment)
    sensor = add(project, "sensor", segment)
    copied, errors = _plugin(project).tools_extended_copy(
        [coupler, sensor], ExtendedCopyOptions()
    )
    assert (copied, errors) == (2, [])
    assert sorted(d.individual_address for d in project.devices) == [
        "1.1.0",
        "1.1.1",
        "1.1.2",
        "1.1.3",
    ]


def test_an_extended_copy_into_a_segment_is_no_line_coupler(
    project: ProjectService,
) -> None:
    _tp_everywhere(project)
    coupler = add(project, "line coupler", _new_line(project, 2))
    copy = _plugin(project).tools_extended_copy
    for target, expected in (
        (_new_line(project, 3), "1.3.0"),
        (_sub_segment(project), "1.1.1"),
        (segment_of(project, 0, 0), "0.0.0"),
    ):
        before = {d.node_id for d in project.devices}
        assert copy([coupler], ExtendedCopyOptions(target_id=target)) == (1, [])
        (made,) = [d for d in project.devices if d.node_id not in before]
        assert made.individual_address == expected


# -- the download ------------------------------------------------------------------------------


class _Connected(Exception):
    """The load procedure passed its checks and connects to the device."""


class _NewDevice:
    """Connections to a device that answers at the addresses ``written`` to it."""

    def __init__(self) -> None:
        self.written: list[str] = []

    async def open(self) -> None:
        if not self.written:
            raise ManagementAckTimeout("no answer")
        raise _Connected

    async def close(self) -> None:
        return None

    async def program(self, _xknx: XKNX, address: Any, **_kwargs: Any) -> None:
        self.written.append(str(address))


@pytest.mark.parametrize("product", ["line coupler", "ip router", "segment coupler"])
async def test_a_new_coupler_is_downloaded_with_its_filter_table(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, product: str
) -> None:
    """A coupler no device answers for yet: it gets its address, then its load procedure. That
    stopped here without a filter table."""
    if product != "ip router":
        _tp_everywhere(project)
    device = project.find_device_by_node_id(
        add(project, product, segment_of(project, 1, 1))
    )
    assert device is not None
    download = importlib.import_module("xknxeditor.download.download")
    new = _NewDevice()
    monkeypatch.setattr(commissioning, "program_individual_address", new.program)
    monkeypatch.setattr(download, "_connection_manager", lambda *_args: new)
    with pytest.raises(_Connected):
        await download_device(
            XKNX(),
            device,
            group_communication=project.group_communication_for(device),
            master=master_data(),
        )
    assert new.written == ["1.1.0"]
