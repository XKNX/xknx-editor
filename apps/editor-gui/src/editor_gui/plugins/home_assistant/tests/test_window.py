"""The Home Assistant menu and its windows: exactly what the user ticked or chose is sent to Home
Assistant or taken over into the project, and nothing before they press the button for it. The
project, the service and the windows are the real ones, the integration is replaced."""

from __future__ import annotations

import threading
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import host
from editor_gui import settings as app_settings
from editor_gui.host import HostOptions
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.home_assistant.messages import S as M
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from editor_gui.plugins.home_assistant.service import (
    CREATED_BY,
    HomeAssistantService,
    LinkState,
)
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.screen import Screen
from editor_gui.plugins.home_assistant.tests.test_service import _Link  # pyright: ignore[reportPrivateUsage]
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.project_model import BuiltProjectModel
from editor_gui.plugins.project.service import ProjectService
from editor_gui.strings import S as app_strings
from xknxeditor.proj.core.service import SpaceInfo

_OTHER = {"name": "Old House", "guid": "other", "tool_version": "Other Tool 6.3"}


class _Env:
    """The editor inside Home Assistant with an open project."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
        self.link = _Link()
        self.project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(folder / "p.xknx")
        self.told: list[str] = []
        self.connection = SimpleNamespace(xknx=None)
        api = SimpleNamespace(
            project=self.project,
            log=LogService(),
            notify=self.told.append,
            connection=self.connection,
        )
        # Built at once, and without the devices' programs.
        self.service = HomeAssistantService(
            self.project,
            lambda: cast("Any", self.link),
            start_worker=lambda run: run(),
            capture=lambda _project: self._build,
        )
        self.plugin = HomeAssistantPlugin(cast("Any", api), self.service)
        self.screen = Screen(monkeypatch, self.plugin)
        guid = self.service.project_guid()
        assert guid is not None
        self.guid = guid

    def _build(self, _cancel: threading.Event) -> BuiltProjectModel:
        return BuiltProjectModel({"info": {"guid": self.guid}, "devices": {}}, {})

    # --- the integration ---

    def report(self, kind: str, **fields: Any) -> None:
        self.link.inbox.append({"type": kind, **fields})
        self.screen.frames()

    def connect(
        self, *, loaded: bool = True, held: str | None = "ours", **fields: Any
    ) -> None:
        """The integration reports the KNX integration, which holds this project (``ours``),
        ``other``, or none. Automatic updates are off, so only what the user asks for is sent."""
        self.service.set_auto_update(False)
        ours = {"name": "House", "guid": self.guid, "created_by": CREATED_BY}
        project = {"ours": ours, "other": _OTHER, None: None}[held]
        self.report("knx", loaded=loaded, project=project, **fields)

    @property
    def sent(self) -> list[dict[str, Any]]:
        """What was sent to Home Assistant; asking whether it takes an entity changes nothing
        there."""
        return [m for m in self.link.sent if m["type"] != "check_entities"]

    def answer(self, **fields: Any) -> None:
        self.report("result", id=self.link.sent[-1]["id"], **fields)

    def lose_connection(self) -> None:
        self.link.connected = False
        self.link.generation += 1
        self.screen.frames(2)

    def reconnect(self) -> None:
        self.link.connected = True
        self.link.generation += 1
        self.connect()

    # --- the project ---

    @property
    def building(self) -> int:
        return self.project.get_space_tree()[0].id

    def space(self, space_type: str, name: str, parent: int | None = None) -> str:
        """A new space; returns its key in Home Assistant."""
        sid = self.project.create_space(parent or self.building, space_type, name)
        return f"{self.guid}:{sid}"

    def light(self, room: str, name: str, raw: int) -> str:
        """A new switchable light switched with ``raw``; returns its key in Home Assistant."""
        ga = self.project.create_group_address_value(raw, name)
        function = self.project.create_function(_id(room), "FT-1", name)
        assert ga is not None and function is not None
        self.project.add_function_group_address(function, ga, "SwitchOnOff")
        return f"{self.guid}:function:{function}"

    def spaces(self) -> list[tuple[str, str, str]]:
        """(parent, type, name) of every space."""
        found: list[tuple[str, str, str]] = []

        def walk(spaces: list[SpaceInfo], parent: str) -> None:
            for space in spaces:
                found.append((parent, space.space_type, space.name))
                walk(space.children, space.name)

        walk(self.project.get_space_tree(), "")
        return found

    def addresses(self) -> list[tuple[int, str, str | None]]:
        return [(g.raw, g.name, g.datapoint_type) for g in self.project.group_addresses]

    def shows(self, text: str) -> bool:
        self.screen.frames()
        return text in self.screen.texts


def _id(key: str) -> int:
    return int(key.rpartition(":")[2])


@contextmanager
def window_env(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[_Env]:
    """The editor inside Home Assistant with the menu and the windows drawn headless."""
    host.set_current(HostOptions(home_assistant=True))
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 1000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    env = _Env(monkeypatch, folder)
    yield env
    env.project.close()
    imgui.destroy_context(ctx)
    host.set_current(HostOptions())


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
        links={keys["Office"]: "office", keys["Hall"]: "hall"},
    )
    env.screen.choose_in_menu(S.MENU_AREAS)
    return {"Ground": floor, **keys}


def _applied(message: dict[str, Any]) -> set[str]:
    assert message["type"] == "apply_areas"
    return {entry["key"] for entry in (*message["floors"], *message["areas"])}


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
    env.answer(changed=2)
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


def test_outside_home_assistant_there_is_no_menu_and_no_question(env: _Env) -> None:
    def labels() -> list[str]:
        app = cast("Any", SimpleNamespace(_home_assistant_plugin=env.plugin))
        for name in ("file", "edit", "view", "mcp", "help"):
            setattr(app, f"_render_{name}_menu", None)
        other = SimpleNamespace(menu_label="", render_menu=None)
        app._connection_plugin = app._keyring_plugin = other
        return [label for label, _ in KnxGuiApp._menus(app)]  # pyright: ignore[reportPrivateUsage]

    assert S.MENU in labels()
    host.set_current(HostOptions())
    assert S.MENU not in labels()
    env.link.inbox.append({"type": "knx", "loaded": True, "project": None})
    env.screen.frames(10)
    env.service.poll()
    assert env.service.state is LinkState.NOT_LINKED
    assert env.screen.dialog() is None
    assert env.sent == []
