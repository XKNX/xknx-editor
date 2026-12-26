"""Undo and redo of a step that moves an element into or out of one the same step creates or
removes. The events of a step share one transaction, so each has to see the rows as the event
before it left them."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.events import CreateSpace

_TABLES = (
    "areas",
    "lines",
    "segments",
    "devices",
    "device_additional_addresses",
    "parameters",
    "com_objects",
    "com_object_links",
    "spaces",
    "functions",
    "trades",
    "trade_devices",
)


class _Project:
    """A device with a linked group object on the line 1.1, in a room and in a sub-trade."""

    def __init__(self, path: Path) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC")
        svc, pid = self.svc, self.pid
        self.session = svc._state(pid).session
        self.area = svc.create_area(pid, 0, 7, "Area")
        self.line = svc.create_line(pid, self.area, 1, "Line")
        self.device = svc.add_device(
            pid,
            self.main_segment(self.line),
            "M-1_H-1_P-1",
            address=1,
            hardware2program_ref_id="M-1_H-1_HP-1",
            application_program_ref_id="M-1_A-1",
            parameters=[("M-1_A-1_P-1_R-1", "1")],
            com_objects=[("M-1_A-1_O-1_R-1", None)],
            additional_addresses=1,
        )
        com_object = svc.devices(pid)[0].com_objects[0].id
        ga = svc.create_group_address(pid, 0, 0x0801, "GA")
        svc.link_com_object(pid, com_object, ga, sending=True)
        self.house = svc.create_space(pid, 0, "Building", "House")
        self.room = svc.create_space(pid, 0, "Room", "Room", self.house)
        self.function = svc.create_function(pid, self.room, "FT-1", "Light")
        svc.set_device_space(pid, self.device, self.room)
        self.trade = svc.create_trade(pid, 0, "Trade")
        self.sub_trade = svc.create_trade(pid, 0, "Sub-trade", self.trade)
        svc.add_trade_device(pid, self.sub_trade, self.device)

    def main_segment(self, line_id: int) -> int:
        return next(
            line.segments[0].id
            for area in self.svc.topology(self.pid, 0).areas
            for line in area.lines
            if line.id == line_id
        )

    def hold_rows(self) -> None:
        """The session holds its rows only weakly. Held here, so that what a row has loaded
        stays until it is expired, whenever the garbage collector runs."""
        held: list[Any] = []
        for name in ("loaded_as_persistent", "pending_to_persistent"):
            event.listen(self.session, name, lambda _s, row: held.append(row))

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """The stored rows. An empty JSON column of a restored row is ``null`` instead of NULL,
        which reads the same."""
        self.session.flush()
        return {
            table: [
                {
                    k: None if v == "null" else v
                    for k, v in row.items()
                    if k != "last_modified"
                }
                for row in self.session.execute(
                    text(f"SELECT * FROM {table} ORDER BY id")
                ).mappings()
            ]
            for table in _TABLES
        }


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


def _new_segment_to_new_line(p: _Project) -> None:
    line = p.svc.create_line(p.pid, p.svc.create_area(p.pid, 0, 8, "New"), 3, "New")
    segment = p.svc.add_segment(p.pid, p.line)
    p.svc.move_device(p.pid, p.device, segment, 9)
    p.svc.move_segment(p.pid, segment, line)


def _new_line_to_new_area(p: _Project) -> None:
    line = p.svc.create_line(p.pid, p.area, 3, "New")
    p.svc.move_device(p.pid, p.device, p.main_segment(line), 9)
    p.svc.move_line(p.pid, line, p.svc.create_area(p.pid, 0, 8, "New"))


def _line_out_of_removed_area(p: _Project) -> None:
    p.svc.move_line(p.pid, p.line, p.svc.create_area(p.pid, 0, 8, "New"))
    p.svc.remove_area(p.pid, p.area)


def _room_out_of_removed_building(p: _Project) -> None:
    house = p.svc.create_space(p.pid, 0, "Building", "New")
    p.svc.move_space(p.pid, p.room, house)
    p.svc.remove_space(p.pid, p.house)
    p.svc.create_space(p.pid, 0, "Building", "Newer")


def _room_removed_and_new(p: _Project) -> None:
    """As in the history of an earlier version, whose new room got the id of the removed one."""
    p.svc.remove_space(p.pid, p.room)
    installation = p.session.scalars(text("SELECT id FROM installations")).one()
    room = p.room
    p.svc._state(p.pid).store.append(
        CreateSpace(installation, "Room", "New", p.house, space_id=room)
    )
    p.svc.set_device_space(p.pid, p.device, room)
    p.svc.move_space(p.pid, room, p.svc.create_space(p.pid, 0, "Building", "New"))


def _function_and_device_to_new_room(p: _Project) -> None:
    room = p.svc.create_space(p.pid, 0, "Room", "New", p.house)
    p.svc.move_function(p.pid, p.function, room)
    p.svc.set_device_space(p.pid, p.device, room)
    p.svc.remove_space(p.pid, p.room)


def _trade_removed_and_new(p: _Project) -> None:
    p.svc.remove_trade(p.pid, p.sub_trade)
    trade = p.svc.create_trade(p.pid, 0, "New")
    assert trade == p.sub_trade
    p.svc.add_trade_device(p.pid, trade, p.device)
    p.svc.move_trade(p.pid, trade, p.trade)


def _trade_out_of_removed_trade(p: _Project) -> None:
    p.svc.move_trade(p.pid, p.sub_trade, None)
    p.svc.remove_trade(p.pid, p.trade)
    p.svc.create_trade(p.pid, 0, "New", p.sub_trade)


_STEPS: tuple[Callable[[_Project], None], ...] = (
    _new_segment_to_new_line,
    _new_line_to_new_area,
    _line_out_of_removed_area,
    _room_out_of_removed_building,
    _room_removed_and_new,
    _function_and_device_to_new_room,
    _trade_removed_and_new,
    _trade_out_of_removed_trade,
)


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")
@pytest.mark.parametrize("held", [False, True], ids=["free", "held"])
@pytest.mark.parametrize("step", _STEPS, ids=lambda step: step.__name__.strip("_"))
def test_a_step_that_moves_and_creates_or_removes_is_undone_and_redone(
    project: _Project, step: Callable[[_Project], None], held: bool
) -> None:
    if held:
        project.hold_rows()
    before = project.rows()
    start = project.svc.cursor(project.pid)
    step(project)
    after = project.rows()
    project.svc.group_since(project.pid, start, "Both")
    for _ in range(3):
        assert project.svc.undo(project.pid)
        assert project.rows() == before
        assert project.svc.redo(project.pid)
        assert project.rows() == after
