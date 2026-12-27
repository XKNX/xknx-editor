"""The preview of a blind from chosen group objects: what each object is for, its group addresses
with those that have no role in the function, and what stands in the way. Also the socket, which is
switched as a light is."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from function_preview_support import (
    BUTTON,
    COMMAND,
    INFO,
    ON_OFF,
    PERCENT,
    PUSH_BUTTON,
    SWITCH,
    TELLS,
    TOGGLE,
    _codes,
    _known,
    _light,
    _object,
    _Project,
    _roles,
)

from xknxeditor.proj.core.function_detect import CENTRAL_MIN_CHANNELS, LinkedObject
from xknxeditor.proj.core.function_preview import (
    ChosenObject,
    FunctionPreview,
    FunctionRequest,
    KnownAddress,
    PlannedAddress,
    PlannedLink,
    preview_function,
    preview_points,
)
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS

# pyright: reportPrivateUsage=false

UP_DOWN, STOP = "DPST-1-8", "DPST-1-7"
MOVE, STEP = "MoveUpDown", "StopStepUpDown"
TARGET, TARGET_SLAT = "TargetPositionBlindsPercentage", "TargetPositionSlatPercentage"
HEIGHT = "CurrentAbsolutePositionBlindsPercentage"
SLAT = "CurrentAbsolutePositionSlatPercentage"


def _preview(
    objects: Mapping[int, LinkedObject],
    *,
    chosen: Mapping[int, str | None] | None = None,
    addresses: Mapping[int, KnownAddress] | None = None,
    use: tuple[tuple[str, int], ...] = (),
    function_type: str = "FT-7",
) -> FunctionPreview:
    """The preview for the objects ``chosen`` (all of them without it)."""
    linked = {
        ga: _known(ga, obj.datapoint_type)
        for obj in objects.values()
        for ga, _dpt, _sends in obj.links
    }
    wanted = dict.fromkeys(objects) if chosen is None else chosen
    return preview_function(
        FunctionRequest(
            function_type,
            "Blind",
            tuple(ChosenObject(number, role) for number, role in wanted.items()),
            space_id=1,
            group_range_id=1,
            addresses=use,
        ),
        objects,
        addresses if addresses is not None else linked,
        {1: {number: number for number in range(100, 110)}},
    )


def _actuator(*gas: int) -> dict[int, LinkedObject]:
    """An actuator's channel, linked with ``gas``, if any, in this order: up/down, stop, both
    target positions and both current ones."""
    parts = [
        (UP_DOWN, COMMAND),
        (STOP, COMMAND),
        (PERCENT, COMMAND),
        (PERCENT, COMMAND),
        (PERCENT, TELLS),
        (PERCENT, TELLS),
    ]
    return {
        i + 1: _object(dpt, flags, *gas[i : i + 1], order=i)
        for i, (dpt, flags) in enumerate(parts)
    }


def _button(
    *objects: tuple[str, str], channel: str | None = "CH-1"
) -> dict[int, LinkedObject]:
    """A push button, its objects from 11 on."""
    return {
        11 + i: _object(dpt, flags, device=PUSH_BUTTON, channel=channel, order=i)
        for i, (dpt, flags) in enumerate(objects)
    }


ALL = {1: None, 2: None, 3: TARGET, 4: TARGET_SLAT, 5: HEIGHT, 6: SLAT}


# --- what each object is for ---------------------------------------------------------------


def test_the_roles_are_those_of_the_type_and_the_target_positions() -> None:
    points = preview_points("FT-7")
    own = [point for point in points if point in FUNCTION_POINTS["FT-7"]]
    assert [role for role, _dpt in own] == [MOVE, STEP, HEIGHT, SLAT]
    assert [role for role, _dpt in points] == [MOVE, STEP, TARGET, TARGET_SLAT, HEIGHT, SLAT]  # fmt: skip
    for function_type in ("FT-1", "FT-6", "FT-10"):
        assert preview_points(function_type) == FUNCTION_POINTS[function_type]


def test_an_actuator_and_a_push_button_get_new_addresses() -> None:
    objects = {**_actuator(), **_button((UP_DOWN, BUTTON), (STOP, BUTTON))}
    preview = _preview(objects, chosen={**ALL, 11: None, 12: None})
    assert preview.can_apply
    assert preview.addresses == (
        PlannedAddress(MOVE, "new", None, 100, "Blind", UP_DOWN),
        PlannedAddress(STEP, "new", None, 101, "Blind Stop", STOP),
        PlannedAddress(TARGET, "new", None, 102, "Blind Target Position", PERCENT, in_function=False),
        PlannedAddress(TARGET_SLAT, "new", None, 103, "Blind Target Slat Position", PERCENT, in_function=False),
        PlannedAddress(HEIGHT, "new", None, 104, "Blind Position Status", PERCENT),
        PlannedAddress(SLAT, "new", None, 105, "Blind Slat Position Status", PERCENT),
    )  # fmt: skip
    assert _roles(preview) == {
        **{1: MOVE, 2: STEP, 3: TARGET, 4: TARGET_SLAT, 5: HEIGHT, 6: SLAT},
        **{11: MOVE, 12: STEP},
    }
    # The one for the target position gets its address and link all the same.
    assert PlannedLink(3, TARGET, "add", is_sending=True) in preview.links
    points = {p.code: (p.blocking, p.roles) for p in preview.points}
    assert points == {
        "not_in_function": (False, (TARGET, TARGET_SLAT)),
        "no_command_sent": (False, (TARGET, TARGET_SLAT)),
    }


def test_height_or_slats_are_asked_for() -> None:
    """Also when there is only one: nothing says which it is."""
    preview = _preview(_actuator())
    assert _roles(preview) == {1: MOVE, 2: STEP, 3: None, 4: None, 5: None, 6: None}
    (point,) = (p for p in preview.points if p.code == "unclear_role")
    assert point.blocking and point.com_object_ids == (3, 4, 5, 6)
    assert "slats" in preview.objects[4].reason
    one = _preview({i: o for i, o in _actuator().items() if i in (1, 5)})
    assert _roles(one) == {1: MOVE, 5: None}


@pytest.mark.parametrize("flags", [BUTTON, TELLS, "CRWT", TOGGLE])
def test_a_push_button_that_can_be_read_or_listens(flags: str) -> None:
    """What sends the stop is a push button, so its up/down is no direction."""
    for channel in ("CH-1", None):
        button = _button((STOP, TELLS), (UP_DOWN, flags), channel=channel)
        assert _roles(_preview(button)) == {11: STEP, 12: MOVE}


@pytest.mark.parametrize("flags", [BUTTON, TELLS])
def test_a_push_button_that_is_told_the_direction(flags: str) -> None:
    """With one button for up and down it has to know which comes next."""
    button = _button((UP_DOWN, flags), (STOP, flags), (UP_DOWN, COMMAND))
    assert _roles(_preview(button)) == {11: MOVE, 12: STEP, 13: None}


def test_objects_in_no_channel() -> None:
    objects = {
        1: _object(UP_DOWN, COMMAND, channel=None),
        2: _object(STOP, COMMAND, channel=None, order=1),
    }
    assert _roles(_preview(objects)) == {1: MOVE, 2: STEP}
    # Several blinds on the device: which one is meant is not known.
    objects[3] = _object(UP_DOWN, COMMAND, channel=None, order=2)
    assert _roles(_preview(objects)) == {1: None, 2: STEP, 3: None}


@pytest.mark.parametrize(
    ("objects", "number"),
    [
        pytest.param([(UP_DOWN, COMMAND), (STOP, COMMAND), (UP_DOWN, TELLS)], 2, id="direction of an actuator"),
        pytest.param([(UP_DOWN, COMMAND), (STOP, COMMAND), (UP_DOWN, BUTTON)], 2, id="direction without the read flag"),
        *(
            pytest.param([(first, COMMAND), (UP_DOWN, BUTTON)], 1, id=f"direction after {first}")
            for first in ("DPT-1", None, SWITCH, PERCENT, "DPST-1-10")
        ),
        pytest.param([(UP_DOWN, COMMAND), (UP_DOWN, BUTTON), (STOP, BUTTON)], 0, id="direction shown on a push button"),
        pytest.param([(UP_DOWN, COMMAND), (UP_DOWN, BUTTON), (STOP, BUTTON)], 2, id="stop sent on a channel that is commanded"),
        pytest.param([(UP_DOWN, TELLS)], 0, id="direction on a channel of its own"),
        pytest.param([(UP_DOWN, COMMAND), (UP_DOWN, COMMAND)], 1, id="second up/down"),
        pytest.param([(STOP, COMMAND), (STOP, COMMAND)], 1, id="second stop"),
        pytest.param([(UP_DOWN, COMMAND), ("DPST-1-10", COMMAND)], 1, id="reference run"),
        pytest.param([(UP_DOWN, COMMAND), ("DPST-1-17", COMMAND)], 1, id="trigger"),
        pytest.param([(UP_DOWN, COMMAND), ("DPST-1-9", COMMAND)], 1, id="open/close"),
        pytest.param([(UP_DOWN, COMMAND), (SWITCH, COMMAND)], 1, id="lock"),
        pytest.param([(UP_DOWN, COMMAND), ("DPST-1-5", COMMAND)], 1, id="wind alarm"),
        pytest.param([(UP_DOWN, COMMAND), ("DPT-1", COMMAND)], 1, id="main type only"),
        pytest.param([("DPT-1", COMMAND), (UP_DOWN, COMMAND)], 1, id="after one with a main type only"),
        pytest.param([(STOP, BUTTON), (UP_DOWN, BUTTON), (UP_DOWN, COMMAND)], 2, id="shown on a push button"),
        pytest.param([(SWITCH, BUTTON)], 0, id="push button that switches"),
        pytest.param([(UP_DOWN, None)], 0, id="unknown flags"),
    ],
)  # fmt: skip
def test_what_is_not_clear_is_not_guessed(
    objects: list[tuple[str, str | None]], number: int
) -> None:
    channel = {
        i: _object(dpt, flags, order=i) for i, (dpt, flags) in enumerate(objects)
    }
    preview = _preview(channel, chosen={number: None})
    assert _roles(preview) == {number: None}
    assert _codes(preview)["unclear_role"]
    assert _roles(_preview(channel, chosen={number: STEP})) == {number: STEP}


@pytest.mark.parametrize("state", [SWITCH, PERCENT, UP_DOWN])
def test_an_actuator_with_states_around_its_commands(state: str) -> None:
    parts = [(state, TELLS), (UP_DOWN, COMMAND), (STOP, COMMAND)]
    if state == UP_DOWN:
        # The direction before the commands is that of a push button as well.
        parts = [*parts[1:], parts[0]]
    channel = {i: _object(dpt, flags, order=i) for i, (dpt, flags) in enumerate(parts)}
    roles = _roles(_preview(channel)).values()
    assert [role for role in roles if role] == [MOVE, STEP]


def test_other_types_do_not_fit() -> None:
    objects = {1: _object("DPST-3-8", COMMAND), 2: _object(UP_DOWN, COMMAND, order=1)}
    preview = _preview(objects, chosen={1: None, 2: HEIGHT})
    assert [o.why for o in preview.objects] == ["wrong_type", "wrong_type"]
    with pytest.raises(ValueError, match="WindAlarm"):
        _preview(objects, chosen={1: "WindAlarm"})


# --- its group addresses -------------------------------------------------------------------


def test_the_addresses_the_objects_have_are_reused() -> None:
    preview = _preview(_actuator(1, 2, 3, 4, 5, 6), chosen=ALL)
    assert [(a.role, a.group_address_id, a.in_function) for a in preview.addresses] == [
        (MOVE, 1, True),
        (STEP, 2, True),
        (TARGET, 3, False),
        (TARGET_SLAT, 4, False),
        (HEIGHT, 5, True),
        (SLAT, 6, True),
    ]
    assert {link.action for link in preview.links} == {"keep"}
    assert preview.can_apply


def _with_stop(*addresses: tuple[int, str]) -> dict[int, LinkedObject]:
    """An actuator whose stop listens to these addresses of the wrong or right type."""
    objects = _actuator(1)
    objects[2] = replace(
        _object(STOP, COMMAND, order=1),
        links=tuple((ga, dpt, i == 0) for i, (ga, dpt) in enumerate(addresses)),
    )
    return objects


def _stop_and_types(*addresses: tuple[int, str]) -> dict[int, KnownAddress]:
    return {1: _known(1, UP_DOWN), **{ga: _known(ga, dpt) for ga, dpt in addresses}}


@pytest.mark.parametrize("dpt", [UP_DOWN, "DPST-1-9", SWITCH, "DPT-1"])
def test_the_wrong_type_of_an_address_of_one_bit_does_not_matter(dpt: str) -> None:
    """The group address of a stop may have the type of up/down by mistake: the object tells what
    it is for. That the types differ is told, and the address keeps its own."""
    known = _stop_and_types((2, dpt))
    objects = _with_stop((2, dpt))
    preview = _preview(objects, chosen={1: None, 2: None}, addresses=known)
    assert _roles(preview) == {1: MOVE, 2: STEP}
    stop = preview.addresses[1]
    assert (stop.origin, stop.group_address_id) == ("reused", 2)
    assert (stop.datapoint_type, stop.sets_datapoint_type) == (dpt, False)
    assert preview.can_apply and {link.action for link in preview.links} == {"keep"}
    codes = [point.code for point in preview.points]
    assert ("different_types" in codes) == (dpt != "DPT-1")
    assert "other_type" not in codes


def test_the_type_of_up_and_down_does_not_matter_either() -> None:
    known = {1: _known(1, SWITCH), 2: _known(2, STOP)}
    preview = _preview(_actuator(1, 2), chosen={1: None, 2: None}, addresses=known)
    assert [a.group_address_id for a in preview.addresses] == [1, 2]


def test_the_stop_of_a_group_is_not_taken_for_that_of_the_blind() -> None:
    """The blind's own address has another type, that of a few blinds together the right one."""
    addresses = ((2, "DPST-1-9"), (3, STOP))
    known, objects = _stop_and_types(*addresses), _with_stop(*addresses)
    preview = _preview(objects, chosen={1: None, 2: None}, addresses=known)
    (point,) = (p for p in preview.points if p.code == "several_addresses")
    assert (point.group_address_ids, point.roles) == ((2, 3), (STEP,))
    assert not preview.can_apply
    use = ((STEP, 2),)
    preview = _preview(objects, chosen={1: None, 2: None}, addresses=known, use=use)
    assert preview.addresses[1].group_address_id == 2 and preview.can_apply
    # The push button sends on that of the blind.
    objects[11] = replace(
        _object(STOP, BUTTON, device=PUSH_BUTTON), links=((2, "DPST-1-9", True),)
    )
    preview = _preview(objects, chosen={1: None, 2: None, 11: None}, addresses=known)
    assert preview.addresses[1].group_address_id == 2 and preview.can_apply


@pytest.mark.parametrize("dpt", [INFO, PERCENT])
def test_an_address_that_cannot_be_that_of_a_command(dpt: str) -> None:
    """That of a state, or one that does not carry one bit."""
    known, objects = _stop_and_types((2, dpt)), _with_stop((2, dpt))
    preview = _preview(objects, chosen={1: None, 2: None}, addresses=known)
    assert [a.origin for a in preview.addresses] == ["reused", "new"]
    (point,) = (p for p in preview.points if p.code == "other_type")
    assert point.group_address_ids == (2,)


def test_a_reserve_address_beside_the_one_in_use_is_asked_about() -> None:
    objects = _actuator(1)
    objects[1] = _object(UP_DOWN, COMMAND, 8, 1)
    preview = _preview(objects, chosen={1: None})
    (point,) = (p for p in preview.points if p.code == "several_addresses")
    assert (point.group_address_ids, point.roles) == ((8, 1), (MOVE,))
    chosen = _preview(objects, chosen={1: None}, use=((MOVE, 1),))
    assert chosen.addresses[0].group_address_id == 1 and chosen.can_apply
    # With the push button it is the one both have.
    objects[11] = _object(UP_DOWN, BUTTON, 1, device=PUSH_BUTTON)
    preview = _preview(objects, chosen={1: None, 11: None})
    assert preview.addresses[0].group_address_id == 1 and preview.can_apply


def test_the_address_that_moves_all_blinds() -> None:
    known = {1: _known(1, UP_DOWN, listeners=CENTRAL_MIN_CHANNELS), 2: _known(2, STOP)}
    preview = _preview(_actuator(1, 2), chosen={1: None, 2: None}, addresses=known)
    assert [a.origin for a in preview.addresses] == ["new", "reused"]
    assert not _codes(preview)["central_address"]


def test_an_address_in_a_function_already() -> None:
    known = {1: _known(1, UP_DOWN, function_id=9), 3: _known(3, PERCENT, function_id=9)}
    objects = {i: o for i, o in _actuator(1, 2, 3).items() if i in (1, 3)}
    preview = _preview(objects, chosen={1: None, 3: TARGET}, addresses=known)
    # Also that of the target position: what the other function sets would move the blind.
    points = [p for p in preview.points if p.code == "in_function"]
    assert [(p.blocking, p.group_address_ids) for p in points] == [
        (True, (1,)),
        (True, (3,)),
    ]


def test_the_position_is_not_that_to_move_to() -> None:
    """What shows the position may listen to the command too."""
    objects = _actuator(1, 2, 3, 4, 5, 6)
    objects[11] = _object(PERCENT, COMMAND, 5, 3, device=PUSH_BUTTON)
    preview = _preview(objects, chosen={**ALL, 11: HEIGHT})
    assert preview.addresses[4].group_address_id == 5
    assert preview.can_apply


# --- what the objects do together ----------------------------------------------------------


def test_missing_parts_do_no_harm() -> None:
    preview = _preview(_actuator(), chosen={1: None})
    assert preview.can_apply
    points = {p.code: (p.blocking, p.roles) for p in preview.points}
    assert points == {
        "no_stop": (False, ()),
        "no_command_sent": (False, (MOVE,)),
        "no_state": (False, (HEIGHT,)),
    }


def test_without_up_and_down_it_is_no_blind() -> None:
    preview = _preview(_actuator(), chosen={2: None, 5: HEIGHT})
    assert _codes(preview)["no_moving"]


# --- in a project --------------------------------------------------------------------------


def test_many_blinds_on_one_address(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    shared = project.ga("1/0/1", "All")
    blinds = [
        project.device((UP_DOWN, COMMAND), (STOP, COMMAND), (PERCENT, COMMAND))
        for _ in range(CENTRAL_MIN_CHANNELS)
    ]
    for blind in blinds:
        project.svc.link_com_object(
            project.pid, blind[0], shared, derive_datapoint_type=UP_DOWN
        )
    move, stop, target = blinds[0]
    preview = project.preview(
        move, stop, ChosenObject(target, TARGET), function_type="FT-7"
    )
    assert not _codes(preview)["central_address"]
    assert [(a.text, a.name, a.in_function) for a in preview.addresses] == [
        ("1/2/1", "Lamp", True),
        ("1/2/2", "Lamp Stop", True),
        ("1/2/3", "Lamp Target Position", False),
    ]


@pytest.mark.parametrize("stop", ["DPST-1-10", "DPST-1-17", SWITCH, "DPT-1"])
def test_the_stop_of_all_blinds_whatever_its_objects_are(
    tmp_path: Path, stop: str
) -> None:
    project = _Project(tmp_path)
    shared = project.ga("1/0/2", "All Stop")
    blinds = [
        project.device((UP_DOWN, COMMAND), (stop, COMMAND))
        for _ in range(CENTRAL_MIN_CHANNELS)
    ]
    for blind in blinds:
        project.svc.link_com_object(
            project.pid, blind[1], shared, derive_datapoint_type=STOP
        )
    preview = project.preview(
        blinds[0][0], ChosenObject(blinds[0][1], STEP), function_type="FT-7"
    )
    assert not _codes(preview)["central_address"]
    assert [a.origin for a in preview.addresses] == ["new", "new"]


# --- the socket ----------------------------------------------------------------------------


def test_a_socket_is_switched_as_a_light_is() -> None:
    """The same roles, reasons, addresses, links and points; only its type and name differ."""
    objects = {**_light(7), 3: _object(SWITCH, BUTTON, device=PUSH_BUTTON)}
    light = _preview(objects, function_type="FT-1")
    socket = _preview(objects, function_type="FT-10")
    assert _roles(socket) == {1: ON_OFF, 2: INFO, 3: ON_OFF}
    assert (socket.addresses, socket.objects, socket.links, socket.points) == (
        light.addresses,
        light.objects,
        light.links,
        light.points,
    )
    wrong = _preview({1: _object(PERCENT, COMMAND)}, function_type="FT-10")
    assert wrong.points[0].message.startswith("A socket has objects of one bit only")
