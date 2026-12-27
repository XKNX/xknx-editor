"""The parts of a device that could not be read (``RecoveredDevice.unread``), in words of the
window."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

# The parts named in the details; the others are counted.
_SHOWN = 4

_SEGMENT = re.compile(r"memory segment (?:.*_)?([^_]+)")
_PROPERTY = re.compile(
    r"property (\d+) of object (?:(\d+)|type (\d+) \(occurrence (\d+)\))"
)
_IN_PART = re.compile(r"(.*) after octet \d+")


def _part_text(part: str) -> str:
    """One part as the user knows it; one this version has no words for as it is."""
    from xknxeditor.app.plugins.recover.messages import S

    if in_part := _IN_PART.fullmatch(part):
        return S.UNREAD_IN_PART % {"part": _part_text(in_part[1])}
    if segment := _SEGMENT.fullmatch(part):
        return S.UNREAD_MEMORY % {"name": segment[1]}
    if found := _PROPERTY.fullmatch(part):
        number, index, object_type, occurrence = found.groups()
        if index is not None:
            return S.UNREAD_PROPERTY % {"property": number, "object": index}
        return S.UNREAD_PROPERTY_OF_TYPE % {
            "property": number,
            "type": object_type,
            "number": int(occurrence) + 1,
        }
    return {
        "group address table": S.UNREAD_GROUP_ADDRESSES,
        "association table": S.UNREAD_LINKS,
        "group object table": S.UNREAD_FLAGS,
    }.get(part, part)


def unread_text(unread: Sequence[str]) -> str:
    """What could not be read, a long list shortened with the number of the others; empty when
    everything was read."""
    from xknxeditor.app.plugins.recover.messages import S

    if not unread:
        return ""
    # One part more takes no more room than its number.
    shown = len(unread) if len(unread) <= _SHOWN + 1 else _SHOWN
    parts = [_part_text(part) for part in unread[:shown]]
    if more := len(unread) - shown:
        parts.append(S.UNREAD_MORE(more) % {"count": more})
    return S.DETAIL_UNREAD % {"what": ", ".join(parts)}
