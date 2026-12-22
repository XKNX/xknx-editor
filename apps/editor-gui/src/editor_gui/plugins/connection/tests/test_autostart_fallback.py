"""Automatic connection after simulated USB and IP discovery."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from xknx.io.gateway_scanner import GatewayDescriptor

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.discovery import DEFAULT_CONTROLLER_IP
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from editor_gui.plugins.connection.usb import UsbTarget


@pytest.fixture
def plugin(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(
        plugin_module, "search_usb_interfaces", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(plugin_module, "scan_addresses", lambda: [])
    monkeypatch.setattr(plugin_module, "search_gateways", AsyncMock(return_value=[]))
    monkeypatch.setattr(plugin_module, "_AUTOSTART_RETRY_SECONDS", 0)
    plugin = cast(Any, object.__new__(ConnectionPlugin))
    plugin._usb_target = None
    plugin._log = Mock()
    plugin._state = ConnectionState.DISCONNECTED
    plugin._scanning = True
    plugin._autostart_retry_done = False
    plugin._preferred_gateway_ip = None
    plugin._controller_ip = DEFAULT_CONTROLLER_IP
    plugin._api = SimpleNamespace(connection=SimpleNamespace(busmonitor_active=False))
    plugin.connect = Mock()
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
    monkeypatch.setattr(plugin_module, "search_gateways", search)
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


@pytest.mark.parametrize("preferred", [None, "192.168.1.100"])
async def test_fallback_connecting_skips_retry(
    plugin: Any, preferred: str | None
) -> None:
    plugin._preferred_gateway_ip = preferred
    plugin._controller_ip = "10.0.0.5"
    plugin.connect.side_effect = lambda **_: setattr(
        plugin, "_state", ConnectionState.CONNECTING
    )
    await plugin._scan_async(auto_connect=True)
    plugin.connect.assert_called_once_with(startup=True)
    assert plugin._controller_ip == (preferred or "10.0.0.5")
    assert not plugin.pending
    plugin._log.error.assert_not_called()


async def test_retry_can_try_the_ip_again_if_still_disconnected(plugin: Any) -> None:
    plugin._controller_ip = "10.0.0.5"
    await plugin._scan_async(auto_connect=True)
    await plugin.pending.pop()
    assert plugin.connect.call_count == 2
    assert not plugin.pending
    plugin._log.error.assert_not_called()


async def test_missing_usb_never_switches_to_ip(
    plugin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = GatewayDescriptor("192.168.1.100", 3671)
    monkeypatch.setattr(
        plugin_module, "search_gateways", AsyncMock(return_value=[gateway])
    )
    plugin._usb_target = UsbTarget(1, 2, "saved", "USB")
    plugin._preferred_gateway_ip = gateway.ip_addr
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
    monkeypatch.setattr(plugin_module, "search_gateways", search)
    await plugin._scan_async(auto_connect=True)
    if scanning:
        plugin._scanning = True
    else:
        plugin._state = ConnectionState.CONNECTED
    await plugin.pending.pop()
    search.assert_awaited_once()
    plugin._log.error.assert_not_called()
