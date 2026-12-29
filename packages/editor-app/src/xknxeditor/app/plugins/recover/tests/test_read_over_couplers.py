"""What the couplers on the way pass is asked before a device is read back (issue #2004)."""

from __future__ import annotations

from typing import Any

import pytest
from xknx.telegram.apci import APCI, MemoryRead, MemoryResponse

from packages.recover.tests._read_device import Contents
from xknxeditor.app.plugins.recover.tests._coupler_bus import (
    CouplerBus,
    LineCoupler,
    Read,
    push_button,
)
from xknxeditor.recover import recover_device_at

DEVICE, OTHER, COUPLER = "1.2.5", "1.2.6", "1.2.0"


def _read(
    patch: pytest.MonkeyPatch,
    couplers: dict[str, LineCoupler],
    *addresses: str,
    interface_max_apdu_length: int | None = 254,
) -> tuple[Read, CouplerBus]:
    devices: dict[str, Contents] = {
        address: push_button() for address in addresses or (DEVICE,)
    }
    bus = CouplerBus(
        patch,
        devices,
        couplers,
        interface_max_apdu_length=interface_max_apdu_length,
    )
    try:
        return bus.read(), bus
    finally:
        bus.close()


def _values(read: Read) -> list[Any]:
    """What was recovered of each device."""
    result: list[Any] = []
    for entry in read.entries:
        assert entry.error is None
        recovered = entry.recovered
        assert recovered is not None
        assert not recovered.unread
        assert recovered.links and recovered.parameters.values
        result.append(
            (
                recovered.group_addresses,
                recovered.links,
                recovered.group_objects,
                recovered.parameters.values,
                recovered.parameter_segments,
                recovered.property_values,
            )
        )
    return result


def _blocks(bus: CouplerBus, address: str = DEVICE) -> list[int]:
    """The size of each memory block a device was asked for."""
    requests = bus.contents[address].requests
    return [r.count for r in requests if isinstance(r, MemoryRead)]


def test_no_answer_is_lost_over_a_coupler_that_tells_what_it_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read, bus = _read(monkeypatch, {COUPLER: LineCoupler(55)})
    assert read.lost == 0
    assert read.connections(DEVICE) == 1
    assert max(_blocks(bus)) == 52
    # The same as over a coupler that passes everything.
    undisturbed, wide = _read(monkeypatch, {COUPLER: LineCoupler(254)})
    assert max(_blocks(wide)) == 63
    assert _values(read) == _values(undisturbed)


def test_a_coupler_is_asked_once_for_all_devices_behind_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read, _ = _read(monkeypatch, {COUPLER: LineCoupler(55)}, DEVICE, OTHER)
    assert read.connections(COUPLER) == 1
    assert read.lost == 0
    first, second = _values(read)
    assert first == second


def test_the_next_run_asks_again(monkeypatch: pytest.MonkeyPatch) -> None:
    bus = CouplerBus(monkeypatch, {DEVICE: push_button()}, {COUPLER: LineCoupler(55)})
    try:
        bus.read()
        # Replaced by another one meanwhile.
        bus.couplers[COUPLER] = LineCoupler(40)
        read = bus.read()
    finally:
        bus.close()
    assert read.connections(COUPLER) == 2
    assert read.lost == 0


@pytest.mark.parametrize(
    "couplers",
    [
        {},
        {COUPLER: LineCoupler(254, there=False)},
        {COUPLER: LineCoupler(254, tells=False)},
    ],
    ids=["nobody", "no answer", "does not tell"],
)
def test_a_coupler_without_an_answer_is_asked_once_and_does_not_stop_the_read(
    monkeypatch: pytest.MonkeyPatch, couplers: dict[str, LineCoupler]
) -> None:
    read, bus = _read(monkeypatch, couplers, DEVICE, OTHER)
    asked = [text for to, text in read.sent if to == COUPLER]
    # One question: its device descriptor is asked for no second time after the first device.
    first_device = [to for to, _ in read.sent].index(DEVICE)
    assert asked
    assert COUPLER not in [to for to, _ in read.sent[first_device:]]
    assert read.lost == 0
    assert max(_blocks(bus)) == max(_blocks(bus, OTHER)) == 63
    undisturbed, _ = _read(monkeypatch, {COUPLER: LineCoupler(254)}, DEVICE, OTHER)
    assert _values(read) == _values(undisturbed)


@pytest.mark.parametrize(
    "coupler",
    [LineCoupler(55, tells=False), LineCoupler(55, there=False)],
    ids=["does not tell", "no answer"],
)
def test_the_length_in_between_is_used_over_a_coupler_that_does_not_tell(
    monkeypatch: pytest.MonkeyPatch, coupler: LineCoupler
) -> None:
    read, bus = _read(monkeypatch, {COUPLER: coupler})
    assert read.lost
    # With long frames, then with 55 octets, and not a third time with the shortest.
    assert read.connections(DEVICE) == 2
    blocks = _blocks(bus)
    second = blocks[max(i for i, size in enumerate(blocks) if size > 52) + 1 :]
    assert max(second) == 52
    undisturbed, _ = _read(monkeypatch, {COUPLER: LineCoupler(254)})
    assert _values(read) == _values(undisturbed)


def test_the_shortest_frames_are_still_tried_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read, bus = _read(monkeypatch, {COUPLER: LineCoupler(15, tells=False)})
    assert read.connections(DEVICE) == 3
    assert _blocks(bus)[-1] <= 12
    undisturbed, _ = _read(monkeypatch, {COUPLER: LineCoupler(254)})
    assert _values(read) == _values(undisturbed)


def _direct(patch: pytest.MonkeyPatch, address: str, drop: Any) -> list[Any]:
    """The telegrams of a device read with nothing but the limit of the interface."""
    bus = CouplerBus(patch, {address: push_button()}, {COUPLER: LineCoupler(254)})
    bus.drop = drop
    application = bus.contents[address].contents.application
    assert application is not None
    try:
        bus.clock.run_until_complete(
            recover_device_at(
                bus.xknx, address, application, interface_max_apdu_length=254
            )
        )
    finally:
        bus.close()
    return bus.telegrams


def _never(_address: str, _payload: APCI) -> bool:
    return False


def _long_answers(_address: str, payload: APCI) -> bool:
    return isinstance(payload, MemoryResponse) and len(payload.data) > 12


@pytest.mark.parametrize("drop", [_never, _long_answers])
def test_a_device_on_the_line_of_the_interface_is_read_as_ever(
    monkeypatch: pytest.MonkeyPatch, drop: Any
) -> None:
    # Also where the interface drops long answers without telling a limit.
    local = "1.0.5"
    bus = CouplerBus(monkeypatch, {local: push_button()}, {COUPLER: LineCoupler(55)})
    bus.drop = drop
    try:
        read = bus.read()
    finally:
        bus.close()
    assert _values(read)
    assert {to for to, _ in read.sent} == {local}
    assert read.sent == _direct(monkeypatch, local, drop)


def test_no_coupler_is_asked_when_the_interface_takes_standard_frames_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read, bus = _read(
        monkeypatch, {COUPLER: LineCoupler(55)}, interface_max_apdu_length=15
    )
    assert _values(read)
    assert {to for to, _ in read.sent} == {DEVICE}
    assert max(_blocks(bus)) == 12


def test_stop_while_a_coupler_is_asked_reads_no_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = CouplerBus(monkeypatch, {DEVICE: push_button()}, {COUPLER: LineCoupler(55)})

    def stop(address: str, _payload: APCI) -> bool:
        assert address == COUPLER
        bus.service.stop()
        return False

    bus.drop = stop
    try:
        read = bus.read()
    finally:
        bus.close()
    assert {to for to, _ in read.sent} == {COUPLER}
    assert read.entries[0].recovered is None
    assert read.entries[0].error is None
