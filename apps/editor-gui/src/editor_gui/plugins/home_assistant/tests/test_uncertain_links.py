"""Floors, areas and entities of Home Assistant that can be those of another room or function:
functions are remembered there by their number in the project, which reading the project in again
gives anew, as were floors and rooms by earlier versions of the editor (those here; for lasting
links see ``test_lasting_links.py``). Nothing is done for them by default, and the windows say
what is unclear."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Any, cast

import pytest

from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.window_support import (
    _applied,
    _Env,
    _id,
    window_env,
)
from editor_gui.strings import S as app_strings
from xknxeditor.home_assistant.areas import AreaState
from xknxeditor.home_assistant.imports import HomeAssistantSpace
from xknxeditor.home_assistant.service import CREATED_BY
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.project_model import function_identifier


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    with window_env(tmp_path, monkeypatch) as env:
        yield env


@dataclass(frozen=True)
class _Suggested:
    function: int
    key: str
    platform: str
    # Its configuration as suggested, and with another secondary address.
    before: dict[str, Any]
    after: dict[str, Any]


class _Home:
    """What Home Assistant made of the project ``env``: its floors, areas and entities, and which
    space or function each was made from. ``take`` makes what the project has now, as an earlier
    version of the editor had it linked."""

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
            self.links[row.planned.old_key] = ha_id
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
    assert {(r.state, r.old_link) for r in rows} == {(AreaState.MATCH, True)}
    (bath,) = (r.planned.space_id for r in rows if r.planned.name == "Bath")
    env.project.remove_space(bath)
    _read_in_again(env, tmp_path / "once.xknx", tmp_path / "twice.xknx")
    home.report()
    yield home


def test_no_area_is_renamed_by_default_after_reading_the_project_in_again(
    env: _Env,
    read_in_again: _Home,
) -> None:
    # Rooms have got the numbers, and with them the links, of others. All find theirs by its name.
    links = read_in_again.links
    rows = env.service.area_rows()
    assert {r.state for r in rows} == {AreaState.MATCH}
    others = [r for r in rows if links.get(r.planned.old_key) != r.planned.name.lower()]
    assert len(others) >= 2
    # But not one that was renamed too.
    env.project.rename_space(others[0].planned.space_id, "Studio")
    wrong = [r for r in env.service.area_rows() if r.state is AreaState.RENAMED]
    assert [r.planned.name for r in wrong] == ["Studio"]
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


def test_an_area_is_ticked_for_one_room_only(env: _Env) -> None:
    first, second = env.space("Room", "Kitchen"), env.space("Room", "Kitchen")
    lamp = env.light(second, "Lamp", 0x0901)
    env.connect()
    screen = env.screen
    screen.choose_in_menu(S.MENU_AREAS)
    # Home Assistant has none yet, has one, and has one that is linked.
    area = {"area_id": "kitchen", "name": "Kitchen"}
    env.report("areas", floors=[], areas=[], links={})
    assert screen.ticked() == {first}
    env.report("areas", floors=[], areas=[area], links={})
    assert screen.ticked() == {first}
    assert S.AREAS_UNCLEAR_NAME in screen.rows[second]
    assert S.AREAS_UNCLEAR_NAME not in screen.rows[first]
    # That hint is about links which are not certain.
    assert not env.shows(S.UNCLEAR_HINT)
    screen.click(S.BTN_APPLY)
    assert _applied(env.sent[0]) == {first}
    env.answer(changed=1)
    env.report("areas", floors=[], areas=[area], links={first: "kitchen"})
    assert screen.ticked() == set()
    assert S.AREAS_UNCLEAR_NAME in screen.rows[second]
    # An entity of the second room does not go into the area of the first.
    (row,) = env.service.entity_rows()
    assert (row.candidate.key, row.area_id) == (lamp, None)
    # The user can still let both share it.
    screen.tick(second)
    screen.click(S.BTN_APPLY)
    assert _applied(env.sent[-1]) == {second}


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
    env.report(
        "areas", floors=[], areas=areas, links={f"{env.guid}:{_id(kitchen)}": "hall"}
    )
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
    assert areas() == {"Hall": "match", "Bath": "new"}
    assert created() == {"Spot": None}
    assert [o.entity_id for o in env.service.orphans()] == ["light.lamp"]

    # Undone up to where they were: linked as before.
    while "Kitchen" not in areas():
        assert env.project.undo()
    assert areas() == {"Hall": "match", "Kitchen": "match"}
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


def test_a_new_function_on_a_renamed_floor_is_chosen(env: _Env) -> None:
    floor = env.space("Floor", "Ground")
    home = _Home(env)
    home.take()
    env.project.rename_space(_id(floor), "Attic")
    lamp = env.light(floor, "Lamp", 0x0901)
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={lamp: None})
    # A floor is no area: there is none that could be the wrong one.
    assert env.screen.ticked() == {lamp}
    assert S.ENTITIES_UNCLEAR_AREA not in env.screen.rows[lamp]


# The time of the last change of the project held, another one each time.
_seconds = count(1)


def _ga(write: str | None, state: str | None) -> dict[str, Any]:
    return {"write": write, "state": state, "passive": []}


# What the KNX integration suggests, by platform: before and after a secondary address changed.
_LIGHT = (
    {"ga_switch": _ga("2/1/20", "2/0/20")},
    {"ga_switch": _ga("2/1/20", "2/0/21")},
)
# The operating mode, written too, comes first.
_HEATING = tuple(
    {
        "ga_operation_mode": _ga("3/0/5", "3/0/5"),
        "ga_temperature_current": _ga(None, current),
        "target_temperature": {"ga_temperature_target": _ga("3/1/20", "3/1/20")},
    }
    for current in ("3/0/20", "3/0/21")
)


def _suggest(env: _Env, functions: dict[int, tuple[str, dict[str, Any]]]) -> None:
    """The KNX integration's suggestions, {function id: (platform, configuration)}, with the
    addresses of each sorted as text, as it gives them."""

    def addresses(config: dict[str, Any]) -> set[str]:
        found: set[str] = set()
        for value in config.values():
            if isinstance(value, dict):
                found |= addresses(cast("dict[str, Any]", value))
            elif isinstance(value, str):
                found.add(value)
        return found

    known = {ga.address for ga in env.project.group_addresses}
    for address in set().union(*(addresses(c) for _p, c in functions.values())):
        if address not in known:
            main, middle, sub = (int(n) for n in address.split("/"))
            env.project.create_group_address_value(
                main << 11 | middle << 8 | sub, address
            )
    ids = {
        f.id: function_identifier(f.source_id, f.id)
        for room in env.project.get_space_tree()[0].children
        for f in room.functions
    }
    suggestions = [
        {
            "id": f"fn_{ids[function]}",
            "suggested_name": f"{platform}{function}",
            "platform_options": [platform],
            "suggestions": {
                platform: {
                    "knx": knx,
                    "matched_group_addresses": [
                        {"address": a} for a in sorted(addresses(knx))
                    ],
                    "unmatched": [],
                }
            },
        }
        for function, (platform, knx) in functions.items()
    ]
    # A state of the project not asked about yet.
    second = next(_seconds)
    held = {
        "name": "House",
        "guid": env.guid,
        "created_by": CREATED_BY,
        "last_modified": f"2026-12-26T10:{second // 60:02}:{second % 60:02}Z",
    }
    env.report("knx", loaded=True, project=held, function_suggestions=True)
    (request,) = [m for m in env.link.sent if m["type"] == "function_suggestions"][-1:]
    env.report(
        "result", id=request["id"], error=None, suggestions=suggestions, hints={}
    )
    assert env.service.uses_function_suggestions


@pytest.fixture(params=[("light", _LIGHT), ("climate", _HEATING)], ids=lambda p: p[0])
def suggested(env: _Env, request: pytest.FixtureRequest) -> Iterator[_Suggested]:
    """A function with an entity made from the KNX integration's suggestion."""
    platform, (before, after) = request.param
    env.service.set_auto_update(False)
    function = env.project.create_function(
        _id(env.space("Room", "Kitchen")),
        "FT-1" if platform == "light" else "FT-9",
        "Function",
    )
    assert function is not None
    _suggest(env, {function: (platform, before)})
    (row,) = env.service.entity_rows()
    # The first address is not the one it is known by.
    assert row.candidate.group_addresses[0] in ("2/0/20", "3/0/20")
    yield _Suggested(function, row.candidate.key, platform, before, after)


def test_a_suggested_entity_with_another_secondary_address_is_updated(
    env: _Env, suggested: _Suggested
) -> None:
    key, entity = suggested.key, "x.entity"
    env.report("entity_links", links={key: entity}, configs={entity: suggested.before})
    _suggest(env, {suggested.function: (suggested.platform, suggested.after)})
    screen = env.screen
    screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={key: None})
    assert screen.ticked() == {key}
    assert S.ENTITIES_CHANGED.format(entity=entity) in screen.rows[key]
    screen.click(S.BTN_APPLY)
    message = env.sent[-1]
    assert message["type"] == "update_entities"
    assert message["entities"] == [{"key": key, "knx": suggested.after}]


def test_a_suggested_entity_of_another_function_is_still_unclear(
    env: _Env, suggested: _Suggested
) -> None:
    """It writes to none of the function's own addresses, but reads one of them."""
    (candidate,) = (r.candidate for r in env.service.entity_rows())
    reads = candidate.group_addresses[0]
    other = {"ga_switch": _ga("7/0/1", reads)}
    # The operating mode can be common to several heatings.
    other["ga_operation_mode"] = _ga("3/0/5", "3/0/5")
    env.report(
        "entity_links", links={suggested.key: "x.entity"}, configs={"x.entity": other}
    )
    (row,) = env.service.entity_rows()
    assert (row.changed, row.unclear) == (True, "link")


def test_a_left_over_entity_names_the_suggested_function_that_needs_it(
    env: _Env, suggested: _Suggested
) -> None:
    env.report(
        "entity_links",
        links={f"{env.guid}:function:{suggested.function + 800}": "x.entity"},
        configs={"x.entity": suggested.before},
    )
    (row,) = env.service.entity_rows()
    (orphan,) = env.service.orphans()
    assert orphan.functions == (row.candidate.path,)
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    assert env.shows(
        S.ENTITIES_ORPHAN_IN_USE.format(entity="x.entity", functions=row.candidate.path)
    )


def _uses(env: _Env, usage: dict[str, list[str]]) -> None:
    """The entities Home Assistant has on each group address (as printed)."""
    raw = {ga.address: ga.raw for ga in env.project.group_addresses}
    env.report(
        "usage",
        group_addresses={
            str(raw[address]): {
                "users": [{"kind": "entity", "entity_id": e} for e in entities]
            }
            for address, entities in usage.items()
        },
    )


def test_a_suggested_function_gets_no_second_entity_on_its_main_address(
    env: _Env, suggested: _Suggested
) -> None:
    """An entity added before by hand; the project was read in again with another status, or
    room temperature, which is sorted first."""
    _suggest(env, {suggested.function: (suggested.platform, suggested.after)})
    main = "2/1/20" if suggested.platform == "light" else "3/1/20"
    _uses(env, {main: ["x.by_hand"]})
    screen = env.screen
    screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={suggested.key: None})
    assert screen.ticked() == set()
    shown = S.ENTITIES_EXISTING.format(entities="x.by_hand")
    assert shown in screen.rows[suggested.key]
    sent = len(env.sent)
    screen.click(S.BTN_APPLY)
    assert env.sent[sent:] == []


def test_an_entity_on_a_secondary_address_is_not_that_of_the_suggested_function(
    env: _Env, suggested: _Suggested
) -> None:
    """Such as a sensor of the room temperature, which is sorted first."""
    (row,) = env.service.entity_rows()
    _uses(env, {row.candidate.group_addresses[0]: ["sensor.other"]})
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={suggested.key: None})
    (row,) = env.service.entity_rows()
    assert row.existing == ()
    assert env.screen.ticked() == {suggested.key}


def test_the_entity_of_a_function_on_a_floor_gets_no_area(env: _Env) -> None:
    floor = env.space("Floor", "Ground")
    kitchen = env.space("Room", "Kitchen", _id(floor))
    hall, spot = env.light(floor, "Hall", 0x0901), env.light(kitchen, "Spot", 0x0902)
    env.connect()
    env.report(
        "areas",
        floors=[{"floor_id": "ground", "name": "Ground"}],
        areas=[{"area_id": "kitchen", "name": "Kitchen"}],
        links={floor: "ground", kitchen: "kitchen"},
    )
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={hall: None, spot: None})
    env.screen.click(S.BTN_APPLY)
    (message,) = env.sent
    areas = {e["key"]: e["area_id"] for e in message["entities"]}
    assert areas == {hall: None, spot: "kitchen"}


def test_an_entity_is_not_put_into_an_area_that_is_gone(env: _Env) -> None:
    kitchen = env.space("Room", "Kitchen")
    env.light(kitchen, "Spot", 0x0901)
    env.connect()
    env.report("areas", floors=[], areas=[], links={kitchen: "kitchen"})
    (row,) = env.service.entity_rows()
    assert row.area_id is None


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
