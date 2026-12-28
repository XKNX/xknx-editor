"""Floors and areas of Home Assistant stay with the floor or room they were made from: also after
the project was exported, changed and read in again."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.window_support import (
    _Env,
    _id,
    window_env,
)
from editor_gui.strings import S as app_strings
from xknxeditor.app.integrations.home_assistant.areas import AreaState
from xknxeditor.app.integrations.home_assistant.imports import HomeAssistantSpace
from xknxeditor.app.integrations.home_assistant.tests.service_support import _Areas  # pyright: ignore[reportPrivateUsage]
from xknxeditor.proj.core.knxproj_export import export_knxproj


class _House:
    """The project ``env`` and Home Assistant, which does what it is sent."""

    def __init__(self, env: _Env, folder: Path) -> None:
        self.env = env
        self.home = _Areas()
        self._folder = folder
        self._file = folder / "p.xknx"
        self._read = 0
        env.connect()
        self.report()

    def report(self) -> None:
        self.env.report("areas", **self.home.report())

    def apply(self) -> int:
        """Floors and Areas…, Apply with what is ticked by itself; returns how many Home
        Assistant changed, as the window tells it."""
        screen = self.env.screen
        screen.choose_in_menu(S.MENU_AREAS)
        screen.click(S.BTN_APPLY)
        return self.answer()

    def answer(self) -> int:
        self.env.told.clear()
        changed = self.home.apply(self.env.sent[-1])
        self.report()
        self.env.answer(error=None, changed=changed)
        (told,) = self.env.told
        if ("", app_strings.BTN_CLOSE) in self.env.screen.rects:
            self.env.screen.click(app_strings.BTN_CLOSE)
        return int(told.rpartition(" ")[2])

    def room(self, name: str) -> int:
        """The row number of a floor or room."""
        (space_id,) = (
            r.planned.space_id
            for r in self.env.service.area_rows()
            if r.planned.name == name
        )
        return space_id

    def states(self) -> dict[str, tuple[str, str | None]]:
        rows = self.env.service.area_rows()
        return {r.planned.name: (r.state.value, r.unclear) for r in rows}

    def read_in_again(self) -> None:
        """Export the project and open the .knxproj, as after a change in ETS."""
        self._read += 1
        self.env.project.close()
        export = self._folder / f"{self._read}.knxproj"
        export_knxproj(self._file, export)
        self._file = self._folder / f"{self._read}.xknx"
        self.env.project.import_knxproj(export, self._file)
        assert self.env.service.project_guid() == self.env.guid
        self.env.connect()
        self.report()

    def edit_file(self, *statements: str) -> None:
        """Change the project file past the editor."""
        self.env.project.close()
        db = sqlite3.connect(self._file)
        for statement in statements:
            db.execute(statement)
        db.commit()
        db.close()
        self.env.project.open(self._file)
        self.env.connect()
        self.report()


@pytest.fixture
def house(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_House]:
    with window_env(tmp_path, monkeypatch) as env:
        up, down = env.space("Floor", "Up"), env.space("Floor", "Down")
        # In turn, so that reading the project in gives them other row numbers.
        for name, floor in (
            ("Bath", up),
            ("Kitchen", down),
            ("Office", up),
            ("Hall", down),
        ):
            env.space("Room", name, _id(floor))
        yield _House(env, tmp_path)


_FLOORS = {"Bath": "Up", "Office": "Up", "Kitchen": "Down", "Hall": "Down"}


def _nothing(_house: _House) -> None:
    pass


def _remove(house: _House) -> None:
    house.env.project.remove_space(house.room("Bath"))


def _remove_and_add(house: _House) -> None:
    house.env.project.remove_space(house.room("Hall"))
    house.env.space("Room", "Attic", house.room("Up"))


def _move(house: _House) -> None:
    house.env.project.move_space(house.room("Bath"), house.room("Down"))


@pytest.mark.parametrize(
    ("change", "gone", "new"),
    [
        (_nothing, set[str](), set[str]()),
        (_remove, {"Bath"}, set[str]()),
        (_remove_and_add, {"Hall"}, {"Attic"}),
        (_move, set[str](), set[str]()),
    ],
)
def test_each_area_stays_with_its_room(
    house: _House, change: Callable[[_House], None], gone: set[str], new: set[str]
) -> None:
    assert house.apply() == 6
    assert house.home.names() == _FLOORS
    numbers = {name: house.room(name) for name in house.states()}
    change(house)
    # Twice: a room added since has its number in the first file already.
    for _ in range(2):
        house.read_in_again()
        states = house.states()
        assert set(states) == {*_FLOORS, "Up", "Down"} - gone | new
        assert {name for name, state in states.items() if state[0] == "new"} == new
        assert {s for n, s in states.items() if n not in new} == {("linked", None)}
    # Else this would not show anything.
    assert any(house.room(n) != number for n, number in numbers.items() if n in states)


def test_a_renamed_room_renames_its_area(house: _House) -> None:
    house.apply()
    house.env.project.rename_space(house.room("Office"), "Studio")
    house.env.project.rename_space(house.room("Up"), "First Floor")
    house.env.space("Room", "Sauna", house.room("First Floor"))
    house.read_in_again()
    screen = house.env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    shown = [text for texts in screen.rows.values() for text in texts]
    assert S.AREAS_RENAME.format(name="Office") in shown
    assert S.AREAS_RENAME.format(name="Up") in shown
    assert not house.env.shows(S.UNCLEAR_HINT)
    assert len(screen.ticked()) == 3
    screen.click(S.BTN_APPLY)
    assert house.answer() == 3
    assert house.home.names() == {
        "Bath": "First Floor",
        "Studio": "First Floor",
        "Sauna": "First Floor",
        "Kitchen": "Down",
        "Hall": "Down",
    }


def _linked_by_an_earlier_version(house: _House, *, numbers: bool) -> None:
    """All floors and rooms linked by their row numbers; without ``numbers`` the project has no
    lasting ones either."""
    house.apply()
    house.home.links = {
        r.planned.old_key: house.home.links[r.planned.key]
        for r in house.env.service.area_rows()
    }
    house.report()
    if not numbers:
        house.edit_file(
            "UPDATE spaces SET puid = NULL", "UPDATE projects SET last_used_puid = NULL"
        )


@pytest.mark.parametrize("numbers", [True, False])
def test_links_of_an_earlier_version_are_taken_over(
    house: _House, numbers: bool
) -> None:
    _linked_by_an_earlier_version(house, numbers=numbers)
    assert set(house.states().values()) == {("match", None)}
    # Entities still go to the areas.
    lamp = house.env.light(str(house.room("Bath")), "Lamp", 0x0901)
    (row,) = house.env.service.entity_rows()
    assert (row.candidate.key, row.unclear) == (lamp, None)
    assert row.area_id is not None and row.area_id.startswith("bath")

    assert house.apply() == 6
    assert house.home.names() == _FLOORS
    assert set(house.states().values()) == {("linked", None)}
    # They last now.
    house.env.project.rename_space(house.room("Office"), "Studio")
    house.read_in_again()
    assert house.states()["Studio"] == ("renamed", None)


def test_an_uncertain_link_of_an_earlier_version_stays_unclear(house: _House) -> None:
    _linked_by_an_earlier_version(house, numbers=False)
    office = house.room("Office")
    house.env.project.rename_space(office, "Studio")
    assert house.states()["Studio"] == ("renamed", "link")
    # Not by itself, but when the user says it is the right one.
    house.apply()
    assert house.states()["Studio"] == ("renamed", "link")
    assert "Studio" not in house.home.names()
    screen = house.env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    (key,) = (r.planned.key for r in house.env.service.area_rows() if r.unclear)
    screen.tick(key)
    screen.click(S.BTN_APPLY)
    assert house.answer() == 1
    assert "Office" not in house.home.names()
    assert house.states()["Studio"] == ("linked", None)


def test_a_single_room_without_a_number_goes_on_its_linked_floor(house: _House) -> None:
    _linked_by_an_earlier_version(house, numbers=False)
    house.env.space("Room", "Attic", house.room("Up"))
    rows = [r for r in house.env.service.area_rows() if r.planned.name == "Attic"]
    assert house.env.service.apply_areas(rows)
    assert house.answer() == 1
    assert house.home.names()["Attic"] == "Up"


def test_a_room_that_became_a_floor_is_unclear(house: _House) -> None:
    house.apply()
    space_id = house.room("Hall")
    house.edit_file(f"UPDATE spaces SET space_type = 'Floor' WHERE id = {space_id}")
    assert house.states()["Hall"] == ("new", "link")
    screen = house.env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    assert screen.ticked() == set()
    assert S.AREAS_OTHER_KIND in [t for texts in screen.rows.values() for t in texts]


def test_a_room_made_from_an_area_stays_with_it(house: _House) -> None:
    house.apply()
    home = house.home
    home.areas["pool"] = {"area_id": "pool", "name": "Pool", "floor_id": None}
    house.report()
    up = next(f for f in home.floors if home.floors[f]["name"] == "Up")
    assert house.env.service.add_spaces(
        [HomeAssistantSpace("area", "pool", "Pool", floor_id=up)]
    )
    house.answer()
    house.read_in_again()
    house.env.project.rename_space(house.room("Pool"), "Sauna")
    (row,) = (
        r for r in house.env.service.area_rows() if r.state is not AreaState.LINKED
    )
    assert (row.current_name, row.unclear, row.linked_id) == ("Pool", None, "pool")
