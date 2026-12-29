"""``assign_devices_to_space``: devices in no building part go into one, all in one undo step."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


def _devices(project: ProjectService, count: int) -> list[int]:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    segment = next(
        segment.id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        for segment in line.segments
        if (area.address, line.address) == (1, 1)
    )
    made = [
        svc.add_device(pid, segment, "M-1_H-1_P-1", address=n, name=f"D{n}")
        for n in range(1, count + 1)
    ]
    project._bump()  # pyright: ignore[reportPrivateUsage]
    return made


def _room(project: ProjectService) -> int:
    room = project.create_space(project.get_space_tree()[0].id, "Room", "Kitchen")
    assert room is not None
    return room


def _in(project: ProjectService, room: int) -> list[int]:
    space = project.find_space(room)
    assert space is not None
    return [device.id for device in space.devices]


def _steps(project: ProjectService) -> int:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    return svc.cursor(pid)


def test_one_undo_takes_all_out_again(project: ProjectService) -> None:
    room, devices = _room(project), _devices(project, 3)
    # Named twice, it still counts once.
    assert project.assign_devices_to_space([*devices, devices[0]], room) is None
    assert _in(project, room) == devices
    assert project.undo()
    assert _in(project, room) == []
    assert len(project.get_unassigned_devices()) == 3


def test_what_is_no_longer_free_is_left_out_and_told(project: ProjectService) -> None:
    room, devices = _room(project), _devices(project, 3)
    hall = project.create_space(project.get_space_tree()[0].id, "Room", "Hall")
    assert hall is not None
    project.set_device_space(devices[0], hall)
    project.remove_device(devices[1])
    told = project.assign_devices_to_space(devices, room)
    assert told == S.SPACES_ASSIGN_LEFT_OUT(2).format(count=2)
    assert (_in(project, room), _in(project, hall)) == ([devices[2]], [devices[0]])
    # Nothing is left to do: told, and no step in the history.
    before = _steps(project)
    told = project.assign_devices_to_space(devices[:1], room)
    assert told == S.SPACES_ASSIGN_LEFT_OUT(1).format(count=1)
    assert _steps(project) == before


def test_a_place_that_takes_no_devices_changes_nothing(project: ProjectService) -> None:
    room, devices = _room(project), _devices(project, 2)
    building = project.get_space_tree()[0].id
    before = _steps(project)
    refused = project.assign_devices_to_space(devices, building)
    assert refused and refused == project.set_device_space(devices[0], building)
    project.remove_space(room)
    assert project.assign_devices_to_space(devices, room) == S.ELEMENT_DELETED
    assert project.assign_devices_to_space([], room) is None
    assert len(project.get_unassigned_devices()) == 2
    assert project.undo()  # the room alone, nothing else was done
    assert _steps(project) == before


def test_with_no_project_open_nothing_happens(tmp_path: Path) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    assert project.assign_devices_to_space([1], 1) is None
