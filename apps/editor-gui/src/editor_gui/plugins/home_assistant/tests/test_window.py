"""The Home Assistant menu and its windows: exactly what the user ticked or chose is sent to Home
Assistant or taken over into the project, and nothing before they press the button for it. The
project, the service and the windows are the real ones, the integration is replaced."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.screen import Screen
from editor_gui.plugins.home_assistant.tests.window_support import (
    _applied,
    _Env,
    _id,
    window_env,
)
from editor_gui.strings import S as app_strings
from editor_gui.widgets.dialog import front_dialog, is_undoable
from xknxeditor.home_assistant.messages import S as M


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    with window_env(tmp_path, monkeypatch) as env:
        yield env


# --- entities ---


@pytest.fixture
def lights(env: _Env) -> dict[str, str]:
    """Lights by name: two new ones, one whose address an entity uses already, one with its
    entity, one Home Assistant does not take."""
    kitchen = env.space("Room", "Kitchen")
    names = ("Ceiling", "Wall", "Used", "Done", "Refused")
    keys = {n: env.light(kitchen, n, 0x0901 + i) for i, n in enumerate(names)}
    env.connect()
    user = {"kind": "entity", "entity_id": "light.old"}
    env.report("usage", group_addresses={str(0x0903): {"users": [user]}})
    env.report("entity_links", links={keys["Done"]: "light.done"})
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    assert env.screen.ticked() == set()
    assert S.ENTITIES_CHECKING in env.screen.rows[keys["Ceiling"]]
    checks = {key: None for key in keys.values()}
    env.answer(checks={**checks, keys["Refused"]: "no such platform"})
    return keys


def test_a_failed_check_says_why_and_is_repeated(env: _Env) -> None:
    key = env.light(env.space("Room", "Kitchen"), "Ceiling", 0x0901)

    def checks() -> int:
        env.screen.frames(5)
        return sum(m["type"] == "check_entities" for m in env.link.sent)

    env.connect()
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    failed = S.ENTITIES_CHECK_FAILED.format(error="KNX not loaded")
    env.answer(error="KNX not loaded")
    assert checks() == 1
    assert env.shows(failed)
    assert S.ENTITIES_NOT_CHECKED in env.screen.rows[key]

    env.screen.click(S.BTN_CHECK_AGAIN)
    assert checks() == 2 and not env.shows(failed)
    assert S.ENTITIES_CHECKING in env.screen.rows[key]
    env.answer(error="KNX not loaded")
    # Opening the window again asks again too.
    env.screen.click(app_strings.BTN_CLOSE)
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    assert checks() == 3
    env.answer(checks={key: None})
    assert not env.shows(failed) and S.AREAS_NEW in env.screen.rows[key]


def test_only_the_ticked_entities_are_created(
    env: _Env, lights: dict[str, str]
) -> None:
    screen = env.screen
    assert screen.ticked() == {lights["Ceiling"], lights["Wall"]}
    screen.tick(lights["Wall"])
    assert screen.ticked() == {lights["Ceiling"]}
    assert env.sent == []
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert message["type"] == "create_entities"
    assert [e["key"] for e in message["entities"]] == [lights["Ceiling"]]
    # What the user left out stays left out, also when Apply is pressed again.
    env.answer(created={lights["Ceiling"]: "light.ceiling"})
    env.report("entity_links", links={lights["Ceiling"]: "light.ceiling"})
    assert env.told == [S.ENTITIES_DONE.format(count=1)]
    assert lights["Wall"] not in screen.ticked()
    assert (
        S.ENTITIES_CREATED.format(entity="light.ceiling")
        in screen.rows[lights["Ceiling"]]
    )


def test_without_a_ticked_entity_nothing_is_created(
    env: _Env, lights: dict[str, str]
) -> None:
    env.screen.tick(lights["Ceiling"])
    env.screen.tick(lights["Wall"])
    env.screen.click(S.BTN_APPLY)
    assert env.sent == []


def test_existing_and_refused_entities_are_shown_and_not_created(
    env: _Env, lights: dict[str, str]
) -> None:
    rows = env.screen.rows
    assert S.ENTITIES_EXISTING.format(entities="light.old") in rows[lights["Used"]]
    assert S.ENTITIES_CREATED.format(entity="light.done") in rows[lights["Done"]]
    refused = S.ENTITIES_NOT_POSSIBLE.format(error="no such platform")
    assert refused in rows[lights["Refused"]]
    # Neither can be ticked.
    env.screen.tick(lights["Done"])
    env.screen.tick(lights["Refused"])
    assert env.screen.ticked() == {lights["Ceiling"], lights["Wall"]}
    env.screen.click(S.BTN_APPLY)
    (message,) = env.sent
    keys = [e["key"] for e in message["entities"]]
    assert keys == [lights["Ceiling"], lights["Wall"]]


def test_a_refused_creation_keeps_what_was_ticked_and_says_why(
    env: _Env, lights: dict[str, str]
) -> None:
    screen = env.screen
    screen.tick(lights["Wall"])
    screen.click(S.BTN_APPLY)
    env.answer(error="read only")
    assert env.shows(S.AREAS_FAILED.format(error="read only"))
    assert screen.ticked() == {lights["Ceiling"]}


def _stored(address: str) -> dict[str, Any]:
    return {"ga_switch": {"write": address, "state": None}}


def test_only_ticked_entities_get_their_new_addresses(env: _Env) -> None:
    kitchen = env.space("Room", "Kitchen")
    ceiling, wall, same = (
        env.light(kitchen, name, 0x0901 + i)
        for i, name in enumerate(("Ceiling", "Wall", "Same"))
    )
    env.connect()
    env.report(
        "entity_links",
        links={ceiling: "light.ceiling", wall: "light.wall", same: "light.same"},
        configs={
            "light.ceiling": _stored("7/0/1"),
            "light.wall": _stored("7/0/2"),
            "light.same": _stored("1/1/3"),
        },
    )
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    # Other main addresses: they can be those of other functions.
    unclear = S.ENTITIES_UNCLEAR.format(entity="light.ceiling")
    assert unclear in env.screen.rows[ceiling]
    assert env.screen.ticked() == set()
    env.screen.tick(ceiling)
    assert env.screen.ticked() == {ceiling}
    assert env.sent == []
    env.answer(checks={})
    env.screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert message["type"] == "update_entities"
    assert [e["key"] for e in message["entities"]] == [ceiling]
    assert message["entities"][0]["knx"]["ga_switch"]["write"] == "1/1/1"


def test_an_entity_waits_for_the_download_of_its_devices(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    ceiling = env.light(env.space("Room", "Kitchen"), "Ceiling", 0x0901)
    monkeypatch.setattr(env.service, "downloaded", lambda _ids: False)
    env.connect()
    env.report(
        "entity_links",
        links={ceiling: "light.ceiling"},
        configs={"light.ceiling": _stored("7/0/1")},
    )
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={ceiling: None})
    assert S.ENTITIES_CHANGED_WAIT in env.screen.rows[ceiling]
    assert env.screen.ticked() == set()
    env.screen.tick(ceiling)
    assert env.screen.ticked() == set()
    env.screen.click(S.BTN_APPLY)
    assert env.sent == []


def test_only_ticked_entities_of_removed_functions_are_removed(env: _Env) -> None:
    gone, kept = f"{env.guid}:function:801", f"{env.guid}:function:802"
    env.connect()
    env.report("entity_links", links={gone: "light.gone", kept: "light.kept"})
    screen = env.screen
    screen.choose_in_menu(S.MENU_ENTITIES)
    assert env.shows(S.ENTITIES_NONE)
    screen.click(S.BTN_APPLY)
    assert env.sent == []
    # A tick is forgotten when the window is closed: nothing is removed by default.
    screen.click("light.gone")
    assert screen.ticks["", "light.gone"]
    screen.click(app_strings.BTN_CLOSE)
    screen.choose_in_menu(S.MENU_ENTITIES)
    assert not screen.ticks["", "light.gone"]
    screen.click("light.gone")
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert (message["type"], message["keys"]) == ("delete_entities", [gone])
    env.answer(error="busy")
    assert env.shows(S.AREAS_FAILED.format(error="busy"))


# --- floors and areas ---


@pytest.fixture
def rooms(env: _Env) -> dict[str, str]:
    """Spaces by name: new in Home Assistant, there by name, linked, and linked with another
    name."""
    floor = env.space("Floor", "Ground")
    keys = {n: env.space("Room", n, _id(floor)) for n in ("New", "Bath", "Office")}
    keys["Hall"] = env.space("Corridor", "Hall", _id(floor))
    env.connect()
    env.report(
        "areas",
        floors=[],
        areas=[
            {"area_id": "bath", "name": "bath"},
            {"area_id": "office", "name": "Office"},
            {"area_id": "hall", "name": "Entrance"},
        ],
        links={
            keys["Office"]: "office",
            # By an earlier version of the editor.
            f"{env.guid}:{_id(keys['Hall'])}": "hall",
        },
    )
    env.screen.choose_in_menu(S.MENU_AREAS)
    return {"Ground": floor, **keys}


def test_only_the_ticked_floors_and_areas_are_applied(
    env: _Env, rooms: dict[str, str]
) -> None:
    screen = env.screen
    # Not the hall, whose link can be that of another space.
    assert screen.ticked() == {rooms[n] for n in ("Ground", "New", "Bath")}
    screen.tick(rooms["Hall"])
    screen.tick(rooms["Ground"])
    screen.tick(rooms["Bath"])
    assert env.sent == []
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert _applied(message) == {rooms["New"], rooms["Hall"]}
    # Not a second time while Home Assistant works on it.
    assert env.shows(S.AREAS_APPLYING)
    screen.click(S.BTN_APPLY)
    assert len(env.sent) == 1
    # The hall was linked by its lasting key first, then renamed: that counts once.
    env.answer(changed=3)
    assert env.told == [S.AREAS_APPLIED.format(count=2)]
    assert screen.ticked() == set()


def test_without_a_ticked_floor_or_area_nothing_is_applied(
    env: _Env, rooms: dict[str, str]
) -> None:
    for name in ("Ground", "New", "Bath"):
        env.screen.tick(rooms[name])
    env.screen.tick(rooms["New"])
    assert env.screen.ticked() == {rooms["New"]}
    env.screen.tick(rooms["New"])
    env.screen.click(S.BTN_APPLY)
    assert env.sent == []


def test_floors_and_areas_in_home_assistant_are_shown_as_such(
    env: _Env, rooms: dict[str, str]
) -> None:
    rows = env.screen.rows
    assert S.AREAS_NEW in rows[rooms["New"]]
    assert S.AREAS_MATCH.format(name="bath") in rows[rooms["Bath"]]
    assert S.AREAS_RENAMED.format(name="Entrance") in rows[rooms["Hall"]]
    assert S.AREAS_LINKED in rows[rooms["Office"]]
    # A linked one cannot be ticked.
    env.screen.tick(rooms["Office"])
    env.screen.click(S.BTN_APPLY)
    assert rooms["Office"] not in _applied(env.sent[0])


def test_refused_floors_and_areas_stay_ticked_and_home_assistant_says_why(
    env: _Env, rooms: dict[str, str]
) -> None:
    env.screen.tick(rooms["Ground"])
    before, ticked = env.project.state_key(), env.screen.ticked()
    env.screen.click(S.BTN_APPLY)
    env.answer(error="no permission")
    assert env.shows(S.AREAS_FAILED.format(error="no permission"))
    assert env.screen.ticked() == ticked
    assert env.told == []
    assert env.project.state_key() == before


# --- spaces from Home Assistant ---


@pytest.fixture
def home(env: _Env) -> None:
    """Home Assistant has two floors with an area each, an area on no floor, and one the project
    has."""
    env.space("Room", "Kitchen")
    env.connect()
    env.report(
        "areas",
        floors=[
            {"floor_id": "up", "name": "Upstairs", "level": 1},
            {"floor_id": "down", "name": "Cellar", "level": -1},
        ],
        areas=[
            {"area_id": "bath", "name": "Bath", "floor_id": "up"},
            {"area_id": "store", "name": "Store", "floor_id": "down"},
            {"area_id": "yard", "name": "Yard"},
            {"area_id": "kitchen", "name": "kitchen"},
        ],
        links={},
    )
    env.screen.choose_in_menu(S.MENU_AREAS)


@pytest.mark.usefixtures("home")
def test_only_the_ticked_spaces_are_taken_over_in_one_undo_step(env: _Env) -> None:
    screen = env.screen
    before = env.spaces()
    building = before[0][2]
    listed = {"up", "down", "bath", "store", "yard"}
    # Not the kitchen, which the project has.
    assert screen.ticked() & {*listed, "kitchen"} == listed
    screen.tick("down")
    screen.tick("yard")
    assert env.spaces() == before
    screen.click(S.BTN_ADD_TO_PROJECT)
    added = [space for space in env.spaces() if space not in before]
    assert sorted(added) == sorted(
        [
            (building, "Floor", "Upstairs"),
            ("Upstairs", "Room", "Bath"),
            # Its floor was left out.
            (building, "Room", "Store"),
        ]
    )
    assert env.told == [S.SPACES_ADDED.format(count=3)]
    # Linked to what they were made from, and nothing else applied.
    (message,) = env.sent
    assert {f["floor_id"] for f in message["floors"]} == {"up"}
    assert {a["area_id"] for a in message["areas"]} == {"bath", "store"}
    # What the user left out stays left out.
    assert not screen.ticked() & {"down", "yard"}
    env.answer(changed=3)
    screen.click(S.BTN_ADD_TO_PROJECT)
    assert len(env.spaces()) == len(before) + 3

    # In the open window too.
    assert is_undoable(front_dialog() or "")
    assert env.project.undo()
    assert env.spaces() == before


@pytest.mark.usefixtures("home")
def test_without_a_ticked_space_nothing_is_taken_over(env: _Env) -> None:
    before = env.project.state_key()
    for ha_id in ("up", "down", "bath", "store", "yard"):
        env.screen.tick(ha_id)
    env.screen.click(S.BTN_ADD_TO_PROJECT)
    assert env.project.state_key() == before
    assert env.sent == [] and env.told == []


@pytest.mark.usefixtures("home")
def test_spaces_go_into_the_chosen_building(env: _Env) -> None:
    env.project.create_space(None, "Building", "Garage")
    # Not the first one, which is chosen when the window opens.
    chosen = env.service.buildings()[1].name
    for ha_id in ("up", "down", "bath", "store"):
        env.screen.tick(ha_id)
    env.screen.choose("##building", chosen)
    env.screen.click(S.BTN_ADD_TO_PROJECT)
    assert [s for s in env.spaces() if s[2] == "Yard"] == [(chosen, "Room", "Yard")]


@pytest.mark.usefixtures("home")
def test_spaces_get_a_new_building_when_the_project_has_none(env: _Env) -> None:
    env.project.remove_space(env.building)
    assert env.shows(S.SPACES_NEW_BUILDING)
    env.screen.click(S.BTN_ADD_TO_PROJECT)
    buildings = [name for _, kind, name in env.spaces() if kind == "Building"]
    assert buildings == [M.DEFAULT_BUILDING]
    assert env.project.undo()
    assert env.spaces() == []


# --- group addresses from Home Assistant ---


@pytest.fixture
def used(env: _Env) -> None:
    """Home Assistant uses three group addresses, one of which the project has."""
    env.project.create_group_address_value(0x0901, "Mine")
    env.connect()

    def usage(name: str, dpt: str | None) -> dict[str, Any]:
        user = {"kind": "entity", "name": name, "entity_id": f"light.{name}"}
        return {"users": [user], "dpt": dpt}

    env.report(
        "usage",
        group_addresses={
            str(0x0901): usage("mine", "1.001"),
            str(0x0902): usage("lamp", "1.001"),
            str(0x0903): usage("heat", "9.001"),
            str(0x0904): usage("fan", None),
        },
    )
    env.screen.choose_in_menu(S.MENU_ADDRESSES)


@pytest.mark.usefixtures("used")
def test_only_the_ticked_group_addresses_are_taken_over_in_one_undo_step(
    env: _Env,
) -> None:
    screen = env.screen
    before = env.addresses()
    # Not the one the project has.
    assert screen.ticked() == {0x0902, 0x0903, 0x0904}
    assert screen.rows[0x0903] == ["1/1/3", "heat", "9.001", "light.heat"]
    screen.tick(0x0902)
    assert env.addresses() == before
    screen.click(S.BTN_ADD_TO_PROJECT)
    assert env.addresses() == [
        *before,
        (0x0903, "heat", "DPST-9-1"),
        (0x0904, "fan", None),
    ]
    assert env.told == [S.ADDRESSES_ADDED.format(count=2)]
    # What the user left out stays left out, also when the button is pressed again.
    assert screen.ticked() == set()
    screen.click(S.BTN_ADD_TO_PROJECT)
    assert len(env.addresses()) == len(before) + 2
    assert env.sent == []

    # In the open window too.
    assert is_undoable(front_dialog() or "")
    assert env.project.undo()
    assert env.addresses() == before


@pytest.mark.usefixtures("used")
def test_without_a_ticked_group_address_nothing_is_taken_over(env: _Env) -> None:
    before = env.project.state_key()
    for raw in (0x0902, 0x0903, 0x0904):
        env.screen.tick(raw)
    env.screen.click(S.BTN_ADD_TO_PROJECT)
    assert env.project.state_key() == before
    assert env.told == []


# --- the question whether to use the project ---


@pytest.mark.parametrize(
    ("held", "button"), [(None, S.BTN_USE), ("other", S.BTN_REPLACE)]
)
def test_yes_sends_the_project(env: _Env, held: str | None, button: str) -> None:
    env.connect(held=held)
    assert env.screen.dialog() == "home_assistant_question"
    env.screen.frames(20)
    assert env.sent == []
    env.screen.click(button)
    (message,) = env.sent
    assert message["type"] == "set_project"
    assert message["project"]["info"]["guid"] == env.guid
    assert env.screen.dialog() is None


@pytest.mark.parametrize(
    "dismiss",
    [
        lambda screen: screen.click(S.BTN_NOT_NOW),
        lambda screen: screen.press_escape(),
        lambda screen: screen.click_title_close_button(),
    ],
    ids=["not now", "escape", "close button"],
)
def test_without_a_yes_the_project_is_not_sent(
    env: _Env, dismiss: Callable[[Screen], None]
) -> None:
    env.service.set_auto_update(True)
    env.report("knx", loaded=True, project=None)
    dismiss(env.screen)
    assert env.screen.dialog() is None
    env.screen.frames(20)
    assert env.sent == []
    # Not asked again by itself, but from the menu.
    assert env.screen.dialog() is None
    env.screen.choose_in_menu(S.MENU_USE_PROJECT)
    assert env.screen.dialog() == "home_assistant_question"
    assert env.sent == []


def test_a_project_home_assistant_holds_is_not_asked_about(env: _Env) -> None:
    env.connect()
    env.screen.frames(10)
    assert env.screen.dialog() is None
    env.screen.choose_in_menu(S.MENU_UPDATE_NOW)
    assert env.screen.dialog() is None
    assert [m["type"] for m in env.sent] == ["set_project"]


def test_an_untitled_project_is_not_asked_about_until_save_as(
    env: _Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    env.project.new_untitled()
    assert env.project.is_untitled
    guid = env.service.project_guid()
    assert guid is not None
    env.guid = guid
    env.connect(held=None)
    env.screen.frames(10)
    assert env.screen.dialog() is None
    assert env.sent == []

    # Editing an untitled project still does not open the question.
    env.project.create_group_address(address="1/2/3", name="Light")
    env.screen.frames(10)
    assert env.screen.dialog() is None

    # The menu can still open the question on request.
    env.screen.choose_in_menu(S.MENU_USE_PROJECT)
    assert env.screen.dialog() == "home_assistant_question"
    env.screen.click(S.BTN_NOT_NOW)
    assert env.screen.dialog() is None
    assert env.sent == []

    # Saving under a name in the same session asks as for any other project.
    saved = env.project.save_as(tmp_path / "House.xknx")
    assert saved is not None and not env.project.is_untitled
    env.screen.frames(10)
    assert env.screen.dialog() == "home_assistant_question"
    env.screen.click(S.BTN_USE)
    (message,) = env.sent
    assert message["type"] == "set_project"
    assert message["project"]["info"]["guid"] == guid
    assert env.screen.dialog() is None


def test_an_untitled_project_can_be_used_from_the_menu(
    env: _Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    env.project.new_untitled()
    guid = env.service.project_guid()
    assert guid is not None
    env.guid = guid
    env.connect(held="other")
    env.screen.frames(10)
    assert env.screen.dialog() is None

    env.screen.choose_in_menu(S.MENU_USE_PROJECT)
    assert env.screen.dialog() == "home_assistant_question"
    env.screen.click(S.BTN_REPLACE)
    (message,) = env.sent
    assert message["type"] == "set_project"
    assert message["project"]["info"]["guid"] == guid
    assert env.screen.dialog() is None


def test_switching_to_an_untitled_project_closes_an_open_question(
    env: _Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    env.connect(held=None)
    assert env.screen.dialog() == "home_assistant_question"

    env.project.new_untitled()
    env.screen.frames(10)
    assert env.screen.dialog() is None
    assert env.sent == []


def test_switching_to_an_untitled_project_drops_a_waiting_question(
    env: _Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    env.connect(held="ours")
    env.screen.choose_in_menu(S.MENU_AREAS)
    assert env.screen.dialog() == "home_assistant_areas"

    # A question for the named project is queued behind the open Areas dialog.
    env.report("knx", loaded=True, project=None)
    assert env.screen.dialog() == "home_assistant_areas"

    # Opening an untitled project drops that waiting question.
    env.project.new_untitled()
    env.screen.click(app_strings.BTN_CLOSE)
    env.screen.frames(10)
    assert env.screen.dialog() is None
    assert env.sent == []


def test_switching_from_one_untitled_project_to_another_closes_a_menu_question(
    env: _Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    env.project.new_untitled()
    env.connect(held=None)
    env.screen.choose_in_menu(S.MENU_USE_PROJECT)
    assert env.screen.dialog() == "home_assistant_question"

    # Still open while the connection is lost for a moment.
    env.lose_connection()
    assert env.screen.dialog() == "home_assistant_question"
    # What Home Assistant holds is not claimed then, and nothing can be sent.
    assert env.shows(S.DETAIL_UNAVAILABLE)
    assert not any("KNX integration holds" in text for text in env.screen.texts)
    env.screen.click(S.BTN_REPLACE)
    assert env.screen.dialog() == "home_assistant_question"

    # Another untitled project closes the dialog for the first one.
    env.project.new_untitled()
    env.screen.frames(10)
    assert env.screen.dialog() is None
    assert env.sent == []


def test_a_refused_project_is_shown_in_the_menu(env: _Env) -> None:
    env.connect(held=None)
    env.screen.click(S.BTN_USE)
    before = env.project.state_key()
    env.answer(error="disk full")
    env.screen.show_menu()
    assert env.shows(S.STATUS_FAILED)
    assert env.shows(S.DETAIL_FAILED.format(error="disk full"))
    assert env.project.state_key() == before


# --- time server ---


@pytest.fixture
def clock(env: _Env) -> None:
    """A group address for a time, a date and a date with time each, and another one."""
    for raw, name, dpt in (
        (0x0901, "Time", "10.001"),
        (0x0902, "Date", "11.001"),
        (0x0903, "Both", "19.001"),
        (0x0904, "Light", "1.001"),
    ):
        ga = env.project.create_group_address_value(raw, name)
        assert ga is not None
        env.project.set_group_address_dpt(ga, dpt)


@pytest.mark.usefixtures("clock")
def test_the_time_server_gets_the_chosen_addresses_after_apply(env: _Env) -> None:
    env.connect(time_server={"time": "1/1/1", "date": None, "datetime": None})
    screen = env.screen
    screen.choose_in_menu(S.MENU_TIME_SERVER)
    screen.choose("##time_time", S.TIME_NONE)
    screen.choose("##time_datetime", "1/1/3 Both")
    assert env.sent == []
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert message["type"] == "set_time_server"
    assert message["addresses"] == {"time": None, "date": None, "datetime": "1/1/3"}
    assert env.told == []
    env.answer(error=None)
    assert env.told == [M.DONE_TIME_SERVER]


@pytest.mark.usefixtures("clock")
def test_only_addresses_of_the_right_type_are_offered(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_TIME_SERVER)
    env.screen.click("##time_date")
    entries = {label.split("##")[0] for _, label in env.screen.rects if "##" in label}
    assert entries - {""} == {S.TIME_NONE, "1/1/2 Date"}


@pytest.mark.usefixtures("clock")
def test_an_address_of_the_time_server_the_project_lacks_is_shown_and_can_be_cleared(
    env: _Env,
) -> None:
    env.connect(time_server={"time": "7/7/7", "date": "7/7/8", "datetime": None})
    screen = env.screen
    screen.choose_in_menu(S.MENU_TIME_SERVER)
    # Left as it is, it is sent as it is shown.
    screen.choose("##time_date", "7/7/8")
    screen.choose("##time_time", S.TIME_NONE)
    screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert message["addresses"] == {"time": None, "date": "7/7/8", "datetime": None}


@pytest.mark.usefixtures("clock")
def test_a_refused_time_server_says_why(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_TIME_SERVER)
    env.screen.click(S.BTN_APPLY)
    env.answer(error="not allowed")
    refused = S.AREAS_FAILED.format(error="not allowed")
    assert env.shows(refused)
    assert env.told == []
    # Not in a window opened later, for what that one did not ask.
    env.screen.click(app_strings.BTN_CLOSE)
    env.screen.choose_in_menu(S.MENU_KEYS)
    assert not env.shows(refused)


# --- keys ---


def test_the_keys_are_sent_after_send(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_KEYS)
    env.screen.frames(20)
    assert env.sent == []
    env.screen.click(S.BTN_SEND)
    (message,) = env.sent
    assert message["type"] == "set_keyring"
    env.answer(error=None)
    assert env.told == [M.DONE_KEYS]
    assert env.screen.dialog() is None


def test_refused_keys_say_why(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_KEYS)
    env.screen.click(S.BTN_SEND)
    env.answer(error="wrong keyring")
    assert env.screen.dialog() == "home_assistant_keys"
    assert env.shows(S.AREAS_FAILED.format(error="wrong keyring"))
    assert env.told == []


def test_no_keys_for_an_integration_with_its_own_keyring(env: _Env) -> None:
    env.connect(keyring_refused="secure")
    env.screen.choose_in_menu(S.MENU_KEYS)
    assert env.shows(S.KEYS_REFUSED)
    env.screen.click(S.BTN_SEND)
    assert env.sent == []


# --- every window ---

_WINDOWS = [
    (lambda: S.MENU_ENTITIES, "home_assistant_entities"),
    (lambda: S.MENU_AREAS, "home_assistant_areas"),
    (lambda: S.MENU_ADDRESSES, "home_assistant_addresses"),
    (lambda: S.MENU_TIME_SERVER, "home_assistant_time_server"),
    (lambda: S.MENU_KEYS, "home_assistant_keys"),
]
_each_window = pytest.mark.parametrize(
    ("menu", "window"), _WINDOWS, ids=[window for _menu, window in _WINDOWS]
)


def _with_something_to_do(env: _Env) -> None:
    """Every window has something its button would do."""
    env.light(env.space("Room", "Kitchen"), "Ceiling", 0x0901)
    env.connect()
    env.report("usage", group_addresses={str(0x0902): {"users": [{"name": "Lamp"}]}})
    env.report("areas", floors=[], areas=[{"area_id": "yard", "name": "Yard"}])


@_each_window
@pytest.mark.parametrize(
    "close",
    [
        lambda screen: screen.click(app_strings.BTN_CLOSE),
        lambda screen: screen.press_escape(),
        lambda screen: screen.click_title_close_button(),
    ],
    ids=["close", "escape", "close button"],
)
def test_closing_a_window_sends_and_changes_nothing(
    env: _Env, menu: Callable[[], str], window: str, close: Callable[[Screen], None]
) -> None:
    _with_something_to_do(env)
    before = env.project.state_key()
    env.screen.choose_in_menu(menu())
    assert env.screen.dialog() == window
    close(env.screen)
    env.screen.frames(20)
    assert env.screen.dialog() is None
    assert env.sent == [] and env.told == []
    assert env.project.state_key() == before


@_each_window
def test_a_window_says_when_the_connection_is_lost(
    env: _Env, menu: Callable[[], str], window: str
) -> None:
    _with_something_to_do(env)
    env.screen.choose_in_menu(menu())
    assert not env.shows(S.DETAIL_UNAVAILABLE)
    before = env.project.state_key()
    env.lose_connection()
    assert env.screen.dialog() == window
    assert env.shows(S.DETAIL_UNAVAILABLE)
    send = S.BTN_SEND if window == "home_assistant_keys" else S.BTN_APPLY
    if window == "home_assistant_addresses":
        send = S.BTN_ADD_TO_PROJECT
    env.screen.click(send)
    assert env.sent == [] and env.told == []
    assert env.project.state_key() == before


@pytest.mark.parametrize("at_once", [False, True])
def test_a_connection_lost_before_the_answer_does_not_count_as_sent(
    env: _Env, at_once: bool
) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_KEYS)
    env.screen.click(S.BTN_SEND)
    if not at_once:
        env.lose_connection()
        assert env.screen.dialog() == "home_assistant_keys"
        assert env.shows(S.DETAIL_UNAVAILABLE)
    env.reconnect()
    env.screen.frames(10)
    assert env.screen.dialog() == "home_assistant_keys"
    assert env.told == []


# --- the menu ---


def _offered(env: _Env) -> set[str]:
    env.screen.show_menu()
    return {label for label, enabled in env.screen.menu.items() if enabled}


def test_the_menu_offers_everything_with_a_project_and_the_knx_integration(
    env: _Env,
) -> None:
    env.connect(connection={"transport": "tunneling", "host": "192.0.2.7"})
    connected: list[tuple[str, str]] = []
    env.plugin.connect_like = lambda *target: connected.append(target)
    everything = {
        S.MENU_UPDATE_NOW,
        S.MENU_AREAS,
        S.MENU_ENTITIES,
        S.MENU_ADDRESSES,
        S.MENU_TIME_SERVER,
        S.MENU_KEYS,
        S.MENU_CONNECT_LIKE,
        S.MENU_LOAD_TELEGRAMS,
    }
    assert _offered(env) == everything
    app = cast(Any, KnxGuiApp.__new__(KnxGuiApp))
    app._integrations = (env.plugin,)
    other = SimpleNamespace(menu_label="", menu_actions=lambda: [])
    app._connection_plugin = app._keyring_plugin = app._monitor_plugin = other
    assert {item.label for item in app._palette_plugin_menus()} == everything
    assert connected == []
    env.screen.choose_in_menu(S.MENU_CONNECT_LIKE)
    assert connected == [("tunneling", "192.0.2.7")]
    # Not with a connection of its own.
    env.connection.xknx = object()
    assert _offered(env) == everything - {S.MENU_CONNECT_LIKE}


def test_without_a_project_the_menu_offers_only_the_telegrams(env: _Env) -> None:
    env.connect()
    env.project.close()
    assert _offered(env) == {S.MENU_LOAD_TELEGRAMS}


def test_without_the_knx_integration_the_menu_offers_only_floors_and_areas(
    env: _Env,
) -> None:
    env.connect(loaded=False, held=None)
    assert _offered(env) == {S.MENU_AREAS}
    assert env.shows(S.DETAIL_KNX_MISSING)
    assert env.screen.dialog() is None


def test_without_the_integration_the_menu_offers_nothing(env: _Env) -> None:
    assert _offered(env) == set()
    assert env.shows(S.DETAIL_UNAVAILABLE)


def test_telegrams_are_asked_for_once_and_a_refusal_is_shown(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_LOAD_TELEGRAMS)
    assert [m["type"] for m in env.sent] == ["telegram_history"]
    assert S.MENU_LOAD_TELEGRAMS not in _offered(env)
    env.answer(error="no recorder")
    assert env.shows(S.HISTORY_FAILED.format(error="no recorder"))
    assert S.MENU_LOAD_TELEGRAMS in _offered(env)
