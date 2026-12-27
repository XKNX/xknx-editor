"""Learned memory-service caps, keyed by application id and by the path to the device.

Some device firmwares advertise a larger APDU than they accept for memory writes, and a coupler or
an interface on the way may lose frames longer than it passes. A download finds the length that
gets through when a longer frame is not answered; remembering it lets later downloads of the same
product over the same path start with it and skip that. Stored in a small JSON cache next to the
other settings.

One lost exchange looks the same as such a limit, so a cap counts only once two downloads in a row
found one. It is given up again when a longer frame gets through, and tried anew after a while: the
coupler may have been replaced meanwhile.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, cast

from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.download.programmer import MEMORY_OVERHEAD

_STORE = "memory_caps"
# How long a cap is used before a download tries longer frames again. A chosen value: trying costs
# one download 10 to 50 s when the limit is still there.
_VALID_SECONDS = 30 * 24 * 3600


@dataclass(frozen=True)
class _Entry:
    # The cap two downloads in a row found.
    cap: int | None = None
    # A cap one download found.
    suspected: int | None = None
    # When the cap was found last (seconds since the epoch).
    since: int = 0

    @property
    def current(self) -> bool:
        return (
            self.cap is not None and 0 <= int(time.time()) - self.since < _VALID_SECONDS
        )


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _fields(value: object) -> dict[str, Any]:
    """The stored ``value`` as a dict, empty when it is broken."""
    return dict(cast(dict[str, Any], value)) if isinstance(value, dict) else {}


def _entry(data: dict[str, Any], application_id: str, path: str) -> _Entry:
    """The stored entry. A broken one is no limit: the download finds it out again. So is one of
    an earlier version, a cap for every path."""
    stored = _fields(_fields(data.get(application_id)).get(path))
    return _Entry(
        _count(stored.get("cap")),
        _count(stored.get("suspected")),
        _count(stored.get("since")) or 0,
    )


def learned_memory_cap(application_id: str | None, path: str | None) -> int | None:
    """The memory-service cap downloads of this application over ``path`` start with, if any."""
    if not application_id or not path:
        return None
    entry = _entry(load_settings(_STORE), application_id, path)
    return entry.cap if entry.current else None


def note_download(
    application_id: str | None,
    path: str | None,
    *,
    started: int | None,
    used: int | None,
    longest_frame: int,
) -> int | None:
    """Take what a successful download over ``path`` found: the cap it ``started`` with, the one
    it ``used`` in the end (``None``: none needed) and its longest APDU that got through. Returns
    the cap when it is learned with this download."""
    if not application_id or not path:
        return None
    data = load_settings(_STORE)
    before = _entry(data, application_id, path)
    after = _after(before, started, used, longest_frame)
    if after == before:
        return None
    paths = _fields(data.get(application_id))
    paths.pop(path, None)
    if after != _Entry():
        paths[path] = {
            key: value
            for key, value in (
                ("cap", after.cap),
                ("suspected", after.suspected),
                ("since", after.since),
            )
            if value
        }
    if paths:
        data[application_id] = paths
    else:
        data.pop(application_id, None)
    save_settings(_STORE, data)
    learned = after.cap is not None and (after.cap, after.since) != (
        before.cap,
        before.since,
    )
    return after.cap if learned else None


def _after(
    entry: _Entry, started: int | None, used: int | None, longest_frame: int
) -> _Entry:
    def passed(cap: int | None) -> int | None:
        """``cap``, unless a frame longer than it allows got through. A download that kept to
        it tells nothing: a single long property value goes beyond it."""
        if cap is None or (used is not None and used <= cap):
            return cap
        return None if longest_frame > cap + MEMORY_OVERHEAD else cap

    if used is not None and (started is None or used < started):
        # A long frame was lost. The cap that ran out counts as found once.
        found = entry.suspected
        if found is None and not entry.current:
            found = entry.cap
        if found is None:
            return _Entry(entry.cap, used, entry.since)
        # Both downloads needed the longer one of the two caps at least.
        cap, shorter = max(found, used), min(found, used)
        return _Entry(cap, passed(shorter) if shorter < cap else None, int(time.time()))

    cap, suspected = passed(entry.cap), passed(entry.suspected)
    return _Entry(cap, suspected, entry.since if cap is not None else 0)
