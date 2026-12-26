"""Floors, areas and entities of Home Assistant that can be those of another room or function:
rooms and functions are remembered there by their number in the project, which reading the project
in again gives anew. Nothing is done for them by default, and the windows say what is unclear."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.home_assistant.areas import AreaState
from editor_gui.plugins.home_assistant.imports import HomeAssistantSpace
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.test_window import (
    _applied,  # pyright: ignore[reportPrivateUsage]
    _Env,  # pyright: ignore[reportPrivateUsage]
    _id,  # pyright: ignore[reportPrivateUsage]
    window_env,
)
from editor_gui.strings import S as app_strings
from xknxeditor.proj.core.knxproj_export import export_knxproj


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    with window_env(tmp_path, monkeypatch) as env:
        yield env


class _Home:
    """What Home Assistant made of the project ``env``: its floors, areas and entities, and which
    space or function each was made from. ``take`` makes what the project has now."""

    def __init__(self, env: _Env) -> None:
        self.env = env
        self.floors: list[dict[str, Any]] = []
        self.areas: list[dict[str, Any]] = []
        self.links: dict[str, str] = {}
        self.entities: dict[str, str] = {}
        self.configs: dict[str, dict[str, Any]] = {}

    def take(self) -> None:
        self.env.connect()
        for row in self.env.service.area_rows():
            name = row.planned.name
            ha_id = name.lower()
            if row.planned.kind == "floor":
                self.floors.append({"floor_id": ha_id, "name": name})
            else:
                self.areas.append({"area_id": ha_id, "name": name})
            self.links[row.planned.key] = ha_id
        for row in self.env.service.entity_rows():
            entity_id = f"light.{row.candidate.name.lower()}"
            self.entities[row.candidate.key] = entity_id
            self.configs[entity_id] = row.candidate.knx
        self.report()

    def report(self) -> None:
        self.env.report("areas", floors=self.floors, areas=self.areas, links=self.links)
        self.env.report("entity_links", links=self.entities, configs=self.configs)


def _read_in_again(env: _Env, path: Path, again: Path) -> None:
    """Export the project as .knxproj and open that, as after a change in ETS."""
    env.project.close()
    export_knxproj(path, path.with_suffix(".knxproj"))
    env.project.import_knxproj(path.with_suffix(".knxproj"), again)
    assert env.service.project_guid() == env.guid
    env.connect()


@pytest.fixture
def read_in_again(env: _Env, tmp_path: Path) -> Iterator[_Home]:
    """Rooms with a light each on two floors, from a .knxproj, in Home Assistant; then the first
    room is removed, and the project read in again."""
    up, down = env.space("Floor", "Up"), env.space("Floor", "Down")
    for i, (name, floor) in enumerate(
        (("Bath", up), ("Kitchen", down), ("Office", up), ("Hall", down), ("Bed", up))
    ):
        env.light(env.space("Room", name, _id(floor)), f"{name}Lamp", 0x0901 + i)
    _read_in_again(env, tmp_path / "p.xknx", tmp_path / "once.xknx")
    home = _Home(env)
    home.take()
    rows = env.service.area_rows()
    assert {r.state for r in rows} == {AreaState.LINKED}
    (bath,) = (r.planned.space_id for r in rows if r.planned.name == "Bath")
    env.project.remove_space(bath)
    _read_in_again(env, tmp_path / "once.xknx", tmp_path / "twice.xknx")
    home.report()
    yield home


def test_no_area_is_renamed_by_default_after_reading_the_project_in_again(
    env: _Env,
    read_in_again: _Home,
) -> None:
    wrong = [r for r in env.service.area_rows() if r.state is AreaState.RENAMED]
    # Rooms have got the numbers, and with them the areas, of others.
    assert len(wrong) >= 2
    # Those linked to nothing find theirs by its name.
    found = {
        r.planned.key: r.current_name
        for r in env.service.area_rows()
        if r.state is AreaState.MATCH
    }
    screen = env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    assert screen.ticked() == set(found)
    for key in found:
        screen.tick(key)
    for row in wrong:
        text = S.AREAS_RENAMED.format(name=row.current_name)
        assert text in screen.rows[row.planned.key]
    assert env.shows(S.UNCLEAR_HINT)
    screen.click(S.BTN_APPLY)
    assert env.sent == []
    # The user can still choose one.
    screen.tick(wrong[0].planned.key)
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert _applied(message) == {wrong[0].planned.key}


def test_no_entity_gets_another_ones_addresses_by_default_after_reading_in_again(
    env: _Env,
    read_in_again: _Home,
) -> None:
    wrong = [r for r in env.service.entity_rows() if r.changed]
    assert len(wrong) >= 2
    assert {r.unclear for r in wrong} == {"link"}
    screen = env.screen
    screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={r.candidate.key: None for r in env.service.entity_rows()})
    assert screen.ticked() == set()
    for row in wrong:
        text = S.ENTITIES_UNCLEAR.format(entity=row.created)
        assert text in screen.rows[row.candidate.key]
    assert env.shows(S.UNCLEAR_HINT)
    screen.click(S.BTN_APPLY)
    assert env.sent == []
    screen.tick(wrong[0].candidate.key)
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert [e["key"] for e in message["entities"]] == [wrong[0].candidate.key]


def test_an_entity_with_the_functions_main_address_still_follows_it(
    env: _Env,
) -> None:
    kitchen = env.space("Room", "Kitchen")
    lamp = env.light(kitchen, "Lamp", 0x0901)
    other = env.light(kitchen, "Other", 0x0902)
    home = _Home(env)
    home.take()
    state = env.project.create_group_address_value(0x0A01, "Lamp state")
    assert state is not None
    env.project.add_function_group_address(_id(lamp), state, "InfoOnOff")
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={lamp: None, other: None})
    assert env.screen.ticked() == {lamp}
    changed = S.ENTITIES_CHANGED.format(entity="light.lamp")
    assert changed in env.screen.rows[lamp]
    assert not env.shows(S.UNCLEAR_HINT)

    # Another function with the same main address: it could be that one's entity.
    twin = env.project.create_function(_id(kitchen), "FT-1", "Twin")
    (main,) = (g.id for g in env.project.group_addresses if g.raw == 0x0901)
    assert twin is not None
    env.project.add_function_group_address(twin, main, "SwitchOnOff")
    assert lamp not in env.screen.ticked()
    assert S.ENTITIES_UNCLEAR.format(entity="light.lamp") in env.screen.rows[lamp]


def test_an_unclear_entity_of_devices_not_downloaded_says_both(
    env: _Env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lamp = env.light(env.space("Room", "Kitchen"), "Lamp", 0x0901)
    home = _Home(env)
    home.take()
    home.configs["light.lamp"] = {"ga_switch": {"write": "7/0/1", "state": None}}
    home.report()
    monkeypatch.setattr(env.service, "downloaded", lambda _ids: False)
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={lamp: None})
    texts = env.screen.rows[lamp]
    assert S.ENTITIES_UNCLEAR.format(entity="light.lamp") in texts
    assert S.ENTITIES_CHANGED_WAIT in texts


def test_nothing_new_goes_to_an_unclear_floor_or_area_by_default(
    env: _Env,
) -> None:
    floor = env.space("Floor", "Ground")
    kitchen = env.space("Room", "Kitchen", _id(floor))
    home = _Home(env)
    home.take()
    # Both can be those of others now.
    env.project.rename_space(_id(floor), "Attic")
    env.project.rename_space(_id(kitchen), "Studio")
    bath, garage = env.space("Room", "Bath", _id(floor)), env.space("Room", "Garage")
    lamp, light = env.light(kitchen, "Lamp", 0x0901), env.light(garage, "Light", 0x0902)
    screen = env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    assert screen.ticked() == {garage}
    assert S.AREAS_UNCLEAR_FLOOR in screen.rows[bath]
    assert S.AREAS_UNCLEAR_FLOOR not in screen.rows[garage]
    screen.click(app_strings.BTN_CLOSE)
    screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={lamp: None, light: None})
    assert screen.ticked() == {light}
    assert S.ENTITIES_UNCLEAR_AREA in screen.rows[lamp]
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert [e["key"] for e in message["entities"]] == [light]


def test_a_choice_made_before_it_became_unclear_does_not_count(
    env: _Env,
) -> None:
    kitchen, bath = env.space("Room", "Kitchen"), env.space("Room", "Bath")
    env.connect()
    env.screen.choose_in_menu(S.MENU_AREAS)
    # Home Assistant has not told its areas yet: both look new.
    assert env.screen.ticked() == {kitchen, bath}
    env.screen.tick(kitchen)
    env.screen.tick(kitchen)
    areas = [{"area_id": "hall", "name": "Hall"}]
    env.report("areas", floors=[], areas=areas, links={kitchen: "hall"})
    assert env.screen.ticked() == {bath}


def test_a_new_room_or_function_does_not_take_over_those_of_a_removed_one(
    env: _Env,
) -> None:
    hall = env.space("Room", "Hall")
    kitchen = env.space("Room", "Kitchen")
    lamp = env.light(hall, "Lamp", 0x0901)
    home = _Home(env)
    home.take()

    def areas() -> dict[str, str]:
        rows = env.service.area_rows()
        return {r.planned.name: r.state.value for r in rows}

    def created() -> dict[str, str | None]:
        return {r.candidate.name: r.created for r in env.service.entity_rows()}

    # The ones added last.
    env.project.remove_space(_id(kitchen))
    env.project.remove_function(_id(lamp))
    env.space("Room", "Bath")
    env.light(hall, "Spot", 0x0902)
    assert areas() == {"Hall": "linked", "Bath": "new"}
    assert created() == {"Spot": None}
    assert [o.entity_id for o in env.service.orphans()] == ["light.lamp"]

    # Undone up to where they were: linked as before.
    while "Kitchen" not in areas():
        assert env.project.undo()
    assert areas() == {"Hall": "linked", "Kitchen": "linked"}
    assert created() == {"Lamp": "light.lamp"}
    assert env.service.orphans() == []


def test_entities_listed_as_left_over_can_still_be_needed(
    env: _Env,
) -> None:
    lamp = env.light(env.space("Room", "Kitchen"), "Lamp", 0x0901)
    home = _Home(env)
    home.take()
    # The function's entity is linked to a number it no longer has.
    home.entities = {f"{env.guid}:function:{_id(lamp) + 800}": "light.lamp"}
    home.entities[f"{env.guid}:function:{_id(lamp) + 801}"] = "light.gone"
    home.configs["light.gone"] = {"ga_switch": {"write": "7/0/1", "state": "1/1/1"}}
    home.report()
    (path,) = (r.candidate.path for r in env.service.entity_rows())
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    assert env.shows(S.ENTITIES_ORPHANS_HINT)
    assert env.shows(
        S.ENTITIES_ORPHAN_IN_USE.format(entity="light.lamp", functions=path)
    )
    in_use = {o.entity_id: o.functions for o in env.service.orphans()}
    assert in_use == {"light.lamp": (path,), "light.gone": ()}
    assert not any(on for (_, label), on in env.screen.ticks.items() if "." in label)


def test_an_area_is_not_added_to_a_floor_that_is_unclear(
    env: _Env,
) -> None:
    up, down = env.space("Floor", "Up"), env.space("Floor", "Down")
    home = _Home(env)
    home.take()
    env.project.rename_space(_id(up), "Attic")
    spaces = [
        HomeAssistantSpace("area", "bath", "Bath", floor_id="up"),
        HomeAssistantSpace("area", "store", "Store", floor_id="down"),
    ]
    assert env.service.add_spaces(spaces) == 2
    building = env.spaces()[0][2]
    added = [s for s in env.spaces() if s[1] == "Room"]
    assert sorted(added) == sorted(
        [(building, "Room", "Bath"), ("Down", "Room", "Store")]
    )
    assert _id(down)
