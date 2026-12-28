"""Functions whose group addresses have no stored role: what only the order of linking tells is
shown as a guess, and nothing is done for it by default."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.window_support import (
    _Env,
    _id,
    window_env,
)

_SETPOINT, _ROOM = 0x0901, 0x0902


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    with window_env(tmp_path, monkeypatch) as env:
        yield env


def _function(env: _Env, kind: str, name: str, *links: tuple[int, str | None]) -> str:
    """A function with new group addresses (raw, datapoint type), in this order."""
    function = env.project.create_function(env.building, kind, name)
    assert function is not None
    for raw, dpt in links:
        ga = env.project.create_group_address_value(raw, f"GA {raw}")
        assert ga is not None
        env.project.set_group_address_dpt(ga, dpt)
        env.project.add_function_group_address(function, ga, "")
    return f"{env.guid}:function:{function}"


def _open(env: _Env) -> None:
    env.connect()
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={r.candidate.key: None for r in env.service.entity_rows()})


def _use(address: str, role: str, *, unclear: bool = False) -> str:
    text = S.ENTITIES_ADDRESS_USE_UNCLEAR if unclear else S.ENTITIES_ADDRESS_USE
    return text.format(address=address, use=S.ENTITIES_ROLES[role])


@pytest.mark.parametrize("setpoint_first", [True, False])
def test_the_heating_of_the_issue_is_not_ticked(
    env: _Env, setpoint_first: bool
) -> None:
    links = [(_SETPOINT, "DPST-9-1"), (_ROOM, "DPST-9-1")]
    heating = _function(
        env, "FT-9", "Heating", *(links if setpoint_first else reversed(links))
    )
    _open(env)
    assert env.screen.ticked() == set()
    first, second = ("1/1/1", "1/1/2") if setpoint_first else ("1/1/2", "1/1/1")
    row = env.screen.rows[heating]
    assert _use(first, "TempRoom", unclear=True) in row
    assert _use(second, "TempRoomSetpoint", unclear=True) in row
    assert S.ENTITIES_UNCLEAR_ROLES in row
    assert env.shows(S.ENTITIES_UNCLEAR_ROLES_HINT)
    env.screen.click(S.BTN_APPLY)
    assert env.sent == []
    # The user can still choose it.
    env.screen.tick(heating)
    env.screen.click(S.BTN_APPLY)
    (message,) = env.sent
    assert [e["key"] for e in message["entities"]] == [heating]


def test_a_light_whose_state_was_linked_first_is_right(env: _Env) -> None:
    light = _function(env, "FT-1", "Lamp", (0x0901, "DPST-1-11"), (0x0902, "DPST-1-1"))
    _open(env)
    assert env.screen.ticked() == {light}
    assert _use("1/1/1", "InfoOnOff") in env.screen.rows[light]
    assert _use("1/1/2", "SwitchOnOff") in env.screen.rows[light]
    assert not env.shows(S.ENTITIES_UNCLEAR_ROLES_HINT)
    (row,) = env.service.entity_rows()
    assert row.candidate.knx["ga_switch"]["write"] == "1/1/2"


def test_a_choice_counts_only_for_the_guess_it_was_made_for(env: _Env) -> None:
    light = _function(env, "FT-1", "Lamp", (0x0901, "DPST-1-1"), (0x0902, "DPST-1-1"))
    _open(env)
    env.screen.tick(light)
    assert env.screen.ticked() == {light}
    # Linked the other way round, another guess.
    function = env.project.get_space_tree()[0].functions[0]
    first = function.group_addresses[0]
    env.project.remove_function_group_address(first.id)
    env.project.add_function_group_address(_id(light), first.group_address_id, "")
    env.screen.frames()
    env.answer(checks={light: None})
    assert env.screen.ticked() == set()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("swapped", [False, True])
def test_an_entity_there_is_stays_linked_and_as_it_is(
    env: _Env, automatic: bool, swapped: bool
) -> None:
    light = _function(env, "FT-1", "Lamp", (0x0901, "DPST-1-1"), (0x0902, "DPST-1-1"))
    env.connect()
    write, state = ("1/1/2", "1/1/1") if swapped else ("1/1/1", "1/1/2")
    config = {"ga_switch": {"write": write, "state": state, "passive": []}}
    env.report(
        "entity_links", links={light: "light.lamp"}, configs={"light.lamp": config}
    )
    env.service.set_auto_update(automatic)
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    env.answer(checks={light: None})
    (row,) = env.service.entity_rows()
    assert (row.created, row.changed) == ("light.lamp", swapped)
    assert env.service.orphans() == []
    assert env.screen.ticked() == set()
    env.screen.click(S.BTN_APPLY)
    entity_messages = [m for m in env.sent if m["type"].endswith("_entities")]
    assert entity_messages == []


def test_an_entity_of_a_function_that_has_only_a_state_now_is_not_offered(
    env: _Env,
) -> None:
    light = _function(env, "FT-1", "Lamp", (0x0901, "DPST-1-11"))
    env.connect()
    env.report("entity_links", links={light: "light.lamp"}, configs={})
    env.screen.choose_in_menu(S.MENU_ENTITIES)
    assert env.service.entity_rows() == []
    assert env.service.orphans() == []
    row = env.screen.rows[light]
    missing = S.ENTITIES_ROLES["SwitchOnOff"]
    assert S.ENTITIES_WITHOUT_ADDRESS.format(uses=missing) in row
    assert S.ENTITIES_CREATED.format(entity="light.lamp") in row


def test_functions_without_an_entity_are_listed_with_the_reason(env: _Env) -> None:
    lamp = _function(env, "FT-1", "Lamp")
    own = _function(env, "FT-0", "Own", (0x0901, "DPST-1-1"))
    _open(env)
    assert not env.shows(S.ENTITIES_NONE)
    missing = S.ENTITIES_ROLES["SwitchOnOff"]
    assert S.ENTITIES_WITHOUT_ADDRESS.format(uses=missing) in env.screen.rows[lamp]
    assert S.ENTITIES_WITHOUT_TYPE in env.screen.rows[own]
    not_used = S.ENTITIES_ADDRESS_USE.format(
        address="1/1/1", use=S.ENTITIES_ADDRESS_NOT_USED
    )
    assert not_used in env.screen.rows[own]
