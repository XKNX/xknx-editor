"""Read from Device takes the loaded keyring's key for a device the project has no loaded key for,
but only when the device takes nothing in the clear. With a simulated device behind the interface."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.management import management
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import DeviceDescriptorRead, SecureAPDU

from xknxeditor.app.device_info import DeviceInfo
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.secured_device import SecuredDevice
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download.data_secure import (
    DeviceSecurity,
    KeyRequired,
    KeysNotAccepted,
)
from xknxeditor.proj.core.service import DeviceKeys

_PLANNED = bytes(range(16, 32))
_KEYRING = bytes(range(32, 48))
_OTHER = bytes(range(48, 64))
_DEVICE = cast(Any, SimpleNamespace(name="Dev", individual_address="1.1.5", node_id=1))


class _Bus:
    """A project that plans a Tool Key for the device, but does not know of one it was given."""

    def __init__(self) -> None:
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.device = SecuredDevice(self.xknx, "1.1.5", _KEYRING)
        self.device.tells_no_mask = True
        self.service = ConnectionService()
        self.service.set_logger(
            cast(
                Any,
                SimpleNamespace(
                    **{
                        level: lambda *_args, **_fields: None
                        for level in ("debug", "info", "warning", "error")
                    }
                ),
            )
        )
        self.service.set_connection(self.xknx, asyncio.get_running_loop())
        self.service.project_keys = lambda _device: DeviceKeys(_PLANNED, None)
        self.load_keyring(_KEYRING)

    def load_keyring(self, key: bytes | None) -> None:
        self.service.keyring = cast(
            Any,
            SimpleNamespace(
                is_loaded=lambda: True,
                device_security=lambda address: (
                    DeviceSecurity(IndividualAddress(address), key) if key else None
                ),
            ),
        )

    async def read(self) -> DeviceInfo:
        securer = self.xknx.cemi_handler.data_secure
        future = self.service.device_info(
            _DEVICE, group_communication=False, resolve_application=lambda _app: None
        )
        assert future is not None
        try:
            return await asyncio.wrap_future(future)
        finally:
            await asyncio.sleep(0)
            # Whatever came of it, nothing stays open.
            assert not self.xknx.management._connections  # pyright: ignore[reportPrivateUsage]
            assert self.xknx.cemi_handler.data_secure is securer
            assert self.service.busy_operation is None


@pytest.fixture
async def bus(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Bus]:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.05)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    monkeypatch.setattr(management.Management.connect, "__defaults__", (0,))
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(management_transport, "_RESTARTED_AT", {})
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)
    yield _Bus()


async def test_a_secured_device_is_read_with_the_key_of_the_keyring(bus: _Bus) -> None:
    bus.device.security_mode = True
    info = await bus.read()
    assert info.mask_version == 0x07B0
    # Only its descriptor was asked for in the clear.
    assert bus.device.asked_in_clear == [DeviceDescriptorRead(descriptor=0)]
    assert bus.device.unanswered == 0


@pytest.mark.parametrize("key", [_KEYRING, _OTHER])
async def test_a_device_not_secured_yet_is_read_in_the_clear(
    bus: _Bus, key: bytes
) -> None:
    """A keyring also has the keys of devices that were never given theirs."""
    bus.load_keyring(key)
    info = await bus.read()
    assert info.mask_version == 0x07B0
    assert bus.device.taken
    # Nothing was sent secured, not even with the key it would take.
    assert not any(isinstance(f.payload, SecureAPDU) for f in bus.device.frames)


async def test_the_key_of_another_keyring_is_not_accepted(bus: _Bus) -> None:
    bus.device.security_mode = True
    bus.load_keyring(_OTHER)
    with pytest.raises(KeysNotAccepted):
        await bus.read()
    assert bus.device.asked_in_clear == [DeviceDescriptorRead(descriptor=0)]


@pytest.mark.parametrize("loaded", [True, False])
async def test_without_a_key_in_the_keyring_the_key_is_required(
    bus: _Bus, loaded: bool
) -> None:
    bus.device.security_mode = True
    bus.load_keyring(None)
    if not loaded:
        bus.service.keyring = None
    with pytest.raises(KeyRequired):
        await bus.read()
    assert bus.device.asked_in_clear == [DeviceDescriptorRead(descriptor=0)]
