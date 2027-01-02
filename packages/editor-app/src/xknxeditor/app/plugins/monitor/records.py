"""Recorded monitor entries and the bounded, thread-safe log that holds them."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable
from copy import copy
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import UTC, datetime, timedelta
from enum import Enum
from functools import cached_property
from typing import Literal, NamedTuple

from xknxeditor.app.plugins.connection.busmonitor import (
    L_BUSMON_IND,
    TP1Acknowledgement,
)
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.frames import (
    L_DATA_IND,
    FrameInfo,
    decode_cemi,
)
from xknxeditor.app.plugins.monitor.raw_reason import RawReason

# Timestamps are 100 ns ticks since the Unix epoch (UTC), the resolution of recordings.
TICKS_PER_SECOND = 10_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Most records a monitor keeps; the oldest tenth is dropped when it is exceeded.
DEFAULT_MAX_RECORDS = 10_000


def now_ticks() -> int:
    return time.time_ns() // 100


def ticks_to_datetime(ticks: int) -> datetime:
    """The UTC datetime of ``ticks`` (microsecond precision)."""
    return _EPOCH + timedelta(microseconds=ticks // 10)


def datetime_to_ticks(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.astimezone()
    delta = moment - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * TICKS_PER_SECOND + (
        delta.microseconds * 10
    )


class RecordKind(Enum):
    TELEGRAM = "telegram"
    START = "start"
    STOP = "stop"
    CONNECTION_ESTABLISHED = "established"
    CONNECTION_LOST = "lost"
    COMMENT = "comment"


class Mode(Enum):
    LINK_LAYER = "LinkLayer"
    BUSMONITOR = "Busmonitor"
    UNKNOWN = "Unknown"


# What a log holds: its generation and the number of its next record (see TelegramLog.state).
type LogState = tuple[int, int]
type GroupSample = tuple[int, int, int]
type StatisticsSample = GroupSample | RawSample


def group_sample(ticks: int, frame: FrameInfo | None) -> GroupSample | None:
    """Immutable time, source and destination of a group telegram."""
    if frame is None or not frame.is_data or not frame.group:
        return None
    return ticks, frame.source or 0, frame.destination or 0


@dataclass(frozen=True)
class RawSample:
    """Detached input for cold logs. Concurrent readers may compute the same pure result."""

    ticks: int
    raw: bytes

    @cached_property
    def group(self) -> GroupSample | None:
        return group_sample(self.ticks, decode_cemi(self.raw))


@dataclass(slots=True, eq=False)
class MonitorRecord:
    """One row of a monitor: a telegram or an event such as the start of a recording."""

    kind: RecordKind
    ticks: int
    # The complete cEMI frame, including message code and additional information.
    raw: bytes = b""
    connection_name: str = ""
    # Start entries: how the recording was made.
    mode: Mode = Mode.UNKNOWN
    host: str = ""
    connection_options: str = ""
    connector_type: str = ""
    medium_type: str = ""
    # Comment text.
    text: str = ""
    # Row number, assigned by the log.
    number: int = 0
    # Acknowledgement of a bus monitor data frame, from the character that followed it.
    iack: TP1Acknowledgement | None = None
    # Decoded frame and formatted cells, filled on first use.
    _frame: FrameInfo | None = field(default=None, repr=False)
    _sample: StatisticsSample | None = field(default=None, init=False, repr=False)
    _decoded: bool = field(default=False, repr=False)
    # With which version of the group keys it could not be decrypted; None for a telegram that
    # needs none, or was decrypted: that one stays as it is.
    _tried: int | None = field(default=None, repr=False)
    cells: tuple[str, ...] | None = field(default=None, repr=False)
    cells_key: object = field(default=None, repr=False)
    haystack: str = field(default="", repr=False)
    # Why the value in the cells is raw.
    raw_reason: RawReason | None = field(default=None, repr=False)

    @property
    def frame(self) -> FrameInfo | None:
        """The decoded frame. A secured telegram whose key was not there is tried again once
        there are other keys. The cells follow when their key has ``frames.group_keys_version``."""
        if not self._decoded:
            # Before the keys are used: newer ones cost no more than another try.
            version = frames.group_keys_version()
            frame = decode_cemi(self.raw) if self.raw else None
            if frame is not None and frame.undecrypted:
                self._tried = version
            self._frame = frame
            # Materialize alongside the frame so the first statistics request
            # never allocates one tuple per decoded telegram on the UI thread.
            self._sample = group_sample(self.ticks, self._frame)
            self._decoded = True
        elif (
            self._tried is not None
            and (version := frames.group_keys_version()) != self._tried
        ):
            self._decrypt(version)
        return self._frame

    def _decrypt(self, version: int) -> None:
        """Try again with the keys of ``version``."""
        known = self._frame
        keys = frames.secure_group_keys
        if known is None or keys is None or known.destination not in keys():
            self._tried = version
            return
        frame = decode_cemi(self.raw)
        if frame is not None and frame.decrypted:
            self._frame = frame
            self._tried = None
        else:
            self._tried = version

    @property
    def is_telegram(self) -> bool:
        return self.kind is RecordKind.TELEGRAM

    @property
    def from_bus(self) -> bool:
        """Received from the bus (indications), as opposed to sent by the app."""
        return bool(self.raw) and self.raw[0] in (L_DATA_IND, L_BUSMON_IND)

    def decoded_group(self) -> GroupSample | None:
        """Decode on demand for the monitor's own statistics."""
        if not self._decoded and self._sample is None:
            _ = self.frame
        # A print worker can finish decoding while the UI creates a raw sample.
        # Either representation can win, so use the same value for both reads.
        sample = self._sample
        return sample.group if isinstance(sample, RawSample) else sample

    def statistics_sample(self) -> StatisticsSample | None:
        """Keep one immutable input per queried record, independent of the UI frame cache."""
        if self._sample is None and not self._decoded and self.raw:
            self._sample = RawSample(self.ticks, self.raw)
        return self._sample

    def set_iack(self, ack: TP1Acknowledgement) -> None:
        self.iack = ack
        self.cells = None


def match_acknowledgement(
    previous: MonitorRecord | None, record: MonitorRecord
) -> None:
    """Give ``previous``, the entry right before ``record``, its acknowledgement when ``record``
    is one and ``previous`` a data frame of the bus monitor."""
    if previous is None or record.raw[:1] != bytes((L_BUSMON_IND,)):
        return
    frame = record.frame
    if frame is None or frame.ack is None:
        return
    if (
        previous.is_telegram
        and previous.iack is None
        and previous.frame is not None
        and previous.frame.is_data
    ):
        previous.set_iack(TP1Acknowledgement(frame.ack))


class Replaced(NamedTuple):
    """What :meth:`TelegramLog.replace` took out of a log."""

    records: list[MonitorRecord]
    # Whether telegrams were among them that are in no file yet (see TelegramLog.has_unsaved).
    unsaved: bool
    # The state of the log with its new records.
    state: LogState
    # Whether records of them stayed in the log, after the new ones.
    kept: bool = False
    # How many records, the oldest ones, did not fit into the log.
    left_out: int = 0


class Missing(NamedTuple):
    """The oldest entries a log no longer has because of its cap."""

    entries: int
    # The time of the entry from which on the log has all of them; None when none are missing.
    complete_from: int | None


class LogPart(NamedTuple):
    """What :meth:`TelegramLog.read_on` read of a log."""

    records: list[MonitorRecord]
    # The records follow the last one read; else they are the whole log, to be read anew.
    continued: bool
    # The number of the oldest record the log still has (of its next one while it is empty).
    first: int
    # The version of the group keys its secured telegrams are decrypted with: with another one,
    # those read before can be readable now.
    keys_version: int = 0


class TelegramLog:
    """The records of one monitor, appended from bus threads and read by the UI."""

    def __init__(self, max_records: int = DEFAULT_MAX_RECORDS) -> None:
        self._lock = threading.Lock()
        self._records: list[MonitorRecord] = []
        # 0 means no count limit; a positive cap is at least 10.
        self._max = 0 if max_records == 0 else max(max_records, 10)
        self._next_number = 1
        # Changes whenever records are removed (clear, import, trim): views rebuild then.
        self._generation = 0
        self._unsaved = False
        # The number of the first record since the log was last loaded or in a project's file.
        self._first_new = 1
        # How many records the cap dropped since the log was last cleared or replaced, how many
        # of them were recorded after _first_new, and the number of the record from which on
        # none is missing.
        self._dropped = 0
        self._dropped_new = 0
        self._complete = 1

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def max_records(self) -> int:
        return self._max

    def set_max_records(self, value: int) -> None:
        """Change the cap and trim down right away if the current log is longer. 0 = no limit."""
        value = 0 if value == 0 else max(value, 10)
        with self._lock:
            if value == self._max:
                return
            self._max = value
            if self._max and len(self._records) > self._max:
                self._drop(len(self._records) - self._max)
                self._generation += 1

    def _drop(self, count: int) -> None:
        """Remove the oldest ``count`` records, but not all, and note it (with the lock held)."""
        oldest = self._records[0].number
        del self._records[:count]
        self._dropped += count
        self._dropped_new += max(oldest + count - max(oldest, self._first_new), 0)
        self._complete = max(self._complete, self._records[0].number)

    @property
    def missing(self) -> Missing:
        """What the cap dropped of the log, also when it was raised since."""
        with self._lock:
            if not self._dropped:
                return Missing(0, None)
            first = self._records[self._complete - self._records[0].number]
            return Missing(self._dropped, first.ticks)

    def __len__(self) -> int:
        return len(self._records)

    @property
    def has_unsaved(self) -> bool:
        """Telegrams were recorded since the log was last cleared, loaded or exported."""
        return self._unsaved

    @property
    def state(self) -> LogState:
        """Differs whenever the log changed (a new record, cleared, trimmed or replaced)."""
        with self._lock:
            return self._generation, self._next_number

    def mark_saved(
        self, upto: LogState | None = None, *, in_project: bool = False
    ) -> None:
        """Mark the log saved. With ``upto`` (from :meth:`snapshot_state`) only when the log has
        not changed since, so a telegram that arrived during the write stays unsaved. With
        ``in_project`` the records up to there belong to a project now, unlike exported ones."""
        with self._lock:
            if in_project and upto is not None and upto[0] == self._generation:
                self._first_new = upto[1]
                self._dropped_new = 0
            if upto is None or upto == (self._generation, self._next_number):
                self._unsaved = False

    def append(self, record: MonitorRecord) -> None:
        with self._lock:
            record.number = self._next_number
            self._next_number += 1
            self._records.append(record)
            if record.is_telegram:
                self._unsaved = True
            if self._max and len(self._records) > self._max:
                self._drop(max(self._max // 10, 1))
                self._generation += 1

    def last(self) -> MonitorRecord | None:
        with self._lock:
            return self._records[-1] if self._records else None

    def clear(self) -> None:
        with self._lock:
            self._records = []
            self._next_number = 1
            self._generation += 1
            self._unsaved = False
            self._first_new = 1
            self._dropped = self._dropped_new = 0
            self._complete = 1

    def _running_start(self, kept: list[MonitorRecord]) -> MonitorRecord | None:
        """Copy the start entry if the kept records begin mid-recording."""
        markers = (RecordKind.START, RecordKind.STOP)
        first = next((r.kind for r in kept if r.kind in markers), None)
        if first is RecordKind.START:
            return None
        for record in reversed(self._records):
            if record.number >= self._first_new:
                continue
            if record.kind is RecordKind.STOP:
                return None
            if record.kind is RecordKind.START:
                return dataclass_replace(record, ticks=kept[0].ticks, cells_key=None)
        return None

    def replace(
        self,
        records: Iterable[MonitorRecord],
        keep: Literal["nothing", "unsaved", "new", "all"] = "nothing",
        going_on: Iterable[MonitorRecord] = (),
    ) -> Replaced:
        """Replace the log, renumber it from 1 and return its previous contents.

        "all" keeps the whole log after ``records``. "new" keeps the entries since
        the last load or project save if they include telegrams. "unsaved" does
        the same only while ``has_unsaved`` is true. Both include the start entry
        if the entries begin mid-recording. Shared records appear only once.
        If nothing stays, ``going_on`` follows ``records``.
        """
        with self._lock:
            previous, unsaved = self._records, self._unsaved
            new = [r for r in previous if r.number >= self._first_new]
            kept: list[MonitorRecord] = []
            # What is missing of the records that stay is still missing afterwards.
            dropped = 0
            if keep == "all":
                kept, dropped = previous, self._dropped
            elif (keep == "new" and any(r.is_telegram for r in new)) or (
                keep == "unsaved" and unsaved
            ):
                kept, dropped = new, self._dropped_new
            # Count the kept entries before the last gap.
            before = max(self._complete - kept[0].number, 0) if kept else 0
            if kept and keep in ("new", "unsaved"):
                start = self._running_start(kept)
                if start is not None:
                    kept = [start, *kept]
                    if dropped:
                        before += 1
            if kept:
                held = {(r.kind, r.ticks, r.raw) for r in kept}
                records = [r for r in records if (r.kind, r.ticks, r.raw) not in held]
                # Copies: a view finds its selection in the records it shows by their numbers.
                records += map(copy, kept)
            else:
                records = [*records, *going_on]
            self._records = []
            self._next_number = 1
            for record in records:
                record.number = self._next_number
                self._next_number += 1
                record.cells = None
                self._records.append(record)
            self._generation += 1
            self._unsaved = bool(kept) and unsaved
            new_count = len(new) if keep == "all" else len(kept)
            self._first_new = self._next_number - new_count
            self._dropped = dropped
            self._dropped_new = self._dropped_new if kept else 0
            self._complete = self._next_number - len(kept) + before if dropped else 1
            left_out = max(len(self._records) - self._max, 0) if self._max else 0
            if left_out:
                self._drop(left_out)
            state = (self._generation, self._next_number)
            return Replaced(previous, unsaved, state, bool(kept), left_out)

    def snapshot(self) -> list[MonitorRecord]:
        with self._lock:
            return list(self._records)

    def snapshot_state(self) -> tuple[list[MonitorRecord], LogState]:
        """The records together with the :attr:`state` they are of."""
        with self._lock:
            return list(self._records), (self._generation, self._next_number)

    def since(self, generation: int, seen: int) -> list[MonitorRecord] | None:
        """The records after the first ``seen`` ones, or ``None`` when the log changed in another
        way since ``generation`` (the caller then rebuilds from :meth:`snapshot`)."""
        with self._lock:
            if generation != self._generation:
                return None
            return self._records[seen:]

    def read_on(self, last: MonitorRecord | None) -> LogPart:
        """The records after ``last``, the last one read before, also when older ones were
        trimmed meanwhile; all of them for None and when ``last`` is not in the log any more
        (cleared, replaced, or trimmed itself)."""
        with self._lock:
            records = self._records
            first = records[0].number if records else self._next_number
            if last is not None:
                index = last.number - first
                if 0 <= index < len(records) and records[index] is last:
                    return LogPart(records[index + 1 :], True, first)
            return LogPart(list(records), False, first)
