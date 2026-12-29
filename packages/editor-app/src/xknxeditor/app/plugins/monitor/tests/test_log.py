"""Tests for the monitor log: numbering, bounds, incremental reads and unsaved telegrams."""

from __future__ import annotations

from typing import Literal

import pytest

from xknxeditor.app.plugins.monitor.records import (
    MonitorRecord,
    RecordKind,
    TelegramLog,
)

RAW = bytes.fromhex("2900BCE0102F1820010081")


def _telegram() -> MonitorRecord:
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=RAW)


def test_rows_are_numbered_sequentially() -> None:
    log = TelegramLog()
    for _ in range(3):
        log.append(_telegram())
    assert [record.number for record in log.snapshot()] == [1, 2, 3]
    log.clear()
    log.append(_telegram())
    assert log.snapshot()[0].number == 1


def test_unsaved_telegrams() -> None:
    log = TelegramLog()
    assert not log.has_unsaved
    log.append(MonitorRecord(kind=RecordKind.START, ticks=0))
    assert not log.has_unsaved  # an event alone is nothing to save
    log.append(_telegram())
    assert log.has_unsaved
    log.mark_saved()
    assert not log.has_unsaved
    log.append(_telegram())
    assert log.has_unsaved
    log.clear()
    assert not log.has_unsaved
    log.append(_telegram())
    log.replace([_telegram(), _telegram()])
    assert not log.has_unsaved  # a loaded recording is saved already
    assert [record.number for record in log.snapshot()] == [1, 2]


def test_incremental_reads_and_trimming() -> None:
    log = TelegramLog(max_records=10)
    generation = log.generation
    for _ in range(4):
        log.append(_telegram())
    assert log.since(generation, 0) is not None
    new = log.since(generation, 2)
    assert new is not None and len(new) == 2
    for _ in range(7):
        log.append(_telegram())
    # Exceeding the bound drops the oldest records and invalidates incremental reads.
    assert len(log) == 10
    assert log.since(generation, 4) is None
    assert log.snapshot()[0].number == 2


def _at(*seconds: int) -> list[MonitorRecord]:
    return [
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=second, raw=RAW)
        for second in seconds
    ]


def test_replacing_keeps_unsaved_telegrams_when_asked() -> None:
    log = TelegramLog(max_records=10)
    shown = _at(20, 21)
    for record in shown:
        log.append(record)
        assert record.decoded_group() is not None
    generation, state = log.generation, log.state
    old = log.replace(_at(1, 2, 20), keep="unsaved")
    assert old.kept and old.unsaved and old.records == shown
    assert old.state == log.state != state
    # A view rebuilds, and until then the numbers of the rows it shows are the same.
    assert log.since(generation, 2) is None
    assert [record.number for record in shown] == [1, 2]
    kept = log.snapshot()
    assert [record.ticks for record in kept] == [1, 2, 20, 21]
    assert [record.number for record in kept] == [1, 2, 3, 4]
    assert kept[-1].decoded_group() == shown[-1].decoded_group()
    assert log.has_unsaved
    log.append(*_at(22))
    added = log.since(log.generation, 4)
    assert added is not None and [record.number for record in added] == [5]


def test_replacing_keeps_no_saved_telegrams_unless_all_are_asked_for() -> None:
    log = TelegramLog()
    log.replace(_at(20))
    assert log.replace(_at(1), keep="all").kept
    assert not log.has_unsaved  # as before
    assert [record.ticks for record in log.snapshot()] == [1, 20]
    assert not log.replace(_at(2), keep="unsaved").kept
    assert [record.ticks for record in log.snapshot()] == [2]
    log.clear()
    assert not log.replace(_at(3), keep="all").kept  # it held nothing


def test_replacing_keeps_what_was_recorded_since_a_load_or_a_projects_save() -> None:
    log = TelegramLog(max_records=10)
    log.replace(_at(20, 21))
    log.append(*_at(22))
    log.replace(_at(1), keep="unsaved")
    assert [record.ticks for record in log.snapshot()] == [1, 22]
    # It is still in no project's file, so another replacing keeps it as well.
    log.replace(_at(2, 3), keep="unsaved")
    assert [record.ticks for record in log.snapshot()] == [2, 3, 22]
    state = log.state
    log.append(*_at(23))  # arrives during the write
    log.mark_saved(state, in_project=True)
    assert log.has_unsaved
    log.replace([], keep="unsaved")
    assert [record.ticks for record in log.snapshot()] == [23]
    # A cleared log starts anew.
    log.mark_saved(log.state, in_project=True)
    log.clear()
    log.append(*_at(24))
    log.replace([], keep="unsaved")
    assert [record.ticks for record in log.snapshot()] == [24]


def test_keeping_all_does_not_make_saved_telegrams_new_again() -> None:
    log = TelegramLog()
    for record in _at(1, 2, 3):
        log.append(record)
    log.mark_saved(log.state, in_project=True)
    log.append(*_at(20))

    log.replace([], keep="all")
    assert [record.ticks for record in log.snapshot()] == [1, 2, 3, 20]
    assert log.has_unsaved
    assert log.missing == (0, None)

    log.replace(_at(100), keep="unsaved")
    assert [record.ticks for record in log.snapshot()] == [100, 20]
    assert log.has_unsaved
    assert log.missing == (0, None)


def test_replacing_keeps_new_telegrams_even_after_export() -> None:
    log = TelegramLog(max_records=10)
    log.replace(_at(1, 2))
    for record in _at(20, 21):
        log.append(record)
    old = log.replace(_at(10, 11), keep="new")
    assert old.kept and old.unsaved
    assert [record.ticks for record in log.snapshot()] == [10, 11, 20, 21]
    assert log.has_unsaved

    # Exporting clears has_unsaved, yet "new" still keeps what is in no project's file.
    log.mark_saved()
    old = log.replace(_at(12), keep="new")
    assert old.kept and not old.unsaved
    assert [record.ticks for record in log.snapshot()] == [12, 20, 21]
    assert not log.has_unsaved
    assert log.replace(_at(13), keep="new").kept
    assert [record.ticks for record in log.snapshot()] == [13, 20, 21]

    # Once in a project's file, nothing is new; an event alone does not stay either.
    log.mark_saved(log.state, in_project=True)
    assert not log.replace(_at(14), keep="new").kept
    log.append(MonitorRecord(kind=RecordKind.START, ticks=99))
    start = MonitorRecord(kind=RecordKind.START, ticks=100)
    old = log.replace(_at(15), keep="new", going_on=[start])
    assert not old.kept
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.START,
    ]
    assert log.last() is start

    # When the count limit dropped part of the new records, missing stays accurate.
    log = TelegramLog(max_records=10)
    log.replace(_at(*range(6)))
    for tick in range(100, 114):
        log.append(*_at(tick))
    log.mark_saved()
    old = log.replace(_at(1, 2, 3), keep="new")
    assert old.kept and old.left_out == 3
    assert [record.ticks for record in log.snapshot()] == list(range(104, 114))
    assert log.missing == (7, 104)


@pytest.mark.parametrize("keep", ["new", "unsaved"])
def test_replacing_carries_running_start_entry(
    keep: Literal["new", "unsaved"],
) -> None:
    # A START before _first_new is carried over once with the first kept record's ticks.
    log = TelegramLog(max_records=10)
    start_a = MonitorRecord(kind=RecordKind.START, ticks=1, connection_name="GW")
    log.append(start_a)
    log.append(*_at(2))
    log.mark_saved(log.state, in_project=True)
    for record in _at(20, 21):
        log.append(record)
    old = log.replace(_at(10, 11), keep=keep)
    assert old.records[0] is start_a and start_a.ticks == 1
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
    ]
    assert [record.ticks for record in log.snapshot()] == [10, 11, 20, 20, 21]
    assert log.snapshot()[2].connection_name == "GW"
    log.replace(_at(12), keep=keep)
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
    ]
    assert [record.ticks for record in log.snapshot()] == [12, 20, 20, 21]

    # A STOP before _first_new ends the old session: nothing is added.
    log = TelegramLog(max_records=10)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=1))
    log.append(*_at(2))
    log.append(MonitorRecord(kind=RecordKind.STOP, ticks=3))
    log.mark_saved(log.state, in_project=True)
    log.append(*_at(20))
    log.replace(_at(10), keep=keep)
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
    ]

    # A START of its own in the kept part is enough on its own.
    log = TelegramLog(max_records=10)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=1))
    log.append(*_at(2))
    log.mark_saved(log.state, in_project=True)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=19))
    log.append(*_at(20))
    log.replace(_at(10), keep=keep)
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.START,
        RecordKind.TELEGRAM,
    ]
    assert [record.ticks for record in log.snapshot()] == [10, 19, 20]

    # When the count limit dropped the START and some new records, missing stays right.
    log = TelegramLog(max_records=10)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=1))
    log.append(*_at(2))
    log.mark_saved(log.state, in_project=True)
    for tick in range(100, 114):
        log.append(*_at(tick))
    old = log.replace(_at(10, 11), keep=keep)
    assert old.left_out == 2
    assert [record.ticks for record in log.snapshot()] == list(range(104, 114))
    assert log.missing == (6, 104)
