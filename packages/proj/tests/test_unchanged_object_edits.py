"""Setting a group object or group address to the value it has already records no edit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.service import SpaceRuleError
from xknxeditor.proj.models import (
    ComObject,
    Device,
    Function,
    GroupAddress,
    GroupRange,
    Space,
)


def _project(tmp_path: Path) -> tuple[ProjectService, str, int]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    device = svc.add_device(
        pid, segment, "P-1", address=5, com_objects=[("O-1_R-1", None)]
    )
    com_object = (
        svc._state(pid).session.query(ComObject).filter_by(device_id=device).one().id  # type: ignore[attr-defined]
    )
    return svc, pid, com_object


def test_the_datapoint_type_already_set_is_no_edit(tmp_path: Path) -> None:
    svc, pid, co = _project(tmp_path)
    steps = len(svc.history(pid))
    assert not svc.set_com_object_datapoint_type(pid, co, None)
    assert svc.set_com_object_datapoint_type(pid, co, "DPST-1-1")
    # Another spelling of the same type changes nothing either.
    assert not svc.set_com_object_datapoint_type(pid, co, "1.001")
    assert svc.set_com_object_datapoint_type(pid, co, None)
    assert len(svc.history(pid)) == steps + 2


def test_the_priority_already_set_is_no_edit(tmp_path: Path) -> None:
    svc, pid, co = _project(tmp_path)
    steps = len(svc.history(pid))
    assert not svc.set_com_object_priority(pid, co, None)
    assert svc.set_com_object_priority(pid, co, "High")
    assert not svc.set_com_object_priority(pid, co, "High")
    assert len(svc.history(pid)) == steps + 1


def test_the_description_already_set_is_no_edit(tmp_path: Path) -> None:
    svc, pid, co = _project(tmp_path)
    steps = len(svc.history(pid))
    assert not svc.set_com_object_description(pid, co, "")
    assert svc.set_com_object_description(pid, co, "Note")
    assert not svc.set_com_object_description(pid, co, "Note")
    assert svc.set_com_object_description(pid, co, None)
    assert len(svc.history(pid)) == steps + 2


def test_the_flag_already_forced_is_no_edit(tmp_path: Path) -> None:
    svc, pid, co = _project(tmp_path)
    steps = len(svc.history(pid))
    assert not svc.set_com_object_flag(pid, co, "transmit_flag", None)
    assert svc.set_com_object_flag(pid, co, "transmit_flag", True)
    assert not svc.set_com_object_flag(pid, co, "transmit_flag", True)
    assert svc.set_com_object_flag(pid, co, "transmit_flag", None)
    assert len(svc.history(pid)) == steps + 2


def test_several_flags_are_one_edit_without_those_already_forced(
    tmp_path: Path,
) -> None:
    svc, pid, co = _project(tmp_path)
    svc.set_com_object_flag(pid, co, "read_flag", True)
    steps = len(svc.history(pid))
    svc.set_com_object_flags(
        pid, [(co, "read_flag", True, ""), (99, "read_flag", True, "")]
    )
    assert len(svc.history(pid)) == steps
    changes = [(co, "transmit_flag", True, ""), (co, "read_flag", None, "")]
    svc.set_com_object_flags(pid, changes)
    assert len(svc.history(pid)) == steps + 1

    def flags() -> tuple[bool | None, bool | None]:
        row = svc.row(pid, ComObject, co)
        assert row is not None
        return row.read_flag_override, row.transmit_flag_override

    assert flags() == (None, True)
    assert svc.undo(pid)
    assert flags() == (True, None)
    with pytest.raises(ValueError, match="Unknown"):
        svc.set_com_object_flags(pid, [(co, "colour", True, "")])


def test_the_group_address_type_already_set_is_no_edit(tmp_path: Path) -> None:
    svc, pid, _ = _project(tmp_path)
    ga = svc.create_group_address(pid, 0, 0x0A03, "GA")
    steps = len(svc.history(pid))
    assert not svc.set_group_address_datapoint_type(pid, ga, None)
    assert svc.set_group_address_datapoint_type(pid, ga, "1.001")
    assert not svc.set_group_address_datapoint_type(pid, ga, "DPST-1-1")
    assert len(svc.history(pid)) == steps + 1


@pytest.mark.parametrize("kind", ["group_address", "group_range"])
def test_the_group_description_already_set_is_no_edit(
    tmp_path: Path, kind: str
) -> None:
    svc, pid, _ = _project(tmp_path)
    ga = svc.create_group_address(pid, 0, 0x0A03, "GA")
    element = ga if kind == "group_address" else svc.group_ranges(pid, 0)[0].id
    steps = len(svc.history(pid))
    svc.set_group_description(pid, kind, element, "")
    assert len(svc.history(pid)) == steps
    svc.set_group_description(pid, kind, element, "Note")
    svc.set_group_description(pid, kind, element, "Note")
    assert len(svc.history(pid)) == steps + 1
    svc.set_group_description(pid, kind, element, "")
    assert len(svc.history(pid)) == steps + 2


@pytest.mark.parametrize("field", ["flag", "description", "group_address_dpt"])
def test_unchanged_values_preserve_redo(tmp_path: Path, field: str) -> None:
    svc, pid, co = _project(tmp_path)
    if field == "group_address_dpt":
        target = svc.create_group_address(pid, 0, 0x0A03, "GA")
        setter = svc.set_group_address_datapoint_type
        args = ()
        value = "DPST-1-1"
    else:
        target = co
        setter = getattr(svc, f"set_com_object_{field}")
        args = ("read_flag",) if field == "flag" else ()
        value = True if field == "flag" else "Note"
    try:
        assert setter(pid, target, *args, value)
        before, cursor = svc.history(pid), svc.cursor(pid)
        assert not setter(pid, target, *args, value)
        assert (svc.history(pid), svc.cursor(pid)) == (before, cursor)
        svc.undo(pid)
        before, cursor = svc.history(pid), svc.cursor(pid)
        assert not setter(pid, target, *args, None)
        assert not setter(pid, target + 1000, *args, value)
        assert (svc.history(pid), svc.cursor(pid)) == (before, cursor)
        assert svc.can_redo(pid)
        svc.redo(pid)
        assert not setter(pid, target, *args, value)
    finally:
        svc.close(pid)


@pytest.mark.parametrize(
    "kind",
    ["group_address", "group_range", "function", "space"],
)
def test_renaming_to_the_same_name_is_no_edit_and_preserves_redo(
    tmp_path: Path, kind: str
) -> None:
    svc, pid, _ = _project(tmp_path)
    try:
        building = svc.create_space(pid, 0, "Building", "House")
        room = svc.create_space(pid, 0, "Room", "Lamp", parent_id=building)
        if kind == "group_address":
            target = svc.create_group_address(pid, 0, 0x0A03, "Lamp")
            model: type[Any] = GroupAddress
            rename = svc.rename_group_address
        elif kind == "group_range":
            target = svc.create_group_range(pid, 0, None, "Lamp")
            assert target is not None
            model = GroupRange
            rename = svc.rename_group_range
        elif kind == "function":
            target = svc.create_function(pid, room, "FT-1", "Lamp")
            model = Function
            rename = svc.rename_function
        else:
            target = room
            model = Space
            rename = svc.rename_space

        def current_name() -> str:
            row = svc.row(pid, model, target)
            assert row is not None
            return str(row.name)

        before, cursor = svc.history(pid), svc.cursor(pid)
        rename(pid, target, "Lamp")
        assert (svc.history(pid), svc.cursor(pid)) == (before, cursor)

        # Exact comparison: trailing space and different case are changes.
        rename(pid, target, "Lamp ")
        assert current_name() == "Lamp "
        assert len(svc.history(pid)) == len(before) + 1
        rename(pid, target, "lamp")
        assert current_name() == "lamp"
        assert len(svc.history(pid)) == len(before) + 2

        assert svc.undo(pid)
        assert current_name() == "Lamp "
        assert svc.can_redo(pid)
        undone_history, undone_cursor = svc.history(pid), svc.cursor(pid)
        rename(pid, target, "Lamp ")
        assert (svc.history(pid), svc.cursor(pid)) == (undone_history, undone_cursor)
        assert svc.can_redo(pid)
        assert svc.redo(pid)
        assert current_name() == "lamp"

        # An unknown id behaves as before: does not raise and records a step.
        steps_before = len(svc.history(pid))
        rename(pid, target + 1000, "Ghost")
        assert len(svc.history(pid)) == steps_before + 1
    finally:
        svc.close(pid)


def test_setting_the_same_device_space_is_no_edit_and_preserves_redo(
    tmp_path: Path,
) -> None:
    svc, pid, _ = _project(tmp_path)
    try:
        device = svc._state(pid).session.query(Device).one().id
        building = svc.create_space(pid, 0, "Building", "House")
        room = svc.create_space(pid, 0, "Room", "Kitchen", parent_id=building)

        def current_space() -> int | None:
            row = svc.row(pid, Device, device)
            assert row is not None
            return row.space_id

        # Already unassigned (None).
        before, cursor = svc.history(pid), svc.cursor(pid)
        svc.set_device_space(pid, device, None)
        assert (svc.history(pid), svc.cursor(pid)) == (before, cursor)

        # Assign to a room.
        svc.set_device_space(pid, device, room)
        assert current_space() == room
        assert len(svc.history(pid)) == len(before) + 1

        # Same room again makes no step.
        room_history, room_cursor = svc.history(pid), svc.cursor(pid)
        svc.set_device_space(pid, device, room)
        assert (svc.history(pid), svc.cursor(pid)) == (room_history, room_cursor)

        # Undo, set None again (no-op), then redo.
        assert svc.undo(pid)
        assert current_space() is None
        assert svc.can_redo(pid)
        undone_history, undone_cursor = svc.history(pid), svc.cursor(pid)
        svc.set_device_space(pid, device, None)
        assert (svc.history(pid), svc.cursor(pid)) == (undone_history, undone_cursor)
        assert svc.can_redo(pid)
        assert svc.redo(pid)
        assert current_space() == room

        # Unassigning records one step and undo restores the room.
        svc.set_device_space(pid, device, None)
        assert current_space() is None
        assert len(svc.history(pid)) == len(room_history) + 1
        assert svc.undo(pid)
        assert current_space() == room
        assert svc.redo(pid)
        assert current_space() is None

        # Space checks still come first.
        with pytest.raises(SpaceRuleError):
            svc.set_device_space(pid, device, building)
        with pytest.raises(KeyError):
            svc.set_device_space(pid, device, 999_999)

        # Unknown device id behaves as before: does not raise and records a step.
        steps_before = len(svc.history(pid))
        svc.set_device_space(pid, device + 1000, room)
        assert len(svc.history(pid)) == steps_before + 1
    finally:
        svc.close(pid)
