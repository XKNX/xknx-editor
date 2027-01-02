"""Tests for individual address programming."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.telegram import GroupAddress, Telegram, apci
from xknx.telegram.address import IndividualAddress, IndividualAddressableType
from xknx.telegram.tpci import TDataBroadcast

import xknxeditor.download.commissioning as commissioning
from xknxeditor.download.errors import (
    AddressTaken,
    NoDeviceToAddress,
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberMismatchError,
    SerialNumberNotCompared,
    SerialNumberTakenOver,
    SeveralDevicesInProgrammingMode,
)
from xknxeditor.download.mask_check import IncompatibleMaskVersion


async def test_program_via_programming_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Programming-mode write issues the address directly and does NOT restart.

    Restarting here would leave the device briefly unreachable and race the
    following download's first connect, so the address is written and the device
    is left running.
    """
    calls: list[tuple[str, object]] = []

    async def fake_read(xknx: XKNX, raise_if_multiple: bool = False) -> list[Any]:
        calls.append(("read", raise_if_multiple))
        return [IndividualAddress("15.15.255")]

    async def fake_check_conn(connection: object) -> bool:
        calls.append(("check", connection))
        return True

    async def fake_sleep(delay: float) -> None:
        calls.append(("sleep", delay))

    monkeypatch.setattr(commissioning, "nm_individual_address_read", fake_read)
    monkeypatch.setattr(
        commissioning, "nm_individual_address_check_conn", fake_check_conn
    )
    monkeypatch.setattr(commissioning.asyncio, "sleep", fake_sleep)

    async def fake_serial(xknx: XKNX, address: IndividualAddress) -> bytes:
        calls.append(("serial", address))
        return bytes.fromhex("00FAD6B25D85")

    monkeypatch.setattr(commissioning, "_plain_serial_number", fake_serial)

    # the serial number of the device is read, to be recorded
    assert await commissioning.program_individual_address(
        cast("XKNX", _FakeXKNX(calls)), "1.1.5"
    ) == bytes.fromhex("00FAD6B25D85")

    assert [c[0] for c in calls] == [
        "read",
        "broadcast",
        "sleep",
        "connect",
        "check",
        "serial",
    ]
    assert all(c[0] != "restart" for c in calls)
    payload = next(c[1] for c in calls if c[0] == "broadcast")
    assert isinstance(payload, apci.IndividualAddressWrite)
    assert payload.address == IndividualAddress("1.1.5")
    connect_address = next(c[1] for c in calls if c[0] == "connect")
    assert connect_address == IndividualAddress("1.1.5")


async def test_program_requires_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Programming-mode write raises when no device is in programming mode."""

    async def fake_read(xknx: XKNX, raise_if_multiple: bool = False) -> list[Any]:
        return []

    monkeypatch.setattr(commissioning, "nm_individual_address_read", fake_read)

    with pytest.raises(NoDeviceToAddress):
        await commissioning.program_individual_address(cast("XKNX", object()), "1.1.5")


@pytest.mark.usefixtures("no_programming_mode")
async def test_program_via_serial_number(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, bytes, object]] = []

    async def fake_serial(
        xknx: XKNX, serial: bytes, individual_address: IndividualAddressableType
    ) -> None:
        calls.append(("serial", serial, individual_address))

    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_write", fake_serial
    )

    serial = bytes.fromhex("00010203 0405".replace(" ", ""))
    await commissioning.program_individual_address(
        cast("XKNX", object()), "1.1.5", serial_number=serial
    )

    assert calls == [("serial", serial, IndividualAddress("1.1.5"))]


@pytest.mark.parametrize("pressed", [False, True])
@pytest.mark.parametrize("answer", [False, True])
async def test_a_serial_number_of_two_devices_is_asked_about_when_it_decides(
    monkeypatch: pytest.MonkeyPatch, pressed: bool, answer: bool
) -> None:
    """Only before the address goes to the device with it: a pressed button tells which device is
    meant."""
    calls: list[str] = []

    async def in_programming_mode(_xknx: XKNX) -> list[IndividualAddress]:
        return [IndividualAddress("1.1.9")] if pressed else []

    async def by_serial(*_args: object) -> None:
        calls.append("by serial number")

    async def by_button(*_args: object, **_options: object) -> None:
        calls.append("by button")

    async def confirm() -> bool:
        calls.append("asked")
        return answer

    monkeypatch.setattr(
        commissioning, "devices_in_programming_mode", in_programming_mode
    )
    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_write", by_serial
    )
    monkeypatch.setattr(commissioning, "_write_address_via_programming_mode", by_button)

    async def program() -> None:
        await commissioning.program_individual_address(
            cast("XKNX", object()),
            "1.1.5",
            serial_number=bytes.fromhex("00FAE70AA822"),
            confirm_shared_serial_number=confirm,
        )

    if pressed:
        await program()
        assert calls == ["by button"]
    elif answer:
        await program()
        assert calls == ["asked", "by serial number"]
    else:
        with pytest.raises(SerialNumberDeclined):
            await program()
        assert calls == ["asked"]


async def test_program_not_via_a_serial_number_devices_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    async def fake_serial(*args: object) -> None:
        calls.append("serial")

    async def fake_programming_mode(
        xknx: XKNX,
        address: IndividualAddress,
        mask_check: object,
        *,
        restart: bool,
        security: object,
    ) -> None:
        calls.append(("programming_mode", address))

    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_write", fake_serial
    )
    monkeypatch.setattr(
        commissioning, "_write_address_via_programming_mode", fake_programming_mode
    )

    await commissioning.program_individual_address(
        cast("XKNX", object()), "1.1.5", serial_number=bytes.fromhex("00FAFFFFFFFF")
    )

    assert calls == [("programming_mode", IndividualAddress("1.1.5"))]


class _FakeConnection:
    async def __aenter__(self) -> _FakeConnection:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class _FakeBroadcast:
    def __init__(self, calls: list[tuple[str, object]]) -> None:
        self._calls = calls

    async def send(self, payload: object) -> None:
        self._calls.append(("broadcast", payload))


class _FakeManagement:
    def __init__(self, calls: list[tuple[str, object]]) -> None:
        self._calls = calls
        self.broadcast = _FakeBroadcast(calls)

    def connection(self, address: object) -> _FakeConnection:
        self._calls.append(("connect", address))
        return _FakeConnection()


class _FakeXKNX:
    def __init__(self, calls: list[tuple[str, object]]) -> None:
        self.management = _FakeManagement(calls)


def _in_programming_mode(
    monkeypatch: pytest.MonkeyPatch, devices: list[IndividualAddress]
) -> None:
    async def fake_read(*args: object, **kwargs: object) -> list[IndividualAddress]:
        return devices

    monkeypatch.setattr(commissioning, "nm_individual_address_read", fake_read)


async def test_a_device_in_programming_mode_gets_the_address_not_the_serial_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the serial number stored for the device is another one's: the device whose programming
    # button was pressed is the one
    calls: list[object] = []

    async def fake_serial(*args: object) -> None:
        calls.append("serial")

    async def fake_programming_mode(
        xknx: XKNX,
        address: IndividualAddress,
        mask_check: object,
        *,
        restart: bool,
        security: object,
    ) -> None:
        calls.append(("programming_mode", address))

    _in_programming_mode(monkeypatch, [IndividualAddress("15.15.255")])
    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_write", fake_serial
    )
    monkeypatch.setattr(
        commissioning, "_write_address_via_programming_mode", fake_programming_mode
    )
    await commissioning.program_individual_address(
        cast("XKNX", object()), "1.1.5", serial_number=bytes.fromhex("00FAE70AA822")
    )
    assert calls == [("programming_mode", IndividualAddress("1.1.5"))]


def _looked_for(
    devices: list[IndividualAddress],
) -> Callable[[], Awaitable[list[IndividualAddress]]]:
    async def in_programming_mode() -> list[IndividualAddress]:
        return devices

    return in_programming_mode


async def _not_there(_serial_number: bytes) -> IndividualAddress | None:
    return None


async def _no_serial_number(address: IndividualAddress) -> bytes | None:
    raise AssertionError("not read for a device in the clear")


_STORED = bytes.fromhex("00FAE70AA822")
_FOUND = bytes.fromhex("00FAD6B25D85")
_unless = commissioning._serial_number_unless_programming_mode  # pyright: ignore[reportPrivateUsage]


async def test_the_serial_number_only_without_a_device_in_programming_mode() -> None:
    one = _looked_for([IndividualAddress("15.15.255")])
    assert (
        await _unless(
            _STORED,
            None,
            in_programming_mode=_looked_for([]),
            find=_not_there,
            read_serial_number=_no_serial_number,
        )
        == _STORED
    )
    assert (
        await _unless(
            _STORED,
            None,
            in_programming_mode=one,
            find=_not_there,
            read_serial_number=_no_serial_number,
        )
        is None
    )
    two = _looked_for([IndividualAddress("15.15.255"), IndividualAddress("1.1.9")])
    with pytest.raises(SeveralDevicesInProgrammingMode, match="More than one"):
        await _unless(
            _STORED,
            None,
            in_programming_mode=two,
            find=_not_there,
            read_serial_number=_no_serial_number,
        )
    # nothing to look for without a serial number
    assert (
        await _unless(
            None,
            None,
            in_programming_mode=one,
            find=_not_there,
            read_serial_number=_no_serial_number,
        )
        is None
    )


@pytest.mark.parametrize("known", [False, True])
async def test_a_replacement_is_asked_about_without_a_serial_number_to_go_by(
    known: bool,
) -> None:
    """The download is not told to use the serial number, also for a known IP Secure device."""

    async def read(_address: IndividualAddress) -> bytes:
        return _FOUND

    with pytest.raises(SerialNumberMismatchError):
        await _unless(
            None,
            cast("Any", object()),
            in_programming_mode=_looked_for([IndividualAddress("15.15.255")]),
            find=_not_there,
            read_serial_number=read,
            known=known,
            project_serial_number=_STORED,
        )


async def test_a_known_serial_number_is_used_without_looking() -> None:
    async def look() -> list[IndividualAddress]:
        raise AssertionError("not looked for")

    assert (
        await _unless(
            _STORED,
            cast("Any", object()),
            in_programming_mode=look,
            find=_not_there,
            read_serial_number=_no_serial_number,
            known=True,
        )
        == _STORED
    )


_SHARED = b"\xff" * 6


@pytest.mark.parametrize(
    ("devices", "found", "told", "asked"),
    [
        # By the broadcasts of the installation.
        (["15.15.255"], _FOUND, [], True),
        (["15.15.255"], _STORED, [], False),
        (["15.15.255"], None, [], False),
        (["15.15.255"], _SHARED, [], False),
        (["15.15.255", "1.1.9"], _FOUND, [], False),
        # Only by system broadcast: the backbone is secured, or it has another multicast address.
        ([], None, [_FOUND], True),
        ([], None, [_STORED], False),
        ([], None, [_SHARED], False),
        ([], None, [_FOUND, _STORED], False),
        ([], None, [], False),
    ],
)
@pytest.mark.parametrize("answer", [True, False, None])
@pytest.mark.parametrize("system_broadcast", [True, False])
async def test_a_replaced_ip_secure_device_is_asked_about(
    monkeypatch: pytest.MonkeyPatch,
    system_broadcast: bool,
    devices: list[str],
    found: bytes | None,
    told: list[bytes],
    asked: bool,
    answer: bool | None,
) -> None:
    async def read(*_: Any, **__: Any) -> bytes | None:
        return found

    async def tell(
        _xknx: Any, by_system_broadcast: bool
    ) -> dict[bytes, IndividualAddress]:
        # Without one from here the router on the way makes it one.
        assert by_system_broadcast is system_broadcast
        return dict.fromkeys(told, IndividualAddress("15.15.255"))

    async def look(_xknx: Any) -> list[IndividualAddress]:
        return [IndividualAddress(d) for d in devices]

    async def confirm(*numbers: bytes) -> bool:
        assert numbers == (_FOUND, _STORED)
        return bool(answer)

    monkeypatch.setattr(commissioning, "devices_in_programming_mode", look)
    monkeypatch.setattr(commissioning, "_plain_serial_number", read)
    monkeypatch.setattr(commissioning, "serial_numbers_in_programming_mode", tell)
    call = commissioning._ask_about_replaced_ip_device(  # pyright: ignore[reportPrivateUsage]
        cast("XKNX", object()),
        _STORED,
        cast("Any", SimpleNamespace(system_broadcast=system_broadcast)),
        None if answer is None else confirm,
    )
    if not asked:
        await call
        return
    expected = {
        True: SerialNumberTakenOver,
        False: SerialNumberDeclined,
        None: SerialNumberDiffers,
    }[answer]
    with pytest.raises(expected) as error:
        await call
    assert type(error.value) is expected


async def test_a_device_of_another_type_is_no_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def descriptor(*_: Any) -> int:
        return 0x0701

    async def look(_xknx: Any) -> list[IndividualAddress]:
        return [IndividualAddress("1.1.9")]

    monkeypatch.setattr(commissioning, "_plain_descriptor", descriptor)
    monkeypatch.setattr(commissioning, "devices_in_programming_mode", look)
    monkeypatch.setattr(commissioning, "_plain_serial_number", _no_serial_number)
    await commissioning._ask_about_replaced_ip_device(  # pyright: ignore[reportPrivateUsage]
        cast("XKNX", object()),
        _STORED,
        cast("Any", SimpleNamespace(system_broadcast=True)),
        None,
        cast("Any", SimpleNamespace(any_device=False, refuses=lambda d: d == 0x0701)),
    )


async def test_an_address_download_ignores_a_waiting_device_of_another_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Of a KNX IP Secure device that is addressed by its known serial number."""
    written: list[bytes] = []

    async def look(_xknx: Any) -> list[IndividualAddress]:
        return [IndividualAddress("1.1.9")]

    async def descriptor(*_: Any) -> int:
        return 0x0701

    async def write(*args: Any, **_: Any) -> None:
        written.append(args[3])

    monkeypatch.setattr(commissioning, "devices_in_programming_mode", look)
    monkeypatch.setattr(commissioning, "_plain_descriptor", descriptor)
    monkeypatch.setattr(commissioning, "_plain_serial_number", _no_serial_number)
    monkeypatch.setattr(commissioning, "_ip_addresses", write)
    await commissioning.download_individual_address(
        cast("XKNX", SimpleNamespace(current_address=IndividualAddress("1.1.250"))),
        "1.1.5",
        security=cast("Any", object()),
        serial_number=_STORED,
        domain_address=bytes(21),
        serial_number_known=True,
        mask_check=cast(
            "Any", SimpleNamespace(any_device=False, refuses=lambda d: d == 0x0701)
        ),
    )
    assert written == [_STORED]


async def test_the_serial_numbers_told_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import xknxeditor.download.rf_commissioning as rf

    monkeypatch.setattr(rf, "_PROGRAMMING_MODE_POLL_S", 0.05)
    xknx = XKNX()
    sent: list[tuple[apci.APCI, bool]] = []

    async def send(_xknx: Any, payload: apci.APCI, system_broadcast: bool) -> None:
        sent.append((payload, system_broadcast))
        answers = [
            (0, 11, b"\x01" + _FOUND),
            (0, 11, b"\x01" + _FOUND),
            # Of another question.
            (0, 11, b"\x02" + _STORED),
            (0, 12, b"\x01" + _STORED),
            (11, 11, b"\x01" + _STORED),
            (0, 11, b"\x01" + _STORED[:4]),
        ]
        for object_type, property_id, data in answers:
            xknx.management.broadcast.process(
                Telegram(
                    destination_address=GroupAddress(0),
                    source_address=IndividualAddress("15.15.255"),
                    payload=apci.SystemNetworkParameterResponse(
                        object_type, property_id, data
                    ),
                    tpci=TDataBroadcast(),
                )
            )

    monkeypatch.setattr(rf, "_send", send)
    assert await rf.serial_numbers_in_programming_mode(xknx) == {
        _FOUND: IndividualAddress("15.15.255")
    }
    ((read, system_broadcast),) = sent
    assert system_broadcast
    # Object type 0 (device), PID 11 in the upper 12 bits, operand 01h.
    assert read.to_knx()[-5:] == bytes.fromhex("0000 00B0 01")


@pytest.mark.parametrize("address", ["15.15.255", "15.15.0", "1.1.9"])
@pytest.mark.parametrize(
    ("found", "answer", "raised"),
    [
        (_STORED, None, None),
        (_FOUND, None, "SerialNumberMismatchError"),
        (None, True, "SerialNumberMismatchError"),
        (_FOUND, True, "SerialNumberTakenOver"),
        (_FOUND, False, "SerialNumberDeclined"),
    ],
)
async def test_a_secured_device_in_programming_mode_has_to_be_the_certificates(
    address: str, found: bytes | None, answer: bool | None, raised: str | None
) -> None:
    asked: list[tuple[bytes, bytes]] = []

    async def read_serial_number(at: IndividualAddress) -> bytes | None:
        assert at == IndividualAddress(address)
        return found

    async def confirm(found_serial: bytes, stored: bytes) -> bool:
        asked.append((found_serial, stored))
        assert answer is not None
        return answer

    call = _unless(
        _STORED,
        cast("Any", object()),
        in_programming_mode=_looked_for([IndividualAddress(address)]),
        find=_not_there,
        read_serial_number=read_serial_number,
        confirm=confirm if answer is not None else None,
    )
    if raised is None:
        # Among new devices by its number: another one could be in programming mode by then.
        assert await call == (None if address == "1.1.9" else _STORED)
        assert asked == []
        return
    errors = {
        "SerialNumberMismatchError": SerialNumberMismatchError,
        "SerialNumberTakenOver": SerialNumberTakenOver,
        "SerialNumberDeclined": SerialNumberDeclined,
    }
    with pytest.raises(errors[raised]) as error:
        await call
    if raised == "SerialNumberTakenOver":
        assert cast("SerialNumberTakenOver", error.value).serial_number == _FOUND
    if raised == "SerialNumberMismatchError" and found is None:
        # nothing to take over
        assert asked == []
    elif answer is not None:
        assert asked == [(_FOUND, _STORED)]


@dataclass
class _Device:
    """A device on the bus below. ``tells``: it tells its serial number in programming mode."""

    serial: bytes
    pressed: bool = False
    tells: bool = False
    address: IndividualAddress = field(
        default_factory=lambda: IndividualAddress("15.15.255")
    )


class _NewDevices:
    """A line with devices that take addresses by the broadcasts."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *devices: _Device) -> None:
        self.devices = devices
        self.secured = cast("Any", object())
        self.asked: list[bytes] = []
        self.xknx = cast(
            "XKNX",
            SimpleNamespace(
                current_address=IndividualAddress("1.1.250"),
                management=SimpleNamespace(broadcast=self),
            ),
        )
        for name, replacement in {
            "nm_individual_address_read": self._pressed,
            "serial_numbers_in_programming_mode": self._told,
            "nm_individual_address_serial_number_read": self._find,
            "nm_individual_address_serial_number_write": self._write,
            "address_in_use": self._occupied,
            "_verify_and_restart": self._restart,
            "_ADDRESS_ADOPTION_DELAY_S": 0.0,
        }.items():
            monkeypatch.setattr(commissioning, name, replacement)

    async def _pressed(self, *_: Any, **__: Any) -> list[IndividualAddress]:
        return [d.address for d in self.devices if d.pressed]

    async def _told(self, *_: Any, **__: Any) -> dict[bytes, IndividualAddress]:
        return {d.serial: d.address for d in self.devices if d.pressed and d.tells}

    async def _find(self, _xknx: Any, serial: bytes) -> IndividualAddress | None:
        return next((d.address for d in self.devices if d.serial == serial), None)

    async def _write(self, _xknx: Any, serial: bytes, address: Any) -> None:
        for device in self.devices:
            if device.serial == serial:
                device.address = address

    async def _occupied(
        self, _xknx: Any, address: IndividualAddress
    ) -> AddressTaken | None:
        taken = any(d.address == address for d in self.devices)
        return AddressTaken(address) if taken else None

    async def _restart(
        self, _xknx: Any, address: Any, _security: Any
    ) -> tuple[bytes, None]:
        (device,) = [d for d in self.devices if d.address == address]
        device.pressed = False
        return device.serial, None

    async def send(self, payload: apci.IndividualAddressWrite) -> None:
        for device in self.devices:
            if device.pressed:
                device.address = payload.address

    async def confirm(self, found: bytes, _stored: bytes) -> bool:
        self.asked.append(found)
        return False

    @property
    def addresses(self) -> list[str]:
        return [str(d.address) for d in self.devices]


_NEW = "15.15.255"


async def test_a_pressed_device_addressed_by_its_number_does_not_take_the_next_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secured, plain = _Device(_STORED, pressed=True), _Device(_FOUND)
    bus = _NewDevices(monkeypatch, secured, plain)
    await commissioning.download_individual_address(
        bus.xknx, "1.1.5", security=bus.secured, serial_number=_STORED
    )
    assert bus.addresses == ["1.1.5", _NEW]
    assert not secured.pressed

    def press() -> None:
        plain.pressed = True

    found = await commissioning.download_individual_address(
        bus.xknx, "1.1.6", waiting=press
    )
    assert found == _FOUND
    assert bus.addresses == ["1.1.5", "1.1.6"]


@pytest.mark.parametrize("by_serial_number", [True, False])
@pytest.mark.parametrize("full", [True, False])
@pytest.mark.parametrize("tells", [True, False])
async def test_the_address_goes_to_the_projects_device_whichever_was_pressed(
    monkeypatch: pytest.MonkeyPatch, by_serial_number: bool, full: bool, tells: bool
) -> None:
    """Both are new and answer at the same address."""
    pressed, meant = _Device(_FOUND, pressed=True, tells=tells), _Device(_STORED)
    bus = _NewDevices(monkeypatch, pressed, meant)
    options: dict[str, Any] = {
        "security": bus.secured,
        "serial_number": _STORED if by_serial_number else None,
        "confirm_serial_number": bus.confirm,
    }
    if full:
        call = commissioning.program_individual_address(
            bus.xknx,
            "1.1.5",
            project_serial_number=_STORED,
            restart=True,
            **options,
        )
    elif by_serial_number:
        call = commissioning.download_individual_address(bus.xknx, "1.1.5", **options)
    else:
        pytest.skip("the address download does not know the project's device then")
    if tells:
        with pytest.raises(SerialNumberDeclined):
            await call
        assert bus.asked == [_FOUND]
        assert bus.addresses == [_NEW, _NEW]
        return
    await call
    assert bus.asked == []
    assert bus.addresses == [_NEW, "1.1.5"]
    # Nobody ends the programming mode of a device that was not addressed.
    assert pressed.pressed


async def test_a_replacement_that_does_not_tell_its_number_needs_its_certificate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not that of a new device next to it, which answers at the same address."""
    bus = _NewDevices(monkeypatch, _Device(_FOUND, pressed=True), _Device(b"other!"))
    for serial in (_STORED, None):
        with pytest.raises(SerialNumberNotCompared, match="add the device certificate"):
            await commissioning.program_individual_address(
                bus.xknx,
                "1.1.5",
                security=bus.secured,
                serial_number=serial,
                project_serial_number=_STORED,
                confirm_serial_number=bus.confirm,
            )
    assert bus.asked == []
    assert bus.addresses == [_NEW, _NEW]
    await commissioning.program_individual_address(
        bus.xknx, "1.1.5", security=bus.secured, serial_number=_FOUND
    )
    assert bus.addresses == ["1.1.5", _NEW]


async def test_the_projects_device_that_has_an_address_is_not_the_pressed_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The old device is still connected while its replacement is pressed."""
    replaced = _Device(_STORED, address=IndividualAddress("1.1.5"))
    bus = _NewDevices(monkeypatch, _Device(_FOUND, pressed=True), replaced)
    with pytest.raises(SerialNumberNotCompared, match="not among the new ones"):
        await commissioning.download_individual_address(
            bus.xknx, "1.1.5", security=bus.secured, serial_number=_STORED
        )
    assert bus.addresses == [_NEW, "1.1.5"]


@pytest.mark.parametrize("serial", [_STORED, None])
async def test_a_pressed_ip_device_gets_its_address_through_programming_mode(
    monkeypatch: pytest.MonkeyPatch, serial: bytes | None
) -> None:
    """Its domain address goes by serial number, which a router on the way may not pass."""
    device = _Device(_STORED, pressed=True)
    bus = _NewDevices(monkeypatch, device)

    async def read(*_: Any, **__: Any) -> bytes:
        return _STORED

    @contextlib.asynccontextmanager
    async def path(*_: Any, **options: Any) -> AsyncIterator[object]:
        assert options["medium"] is commissioning.KnxMedium.TP
        yield SimpleNamespace(system_broadcast=False)

    @contextlib.asynccontextmanager
    async def connection(**_: Any) -> AsyncIterator[None]:
        yield

    async def answers(_connection: object) -> bool:
        return True

    monkeypatch.setattr(bus.xknx.management, "connection", connection, raising=False)
    monkeypatch.setattr(commissioning, "nm_individual_address_check_conn", answers)
    monkeypatch.setattr(commissioning, "_plain_serial_number", read)
    monkeypatch.setattr(commissioning, "broadcast_path", path)
    found = await commissioning.program_individual_address(
        bus.xknx,
        "1.0.5",
        security=bus.secured,
        serial_number=serial,
        project_serial_number=_STORED,
        domain_address=bytes(21),
    )
    assert found == _STORED
    assert bus.addresses == ["1.0.5"]


@pytest.mark.parametrize(
    ("masks", "asked"), [([0x0705], False), ([0x0705, 0x07B0], True)]
)
async def test_a_new_device_of_another_type_is_not_offered_as_the_replacement(
    monkeypatch: pytest.MonkeyPatch, masks: list[int], asked: bool
) -> None:
    """Unless one of the new devices is of the right type: it may be the one."""
    bus = _NewDevices(monkeypatch, _Device(_FOUND, pressed=True, tells=True))
    check = cast(
        "Any",
        SimpleNamespace(
            any_device=False,
            expected="MV-07B0",
            refuses=lambda descriptor: descriptor != 0x07B0,
            error=lambda descriptor: IncompatibleMaskVersion(f"{descriptor:04X}", "B"),
        ),
    )

    class Devices:
        async def send(self, _payload: object) -> None:
            pass

        async def receive(self, *_: Any, **__: Any) -> AsyncIterator[object]:
            for mask in masks:
                yield SimpleNamespace(payload=SimpleNamespace(value=mask))

    @contextlib.asynccontextmanager
    async def connectionless(*_: Any, **__: Any) -> AsyncIterator[Devices]:
        yield Devices()

    monkeypatch.setattr(
        bus.xknx.management, "connectionless", connectionless, raising=False
    )
    with pytest.raises(SerialNumberDeclined if asked else IncompatibleMaskVersion):
        await commissioning.program_individual_address(
            bus.xknx,
            "1.1.5",
            security=bus.secured,
            project_serial_number=_STORED,
            confirm_serial_number=bus.confirm,
            mask_check=check,
        )
    assert bus.asked == ([_FOUND] if asked else [])
    assert bus.addresses == [_NEW]


async def test_two_new_devices_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second one answers too late to be seen before: it tells its number, at least."""
    devices = [_Device(n, pressed=True, tells=True) for n in (_FOUND, _STORED)]
    _NewDevices(monkeypatch, *devices)
    with pytest.raises(SeveralDevicesInProgrammingMode, match="More than one"):
        await commissioning._serial_number_in_programming_mode(  # pyright: ignore[reportPrivateUsage]
            cast("XKNX", object()), IndividualAddress(_NEW)
        )


@pytest.mark.parametrize("multi_coupler", [False, True])
async def test_an_rf_device_is_looked_for_in_both_rf_modes(
    monkeypatch: pytest.MonkeyPatch, multi_coupler: bool
) -> None:
    events: list[object] = []
    answers: list[list[IndividualAddress]] = [[], [IndividualAddress("1.1.9")]]

    async def in_programming_mode(
        xknx: XKNX, system_broadcast: bool = True
    ) -> list[IndividualAddress]:
        events.append(("poll", system_broadcast))
        return answers.pop(0)

    async def switch(multi: bool) -> None:
        events.append(("multi", multi))

    monkeypatch.setattr(
        commissioning, "rf_devices_in_programming_mode", in_programming_mode
    )
    path = cast(
        "Any",
        SimpleNamespace(
            system_broadcast=True, switch_rf_mode=switch if multi_coupler else None
        ),
    )
    found = await commissioning._rf_serial_number_unless_programming_mode(  # pyright: ignore[reportPrivateUsage]
        cast("XKNX", object()), _STORED, None, path, known=False, confirm=None
    )
    if multi_coupler:
        # in KNX RF Ready first, then in KNX RF Multi, and back
        assert found is None
        assert events == [
            ("multi", False),
            ("poll", True),
            ("multi", True),
            ("poll", True),
            ("multi", False),
        ]
    else:
        # one look without a coupler to switch: none in programming mode
        assert found == _STORED
        assert events == [("poll", True)]


async def test_a_new_rf_device_in_programming_mode_gets_the_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    async def in_programming_mode(*args: object) -> list[IndividualAddress]:
        return [IndividualAddress("15.15.255")]

    async def rf_addresses(
        xknx: XKNX,
        address: IndividualAddress,
        domain_address: bytes,
        serial_number: bytes | None,
        security: object,
        path: object,
    ) -> bytes | None:
        calls.append(serial_number)
        return _FOUND

    @contextlib.asynccontextmanager
    async def no_path(*args: object, **kwargs: object) -> AsyncIterator[Any]:
        yield SimpleNamespace(system_broadcast=True, switch_rf_mode=None)

    monkeypatch.setattr(
        commissioning, "rf_devices_in_programming_mode", in_programming_mode
    )
    monkeypatch.setattr(commissioning, "_program_rf_addresses", rf_addresses)
    monkeypatch.setattr(commissioning, "broadcast_path", no_path)
    assert (
        await commissioning.program_individual_address(
            cast("XKNX", object()),
            "1.1.5",
            serial_number=_STORED,
            domain_address=bytes(6),
        )
        == _FOUND
    )
    # through programming mode, not by the serial number stored
    assert calls == [None]
