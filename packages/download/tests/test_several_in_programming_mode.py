"""Several devices in programming mode: the error names what answered, and the telegrams, their
order and their times are those from before it did (recorded then, see ``_CASES``)."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress, apci

from xknxeditor.download import commissioning, rf_commissioning, unload
from xknxeditor.download.communication_path import KnxMedium
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import (
    SeveralDevicesInProgrammingMode,
    SeveralDevicesToAddress,
)

from .address_bus import (
    FACTORY,
    AddressBus,
    Device,
    Sent,
    jump_to_the_next_timer,
)

_ADDRESS = IndividualAddress("1.1.5")
_OTHER = IndividualAddress("1.1.7")
_COUPLER = IndividualAddress("15.15.0")
_SERIALS = [bytes.fromhex(f"00FA1234567{n}") for n in range(3)]
_KEY = bytes(range(16))
_RF_DOMAIN = bytes.fromhex("00FA11223344")

_READ = ("broadcast", apci.IndividualAddressRead())
_RF_READ = ("system broadcast", apci.IndividualAddressRead())
_READ_SERIALS = (
    "broadcast",
    apci.SystemNetworkParameterRead(object_type=0, property_id=11, test_info=b"\x01"),
)

type _Operation = Callable[[XKNX], Awaitable[object]]


@dataclass
class _Case:
    operation: _Operation
    # What is sent, each with the seconds since the start.
    sent: list[tuple[float, Sent]]
    # When it ends.
    ended: float
    medium: KnxMedium = KnxMedium.TP
    # The button of the second device is pressed once the first question was answered.
    late: bool = False


async def _unload(xknx: XKNX) -> None:
    guard = unload.ProgrammingModeGuard(_ADDRESS, None)
    await unload.write_unloaded_address(
        xknx, FACTORY, None, current=_ADDRESS, guard=guard
    )


def _program(**options: Any) -> _Operation:
    return functools.partial(
        commissioning.program_individual_address,
        individual_address=_ADDRESS,
        **options,
    )


def _wait(xknx: XKNX) -> Awaitable[object]:
    return commissioning.wait_for_programming_mode(xknx, lambda: None)


def _wait_for_rf(xknx: XKNX) -> Awaitable[object]:
    return rf_commissioning.wait_for_rf_programming_mode(xknx, lambda: None)


_CASES: dict[str, _Case] = {
    "assignment": _Case(_program(), [(0, _READ)], 0),
    "assignment by serial number": _Case(
        _program(serial_number=_SERIALS[0]), [(0, _READ)], 1
    ),
    "unload": _Case(_unload, [(0.25, _READ)], 0.25),
    "wait": _Case(_wait, [(0, _READ)], 1),
    "a second new device, late": _Case(
        _program(serial_number=_SERIALS[0], security=DeviceSecurity(_ADDRESS, _KEY)),
        [(0, _READ), (1, _READ_SERIALS)],
        2,
        late=True,
    ),
    "KNX RF, wait": _Case(_wait_for_rf, [(0, _RF_READ)], 1, medium=KnxMedium.RF),
    "KNX RF, assignment": _Case(
        _program(domain_address=_RF_DOMAIN), [(0, _RF_READ)], 1, medium=KnxMedium.RF
    ),
    "KNX RF, assignment by serial number": _Case(
        _program(domain_address=_RF_DOMAIN, serial_number=_SERIALS[0]),
        [(0, _RF_READ)],
        1,
        medium=KnxMedium.RF,
    ),
}


async def _run(
    monkeypatch: pytest.MonkeyPatch, case: _Case, *addresses: IndividualAddress
) -> SeveralDevicesInProgrammingMode:
    """The error of the operation with a device in programming mode at each of ``addresses``;
    what was sent is as recorded, and nothing was written."""
    devices = [
        Device(address, serial, programming_mode=True, domain=_RF_DOMAIN)
        for address, serial in zip(addresses, _SERIALS, strict=False)
    ]
    bus = AddressBus(*devices, medium=case.medium, domain=_RF_DOMAIN)
    now = jump_to_the_next_timer(monkeypatch)
    start = now()
    times: list[float] = []
    bus.before = lambda _number: times.append(now() - start)
    if case.late:
        devices[1].release_the_button()
        bus.after = lambda _number: devices[1].press_the_button()
    with pytest.raises(SeveralDevicesInProgrammingMode, match="More than one") as error:
        await case.operation(bus.xknx)
    ended = now() - start
    await bus.assert_closed()
    assert [sent for _, sent in case.sent] == bus.sent
    assert times == pytest.approx([time for time, _ in case.sent], abs=0.01)
    assert ended == pytest.approx(case.ended, abs=0.01)
    assert bus.writes() == []
    assert [d.state for d in devices] == [(str(a), True) for a in addresses]
    return error.value


@pytest.mark.parametrize("case", _CASES.values(), ids=_CASES)
@pytest.mark.parametrize("second", [FACTORY, _COUPLER])
async def test_the_telegrams_are_those_from_before(
    monkeypatch: pytest.MonkeyPatch, case: _Case, second: IndividualAddress
) -> None:
    await _run(monkeypatch, case, FACTORY, second)


@pytest.mark.parametrize("case", _CASES.values(), ids=_CASES)
async def test_the_error_names_the_devices_that_answered(
    monkeypatch: pytest.MonkeyPatch, case: _Case
) -> None:
    error = await _run(monkeypatch, case, FACTORY, FACTORY)
    assert error.addresses == (FACTORY, FACTORY)
    assert str(error) == (
        "More than one device is in programming mode: several new devices (15.15.255)."
    )


@pytest.mark.parametrize(
    ("answers", "devices"),
    [
        ([_OTHER, _ADDRESS], "1.1.5, 1.1.7"),
        ([FACTORY, _OTHER], "1.1.7, a new device (15.15.255)"),
        ([FACTORY, _OTHER, FACTORY], "1.1.7, several new devices (15.15.255)"),
        ([_COUPLER, FACTORY], "a new device (15.15.0), a new device (15.15.255)"),
        ([_OTHER, _OTHER], "several devices with the address 1.1.7"),
    ],
)
async def test_every_device_seen_while_waiting_is_named(
    monkeypatch: pytest.MonkeyPatch, answers: list[IndividualAddress], devices: str
) -> None:
    error = await _run(monkeypatch, _CASES["wait"], *answers)
    assert error.addresses == tuple(sorted(answers, key=lambda a: a.raw))
    assert str(error) == f"More than one device is in programming mode: {devices}."


async def test_an_address_procedure_ends_as_a_failed_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Callers know it so from xknx. It ends at the second answer: the third is not waited for."""
    for name in "assignment", "unload":
        error = await _run(monkeypatch, _CASES[name], _OTHER, _ADDRESS, FACTORY)
        assert isinstance(error, SeveralDevicesToAddress)
        assert error.addresses == (_ADDRESS, _OTHER)
