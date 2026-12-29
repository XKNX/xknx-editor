"""Persisting the Group Monitor: the unlimited count cap, and the per-project XML file."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.persistence import LogSaver
from xknxeditor.app.plugins.monitor.records import (
    Mode,
    MonitorRecord,
    RecordKind,
    TelegramLog,
)
from xknxeditor.app.plugins.monitor.xmlio import export_row, export_xml, import_xml

_RAW = bytes.fromhex("2900BCE0102F1820010081")


def _telegrams(count: int, start: int = 0) -> list[MonitorRecord]:
    """``count`` telegrams, one each second from the second ``start`` on."""
    return [
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=i * 10_000_000, raw=_RAW)
        for i in range(start, start + count)
    ]


def _log(count: int) -> TelegramLog:
    log = TelegramLog(max_records=0)
    for record in _telegrams(count):
        log.append(record)
    return log


def test_count_cap_zero_is_unlimited() -> None:
    log = TelegramLog(max_records=0)
    for record in _telegrams(50):
        log.append(record)
    assert len(log) == 50  # nothing trimmed
    # Disabling a positive cap later also stops trimming.
    capped = TelegramLog(max_records=10)
    capped.set_max_records(0)
    for record in _telegrams(30):
        capped.append(record)
    assert len(capped) == 30


def test_positive_cap_still_trims() -> None:
    log = TelegramLog(max_records=10)
    for record in _telegrams(40):
        log.append(record)
    assert len(log) <= 10


def test_flush_and_load_round_trip(tmp_path: Path) -> None:
    log = TelegramLog(max_records=0)
    for record in _telegrams(20):
        log.append(record)
    path = tmp_path / "group.xml"
    assert LogSaver(log).save(path, max_file_mb=0)
    assert not log.has_unsaved  # marked saved
    assert path.read_bytes() == export_xml(log.snapshot())  # the format of an export
    loaded = persistence.load(path)
    assert len(loaded) == 20
    assert all(r.raw == _RAW for r in loaded)


@pytest.mark.parametrize("limit", [1, 3, 20, 1000])
def test_the_file_holds_the_newest_telegrams_that_fit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    """Shorter and longer rows, over several blocks, are cut exactly at the limit, and no record
    is written more than once for it."""
    monkeypatch.setattr(persistence, "_MB", 1000)
    monkeypatch.setattr(persistence, "_BLOCK", 7)
    exported: list[int] = []

    def counted(record: MonitorRecord) -> bytes:
        exported.append(record.number)
        return export_row(record)

    monkeypatch.setattr(persistence, "export_row", counted)
    log = TelegramLog(max_records=0)
    for index, record in enumerate(_telegrams(200)):
        record.connection_name = "ü" * (index % 5)
        log.append(record)
    path = tmp_path / "group.xml"
    assert LogSaver(log).save(path, max_file_mb=limit)
    records = log.snapshot()
    kept = len(persistence.load(path))
    assert path.read_bytes() == export_xml(records[-kept:])
    assert path.stat().st_size <= limit * 1000
    assert len(exported) == len(set(exported)) <= kept + 1
    if limit == 1000:
        assert kept == 200
    else:
        assert 1 <= kept < 200
        assert len(export_xml(records[-kept - 1 :])) > limit * 1000


def test_a_telegram_larger_than_the_limit_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(persistence, "_MB", 10)
    log = _log(3)
    path = tmp_path / "group.xml"
    assert LogSaver(log).save(path, max_file_mb=1)
    assert [r.ticks for r in persistence.load(path)] == [20_000_000]


def test_an_empty_log_is_written_as_an_empty_document(tmp_path: Path) -> None:
    path = tmp_path / "group.xml"
    assert LogSaver(TelegramLog(0)).save(path, max_file_mb=1)
    assert path.read_bytes() == export_xml([])
    assert persistence.load(path) == []


def test_flush_failure_keeps_previous_file(tmp_path: Path) -> None:
    # A failed write (here: the temp path is blocked by a directory) returns False and leaves the
    # previously saved file intact, rather than truncating it to an unreadable stub.
    log = _log(3)
    path = tmp_path / "group.xml"
    failed: list[Path] = []
    saver = LogSaver(log, lambda path, _error: failed.append(path))
    assert saver.save(path, max_file_mb=0)
    blocked = tmp_path / "group.xml.tmp"
    blocked.mkdir()  # block the atomic temp write
    for record in _telegrams(2):
        log.append(record)
    assert saver.save(path, max_file_mb=0) is False
    assert saver.save(path, max_file_mb=0) is False
    assert len(persistence.load(path)) == 3  # old save preserved
    assert log.has_unsaved and saver.changed(0)  # and it is tried again
    assert failed == [path]  # reported once
    blocked.rmdir()
    assert saver.save(path, max_file_mb=0)
    assert len(persistence.load(path)) == 5


def test_a_text_with_a_control_character_keeps_the_log_readable(tmp_path: Path) -> None:
    log = _log(1)
    path = tmp_path / "group.xml"
    for text in ("light\x0bon", "\ud800off"):
        log.append(MonitorRecord(kind=RecordKind.COMMENT, ticks=0, text=text))
    assert LogSaver(log).save(path, 0)
    assert [r.text for r in persistence.load(path)[1:]] == ["light on", "off"]


def test_a_record_that_cannot_be_written_is_a_failed_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = _log(1)
    path = tmp_path / "group.xml"
    failed: list[Path] = []
    saver = LogSaver(log, lambda path, _error: failed.append(path))
    assert saver.save(path, 0)
    log.append(MonitorRecord(kind=RecordKind.COMMENT, ticks=0, text="new"))

    def refuse(_record: MonitorRecord) -> bytes:
        raise ValueError("no time")

    monkeypatch.setattr(persistence, "export_row", refuse)
    assert not saver.save(path, 0)
    assert failed == [path]
    assert len(persistence.load(path)) == 1


def test_an_unchanged_log_is_not_written_again(tmp_path: Path) -> None:
    log = _log(3)
    path = tmp_path / "group.xml"
    saver = LogSaver(log)
    assert saver.save(path, 0)
    path.unlink()  # a write would bring it back
    assert not saver.changed(0)
    assert saver.save(path, 0)
    saver.start(path, 0)
    assert not saver.writing and not path.exists()
    # Another size limit or another file is a reason to write it.
    assert saver.changed(5)
    assert saver.save(path, 5) and path.exists()
    assert saver.save(tmp_path / "other.xml", 5) and (tmp_path / "other.xml").exists()


def test_a_loaded_log_is_not_written_again(tmp_path: Path) -> None:
    path = tmp_path / "group.xml"
    LogSaver(_log(3)).save(path, 0)
    log = TelegramLog(0)
    saver = LogSaver(log)
    saver.restore(path, 0)
    assert len(log) == 3 and not saver.changed(0)
    log.append(_telegrams(1)[0])
    assert saver.changed(0)


def test_mark_saved_state_guards_concurrent_changes() -> None:
    log = _log(3)
    _records, state = log.snapshot_state()
    # A telegram arriving between the snapshot and mark_saved keeps the log dirty.
    log.append(_telegrams(1)[0])
    log.mark_saved(state)
    assert log.has_unsaved
    # With a matching state (nothing changed since) it clears.
    log.mark_saved(log.state)
    assert not log.has_unsaved
    # Cleared and filled up to the same number of records again: not what was written.
    _records, state = log.snapshot_state()
    log.clear()
    for record in _telegrams(4):
        log.append(record)
    log.mark_saved(state)
    assert log.has_unsaved


def test_missing_file_loads_empty(tmp_path: Path) -> None:
    assert persistence.load(tmp_path / "nope.xml") == []


@pytest.mark.parametrize("content", [b"", b"<CommunicationLog><Tel", b"<Other />"])
@pytest.mark.parametrize("restored", [True, False])
def test_a_damaged_file_is_kept(tmp_path: Path, content: bytes, restored: bool) -> None:
    """Whether the log was loaded from it or is written to it without that."""
    path = tmp_path / "group.xml"
    path.write_bytes(content)
    log = _log(2)
    kept: list[Path] = []
    saver = LogSaver(log, damaged=lambda path, _error: kept.append(path))
    if restored:
        saver.restore(path, 0)
        assert len(log) == 0
        log.append(_telegrams(1)[0])
    assert saver.save(path, 0)
    assert len(persistence.load(path)) == len(log)
    assert [file.read_bytes() for file in kept] == [content]
    assert set(tmp_path.iterdir()) == {path, *kept}


def test_a_second_damaged_file_does_not_replace_the_first(tmp_path: Path) -> None:
    path = tmp_path / "group.xml"
    kept: list[Path] = []
    for content in (b"one", b"two", b"three"):
        path.write_bytes(content)
        LogSaver(
            TelegramLog(0), damaged=lambda path, _error: kept.append(path)
        ).restore(path, 0)
    assert [file.read_bytes() for file in kept] == [b"one", b"two", b"three"]


def test_a_damaged_file_that_cannot_be_renamed_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "group.xml"
    path.write_bytes(b"damaged")
    log = TelegramLog(0)
    failed: list[Path] = []
    kept: list[Path] = []
    saver = LogSaver(
        log,
        lambda path, _error: failed.append(path),
        lambda path, _error: kept.append(path),
    )

    def locked(_path: Path, _target: Path) -> Path:
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", locked)
        saver.restore(path, 0)
        log.append(_telegrams(1)[0])
        assert not saver.save(path, 0)
        assert failed == [path] and path.read_bytes() == b"damaged"
    assert saver.save(path, 0)
    assert [file.read_bytes() for file in kept] == [b"damaged"]
    assert len(persistence.load(path)) == 1


def test_group_file_is_per_project(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(persistence, "config_dir", lambda: tmp_path)
    one = persistence.group_file("11111111-aaaa", "Haus A")
    two = persistence.group_file("22222222-bbbb", "Haus B")
    assert one.name == "group.xml" and two.name == "group.xml"
    assert one.parent != two.parent  # different projects, different folders
    assert "Haus A" in str(one.parent)  # readable name as the prefix


def _project_log(tmp_path, monkeypatch, *, guid: str, name: str):
    from types import SimpleNamespace
    from typing import Any, cast
    from unittest.mock import MagicMock

    monkeypatch.setattr(persistence, "config_dir", lambda: tmp_path)
    log = TelegramLog(0)
    api = SimpleNamespace(
        project=SimpleNamespace(
            is_open=True,
            loading=False,
            get_project_metadata=lambda: SimpleNamespace(name=name),
            ensure_guid=lambda: guid,
            subscribe=lambda *_: lambda: None,
        )
    )
    return cast(
        Any,
        persistence.ProjectLog(
            cast(Any, api), log, MagicMock(), {"persist": True, "max_file_mb": 0}
        ),
    ), log


def test_autosave_tick_loads_the_open_projects_file(tmp_path, monkeypatch) -> None:
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-a", name="Haus A")
    # Seed a persisted file for this project.
    LogSaver(_log(7)).save(persistence.group_file("guid-a", "Haus A"), 0)

    recording.autosave_tick()  # first tick sees the project and loads its file
    assert len(log) == 7
    assert recording._owner_guid == "guid-a"


def test_autosave_tick_skips_while_loading(tmp_path, monkeypatch) -> None:
    # A transient load (e.g. a catalog import) must not reset tracking or reload over the live log.
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-a", name="Haus A")
    recording._owner_guid, recording._owner_name = "guid-a", "Haus A"
    for record in _telegrams(5):
        log.append(record)
    recording._api.project.loading = True
    recording.autosave_tick()
    assert len(log) == 5  # not reloaded/cleared
    assert recording._owner_guid == "guid-a"  # tracking preserved


def test_set_persist_off_flushes_once(tmp_path, monkeypatch) -> None:
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-b", name="Haus B")
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    for record in _telegrams(5):
        log.append(record)
    recording.set_persist(False)
    assert not recording._persist
    assert len(persistence.load(persistence.group_file("guid-b", "Haus B"))) == 5


def test_enabling_persist_keeps_current_recording(tmp_path, monkeypatch) -> None:
    # Switching persistence on mid-session must persist the live telegrams, not wipe them.
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-c", name="Haus C")
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording._persist = False  # start disabled
    for record in _telegrams(4):
        log.append(record)
    recording.set_persist(True)
    assert recording._persist and len(log) == 4  # kept
    # ...and written to this project's file.
    assert len(persistence.load(persistence.group_file("guid-c", "Haus C"))) == 4


# --- telegrams recorded before the log belongs to a project ----------------


def _seconds(records: list[MonitorRecord]) -> list[int]:
    return [r.ticks // 10_000_000 for r in records if r.is_telegram]


def _record(log: TelegramLog, count: int, start: int) -> None:
    for record in _telegrams(count, start):
        log.append(record)


def _without_project(tmp_path, monkeypatch, saved: int = 0):
    """A recording without a project. Project A, opened by setting ``is_open``, has ``saved``
    telegrams in its file."""
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-a", name="Haus A")
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording._api.project.is_open = False
    recording.autosave_tick()
    file = persistence.group_file("guid-a", "Haus A")
    if saved:
        assert LogSaver(_log(saved)).save(file, 0)
    return recording, log, file


@pytest.mark.parametrize("closing", [True, False])
def test_telegrams_recorded_before_the_first_project_stay(
    tmp_path, monkeypatch, closing: bool
) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=990_000_000))
    _record(log, 2, start=100)
    recording._api.project.is_open = True
    recording.autosave_tick()
    records = log.snapshot()
    assert _seconds(records) == [0, 1, 2, 100, 101]
    assert [r.kind for r in records].index(RecordKind.START) == 3
    assert [r.number for r in records] == [1, 2, 3, 4, 5, 6]
    # Not in the file yet, but the next save writes them.
    assert log.has_unsaved and recording._saver.changed(0)
    assert _seconds(persistence.load(file)) == [0, 1, 2]
    if closing:
        recording.flush_current()
    else:
        _autosave(recording)
        _written(recording)
    assert _seconds(persistence.load(file)) == [0, 1, 2, 100, 101]
    assert not log.has_unsaved and not recording._saver.changed(0)


def test_telegrams_recorded_before_a_project_without_saved_ones_stay(
    tmp_path, monkeypatch
) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch)
    _record(log, 2, start=100)
    recording._api.project.is_open = True
    recording.autosave_tick()
    recording.flush_current()
    assert _seconds(log.snapshot()) == [100, 101]
    assert _seconds(persistence.load(file)) == [100, 101]


@pytest.mark.parametrize("before", [0, 2])
def test_a_telegram_arriving_while_the_file_is_read_stays(
    tmp_path, monkeypatch, before: int
) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    _record(log, before, start=100)

    def read(data: bytes):
        _record(log, 1, start=200)
        return import_xml(data)

    recording._api.project.is_open = True
    with monkeypatch.context() as patch:
        patch.setattr(persistence, "import_xml", read)
        recording.autosave_tick()
    recording.flush_current()
    expected = [0, 1, 2, *range(100, 100 + before), 200]
    assert _seconds(log.snapshot()) == expected
    assert _seconds(persistence.load(file)) == expected


def test_a_recording_loaded_before_the_first_project_is_replaced(
    tmp_path, monkeypatch
) -> None:
    """It is in a file of its own already."""
    recording, log, _file = _without_project(tmp_path, monkeypatch, saved=3)
    log.replace(_telegrams(2, 100))
    recording._api.project.is_open = True
    recording.autosave_tick()
    assert _seconds(log.snapshot()) == [0, 1, 2]
    assert not log.has_unsaved and not recording._saver.changed(0)


@pytest.mark.parametrize("limit", [0, 10])
def test_only_what_was_recorded_after_a_loaded_recording_stays(
    tmp_path, monkeypatch, limit: int
) -> None:
    """The loaded one does not move into the project, nor push out its saved telegrams."""
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=9)
    log.set_max_records(limit)
    log.replace(_telegrams(10, 100))
    _record(log, 1, start=200)
    recording._api.project.is_open = True
    recording.autosave_tick()
    recording.flush_current()
    assert _seconds(log.snapshot()) == [*range(9), 200]
    assert _seconds(persistence.load(file)) == [*range(9), 200]


def test_an_exported_part_of_the_recording_stays(tmp_path, monkeypatch) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    _record(log, 2, start=100)
    log.mark_saved(log.state)
    _record(log, 1, start=200)
    recording._api.project.is_open = True
    recording.autosave_tick()
    recording.flush_current()
    assert _seconds(persistence.load(file)) == [0, 1, 2, 100, 101, 200]


def test_the_limits_keep_the_newest_of_both(tmp_path, monkeypatch) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=8)
    log.set_max_records(10)
    _record(log, 5, start=100)
    recording._api.project.is_open = True
    recording.autosave_tick()
    assert _seconds(log.snapshot()) == [3, 4, 5, 6, 7, 100, 101, 102, 103, 104]
    monkeypatch.setattr(persistence, "_MB", len(export_xml(_telegrams(6, 100))))
    recording.set_max_file_mb(1)
    recording.flush_current()
    assert _seconds(persistence.load(file))[-5:] == [100, 101, 102, 103, 104]
    assert len(persistence.load(file)) < 10


@pytest.mark.parametrize("renamed", [True, False])
def test_recorded_telegrams_stay_when_the_file_is_damaged(
    tmp_path, monkeypatch, renamed: bool
) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    file.write_bytes(b"damaged")
    _record(log, 2, start=100)

    def locked(_path: Path, _target: Path) -> Path:
        raise PermissionError("in use")

    recording._api.project.is_open = True
    with monkeypatch.context() as patch:
        if not renamed:
            patch.setattr(Path, "rename", locked)
        recording.autosave_tick()
    assert _seconds(log.snapshot()) == [100, 101]
    recording.flush_current()
    assert _seconds(persistence.load(file)) == [100, 101]
    [kept] = recording._kept_files
    assert kept.read_bytes() == b"damaged"


def test_enabling_persist_keeps_the_saved_telegrams(tmp_path, monkeypatch) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    recording._persist = False
    recording._api.project.is_open = True
    _record(log, 2, start=100)
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1, 2, 100, 101]
    assert _seconds(persistence.load(file)) == [0, 1, 2, 100, 101]
    assert not log.has_unsaved


def test_enabling_persist_keeps_the_saved_telegrams_after_a_start_entry(
    tmp_path, monkeypatch
) -> None:
    """The log is not empty with the entry of a new connection alone."""
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    recording._persist = False
    recording._api.project.is_open = True
    log.append(MonitorRecord(kind=RecordKind.START, ticks=990_000_000))
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1, 2]
    assert _seconds(persistence.load(file)) == [0, 1, 2]
    assert len(log) == len(persistence.load(file)) == 4


def test_enabling_persist_keeps_an_exported_recording(tmp_path, monkeypatch) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=3)
    recording._persist = False
    recording._api.project.is_open = True
    _record(log, 2, start=100)
    log.mark_saved()
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1, 2, 100, 101]
    assert _seconds(persistence.load(file)) == [0, 1, 2, 100, 101]


@pytest.mark.parametrize("more", [0, 2])
@pytest.mark.parametrize("limit", [0, 10])
def test_persist_off_and_on_doubles_nothing(
    tmp_path, monkeypatch, more: int, limit: int
) -> None:
    """Also when the count limit dropped telegrams since that the file has."""
    recording, log, file = _recording(tmp_path, monkeypatch, 10)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    log.set_max_records(limit)
    recording.set_persist(False)
    _record(log, more, start=100)
    recording.set_persist(True)
    expected = [*range(10), *range(100, 100 + more)]
    if limit:
        expected = expected[-10:]
    assert _seconds(log.snapshot()) == expected
    assert _seconds(persistence.load(file)) == expected


def test_disabling_persist_right_after_project_switch_keeps_both_projects(
    tmp_path, monkeypatch
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 3)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording.flush_current()
    _record(log, 2, start=10)
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(4)).save(file_b, 0)
    recording.set_persist(False)
    assert not recording.persist
    assert _seconds(persistence.load(file_a)) == [0, 1, 2, 10, 11]
    assert _seconds(persistence.load(file_b)) == [0, 1, 2, 3]
    assert _seconds(log.snapshot()) == [0, 1, 2, 3]
    # Switching on again afterwards in the same project doubles nothing and loses nothing.
    _record(log, 2, start=100)
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1, 2, 3, 100, 101]
    assert _seconds(persistence.load(file_b)) == [0, 1, 2, 3, 100, 101]


def test_disabling_persist_right_after_first_project_opens_keeps_saved_telegrams(
    tmp_path, monkeypatch
) -> None:
    recording, log, file = _without_project(tmp_path, monkeypatch, saved=4)
    _record(log, 2, start=100)
    recording._api.project.is_open = True
    recording.set_persist(False)
    assert not recording.persist
    assert _seconds(log.snapshot()) == [0, 1, 2, 3, 100, 101]
    assert _seconds(persistence.load(file)) == [0, 1, 2, 3, 100, 101]
    # Switching on again afterwards in the same project doubles nothing and loses nothing.
    _record(log, 2, start=200)
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1, 2, 3, 100, 101, 200, 201]
    assert _seconds(persistence.load(file)) == [0, 1, 2, 3, 100, 101, 200, 201]


def test_disabling_persist_while_next_project_loads_flushes_previous_owner(
    tmp_path, monkeypatch
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 3)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording.flush_current()
    _record(log, 2, start=10)
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(4)).save(file_b, 0)
    recording._api.project.loading = True
    recording.set_persist(False)
    assert not recording.persist
    assert _seconds(persistence.load(file_a)) == [0, 1, 2, 10, 11]
    assert _seconds(persistence.load(file_b)) == [0, 1, 2, 3]
    assert _seconds(log.snapshot()) == [0, 1, 2, 10, 11]


@pytest.mark.parametrize("more", [0, 2])
@pytest.mark.parametrize("limit", [0, 10])
def test_persist_on_without_a_project_doubles_nothing_in_the_same_project(
    tmp_path, monkeypatch, more: int, limit: int
) -> None:
    """Persist off with the project open, on again while none is, then the same project opens:
    its telegrams are in the log and in the file."""
    recording, log, file = _recording(tmp_path, monkeypatch, 10)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    log.set_max_records(limit)
    recording.set_persist(False)
    recording._api.project.is_open = False
    _record(log, more, start=100)
    recording.set_persist(True)
    assert not recording.saved_with_project()
    recording._api.project.is_open = True
    recording.autosave_tick()
    recording.flush_current()
    expected = [*range(10), *range(100, 100 + more)]
    if limit:
        expected = expected[-10:]
    assert _seconds(log.snapshot()) == expected
    assert _seconds(persistence.load(file)) == expected


@pytest.mark.parametrize("more", [0, 2])
def test_saved_telegrams_of_another_project_do_not_move_to_the_next_one(
    tmp_path, monkeypatch, more: int
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording.set_persist(False)
    recording._api.project.is_open = False
    recording.set_persist(True)
    _record(log, more, start=100)
    recording._api.project.is_open = True
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(2)).save(file_b, 0)
    recording.autosave_tick()
    recording.flush_current()
    expected = [0, 1, *range(100, 100 + more)]
    assert _seconds(log.snapshot()) == expected
    assert _seconds(persistence.load(file_b)) == expected
    assert len(persistence.load(file_a)) == 5


@pytest.mark.parametrize(
    ("more", "exported"),
    [(0, False), (2, False), (2, True)],
)
def test_enabling_persist_in_another_project_keeps_only_new_telegrams(
    tmp_path, monkeypatch, more: int, exported: bool
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording.set_persist(False)
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(2)).save(file_b, 0)
    if more:
        _record(log, more, start=100)
    if exported:
        log.mark_saved()
    recording.set_persist(True)
    expected = [0, 1, *range(100, 100 + more)]
    assert _seconds(log.snapshot()) == expected
    assert _seconds(persistence.load(file_b)) == expected
    assert len(persistence.load(file_a)) == 5


def test_enabling_persist_in_another_project_with_only_a_start_entry(
    tmp_path, monkeypatch
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    recording.set_persist(False)
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(2)).save(file_b, 0)
    log.append(MonitorRecord(kind=RecordKind.START, ticks=990_000_000))
    start = MonitorRecord(kind=RecordKind.START, ticks=995_000_000)
    recording._going_on = lambda: [start]
    recording.set_persist(True)
    assert _seconds(log.snapshot()) == [0, 1]
    assert [record.kind for record in log.snapshot()] == [
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
        RecordKind.START,
    ]
    assert log.last() is start
    assert _seconds(persistence.load(file_b)) == [0, 1]
    assert len(persistence.load(file_b)) == 2
    assert len(persistence.load(file_a)) == 5


@pytest.mark.parametrize("exported", [False, True])
def test_enabling_persist_in_another_project_keeps_running_start_entry(
    tmp_path, monkeypatch, exported: bool
) -> None:
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-a", name="Haus A")
    recording.autosave_tick()
    monkeypatch.setattr(recording, "_save_setting", lambda *_: None)
    start_a = MonitorRecord(
        kind=RecordKind.START,
        ticks=10_000_000,
        connection_name="KNX/IP",
        mode=Mode.LINK_LAYER,
    )
    log.append(start_a)
    _record(log, 5, start=2)
    recording.set_persist(False)
    file_a = persistence.group_file("guid-a", "Haus A")
    _open(recording, "guid-b", "Haus B")
    file_b = persistence.group_file("guid-b", "Haus B")
    assert LogSaver(_log(2)).save(file_b, 0)
    _record(log, 2, start=100)
    if exported:
        log.mark_saved()
    recording.set_persist(True)
    expected_kinds = [
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
    ]
    expected_ticks = [0, 10_000_000, 1_000_000_000, 1_000_000_000, 1_010_000_000]
    snapshot = log.snapshot()
    assert [record.kind for record in snapshot] == expected_kinds
    assert [record.ticks for record in snapshot] == expected_ticks
    assert snapshot[2] is not start_a and start_a.ticks == 10_000_000
    assert snapshot[2].connection_name == "KNX/IP"
    assert snapshot[2].mode is Mode.LINK_LAYER
    saved_b = persistence.load(file_b)
    assert [record.kind for record in saved_b] == expected_kinds
    assert [record.ticks for record in saved_b] == expected_ticks
    saved_a = persistence.load(file_a)
    assert [record.kind for record in saved_a] == [
        RecordKind.START,
        *([RecordKind.TELEGRAM] * 5),
    ]


# --- writing in the background --------------------------------------------


class _Gate:
    """Holds the background write before its first record until it is opened."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.opened = threading.Event()

    def row(self, record: MonitorRecord) -> bytes:
        if threading.current_thread().name == "Monitor-Save":
            self.reached.set()
            assert self.opened.wait(30)
        return export_row(record)


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gate]:
    gate = _Gate()
    monkeypatch.setattr(persistence, "export_row", gate.row)
    yield gate
    gate.opened.set()


def _autosave(recording) -> None:
    """A frame in which the next autosave is due."""
    recording._last_autosave = -math.inf
    recording.autosave_tick()


def _written(recording) -> None:
    """Wait for the write in the background."""
    thread = recording._saver._thread
    assert thread is not None
    thread.join(30)
    assert not recording._saver.writing


def _while_writing(gate: _Gate, action: Callable[[], None]) -> None:
    """Run ``action``, which waits for the write in the background, and let that go on."""
    thread = threading.Thread(target=action)
    thread.start()
    gate.opened.set()
    thread.join(30)
    assert not thread.is_alive()


def _open(recording, guid: str, name: str) -> None:
    """Another project is open now, as after its load."""
    recording._api.project.ensure_guid = lambda: guid
    recording._api.project.get_project_metadata = lambda: type(
        "Info", (), {"name": name}
    )


def _recording(tmp_path, monkeypatch, count: int):
    """A recording with project A open and ``count`` telegrams recorded."""
    recording, log = _project_log(tmp_path, monkeypatch, guid="guid-a", name="Haus A")
    recording.autosave_tick()
    for record in _telegrams(count):
        log.append(record)
    return recording, log, persistence.group_file("guid-a", "Haus A")


def test_autosave_writes_in_the_background(tmp_path, monkeypatch, gate) -> None:
    recording, log, file = _recording(tmp_path, monkeypatch, 5)
    recording.autosave_tick()
    assert not recording._saver.writing  # not due yet
    _autosave(recording)
    assert gate.reached.wait(30)  # another thread writes, and the frame is over
    assert recording._saver.writing and not file.exists()
    # Telegrams go on arriving, and the frames start no second write meanwhile.
    writer = recording._saver._thread
    log.append(_telegrams(1)[0])
    _autosave(recording)
    assert recording._saver._thread is writer
    gate.opened.set()
    _written(recording)
    assert len(persistence.load(file)) == 5
    assert log.has_unsaved  # the sixth is not in the file
    _autosave(recording)
    _written(recording)
    assert len(persistence.load(file)) == 6
    assert not log.has_unsaved
    # Nothing new: no write.
    writer = recording._saver._thread
    _autosave(recording)
    assert recording._saver._thread is writer


def test_closing_during_a_write_saves_everything(tmp_path, monkeypatch, gate) -> None:
    """At the exit and when a project closes, also the telegrams since the write began."""
    recording, log, file = _recording(tmp_path, monkeypatch, 5)
    _autosave(recording)
    assert gate.reached.wait(30)
    log.append(_telegrams(1)[0])
    _while_writing(gate, recording.flush_current)
    assert len(persistence.load(file)) == 6
    assert not recording._saver.writing and not log.has_unsaved


def test_clearing_during_a_write_empties_the_file(tmp_path, monkeypatch, gate) -> None:
    recording, log, file = _recording(tmp_path, monkeypatch, 5)
    _autosave(recording)
    assert gate.reached.wait(30)
    log.clear()
    log.append(_telegrams(1)[0])
    _while_writing(gate, recording.flush_current)
    assert len(persistence.load(file)) == 1


def test_a_project_switch_during_a_write_keeps_the_recordings_apart(
    tmp_path, monkeypatch, gate
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    file_b = persistence.group_file("guid-b", "Haus B")
    LogSaver(_log(2)).save(file_b, 0)
    _autosave(recording)
    assert gate.reached.wait(30)
    _open(recording, "guid-b", "Haus B")
    _while_writing(gate, recording.autosave_tick)
    assert len(log) == 2
    assert len(persistence.load(file_a)) == 5
    log.append(_telegrams(1)[0])
    _autosave(recording)
    _written(recording)
    assert len(persistence.load(file_a)) == 5
    assert len(persistence.load(file_b)) == 3


def test_telegrams_after_closing_stay_with_the_project_they_were_shown_for(
    tmp_path, monkeypatch
) -> None:
    """While the next project loads, the log still is the last one's."""
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    recording.flush_current()
    recording._api.project.loading = True
    log.append(_telegrams(1)[0])
    _autosave(recording)
    recording._api.project.loading = False
    _open(recording, "guid-b", "Haus B")
    recording.autosave_tick()
    assert len(persistence.load(file_a)) == 6
    assert len(log) == 0
    assert not persistence.group_file("guid-b", "Haus B").exists()


def test_a_recording_loaded_without_a_project_replaces_no_saved_one(
    tmp_path, monkeypatch
) -> None:
    recording, log, file_a = _recording(tmp_path, monkeypatch, 5)
    recording.flush_current()
    log.replace(_telegrams(1))  # a file loaded into the monitor
    _open(recording, "guid-b", "Haus B")
    recording.autosave_tick()
    assert len(persistence.load(file_a)) == 5


def test_save_as_goes_on_with_the_same_recording(tmp_path, monkeypatch) -> None:
    """It closes the project and opens the copy, which has the same GUID."""
    recording, log, file = _recording(tmp_path, monkeypatch, 5)
    recording.flush_current()
    log.append(_telegrams(1)[0])
    _open(recording, "guid-a", "Copy")
    _autosave(recording)
    _written(recording)
    assert len(log) == 6
    assert len(persistence.load(file)) == 6


def test_a_failed_autosave_is_tried_again(tmp_path, monkeypatch) -> None:
    recording, log, file = _recording(tmp_path, monkeypatch, 5)
    recording.flush_current()
    log.append(_telegrams(1)[0])
    blocked = file.with_name("group.xml.tmp")
    blocked.mkdir()
    _autosave(recording)
    _written(recording)
    assert len(persistence.load(file)) == 5
    blocked.rmdir()
    _autosave(recording)
    _written(recording)
    assert len(persistence.load(file)) == 6


def test_a_running_recording_goes_on_after_the_loaded_telegrams(tmp_path: Path) -> None:
    path = tmp_path / "group.xml"
    LogSaver(_log(3)).save(path, 0)
    log = _log(2)
    start = MonitorRecord(kind=RecordKind.START, ticks=5)
    saver = LogSaver(log)
    saver.restore(path, 0, going_on=lambda: [start])
    assert [record.number for record in log.snapshot()] == [1, 2, 3, 4]
    assert log.last() is start
    # The start entry alone is no reason to write the file.
    assert not saver.changed(0)


def test_telegrams_that_stay_get_no_second_start_entry(tmp_path: Path) -> None:
    path = tmp_path / "group.xml"
    LogSaver(_log(3)).save(path, 0)
    log = _log(5)
    start = MonitorRecord(kind=RecordKind.START, ticks=5)
    LogSaver(log).restore(path, 0, None, "unsaved", lambda: [start])
    assert len(log) == 5
    assert all(record.kind is RecordKind.TELEGRAM for record in log.snapshot())
