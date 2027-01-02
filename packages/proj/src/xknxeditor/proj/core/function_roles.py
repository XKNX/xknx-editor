"""The roles of the group addresses of a building function, from its type.

Each KNX function type has function points (``knx_master.xml``, master data version 308): the
role a group address has in a function of that type (the ``Name`` of the point's
``DatapointRole``) and the datapoint type it carries, in their order. A function's
``<GroupAddressRef>`` names its role in ``@Role``.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

# Function type -> (role, datapoint type) of each function point, in the master data's order.
FUNCTION_POINTS: dict[str, tuple[tuple[str, str], ...]] = {
    "FT-0": (),
    "FT-1": (("SwitchOnOff", "DPST-1-1"), ("InfoOnOff", "DPST-1-1")),
    "FT-2": (
        ("SwitchOnOff", "DPST-1-1"),
        ("DimmingControl", "DPST-3-7"),
        ("InfoDimmingValue", "DPST-5-1"),
        ("InfoOnOff", "DPST-1-1"),
    ),
    "FT-3": (
        ("MoveUpDown", "DPST-1-8"),
        ("StopStepUpDown", "DPST-1-7"),
        ("WindAlarm", "DPST-1-5"),
        ("RainAlarm", "DPST-1-5"),
    ),
    "FT-4": (
        ("TempRoom", "DPST-9-1"),
        ("TempRoomSetpoint", "DPST-9-1"),
        ("ValvePosition", "DPST-5-1"),
        ("HVACMode", "DPST-20-102"),
        ("WindowStatus", "DPST-1-19"),
    ),
    "FT-5": (
        ("TempRoom", "DPST-9-1"),
        ("TempRoomSetpoint", "DPST-9-1"),
        ("ValvePosition", "DPST-5-1"),
        ("HVACMode", "DPST-20-102"),
        ("WindowStatus", "DPST-1-19"),
    ),
    "FT-6": (
        ("SwitchOnOff", "DPST-1-1"),
        ("DimmingControl", "DPST-3-7"),
        ("DimmingValue", "DPST-5-1"),
        ("InfoOnOff", "DPST-1-1"),
        ("InfoDimmingValue", "DPST-5-1"),
    ),
    "FT-7": (
        ("MoveUpDown", "DPST-1-8"),
        ("StopStepUpDown", "DPST-1-7"),
        ("WindAlarm", "DPST-1-5"),
        ("RainAlarm", "DPST-1-5"),
        ("CurrentAbsolutePositionBlindsPercentage", "DPST-5-1"),
        ("CurrentAbsolutePositionSlatPercentage", "DPST-5-1"),
    ),
    "FT-8": (
        ("TempRoom", "DPST-9-1"),
        ("TempRoomSetpoint", "DPST-9-1"),
        ("ValveSwitch", "DPST-1-1"),
        ("HVACMode", "DPST-20-102"),
        ("WindowStatus", "DPST-1-19"),
    ),
    "FT-9": (
        ("TempRoom", "DPST-9-1"),
        ("TempRoomSetpoint", "DPST-9-1"),
        ("ValvePosition", "DPST-5-1"),
        ("HVACMode", "DPST-20-102"),
        ("WindowStatus", "DPST-1-19"),
    ),
    "FT-10": (("SwitchOnOff", "DPST-1-1"), ("InfoOnOff", "DPST-1-1")),
}

# The datapoint type of a state, which no command has.
STATE_TYPE = "DPST-1-11"
_STATE_ROLE = "InfoOnOff"


def _main_type(datapoint_type: str) -> str:
    """The main type of ``DPST-1-1`` or ``DPT-1``: ``1``; "" for anything else."""
    parts = datapoint_type.split("-")
    return parts[1] if len(parts) >= 2 and parts[0] in ("DPT", "DPST") else ""


def function_roles(
    function_type: str | None, links: Sequence[tuple[str, str | None]]
) -> list[str]:
    """The role of each group address linked with a function of ``function_type``; ``links``
    are each one's stored role and its group address's datapoint type, in their order.

    A stored role of the type stays. Then a state (1.011) gets the role of the on/off state, if
    the type has one, and never that of a command. Every other link gets the first function
    point not taken yet that carries its datapoint type, else one of the same main type; a group address
    without a datapoint type gets the first point not taken yet. "" when no point is left, and
    for a type without points (custom) or not known, the stored roles as they are."""
    points = FUNCTION_POINTS.get(function_type or "")
    if not points:
        return [role for role, _dpt in links]
    names = {name for name, _dpt in points}
    roles = [role if role in names else "" for role, _dpt in links]
    taken = {role for role in roles if role}

    def first(exact: str | None = None, main: str | None = None) -> str:
        """The first point not taken yet (of the datapoint type ``exact``, of the main type
        ``main``)."""
        for name, point_dpt in points:
            if name in taken or exact not in (None, point_dpt):
                continue
            if main is not None and _main_type(point_dpt) != main:
                continue
            return name
        return ""

    states = {
        index
        for index, (_role, dpt) in enumerate(links)
        if not roles[index] and dpt == STATE_TYPE and _STATE_ROLE in names
    }
    if states and _STATE_ROLE not in taken:
        roles[min(states)] = _STATE_ROLE
        taken.add(_STATE_ROLE)
    for index, (_role, dpt) in enumerate(links):
        if roles[index] or index in states:
            continue
        if dpt:
            main = _main_type(dpt)
            role = first(exact=dpt) or (first(main=main) if main else "")
        else:
            role = first()
        roles[index] = role
        if role:
            taken.add(role)
    return roles


@dataclass(frozen=True, slots=True)
class LinkRole:
    """What a group address is for in its function: its role ("" for none), and whether that is
    certain. If not, ``role`` is a guess and ``possible`` has every role it could have."""

    role: str
    certain: bool
    possible: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _Fit:
    """The roles a link can have by its datapoint type and its group objects. ``exact`` when they
    name them, ``sure`` when at least nothing speaks against them (a main type alone)."""

    roles: frozenset[str]
    exact: bool
    sure: bool


def _fit(
    points: Sequence[tuple[str, str]], dpt: str | None, told: Collection[str]
) -> _Fit:
    every = frozenset(name for name, _dpt in points)
    main = _main_type(dpt or "")
    if not main:
        fit = _Fit(every, exact=False, sure=False)
    elif same := frozenset(name for name, point_dpt in points if point_dpt == dpt):
        fit = _Fit(same, exact=True, sure=True)
    elif dpt == STATE_TYPE and _STATE_ROLE in every:
        fit = _Fit(frozenset({_STATE_ROLE}), exact=True, sure=True)
    else:
        # Another subtype can be anything of the main type, or nothing of the function.
        fit = _Fit(
            frozenset(name for name, d in points if _main_type(d) == main),
            exact=False,
            sure=(dpt or "").startswith("DPT-"),
        )
    if not told:
        return fit
    if len(told) == 1 and (both := fit.roles.intersection(told)):
        return _Fit(both, exact=True, sure=True)
    # The group objects contradict each other or the datapoint type.
    return _Fit(fit.roles, exact=False, sure=False)


def link_roles(
    function_type: str | None,
    links: Sequence[tuple[str, str | None]],
    told: Sequence[Collection[str]] | None = None,
) -> list[LinkRole]:
    """The roles of ``links`` (as for :func:`function_roles`), and which of them are certain:

    - a stored one of the type,
    - the only one left that the datapoint type fits, if no other link could have it as well,
    - the one its group objects tell: ``told`` has the roles they give each link (see
      :func:`.function_preview.told_roles`).

    The order of the links never makes one certain. All others are guessed as
    :func:`function_roles` does, from the roles that are left."""
    points = FUNCTION_POINTS.get(function_type or "")
    if not points:
        return [LinkRole(role, certain=True) for role, _dpt in links]
    names = {name for name, _dpt in points}
    found = {index: role for index, (role, _dpt) in enumerate(links) if role in names}
    fits = {
        index: _fit(points, dpt, told[index] if told is not None else ())
        for index, (_role, dpt) in enumerate(links)
        if index not in found
    }

    def left(index: int) -> frozenset[str]:
        return fits[index].roles.difference(found.values())

    def named(index: int) -> bool:
        """Whether it can have one role only, whatever the other links are."""
        return fits[index].exact and len(fits[index].roles) == 1

    def is_certain(index: int, role: str) -> bool:
        return not any(
            role in left(other) and (named(other) or not named(index))
            for other in fits
            if other != index and other not in found
        )

    while True:
        # All at once, so that the order does not matter.
        settled: dict[int, str] = {}
        for index, fit in fits.items():
            if index in found or not fit.sure or len(roles := left(index)) != 1:
                continue
            (role,) = roles
            if is_certain(index, role):
                settled[index] = role
        if not settled:
            break
        found.update(settled)

    open_links = [index for index in fits if index not in found and left(index)]
    guessed = function_roles(
        function_type,
        [
            *((role, None) for role in found.values()),
            *(("", links[index][1]) for index in open_links),
        ],
    )[len(found) :]
    result = {index: LinkRole(role, certain=True) for index, role in found.items()}
    for index, role in zip(open_links, guessed, strict=True):
        possible = left(index).union({role} if role else ())
        result[index] = LinkRole(role, certain=False, possible=possible)
    # Those whose roles others have for certain are not used.
    return [
        result.get(index, LinkRole("", certain=True)) for index in range(len(links))
    ]
