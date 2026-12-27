"""The ``Puid``s the editor gives.

An element of a .knxproj has a ``Puid`` that stays with it in every export, also when it is renamed
or moved, and ``LastUsedPuid`` in the project keeps one from being given a second time after its
element was removed. The export numbers most elements added in the editor only while it writes them.
Building parts and functions get theirs when they are added, and it is stored: they are remembered
outside the project by it (the floors and areas Home Assistant made of them).

``last_used_puid`` is stored with them, so also an earlier version of the editor, which gives none
itself, never writes one of a removed row for another element. Writing it can mean writing tens of
megabytes (see :class:`.ProjectTimes`), so it is raised by ``RESERVED`` at once: that leaves a gap,
which does no harm.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection

from xknxeditor.proj.models import (
    Area,
    Device,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Project,
    Segment,
    Space,
    Trade,
)

_WITH_PUID = (
    Area,
    Line,
    Segment,
    Device,
    GroupRange,
    GroupAddress,
    Space,
    Function,
    FunctionGroupAddress,
    Trade,
)
# How many are taken from the project at once.
RESERVED = 50

_PUID = re.compile(r'\bPuid="(\d+)"')


def highest_puid(conn: Connection) -> int:
    """The highest ``Puid`` that is or was given in the project, as far as its rows tell."""
    found: list[int | None] = [conn.scalar(select(func.max(Project.last_used_puid)))]
    found += [conn.scalar(select(func.max(model.puid))) for model in _WITH_PUID]
    # Devices on no line are kept as the source had them.
    for kept in conn.scalars(select(Installation.unassigned_devices_xml)):
        found += [int(n) for raw in kept or () for n in _PUID.findall(raw)]
    return max((puid for puid in found if puid is not None), default=0)


def numbered_by_exports(conn: Connection) -> int:
    """How many numbers after the last one given exports can have used for spaces and functions
    without a ``Puid`` here (those of an earlier version of the editor): such an export can be read
    in again, and must not have one of them for another space. 0 when all have theirs."""

    def missing(model: type[Any]) -> int:
        query = select(func.count()).select_from(model).where(model.puid.is_(None))
        return conn.scalar(query) or 0

    if not missing(Space) and not missing(Function):
        return 0
    return sum(map(missing, _WITH_PUID))


def raise_last_used(conn: Connection, puid: int, *, reserve: int = 0) -> None:
    """Take every ``Puid`` up to ``puid`` as given, also without a row that has it. When that has
    to be written, ``reserve`` more are taken."""
    conn.execute(
        update(Project)
        .where(func.coalesce(Project.last_used_puid, 0) < puid)
        .values(last_used_puid=puid + reserve)
    )
