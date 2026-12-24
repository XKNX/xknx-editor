"""Undo and redo of a step that changes the group objects, module instances or parameters of a
device more than once. The events of a step share one transaction, so each has to see the rows as
the event before it left them. Also the redo of a step whose row ids others have taken since."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev

_APP = "M-1_A-1"
_TABLES = (
    "devices",
    "parameters",
    "com_objects",
    "com_object_links",
    "module_instances",
)


class _Project:
    """A device with two linked group objects, a parameter and a module instance."""

    def __init__(self, path: Path) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC")
        self.store = self.svc._state(self.pid).store
        self.session = self.svc._state(self.pid).session
        # The session holds its rows only weakly. Held here, so that what a row has loaded stays
        # until it is expired, whenever the garbage collector runs.
        self.held: list[Any] = []
        for name in ("loaded_as_persistent", "pending_to_persistent"):
            event.listen(self.session, name, lambda _s, row: self.held.append(row))
        line = self.svc.topology(self.pid, 0).areas[0].lines[0]
        self.device = self.svc.add_device(
            self.pid,
            line.segments[0].id,
            "M-1_H-1_P-1",
            address=1,
            hardware2program_ref_id="M-1_H-1_HP-1",
            application_program_ref_id=_APP,
            parameters=[(f"{_APP}_P-1_R-1", "1")],
            com_objects=[(f"{_APP}_O-1_R-1", None), (f"{_APP}_O-2_R-2", None)],
            module_instances=[("MD-1_M-1", "MD-1")],
        )
        self.gas = [
            self.svc.create_group_address(self.pid, 0, raw, f"GA {raw}")
            for raw in (0x0801, 0x0802, 0x0803)
        ]
        for com_object, ga in zip(self.objects(), self.gas, strict=False):
            self.svc.link_com_object(self.pid, com_object, ga, sending=True)

    def objects(self) -> list[int]:
        return [co.id for co in self.svc.devices(self.pid)[0].com_objects]

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """The stored rows. An empty JSON column of a restored row is ``null`` instead of NULL,
        which reads the same."""
        self.session.flush()
        rows = {
            table: [
                {k: None if v == "null" else v for k, v in row.items()}
                for row in self.session.execute(
                    text(f"SELECT * FROM {table} ORDER BY id")
                ).mappings()
            ]
            for table in _TABLES
        }
        for device in rows["devices"]:
            del device["last_modified"]
        # A device that is read has the same ones.
        for table in ("parameters", "com_objects", "module_instances"):
            read = [
                row.id
                for device in self.svc.devices(self.pid)
                for row in getattr(device, table)
            ]
            assert sorted(read) == [row["id"] for row in rows[table]], table
        return rows


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


type _Edit = Callable[[_Project], object]


def _objects(*numbers: int) -> _Edit:
    target: list[list[str | None]] = [[f"{_APP}_O-{n}_R-{n}", None] for n in numbers]
    return lambda p: p.store.append(ev.SyncDeviceComObjects(p.device, target, _APP))


def _modules(add: list[int], remove: list[int]) -> _Edit:
    return lambda p: p.store.append(
        ev.SyncDeviceModuleInstances(
            p.device,
            [[f"MD-1_M-{n}", "MD-1"] for n in add],
            [f"MD-1_M-{n}" for n in remove],
        )
    )


def _rebind(p: _Project) -> None:
    target = {
        "source_id": p.objects()[0],
        "fields": {},
        "links": [{"group_address_id": p.gas[2], "is_sending": False}],
    }
    p.store.append(ev.RebindDeviceComObjects(p.device, [target]))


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


def _remove(p: _Project) -> None:
    p.svc.remove_device(p.pid, p.device)


_STEPS: dict[str, tuple[_Edit, ...]] = {
    "objects removed twice": (_objects(1), _objects()),
    "objects removed and back": (_objects(1), _objects(1, 2)),
    "objects added and removed": (_objects(1, 2, 3), _objects(1, 2)),
    "objects removed, device removed": (_objects(1), _remove),
    "objects added, device removed": (_objects(1, 2, 3), _remove),
    "objects removed, application changed": (_objects(1), _change),
    "modules added twice": (_modules([2], []), _modules([2, 3], [])),
    "module added and removed": (_modules([2], []), _modules([], [2])),
    "module removed and back": (_modules([], [1]), _modules([1], [])),
    "module removed, device removed": (_modules([], [1]), _remove),
    "module added, device removed": (_modules([2], []), _remove),
    "objects rebound, device removed": (_rebind, _remove),
    "objects rebound twice": (_rebind, _rebind),
    "application updated, objects changed": (_update, _objects(1, 2)),
    "application updated, device removed": (_update, _remove),
}


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")
@pytest.mark.parametrize("one_transaction", [False, True], ids=["steps", "trial"])
@pytest.mark.parametrize("edits", _STEPS.values(), ids=_STEPS.keys())
def test_a_step_that_changes_device_rows_twice_is_undone_and_redone(
    project: _Project, edits: tuple[_Edit, ...], one_transaction: bool
) -> None:
    before = project.rows()
    start = project.svc.cursor(project.pid)
    for edit in edits:
        edit(project)
    after = project.rows()
    project.svc.group_since(project.pid, start, "Both")

    def alternate() -> None:
        for _ in range(3):
            assert project.store.undo()
            assert project.rows() == before
            assert project.store.redo()
            assert project.rows() == after

    if one_transaction:
        # A trial commits nothing between the steps.
        with project.store.trial():
            alternate()
        assert project.rows() == after
    else:
        alternate()


@pytest.mark.parametrize("count", [1, 2], ids=["one parameter", "two in one step"])
@pytest.mark.parametrize("number", [9, 2], ids=["another value", "the same value"])
def test_new_parameters_are_redone_after_calculated_values_took_their_ids(
    project: _Project, count: int, number: int
) -> None:
    def values() -> dict[str, str]:
        rows = project.rows()["parameters"]
        return {row["ref_id"]: row["value"] for row in rows}

    before = values()
    entered = {f"{_APP}_P-{n}_R-{n}": "1" for n in range(2, 2 + count)}
    start = project.svc.cursor(project.pid)
    for ref_id, value in entered.items():
        project.svc.set_parameter(project.pid, project.device, ref_id, value)
    project.svc.group_since(project.pid, start, "Both")
    assert project.store.undo()

    # What an undo calculates anew is stored as no step, under the ids that are free now.
    calculated = {f"{_APP}_P-{number}_R-{number}": "7"}
    project.svc.store_calculated_parameters(
        project.pid,
        project.device,
        [(ref_id, None, value) for ref_id, value in calculated.items()],
    )
    for _ in range(2):
        assert project.store.redo()
        assert values() == before | calculated | entered
        # Takes its own rows and values back, not the calculated one.
        assert project.store.undo()
        assert values() == before | calculated


def test_a_step_leaves_the_group_object_a_calculation_added_since(
    project: _Project,
) -> None:
    def refs() -> list[str]:
        return [row["ref_id"] for row in project.rows()["com_objects"]]

    target: list[tuple[str, str | None]] = [
        (f"{_APP}_O-{n}_R-{n}", None) for n in (1, 2, 3)
    ]
    project.svc.set_parameters(
        project.pid,
        project.device,
        [(f"{_APP}_P-2_R-2", "1")],
        com_object_target=target,
        app_program_id=_APP,
    )
    assert project.store.undo()
    # The calculation takes the ids of the step's parameter and of its group object.
    project.svc.store_calculated_parameters(
        project.pid,
        project.device,
        [(f"{_APP}_P-9_R-9", None, "7")],
        com_object_target=target,
        app_program_id=_APP,
    )
    after = [ref for ref, _ in target]
    assert refs() == after
    for _ in range(2):
        assert project.store.redo()
        assert refs() == after
        # The step added no group object this time.
        assert project.store.undo()
        assert refs() == after
