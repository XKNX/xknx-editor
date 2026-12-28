"""What a building function made from chosen group objects would be: its group addresses, new or
reused, the links and what stands in the way. Only looks, and works on plain data.

Each object gets the role of a function point (see :mod:`.function_roles`) from its flags, its
datapoint type and its channel, by the rules of :mod:`.function_detect`. Where they fit more than
one role, the object gets none and the caller has to say it. The group address of a role is the
one its objects are linked with already, else a new one.

The switchable light (``FT-1``), the dimmable one (``FT-6``), the socket (``FT-10``) and the blind
(``FT-7``, without its alarms) so far. Another type needs its roles in ``_COMMANDS``, ``_NEEDED``,
``_KINDS``, ``_STATES``, ``_ADDRESS_TYPES`` and ``_NEW_NAMES``, and the rules for them in a function of its own
that ``_role`` calls.

The function type of a blind has no role for the position to move to. The objects for it get a
group address and their links as well, which is not in the function then (``NOT_IN_FUNCTION``).

Not checked: KNX Secure, and whether a device is being programmed.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from xknxeditor.proj.core.function_detect import (
    CENTRAL_MIN_CHANNELS,
    FT_BLIND,
    FT_DIM,
    FT_SOCKET,
    FT_SWITCH,
    LinkedObject,
    actuator_roles,
    first_command,
    is_commanded,
    is_dimming,
    is_move,
    is_step,
    is_switch,
    is_switch_state,
    is_value,
    main_roles,
    of_blind,
    of_blind_push_button,
    of_push_button,
    parse_dpt,
    push_button_use,
    sends_switch,
    sends_value,
    shows_state,
    shows_value,
)
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS
from xknxeditor.proj.core.text_limits import MAX_NAME

_COMMAND = "SwitchOnOff"
_DIMMING = "DimmingControl"
_VALUE = "DimmingValue"
_STATE = "InfoOnOff"
_VALUE_STATE = "InfoDimmingValue"
_MOVE = "MoveUpDown"
_STEP = "StopStepUpDown"
_HEIGHT_STATE = "CurrentAbsolutePositionBlindsPercentage"
_SLAT_STATE = "CurrentAbsolutePositionSlatPercentage"
# No roles of KNX: those of the group addresses that set a position.
_HEIGHT = "TargetPositionBlindsPercentage"
_SLAT = "TargetPositionSlatPercentage"
NOT_IN_FUNCTION = (_HEIGHT, _SLAT)
# The function types that are only switched.
_SWITCHED = (FT_SWITCH, FT_SOCKET)
# The function types that can be previewed (PREVIEWED_TYPES), with the roles of their commands.
_COMMANDS = {
    FT_SWITCH: (_COMMAND,),
    FT_DIM: (_COMMAND, _DIMMING, _VALUE),
    FT_BLIND: (_MOVE, _STEP, _HEIGHT, _SLAT),
    FT_SOCKET: (_COMMAND,),
}
PREVIEWED_TYPES = tuple(_COMMANDS)
# What a function is called in the messages.
_KINDS = {
    FT_SWITCH: "switchable light",
    FT_DIM: "dimmable light",
    FT_BLIND: "blind",
    FT_SOCKET: "socket",
}
# For each function type the commands of which one has to be there, or that is told only: the
# roles, the code and the message of the point, and whether it is blocking.
_ONLY_SWITCHED = (
    ((_COMMAND,), "no_switching", "None of the objects is for the command", True),
)
_NEEDED = {
    FT_SWITCH: _ONLY_SWITCHED,
    FT_SOCKET: _ONLY_SWITCHED,
    FT_DIM: (
        ((_COMMAND,), "no_switching", "None of the objects is for switching", False),
        (
            (_DIMMING, _VALUE),
            "no_dimming",
            "None of the objects is for dimming or the brightness; a light that is only "
            "switched is of the type FT-1",
            True,
        ),
    ),
    FT_BLIND: (
        ((_MOVE,), "no_moving", "None of the objects is for moving up and down", True),
        ((_STEP,), "no_stop", "None of the objects is for stopping the blind", False),
    ),
}
# The roles that tell a state, with that of the command that sets it.
_STATES = {
    _STATE: _COMMAND,
    _VALUE_STATE: _VALUE,
    _HEIGHT_STATE: _HEIGHT,
    _SLAT_STATE: _SLAT,
}
# The states that are told to be missing also without that command.
_ALWAYS_TOLD = (_VALUE_STATE, _HEIGHT_STATE)
_ONE_BIT = "1 Bit"
# The size of an object by the main datapoint type of a role.
_SIZES = {1: _ONE_BIT, 3: "4 Bit", 5: "1 Byte"}
_MAINS = {size: main for main, size in _SIZES.items()}
# The datapoint types a group address may have for each role; one without a type fits as well. For
# up/down and the stop of a blind see _fits_address.
_ADDRESS_TYPES = {
    _COMMAND: frozenset({(1, None), (1, 1)}),
    _DIMMING: frozenset({(3, None), (3, 7)}),
    _VALUE: frozenset({(5, None), (5, 1)}),
    _STATE: frozenset({(1, None), (1, 1), (1, 11)}),
    _VALUE_STATE: frozenset({(5, None), (5, 1)}),
    _HEIGHT: frozenset({(5, None), (5, 1)}),
    _SLAT: frozenset({(5, None), (5, 1)}),
    _HEIGHT_STATE: frozenset({(5, None), (5, 1)}),
    _SLAT_STATE: frozenset({(5, None), (5, 1)}),
}
# The name of a new group address without one of its own, after that of the function.
_NEW_NAMES = {
    _COMMAND: "",
    _DIMMING: " Dimming",
    _VALUE: " Brightness",
    _STATE: " Status",
    _VALUE_STATE: " Brightness Status",
    _MOVE: "",
    _STEP: " Stop",
    _HEIGHT: " Target Position",
    _SLAT: " Target Slat Position",
    _HEIGHT_STATE: " Position Status",
    _SLAT_STATE: " Slat Position Status",
}


def preview_points(function_type: str) -> tuple[tuple[str, str], ...]:
    """The roles a previewed function can have and their datapoint types, in their order, the
    commands first. The first one gets the name of the function."""
    points = tuple(
        (role, dpt)
        for role, dpt in FUNCTION_POINTS.get(function_type, ())
        if role in _NEW_NAMES
    )
    if function_type != FT_BLIND:
        return points
    positions = tuple((role, "DPST-5-1") for role in NOT_IN_FUNCTION)
    return (*points[:2], *positions, *points[2:])


@dataclass(frozen=True, slots=True)
class ChosenObject:
    """A group object for the function; ``role`` when the caller says what it is for."""

    com_object_id: int
    role: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionRequest:
    """What the function is to be made of. Its name is also that of a new group address for its
    first command (switching, or up and down)."""

    function_type: str
    name: str
    chosen: tuple[ChosenObject, ...]
    space_id: int
    # The group new group addresses go into, but those of the roles in ``group_range_ids``.
    group_range_id: int
    # The name of a new group address for the state ("": from the name).
    state_name: str = ""
    # The group address (its id) to take for a role where several fit. One that does not is
    # ignored.
    addresses: tuple[tuple[str, int], ...] = ()
    # The group for the new group address of a role, where it is another one.
    group_range_ids: tuple[tuple[str, int], ...] = ()
    # The names of new group addresses of the other roles, where they are not to be made from the
    # name. That of the state is ``state_name`` only.
    names: tuple[tuple[str, str], ...] = ()

    def group_range_of(self, role: str) -> int:
        """The group a new group address of ``role`` goes into."""
        return dict(self.group_range_ids).get(role, self.group_range_id)

    def name_of(self, role: str) -> str:
        """The name of a new group address of ``role``."""
        own = self.state_name if role == _STATE else dict(self.names).get(role, "")
        return own.strip() or f"{self.name.strip()}{_NEW_NAMES[role]}"[:MAX_NAME]

    @property
    def new_names(self) -> list[str]:
        """The names its new group addresses can get."""
        return [self.name_of(r) for r, _dpt in preview_points(self.function_type)]


@dataclass(frozen=True, slots=True)
class KnownAddress:
    """A group address of the project one of the objects is linked with."""

    address: int
    name: str
    datapoint_type: str | None
    # Marked as central.
    central: bool
    # How many group objects are commanded on it, one when only chosen ones are. Those of a device
    # that sends on it too (a push button that shows the command) do not count.
    listeners: int
    # A function it is in.
    function_id: int | None
    # Whether a group object that is not chosen sends on it, and does not listen as well.
    other_sender: bool = False
    # Whether any group object that is not chosen is linked with it.
    others: bool = False


@dataclass(frozen=True, slots=True)
class PlannedAddress:
    """The group address of a role. ``open`` when several fit and none was chosen; ``address`` is
    None then, and for a new one when none is free."""

    role: str
    origin: Literal["new", "reused", "open"]
    group_address_id: int | None
    address: int | None
    name: str
    datapoint_type: str | None
    # A reused one has no datapoint type yet and would get this one.
    sets_datapoint_type: bool = False
    # Those that fit, by id, when there are several.
    candidates: tuple[int, ...] = ()
    # Whether it is in the function: its type may have no role for it.
    in_function: bool = True
    # The address as the project prints it.
    text: str = field(default="", compare=False)


# Why an object has its role, or none (the last three).
type Why = Literal[
    "caller",
    "state_type",
    "actuator_command",
    "actuator_state",
    "sends_command",
    "shows_state",
    "unclear_role",
    "wrong_type",
    "no_direction",
]


@dataclass(frozen=True, slots=True)
class PlannedObject:
    """A chosen object with its role, None when that is not clear, and why, also in words."""

    com_object_id: int
    role: str | None
    why: Why
    reason: str


@dataclass(frozen=True, slots=True)
class PlannedLink:
    """The link of an object with the group address of ``role``: there already ("keep"), new
    ("add"), or there and to become the one the object sends on ("make_sending")."""

    com_object_id: int
    role: str
    action: Literal["keep", "add", "make_sending"]
    # Whether the object sends on it afterwards.
    is_sending: bool
    # The group address the object sends on now, and would not any more.
    replaces_sending_group_address_id: int | None = None


@dataclass(frozen=True, slots=True)
class PreviewPoint:
    """Something to know or to settle. ``blocking``: the function cannot be made as shown."""

    code: str
    message: str
    blocking: bool
    com_object_ids: tuple[int, ...] = ()
    group_address_ids: tuple[int, ...] = ()
    group_range_ids: tuple[int, ...] = ()
    # The roles it is about, for a function with several commands.
    roles: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FunctionPreview:
    """The function with all that is needed to make it exactly as shown."""

    request: FunctionRequest
    addresses: tuple[PlannedAddress, ...]
    objects: tuple[PlannedObject, ...]
    links: tuple[PlannedLink, ...]
    points: tuple[PreviewPoint, ...]
    space_name: str = ""

    @property
    def can_apply(self) -> bool:
        return not any(point.blocking for point in self.points)


def _is_exact(dpt: str | None) -> bool:
    """Whether it is a datapoint type with its sub number: ``DPST-1-1``, not ``DPT-1``."""
    return (parse_dpt(dpt) or (0, None))[1] is not None


def _type_text(dpt: str | None) -> str:
    """``DPST-1-1`` as ``1.001``."""
    main, sub = parse_dpt(dpt) or (0, None)
    return f"{main}.xxx" if sub is None else f"{main}.{sub:03}"


def _typed(function_type: str, obj: LinkedObject, size: str) -> LinkedObject:
    """The object with its datapoint type only, or that of the group address it sends on where it
    has no exact one and that carries as much. That the two differ is told of the address."""
    own = obj.datapoint_type
    parsed = parse_dpt(own)
    sent = next((dpt for _ga, dpt, sends in obj.links if sends), None)
    linked = parse_dpt(sent)
    if linked is not None and (
        (
            parsed is None
            and (
                not size
                or (
                    (size == _ONE_BIT) == (linked[0] == 1)
                    if function_type in _SWITCHED
                    else _MAINS.get(size) == linked[0]
                )
            )
        )
        or parsed == (linked[0], None)
    ):
        own = sent
    return replace(
        obj,
        datapoint_type=own,
        links=tuple((ga, None, sends) for ga, _dpt, sends in obj.links),
    )


def _role_type(role: str) -> str:
    """The datapoint type of ``role``."""
    return next(
        dpt
        for function_type in _COMMANDS
        for name, dpt in preview_points(function_type)
        if name == role
    )


def _fits_address(role: str, datapoint_type: str) -> bool:
    """Whether a group address of this type may be that of ``role``. What moves or stops a blind
    often has a group address with another type of one bit: the object tells what it is for."""
    parsed = parse_dpt(datapoint_type)
    if role in (_MOVE, _STEP):
        return parsed is not None and parsed[0] == 1 and parsed != (1, 11)
    return parsed in _ADDRESS_TYPES[role]


def fits_role(role: str, datapoint_type: str | None, size: str) -> bool:
    """Whether an object carries as much as ``role`` needs, as far as that is known."""
    main = (parse_dpt(_role_type(role)) or (0, None))[0]
    parsed = parse_dpt(datapoint_type)
    return parsed[0] == main if parsed is not None else size in ("", _SIZES[main])


def fits_function(function_type: str, datapoint_type: str | None, size: str) -> bool:
    """Whether a group object of this datapoint type and size ("1 Bit", "" when not known) can be
    for a function of ``function_type``."""
    return any(
        fits_role(role, datapoint_type, size)
        for role, _dpt in preview_points(function_type)
    )


def is_command_of(function_type: str, obj: LinkedObject) -> bool:
    """Whether ``obj``, which only listens, may receive a command of such a function: also without
    an exact type, as many old actuators have none."""
    if not _is_exact(obj.datapoint_type):
        commands = _COMMANDS.get(function_type, ())
        return any(fits_role(role, obj.datapoint_type, "") for role in commands)
    if function_type == FT_BLIND:
        # What moves or stops a blind also has other types of one bit, such as start/stop.
        return not is_switch_state(obj) and fits_function(
            function_type, obj.datapoint_type, ""
        )
    return is_switch(obj) or (
        function_type == FT_DIM and (is_dimming(obj) or is_value(obj))
    )


def _role(
    function_type: str,
    number: int,
    objects: Mapping[int, LinkedObject],
    chosen: Iterable[int],
    sizes: Mapping[int, str],
) -> tuple[str | None, Why, str]:
    """The role of the object ``number`` and why, None when not clear."""
    obj = objects[number]
    if None in (obj.communication, obj.read, obj.write, obj.transmit):
        return None, "unclear_role", "its flags are not known"
    typed = (
        f"its datapoint type is {_type_text(obj.datapoint_type)}"
        if parse_dpt(obj.datapoint_type)
        else "it has no datapoint type"
    )
    if function_type == FT_BLIND:
        return _blind_role(number, objects, sizes, typed)
    if is_switch_state(obj):
        if obj.sends and obj.write:
            return (
                None,
                "unclear_role",
                f"{typed}, that of a state, but it both sends and listens",
            )
        does = "sends" if obj.sends else "only listens"
        return _STATE, "state_type", f"{typed}, that of a state, and it {does}"
    if function_type == FT_DIM:
        return _dimmable_role(number, objects, sizes, typed)
    if not is_switch(obj):
        return (
            None,
            "unclear_role",
            f"{typed}, not that of switching (1.001) or a state (1.011)",
        )
    channel = [
        i
        for i, other in objects.items()
        if other.device_id == obj.device_id
        and obj.channel_id in (None, other.channel_id)
    ]
    members = [objects[i] for i in channel]
    role = None
    if obj.channel_id is not None:
        wanted = {channel.index(i) for i in chosen if i in channel}
        role = actuator_roles(members, wanted).get(channel.index(number))
    if role == _COMMAND:
        return (
            role,
            "actuator_command",
            f"{typed} and it only listens, first on the channel of an actuator",
        )
    if role == _STATE:
        reads = "can be read" if obj.read else "does not listen"
        return (
            role,
            "actuator_state",
            f"{typed}, it sends and {reads}, on the channel of an actuator",
        )
    if sends_switch(obj, members):
        also = (
            "another object of its channel shows the state"
            if obj.write
            else "cannot be read, as a push button does"
        )
        return _COMMAND, "sends_command", f"{typed}, it sends and {also}"
    if shows_state(obj, members):
        return (
            _STATE,
            "shows_state",
            f"{typed} and it only listens, on the channel of a push button",
        )
    does = (
        "sends and can be read"
        if obj.sends and obj.read
        else ("sends" if obj.sends else "only listens")
    )
    return (
        None,
        "unclear_role",
        f"{typed} and it {does}, which fits a command and a state",
    )


def _dimmable_role(
    number: int,
    objects: Mapping[int, LinkedObject],
    sizes: Mapping[int, str],
    typed: str,
) -> tuple[str | None, Why, str]:
    """:func:`_role` for a dimmable light, whose objects carry one bit, four bits or a byte."""

    def unclear(why: str) -> tuple[None, Why, str]:
        return None, "unclear_role", f"{typed}, {why}"

    obj = objects[number]
    parsed = parse_dpt(obj.datapoint_type)
    main = parsed[0] if parsed else _MAINS.get(sizes.get(number, ""))
    # Four bits are for dimming only, so the exact type is not needed.
    if not (is_switch(obj) or is_value(obj) or is_dimming(obj)) and not (
        main == 3 and not _is_exact(obj.datapoint_type)
    ):
        return unclear(
            "not that of switching (1.001), dimming (3.007), a brightness (5.001) or a state "
            "(1.011)"
        )
    channel = [
        i
        for i, other in objects.items()
        if other.device_id == obj.device_id
        and obj.channel_id in (None, other.channel_id)
    ]
    members = [objects[i] for i in channel]
    in_channel = obj.channel_id is not None
    # The others of its size, those that go the same way and come before it (in no channel all).
    kind = {1: _COMMAND, 3: _DIMMING}.get(main or 0, _VALUE)
    same = [
        i
        for i in channel
        if i != number and fits_role(kind, objects[i].datapoint_type, sizes.get(i, ""))
    ]
    before = [
        objects[i]
        for i in same
        if (not in_channel or objects[i].order < obj.order)
        and (main == 3 or objects[i].sends == obj.sends)
    ]
    if main == 1:
        # It comes first of those that are for switching for sure, but not of all.
        if not all(_is_exact(o.datapoint_type) for o in before):
            return unclear("but one without an exact type comes before it")
        # A push button that toggles, or an actuator that sends its commands too.
        if (
            in_channel
            and obj.sends
            and obj.write
            and any(o.sends and is_dimming(o) for o in members)
            and not any(
                is_switch(objects[i])
                or is_switch_state(objects[i])
                or not _is_exact(objects[i].datapoint_type)
                for i in same
            )
        ):
            return (
                _COMMAND,
                "sends_command",
                f"{typed} and it sends, alone on a channel that dims",
            )
    else:
        if of_blind(members) and not (main == 3 and is_dimming(obj)):
            return unclear("but it may be for a blind, as others are")
        # The next one is for something else, a colour (temperature) mostly.
        if before:
            return unclear("but there is another one of its size")
        if (
            main == 5
            and not any(objects[i].sends == obj.sends for i in same)
            and sum(
                is_dimming(o) and o.sends == obj.sends and o.order < obj.order
                for o in members
            )
            > 1
        ):
            return unclear("and it comes after two for dimming, one for a colour")
    if main == 3:
        first = first_command(members)
        if in_channel and obj.only_receives and first is not None and first.sends:
            return unclear("but it listens on a channel that sends first")
        known = typed
        if not is_dimming(obj):
            known += ", and of what a light has only dimming has four bits"
        if obj.sends:
            return _DIMMING, "sends_command", f"{known}, it sends"
        return _DIMMING, "actuator_command", f"{known}, it only listens"

    command, state = (_COMMAND, _STATE) if main == 1 else (_VALUE, _VALUE_STATE)
    role = main_roles(members).get(channel.index(number)) if in_channel else None
    if role == command:
        return (
            role,
            "actuator_command",
            f"{typed} and it only listens, first on the channel of an actuator",
        )
    # Without the read flag it may be the output of a detector that comes after its inputs.
    if role == state and obj.read:
        return (
            role,
            "actuator_state",
            f"{typed}, it sends and can be read, on the channel of an actuator",
        )
    if in_channel and of_push_button(members):
        use = push_button_use(obj, members)
        if use == "command":
            return (
                command,
                "sends_command",
                f"{typed} and it sends, on the channel of a push button that dims",
            )
        if use == "state":
            return (
                state,
                "shows_state",
                f"{typed} and it only listens, on the channel of a push button that dims",
            )
    if sends_switch(obj, members) or sends_value(obj, members):
        also = (
            "another object of its channel shows the state"
            if obj.write
            else "cannot be read, as a push button does"
        )
        return command, "sends_command", f"{typed}, it sends and {also}"
    # What listens on a channel that is dimmed as well is an input, for another push button.
    if not is_commanded(members) and (
        shows_state(obj, members) or shows_value(obj, members)
    ):
        return (
            state,
            "shows_state",
            f"{typed} and it only listens, on the channel of a push button",
        )
    return unclear("which with its flags fits a command and a state")


def _blind_role(
    number: int,
    objects: Mapping[int, LinkedObject],
    sizes: Mapping[int, str],
    typed: str,
) -> tuple[str | None, Why, str]:
    """:func:`_role` for a blind. Its up/down and stop commands have datapoint types of their own,
    but nothing tells the height from the slats."""

    def unclear(why: str) -> tuple[None, Why, str]:
        return None, "unclear_role", f"{typed}, {why}"

    obj = objects[number]
    if is_value(obj):
        return unclear("a position, which may be that of the height or of the slats")
    if not (is_move(obj) or is_step(obj)):
        return unclear(
            "not that of up/down (1.008), stopping (1.007) or a position (5.001)"
        )
    role = _MOVE if is_move(obj) else _STEP
    in_channel = obj.channel_id is not None
    channel = {
        i: other
        for i, other in objects.items()
        if other.device_id == obj.device_id
        and obj.channel_id in (None, other.channel_id)
    }
    members = list(channel.values())
    for i, other in channel.items():
        # Those that go the same way and come before it, in no channel all.
        if (
            i == number
            or other.sends != obj.sends
            or (in_channel and other.order > obj.order)
        ):
            continue
        if is_move(other) if role == _MOVE else is_step(other):
            return unclear("but there is another one of the kind")
        if not _is_exact(other.datapoint_type) and fits_role(
            role, other.datapoint_type, sizes.get(i, "")
        ):
            return unclear("but there is one of its size without an exact type")
    first = first_command(members)
    if obj.sends:
        # A push button may receive as well, to know what to send next: what comes first tells.
        if (
            in_channel
            and first is not None
            and first.sends
            and any(o.sends and not o.write and is_step(o) for o in members)
        ):
            return role, "sends_command", f"{typed} and it sends, as a push button does"
        if is_commanded(members):
            return unclear("and it sends, but there is something that is commanded")
        # Up/down may also tell the direction of an actuator, whose commands may have other types.
        if (
            role == _MOVE
            and not of_blind_push_button(members)
            and (
                obj.read
                or obj.write
                or any(
                    other.only_receives and (not in_channel or other.order < obj.order)
                    for other in members
                )
            )
        ):
            return unclear("and it sends, which fits a command and a direction")
        return role, "sends_command", f"{typed} and it sends, as a push button does"
    # A push button may listen too, to know what to send next. A state that comes first, which can
    # be read, or the direction after the commands do not make it one.
    if in_channel and (
        any(
            other.sends
            and (is_step(other) or (is_move(other) and other.order < obj.order))
            for other in members
        )
        or (first is not None and first.sends and (first.write or not first.read))
    ):
        return unclear("but it listens on a channel that sends commands")
    return (
        role,
        "actuator_command",
        f"{typed} and it only listens, as an actuator does",
    )


def _free_addresses(
    groups: Mapping[str, int], free: Mapping[int, Mapping[int, int]]
) -> dict[str, int]:
    """A free address for the new one of each role in ``groups`` (the role's group), none for a
    role whose group is full. With a group of its own for each role all get the same number in
    their group where one is free in all of them, else each the first free one."""
    if len(groups) > 1 and len(set(groups.values())) == len(groups):
        for number in free[next(iter(groups.values()))]:
            same = {
                role: free[group][number]
                for role, group in groups.items()
                if number in free[group]
            }
            # Ranges of the Free style may be in one another: the number is one address then.
            if len(set(same.values())) == len(groups):
                return same
    found: dict[str, int] = {}
    for role, group in groups.items():
        address = next(
            (a for a in free[group].values() if a not in found.values()), None
        )
        if address is not None:
            found[role] = address
    return found


class _Preview:
    """Collects the parts of a preview."""

    def __init__(
        self,
        request: FunctionRequest,
        objects: Mapping[int, LinkedObject],
        addresses: Mapping[int, KnownAddress],
        sizes: Mapping[int, str],
    ) -> None:
        self.objects = {
            number: _typed(request.function_type, obj, sizes.get(number, ""))
            for number, obj in objects.items()
        }
        self.known = addresses
        self.sizes = sizes
        self.function_type = request.function_type
        self.commands = _COMMANDS[request.function_type]
        self.kind = _KINDS[request.function_type]
        self.noun = self.kind.rpartition(" ")[2]
        self.use = dict(request.addresses)
        self.points: list[PreviewPoint] = []
        self.roles: dict[int, str | None] = {}
        self.reasons: dict[int, tuple[Why, str]] = {}
        # The group addresses of each command, once they are known.
        self._commands: dict[str, set[int]] = {}
        self._central: dict[int, list[int]] = {}
        self._other_type: dict[int, list[int]] = {}
        self._find_roles(request.chosen)

    def point(
        self,
        code: str,
        message: str,
        *,
        blocking: bool = False,
        objects: Iterable[int] = (),
        addresses: Iterable[int] = (),
        groups: Iterable[int] = (),
        roles: Iterable[str] = (),
    ) -> None:
        """``roles`` are told only where the function has more than one command."""
        self.points.append(
            PreviewPoint(
                code,
                message,
                blocking,
                tuple(objects),
                tuple(addresses),
                tuple(groups),
                tuple(roles) if len(self.commands) > 1 else (),
            )
        )

    def _find_roles(self, chosen: Sequence[ChosenObject]) -> None:
        # The type or size of those that do not fit.
        wrong: dict[int, str] = {}
        idle: list[int] = []
        for number, wanted in ((c.com_object_id, c.role) for c in chosen):
            obj = self.objects[number]
            dpt, size = obj.datapoint_type, self.sizes.get(number, "")
            if not (
                fits_function(self.function_type, dpt, size)
                if wanted is None
                else fits_role(wanted, dpt, size)
            ):
                wrong[number] = _type_text(dpt) if parse_dpt(dpt) else size
            elif obj.communication is False or (
                obj.write is False and obj.transmit is False
            ):
                idle.append(number)
        usable = [
            c.com_object_id
            for c in chosen
            if c.com_object_id not in wrong and c.com_object_id not in idle
        ]
        unclear: list[int] = []
        for wanted in chosen:
            number = wanted.com_object_id
            if number in wrong:
                needed = (
                    "one bit"
                    if self.function_type in _SWITCHED
                    else f"what a {self.kind} needs"
                    if wanted.role is None
                    else f"{_type_text(_role_type(wanted.role))} as {wanted.role} needs"
                )
                role, why, reason = (
                    None,
                    "wrong_type",
                    f"it has {wrong[number]}, not {needed}",
                )
            elif number in idle:
                role, why, reason = (
                    None,
                    "no_direction",
                    "its flags let it neither send nor listen",
                )
            elif wanted.role is not None:
                role, why, reason = wanted.role, "caller", "the caller says so"
            else:
                role, why, reason = _role(
                    self.function_type,
                    number,
                    self.objects,
                    usable,
                    self.sizes,
                )
                if role is None:
                    unclear.append(number)
            self.roles[number], self.reasons[number] = role, (why, reason)
        if wrong:
            self.point(
                "wrong_type",
                (
                    f"A {self.kind} has objects of one bit only, not "
                    if self.function_type in _SWITCHED
                    else "The datapoint type of the object does not fit what it is for: "
                )
                + ", ".join(dict.fromkeys(wrong.values())),
                blocking=True,
                objects=wrong,
            )
        if idle:
            self.point(
                "no_direction",
                "The flags of the object let it neither send nor listen",
                blocking=True,
                objects=idle,
            )
        if unclear:
            self.point(
                "unclear_role",
                "Flags and datapoint type do not tell whether the object is for the command or "
                f"the state (see its reason); pass its role if it belongs to the {self.noun}"
                if self.function_type in _SWITCHED
                else "Flags and datapoint type do not tell what the object is for (see its "
                f"reason); pass its role if it belongs to the {self.noun}",
                blocking=True,
                objects=unclear,
            )

    def of(self, role: str) -> list[int]:
        return [number for number, found in self.roles.items() if found == role]

    def _sends(self, role: str, number: int) -> bool:
        """Whether the object sends what ``role`` is about: one for the state that listens as well
        shows it, as an LED or a push button does."""
        obj = self.objects[number]
        return obj.sends and not (role in _STATES and obj.write)

    def _own(self, role: str, number: int) -> list[int]:
        """The group addresses of the object that may be that of ``role``: of one that sends, the
        one it sends on, since it only listens to the others."""
        obj = self.objects[number]
        linked = [ga for ga, _dpt, _sends in obj.links]
        found: list[int] = []
        for ga in dict.fromkeys(linked):
            known = self.known[ga]
            if known.central or (
                role in self.commands and known.listeners >= CENTRAL_MIN_CHANNELS
            ):
                self._central.setdefault(ga, []).append(number)
            elif self._sends(role, number) and ga != obj.sending_address:
                continue
            elif known.datapoint_type and not _fits_address(role, known.datapoint_type):
                self._other_type.setdefault(ga, []).append(number)
            else:
                found.append(ga)
        return found

    def reusable(self, role: str) -> list[int]:
        """The group addresses that fit: the one all linked objects of the role have, else each."""
        own = [self._own(role, n) for n in self.of(role)]
        commands = self._commands.get(_STATES.get(role, ""), set())
        if commands.isdisjoint(
            self.objects[n].sending_address
            for n in self.of(role)
            if self._sends(role, n)
        ):
            # What shows the state may listen to a command as well, that of all lamps too.
            own = [[ga for ga in found if ga not in commands] for found in own]
        own = [found for found in own if found]
        every = list(dict.fromkeys(ga for found in own for ga in found))
        shared = [ga for ga in every if all(ga in found for found in own)]
        return shared if len(shared) == 1 else every

    def address(
        self,
        role: str,
        name: str,
        default_type: str,
        taken_names: Mapping[str, tuple[int, ...]],
    ) -> PlannedAddress:
        """The group address of ``role``, a new one without its address (see :meth:`placed`)."""
        numbers = self.of(role)
        fitting = self.reusable(role)
        if role in self.commands:
            self._commands[role] = set(fitting).union(
                ga
                for n in numbers
                if self.objects[n].only_receives
                for ga, _dpt, _sends in self.objects[n].links
            )
        dpt = default_type
        if role == _STATE:
            # A state may have a type of its own: that of the object that tells it counts.
            tell = [n for n in numbers if self._sends(role, n)] or numbers
            own = self.objects[tell[0]].datapoint_type
            if parse_dpt(own) == (1, 11):
                dpt = own or dpt
        candidates = tuple(fitting) if len(fitting) > 1 else ()
        if self.use.get(role) in candidates:
            fitting = [self.use[role]]
        if len(fitting) > 1:
            self.point(
                "several_addresses",
                f"Several group addresses of the objects fit {role}",
                blocking=True,
                objects=numbers,
                addresses=fitting,
                roles=[role],
            )
            return PlannedAddress(
                role,
                "open",
                None,
                None,
                "",
                dpt,
                candidates=candidates,
                in_function=role not in NOT_IN_FUNCTION,
            )
        if fitting:
            known = self.known[fitting[0]]
            if known.function_id is not None:
                self.point(
                    "in_function",
                    f"The group address is in the function {known.function_id} already",
                    blocking=True,
                    addresses=fitting,
                )
            return PlannedAddress(
                role,
                "reused",
                fitting[0],
                known.address,
                known.name,
                known.datapoint_type or dpt,
                sets_datapoint_type=not known.datapoint_type,
                candidates=candidates,
                in_function=role not in NOT_IN_FUNCTION,
            )
        if same := taken_names.get(name):
            self.point(
                "name_in_use",
                f"The project has a group address named {name!r} already",
                addresses=same,
            )
        return PlannedAddress(
            role,
            "new",
            None,
            None,
            name,
            dpt,
            in_function=role not in NOT_IN_FUNCTION,
        )

    def placed(
        self,
        planned: Iterable[PlannedAddress],
        request: FunctionRequest,
        free: Mapping[int, Mapping[int, int]],
    ) -> list[PlannedAddress]:
        """``planned`` with the addresses of the new ones."""
        planned = list(planned)
        groups = {
            a.role: request.group_range_of(a.role) for a in planned if a.origin == "new"
        }
        found = _free_addresses(groups, free)
        for role, group in groups.items():
            if role not in found:
                self.point(
                    "no_free_address",
                    f"No free group address is left in the group for {role}",
                    blocking=True,
                    groups=[group],
                    roles=[role],
                )
        return [
            replace(a, address=found.get(a.role)) if a.origin == "new" else a
            for a in planned
        ]

    def links(self, planned: Sequence[PlannedAddress]) -> list[PlannedLink]:
        """The links with the ``planned`` group addresses that are settled."""
        by_id = {
            a.group_address_id: a.role
            for a in planned
            if a.group_address_id is not None
        }
        links: list[PlannedLink] = []
        moved: dict[int, int] = {}
        asked = True
        others: dict[int, list[int]] = {}
        for address in planned:
            if address.address is None:
                continue
            for number in self.of(address.role):
                obj = self.objects[number]
                linked = {ga: sends for ga, _dpt, sends in obj.links}
                ga = address.group_address_id
                sender = obj.sending_address
                sends = self._sends(address.role, number)
                replaced = sender if sends and sender not in (None, ga) else None
                if replaced is not None:
                    moved[number] = replaced
                    # Choosing the address says that it does.
                    asked &= bool(address.candidates)
                if ga in linked and replaced is None:
                    links.append(
                        PlannedLink(number, address.role, "keep", is_sending=linked[ga])
                    )
                else:
                    links.append(
                        PlannedLink(
                            number,
                            address.role,
                            "make_sending" if ga in linked else "add",
                            is_sending=sends or sender is None,
                            replaces_sending_group_address_id=replaced,
                        )
                    )
                for other in linked:
                    if other == ga:
                        continue
                    if other in by_id:
                        # A push button that listens to the state, mostly.
                        links.append(
                            PlannedLink(
                                number,
                                by_id[other],
                                "keep",
                                is_sending=linked[other] and replaced is None,
                            )
                        )
                    elif other != replaced and number not in (
                        *self._central.get(other, ()),
                        *self._other_type.get(other, ()),
                    ):
                        others.setdefault(number, []).append(other)
        if moved:
            self.point(
                "sends_elsewhere",
                "The object sends on another group address now. It would only listen to it then",
                blocking=not asked,
                objects=moved,
                addresses=dict.fromkeys(moved.values()),
            )
        if others:
            self.point(
                "linked_elsewhere",
                "The object is linked with other group addresses too, and stays so",
                objects=others,
                addresses=dict.fromkeys(
                    ga for found in others.values() for ga in found
                ),
            )
        return links

    def notes(
        self, planned: Sequence[PlannedAddress], links: Sequence[PlannedLink]
    ) -> None:
        """What the objects do not do together, and what else is to know."""
        for code, found, message in (
            (
                "central_address",
                self._central,
                "A central group address, or one that "
                f"{'switches' if self.function_type in _SWITCHED else 'commands'} many: not "
                f"that of this {self.noun}",
            ),
            (
                "other_type",
                self._other_type,
                "The datapoint type of the group address does not fit, it is not reused",
            ),
        ):
            if found:
                numbers = dict.fromkeys(n for group in found.values() for n in group)
                self.point(code, message, objects=numbers, addresses=found)
        ids = [a.group_address_id for a in planned if a.group_address_id is not None]
        if len(set(ids)) < len(ids):
            self.point(
                "same_address",
                "Command and state have the same group address"
                if self.function_type in _SWITCHED
                else "Two roles have the same group address",
                blocking=True,
                addresses=set(ids),
            )
        for role in _STATES:
            senders = [n for n in self.of(role) if self._sends(role, n)]
            if len(senders) > 1:
                self.point(
                    "several_states",
                    "Several objects tell the state on one group address; choose one of them",
                    blocking=True,
                    objects=senders,
                    roles=[role],
                )
        for address in planned:
            if address.role in _STATES:
                self._shared_state(address, links)
            planned_type = parse_dpt(address.datapoint_type)
            other = [
                n
                for n in self.of(address.role)
                if (own := parse_dpt(self.objects[n].datapoint_type)) is not None
                and own[1] is not None
                and own != planned_type
            ]
            if other and planned_type is not None and planned_type[1] is not None:
                self.point(
                    "different_types",
                    "The object has another datapoint type of one bit than its group address "
                    f"({_type_text(address.datapoint_type)})"
                    if self.function_type in _SWITCHED
                    else "The object has another datapoint type than its group address "
                    f"({_type_text(address.datapoint_type)})",
                    objects=other,
                    roles=[address.role],
                )
        # Only of interest once the role of every object is known.
        if None not in self.roles.values():
            self._missing(planned)

    def _shared_state(
        self, address: PlannedAddress, links: Sequence[PlannedLink]
    ) -> None:
        """Who else is on the group address of a state."""
        role, ga = address.role, address.group_address_id
        added = [
            link.com_object_id
            for link in links
            if link.role == role
            and link.action != "keep"
            and self._sends(role, link.com_object_id)
        ]
        if ga is None or not added:
            return
        if self.known[ga].other_sender:
            self.point(
                "several_states",
                "Another object sends on the group address of the state already",
                blocking=True,
                objects=added,
                addresses=[ga],
                roles=[role],
            )
        elif self.known[ga].others:
            self.point(
                "shared_state",
                "Other objects are linked with this group address too. Check that it is that "
                "of the state: what it switches, the state would switch"
                if self.function_type in _SWITCHED
                else "Other objects are linked with this group address too. Check that it is "
                "that of the state: what it commands, the state would command",
                objects=added,
                addresses=[ga],
                roles=[role],
            )

    def _missing(self, planned: Sequence[PlannedAddress]) -> None:
        """What no chosen object does."""
        there = [role for role in self.commands if self.of(role)]
        only_switched = self.function_type in _SWITCHED
        for roles, code, message, blocking in _NEEDED[self.function_type]:
            if not set(roles).intersection(there):
                self.point(code, message, blocking=blocking)
        if outside := [a.role for a in planned if not a.in_function]:
            self.point(
                "not_in_function",
                f"KNX has no role for it in this type of function ({', '.join(outside)}): its "
                "group address and links are made, but are not in the function",
                roles=outside,
            )
        if silent := [
            role
            for role in there
            if not any(self.objects[n].only_receives for n in self.of(role))
        ]:
            self.point(
                "nothing_switched" if only_switched else "not_received",
                "None of the objects is switched"
                if only_switched
                else f"None of the objects receives the command: {', '.join(silent)}",
                roles=silent,
            )
        if unsent := [
            role
            for role in there
            if not any(self.objects[n].sends for n in self.of(role))
        ]:
            self.point(
                "no_command_sent",
                "None of the objects sends the command"
                if only_switched
                else f"None of the objects sends the command: {', '.join(unsent)}",
                roles=unsent,
            )
        states = [
            role for role, _dpt in preview_points(self.function_type) if role in _STATES
        ]
        if missing := [
            role
            for role in states
            if not self.of(role)
            and (only_switched or role in _ALWAYS_TOLD or _STATES[role] in there)
        ]:
            self.point(
                "no_state",
                "None of the objects is for the state"
                if only_switched
                else f"None of the objects is for the state: {', '.join(missing)}",
                roles=missing,
            )
        for role in states:
            if self.of(role) and not any(self.objects[n].sends for n in self.of(role)):
                # A group address of the project may get it from another object.
                new = any(a.role == role and a.origin == "new" for a in planned)
                self.point(
                    "state_not_sent",
                    "None of the objects tells the state",
                    blocking=new,
                    roles=[role],
                )


def preview_function(
    request: FunctionRequest,
    objects: Mapping[int, LinkedObject],
    addresses: Mapping[int, KnownAddress],
    free: Mapping[int, Mapping[int, int]],
    *,
    sizes: Mapping[int, str] | None = None,
    taken_names: Mapping[str, tuple[int, ...]] | None = None,
) -> FunctionPreview:
    """What the function of ``request`` would be. ``objects`` are all group objects of the devices
    of the chosen ones, by id: those of the same channel tell what one is for. ``addresses`` are
    the group addresses the chosen ones are linked with, by id; ``free`` those a new one can get,
    for each group of ``request`` (its id) by their number in it, in their order. ``sizes`` are the
    sizes of the objects ("1 Bit") and ``taken_names`` the ids of the group addresses with a name.
    Raises ``ValueError`` for a type that cannot be previewed, without a name or objects, for one
    chosen twice and for a role the type does not have."""
    function_type, chosen = request.function_type, request.chosen
    if function_type not in _COMMANDS:
        raise ValueError(f"A function of type {function_type} cannot be previewed yet")
    if not request.name.strip():
        raise ValueError("The function needs a name")
    if not chosen:
        raise ValueError("Choose at least one group object")
    if len({c.com_object_id for c in chosen}) < len(chosen):
        raise ValueError("A group object is chosen more than once")
    points = preview_points(function_type)
    known_roles = {role for role, _dpt in points}
    for wanted in chosen:
        if wanted.role is not None and wanted.role not in known_roles:
            raise ValueError(
                f"A function of type {function_type} has no role {wanted.role!r}"
            )
    found = _Preview(request, objects, addresses, sizes or {})
    planned = found.placed(
        [
            found.address(role, request.name_of(role), dpt, taken_names or {})
            for role, dpt in points
            if found.of(role)
        ],
        request,
        free,
    )
    links = found.links(planned)
    found.notes(planned, links)
    return FunctionPreview(
        request,
        tuple(planned),
        tuple(
            PlannedObject(number, role, *found.reasons[number])
            for number, role in found.roles.items()
        ),
        tuple(links),
        tuple(found.points),
    )


# The previewed type whose group objects are those of a function type.
_LIKE = {
    **{function_type: function_type for function_type in PREVIEWED_TYPES},
    "FT-2": FT_DIM,
    "FT-3": FT_BLIND,
}
# The function types whose group objects can tell the roles (see told_roles).
TOLD_TYPES = tuple(_LIKE)


def told_roles(
    function_type: str,
    group_addresses: Collection[int],
    objects: Mapping[int, LinkedObject],
    sizes: Mapping[int, str],
) -> dict[int, frozenset[str]]:
    """The roles that the group objects linked with ``group_addresses`` (those of a function) give
    each of them. ``objects`` (with their ``sizes``) are all of the linked devices.

    An object that sends tells it of the address it sends on only. What shows a state is not
    asked: it often listens to the command."""
    like = _LIKE.get(function_type)
    if like is None:
        return {}
    objects = {
        number: _typed(like, obj, sizes.get(number, ""))
        for number, obj in objects.items()
    }
    chosen = [
        number
        for number, obj in objects.items()
        if any(ga in group_addresses for ga, _dpt, _sends in obj.links)
    ]
    told: dict[int, set[str]] = {}
    for number in chosen:
        obj = objects[number]
        role, _why, _reason = _role(like, number, objects, chosen, sizes)
        if role is None or (role in _STATES and not obj.sends):
            continue
        for ga, _dpt, _sends in obj.links:
            if ga in group_addresses and (not obj.sends or ga == obj.sending_address):
                told.setdefault(ga, set()).add(role)
    return {ga: frozenset(roles) for ga, roles in told.items()}
