"""Aggregate the Group Monitor's telegrams: who sends how much, and to which group address.

The aggregation (:func:`compute`) is pure and shared by the Statistics tab and the MCP tool, so
both read the same numbers off the same log.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.monitor.formatting import ProjectIndex
from xknxeditor.app.plugins.monitor.frames import individual_address_text
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    GroupSample,
    RawSample,
    StatisticsSample,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.monitor.records import MonitorRecord


@dataclass(frozen=True, slots=True)
class AddressCount:
    """How many telegrams one address (a source device or a destination group) accounts for."""

    # Its 16 bits, and as text.
    raw: int
    address: str
    name: str
    description: str
    count: int


@dataclass(slots=True)
class Statistics:
    """The aggregated group-telegram traffic of one log."""

    total: int = 0
    span_seconds: float = 0.0
    per_minute: float = 0.0
    # The busiest clock-minute: its telegram count and the minute's start (0 ticks = none).
    peak_per_minute: int = 0
    peak_ticks: int = 0
    sources: list[AddressCount] = field(default_factory=list[AddressCount])
    destinations: list[AddressCount] = field(default_factory=list[AddressCount])


def _ranked(
    counts: dict[int, int], names: dict[int, tuple[str, str, str]]
) -> list[AddressCount]:
    """Turn raw counts into :class:`AddressCount`s, most frequent first, then by address
    (1/2/9 before 1/2/10)."""
    return [
        AddressCount(raw, *names[raw], count)
        for raw, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def compute(records: Sequence[MonitorRecord], index: ProjectIndex) -> Statistics:
    """Aggregate the group telegrams in ``records`` by source device and destination group.

    Events (start/stop/comment), undecodable frames and point-to-point frames are ignored; only
    group telegrams count. Names are resolved the same way the monitor table resolves them, so a
    source/destination reads as it does in the log."""
    return _aggregate(
        (
            sample
            for record in records
            if (sample := record.decoded_group()) is not None
        ),
        index,
    )


def compute_snapshot(
    samples: Iterable[StatisticsSample], index: ProjectIndex
) -> Statistics:
    """Decode any cold samples without touching the monitor's lazy frame cache."""

    def groups() -> Iterable[GroupSample]:
        for sample in samples:
            if isinstance(sample, RawSample):
                if sample.group is not None:
                    yield sample.group
            else:
                yield sample

    return _aggregate(groups(), index)


def _aggregate(groups: Iterable[GroupSample], index: ProjectIndex) -> Statistics:
    source_counts: dict[int, int] = {}
    source_names: dict[int, tuple[str, str, str]] = {}
    dest_counts: dict[int, int] = {}
    dest_names: dict[int, tuple[str, str, str]] = {}
    minute_counts: dict[int, int] = {}
    ticks_per_minute = TICKS_PER_SECOND * 60
    total = 0
    first_ticks: int | None = None
    last_ticks = 0
    for ticks, source, destination in groups:
        total += 1
        # Not always in order: the clock may be set back while it is recorded.
        first_ticks = ticks if first_ticks is None else min(first_ticks, ticks)
        last_ticks = max(last_ticks, ticks)
        minute = ticks // ticks_per_minute
        minute_counts[minute] = minute_counts.get(minute, 0) + 1
        source_counts[source] = source_counts.get(source, 0) + 1
        if source not in source_names:
            device = index.devices.get(source)
            source_names[source] = (
                individual_address_text(source),
                device.name if device is not None else "",
                device.description if device is not None else "",
            )
        dest_counts[destination] = dest_counts.get(destination, 0) + 1
        if destination not in dest_names:
            entry = index.group_addresses.get(destination)
            dest_names[destination] = (
                index.group_address_text(destination),
                entry.name if entry is not None else "",
                entry.description if entry is not None else "",
            )
    span_seconds = (
        (last_ticks - first_ticks) / TICKS_PER_SECOND
        if first_ticks is not None
        else 0.0
    )
    per_minute = total / span_seconds * 60 if span_seconds > 0 else 0.0
    peak_minute = max(minute_counts, key=lambda m: minute_counts[m], default=None)
    return Statistics(
        total=total,
        span_seconds=span_seconds,
        per_minute=per_minute,
        peak_per_minute=minute_counts[peak_minute] if peak_minute is not None else 0,
        peak_ticks=peak_minute * ticks_per_minute if peak_minute is not None else 0,
        sources=_ranked(source_counts, source_names),
        destinations=_ranked(dest_counts, dest_names),
    )
