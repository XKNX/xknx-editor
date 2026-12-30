"""The values the Timeline draws: read from the Group Monitor's log, only its new entries, and cut
where nothing was recorded."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from xknx.dpt.dpt import DPTEnumData

from xknxeditor.app.dpt import transcoder_for
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    LogPart,
    MonitorRecord,
    RecordKind,
)


@dataclass
class _Run:
    """The values of one group address without a gap between them, by time (epoch seconds)."""

    times: list[float] = field(default_factory=list[float])
    values: list[float] = field(default_factory=list[float])
    # The numbers of their records in the log.
    numbers: list[int] = field(default_factory=list[int])
    # When the recording ended or was interrupted after them; None while it goes on.
    end: float | None = None

    def add(self, time: float, value: float, number: int) -> None:
        # At the end, unless the clock was set back meanwhile.
        at = bisect_right(self.times, time)
        self.times.insert(at, time)
        self.values.insert(at, value)
        self.numbers.insert(at, number)

    def drop_before(self, first: int) -> None:
        """Forget the values whose records are older than the record number ``first``."""
        kept = [i for i, number in enumerate(self.numbers) if number >= first]
        if len(kept) < len(self.numbers):
            self.times = [self.times[i] for i in kept]
            self.values = [self.values[i] for i in kept]
            self.numbers = [self.numbers[i] for i in kept]


class Step(NamedTuple):
    """The values received within one pixel from ``time`` on, and the last of them, which came
    in at ``last``."""

    time: float
    last: float
    lowest: float
    highest: float
    value: float


@dataclass(frozen=True)
class Piece:
    """The part of a run that a chart shows: its values from index ``first`` up to ``stop``; the
    first one may be from before the chart, the last one holds until ``end``."""

    run: _Run
    first: int
    stop: int
    end: float

    @property
    def points(self) -> list[tuple[float, float]]:
        run, part = self.run, slice(self.first, self.stop)
        return list(zip(run.times[part], run.values[part], strict=True))

    @property
    def last(self) -> tuple[float, float]:
        return self.run.times[self.stop - 1], self.run.values[self.stop - 1]

    def steps(self, pixel: float) -> Iterator[Step]:
        """The values as steps, those within ``pixel`` seconds as one: never more than fit
        beside each other, however many there are."""
        times, values = self.run.times, self.run.values
        at = self.first
        while at < self.stop:
            after = bisect_left(times, times[at] + pixel, at + 1, self.stop)
            part = values[at:after]
            yield Step(times[at], times[after - 1], min(part), max(part), part[-1])
            at = after


@dataclass(frozen=True)
class Chart:
    """What is drawn: the time from ``left`` to ``right``, and the pieces of each group address
    that has any in it."""

    left: float
    right: float
    pieces: dict[int, list[Piece]]
    # The lowest and the highest value drawn of each of them.
    ranges: dict[int, tuple[float, float]]
    # Whether there are values at all, also outside this time.
    recorded: bool


class Curves:
    """The values of the ticked group addresses, kept from frame to frame."""

    def __init__(self, read_log: Callable[[MonitorRecord | None], LogPart]) -> None:
        self._read_log = read_log
        self._dpts: dict[int, str | None] = {}
        self._runs: dict[int, list[_Run]] = {}
        # The last entry read, the number of the oldest one the log then had, and the time up to
        # which something was recorded.
        self._last: MonitorRecord | None = None
        self._first = 0
        self._seen = 0.0
        # The group keys its secured telegrams were decrypted with.
        self._keys_version = 0

    def update(self, dpts: dict[int, str | None]) -> None:
        """Read what was added to the log; the whole log only when that was cleared or loaded,
        when ``dpts`` (the ticked group addresses with their datapoint types) changed, or when
        there are other keys for its secured telegrams."""
        if dpts != self._dpts:
            self._dpts = dpts
            self._last = None
        part = self._read_log(self._last)
        if part.keys_version != self._keys_version:
            self._keys_version = part.keys_version
            if part.continued:
                part = self._read_log(None)
        if not part.continued:
            self._runs = {raw: [] for raw in self._dpts}
            self._last = None
            self._seen = 0.0
        elif part.first != self._first:
            self._forget_trimmed(part.first)
        self._first = part.first
        for record in part.records:
            self._add(record)
            self._last = record

    def _forget_trimmed(self, first: int) -> None:
        for raw, runs in self._runs.items():
            for run in runs:
                run.drop_before(first)
            self._runs[raw] = [run for run in runs if run.times]

    def _add(self, record: MonitorRecord) -> None:
        if record.kind is RecordKind.COMMENT:
            return
        time = record.ticks / TICKS_PER_SECOND
        if record.kind is RecordKind.TELEGRAM:
            self._seen = time
            self._add_value(record, time)
            return
        if record.kind in (RecordKind.STOP, RecordKind.CONNECTION_LOST):
            self._end_runs(time)
        else:
            # Started, or connected again, without an entry about the end before it (the editor
            # was ended by force): recorded for sure is only the time up to the entry before.
            self._end_runs(self._seen)
        self._seen = time

    def _add_value(self, record: MonitorRecord, time: float) -> None:
        frame = record.frame
        if frame is None or not frame.group_value or frame.destination is None:
            return
        runs = self._runs.get(frame.destination)
        if runs is None:
            return
        value = decode_numeric(frame.value_payload, self._dpts[frame.destination])
        if value is None:
            return
        if not runs or runs[-1].end is not None:
            runs.append(_Run())
        runs[-1].add(time, value, record.number)

    def _end_runs(self, time: float) -> None:
        for runs in self._runs.values():
            if runs and runs[-1].end is None:
                runs[-1].end = max(time, runs[-1].times[-1])

    def chart(self, window: float, now: float, recording: bool) -> Chart:
        """The last ``window`` seconds up to ``now``, or for 0 everything there is. The last
        values hold until ``now`` while ``recording``, else until the last entry of the log."""
        until = now if recording else self._seen
        ends = {
            id(run): max(until, run.times[-1]) if run.end is None else run.end
            for runs in self._runs.values()
            for run in runs
        }
        if window or not ends:
            left, right = now - window, now
        else:
            left = min(run.times[0] for runs in self._runs.values() for run in runs)
            right = max(ends.values())
        pieces: dict[int, list[Piece]] = {}
        ranges: dict[int, tuple[float, float]] = {}
        for raw, runs in self._runs.items():
            for run in runs:
                stop = bisect_right(run.times, right)
                end = min(ends[id(run)], right)
                if not stop or end < left:
                    continue
                first = bisect_left(run.times, left)
                if first and (first == len(run.times) or run.times[first] > left):
                    first -= 1  # the value that holds when the chart begins
                pieces.setdefault(raw, []).append(Piece(run, first, stop, end))
                values = run.values[first:stop]
                lowest, highest = ranges.get(raw, (math.inf, -math.inf))
                ranges[raw] = min(lowest, min(values)), max(highest, max(values))
        return Chart(left, right, pieces, ranges, bool(ends))


def decode_numeric(payload: Any, dpt: str | None) -> float | None:
    """``payload`` is the DPTArray/DPTBinary of a write or response (``None`` for a read)."""
    transcoder = transcoder_for(dpt)
    if transcoder is None or payload is None:
        return None
    try:
        value = transcoder.from_knx(payload)
    except Exception:
        return None
    # xknx decodes a 1-bit value to an enum (Switch.ON) over a bool. The numbers of the other
    # enums (HVAC modes) only name a choice, so they are not drawn.
    if isinstance(value, DPTEnumData) and isinstance(value.value, bool):
        value = value.value
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        # A float can also be sent as "not a number" or as infinite.
        return float(value) if math.isfinite(value) else None
    return None
