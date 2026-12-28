"""Undo and redo of steps after rows were stored past the history: what a calculation of a device
stores (``store_calculated_parameters``) must not get the id of a row that a step brings back."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.core.event_store import _highest_number

_APP = "M-1_A-1"
_TABLES = ("parameters", "module_instances", "com_objects", "device_binary_data")


def _param(number: int) -> str:
    return f"{_APP}_P-{number}_R-{number}"


def _object(number: int) -> str:
    return f"{_APP}_O-{number}_R-{number}"


class _Project:
    """Two devices alike. The steps change the second one, whose rows have the highest ids; the
    calculation adds rows to the first. No group address: its numbers would count as ids the
    history remembers, and leave a gap that hides a mistake."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC")
        self.calculated, self.device = self.add_device(1), self.add_device(2)
        for device in (self.calculated, self.device):
            self.append(ev.UpsertDeviceBinaryData(device, "Data", b"1"))

    def add_device(self, address: int) -> int:
        line = self.svc.topology(self.pid, 0).areas[0].lines[0]
        return self.svc.add_device(
            self.pid,
            line.segments[0].id,
            "M-1_H-1_P-1",
            address=address,
            hardware2program_ref_id="M-1_H-1_HP-1",
            application_program_ref_id=_APP,
            parameters=[(_param(1), "1"), (_param(2), "1")],
            com_objects=[(_object(1), None), (_object(2), None)],
            module_instances=[("MD-1_M-1", "MD-1"), ("MD-1_M-2", "MD-1")],
        )

    def append(self, event: ev.Event) -> None:
        self.svc._state(self.pid).store.append(event)

    def undo(self) -> None:
        assert self.svc.undo(self.pid)

    def redo(self) -> None:
        assert self.svc.redo(self.pid)

    def reopen(self) -> None:
        self.svc.close(self.pid)
        self.svc = ProjectService()
        self.pid = self.svc.open(self.path)

    def calculate(self, device: int | None = None, objects: int = 9) -> None:
        """Store what a calculation left: a new parameter, module instance, group object and
        binary data entry."""
        stored = self.svc.store_calculated_parameters(
            self.pid,
            device or self.calculated,
            [(_param(9), None, "7")],
            com_object_target=[(_object(n), None) for n in (1, 2, objects)],
            app_program_id=_APP,
            module_instances=[("MD-1_M-9", "MD-1")],
            binary_data={"Calculated": b"7"},
        )
        assert stored == [_param(9)]

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """All rows of the project that a calculation can add."""
        session = self.svc._state(self.pid).session
        session.flush()
        return {
            table: [
                # An empty JSON column of a restored row is ``null`` instead of NULL, which reads
                # the same.
                {k: None if v == "null" else v for k, v in row.items()}
                for row in session.execute(
                    text(f"SELECT * FROM {table} ORDER BY id")
                ).mappings()
            ]
            for table in _TABLES
        }

    def rows_of(self, device: int) -> dict[str, list[dict[str, Any]]]:
        rows = self.rows()
        return {
            table: [row for row in rows[table] if row["device_id"] == device]
            for table in _TABLES
        }


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


type _Step = Callable[[_Project], object]


def _objects(*numbers: int) -> _Step:
    target: list[list[str | None]] = [[_object(n), None] for n in numbers]
    return lambda p: p.append(ev.SyncDeviceComObjects(p.device, target, _APP))


def _update(p: _Project) -> None:
    p.svc.update_device_application(
        p.pid,
        p.device,
        product_ref_id="M-1_H-2_P-1",
        hardware2program_ref_id="M-1_H-2_HP-2",
        old_app_id=_APP,
        new_app_id="M-1_A-2",
        valid_ref_ids=["M-1_A-2_O-1_R-1"],
    )


def _change(p: _Project) -> None:
    p.svc.change_device_application(
        p.pid,
        p.device,
        hardware2program_ref_id="M-1_H-2_HP-3",
        new_app_id="M-1_A-3",
        com_objects=[("M-1_A-3_O-1_R-1", None)],
    )


_ADDING: dict[str, _Step] = {
    "parameter": lambda p: p.append(ev.SetParameter(p.device, _param(3), "1")),
    "device": lambda p: p.add_device(3),
    "module instance": lambda p: p.append(
        ev.SyncDeviceModuleInstances(p.device, [["MD-1_M-3", "MD-1"]])
    ),
    "group object": _objects(1, 2, 3),
    "binary data": lambda p: p.append(
        ev.UpsertDeviceBinaryData(p.device, "More", b"1")
    ),
}
_REMOVING: dict[str, _Step] = {
    "device": lambda p: p.svc.remove_device(p.pid, p.device),
    "module instance": lambda p: p.append(
        ev.SyncDeviceModuleInstances(p.device, [], ["MD-1_M-2"])
    ),
    "group object": _objects(1),
    "binary data": lambda p: p.append(ev.RemoveDeviceBinaryData(p.device, "Data")),
    "application updated": _update,
    "application changed": _change,
}


@pytest.mark.parametrize("reopened", [False, True], ids=["", "reopened"])
@pytest.mark.parametrize("step", _ADDING.values(), ids=_ADDING.keys())
def test_added_rows_are_redone_after_a_calculation(
    project: _Project, step: _Step, reopened: bool
) -> None:
    before = project.rows()
    step(project)
    after = project.rows()
    project.undo()
    if reopened:
        project.reopen()
    project.calculate()
    calculated = project.rows_of(project.calculated)
    for _ in range(2):
        project.redo()
        _assert_rows(project, after, calculated)
        project.undo()
        _assert_rows(project, before, calculated)


@pytest.mark.parametrize("reopened", [False, True], ids=["", "reopened"])
@pytest.mark.parametrize("step", _REMOVING.values(), ids=_REMOVING.keys())
def test_removed_rows_are_brought_back_after_a_calculation(
    project: _Project, step: _Step, reopened: bool
) -> None:
    before = project.rows()
    step(project)
    after = project.rows()
    if reopened:
        project.reopen()
    project.calculate()
    calculated = project.rows_of(project.calculated)
    for _ in range(2):
        project.undo()
        _assert_rows(project, before, calculated)
        project.redo()
        _assert_rows(project, after, calculated)


def _assert_rows(
    project: _Project,
    expected: dict[str, list[dict[str, Any]]],
    calculated: dict[str, list[dict[str, Any]]],
) -> None:
    """The project has the ``expected`` rows, and those the calculation left."""
    rows = project.rows()
    assert project.rows_of(project.calculated) == calculated
    added = {
        table: {row["id"] for row in calculated[table]}
        - {row["id"] for row in expected[table]}
        for table in _TABLES
    }
    assert all(len(ids) == 1 for ids in added.values())
    for table, ids in added.items():
        rows[table] = [row for row in rows[table] if row["id"] not in ids]
    assert rows == expected


def test_a_step_does_not_take_the_id_of_a_row_a_calculation_removed(
    project: _Project,
) -> None:
    # The calculation hides the group object of the first step, whose id the history knows.
    _objects(1, 2, 3)(project)
    project.calculate(project.device, objects=2)
    project.add_device(3)
    after = project.rows()
    project.undo()
    project.undo()
    project.redo()
    project.redo()
    shown = [row["ref_id"] for row in project.rows_of(project.device)["com_objects"]]
    assert shown == [_object(1), _object(2), _object(3)]
    rows = project.rows()["com_objects"]
    assert [row for row in rows if row["ref_id"] != _object(3)] == after["com_objects"]


def test_a_redo_does_not_take_the_id_of_a_later_step(project: _Project) -> None:
    _objects(1, 2, 3)(project)
    project.add_device(3)
    after = project.rows()
    project.undo()
    project.undo()
    # The redo then has to add a second group object, for which it knows no id.
    project.svc.store_calculated_parameters(
        project.pid,
        project.device,
        [(_param(9), None, "7")],
        com_object_target=[(_object(1), None)],
        app_program_id=_APP,
    )
    project.redo()
    project.redo()
    last = max(row["device_id"] for row in after["com_objects"])
    assert project.rows_of(last)["com_objects"] == [
        row for row in after["com_objects"] if row["device_id"] == last
    ]
    shown = [row["ref_id"] for row in project.rows_of(project.device)["com_objects"]]
    assert sorted(shown) == [_object(1), _object(2), _object(3)]


def test_a_removal_is_undone_after_a_download_wrote_binary_data(
    project: _Project,
) -> None:
    # What a download wrote stays when it is undone.
    project.append(ev.RemoveDeviceBinaryData(project.device, "Data"))
    project.append(
        ev.UpsertDeviceBinaryData(project.device, "Loaded", b"2", download=True)
    )
    project.undo()
    project.undo()
    names = [
        row["name"] for row in project.rows_of(project.device)["device_binary_data"]
    ]
    assert sorted(names) == ["Data", "Loaded"]


def test_an_application_change_is_undone_after_a_calculation_in_a_reopened_project(
    project: _Project,
) -> None:
    # The first step after opening removes rows that no step before remembers by then.
    before = project.rows()
    project.reopen()
    _change(project)
    project.calculate()
    calculated = project.rows_of(project.calculated)
    project.undo()
    _assert_rows(project, before, calculated)


def test_an_update_undone_leaves_the_group_objects_of_other_devices(
    project: _Project,
) -> None:
    # The update remembers the group object it gave a new ref, which a calculation then removes.
    _update(project)
    project.svc.store_calculated_parameters(
        project.pid,
        project.device,
        [("M-1_A-2_P-9_R-9", None, "7")],
        com_object_target=[],
        app_program_id="M-1_A-2",
    )
    project.reopen()
    project.calculate()
    calculated = project.rows_of(project.calculated)
    project.undo()
    assert project.rows_of(project.calculated) == calculated


def test_calculated_binary_data_is_brought_back(project: _Project) -> None:
    # No step before its removal remembers the row.
    project.calculate(project.device)
    project.reopen()
    before = project.rows_of(project.device)["device_binary_data"]
    _ADDING["parameter"](project)
    project.append(ev.RemoveDeviceBinaryData(project.device, "Calculated"))
    project.svc.store_calculated_parameters(
        project.pid,
        project.calculated,
        [(_param(9), None, "7")],
        binary_data={"Calculated": b"7"},
    )
    project.undo()
    assert project.rows_of(project.device)["device_binary_data"] == before


def test_a_trial_leaves_the_ids_of_the_undone_steps_known(project: _Project) -> None:
    # The first step after opening is a trial, which drops the undone steps and brings them back.
    _ADDING["parameter"](project)
    project.append(ev.SetParameter(project.device, _param(4), "1"))
    after = project.rows()
    project.undo()
    project.undo()
    project.reopen()
    with project.svc._state(project.pid).store.trial():
        project.append(ev.SetParameter(project.device, _param(5), "1"))
    project.calculate()
    calculated = project.rows_of(project.calculated)
    project.redo()
    project.redo()
    _assert_rows(project, after, calculated)


def test_rows_another_program_added_are_brought_back(project: _Project) -> None:
    _ADDING["parameter"](project)
    other = ProjectService()
    pid = other.open(project.path)
    # No step, so this program can go on.
    other.store_calculated_parameters(pid, project.device, [(_param(8), None, "7")])
    other.close(pid)
    before = project.rows_of(project.device)
    project.svc.remove_device(project.pid, project.device)
    project.calculate()
    project.undo()
    assert project.rows_of(project.device) == before


def test_the_highest_number_of_a_step() -> None:
    step = {
        "events": [
            {"type": "SetParameter", "data": {"parameter_id": 5, "value": "99"}},
            {"type": "RemoveDevice", "data": {"rows": [{"id": 7, "loaded": True}]}},
        ]
    }
    assert _highest_number(step) == 7
    assert _highest_number({"added_ids": [3, 9]}) == 9
    assert _highest_number({"links": [[11, 2, True]], "none": None}) == 11
    # As UpdateDeviceApplication and ImportGroupAddresses keep them.
    assert _highest_number({"renamed": [["O", "12", "O-1", "O-2"]]}) == 12
    assert _highest_number({"renamed": [[4, "Light"]]}) == 0
    assert _highest_number({"domain_address": 2**47, "segment_id": 1}) == 1
    assert _highest_number({}) == 0


@pytest.mark.parametrize("reopened", [False, True])
def test_a_new_room_or_function_gets_no_id_of_a_removed_one(
    tmp_path: Path, reopened: bool
) -> None:
    """Home Assistant remembers them by their ids, past the project."""
    project = _Project(tmp_path / "rooms.xknx")
    svc, pid = project.svc, project.pid
    building = svc.create_space(pid, 0, "Building", "House")
    floor = svc.create_space(pid, 0, "Floor", "Up", parent_id=building)
    room = svc.create_space(pid, 0, "Room", "Bath", parent_id=floor)
    lamp = svc.create_function(pid, building, "FT-1", "Lamp")
    svc.remove_function(pid, lamp)
    # With the room on it.
    svc.remove_space(pid, floor)
    if reopened:
        project.reopen()
        svc, pid = project.svc, project.pid
    new = svc.create_space(pid, 0, "Room", "Kitchen", parent_id=building)
    assert new not in (building, floor, room)
    assert svc.create_function(pid, building, "FT-1", "Spot") != lamp
    for _ in range(4):
        project.undo()
    names = {
        table: dict(
            svc._state(pid).session.execute(text(f"SELECT id, name FROM {table}")).all()  # pyright: ignore[reportArgumentType, reportCallIssue]
        )
        for table in ("spaces", "functions")
    }
    assert {names["spaces"][i] for i in (floor, room)} == {"Up", "Bath"}
    assert names["functions"] == {lamp: "Lamp"}
    for _ in range(4):
        project.redo()
    rooms = svc._state(pid).session.scalars(text("SELECT id FROM spaces"))
    assert new in set(rooms)
    svc.close(pid)


def _remove_one(svc: ProjectService, pid: str, address: int) -> None:
    svc.remove_group_address(pid, address)


def _remove_main_group(svc: ProjectService, pid: str, address: int) -> None:
    ranges = svc._state(pid).session.scalars(
        text("SELECT id FROM group_ranges WHERE parent_id IS NULL ORDER BY range_start")
    )
    svc.remove_group_range(pid, list(ranges)[-1])


@pytest.mark.parametrize("remove", [_remove_one, _remove_main_group])
def test_a_new_group_address_gets_no_id_of_a_removed_one(
    tmp_path: Path, remove: Callable[[ProjectService, str, int], None]
) -> None:
    """The clipboards of the editor remember group addresses by their ids."""
    project = _Project(tmp_path / "groups.xknx")
    svc, pid = project.svc, project.pid

    def names() -> dict[int, str]:
        return {ga.id: ga.name for ga in svc.group_addresses(pid)}

    svc.create_group_address(pid, 0, 0x0801, "Light")
    svc.create_group_address(pid, 0, 0x2801, "Garage door")
    before = names()
    garage = next(i for i, name in before.items() if name == "Garage door")
    remove(svc, pid, garage)
    assert garage not in names()
    svc.create_group_address(pid, 0, 0x3001, "Front door bell")
    svc.create_group_address(pid, 0, 0x3002, "Back door bell")
    after = names()
    assert garage not in after and len(after) == 3
    for _ in range(3):
        project.undo()
    assert names() == before
    for _ in range(3):
        project.redo()
    assert names() == after
    # Undoing the creation of one removes it too.
    project.undo()
    svc.create_group_address(pid, 0, 0x3003, "Side door bell")
    assert not {i for i in names() if i not in before} & (after.keys() - names().keys())
    assert names().keys() - after.keys()
    svc.close(pid)
