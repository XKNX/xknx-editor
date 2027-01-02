"""Restarting a device, also one secured with its Tool Key."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.exceptions import CommunicationError
from xknx.telegram import IndividualAddress, tpci
from xknx.telegram.apci import Restart

from packages.download.tests.communication_path_support import _couplers
from packages.download.tests.conftest import FakeDevice
from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.simulated_device import SimulatedDevice
from xknxeditor.download import management_transport, secure_session, session
from xknxeditor.download.communication_path import (
    Coupler,
    Installation,
    set_installation,
)
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import ConnectionNotTaken, RestartUnconfirmed

_ADDRESS = "1.1.9"
_DEVICE = Device(node_id=1, name="Actuator", app=None, individual_address=_ADDRESS)
_TOOL_KEY = bytes(range(16))


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)


class _Setup:
    """A service connected to a bus with one device secured with its Tool Key."""

    def __init__(self, *, secured: bool = True, **device: Any) -> None:
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.device = SimulatedDevice(
            self.xknx, _ADDRESS, tool_key=_TOOL_KEY if secured else None, **device
        )
        self.service = ConnectionService()
        self.service.set_logger(MagicMock())
        self.service.set_connection(self.xknx, asyncio.get_running_loop())
        security = (
            DeviceSecurity(IndividualAddress(_ADDRESS), _TOOL_KEY) if secured else None
        )
        self.service._security_for = lambda device: security  # type: ignore[method-assign]

    async def restart(self) -> Any:
        future = self.service.restart_device(_DEVICE)
        assert future is not None
        return await asyncio.wrap_future(future)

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


@pytest.mark.parametrize("secured", [True, False])
async def test_an_interface_that_restarts_itself_did_not_fail(
    monkeypatch: pytest.MonkeyPatch, secured: bool
) -> None:
    """The device is the interface of the connection, which goes away with it."""
    setup = _Setup(secured=secured)
    send = setup.device.send_cemi

    async def send_cemi(cemi: CEMIFrame) -> None:
        if setup.device.restarts:
            raise CommunicationError("The connection is lost")
        await send(cemi)

    monkeypatch.setattr(setup.device, "send_cemi", send_cemi)
    assert isinstance(await setup.restart(), RestartUnconfirmed)
    await setup.assert_restarted()
    log: Any = setup.service._log  # pyright: ignore[reportPrivateUsage]
    log.error.assert_not_called()
    log.warning.assert_called_once()


async def test_an_interface_that_acknowledged_its_restart_and_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#390: it restarts before it confirms the frame, and the lost connection is noticed."""
    setup = _Setup(secured=False)
    setup.xknx.cemi_handler = DiagnosticCEMIHandler(setup.xknx, mode="", target="")
    device = setup.device
    send = device.send_cemi

    async def send_cemi(cemi: CEMIFrame) -> None:
        data = cemi.data
        if isinstance(data, CEMILData) and isinstance(data.payload, Restart):
            assert isinstance(data.tpci, tpci.TDataConnected)
            device.restarts += 1
            device._send(tpci.TAck(data.tpci.sequence_number))  # pyright: ignore[reportPrivateUsage]
        if device.restarts:
            raise CommunicationError("The connection is lost")
        await send(cemi)

    monkeypatch.setattr(device, "send_cemi", send_cemi)
    assert await setup.restart() is None
    await setup.assert_restarted()


@pytest.mark.parametrize("secured", [True, False])
async def test_a_coupler_that_blocks_point_to_point_messages_passes_the_restart(
    monkeypatch: pytest.MonkeyPatch, secured: bool
) -> None:
    """The blocked frames are confirmed, so the lost restart would count as sent."""
    setup = _Setup(secured=secured)
    setup.xknx.current_address = IndividualAddress("1.2.250")
    line_coupler = IndividualAddress("1.1.0")
    coupler = FakeDevice()
    to_the_device = session.management_session
    _couplers(monkeypatch, {line_coupler: coupler})
    to_the_coupler = session.management_session
    monkeypatch.setattr(
        session,
        "management_session",
        lambda *args, routed=True: (
            to_the_device(*args) if routed else to_the_coupler(*args, routed=False)
        ),
    )
    set_installation(
        setup.xknx,
        Installation({line_coupler: Coupler(line_coupler, block_unicast=True)}),
    )
    react = setup.device._react  # pyright: ignore[reportPrivateUsage]

    def behind_the_coupler(frame: CEMILData) -> None:
        # Its white list: 00h adds the device, 01h revokes it.
        commands = [data[1] for *_, data in coupler.ext_function_commands]
        if commands and commands[-1] == 0x00:
            react(frame)

    monkeypatch.setattr(setup.device, "_react", behind_the_coupler)
    assert await setup.restart() is None
    await setup.assert_restarted()
    assert [data[1] for *_, data in coupler.ext_function_commands] == [0x00, 0x01]
