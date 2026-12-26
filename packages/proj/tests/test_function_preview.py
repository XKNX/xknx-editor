"""The preview of a switchable light from chosen group objects: which group addresses it gets, new
or reused, the links, and what stands in the way. Nothing is changed."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga, parse_ga
from xknxeditor.proj.core.function_detect import CENTRAL_MIN_CHANNELS, LinkedObject
from xknxeditor.proj.core.function_preview import (
    ChosenObject,
    FunctionPreview,
    FunctionRequest,
    KnownAddress,
    PlannedAddress,
    PlannedLink,
    preview_function,
)
from xknxeditor.proj.core.service import GroupObjectFacts
from xknxeditor.proj.models import (
    ComObject,
    Device,
    GroupAddress,
    GroupRange,
    Installation,
    Segment,
    Space,
)

SWITCH, STATE, PERCENT = "DPST-1-1", "DPST-1-11", "DPST-5-1"
COMMAND, TELLS = "CW", "CRT"
BUTTON, TOGGLE = "CT", "CWT"
ON_OFF, INFO = "SwitchOnOff", "InfoOnOff"

ACTUATOR, PUSH_BUTTON = 1, 2


def _object(
    dpt: str | None,
    flags: str | None,
    *gas: int,
    device: int = ACTUATOR,
    channel: str | None = "CH-1",
    order: int = 0,
) -> LinkedObject:
    """A group object linked with ``gas``, sending on the first."""
    known = [None if flags is None else flag in flags for flag in "CRWT"]
    return LinkedObject(
        device,
        channel,
        (order,),
        dpt,
        *known,
        links=tuple((ga, None, i == 0) for i, ga in enumerate(gas)),
    )


def _known(
    ga: int,
    dpt: str | None = SWITCH,
    *,
    central: bool = False,
    listeners: int = 1,
    function_id: int | None = None,
) -> KnownAddress:
    return KnownAddress(ga, f"GA {ga}", dpt, central, listeners, function_id)


def _preview(
    objects: Mapping[int, LinkedObject],
    *,
    chosen: Mapping[int, str | None] | None = None,
    addresses: Mapping[int, KnownAddress] | None = None,
    free: tuple[int, ...] = (100, 101, 102),
    sizes: Mapping[int, str] | None = None,
    taken_names: Mapping[str, tuple[int, ...]] | None = None,
    use: tuple[tuple[str, int], ...] = (),
) -> FunctionPreview:
    """The preview for the objects ``chosen`` (all of them without it)."""
    linked = {ga for obj in objects.values() for ga, _dpt, _sends in obj.links}
    wanted = dict.fromkeys(objects) if chosen is None else chosen
    return preview_function(
        FunctionRequest(
            "FT-1",
            "Lamp",
            tuple(ChosenObject(number, role) for number, role in wanted.items()),
            space_id=1,
            group_range_id=1,
            state_name="Lamp State",
            addresses=use,
        ),
        objects,
        addresses if addresses is not None else {ga: _known(ga) for ga in linked},
        {1: {address: address for address in free}},
        sizes=sizes or {},
        taken_names=taken_names or {},
    )


def _roles(preview: FunctionPreview) -> dict[int, str | None]:
    return {o.com_object_id: o.role for o in preview.objects}


def _codes(preview: FunctionPreview) -> dict[str, bool]:
    """The points, and whether each stands in the way."""
    return {p.code: p.blocking for p in preview.points}


def _light(*command: int, state: tuple[int, ...] = ()) -> dict[int, LinkedObject]:
    """An actuator's channel: the command (1) and the state (2)."""
    return {
        1: _object(SWITCH, COMMAND, *command),
        2: _object(SWITCH, TELLS, *state, order=1),
    }


def _button(*gas: int, flags: str = BUTTON) -> LinkedObject:
    return _object(SWITCH, flags, *gas, device=PUSH_BUTTON)


# --- what each object is for ---------------------------------------------------------------


def test_new_addresses_for_an_actuator_and_a_push_button() -> None:
    preview = _preview({**_light(), 3: _button()})
    assert preview.addresses == (
        PlannedAddress(ON_OFF, "new", None, 100, "Lamp", SWITCH),
        PlannedAddress(INFO, "new", None, 101, "Lamp State", SWITCH),
    )
    assert _roles(preview) == {1: ON_OFF, 2: INFO, 3: ON_OFF}
    assert preview.links == (
        PlannedLink(1, ON_OFF, "add", is_sending=True),
        PlannedLink(3, ON_OFF, "add", is_sending=True),
        PlannedLink(2, INFO, "add", is_sending=True),
    )
    assert preview.points == ()
    assert preview.can_apply


def test_every_object_says_why_it_was_matched() -> None:
    preview = _preview({**_light(), 3: _button()})
    assert [o.why for o in preview.objects] == [
        "actuator_command",
        "actuator_state",
        "sends_command",
    ]
    listens, tells, sends = (o.reason for o in preview.objects)
    assert "only listens" in listens and "1.001" in listens
    assert "can be read" in tells and "1.001" in tells
    assert "sends" in sends and "1.001" in sends


def test_the_status_is_optional() -> None:
    preview = _preview(_light(), chosen={1: None})
    assert [a.role for a in preview.addresses] == [ON_OFF]
    assert _codes(preview) == {"no_state": False, "no_command_sent": False}
    assert preview.can_apply


def test_the_type_of_a_state_is_enough() -> None:
    objects = {
        1: _object(STATE, TELLS, channel=None),
        2: _object(STATE, COMMAND, channel=None, device=PUSH_BUTTON),
        3: _object(STATE, TOGGLE, channel=None, device=3),
    }
    preview = _preview(objects)
    # A lock may be typed as a state too, and both listens and sends.
    assert _roles(preview) == {1: INFO, 2: INFO, 3: None}
    # A new address for it has the type of the object that tells it.
    assert preview.addresses[-1].datapoint_type == STATE


def test_a_push_button_that_shows_the_state() -> None:
    objects = {
        1: _button(),
        2: _object(SWITCH, COMMAND, device=PUSH_BUTTON, order=1),
    }
    assert _roles(_preview(objects)) == {1: ON_OFF, 2: INFO}
    objects[1] = _button(flags=TOGGLE)
    assert _roles(_preview(objects)) == {1: ON_OFF, 2: INFO}


def test_a_push_button_that_can_be_read_is_not_clear() -> None:
    """It has the flags of an actuator's state, and what shows the state those of its command."""
    objects = {
        1: _button(flags=TELLS),
        2: _object(SWITCH, COMMAND, device=PUSH_BUTTON, order=1),
    }
    preview = _preview(objects)
    assert _roles(preview) == {1: None, 2: None}
    assert _codes(preview)["unclear_role"]
    assert not preview.can_apply
    assert preview.addresses == preview.links == ()

    # The caller says it.
    preview = _preview(objects, chosen={1: ON_OFF, 2: INFO})
    assert _roles(preview) == {1: ON_OFF, 2: INFO}
    assert "unclear_role" not in _codes(preview)
    assert [link.com_object_id for link in preview.links] == [1, 2]


@pytest.mark.parametrize(
    "objects",
    [
        # In no channel, nothing else tells what it is.
        {1: _object(SWITCH, COMMAND, channel=None)},
        {1: _object(SWITCH, TELLS, channel=None)},
        # The LED of a push button may have a channel of its own.
        {1: _object(SWITCH, COMMAND)},
        # A state without the read flag, or the output of a detector that can be locked.
        {1: _object(SWITCH, BUTTON, order=1), 9: _object(SWITCH, COMMAND)},
        # Both listens and sends, as a push button does, but its channel is switched first.
        {1: _object(SWITCH, "CRWT", order=1), 9: _object(SWITCH, COMMAND)},
        # A push button that toggles, or an LED with a channel of its own.
        {1: _object(SWITCH, TOGGLE)},
        {1: _object(SWITCH, TOGGLE, channel=None)},
        # In no channel, on a device that is switched as well: an alarm, or a state.
        {1: _object(SWITCH, TOGGLE, channel=None), 9: _object("DPST-1-8", COMMAND)},
        {1: _object(SWITCH, BUTTON, channel=None), 9: _object(SWITCH, COMMAND, channel=None)},
        # One of the two shows the state, the other may be a lock.
        {1: _object(SWITCH, COMMAND, order=1), 9: _object(SWITCH, BUTTON), 8: _object(SWITCH, COMMAND, order=2)},
        # The command of an old actuator has no exact type.
        {1: _object(SWITCH, BUTTON, order=1), 9: _object("DPT-1", COMMAND)},
        {1: _object(SWITCH, BUTTON, channel=None), 9: _object(None, COMMAND, channel=None)},
        # The second one may be a lock.
        {1: _object(SWITCH, COMMAND, order=2), 9: _object(SWITCH, COMMAND), 8: _object(SWITCH, TELLS, order=3)},
        # The project and the application do not say it.
        {1: _object(SWITCH, None)},
        {1: _object(None, COMMAND)},
        {1: _object("DPT-1", COMMAND)},
        {1: _object("DPST-1-3", BUTTON)},
    ],
)  # fmt: skip
def test_what_is_not_clear_is_not_guessed(objects: dict[int, LinkedObject]) -> None:
    preview = _preview(objects, chosen={1: None})
    assert _roles(preview) == {1: None}
    assert _codes(preview)["unclear_role"]
    assert preview.links == ()
    assert _roles(_preview(objects, chosen={1: ON_OFF})) == {1: ON_OFF}


def test_objects_in_no_channel_are_not_put_together() -> None:
    objects = {
        1: _object(SWITCH, COMMAND, channel=None),
        2: _object(SWITCH, TELLS, channel=None, order=1),
    }
    assert _roles(_preview(objects)) == {1: None, 2: None}


def test_the_channel_of_a_dimmer_or_one_with_a_lock() -> None:
    dimmer = {
        1: _object(SWITCH, COMMAND),
        2: _object("DPST-3-7", COMMAND, order=1),
        3: _object(PERCENT, COMMAND, order=2),
    }
    assert _roles(_preview(dimmer, chosen={1: None})) == {1: ON_OFF}
    locked = {
        **_light(),
        3: _object(SWITCH, COMMAND, order=2),
        4: _object(SWITCH, TELLS, order=3),
    }
    assert _roles(_preview(locked, chosen={1: None, 2: None})) == {1: ON_OFF, 2: INFO}


def test_the_type_of_the_address_counts_when_the_object_has_none() -> None:
    button = _object("DPT-1", BUTTON, device=PUSH_BUTTON)
    linked = LinkedObject(
        button.device_id, "CH-1", (0,), "DPT-1", True, False, False, True,
        links=((7, SWITCH, True),),
    )  # fmt: skip
    assert _roles(_preview({1: button})) == {1: None}
    assert _roles(_preview({1: linked})) == {1: ON_OFF}


def _typed_links(obj: LinkedObject, dpt: str) -> LinkedObject:
    return replace(obj, links=tuple((ga, dpt, s) for ga, _dpt, s in obj.links))


@pytest.mark.parametrize(("own", "stored"), [(SWITCH, STATE), (STATE, SWITCH)])
def test_a_state_and_its_address_may_have_different_types(
    own: str, stored: str
) -> None:
    objects = _light(7)
    objects[2] = _typed_links(_object(own, TELLS, 8, order=1), stored)
    preview = _preview(objects, addresses={7: _known(7), 8: _known(8, stored)})
    assert _roles(preview) == {1: ON_OFF, 2: INFO}
    assert preview.addresses[1].group_address_id == 8
    assert preview.can_apply


def test_the_wrong_type_of_an_address_does_not_hide_the_role() -> None:
    objects = {1: _typed_links(_button(7), "DPST-1-2")}
    preview = _preview(objects, addresses={7: _known(7, "DPST-1-2")})
    assert _roles(preview) == {1: ON_OFF}
    codes = _codes(preview)
    assert codes["sends_elsewhere"] and not codes["other_type"]


def test_a_push_button_in_no_channel() -> None:
    button = _object(SWITCH, BUTTON, channel=None)
    assert _roles(_preview({1: button})) == {1: ON_OFF}


def test_the_status_of_a_push_button_that_also_transmits() -> None:
    """Many push buttons have such an object to know what to send next, and for their LEDs."""
    objects = {
        **_light(7, state=(8,)),
        3: _button(7),
        4: _object(SWITCH, TOGGLE, 8, device=PUSH_BUTTON, order=1),
    }
    assert _roles(_preview(objects)) == {1: ON_OFF, 2: INFO, 3: ON_OFF, 4: None}
    chosen = {1: None, 2: None, 3: None, 4: INFO}
    preview = _preview(objects, chosen=chosen)
    assert preview.points == ()
    assert {link.action for link in preview.links} == {"keep"}
    # It showed the command until now, and need not send on the new address.
    objects = {**_light(7), 3: _button(7)}
    objects[4] = _object(SWITCH, TOGGLE, 7, device=PUSH_BUTTON, order=1)
    preview = _preview(objects, chosen=chosen)
    assert preview.can_apply
    assert PlannedLink(4, INFO, "add", is_sending=False) in preview.links


def test_the_reason_names_a_missing_type() -> None:
    (found,) = _preview({1: _object(None, COMMAND)}).objects
    assert "it has no datapoint type" in found.reason
    (found,) = _preview({1: _object("DPST-1-8", COMMAND)}).objects
    assert "1.008" in found.reason and "1.001" in found.reason


def test_the_type_of_an_address_does_not_replace_the_size() -> None:
    known = {7: _known(7, PERCENT)}
    objects = {1: _typed_links(_object(None, COMMAND, 7), PERCENT)}
    preview = _preview(objects, chosen={1: ON_OFF}, addresses=known, sizes={1: "1 Bit"})
    assert _roles(preview) == {1: ON_OFF}
    assert _codes(preview)["other_type"] is False
    for dpt, size in ((None, "1 Byte"), ("DPT-5", "")):
        objects = {1: _typed_links(_object(dpt, BUTTON, 7), SWITCH)}
        assert _codes(_preview(objects, sizes={1: size}))["wrong_type"]


def test_an_object_without_a_direction_cannot_be_used() -> None:
    preview = _preview({1: _object(SWITCH, "CR")}, chosen={1: ON_OFF})
    assert _roles(preview) == {1: None}
    assert _codes(preview)["no_direction"]


def test_other_types_and_sizes_do_not_fit() -> None:
    objects = {
        **_light(),
        3: _object(PERCENT, BUTTON, device=PUSH_BUTTON),
        4: _object(None, BUTTON, device=PUSH_BUTTON, channel="CH-2"),
    }
    chosen = {1: None, 2: None, 3: ON_OFF, 4: ON_OFF}
    preview = _preview(objects, chosen=chosen, sizes={4: "1 Byte"})
    assert _roles(preview) == {1: ON_OFF, 2: INFO, 3: None, 4: None}
    (point,) = (p for p in preview.points if p.code == "wrong_type")
    assert point.blocking and point.com_object_ids == (3, 4)
    assert "5.001" in point.message and "1 Byte" in point.message
    # One bit without a type fits, when the caller says what it is for.
    preview = _preview(objects, chosen={4: ON_OFF}, sizes={4: "1 Bit"})
    assert _roles(preview) == {4: ON_OFF}


def test_different_types_of_one_size_are_told() -> None:
    objects = {
        1: _object(STATE, TELLS),
        2: _object(SWITCH, COMMAND, device=PUSH_BUTTON, order=1),
        3: _button(),
    }
    preview = _preview(objects)
    assert _roles(preview) == {1: INFO, 2: INFO, 3: ON_OFF}
    (point,) = (p for p in preview.points if p.code == "different_types")
    assert (point.blocking, point.com_object_ids) == (False, (2,))


# --- which group address -------------------------------------------------------------------


def test_the_addresses_the_objects_have_are_reused() -> None:
    preview = _preview({**_light(7, state=(8,)), 3: _button()})
    assert preview.addresses == (
        PlannedAddress(ON_OFF, "reused", 7, 7, "GA 7", SWITCH),
        PlannedAddress(INFO, "reused", 8, 8, "GA 8", SWITCH),
    )
    assert preview.links == (
        PlannedLink(1, ON_OFF, "keep", is_sending=True),
        PlannedLink(3, ON_OFF, "add", is_sending=True),
        PlannedLink(2, INFO, "keep", is_sending=True),
    )
    assert preview.can_apply


def test_a_reused_address_without_a_type_gets_one() -> None:
    preview = _preview(_light(7), addresses={7: _known(7, None)})
    assert preview.addresses[0] == PlannedAddress(
        ON_OFF, "reused", 7, 7, "GA 7", SWITCH, sets_datapoint_type=True
    )


def test_a_toggling_push_button_listens_to_the_state() -> None:
    """The address it sends on is that of the command, the other one is no second command."""
    preview = _preview(
        {**_light(state=(8,)), 3: _button(7, 8, flags=TOGGLE)},
        chosen={1: None, 2: None, 3: ON_OFF},
    )
    assert [(a.role, a.group_address_id) for a in preview.addresses] == [
        (ON_OFF, 7),
        (INFO, 8),
    ]
    assert PlannedLink(3, INFO, "keep", is_sending=False) in preview.links
    assert preview.points == ()


def test_the_address_all_objects_have_is_the_one() -> None:
    preview = _preview({**_light(6, 7), 3: _button(7)})
    assert preview.addresses[0].group_address_id == 7
    assert preview.links[0] == PlannedLink(1, ON_OFF, "keep", is_sending=False)
    (point,) = (p for p in preview.points if p.code == "linked_elsewhere")
    assert (point.blocking, point.com_object_ids, point.group_address_ids) == (
        False, (1,), (6,),
    )  # fmt: skip


def test_several_addresses_that_fit_leave_it_open() -> None:
    preview = _preview({**_light(6, 7), 3: _button()})
    assert preview.addresses[0] == PlannedAddress(
        ON_OFF, "open", None, None, "", SWITCH, candidates=(6, 7)
    )
    # The state has its address nevertheless.
    assert [link.role for link in preview.links] == [INFO]
    (point,) = (p for p in preview.points if p.blocking)
    assert (point.code, point.group_address_ids) == ("several_addresses", (6, 7))


def test_two_devices_with_an_address_each() -> None:
    preview = _preview({**_light(7), 3: _button(9)})
    assert (preview.addresses[0].origin, preview.addresses[0].candidates) == (
        "open",
        (7, 9),
    )
    assert _codes(preview)["several_addresses"]


def test_the_caller_chooses_among_addresses_that_fit() -> None:
    preview = _preview({**_light(6, 7), 3: _button()}, use=((ON_OFF, 7),))
    assert preview.addresses[0] == PlannedAddress(
        ON_OFF, "reused", 7, 7, "GA 7", SWITCH, candidates=(6, 7)
    )
    assert preview.can_apply
    # The push button that sends on the other one changes over: that is what was chosen.
    preview = _preview({**_light(7), 3: _button(9)}, use=((ON_OFF, 7),))
    assert preview.links[1] == PlannedLink(
        3, ON_OFF, "add", is_sending=True, replaces_sending_group_address_id=9
    )
    assert _codes(preview)["sends_elsewhere"] is False
    assert preview.can_apply
    # One that does not fit (any more) is no choice.
    preview = _preview({**_light(6, 7), 3: _button()}, use=((ON_OFF, 5),))
    assert preview.addresses[0].origin == "open"
    preview = _preview(_light(7), use=((INFO, 7),))
    assert preview.addresses[1].origin == "new"


def test_an_address_that_switches_the_lamp_is_not_that_of_its_state() -> None:
    """The LED of the push button goes out with all off."""
    objects = {
        **_light(7, 6),
        3: _button(7),
        4: _object(SWITCH, COMMAND, 7, 6, device=PUSH_BUTTON, order=1),
    }
    preview = _preview(objects)
    assert [(a.origin, a.group_address_id) for a in preview.addresses] == [
        ("reused", 7),
        ("new", None),
    ]
    # An address for the state that the LED has already is taken.
    objects[4] = _object(SWITCH, COMMAND, 7, 8, device=PUSH_BUTTON, order=1)
    assert _preview(objects).addresses[1].group_address_id == 8


def test_another_object_tells_the_state_there_already() -> None:
    """A second lamp for a push button whose LED shows the first one."""
    objects = {
        **_light(),
        3: _button(7),
        4: _object(SWITCH, COMMAND, 8, device=PUSH_BUTTON, order=1),
    }
    told = replace(_known(8), other_sender=True)
    preview = _preview(objects, addresses={7: _known(7), 8: told})
    (point,) = (p for p in preview.points if p.blocking)
    assert (point.code, point.group_address_ids) == ("several_states", (8,))
    # The object has its place there already, nothing is added.
    preview = _preview({**objects, **_light(state=(8,))}, addresses={7: _known(7), 8: told})  # fmt: skip
    assert preview.can_apply
    # Or none of the chosen ones tells it.
    preview = _preview(objects, chosen={3: None, 4: None}, addresses={7: _known(7), 8: told})  # fmt: skip
    assert preview.can_apply


def test_other_objects_on_the_address_of_the_state() -> None:
    """They may be LEDs, or another lamp that the state would switch."""
    objects = {
        **_light(),
        3: _button(7),
        4: _object(SWITCH, COMMAND, 8, device=PUSH_BUTTON, order=1),
    }
    shared = {7: _known(7), 8: replace(_known(8), others=True)}
    (point,) = _preview(objects, addresses=shared).points
    assert (point.code, point.blocking) == ("shared_state", False)
    assert (point.com_object_ids, point.group_address_ids) == ((2,), (8,))
    # Its place there is not new.
    assert _preview({**objects, **_light(state=(8,))}, addresses=shared).points == ()


def test_every_other_link_is_told() -> None:
    """Also with a group address that is central for another object."""
    objects = {
        **_light(9, state=(8,)),
        3: _object(STATE, COMMAND, 8, 9, device=PUSH_BUTTON),
    }
    preview = _preview(
        objects, addresses={8: _known(8), 9: _known(9, listeners=CENTRAL_MIN_CHANNELS)}
    )
    told = {p.code: p for p in preview.points}
    assert told["central_address"].com_object_ids == (1,)
    assert told["linked_elsewhere"].com_object_ids == (3,)


def test_an_address_with_a_main_type_only() -> None:
    preview = _preview({**_light(7), 3: _button()}, addresses={7: _known(7, "DPT-1")})
    assert preview.addresses[0].datapoint_type == "DPT-1"
    assert preview.points == ()


def test_a_push_button_that_sends_elsewhere() -> None:
    """It would no longer send on its address."""
    preview = _preview(
        {**_light(7), 3: _button(9)}, addresses={7: _known(7), 9: _known(9, PERCENT)}
    )
    assert preview.addresses[0].group_address_id == 7
    assert preview.links[1] == PlannedLink(
        3, ON_OFF, "add", is_sending=True, replaces_sending_group_address_id=9
    )
    codes = _codes(preview)
    assert codes["sends_elsewhere"] and not codes["other_type"]
    assert not preview.can_apply


def test_an_address_it_only_listens_to_becomes_the_sending_one() -> None:
    preview = _preview(
        {**_light(7), 3: _button(9, 7)},
        addresses={7: _known(7), 9: _known(9, central=True)},
    )
    assert preview.links[1] == PlannedLink(
        3, ON_OFF, "make_sending", is_sending=True, replaces_sending_group_address_id=9
    )
    assert _codes(preview)["sends_elsewhere"]


def test_a_central_address_is_not_that_of_the_light() -> None:
    for central in (
        _known(9, central=True),
        _known(9, listeners=CENTRAL_MIN_CHANNELS),
    ):
        preview = _preview(_light(9), addresses={9: central})
        assert preview.addresses[0].origin == "new"
        # The actuator goes on listening to it. It has a sending link already.
        assert preview.links[0] == PlannedLink(1, ON_OFF, "add", is_sending=False)
        (point,) = (p for p in preview.points if p.code == "central_address")
        assert (point.blocking, point.group_address_ids) == (False, (9,))
        assert "linked_elsewhere" not in _codes(preview)


def test_many_may_show_the_state() -> None:
    preview = _preview(
        _light(state=(8,)), addresses={8: _known(8, listeners=CENTRAL_MIN_CHANNELS)}
    )
    assert preview.addresses[1].group_address_id == 8


def test_an_address_in_a_function_already() -> None:
    preview = _preview(
        _light(7, state=(8,)), addresses={7: _known(7, function_id=5), 8: _known(8)}
    )
    (point,) = (p for p in preview.points if p.code == "in_function")
    assert point.blocking and point.group_address_ids == (7,)
    assert "5" in point.message


def test_one_address_for_command_and_state() -> None:
    preview = _preview(_light(7, state=(7,)))
    assert _codes(preview)["same_address"]


def test_an_led_on_the_address_of_the_command() -> None:
    """The light gets a state now, its push button showed the command until then."""
    objects = {
        **_light(7),
        3: _button(7),
        4: _object(SWITCH, COMMAND, 7, device=PUSH_BUTTON, order=1),
    }
    preview = _preview(objects)
    assert _roles(preview)[4] == INFO
    assert preview.can_apply
    assert [(a.origin, a.group_address_id) for a in preview.addresses] == [
        ("reused", 7),
        ("new", None),
    ]
    assert [link for link in preview.links if link.com_object_id == 4] == [
        PlannedLink(4, INFO, "add", is_sending=False),
        PlannedLink(4, ON_OFF, "keep", is_sending=True),
    ]
    # Without an object that tells it, a new address would be of no use.
    preview = _preview(objects, chosen={1: None, 3: None, 4: None})
    assert _codes(preview) == {"state_not_sent": True}


def test_no_free_address_left() -> None:
    preview = _preview(_light(), free=(100,))
    assert [a.address for a in preview.addresses] == [100, None]
    assert [link.role for link in preview.links] == [ON_OFF]
    assert _codes(preview)["no_free_address"]


def test_a_name_the_project_has_already() -> None:
    preview = _preview(_light(), taken_names={"Lamp": (4,), "Lamp State": ()})
    (point,) = (p for p in preview.points if p.code == "name_in_use")
    assert (point.blocking, point.group_address_ids) == (False, (4,))
    # Not of interest for one that is reused.
    preview = _preview(_light(7), taken_names={"Lamp": (4,)})
    assert "name_in_use" not in _codes(preview)


def test_two_objects_that_tell_the_state() -> None:
    objects = _light()
    objects[3] = _object(SWITCH, COMMAND, channel="CH-2", order=2)
    objects[4] = _object(SWITCH, TELLS, channel="CH-2", order=3)
    # Two channels switched together are fine, one of them tells the state.
    assert "several_states" not in _codes(_preview(objects, chosen={1: None, 2: None, 3: None}))  # fmt: skip
    preview = _preview(objects)
    assert _codes(preview)["several_states"]


def test_what_no_chosen_object_does_is_told() -> None:
    assert _codes(_preview({1: _button()})) == {
        "nothing_switched": False,
        "no_state": False,
    }
    codes = _codes(_preview({1: _object(STATE, COMMAND)}))
    assert codes == {"no_switching": True, "state_not_sent": True}
    codes = _codes(_preview({1: _object(STATE, COMMAND, 8)}))
    assert codes["state_not_sent"] is False


def test_what_cannot_be_previewed() -> None:
    with pytest.raises(ValueError, match="at least one"):
        _preview({})
    objects = _light()
    with pytest.raises(ValueError, match="DimmingValue"):
        _preview(objects, chosen={1: "DimmingValue"})

    def preview(function_type: str, name: str, *numbers: int) -> FunctionPreview:
        chosen = tuple(ChosenObject(number) for number in numbers)
        request = FunctionRequest(
            function_type, name, chosen, space_id=1, group_range_id=1
        )
        return preview_function(request, objects, {}, {1: {}})

    with pytest.raises(ValueError, match="more than once"):
        preview("FT-1", "Lamp", 1, 1)
    with pytest.raises(ValueError, match="name"):
        preview("FT-1", " ", 1)
    with pytest.raises(ValueError, match="FT-8"):
        preview("FT-8", "Heating", 1)


# --- in a project ----------------------------------------------------------------------------

_STYLE = GroupAddressStyle.THREE_LEVEL


class _Project:
    """A room, an actuator (objects 0 and 1) and a push button (2), nothing linked."""

    def __init__(self, path: Path, style: GroupAddressStyle = _STYLE) -> None:
        self.style = style
        self.svc = ProjectService()
        self.pid = self.svc.create(path / "p.xknx", "P-PV", group_address_style=style)
        building = self.svc.space_tree(self.pid, 0)[0].id
        self.room = self.svc.create_space(
            self.pid, 0, "Room", "Kitchen", parent_id=building
        )
        self.objects = [
            *self.device((SWITCH, COMMAND), (SWITCH, TELLS)),
            *self.device((SWITCH, BUTTON)),
        ]
        first = self.ga(
            {
                GroupAddressStyle.THREE_LEVEL: "1/2/0",
                GroupAddressStyle.TWO_LEVEL: "1/0",
                GroupAddressStyle.FREE: "1",
            }[style],
            "Other",
        )
        self.group = self.svc.group_address(self.pid, first)
        self.range_id = self._leaf()

    def _leaf(self) -> int:
        node = self.svc.group_ranges(self.pid, 0)[0]
        while node.children:
            node = node.children[0]
        return node.id

    def ga(self, address: str, name: str) -> int:
        return self.svc.create_group_address(
            self.pid, 0, parse_ga(address, self.style), name
        )

    def device(self, *objects: tuple[str | None, str | None]) -> list[int]:
        session = self.svc._state(self.pid).session
        segment = session.query(Segment).first()
        assert segment is not None
        device = Device(segment_id=segment.id, product_ref_id="test")
        session.add(device)
        for number, (dpt, flags) in enumerate(objects):
            known = [None if flags is None else flag in flags for flag in "CRWT"]
            device.com_objects.append(
                ComObject(
                    ref_id=f"M-1_A-1_O-{number}_R-1",
                    channel_id="CH-1" if flags is not None else None,
                    datapoint_type_override=dpt if flags is not None else None,
                    communication_flag=known[0],
                    read_flag=known[1],
                    write_flag=known[2],
                    transmit_flag=known[3],
                )
            )
        session.commit()
        return [row.id for row in device.com_objects]

    def preview(
        self,
        *numbers: int | ChosenObject,
        read_facts: Callable[[int], dict[int, GroupObjectFacts]] | None = None,
        read_channels: Callable[[int], dict[int, str]] | None = None,
        **changed: Any,
    ) -> FunctionPreview:
        chosen = tuple(
            n if isinstance(n, ChosenObject) else ChosenObject(n)
            for n in numbers or self.objects
        )
        request = FunctionRequest("FT-1", "Lamp", chosen, self.room, self.range_id)
        return self.svc.preview_function(
            self.pid,
            0,
            replace(request, **changed),
            read_facts=read_facts,
            read_channels=read_channels,
        )


@pytest.fixture
def project(tmp_path: Path) -> _Project:
    return _Project(tmp_path)


def _texts(preview: FunctionPreview) -> list[tuple[str, str, str]]:
    return [(a.origin, a.text, a.name) for a in preview.addresses]


def test_new_addresses_are_the_first_free_ones_of_the_group(project: _Project) -> None:
    project.ga("1/2/2", "Another")
    preview = project.preview()
    assert _texts(preview) == [
        ("new", "1/2/1", "Lamp"),
        ("new", "1/2/3", "Lamp Status"),
    ]
    assert preview.space_name == "Kitchen"
    assert (preview.request.space_id, preview.request.name) == (project.room, "Lamp")
    assert preview.can_apply
    assert _texts(project.preview(state_name="Lamp On?"))[1][2] == "Lamp On?"


def test_linked_addresses_of_the_project_are_reused(project: _Project) -> None:
    command, state, button = project.objects
    light = project.ga("1/0/1", "Kitchen Light")
    project.svc.link_com_object(
        project.pid, command, light, derive_datapoint_type=SWITCH
    )
    preview = project.preview()
    assert _texts(preview) == [
        ("reused", "1/0/1", "Kitchen Light"),
        ("new", "1/2/1", "Lamp Status"),
    ]
    assert [(link.com_object_id, link.action) for link in preview.links] == [
        (command, "keep"),
        (button, "add"),
        (state, "add"),
    ]


def test_the_preview_changes_nothing(project: _Project) -> None:
    before = project.svc.history(project.pid)
    tree = project.svc.group_ranges(project.pid, 0)
    project.preview()
    state = project.svc._state(project.pid)
    assert not state.session.new and not state.session.dirty
    assert project.svc.history(project.pid) == before
    assert project.svc.group_ranges(project.pid, 0) == tree


def test_an_address_marked_central_or_used_by_many(project: _Project) -> None:
    command = project.objects[0]
    off = project.ga("0/0/1", "All Off")
    project.svc.link_com_object(project.pid, command, off, derive_datapoint_type=SWITCH)
    assert project.preview().addresses[0].origin == "reused"
    others = [
        project.device((SWITCH, COMMAND))[0] for _ in range(CENTRAL_MIN_CHANNELS - 1)
    ]
    for other in others[1:]:
        project.svc.link_com_object(project.pid, other, off)
    # One that sends on it is not commanded by it.
    project.svc.link_com_object(project.pid, project.device((SWITCH, BUTTON))[0], off)
    assert project.preview().addresses[0].origin == "reused"
    project.svc.link_com_object(project.pid, others[0], off)
    assert "central_address" in _codes(project.preview())

    # Two of them make a light, but the address switches more.
    chosen = project.preview(*(ChosenObject(n, ON_OFF) for n in others[:2]))
    assert "central_address" in _codes(chosen)
    # Chosen together they are one light.
    assert project.preview(*others, project.objects[0]).addresses[0].origin == "reused"

    for other in others:
        (link,) = project.svc.com_object_links(project.pid, other)
        project.svc.unlink_com_object(project.pid, link.id)
    assert project.preview().addresses[0].origin == "reused"
    project.svc.set_group_address_central(project.pid, off, True)
    assert "central_address" in _codes(project.preview())


def test_push_buttons_showing_the_command_do_not_make_it_central(
    project: _Project,
) -> None:
    light = project.ga("1/0/1", "Lamp")
    project.svc.link_com_object(project.pid, project.objects[0], light)
    for _ in range(CENTRAL_MIN_CHANNELS):
        for number in project.device((SWITCH, BUTTON), (SWITCH, COMMAND)):
            project.svc.link_com_object(project.pid, number, light)
    preview = project.preview()
    assert preview.addresses[0].group_address_id == light
    assert "central_address" not in _codes(preview)


@pytest.mark.parametrize("dpt", [None, "DPT-1"])
def test_all_off_with_objects_of_no_exact_type(
    project: _Project, dpt: str | None
) -> None:
    off = project.ga("0/0/1", "All Off")
    channels = [project.device((dpt, COMMAND))[0] for _ in range(CENTRAL_MIN_CHANNELS)]
    for number in channels:
        project.svc.link_com_object(project.pid, number, off)
    preview = project.preview(ChosenObject(channels[0], ON_OFF))
    assert preview.addresses[0].origin == "new"
    assert "central_address" in _codes(preview)


def test_the_state_of_another_lamp_on_the_address(project: _Project) -> None:
    command, state, button = project.objects
    shown = project.ga("1/0/2", "State")
    output, led = project.device((SWITCH, BUTTON), (SWITCH, COMMAND))
    for number in (led, project.device((SWITCH, COMMAND), (SWITCH, TELLS))[1]):
        project.svc.link_com_object(project.pid, number, shown)
    assert _codes(project.preview(command, state, button)) == {}
    codes = _codes(project.preview(command, state, output, led))
    assert codes["several_states"]


def test_the_status_of_another_push_button_on_the_address(project: _Project) -> None:
    command, state, _button_id = project.objects
    shown = project.ga("1/0/2", "State")
    led = project.device((SWITCH, COMMAND))[0]
    for number in (led, project.device((SWITCH, TOGGLE))[0]):
        project.svc.link_com_object(project.pid, number, shown)
    preview = project.preview(command, state, ChosenObject(led, INFO))
    assert preview.addresses[1].group_address_id == shown
    assert preview.can_apply
    assert "shared_state" in _codes(preview)


def test_channels_come_from_the_tree_of_the_device(project: _Project) -> None:
    """An import stores the channel for some objects only, the tree lists all of them."""
    session = project.svc._state(project.pid).session
    command, state, _button_id = project.objects
    rows = [session.get_one(ComObject, number) for number in (command, state)]
    for row in rows:
        row.channel_id = None
    rows[0].device.group_object_tree = (
        '<GroupObjectTree><Nodes><Node Type="Channel" RefId="CH-1" '
        'GroupObjectInstances="O-0_R-1 O-1_R-1" /></Nodes></GroupObjectTree>'
    )
    session.commit()

    def never(_device_id: int) -> dict[int, str]:
        raise AssertionError("the channels are known")

    preview = project.preview(command, state, read_channels=never)
    assert _roles(preview) == {command: ON_OFF, state: INFO}


def test_a_group_of_another_installation(project: _Project) -> None:
    session = project.svc._state(project.pid).session
    other = Installation(index=1)
    session.add(other)
    session.flush()
    group = GroupRange(
        installation_id=other.id, range_start=1, range_end=0xFF, name="Other"
    )
    space = Space(installation_id=other.id, space_type="Room", name="Other")
    session.add_all([group, space])
    session.commit()
    with pytest.raises(KeyError, match="group range"):
        project.preview(group_range_id=group.id)
    with pytest.raises(KeyError, match="space"):
        project.preview(space_id=space.id)


def test_an_address_of_a_function_and_a_name_in_use(project: _Project) -> None:
    light = project.ga("1/0/1", "Lamp Status")
    project.svc.link_com_object(project.pid, project.objects[0], light)
    function_id = project.svc.create_function(project.pid, project.room, "FT-1", "Old")
    project.svc.add_function_group_address(project.pid, function_id, light)
    codes = _codes(project.preview())
    assert codes["in_function"]
    assert codes["name_in_use"] is False


def test_facts_and_channels_of_the_application(project: _Project) -> None:
    """The project stores neither for a device added in the editor."""
    command, state = project.device((SWITCH, None), (SWITCH, None))
    assert _codes(project.preview(command, state))["unclear_role"]
    asked: list[int] = []

    def facts(device_id: int) -> dict[int, GroupObjectFacts]:
        asked.append(device_id)
        return {
            command: GroupObjectFacts(SWITCH, True, False, True, False, "1 Bit"),
            state: GroupObjectFacts(SWITCH, True, True, False, True, "1 Bit"),
        }

    def channels(_device_id: int) -> dict[int, str]:
        return {command: "CH-1", state: "CH-1"}

    preview = project.preview(command, state, read_facts=facts, read_channels=channels)
    assert _roles(preview) == {command: ON_OFF, state: INFO}
    assert len(asked) == 1


def test_a_full_group(project: _Project) -> None:
    for number in range(1, 255):
        project.ga(f"1/2/{number}", "")
    preview = project.preview()
    assert _texts(preview) == [("new", "1/2/255", "Lamp"), ("new", "", "Lamp Status")]
    assert _codes(preview)["no_free_address"]


def test_address_zero_is_not_free(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    project.ga("0/0/1", "First")
    group = project.svc.group_ranges(project.pid, 0)[0].children[0]
    preview = project.preview(group_range_id=group.id)
    assert _texts(preview)[0][1] == "0/0/2"


def test_the_group_is_one_that_holds_addresses(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    main = project.svc.group_ranges(project.pid, 0)[0]
    with pytest.raises(ValueError, match="middle group"):
        project.preview(group_range_id=main.id)
    with pytest.raises(KeyError, match="group range"):
        project.preview(group_range_id=999)
    with pytest.raises(KeyError, match="space"):
        project.preview(space_id=999)
    with pytest.raises(KeyError, match="group object"):
        project.preview(999)


def test_the_main_group_of_a_two_level_project(tmp_path: Path) -> None:
    project = _Project(tmp_path, GroupAddressStyle.TWO_LEVEL)
    preview = project.preview()
    assert preview.addresses[0].address is not None
    assert preview.addresses[0].text == format_ga(
        preview.addresses[0].address, GroupAddressStyle.TWO_LEVEL
    )
    assert preview.addresses[0].text == "1/1"


# --- a group of its own for the state ---------------------------------------------------------


def _range(project: _Project, start: int, end: int, name: str) -> int:
    return project.svc.create_free_group_range(project.pid, 0, None, name, start, end)


def _group_of(project: _Project, address: str) -> int:
    """The group of a new group address ``address``."""
    row = project.svc.group_address(project.pid, project.ga(address, "Used"))
    assert row is not None
    session = project.svc._state(project.pid).session
    return session.get_one(GroupAddress, row.id).group_range_id


def _split(project: _Project, state_group: int, **changed: Any) -> FunctionPreview:
    return project.preview(group_range_ids=((INFO, state_group),), **changed)


def test_the_state_gets_the_same_number_in_its_own_group(project: _Project) -> None:
    states = _group_of(project, "1/3/2")
    project.ga("1/2/1", "Used")
    preview = _split(project, states)
    # 1/2/2 and 1/3/0 are free, but not the same number in both groups.
    assert _texts(preview) == [
        ("new", "1/2/3", "Lamp"),
        ("new", "1/3/3", "Lamp Status"),
    ]
    assert preview.can_apply
    assert preview.request.group_range_of(ON_OFF) == project.range_id
    assert preview.request.group_range_of(INFO) == states


def test_the_same_group_for_the_state_changes_nothing(project: _Project) -> None:
    project.ga("1/2/2", "Used")
    assert _texts(_split(project, project.range_id)) == _texts(project.preview())


def test_a_single_new_address_is_the_first_free_one_of_its_group(
    project: _Project,
) -> None:
    states = _group_of(project, "1/3/0")
    # The first free one in the group of the command is 1/2/2.
    project.ga("1/2/1", "Used")
    light = project.ga("1/0/1", "Kitchen Light")
    project.svc.link_com_object(
        project.pid, project.objects[0], light, derive_datapoint_type=SWITCH
    )
    assert [text for _o, text, _n in _texts(_split(project, states))] == [
        "1/0/1",
        "1/3/1",
    ]


def test_without_a_common_number_each_gets_its_first_free_one(
    project: _Project,
) -> None:
    states = _group_of(project, "1/3/0")
    for number in range(1, 256):
        if number != 7:
            project.ga(f"1/2/{number}", "")
    project.ga("1/3/7", "Used")
    assert [text for _o, text, _n in _texts(_split(project, states))] == [
        "1/2/7",
        "1/3/1",
    ]


def test_the_full_group_is_named(project: _Project) -> None:
    states = _group_of(project, "1/3/0")
    for number in range(1, 256):
        project.ga(f"1/3/{number}", "")
    preview = _split(project, states)
    assert [text for _o, text, _n in _texts(preview)] == ["1/2/1", ""]
    (point,) = [p for p in preview.points if p.code == "no_free_address"]
    assert point.blocking
    assert point.group_range_ids == (states,)
    assert INFO in point.message

    swapped = project.preview(
        group_range_id=states, group_range_ids=((INFO, project.range_id),)
    )
    assert [text for _o, text, _n in _texts(swapped)] == ["", "1/2/1"]
    (point,) = [p for p in swapped.points if p.code == "no_free_address"]
    assert point.group_range_ids == (states,)
    assert ON_OFF in point.message


def test_the_reserved_first_address_is_no_common_number(project: _Project) -> None:
    """0/0/0 is no group address, so that 0/0 has no number 0 to share."""
    first = _group_of(project, "0/0/5")
    states = _group_of(project, "1/3/5")
    preview = _split(project, states, group_range_id=first)
    assert [text for _o, text, _n in _texts(preview)] == ["0/0/1", "1/3/1"]


def test_the_group_for_the_state_is_one_that_holds_addresses(
    project: _Project,
) -> None:
    main = project.svc.group_ranges(project.pid, 0)[0]
    with pytest.raises(ValueError, match="middle group"):
        _split(project, main.id)
    with pytest.raises(KeyError, match="group range"):
        _split(project, 999)


def test_main_groups_of_a_two_level_project(tmp_path: Path) -> None:
    project = _Project(tmp_path, GroupAddressStyle.TWO_LEVEL)
    states = _group_of(project, "2/300")
    for number in range(1, 301):
        project.ga(f"1/{number}", "")
    assert [text for _o, text, _n in _texts(_split(project, states))] == [
        "1/301",
        "2/301",
    ]


def test_group_ranges_of_a_free_project(tmp_path: Path) -> None:
    """The number is the place in the range; ranges may lie in one another."""
    project = _Project(tmp_path, GroupAddressStyle.FREE)
    svc, pid = project.svc, project.pid
    for node in svc.group_ranges(pid, 0):
        svc.remove_group_range(pid, node.id)
    lights = _range(project, 5000, 5099, "Lights")
    states = _range(project, 6000, 6049, "States")
    svc.create_group_address_in(pid, states, 6000, "Used")

    def texts(state_group: int) -> list[str]:
        preview = _split(project, state_group, group_range_id=lights)
        return [text for _o, text, _n in _texts(preview)]

    assert texts(states) == ["5001", "6001"]
    # No number of the inner range is another address in the outer one, nor given twice.
    same_start = svc.create_free_group_range(pid, 0, lights, "Inner", 5000, 5009)
    assert texts(same_start) == ["5000", "5001"]
    later = svc.create_free_group_range(pid, 0, lights, "Later", 5020, 5029)
    assert texts(later) == ["5000", "5020"]
