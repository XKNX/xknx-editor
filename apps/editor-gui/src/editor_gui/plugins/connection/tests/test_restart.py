"""Restarting a device secured with its Tool Key."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress

from editor_gui.device import Device
from editor_gui.plugins.connection.service import ConnectionService
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import ConnectionNotTaken

from .simulated_device import SimulatedDevice

_ADDRESS = "1.1.9"
_DEVICE = Device(node_id=1, name="Actuator", app=None, individual_address=_ADDRESS)
_TOOL_KEY = bytes(range(16))


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)


class _Setup:
    """A service connected to a bus with one device secured with its Tool Key."""

    def __init__(self, **device: Any) -> None:
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.device = SimulatedDevice(self.xknx, _ADDRESS, tool_key=_TOOL_KEY, **device)
        self.service = ConnectionService()
        self.service.set_logger(MagicMock())
        self.service.set_connection(self.xknx, asyncio.get_running_loop())
        security = DeviceSecurity(IndividualAddress(_ADDRESS), _TOOL_KEY)
        self.service._security_for = lambda device: security  # type: ignore[method-assign]

    async def restart(self) -> None:
        future = self.service.restart_device(_DEVICE)
        assert future is not None
        await asyncio.wrap_future(future)

    def assert_nothing_left_open(self) -> None:
        assert self.service.busy_operation is None
        assert self.xknx.management._connections == {}  # pyright: ignore[reportPrivateUsage]
        assert self.xknx.cemi_handler.data_secure is None

    async def assert_restarted(self) -> None:
        # The device gets the frame once the event loop runs again.
        async with asyncio.timeout(50):
            while not self.device.restarts:
                await asyncio.sleep(0.005)
        assert self.device.restarts == 1
        self.assert_nothing_left_open()


async def test_a_secured_device_is_restarted() -> None:
    setup = _Setup()
    await setup.restart()
    await setup.assert_restarted()


async def test_a_missing_secured_device_can_be_restarted_again() -> None:
    setup = _Setup(present=False)
    for _attempt in range(2):
        # Not "Connection to 1.1.9 already exists" the second time.
        with pytest.raises(ConnectionNotTaken, match="no device on the bus"):
            await setup.restart()
        setup.assert_nothing_left_open()
    # Back on the bus, it is restarted.
    setup.device.present = True
    await setup.restart()
    await setup.assert_restarted()
