"""The actions of a monitor's window: no recording is lost without a question, Export writes what
was chosen, and Replay sends only what it may. Nothing reaches a bus: the frames the editor would
send are collected instead."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.write_guard import set_protected
from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.formatting import (
    COLUMN_INDEX,
    COLUMNS,
    GroupAddressEntry,
    ProjectIndex,
)
from editor_gui.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from editor_gui.plugins.monitor.service import MonitorKind, MonitorService
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.xmlio import import_xml

_SECURE = bytes.fromhex("2900BCE0110108010A03F1100000000000")


def telegram(address: str, value: int | None = 1, seconds: float = 0) -> MonitorRecord:
    """A received write of ``value`` (None: a read) to ``address``."""
    payload = GroupValueRead() if value is None else GroupValueWrite(DPTBinary(value))
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND,
        data=CEMILData.init_from_telegram(
            Telegram(
                destination_address=GroupAddress(address),
                payload=payload,
                source_address=IndividualAddress("1.1.5"),
            )
        ),
    ).to_knx()
    return MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=int(seconds * TICKS_PER_SECOND), raw=raw
    )


def _addresses(records: list[MonitorRecord]) -> list[str]:
    """The group addresses of the telegrams among ``records``."""
    return [
        str(GroupAddress(record.frame.destination))
        for record in records
        if record.frame is not None and record.frame.destination is not None
    ]


class Monitor:
    """One monitor of a connected editor, on a screen."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        self.kind = kind
        self.connection = ConnectionService()
        self.connection.set_logger(MagicMock())
        self.connection.set_connection(XKNX(), None)
        self.sent: list[CEMIFrame] = []
        self.on_send: Callable[[], None] = lambda: None
        monkeypatch.setattr(self.connection, "send_cemi", self._send)
        self.service = MonitorService(self.connection)
        self.notices: list[str] = []
        self.view = TelegramView(
            kind, self.service, self.connection, self.notices.append
        )
        self.index = ProjectIndex(
            group_addresses={
                GroupAddress("1/2/3").raw: GroupAddressEntry(
                    "1/2/3", "Kitchen", "DPST-1-1"
                )
            }
        )
        self.screen = Screen(monkeypatch, lambda: self.view.render(self.index, None))

    def _send(self, raw: bytes) -> object:
        self.sent.append(CEMIFrame.from_knx(raw))
        self.on_send()
        return object()

    @property
    def log(self):
        return self.service.channel(self.kind).log

    def record(self, *records: MonitorRecord) -> None:
        for record in records:
            self.log.append(record)

    def press(self, icon: str, name: str) -> None:
        """Press a button of the toolbar."""
        self.screen.click(f"{icon}##{name}_{self.kind.value}")

    def clear(self) -> None:
        self.press(table.ICON_CLEAR, S.MONITOR_CLEAR)

    def ask_import(self) -> None:
        self.press(table.ICON_IMPORT, S.TOOL_IMPORT)

    def replay(self) -> None:
        self.press(table.ICON_REPLAY, S.TOOL_REPLAY)

    def replay_ended(self) -> None:
        """Wait for the replay, then draw what it reports."""
        end = time.monotonic() + 30
        while self.service.replaying:
            assert time.monotonic() < end
            time.sleep(0.001)
        self.screen.frame()

    def export(self, path: Path, scope: str | None = None) -> None:
        self.press(table.ICON_EXPORT, S.TOOL_EXPORT)
        if scope is not None:
            self.screen.click(scope)
        self.screen.click(S.BTN_OK)
        self.screen.saving[-1].choose(path)
        self.screen.frame()
        self.screen.frame()  # with the message

    def select(self, *records: MonitorRecord) -> None:
        self.screen.frame()  # only what is shown can be selected
        self.view.selected = {record.number for record in records}

    @property
    def sent_to(self) -> list[str]:
        return [
            str(frame.data.dst_addr)
            for frame in self.sent
            if isinstance(frame.data, CEMILData)
        ]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def monitor(context: None, monkeypatch: pytest.MonkeyPatch) -> Monitor:
    return Monitor(monkeypatch, MonitorKind.GROUP)


@pytest.fixture
def protected() -> Iterator[None]:
    set_protected(["7/0/"])
    yield
    set_protected([])


# --- unsaved telegrams ----------------------------------------------------


def test_clear_asks_before_unsaved_telegrams_go(monitor: Monitor) -> None:
    monitor.record(telegram("1/2/3"), telegram("1/2/4"))
    monitor.clear()
    assert monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    assert len(monitor.log) == 2
    monitor.screen.click(S.BTN_NO)
    assert not monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    assert _addresses(monitor.log.snapshot()) == ["1/2/3", "1/2/4"]
    assert monitor.log.has_unsaved
    monitor.clear()
    monitor.screen.click(S.BTN_YES)
    assert len(monitor.log) == 0


@pytest.mark.parametrize("recording", [True, False])
def test_import_asks_before_unsaved_telegrams_go(
    monitor: Monitor, tmp_path: Path, recording: bool
) -> None:
    monitor.service.channel(monitor.kind).recording = recording
    monitor.record(telegram("1/2/3"))
    monitor.ask_import()
    assert monitor.screen.shows(S.QUESTION_IMPORT_UNSAVED)
    monitor.screen.click(S.BTN_NO)
    assert not monitor.screen.opening
    assert _addresses(monitor.log.snapshot()) == ["1/2/3"]
    monitor.ask_import()
    monitor.screen.click(S.BTN_YES)
    # Still there until a file is chosen, and when none is.
    assert _addresses(monitor.log.snapshot()) == ["1/2/3"]
    monitor.screen.opening[-1].choose("")
    monitor.screen.frame()
    assert _addresses(monitor.log.snapshot()) == ["1/2/3"]


def test_import_asks_before_it_stops_a_recording(monitor: Monitor) -> None:
    """Also with nothing unsaved; a stopped monitor is not asked about."""
    monitor.ask_import()
    assert monitor.screen.shows(S.QUESTION_IMPORT)
    monitor.screen.click(S.BTN_NO)
    assert not monitor.screen.opening
    monitor.service.stop(monitor.kind)
    monitor.ask_import()
    assert len(monitor.screen.opening) == 1


def test_after_an_export_of_everything_nothing_is_unsaved(
    monitor: Monitor, tmp_path: Path
) -> None:
    monitor.service.stop(monitor.kind)
    monitor.record(telegram("1/2/3"), telegram("1/2/4"))
    monitor.export(tmp_path / "all.xml")
    monitor.ask_import()
    assert len(monitor.screen.opening) == 1  # at once
    monitor.screen.opening[-1].choose("")
    monitor.screen.frame()
    monitor.clear()
    assert len(monitor.log) == 0


@pytest.mark.parametrize("scope", ["selected", "filtered"])
def test_after_an_export_of_a_part_the_rest_is_unsaved(
    monitor: Monitor, tmp_path: Path, scope: str
) -> None:
    kitchen, other = telegram("1/2/3"), telegram("1/2/4")
    monitor.record(kitchen, other)
    if scope == "selected":
        monitor.select(kitchen)
        label = S.SCOPE_SELECTED
    else:
        monitor.view.filter = "kitchen"
        label = S.SCOPE_FILTERED
    monitor.export(tmp_path / "part.xml", label.format(count=1))
    monitor.clear()
    assert monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    monitor.screen.click(S.BTN_NO)
    monitor.ask_import()
    assert monitor.screen.shows(S.QUESTION_IMPORT_UNSAVED)
    assert len(monitor.log) == 2


def test_telegrams_during_the_save_dialog_stay_unsaved(
    monitor: Monitor, tmp_path: Path
) -> None:
    path = tmp_path / "log.xml"
    monitor.record(telegram("1/2/3"))
    monitor.press(table.ICON_EXPORT, S.TOOL_EXPORT)
    monitor.screen.click(S.BTN_OK)
    monitor.record(telegram("1/2/4"))
    monitor.screen.saving[-1].choose(path)
    monitor.screen.frame()
    assert _addresses(import_xml(path.read_bytes()).records) == ["1/2/3"]
    monitor.clear()
    assert monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    assert len(monitor.log) == 2


# --- export and import ----------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("all", ["1/2/3", "1/2/4", "1/2/3", "1/2/5"]),
        ("selected", ["1/2/4", "1/2/5"]),
        ("filtered", ["1/2/3", "1/2/3"]),
    ],
)
def test_export_writes_the_chosen_telegrams(
    monitor: Monitor, tmp_path: Path, scope: str, expected: list[str]
) -> None:
    records = [
        telegram(address, value, seconds)
        for seconds, (address, value) in enumerate(
            [("1/2/3", 1), ("1/2/4", 0), ("1/2/3", None), ("1/2/5", 1)]
        )
    ]
    monitor.record(*records)
    monitor.select(records[1], records[3])
    monitor.view.filter = "kitchen"
    label = {
        "all": S.SCOPE_ALL.format(count=4),
        "selected": S.SCOPE_SELECTED.format(count=2),
        "filtered": S.SCOPE_FILTERED.format(count=2),
    }[scope]
    path = tmp_path / f"{scope}.xml"
    monitor.export(path, label)
    count = len(expected)
    assert monitor.screen.shows(S.EXPORTED(count).format(count=count, path=path))
    chosen = [r for r in records if _addresses([r])[0] in expected]
    if scope == "all":
        assert chosen == records

    # Imported again: the same telegrams at the same times, and the recording has stopped.
    monitor.view.filter = ""
    monitor.ask_import()
    monitor.screen.click(S.BTN_YES)
    monitor.screen.opening[-1].choose(path)
    monitor.screen.frame()
    loaded = monitor.log.snapshot()
    assert _addresses(loaded) == expected
    assert [(r.raw, r.ticks) for r in loaded] == [(r.raw, r.ticks) for r in chosen]
    assert not monitor.service.channel(monitor.kind).recording
    assert not monitor.view.selected


def test_a_canceled_scope_or_save_dialog_exports_nothing(
    monitor: Monitor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A file written without a path would go to the working directory.
    monkeypatch.chdir(tmp_path)
    monitor.record(telegram("1/2/3"))
    monitor.press(table.ICON_EXPORT, S.TOOL_EXPORT)
    monitor.screen.click(S.BTN_CANCEL)
    assert not monitor.screen.saving
    monitor.press(table.ICON_EXPORT, S.TOOL_EXPORT)
    monitor.screen.click(S.BTN_OK)
    monitor.screen.saving[-1].choose("")
    monitor.screen.frame()
    assert monitor.log.has_unsaved
    assert not list(tmp_path.iterdir())


def _full_disk(_path: Path, _data: bytes) -> int:
    raise OSError(28, "No space left on device")


def test_a_failed_export_keeps_the_recording_unsaved(
    monitor: Monitor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor.record(telegram("1/2/3"))
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", _full_disk)
        monitor.export(tmp_path / "log.xml")
    assert monitor.screen.shows(
        S.EXPORT_FAILED.format(error="[Errno 28] No space left on device")
    )
    assert monitor.log.has_unsaved
    monitor.clear()
    assert monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    assert len(monitor.log) == 1


def test_an_export_into_a_missing_folder_fails(
    monitor: Monitor, tmp_path: Path
) -> None:
    prefix = S.EXPORT_FAILED.format(error="")
    monitor.record(telegram("1/2/3"))
    monitor.export(tmp_path / "gone" / "log.xml")
    assert any(text.startswith(prefix) for text in monitor.screen.texts)
    assert monitor.log.has_unsaved


@pytest.mark.parametrize(
    "content",
    [
        b'<CommunicationLog xmlns="http://knx.org/xml/telegrams/01"><Telegram ',
        b"<Other />",
        b'<?xml version="1.0" encoding="unheard-of"?><CommunicationLog />',
        b"",
        None,  # no such file
    ],
)
def test_a_failed_import_keeps_the_recording(
    monitor: Monitor, tmp_path: Path, content: bytes | None
) -> None:
    path = tmp_path / "log.xml"
    if content is not None:
        path.write_bytes(content)
    kept = telegram("1/2/3")
    monitor.record(kept)
    monitor.select(kept)
    monitor.ask_import()
    monitor.screen.click(S.BTN_YES)
    monitor.screen.opening[-1].choose(path)
    monitor.screen.frame()
    monitor.screen.frame()
    prefix = S.IMPORT_FAILED.format(error="")
    assert any(text.startswith(prefix) for text in monitor.screen.texts)
    assert monitor.log.snapshot() == [kept]
    assert monitor.log.has_unsaved
    assert monitor.view.selected == {kept.number}
    assert monitor.service.channel(monitor.kind).recording


def test_an_import_names_what_it_skipped(monitor: Monitor, tmp_path: Path) -> None:
    path = tmp_path / "log.xml"
    path.write_text(
        '<CommunicationLog xmlns="http://knx.org/xml/telegrams/01">'
        '<Telegram Timestamp="2026-01-01T00:00:00Z" FrameFormat="Other" RawData="00" />'
        '<Comment Timestamp="2026-01-01T00:00:00Z">x</Comment></CommunicationLog>'
    )
    monitor.service.stop(monitor.kind)
    monitor.ask_import()
    monitor.screen.opening[-1].choose(path)
    monitor.screen.frame()
    monitor.screen.frame()
    loaded = S.IMPORTED(1).format(count=1, path=path)
    assert monitor.screen.shows(f"{loaded}. {S.IMPORT_SKIPPED(1).format(count=1)}")


# --- replay ---------------------------------------------------------------


def test_replay_sends_the_selected_telegrams(monitor: Monitor) -> None:
    records = [telegram("1/2/3"), telegram("1/2/4", 0), telegram("1/2/5", None)]
    monitor.record(*records)
    monitor.select(records[1], records[2])
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/4", "1/2/5"]
    assert all(frame.code is CEMIMessageCode.L_DATA_REQ for frame in monitor.sent)
    assert monitor.screen.shows(S.REPLAY_FINISHED(2).format(count=2))


def test_replay_sends_all_when_none_is_selected(monitor: Monitor) -> None:
    monitor.record(telegram("1/2/3"), telegram("1/2/4"), telegram("1/2/5"))
    monitor.view.filter = "kitchen"  # not a selection
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/3", "1/2/4", "1/2/5"]
    assert monitor.screen.shows(S.REPLAY_FINISHED(3).format(count=3))


def test_each_replay_is_reported_also_one_that_ends_at_once(
    monitor: Monitor, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AtOnce(threading.Thread):
        def start(self) -> None:
            self.run()

    monkeypatch.setattr(threading, "Thread", AtOnce)
    monitor.record(telegram("1/2/3"))
    for _ in range(2):
        monitor.replay()
        assert monitor.screen.shows(S.REPLAY_FINISHED(1).format(count=1))
        monitor.view._message = None  # pyright: ignore[reportPrivateUsage]


def test_a_canceled_replay_reports_what_it_sent(monitor: Monitor) -> None:
    monitor.record(telegram("1/2/3"), telegram("1/2/4"), telegram("1/2/5", seconds=600))
    monitor.replay()
    end = time.monotonic() + 30
    while len(monitor.sent) < 2:
        assert time.monotonic() < end
        time.sleep(0.001)
    monitor.press(table.ICON_STOP_REPLAY, S.TOOL_STOP_REPLAY)
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/3", "1/2/4"]
    assert monitor.screen.shows(S.REPLAY_CANCELLED(2).format(count=2))


def test_replay_sends_nothing_while_bus_writes_are_blocked(monitor: Monitor) -> None:
    monitor.connection.block_bus_writes = True
    monitor.record(telegram("1/2/3"), telegram("1/2/4", None))
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent == []
    assert monitor.screen.shows(S.REPLAY_BLOCKED)
    assert not any(
        S.REPLAY_FINISHED(count).format(count=count) in monitor.screen.texts
        for count in range(3)
    )


def test_replay_sends_only_reads_while_bus_writes_are_blocked(
    monitor: Monitor,
) -> None:
    monitor.connection.block_bus_writes = True
    write = telegram("1/2/3")
    reads = [telegram("1/2/4", None), telegram("1/2/5", None)]
    monitor.record(write, *reads)
    monitor.select(*reads)
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/4", "1/2/5"]
    assert monitor.screen.shows(S.REPLAY_FINISHED(2).format(count=2))


def test_blocking_bus_writes_during_a_replay_counts_only_what_was_sent(
    monitor: Monitor,
) -> None:
    def block() -> None:
        monitor.connection.block_bus_writes = True

    monitor.on_send = block
    monitor.record(telegram("1/2/3"), telegram("1/2/4"), telegram("1/2/5"))
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/3"]
    assert monitor.screen.shows(S.REPLAY_FINISHED(1).format(count=1))


def test_a_replay_without_a_connection_counts_nothing(
    monitor: Monitor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The connection closes just as it starts: ``send_cemi`` sends nothing."""
    monkeypatch.setattr(monitor.connection, "send_cemi", lambda _raw: None)
    monitor.record(telegram("1/2/3"))
    monitor.replay()
    monitor.replay_ended()
    assert monitor.screen.shows(S.REPLAY_FINISHED(0).format(count=0))


def test_replay_leaves_out_secured_telegrams(monitor: Monitor) -> None:
    secured = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=_SECURE)
    monitor.record(secured, telegram("1/2/3"))
    skipped = S.REPLAY_SECURE_SKIPPED(1).format(count=1)
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent_to == ["1/2/3"]
    assert monitor.notices == [skipped]
    assert monitor.screen.shows(S.REPLAY_FINISHED(1).format(count=1))
    monitor.select(secured)
    monitor.replay()
    assert monitor.screen.shows(f"{skipped}. {S.REPLAY_NOTHING}")
    assert monitor.sent_to == ["1/2/3"]


def test_replay_sends_nothing_to_a_protected_group_address(
    monitor: Monitor, protected: None
) -> None:
    monitor.record(telegram("1/2/3"), telegram("7/0/1", None))
    monitor.replay()
    monitor.replay_ended()
    assert monitor.sent == []
    assert monitor.screen.shows(S.REPLAY_PROTECTED)


def test_a_selection_does_not_go_over_to_other_telegrams(monitor: Monitor) -> None:
    """Another project's log replaces the one shown and counts its telegrams from 1 again: the
    ones with the numbers selected before are not selected, so not replayed alone."""
    old = [telegram("1/2/3"), telegram("1/2/4")]
    monitor.record(*old)
    monitor.select(old[1])
    monitor.screen.frame()
    monitor.log.replace([telegram("5/0/1"), telegram("5/0/2"), telegram("5/0/3")])
    monitor.screen.frame()
    assert not monitor.view.selected
    # Records dropped from the beginning leave the others selected.
    shown = monitor.log.snapshot()
    monitor.select(shown[2])
    monitor.record(*[telegram("5/0/4") for _ in range(8)])
    monitor.log.set_max_records(10)
    monitor.screen.frame()
    assert monitor.view.selected_records() == [shown[2]]


# --- bus monitor ----------------------------------------------------------


@pytest.fixture
def bus_monitor(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> tuple[Monitor, list[str]]:
    monitor = Monitor(monkeypatch, MonitorKind.BUS)
    started: list[str] = []
    monkeypatch.setattr(
        monitor.connection, "start_busmonitor", lambda: started.append("start")
    )
    return monitor, started


def test_the_bus_monitor_starts_only_after_yes(
    bus_monitor: tuple[Monitor, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor, started = bus_monitor
    monkeypatch.setattr(monitor.connection, "busmonitor_supported", lambda: True)
    monitor.press(table.ICON_START, S.TOOL_START)
    assert monitor.screen.shows(S.BUSMON_CONFIRM_TEXT)
    assert started == []
    monitor.screen.click(S.BTN_NO)
    assert started == []
    monitor.press(table.ICON_START, S.TOOL_START)
    monitor.screen.click(S.BTN_YES)
    assert started == ["start"]


def test_an_unsupported_connection_gets_the_reason_instead_of_the_question(
    bus_monitor: tuple[Monitor, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor, started = bus_monitor
    monkeypatch.setattr(monitor.connection, "busmonitor_supported", lambda: False)
    monkeypatch.setattr(
        monitor.connection, "busmonitor_unsupported_error", lambda: "routing"
    )
    monitor.press(table.ICON_START, S.TOOL_START)
    assert monitor.screen.shows(S.BUSMON_UNSUPPORTED_CONNECTION)
    assert not monitor.screen.shows(S.BUSMON_CONFIRM_TEXT)
    assert started == []


# --- copy -----------------------------------------------------------------


def _copied(monitor: Monitor) -> list[dict[str, str]]:
    """The clipboard's rows by their column headers."""
    # Not the clipboard of the machine the tests run on: other processes use it too.
    clipboard = [""]

    def set_text(_context: object, text: str) -> None:
        clipboard[0] = text

    imgui.get_platform_io().platform_set_clipboard_text_fn = set_text
    monitor.press(table.ICON_COPY, S.TOOL_COPY)
    header, *rows = clipboard[0].split("\n")
    return [dict(zip(header.split("\t"), row.split("\t"), strict=True)) for row in rows]


def test_copy_gives_the_selected_rows_as_shown(monitor: Monitor) -> None:
    records = [telegram("1/2/3"), telegram("1/2/4", 0), telegram("1/2/3", 0)]
    monitor.record(*records)
    monitor.select(records[0], records[2])
    monitor.screen.frame()
    rows = _copied(monitor)
    address = COLUMNS[COLUMN_INDEX["destination_address"]].label
    name = COLUMNS[COLUMN_INDEX["destination_name"]].label
    info = COLUMNS[COLUMN_INDEX["info"]].label
    assert [(row[address], row[name]) for row in rows] == [("1/2/3", "Kitchen")] * 2
    assert rows[0][info] != rows[1][info]
    # Every value as the table shows it, and no column that is hidden.
    first = COLUMNS[0].label
    for row in rows:
        for column, value in row.items():
            assert not value or column == first or value in monitor.screen.texts
    hidden = COLUMNS[COLUMN_INDEX["raw_data"]].label
    assert hidden not in rows[0]
    monitor.view.extended = True
    monitor.screen.frame()
    assert hidden in _copied(monitor)[0]


def test_copy_gives_all_shown_rows_when_none_is_selected(monitor: Monitor) -> None:
    monitor.record(telegram("1/2/3"), telegram("1/2/4"), telegram("1/2/3"))
    monitor.view.filter = "kitchen"
    monitor.screen.frame()
    address = COLUMNS[COLUMN_INDEX["destination_address"]].label
    assert [row[address] for row in _copied(monitor)] == ["1/2/3", "1/2/3"]


def test_telegrams_and_state_in_the_toolbar(monitor: Monitor) -> None:
    monitor.service.on_connected()
    monitor.record(telegram("1/2/3"))
    monitor.screen.frame()
    assert monitor.screen.shows(S.STATUS_RECORDING)
    monitor.press(table.ICON_STOP, S.TOOL_STOP)
    assert monitor.screen.shows(S.STATUS_STOPPED)
    monitor.press(table.ICON_START, S.TOOL_START)
    assert monitor.screen.shows(S.STATUS_RECORDING)
    kinds: list[Any] = [record.kind for record in monitor.log.snapshot()]
    assert kinds == [
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.STOP,
        RecordKind.START,
    ]


# --- filtering again ------------------------------------------------------


class Scrolled(Monitor):
    """A monitor of 2,000 telegrams, every second one to the kitchen (1/2/3), filtered for it and
    scrolled into the middle. Each further frame filters only 256 telegrams."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        # The numbers of the telegrams in view in the last frame.
        self.in_view: list[int] = []
        row_selectable = table.row_selectable

        def note_row(label: str, *args: Any) -> tuple[bool, bool]:
            result = row_selectable(label, *args)
            if imgui.is_item_visible():
                self.in_view.append(int(label.rpartition("_")[2]))
            return result

        monkeypatch.setattr(table, "row_selectable", note_row)
        self.log.set_max_records(2000)
        self.record(*[self.nth(i) for i in range(2000)])
        with monkeypatch.context() as patch:
            patch.setattr(table, "_FILTER_BUDGET", 60.0)
            self.view.filter = "kitchen"
            self.frame()
        self.frame()
        imgui.get_io().add_mouse_pos_event(400, 400)
        self.frame()
        for _ in range(20):
            self.wheel(5)
        assert self.numbers == list(range(1, 2000, 2))
        assert 100 < self.in_view[0] < self.in_view[-1] < 1900
        monkeypatch.setattr(table, "_FILTER_BUDGET", -1.0)

    @staticmethod
    def nth(i: int) -> MonitorRecord:
        return telegram("1/2/3" if i % 2 == 0 else "1/2/4", i // 2 % 2, i)

    @property
    def numbers(self) -> list[int]:
        """The telegrams the table lists, in view or not."""
        return [record.number for record in self.view.view]

    def frame(self) -> None:
        self.in_view = []
        self.screen.frame()

    def wheel(self, up: float) -> None:
        imgui.get_io().add_mouse_wheel_event(0, up)
        self.frame()

    def rename(self, **names: str) -> None:
        """Another revision of the project, in which 1/2/3 and 1/2/4 have these names."""
        self.index = replace(
            self.index,
            revision=object(),
            group_addresses={
                GroupAddress(address).raw: GroupAddressEntry(address, name, "DPST-1-1")
                for address, name in (
                    ("1/2/3", names.get("third", "Kitchen")),
                    ("1/2/4", names.get("fourth", "")),
                )
            },
        )

    def filtered(self) -> int:
        """Draw until the filter is through; the number of frames."""
        frames = 0
        while True:
            self.frame()
            frames += 1
            if not self.view.filtering:
                return frames
            assert frames < 100

    def anew(self) -> list[int]:
        """What a filter started now finds."""
        view = TelegramView(self.kind, self.service, self.connection)
        view.filter = self.view.filter
        view.address_filters = self.view.address_filters
        view.update_view(self.index)
        while view.filtering:
            view.update_view(self.index)
        return [record.number for record in view.view]


@pytest.fixture(params=[MonitorKind.GROUP, MonitorKind.BUS])
def scrolled(
    context: None, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Scrolled:
    return Scrolled(monkeypatch, request.param)


def test_the_rows_and_the_place_stay_after_a_change_of_the_project(
    scrolled: Scrolled,
) -> None:
    rows, place = scrolled.numbers, scrolled.in_view
    scrolled.rename()  # to the same names, as after a changed parameter
    frames = 0
    while not frames or scrolled.view.filtering:
        scrolled.frame()
        frames += 1
        assert scrolled.numbers == rows
        assert scrolled.in_view == place
    assert frames == 8
    scrolled.frame()
    assert scrolled.in_view == place


def test_after_a_rename_the_rows_follow_once_the_filter_is_through(
    scrolled: Scrolled,
) -> None:
    rows, place = scrolled.numbers, scrolled.in_view
    # The rows of both addresses match: twice as many before the ones in view.
    scrolled.rename(fourth="Kitchen Window")
    scrolled.frame()
    assert scrolled.view.filtering
    assert scrolled.numbers == rows
    assert scrolled.in_view == place
    scrolled.filtered()
    assert scrolled.numbers == list(range(1, 2001)) == scrolled.anew()
    scrolled.frame()
    assert scrolled.in_view[0] == place[0]
    scrolled.frame()
    assert scrolled.in_view[0] == place[0]
    # Those of the first address no longer do.
    scrolled.rename(third="Hall", fourth="Kitchen Window")
    scrolled.filtered()
    scrolled.frame()
    assert scrolled.numbers == list(range(2, 2001, 2)) == scrolled.anew()
    assert scrolled.in_view[0] == place[0] + 1
    # And then none does.
    scrolled.rename(third="Hall")
    scrolled.filtered()
    assert scrolled.numbers == []


def test_the_rows_and_the_place_stay_when_old_telegrams_are_dropped(
    scrolled: Scrolled,
) -> None:
    place = scrolled.in_view
    scrolled.record(scrolled.nth(2000))  # drops the oldest 200
    frames = 0
    while not frames or scrolled.view.filtering:
        scrolled.frame()
        frames += 1
        assert scrolled.numbers[:900] == list(range(201, 2000, 2))
        assert scrolled.in_view == place
    assert frames > 1
    assert scrolled.numbers == [*range(201, 2000, 2), 2001] == scrolled.anew()
    scrolled.frame()
    assert scrolled.in_view == place


def test_the_place_stays_without_a_filter_too(scrolled: Scrolled) -> None:
    scrolled.view.filter = ""
    scrolled.frame()
    scrolled.frame()
    for _ in range(10):
        scrolled.wheel(5)
    place = scrolled.in_view
    assert 201 < place[0] < place[-1] < 1900
    scrolled.record(scrolled.nth(2000))  # drops the oldest 200
    for _ in range(3):
        scrolled.frame()
        assert scrolled.numbers == list(range(201, 2002))
        assert scrolled.in_view == place


def test_a_dropped_place_goes_to_the_oldest_row_left(scrolled: Scrolled) -> None:
    scrolled.log.set_max_records(100)
    scrolled.filtered()
    scrolled.frame()
    assert scrolled.numbers == list(range(1901, 2000, 2))
    assert scrolled.in_view[0] == 1901


def test_at_the_end_the_table_goes_on_showing_the_newest_rows(
    scrolled: Scrolled,
) -> None:
    for _ in range(100):
        scrolled.wheel(-10)
    assert scrolled.in_view[-1] == 1999
    scrolled.record(*[scrolled.nth(i) for i in range(2000, 2021)])
    scrolled.frame()
    assert scrolled.view.filtering
    assert scrolled.in_view[-1] == 1999
    scrolled.filtered()
    scrolled.frame()
    scrolled.frame()
    assert scrolled.numbers[-1] == scrolled.in_view[-1] == 2021


def test_changes_while_filtering_again_end_in_the_same_rows(
    scrolled: Scrolled,
) -> None:
    """Telegrams arrive, old ones are dropped and the project changes again meanwhile."""
    scrolled.rename(fourth="Kitchen Window")
    scrolled.frame()
    scrolled.record(scrolled.nth(2000), scrolled.nth(2001))
    scrolled.frame()
    scrolled.frame()
    scrolled.rename(third="Hall", fourth="Kitchen Window")
    scrolled.frame()
    scrolled.record(scrolled.nth(2002), scrolled.nth(2003))
    assert scrolled.view.filtering
    # Until then the rows from before, without those dropped.
    assert scrolled.numbers == list(range(201, 2000, 2))
    scrolled.filtered()
    assert scrolled.numbers == list(range(202, 2005, 2)) == scrolled.anew()


@pytest.mark.parametrize("again", [False, True])
def test_another_filter_shows_no_row_of_the_old_one(
    scrolled: Scrolled, again: bool
) -> None:
    """Also when the old one was not through yet."""
    if again:
        scrolled.rename()
        scrolled.frame()
        assert scrolled.view.filtering
    scrolled.view.filter = "1/2/4"
    frames = 0
    while not frames or scrolled.view.filtering:
        scrolled.frame()
        frames += 1
        assert scrolled.numbers == list(range(2, min(frames * 256, 2000) + 1, 2))
    assert frames == 8
    assert scrolled.numbers == scrolled.anew()


@pytest.mark.parametrize("again", [False, True])
def test_no_filter_shows_all_rows_at_once(scrolled: Scrolled, again: bool) -> None:
    if again:
        scrolled.rename()
        scrolled.frame()
    scrolled.view.filter = ""
    scrolled.frame()
    assert scrolled.numbers == list(range(1, 2001))


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("loaded", [False, True])
def test_no_row_of_a_log_that_is_gone_stays(
    scrolled: Scrolled, loaded: bool, again: bool
) -> None:
    if again:
        scrolled.rename()
        scrolled.frame()
        assert scrolled.view.filtering
    old = {id(record) for record in scrolled.view.view}
    scrolled.log.clear()
    if loaded:
        scrolled.service.load(scrolled.kind, [scrolled.nth(i) for i in range(1000)])
    scrolled.frame()
    assert not old & {id(record) for record in scrolled.view.view}
    assert scrolled.numbers == (list(range(1, 257, 2)) if loaded else [])
    if loaded:
        scrolled.filtered()
    assert scrolled.numbers == scrolled.anew()


def test_what_leaves_the_window_is_still_in_the_log(scrolled: Scrolled) -> None:
    """While it is filtered again: marking all, copying, and exporting what is marked."""
    scrolled.view.selected = {1, 1999}
    scrolled.record(scrolled.nth(2000))  # drops the oldest 200
    scrolled.frame()
    assert scrolled.view.filtering
    held = scrolled.log.snapshot()
    assert scrolled.view.selected == {1999}
    assert scrolled.view.selected_records() == [r for r in held if r.number == 1999]
    assert len(scrolled.view.copy_text().split("\n")) == 1 + 1
    scrolled.view.selected = set()
    assert len(scrolled.view.copy_text().split("\n")) == 1 + 900
    assert set(map(id, scrolled.view.view)) <= set(map(id, held))


def test_a_hidden_panel_does_not_scroll_another_window(
    scrolled: Scrolled, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rows are exchanged while the window is collapsed: the place is kept for later."""
    place = scrolled.in_view
    draw = scrolled.screen.draw

    def collapsed() -> None:
        imgui.set_window_collapsed(True)
        draw()

    scrolled.screen.draw = collapsed
    scrolled.frame()
    scrolled.record(scrolled.nth(2000))
    scrolled.filtered()
    assert scrolled.in_view == []

    def opened() -> None:
        imgui.set_window_collapsed(False)
        draw()

    scrolled.screen.draw = opened
    scrolled.frame()
    scrolled.frame()
    assert scrolled.in_view == place
