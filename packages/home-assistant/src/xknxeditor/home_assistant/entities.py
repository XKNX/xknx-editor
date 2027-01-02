"""Home Assistant entities for the project's building functions.

A building function sits in a room and names the role of each of its group addresses (its
function points, see :mod:`xknxeditor.proj.core.function_roles`). That is what an entity of Home
Assistant's KNX integration needs: a switchable light becomes a light with its switching
address, a dimmable one a light with its brightness, sun protection a cover, heating a climate
entity with its room temperature and setpoint, a switch a switch.
A role that is not certain (see :func:`~xknxeditor.proj.core.function_roles.link_roles`) is only a
guess: such an entity is shown, but nothing is done for it unless the user chooses it.
The entity gets the function's name and the area its room became (see :mod:`.areas`).

Whether Home Assistant takes a configuration is for Home Assistant to say: the integration checks
each candidate with the KNX integration's own validation before it is offered.

A KNX integration that suggests entities for the building functions of the project it holds
knows its platforms better: while it holds the open project, its suggestions are the candidates
(:func:`suggestion_candidates`). This mapping is for older KNX integrations, and for the
functions such a KNX integration suggests nothing for, so an entity created for one stays linked.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from xknxeditor.proj.core.function_roles import (
    FUNCTION_POINTS,
    STATE_TYPE,
    LinkRole,
    function_roles,
    link_roles,
)
from xknxeditor.proj.core.service import (
    FunctionGroupAddressInfo,
    FunctionInfo,
    SpaceInfo,
)


@dataclass(frozen=True)
class _Kind:
    """The entity of a function type: its platform, and the configuration of each role: (config
    key, "write" or "state"); a key with dots is one of a part of the configuration
    ("target_temperature.ga_temperature_target"). A role not in ``roles`` is not used. The
    roles in ``required`` all have to be there; the first one is the address the entity is known
    by (an entity using it exists already)."""

    platform: str
    roles: tuple[tuple[str, str, str], ...]
    required: tuple[str, ...]


_SWITCH = (("SwitchOnOff", "ga_switch", "write"), ("InfoOnOff", "ga_switch", "state"))
_LIGHT = _Kind("light", _SWITCH, ("SwitchOnOff",))
_COVER_ROLES = (
    ("MoveUpDown", "ga_up_down", "write"),
    ("StopStepUpDown", "ga_step", "write"),
)
# Heating: the room temperature and its setpoint (an absolute temperature, which Home Assistant
# writes and reads back on the same address), with the valve and the operating mode where the
# function has them.
_HEATING_ROLES = (
    ("TempRoomSetpoint", "target_temperature.ga_temperature_target", "write"),
    ("TempRoomSetpoint", "target_temperature.ga_temperature_target", "state"),
    ("TempRoom", "ga_temperature_current", "state"),
    ("HVACMode", "ga_operation_mode", "write"),
    ("HVACMode", "ga_operation_mode", "state"),
)
_CLIMATE_REQUIRED = ("TempRoomSetpoint", "TempRoom")
_TYPES: dict[str, _Kind] = {
    # Switchable light.
    "FT-1": _LIGHT,
    # Dimmable light: its dimming (relative) is not Home Assistant's brightness.
    "FT-2": _LIGHT,
    # Dimmable light with an absolute value.
    "FT-6": _Kind(
        "light",
        (
            *_SWITCH,
            ("DimmingValue", "ga_brightness", "write"),
            ("InfoDimmingValue", "ga_brightness", "state"),
        ),
        ("SwitchOnOff",),
    ),
    # Sun protection.
    "FT-3": _Kind("cover", _COVER_ROLES, ("MoveUpDown",)),
    "FT-7": _Kind(
        "cover",
        (
            *_COVER_ROLES,
            ("CurrentAbsolutePositionBlindsPercentage", "ga_position_state", "state"),
            ("CurrentAbsolutePositionSlatPercentage", "ga_angle", "state"),
        ),
        ("MoveUpDown",),
    ),
    # Heating (radiator, floor, and with a continuous variable): the valve's position. With a
    # switching variable: the valve's switching, as whether the room is being heated.
    "FT-4": _Kind(
        "climate",
        (*_HEATING_ROLES, ("ValvePosition", "ga_valve", "state")),
        _CLIMATE_REQUIRED,
    ),
    "FT-5": _Kind(
        "climate",
        (*_HEATING_ROLES, ("ValvePosition", "ga_valve", "state")),
        _CLIMATE_REQUIRED,
    ),
    "FT-8": _Kind(
        "climate",
        (*_HEATING_ROLES, ("ValveSwitch", "ga_active", "state")),
        _CLIMATE_REQUIRED,
    ),
    "FT-9": _Kind(
        "climate",
        (*_HEATING_ROLES, ("ValvePosition", "ga_valve", "state")),
        _CLIMATE_REQUIRED,
    ),
    # Switch.
    "FT-10": _Kind("switch", _SWITCH, ("SwitchOnOff",)),
}


# The sources of candidates.
SOURCE_EDITOR = "editor"
SOURCE_HOME_ASSISTANT = "home_assistant"


@dataclass(frozen=True)
class AddressUse:
    """What an entity uses a group address of its function for."""

    # As printed.
    address: str
    # A role of KNX, for others of the KNX integration's suggestions the key of its configuration;
    # "" when it is not used.
    role: str
    # Whether that is certain; if not, it is a guess.
    certain: bool = True


@dataclass(frozen=True)
class EntityCandidate:
    """A building function and the entity it becomes."""

    key: str
    function_id: int
    name: str
    platform: str
    # The ``knx`` part of the entity's configuration (group addresses as printed).
    knx: dict[str, Any]
    # The group addresses it uses, as printed.
    group_addresses: tuple[str, ...]
    # Where the function is in the buildings, and its space (for the area).
    path: str
    space_id: int
    # The group address it is known by (raw; see main_address): an entity using it exists already.
    main_raw: int | None = None
    # The ids of the group addresses it uses (their devices are the ones to download).
    group_address_ids: tuple[int, ...] = ()
    # Who made it: the editor's own mapping, or Home Assistant's KNX integration.
    source: str = SOURCE_EDITOR
    # What of the function the KNX integration could not use (its suggestions only).
    unmatched: tuple[str, ...] = ()
    # What each group address is used for, and whether the entity would be another one if a guess
    # among them is wrong.
    uses: tuple[AddressUse, ...] = ()
    unclear_roles: bool = False


@dataclass(frozen=True)
class FunctionWithoutEntity:
    """A building function that becomes no entity, and why: there is none for its type, or
    ``missing`` has the roles it needs and has no group address for."""

    key: str
    function_id: int
    path: str
    function_type: str
    missing: tuple[str, ...]
    uses: tuple[AddressUse, ...]


# Gives a group address's datapoint type and raw address by its id (None: not there).
type Lookup = Callable[[int], tuple[str | None, int] | None]
# The roles the linked group objects tell, by function and group address (their ids).
type ToldRoles = Mapping[int, Mapping[int, frozenset[str]]]


def function_key(project_guid: str, function_id: int) -> str:
    return f"{project_guid}:function:{function_id}"


def _typed_links(
    function: FunctionInfo, lookup: Lookup
) -> list[tuple[str, str | None]]:
    """The stored role and the datapoint type of each group address of ``function``."""
    known = [lookup(link.group_address_id) for link in function.group_addresses]
    return [
        (link.role, k[0] if k else None)
        for link, k in zip(function.group_addresses, known, strict=True)
    ]


def _link_roles(
    function: FunctionInfo, lookup: Lookup, told: ToldRoles
) -> list[LinkRole]:
    own = told.get(function.id, {})
    return link_roles(
        function.function_type,
        _typed_links(function, lookup),
        [own.get(link.group_address_id, ()) for link in function.group_addresses],
    )


def _uses(
    function: FunctionInfo, roles: Sequence[LinkRole], kind: _Kind | None
) -> tuple[AddressUse, ...]:
    """What an entity of ``kind`` uses the group addresses of ``function`` for. Of several with the
    same role the first one counts."""
    wanted = {role for role, _key, _slot in kind.roles} if kind else set[str]()
    found: list[AddressUse] = []
    for link, role in zip(function.group_addresses, roles, strict=True):
        used = role.role if role.role in wanted else ""
        wanted.discard(used)
        # Not used is certain only where it could not be used either.
        certain = role.certain or not (used or role.possible & wanted)
        found.append(AddressUse(link.text, used, certain))
    return tuple(found)


def _candidate(
    function: FunctionInfo,
    space: SpaceInfo,
    path: str,
    project_guid: str,
    lookup: Lookup,
    told: ToldRoles,
) -> EntityCandidate | None:
    kind = _TYPES.get(function.function_type)
    if kind is None:
        return None
    roles = kind.roles
    named = _link_roles(function, lookup, told)
    # Of several addresses with the same role the first one counts, as in the KNX integration's
    # suggestions; the others are not used.
    by_role: dict[str, tuple[FunctionGroupAddressInfo, int | None]] = {}
    for link, found in zip(function.group_addresses, named, strict=True):
        if found.role:
            k = lookup(link.group_address_id)
            by_role.setdefault(found.role, (link, k[1] if k else None))
    if any(role not in by_role for role in kind.required):
        return None
    uses = _uses(function, named, kind)
    knx: dict[str, Any] = {}
    # Printed address -> id.
    used: dict[str, int] = {}
    for role, key, slot in roles:
        if (used_link := by_role.get(role)) is not None:
            address = used_link[0].text
            *parts, name = key.split(".")
            part = knx
            for step in parts:
                part = part.setdefault(step, {})
            part.setdefault(name, {"write": None, "state": None, "passive": []})[
                slot
            ] = address
            used[address] = used_link[0].group_address_id
    return EntityCandidate(
        key=function_key(project_guid, function.id),
        function_id=function.id,
        name=function.name,
        platform=kind.platform,
        knx=knx,
        group_addresses=tuple(used),
        path=f"{path} / {function.name}",
        space_id=space.id,
        main_raw=by_role[kind.required[0]][1],
        group_address_ids=tuple(used.values()),
        uses=uses,
        unclear_roles=any(not use.certain for use in uses),
    )


def functions_without_entity(
    tree: Sequence[SpaceInfo],
    project_guid: str,
    lookup: Lookup,
    candidates: Sequence[EntityCandidate],
    told: ToldRoles | None = None,
) -> list[FunctionWithoutEntity]:
    """The building functions of ``tree`` that are none of ``candidates``, in tree order."""
    known = {candidate.function_id for candidate in candidates}
    found: list[FunctionWithoutEntity] = []
    for function, _space, path in _functions(tree):
        if function.id in known:
            continue
        kind = _TYPES.get(function.function_type)
        roles = _link_roles(function, lookup, told or {})
        there = {role.role for role in roles}
        order = [role for role, _dpt in FUNCTION_POINTS.get(function.function_type, ())]
        found.append(
            FunctionWithoutEntity(
                key=function_key(project_guid, function.id),
                function_id=function.id,
                path=f"{path} / {function.name}",
                function_type=function.function_type,
                missing=tuple(
                    role
                    for role in order
                    if kind is not None and role in kind.required and role not in there
                ),
                uses=_uses(function, roles, kind),
            )
        )
    return found


def could_have_entity(
    tree: Sequence[SpaceInfo], project_guid: str, lookup: Lookup
) -> set[str]:
    """The keys of the functions that have the addresses for an entity if their roles are only
    guessed, which was enough for one in earlier versions of the editor."""
    found: set[str] = set()
    for function, _space, _path in _functions(tree):
        kind = _TYPES.get(function.function_type)
        if kind is None:
            continue
        # Earlier versions took a state for any address of its main type.
        links = [
            (role, "DPT-1" if dpt == STATE_TYPE else dpt)
            for role, dpt in _typed_links(function, lookup)
        ]
        guessed = function_roles(function.function_type, links)
        if all(role in guessed for role in kind.required):
            found.add(function_key(project_guid, function.id))
    return found


def _functions(
    tree: Sequence[SpaceInfo], above: tuple[str, ...] = ()
) -> Iterator[tuple[FunctionInfo, SpaceInfo, str]]:
    """Each function of ``tree`` in tree order, with its space and the path of that."""
    for space in tree:
        here = (*above, space.name)
        for function in space.functions:
            yield function, space, " / ".join(here)
        yield from _functions(space.children, here)


def addresses_differ(
    wanted: Mapping[str, Any], current: Mapping[str, Any] | None
) -> bool:
    """Whether the group addresses of an entity's stored configuration (``current``) are others
    than its function's now (``wanted``): those it writes to and reads its state from, of each
    key the function sets, also in a part of the configuration (keys added in Home Assistant stay
    as they are)."""
    if current is None:
        return False
    for key, want in wanted.items():
        have: object = current.get(key)
        stored: Mapping[str, Any] = (
            cast("Mapping[str, Any]", have) if isinstance(have, Mapping) else {}
        )
        if not isinstance(want, Mapping):
            continue
        part = cast("Mapping[str, Any]", want)
        if _is_group_address(part):
            if any(part.get(slot) != stored.get(slot) for slot in ("write", "state")):
                return True
        elif addresses_differ(part, stored):
            return True
    return False


def addresses_written(config: Mapping[str, Any]) -> list[str]:
    """The group addresses (as printed) an entity's configuration writes to, in its order."""
    found: list[str] = []
    for value in config.values():
        if not isinstance(value, Mapping):
            continue
        part = cast("Mapping[str, Any]", value)
        if not _is_group_address(part):
            found += addresses_written(part)
        elif isinstance(address := part.get("write"), str):
            found.append(address)
    return found


# The parts of an entity's configuration with the address it is known by, the first one there is.
_MAIN_PARTS = ("ga_switch", "ga_up_down", "target_temperature")


def main_address(candidate: EntityCandidate) -> str | None:
    """The group address (as printed) the entity of ``candidate`` is known by: the one it
    switches, moves or sets the temperature with, else the first one it writes to. Not the first
    of its ``group_addresses``: the KNX integration sorts those of its suggestions as text."""
    return _main_address(candidate.knx)


def _main_address(knx: Mapping[str, Any]) -> str | None:
    parts = ({part: knx[part]} for part in _MAIN_PARTS if part in knx)
    for config in (*parts, knx):
        if written := addresses_written(config):
            return written[0]
    return None


def _is_group_address(config: Mapping[str, Any]) -> bool:
    """Whether ``config`` is the configuration of a group address (not a part with them)."""
    return "write" in config or "state" in config


def entity_candidates(
    tree: Sequence[SpaceInfo],
    project_guid: str,
    lookup: Lookup,
    told: ToldRoles | None = None,
) -> list[EntityCandidate]:
    """The entities the building functions of ``tree`` become, in tree order; a function of a
    type without an entity, or without the address it needs, becomes none (see
    :func:`functions_without_entity`). ``told`` has what the linked group objects tell of the
    roles."""
    return [
        candidate
        for function, space, path in _functions(tree)
        if (
            candidate := _candidate(
                function, space, path, project_guid, lookup, told or {}
            )
        )
        is not None
    ]


def suggestion_candidates(
    tree: Sequence[SpaceInfo],
    project_guid: str,
    suggestions: Mapping[str, Mapping[str, Any]],
    addresses: Mapping[str, tuple[int, int]],
    fallback: Mapping[int, EntityCandidate] | None = None,
) -> list[EntityCandidate]:
    """The entities the KNX integration suggests for the building functions of ``tree``, in tree
    order: ``suggestions`` by the function's id in the project data (see
    ``project_model.function_identifier``), as the KNX integration gives them (its
    ``suggested_name``, ``platform_options``, ``suggestions[platform]`` with ``knx`` and
    ``matched_group_addresses``). A function it suggests nothing for becomes its candidate in
    ``fallback`` (by function id; the editor's own mapping), or none.
    ``addresses`` gives a group address's raw address and id by its printed address."""
    own = fallback or {}
    from xknxeditor.proj.core.project_model import function_identifier

    found: list[EntityCandidate] = []
    for function, space, path in _functions(tree):
        suggestion = suggestions.get(
            function_identifier(function.source_id, function.id)
        )
        candidate = (
            _suggested(function, space, path, project_guid, suggestion, addresses)
            if suggestion is not None
            else None
        ) or own.get(function.id)
        if candidate is not None:
            found.append(candidate)
    return found


# The role of each part of a configuration: (its key without the part it is in, slot).
_ROLE_OF = {
    (key.rpartition(".")[2], slot): role
    for kind in _TYPES.values()
    for role, key, slot in kind.roles
}


def _suggested_uses(
    knx: Mapping[str, Any], addresses: Sequence[str]
) -> tuple[AddressUse, ...]:
    """What a configuration of the KNX integration uses each of ``addresses`` for."""
    roles: dict[str, dict[str, None]] = {address: {} for address in addresses}

    def walk(config: Mapping[str, Any]) -> None:
        for key, value in config.items():
            if not isinstance(value, Mapping):
                continue
            part = cast("Mapping[str, Any]", value)
            if not _is_group_address(part):
                walk(part)
                continue
            for slot in ("write", "state"):
                if isinstance(address := part.get(slot), str):
                    role = _ROLE_OF.get((key, slot), key)
                    roles.setdefault(address, {})[role] = None

    walk(knx)
    return tuple(
        AddressUse(address, role)
        for address, found in roles.items()
        for role in found or ("",)
    )


def _suggested(
    function: FunctionInfo,
    space: SpaceInfo,
    path: str,
    project_guid: str,
    suggestion: Mapping[str, Any],
    addresses: Mapping[str, tuple[int, int]],
) -> EntityCandidate | None:
    options: object = suggestion.get("platform_options")
    platforms: object = suggestion.get("suggestions")
    if not isinstance(options, list) or not options or not isinstance(platforms, dict):
        return None
    platform = str(cast("list[object]", options)[0])
    config: object = cast("dict[object, object]", platforms).get(platform)
    if not isinstance(config, dict):
        return None
    platform_config = cast("dict[str, Any]", config)
    knx: object = platform_config.get("knx")
    if not isinstance(knx, dict):
        return None
    matched: object = platform_config.get("matched_group_addresses")
    entries = [
        cast("dict[str, Any]", entry)
        for entry in (
            cast("list[object]", matched) if isinstance(matched, list) else []
        )
        if isinstance(entry, dict)
    ]
    used = tuple(
        dict.fromkeys(
            str(entry["address"]) for entry in entries if entry.get("address")
        )
    )
    known = [addresses.get(address) for address in used]
    main = addresses.get(_main_address(cast("dict[str, Any]", knx)) or "")
    unmatched: object = platform_config.get("unmatched")
    name: object = suggestion.get("suggested_name")
    return EntityCandidate(
        key=function_key(project_guid, function.id),
        function_id=function.id,
        name=str(name) if name else function.name,
        platform=platform,
        knx=cast("dict[str, Any]", knx),
        group_addresses=used,
        path=f"{path} / {function.name}",
        space_id=space.id,
        main_raw=main[0] if main is not None else None,
        group_address_ids=tuple(k[1] for k in known if k is not None),
        source=SOURCE_HOME_ASSISTANT,
        uses=_suggested_uses(cast("dict[str, Any]", knx), used),
        unmatched=tuple(
            str(u)
            for u in (
                cast("list[object]", unmatched) if isinstance(unmatched, list) else []
            )
        ),
    )


def entity_request(candidate: EntityCandidate, area_id: str | None) -> dict[str, Any]:
    """What the integration gets to check or create ``candidate`` (in the area ``area_id``)."""
    return {
        "key": candidate.key,
        "platform": candidate.platform,
        "name": candidate.name,
        "knx": candidate.knx,
        "area_id": area_id,
    }


def existing_entities(
    candidate: EntityCandidate, users_by_raw: Mapping[int, Sequence[dict[str, Any]]]
) -> list[str]:
    """The entities of Home Assistant using the address ``candidate`` switches with."""
    if candidate.main_raw is None:
        return []
    return [
        str(user["entity_id"])
        for user in users_by_raw.get(candidate.main_raw, ())
        if user.get("kind") == "entity" and user.get("entity_id")
    ]
