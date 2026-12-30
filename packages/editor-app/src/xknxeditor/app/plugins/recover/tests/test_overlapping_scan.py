"""A scan asks several addresses whether somebody is there while others are still waited for, and
reads those that answer one after the other. Over the real xknx, on a bus made up in the test."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from itertools import pairwise
from types import SimpleNamespace

import pytest

from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.tests._scan_bus import BUSY, DEVICE, MUTE, ScanBus
from xknxeditor.app.plugins.recover.unanswered import ScanReport

_Make = Callable[[dict[str, str]], ScanBus]


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Make]:
    made: list[ScanBus] = []

    def make(devices: dict[str, str]) -> ScanBus:
        project = SimpleNamespace(is_open=False, download_generation=1)
        made.append(ScanBus(monkeypatch, devices, project))
        return made[-1]

    yield make
    for one in made:
        one.close()


def _report(bus: ScanBus) -> ScanReport:
    report = bus.service.scan_report()
    assert report is not None
    return report


def _found(bus: ScanBus) -> list[str]:
    return [entry.address for entry in bus.service.entries]


def _line(first: int, last: int) -> set[str]:
    return {f"1.1.{n}" for n in range(first, last + 1)}


def test_a_nearly_empty_line_takes_minutes_and_not_an_hour(bus: _Make) -> None:
    there = {"1.1.7": DEVICE, "1.1.130": DEVICE, "1.1.255": DEVICE}
    scan = bus(there)
    scan.scan("1.1.1", "1.1.255")
    assert _found(scan) == list(there)
    assert _report(scan).silent == _line(1, 255) - set(there)
    assert _report(scan).complete
    # One after the other it takes 252 times 12 s, more than 50 minutes.
    assert scan.clock.now < 3 * 60


def test_the_result_is_that_of_a_scan_one_after_the_other(
    bus: _Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    kinds = {
        "1.1.1": DEVICE,
        "1.1.3": MUTE,
        "1.1.4": BUSY,
        "1.1.9": DEVICE,
        "1.1.14": DEVICE,
        "1.1.17": MUTE,
    }
    overlapping = bus(kinds)
    overlapping.scan("1.1.1", "1.1.20")
    monkeypatch.setattr(recover_service, "_SEARCH_BLOCK", 1)
    in_turn = bus(kinds)
    in_turn.scan("1.1.1", "1.1.20")
    assert _found(overlapping) == _found(in_turn) == ["1.1.1", "1.1.9", "1.1.14"]
    assert _report(overlapping) == _report(in_turn)
    assert overlapping.service.scan_done == in_turn.service.scan_done == 20


def test_nobody_is_silent_who_was_not_asked_twice(bus: _Make) -> None:
    scan = bus({})
    scan.scan("1.1.1", "1.1.5")
    for address in _line(1, 5):
        assert [what for _, to, what in scan.sent if to == address] == [
            "TConnect",
            *["DeviceDescriptorRead"] * 2,
            "TDisconnect",
        ]


def test_a_device_that_missed_the_first_question_is_found(bus: _Make) -> None:
    scan = bus({})
    asked: list[str] = []

    def lose_the_first(address: str) -> None:
        if address == "1.1.3" and scan.sent[-1][2] == "DeviceDescriptorRead":
            asked.append(address)
            if len(asked) == 2:
                scan.devices[address] = DEVICE

    scan.on_send = lose_the_first
    scan.scan("1.1.1", "1.1.5")
    assert _found(scan) == ["1.1.3"]
    assert _report(scan).silent == _line(1, 5) - {"1.1.3"}


def test_a_device_found_is_read_with_as_many_repetitions_as_any_other(
    bus: _Make,
) -> None:
    scan = bus({"1.1.2": DEVICE})
    opened: list[str] = []

    def connect(address: str) -> None:
        opened.append(address)
        if opened.count("1.1.2") == 2:
            scan.devices.clear()

    scan.on_connect = connect
    scan.scan("1.1.1", "1.1.3")
    second = [
        n
        for n, (_, to, what) in enumerate(scan.sent)
        if (to, what) == ("1.1.2", "TConnect")
    ][1]
    assert [what for _, _, what in scan.sent[second:]] == [
        "TConnect",
        *["DeviceDescriptorRead"] * 4,
        "TDisconnect",
    ]


def test_the_telegrams_to_silent_addresses_do_not_come_all_at_once(bus: _Make) -> None:
    scan = bus({})
    scan.scan("1.1.1", "1.1.12")
    opened = [at for at, _, what in scan.sent if what == "TConnect"]
    assert all(b - a >= 0.25 for a, b in pairwise(opened))


def test_the_next_address_is_asked_as_soon_as_one_is_done(bus: _Make) -> None:
    scan = bus({})
    scan.scan("1.1.1", "1.1.60")
    limit = recover_service._SEARCH_PARALLEL
    waiting: set[str] = set()
    most = 0
    for _, address, what in scan.sent:
        if what == "TConnect":
            waiting.add(address)
        elif what == "TDisconnect":
            waiting.remove(address)
        most = max(most, len(waiting))
    assert most == limit
    # Not in rounds, which would wait for the last one of each: the last address is asked while
    # those before it are still waited for.
    opened = {to: at for at, to, what in scan.sent if what == "TConnect"}
    ended = {to: at for at, to, what in scan.sent if what == "TDisconnect"}
    assert opened[f"1.1.{limit + 1}"] < ended["1.1.2"]


def test_a_device_is_read_while_nobody_else_is_asked(bus: _Make) -> None:
    scan = bus({"1.1.2": DEVICE, "1.1.3": DEVICE})
    scan.scan("1.1.1", "1.1.20")
    reads = [n for n, (_, _, what) in enumerate(scan.sent) if what.startswith("Prop")]
    assert reads
    for address in ("1.1.2", "1.1.3"):
        own = [n for n in reads if scan.sent[n][1] == address]
        assert {to for _, to, _ in scan.sent[own[0] : own[-1] + 1]} == {address}


@pytest.mark.parametrize("back", [False, True])
def test_a_lost_connection_makes_nobody_silent(bus: _Make, back: bool) -> None:
    block = recover_service._SEARCH_BLOCK
    scan = bus({"1.1.90": DEVICE})

    def connect(address: str) -> None:
        if address == f"1.1.{block + 3}":
            scan.interface(False)
            if back:
                scan.clock.call_later(1, scan.interface, True)

    scan.on_connect = connect
    scan.scan("1.1.1", "1.1.100")
    report = _report(scan)
    assert report.silent == _line(1, block)
    assert report.unreadable == set()
    assert report.interrupted and not report.complete
    assert _found(scan) == (["1.1.90"] if back else [])


def test_stop_ends_the_scan_after_those_being_asked(bus: _Make) -> None:
    block = recover_service._SEARCH_BLOCK
    scan = bus({f"1.1.{block + 1}": DEVICE})
    last = f"1.1.{block + 4}"
    scan.on_connect = lambda to: scan.service.stop() if to == last else None
    scan.scan("1.1.1", "1.1.100")
    assert _report(scan).silent == _line(1, block)
    assert not _report(scan).complete
    # Neither one more address nor the device found meanwhile.
    assert {to for _, to, _ in scan.sent} == _line(1, block + 4)
    assert _found(scan) == []


def test_a_device_that_no_longer_answers_when_it_is_read_is_unreadable(
    bus: _Make,
) -> None:
    scan = bus({"1.1.2": DEVICE})
    opened: list[str] = []

    def connect(address: str) -> None:
        opened.append(address)
        if opened.count("1.1.2") == 2:
            scan.devices.clear()

    scan.on_connect = connect
    scan.scan("1.1.1", "1.1.3")
    assert _report(scan).silent == {"1.1.1", "1.1.3"}
    assert _report(scan).unreadable == {"1.1.2"}
    assert _report(scan).complete


def test_a_scan_that_breaks_off_leaves_nothing_running(bus: _Make) -> None:
    scan = bus({})

    def fail(address: str) -> None:
        if address == "1.1.4":
            raise RuntimeError("broken")

    scan.on_connect = fail
    scan.scan("1.1.1", "1.1.8")
    assert scan.service.error == "broken"
    assert not _report(scan).complete
    sent = len(scan.sent)
    scan.clock.call_later(60, scan.clock.stop)
    scan.clock.run_forever()
    assert len(scan.sent) == sent
