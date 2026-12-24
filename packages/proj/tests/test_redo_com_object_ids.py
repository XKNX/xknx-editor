"""Redo of a step that shows group objects, after a calculation (stored as no undo step) changed
which ones the device has. Later steps name a group object by its id, so each has to get its own
one back."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.models import ComObject, ComObjectLink, Device
from xknxeditor.proj.models import Event as EventModel

_APP = "M-1_A-1"


def _ref(number: int) -> str:
    return f"{_APP}_O-{number}_R-{number}"


class _Project:
    """A device with the group objects 1 and 2, and a group address."""

    def __init__(self, path: Path) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC")
        line = self.svc.topology(self.pid, 0).areas[0].lines[0]
        self.device = self.svc.add_device(
            self.pid,
            line.segments[0].id,
            "M-1_H-1_P-1",
            address=1,
            hardware2program_ref_id="M-1_H-1_HP-1",
            application_program_ref_id=_APP,
            com_objects=[(_ref(1), None), (_ref(2), None)],
        )
        self.ga = self.svc.create_group_address(self.pid, 0, 0x0801, "GA")

    def objects(self) -> dict[str, tuple[int, list[int]]]:
        """The id and the linked group addresses of each group object, by its ref."""
        return {
            co.ref_id: (co.id, [link.group_address_id for link in co.links])
            for co in self.svc.devices(self.pid)[0].com_objects
        }

    def show(self, *numbers: int) -> None:
        self.svc.sync_device_com_objects(
            self.pid, self.device, [(_ref(n), None) for n in numbers], _APP
        )

    def link(self, number: int) -> None:
        com_object, _ = self.objects()[_ref(number)]
        self.svc.link_com_object(self.pid, com_object, self.ga, sending=True)

    def calculate(self, parameter: int, *numbers: int) -> None:
        """Store what a calculation left: a new value, and these group objects."""
        ref_id = f"{_APP}_P-{parameter}_R-{parameter}"
        stored = self.svc.store_calculated_parameters(
            self.pid,
            self.device,
            [(ref_id, None, "7")],
            com_object_target=[(_ref(n), None) for n in numbers],
            app_program_id=_APP,
        )
        assert stored == [ref_id]

    def undo(self, steps: int = 1) -> None:
        for _ in range(steps):
            assert self.svc.undo(self.pid)

    def redo(self, steps: int = 1) -> None:
        for _ in range(steps):
            assert self.svc.redo(self.pid)

    def stored_step(self) -> EventModel:
        session = self.svc._state(self.pid).session
        return (
            session.query(EventModel)
            .filter_by(type=ev.SyncDeviceComObjects.event_type)
            .one()
        )

    def store_like_earlier_versions(self) -> None:
        """Take the ids out of the step's target, where earlier versions had none."""
        model = self.stored_step()
        target = [row[:2] for row in model.data["target"]]
        model.data = {**model.data, "target": target}
        self.svc._state(self.pid).session.commit()


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


def test_a_link_is_redone_on_its_group_object_after_a_calculation_hid_another(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.link(3)
    shown, _ = project.objects()[_ref(3)]
    project.undo(2)
    project.calculate(9, 1)

    project.redo(2)
    objects = project.objects()
    assert objects.keys() == {_ref(1), _ref(2), _ref(3)}
    assert objects[_ref(3)] == (shown, [project.ga])
    assert objects[_ref(2)][1] == []


def test_a_group_object_keeps_its_id_while_a_calculation_shows_it(
    project: _Project,
) -> None:
    project.show(1, 2, 3, 4)
    project.link(4)
    ids = {ref: row_id for ref, (row_id, _) in project.objects().items()}
    project.undo(2)
    # The step has one group object less to add this time, and both again the next time.
    project.calculate(8, 1, 2, 3)
    project.redo()
    assert project.objects()[_ref(4)][0] == ids[_ref(4)]
    project.undo()
    project.calculate(9, 1, 2)

    project.redo(2)
    objects = project.objects()
    assert {ref: row_id for ref, (row_id, _) in objects.items()} == ids
    assert objects[_ref(4)][1] == [project.ga]


def test_a_group_object_without_an_id_does_not_take_that_of_another(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.link(3)
    shown, _ = project.objects()[_ref(3)]
    project.undo(2)
    # O-1 is added again before O-3, whose id is the next free one.
    project.calculate(9, 2)

    project.redo(2)
    objects = project.objects()
    assert objects.keys() == {_ref(1), _ref(2), _ref(3)}
    assert objects[_ref(3)] == (shown, [project.ga])


def test_a_step_of_an_earlier_version_learns_the_ids_when_it_is_undone(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.link(3)
    project.store_like_earlier_versions()
    project.undo(2)
    project.calculate(9, 1)

    project.redo(2)
    assert project.objects()[_ref(3)][1] == [project.ga]


def test_a_step_of_an_earlier_version_is_redone_when_a_calculation_hid_its_object(
    project: _Project,
) -> None:
    project.show(1, 2, 3, 4)
    project.link(3)
    after = project.objects()
    project.store_like_earlier_versions()
    # Before the undo, which then finds only one of the two objects the step has added.
    project.calculate(9, 1, 2, 4)

    for _ in range(2):
        project.undo(2)
        project.redo(2)
        assert project.objects() == after


def test_a_step_an_earlier_version_undid_is_redone(project: _Project) -> None:
    project.show(1, 2, 3, 4)
    project.link(4)
    after = project.objects()
    project.undo(2)
    project.store_like_earlier_versions()

    for _ in range(2):
        project.redo(2)
        assert project.objects() == after
        project.undo(2)


def test_the_ids_are_stored_where_earlier_versions_ignore_them(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    shown, _ = project.objects()[_ref(3)]
    data: dict[str, Any] = project.stored_step().data
    assert data["target"] == [[_ref(1), None], [_ref(2), None], [_ref(3), None, shown]]
    # They could not read a step with a further field.
    assert data.keys() == {
        "device_id",
        "target",
        "app_program_id",
        "added_ids",
        "removed",
        "cleared",
    }


def test_a_link_is_redone_after_a_calculation_showed_its_group_object(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.link(3)
    after = project.objects()
    # O-9 is behind O-3, so that a new O-3 gets another id than the step gave it.
    project.calculate(7, 1, 2, 3, 9)
    project.undo(2)
    project.calculate(8, 1, 2, 9, 3)
    assert project.objects()[_ref(3)][0] != after[_ref(3)][0]

    for _ in range(2):
        project.redo(2)
        assert project.objects() == after
        assert not project.svc.can_redo(project.pid)
        project.undo(2)
        # The calculation has shown O-3, not the step.
        assert project.objects().keys() == {_ref(1), _ref(2), _ref(3), _ref(9)}


def test_group_objects_a_calculation_showed_in_another_order_get_their_ids_back(
    project: _Project,
) -> None:
    project.show(1, 2, 3, 4)
    project.link(4)
    after = project.objects()
    project.undo(2)
    project.calculate(9, 1, 2, 4, 3)

    project.redo(2)
    assert project.objects() == after


def test_a_group_object_that_a_calculation_gave_the_id_of_another_gets_a_new_one(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.link(3)
    after = project.objects()
    project.undo(2)
    project.calculate(8, 2)
    # O-1 is shown again first, and can get the id O-3 had.
    project.calculate(9, 2, 1, 3)

    project.redo(2)
    objects = project.objects()
    assert objects.keys() == after.keys()
    assert objects[_ref(3)] == after[_ref(3)]
    assert objects[_ref(1)][1] == []


def test_a_group_object_a_calculation_showed_keeps_its_settings_on_redo(
    project: _Project,
) -> None:
    project.show(1, 2, 3)
    project.calculate(7, 1, 2, 3, 9)
    project.undo()
    project.calculate(8, 1, 2, 9, 3)
    session = project.svc._state(project.pid).session
    shown, _ = project.objects()[_ref(3)]
    row = session.get_one(ComObject, shown)
    row.priority = "High"
    row.write_flag = row.write_flag_override = False
    row.links.append(ComObjectLink(group_address_id=project.ga, is_sending=True))
    session.commit()

    project.redo()
    row_id, links = project.objects()[_ref(3)]
    assert row_id != shown
    assert links == [project.ga]
    row = session.get_one(ComObject, row_id)
    assert (row.priority, row.write_flag, row.write_flag_override) == (
        "High",
        False,
        False,
    )


def test_a_redo_does_not_take_an_id_from_another_device(project: _Project) -> None:
    project.show(1, 2, 3)
    project.link(3)
    shown, _ = project.objects()[_ref(3)]
    line = project.svc.topology(project.pid, 0).areas[0].lines[0]
    project.undo(2)
    session = project.svc._state(project.pid).session
    other = Device(segment_id=line.segments[0].id, address=2, product_ref_id="P")
    other.com_objects.append(ComObject(id=shown, ref_id=_ref(3)))
    session.add(other)
    session.commit()
    project.calculate(9, 1, 2, 3)
    before = project.objects()

    # Else the redo of the link would link the group object of the other device.
    with pytest.raises(IntegrityError):
        project.redo()
    assert project.objects() == before
    assert session.get_one(ComObject, shown).device_id == other.id
