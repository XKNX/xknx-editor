"""Automatic connection after simulated USB and IP discovery."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor

from xknxeditor.app.plugins.connection import controller
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.discovery import DEFAULT_CONTROLLER_IP
from xknxeditor.app.plugins.connection.ip_server import IpServerSettings
from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.connection.xknx_usb import USBDeviceInfo


@pytest.fixture
def plugin(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(controller, "search_usb_interfaces", AsyncMock(return_value=[]))
    monkeypatch.setattr(controller, "scan_addresses", lambda: [])
    monkeypatch.setattr(controller, "search_gateways", AsyncMock(return_value=[]))
    monkeypatch.setattr(controller, "_AUTOSTART_RETRY_SECONDS", 0)
    plugin = cast(Any, object.__new__(ConnectionSession))
    plugin._persist_settings = True
    plugin._use_knx_loop = True
    plugin._usb_target = None
    plugin._log = Mock()
    plugin._scanning = True
    plugin._autostart_retry_done = False
    plugin._retry_on_credentials = False
    plugin._last_interface = None
    plugin._preferred_gateway_ip = None
    plugin._controller_ip = DEFAULT_CONTROLLER_IP
    plugin._multicast_group = "224.0.23.12"
    plugin._selected_gateway = None
    plugin._api = SimpleNamespace(
        connection=SimpleNamespace(
            busmonitor_active=False,
            log_and_tell=lambda log, event, _text, **fields: log(event, **fields),
            dispatch_disconnect_requested=Mock(),
        )
    )
    plugin._state = ConnectionState.DISCONNECTED
    plugin._session = 0
    plugin._operation_open = False
    plugin._connection_type = ConnectionType.TUNNELING
    plugin._save_current_settings = Mock()
    plugin.connect = Mock(wraps=plugin.connect)
    plugin._connect_async = AsyncMock()
    plugin.connect_to_gateway = Mock()
    plugin.pending = []
    plugin._run_async = plugin.pending.append
    return plugin


@pytest.mark.parametrize("found_on_retry", [False, True])
async def test_empty_scan_retries_only_once(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, found_on_retry: bool
) -> None:
    gateway = GatewayDescriptor("192.168.1.100", 3671)
    search = AsyncMock(side_effect=[[], [gateway] if found_on_retry else []])
    monkeypatch.setattr(controller, "search_gateways", search)
    await plugin._scan_async(auto_connect=True)
    assert len(plugin.pending) == 1
    await plugin.pending.pop()
    assert search.await_count == 2
    assert not plugin.pending
    plugin.connect.assert_not_called()
    if found_on_retry:
        plugin.connect_to_gateway.assert_called_once_with(gateway, startup=True)
    else:
        plugin.connect_to_gateway.assert_not_called()
    plugin._log.error.assert_not_called()


async def test_failed_fallback_discovers_gateway_on_retry(
    plugin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = GatewayDescriptor("10.0.0.6", 3671)
    search = AsyncMock(side_effect=[[], [gateway]])
    monkeypatch.setattr(controller, "search_gateways", search)
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    plugin.connect.assert_called_once_with(startup=True)
    assert plugin._state is ConnectionState.CONNECTING
    await plugin.pending.pop(0)
    plugin._state = ConnectionState.ERROR
    assert len(plugin.pending) == 1
    await plugin.pending.pop()
    assert search.await_count == 2
    plugin.connect_to_gateway.assert_called_once_with(gateway, startup=True)
    assert not plugin.pending
    plugin._log.error.assert_not_called()


async def test_a_secured_interface_is_searched_again_and_no_other_taken(
    plugin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = GatewayDescriptor("10.0.0.6", 3671)
    own = GatewayDescriptor("10.0.0.5", 3671, supports_tunnelling=True)
    search = AsyncMock(side_effect=[[other], [other, own]])
    monkeypatch.setattr(controller, "search_gateways", search)
    plugin._last_interface = "10.0.0.5"
    plugin._secured_interfaces = {"10.0.0.5:3671": True}
    await plugin._scan_async(auto_connect=True)
    # Its address is tried, as when nothing was found.
    plugin.connect.assert_called_once_with(startup=True)
    assert plugin._controller_ip == "10.0.0.5"
    plugin.connect_to_gateway.assert_not_called()
    await plugin.pending.pop(0)
    plugin._state = ConnectionState.ERROR
    await plugin.pending.pop()
    plugin.connect_to_gateway.assert_called_once_with(own, startup=True)
    assert not plugin.pending


async def test_fallback_after_routing_tries_the_address(plugin: Any) -> None:
    """Routing opens without any router there, so the repeated search would be skipped."""
    plugin._connection_type = ConnectionType.ROUTING
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    plugin.connect.assert_called_once_with(startup=True)
    assert plugin._connection_type is ConnectionType.TUNNELING
    for pending in plugin.pending:
        pending.close()


@pytest.mark.parametrize(
    "state", [ConnectionState.CONNECTING, ConnectionState.CONNECTED]
)
async def test_fallback_in_progress_or_connected_skips_retry(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, state: ConnectionState
) -> None:
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(controller, "search_gateways", search)
    plugin._last_interface = "192.168.1.100"
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    assert plugin._controller_ip == plugin._last_interface
    await plugin.pending.pop(0)
    plugin._state = state
    await plugin.pending.pop()
    search.assert_awaited_once()
    plugin.connect.assert_called_once_with(startup=True)
    plugin.connect_to_gateway.assert_not_called()
    plugin._log.error.assert_not_called()


async def test_failed_fallback_retries_the_ip_only_once(plugin: Any) -> None:
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    await plugin.pending.pop(0)
    plugin._state = ConnectionState.ERROR
    await plugin.pending.pop()
    await plugin.pending.pop()
    assert plugin.connect.call_count == 2
    assert not plugin.pending
    plugin._log.error.assert_not_called()


@pytest.mark.parametrize("disconnect", [True, False])
async def test_manual_choice_cancels_retry_even_after_a_failed_connect(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, disconnect: bool
) -> None:
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(controller, "search_gateways", search)
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    await plugin.pending.pop(0)
    plugin._state = ConnectionState.ERROR
    if disconnect:
        plugin._api.connection.busmonitor_state = None
        plugin._disconnect_async = AsyncMock()
        plugin.disconnect()
        await plugin.pending.pop()
        plugin._state = ConnectionState.DISCONNECTED
    else:
        plugin.connect()
        await plugin.pending.pop()
        plugin._state = ConnectionState.ERROR
    await plugin.pending.pop()
    search.assert_awaited_once()
    plugin._log.error.assert_not_called()


async def test_missing_usb_never_switches_to_ip(
    plugin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = GatewayDescriptor("192.168.1.100", 3671)
    monkeypatch.setattr(
        controller, "search_gateways", AsyncMock(return_value=[gateway])
    )
    plugin._usb_target = UsbTarget(1, 2, "saved", "USB")
    plugin._last_interface = gateway.ip_addr
    await plugin._scan_async(auto_connect=True)
    assert plugin._gateways == [gateway]
    plugin.connect_to_gateway.assert_not_called()
    plugin.connect.assert_not_called()
    assert not plugin.pending
    plugin._log.error.assert_not_called()


@pytest.mark.parametrize("scanning", [False, True])
async def test_retry_skips_a_new_connection_or_scan(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, scanning: bool
) -> None:
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(controller, "search_gateways", search)
    await plugin._scan_async(auto_connect=True)
    if scanning:
        plugin._scanning = True
    else:
        plugin._state = ConnectionState.CONNECTED
    await plugin.pending.pop()
    search.assert_awaited_once()
    plugin._log.error.assert_not_called()


async def test_startup_selects_only_the_saved_usb_interface(
    plugin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = USBDeviceInfo(1, 2, b"path1", "other", "vendor", "USB")
    saved = USBDeviceInfo(1, 2, b"path2", "saved", "vendor", "USB")
    monkeypatch.setattr(
        controller, "search_usb_interfaces", AsyncMock(return_value=[other, saved])
    )
    plugin._usb_target = UsbTarget.of(saved)
    plugin.connect_to_usb = Mock()
    await plugin._scan_async(auto_connect=True)
    plugin.connect_to_usb.assert_called_once_with(saved, startup=True)
    assert not plugin.pending
    plugin._log.error.assert_not_called()


@pytest.fixture
async def failed_fallback(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    gateway = GatewayDescriptor("10.0.0.6", 3671)
    search = AsyncMock(side_effect=[[], [gateway]])
    monkeypatch.setattr(controller, "search_gateways", search)
    plugin._controller_ip = "10.0.0.5"
    plugin._multicast_group = "224.0.23.12"
    await plugin._scan_async(auto_connect=True)
    await plugin.pending.pop(0)
    plugin._state = ConnectionState.ERROR
    plugin._startup_connect = False
    return search


def _choose_gateway(plugin: Any, source: str) -> None:
    address = "10.0.0.7"
    if source == "settings":
        plugin.set_controller_ip(address)
    elif source == "mcp":
        plugin.configure(address, "224.0.23.12", routing=False)
    else:
        plugin._api.connection.busy_operation = None
        plugin._api.project = SimpleNamespace(
            is_open=True,
            loading=False,
            generation=1,
            revision=1,
            data_secure_stamp=lambda: (1,),
            reading=lambda: contextlib.nullcontext(True),
            backbone_bus_connection=lambda: (
                f"Type=IpTunneling;HostAddress={address};ProtocolType=Udp",
                "Gateway",
            ),
        )
        plugin._use_project_bus = True
        plugin._follow_project_bus_connection()
    assert plugin._controller_ip == address


@pytest.mark.parametrize("source", ["search", "settings", "mcp", "project"])
async def test_gateway_changes_leave_reopen_running_during_an_outage(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0)
    plugin._scanning = False
    plugin._controller_ip = "10.0.0.5"
    plugin._multicast_group = "224.0.23.12"
    plugin._selected_gateway = None
    plugin._disconnect_async = AsyncMock()
    plugin._api.connection.dispatch_link_state = Mock()
    plugin._api.connection.dispatch_disconnected = Mock()
    attempts: list[str] = []

    async def fail(*, reopen: bool) -> None:
        assert reopen
        attempts.append(plugin.controller_ip)
        plugin._state = ConnectionState.ERROR

    plugin._connect_async = fail
    # Each failed attempt yields at sleep(0). Make the change between attempts.
    task = asyncio.create_task(plugin._reopen(plugin._session))
    try:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(attempts) == 2
        if source == "search":
            plugin.scan()
            await plugin.pending.pop()
        else:
            _choose_gateway(plugin, source)
        await asyncio.sleep(0)
        plugin._api.connection.dispatch_disconnected.assert_not_called()
        assert attempts[2] == plugin.controller_ip
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("source", ["settings", "mcp", "project"])
async def test_new_gateway_choice_cancels_retry(
    plugin: Any, failed_fallback: AsyncMock, source: str
) -> None:
    _choose_gateway(plugin, source)
    await plugin.pending.pop()
    failed_fallback.assert_awaited_once()
    plugin.connect_to_gateway.assert_not_called()


async def test_completed_manual_search_cancels_retry(
    plugin: Any, failed_fallback: AsyncMock
) -> None:
    plugin.scan()
    await plugin.pending.pop()
    assert not plugin.scanning
    await plugin.pending.pop()
    assert failed_fallback.await_count == 2
    plugin.connect_to_gateway.assert_not_called()


@pytest.mark.parametrize("succeeds", [True, False])
async def test_manual_search_during_fallback_leaves_the_connect_running(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, succeeds: bool
) -> None:
    service = ConnectionService()
    connected = Mock()
    service.add_connected_listener(connected)
    plugin._api.connection = service
    plugin._api.project = SimpleNamespace(
        is_open=False,
        generation=0,
        data_secure_stamp=lambda: (0,),
        reading=lambda: contextlib.nullcontext(True),
    )
    plugin._controller_ip = "10.0.0.5"
    plugin._ip_settings = IpServerSettings()
    del plugin._connect_async  # Run the real connection, pausing only the network I/O.
    plugin._gateway_description = AsyncMock(return_value=None)
    opening = asyncio.Event()
    finish = asyncio.Event()

    async def start() -> None:
        opening.set()
        await finish.wait()
        if not succeeds:
            raise ConnectionError("gateway unavailable")

    interface = session_module.ObservableKNXIPInterfaceThreaded
    monkeypatch.setattr(interface, "start", AsyncMock(side_effect=start))
    monkeypatch.setattr(interface, "read_max_apdu_length", AsyncMock(return_value=15))
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(controller, "search_gateways", search)
    await plugin._scan_async(auto_connect=True)
    async with asyncio.timeout(60):
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(plugin.pending.pop(0))
            await opening.wait()
            plugin.scan()
            await plugin.pending.pop()
            assert plugin.state is ConnectionState.CONNECTING
            assert service.xknx is None
            connected.assert_not_called()
            assert all(
                call.args[0] != "connected" for call in plugin._log.info.call_args_list
            )
            finish.set()
        await plugin.pending.pop()  # The scheduled retry must leave the result alone.

    assert search.await_count == 2
    assert not plugin.pending
    assert not plugin.scanning
    plugin.connect.assert_called_once_with(startup=True)
    logged = [call.args[0] for call in plugin._log.info.call_args_list]
    if succeeds:
        assert plugin.state is ConnectionState.CONNECTED
        assert service.xknx is not None
        connected.assert_called_once_with()
        assert logged.count("connected") == 1
        plugin._log.error.assert_not_called()
    else:
        assert plugin.state is ConnectionState.ERROR
        assert plugin._error_message == "gateway unavailable"
        assert service.xknx is None
        connected.assert_not_called()
        assert "connected" not in logged
        plugin._log.error.assert_called_once()

        # The user can retry the failed connection once the gateway is reachable.
        monkeypatch.setattr(interface, "start", AsyncMock())
        plugin.connect()
        await plugin.pending.pop()
        assert plugin.state is ConnectionState.CONNECTED
        assert service.xknx is not None
        connected.assert_called_once_with()


async def test_retry_leaves_secure_gateway_waiting_for_credentials(
    plugin: Any, failed_fallback: AsyncMock
) -> None:
    plugin._retry_on_credentials = True
    await plugin.pending.pop()
    failed_fallback.assert_awaited_once()
    plugin.connect_to_gateway.assert_not_called()
    assert plugin._retry_on_credentials
