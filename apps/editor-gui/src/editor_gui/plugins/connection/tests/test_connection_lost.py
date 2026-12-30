"""An operation that ends because the connection to the interface is lost or closed says so, instead
of blaming a device that did not respond. Against a tunnelling server on this computer and the
simulated USB interface."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import Future
from typing import Any

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    ManagementConnectionError,
)
from xknx.io.connection import ConnectionType
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    DeviceDescriptorRead,
    GroupValueWrite,
    IndividualAddressRead,
)
from xknx.telegram.tpci import TAck, TDataConnected

from xknxeditor.app import programming
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection import usb as usb_module
from xknxeditor.app.plugins.connection.lost_connection import (
    InterfaceConnectionLost,
    connection_lost,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.conftest import FakeHIDModule
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.connection.xknx_usb import USBTunnel
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.tests.waiting import until
from xknxeditor.download.timeouts import BusTimeouts, bus_timeouts, set_bus_timeouts

from .interrupted_support import _real_service_plugin, _tunnelling_server
from .usb_connection_support import _DEVICE as _USB_DEVICE

_ACTUATOR = Device(node_id=1, name="Actuator", app=None, individual_address="1.1.9")
_GROUP_WRITE = Telegram(
    destination_address=GroupAddress("1/2/3"), payload=GroupValueWrite(DPTBinary(1))
)


async def _ask_device(xknx: XKNX, device: Device, *_: Any, **_options: Any) -> None:
    """Stands in for a download and its test: one request to the device."""
    address = IndividualAddress(device.individual_address)
    async with xknx.management.connection(address, rate_limit=0) as connection:
        await connection.request(DeviceDescriptorRead())


_OPERATIONS: dict[str, Callable[[ConnectionService], Future[Any] | None]] = {
    "download": lambda service: service.program_device(_ACTUATOR),
    "test": lambda service: service.evaluate_device(_ACTUATOR),
    "device info": lambda service: service.device_info(
        _ACTUATOR, group_communication=False, resolve_application=lambda _app: None
    ),
}


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(programming, "download_device", _ask_device)
    monkeypatch.setattr(programming, "eval_device", _ask_device)
    before = bus_timeouts()
    set_bus_timeouts(BusTimeouts(acknowledgement=0.1, response=0.1))
    yield
    set_bus_timeouts(before)


class _Editor:
    """The connection plugin and its service, with the log, connected to a server that confirms
    every frame, though no device is there."""

    def __init__(self, server: Any, transport: ConnectionType) -> None:
        self.server = server
        self.log = LogService()
        self.plugin = _real_service_plugin()
        self.plugin._connection_type = transport
        self.plugin._controller_ip = f"127.0.0.1:{server.port}"
        self.service: ConnectionService = self.plugin._api.connection
        self.service.set_logger(Logger(self.log, "connection"))

    @property
    def xknx(self) -> XKNX:
        return self.plugin._xknx

    async def fails(self, future: Future[Any] | None) -> BaseException:
        assert future is not None
        async with asyncio.timeout(60):
            with pytest.raises(ManagementConnectionError) as caught:
                await asyncio.wrap_future(future)
        return caught.value

    def logged(self) -> str:
        return "\n".join(record.full_text for record in self.log.get_records())


@pytest.fixture(params=[ConnectionType.TUNNELING, ConnectionType.TUNNELING_TCP])
async def editor(request: pytest.FixtureRequest) -> AsyncIterator[_Editor]:
    server = await _tunnelling_server()
    editor = _Editor(server, request.param)
    await editor.plugin._connect_async()
    assert editor.plugin.connected, editor.plugin._error_message
    yield editor
    await editor.plugin._disconnect_async()
    await server.stop()


@pytest.mark.parametrize("operation", _OPERATIONS)
@pytest.mark.parametrize("interface_gone", [False, True])
async def test_a_connection_that_ends_meanwhile_is_told(
    editor: _Editor, operation: str, interface_gone: bool
) -> None:
    future = _OPERATIONS[operation](editor.service)
    await asyncio.sleep(0.05)
    if interface_gone:
        await editor.server.stop()
        await until(lambda: editor.service.interrupted)
    # xknx waits for the interface to come back, until the connection is closed.
    await editor.plugin._disconnect_async()
    error = await editor.fails(future)

    assert connection_lost(error)
    assert OperationsService.program_error_text(error) == PROJECT_S.CONNECTION_LOST
    logged = editor.logged()
    assert "The connection to the KNX interface was lost" in logged
    assert "respond" not in logged


@pytest.mark.parametrize("operation", _OPERATIONS)
async def test_a_silent_device_is_no_lost_connection(
    editor: _Editor, operation: str
) -> None:
    error = await editor.fails(_OPERATIONS[operation](editor.service))
    assert not connection_lost(error)
    logged = editor.logged()
    assert "respond" in logged
    assert "The connection to the KNX interface was lost" not in logged


@pytest.mark.parametrize("operation", _OPERATIONS)
async def test_a_connection_that_ends_while_a_frame_is_confirmed(
    editor: _Editor, operation: str
) -> None:
    """The interface has the frame, but its confirmation never comes back."""
    editor.server.xknx.knxip_interface._interface.confirm = False
    set_bus_timeouts(BusTimeouts(confirmation=0.5, acknowledgement=0.1, response=0.1))
    future = _OPERATIONS[operation](editor.service)
    await asyncio.sleep(0.1)
    await editor.plugin._disconnect_async()
    error = await editor.fails(future)
    assert OperationsService.program_error_text(error) == PROJECT_S.CONNECTION_LOST


async def test_a_frame_an_open_interface_does_not_confirm(editor: _Editor) -> None:
    editor.server.xknx.knxip_interface._interface.confirm = False
    set_bus_timeouts(BusTimeouts(confirmation=0.1, acknowledgement=0.1, response=0.1))
    error = await editor.fails(_OPERATIONS["test"](editor.service))
    assert not connection_lost(error)


async def test_a_usb_interface_unplugged_or_refusing_a_frame(
    fake_hid: FakeHIDModule, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usb_module, "_RECONNECT_SECONDS", 0.05)
    plugin = _real_service_plugin()
    plugin._usb_target = UsbTarget.of(_USB_DEVICE)
    await plugin._connect_async()
    assert plugin.connected, plugin._error_message
    send = plugin._xknx.cemi_handler.send_telegram

    async def refuse(_self: USBTunnel, _cemi: CEMIFrame) -> None:
        raise CommunicationError("Can't send this through an EMI1 interface")

    try:
        # The interface is there, it only does not take this frame.
        with monkeypatch.context() as refusing:
            refusing.setattr(USBTunnel, "send_cemi", refuse)
            with pytest.raises(CommunicationError, match="EMI1") as refused:
                await send(_GROUP_WRITE)
        assert not connection_lost(refused.value)

        fake_hid.interface.unplugged.set()
        await until(lambda: plugin._api.connection.interrupted)
        with pytest.raises(InterfaceConnectionLost, match="not connected"):
            await send(_GROUP_WRITE)
    finally:
        await plugin._disconnect_async()


def _device_on(server: Any, sequences: list[int], *, confirms: bool) -> None:
    """A device behind ``server`` that acknowledges what it gets on its connection. Without
    ``confirms`` the interface loses these frames: no L_Data.con, and nothing on the bus."""
    interface = server.xknx.knxip_interface._interface
    send = interface.send_cemi

    async def send_cemi(cemi: CEMIFrame) -> None:
        request = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(request, CEMILData)
        if not isinstance(control := request.tpci, TDataConnected):
            await send(cemi)
            return
        sequences.append(control.sequence_number)
        interface.confirm = confirms
        await send(cemi)
        if confirms:
            ack = Telegram(
                source_address=IndividualAddress(_ACTUATOR.individual_address),
                destination_address=request.src_addr,
                tpci=TAck(control.sequence_number),
            )
            data = CEMILData.init_from_telegram(ack)
            frame = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
            asyncio.get_running_loop().call_soon(interface.receive, frame.to_knx())

    interface.send_cemi = send_cemi


@pytest.fixture
async def breaking() -> AsyncIterator[_Editor]:
    """Connected to an interface that comes back only after the wait for a confirmation ended."""
    set_bus_timeouts(BusTimeouts(confirmation=0.2, acknowledgement=0.5, response=0.5))
    editor = _Editor(await _tunnelling_server(), ConnectionType.TUNNELING_TCP)
    await editor.plugin._connect_async()
    assert editor.plugin.connected, editor.plugin._error_message
    editor.xknx.knxip_interface._interface.auto_reconnect_wait = 0.5
    yield editor
    await editor.plugin._disconnect_async()
    await editor.server.stop()


async def _send_until_it_breaks(editor: _Editor, sequences: list[int]) -> Future[None]:
    """A telegram to the device that the interface loses, as the connection to it breaks; the
    wait for its confirmation is over."""
    _device_on(editor.server, sequences, confirms=False)
    address = IndividualAddress(_ACTUATOR.individual_address)
    connection = await editor.xknx.management.connect(address, rate_limit=0)
    sending = asyncio.ensure_future(connection.send_data(DeviceDescriptorRead()))
    await until(lambda: sequences == [0])
    await editor.server.stop()
    await until(lambda: editor.xknx.connection_manager.cemi_count_outgoing_error == 1)
    assert editor.service.interrupted
    return sending


async def test_a_telegram_lost_with_a_short_break_is_repeated(
    breaking: _Editor,
) -> None:
    sequences: list[int] = []
    port = breaking.server.port
    sending = await _send_until_it_breaks(breaking, sequences)
    breaking.server = await _tunnelling_server(port)
    _device_on(breaking.server, sequences, confirms=True)
    async with asyncio.timeout(60):
        await sending
    assert sequences == [0, 0]


async def test_a_telegram_lost_with_the_interface_is_told(
    breaking: _Editor, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "xknxeditor")
    sequences: list[int] = []
    sending = await _send_until_it_breaks(breaking, sequences)
    # The repetition waits for the interface to come back.
    await until(lambda: "repeating telegram (1/" in caplog.text)
    assert not sending.done()
    await breaking.plugin._disconnect_async()
    with pytest.raises(ManagementConnectionError) as caught:
        await sending
    assert sequences == [0]
    text = OperationsService.program_error_text(caught.value)
    assert text == PROJECT_S.CONNECTION_LOST


async def test_a_broadcast_lost_with_a_short_break_is_not_confirmed(
    breaking: _Editor,
) -> None:
    """As for any other telegram without its confirmation: a search that asks again goes on."""
    interface = breaking.server.xknx.knxip_interface._interface
    interface.confirm = False
    broadcast = breaking.xknx.management.broadcast.send(IndividualAddressRead())
    sending = asyncio.ensure_future(broadcast)
    await interface.wait_sent()
    await breaking.server.stop()
    with pytest.raises(ConfirmationError) as caught:
        await sending
    assert connection_lost(caught.value)
