"""What an unload does around its procedure: the programming mode, the additional individual
addresses, the serial number and, for an unload of everything, the address."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import (
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionTimeout,
)
from xknx.telegram import apci
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import PropertyValueRead, PropertyValueResponse

import xknxeditor.download.unload as unload
from xknxeditor.download.errors import (
    NoDeviceInProgrammingMode,
    ProgrammingModeError,
    ProgrammingModeStillOn,
    SeveralDevicesToAddress,
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.resources import MaskResources
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .conftest import FakeDevice


def _property(index: int, pid: int) -> ResourceLocation:
    return ResourceLocation(
        address_space=ResourceAddrSpace.SYSTEM_PROPERTY,
        interface_object_ref=index,
        property_id=pid,
        start_address=0,
    )


_RESOURCES = MaskResources(
    _by_name={
        ResourceName.DEVICE_SERIAL_NUMBER: _property(0, 11),
        ResourceName.PROGRAMMING_MODE: _property(0, 54),
    }
)
_SERIAL = bytes.fromhex("00FA12345678")


class _IpDevice(FakeDevice):
    """A device with a KNXnet/IP parameter object (index 1) and two tunnel addresses."""

    def __init__(self, tunnels: list[str]) -> None:
        super().__init__({0: 0, 1: 11}, 0x07B0)
        self.properties[1, 53] = b"".join(
            IndividualAddress(t).raw.to_bytes(2, "big") for t in tunnels
        )
        self.property_element_sizes[1, 53] = 2
        self.properties[0, 11] = _SERIAL

    def _handle_property_read(
        self, payload: PropertyValueRead
    ) -> PropertyValueResponse:
        if (payload.object_index, payload.property_id) == (1, 53) and (
            payload.start_index == 0
        ):
            count = len(self.properties[1, 53]) // 2
            return PropertyValueResponse(
                object_index=1,
                property_id=53,
                data=count.to_bytes(2, "big"),
                count=1,
                start_index=0,
            )
        return super()._handle_property_read(payload)


def _progmode(device: FakeDevice) -> bytes | None:
    return device.properties.get((0, 54))


async def _on_connection(device: FakeDevice, **kwargs: Any) -> bytes | None:
    options: dict[str, Any] = {
        "unload_address": True,
        "in_programming_mode": False,
        "restarted": False,
        "own_address": IndividualAddress("1.0.255"),
        **kwargs,
    }
    return await unload.on_device_connection(
        DeviceProgrammer(device),
        _RESOURCES,
        guard=unload.ProgrammingModeGuard(IndividualAddress("1.1.24"), None),
        **options,
    )


async def test_an_unload_of_everything_reads_the_serial_number() -> None:
    device = _IpDevice(["1.1.200", "1.1.201"])
    assert await _on_connection(device) == _SERIAL
    # The tunnel addresses are unset, the programming mode is switched off (not needed).
    assert device.properties[1, 53] == b"\xff\xff" * 2
    assert _progmode(device) == b"\x00"


async def test_without_a_serial_number_the_programming_mode_is_switched_on() -> None:
    device = _IpDevice([])
    device.properties[0, 11] = bytes(6)
    assert await _on_connection(device) is None
    assert _progmode(device) == b"\x01"
    # Unless the user put the device into programming mode.
    device = _IpDevice([])
    device.properties[0, 11] = bytes(6)
    assert await _on_connection(device, in_programming_mode=True) is None
    assert _progmode(device) is None


async def test_the_tunnel_in_use_stays() -> None:
    device = _IpDevice(["1.1.200", "1.0.255"])
    await _on_connection(device)
    assert device.properties[1, 53] == bytes.fromhex("11C810FF")


async def test_an_unload_of_the_application_switches_the_programming_mode_off() -> None:
    device = _IpDevice(["1.1.200"])
    assert await _on_connection(device, unload_address=False) is None
    assert _progmode(device) == b"\x00"
    assert device.properties[1, 53] == bytes.fromhex("11C8")
    # Not after a restart.
    device = _IpDevice([])
    await _on_connection(device, unload_address=False, restarted=True)
    assert _progmode(device) is None


def test_the_unloaded_address_of_the_mask() -> None:
    feature = SimpleNamespace(
        name=SimpleNamespace(value="UnloadedIndividualAddress"), value=0xFF00
    )
    master = cast(
        Any,
        SimpleNamespace(
            mask_versions=SimpleNamespace(
                mask_version=[
                    SimpleNamespace(
                        id="MV-07B0",
                        hawk_configuration_data=[
                            SimpleNamespace(features=SimpleNamespace(feature=[feature]))
                        ],
                    )
                ]
            )
        ),
    )
    assert unload.unloaded_address(master, "MV-07B0") == IndividualAddress("15.15.0")
    assert unload.unloaded_address(master, "MV-0705") == IndividualAddress("15.15.255")
    assert unload.unloaded_address(None, "MV-07B0") == IndividualAddress("15.15.255")


class _FakeConnection:
    async def __aenter__(self) -> _FakeConnection:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class _FakeXKNX:
    def __init__(self, calls: list[tuple[str, object]]) -> None:
        self.calls = calls
        self.management = SimpleNamespace(
            broadcast=SimpleNamespace(send=self._send), connection=self._connect
        )

    async def _send(self, payload: object) -> None:
        self.calls.append(("broadcast", payload))

    def _connect(self, address: object) -> _FakeConnection:
        self.calls.append(("connect", address))
        return _FakeConnection()


async def _write(
    monkeypatch: pytest.MonkeyPatch,
    in_programming_mode: list[list[IndividualAddress]],
    serial: bytes | None = None,
    calls: list[tuple[str, object]] | None = None,
) -> list[tuple[str, object]]:
    calls = [] if calls is None else calls

    async def read(xknx: XKNX, raise_if_multiple: bool = False) -> list[Any]:
        calls.append(("read", raise_if_multiple))
        found = in_programming_mode.pop(0)
        if raise_if_multiple and len(found) > 1:
            raise SeveralDevicesToAddress(found)
        return found

    async def restart(connection: object) -> None:
        calls.append(("restart", connection))

    async def serial_write(xknx: XKNX, serial: bytes, address: object) -> None:
        calls.append(("serial", (serial, address)))

    async def switch_off() -> None:
        calls.append(("off", None))

    monkeypatch.setattr(unload, "nm_individual_address_read", read)
    monkeypatch.setattr(unload, "dm_restart_r_co", restart)
    monkeypatch.setattr(
        unload, "nm_individual_address_serial_number_write", serial_write
    )
    monkeypatch.setattr(unload, "_ADDRESS_WRITE_DELAY_S", 0)
    async with unload.ProgrammingModeGuard(
        IndividualAddress("1.1.24"), switch_off
    ) as guard:
        guard.switching_on()
        await unload.write_unloaded_address(
            cast("XKNX", _FakeXKNX(calls)),
            IndividualAddress("15.15.255"),
            serial,
            current=IndividualAddress("1.1.24"),
            guard=guard,
        )
    return calls


async def test_the_address_by_serial_number(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = await _write(monkeypatch, [], _SERIAL)
    assert calls == [("serial", (_SERIAL, IndividualAddress("15.15.255")))]


async def test_the_address_by_programming_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = await _write(monkeypatch, [[IndividualAddress("1.1.24")], []])
    assert [c[0] for c in calls] == ["read", "broadcast", "connect", "restart", "read"]
    payload = next(c[1] for c in calls if c[0] == "broadcast")
    assert isinstance(payload, apci.IndividualAddressWrite)
    assert payload.address == IndividualAddress("15.15.255")


async def test_a_device_that_stays_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stays = [IndividualAddress("15.15.255")]
    with pytest.raises(
        ProgrammingModeStillOn, match="still in programming mode"
    ) as raised:
        await _write(monkeypatch, [[IndividualAddress("1.1.24")], *[stays] * 4])
    assert str(raised.value.address) == "15.15.255"
    with pytest.raises(
        NoDeviceInProgrammingMode, match="No device is in programming mode"
    ):
        await _write(monkeypatch, [[]])


@pytest.mark.parametrize(
    ("found", "error"),
    [
        (["1.1.9"], "Device 1.1.9 is in programming mode instead of 1.1.24"),
        (["1.1.9", "1.1.24"], "More than one device"),
        ([], "No device is in programming mode"),
    ],
)
async def test_no_other_device_loses_its_address(
    monkeypatch: pytest.MonkeyPatch, found: list[str], error: str
) -> None:
    """Somebody pressed the button of another device: nothing is written, and the unloaded
    device does not stay in programming mode."""
    calls: list[tuple[str, object]] = []
    with pytest.raises((ProgrammingModeError, ManagementConnectionError), match=error):
        await _write(monkeypatch, [[IndividualAddress(a) for a in found]], calls=calls)
    assert [c[0] for c in calls] == ["read", "off"]


async def test_a_device_that_has_the_unloaded_address_already(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = await _write(monkeypatch, [[IndividualAddress("15.15.255")], []])
    assert [c[0] for c in calls] == ["read", "broadcast", "connect", "restart", "read"]


class _LockedDevice(_IpDevice):
    """A device locked with the project's key: it grants level 1 and takes key writes."""

    def __init__(self) -> None:
        super().__init__([])
        self.authorize_level = 1
        self.key_writes: list[tuple[int, int]] = []

    async def request(self, payload: Any, expected: Any) -> Any:
        if isinstance(payload, apci.KeyWrite):
            self.key_writes.append((payload.level, payload.key))
            return self._telegram(apci.KeyResponse(level=payload.level))
        return await super().request(payload, expected)


async def test_an_unload_removes_the_projects_access_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib

    dl = importlib.import_module("xknxeditor.download.download")
    device = _LockedDevice()

    class Manager:
        async def open(self) -> _LockedDevice:
            return device

        async def close(self) -> None:
            pass

    monkeypatch.setattr(dl, "_connection_manager", lambda *args: Manager())
    monkeypatch.setattr(dl, "_authorize_levels", lambda *args: 3)
    application = cast(
        Any, SimpleNamespace(program=SimpleNamespace(mask_version="MV-07B0"))
    )
    await dl._after_unload_procedure(  # pyright: ignore[reportPrivateUsage]
        cast("XKNX", SimpleNamespace(current_address=None)),
        IndividualAddress("1.1.5"),
        None,
        application,
        None,
        0x12345678,
        unload_address=False,
        in_programming_mode=False,
        restarted=True,
    )
    # The project's key, the free one, then the project's again: both get the same level, so
    # the first wins and is presented last.
    assert device.authorize_keys == [0x12345678, 0xFFFFFFFF, 0x12345678]
    # Every level from the granted one on gets the free access key again.
    assert device.key_writes == [(1, 0xFFFFFFFF), (2, 0xFFFFFFFF)]


class _UnloadedDevice(_IpDevice):
    """A device at 1.1.24 without a usable serial number, on a bus of its own."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import importlib

        super().__init__([])
        self.properties[0, 11] = bytes(6)
        self.address = IndividualAddress("1.1.24")
        # What happens at a step, by its name.
        self.at: dict[str, Callable[[], Awaitable[object]]] = {}
        self.dl = importlib.import_module("xknxeditor.download.download")
        resources = importlib.import_module("xknxeditor.download.resources")
        monkeypatch.setattr(self.dl, "_connection_manager", lambda *_: self)
        monkeypatch.setattr(
            "xknxeditor.download.session.management_session", lambda *_, **__: self
        )
        monkeypatch.setattr(self.dl, "_authorize_levels", lambda *_: 0)
        monkeypatch.setattr(resources, "mask_resources", lambda *_: _RESOURCES)
        monkeypatch.setattr(unload, "nm_individual_address_read", self._pressed)
        monkeypatch.setattr(unload, "dm_restart_r_co", self._restart)
        monkeypatch.setattr(unload, "_ADDRESS_WRITE_DELAY_S", 0)

    @property
    def in_programming_mode(self) -> bool:
        return self.properties.get((0, 54)) == b"\x01"

    async def _step(self, name: str) -> None:
        # Once: ending the programming mode opens a connection as well.
        if name in self.at:
            await self.at.pop(name)()

    async def open(self) -> _UnloadedDevice:
        await self._step("open")
        return self

    async def close(self) -> None:
        await self._step("close")

    async def _pressed(self, *_: Any, **__: Any) -> list[IndividualAddress]:
        await self._step("read")
        return [self.address] if self.in_programming_mode else []

    async def send(self, payload: apci.IndividualAddressWrite) -> None:
        await self._step("write")
        if self.in_programming_mode:
            self.address = payload.address

    async def _restart(self, _connection: object) -> None:
        await self._step("restart")
        self.properties[0, 54] = b"\x00"

    def unload(self, *, button: bool = False) -> asyncio.Task[None]:
        @contextlib.asynccontextmanager
        async def connection(**_: object) -> AsyncIterator[None]:
            yield

        xknx = SimpleNamespace(
            current_address=None,
            management=SimpleNamespace(broadcast=self, connection=connection),
        )
        program = SimpleNamespace(mask_version="MV-07B0")
        return asyncio.create_task(
            self.dl._after_unload_procedure(
                cast("XKNX", xknx),
                IndividualAddress("1.1.24"),
                None,
                cast(Any, SimpleNamespace(program=program)),
                None,
                0xFFFFFFFF,
                unload_address=True,
                in_programming_mode=button,
                restarted=False,
            )
        )


async def test_an_unload_without_a_serial_number_ends_the_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _UnloadedDevice(monkeypatch)
    await device.unload()
    assert str(device.address) == "15.15.255"
    assert not device.in_programming_mode


@pytest.mark.parametrize("step", ["close", "read"])
@pytest.mark.parametrize(
    "error", [ConfirmationError("not sent"), ManagementConnectionError("lost"), None]
)
async def test_an_unload_that_ends_early_leaves_no_device_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch, step: str, error: Exception | None
) -> None:
    """The next address download would write to it. ``None``: canceled."""
    device = _UnloadedDevice(monkeypatch)

    async def happens() -> None:
        assert device.in_programming_mode
        if error is not None:
            raise error
        task.cancel()
        await asyncio.sleep(1)

    device.at[step] = happens
    task = device.unload()
    with pytest.raises(type(error) if error else asyncio.CancelledError):
        await task
    assert not device.in_programming_mode
    assert str(device.address) == "1.1.24"


async def test_a_second_cancel_does_not_stop_ending_the_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _UnloadedDevice(monkeypatch)

    async def cancel() -> None:
        task.cancel()
        await asyncio.sleep(0.01)

    async def cancel_reading() -> None:
        device.at["open"] = cancel
        await cancel()

    device.at["read"] = cancel_reading
    task = device.unload()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not device.in_programming_mode


@pytest.mark.parametrize("step", ["write", "restart"])
async def test_an_unload_canceled_while_it_writes_the_address_restarts_the_device(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    device = _UnloadedDevice(monkeypatch)

    async def cancel() -> None:
        task.cancel()
        await asyncio.sleep(0.01)

    device.at[step] = cancel
    task = device.unload()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert str(device.address) == "15.15.255"
    assert not device.in_programming_mode


@pytest.mark.parametrize("canceled", [False, True])
async def test_a_programming_mode_that_cannot_be_ended_is_told(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    canceled: bool,
) -> None:
    device = _UnloadedDevice(monkeypatch)

    async def gone() -> None:
        raise ManagementConnectionError("gone")

    async def lost() -> None:
        device.at["open"] = gone
        if canceled:
            task.cancel()
            await asyncio.sleep(1)
        raise ConfirmationError("not sent")

    device.at["read"] = lost
    task = device.unload()
    if canceled:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        message = "not sent. The device 1.1.24 may still be in programming mode"
        with pytest.raises(ProgrammingModeStillOn, match=message) as error:
            await task
        assert str(error.value.address) == "1.1.24"
        assert isinstance(error.value.__cause__, ConfirmationError)
    assert "could not end the programming mode of 1.1.24: gone" in caplog.text


async def test_a_device_out_of_reach_is_told_as_such(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The editor explains that error itself."""
    device = _UnloadedDevice(monkeypatch)

    async def gone() -> None:
        device.at["open"] = gone
        raise ManagementConnectionTimeout("no response")

    device.at["read"] = gone
    with pytest.raises(ManagementConnectionTimeout):
        await device.unload()


async def test_an_address_that_arrived_without_a_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device has it already, and is restarted there."""
    device = _UnloadedDevice(monkeypatch)

    async def unconfirmed() -> None:
        device.address = IndividualAddress("15.15.255")
        raise ConfirmationError("not confirmed")

    device.at["write"] = unconfirmed
    with pytest.raises(ConfirmationError):
        await device.unload()
    assert not device.in_programming_mode


@pytest.mark.parametrize("cancels", [2, 3, 5])
async def test_nothing_goes_on_after_a_canceled_unload(
    monkeypatch: pytest.MonkeyPatch, cancels: int
) -> None:
    """However often it is canceled: the next operation has the bus for itself."""
    device = _UnloadedDevice(monkeypatch)

    async def slow() -> None:
        for _ in range(cancels):
            task.cancel()
            await asyncio.sleep(0)
        await asyncio.sleep(0.02)

    device.at["write"] = slow
    task = device.unload()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not device.in_programming_mode
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_a_button_the_user_pressed_is_the_users_to_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _UnloadedDevice(monkeypatch)
    device.properties[0, 54] = b"\x01"

    async def lost() -> None:
        raise ConfirmationError("not sent")

    device.at["read"] = lost
    with pytest.raises(ConfirmationError):
        await device.unload(button=True)
    assert device.in_programming_mode
