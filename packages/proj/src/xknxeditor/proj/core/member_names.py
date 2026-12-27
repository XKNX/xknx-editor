"""Which archive member names stay inside the folder they are written to, on every system."""

from __future__ import annotations

import logging
from collections.abc import Iterable

logger = logging.getLogger(__name__)


def is_safe_member(name: str) -> bool:
    """Whether every part of ``name`` is a plain file or folder name.

    Checked by hand instead of with :mod:`pathlib`, so the answer is the same everywhere: a name
    with a drive or a backslash is only a file name on Linux and macOS, but a path on Windows.
    Windows also ignores dots and spaces at the end of a name."""
    return not any(char in name for char in ":\\\0") and all(
        part.rstrip(". ") for part in name.split("/")
    )


def safe_members(names: Iterable[str], source: object) -> list[str]:
    """``names`` without those that are no plain paths, which are logged with ``source``."""
    kept: list[str] = []
    skipped: list[str] = []
    for name in names:
        (kept if is_safe_member(name) else skipped).append(name)
    if skipped:
        logger.warning(
            "left out %d file(s) of %s with an invalid path: %s",
            len(skipped),
            source,
            ", ".join(repr(name) for name in skipped[:5]),
        )
    return kept
