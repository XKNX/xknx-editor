"""Entries in the project undo history."""

import datetime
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
