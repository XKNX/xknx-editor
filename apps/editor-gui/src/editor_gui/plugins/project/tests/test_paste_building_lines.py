"""The devices of a copied building part go to the Current Line of their own room, as devices
added there do: the room's own, else that of the nearest part above it (#1564)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import add, open_project, segment_of
from xknxeditor.proj.core.medium import MEDIUM_TP
from xknxeditor.proj.core.paste import PasteOptions
from xknxeditor.proj.core.service import SpaceInfo

from .paste_told_support import _NO_CURRENT_LINE, _NO_FREE_ADDRESS, _paste, _space


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    project = open_project(tmp_path)
    area = next(a.id for a in project.get_areas() if a.area_number == 1)
    for number in (2, 3):
        assert project.create_line(area, number, f"Line {number}", MEDIUM_TP)
    yield project
    project.close()


def _line(proj: ProjectService, number: int) -> int:
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    return next(ln.id for ln in proj.get_lines(area) if ln.line_number == number)


def _house(
    proj: ProjectService, *, house: int | None = 1, upper: int | None = 2
) -> tuple[int, dict[str, int]]:
    """A house with the Current Line 1.``house`` and a sensor in the room of each floor, the
    upper floor with the Current Line 1.``upper``: its id and those of its parts by name."""
    building = _space(proj, "Building", "House")
    ground = _space(proj, "Floor", "Ground", building)
    first = _space(proj, "Floor", "Upper", building)
    rooms = {
        "Ground": ground,
        "Upper": first,
        "Hall": _space(proj, "Room", "Hall", ground),
        "Bath": _space(proj, "Room", "Bath", first),
    }
    for space, line in ((building, house), (first, upper)):
        if line is not None:
            proj.set_space_default_line(space, _line(proj, line))
    _put(proj, rooms["Hall"], 1, 10)
    _put(proj, rooms["Bath"], 2, 20)
    return building, rooms


def _put(
    proj: ProjectService, room: int, line: int, number: int, product: str = "sensor"
) -> int:
    node = add(proj, product, segment_of(proj, 1, line), number)
    assert proj.set_device_space(node, room) is None
    return node


def _parts(space: SpaceInfo) -> dict[str, list[str | None]]:
    """The addresses of the devices in each part at and below ``space`` that has some."""
    found = (
        {space.name: [d.individual_address for d in space.devices]}
        if space.devices
        else {}
    )
    for child in space.children:
        found |= _parts(child)
    return found


def _copies(
    proj: ProjectService, name: str, *sources: int
) -> list[dict[str, list[str | None]]]:
    """The devices of the parts called ``name`` that are not among the ``sources``."""

    def walk(spaces: list[SpaceInfo]) -> list[SpaceInfo]:
        return [s for space in spaces for s in (space, *walk(space.children))]

    return [
        _parts(space)
        for space in sorted(walk(proj.get_space_tree()), key=lambda s: s.id)
        if space.name == name and space.id not in sources
    ]


def test_each_floor_keeps_its_line(proj: ProjectService) -> None:
    house, _rooms = _house(proj)
    steps = len(proj.history())
    assert _paste(proj, "space", [house], PasteTarget("space", None)) == []
    assert _copies(proj, "House", house) == [{"Hall": ["1.1.1"], "Bath": ["1.2.1"]}]
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert _copies(proj, "House", house) == []


def test_a_room_with_a_line_of_its_own(proj: ProjectService) -> None:
    house, rooms = _house(proj)
    proj.set_space_default_line(rooms["Bath"], _line(proj, 3))
    _put(proj, _space(proj, "Room", "Office", rooms["Upper"]), 2, 21)
    assert _paste(proj, "space", [house], PasteTarget("space", None)) == []
    assert _copies(proj, "House", house) == [
        {"Hall": ["1.1.1"], "Bath": ["1.3.1"], "Office": ["1.2.1"]}
    ]


def test_a_house_without_a_line_whose_floors_have_one(proj: ProjectService) -> None:
    house, rooms = _house(proj, house=None)
    proj.set_space_default_line(rooms["Ground"], _line(proj, 3))
    assert _paste(proj, "space", [house], PasteTarget("space", None)) == []
    assert _copies(proj, "House", house) == [{"Hall": ["1.3.1"], "Bath": ["1.2.1"]}]


def test_only_the_parts_without_a_line_are_told(proj: ProjectService) -> None:
    house, _rooms = _house(proj, house=None)
    told = _paste(proj, "space", [house], PasteTarget("space", None))
    assert told == [f"Not copied: {_NO_CURRENT_LINE} (1.1.10 sensor)"]
    assert _copies(proj, "House", house) == [{"Hall": [None], "Bath": ["1.2.1"]}]


def test_the_line_of_the_target_when_the_copy_has_none(proj: ProjectService) -> None:
    house, rooms = _house(proj, upper=None)
    other = _space(proj, "Building", "Other")
    proj.set_space_default_line(other, _line(proj, 3))
    # The house above the source does not count, the target does.
    assert _paste(proj, "space", [rooms["Upper"]], PasteTarget("space", other)) == []
    assert _copies(proj, "Upper", rooms["Upper"]) == [{"Bath": ["1.3.1"]}]
    assert _parts(next(s for s in proj.get_space_tree() if s.id == house)) == {
        "Hall": ["1.1.10"],
        "Bath": ["1.2.20"],
    }


def test_a_single_floor_or_room_as_before(proj: ProjectService) -> None:
    house, rooms = _house(proj)
    for name, target in (("Upper", house), ("Bath", rooms["Upper"])):
        assert _paste(proj, "space", [rooms[name]], PasteTarget("space", target)) == []
    # The floor with its own line, then the room with that of its target.
    assert _copies(proj, "Bath", rooms["Bath"]) == [
        {"Bath": ["1.2.1"]},
        {"Bath": ["1.2.2"]},
    ]


def test_a_full_line_leaves_the_others_their_addresses(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    house, _rooms = _house(proj)
    core, full = proj._svc, _line(proj, 2)
    real = core.line_numbers_in_use

    def in_use(pid: str, line: int) -> set[int]:
        return set(range(256)) if line == full else real(pid, line)

    monkeypatch.setattr(core, "line_numbers_in_use", in_use)
    told = _paste(proj, "space", [house], PasteTarget("space", None))
    assert told == [f"Not copied: {_NO_FREE_ADDRESS} (1.2.20 sensor)"]
    assert _copies(proj, "House", house) == [{"Hall": ["1.1.1"], "Bath": [None]}]
    # It stays on its floor's line, not on that of the house.
    segments = list(proj.device_segments().values())
    assert segments.count(segment_of(proj, 1, 2)) == 2


def test_a_coupler_gets_0_on_the_line_of_its_floor(proj: ProjectService) -> None:
    house, rooms = _house(proj)
    _put(proj, rooms["Bath"], 2, 0, "line coupler")
    # Taken by its source on 1.2, so the copy gets the next free one.
    assert _paste(proj, "space", [house], PasteTarget("space", None)) == []
    # On a line of its own the copy gets the 0.
    proj.set_space_default_line(rooms["Upper"], _line(proj, 3))
    assert _paste(proj, "space", [house], PasteTarget("space", None)) == []
    assert _copies(proj, "House", house) == [
        {"Hall": ["1.1.1"], "Bath": ["1.2.1", "1.2.2"]},
        {"Hall": ["1.1.2"], "Bath": ["1.3.0", "1.3.1"]},
    ]


def test_two_copies_at_once(proj: ProjectService) -> None:
    house, _rooms = _house(proj)
    assert _paste(proj, "space", [house], PasteTarget("space", None), 2) == []
    assert _copies(proj, "House", house) == [
        {"Hall": [f"1.1.{number}"], "Bath": [f"1.2.{number}"]} for number in (1, 2)
    ]


def test_a_device_added_later_goes_where_the_copies_are(proj: ProjectService) -> None:
    house, _rooms = _house(proj)
    (copy,) = proj.paste("space", [house], PasteTarget("space", None), PasteOptions())
    pid = proj._pid
    assert pid is not None
    floors = next(s for s in proj.get_space_tree() if s.id == copy).children
    rooms = [room for floor in floors for room in floor.children]
    assert {room.name for room in rooms} == {"Hall", "Bath"}
    for room in rooms:
        (device,) = room.devices
        current = proj._svc.current_line_segment(pid, room.id)
        assert proj.device_segments()[device.id] == current
