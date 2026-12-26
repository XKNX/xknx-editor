"""What a building function made from chosen group objects would be: its group addresses, new or
reused, the links and what stands in the way. Only looks, and works on plain data.

Each object gets the role of a function point (see :mod:`.function_roles`) from its flags, its
datapoint type and its channel, by the rules of :mod:`.function_detect`. Where they fit more than
one role, the object gets none and the caller has to say it. The group address of a role is the
one its objects are linked with already, else a new one.

The switchable light (``FT-1``) only so far. Another type needs the rules for its roles in
``_role`` and what fits them in ``_fits``.

Not checked: KNX Secure, and whether a device is being programmed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from xknxeditor.proj.core.function_detect import (
    CENTRAL_MIN_CHANNELS,
    FT_SWITCH,
    LinkedObject,
    actuator_roles,
    is_switch,
    is_switch_state,
    parse_dpt,
    sends_switch,
    shows_state,
)
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS

_COMMAND = "SwitchOnOff"
_STATE = "InfoOnOff"
_ONE_BIT = "1 Bit"
# The datapoint types a group address may have for each role; one without a type fits as well.
_ADDRESS_TYPES = {
    _COMMAND: frozenset({(1, None), (1, 1)}),
    _STATE: frozenset({(1, None), (1, 1), (1, 11)}),
}


@dataclass(frozen=True, slots=True)
class ChosenObject:
    """A group object for the function; ``role`` when the caller says what it is for."""

    com_object_id: int
    role: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionRequest:
    """What the function is to be made of. Its name is also that of a new group address for the
    command, ``state_name`` that of one for the state ("": from the name)."""

    function_type: str
    name: str
    chosen: tuple[ChosenObject, ...]
    space_id: int
    # The group new group addresses go into, but those of the roles in ``group_range_ids``.
    group_range_id: int
    state_name: str = ""
    # The group address (its id) to take for a role where several fit. One that does not is
    # ignored.
    addresses: tuple[tuple[str, int], ...] = ()
    # The group for the new group address of a role, where it is another one.
    group_range_ids: tuple[tuple[str, int], ...] = ()

    def group_range_of(self, role: str) -> int:
        """The group a new group address of ``role`` goes into."""
        return dict(self.group_range_ids).get(role, self.group_range_id)


@dataclass(frozen=True, slots=True)
class KnownAddress:
    """A group address of the project one of the objects is linked with."""

    address: int
    name: str
    datapoint_type: str | None
    # Marked as central.
    central: bool
    # How many group objects are switched on it, one when only chosen ones are. Those of a device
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


def _type_text(dpt: str | None) -> str:
    """``DPST-1-1`` as ``1.001``."""
    main, sub = parse_dpt(dpt) or (0, None)
    return f"{main}.xxx" if sub is None else f"{main}.{sub:03}"


def _typed(obj: LinkedObject, size: str) -> LinkedObject:
    """The object with its datapoint type only, or that of the group address it sends on where it
    has no exact one and that carries as much. That the two differ is told of the address."""
    own = obj.datapoint_type
    parsed = parse_dpt(own)
    sent = next((dpt for _ga, dpt, sends in obj.links if sends), None)
    linked = parse_dpt(sent)
    if linked is not None and (
        (parsed is None and (not size or (size == _ONE_BIT) == (linked[0] == 1)))
        or parsed == (linked[0], None)
    ):
        own = sent
    return replace(
        obj,
        datapoint_type=own,
        links=tuple((ga, None, sends) for ga, _dpt, sends in obj.links),
    )


def _fits(obj: LinkedObject, size: str) -> bool:
    """Whether it carries one bit, as far as that is known."""
    parsed = parse_dpt(obj.datapoint_type)
    return parsed[0] == 1 if parsed is not None else size in ("", _ONE_BIT)


def _role(
    number: int, objects: Mapping[int, LinkedObject], chosen: Iterable[int]
) -> tuple[str | None, Why, str]:
    """The role of the object ``number`` of a switchable light and why, None when not clear."""
    obj = objects[number]
    if None in (obj.communication, obj.read, obj.write, obj.transmit):
        return None, "unclear_role", "its flags are not known"
    typed = (
        f"its datapoint type is {_type_text(obj.datapoint_type)}"
        if parse_dpt(obj.datapoint_type)
        else "it has no datapoint type"
    )
    if is_switch_state(obj):
        if obj.sends and obj.write:
            return (
                None,
                "unclear_role",
                f"{typed}, that of a state, but it both sends and listens",
            )
        does = "sends" if obj.sends else "only listens"
        return _STATE, "state_type", f"{typed}, that of a state, and it {does}"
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


def new_state_name(request: FunctionRequest) -> str:
    """The name of a new group address for the state."""
    return request.state_name.strip() or f"{request.name.strip()} Status"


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
            number: _typed(obj, sizes.get(number, ""))
            for number, obj in objects.items()
        }
        self.known = addresses
        self.use = dict(request.addresses)
        self.points: list[PreviewPoint] = []
        self.roles: dict[int, str | None] = {}
        self.reasons: dict[int, tuple[Why, str]] = {}
        # The group addresses that switch the light, once they are known.
        self._commands: set[int] = set()
        self._central: dict[int, list[int]] = {}
        self._other_type: dict[int, list[int]] = {}
        self._find_roles(request.chosen, sizes)

    def point(
        self,
        code: str,
        message: str,
        *,
        blocking: bool = False,
        objects: Iterable[int] = (),
        addresses: Iterable[int] = (),
        groups: Iterable[int] = (),
    ) -> None:
        self.points.append(
            PreviewPoint(
                code,
                message,
                blocking,
                tuple(objects),
                tuple(addresses),
                tuple(groups),
            )
        )

    def _find_roles(
        self, chosen: Sequence[ChosenObject], sizes: Mapping[int, str]
    ) -> None:
        wrong: dict[int, str] = {}
        idle: list[int] = []
        for number in (c.com_object_id for c in chosen):
            obj = self.objects[number]
            if not _fits(obj, sizes.get(number, "")):
                dpt = obj.datapoint_type
                wrong[number] = _type_text(dpt) if parse_dpt(dpt) else sizes[number]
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
                role, why, reason = (
                    None,
                    "wrong_type",
                    f"it has {wrong[number]}, not one bit",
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
                role, why, reason = _role(number, self.objects, usable)
                if role is None:
                    unclear.append(number)
            self.roles[number], self.reasons[number] = role, (why, reason)
        if wrong:
            self.point(
                "wrong_type",
                "A switchable light has objects of one bit only, not "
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
                "the state (see its reason); pass its role if it belongs to the light",
                blocking=True,
                objects=unclear,
            )

    def of(self, role: str) -> list[int]:
        return [number for number, found in self.roles.items() if found == role]

    def _sends(self, role: str, number: int) -> bool:
        """Whether the object sends what ``role`` is about: one for the state that listens as well
        shows it, as an LED or a push button does."""
        obj = self.objects[number]
        return obj.sends and not (role == _STATE and obj.write)

    def _own(self, role: str, number: int) -> list[int]:
        """The group addresses of the object that may be that of ``role``: of one that sends, the
        one it sends on, since it only listens to the others."""
        obj = self.objects[number]
        linked = [ga for ga, _dpt, _sends in obj.links]
        found: list[int] = []
        for ga in dict.fromkeys(linked):
            known = self.known[ga]
            if known.central or (
                role == _COMMAND and known.listeners >= CENTRAL_MIN_CHANNELS
            ):
                self._central.setdefault(ga, []).append(number)
            elif self._sends(role, number) and ga != obj.sending_address:
                continue
            elif (
                known.datapoint_type
                and parse_dpt(known.datapoint_type) not in _ADDRESS_TYPES[role]
            ):
                self._other_type.setdefault(ga, []).append(number)
            else:
                found.append(ga)
        return found

    def reusable(self, role: str) -> list[int]:
        """The group addresses that fit: the one all linked objects of the role have, else each."""
        own = [self._own(role, n) for n in self.of(role)]
        if role == _STATE and self._commands.isdisjoint(
            self.objects[n].sending_address
            for n in self.of(role)
            if self._sends(role, n)
        ):
            # What shows the state may listen to a command as well, that of all lamps too.
            own = [[ga for ga in found if ga not in self._commands] for found in own]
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
        if role == _COMMAND:
            self._commands = set(fitting).union(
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
            )
            return PlannedAddress(
                role, "open", None, None, "", dpt, candidates=candidates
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
            )
        if same := taken_names.get(name):
            self.point(
                "name_in_use",
                f"The project has a group address named {name!r} already",
                addresses=same,
            )
        return PlannedAddress(role, "new", None, None, name, dpt)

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
                "A central group address, or one that switches many: not that of this light",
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
                "Command and state have the same group address",
                blocking=True,
                addresses=set(ids),
            )
        commands, states = self.of(_COMMAND), self.of(_STATE)
        senders = [n for n in states if self._sends(_STATE, n)]
        if len(senders) > 1:
            self.point(
                "several_states",
                "Several objects tell the state on one group address; choose one of them",
                blocking=True,
                objects=senders,
            )
        for address in planned:
            ga = address.group_address_id
            added = [
                link.com_object_id
                for link in links
                if link.role == address.role == _STATE
                and link.action != "keep"
                and self._sends(_STATE, link.com_object_id)
            ]
            if ga is not None and added and self.known[ga].other_sender:
                self.point(
                    "several_states",
                    "Another object sends on the group address of the state already",
                    blocking=True,
                    objects=added,
                    addresses=[ga],
                )
            elif ga is not None and added and self.known[ga].others:
                self.point(
                    "shared_state",
                    "Other objects are linked with this group address too. Check that it is that "
                    "of the state: what it switches, the state would switch",
                    objects=added,
                    addresses=[ga],
                )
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
                    f"({_type_text(address.datapoint_type)})",
                    objects=other,
                )
        # Only of interest once the role of every object is known.
        if None in self.roles.values():
            return
        if not commands:
            self.point(
                "no_switching", "None of the objects is for the command", blocking=True
            )
        else:
            if not any(self.objects[n].only_receives for n in commands):
                self.point("nothing_switched", "None of the objects is switched")
            if not any(self.objects[n].sends for n in commands):
                self.point("no_command_sent", "None of the objects sends the command")
        if not states:
            self.point("no_state", "None of the objects is for the state")
        elif not any(self.objects[n].sends for n in states):
            # A group address of the project may get it from another object.
            new = any(a.role == _STATE and a.origin == "new" for a in planned)
            self.point(
                "state_not_sent", "None of the objects tells the state", blocking=new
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
    if function_type != FT_SWITCH:
        raise ValueError(f"A function of type {function_type} cannot be previewed yet")
    name = request.name.strip()
    if not name:
        raise ValueError("The function needs a name")
    if not chosen:
        raise ValueError("Choose at least one group object")
    if len({c.com_object_id for c in chosen}) < len(chosen):
        raise ValueError("A group object is chosen more than once")
    points = FUNCTION_POINTS[function_type]
    known_roles = {role for role, _dpt in points}
    for wanted in chosen:
        if wanted.role is not None and wanted.role not in known_roles:
            raise ValueError(
                f"A function of type {function_type} has no role {wanted.role!r}"
            )
    found = _Preview(request, objects, addresses, sizes or {})
    names = {_COMMAND: name, _STATE: new_state_name(request)}
    planned = found.placed(
        [
            found.address(role, names[role], dpt, taken_names or {})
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
