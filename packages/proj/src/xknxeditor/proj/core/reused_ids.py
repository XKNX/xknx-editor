"""Which ids two files of one project gave to different elements.

SQLite gives the id of a removed row to the next one, so the same id in a backup and in the
project can stand for two things. The history tells: both files have the steps made before they
parted, and an element created by a later step is no other file's, unless that has the same step.
Every step is known by its time, as its number too is given again after an undo.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, and_, or_
from sqlalchemy.orm import Session

from xknxeditor.proj.core.events import (
    AddDevice,
    AddInstallation,
    CompositeEvent,
    CreateArea,
    CreateFunction,
    CreateFunctionWithGroupAddresses,
    CreateGroupAddress,
    CreateGroupRange,
    CreateLine,
    CreateSegment,
    CreateSpace,
    CreateTrade,
    ImportGroupAddresses,
    SetGroupAddressAddress,
)
from xknxeditor.proj.models import (
    Area,
    Device,
    Event,
    Function,
    GroupAddress,
    GroupRange,
    Line,
    Segment,
    Space,
    Trade,
)

_AREA, _LINE, _SEGMENT = Area.__name__, Line.__name__, Segment.__name__
_ADDRESS, _RANGE = GroupAddress.__name__, GroupRange.__name__
_FUNCTION = Function.__name__

# What a step creates: the element and the name the step's data has for its id.
_CREATED: dict[str, tuple[tuple[str, str], ...]] = {
    AddInstallation.event_type: (
        (_AREA, "area_id"),
        (_LINE, "line_id"),
        (_SEGMENT, "segment_id"),
    ),
    CreateArea.event_type: ((_AREA, "area_id"),),
    CreateLine.event_type: ((_LINE, "line_id"), (_SEGMENT, "segment_id")),
    CreateSegment.event_type: ((_SEGMENT, "segment_id"),),
    AddDevice.event_type: ((Device.__name__, "device_id"),),
    CreateGroupAddress.event_type: ((_ADDRESS, "ga_id"),),
    CreateGroupRange.event_type: ((_RANGE, "range_id"),),
    CreateSpace.event_type: ((Space.__name__, "space_id"),),
    CreateFunction.event_type: ((_FUNCTION, "function_id"),),
    CreateFunctionWithGroupAddresses.event_type: ((_FUNCTION, "function_id"),),
    CreateTrade.event_type: ((Trade.__name__, "trade_id"),),
}
# The same for those that list several, with the name of the list that tells which are new.
_CREATED_LISTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    CreateGroupAddress.event_type: ((_RANGE, "range_ids", "created"),),
    SetGroupAddressAddress.event_type: ((_RANGE, "range_ids", "created"),),
    ImportGroupAddresses.event_type: (
        (_RANGE, "range_ids", "created_ranges"),
        (_ADDRESS, "ga_ids", "created_gas"),
    ),
}
_CREATING = sorted({*_CREATED, *_CREATED_LISTS})

_MODELS: dict[str, type[Any]] = {
    model.__name__: model
    for model in (
        Area,
        Line,
        Segment,
        Device,
        GroupRange,
        GroupAddress,
        Space,
        Function,
        Trade,
    )
}

# An element: the name of its model and its id.
type _Row = tuple[str, int]


def reused_ids(session: Session, other: Session) -> dict[str, set[int]]:
    """The ids that stand for different elements in two files of one project, by the name of the
    model ("Device", "GroupAddress", ...). An id only one of the files has can be among them."""
    mine, theirs = _steps(session), _steps(other)
    shared = _shared(mine, theirs)
    created = _created_after(session, mine, shared)
    created_there = _created_after(other, theirs, shared)
    reused: dict[str, set[int]] = {}
    for row in created.keys() | created_there.keys():
        if created.get(row) != created_there.get(row):
            reused.setdefault(row[0], set()).add(row[1])
    return reused


@dataclass(frozen=True)
class HistoryMark:
    """The history of a project at one moment: its steps, and when each element that one of them
    created was."""

    steps: Sequence[tuple[int, datetime.datetime]]
    created: Mapping[_Row, datetime.datetime]


def history_mark(session: Session) -> HistoryMark:
    """The history as it is now, for :func:`is_same_element` later."""
    steps = _steps(session)
    return HistoryMark(steps, _created_after(session, steps, 0))


def is_same_element(
    session: Session, mark: HistoryMark, model: str, row_id: int
) -> bool:
    """Whether the element ``row_id`` of ``model`` ("Device", ...) that was in the project at
    ``mark`` is still in it: neither deleted nor its id given to another one since."""
    table = _MODELS[model]
    if session.query(table.id).filter(table.id == row_id).first() is None:
        return False
    steps = _steps(session)
    shared = _shared(steps, mark.steps)
    # A step before the two parted created it for both, one after that for its own side only.
    parted = {time for _, time in mark.steps[shared:]}
    then = mark.created.get((model, row_id))
    now = _created_after(session, steps, shared).get((model, row_id))
    return now == (then if then in parted else None)


def _shared(
    mine: Sequence[tuple[int, datetime.datetime]],
    theirs: Sequence[tuple[int, datetime.datetime]],
) -> int:
    """How many steps two histories have in common, from the first one on."""
    shared = 0
    for (_, time), (_, other_time) in zip(mine, theirs, strict=False):
        if time != other_time:
            break
        shared += 1
    return shared


def devices_added(session: Session) -> dict[int, datetime.datetime]:
    """When each device was added, by its id, for those a step of the history added (not an
    import): tells a device from one that had the id before."""
    created = _created_after(session, _steps(session), 0)
    return {
        row_id: time.replace(tzinfo=datetime.UTC)
        for (model, row_id), time in created.items()
        if model == Device.__name__
    }


def _steps(session: Session) -> list[tuple[int, datetime.datetime]]:
    """The number and time of each step, without the undone ones."""
    rows = (
        session.query(Event.id, Event.timestamp)
        .filter(Event.reverted.is_(False))
        .order_by(Event.id)
    )
    return [(number, time) for number, time in rows]


def _created_after(
    session: Session, steps: Sequence[tuple[int, datetime.datetime]], shared: int
) -> dict[_Row, datetime.datetime]:
    """What the steps after the first ``shared`` ones created, each with the time of the last
    step that did."""
    if shared == len(steps):
        return {}
    text = Event.data.cast(String)
    rows = (
        session.query(Event.type, Event.data, Event.timestamp)
        .filter(
            Event.id >= steps[shared][0],
            Event.reverted.is_(False),
            or_(
                Event.type.in_(_CREATING),
                and_(
                    Event.type == CompositeEvent.event_type,
                    or_(*(text.contains(f'"{name}"') for name in _CREATING)),
                ),
            ),
        )
        .order_by(Event.id)
    )
    return {row: time for kind, data, time in rows for row in _created(kind, data)}


def _created(event_type: str, data: dict[str, Any]) -> Iterator[_Row]:
    """The elements a step created, those of the steps in a composite included."""
    if event_type == CompositeEvent.event_type:
        for inner in data["events"]:
            yield from _created(inner["type"], inner["data"])
        return
    for model, name in _CREATED.get(event_type, ()):
        row_id = data.get(name)
        if row_id is not None:
            yield model, row_id
    for model, name, new in _CREATED_LISTS.get(event_type, ()):
        for row_id, is_new in zip(data.get(name, ()), data.get(new, ()), strict=False):
            if is_new:
                yield model, row_id
