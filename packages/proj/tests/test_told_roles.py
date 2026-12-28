"""What the linked group objects tell of the roles of a function's group addresses."""

from __future__ import annotations

from pathlib import Path

import pytest

from packages.proj.tests.function_preview_support import (
    BUTTON,
    COMMAND,
    INFO,
    ON_OFF,
    PERCENT,
    PUSH_BUTTON,
    STATE,
    SWITCH,
    TELLS,
    TOGGLE,
    _light,
    _object,
    _Project,
)
from xknxeditor.proj.core.function_detect import LinkedObject
from xknxeditor.proj.core.function_preview import told_roles

_SWITCHED, _TOLD = 1, 2


def _told(
    function_type: str, objects: dict[int, LinkedObject], *gas: int
) -> dict[int, set[str]]:
    found = told_roles(function_type, gas or (_SWITCHED, _TOLD), objects, {})
    return {ga: set(roles) for ga, roles in found.items()}


@pytest.mark.parametrize("function_type", ["FT-1", "FT-10", "FT-2", "FT-6"])
def test_an_actuator_tells_the_command_from_the_state(function_type: str) -> None:
    objects = _light(_SWITCHED, state=(_TOLD,))
    if function_type in ("FT-2", "FT-6"):
        objects[3] = _object("DPST-3-7", COMMAND, 3, order=2)
    assert _told(function_type, objects) == {_SWITCHED: {ON_OFF}, _TOLD: {INFO}}


def test_a_push_button_tells_the_command_and_its_display_nothing() -> None:
    objects = {
        1: _object(SWITCH, BUTTON, _SWITCHED, device=PUSH_BUTTON),
        # It often listens to the command, for want of a state.
        2: _object(SWITCH, "CW", _SWITCHED, device=PUSH_BUTTON, order=1),
        3: _object(STATE, "CW", _TOLD, device=PUSH_BUTTON, order=2),
    }
    assert _told("FT-1", objects) == {_SWITCHED: {ON_OFF}}


def test_an_object_that_sends_tells_nothing_of_what_it_listens_to() -> None:
    objects = {
        1: _object(SWITCH, BUTTON, _SWITCHED, _TOLD, device=PUSH_BUTTON),
    }
    assert _told("FT-1", objects) == {_SWITCHED: {ON_OFF}}
    objects = {1: _object(SWITCH, TOGGLE, _SWITCHED, _TOLD, device=PUSH_BUTTON)}
    assert _told("FT-1", objects) == {}


def test_unknown_flags_and_other_functions_tell_nothing() -> None:
    assert _told("FT-1", {1: _object(SWITCH, None, _SWITCHED)}) == {}
    assert _told("FT-9", _light(_SWITCHED, state=(_TOLD,))) == {}


def test_a_blind_tells_its_commands_but_not_which_position() -> None:
    objects = {
        1: _object("DPST-1-8", COMMAND, 1),
        2: _object("DPST-1-7", COMMAND, 2, order=1),
        3: _object(PERCENT, TELLS, 3, order=2),
    }
    for function_type in ("FT-3", "FT-7"):
        assert _told(function_type, objects, 1, 2, 3) == {
            1: {"MoveUpDown"},
            2: {"StopStepUpDown"},
        }


def test_the_project_asks_only_the_devices_of_unclear_functions(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    svc, pid = project.svc, project.pid
    switched, told = project.ga("1/2/1", "Lamp"), project.ga("1/2/2", "Lamp state")
    command, state, _button = project.objects
    svc.link_com_object(pid, command, switched, sending=True)
    svc.link_com_object(pid, state, told, sending=True)
    unclear = svc.create_function(pid, project.room, "FT-1", "Unclear")
    for ga in (told, switched):
        svc.add_function_group_address(pid, unclear, ga, "")
    clear = svc.create_function(pid, project.room, "FT-1", "Clear")
    svc.add_function_group_address(pid, clear, switched, ON_OFF)
    asked: list[int] = []

    def read_facts(device_id: int) -> dict[int, object]:
        asked.append(device_id)
        return {}

    found = svc.told_function_roles(pid, 0, read_facts=read_facts)  # pyright: ignore[reportArgumentType]
    assert found == {unclear: {switched: {ON_OFF}, told: {INFO}}}
    # The actuator once, the push button is not linked.
    assert len(asked) == 1

    svc.remove_function(pid, unclear)
    assert svc.told_function_roles(pid, 0, read_facts=read_facts) == {}  # pyright: ignore[reportArgumentType]
    assert len(asked) == 1
