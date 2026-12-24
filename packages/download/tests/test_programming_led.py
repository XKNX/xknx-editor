"""The programming LED of one device is switched, and the device tells that it was.

The devices are simulated (``address_bus``), everything from the procedure to the cEMI frames is
real."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionError, XKNXException
from xknx.telegram import IndividualAddress, apci

from xknxeditor.download import (
    DEFAULT_MAX_APDU_LENGTH,
    DeviceProgrammer,
    ProgrammingModeNotSwitchable,
    programming_led,
    switch_programming_led,
)
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import ProgrammingModeError
from xknxeditor.download.session import apdu_overhead

from .address_bus import AddressBus, Device, jump_to_the_next_timer

_ADDRESS = IndividualAddress("1.1.9")
_NEIGHBOUR = IndividualAddress("1.1.10")
_KEY = bytes(range(16))
_MASKS = pytest.mark.parametrize("mask", [0x0705, 0x07B0], ids=["memory", "property"])


def _device(mask: int, *, secured: bool = False, **options: Any) -> Device:
    return Device(
        _ADDRESS,
        bytes.fromhex("0083AABBCCDD"),
        mask=mask,
        key=_KEY if secured else None,
        security_mode=secured,
        **options,
    )


def _security(secured: bool = True) -> DeviceSecurity | None:
    return DeviceSecurity(_ADDRESS, _KEY) if secured else None


@pytest.fixture(name="clock")
async def _clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    return jump_to_the_next_timer(monkeypatch)


def _switched(bus: AddressBus) -> list[object]:
    return [
        what
        for _to, what in bus.sent
        if isinstance(what, apci.MemoryWrite | apci.PropertyValueWrite)
    ]


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("secured", [False, True], ids=["plain", "secured"])
@_MASKS
async def test_the_led_goes_on_and_off_at_one_device(
    mask: int, secured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if secured:
        # With telegrams of the length a secured one takes, which the editor does not count on yet.
        monkeypatch.setattr(
            programming_led,
            "DeviceProgrammer",
            functools.partial(
                DeviceProgrammer,
                max_apdu_length=DEFAULT_MAX_APDU_LENGTH + apdu_overhead(_security()),
            ),
        )
    device = _device(mask, secured=secured)
    neighbour = Device(_NEIGHBOUR, bytes(6), mask=mask)
    bus = AddressBus(device, neighbour)
    for on in (True, False):
        await switch_programming_led(
            bus.xknx, _ADDRESS, on, security=_security(secured)
        )
        assert device.state == (str(_ADDRESS), on)
        assert not neighbour.in_programming_mode
    assert len(_switched(bus)) == 2
    assert not bus.writes()
    await bus.assert_closed()


@pytest.mark.usefixtures("clock")
async def test_the_other_bits_of_the_octet_stay() -> None:
    device = _device(0x0705)
    device.memory[0x60] = 0x2E
    bus = AddressBus(device)
    await switch_programming_led(bus.xknx, _ADDRESS, True)
    assert device.memory[0x60] == 0xAF
    await switch_programming_led(bus.xknx, _ADDRESS, False)
    assert device.memory[0x60] == 0x2E


@_MASKS
@pytest.mark.usefixtures("clock")
async def test_a_secured_device_says_why_and_gets_nothing(mask: int) -> None:
    """The secured frame is too long for the APDU counted on (point 4 of #1116)."""
    device = _device(mask, secured=True)
    bus = AddressBus(device)
    noted: list[bool] = []
    with pytest.raises(ProgrammingModeNotSwitchable, match=r"1\.1\.9"):
        await switch_programming_led(
            bus.xknx,
            _ADDRESS,
            True,
            security=_security(),
            before_write=lambda: noted.append(True),
        )
    assert not device.in_programming_mode
    assert not noted
    assert not _switched(bus)
    await bus.assert_closed()


@_MASKS
@pytest.mark.usefixtures("clock")
async def test_a_device_that_does_not_switch_is_no_success(
    mask: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _device(mask)
    bus = AddressBus(device)
    # It confirms the write and stays as it is.
    value = bus._value

    def keeps(device: Device, payload: apci.APCI, *, secured: bool) -> Any:
        answer = value(device, payload, secured=secured)
        device.release_the_button()
        if isinstance(payload, apci.PropertyValueRead):
            return apci.PropertyValueResponse(0, 54, 1, 1, b"\x00")
        return answer

    monkeypatch.setattr(bus, "_value", keeps)
    with pytest.raises(ProgrammingModeError, match="did not switch"):
        await switch_programming_led(bus.xknx, _ADDRESS, True)
    await bus.assert_closed()


@_MASKS
@pytest.mark.usefixtures("clock")
async def test_the_write_is_announced_before_it_goes_out(mask: int) -> None:
    bus = AddressBus(_device(mask))
    written: list[int] = []
    await switch_programming_led(
        bus.xknx,
        _ADDRESS,
        True,
        before_write=lambda: written.append(len(_switched(bus))),
    )
    assert written == [0]


@_MASKS
@pytest.mark.usefixtures("clock")
async def test_a_missing_device_is_told_and_nothing_was_announced(mask: int) -> None:
    device = _device(mask, acknowledges=False)
    bus = AddressBus(device)
    noted: list[bool] = []
    with pytest.raises(ManagementConnectionError):
        await switch_programming_led(
            bus.xknx, _ADDRESS, True, before_write=lambda: noted.append(True)
        )
    assert not noted
    await bus.assert_closed()


@_MASKS
@pytest.mark.usefixtures("clock")
async def test_a_lost_connection_at_every_step_is_no_success(mask: int) -> None:
    whole = AddressBus(_device(mask))
    await switch_programming_led(whole.xknx, _ADDRESS, True)
    for step in range(1, whole.frames):
        device = _device(mask)
        bus = AddressBus(device)
        noted: list[bool] = []
        bus.before = lambda number, bus=bus, step=step: (
            bus.lose_the_connection() if number == step else None
        )
        try:
            await switch_programming_led(
                bus.xknx,
                _ADDRESS,
                True,
                before_write=lambda noted=noted: noted.append(True),
            )
        except (TimeoutError, XKNXException):
            # Never on without having been announced.
            assert noted or not device.in_programming_mode
        else:
            # Only the closing of the connection was lost.
            assert device.in_programming_mode
