"""Tests for replaying recorded group telegrams with their original timing."""

from __future__ import annotations

from concurrent.futures import Future
from typing import Any

from xknx.cemi import CEMIFrame, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram.apci import GroupValueWrite

from xknxeditor.app.plugins.monitor.frames import L_DATA_CON, decode_cemi
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.replay import (
    Replayer,
    ReplayItem,
    ReplaySends,
    build_plan,
)
from xknxeditor.app.plugins.monitor.tests.service_support import _raw

# pyright: reportPrivateUsage=false

WRITE = bytes.fromhex("2900BCE0102F1820010081")
READ = bytes.fromhex("2900BCE0102F1820010000")
SECURE = bytes.fromhex("2900BCE0110108010A03F1100000000000")
INDIVIDUAL = bytes.fromhex("2900B0601101110500" + "80")


def _record(seconds: float, raw: bytes) -> MonitorRecord:
    return MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=int(seconds * TICKS_PER_SECOND), raw=raw
    )


def test_plan_keeps_relative_timing_and_skips_secure() -> None:
    records = [
        MonitorRecord(kind=RecordKind.START, ticks=0),
        _record(10.0, WRITE),
        _record(10.5, SECURE),
        _record(11.25, INDIVIDUAL),
        _record(12.0, READ),
    ]
    plan = build_plan(records)
    assert plan.skipped_secure == 1
    assert [item.offset for item in plan.items] == [0.0, 2.0]
    first = CEMIFrame.from_knx(plan.items[0].raw)
    assert first.code is CEMIMessageCode.L_DATA_REQ


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.waits: list[float] = []

    def clock(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        self.now += seconds
        return False


def test_replayer_sends_at_offsets() -> None:
    fake = FakeClock()
    sent: list[tuple[float, bytes]] = []
    replayer = Replayer(
        lambda raw: sent.append((fake.now, raw)), clock=fake.clock, wait=fake.wait
    )
    items = [
        ReplayItem(0.0, b"a"),
        ReplayItem(1.5, b"b"),
        ReplayItem(1.5, b"c"),
        ReplayItem(4.0, b"d"),
    ]
    assert replayer.run(items) == 4
    assert sent == [(100.0, b"a"), (101.5, b"b"), (101.5, b"c"), (104.0, b"d")]
    assert fake.waits == [1.5, 2.5]


def test_replayer_cancel_stops_sending() -> None:
    fake = FakeClock()
    sent: list[bytes] = []

    def wait(seconds: float) -> bool:
        replayer.cancel()
        return True

    replayer = Replayer(sent.append, clock=fake.clock, wait=wait)
    assert replayer.run([ReplayItem(0.0, b"a"), ReplayItem(5.0, b"b")]) == 1
    assert sent == [b"a"]
    assert replayer.cancelled


class _Link:
    """An interface that confirms only when told to, and the time."""

    def __init__(self) -> None:
        self.now = 0.0
        self.futures: list[Future[Any]] = []
        self.sends = ReplaySends(lambda future: future.cancel(), lambda: self.now)

    def submit(self, _raw_cemi: bytes) -> Future[Any]:
        self.futures.append(Future())
        return self.futures[-1]

    def send(self, address: str) -> bool:
        return self.sends.send(_request(address), self.submit)

    def confirm(self, address: str) -> None:
        raw = bytes((L_DATA_CON,)) + _request(address)[1:]
        self.sends.heard(decode_cemi(raw))


def _request(address: str) -> bytes:
    (item,) = build_plan([_write(address)]).items
    return item.raw


def _write(address: str) -> MonitorRecord:
    return MonitorRecord(
        RecordKind.TELEGRAM, 0, _raw(address, GroupValueWrite(DPTBinary(1)))
    )


def test_a_telegram_counts_once_the_interface_confirmed_it() -> None:
    link = _Link()
    assert link.send("1/2/3") and link.send("1/2/4")
    link.futures[0].set_result(None)
    assert link.sends.sent == 0
    link.confirm("1/2/3")
    link.confirm("1/2/3")
    assert link.sends.sent == 1
    # Confirmed before its acknowledgement: it counts, and is taken back as xknx would repeat it.
    link.confirm("1/2/4")
    assert link.sends.sent == 2
    link.sends.lose()
    assert link.futures[1].cancelled()
    assert link.sends.settle(0) == 2


def test_a_loss_takes_back_what_is_handed_over_at_that_moment() -> None:
    link = _Link()

    def submit(raw: bytes) -> Future[Any]:
        link.sends.lose()
        link.sends.resume()
        return link.submit(raw)

    link.sends.send(_request("1/2/3"), submit)
    assert link.futures[0].cancelled()
    assert link.send("1/2/4")
    assert not link.futures[1].cancelled()
    assert link.sends.settle(0) == 0
    assert link.futures[1].cancelled()
    assert not link.send("1/2/5")


def test_a_silent_interface_gets_nothing_until_it_is_heard() -> None:
    link = _Link()
    assert link.send("1/2/3")
    link.futures[0].set_result(None)
    link.now = 0.9
    assert link.send("1/2/4")
    link.futures[1].set_result(None)
    link.now = 1.1
    assert not link.send("1/2/5")
    # Any frame tells that it is there: only the first one's confirmation was missing.
    link.sends.heard(None)
    assert link.sends.sent == 1
    assert link.send("1/2/6")


def test_a_refused_telegram_is_not_waited_for() -> None:
    link = _Link()
    assert not link.sends.send(_request("1/2/3"), lambda _raw: None)
    assert link.send("1/2/4")
    link.futures[0].set_exception(OSError())
    link.now = 60
    assert link.send("1/2/5")
    assert link.sends.sent == 0
