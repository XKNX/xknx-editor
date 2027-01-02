"""The table of a monitor, clicked with a real mouse and keyboard on a screen that is not shown:
what is marked in it is what is copied, exported and printed, also while telegrams arrive."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from pypdf import PdfReader
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import AuthorizeRequest
from xknx.telegram.tpci import TDataConnected

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.address_menu import Address
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.telegram_table_support import CTRL, SHIFT, Table
from editor_gui.plugins.monitor.tests.telegram_view_support import NotedPlaces, telegram
from editor_gui.theme import status_color
from xknxeditor.app.plugins.connection.busmonitor import build_busmon_ind, encode_tp1
from xknxeditor.app.plugins.connection.service import BusmonitorState, ConnectionState
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.address_filter import AddressKind
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    COLUMNS,
    PRINT_COLUMNS,
    GroupAddressEntry,
    ProjectIndex,
    record_cells,
)
from xknxeditor.app.plugins.monitor.messages import S as M
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.xmlio import import_xml

NUMBER, ADDRESS = COLUMNS[0].label, COLUMNS[COLUMN_INDEX["destination_address"]].label


@pytest.fixture
def new_table(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Table]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False  # Ctrl is Ctrl on every machine
    yield lambda kind=MonitorKind.GROUP: Table(monkeypatch, kind)
    imgui.destroy_context(context)


@pytest.fixture
def monitor(new_table: Callable[..., Table]) -> Table:
    return new_table()


def recorded(monitor: Table, count: int = 8) -> list[MonitorRecord]:
    """``count`` telegrams in the log, every second one to the kitchen (1/2/3)."""
    records = [
        telegram("1/2/3" if i % 2 == 0 else f"1/2/{100 + i % 100}", i % 4 // 2, i)
        for i in range(count)
    ]
    monitor.record(*records)
    monitor.frame()
    return records


# --- selecting ------------------------------------------------------------


def test_clicks_mark_the_rows_clicked(monitor: Table) -> None:
    rows = recorded(monitor)
    monitor.click(rows[1])
    assert monitor.marked == [rows[1]]
    monitor.click(rows[4], CTRL)
    monitor.click(rows[6], CTRL)
    assert monitor.marked == [rows[1], rows[4], rows[6]]
    monitor.click(rows[4], CTRL)
    assert monitor.marked == [rows[1], rows[6]]
    monitor.click(rows[2])
    assert monitor.marked == [rows[2]]
    monitor.click(rows[5], SHIFT)
    assert monitor.marked == rows[2:6]
    # The range goes from the same row, also upwards.
    monitor.click(rows[0], SHIFT)
    assert monitor.marked == rows[:3]
    monitor.key(imgui.Key.escape)
    assert monitor.marked == []
    monitor.key(imgui.Key.a, CTRL)
    assert monitor.marked == rows


def test_with_a_filter_only_the_rows_shown_are_marked(monitor: Table) -> None:
    rows = recorded(monitor)
    kitchen = rows[::2]
    monitor.click(rows[1])
    monitor.view.filter = "kitchen"
    monitor.click(kitchen[0])
    assert monitor.marked == [kitchen[0]]
    monitor.click(kitchen[2], SHIFT)
    assert monitor.marked == kitchen[:3]
    monitor.key(imgui.Key.a, CTRL)
    assert monitor.marked == kitchen
    monitor.view.filter = ""
    monitor.frame()
    assert monitor.marked == kitchen


def test_the_filter_finds_every_word_in_any_order(monitor: Table) -> None:
    rows = recorded(monitor)
    kitchen = rows[::2]
    for text, expected in (
        ("kitchen 1/2/3", kitchen),
        ("1/2/3 KITCHEN", kitchen),
        ("kitchen 1/2/101", []),
        ("1/2/101", [rows[1]]),
        ("  ", rows),
    ):
        monitor.view.filter = text
        monitor.frame()
        assert monitor.view.view == expected, text


def test_the_marked_telegrams_stay_marked(monitor: Table) -> None:
    rows = recorded(monitor)
    monitor.click(rows[4])
    monitor.click(rows[7], CTRL)
    new = [telegram("1/2/3"), telegram("1/2/5")]
    monitor.record(*new)
    monitor.frame()
    assert monitor.marked == [rows[4], rows[7]]
    for text in ("kitchen", "nothing at all", ""):
        monitor.view.filter = text
        monitor.frame()
        assert monitor.marked == [rows[4], rows[7]]
    # The log is full: its oldest telegrams drop out, one that is marked among them.
    monitor.log.set_max_records(10)
    monitor.record(*[telegram("1/2/6") for _ in range(5)])
    monitor.frame()
    assert rows[4] not in monitor.log.snapshot()
    assert monitor.marked == [rows[7]]


@pytest.mark.parametrize("downwards", [True, False])
def test_a_range_starts_from_the_same_telegram_after_others_dropped_out(
    monitor: Table, downwards: bool
) -> None:
    rows = recorded(monitor, 25)
    start, end = (rows[12], rows[15]) if downwards else (rows[15], rows[12])
    monitor.click(start)
    monitor.log.set_max_records(20)
    assert monitor.log.snapshot() == rows[5:]
    monitor.click(end, SHIFT)
    assert monitor.marked == rows[12:16]


def test_a_range_starts_from_the_same_telegram_after_a_filter_change(
    monitor: Table,
) -> None:
    rows = recorded(monitor)
    monitor.click(rows[2])
    monitor.view.filter = "kitchen"
    monitor.click(rows[6], SHIFT)
    assert monitor.marked == [rows[2], rows[4], rows[6]]
    monitor.view.filter = ""
    monitor.click(rows[4], SHIFT)
    assert monitor.marked == rows[2:5]


def test_a_range_from_a_telegram_not_shown_any_more(monitor: Table) -> None:
    """There is none: the row clicked is marked, and the next range starts from it."""
    rows = recorded(monitor, 20)
    monitor.click(rows[13])
    monitor.view.filter = "kitchen"
    monitor.click(rows[16], SHIFT)
    assert monitor.marked == [rows[16]]
    monitor.click(rows[18], SHIFT)
    assert monitor.marked == [rows[16], rows[18]]
    monitor.view.filter = ""
    monitor.click(rows[3])
    monitor.log.set_max_records(10)
    monitor.click(rows[12], SHIFT)
    assert monitor.marked == [rows[12]]


def test_a_range_does_not_start_in_a_log_that_is_gone(monitor: Table) -> None:
    rows = recorded(monitor)
    monitor.click(rows[1])
    other = [telegram("5/0/1", seconds=i) for i in range(8)]
    monitor.log.replace(other)
    monitor.click(other[5], SHIFT)
    assert monitor.marked == [other[5]]


def test_a_mark_does_not_move_when_saved_telegrams_come_before(
    monitor: Table,
) -> None:
    rows = recorded(monitor)
    monitor.click(rows[1])
    monitor.log.replace([telegram("5/0/1", seconds=100)], keep="unsaved")
    monitor.frame()
    assert len(monitor.log) == 1 + len(rows)
    assert monitor.marked == []


@pytest.mark.parametrize("extended", [False, True])
def test_a_double_click_selects_the_sender(monitor: Table, extended: bool) -> None:
    places = NotedPlaces()
    monitor.view._places = places  # pyright: ignore[reportPrivateUsage]
    monitor.view.extended = extended
    rows = recorded(monitor)
    monitor.click(rows[2])
    assert monitor.marked == [rows[2]]
    assert places.shown == []
    monitor.click(rows[2])
    assert places.shown == [Address(AddressKind.DEVICE, IndividualAddress("1.1.5").raw)]


# --- copy -----------------------------------------------------------------


def test_copy_gives_the_marked_rows_in_the_order_shown(monitor: Table) -> None:
    rows = recorded(monitor)
    monitor.click(rows[6])
    monitor.click(rows[1], CTRL)
    monitor.click(rows[3], CTRL)
    assert [row[ADDRESS] for row in monitor.copied()] == ["1/2/101", "1/2/103", "1/2/3"]
    # With Ctrl+C too.
    monitor.clipboard = ""
    monitor.key(imgui.Key.c, CTRL)
    assert [row[ADDRESS] for row in monitor.clipboard_rows()] == [
        "1/2/101",
        "1/2/103",
        "1/2/3",
    ]


def test_copy_gives_marked_rows_that_are_hidden_too(monitor: Table) -> None:
    rows = recorded(monitor)
    monitor.click(rows[1])
    monitor.click(rows[2], CTRL)
    monitor.view.filter = "kitchen"
    monitor.frame()
    assert [row[ADDRESS] for row in monitor.copied()] == ["1/2/101", "1/2/3"]
    # None of the rows shown is marked.
    monitor.view.filter = "1/2/10"
    monitor.click(rows[3])
    monitor.view.filter = "kitchen"
    monitor.frame()
    assert [row[ADDRESS] for row in monitor.copied()] == ["1/2/103"]
    # Nothing is marked: all rows shown.
    monitor.view.selected = set()
    assert [row[ADDRESS] for row in monitor.copied()] == ["1/2/3"] * 4


def test_copy_gives_the_columns_in_the_order_shown(monitor: Table) -> None:
    recorded(monitor, 2)
    before = list(monitor.copied()[0])
    monitor.move_column("destination_address", "time")
    left_to_right = sorted(
        (COLUMNS[column].label for column in range(len(COLUMNS))),
        key=lambda label: next(
            monitor.headers[i][0] for i, c in enumerate(COLUMNS) if c.label == label
        ),
    )
    rows = monitor.copied()
    assert list(rows[0]) != before
    assert sorted(rows[0]) == sorted(before)
    assert list(rows[0]) == [label for label in left_to_right if label in before]
    assert [row[ADDRESS] for row in rows] == ["1/2/3", "1/2/101"]


def test_a_text_with_tabs_and_lines_stays_in_its_cell(monitor: Table) -> None:
    monitor.index = ProjectIndex(
        group_addresses={
            telegram("1/2/3").frame.destination: GroupAddressEntry(  # pyright: ignore
                "1/2/3", "Kitchen\tLight", "DPST-1-1"
            )
        }
    )
    comment = MonitorRecord(kind=RecordKind.COMMENT, ticks=0, text="one\r\ntwo\nthree")
    monitor.record(telegram("1/2/3"), comment)
    monitor.frame()
    first, second = monitor.copied()
    assert first[COLUMNS[COLUMN_INDEX["destination_name"]].label] == "Kitchen Light"
    assert second[COLUMNS[COLUMN_INDEX["info"]].label] == "one two three"


# --- export and print -----------------------------------------------------


class AtOnce:
    """A thread that is done when it is started."""

    def __init__(self, target: Callable[[], None], **_options: object) -> None:
        self.start = target


@pytest.fixture
def printed(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The rows of the last print, made at once; nothing is opened."""

    rows: list[list[str]] = []

    def pdf(_headers: list[str], cells: list[list[str]], *_a: object, **_k: object):
        rows[:] = cells
        return b"%PDF"

    monkeypatch.setattr(table.threading, "Thread", AtOnce)
    monkeypatch.setattr(table, "table_pdf", pdf)
    monkeypatch.setattr(table, "open_path", MagicMock())
    return rows


@pytest.mark.parametrize("scope", ["all", "selected", "filtered"])
def test_export_and_print_take_what_the_dialog_says(
    monitor: Table,
    printed: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    scope: str,
) -> None:
    monkeypatch.setattr(table.tempfile, "tempdir", str(tmp_path))
    rows = recorded(monitor)
    monitor.click(rows[1])
    monitor.click(rows[4], SHIFT)
    monitor.view.filter = "kitchen"
    monitor.frame()
    label, expected = {
        "all": (S.SCOPE_ALL, rows),
        "selected": (S.SCOPE_SELECTED, rows[1:5]),
        "filtered": (S.SCOPE_FILTERED, rows[::2]),
    }[scope]
    choice = label.format(count=len(expected))

    monitor.export(tmp_path / "log.xml", choice)
    written = import_xml((tmp_path / "log.xml").read_bytes()).records
    assert [(r.raw, r.ticks) for r in written] == [(r.raw, r.ticks) for r in expected]

    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(choice)
    monitor.screen.click(S.BTN_CANCEL)
    assert printed == []
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(choice)
    monitor.screen.click(S.BTN_OK)
    cells = [record_cells(record, monitor.index, None) for record in expected]
    assert printed == [[row[column] for column in PRINT_COLUMNS] for row in cells]
    assert len(list(tmp_path.rglob("*.pdf"))) == 1


@pytest.mark.parametrize("kind", [MonitorKind.ACTIVITY, MonitorKind.BUS])
def test_a_key_is_shown_but_not_copied_exported_or_printed(
    new_table: Callable[..., Table],
    printed: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kind: MonitorKind,
) -> None:
    monkeypatch.setattr(table.tempfile, "tempdir", str(tmp_path))
    authorize = Telegram(
        destination_address=IndividualAddress("1.1.7"),
        payload=AuthorizeRequest(key=0x1234ABCD),
        tpci=TDataConnected(sequence_number=0),
    )
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=CEMILData.init_from_telegram(authorize)
    ).to_knx()
    if kind is MonitorKind.BUS:
        frame = encode_tp1(
            source=0x1105,
            destination=0x1107,
            group=False,
            tpdu=raw[9:],
        )
        raw = build_busmon_ind(frame, status=0)
    monitor = new_table(kind)
    key, info = "12 34 AB CD", COLUMN_INDEX["info"]
    record = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=raw)
    monitor.record(record)
    monitor.frame()
    removed = M.INFO_KEY_REMOVED.format(data="00 00 00 00 00")

    (row,) = monitor.copied()
    assert row[COLUMNS[info].label] == removed
    assert key not in monitor.clipboard

    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert printed[0][PRINT_COLUMNS.index(info)] == removed
    assert not any(key in cell for cell in printed[0])

    path = tmp_path / "log.xml"
    monitor.export(path)
    assert key.replace(" ", "") not in path.read_text("utf-8").upper()
    text = S.EXPORTED(1).format(count=1, path=path) + ". " + S.EXPORTED_WITHOUT_KEYS
    assert monitor.screen.shows(text)

    # The window still shows it.
    cells = record_cells(record, monitor.index, None)
    assert key in cells[info] and key in cells[COLUMN_INDEX["raw_data"]]


def test_a_printed_file_is_the_users_own_and_goes_when_the_editor_ends(
    monitor: Table,
    printed: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    at_exit: list[Callable[[], object]] = []
    monkeypatch.setattr(
        table.atexit,
        "register",
        lambda run, *args, **options: at_exit.append(partial(run, *args, **options)),
    )
    monkeypatch.setattr(table.tempfile, "tempdir", str(tmp_path))
    opened = MagicMock()
    monkeypatch.setattr(table, "open_path", opened)
    recorded(monitor)

    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)

    (call,) = opened.call_args_list
    path = Path(call.args[0])
    assert path.read_bytes() == b"%PDF"
    assert path.parent.parent == tmp_path
    if sys.platform != "win32":
        assert path.parent.stat().st_mode & 0o777 == 0o700
    for run in at_exit:
        run()
    assert list(tmp_path.iterdir()) == []


def test_a_failed_print_is_told(
    monitor: Table, printed: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_options: object) -> bytes:
        raise ValueError("no paper")

    monkeypatch.setattr(table, "table_pdf", fail)
    recorded(monitor)
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert monitor.screen.shows(S.PRINT_FAILED.format(error="no paper"))


def test_characters_without_a_font_are_told_after_the_print(
    monitor: Table, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(table.threading, "Thread", AtOnce)
    monkeypatch.setattr(table.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(table, "open_path", MagicMock())
    kitchen = GroupAddress("1/2/3").raw
    recorded(monitor)
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert not monitor.screen.shows(S.PRINT_CHARACTERS_MISSING)

    entry = GroupAddressEntry("1/2/3", "Światło 💡", "DPST-1-1")
    monitor.index = replace(monitor.index, revision=1, group_addresses={kitchen: entry})
    monitor.frame()
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert monitor.screen.shows(S.PRINT_CHARACTERS_MISSING)
    texts = [
        PdfReader(path).pages[0].extract_text() for path in tmp_path.rglob("*.pdf")
    ]
    assert any("Światło 💡" in text for text in texts)

    # Not said again of a print that has them all.
    entry = GroupAddressEntry("1/2/3", "Światło", "DPST-1-1")
    monitor.index = replace(monitor.index, revision=2, group_addresses={kitchen: entry})
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert not monitor.screen.shows(S.PRINT_CHARACTERS_MISSING)


def test_no_empty_export_when_the_marked_telegrams_dropped_out(monitor: Table) -> None:
    rows = recorded(monitor, 20)
    monitor.click(rows[2])
    monitor.press(table.ICON_EXPORT, S.TOOL_EXPORT)
    monitor.screen.click(S.SCOPE_SELECTED.format(count=1))
    assert monitor.screen.buttons[S.BTN_OK]
    monitor.log.set_max_records(10)
    monitor.frame()
    assert not monitor.screen.buttons[S.BTN_OK]
    monitor.screen.click(S.SCOPE_ALL.format(count=10))
    monitor.screen.click(S.BTN_OK)
    assert len(monitor.screen.saving) == 1


def test_the_filtered_telegrams_are_exported_once_all_are_found(
    monitor: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded(monitor, 600)
    monitor.view.filter = "kitchen"
    monitor.press(table.ICON_EXPORT, S.TOOL_EXPORT)
    monitor.screen.click(S.SCOPE_FILTERED.format(count=300))
    assert monitor.screen.buttons[S.BTN_OK]
    # The project changes, so the telegrams are filtered again: 256 of them in each frame.
    monkeypatch.setattr(table, "_FILTER_BUDGET", -1.0)
    monitor.index = replace(monitor.index, revision="changed")
    monitor.frame()
    assert monitor.view.filtering
    assert not monitor.screen.buttons[S.BTN_OK]
    monitor.frame()
    monitor.frame()
    assert not monitor.view.filtering
    assert monitor.screen.buttons[S.BTN_OK]
    assert S.SCOPE_FILTERED.format(count=300) in monitor.screen.buttons


# --- clear ----------------------------------------------------------------


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_clear_asks_in_every_monitor(
    new_table: Callable[..., Table], kind: MonitorKind
) -> None:
    monitor = new_table(kind)
    rows = recorded(monitor)
    monitor.click(rows[3])
    monitor.clear()
    assert monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)
    monitor.screen.click(S.BTN_NO)
    assert monitor.log.snapshot() == rows
    assert monitor.marked == [rows[3]]
    assert monitor.log.has_unsaved
    monitor.clear()
    monitor.screen.click(S.BTN_YES)
    assert monitor.log.snapshot() == []
    assert not monitor.view.selected
    monitor.frame()
    assert not monitor.rows


def test_clear_does_not_ask_when_nothing_would_be_lost(monitor: Table) -> None:
    monitor.log.replace([telegram("1/2/3")])  # from a file
    monitor.clear()
    assert len(monitor.log) == 0
    # A recording goes on; its start is no loss either.
    monitor.service.on_connected()
    monitor.clear()
    assert [record.kind for record in monitor.log.snapshot()] == [RecordKind.START]
    assert not monitor.screen.shows(S.QUESTION_CLEAR_UNSAVED)


# --- status ---------------------------------------------------------------


def _states(monitor: Table) -> set[str]:
    """Which states of the recording the window shows."""
    monitor.frame()
    return {
        text
        for text in (
            S.STATUS_RECORDING,
            S.STATUS_STOPPED,
            S.MONITOR_DISCONNECTED,
            M.INFO_LOST,
            S.STATUS_BUSMON_STARTING,
            S.STATUS_BUSMON_STOPPING,
        )
        # Not the rows of the log, which tell the same of an earlier time.
        if text in monitor.screen.texts[: monitor.screen.texts.index("status ends")]
    }


@pytest.fixture
def status_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Marks in the texts of a frame where the table begins."""
    render = table.TelegramView._render_filter_row  # pyright: ignore[reportPrivateUsage]

    def marked(view: table.TelegramView) -> None:
        imgui.text("status ends")
        render(view)

    monkeypatch.setattr(table.TelegramView, "_render_filter_row", marked)


@pytest.mark.usefixtures("status_only")
@pytest.mark.parametrize("kind", [MonitorKind.GROUP, MonitorKind.ACTIVITY])
def test_the_state_of_the_recording(
    new_table: Callable[..., Table], kind: MonitorKind
) -> None:
    monitor = new_table(kind)
    connection, service = monitor.connection, monitor.service
    connection.add_link_state_listener(service.on_link_state)
    connection.state = ConnectionState.CONNECTED
    service.on_connected()
    assert _states(monitor) == {S.STATUS_RECORDING}
    connection.dispatch_link_state(False)
    assert _states(monitor) == {M.INFO_LOST}
    connection.dispatch_link_state(True)
    assert _states(monitor) == {S.STATUS_RECORDING}
    monitor.press(table.ICON_STOP, S.TOOL_STOP)
    assert _states(monitor) == {S.STATUS_STOPPED}
    connection.set_connection(None, None)
    connection.state = ConnectionState.DISCONNECTED
    service.on_disconnected()
    assert _states(monitor) == {S.MONITOR_DISCONNECTED}


@pytest.mark.usefixtures("status_only")
def test_the_state_of_the_bus_monitor(new_table: Callable[..., Table]) -> None:
    monitor = new_table(MonitorKind.BUS)
    connection = monitor.connection
    connection.add_busmonitor_state_listener(monitor.service.on_busmonitor_state)
    connection.add_link_state_listener(monitor.service.on_link_state)
    assert _states(monitor) == {S.STATUS_STOPPED}
    xknx = connection.xknx
    connection.set_connection(None, None)
    assert _states(monitor) == {S.MONITOR_DISCONNECTED}
    connection.set_busmonitor_state(BusmonitorState.STARTING)
    assert _states(monitor) == {S.STATUS_BUSMON_STARTING}
    connection.set_busmonitor_state(BusmonitorState.RUNNING)
    assert _states(monitor) == {S.STATUS_RECORDING}
    assert monitor.screen.shows(S.STATUS_BUSMON_RUNNING)
    connection.dispatch_link_state(False)
    assert _states(monitor) == {M.INFO_LOST}
    connection.dispatch_link_state(True)
    assert _states(monitor) == {S.STATUS_RECORDING}
    connection.set_busmonitor_state(BusmonitorState.STOPPING)
    assert _states(monitor) == {S.STATUS_BUSMON_STOPPING}
    connection.set_busmonitor_state(BusmonitorState.OFF)
    connection.set_connection(xknx, None)
    assert _states(monitor) == {S.STATUS_STOPPED}
    assert not monitor.screen.shows(S.STATUS_BUSMON_RUNNING)


@pytest.mark.usefixtures("status_only")
@pytest.mark.parametrize("error", ["unsupported", "busy", "failed"])
def test_a_refused_bus_monitor_is_told(
    new_table: Callable[..., Table], error: str
) -> None:
    text = {
        "unsupported": S.BUSMON_UNSUPPORTED,
        "busy": S.BUSMON_BUSY,
        "failed": S.BUSMON_FAILED,
    }[error]
    monitor = new_table(MonitorKind.BUS)
    connection = monitor.connection
    xknx = connection.xknx
    # The normal connection was closed for the bus monitor and is not back yet.
    connection.set_connection(None, None)
    connection.set_busmonitor_state(BusmonitorState.STARTING)
    connection.set_busmonitor_state(BusmonitorState.OFF, error=error)
    assert _states(monitor) == {S.MONITOR_DISCONNECTED}
    assert monitor.screen.shows(text)
    connection.set_connection(xknx, None)
    assert _states(monitor) == {S.STATUS_STOPPED}
    assert monitor.screen.shows(f"{text} {S.BUSMON_RESTORED}")


@pytest.mark.parametrize("error", ["routing", "no_address", "local_device"])
def test_a_bus_monitor_that_cannot_start_names_the_reason(
    new_table: Callable[..., Table], error: str
) -> None:
    from xknxeditor.app.plugins.connection.messages import S as connection_strings

    text = {
        "routing": S.BUSMON_UNSUPPORTED_CONNECTION,
        "no_address": S.BUSMON_NO_ADDRESS,
        "local_device": connection_strings.LOCAL_DEVICE_NO_BUS_MONITOR.format(
            local=connection_strings.LOCAL_DEVICE_ADDRESS_UNKNOWN
        ),
    }[error]
    monitor = new_table(MonitorKind.BUS)
    monitor.connection.set_busmonitor_state(BusmonitorState.OFF, error=error)
    monitor.frame()
    assert monitor.screen.shows(text)


def test_an_operation_the_bus_monitor_waits_for_is_named(
    new_table: Callable[..., Table], monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor = new_table(MonitorKind.BUS)
    monkeypatch.setattr(monitor.connection, "busmonitor_operation", lambda: "Download")
    monitor.frame()
    assert monitor.screen.shows(S.BUSMON_OPERATION.format(operation="Download"))
    start = f"{table.ICON_START}##{S.TOOL_START}_{monitor.kind.value}"
    assert not monitor.screen.buttons[start]


# --- a large recording ----------------------------------------------------


def test_a_large_recording_draws_only_the_rows_in_view(monitor: Table) -> None:
    count = 100_000
    monitor.log.set_max_records(0)
    raw = telegram("1/2/3").raw
    rows = [
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=i, raw=raw) for i in range(count)
    ]
    monitor.log.replace(rows)
    monitor.frame()
    monitor.frame()
    # The window is 700 pixels high.
    assert 5 < len(monitor.rows) < 60
    assert len(monitor.formatted) < 60
    # The first row is always drawn, to measure its height.
    monitor.click(rows[sorted(monitor.rows)[5] - 1])
    assert len(monitor.marked) == 1
    monitor.record(telegram("1/2/4"))
    # The row a range starts from is drawn too, also out of view.
    monitor.key(imgui.Key.end)
    monitor.frame()
    monitor.frame()
    assert len(monitor.rows) < 60
    assert len(monitor.formatted) < 60
    monitor.key(imgui.Key.a, CTRL)
    assert len(monitor.view.selected) == count + 1
    assert len(monitor.rows) < 60


def test_only_a_wrong_length_has_the_warning_color(
    monitor: Table, printed: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of a 1-bit telegram: to an address of two bytes, to one without a type, to one that is not
    in the project, and to one it fits."""
    types = {"1/2/3": "DPST-9-1", "1/2/4": None, "1/2/6": "DPST-1-1"}
    monitor.index = ProjectIndex(
        group_addresses={
            GroupAddress(address).raw: GroupAddressEntry(address, "Name", token)
            for address, token in types.items()
        },
        project_open=True,
    )
    colored: dict[str, tuple[float, ...]] = {}
    text_colored = imgui.text_colored

    def note(color: imgui.ImVec4, text: str) -> None:
        colored[text] = (color.x, color.y, color.z, color.w)
        text_colored(color, text)

    monkeypatch.setattr(imgui, "text_colored", note)
    records = [telegram(address) for address in (*types, "1/2/5")]
    monitor.record(*records)
    monitor.frame()
    value = COLUMN_INDEX["info"]
    texts = [record_cells(r, monitor.index, None)[value] for r in records]
    assert "Wrong length: at most 6 bits received, 2 bytes needed" in texts[0]
    assert "No data type" in texts[1]
    assert texts[2] in ("On", "Off")
    assert "Address not in the project" in texts[3]
    warning = status_color("warning")
    assert colored[texts[0]] == (warning.x, warning.y, warning.z, warning.w)
    assert not colored.keys() & set(texts[1:])

    # Copied, printed and filtered with the reason.
    assert [row[COLUMNS[value].label] for row in monitor.copied()] == texts
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert [row[PRINT_COLUMNS.index(value)] for row in printed] == texts
    monitor.view.filter = "wrong length"
    monitor.frame()
    assert monitor.view.view == records[:1]


def test_a_reason_is_printed_in_full(
    monitor: Table, printed: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapped: list[set[int]] = []

    def pdf(*_a: object, **options: set[int]) -> bytes:
        wrapped.append(options["wrapped"])
        return b"%PDF"

    monkeypatch.setattr(table, "table_pdf", pdf)
    monitor.index.project_open = True
    monitor.record(telegram("1/2/3"), telegram("1/2/5"), telegram("1/2/3"))
    monitor.frame()
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    assert wrapped == [{1}]


def test_a_secured_telegram_is_found_copied_and_printed_once_its_key_is_there(
    monitor: Table,
    printed: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(table.tempfile, "tempdir", str(tmp_path))
    keys: dict[int, bytes] = {}
    version = [0]
    monkeypatch.setattr(frames, "secure_group_keys", lambda: keys)
    monkeypatch.setattr(frames, "group_keys_version", lambda: version[0])
    address, key = GroupAddress("1/2/3"), bytes(range(16))
    data = CEMIFrame.from_knx(telegram("1/2/3").raw).data
    assert isinstance(data, CEMILData)
    sender = DataSecure(group_key_table={address: key}, individual_address_table={})
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=sender.outgoing_cemi(data)
    ).to_knx()
    record = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=raw)
    monitor.record(record)
    monitor.frame()
    kind = COLUMNS[COLUMN_INDEX["type_short"]].label
    assert monitor.copied()[0][kind] == "SecureService"
    monitor.view.filter = "write"
    monitor.frame()
    assert monitor.view.view == []

    keys[address.raw] = key
    version[0] += 1
    monitor.frame()
    assert monitor.view.view == [record]
    assert monitor.copied()[0][kind] == "Write"
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    monitor.screen.click(S.BTN_OK)
    cells = record_cells(record, monitor.index, None)
    assert printed == [[cells[column] for column in PRINT_COLUMNS]]
    assert "GroupValueWrite" in cells
