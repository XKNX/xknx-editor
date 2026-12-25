"""A connection that is lost while it is open (the KNX USB interface unplugged, the tunnel broken)
is shown as such in the status bar and the Gateway menu, and as connected again once it is back.
Against the simulated USB interface and a tunnelling server on this computer."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection import service as service_module
from editor_gui.plugins.connection import usb as usb_module
from editor_gui.plugins.connection.service import (
    BusmonitorState,
    ConnectionService,
    ConnectionState,
)
from editor_gui.plugins.connection.session import ConnectionSession
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.connection.usb import UsbTarget
from editor_gui.plugins.connection.xknx_server import KNXIPTunnellingServer
from editor_gui.plugins.connection.xknx_usb.const import (
    DeviceFeature,
    DeviceFeatureService,
)
from editor_gui.plugins.connection.xknx_usb.frame import device_feature_frame
from editor_gui.strings import S as app_strings

from .conftest import FakeHIDModule, until
from .server.conftest import FakeInterface
from .test_usb_connection import _DEVICE, _plugin

_LOST = app_strings.WEB_RECONNECTING


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(service_module, "time", clock)
    return clock


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The texts drawn in a headless imgui context."""
    texts: list[str] = []
    real_text, real_colored = imgui.text, imgui.text_colored
    real_disabled = imgui.text_disabled

    def text(value: str) -> None:
        texts.append(value)
        real_text(value)

    def text_colored(color: Any, value: str) -> None:
        texts.append(value)
        real_colored(color, value)

    def text_disabled(value: str) -> None:
        texts.append(value)
        real_disabled(value)

    monkeypatch.setattr(imgui, "text", text)
    monkeypatch.setattr(imgui, "text_colored", text_colored)
    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    # Drawing the menu must never search the network.
    monkeypatch.setattr(
        ConnectionSession, "scan", MagicMock(side_effect=AssertionError)
    )
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield texts
    imgui.destroy_context(ctx)


def _shown(drawn: list[str], render: Callable[[], None]) -> list[str]:
    drawn.clear()
    imgui.new_frame()
    imgui.begin("window")
    render()
    imgui.end()
    imgui.end_frame()
    return list(drawn)


def _bar(plugin: Any, drawn: list[str]) -> list[str]:
    return _shown(drawn, plugin.window.render_status_indicator)


def _menu(plugin: Any, drawn: list[str]) -> list[str]:
    return _shown(drawn, plugin.window.render_menu)


def _stub(connection: ConnectionService) -> Any:
    plugin = _plugin()
    plugin._api.connection = connection
    # Neither a project's connection nor changed settings to follow.
    plugin._project_bus_seen = (-1, -1)
    plugin._reopen_when_idle = False
    return plugin


def _real_service_plugin() -> Any:
    """The connection plugin with the real connection service, on the test's event loop."""
    connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin = _stub(connection)
    plugin._ensure_async_loop = asyncio.get_running_loop
    plugin._save_current_settings = lambda: None
    plugin.controller.offered_transports = lambda: []
    plugin.window.open_settings = None
    plugin.window._progmode_open = False
    return plugin


@pytest.fixture
async def usb(
    fake_hid: FakeHIDModule, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Any]:
    monkeypatch.setattr(usb_module, "_RECONNECT_SECONDS", 0.05)
    monkeypatch.setattr(plugin_module, "_SHOW_LOST_SECONDS", 0.0)
    plugin = _real_service_plugin()
    plugin._usb_target = UsbTarget.of(_DEVICE)
    await plugin._connect_async()
    assert plugin.connected, plugin._error_message
    yield plugin
    await plugin._disconnect_async()


async def test_an_unplugged_usb_interface(
    fake_hid: FakeHIDModule, usb: Any, drawn: list[str]
) -> None:
    connection = usb._api.connection
    name = "KNX-USB Interface (USB)"
    connected = S.STATUS_CONNECTED.format(ip=name)
    connected_to = S.STATUS_CONNECTED_TO.format(ip=name)
    assert not connection.interrupted
    assert _bar(usb, drawn) == [connected]
    assert _menu(usb, drawn)[0] == connected_to

    fake_hid.interface.unplugged.set()
    await until(lambda: connection.interrupted)
    # Still the open connection, which others build on.
    assert usb.connected and connection.xknx is not None
    assert _bar(usb, drawn) == [_LOST]
    menu = _menu(usb, drawn)
    assert menu[:2] == [_LOST, name]
    assert connected_to not in menu

    fake_hid.interface.unplugged.clear()
    await until(lambda: not connection.interrupted)
    assert _bar(usb, drawn) == [connected]
    assert _menu(usb, drawn)[0] == connected_to


async def test_a_usb_interface_without_bus(
    fake_hid: FakeHIDModule, usb: Any, drawn: list[str]
) -> None:
    def bus(value: bytes) -> None:
        fake_hid.interface.send_frame(
            device_feature_frame(
                DeviceFeatureService.INFO, DeviceFeature.BUS_CONNECTION_STATUS, value
            )
        )

    bus(b"\x00")
    await until(lambda: usb._api.connection.interrupted)
    assert _bar(usb, drawn) == [_LOST]
    assert S.USB_NOT_ON_BUS in _menu(usb, drawn)
    bus(b"\x01")
    await until(lambda: not usb._api.connection.interrupted)
    assert _LOST not in _bar(usb, drawn) + _menu(usb, drawn)


async def test_connected_to_a_usb_interface_without_bus(
    fake_hid: FakeHIDModule,
) -> None:
    fake_hid.interface.features[DeviceFeature.BUS_CONNECTION_STATUS] = b"\x00"
    plugin = _real_service_plugin()
    plugin._usb_target = UsbTarget.of(_DEVICE)
    await plugin._connect_async()
    try:
        assert plugin.connected
        assert plugin._api.connection.interrupted
    finally:
        await plugin._disconnect_async()
    assert not plugin._api.connection.interrupted


async def _tunnelling_server(port: int = 0) -> KNXIPTunnellingServer:
    """A KNXnet/IP server on this computer only, in front of a bus that is not there."""
    xknx = XKNX()
    interface = FakeInterface(xknx)
    xknx.knxip_interface._interface = interface
    await interface.connect()
    server = KNXIPTunnellingServer(
        xknx,
        individual_addresses=["1.1.240"],
        local_ip="127.0.0.1",
        port=port,
        discovery=False,
        tcp=True,
    )
    await server.start()
    return server


@pytest.mark.parametrize(
    "transport", [ConnectionType.TUNNELING, ConnectionType.TUNNELING_TCP]
)
async def test_a_broken_ip_tunnel(
    transport: ConnectionType, drawn: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_module, "_SHOW_LOST_SECONDS", 0.0)
    server = await _tunnelling_server()
    port = server.port
    plugin = _real_service_plugin()
    plugin._connection_type = transport
    plugin._controller_ip = f"127.0.0.1:{port}"
    connection = plugin._api.connection
    await plugin._connect_async()
    try:
        assert plugin.connected, plugin._error_message
        (connected,) = _bar(plugin, drawn)
        assert connected.startswith(S.STATUS_CONNECTED.format(ip=""))

        await server.stop()
        await until(lambda: connection.interrupted)
        assert plugin.connected
        assert _bar(plugin, drawn) == [_LOST]
        assert _menu(plugin, drawn)[:2] == [_LOST, f"127.0.0.1:{port}"]

        server = await _tunnelling_server(port)
        # xknx's second attempt
        await until(lambda: not connection.interrupted, timeout=10)
        assert _bar(plugin, drawn) == [connected]
    finally:
        await plugin._disconnect_async()
        await server.stop()


def test_a_short_interruption_is_not_shown(clock: _Clock, drawn: list[str]) -> None:
    connection = ConnectionService()
    connection.state = ConnectionState.CONNECTED
    plugin = _stub(connection)
    for _ in range(5):
        connection.dispatch_link_state(False)
        clock.now += 1.9
        assert connection.interrupted
        assert _LOST not in _bar(plugin, drawn)
        connection.dispatch_link_state(True)
        assert _LOST not in _bar(plugin, drawn)
    connection.dispatch_link_state(False)
    clock.now += 1.9
    # xknx reports every failed attempt: the interruption goes on.
    connection.dispatch_link_state(False)
    clock.now += 0.2
    assert _bar(plugin, drawn) == [_LOST]


def test_how_long_it_is_interrupted(clock: _Clock) -> None:
    connection = ConnectionService()
    heard: list[bool] = []
    connection.add_link_state_listener(heard.append)
    connection.dispatch_link_state(False)
    # Closed for a new connection, not an open one that is lost.
    assert connection.interrupted_for is None
    connection.set_connection(MagicMock(), None)
    connection.state = ConnectionState.CONNECTED
    # Not carried over to the new connection; routing never reports a loss.
    assert connection.interrupted_for is None
    connection.dispatch_link_state(False)
    clock.now += 3
    connection.dispatch_link_state(False)
    assert connection.interrupted_for == 3
    connection.dispatch_link_state(True)
    assert connection.interrupted_for is None
    assert heard == [False, False, False, True]


def test_a_lost_bus_monitor(clock: _Clock, drawn: list[str]) -> None:
    connection = ConnectionService()
    plugin = _stub(connection)
    plugin.window.open_settings = None
    connection.set_busmonitor_state(BusmonitorState.STARTING)
    connection.set_busmonitor_state(BusmonitorState.RUNNING)
    monitoring = S.STATUS_BUSMONITOR.format(ip=plugin.busmonitor_target)
    assert _bar(plugin, drawn) == [monitoring]
    connection.dispatch_link_state(False)
    clock.now += 5
    assert connection.interrupted
    assert _bar(plugin, drawn) == [_LOST]
    assert _menu(plugin, drawn)[:2] == [_LOST, monitoring]
    connection.set_busmonitor_state(BusmonitorState.OFF)
    assert not connection.interrupted
    # The next one starts without the old loss.
    connection.set_busmonitor_state(BusmonitorState.STARTING)
    connection.set_busmonitor_state(BusmonitorState.RUNNING)
    assert not connection.interrupted
