"""How long the names of a project may be, for the window, the MCP tools and the export.

The KNX project schema limits them in characters (``xs:maxLength``): an umlaut or an emoji is one,
as in ``len()`` of a ``str`` and ``length()`` in SQLite. The limits are the same in every schema
version (``test_text_limits`` compares them with the bindings)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from xknxeditor.proj.models import (
    Area,
    ComObject,
    Device,
    DeviceAdditionalAddress,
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

# The name of an element of the project, the number of a space, trade or function (a free text),
# and the role of a group address in a function.
MAX_NAME = 255
# The name of the project and of its installation, the project number and the contract number.
MAX_PROJECT_NAME = 50

# How much of a text its description shows.
_SHOWN = 40

_PROJECT_ATTRIBUTES = {
    "ProjectNumber": "project number",
    "ContractNumber": "contract number",
}


@dataclass(frozen=True)
class LongText:
    """A text of the project that is longer than the schema allows."""

    # What it is, e.g. "device name".
    kind: str
    # The row id of its element (of the group object for its texts), None for the project's own.
    element_id: int | None
    text: str
    limit: int

    def __str__(self) -> str:
        shown = self.text if len(self.text) <= _SHOWN else f"{self.text[:_SHOWN]}…"
        return f'{self.kind} "{shown}" ({len(self.text)}/{self.limit})'


# (kind, row id, text, the most characters)
_Checked = tuple[str, InstrumentedAttribute[int], InstrumentedAttribute[str], int]


def _columns(segments: bool) -> Iterator[_Checked]:
    yield "installation name", Installation.id, Installation.name, MAX_PROJECT_NAME
    yield "area name", Area.id, Area.name, MAX_NAME
    yield "line name", Line.id, Line.name, MAX_NAME
    if segments:
        yield "segment name", Segment.id, Segment.name, MAX_NAME
    yield "device name", Device.id, Device.name, MAX_NAME
    yield (
        "name of an additional address",
        DeviceAdditionalAddress.id,
        DeviceAdditionalAddress.name,
        MAX_NAME,
    )
    yield "group name", GroupRange.id, GroupRange.name, MAX_NAME
    yield "group address name", GroupAddress.id, GroupAddress.name, MAX_NAME
    yield "space name", Space.id, Space.name, MAX_NAME
    yield "space number", Space.id, Space.number, MAX_NAME
    yield "trade name", Trade.id, Trade.name, MAX_NAME
    yield "trade number", Trade.id, Trade.number, MAX_NAME
    yield "function name", Function.id, Function.name, MAX_NAME
    yield "function number", Function.id, Function.number, MAX_NAME
    yield (
        "name of a function's group address",
        FunctionGroupAddress.id,
        FunctionGroupAddress.name,
        MAX_NAME,
    )
    yield (
        "role of a function's group address",
        FunctionGroupAddress.id,
        FunctionGroupAddress.role,
        MAX_NAME,
    )


def long_texts(
    session: Session, project: Project, *, segments: bool = True
) -> list[LongText]:
    """The texts of ``project`` an export writes that are longer than the schema allows.
    ``segments``: the exported schema has segments, whose names the older ones leave out."""
    found: list[LongText] = []
    # The export can give the project another name, which is not in the database.
    texts = [("project name", project.name)]
    attributes = project.extra_attributes or {}
    texts += [
        (kind, attributes.get(key, "")) for key, kind in _PROJECT_ATTRIBUTES.items()
    ]
    found += [
        LongText(kind, None, text, MAX_PROJECT_NAME)
        for kind, text in texts
        if len(text) > MAX_PROJECT_NAME
    ]
    for kind, row_id, column, limit in _columns(segments):
        rows = session.execute(
            select(row_id, column).where(func.length(column) > limit).order_by(row_id)
        )
        found += [LongText(kind, element, text, limit) for element, text in rows]
    # Both texts of the group objects in one read, as a project has many of them.
    texts_of = (ComObject.text_override, ComObject.function_text_override)
    for element, *overrides in session.execute(
        select(ComObject.id, *texts_of)
        .where(or_(*(func.length(text) > MAX_NAME for text in texts_of)))
        .order_by(ComObject.id)
    ):
        found += [
            LongText(kind, element, text, MAX_NAME)
            for kind, text in zip(
                ("group object text", "group object function"), overrides, strict=True
            )
            if text is not None and len(text) > MAX_NAME
        ]
    return found
