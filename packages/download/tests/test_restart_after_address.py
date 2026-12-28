"""A device that got its address through programming mode is restarted before its application is
loaded, as ETS does. That ends programming mode also where the load procedure has no restart,
and the download goes on once the device answers again."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest
from xknx.exceptions import ConfirmationError
from xknx.telegram import IndividualAddress, apci

from xknxeditor.download import communication_path
from xknxeditor.download.commissioning import program_individual_address
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import NoAnswerAfterRestart
from xknxeditor.prod import MasterData

from .address_bus import FACTORY, AddressBus, Device, jump_to_the_next_timer
from .wire_audit_support import capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_ADDRESS = IndividualAddress("1.1.5")
_SERIAL = bytes.fromhex("00FA12345678")
_OTHER_SERIAL = bytes.fromhex("00FA0A0B0C0D")
_KEY = bytes(range(16))


@pytest.fixture(autouse=True)
async def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    return jump_to_the_next_timer(monkeypatch)


def _services(bus: AddressBus) -> list[str]:
    """What was sent after the address, by name."""
    names = [
        what if isinstance(what, str) else type(what).__name__ for _to, what in bus.sent
    ]
    return names[names.index("IndividualAddressWrite") + 1 :]


async def test_the_device_is_restarted_and_waited_for(
    clock: Callable[[], float],
) -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True, restart_time=10)
    bus = AddressBus(device)
    assert await program_individual_address(bus.xknx, _ADDRESS, restart=True) == _SERIAL
    assert clock() >= device.off_until
    await bus.assert_closed()
    assert device.state == ("1.1.5", False)
    assert device.restarts == 1
    services = _services(bus)
    # As ETS: the mask and the serial number are read first, over the same connection.
    restart = services.index("Restart")
    assert services[restart - 3 : restart] == [
        "connect",
        "DeviceDescriptorRead",
        "PropertyValueRead",
    ]
    # Nothing but the question whether it is back follows.
    assert set(services[restart + 1 :]) == {
        "connect",
        "DeviceDescriptorRead",
        "disconnect",
    }


async def test_without_restart_the_device_stays_in_programming_mode() -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True)
    bus = AddressBus(device)
    assert await program_individual_address(bus.xknx, _ADDRESS) == _SERIAL
    assert device.state == ("1.1.5", True)
    assert device.restarts == 0


async def test_a_connection_through_the_device_itself_comes_back(
    clock: Callable[[], float],
) -> None:
    """A KNX IP interface programmed through its own tunnel takes the connection with it."""
    device = Device(FACTORY, _SERIAL, programming_mode=True, restart_time=20)
    bus = AddressBus(device)

    def tunnel(_number: int) -> None:
        bus.lost = clock() < device.off_until

    bus.before = bus.after = tunnel
    assert await program_individual_address(bus.xknx, _ADDRESS, restart=True) == _SERIAL
    assert device.state == ("1.1.5", False)
    assert clock() >= device.off_until


async def test_a_device_that_stays_away_is_reported() -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True, restart_time=10_000)
    bus = AddressBus(device)
    with pytest.raises(NoAnswerAfterRestart, match=r"1\.1\.5.*restart") as raised:
        await program_individual_address(bus.xknx, _ADDRESS, restart=True)
    assert str(raised.value.address) == "1.1.5"
    await bus.assert_closed()


async def test_by_serial_number_nothing_is_restarted() -> None:
    device = Device(FACTORY, _SERIAL)
    bus = AddressBus(device)
    await program_individual_address(
        bus.xknx, _ADDRESS, serial_number=_SERIAL, restart=True
    )
    assert device.state == ("1.1.5", False)
    assert device.restarts == 0


@pytest.mark.parametrize("security_mode", [False, True])
async def test_a_pressed_device_that_got_it_by_its_serial_number_is_restarted(
    clock: Callable[[], float], security_mode: bool
) -> None:
    """A new secured device: its number tells it from other new ones, its button was pressed."""
    device = Device(
        FACTORY,
        _SERIAL,
        programming_mode=True,
        restart_time=10,
        key=_KEY,
        security_mode=security_mode,
    )
    other = Device(FACTORY, _OTHER_SERIAL)
    bus = AddressBus(other, device)
    await program_individual_address(
        bus.xknx,
        _ADDRESS,
        serial_number=_SERIAL,
        security=DeviceSecurity(address=_ADDRESS, tool_key=_KEY),
        restart=True,
    )
    assert [type(what) for _to, what in bus.writes()] == [
        apci.IndividualAddressSerialWrite
    ]
    assert device.state == ("1.1.5", False)
    assert clock() >= device.off_until > 0
    assert other.state == ("15.15.255", False)
    assert (device.restarts, other.restarts) == (1, 0)
    await bus.assert_closed()


class _Loading(Exception):
    """The download goes on to the application."""


async def _full_download(
    bus: AddressBus, device: Device, security: DeviceSecurity | None = None
) -> None:
    """A full download up to its load procedure, which finds the device out of programming
    mode."""

    async def run(*_args: object) -> None:
        assert not device.in_programming_mode
        raise _Loading

    app, image = capture_application()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dl.LoadProcedureRunner, "run", run)
        with pytest.raises(_Loading):
            await dl.download(
                bus.xknx,
                _ADDRESS,
                app,
                image=image,
                master=cast(MasterData, SimpleNamespace(raw=capture_master())),
                security=security,
                commission=True,
            )


async def test_a_full_download_restarts_a_new_device_before_the_application() -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True, restart_time=5)
    await _full_download(AddressBus(device), device)
    assert device.restarts == 1


@pytest.mark.parametrize("secured", [False, True])
async def test_a_full_download_restarts_a_device_that_has_the_address(
    secured: bool,
) -> None:
    """Its button was pressed although it answers at its address: nothing is written to it."""
    device = Device(
        _ADDRESS,
        _SERIAL,
        programming_mode=True,
        restart_time=5,
        key=_KEY if secured else None,
        security_mode=secured,
    )
    bus = AddressBus(device)
    security = DeviceSecurity(address=_ADDRESS, tool_key=_KEY) if secured else None
    await _full_download(bus, device, security)
    assert device.restarts == 1
    assert bus.writes() == []


async def test_a_full_download_restarts_no_other_device() -> None:
    device = Device(_ADDRESS, _SERIAL)
    other = Device(FACTORY, _OTHER_SERIAL, programming_mode=True)
    await _full_download(AddressBus(device, other), device)
    assert (device.restarts, other.restarts) == (0, 0)
    assert other.state == ("15.15.255", True)


@pytest.mark.parametrize("address", [FACTORY, IndividualAddress("1.1.9")])
async def test_a_device_in_security_mode_is_restarted_with_its_key(
    address: IndividualAddress,
) -> None:
    """It gets another address by its button and ignores a restart in the clear."""
    device = Device(
        address,
        _SERIAL,
        programming_mode=True,
        restart_time=5,
        key=_KEY,
        security_mode=True,
    )
    bus = AddressBus(device)
    await _full_download(bus, device, DeviceSecurity(address=_ADDRESS, tool_key=_KEY))
    assert device.address == _ADDRESS
    assert device.restarts == 1


@pytest.mark.parametrize("address", [FACTORY, _ADDRESS])
async def test_a_restart_the_interface_does_not_confirm_is_waited_for(
    address: IndividualAddress, clock: Callable[[], float]
) -> None:
    """The interface that restarts under its own tunnel may not confirm the frame any more."""
    device = Device(address, _SERIAL, programming_mode=True, restart_time=5)
    bus = AddressBus(device)

    def unconfirmed(_number: int) -> None:
        if isinstance(bus.sent[-1][1], apci.Restart):
            raise ConfirmationError("no L_Data.con")

    bus.after = unconfirmed
    await _full_download(bus, device)
    assert device.restarts == 1
    assert clock() >= device.off_until


async def test_a_device_that_only_acknowledges_is_not_back_yet(
    clock: Callable[[], float],
) -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True, restart_time=5)
    bus = AddressBus(device)

    def starting(_number: int) -> None:
        device.answers = not device.restarts or clock() >= device.off_until + 10

    bus.before = starting
    await program_individual_address(bus.xknx, _ADDRESS, restart=True)
    assert clock() >= device.off_until + 10


class _Coupler:
    """One that passes point-to-point frames only while a path through it is open."""

    def __init__(self) -> None:
        self.open = 0

    def unicast(self, _target: object, **_kwargs: object) -> object:
        return self

    broadcast = unicast

    def local_system_broadcast(self, *_args: object, **_kwargs: object) -> bool:
        return False

    def secure_restriction(self, _request: object) -> None:
        return None

    rf_mode_switch = secure_restriction

    async def close_system_broadcast(self, _request: object) -> None:
        pass

    async def add(self, _request: object) -> None:
        self.open += 1

    async def remove(self, _request: object) -> None:
        self.open -= 1


@pytest.mark.parametrize("address", [FACTORY, _ADDRESS])
async def test_behind_a_coupler_the_path_stays_open_for_the_wait(
    address: IndividualAddress, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = Device(address, _SERIAL, programming_mode=True, restart_time=5)
    bus = AddressBus(device)
    coupler = _Coupler()
    monkeypatch.setattr(
        communication_path, "communication_paths", lambda _xknx: coupler
    )
    reached = bus._reached
    monkeypatch.setattr(
        bus,
        "_reached",
        lambda device, system=False: coupler.open > 0 and reached(device, system),
    )
    await _full_download(bus, device)
    assert device.restarts == 1
    assert coupler.open == 0
