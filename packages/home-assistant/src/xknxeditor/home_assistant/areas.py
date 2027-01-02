"""The project's buildings as Home Assistant's floors and areas.

A floor of a building becomes a floor of Home Assistant; a room, corridor or stairway becomes an
area, on the floor it is on. Buildings and building parts only group them, and cabinets hold
the devices that switch, not the places people use, so they become nothing. Home Assistant has
one home: with more than one building, a floor's name starts with its building's.

Each space is known to the integration by a key of the project and the space; the integration
remembers which floor or area a key became (its "links"), so a renamed space renames its floor
or area. A space whose key is not linked yet is matched to a floor or area of the same name; an
area belongs to one room, so only one of several rooms is matched to it (:func:`_one_room_each`).

The key holds the space's ``Puid``, the number that stays with it through export, import and ETS.
Earlier versions of the editor linked by the space's row number in the project (:func:`old_space_key`),
which reading the project in again gives anew. Such a link counts until the space has one of its own
again: with a floor or area of the same name it is taken over, one of another name can be that of
another space (see :class:`AreaRow`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Literal, cast

from xknxeditor.proj.core.service import SpaceInfo
from xknxeditor.proj.core.space_rules import (
    BUILDING,
    CORRIDOR,
    FLOOR,
    ROOM,
    STAIRWAY,
)

# The spaces that become an area.
_AREA_TYPES = frozenset({ROOM, CORRIDOR, STAIRWAY})


@dataclass(frozen=True)
class PlannedSpace:
    """A space and what it becomes in Home Assistant."""

    # That of its Puid; for a space without one its old key (see HomeAssistantService.apply_areas).
    key: str
    # Its key in earlier versions of the editor.
    old_key: str
    space_id: int
    kind: Literal["floor", "area"]
    # The name in Home Assistant.
    name: str
    # Where it is in the buildings, for showing it ("House / Ground Floor / Kitchen").
    path: str
    # An area: the key of its floor (None: on no floor). A floor: its level (None: unknown).
    floor_key: str | None = None
    level: int | None = None
    # An area: the space of its floor (None: on no floor).
    floor_space_id: int | None = None


class AreaState(StrEnum):
    # Home Assistant has none of this name: it is created.
    NEW = "new"
    # Home Assistant has one of this name, not linked yet: they are linked.
    MATCH = "match"
    # Linked, with the same name.
    LINKED = "linked"
    # Linked, but Home Assistant's has another name: the space was renamed, or (with a link of an
    # earlier version) the link is that of another space.
    RENAMED = "renamed"


@dataclass(frozen=True)
class AreaRow:
    planned: PlannedSpace
    state: AreaState
    # The name Home Assistant's floor or area has (MATCH, LINKED, RENAMED).
    current_name: str = ""
    # What is not certain, so that it is only applied when the user chooses it: whether the link
    # is that of this space ("link"; also when it is one to a floor for an area, or the other way
    # round), whether that of its floor is ("floor": a new area would go to the linked floor), or
    # whether it shares the area of its name, which another room has or gets ("name").
    unclear: Literal["link", "floor", "name"] | None = None
    # The floor_id or area_id it is linked to, also by its old key alone (None: not linked).
    linked_id: str | None = None
    # Linked by its old key alone.
    old_link: bool = False
    # The key Home Assistant knows the floor of an area by.
    floor_key: str | None = None


def space_key(project_guid: str, puid: int) -> str:
    """The key of a space (a floor, room, …) by its ``Puid``."""
    return f"{project_guid}:p{puid}"


def old_space_key(project_guid: str, space_id: int) -> str:
    """The key of a space by its row number, as earlier versions of the editor linked it."""
    return f"{project_guid}:{space_id}"


def _puids(tree: Sequence[SpaceInfo]) -> Iterator[int | None]:
    for space in tree:
        yield space.puid
        yield from _puids(space.children)


def _level(number: str, name: str) -> int | None:
    """A floor's level: its number, else a whole number its name starts with ("0 - UG",
    "-1 Keller"); None for neither."""
    for text in (number.strip(), name.strip()):
        if (match := _LEADING_NUMBER.match(text)) is not None:
            return int(match.group(1))
    return None


_LEADING_NUMBER = re.compile(r"(-?\d+)(?!\d)(?![.,]\d)")


def plan_spaces(tree: Sequence[SpaceInfo], project_guid: str) -> list[PlannedSpace]:
    """What the buildings of ``tree`` become, floors before the areas on them, in tree order."""
    buildings = [space for space in tree if space.space_type == BUILDING]
    several = len(buildings) > 1
    # A damaged project can have one twice: then it tells no space.
    puids = Counter(_puids(tree))
    floors: list[PlannedSpace] = []
    areas: list[PlannedSpace] = []

    def walk(
        space: SpaceInfo,
        path: tuple[str, ...],
        building: str,
        floor: PlannedSpace | None,
    ) -> None:
        here = (*path, space.name)
        old_key = old_space_key(project_guid, space.id)
        key = (
            space_key(project_guid, space.puid)
            if space.puid is not None and puids[space.puid] == 1
            else old_key
        )
        if space.space_type == FLOOR:
            floors.append(
                floor := PlannedSpace(
                    key=key,
                    old_key=old_key,
                    space_id=space.id,
                    kind="floor",
                    name=f"{building} {space.name}"
                    if several and building
                    else space.name,
                    path=" / ".join(here),
                    level=_level(space.number, space.name),
                )
            )
        elif space.space_type in _AREA_TYPES:
            areas.append(
                PlannedSpace(
                    key=key,
                    old_key=old_key,
                    space_id=space.id,
                    kind="area",
                    name=space.name,
                    path=" / ".join(here),
                    floor_key=floor.key if floor is not None else None,
                    floor_space_id=floor.space_id if floor is not None else None,
                )
            )
        if space.space_type == BUILDING:
            building = space.name
        for child in space.children:
            walk(child, here, building, floor)

    for space in tree:
        walk(space, (), "", None)
    return [*floors, *areas]


def by_id(items: object, id_key: str) -> dict[str, dict[str, Any]]:
    """Home Assistant's floors or areas (as the integration reports them) by id."""
    if not isinstance(items, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in cast("list[object]", items):
        if isinstance(item, dict):
            entry = cast("dict[str, Any]", item)
            if isinstance(entry.get(id_key), str):
                result[str(entry[id_key])] = dict(entry)
    return result


def compare(
    planned: Sequence[PlannedSpace], home_assistant: Mapping[str, Any] | None
) -> list[AreaRow]:
    """What each planned floor and area is in Home Assistant now (``home_assistant``: its
    floors, areas and the links, as the integration reports them)."""
    state = home_assistant or {}
    floors = by_id(state.get("floors"), "floor_id")
    areas = by_id(state.get("areas"), "area_id")
    links_value = state.get("links")
    links: dict[str, str] = (
        {str(k): str(v) for k, v in cast("dict[object, object]", links_value).items()}
        if isinstance(links_value, dict)
        else {}
    )
    # What a space is linked to by its Puid is not that of another one's old link.
    taken = {
        (space.kind, links[space.key])
        for space in planned
        if space.key != space.old_key and space.key in links
    }
    rows: list[AreaRow] = []
    # The floors come before the areas on them.
    floor_rows: dict[int, AreaRow] = {}
    for space in planned:
        existing, others = (floors, areas) if space.kind == "floor" else (areas, floors)
        floor = floor_rows.get(space.floor_space_id or 0)
        floor_key = space.floor_key
        if floor is not None and floor.old_link:
            floor_key = floor.planned.old_key
        lasting = links.get(space.key) if space.key != space.old_key else None
        row = _compared(
            space,
            existing,
            others,
            lasting,
            links.get(space.old_key) if lasting is None else None,
            taken,
        )
        if (
            row.unclear is None
            and row.state in (AreaState.NEW, AreaState.MATCH)
            # Linked already, it stays on the floor it is on.
            and not row.old_link
            and floor is not None
            and floor.unclear == "link"
        ):
            row = replace(row, unclear="floor")
        row = replace(row, floor_key=floor_key)
        rows.append(row)
        if space.kind == "floor":
            floor_rows[space.space_id] = row
    return _one_room_each(rows, {ha_id for kind, ha_id in taken if kind == "area"})


def _one_room_each(rows: Sequence[AreaRow], taken: Set[str]) -> list[AreaRow]:
    """``rows`` with each area for one room only: the integration finds an area by its name, so
    a second room of that name would get the same one. ``taken``: the areas linked by a lasting
    key. Two rooms that are both linked to one area stay so."""
    areas = [row for row in rows if row.planned.kind == "area"]
    # An old link to an area that is another room's by now does not count.
    stale = {
        row.planned.space_id for row in areas if row.old_link and row.linked_id in taken
    }
    taken_names = {
        row.current_name.casefold() for row in areas if row.linked_id in taken
    }

    def rank(row: AreaRow) -> int:
        if row.linked_id is not None:
            return 1 if row.old_link else 0
        return 2 if row.unclear is None else 3

    # The room that has or gets the area of a name: a linked one, else the first that is certain.
    owners: dict[str, int] = {}
    for row in sorted(areas, key=rank):
        # With an unclear link it may not get that name at all.
        uncertain = row.unclear == "link" and rank(row) > 0
        if row.planned.space_id not in stale and not uncertain:
            owners.setdefault(row.planned.name.casefold(), row.planned.space_id)

    def checked(row: AreaRow) -> AreaRow:
        space = row.planned
        if space.kind != "area":
            return row
        if space.space_id in stale:
            return replace(row, unclear="name", linked_id=None, old_link=False)
        if row.linked_id is not None:
            return row
        name = space.name.casefold()
        if name in taken_names or owners.get(name, space.space_id) != space.space_id:
            return replace(row, unclear="name")
        return row

    return [checked(row) for row in rows]


def _compared(
    space: PlannedSpace,
    existing: Mapping[str, Mapping[str, Any]],
    others: Mapping[str, Mapping[str, Any]],
    lasting: str | None,
    old: str | None,
    taken: Set[tuple[str, str]],
) -> AreaRow:
    """What ``space`` is among the floors (or areas) ``existing``, linked to ``lasting`` by its
    key, or only to ``old`` by its old one; ``others`` are the areas (or floors)."""
    unclear: Literal["link"] | None = None
    if lasting is not None:
        # The id does not tell whether it is that of a floor or of an area.
        unclear = "link" if lasting in others else None
        if lasting in existing:
            return _linked(space, existing[lasting], lasting, unclear)
    wanted = space.name.casefold()
    same = next(
        (
            ha_id
            for ha_id, item in existing.items()
            if str(item.get("name", "")).casefold() == wanted
        ),
        None,
    )
    if same is not None:
        linked_id = same if same == old else None
        name = str(existing[same].get("name", ""))
        return AreaRow(
            space,
            AreaState.MATCH,
            name,
            unclear,
            linked_id,
            old_link=linked_id is not None,
        )
    if old is not None and old in existing and (space.kind, old) not in taken:
        return replace(_linked(space, existing[old], old, "link"), old_link=True)
    return AreaRow(space, AreaState.NEW, unclear=unclear)


def _linked(
    space: PlannedSpace,
    item: Mapping[str, Any],
    ha_id: str,
    unclear: Literal["link"] | None,
) -> AreaRow:
    """``space`` linked to ``item``; ``unclear`` counts when their names differ."""
    name = str(item.get("name", ""))
    if name == space.name:
        return AreaRow(space, AreaState.LINKED, name, linked_id=ha_id)
    # Only written in another case: the same name, as for one not linked yet.
    if name.casefold() == space.name.casefold():
        unclear = None
    return AreaRow(space, AreaState.RENAMED, name, unclear, ha_id)


def request(
    rows: Sequence[AreaRow], targets: Mapping[str, str] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """The floors and areas to send for ``rows`` (the chosen ones): their keys, names, levels and
    floors; the integration creates, links or renames them. ``targets``: the floor or area of
    Home Assistant a space's key is to be linked to as it is (the space was made from it)."""
    chosen = targets or {}
    floor_keys = {r.planned.key for r in rows if r.planned.kind == "floor"}
    result: dict[str, list[dict[str, Any]]] = {"floors": [], "areas": []}
    for row in rows:
        planned = row.planned
        entry: dict[str, Any] = {"key": planned.key, "name": planned.name}
        if planned.kind == "floor":
            entries, id_key = result["floors"], "floor_id"
            entry["level"] = planned.level
        else:
            entries, id_key = result["areas"], "area_id"
            # A floor sent with it is known by its lasting key then.
            entry["floor_key"] = (
                planned.floor_key
                if planned.floor_key in floor_keys
                else row.floor_key or planned.floor_key
            )
        if planned.key in chosen:
            entry[id_key] = chosen[planned.key]
        elif renames_old_link(row):
            # Linked to it by the lasting key first: with an id it is not renamed.
            entries.append({**entry, id_key: row.linked_id})
        entries.append(entry)
    return result


def renames_old_link(row: AreaRow) -> bool:
    """Whether applying ``row`` renames a floor or area linked by the old key alone."""
    return row.old_link and row.state is AreaState.RENAMED
