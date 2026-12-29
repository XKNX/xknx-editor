"""What a scan tells of the addresses without a device it could read: who did not answer, who
could not be read, and what was not asked. Over the real xknx, on a bus made up in the test."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.tests._scan_bus import BUSY, DEVICE, MUTE, ScanBus
from xknxeditor.app.plugins.recover.unanswered import ScanReport

_Make = Callable[[dict[str, str]], ScanBus]


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Make]:
    # One address after the other, for the exact telegrams and times. test_overlapping_scan.py
    # tests several at a time.
    monkeypatch.setattr(recover_service, "_SEARCH_PARALLEL", 1)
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


def _descriptor_reads(start: float, address: str) -> list[tuple[float, str, str]]:
    """The connection to an address nobody is at, opened at ``start``."""
    return [
        (start, address, "TConnect"),
        *((round(start + 3 * n, 3), address, "DeviceDescriptorRead") for n in range(4)),
        (round(start + 12, 3), address, "TDisconnect"),
    ]


def _identified(start: float, address: str) -> list[tuple[float, str, str]]:
    """The exchange with a device that is read, from ``start`` on."""

    def at(offset: float, what: str) -> tuple[float, str, str]:
        return (round(start + offset, 3), address, what)

    return [
        at(0, "TConnect"),
        at(0, "DeviceDescriptorRead"),
        at(0, "TAck"),
        at(0.05, "PropertyValueRead"),
        at(0.05, "TAck"),
        at(0.1, "PropertyValueRead"),
        at(0.1, "TAck"),
        at(0.15, "PropertyValueRead"),
        at(0.15, "TDisconnect"),
        at(0.15, "TAck"),
    ]


def test_the_telegrams_and_pauses_are_those_from_before_the_lists(bus: _Make) -> None:
    """Recorded with the scan as it was before it told who did not answer."""
    scan = bus({"1.1.1": DEVICE, "1.1.3": MUTE, "1.1.4": BUSY, "1.1.6": DEVICE})
    scan.scan("1.1.1", "1.1.6")
    assert scan.sent == [
        *_identified(0.0, "1.1.1"),
        *_descriptor_reads(0.3, "1.1.2"),
        (12.3, "1.1.3", "TConnect"),
        (12.3, "1.1.3", "DeviceDescriptorRead"),
        (18.3, "1.1.3", "TDisconnect"),
        (18.3, "1.1.4", "TConnect"),
        (18.3, "1.1.4", "DeviceDescriptorRead"),
        *_descriptor_reads(18.3, "1.1.5"),
        *_identified(30.3, "1.1.6"),
    ]


def test_a_lost_connection_changes_no_telegram(bus: _Make) -> None:
    """Recorded as above."""
    scan = bus({"1.1.3": DEVICE})
    scan.on_connect = lambda address: scan.interface(address != "1.1.2")
    scan.scan("1.1.1", "1.1.4")
    assert scan.sent == [
        *_descriptor_reads(0.0, "1.1.1"),
        (12.0, "1.1.2", "TConnect"),
        *_identified(12.0, "1.1.3"),
        *_descriptor_reads(12.3, "1.1.4"),
    ]


def test_all_answer(bus: _Make) -> None:
    scan = bus({"1.1.1": DEVICE, "1.1.2": DEVICE})
    scan.scan("1.1.1", "1.1.2")
    assert [entry.address for entry in scan.service.entries] == ["1.1.1", "1.1.2"]
    report = _report(scan)
    assert (report.silent, report.unreadable) == (set(), set())
    assert report.complete and not report.interrupted


def test_the_silent_and_the_unreadable_are_told_apart(bus: _Make) -> None:
    scan = bus({"1.1.1": DEVICE, "1.1.3": MUTE, "1.1.4": BUSY})
    scan.scan("1.1.1", "1.1.4")
    assert [entry.address for entry in scan.service.entries] == ["1.1.1"]
    report = _report(scan)
    assert report.silent == {"1.1.2"}
    assert report.unreadable == {"1.1.3", "1.1.4"}
    assert report.complete and not report.interrupted


@pytest.mark.parametrize("there", [None, MUTE, DEVICE])
def test_the_address_asked_when_stop_is_pressed_does_not_count(
    bus: _Make, there: str | None
) -> None:
    scan = bus({} if there is None else {"1.1.2": there})

    def stop(address: str) -> None:
        if address == "1.1.2":
            scan.service.stop()

    scan.on_connect = stop
    scan.scan("1.1.1", "1.1.4")
    assert {address for _, address, _ in scan.sent} == {"1.1.1", "1.1.2"}
    report = _report(scan)
    assert (report.silent, report.unreadable) == ({"1.1.1"}, set())
    assert not report.complete and not report.interrupted
    # A device that was read all the same is listed.
    assert len(scan.service.entries) == (there == DEVICE)


@pytest.mark.parametrize("back_at", ["1.1.3", "never"])
def test_nobody_is_silent_once_the_connection_to_the_interface_was_lost(
    bus: _Make, back_at: str
) -> None:
    scan = bus({"1.1.4": MUTE, "1.1.5": DEVICE})

    def connect(address: str) -> None:
        if address in ("1.1.2", back_at):
            scan.interface(address == back_at)

    scan.on_connect = connect
    scan.scan("1.1.1", "1.1.6")
    report = _report(scan)
    assert report.silent == {"1.1.1"}
    assert report.interrupted and not report.complete
    # Who answers over the connection made again is there.
    back = back_at != "never"
    assert report.unreadable == ({"1.1.4"} if back else set())
    assert [e.address for e in scan.service.entries] == (["1.1.5"] if back else [])


@pytest.mark.parametrize("there", [None, MUTE])
@pytest.mark.parametrize("comes_back", [False, True])
def test_a_connection_lost_while_the_answer_is_waited_for(
    bus: _Make, there: str | None, comes_back: bool
) -> None:
    """Every telegram was confirmed, but the answer could not come through."""
    scan = bus({} if there is None else {"1.1.2": there})

    def connect(address: str) -> None:
        if address == "1.1.2":
            # In the last wait for an acknowledgement, or in the wait for the response.
            after = 10.0 if there is None else 2.0
            scan.clock.call_later(after, scan.interface, False)
            if comes_back:
                scan.clock.call_later(after + 1, scan.interface, True)

    scan.on_connect = connect
    scan.scan("1.1.1", "1.1.2")
    report = _report(scan)
    assert (report.silent, report.unreadable) == ({"1.1.1"}, set())
    assert report.interrupted and not report.complete


def test_a_connection_lost_before_the_scan(bus: _Make) -> None:
    scan = bus({})
    scan.interface(False)
    scan.on_connect = lambda _address: scan.interface(True)
    scan.scan("1.1.1", "1.1.2")
    assert _report(scan).silent == set()
    assert _report(scan).interrupted


@pytest.mark.parametrize("there", [None, MUTE])
def test_the_address_the_editor_sends_from_is_not_silent(
    bus: _Make, there: str | None
) -> None:
    scan = bus({} if there is None else {"1.1.2": there})
    scan.xknx.current_address = IndividualAddress("1.1.2")
    scan.scan("1.1.1", "1.1.3")
    # It is asked as before.
    assert {address for _, address, _ in scan.sent} == {"1.1.1", "1.1.2", "1.1.3"}
    report = _report(scan)
    assert report.silent == {"1.1.1", "1.1.3"}
    assert report.unreadable == (set() if there is None else {"1.1.2"})
    assert report.complete


def test_the_scan_leaves_no_listener_behind(bus: _Make) -> None:
    scan = bus({})
    scan.scan("1.1.1", "1.1.1")
    manager = scan.xknx.connection_manager
    assert not manager._connection_state_changed_cbs  # pyright: ignore[reportPrivateUsage]
    scan.interface(False)
    assert not _report(scan).interrupted


def test_a_scan_that_breaks_off_covered_a_part(bus: _Make) -> None:
    scan = bus({})

    def fail(address: str) -> None:
        if address == "1.1.2":
            raise RuntimeError("broken")

    scan.on_connect = fail
    scan.scan("1.1.1", "1.1.3")
    assert scan.service.error == "broken"
    assert _report(scan).silent == {"1.1.1"}
    assert not _report(scan).complete
