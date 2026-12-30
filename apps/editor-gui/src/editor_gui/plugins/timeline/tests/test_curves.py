"""Which values the Timeline draws, how long each holds, and what of the log it reads again."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray, DPTBinary
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.timeline import curves as timeline_curves
from editor_gui.plugins.timeline.curves import Chart, Curves, Piece, _Run
from xknxeditor.app.plugins.connection.service import LinkInfo
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    LogPart,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.monitor.tests.service_support import FakeConnection, _raw

# pyright: reportPrivateUsage=false

_START = 1_800_000_000.0
_LIGHT = GroupAddress("1/1/1").raw
_LEVEL = GroupAddress("1/1/2").raw
_OTHER = GroupAddress("1/1/3").raw
_DPTS: dict[int, str | None] = {_LIGHT: "DPST-1-1", _LEVEL: "DPST-5-10"}


class _Bus:
    """The real Group Monitor and the curves read from it, with a clock set by the test."""

    def __init__(self) -> None:
        self.now = 0.0
        self.monitor = MonitorService(
            cast(Any, FakeConnection()),
            clock=lambda: int((_START + self.now) * TICKS_PER_SECOND),
        )
        self.read: list[LogPart] = []
        self.curves = Curves(self._read_log)
        self.dpts = dict(_DPTS)

    def _read_log(self, last: MonitorRecord | None) -> LogPart:
        part = self.monitor.read_group_log(last)
        self.read.append(part)
        return part

    def receive(self, raw: int, value: int, at: float) -> None:
        self.now = at
        payload = DPTBinary(value) if raw == _LIGHT else DPTArray((value,))
        self.monitor.on_raw_cemi(_raw(str(GroupAddress(raw)), GroupValueWrite(payload)))

    def at(self, at: float, action: Callable[..., None], *args: object) -> None:
        self.now = at
        action(*args)

    def chart(self, window: float = 0.0, at: float | None = None) -> Chart:
        self.now = self.now if at is None else at
        self.curves.update(dict(self.dpts))
        return self.curves.chart(
            window, _START + self.now, self.monitor.is_group_recording()
        )

    def shown(
        self, raw: int, window: float = 0.0, at: float | None = None
    ) -> list[tuple[list[tuple[float, float]], float]]:
        """Each piece of an address: its points and its end, from the start of the test."""
        return [
            ([(t - _START, value) for t, value in piece.points], piece.end - _START)
            for piece in self.chart(window, at).pieces.get(raw, [])
        ]


@pytest.fixture
def bus() -> _Bus:
    bus = _Bus()
    bus.monitor.on_connected()
    return bus


def test_every_value_is_drawn_however_many_other_telegrams_came_in(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 1)
    for i in range(9_000):
        bus.receive(_OTHER, i % 256, 2 + i / 100)
    bus.receive(_LIGHT, 0, 200)
    assert bus.shown(_LIGHT) == [([(1, 1.0), (200, 0.0)], 200)]


def test_the_last_value_holds_until_now_while_recording(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    assert bus.shown(_LIGHT, at=500) == [([(10, 1.0)], 500)]
    chart = bus.chart()
    assert (chart.left, chart.right) == (_START + 10, _START + 500)


def test_a_loaded_recording_holds_its_values_until_its_last_entry(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    bus.receive(_OTHER, 1, 60)
    records = bus.monitor.channel(MonitorKind.GROUP).log.snapshot()
    bus.monitor.load(MonitorKind.GROUP, records)
    assert bus.shown(_LIGHT, at=500) == [([(10, 1.0)], 60)]
    # Recorded values, but none in the time window: not the same as none at all.
    chart = bus.chart(300)
    assert chart.recorded and not chart.pieces


def test_a_time_window_begins_with_the_value_from_before(bus: _Bus) -> None:
    bus.receive(_LIGHT, 0, 0)
    bus.receive(_LIGHT, 1, 10)
    bus.receive(_LIGHT, 0, 450)
    assert bus.shown(_LIGHT, 300, at=500) == [([(10, 1.0), (450, 0.0)], 500)]
    assert bus.shown(_LIGHT, 300, at=2000) == [([(450, 0.0)], 2000)]
    chart = bus.chart(300)
    assert (chart.left, chart.right) == (_START + 1700, _START + 2000)
    assert chart.ranges == {_LIGHT: (0.0, 0.0)}


def _stop(bus: _Bus) -> None:
    bus.at(100, bus.monitor.stop, MonitorKind.GROUP)
    cast(Any, bus.monitor._connection).xknx = object()
    bus.at(200, bus.monitor.start, MonitorKind.GROUP)


def _disconnect(bus: _Bus) -> None:
    bus.at(100, bus.monitor.on_disconnected)
    bus.at(200, bus.monitor.on_connected)


def _lose(bus: _Bus) -> None:
    bus.at(100, bus.monitor.on_link_state, False)
    bus.at(150, bus.monitor.on_link_state, False)
    bus.at(200, bus.monitor.on_link_state, True)


@pytest.mark.parametrize("interrupt", [_stop, _disconnect, _lose])
def test_no_line_crosses_a_time_without_recording(
    bus: _Bus, interrupt: Callable[[_Bus], None]
) -> None:
    bus.receive(_LIGHT, 1, 10)
    interrupt(bus)
    # The value may have changed meanwhile: nothing is known until the next telegram.
    assert bus.shown(_LIGHT, at=250) == [([(10, 1.0)], 100)]
    assert bus.shown(_LIGHT, 100, at=250) == []
    bus.receive(_LIGHT, 0, 300)
    assert bus.shown(_LIGHT, at=400) == [([(10, 1.0)], 100), ([(300, 0.0)], 400)]
    # Read at once instead of bit by bit, it is the same.
    assert bus.read[-1].continued
    bus.curves = Curves(bus.monitor.read_group_log)
    assert bus.shown(_LIGHT, at=400) == [([(10, 1.0)], 100), ([(300, 0.0)], 400)]


@pytest.mark.parametrize(
    "interrupt",
    [
        lambda bus: bus.monitor.stop(MonitorKind.GROUP),
        lambda bus: bus.monitor.on_link_state(False),
    ],
)
def test_nothing_holds_on_while_nothing_is_recorded(
    bus: _Bus, interrupt: Callable[[_Bus], None]
) -> None:
    bus.receive(_LIGHT, 1, 10)
    bus.at(100, interrupt, bus)
    assert bus.shown(_LIGHT, at=250) == [([(10, 1.0)], 100)]


def test_a_recording_cut_off_without_an_end_holds_to_its_last_entry(bus: _Bus) -> None:
    """As when the editor was ended by force: the saved telegrams have no stop entry."""
    bus.receive(_LIGHT, 1, 10)
    bus.receive(_OTHER, 1, 60)
    saved = bus.monitor.channel(MonitorKind.GROUP).log.snapshot()
    later = _Bus()
    later.monitor.on_connected()
    later.now = 5000
    log = later.monitor.channel(MonitorKind.GROUP).log
    log.replace([*saved, *later.monitor.going_on(MonitorKind.GROUP)])
    later.receive(_LIGHT, 0, 5010)
    assert later.shown(_LIGHT, at=5020) == [
        ([(10, 1.0)], 60),
        ([(5010, 0.0)], 5020),
    ]


def test_reads_comments_and_values_that_do_not_fit_draw_nothing(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    bus.now = 20
    bus.monitor.on_raw_cemi(_raw("1/1/1", GroupValueRead()))
    bus.monitor.on_raw_cemi(_raw("1/1/1", GroupValueWrite(DPTArray((1, 2)))))
    bus.monitor.channel(MonitorKind.GROUP).log.append(
        MonitorRecord(RecordKind.COMMENT, ticks=0, text="a comment")
    )
    assert bus.shown(_LIGHT, at=30) == [([(10, 1.0)], 30)]


def test_telegrams_with_an_earlier_time_are_put_in_order(bus: _Bus) -> None:
    for at, value in ((10, 1), (30, 0), (20, 1)):  # the clock was set back
        bus.receive(_LIGHT, value, at)
    assert bus.shown(_LIGHT, at=40) == [([(10, 1.0), (20, 1.0), (30, 0.0)], 40)]


def test_a_new_telegram_does_not_read_the_log_again(
    bus: _Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoded: list[object] = []
    decode = timeline_curves.decode_numeric

    def counted(payload: Any, dpt: str | None) -> float | None:
        decoded.append(payload)
        return decode(payload, dpt)

    monkeypatch.setattr(timeline_curves, "decode_numeric", counted)
    bus.monitor.set_max_records(MonitorKind.GROUP, 10_001)
    for i in range(10_000):
        bus.receive(_LEVEL, i % 256, i)
    assert len(bus.chart().pieces[_LEVEL][0].points) == 10_000
    assert (len(bus.read[-1].records), len(decoded)) == (10_001, 10_000)

    # Without a new one nothing is read; the second new one trims the log by a tenth.
    for new, left in ((0, 10_000), (1, 9_002), (1, 9_003)):
        decoded.clear()
        for _ in range(new):
            bus.receive(_LEVEL, 7, bus.now + 1)
        points = bus.chart().pieces[_LEVEL][0].points
        assert (len(bus.read[-1].records), len(decoded), len(points)) == (
            new,
            new,
            left,
        )
    # Exactly those that the Group Monitor still has.
    assert [t for t, _ in points] == [
        t.timestamp.timestamp() for t in bus.monitor.telegrams()
    ]


def test_the_values_are_right_after_the_log_was_cleared_or_loaded(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    assert bus.shown(_LIGHT)
    recording = bus.monitor.channel(MonitorKind.GROUP).log.snapshot()
    bus.at(20, bus.monitor.clear_log, MonitorKind.GROUP)
    assert bus.shown(_LIGHT) == [] and not bus.chart().recorded
    bus.receive(_LIGHT, 0, 30)
    assert bus.shown(_LIGHT, at=40) == [([(30, 0.0)], 40)]
    bus.monitor.load(MonitorKind.GROUP, recording)
    assert bus.shown(_LIGHT) == [([(10, 1.0)], 10)]


def test_values_trimmed_all_at_once_are_gone(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    for i in range(20):
        bus.receive(_LEVEL, i, 20 + i)
    assert bus.shown(_LIGHT)
    bus.monitor.set_max_records(MonitorKind.GROUP, 10)
    assert bus.shown(_LIGHT) == []
    assert [value for _t, value in bus.shown(_LEVEL)[0][0]] == [*range(10, 20)]


def test_each_address_has_a_range_of_its_own_over_all_its_pieces(bus: _Bus) -> None:
    bus.receive(_LIGHT, 1, 10)
    bus.receive(_LEVEL, 200, 20)
    _disconnect(bus)
    bus.receive(_LEVEL, 90, 300)
    bus.receive(_LEVEL, 150, 310)
    chart = bus.chart()
    assert len(chart.pieces[_LEVEL]) == 2
    assert chart.ranges == {_LIGHT: (1.0, 1.0), _LEVEL: (90.0, 200.0)}


def test_ticking_another_address_reads_its_earlier_values(bus: _Bus) -> None:
    bus.dpts = {_LIGHT: "DPST-1-1"}
    bus.receive(_LIGHT, 1, 10)
    bus.receive(_LEVEL, 5, 20)
    assert [*bus.chart().pieces] == [_LIGHT]
    bus.dpts[_LEVEL] = "DPST-5-10"
    assert bus.shown(_LEVEL, at=30) == [([(20, 5.0)], 30)]
    # A datapoint type its telegrams do not fit.
    bus.dpts[_LEVEL] = "DPST-9-1"
    assert bus.shown(_LEVEL) == []


def test_values_within_one_pixel_are_one_step() -> None:
    run = _Run()
    for number, (time, value) in enumerate(
        [(0.0, 3.0), (0.4, 9.0), (0.8, 1.0), (0.9, 4.0), (5.0, 2.0)]
    ):
        run.add(time, value, number)
    piece = Piece(run, 0, 5, 6.0)
    assert [*piece.steps(1.0)] == [
        (0.0, 0.9, 1.0, 9.0, 4.0),
        (5.0, 5.0, 2.0, 2.0, 2.0),
    ]
    assert [step.value for step in piece.steps(0.0)] == [3.0, 9.0, 1.0, 4.0, 2.0]


def test_a_running_recording_goes_on_after_saved_telegrams(bus: _Bus) -> None:
    going_on = bus.monitor.going_on
    assert [r.kind for r in going_on(MonitorKind.GROUP)] == [RecordKind.START]
    bus.at(50, bus.monitor.on_link_state, False)
    start, lost = going_on(MonitorKind.GROUP)
    assert (start.kind, lost.kind) == (RecordKind.START, RecordKind.CONNECTION_LOST)
    assert start.ticks == lost.ticks == int((_START + 50) * TICKS_PER_SECOND)
    bus.monitor.stop(MonitorKind.GROUP)
    assert going_on(MonitorKind.GROUP) == []


def test_another_programs_recording_goes_on_as_that_one() -> None:
    bus = _Bus()
    link = LinkInfo("Home Assistant", "224.0.23.12", 3671, "IpRouting")
    bus.monitor.on_foreign_cemi(
        _raw("1/1/1", GroupValueWrite(DPTBinary(1))),
        datetime.fromtimestamp(_START),
        link,
    )
    [start] = bus.monitor.going_on(MonitorKind.GROUP)
    assert (start.kind, start.connection_name) == (RecordKind.START, link.name)


def test_other_group_keys_have_the_log_read_again(
    bus: _Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys: dict[int, bytes] = {}
    version = [0]
    monkeypatch.setattr(frames, "secure_group_keys", lambda: keys)
    monkeypatch.setattr(frames, "group_keys_version", lambda: version[0])
    key = bytes(range(16))
    sender = DataSecure(
        group_key_table={GroupAddress(_LIGHT): key}, individual_address_table={}
    )
    data = CEMIFrame.from_knx(
        _raw(str(GroupAddress(_LIGHT)), GroupValueWrite(DPTBinary(1)))
    ).data
    assert isinstance(data, CEMILData)
    bus.now = 1
    bus.monitor.on_raw_cemi(
        CEMIFrame(
            code=CEMIMessageCode.L_DATA_IND, data=sender.outgoing_cemi(data)
        ).to_knx()
    )
    bus.receive(_LEVEL, 5, 2)
    assert bus.shown(_LIGHT) == []
    keys[_LIGHT] = key
    version[0] += 1
    assert [points for points, _end in bus.shown(_LIGHT)] == [[(1, 1.0)]]
    assert [points for points, _end in bus.shown(_LEVEL)] == [[(2, 5.0)]]
    # Only once.
    bus.shown(_LIGHT)
    assert bus.read[-1].continued and bus.read[-1].records == []
