"""Which ids two files of one project gave to different elements (``ProjectService.reused_ids``)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.models import (
    Area,
    Device,
    Function,
    GroupAddress,
    GroupRange,
    Line,
    Segment,
    Space,
    Trade,
)

_MODELS: tuple[type[Any], ...] = (
    Area,
    Line,
    Segment,
    Device,
    GroupRange,
    GroupAddress,
    Space,
    Function,
    Trade,
)
_LEVELS = [[0x1000, 0x17FF, ""], [0x1100, 0x11FF, ""]]


class _Files:
    """A project with one of everything, and copies of it, each open."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.svc = ProjectService()
        self.pid = self.svc.create(folder / "p.xknx", "P-0ABC")
        self.opened = [(self.svc, self.pid)]
        svc, pid = self.svc, self.pid
        self.inst = svc.installations(pid)[0].id
        self.area = svc.topology(pid, 0).areas[0]
        self.line = self.area.lines[0].id
        self.segment = self.area.lines[0].segments[0].id
        self.address = svc.create_group_address(pid, 0, 0x0901, "Lamp")
        self.space = svc.create_space(pid, 0, "Building", "House")

    def close(self) -> None:
        for svc, pid in self.opened:
            svc.close(pid)

    def append(self, event: ev.Event) -> None:
        self.svc._state(self.pid).store.append(event)

    def copy(self, name: str = "copy.xknx") -> tuple[ProjectService, str]:
        """A copy of the project as it is now, opened by a service of its own."""
        self.svc.copy_to(self.pid, self.folder / name)
        svc = ProjectService()
        self.opened.append((svc, svc.open(self.folder / name)))
        return self.opened[-1]

    def reused(self, other: tuple[ProjectService, str]) -> dict[str, set[int]]:
        """Asked both ways round, with the same answer."""
        svc, pid = other
        found = self.svc.reused_ids(self.pid, svc, pid)
        assert svc.reused_ids(pid, self.svc, self.pid) == found
        return found

    def rows(self) -> dict[str, set[int]]:
        session = self.svc._state(self.pid).session
        return {m.__name__: {i for (i,) in session.query(m.id)} for m in _MODELS}


@pytest.fixture
def files(tmp_path: Path) -> Iterator[_Files]:
    made = _Files(tmp_path)
    yield made
    made.close()


def _device(files: _Files) -> ev.AddDevice:
    return ev.AddDevice(files.segment, 7, "Switch", "M-1_H-1_P-1", None)


def _import(files: _Files) -> ev.ImportGroupAddresses:
    return ev.ImportGroupAddresses(
        files.inst,
        ranges=[[0x0800, 0x0FFF, "Main", None], [0x2000, 0x27FF, "New", None]],
        addresses=[{"address": 0x0901, "name": "Old"}, {"address": 0x2001}],
    )


@pytest.mark.parametrize(
    "step",
    [
        lambda f: ev.AddInstallation(1, "Second"),
        lambda f: ev.CreateArea(f.inst, 5, "Yard"),
        lambda f: ev.CreateLine(f.area.id, 5, "Shed", "MT-0"),
        lambda f: ev.CreateSegment(f.line, 1, "MT-0", "Part"),
        _device,
        lambda f: ev.CreateGroupAddress(f.inst, 0x1101, "Pump", _LEVELS),
        lambda f: ev.SetGroupAddressAddress(f.address, f.inst, 0x1101, _LEVELS),
        lambda f: ev.CreateGroupRange(f.inst, 0x3000, 0x37FF, "Main"),
        _import,
        lambda f: ev.CreateSpace(f.inst, "Building", "Barn"),
        lambda f: ev.CreateFunction(f.space, "FT-1", "Fan"),
        lambda f: ev.CreateFunctionWithGroupAddresses(
            f.space, "FT-1", "Fan", [f.address]
        ),
        lambda f: ev.CreateTrade(f.inst, "Heating"),
        lambda f: ev.CompositeEvent(
            [_device(f), ev.CompositeEvent([ev.CreateArea(f.inst, 5, "Yard")])]
        ),
    ],
)
def test_the_ids_a_step_gave_since_the_copy(
    files: _Files, step: Callable[[_Files], ev.Event]
) -> None:
    before = files.rows()
    copy = files.copy()
    assert files.reused(copy) == {}
    files.append(step(files))
    new = {name: ids - before[name] for name, ids in files.rows().items()}
    assert any(new.values())
    assert files.reused(copy) == {name: ids for name, ids in new.items() if ids}


def test_what_was_only_changed_keeps_its_id(files: _Files) -> None:
    copy = files.copy()
    files.svc.rename_group_address(files.pid, files.address, "Pump")
    files.svc.rename_space(files.pid, files.space, "Attic")
    assert files.reused(copy) == {}


def test_the_last_number_given_again_in_one_file_or_in_both(files: _Files) -> None:
    svc, pid = files.svc, files.pid
    old = svc.create_group_address(pid, 0, 0x0905, "Old lamp")
    backup = files.copy("backup.xknx")
    svc.remove_group_address(pid, old)
    # The project is closed in between, so nothing in memory remembers the number.
    svc.close(pid)
    svc.open(files.folder / "p.xknx")
    assert svc.create_group_address(pid, 0, 0x0909, "Garden pump") == old
    assert files.reused(backup) == {"GroupAddress": {old}}
    # The copy goes on in its own way.
    other, other_pid = backup
    other.remove_group_address(other_pid, old)
    other.close(other_pid)
    other.open(files.folder / "backup.xknx")
    assert other.create_group_address(other_pid, 0, 0x090A, "Gate") == old
    assert files.reused(backup) == {"GroupAddress": {old}}


def test_an_undone_step_and_the_one_made_instead(files: _Files) -> None:
    svc, pid = files.svc, files.pid
    first = svc.create_trade(pid, 0, "Blinds")
    copy = files.copy()
    svc.undo(pid)
    assert files.reused(copy) == {"Trade": {first}}
    svc.redo(pid)
    assert files.reused(copy) == {}
    # The new step gets the number of the undone one.
    steps = svc.cursor(pid)
    svc.undo(pid)
    assert svc.create_trade(pid, 0, "Heating") == first
    assert svc.cursor(pid) == steps
    assert files.reused(copy) == {"Trade": {first}}


def _last(svc: ProjectService, pid: str, model: type[Any]) -> int:
    session = svc._state(pid).session
    return max(i for (i,) in session.query(model.id))


# How the last element of each kind is made and removed; its number is given again.
_AGAIN: dict[
    type[Any], tuple[Callable[[_Files], Any], Callable[[_Files, int], Any]]
] = {
    Area: (
        lambda f: f.svc.create_area(f.pid, 0, 5, "Yard"),
        lambda f, i: f.svc.remove_area(f.pid, i),
    ),
    Line: (
        lambda f: f.svc.create_line(f.pid, f.area.id, 5, "Shed"),
        lambda f, i: f.svc.remove_line(f.pid, i),
    ),
    Segment: (
        lambda f: f.svc.add_segment(f.pid, f.line, name="Part"),
        lambda f, i: f.svc.remove_segment(f.pid, i),
    ),
    GroupRange: (
        lambda f: f.svc.create_group_range(f.pid, 0, None, "Main", 5),
        lambda f, i: f.svc.remove_group_range(f.pid, i),
    ),
    Trade: (
        lambda f: f.svc.create_trade(f.pid, 0, "Blinds"),
        lambda f, i: f.svc.remove_trade(f.pid, i),
    ),
}


@pytest.mark.parametrize("model", _AGAIN, ids=lambda m: m.__name__)
def test_an_element_is_the_same_until_it_is_deleted(
    files: _Files, model: type[Any]
) -> None:
    make, remove = _AGAIN[model]
    svc, pid = files.svc, files.pid
    make(files)
    ident = _last(svc, pid, model)
    # Asked by another program's connection, as a comparison does.
    other, other_pid = files.copy()
    mark = other.history_mark(other_pid)

    def same() -> bool:
        return svc.is_same_element(pid, mark, model.__name__, ident)

    assert same()
    svc.create_group_address(pid, 0, 0x0902, "Later")
    assert same()
    remove(files, ident)
    assert not same()
    make(files)
    assert _last(svc, pid, model) == ident
    assert not same()
    # Undone, it is the first one again.
    svc.undo(pid)
    svc.undo(pid)
    assert same()
    svc.redo(pid)
    assert not same()


def test_the_step_that_made_it_can_be_undone(files: _Files) -> None:
    """The number stands for the older element again, or for one made instead."""
    svc, pid = files.svc, files.pid
    first = svc.create_trade(pid, 0, "Blinds")
    old = svc.history_mark(pid)
    svc.remove_trade(pid, first)
    assert svc.create_trade(pid, 0, "Heating") == first
    new = svc.history_mark(pid)
    assert svc.is_same_element(pid, new, "Trade", first)
    assert not svc.is_same_element(pid, old, "Trade", first)
    svc.undo(pid)
    assert svc.create_trade(pid, 0, "Water") == first
    assert not svc.is_same_element(pid, new, "Trade", first)
    svc.undo(pid)
    svc.undo(pid)
    assert svc.is_same_element(pid, old, "Trade", first)
    assert not svc.is_same_element(pid, new, "Trade", first)
    # What no step made (an imported element) is known by still being there.
    assert svc.is_same_element(pid, new, "Area", files.area.id)
    assert not svc.is_same_element(pid, new, "Area", 999)


def test_when_a_device_was_added(files: _Files) -> None:
    svc, pid = files.svc, files.pid
    before = datetime.datetime.now(datetime.UTC)
    files.append(_device(files))
    first = svc.devices_added(pid)
    [node] = first
    assert before <= first[node] <= datetime.datetime.now(datetime.UTC)
    svc.undo(pid)
    assert svc.devices_added(pid) == {}
    svc.redo(pid)
    assert svc.devices_added(pid) == first
    # Deleted, and its id given to another one, by a step within a composite one.
    svc.remove_device(pid, node)
    files.append(ev.CompositeEvent([_device(files)]))
    second = svc.devices_added(pid)
    assert second.keys() == first.keys() and second[node] > first[node]
    # The first one is back.
    svc.undo(pid)
    svc.undo(pid)
    assert svc.devices_added(pid) == first
