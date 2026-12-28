"""Find the lights and blinds of a project from the links of its actuator channels.

An actuator's channel is recognised by two things about its group objects for commands (switching,
dimming, up/down). The first of them only listens, that of a push button or a window contact
sends. And on a channel that is only switched, one that sends tells the state: it can be read and
does not listen. Neither is enough alone: a push button that can be read and shows the state has
the flags of an actuator, and a presence detector may have the object that locks it before its
output. After the state a start/stop may be sent as well, as a meter does at a limit. That a
channel has the object it is for first, and those for the state after it, is how products are made
and not a rule of KNX. The datapoint type says which command it is, and with the direction it
gives the role of each group address in the function (see :mod:`.function_roles`).

Lights and blinds only, and in doubt nothing: a flag or a datapoint type that is not known, or a
channel that could also be something else, gives no function.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Literal

# KNX FunctionType codes (verified against knx_master.xml, matching the GUI type picker).
FT_SWITCH = "FT-1"
FT_DIM = "FT-6"
FT_BLIND = "FT-7"
FT_SOCKET = "FT-10"

# The datapoint types of the commands an actuator channel receives.
_SWITCH = frozenset({(1, 1)})
_DIM = frozenset({(3, 7)})
_VALUE = frozenset({(5, 1)})
_MOVE = frozenset({(1, 8)})
_STEP = frozenset({(1, 7)})
_START_STOP = frozenset({(1, 10)})
_BLIND_CONTROL = frozenset({(3, 8)})
# Open/close, as some push buttons stop a blind or turn its slats.
_OPEN_CLOSE = frozenset({(1, 9)})
# What a push button sends for each role.
_SENT_FOR = {
    "SwitchOnOff": _SWITCH,
    "DimmingControl": _DIM,
    "DimmingValue": _VALUE,
    "MoveUpDown": _MOVE,
    "StopStepUpDown": _STEP | _OPEN_CLOSE,
    "": _BLIND_CONTROL,
}
# Those only an actuator receives: they have no state of the same type.
_ACTUATOR = _DIM | _MOVE | _STEP | _START_STOP | _BLIND_CONTROL
_COMMANDS = _SWITCH | _VALUE | _ACTUATOR
# The state of a switched output: "switch" or "state".
_SWITCH_STATE = frozenset({(1, 1), (1, 11)})

# A group address that commands this many actuator channels is a central one ("all off"), not that
# of one light. Set by hand: two or three channels switched together are common in one room.
CENTRAL_MIN_CHANNELS = 4


def parse_dpt(dpt: str | None) -> tuple[int, int | None] | None:
    """``"DPST-1-1"`` -> ``(1, 1)``, ``"DPT-1"`` -> ``(1, None)``; ``None``/malformed -> ``None``."""
    if not dpt:
        return None
    parts = dpt.split("-")
    if len(parts) < 2:
        return None
    try:
        main = int(parts[1])
        sub = int(parts[2]) if len(parts) > 2 and parts[2] else None
    except ValueError:
        return None
    return (main, sub)


@dataclass(frozen=True, slots=True)
class LinkedObject:
    """A group object with its links, if it has any: ``(group address id, the address's datapoint
    type, whether the object sends on it)`` each. A flag is ``None`` where it is not known."""

    device_id: int
    channel_id: str | None
    # Its place among the objects of its channel: its number, one more for each module.
    order: tuple[int, ...]
    datapoint_type: str | None
    communication: bool | None
    read: bool | None
    write: bool | None
    transmit: bool | None
    links: tuple[tuple[int, str | None, bool], ...]

    def has_type(self, wanted: Collection[tuple[int, int]]) -> bool:
        """Whether its datapoint type, or that of its first group address (the sending one, which
        a listening object has too), is one of ``wanted``, and neither is another one."""
        first = next((dpt for _ga, dpt, sends in self.links if sends), None)
        exact = 0
        for main, sub in filter(None, map(parse_dpt, (self.datapoint_type, first))):
            if sub is None:
                if all(main != w for w, _sub in wanted):
                    return False
            elif (main, sub) in wanted:
                exact += 1
            else:
                return False
        return exact > 0

    @property
    def only_receives(self) -> bool:
        return bool(self.communication and self.write) and self.transmit is False

    @property
    def sends(self) -> bool:
        return bool(self.communication and self.transmit)

    @property
    def sending_address(self) -> int | None:
        """The group address it sends on; for an object that only listens, its first one."""
        return next((ga for ga, _dpt, sends in self.links if sends), None)


@dataclass(frozen=True, slots=True)
class DetectedLoad:
    """A light or blind: the actuator channel it is on, and its group addresses with their roles,
    the one that commands it first."""

    device_id: int
    channel_id: str
    function_type: str
    group_addresses: tuple[tuple[int, str], ...]
    # Those that command it, without the ones telling its state.
    commands: frozenset[int]


@dataclass(slots=True)
class _Channel:
    """What an actuator channel links: the objects of each command (role -> objects), and the
    group addresses it tells its state on."""

    device_id: int
    channel_id: str
    function_type: str
    commands: list[tuple[str, LinkedObject]]
    states: list[tuple[str, int]] = field(default_factory=list[tuple[str, int]])


def _channel(
    device_id: int, channel_id: str, objects: list[LinkedObject]
) -> _Channel | None:
    """The channel as an actuator's, None when it is not one or could be something else."""
    commands = [
        o for o in objects if (o.sends or o.only_receives) and o.has_type(_COMMANDS)
    ]
    if not commands or commands[0].sends:
        return None

    def received(types: frozenset[tuple[int, int]]) -> list[LinkedObject]:
        return [o for o in objects if o.only_receives and o.has_type(types)]

    dims = received(_DIM)
    if not received(_ACTUATOR):
        # Only switched, or set to a value: a push button or a detector can look the same when an
        # object that locks it comes before its output. What it sends has to be a state, which can
        # be read and does not listen. A start/stop after that state is the report of a meter;
        # without the state before it, it may be how a detector starts a staircase light.
        tells_state = False
        for obj in objects:
            if not obj.sends:
                continue
            if tells_state and obj.write is False and obj.has_type(_START_STOP):
                continue
            command = obj.has_type(_COMMANDS)
            if command and (obj.write or obj.read is False or obj.has_type(_ACTUATOR)):
                return None
            if obj.write and obj.links and obj.has_type(_SWITCH_STATE):
                return None
            if obj.read and not obj.write and obj.has_type(_SWITCH_STATE):
                tells_state = True

    def tells(types: frozenset[tuple[int, int]]) -> list[LinkedObject]:
        return [o for o in objects if o.sends and not o.write and o.has_type(types)]

    def linked(found: list[LinkedObject]) -> list[LinkedObject]:
        return [o for o in found if o.links][:1]

    def main(found: list[LinkedObject]) -> list[LinkedObject]:
        """The first one, if it is linked: the next ones are for a colour (temperature)."""
        return linked(found[:1])

    # What stops the blind or turns its slats. If none fits, one whose own type does: its group
    # address may have a wrong one, unless another one it listens to has the right one. Never one
    # of the type start/stop, which may start a run that measures the travel time.
    step = linked(received(_STEP)) or linked(
        [
            o
            for o in objects
            if o.only_receives
            and parse_dpt(o.datapoint_type) in _STEP
            and all(parse_dpt(dpt) not in _STEP for _ga, dpt, _sends in o.links)
        ]
    )
    switch = linked(received(_SWITCH))
    value = main(received(_VALUE))
    move, control = linked(received(_MOVE)), linked(received(_BLIND_CONTROL))
    percent = [o.sending_address for o in tells(_VALUE)]
    if move or control:
        # A blind and a light on one channel, or several blinds: not one load. Without a link, a
        # percentage may also be a battery level or the like.
        if (
            switch
            or dims
            or sum(ga is not None for ga in percent) > 2
            or sum(bool(o.links) for o in received(_MOVE)) > 1
        ):
            return None
        # Actuators have the height before the slats.
        positions = (
            "CurrentAbsolutePositionBlindsPercentage",
            "CurrentAbsolutePositionSlatPercentage",
        )
        return _Channel(
            device_id,
            channel_id,
            FT_BLIND,
            [
                *(("MoveUpDown", o) for o in move),
                *(("", o) for o in control),
                *(("StopStepUpDown", o) for o in step),
            ],
            [
                (role, ga)
                for role, ga in zip(positions, percent, strict=False)
                if ga is not None
            ],
        )
    switched = tells(_SWITCH_STATE)
    # Several lights on one channel, as some gateways have them.
    if dims:
        # The same module more than once, or a second state in percent after another one that is
        # switched. A single lamp has more switching objects of its own (a lock, a night light).
        in_percent = [o.has_type(_VALUE) for o in tells(_SWITCH_STATE | _VALUE)]
        again = sum(value and not before for before, value in pairwise(in_percent))
        if len({o.order for o in dims}) < len(dims) or again > 1:
            return None
    elif all(
        sum(bool(o.links) for o in found) > 1 for found in (received(_SWITCH), switched)
    ):
        return None
    # The next state may be that of a lock.
    states = [
        ("InfoOnOff", ga)
        for o in main(switched)
        if (ga := o.sending_address) is not None
    ]
    shown = percent[0] if percent else None
    dim = main(dims)
    if dim or (switch and (value or (dims and shown is not None))):
        if shown is not None:
            states.append(("InfoDimmingValue", shown))
        return _Channel(
            device_id,
            channel_id,
            FT_DIM,
            [
                *(("SwitchOnOff", o) for o in switch),
                *(("DimmingControl", o) for o in dim),
                *(("DimmingValue", o) for o in value),
            ],
            states,
        )
    # Switched, with a state in percent, and nothing to dim it: a heating valve.
    if switch and (dims or not percent):
        return _Channel(
            device_id, channel_id, FT_SWITCH, [("SwitchOnOff", switch[0])], states
        )
    return None


def first_command(objects: Iterable[LinkedObject]) -> LinkedObject | None:
    """The object of a channel that comes first of those for commands."""
    return next(
        (
            o
            for o in sorted(objects, key=lambda o: o.order)
            if (o.sends or o.only_receives) and o.has_type(_COMMANDS)
        ),
        None,
    )


def actuator_roles(
    objects: Sequence[LinkedObject], chosen: Collection[int]
) -> dict[int, str]:
    """The roles of the ``chosen`` ones (by their place) among ``objects``, all of one channel, as
    if they were linked and the others not. Without what is not clear, so empty when the channel
    may not be an actuator's: one that tells no state and has only what an LED has as well (it is
    switched, and listens) could be that of a push button."""
    if not any(
        (o.only_receives and o.has_type(_ACTUATOR))
        or (o.sends and not o.write and o.has_type(_SWITCH_STATE))
        for o in objects
    ):
        return {}

    def as_linked(index: int, obj: LinkedObject) -> LinkedObject:
        if index not in chosen:
            return replace(obj, links=())
        first = next((dpt for _ga, dpt, sends in obj.links if sends), None)
        return replace(obj, links=((index, first, True),))

    ordered = sorted(
        (as_linked(index, obj) for index, obj in enumerate(objects)),
        key=lambda o: o.order,
    )
    channel = _channel(objects[0].device_id, "", ordered)
    if channel is None:
        return {}
    roles = {index: role for role, index in channel.states}
    for role, obj in channel.commands:
        # One that comes after another of its type may be for something else, a lock mostly.
        first = next(
            (o for o in ordered if o.only_receives and o.has_type(_SENT_FOR[role])),
            None,
        )
        if first is obj:
            roles[obj.links[0][0]] = role
    return roles


def main_roles(objects: Sequence[LinkedObject]) -> dict[int, str]:
    """The roles of ``objects`` (by their place), all of one channel, by :func:`actuator_roles`
    with the first one of each kind: the next ones are for something else."""
    ordered = sorted(range(len(objects)), key=lambda i: objects[i].order)
    first: set[int] = set()
    for types in (_SWITCH, _DIM, _VALUE, _MOVE, _STEP, _BLIND_CONTROL):
        first.update(
            [
                i
                for i in ordered
                if objects[i].only_receives and objects[i].has_type(types)
            ][:1]
        )
    for types in (_SWITCH_STATE, _VALUE):
        first.update(
            [
                i
                for i in ordered
                if objects[i].sends
                and not objects[i].write
                and objects[i].has_type(types)
            ][:1]
        )
    return actuator_roles(objects, first)


def of_push_button(channel: Collection[LinkedObject]) -> bool:
    """Whether the channel is that of a push button for sure: what comes first sends, and it sends
    dimming commands, which tell no state, and receives nothing of the kind."""
    first = first_command(channel)
    return (
        first is not None
        and first.sends
        and any(o.sends and not o.write and o.has_type(_DIM) for o in channel)
        and not is_commanded(channel)
    )


def is_commanded(channel: Collection[LinkedObject]) -> bool:
    """Whether the channel receives a command that no state looks like, such as dimming."""
    return any(o.only_receives and o.has_type(_ACTUATOR) for o in channel)


def of_blind(channel: Collection[LinkedObject]) -> bool:
    """Whether the channel has anything that only a blind has, in either direction."""
    return any(o.has_type(_MOVE | _STEP | _BLIND_CONTROL) for o in channel)


def of_blind_push_button(channel: Collection[LinkedObject]) -> bool:
    """Whether the channel is that of a push button for a blind for sure: it sends the stop, which
    tells no state, and receives no command."""
    return any(o.sends and o.has_type(_STEP) for o in channel) and not is_commanded(
        channel
    )


def is_move(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of up/down."""
    return obj.has_type(_MOVE)


def is_step(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of what stops a blind or turns its slats."""
    return obj.has_type(_STEP)


def is_switch(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of a switching command (a state may have it too)."""
    return obj.has_type(_SWITCH)


def is_dimming(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of dimming step by step."""
    return obj.has_type(_DIM)


def is_value(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of a percentage, as a brightness has."""
    return obj.has_type(_VALUE)


def is_switch_state(obj: LinkedObject) -> bool:
    """Whether its datapoint type is that of a state and of no command."""
    return obj.has_type(_SWITCH_STATE - _SWITCH)


def sends_switch(obj: LinkedObject, others: Collection[LinkedObject]) -> bool:
    """Whether it sends the switching command, as a push button does, and not a state: it cannot
    be read, or listens as well. ``others`` are those of its channel; it does not come after a
    command that receives (then it is an alarm, or an actuator's state). For an object in no
    channel they are all of the device, and none of them receives a command.

    One that listens as well may also be what shows the state (an LED, or what tells the push
    button what to send next). It is clear when it comes first and another one shows the state."""
    return is_switch(obj) and _sends_command(obj, others)


def sends_value(obj: LinkedObject, others: Collection[LinkedObject]) -> bool:
    """:func:`sends_switch` for a percentage: whether it sets the brightness."""
    return is_value(obj) and _sends_command(obj, others)


def _sends_command(obj: LinkedObject, others: Collection[LinkedObject]) -> bool:
    """See :func:`sends_switch`."""
    if not (obj.sends and (obj.write or obj.read is False)):
        return False
    # What receives a command, or may: old actuators have objects without an exact type.
    listening = [
        o
        for o in others
        if o.only_receives
        and (o.has_type(_COMMANDS) or parse_dpt(o.datapoint_type) in (None, (1, None)))
    ]
    if obj.channel_id is None:
        return not (listening or obj.write)
    if any(o.order < obj.order for o in listening):
        return False
    if obj.write:
        shown = any(o.has_type(_COMMANDS) for o in listening)
        return shown and first_command(others) is obj
    return True


def shows_state(obj: LinkedObject, channel: Collection[LinkedObject]) -> bool:
    """Whether it shows the state of what its ``channel``, that of a push button, switches. Not
    clear when more than one could: the other one may be a lock."""
    first = first_command(channel)
    return (
        obj.channel_id is not None
        and first is not None
        and sends_switch(first, channel)
        and _only_one(obj, channel, _SWITCH_STATE)
    )


def shows_value(obj: LinkedObject, channel: Collection[LinkedObject]) -> bool:
    """:func:`shows_state` for a percentage: whether it shows the brightness."""
    first = first_command(channel)
    return (
        obj.channel_id is not None
        and first is not None
        and (sends_switch(first, channel) or sends_value(first, channel))
        and _only_one(obj, channel, _VALUE)
    )


def _only_one(
    obj: LinkedObject,
    channel: Collection[LinkedObject],
    types: frozenset[tuple[int, int]],
) -> bool:
    """Whether it is the only one of the channel that shows something of ``types``."""
    return [o for o in channel if o.only_receives and o.has_type(types)] == [obj]


def push_button_use(
    obj: LinkedObject, channel: Collection[LinkedObject]
) -> Literal["command", "state"] | None:
    """What a switching object or percentage is for on the channel of a push button that is known
    to be one (:func:`of_push_button`), so that the read flag does not matter: the only one that
    sends is for the command, the only one that listens for the state."""
    types = _VALUE if is_value(obj) else _SWITCH_STATE
    if obj.sends:
        same = [o for o in channel if o.sends and o.has_type(types)]
        return "command" if same == [obj] else None
    return "state" if _only_one(obj, channel, types) else None


def may_be_load(obj: LinkedObject) -> bool:
    """Whether ``obj`` can be what commands a light or blind, whatever its channel is."""
    return bool(obj.links) and obj.only_receives and obj.has_type(_COMMANDS)


def detect_loads(
    objects: Iterable[LinkedObject], central: Collection[int] = ()
) -> list[DetectedLoad]:
    """The lights and blinds on the channels of ``objects``, which are all of each channel, also
    those without links. ``central`` are the group addresses
    marked as central ones. Objects in no channel give none: they are those of the whole device,
    and nothing says which of them belong together. They only tell which addresses are in use."""
    objects = list(objects)
    grouped: dict[tuple[int, str], list[LinkedObject]] = {}
    for obj in objects:
        if obj.channel_id is not None:
            grouped.setdefault((obj.device_id, obj.channel_id), []).append(obj)
    channels = [
        found
        for (device_id, channel_id), members in grouped.items()
        if (
            found := _channel(
                device_id, channel_id, sorted(members, key=lambda o: o.order)
            )
        )
    ]
    # The channels each group address commands.
    commanded: Counter[int] = Counter(
        ga
        for channel in channels
        for ga in {ga for _role, obj in channel.commands for ga, _dpt, _s in obj.links}
    )
    states: dict[int, set[int]] = {}
    # The channels that tell a state, by the group addresses that command them.
    actuators: dict[int, set[int]] = {}
    for index, channel in enumerate(channels):
        for _role, ga in channel.states:
            states.setdefault(ga, set()).add(index)
        if channel.states:
            for _role, obj in channel.commands:
                for ga, _dpt, _sends in obj.links:
                    actuators.setdefault(ga, set()).add(index)

    # The objects linked with each group address.
    linked: dict[int, list[LinkedObject]] = {}
    for obj in objects:
        for ga, _dpt, _sends in obj.links:
            linked.setdefault(ga, []).append(obj)
    actuator_channels = {(c.device_id, c.channel_id) for c in channels}

    def only_for(obj: LinkedObject, ga: int, sent: frozenset[tuple[int, int]]) -> bool:
        """Whether push buttons, or others that send such a command, command ``obj`` on ``ga``,
        and nothing else is linked with it."""
        others = [other for other in linked[ga] if other is not obj]
        return bool(others) and all(
            other.sends
            and other.sending_address == ga
            # Not one that tells a state.
            and (other.write or other.read is False)
            and (other.device_id, other.channel_id) not in actuator_channels
            and other.has_type(sent)
            for other in others
        )

    def own_address(role: str, obj: LinkedObject) -> int | None:
        """The group address of the load itself among those the object listens to: the one that
        commands the fewest channels, the first of equal ones. If nothing else is linked with
        that, it may be unused: then one that push buttons use for this object alone."""
        own = [
            ga
            for ga, _dpt, _sends in sorted(obj.links, key=lambda link: not link[2])
            if ga not in central and commanded[ga] < CENTRAL_MIN_CHANNELS
        ]
        if not own:
            return None
        first = min(own, key=lambda ga: commanded[ga])
        if len(linked[first]) > 1:
            return first
        return next((ga for ga in own if only_for(obj, ga, _SENT_FOR[role])), first)

    loads: dict[int, DetectedLoad] = {}
    for index, channel in enumerate(channels):
        roles: dict[int, str] = {}
        first = own_address(*channel.commands[0])
        for role, obj in channel.commands:
            ga = own_address(role, obj)
            if ga is not None:
                roles.setdefault(ga, role)
        # A channel whose first command is only a central one has no address of its own. One that
        # tells no state and listens to that of another channel shows it (an LED).
        if first is None or (
            not channel.states
            and any(states.get(ga, set[int]()) - {index} for ga in roles)
        ):
            continue
        # What seems to be a state commands an actuator: the output of a presence detector.
        if any(index not in actuators.get(ga, {index}) for _role, ga in channel.states):
            continue
        commands = frozenset(roles)
        for role, ga in channel.states:
            roles.setdefault(ga, role)
        load = DetectedLoad(
            channel.device_id,
            channel.channel_id,
            channel.function_type,
            tuple(roles.items()),
            commands,
        )
        # Channels switched together are one function: the one that knows most about it.
        known = loads.get(first)
        if known is None or len(load.group_addresses) > len(known.group_addresses):
            loads[first] = load
    return list(loads.values())
