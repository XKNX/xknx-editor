"""Building functions suggested from the links of actuator channels, and accepting them (one undo
step each)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga
from xknxeditor.proj.core.function_detect import (
    CENTRAL_MIN_CHANNELS,
    FT_BLIND,
    FT_DIM,
    FT_SWITCH,
    LinkedObject,
    detect_loads,
    parse_dpt,
)
from xknxeditor.proj.core.function_roles import function_roles
from xknxeditor.proj.core.service import FunctionCandidate, GroupObjectFacts
from xknxeditor.proj.models import (
    ComObject,
    ComObjectLink,
    Device,
    Function,
    GroupAddress,
    Segment,
)

_STYLE = GroupAddressStyle.THREE_LEVEL

SWITCH, STATE = "DPST-1-1", "DPST-1-11"
DIM, PERCENT = "DPST-3-7", "DPST-5-1"
MOVE, STEP, START_STOP = "DPST-1-8", "DPST-1-7", "DPST-1-10"

# Usual flags: the objects of an actuator for the command and the state, and of a push button (one
# that can be read has the flags of a state).
COMMAND, TELLS = "CW", "CRT"
BUTTON, TOGGLE = "CT", "CWT"


def test_parse_dpt() -> None:
    assert parse_dpt("DPST-1-1") == (1, 1)
    assert parse_dpt("DPT-1") == (1, None)
    assert parse_dpt("DPST-1-x") is None
    assert parse_dpt("1") is None
    assert parse_dpt(None) is None


# --- which channel is a light or a blind ---------------------------------------------------


def _object(
    ga: int | tuple[int, ...] | None,
    dpt: str | None,
    flags: str | None,
    *,
    channel: str | None = "CH-1",
    device: int = 1,
    order: int = 0,
    ga_dpt: str | None = None,
) -> LinkedObject:
    """A group object linked with ``ga`` (several: it sends on the first; None: with none)."""
    gas = ga if isinstance(ga, tuple) else () if ga is None else (ga,)
    known = [None if flags is None else flag in flags for flag in "CRWT"]
    return LinkedObject(
        device,
        channel,
        (order,),
        dpt,
        *known,
        links=tuple((g, ga_dpt, i == 0) for i, g in enumerate(gas)),
    )


def _found(*objects: LinkedObject) -> list[tuple[str, dict[int, str]]]:
    return [
        (load.function_type, dict(load.group_addresses))
        for load in detect_loads(objects)
    ]


def test_a_switched_light() -> None:
    assert _found(_object(1, SWITCH, COMMAND)) == [(FT_SWITCH, {1: "SwitchOnOff"})]
    assert _found(_object(2, SWITCH, TELLS, order=1), _object(1, SWITCH, COMMAND)) == [
        (FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})
    ]


@pytest.mark.parametrize("state", [STATE, SWITCH])
@pytest.mark.parametrize("event_ga", [None, 3], ids=["not linked", "linked"])
def test_a_switched_light_with_a_meter_that_reports_a_limit(
    event_ga: int | None, state: str
) -> None:
    """The meter of a relay's channel sends start/stop when a limit is reached."""
    assert _found(
        _object(1, SWITCH, COMMAND),
        _object(2, state, TELLS, order=1),
        _object(event_ga, START_STOP, BUTTON, order=2),
    ) == [(FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})]


@pytest.mark.parametrize(
    "others",
    [
        pytest.param([], id="no state"),
        pytest.param([_object(2, STATE, BUTTON, order=1)], id="state cannot be read"),
        pytest.param([_object(None, STATE, "CRWT", order=1)], id="state listens"),
        pytest.param([_object(2, STATE, TELLS, order=3)], id="state comes after it"),
    ],
)
def test_a_detector_that_starts_a_staircase_light_is_not_one(
    others: list[LinkedObject],
) -> None:
    """Its output is start/stop, after an object that switches the light by hand."""
    by_hand = _object(1, SWITCH, COMMAND)
    output = _object(3, START_STOP, BUTTON, order=2)
    assert _found(by_hand, output, *others) == []


@pytest.mark.parametrize("write", [True, None], ids=["listens", "not known"])
def test_a_start_stop_that_may_listen_is_not_the_report_of_a_meter(
    write: bool | None,
) -> None:
    event = replace(_object(3, START_STOP, BUTTON, order=2), write=write)
    assert (
        _found(_object(1, SWITCH, COMMAND), _object(2, STATE, TELLS, order=1), event)
        == []
    )


def test_a_dimmed_light() -> None:
    assert _found(
        _object(1, SWITCH, COMMAND),
        _object(2, DIM, COMMAND),
        _object(3, PERCENT, COMMAND),
        _object(4, STATE, TELLS),
        _object(5, PERCENT, TELLS),
    ) == [
        (
            FT_DIM,
            {
                1: "SwitchOnOff",
                2: "DimmingControl",
                3: "DimmingValue",
                4: "InfoOnOff",
                5: "InfoDimmingValue",
            },
        )
    ]
    assert _found(_object(1, SWITCH, COMMAND), _object(3, PERCENT, COMMAND)) == [
        (FT_DIM, {1: "SwitchOnOff", 3: "DimmingValue"})
    ]


def test_a_light_with_a_colour_temperature() -> None:
    """Its objects come after those of the brightness."""
    assert _found(
        _object(1, SWITCH, COMMAND, order=0),
        _object(2, DIM, COMMAND, order=1),
        _object(3, PERCENT, COMMAND, order=2),
        _object(4, SWITCH, TELLS, order=5),
        _object(5, PERCENT, TELLS, order=6),
        _object(6, "DPST-7-600", COMMAND, order=10),
        _object(7, PERCENT, COMMAND, order=11),
        _object(8, DIM, COMMAND, order=15),
        _object(9, PERCENT, TELLS, order=20),
    ) == [
        (
            FT_DIM,
            {
                1: "SwitchOnOff",
                2: "DimmingControl",
                3: "DimmingValue",
                4: "InfoOnOff",
                5: "InfoDimmingValue",
            },
        )
    ]


def _tunable_white(**linked: int) -> list[LinkedObject]:
    """The channel of a tunable white lamp in OpenKNX's LED module, linked as ``linked`` says. Its
    lock is typed as a state, and both listens and sends."""
    objects = [
        ("switch", SWITCH, COMMAND),
        ("at_once", SWITCH, COMMAND),
        ("boost", SWITCH, COMMAND),
        ("state", STATE, TELLS),
        ("lock", STATE, TOGGLE),
        ("lock_state", STATE, TELLS),
        ("value", PERCENT, COMMAND),
        ("dim", DIM, COMMAND),
        ("value_state", PERCENT, TELLS),
        ("temperature", "DPST-7-600", COMMAND),
        ("dim_temperature", DIM, COMMAND),
        ("temperature_state", "DPST-7-600", TELLS),
        ("night", SWITCH, COMMAND),
        ("scene", "DPST-17-1", COMMAND),
    ]
    return [
        _object(linked.get(name), dpt, flags, order=order)
        for order, (name, dpt, flags) in enumerate(objects)
    ]


def test_a_tunable_white_lamp_with_a_lock() -> None:
    light = (
        FT_DIM,
        {
            1: "SwitchOnOff",
            2: "DimmingValue",
            3: "InfoOnOff",
            4: "InfoDimmingValue",
        },
    )
    links = {"switch": 1, "value": 2, "state": 3, "value_state": 4}
    assert _found(*_tunable_white(**links)) == [light]
    # Its lock is none of them, linked or not.
    assert _found(*_tunable_white(**links, lock=8, lock_state=9, night=7)) == [light]
    # The state of the lock alone is not that of the lamp.
    assert _found(*_tunable_white(switch=1, lock_state=9)) == [
        (FT_SWITCH, {1: "SwitchOnOff"})
    ]


def test_several_dimmed_lamps_on_one_channel_are_not_one() -> None:
    """Some gateways have all their lamps on one channel: as instances of one module (the objects
    have the same numbers) or one after the other."""

    def lamps(
        *linked: tuple[int | None, ...], numbers_go_on: bool
    ) -> list[LinkedObject]:
        types = [
            (SWITCH, COMMAND),
            (DIM, COMMAND),
            (PERCENT, COMMAND),
            (SWITCH, TELLS),
            (PERCENT, TELLS),
        ]
        return [
            _object(ga, dpt, flags, order=number + (lamp * 5 if numbers_go_on else 0))
            for lamp, gas in enumerate(linked)
            for number, ((dpt, flags), ga) in enumerate(zip(types, gas, strict=True))
        ]

    one, two, none = (1, 2, 3, 4, 5), (11, 12, 13, 14, 15), (None,) * 5
    for goes_on in (False, True):
        assert len(_found(*lamps(one, numbers_go_on=goes_on))) == 1
        for linked in ((one, two), (none, two), ((None, None, 3, None, 5), two)):
            assert _found(*lamps(*linked, numbers_go_on=goes_on)) == []


def test_a_detector_that_commands_the_light_is_not_one() -> None:
    """OpenKNX's presence detector: its output can be read like a state, and its channel always
    has an object for dimming."""
    light = [
        _object(1, SWITCH, COMMAND, device=1),
        _object(2, SWITCH, TELLS, device=1, order=1),
    ]
    detector = [
        _object(9, SWITCH, COMMAND, device=2),
        _object(1, SWITCH, TELLS, device=2, order=1),
        _object(None, DIM, COMMAND, device=2, order=2),
    ]
    expected = [(FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})]
    assert _found(*light, *detector) == expected
    assert _found(*detector, *light) == expected


def test_a_blind_that_tells_its_battery_level() -> None:
    states = [
        _object(ga, PERCENT, TELLS, order=order)
        for order, ga in enumerate((3, None, None, None), 2)
    ]
    assert _found(_object(1, MOVE, COMMAND), *states) == [
        (
            FT_BLIND,
            {1: "MoveUpDown", 3: "CurrentAbsolutePositionBlindsPercentage"},
        )
    ]


def test_a_blind() -> None:
    assert _found(
        _object(1, MOVE, COMMAND),
        _object(2, STEP, COMMAND),
        _object(3, PERCENT, TELLS, order=3),
        _object(4, PERCENT, TELLS, order=4),
        # Moving to a position has no role in a sun protection function.
        _object(5, PERCENT, COMMAND),
    ) == [
        (
            FT_BLIND,
            {
                1: "MoveUpDown",
                2: "StopStepUpDown",
                3: "CurrentAbsolutePositionBlindsPercentage",
                4: "CurrentAbsolutePositionSlatPercentage",
            },
        )
    ]
    assert _found(_object(1, "DPST-3-8", COMMAND)) == [(FT_BLIND, {1: ""})]


def test_the_stop_of_a_blind_is_not_what_starts_a_reference_run() -> None:
    """An actuator may have an object of the type start/stop that measures the travel time."""
    up_down = _object(1, MOVE, COMMAND, order=0)
    start_run = _object(3, START_STOP, COMMAND, order=2)
    # The group address of the stop has the type of the up/down command, by mistake.
    stop = _object(2, STEP, COMMAND, order=1, ga_dpt=MOVE)
    assert _found(up_down, stop, start_run) == [
        (FT_BLIND, {1: "MoveUpDown", 2: "StopStepUpDown"})
    ]
    # Without a stop that is one for sure, none.
    for other in (
        _object(None, STEP, COMMAND, order=1),
        _object(2, "DPST-1-17", COMMAND, order=1),
        _object(2, STEP, TOGGLE, order=1),
    ):
        assert _found(up_down, other, start_run) == [(FT_BLIND, {1: "MoveUpDown"})]
    # Nor when the wrong type is that of a group, and another address has the right one.
    group = _linked_to((9, MOVE), (2, STEP), dpt=STEP, order=1)
    assert _found(up_down, group, _object(9, MOVE, BUTTON, device=2)) == [
        (FT_BLIND, {1: "MoveUpDown"})
    ]
    # One whose group address fits as well comes first.
    assert _found(up_down, stop, _object(4, STEP, COMMAND, order=3)) == [
        (FT_BLIND, {1: "MoveUpDown", 4: "StopStepUpDown"})
    ]


@pytest.mark.parametrize(
    "objects",
    [
        pytest.param([_object(1, "DPST-1-19", TELLS)], id="window contact"),
        pytest.param([_object(1, SWITCH, TELLS)], id="window contact as a switch"),
        pytest.param(
            [_object(1, SWITCH, TELLS), _object(2, "DPST-1-3", COMMAND)],
            id="window contact that can be locked",
        ),
        pytest.param(
            [_object(1, SWITCH, TELLS), _object(2, SWITCH, COMMAND)],
            id="window contact with a lock typed as a switch",
        ),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(2, SWITCH, BUTTON, order=1)],
            id="presence detector with its lock first",
        ),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(2, STATE, "CRWT", order=1)],
            id="presence detector with its output typed as a state",
        ),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(None, SWITCH, BUTTON, order=1)],
            id="presence detector linked with its lock only",
        ),
        pytest.param([_object(1, SWITCH, BUTTON)], id="push button"),
        pytest.param([_object(1, SWITCH, TOGGLE)], id="push button that toggles"),
        pytest.param(
            [_object(1, SWITCH, BUTTON), _object(2, SWITCH, COMMAND)],
            id="push button with an LED",
        ),
        pytest.param(
            [_object(1, SWITCH, TELLS), _object(2, SWITCH, COMMAND)],
            id="push button that can be read, with the state",
        ),
        pytest.param(
            [_object(None, SWITCH, TELLS), _object(2, SWITCH, COMMAND, order=1)],
            id="push button linked with the state only",
        ),
        pytest.param(
            [_object(1, SWITCH, BUTTON), _object(2, DIM, BUTTON)],
            id="push button that dims",
        ),
        pytest.param([_object(1, MOVE, BUTTON)], id="push button for a blind"),
        pytest.param(
            [_object(9, SWITCH, COMMAND), _object(1, MOVE, BUTTON, order=1)],
            id="push button for a blind with its lock first",
        ),
        pytest.param(
            [_object(9, SWITCH, COMMAND), _object(1, MOVE, TELLS, order=1)],
            id="push button for a blind that can be read, with its lock first",
        ),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(2, PERCENT, TELLS)],
            id="heating valve",
        ),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(None, PERCENT, TELLS, order=1)],
            id="heating valve with its state not linked",
        ),
        pytest.param([_object(1, PERCENT, COMMAND)], id="continuous heating valve"),
        pytest.param([_object(1, "DPST-1-2", COMMAND)], id="another 1-bit type"),
        pytest.param([_object(1, "DPT-1", COMMAND)], id="1 bit without a subtype"),
        pytest.param([_object(1, None, COMMAND)], id="no datapoint type"),
        pytest.param([_object(1, SWITCH, None)], id="flags not known"),
        pytest.param([_object(1, SWITCH, "W")], id="does not communicate"),
        pytest.param([_object(1, SWITCH, COMMAND, channel=None)], id="no channel"),
        pytest.param(
            [_object(1, SWITCH, COMMAND), _object(2, MOVE, COMMAND)],
            id="a light and a blind",
        ),
        pytest.param(
            [
                _object(1, SWITCH, COMMAND, order=0),
                _object(2, STATE, TELLS, order=1),
                _object(3, SWITCH, COMMAND, order=2),
                _object(4, STATE, TELLS, order=3),
            ],
            id="several lights",
        ),
        pytest.param(
            [_object(1, MOVE, COMMAND)]
            + [_object(n, PERCENT, TELLS) for n in (2, 3, 4)],
            id="several blinds",
        ),
        pytest.param(
            [_object(1, MOVE, COMMAND), _object(2, MOVE, COMMAND, order=1)],
            id="several blinds without a position",
        ),
    ],
)
def test_not_a_light_or_blind(objects: list[LinkedObject]) -> None:
    assert _found(*objects) == []


def test_the_types_of_object_and_group_address_have_to_agree() -> None:
    assert _found(_object(1, "DPT-1", COMMAND, ga_dpt=SWITCH))
    assert _found(_object(1, None, COMMAND, ga_dpt=SWITCH))
    assert _found(_object(1, SWITCH, COMMAND, ga_dpt="DPT-1"))
    assert not _found(_object(1, "DPST-1-3", COMMAND, ga_dpt=SWITCH))
    assert not _found(_object(1, "DPT-5", COMMAND, ga_dpt=SWITCH))


def test_an_actuator_and_a_push_button_showing_its_state() -> None:
    actuator = [_object(1, SWITCH, COMMAND), _object(2, SWITCH, TELLS, order=1)]
    button = [
        _object(1, SWITCH, TELLS, device=2),
        _object(2, SWITCH, COMMAND, device=2, order=1),
    ]
    expected = [(FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})]
    assert _found(*actuator, *button) == expected
    assert _found(*button, *actuator) == expected


def test_a_state_that_cannot_be_read() -> None:
    """Some actuators send their state without the read flag. With a command no detector receives,
    or typed as a state, it is one for certain."""
    dimmer = [_object(1, SWITCH, COMMAND), _object(None, DIM, COMMAND, order=1)]
    assert _found(*dimmer, _object(2, PERCENT, "CT", order=2)) == [
        (FT_DIM, {1: "SwitchOnOff", 2: "InfoDimmingValue"})
    ]
    assert _found(_object(1, MOVE, COMMAND), _object(2, PERCENT, "CT", order=1)) == [
        (
            FT_BLIND,
            {1: "MoveUpDown", 2: "CurrentAbsolutePositionBlindsPercentage"},
        )
    ]
    assert _found(_object(1, SWITCH, COMMAND), _object(2, STATE, "CT", order=1)) == [
        (FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})
    ]


def test_the_place_of_an_object_counts_also_when_the_one_before_has_no_link() -> None:
    assert _found(
        _object(1, MOVE, COMMAND),
        _object(None, PERCENT, TELLS, order=1),
        _object(4, PERCENT, TELLS, order=2),
    ) == [(FT_BLIND, {1: "MoveUpDown", 4: "CurrentAbsolutePositionSlatPercentage"})]
    # Only the colour temperature of a lamp is dimmed.
    assert _found(
        _object(1, SWITCH, COMMAND),
        _object(None, DIM, COMMAND, order=1),
        _object(None, PERCENT, COMMAND, order=2),
        _object(7, PERCENT, COMMAND, order=3),
        _object(8, DIM, COMMAND, order=4),
    ) == [(FT_SWITCH, {1: "SwitchOnOff"})]


def test_an_object_without_links_is_not_a_command() -> None:
    assert _found(_object(None, SWITCH, COMMAND), _object(2, STATE, TELLS)) == []
    assert _found(_object(None, DIM, COMMAND), _object(1, SWITCH, COMMAND)) == [
        (FT_SWITCH, {1: "SwitchOnOff"})
    ]


def test_command_and_state_on_the_same_group_address() -> None:
    assert _found(_object(1, SWITCH, COMMAND), _object(1, SWITCH, TELLS)) == [
        (FT_SWITCH, {1: "SwitchOnOff"})
    ]
    # Also on two channels switched together.
    assert _found(
        *(
            _object(1, SWITCH, flags, channel=channel, order=order)
            for channel in "AB"
            for order, flags in enumerate((COMMAND, TELLS))
        )
    ) == [(FT_SWITCH, {1: "SwitchOnOff"})]


def test_a_channel_showing_the_state_of_another_is_none() -> None:
    light = [_object(1, SWITCH, COMMAND), _object(2, STATE, TELLS)]
    led = _object(2, None, COMMAND, device=2, ga_dpt=SWITCH)
    assert _found(*light, led) == _found(*light)


def test_the_address_of_all_lights_is_not_that_of_one() -> None:
    all_off = 99
    lights = [
        # The central address first, and on one channel after its own.
        _object(
            (all_off, n) if n > 1 else (n, all_off), SWITCH, COMMAND, channel=f"{n}"
        )
        for n in range(1, CENTRAL_MIN_CHANNELS + 1)
    ]
    assert [set(gas) for _type, gas in _found(*lights)] == [
        {n} for n in range(1, CENTRAL_MIN_CHANNELS + 1)
    ]
    # Fewer channels: still not the own one of any of them.
    assert [set(gas) for _type, gas in _found(*lights[:2])] == [{1}, {2}]
    # Channels with nothing but the central address.
    only = [
        _object(all_off, SWITCH, COMMAND, channel=f"{n}")
        for n in range(CENTRAL_MIN_CHANNELS)
    ]
    assert _found(*only) == []


def test_an_address_marked_as_central_is_left_out() -> None:
    both = _object((99, 1), SWITCH, COMMAND)
    assert [load.commands for load in detect_loads([both], central={99})] == [{1}]
    assert detect_loads([_object(99, SWITCH, COMMAND)], central={99}) == []


def _linked_to(
    *gas: tuple[int, str | None], dpt: str = SWITCH, order: int = 0
) -> LinkedObject:
    """An object for the commands of an actuator, linked with group addresses of these types."""
    links = tuple((ga, ga_dpt, i == 0) for i, (ga, ga_dpt) in enumerate(gas))
    return replace(_object(None, dpt, COMMAND, order=order), links=links)


def test_an_unused_address_does_not_stand_in_for_that_of_the_push_button() -> None:
    """An object may also listen to a group address nothing sends on, kept for later."""
    for dpt in (None, "DPT-1", SWITCH):
        light = _linked_to((8, SWITCH), (1, dpt))
        for flags in (BUTTON, TOGGLE):
            button = _object(1, SWITCH, flags, device=2)
            assert _found(light, button) == [(FT_SWITCH, {1: "SwitchOnOff"})]
    # A stop that is sent as open/close.
    stop = _linked_to((8, STEP), (2, "DPST-1-9"), dpt=STEP, order=1)
    assert _found(
        _object(1, MOVE, COMMAND), stop, _object(2, "DPST-1-9", BUTTON, device=2)
    ) == [(FT_BLIND, {1: "MoveUpDown", 2: "StopStepUpDown"})]


@pytest.mark.parametrize(
    ("other_type", "objects"),
    [
        pytest.param(SWITCH, [], id="nothing sends"),
        pytest.param(
            "DPST-1-5", [_object(9, "DPST-1-5", BUTTON, device=2)], id="wind alarm"
        ),
        pytest.param(
            SWITCH, [_object(9, SWITCH, TELLS, device=2)], id="state of another device"
        ),
        pytest.param(
            SWITCH,
            [
                _object(9, SWITCH, BUTTON, device=2),
                _object(9, "DPT-1", COMMAND, device=3),
            ],
            id="switches something else too",
        ),
        pytest.param(
            SWITCH,
            [
                _object(9, SWITCH, BUTTON, device=2),
                _object((5, 9), SWITCH, TOGGLE, device=3),
            ],
            id="that of a group of push buttons",
        ),
        pytest.param(
            None, [_object(9, "DPST-1-5", BUTTON, device=2)], id="alarm without a type"
        ),
        pytest.param(
            "DPST-1-9",
            [_object(9, "DPST-1-9", BUTTON, device=2)],
            id="window contact",
        ),
    ],
)
def test_the_first_address_stays_when_the_other_is_not_that_of_the_light(
    other_type: str, objects: list[LinkedObject]
) -> None:
    """Nothing in the project sends on the first one, as when a visualisation outside it does."""
    assert _found(_linked_to((1, SWITCH), (9, other_type)), *objects) == [
        (FT_SWITCH, {1: "SwitchOnOff"})
    ]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(_object(1, SWITCH, BUTTON, device=3), id="push button"),
        pytest.param(_object(1, SWITCH, COMMAND, device=3, channel=None), id="display"),
        pytest.param(_object(1, SWITCH, None, device=3), id="flags not known"),
        pytest.param(_object(1, SWITCH, BUTTON, order=1), id="of the same channel"),
    ],
)
def test_the_first_address_stays_when_something_else_is_linked_with_it(
    other: LinkedObject,
) -> None:
    light = _linked_to((1, SWITCH), (9, SWITCH))
    button = _object(9, SWITCH, BUTTON, device=2)
    # A dimming object makes it an actuator, whatever else its channel sends.
    dim = _object(2, DIM, COMMAND, order=2)
    assert _found(light, dim, button, other) == [
        (FT_DIM, {1: "SwitchOnOff", 2: "DimmingControl"})
    ]


def test_each_role_keeps_its_address_when_an_object_also_listens_to_another() -> None:
    """The stop of a blind may listen to the up/down address too, and the other way round."""
    button = _object(1, MOVE, BUTTON, device=2)
    blind = [(FT_BLIND, {1: "MoveUpDown", 2: "StopStepUpDown"})]
    stop = _linked_to((2, STEP), (1, MOVE), dpt=STEP, order=1)
    assert _found(_object(1, MOVE, COMMAND), stop, button) == blind
    up_down = _linked_to((1, MOVE), (2, STEP), dpt=MOVE)
    button = _object(2, STEP, BUTTON, device=2)
    assert _found(up_down, _object(2, STEP, COMMAND, order=1), button) == blind


def test_the_address_of_the_own_state_does_not_become_the_command() -> None:
    assert _found(
        _linked_to((1, SWITCH), (9, SWITCH)),
        _object(9, SWITCH, TELLS, order=1),
        _object(9, SWITCH, BUTTON, device=2),
    ) == [(FT_SWITCH, {1: "SwitchOnOff", 9: "InfoOnOff"})]


def test_channels_switched_together_choose_the_same_address() -> None:
    """Also when one of them tells its state on one of the addresses."""
    assert _found(
        _object((8, 1), SWITCH, COMMAND, channel="A"),
        _object(3, SWITCH, TELLS, channel="A", order=1),
        _object((8, 1), SWITCH, COMMAND, channel="B"),
        _object(1, SWITCH, TELLS, channel="B", order=1),
    ) == [(FT_SWITCH, {8: "SwitchOnOff", 3: "InfoOnOff"})]


def test_the_own_address_counts_before_that_of_a_group_a_push_button_sends_on() -> None:
    assert _found(
        _object((1, 9), SWITCH, COMMAND),
        _object((2, 9), SWITCH, COMMAND, channel="CH-2"),
        _object(9, SWITCH, BUTTON, device=2),
    ) == [(FT_SWITCH, {1: "SwitchOnOff"}), (FT_SWITCH, {2: "SwitchOnOff"})]


def test_channels_switched_together_are_one_light() -> None:
    assert _found(
        _object(1, SWITCH, COMMAND, channel="A"),
        _object(1, SWITCH, COMMAND, channel="B"),
        _object(2, STATE, TELLS, channel="B"),
    ) == [(FT_SWITCH, {1: "SwitchOnOff", 2: "InfoOnOff"})]


# --- in a project ----------------------------------------------------------------------------


@dataclass
class _Project:
    svc: ProjectService
    pid: str
    building: int

    def room(self, name: str) -> int:
        return self.svc.create_space(self.pid, 0, "Room", name, parent_id=self.building)

    def cabinet(self, room: int) -> int:
        return self.svc.create_space(
            self.pid, 0, "DistributionBoard", "Cabinet", parent_id=room
        )

    def ga(self, address: str, name: str) -> int:
        return self.svc.create_group_address(
            self.pid, 0, parse_ga(address, _STYLE), name
        )

    def device(
        self,
        objects: list[tuple[int, str, str | None]],
        *,
        space: int | None,
        channel: str | None = "CH-1",
        name: str = "",
    ) -> int:
        """A device with one channel, an object for each ``(group address, type, flags)``;
        without flags the project does not know them."""
        session = self.svc._state(self.pid).session
        segment = session.query(Segment).first()
        assert segment is not None
        device = Device(
            segment_id=segment.id, product_ref_id="test", space_id=space, name=name
        )
        session.add(device)
        for number, (ga_id, dpt, flags) in enumerate(objects):
            known = {
                f"{flag}_flag": None if flags is None else letter in flags
                for flag, letter in (
                    ("communication", "C"),
                    ("read", "R"),
                    ("write", "W"),
                    ("transmit", "T"),
                )
            }
            com_object = ComObject(
                ref_id=f"M-1_A-1_O-{number}_R-1", channel_id=channel, **known
            )
            device.com_objects.append(com_object)
            ga = session.get(GroupAddress, ga_id)
            assert ga is not None
            ga.datapoint_type = dpt
            session.flush()
            session.add(
                ComObjectLink(
                    com_object_id=com_object.id,
                    group_address_id=ga_id,
                    is_sending=True,
                )
            )
        session.commit()
        return device.id

    def candidates(self, **known: object) -> list[FunctionCandidate]:
        return self.svc.function_candidates(self.pid, 0, **known)  # pyright: ignore[reportArgumentType]


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-FW", group_address_style=_STYLE)
    return _Project(svc, pid, svc.space_tree(pid, 0)[0].id)


def test_the_room_is_that_of_the_push_button(project: _Project) -> None:
    kitchen = project.room("Kitchen")
    cabinet = project.cabinet(project.room("Technics"))
    light, state = project.ga("1/0/1", "Light"), project.ga("1/0/2", "Light State")
    project.device(
        [(light, SWITCH, COMMAND), (state, STATE, TELLS)],
        space=cabinet,
        name="Actuator",
    )
    project.device([(light, SWITCH, BUTTON)], space=kitchen)

    (found,) = project.candidates()
    assert (found.space_id, found.space_name) == (kitchen, "Kitchen")
    assert [room.id for room in found.rooms] == [kitchen]
    assert found.name == "Light"
    assert found.device_name == "Actuator"
    assert found.function_type == FT_SWITCH
    assert found.group_address_ids == [light, state]
    assert found.group_address_texts == ["Light (1/0/1)", "Light State (1/0/2)"]
    assert found.roles == ["SwitchOnOff", "InfoOnOff"]


def test_push_buttons_in_two_rooms_leave_the_room_open(project: _Project) -> None:
    kitchen, hall = project.room("Kitchen"), project.room("Hall")
    light = project.ga("1/0/1", "Light")
    project.device([(light, SWITCH, COMMAND)], space=project.cabinet(hall))
    # Two push buttons in one room are no doubt.
    project.device([(light, SWITCH, BUTTON)], space=kitchen)
    project.device([(light, SWITCH, TOGGLE)], space=kitchen)
    assert project.candidates()[0].space_id == kitchen

    project.device([(light, SWITCH, BUTTON)], space=hall)
    (found,) = project.candidates()
    assert (found.space_id, found.space_name) == (None, "")
    assert [room.id for room in found.rooms] == [hall, kitchen]


def test_without_a_push_button_the_room_is_open(project: _Project) -> None:
    light = project.ga("1/0/1", "Light")
    technics = project.room("Technics")
    actuator = project.device([(light, SWITCH, COMMAND)], space=technics)
    # Those that send nothing, are in a cabinet or nowhere tell no room.
    project.device([(light, SWITCH, COMMAND)], space=technics, channel=None)
    project.device([(light, SWITCH, BUTTON)], space=project.cabinet(technics))
    project.device([(light, SWITCH, BUTTON)], space=None)
    (found,) = project.candidates()
    assert (found.space_id, found.rooms) == (None, ())

    # An actuator made to be built into a wall is where its light is.
    (found,) = project.candidates(not_rail_mounted={actuator})
    assert found.space_id == technics
    # Its push button is in another room: one of the two.
    hall = project.room("Hall")
    project.device([(light, SWITCH, BUTTON)], space=hall)
    (found,) = project.candidates(not_rail_mounted={actuator})
    assert found.space_id is None
    assert {room.id for room in found.rooms} == {hall, technics}


def test_the_state_tells_no_room(project: _Project) -> None:
    light, state = project.ga("1/0/1", "Light"), project.ga("1/0/2", "State")
    project.device([(light, SWITCH, COMMAND), (state, STATE, TELLS)], space=None)
    project.device([(state, STATE, TELLS)], space=project.room("Hall"), channel=None)
    (found,) = project.candidates()
    assert found.rooms == ()


def test_window_contact_and_push_button_give_no_function(project: _Project) -> None:
    room = project.room("Kitchen")
    project.device([(project.ga("1/0/1", "Window"), SWITCH, TELLS)], space=room)
    project.device([(project.ga("1/0/2", "Button"), SWITCH, TOGGLE)], space=room)
    assert project.candidates() == []


def _objects_of(project: _Project, device_id: int) -> list[ComObject]:
    session = project.svc._state(project.pid).session
    return session.query(ComObject).filter_by(device_id=device_id).all()


def test_facts_of_the_application_fill_what_the_project_lacks(
    project: _Project,
) -> None:
    light = project.ga("1/0/1", "Light")
    actuator = project.device([(light, "DPT-1", None)], space=None)
    assert project.candidates() == []
    (com_object,) = _objects_of(project, actuator)
    facts = GroupObjectFacts(
        SWITCH, communication=True, read=False, write=True, transmit=False
    )
    assert len(project.candidates(facts={com_object.id: facts})) == 1
    # What the project stores goes first.
    com_object.transmit_flag = True
    project.svc._state(project.pid).session.commit()
    assert project.candidates(facts={com_object.id: facts}) == []


def test_channels_come_from_the_tree_of_the_device(project: _Project) -> None:
    """An import stores the channel for some objects only, the tree lists all of them."""
    light, state = project.ga("1/0/1", "Light"), project.ga("1/0/2", "State")
    device_id = project.device(
        [(light, SWITCH, COMMAND), (state, SWITCH, TELLS)], space=None, channel=None
    )
    session = project.svc._state(project.pid).session
    device = session.get(Device, device_id)
    assert device is not None
    device.group_object_tree = (
        '<GroupObjectTree><Nodes><Node Type="Channel" RefId="CH-1" '
        'GroupObjectInstances="O-0_R-1"><Nodes><Node Type="Folder" RefId="PB-1" '
        'GroupObjectInstances="O-1_R-1" /></Nodes></Node></Nodes></GroupObjectTree>'
    )
    _objects_of(project, device_id)[1].channel_id = "CH-1"
    session.commit()

    def never(_device_id: int) -> dict[int, str]:
        raise AssertionError("the channels are known")

    (found,) = project.candidates(read_channels=never)
    assert found.channel_id == "CH-1"
    assert found.roles == ["SwitchOnOff", "InfoOnOff"]

    # Objects listed outside a channel are in none, which is known as well.
    _objects_of(project, device_id)[1].channel_id = None
    device.group_object_tree = (
        '<GroupObjectTree GroupObjectInstances="O-0_R-1 O-1_R-1" />'
    )
    session.commit()
    assert project.candidates(read_channels=never) == []


def test_the_application_is_only_asked_for_what_may_be_a_load(
    project: _Project,
) -> None:
    light, state = project.ga("1/0/1", "Light"), project.ga("1/0/2", "State")
    actuator = project.device(
        [(light, SWITCH, COMMAND), (state, SWITCH, TELLS)], space=None, channel=None
    )
    project.device([(light, SWITCH, BUTTON)], space=None, channel=None)
    known = project.device([(state, SWITCH, COMMAND)], space=None)
    asked: list[int] = []

    def read(device_id: int) -> dict[int, str]:
        asked.append(device_id)
        return {o.id: "CH-7" for o in _objects_of(project, device_id)}

    (found,) = project.candidates(read_channels=read)
    assert (found.device_id, found.channel_id) == (actuator, "CH-7")
    assert found.roles == ["SwitchOnOff", "InfoOnOff"]
    assert asked == [actuator]
    assert known not in asked


def test_an_object_a_parameter_added_may_tell_it_is_a_push_button(
    project: _Project,
) -> None:
    """Its channel is not stored, and it has no link yet."""
    device_id = project.device(
        [(project.ga("1/0/1", "Lock"), SWITCH, COMMAND)], space=None
    )
    assert len(project.candidates()) == 1
    session = project.svc._state(project.pid).session
    added = ComObject(device_id=device_id, ref_id="M-1_A-1_O-5_R-1")
    session.add(added)
    session.commit()
    output = GroupObjectFacts(
        SWITCH, communication=True, read=False, write=False, transmit=True
    )

    def read(_device_id: int) -> dict[int, str]:
        return {o.id: "CH-1" for o in _objects_of(project, device_id)}

    assert project.candidates(facts={added.id: output}, read_channels=read) == []


def test_the_number_of_an_object_says_which_is_first(project: _Project) -> None:
    """Also in a module, whatever the order the project lists the objects in."""
    room = project.room("Kitchen")
    light, state = project.ga("1/0/1", "Light"), project.ga("1/0/2", "State")
    button = project.device(
        [(state, SWITCH, COMMAND), (light, SWITCH, TELLS)], space=room
    )
    session = project.svc._state(project.pid).session
    listens, sends = session.query(ComObject).filter_by(device_id=button)
    listens.ref_id, sends.ref_id = (
        "MD-1_M-100_MI-1_O-2-1_R-2",
        "MD-1_M-100_MI-1_O-2-0_R-1",
    )
    session.commit()
    assert project.candidates() == []


def test_an_address_marked_central_in_the_project(project: _Project) -> None:
    light = project.ga("1/0/1", "All")
    project.device([(light, SWITCH, COMMAND)], space=None)
    session = project.svc._state(project.pid).session
    ga = session.get(GroupAddress, light)
    assert ga is not None
    ga.central = True
    session.commit()
    assert project.candidates() == []


def test_a_nameless_group_address_leaves_the_name_of_the_device(
    project: _Project,
) -> None:
    project.device(
        [(project.ga("1/0/1", ""), SWITCH, COMMAND)], space=None, name="Actuator"
    )
    (found,) = project.candidates()
    assert found.name == "Actuator"
    assert found.group_address_texts == ["1/0/1"]


def _dimmer(project: _Project, space: int) -> FunctionCandidate:
    switch = project.ga("1/0/1", "Lamp")
    value = project.ga("1/0/2", "Lamp Value")
    shown = project.ga("1/0/3", "Lamp Shown")
    project.device(
        [(switch, SWITCH, COMMAND), (shown, PERCENT, TELLS), (value, PERCENT, COMMAND)],
        space=None,
    )
    project.device([(switch, SWITCH, BUTTON)], space=space)
    (found,) = project.candidates()
    return found


def test_accepting_is_one_undo_step(project: _Project) -> None:
    room = project.room("Kitchen")
    found = _dimmer(project, room)
    svc, pid = project.svc, project.pid
    before = svc.cursor(pid)
    function_id = svc.accept_function_candidate(pid, found)

    session = svc._state(pid).session
    function = session.get(Function, function_id)
    assert function is not None
    assert (function.space_id, function.name) == (room, "Lamp")
    links = [
        (link.group_address.name, link.role, link.group_address.datapoint_type)
        for link in function.group_addresses
    ]
    assert [(name, role) for name, role, _dpt in links] == [
        ("Lamp", "SwitchOnOff"),
        ("Lamp Value", "DimmingValue"),
        ("Lamp Shown", "InfoDimmingValue"),
    ]
    assert function_roles(
        function.function_type, [(role, dpt) for _name, role, dpt in links]
    ) == ["SwitchOnOff", "DimmingValue", "InfoDimmingValue"]

    # It is not suggested again until it is undone.
    assert project.candidates() == []
    svc.undo(pid)
    assert svc.cursor(pid) == before
    assert session.get(Function, function_id) is None
    assert project.candidates() == [found]
    svc.redo(pid)
    restored = session.get(Function, function_id)
    assert restored is not None
    assert [link.role for link in restored.group_addresses] == [
        r for _n, r, _d in links
    ]


def test_a_shared_dimming_address_does_not_hide_the_other_light(
    project: _Project,
) -> None:
    room = project.room("Kitchen")
    dim = project.ga("1/1/9", "Dim Both")
    lamps = [project.ga(f"1/0/{n}", f"Lamp {n}") for n in (1, 2)]
    for lamp in lamps:
        project.device([(lamp, SWITCH, COMMAND), (dim, DIM, COMMAND)], space=None)
    first, second = project.candidates()
    project.svc.accept_function_candidate(project.pid, replace(first, space_id=room))
    assert project.candidates() == [second]


def test_name_type_and_room_can_be_changed(project: _Project) -> None:
    kitchen, hall = project.room("Kitchen"), project.room("Hall")
    found = _dimmer(project, kitchen)
    svc, pid = project.svc, project.pid
    changed = replace(found, name="Socket", function_type="FT-10", space_id=hall)
    function_id = svc.accept_function_candidate(pid, changed)
    function = svc._state(pid).session.get(Function, function_id)
    assert function is not None
    assert (function.name, function.function_type) == ("Socket", "FT-10")
    assert function.space_id == hall
    # A socket is not dimmed.
    assert [link.role for link in function.group_addresses] == ["SwitchOnOff", "", ""]


def test_accepting_needs_a_room(project: _Project) -> None:
    found = _dimmer(project, project.room("Kitchen"))
    svc, pid = project.svc, project.pid
    before = svc.cursor(pid)
    with pytest.raises(ValueError, match="room"):
        svc.accept_function_candidate(pid, replace(found, space_id=None))
    with pytest.raises(KeyError):
        svc.accept_function_candidate(pid, replace(found, space_id=99999))
    assert svc.cursor(pid) == before
