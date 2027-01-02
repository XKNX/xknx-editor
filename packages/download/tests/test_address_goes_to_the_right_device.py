"""An individual address goes to no other device than the one it is meant for, whatever answers
on the bus: every way to give one, with what is sent, and the state each device is left in.

The devices are simulated (``address_bus``), everything from the procedure to the cEMI frames
is what runs with a real interface."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.exceptions import ManagementConnectionError, XKNXException
from xknx.telegram import IndividualAddress, apci

from xknxeditor.download import merge
from xknxeditor.download.commissioning import (
    download_individual_address,
    program_individual_address,
)
from xknxeditor.download.communication_path import KnxMedium
from xknxeditor.download.data_secure import (
    BackboneKeyNotWritten,
    DeviceSecurity,
    SecureProgrammingError,
)
from xknxeditor.download.errors import (
    AddressInUseError,
    AddressNotAnswering,
    AddressTaken,
    DownloadError,
    NoAnswerAfterAddressWrite,
    OtherManufacturer,
    ProgrammingModeError,
    ProgrammingModeLeftOn,
    ProgrammingModeNotSwitchable,
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberNotCompared,
    SerialNumberNotFoundError,
    SerialNumberTakenOver,
    SeveralDevicesInProgrammingMode,
)
from xknxeditor.download.mask_check import DeviceMaskCheck, IncompatibleMaskVersion
from xknxeditor.prod import Application, MasterData

from .address_bus import (
    FACTORY,
    AddressBus,
    Device,
    Sent,
    jump_to_the_next_timer,
)
from .wire_audit_support import capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_ADDRESS = IndividualAddress("1.1.5")
_CURRENT = IndividualAddress("1.1.9")
_SERIAL = bytes.fromhex("00FA12345678")
_OTHER_SERIAL = bytes.fromhex("00FA0A0B0C0D")
_KEY = bytes(range(16))
_OTHER_KEY = bytes(range(16, 32))
_RF_DOMAIN = bytes.fromhex("00FA99999999")
_FACTORY_RF_DOMAIN = bytes(6)
_MULTICAST = bytes((239, 0, 23, 12))
_FACTORY_MULTICAST = bytes((224, 0, 23, 12))
_BACKBONE = _MULTICAST + b"\x01" + bytes(range(32, 48))

Assign = Callable[..., Awaitable[bytes | None]]
_ASSIGN = pytest.mark.parametrize(
    "assign", [download_individual_address, program_individual_address]
)


@pytest.fixture(autouse=True)
async def _clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:  # pyright: ignore[reportUnusedFunction]
    return jump_to_the_next_timer(monkeypatch)


# What is sent

_READ_BUTTON = apci.IndividualAddressRead()
_READ_MASK = apci.DeviceDescriptorRead(descriptor=0)
_READ_MANUFACTURER = apci.PropertyValueRead(
    object_index=0, property_id=12, count=1, start_index=1
)
_READ_SERIAL = apci.PropertyValueRead(
    object_index=0, property_id=11, count=1, start_index=1
)
_WRITE = apci.IndividualAddressWrite(address=_ADDRESS)
_FIND = apci.IndividualAddressSerialRead(serial=_SERIAL)
_WRITE_BY_SERIAL = apci.IndividualAddressSerialWrite(serial=_SERIAL, address=_ADDRESS)


def _switch(on: bool) -> apci.PropertyValueWrite:
    return apci.PropertyValueWrite(
        object_index=0, property_id=54, count=1, start_index=1, data=bytes([on])
    )


def _domain_by_serial(domain: bytes) -> apci.DomainAddressSerialNumberWrite:
    if len(domain) != 21:
        return apci.DomainAddressSerialNumberWrite(
            serial=_SERIAL, domain_address=domain
        )
    return apci.DomainAddressSerialNumberWrite(
        serial=_SERIAL,
        domain_address=domain[:4],
        routing_security_version=1,
        backbone_key=domain[5:],
    )


def _to(address: IndividualAddress, *what: object, secured: bool = False) -> list[Sent]:
    """A connection to ``address`` for ``what``."""
    to = str(address)
    return [
        (to, "connect"),
        *((f"{to} secured" if secured else to, sent) for sent in what),
        (to, "disconnect"),
    ]


_IN_USE = _to(_ADDRESS, _READ_MASK)
_NOBODY_THERE = _to(_ADDRESS, *[_READ_MASK] * 4)


@dataclass(frozen=True)
class _Way:
    """One way to give a device its address: the installation, the device and the options, with
    what the address download sends and what the assignment before a full download does
    (``None``: it has no such way)."""

    device: Callable[[], Device]
    download: list[Sent]
    program: list[Sent] | None = None
    options: dict[str, Any] = field(default_factory=dict[str, Any])
    medium: KnxMedium = KnxMedium.TP
    domain: bytes | None = None
    # Whether the device is in programming mode after an assignment before a full download.
    left_in_programming_mode: bool = False

    def bus(self, *others: Device) -> tuple[AddressBus, Device]:
        device = self.device()
        bus = AddressBus(device, *others, medium=self.medium, domain=self.domain)
        return bus, device

    def sent_by(self, assign: Assign) -> list[Sent]:
        if assign is download_individual_address:
            return self.download
        assert self.program is not None
        return self.program


def _security(address: IndividualAddress, *keys: bytes) -> DeviceSecurity:
    return DeviceSecurity(address, keys[0], keys[1:])


_RF: dict[str, Any] = {"medium": KnxMedium.RF, "domain": _RF_DOMAIN}
_IP: dict[str, Any] = {"medium": KnxMedium.IP, "domain": _MULTICAST}
_IP_SECURE: dict[str, Any] = {"medium": KnxMedium.IP, "domain": _BACKBONE}

_WAYS: dict[str, _Way] = {
    "button": _Way(
        lambda: Device(FACTORY, _SERIAL, programming_mode=True),
        download=[
            *_NOBODY_THERE,
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE),
            *_to(_ADDRESS, _READ_MASK, _READ_SERIAL, apci.Restart()),
        ],
        program=[
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE),
            *_to(_ADDRESS, _READ_MASK),
            *_to(_ADDRESS, _READ_SERIAL),
        ],
        left_in_programming_mode=True,
    ),
    "serial number": _Way(
        lambda: Device(FACTORY, _SERIAL),
        download=[
            ("broadcast", _READ_BUTTON),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        program=[
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        options={"serial_number": _SERIAL},
    ),
    "overwrite": _Way(
        lambda: Device(_CURRENT, _SERIAL),
        download=[
            *_NOBODY_THERE,
            *_to(_CURRENT, _READ_MASK, _switch(True)),
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE),
            *_to(_ADDRESS, _READ_MASK, _READ_SERIAL, apci.Restart()),
        ],
        options={"current_address": _CURRENT},
    ),
    "overwrite, programming mode in memory": _Way(
        lambda: Device(_CURRENT, _SERIAL, mask=0x0705),
        download=[
            *_NOBODY_THERE,
            *_to(
                _CURRENT,
                _READ_MASK,
                apci.MemoryRead(address=0x60, count=1),
                apci.MemoryWrite(address=0x60, data=b"\x81"),
            ),
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE),
            *_to(_ADDRESS, _READ_MASK, _READ_SERIAL, apci.Restart()),
        ],
        options={"current_address": _CURRENT},
    ),
    "secured overwrite": _Way(
        lambda: Device(_CURRENT, _SERIAL, key=_KEY, security_mode=True),
        download=[
            *_NOBODY_THERE,
            *_to(_CURRENT, "sync", _READ_MASK, _switch(True), secured=True),
            ("broadcast", _READ_BUTTON),
            ("broadcast", _WRITE),
            *_to(
                _ADDRESS,
                "sync",
                _READ_MASK,
                _READ_SERIAL,
                apci.Restart(),
                secured=True,
            ),
        ],
        options={
            "current_address": _CURRENT,
            "current_security": _security(_CURRENT, _KEY),
            "security": _security(_ADDRESS, _KEY),
        },
    ),
    "RF, button": _Way(
        lambda: Device(
            FACTORY, _SERIAL, programming_mode=True, domain=_FACTORY_RF_DOMAIN
        ),
        download=[
            *_NOBODY_THERE,
            ("system broadcast", _READ_BUTTON),
            ("system broadcast", apci.DomainAddressWrite(domain_address=_RF_DOMAIN)),
            ("system broadcast", _WRITE),
            ("1.1.5", _READ_MASK),
            ("1.1.5", _READ_SERIAL),
            ("1.1.5", apci.Restart()),
        ],
        program=[
            ("system broadcast", _READ_BUTTON),
            ("system broadcast", apci.DomainAddressWrite(domain_address=_RF_DOMAIN)),
            ("system broadcast", _WRITE),
            ("1.1.5", _READ_MASK),
            ("1.1.5", _READ_SERIAL),
        ],
        options={"domain_address": _RF_DOMAIN},
        left_in_programming_mode=True,
        **_RF,
    ),
    "RF, serial number": _Way(
        lambda: Device(FACTORY, _SERIAL, domain=_FACTORY_RF_DOMAIN),
        download=[
            ("system broadcast", _READ_BUTTON),
            ("system broadcast", _domain_by_serial(_RF_DOMAIN)),
            ("broadcast", _FIND),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        program=[
            ("system broadcast", _READ_BUTTON),
            ("system broadcast", _domain_by_serial(_RF_DOMAIN)),
            ("broadcast", _FIND),
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        options={"domain_address": _RF_DOMAIN, "serial_number": _SERIAL},
        **_RF,
    ),
    "RF, secured": _Way(
        lambda: Device(
            FACTORY,
            _SERIAL,
            domain=_FACTORY_RF_DOMAIN,
            key=_KEY,
            security_mode=True,
            ignores_plain_addresses=True,
        ),
        download=[
            ("system broadcast", _READ_BUTTON),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_RF_DOMAIN)),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("system broadcast secured", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        program=[
            ("system broadcast", _READ_BUTTON),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_RF_DOMAIN)),
            ("broadcast", _FIND),
            ("system broadcast secured", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        options={
            "domain_address": _RF_DOMAIN,
            "serial_number": _SERIAL,
            "security": _security(_ADDRESS, _KEY),
        },
        **_RF,
    ),
    "RF, overwrite": _Way(
        lambda: Device(_CURRENT, _SERIAL, domain=_RF_DOMAIN),
        download=[
            *_NOBODY_THERE,
            *_to(_CURRENT, _READ_MASK, _switch(True)),
            ("system broadcast", _READ_BUTTON),
            ("system broadcast", apci.DomainAddressWrite(domain_address=_RF_DOMAIN)),
            ("system broadcast", _WRITE),
            ("1.1.5", _READ_MASK),
            ("1.1.5", _READ_SERIAL),
            ("1.1.5", apci.Restart()),
        ],
        options={"domain_address": _RF_DOMAIN, "current_address": _CURRENT},
        **_RF,
    ),
    "RF, secured overwrite": _Way(
        lambda: Device(
            _CURRENT,
            _SERIAL,
            domain=_RF_DOMAIN,
            key=_KEY,
            security_mode=True,
            ignores_plain_addresses=True,
        ),
        download=[
            *_to(_CURRENT, "sync", _READ_SERIAL, secured=True),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_RF_DOMAIN)),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("system broadcast secured", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
            *_to(
                _ADDRESS,
                "sync",
                _READ_MASK,
                _READ_SERIAL,
                apci.Restart(),
                secured=True,
            ),
        ],
        options={
            "domain_address": _RF_DOMAIN,
            "current_address": _CURRENT,
            "current_security": _security(_CURRENT, _KEY),
            "security": _security(_ADDRESS, _KEY),
        },
        **_RF,
    ),
    "IP, serial number": _Way(
        lambda: Device(FACTORY, _SERIAL, mask=0x57B0, domain=_FACTORY_MULTICAST),
        download=[
            ("broadcast", _READ_BUTTON),
            ("system broadcast", _domain_by_serial(_MULTICAST)),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        program=[
            ("broadcast", _READ_BUTTON),
            ("system broadcast", _domain_by_serial(_MULTICAST)),
            ("broadcast", _FIND),
            ("broadcast", _WRITE_BY_SERIAL),
            ("broadcast", _FIND),
        ],
        options={
            "domain_address": _MULTICAST,
            "serial_number": _SERIAL,
            "ip_system_broadcast": True,
        },
        **_IP,
    ),
    "IP, secured": _Way(
        lambda: Device(
            FACTORY,
            _SERIAL,
            mask=0x57B0,
            domain=_FACTORY_MULTICAST,
            key=_KEY,
            ignores_plain_addresses=True,
        ),
        download=[
            ("broadcast", _READ_BUTTON),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_BACKBONE)),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("system broadcast secured", _WRITE_BY_SERIAL),
        ],
        program=[
            ("broadcast", _READ_BUTTON),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_BACKBONE)),
            ("broadcast", _FIND),
            ("system broadcast secured", _WRITE_BY_SERIAL),
        ],
        options={
            "domain_address": _BACKBONE,
            "serial_number": _SERIAL,
            "ip_system_broadcast": True,
            "security": _security(_ADDRESS, _KEY),
        },
        **_IP_SECURE,
    ),
    "IP, secured overwrite": _Way(
        lambda: Device(
            _CURRENT,
            _SERIAL,
            mask=0x57B0,
            domain=_BACKBONE,
            key=_KEY,
            security_mode=True,
            ignores_plain_addresses=True,
        ),
        download=[
            *_to(_CURRENT, "sync", _READ_SERIAL, secured=True),
            ("system broadcast secured", "sync"),
            ("system broadcast secured", _domain_by_serial(_BACKBONE)),
            ("broadcast", _FIND),
            *_NOBODY_THERE,
            ("system broadcast secured", _WRITE_BY_SERIAL),
            *_to(
                _ADDRESS,
                "sync",
                _READ_MASK,
                _READ_SERIAL,
                apci.Restart(),
                secured=True,
            ),
        ],
        options={
            "domain_address": _BACKBONE,
            "ip_system_broadcast": True,
            "current_address": _CURRENT,
            "current_security": _security(_CURRENT, _KEY),
            "security": _security(_ADDRESS, _KEY),
        },
        **_IP_SECURE,
    ),
}

_EVERY_WAY = pytest.mark.parametrize(
    ("way", "assign"),
    [
        pytest.param(way, assign, id=f"{name}-{assign.__name__}")
        for name, way in _WAYS.items()
        for assign in (download_individual_address, program_individual_address)
        if assign is download_individual_address or way.program is not None
    ],
)


def _bystanders(domain: bytes | None) -> list[Device]:
    """Devices the address is not meant for: a used one, and a new one next to the device."""
    return [
        Device(
            IndividualAddress("1.1.7"), bytes.fromhex("00FA00000007"), domain=domain
        ),
        Device(FACTORY, bytes.fromhex("00FA00000008"), domain=domain),
    ]


def _states(devices: list[Device]) -> list[tuple[str, bool, bytes | None, int]]:
    return [(*device.state, device.domain, device.restarts) for device in devices]


@_EVERY_WAY
async def test_what_is_sent_and_who_gets_the_address(way: _Way, assign: Assign) -> None:
    others = _bystanders(way.domain)
    before = _states(others)
    bus, device = way.bus(*others)
    found = await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert bus.sent == way.sent_by(assign)
    assert device.address == _ADDRESS
    assert device.domain == way.domain
    assert device.in_programming_mode is (
        assign is program_individual_address and way.left_in_programming_mode
    )
    assert _states(others) == before
    # The download records it, the assignment only when it came from the device.
    by_serial = "serial_number" in way.options
    assert found == (
        None if assign is program_individual_address and by_serial else _SERIAL
    )


# These switch the device to programming mode, and off again when they end early.
_SWITCHING_OFF = [
    "overwrite",
    "overwrite, programming mode in memory",
    "secured overwrite",
]
_OVERWRITE = pytest.mark.parametrize(
    "way", [pytest.param(_WAYS[name], id=name) for name in _SWITCHING_OFF]
)


@pytest.mark.parametrize("failure", ["cancel", "lost connection", "lost frame"])
@_EVERY_WAY
async def test_ended_at_every_step(way: _Way, assign: Assign, failure: str) -> None:
    """Canceled, or the connection lost, at each frame, for good or for this frame only:
    nothing else is written than what was going to be, and the device has its new address only
    once that was sent."""
    bus, _ = way.bus(*_bystanders(way.domain))
    await assign(bus.xknx, _ADDRESS, **way.options)
    frames, writes = bus.frames, bus.writes()
    assert frames >= len(way.sent_by(assign))
    for step in range(1, frames + 1):
        others = _bystanders(way.domain)
        before = _states(others)
        bus, device = way.bus(*others)
        old = _states([device])
        pressed = device.in_programming_mode
        task = asyncio.ensure_future(assign(bus.xknx, _ADDRESS, **way.options))
        if failure == "cancel":

            def cancel(number: int, step: int = step, task: Any = task) -> None:
                if number == step:
                    task.cancel()

            bus.after = cancel
        else:

            def lose(number: int, step: int = step, bus: AddressBus = bus) -> None:
                if number == step:
                    bus.lose_the_connection()
                elif failure == "lost frame":
                    bus.lost = False

            bus.before = lose
        (result,) = await asyncio.gather(task, return_exceptions=True)
        await bus.assert_closed()
        where = f"{failure} at frame {step} of {frames}: {bus.sent[-1:]}"
        if isinstance(result, BaseException):
            assert isinstance(
                result,
                asyncio.CancelledError
                if failure == "cancel"
                else XKNXException | DownloadError,
            ), where
        else:
            # Only what comes after the address was given and verified was lost.
            assert device.address == _ADDRESS, where
        written = bus.writes()
        assert written == writes[: len(written)], where
        assert _states(others) == before, where
        sent = [what for _to, what in bus.sent]
        got_address = _WRITE in sent or _WRITE_BY_SERIAL in sent
        assert device.address == (
            _ADDRESS if got_address else IndividualAddress(old[0][0])
        ), where
        got_domain = any(
            isinstance(
                what, apci.DomainAddressWrite | apci.DomainAddressSerialNumberWrite
            )
            for what in sent
        )
        assert device.domain == (way.domain if got_domain else old[0][2]), where
        # The programming mode it was switched to stays on until it is restarted, or switched
        # off again.
        switched = _switch(True) in sent or any(
            isinstance(what, apci.MemoryWrite) for what in sent
        )
        on = (pressed or switched) and not device.restarts
        if way not in [_WAYS[name] for name in _SWITCHING_OFF]:
            assert device.in_programming_mode is on, where
        elif failure != "lost connection":
            assert not device.in_programming_mode, where
        else:
            assert device.in_programming_mode is on, where
            if on:
                assert isinstance(result, ProgrammingModeLeftOn), where


# With the programming button

_BUTTON = pytest.mark.parametrize("way", [_WAYS["button"], _WAYS["RF, button"]])


@_ASSIGN
@_BUTTON
async def test_no_device_in_programming_mode(way: _Way, assign: Assign) -> None:
    bus, device = way.bus()
    device.release_the_button()
    with pytest.raises((ProgrammingModeError, ManagementConnectionError)):
        await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == ("15.15.255", False)


@_BUTTON
async def test_the_download_waits_for_the_button(way: _Way) -> None:
    bus, device = way.bus()
    device.release_the_button()
    asked: list[bool] = []

    def waiting() -> None:
        asked.append(True)
        asyncio.get_running_loop().call_later(30, device.press_the_button)

    # Ends also when the button is not noticed.
    async with asyncio.timeout(300):
        await download_individual_address(
            bus.xknx, _ADDRESS, waiting=waiting, **way.options
        )
    assert asked == [True]
    assert device.state == ("1.1.5", False)


@_BUTTON
async def test_the_wait_for_the_button_is_canceled(way: _Way) -> None:
    bus, device = way.bus()
    device.release_the_button()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(60):
            await download_individual_address(
                bus.xknx, _ADDRESS, waiting=lambda: None, **way.options
            )
    device.press_the_button()
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == ("15.15.255", True)


@pytest.mark.parametrize("second", [FACTORY, IndividualAddress("1.1.7"), _ADDRESS])
@_ASSIGN
@pytest.mark.parametrize(
    "way",
    [
        _WAYS["button"],
        _WAYS["RF, button"],
        # Also when the serial number would tell which of them is meant.
        replace(_WAYS["button"], options=_WAYS["serial number"].options),
        replace(_WAYS["RF, button"], options=_WAYS["RF, serial number"].options),
    ],
)
async def test_several_devices_in_programming_mode(
    way: _Way, assign: Assign, second: IndividualAddress
) -> None:
    other = Device(second, _OTHER_SERIAL, programming_mode=True, domain=way.domain)
    bus, device = way.bus(other)
    with pytest.raises(
        (ProgrammingModeError, ManagementConnectionError), match="More than one"
    ):
        await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == ("15.15.255", True)
    assert other.state == (str(second), True)


@_ASSIGN
@_BUTTON
async def test_a_device_that_leaves_programming_mode_before_the_address_is_written(
    way: _Way, assign: Assign
) -> None:
    bus, device = way.bus(*(others := _bystanders(way.domain)))
    before = _states(others)

    def leave(_number: int) -> None:
        if bus.sent[-1][1] == _READ_BUTTON:
            device.release_the_button()

    bus.after = leave
    with pytest.raises(ManagementConnectionError, match=r"No device answered|no ACK"):
        await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert device.state == ("15.15.255", False)
    assert _states(others) == before


async def test_another_device_in_programming_mode_during_an_overwrite() -> None:
    way = _WAYS["RF, overwrite"]
    other = Device(FACTORY, _OTHER_SERIAL, programming_mode=True, domain=_RF_DOMAIN)
    bus, device = way.bus(other)
    with pytest.raises(SeveralDevicesInProgrammingMode, match="More than one"):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert bus.writes() == []
    assert other.state == ("15.15.255", True)
    # Not left waiting for an address.
    assert device.state == ("1.1.9", False)


_ACCESS_KEY = 0x11223344
_OVERWRITE_IN_THE_CLEAR = pytest.mark.parametrize(
    "name", ["overwrite", "overwrite, programming mode in memory", "RF, overwrite"]
)


@pytest.fixture
def _access_protection(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """The mask version has access protection."""
    monkeypatch.setattr(merge, "mask_authorize_levels", lambda *_args: 4)


@_OVERWRITE_IN_THE_CLEAR
@pytest.mark.parametrize("held", [None, _ACCESS_KEY])
@pytest.mark.usefixtures("_access_protection")
async def test_an_overwrite_shows_the_access_key_of_the_project(
    name: str, held: int | None
) -> None:
    """Also to a device that has none."""
    bus, device = _WAYS[name].bus()
    device.access_key = held
    await download_individual_address(
        bus.xknx, _ADDRESS, access_key=_ACCESS_KEY, **_WAYS[name].options
    )
    await bus.assert_closed()
    assert device.state == ("1.1.5", False)


@_OVERWRITE_IN_THE_CLEAR
@pytest.mark.usefixtures("_access_protection")
async def test_an_overwrite_that_fails_switches_off_with_the_access_key(
    name: str,
) -> None:
    way = _WAYS[name]
    other = Device(
        FACTORY, _OTHER_SERIAL, mask=0x07B0, programming_mode=True, domain=way.domain
    )
    bus, device = way.bus(other)
    device.access_key = _ACCESS_KEY
    with pytest.raises(ProgrammingModeError, match="More than one") as error:
        await download_individual_address(
            bus.xknx, _ADDRESS, access_key=_ACCESS_KEY, **way.options
        )
    await bus.assert_closed()
    assert not isinstance(error.value, ProgrammingModeLeftOn)
    assert device.state == ("1.1.9", False)


@_OVERWRITE_IN_THE_CLEAR
@pytest.mark.usefixtures("_access_protection")
async def test_an_overwrite_without_the_access_key_of_the_device(name: str) -> None:
    bus, device = _WAYS[name].bus()
    device.access_key = _ACCESS_KEY
    with pytest.raises(DownloadError):
        await download_individual_address(
            bus.xknx, _ADDRESS, access_key=0x55667788, **_WAYS[name].options
        )
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == ("1.1.9", False)


def _switch_off(way: _Way, at: IndividualAddress = _CURRENT) -> list[Sent]:
    """What switches the device of ``way`` at ``at`` off again."""
    if way is _WAYS["overwrite, programming mode in memory"]:
        return _to(
            at,
            _READ_MASK,
            apci.MemoryRead(address=0x60, count=1),
            apci.MemoryWrite(address=0x60, data=b"\x00"),
        )
    if "security" in way.options:
        return _to(at, "sync", _READ_MASK, _switch(False), secured=True)
    return _to(at, _READ_MASK, _switch(False))


def _sent_up_to(way: _Way, last: object) -> list[Sent]:
    """What the download ``way`` sends up to ``last``."""
    whats = [what for _to, what in way.download]
    return way.download[: whats.index(last) + 1]


@_OVERWRITE
async def test_the_same_with_a_tp_device(way: _Way) -> None:
    other = Device(FACTORY, _OTHER_SERIAL, programming_mode=True)
    bus, device = way.bus(other)
    with pytest.raises(ProgrammingModeError, match="More than one") as error:
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert not isinstance(error.value, ProgrammingModeLeftOn)
    assert bus.sent == [*_sent_up_to(way, _READ_BUTTON), *_switch_off(way)]
    assert other.state == ("15.15.255", True)
    assert device.state == ("1.1.9", False)


@_OVERWRITE
@pytest.mark.parametrize("instead", [True, False])
async def test_the_device_that_was_switched_does_not_answer_in_programming_mode(
    way: _Way, instead: bool
) -> None:
    """Another one does, or none."""
    other = Device(FACTORY, _OTHER_SERIAL, programming_mode=instead)
    bus, device = way.bus(other)

    def miss(_number: int) -> None:
        # It does not get the frame after a T_Disconnect: the question who is in programming mode.
        device.domain = b"\x00" if bus.sent[-1][1] == "disconnect" else None

    bus.after = miss
    match = "instead of 1.1.9" if instead else "No device is in programming mode"
    with pytest.raises(ProgrammingModeError, match=match):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert bus.sent == [*_sent_up_to(way, _READ_BUTTON), *_switch_off(way)]
    assert not device.in_programming_mode
    assert other.state == ("15.15.255", instead)


@_OVERWRITE
async def test_a_device_that_does_not_take_its_new_address_is_switched_off(
    way: _Way,
) -> None:
    bus, device = way.bus()
    device.takes_addresses = False
    with pytest.raises(
        NoAnswerAfterAddressWrite, match="after the address write"
    ) as raised:
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    assert str(raised.value.address) == "1.1.5"
    await bus.assert_closed()
    # It is asked for, as it may have either address.
    assert bus.sent[-len(_switch_off(way)) - 1 :] == [
        ("broadcast", _READ_BUTTON),
        *_switch_off(way),
    ]
    assert device.state == ("1.1.9", False)


@_OVERWRITE
async def test_a_device_canceled_after_the_address_write_is_switched_off(
    way: _Way,
) -> None:
    bus, device = way.bus()
    task = asyncio.ensure_future(
        download_individual_address(bus.xknx, _ADDRESS, **way.options)
    )

    def cancel(_number: int) -> None:
        if bus.sent[-1][1] == _WRITE:
            task.cancel()

    bus.after = cancel
    with pytest.raises(asyncio.CancelledError):
        await task
    await bus.assert_closed()
    assert bus.sent == [
        *_sent_up_to(way, _WRITE),
        ("broadcast", _READ_BUTTON),
        *_switch_off(way, _ADDRESS),
    ]
    assert device.state == ("1.1.5", False)


@pytest.mark.parametrize("canceled", [True, False])
@_OVERWRITE
async def test_a_device_that_cannot_be_switched_off(way: _Way, canceled: bool) -> None:
    """The message says so, with what went wrong before."""
    other = Device(FACTORY, _OTHER_SERIAL, programming_mode=True)
    bus, device = way.bus(other)
    task = asyncio.ensure_future(
        download_individual_address(bus.xknx, _ADDRESS, **way.options)
    )

    def fail(_number: int) -> None:
        if bus.sent[-1][1] == _READ_BUTTON:
            device.acknowledges = False
            if canceled:
                task.cancel()

    bus.after = fail
    reason = "was canceled" if canceled else "More than one"
    with pytest.raises(ProgrammingModeLeftOn, match=rf"{reason}.* 1\.1\.9 ") as error:
        await task
    await bus.assert_closed()
    cause = asyncio.CancelledError if canceled else ProgrammingModeError
    assert isinstance(error.value.__cause__, cause)
    assert bus.writes() == []
    assert device.state == ("1.1.9", True)


@pytest.mark.parametrize("failed_before", [True, False])
@_OVERWRITE
async def test_a_cancel_ends_the_switching_off(way: _Way, failed_before: bool) -> None:
    """Also after an error it is said that the device was left in programming mode, and why."""
    others = [Device(FACTORY, _OTHER_SERIAL, programming_mode=True)]
    bus, device = way.bus(*(others if failed_before else []))
    task = asyncio.ensure_future(
        download_individual_address(bus.xknx, _ADDRESS, **way.options)
    )

    def cancel(_number: int) -> None:
        if bus.sent[-1][1] == _READ_BUTTON:
            device.acknowledges = False
            if not failed_before:
                task.cancel()
        elif not device.acknowledges and bus.sent[-1][1] != "disconnect":
            task.cancel()

    bus.after = cancel
    reason = "More than one" if failed_before else "was canceled"
    with pytest.raises(ProgrammingModeLeftOn, match=rf"{reason}.* 1\.1\.9 "):
        await task
    await bus.assert_closed()
    # The first frame to switch it off was the last one, apart from the end of the connection.
    assert bus.sent[: len(_sent_up_to(way, _READ_BUTTON)) + 1] == [
        *_sent_up_to(way, _READ_BUTTON),
        ("1.1.9", "connect"),
    ]
    assert len(bus.sent) <= len(_sent_up_to(way, _READ_BUTTON)) + 3
    assert device.state == ("1.1.9", True)


@_OVERWRITE
@pytest.mark.parametrize("missed", [1, 2])
async def test_a_device_that_misses_the_question_after_the_address_write(
    way: _Way, missed: int
) -> None:
    """Without a restart no answer does not say that it is off: it is asked twice."""
    bus, device = way.bus()
    task = asyncio.ensure_future(
        download_individual_address(bus.xknx, _ADDRESS, **way.options)
    )
    asked = 0

    def cancel(_number: int) -> None:
        nonlocal asked
        if bus.sent[-1][1] == _WRITE:
            task.cancel()
            device.domain = b"\x00"
        elif bus.writes() and bus.sent[-1][1] == _READ_BUTTON:
            asked += 1
            if asked == missed:
                device.domain = None

    bus.after = cancel
    if missed == 1:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        # It may have either address.
        with pytest.raises(ProgrammingModeLeftOn, match=r"1\.1\.9 or 1\.1\.5"):
            await task
    await bus.assert_closed()
    assert asked == 2
    assert device.state == ("1.1.5", missed == 2)


@_OVERWRITE
async def test_a_device_silent_after_the_address_write(way: _Way) -> None:
    bus, device = way.bus()

    def fail(_number: int) -> None:
        if bus.writes():
            device.domain = b"\x00"

    bus.after = fail
    with pytest.raises(
        ProgrammingModeLeftOn, match=r"No device answered.*1\.1\.9 or 1\.1\.5"
    ):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert device.state == ("1.1.5", True)


@_OVERWRITE
async def test_a_restart_that_was_not_sent_is_no_restart(way: _Way) -> None:
    bus, device = way.bus()
    lost = 0

    def lose(_number: int) -> None:
        nonlocal lost
        # The acknowledgement of the serial number and the restart, in either order.
        bus.lost = bus.sent[-1:] == way.download[-3:-2] and lost < 2
        lost += bus.lost
        if bus.lost:
            device.domain = b"\x00"

    bus.before = lose
    with pytest.raises(ProgrammingModeLeftOn, match=r"1\.1\.9 or 1\.1\.5"):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert lost == 2
    assert device.restarts == 0
    assert device.state == ("1.1.5", True)


async def test_a_device_that_refuses_to_be_switched_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    way = _WAYS["overwrite"]
    bus, device = way.bus(Device(FACTORY, _OTHER_SERIAL, programming_mode=True))
    value = AddressBus._value  # pyright: ignore[reportPrivateUsage]

    def refuse(at: Device, payload: apci.APCI, *, secured: bool) -> apci.APCI | None:
        if payload == _switch(False):
            return apci.PropertyValueResponse(
                object_index=0, property_id=54, count=0, start_index=1, data=b""
            )
        return value(at, payload, secured=secured)

    monkeypatch.setattr(AddressBus, "_value", staticmethod(refuse))
    with pytest.raises(ProgrammingModeLeftOn, match="More than one"):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert device.state == ("1.1.9", True)


def _addresses_sent(bus: AddressBus) -> list[Any]:
    """The individual addresses sent, apart from the domain addresses."""
    return [
        write
        for write in (_WRITE, _WRITE_BY_SERIAL)
        if any(what == write for _to, what in bus.sent)
    ]


# The address is in use

_OCCUPANTS: dict[str, dict[str, Any]] = {
    "same type": {},
    "another type": {"mask": 0x0705},
    "secured": {"key": _OTHER_KEY, "security_mode": True},
    "busy": {"busy": True},
    "slow": {"delay": 2.5},
}


def _sent_until_refused(name: str) -> list[Sent]:
    """What the download ``name`` of ``_WAYS`` sends when a device at the address acknowledges:
    the same as when nobody is there, up to the address. The acknowledged read goes out once."""
    sent = _WAYS[name].download
    start = sent.index(_NOBODY_THERE[0])
    end = start + len(_NOBODY_THERE)
    assert sent[start:end] == _NOBODY_THERE
    # The device in programming mode is asked for as well: it may be the one at the address.
    button = sent[end : end + 1] if name in ("button", "RF, button") else []
    return [*sent[:start], *_IN_USE, *button]


@pytest.mark.parametrize("occupant", _OCCUPANTS)
@pytest.mark.parametrize("name", _WAYS)
async def test_an_address_another_device_uses(name: str, occupant: str) -> None:
    way = _WAYS[name]
    other = Device(_ADDRESS, _OTHER_SERIAL, domain=way.domain, **_OCCUPANTS[occupant])
    bus, device = way.bus(other)
    old = device.state
    with pytest.raises(AddressTaken, match=r"1\.1\.5 is already in use") as raised:
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    assert str(raised.value.address) == "1.1.5"
    await bus.assert_closed()
    assert _addresses_sent(bus) == []
    if occupant != "busy":
        assert bus.sent == _sent_until_refused(name)
    assert device.state == old
    assert other.state == ("1.1.5", False)
    assert other.restarts == 0


@pytest.mark.parametrize("name", ["button", "RF, button"])
async def test_the_device_in_programming_mode_has_the_address(name: str) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    device.address = _ADDRESS
    device.domain = way.domain
    assert (
        await download_individual_address(bus.xknx, _ADDRESS, **way.options) == _SERIAL
    )
    assert _addresses_sent(bus) == []
    assert device.state == ("1.1.5", False)
    assert device.restarts == 1


@pytest.mark.parametrize(
    "name", [name for name, way in _WAYS.items() if "serial_number" in way.options]
)
@_ASSIGN
async def test_the_device_with_the_serial_number_has_the_address(
    name: str, assign: Assign
) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    device.address = _ADDRESS
    device.domain = way.domain
    await assign(bus.xknx, _ADDRESS, **way.options)
    assert device.state == ("1.1.5", False)
    assert device.restarts == 0
    if assign is download_individual_address:
        assert _addresses_sent(bus) == []


async def test_a_device_that_answers_too_late_is_taken_for_nobody() -> None:
    """Nothing on the bus tells it from a free address within the time KNX gives a device."""
    way = _WAYS["button"]
    other = Device(_ADDRESS, _OTHER_SERIAL, delay=60)
    bus, device = way.bus(other)
    await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    assert bus.sent == way.download
    assert device.state == other.state == ("1.1.5", False)


@pytest.mark.parametrize("name", _WAYS)
async def test_a_device_that_only_acknowledges_uses_the_address(name: str) -> None:
    """As a full download takes it (``AddressUsedByOtherDevice``)."""
    way = _WAYS[name]
    other = Device(_ADDRESS, _OTHER_SERIAL, answers=False, domain=way.domain)
    bus, device = way.bus(other)
    old = device.state
    with pytest.raises(AddressNotAnswering, match="does not answer") as error:
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert error.value.address == _ADDRESS
    assert device.state == old
    assert other.state == ("1.1.5", False)
    assert other.restarts == 0
    assert bus.sent == _sent_until_refused(name)


@pytest.mark.parametrize("name", ["button", "RF, button"])
@pytest.mark.parametrize("delay", [0, 2.5])
async def test_the_slow_device_in_programming_mode_keeps_its_address(
    name: str, delay: float
) -> None:
    """It acknowledges the question whether the address is in use, but answers only later."""
    way = _WAYS[name]
    bus, device = way.bus()
    device.address = _ADDRESS
    device.domain = way.domain
    device.delay = delay
    device.answers = False

    def ready(_number: int) -> None:
        if bus.sent[-1][1] == _READ_BUTTON:
            device.answers = True

    bus.after = ready
    assert (
        await download_individual_address(bus.xknx, _ADDRESS, **way.options) == _SERIAL
    )
    await bus.assert_closed()
    assert _addresses_sent(bus) == []
    assert device.state == ("1.1.5", False)
    assert device.restarts == 1


@pytest.mark.parametrize(
    "name", [name for name, way in _WAYS.items() if "serial_number" in way.options]
)
async def test_the_silent_device_with_the_serial_number_keeps_its_address(
    name: str,
) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    device.address = _ADDRESS
    device.domain = way.domain
    device.answers = False
    await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert _addresses_sent(bus) == []
    assert device.state == ("1.1.5", False)


async def test_an_unsecured_ip_device_gets_no_address_in_use() -> None:
    way = _WAYS["IP, serial number"]
    other = Device(_ADDRESS, _OTHER_SERIAL, mask=0x57B0, domain=_MULTICAST)
    bus, device = way.bus(other)
    with pytest.raises(AddressInUseError):
        await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    # It has its multicast address by then, as a secured one: only so it can be asked.
    assert bus.writes() == [("system broadcast", _domain_by_serial(_MULTICAST))]
    assert device.state == ("15.15.255", False)
    assert other.state == ("1.1.5", False)


# A device of another type


def _mask_check() -> DeviceMaskCheck:
    program = SimpleNamespace(mask_version="MV-07B0", linkable=False)
    return DeviceMaskCheck(cast(Application, SimpleNamespace(program=program)))


@pytest.mark.parametrize("old", [FACTORY, _CURRENT])
@pytest.mark.parametrize("name", ["button", "serial number"])
@pytest.mark.parametrize("mask", [0x07B0, 0x0705])
async def test_before_a_full_download_only_a_device_of_the_right_type(
    mask: int, name: str, old: IndividualAddress
) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    device.address = old
    device.mask = mask
    if name == "button":
        device.press_the_button()
    call = program_individual_address(
        bus.xknx, _ADDRESS, mask_check=_mask_check(), **way.options
    )
    if mask == 0x07B0:
        await call
        assert device.address == _ADDRESS
        return
    with pytest.raises(IncompatibleMaskVersion):
        await call
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == (str(old), name == "button")


# By serial number

_BY_SERIAL = pytest.mark.parametrize(
    "way", [way for way in _WAYS.values() if "serial_number" in way.options]
)


@_ASSIGN
@_BY_SERIAL
async def test_no_device_with_the_serial_number(way: _Way, assign: Assign) -> None:
    """Other devices are there, one answers with a serial number that was not asked for."""
    others = _bystanders(way.domain)
    others[0].answers_any_serial = True
    before = _states(others)
    bus = AddressBus(*others, medium=way.medium, domain=way.domain)
    with pytest.raises(
        (SerialNumberNotFoundError, ManagementConnectionError, SecureProgrammingError)
    ):
        await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert _states(others) == before
    if assign is download_individual_address:
        assert _addresses_sent(bus) == []


@_ASSIGN
@pytest.mark.parametrize(
    "name", ["serial number", "RF, serial number", "RF, secured", "IP, serial number"]
)
async def test_a_device_that_does_not_take_the_address(
    name: str, assign: Assign
) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    device.domain = way.domain
    device.takes_addresses = False
    with pytest.raises((SerialNumberNotFoundError, ManagementConnectionError)):
        await assign(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert device.state == ("15.15.255", False)


@_ASSIGN
@pytest.mark.parametrize("name", ["serial number", "RF, serial number"])
async def test_the_device_with_its_button_pressed_goes_before_the_serial_number(
    name: str, assign: Assign
) -> None:
    way = _WAYS[name]
    pressed = Device(
        FACTORY, _OTHER_SERIAL, programming_mode=True, domain=_FACTORY_RF_DOMAIN
    )
    if way.domain is None:
        pressed.domain = None
    bus, device = way.bus(pressed)
    assert (
        await assign(bus.xknx, _ADDRESS, serial_number=_SERIAL, **_without(way))
        == _OTHER_SERIAL
    )
    assert pressed.address == _ADDRESS
    assert device.state == ("15.15.255", False)


def _without(way: _Way, *names: str) -> dict[str, Any]:
    """The options of ``way`` but its serial number and ``names``."""
    return {
        name: value
        for name, value in way.options.items()
        if name not in ("serial_number", *names)
    }


# Another serial number than the project's: the questions


class _Question:
    """Answers the question about another serial number: yes, no, or nothing until the
    operation is canceled."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.asked: list[tuple[bytes, bytes]] = []
        self.task: asyncio.Task[Any] | None = None

    async def __call__(self, found: bytes, stored: bytes) -> bool:
        self.asked.append((found, stored))
        if self.answer == "cancel":
            assert self.task is not None
            self.task.cancel()
            await asyncio.Event().wait()
        return self.answer == "yes"

    async def ends(self, call: Awaitable[Any]) -> None:
        """``call`` ends as answered, after it asked once."""
        expected = {
            "yes": SerialNumberTakenOver,
            "no": SerialNumberDeclined,
            "cancel": asyncio.CancelledError,
        }[self.answer]
        self.task = asyncio.ensure_future(cast(Any, call))
        with pytest.raises(expected) as error:
            await self.task
        assert self.asked == [(_OTHER_SERIAL, _SERIAL)]
        if isinstance(error.value, SerialNumberTakenOver):
            assert error.value.serial_number == _OTHER_SERIAL


_ANSWERS = pytest.mark.parametrize("answer", ["yes", "no", "cancel"])
_TP_SECURED = replace(
    _WAYS["serial number"],
    options={"serial_number": _SERIAL, "security": _security(_ADDRESS, _KEY)},
)


@_ANSWERS
@_ASSIGN
@pytest.mark.parametrize(
    ("way", "known", "hears_only_system_broadcasts"),
    [
        (_TP_SECURED, False, False),
        (_WAYS["RF, secured"], False, False),
        (_WAYS["IP, secured"], False, False),
        # Downloaded securely before: asked about all the same.
        (_WAYS["IP, secured"], True, False),
        (_WAYS["IP, secured"], True, True),
    ],
)
async def test_a_secured_device_with_another_serial_number_is_asked_about(
    way: _Way,
    known: bool,
    hears_only_system_broadcasts: bool,
    assign: Assign,
    answer: str,
) -> None:
    replacement = Device(
        FACTORY,
        _OTHER_SERIAL,
        programming_mode=True,
        domain=_FACTORY_MULTICAST if hears_only_system_broadcasts else way.domain,
        key=_OTHER_KEY,
    )
    bus, device = way.bus(replacement)
    before = _states(bus.devices)
    question = _Question(answer)
    await question.ends(
        assign(
            bus.xknx,
            _ADDRESS,
            serial_number_known=known,
            confirm_serial_number=question,
            **way.options,
        )
    )
    await bus.assert_closed()
    # Also after a yes: the download starts again with the other serial number.
    assert bus.writes() == []
    assert _states(bus.devices) == before
    assert device.address == FACTORY


@_ASSIGN
async def test_a_secured_rf_device_that_cannot_be_asked_for_its_serial_number(
    assign: Assign,
) -> None:
    """One of another domain does not hear the question: refused, and nobody asked."""
    way = _WAYS["RF, secured"]
    replacement = Device(
        FACTORY, _OTHER_SERIAL, programming_mode=True, domain=_FACTORY_RF_DOMAIN
    )
    bus, _device = way.bus(replacement)
    before = _states(bus.devices)
    question = _Question("yes")
    with pytest.raises(SerialNumberNotCompared, match="could not be read") as raised:
        await assign(bus.xknx, _ADDRESS, confirm_serial_number=question, **way.options)
    assert raised.value.stored == bytes.fromhex("00FA12345678")
    await bus.assert_closed()
    assert question.asked == []
    assert bus.writes() == []
    assert _states(bus.devices) == before


@_ANSWERS
async def test_a_replacement_without_a_serial_number_to_go_by_is_asked_about(
    answer: str,
) -> None:
    replacement = Device(FACTORY, _OTHER_SERIAL, programming_mode=True)
    bus = AddressBus(replacement)
    question = _Question(answer)
    await question.ends(
        program_individual_address(
            bus.xknx,
            _ADDRESS,
            security=_security(_ADDRESS, _KEY),
            project_serial_number=_SERIAL,
            confirm_serial_number=question,
        )
    )
    await bus.assert_closed()
    assert bus.writes() == []
    assert replacement.state == ("15.15.255", True)


async def _full_download(bus: AddressBus, question: _Question) -> None:
    app, image = capture_application()
    await dl.download(
        bus.xknx,
        _ADDRESS,
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        commission=True,
        project_serial_number=_SERIAL,
        confirm_other_device=question,
    )


@_ANSWERS
async def test_a_full_download_asks_about_the_device_at_the_address(
    answer: str,
) -> None:
    """One of the same type. The one that waits for an address does not get it either way."""
    other = Device(_ADDRESS, _OTHER_SERIAL)
    waiting = Device(FACTORY, _SERIAL, programming_mode=True)
    bus = AddressBus(other, waiting)
    question = _Question(answer)
    await question.ends(_full_download(bus, question))
    await bus.assert_closed()
    assert bus.sent == [*_IN_USE, *_to(_ADDRESS, _READ_MANUFACTURER, _READ_SERIAL)]
    assert other.state == ("1.1.5", False)
    assert waiting.state == ("15.15.255", True)


async def test_a_full_download_refuses_another_type_at_the_address() -> None:
    other = Device(_ADDRESS, _OTHER_SERIAL, mask=0x0705)
    waiting = Device(FACTORY, _SERIAL, programming_mode=True)
    bus = AddressBus(other, waiting)
    question = _Question("yes")
    with pytest.raises(IncompatibleMaskVersion):
        await _full_download(bus, question)
    await bus.assert_closed()
    assert question.asked == []
    assert bus.sent == _IN_USE
    assert waiting.state == ("15.15.255", True)


async def test_a_new_device_of_another_manufacturer_gets_only_the_address() -> None:
    """As in ETS, the manufacturer is compared when the application is loaded."""
    device = Device(FACTORY, _SERIAL, programming_mode=True, manufacturer=0x0008)
    bus = AddressBus(device)
    app, image = capture_application()
    raw = capture_master()
    with pytest.raises(OtherManufacturer) as error:
        await dl.download(
            bus.xknx,
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=raw, manufacturers={})),
            commission=True,
        )
    await bus.assert_closed()
    assert error.value.found == 0x0008
    assert device.address == _ADDRESS
    assert bus.writes() == [
        ("broadcast", apci.IndividualAddressWrite(address=_ADDRESS))
    ]


async def test_a_secured_device_of_another_manufacturer_is_refused() -> None:
    """It is asked with its key: in the clear it does not tell the manufacturer."""
    device = Device(
        _ADDRESS, _SERIAL, key=_KEY, security_mode=True, manufacturer=0x0008
    )
    bus = AddressBus(device)
    app, image = capture_application()
    raw = capture_master()
    with pytest.raises(OtherManufacturer) as error:
        await dl.download(
            bus.xknx,
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=raw, manufacturers={})),
            commission=True,
            security=DeviceSecurity(address=_ADDRESS, tool_key=_KEY),
        )
    await bus.assert_closed()
    assert error.value.found == 0x0008
    assert device.restarts == 0
    assert bus.writes() == []


# The keys of secured devices

_SECURED = [
    "RF, secured",
    "IP, secured",
    "secured overwrite",
    "RF, secured overwrite",
    "IP, secured overwrite",
]


def _with_keys(way: _Way, *keys: bytes) -> dict[str, Any]:
    return {
        name: _security(value.address, *keys)
        if isinstance(value, DeviceSecurity)
        else value
        for name, value in way.options.items()
    }


@pytest.mark.parametrize("name", _SECURED)
async def test_the_right_key_among_others(name: str) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    await download_individual_address(
        bus.xknx, _ADDRESS, **_with_keys(way, _OTHER_KEY, _KEY)
    )
    assert device.state == ("1.1.5", False)
    assert device.domain == way.domain


@pytest.mark.parametrize(
    ("name", "assign"),
    [
        *((name, download_individual_address) for name in _SECURED),
        *((name, program_individual_address) for name in _SECURED[:2]),
    ],
)
async def test_the_wrong_key(name: str, assign: Assign) -> None:
    way = _WAYS[name]
    bus, device = way.bus()
    before = _states([device])
    with pytest.raises((SecureProgrammingError, SerialNumberNotFoundError)):
        await assign(bus.xknx, _ADDRESS, **_with_keys(way, _OTHER_KEY))
    await bus.assert_closed()
    assert bus.writes() == []
    assert _states([device]) == before


@_ASSIGN
async def test_no_key_for_a_secured_rf_device(assign: Assign) -> None:
    """The addresses sent in the clear are not taken."""
    way = _WAYS["RF, secured"]
    bus, device = way.bus()
    before = _states([device])
    with pytest.raises(SerialNumberNotFoundError) as raised:
        await assign(
            bus.xknx, _ADDRESS, serial_number=_SERIAL, **_without(way, "security")
        )
    assert raised.value.serial_number == bytes.fromhex("00FA12345678")
    await bus.assert_closed()
    assert _addresses_sent(bus) == []
    assert _states([device]) == before


@_ASSIGN
async def test_no_key_for_a_backbone_key(assign: Assign) -> None:
    way = _WAYS["IP, secured"]
    bus, device = way.bus()
    before = _states([device])
    with pytest.raises(BackboneKeyNotWritten, match="backbone key"):
        await assign(
            bus.xknx, _ADDRESS, serial_number=_SERIAL, **_without(way, "security")
        )
    await bus.assert_closed()
    assert bus.writes() == []
    assert _states([device]) == before


@pytest.mark.parametrize(
    ("key", "error"),
    [(_OTHER_KEY, SecureProgrammingError), (None, ProgrammingModeNotSwitchable)],
)
async def test_the_overwrite_of_a_secured_tp_device_without_its_key(
    key: bytes | None, error: type[Exception]
) -> None:
    bus, device = _WAYS["secured overwrite"].bus()
    with pytest.raises(error):
        await download_individual_address(
            bus.xknx,
            _ADDRESS,
            current_address=_CURRENT,
            current_security=None if key is None else _security(_CURRENT, key),
        )
    await bus.assert_closed()
    assert bus.writes() == []
    assert device.state == ("1.1.9", False)


@pytest.mark.parametrize("mask", [0x07B0, 0x17B0, 0x57B0])
async def test_the_overwrite_of_a_secured_tp_device(mask: int) -> None:
    way = _WAYS["secured overwrite"]
    bus, device = way.bus()
    device.mask = mask
    await download_individual_address(bus.xknx, _ADDRESS, **way.options)
    await bus.assert_closed()
    assert device.state == ("1.1.5", False)


@pytest.mark.parametrize("security", [None, _security(_ADDRESS, _OTHER_KEY)])
async def test_the_overwrite_of_a_secured_tp_device_with_the_key_of_its_old_address(
    security: DeviceSecurity | None,
) -> None:
    """It keeps its key, whatever is known for the new address: else it could not be restarted
    there and would stay in programming mode."""
    way = _WAYS["secured overwrite"]
    bus, device = way.bus()
    options = {**way.options, "security": security}
    await download_individual_address(bus.xknx, _ADDRESS, **options)
    await bus.assert_closed()
    assert bus.sent == way.download
    assert device.state == ("1.1.5", False)


async def test_a_device_in_programming_mode_with_another_key() -> None:
    """Its button says that it is meant: it has the address, only the check of it fails."""
    device = Device(
        FACTORY, _SERIAL, programming_mode=True, key=_OTHER_KEY, security_mode=True
    )
    bus = AddressBus(device)
    with pytest.raises(
        ManagementConnectionError, match="after the address write"
    ) as error:
        await download_individual_address(
            bus.xknx, _ADDRESS, security=_security(_ADDRESS, _KEY)
        )
    assert isinstance(error.value.__cause__, SecureProgrammingError)
    await bus.assert_closed()
    assert bus.writes() == [("broadcast", _WRITE)]
    assert device.state == ("1.1.5", True)


# Another device is in programming mode while the download waits for the button


def _press_later(device: Device) -> Callable[[], None]:
    def waiting() -> None:
        asyncio.get_running_loop().call_later(30, device.press_the_button)

    return waiting


_PRESSED = pytest.mark.parametrize("pressed", ["before", "while it waits"])


def _pressed(device: Device, when: str) -> dict[str, Any]:
    """The options of a download during which the button of ``device`` is pressed."""
    if when == "before":
        device.press_the_button()
        return {}
    return {"waiting": _press_later(device)}


def _comparing(way: _Way, question: _Question | None = None) -> dict[str, Any]:
    """The options of ``way`` without its serial number, which is only compared."""
    return {
        "security": _security(_ADDRESS, _KEY),
        **_without(way),
        "project_serial_number": _SERIAL,
        "confirm_serial_number": question,
    }


async def _download(bus: AddressBus, **options: Any) -> bytes | None:
    # Ends also when the button is not noticed.
    async with asyncio.timeout(300):
        return await download_individual_address(bus.xknx, _ADDRESS, **options)


@_PRESSED
@_ANSWERS
@pytest.mark.parametrize(
    ("name", "at", "domain"),
    [
        ("serial number", FACTORY, None),
        ("serial number", _CURRENT, None),
        ("RF, secured", FACTORY, _RF_DOMAIN),
        # It does not hear the question for its number, only the system broadcast for it.
        ("RF, secured", FACTORY, _FACTORY_RF_DOMAIN),
        ("IP, secured", _CURRENT, _BACKBONE),
    ],
)
async def test_an_address_download_asks_about_another_device_in_programming_mode(
    name: str,
    at: IndividualAddress,
    domain: bytes | None,
    answer: str,
    pressed: str,
) -> None:
    other = Device(at, _OTHER_SERIAL, domain=domain)
    bus, _device = _WAYS[name].bus(other)
    before = [device.address for device in bus.devices]
    question = _Question(answer)
    await question.ends(
        _download(bus, **_comparing(_WAYS[name], question), **_pressed(other, pressed))
    )
    await bus.assert_closed()
    assert bus.writes() == []
    assert [device.address for device in bus.devices] == before
    assert other.in_programming_mode


@_PRESSED
@pytest.mark.parametrize("at", [FACTORY, _CURRENT, _ADDRESS])
async def test_the_project_s_device_gets_its_address_without_a_question(
    at: IndividualAddress, pressed: str
) -> None:
    device = Device(at, _SERIAL, key=_KEY)
    other = Device(FACTORY, _OTHER_SERIAL)
    bus = AddressBus(device, other)
    question = _Question("yes")
    assert (
        await _download(
            bus,
            **_comparing(_TP_SECURED, question),
            **_pressed(device, pressed),
        )
        == _SERIAL
    )
    await bus.assert_closed()
    assert question.asked == []
    assert device.state == ("1.1.5", False)
    assert device.restarts == 1
    assert other.state == ("15.15.255", False)


@_PRESSED
async def test_the_project_s_rf_device_gets_its_address_without_a_question(
    pressed: str,
) -> None:
    device = Device(FACTORY, _SERIAL, domain=_FACTORY_RF_DOMAIN, key=_KEY)
    bus = AddressBus(device, medium=KnxMedium.RF, domain=_RF_DOMAIN)
    question = _Question("yes")
    await _download(
        bus,
        **_comparing(_WAYS["RF, secured"], question),
        **_pressed(device, pressed),
    )
    await bus.assert_closed()
    assert question.asked == []
    assert device.state == ("1.1.5", False)


async def test_another_device_is_refused_without_anyone_to_ask() -> None:
    other = Device(_CURRENT, _OTHER_SERIAL, programming_mode=True)
    bus = AddressBus(other)
    with pytest.raises(SerialNumberDiffers) as error:
        await _download(bus, **_comparing(_TP_SECURED))
    await bus.assert_closed()
    assert (error.value.found, error.value.stored) == (_OTHER_SERIAL, _SERIAL)
    assert bus.writes() == []
    assert other.state == ("1.1.9", True)


@pytest.mark.parametrize("name", ["serial number", "RF, secured"])
async def test_a_device_that_does_not_tell_its_serial_number_is_refused(
    name: str,
) -> None:
    way = _WAYS[name]
    other = Device(
        _CURRENT,
        _OTHER_SERIAL,
        programming_mode=True,
        domain=way.domain,
        answers=False,
        tells_serial_in_programming_mode=False,
    )
    bus = AddressBus(other, medium=way.medium, domain=way.domain)
    question = _Question("yes")
    with pytest.raises(SerialNumberNotCompared):
        await _download(bus, **_comparing(way, question))
    await bus.assert_closed()
    assert question.asked == []
    assert bus.writes() == []
    assert other.state == ("1.1.9", True)


@pytest.mark.parametrize("at", [FACTORY, _CURRENT])
async def test_a_new_device_that_does_not_tell_its_serial_number(
    at: IndividualAddress,
) -> None:
    """The project's device gets the address when it is a new one too, whichever was pressed."""
    other = Device(
        FACTORY,
        _OTHER_SERIAL,
        programming_mode=True,
        tells_serial_in_programming_mode=False,
    )
    device = Device(at, _SERIAL, key=_KEY)
    # Asked by serial number a device answers with its address.
    bus = AddressBus(other, device)
    call = _download(bus, **_comparing(_TP_SECURED, _Question("yes")))
    if at == FACTORY:
        assert await call == _SERIAL
    else:
        with pytest.raises(SerialNumberNotCompared):
            await call
    await bus.assert_closed()
    assert device.address == (_ADDRESS if at == FACTORY else _CURRENT)
    assert other.state == ("15.15.255", True)


async def test_several_devices_told_their_serial_numbers() -> None:
    """One pressed right after the other: the second answers the question for the number too."""
    way = _WAYS["RF, secured"]
    first = Device(FACTORY, _OTHER_SERIAL, domain=_FACTORY_RF_DOMAIN)
    first.press_the_button()
    second = Device(_CURRENT, _SERIAL, domain=_FACTORY_RF_DOMAIN)
    bus = AddressBus(first, second, medium=way.medium, domain=way.domain)

    def press_the_second(_number: int) -> None:
        if ("system broadcast", _READ_BUTTON) in bus.sent:
            asyncio.get_running_loop().call_later(0.5, second.press_the_button)

    bus.after = press_the_second
    with pytest.raises(SeveralDevicesInProgrammingMode):
        await _download(bus, **_comparing(way, _Question("yes")))
    await bus.assert_closed()
    assert bus.writes() == []


@pytest.mark.parametrize(
    "options",
    [
        # Not secured, no serial number in the project, one that other devices have as well.
        {"security": None},
        {"project_serial_number": None},
        {"project_serial_number": bytes(6)},
    ],
)
async def test_without_anything_to_compare_the_pressed_device_gets_the_address(
    options: dict[str, Any],
) -> None:
    other = Device(_CURRENT, _OTHER_SERIAL, programming_mode=True, key=_KEY)
    bus = AddressBus(other)
    question = _Question("no")
    await _download(bus, **{**_comparing(_TP_SECURED, question), **options})
    await bus.assert_closed()
    assert question.asked == []
    assert other.state == ("1.1.5", False)


async def test_an_address_in_use_is_refused_before_the_question() -> None:
    occupant = Device(_ADDRESS, bytes.fromhex("00FA00000001"))
    other = Device(_CURRENT, _OTHER_SERIAL, programming_mode=True)
    bus = AddressBus(occupant, other)
    question = _Question("yes")
    with pytest.raises(AddressTaken):
        await _download(bus, **_comparing(_TP_SECURED, question))
    await bus.assert_closed()
    assert question.asked == []
    assert bus.writes() == []
