"""A lost connection in the recordings: one entry when it is lost and one when it is back, however
often the loss is reported meanwhile (with every failed attempt to reconnect)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest
from xknx.dpt import DPTBinary
from xknx.telegram.apci import GroupValueWrite

from xknxeditor.app.plugins.connection.busmonitor import build_busmon_ind, encode_tp1
from xknxeditor.app.plugins.connection.service import (
    BusmonitorState,
    ConnectionService,
    ConnectionState,
    LinkInfo,
)
from xknxeditor.app.plugins.monitor.records import Mode, MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import (
    LINK_LAYER_KINDS,
    MonitorKind,
    MonitorService,
)
from xknxeditor.app.plugins.monitor.tests.service_support import FakeXknx, _raw
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml

START = RecordKind.START
STOP = RecordKind.STOP
TELEGRAM = RecordKind.TELEGRAM
LOST = RecordKind.CONNECTION_LOST
BACK = RecordKind.CONNECTION_ESTABLISHED

_LINK = LinkInfo("IP Tunneling", "10.0.0.2", 3671, "IpTunneling", "Udp")
_HOME_ASSISTANT = LinkInfo("Home Assistant", "224.0.23.12", 3671, "IpRouting")
_TELEGRAM = _raw("1/2/3", GroupValueWrite(DPTBinary(1)))
_BUS_FRAME = build_busmon_ind(
    encode_tp1(source=0x1101, destination=0x0A03, group=True, tpdu=b"\x00\x81")
)


class _Bus:
    """The real connection service with a monitor on it, driven as the connection plugin does;
    nothing is opened. Each entry gets the next number as its time."""

    def __init__(self) -> None:
        self.ticks = 0
        self.connection = ConnectionService()
        self.monitor = MonitorService(self.connection, clock=self._clock)
        connection, monitor = self.connection, self.monitor
        connection.add_raw_cemi_listener(monitor.on_raw_cemi)
        connection.add_connected_listener(monitor.on_connected)
        connection.add_disconnected_listener(monitor.on_disconnected)
        connection.add_link_state_listener(monitor.on_link_state)
        connection.add_busmonitor_listener(monitor.on_busmonitor_cemi)
        connection.add_busmonitor_state_listener(monitor.on_busmonitor_state)
        connection.busmonitor_link = _LINK

    def _clock(self) -> int:
        self.ticks += 1
        return self.ticks

    def open(self) -> None:
        self.connection.set_connection(FakeXknx("1.1.250"), None)  # type: ignore[arg-type]
        self.connection.link_info = _LINK
        self.connection.state = ConnectionState.CONNECTED

    def connect(self) -> None:
        self.open()
        self.connection.dispatch_connected()

    def close_to_reopen(self) -> None:
        """As the watchdog does after a while: the connection is replaced by a new one."""
        self.connection.set_connection(None, None)
        self.connection.dispatch_link_state(False)
        self.connection.state = ConnectionState.CONNECTING

    def lose(self, reports: int = 1) -> None:
        for _ in range(reports):
            self.connection.dispatch_link_state(False)

    def restore(self) -> None:
        self.connection.dispatch_link_state(True)

    def start_busmonitor(self) -> None:
        self.connection.set_busmonitor_state(BusmonitorState.STARTING)
        self.connection.set_busmonitor_state(BusmonitorState.RUNNING)

    def records(self, kind: MonitorKind = MonitorKind.GROUP) -> list[MonitorRecord]:
        return self.monitor.channel(kind).log.snapshot()

    def kinds(self, kind: MonitorKind = MonitorKind.GROUP) -> list[RecordKind]:
        return [record.kind for record in self.records(kind)]


@pytest.fixture
def bus() -> _Bus:
    return _Bus()


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_a_long_loss_is_one_entry_and_costs_no_telegram(
    bus: _Bus, kind: MonitorKind
) -> None:
    if kind is MonitorKind.BUS:
        bus.start_busmonitor()
        bus.connection.dispatch_busmonitor_cemi(_BUS_FRAME)
    else:
        bus.connect()
        # A frame that is no group telegram goes to Bus Activity.
        raw = _TELEGRAM if kind is MonitorKind.GROUP else b"\xf1"
        bus.connection.dispatch_raw_cemi(raw)
    bus.monitor.set_max_records(kind, 100)
    before = bus.ticks
    bus.lose(1000)
    assert bus.kinds(kind) == [START, TELEGRAM, LOST]
    # The time it began, not that of a later attempt.
    recorded_in = 1 if kind is MonitorKind.BUS else len(LINK_LAYER_KINDS)
    assert before < bus.records(kind)[-1].ticks <= before + recorded_in
    bus.restore()
    bus.restore()
    assert bus.kinds(kind) == [START, TELEGRAM, LOST, BACK]
    assert {r.connection_name for r in bus.records(kind)[1:]} == {_LINK.endpoint_name}


@pytest.mark.parametrize("kind", LINK_LAYER_KINDS)
def test_each_loss_has_its_own_entries(bus: _Bus, kind: MonitorKind) -> None:
    bus.connect()
    for _ in range(3):
        bus.lose(5)
        bus.restore()
    assert bus.kinds(kind) == [START, *[LOST, BACK] * 3]


def test_each_loss_of_the_bus_monitor_has_its_own_entries(bus: _Bus) -> None:
    bus.start_busmonitor()
    for _ in range(3):
        bus.lose(5)
        bus.restore()
    assert bus.kinds(MonitorKind.BUS) == [START, *[LOST, BACK] * 3]


def test_opening_the_connection_anew_is_the_same_loss(bus: _Bus) -> None:
    bus.connect()
    bus.lose(5)
    bus.close_to_reopen()
    bus.open()
    bus.restore()
    assert bus.kinds() == [START, LOST, BACK]


def test_connecting_by_hand_while_it_is_lost_ends_the_loss(bus: _Bus) -> None:
    bus.connect()
    bus.lose()
    bus.close_to_reopen()
    bus.connect()
    bus.lose()
    assert bus.kinds() == [START, LOST, BACK, LOST]


def _stop_and_start(monitor: MonitorService) -> None:
    monitor.stop(MonitorKind.GROUP)
    monitor.clear_log(MonitorKind.GROUP)
    monitor.start(MonitorKind.GROUP)


def _clear(monitor: MonitorService) -> None:
    monitor.clear_log(MonitorKind.GROUP)


@pytest.mark.parametrize("reopening", [False, True])
@pytest.mark.parametrize("begin", [_stop_and_start, _clear])
def test_a_recording_begun_while_it_is_lost_says_so_once(
    bus: _Bus, begin: Callable[[MonitorService], None], reopening: bool
) -> None:
    bus.connect()
    bus.lose()
    if reopening:
        bus.close_to_reopen()
    begin(bus.monitor)
    assert bus.kinds() == [START, LOST]
    bus.lose(5)
    if reopening:
        bus.open()
    bus.restore()
    bus.connection.dispatch_raw_cemi(_TELEGRAM)
    assert bus.kinds() == [START, LOST, BACK, TELEGRAM]
    start, *others = bus.records()
    assert start.connection_name == _LINK.name
    assert {record.connection_name for record in others} == {_LINK.endpoint_name}
    # The recording that went on has the loss only once too.
    assert bus.kinds(MonitorKind.ACTIVITY) == [START, LOST, BACK]


def test_a_bus_monitor_started_without_a_bus_says_so_once(bus: _Bus) -> None:
    # A USB interface reports it before the bus monitor runs.
    bus.connection.set_busmonitor_state(BusmonitorState.STARTING)
    bus.lose()
    bus.connection.set_busmonitor_state(BusmonitorState.RUNNING)
    bus.lose(3)
    assert bus.kinds(MonitorKind.BUS) == [START, LOST]


@pytest.mark.parametrize("closed_by", ["user", "bus monitor"])
def test_a_loss_ends_with_its_connection(bus: _Bus, closed_by: str) -> None:
    bus.connect()
    bus.lose()
    if closed_by == "bus monitor":
        bus.connection.set_busmonitor_state(BusmonitorState.STARTING)
    bus.connection.set_connection(None, None)
    bus.connection.dispatch_disconnected()
    assert bus.kinds() == [START, LOST, STOP]
    if closed_by == "bus monitor":
        bus.connection.set_busmonitor_state(BusmonitorState.RUNNING)
        assert bus.kinds(MonitorKind.BUS) == [START]
        bus.lose()
        # Nothing of the normal connection is recorded while the bus monitor runs.
        bus.monitor.start(MonitorKind.GROUP)
        assert bus.kinds() == [START, LOST, STOP]
        bus.connection.set_busmonitor_state(BusmonitorState.OFF)
        assert bus.kinds(MonitorKind.BUS) == [START, LOST, STOP]
    bus.monitor.start(MonitorKind.GROUP)
    assert bus.kinds() == [START, LOST, STOP]
    bus.connect()
    assert bus.kinds() == [START, LOST, STOP, START]


def _foreign(bus: _Bus) -> None:
    when = datetime(2026, 11, 6, 10, 0, 0)
    assert bus.monitor.on_foreign_cemi(_TELEGRAM, when, _HOME_ASSISTANT)


def test_home_assistants_telegrams_while_the_connection_is_opened_anew(
    bus: _Bus,
) -> None:
    bus.connect()
    bus.lose()
    bus.close_to_reopen()
    _foreign(bus)
    # Home Assistant's connection is not lost.
    bus.lose()
    assert bus.kinds() == [START, LOST, STOP, START, TELEGRAM]
    bus.open()
    bus.restore()
    # The own connection's telegrams are recorded as its own again.
    bus.connection.dispatch_raw_cemi(_TELEGRAM)
    assert bus.kinds()[5:] == [STOP, START, TELEGRAM]
    assert bus.records()[-1].connection_name == _LINK.endpoint_name


def test_stopping_home_assistants_recording_while_the_connection_is_opened_anew(
    bus: _Bus,
) -> None:
    bus.connect()
    bus.lose()
    bus.close_to_reopen()
    _foreign(bus)
    bus.monitor.stop(MonitorKind.GROUP)
    # Started again it is the own connection's, not Home Assistant's.
    bus.monitor.start(MonitorKind.GROUP)
    assert bus.kinds()[5:] == [STOP, START, LOST]
    assert bus.records()[-2].connection_name == _LINK.name
    _foreign(bus)
    bus.monitor.stop(MonitorKind.GROUP)
    stopped = bus.kinds()
    bus.open()
    bus.restore()
    assert bus.kinds() == stopped


@pytest.mark.parametrize("reopening", [False, True])
def test_home_assistants_recording_goes_on_after_clear(
    bus: _Bus, reopening: bool
) -> None:
    if reopening:
        bus.connect()
        bus.lose()
        bus.close_to_reopen()
    _foreign(bus)
    channel = bus.monitor.channel(MonitorKind.GROUP)
    before = channel.start_entry
    bus.monitor.clear_log(MonitorKind.GROUP)
    assert channel.foreign
    assert channel.connection_name == _HOME_ASSISTANT.endpoint_name
    _foreign(bus)
    # One start entry, the same as before but for its time; Home Assistant's connection is not lost.
    assert bus.kinds() == [START, TELEGRAM]
    start, telegram = bus.records()
    assert before is not None and start is not before
    assert (start.connection_name, start.connector_type, start.connection_options) == (
        before.connection_name,
        before.connector_type,
        before.connection_options,
    )
    assert start.connection_name == _HOME_ASSISTANT.name
    assert telegram.connection_name == _HOME_ASSISTANT.endpoint_name
    # The own connection still takes over from it.
    bus.connect()
    assert bus.kinds() == [START, TELEGRAM, STOP, START]
    assert bus.records()[-1].connection_name == _LINK.name
    assert not channel.foreign


def test_the_bus_monitors_recording_goes_on_after_clear(bus: _Bus) -> None:
    bus.start_busmonitor()
    bus.monitor.clear_log(MonitorKind.BUS)
    bus.connection.dispatch_busmonitor_cemi(_BUS_FRAME)
    assert bus.kinds(MonitorKind.BUS) == [START, TELEGRAM]
    start, telegram = bus.records(MonitorKind.BUS)
    assert start.connection_name == _LINK.name
    assert start.mode is Mode.BUSMONITOR
    assert telegram.connection_name == _LINK.endpoint_name


def test_a_lost_bus_monitor_is_not_home_assistants_loss(bus: _Bus) -> None:
    bus.start_busmonitor()
    _foreign(bus)
    bus.lose()
    bus.restore()
    assert bus.kinds() == [START, TELEGRAM]
    assert bus.kinds(MonitorKind.BUS) == [START, LOST, BACK]


def test_nothing_is_recorded_after_stop(bus: _Bus) -> None:
    bus.connect()
    bus.lose()
    bus.monitor.stop(MonitorKind.GROUP)
    bus.lose()
    bus.restore()
    assert bus.kinds() == [START, LOST, STOP]


def test_a_recording_with_losses_is_exported_and_imported(bus: _Bus) -> None:
    bus.connect()
    bus.lose(3)
    bus.restore()
    bus.connection.dispatch_raw_cemi(_TELEGRAM)
    bus.lose(3)

    def content(records: list[MonitorRecord]) -> list[Any]:
        return [(r.kind, r.ticks, r.connection_name, r.raw) for r in records]

    recorded = bus.records()
    imported = import_xml(export_xml(recorded))
    assert imported.skipped == 0
    assert [r.kind for r in imported.records] == [START, LOST, BACK, TELEGRAM, LOST]
    assert content(imported.records) == content(recorded)
    # Every loss of an older recording is kept.
    many = [MonitorRecord(kind=LOST, ticks=n, connection_name="x") for n in range(1, 4)]
    assert content(import_xml(export_xml(many)).records) == content(many)
