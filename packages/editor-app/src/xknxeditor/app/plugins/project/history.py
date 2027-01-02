"""Entries in the project undo history."""

import datetime
from collections.abc import Callable
from dataclasses import dataclass

from xknxeditor.proj.models import HistoryOrigin


@dataclass
class HistoryEntry:
    id: int
    display_text: str
    reverted: bool
    # When the step was made (UTC); None when unknown.
    timestamp: datetime.datetime | None = None
    origin: HistoryOrigin = "user"


def step_label(several: Callable[[int], str], count: int, target: str) -> str | None:
    """The name in the history of the step that adds ``count`` elements to ``target``, from the
    text for a count (with ``{count}`` and ``{target}``). None for one: it has its own."""
    return several(count).format(count=count, target=target) if count > 1 else None
