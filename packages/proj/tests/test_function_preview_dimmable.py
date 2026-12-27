"""The preview of a dimmable light from chosen group objects: what each object is for, the group
addresses of its up to five roles, and what stands in the way. What it has in common with a
switchable light is in ``test_function_preview.py``."""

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
    STATE,
    SWITCH,
    TELLS,
    TOGGLE,
    _codes,
    _known,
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
    fits_function,
    preview_function,
)
from xknxeditor.proj.core.text_limits import MAX_NAME

# pyright: reportPrivateUsage=false

DIM = "DPST-3-7"
DIMMING, VALUE, INFO_VALUE = "DimmingControl", "DimmingValue", "InfoDimmingValue"


def _preview(
    objects: Mapping[int, LinkedObject],
    *,
    chosen: Mapping[int, str | None] | None = None,
    addresses: Mapping[int, KnownAddress] | None = None,
    free: Mapping[int, Mapping[int, int]] | None = None,
    sizes: Mapping[int, str] | None = None,
    use: tuple[tuple[str, int], ...] = (),
    groups: tuple[tuple[str, int], ...] = (),
    names: tuple[tuple[str, str], ...] = (),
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
            "FT-6",
            "Lamp",
            tuple(ChosenObject(number, role) for number, role in wanted.items()),
            space_id=1,
            group_range_id=1,
            names=names,
            addresses=use,
            group_range_ids=groups,
        ),
        objects,
        addresses if addresses is not None else linked,
        free or {1: {number: number for number in range(100, 110)}},
        sizes=sizes or {},
    )


def _dimmer(*gas: int) -> dict[int, LinkedObject]:
    """An actuator's channel: switching, dimming, brightness and both states, linked with
    ``gas``, if any, in this order."""
    parts = [
        (SWITCH, COMMAND),
        (DIM, COMMAND),
        (PERCENT, COMMAND),
        (SWITCH, TELLS),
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


# --- what each object is for ---------------------------------------------------------------


def test_a_dimmer_and_a_push_button_get_new_addresses() -> None:
    preview = _preview({**_dimmer(), **_button((SWITCH, BUTTON), (DIM, BUTTON))})
    assert preview.addresses == (
        PlannedAddress(ON_OFF, "new", None, 100, "Lamp", SWITCH),
        PlannedAddress(DIMMING, "new", None, 101, "Lamp Dimming", DIM),
        PlannedAddress(VALUE, "new", None, 102, "Lamp Brightness", PERCENT),
        PlannedAddress(INFO, "new", None, 103, "Lamp Status", SWITCH),
        PlannedAddress(INFO_VALUE, "new", None, 104, "Lamp Brightness Status", PERCENT),
    )
    assert _roles(preview) == {
        1: ON_OFF,
        2: DIMMING,
        3: VALUE,
        4: INFO,
        5: INFO_VALUE,
        11: ON_OFF,
        12: DIMMING,
    }
    assert {o.com_object_id: o.why for o in preview.objects} == {
        1: "actuator_command",
        2: "actuator_command",
        3: "actuator_command",
        4: "actuator_state",
        5: "actuator_state",
        11: "sends_command",
        12: "sends_command",
    }
    assert preview.can_apply
    # Only that nothing sends a brightness is told.
    (point,) = preview.points
    assert (point.code, point.roles) == ("no_command_sent", (VALUE,))


@pytest.mark.parametrize("number", [1, 2, 3, 4, 5])
def test_an_object_has_the_same_role_alone(number: int) -> None:
    """Which other objects are chosen yet does not change what one is for."""
    alone = _preview(_dimmer(), chosen={number: None})
    assert _roles(alone)[number] == _roles(_preview(_dimmer()))[number]


def test_the_reason_names_the_type() -> None:
    reasons = [o.reason for o in _preview(_dimmer()).objects]
    for text, reason in zip(
        ("1.001", "3.007", "5.001", "1.001", "5.001"), reasons, strict=True
    ):
        assert text in reason
    assert "actuator" in reasons[2] and "actuator" in reasons[4]


def test_an_actuator_that_is_not_dimmed_step_by_step() -> None:
    objects = {i: o for i, o in _dimmer().items() if i != 2}
    assert _roles(_preview(objects)) == {1: ON_OFF, 3: VALUE, 4: INFO, 5: INFO_VALUE}


def test_a_push_button_that_can_be_read() -> None:
    """What sends a dimming command is no actuator, so its other objects are clear too."""
    button = _button(
        (SWITCH, TELLS), (DIM, TELLS), (SWITCH, COMMAND), (PERCENT, COMMAND)
    )
    assert _roles(_preview(button)) == {
        11: ON_OFF,
        12: DIMMING,
        13: INFO,
        14: INFO_VALUE,
    }
    # A second one that is switched may be a lock.
    button = _button((SWITCH, TELLS), (DIM, TELLS), (SWITCH, COMMAND), (SWITCH, COMMAND))  # fmt: skip
    assert _roles(_preview(button)) == {11: ON_OFF, 12: DIMMING, 13: None, 14: None}
    # Without one for dimming it could tell a state.
    assert _roles(_preview(_button((SWITCH, TELLS)))) == {11: None}
    assert _roles(_preview(_button((PERCENT, TELLS)))) == {11: None}


def test_a_push_button_that_sends_a_brightness() -> None:
    assert _roles(_preview(_button((PERCENT, BUTTON)))) == {11: VALUE}
    assert _roles(_preview(_button((PERCENT, BUTTON), channel=None))) == {11: VALUE}
    shown = _button((SWITCH, BUTTON), (PERCENT, COMMAND))
    assert _roles(_preview(shown)) == {11: ON_OFF, 12: INFO_VALUE}


@pytest.mark.parametrize("flags", [COMMAND, BUTTON, TELLS, TOGGLE])
@pytest.mark.parametrize("channel", ["CH-1", None])
def test_four_bits_are_only_for_dimming(flags: str, channel: str | None) -> None:
    preview = _preview({1: _object(DIM, flags, channel=channel)})
    assert _roles(preview) == {1: DIMMING}
    # Old products do not name the type.
    preview = _preview({1: _object(None, flags, channel=channel)}, sizes={1: "4 Bit"})
    assert _roles(preview) == {1: DIMMING}
    assert "four bits" in preview.objects[0].reason


BLIND, STEP = "DPST-1-8", "DPST-1-7"


@pytest.mark.parametrize(
    ("objects", "number"),
    [
        pytest.param([(SWITCH, COMMAND), (SWITCH, BUTTON), (DIM, BUTTON)], 0, id="lock of a push button"),
        pytest.param([(SWITCH, BUTTON), (PERCENT, BUTTON), (SWITCH, COMMAND), (DIM, COMMAND)], 2, id="switching input of a detector"),
        pytest.param([(SWITCH, BUTTON), (PERCENT, BUTTON), (SWITCH, COMMAND), (DIM, COMMAND)], 3, id="dimming input of a detector"),
        pytest.param([(SWITCH, BUTTON), (DIM, COMMAND), (PERCENT, COMMAND)], 2, id="brightness input of a detector"),
        pytest.param([(SWITCH, COMMAND), (DIM, COMMAND), (SWITCH, BUTTON)], 2, id="output of a detector"),
        pytest.param([(DIM, COMMAND), (DIM, BUTTON)], 1, id="output of a dimming logic"),
        pytest.param([(SWITCH, COMMAND), (None, COMMAND), (DIM, COMMAND)], 2, id="second dimming after one without a type"),
        pytest.param([(SWITCH, COMMAND), (DIM, COMMAND), (None, COMMAND), (PERCENT, COMMAND)], 3, id="second byte after one without a type"),
        pytest.param([(SWITCH, COMMAND), ("DPST-5-3", COMMAND), (PERCENT, COMMAND)], 2, id="saturation after a hue"),
        pytest.param([(BLIND, BUTTON), (STEP, BUTTON), (PERCENT, BUTTON)], 2, id="height sent to a blind"),
        pytest.param([(SWITCH, BUTTON), (DIM, BUTTON), (DIM, BUTTON), (PERCENT, BUTTON)], 3, id="colour temperature after its dimming"),
        pytest.param([("DPT-1", COMMAND), (DIM, COMMAND), (SWITCH, COMMAND)], 2, id="night light after a switch without an exact type"),
        pytest.param([(SWITCH, COMMAND), (DIM, COMMAND), ("DPT-1", TELLS), (SWITCH, TELLS)], 3, id="fault after a state without an exact type"),
        pytest.param([(BLIND, COMMAND), (None, COMMAND)], 1, id="four bits of a blind"),
        pytest.param([(BLIND, COMMAND), ("DPT-3", COMMAND)], 1, id="four bits of a blind with a main type"),
    ],
)  # fmt: skip
def test_what_looks_like_a_part_of_a_light(
    objects: list[tuple[str | None, str]], number: int
) -> None:
    channel = {
        i: _object(dpt, flags, order=i) for i, (dpt, flags) in enumerate(objects)
    }
    preview = _preview(channel, chosen={number: None}, sizes={1: "4 Bit", 2: "1 Byte"})
    assert _roles(preview) == {number: None}
    assert _codes(preview)["unclear_role"]


def test_a_push_button_that_toggles_and_listens() -> None:
    button = _button((SWITCH, TOGGLE), (DIM, TOGGLE))
    assert _roles(_preview(button)) == {11: ON_OFF, 12: DIMMING}
    # Another one of one bit may be what is switched, or not have to do with it.
    for other in (SWITCH, STATE, "DPT-1"):
        button = _button((SWITCH, TOGGLE), (DIM, TOGGLE), (other, TOGGLE))
        assert _roles(_preview(button))[11] is None
    button = _button((SWITCH, TOGGLE), (DIM, TOGGLE), ("DPST-1-3", TOGGLE))
    assert _roles(_preview(button))[11] == ON_OFF


def test_dimming_beside_a_blind() -> None:
    """A push button with several gangs may have one channel; the exact type is clear."""
    button = _button((BLIND, BUTTON), (STEP, BUTTON), (DIM, BUTTON))
    assert _roles(_preview(button))[13] == DIMMING


def test_an_actuator_that_also_sends_its_dimming() -> None:
    """A dimmer whose dimming object has the transmit flag too is no push button."""
    objects = _dimmer()
    objects[2] = _object(DIM, TOGGLE, order=1)
    # It is not clear what it is then, so commands and states are asked for, not mixed up.
    assert _roles(_preview(objects)) == {1: None, 2: DIMMING, 3: None, 4: None, 5: None}


@pytest.mark.parametrize("flags", [BUTTON, COMMAND])
def test_two_of_a_kind_in_no_channel(flags: str) -> None:
    """The second one may be for the colour temperature, or for another lamp."""
    panel = {
        i: _object(dpt, flags, channel=None, order=i)
        for i, dpt in enumerate((DIM, PERCENT, DIM, PERCENT))
    }
    assert set(_roles(_preview(panel)).values()) == {None}


@pytest.mark.parametrize(
    ("size", "address_type"),
    [("1 Byte", DIM), ("4 Bit", PERCENT), ("2 Bytes", PERCENT), ("1 Bit", DIM)],
)
def test_the_type_of_an_address_that_carries_something_else(
    size: str, address_type: str
) -> None:
    obj = replace(_object(None, BUTTON, 7), links=((7, address_type, True),))
    preview = _preview({1: obj}, addresses={7: _known(7, address_type)}, sizes={1: size})  # fmt: skip
    assert _roles(preview)[1] == (DIMMING if size == "4 Bit" else None)
    assert not preview.can_apply
    fitting = {DIM: "4 Bit", PERCENT: "1 Byte"}[address_type]
    preview = _preview({1: obj}, addresses={7: _known(7, address_type)}, sizes={1: fitting})  # fmt: skip
    assert preview.addresses[0].group_address_id == 7


@pytest.mark.parametrize(
    "objects",
    [
        # A brightness, in no channel or alone in one: the command or the state.
        {1: _object(PERCENT, COMMAND, channel=None)},
        {1: _object(PERCENT, TELLS, channel=None)},
        {1: _object(PERCENT, COMMAND)},
        {1: _object(PERCENT, TOGGLE)},
        # The second dimming object, brightness or state is for a colour (temperature).
        {1: _object(DIM, COMMAND, order=9), **{i + 20: o for i, o in _dimmer().items()}},
        {1: _object(PERCENT, COMMAND, order=9), **{i + 20: o for i, o in _dimmer().items()}},
        {1: _object(PERCENT, TELLS, order=9), **{i + 20: o for i, o in _dimmer().items()}},
        {1: _object(DIM, BUTTON, order=1), 9: _object(DIM, BUTTON)},
        {1: _object(PERCENT, BUTTON, order=1), 9: _object(PERCENT, BUTTON)},
        # The state of an actuator without the read flag.
        {1: _object(PERCENT, BUTTON, order=1), 9: _object(SWITCH, COMMAND)},
        # Another meaning of the value, or none known.
        {1: _object("DPST-5-4", COMMAND)},
        {1: _object("DPT-5", BUTTON)},
        {1: _object("DPST-3-8", BUTTON)},
        {1: _object(DIM, None)},
        # Two lamps on one channel.
        {1: _object(PERCENT, COMMAND, order=1), 9: _object(DIM, COMMAND, order=2), 8: _object(DIM, COMMAND, order=2)},
    ],
)  # fmt: skip
def test_what_is_not_clear_is_not_guessed(objects: dict[int, LinkedObject]) -> None:
    preview = _preview(objects, chosen={1: None})
    assert _roles(preview) == {1: None}
    assert _codes(preview)["unclear_role"]
    assert preview.links == ()
    role = (
        DIMMING if (objects[1].datapoint_type or "").startswith("DPST-3") else INFO_VALUE
    )  # fmt: skip
    assert _roles(_preview(objects, chosen={1: role})) == {1: role}


def test_a_blind_channel_gives_no_role() -> None:
    blind = {
        1: _object("DPST-1-8", COMMAND),
        2: _object(PERCENT, COMMAND, order=1),
        3: _object(PERCENT, TELLS, order=2),
    }
    assert _roles(_preview(blind)) == {1: None, 2: None, 3: None}


def test_other_types_do_not_fit() -> None:
    objects = {1: _object("DPST-17-1", COMMAND), 2: _object(None, COMMAND, order=1)}
    preview = _preview(objects, sizes={2: "2 Bytes"})
    assert {o.com_object_id: o.why for o in preview.objects} == {
        1: "wrong_type",
        2: "wrong_type",
    }
    assert _codes(preview)["wrong_type"]


def test_the_role_the_caller_says_has_to_fit() -> None:
    preview = _preview(_dimmer(), chosen={1: VALUE, 2: ON_OFF, 3: INFO_VALUE})
    assert _roles(preview) == {1: None, 2: None, 3: INFO_VALUE}
    assert [o.why for o in preview.objects] == ["wrong_type", "wrong_type", "caller"]
    assert "5.001" in preview.objects[0].reason
    (point,) = (p for p in preview.points if p.code == "wrong_type")
    assert point.blocking and point.com_object_ids == (1, 2)


@pytest.mark.parametrize(
    ("dpt", "size", "switched", "dimmed"),
    [
        (SWITCH, "1 Bit", True, True),
        (None, "1 Bit", True, True),
        (DIM, "4 Bit", False, True),
        (PERCENT, "1 Byte", False, True),
        (None, "1 Byte", False, True),
        ("DPST-17-1", "1 Byte", False, False),
        ("DPST-9-1", "2 Bytes", False, False),
        (None, "2 Bytes", False, False),
        # Nothing is known about it.
        (None, "", True, True),
    ],
)
def test_which_objects_can_be_chosen(
    dpt: str | None, size: str, switched: bool, dimmed: bool
) -> None:
    assert fits_function("FT-1", dpt, size) is switched
    assert fits_function("FT-6", dpt, size) is dimmed


# --- its group addresses -------------------------------------------------------------------


def test_the_addresses_the_objects_have_are_reused() -> None:
    preview = _preview(_dimmer(1, 2, 3, 4, 5))
    assert [(a.role, a.origin, a.group_address_id) for a in preview.addresses] == [
        (ON_OFF, "reused", 1),
        (DIMMING, "reused", 2),
        (VALUE, "reused", 3),
        (INFO, "reused", 4),
        (INFO_VALUE, "reused", 5),
    ]
    assert {link.action for link in preview.links} == {"keep"}
    assert preview.can_apply


def test_an_address_of_another_type_is_not_reused() -> None:
    known = {i: _known(i, dpt) for i, dpt in ((1, SWITCH), (2, "DPST-3-8"), (3, None))}
    objects = {i: o for i, o in _dimmer(1, 2, 3).items() if i <= 3}
    preview = _preview(objects, addresses=known)
    assert [a.origin for a in preview.addresses] == ["reused", "new", "reused"]
    assert preview.addresses[2].sets_datapoint_type
    assert preview.addresses[2].datapoint_type == PERCENT
    assert not _codes(preview)["other_type"]


@pytest.mark.parametrize(("role", "number"), [(DIMMING, 2), (VALUE, 3)])
def test_the_central_address_of_a_command(role: str, number: int) -> None:
    ga = number
    known = {
        i: _known(i, dpt, listeners=CENTRAL_MIN_CHANNELS if i == ga else 1)
        for i, dpt in enumerate((SWITCH, DIM, PERCENT, SWITCH, PERCENT), start=1)
    }
    preview = _preview(_dimmer(1, 2, 3, 4, 5), addresses=known)
    planned = {a.role: a.origin for a in preview.addresses}
    assert planned.pop(role) == "new"
    assert set(planned.values()) == {"reused"}
    assert not _codes(preview)["central_address"]


def test_the_brightness_is_not_that_of_its_state() -> None:
    """What shows the brightness listens to the command too."""
    objects = _dimmer(1, 2, 3, 4, 5)
    objects[11] = _object(PERCENT, COMMAND, 5, 3, device=PUSH_BUTTON)
    preview = _preview(objects, chosen={**dict.fromkeys(objects), 11: INFO_VALUE})
    assert preview.addresses[4].group_address_id == 5
    assert preview.can_apply


def test_one_address_for_the_brightness_and_its_state() -> None:
    preview = _preview(_dimmer(1, 2, 3, 4, 3))
    assert _codes(preview)["same_address"]


def test_several_addresses_name_the_role() -> None:
    objects = _dimmer(1, 2, 3, 4, 5)
    objects[11] = _object(DIM, BUTTON, 9, device=PUSH_BUTTON)
    preview = _preview(objects)
    (point,) = (p for p in preview.points if p.code == "several_addresses")
    assert (point.roles, point.group_address_ids) == ((DIMMING,), (2, 9))
    chosen = _preview(objects, use=((DIMMING, 2),))
    assert chosen.can_apply
    assert chosen.addresses[1].group_address_id == 2


def test_the_names_and_the_groups_of_each_role() -> None:
    groups = {
        ON_OFF: 1,
        DIMMING: 2,
        VALUE: 3,
        INFO: 4,
        INFO_VALUE: 5,
    }
    free = {
        group: {n: group * 1000 + n for n in range(10) if n != group}
        for group in groups.values()
    }
    preview = _preview(
        _dimmer(),
        free=free,
        groups=tuple(groups.items())[1:],
        names=((DIMMING, " Up "), (INFO_VALUE, " ")),
    )
    # The first number that is free in all five groups.
    assert [a.address for a in preview.addresses] == [1000, 2000, 3000, 4000, 5000]
    assert [a.name for a in preview.addresses] == [
        "Lamp",
        "Up",
        "Lamp Brightness",
        "Lamp Status",
        "Lamp Brightness Status",
    ]


def test_a_long_name_leaves_no_room_for_more() -> None:
    request = FunctionRequest("FT-6", "x" * MAX_NAME, (), 1, 1)
    assert {len(name) for name in request.new_names} == {MAX_NAME}


def test_too_few_free_addresses() -> None:
    preview = _preview(_dimmer(), free={1: {1: 1, 2: 2, 3: 3}})
    full = [p for p in preview.points if p.code == "no_free_address"]
    assert [p.roles for p in full] == [(INFO,), (INFO_VALUE,)]
    assert not preview.can_apply


# --- what the objects do together ----------------------------------------------------------


def test_a_light_that_is_only_switched_is_not_dimmable() -> None:
    preview = _preview({i: o for i, o in _dimmer().items() if i in (1, 4)})
    assert _codes(preview)["no_dimming"]


def test_switching_is_optional() -> None:
    preview = _preview({i: o for i, o in _dimmer().items() if i in (2, 3, 5)})
    assert _codes(preview) == {"no_switching": False, "no_command_sent": False}
    assert preview.can_apply


def test_what_is_missing_is_told_for_each_role() -> None:
    preview = _preview(_button((SWITCH, BUTTON), (DIM, BUTTON)))
    points = {p.code: (p.blocking, p.roles) for p in preview.points}
    assert points == {
        "not_received": (False, (ON_OFF, DIMMING)),
        "no_state": (False, (INFO, INFO_VALUE)),
    }
    shown = _preview(_button((SWITCH, BUTTON), (DIM, BUTTON), (PERCENT, COMMAND)))
    points = {p.code: (p.blocking, p.roles) for p in shown.points}
    # Nothing would ever send on the new address.
    assert points["state_not_sent"] == (True, (INFO_VALUE,))
    assert points["no_state"] == (False, (INFO,))


def test_two_objects_that_tell_the_brightness() -> None:
    objects = {**_dimmer(), 6: _object(PERCENT, TELLS, order=6)}
    preview = _preview(objects, chosen={**dict.fromkeys(objects), 6: INFO_VALUE})
    (point,) = (p for p in preview.points if p.code == "several_states")
    assert (point.com_object_ids, point.roles) == ((5, 6), (INFO_VALUE,))


# --- in a project --------------------------------------------------------------------------


def test_all_lights_dimmed_together(tmp_path: Path) -> None:
    """An address that sets the brightness of many is a central one, as one that switches many."""
    project = _Project(tmp_path)
    shared = project.ga("1/0/1", "All")
    dimmers = [
        project.device((SWITCH, COMMAND), (DIM, COMMAND), (PERCENT, COMMAND), (PERCENT, TELLS))
        for _ in range(CENTRAL_MIN_CHANNELS)
    ]  # fmt: skip
    for dimmer in dimmers[1:]:
        project.svc.link_com_object(
            project.pid, dimmer[2], shared, derive_datapoint_type=PERCENT
        )
    first = dimmers[0]
    project.svc.link_com_object(project.pid, first[2], shared)
    preview = project.preview(*first, function_type="FT-6")
    assert not _codes(preview)["central_address"]
    assert [(a.role, a.text, a.name) for a in preview.addresses] == [
        (ON_OFF, "1/2/1", "Lamp"),
        (DIMMING, "1/2/2", "Lamp Dimming"),
        (VALUE, "1/2/3", "Lamp Brightness"),
        (INFO_VALUE, "1/2/4", "Lamp Brightness Status"),
    ]


def test_a_few_lights_dimmed_together(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    shared = project.ga("1/0/1", "Both")
    dimmers = [
        project.device((SWITCH, COMMAND), (PERCENT, COMMAND), (SWITCH, TELLS))
        for _ in range(CENTRAL_MIN_CHANNELS - 1)
    ]
    for dimmer in dimmers:
        project.svc.link_com_object(
            project.pid, dimmer[1], shared, derive_datapoint_type=PERCENT
        )
    preview = project.preview(*dimmers[0], function_type="FT-6")
    assert preview.addresses[1].text == "1/0/1"


def test_a_name_the_project_has_already(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    taken = project.ga("1/2/5", "Lamp Dimming")
    dimmer = project.device((SWITCH, COMMAND), (DIM, COMMAND), (STATE, TELLS))
    preview = project.preview(*dimmer, function_type="FT-6")
    (point,) = (p for p in preview.points if p.code == "name_in_use")
    assert point.group_address_ids == (taken,)
