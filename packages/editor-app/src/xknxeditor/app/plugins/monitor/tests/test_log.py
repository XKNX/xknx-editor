"""Tests for the monitor log: numbering, bounds, incremental reads and unsaved telegrams."""

from __future__ import annotations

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
