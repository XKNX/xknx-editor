"""MCP connect requests while the editor already has a connection or is changing it."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.connection.configured import ConfiguredConnection
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.service import ConnectionState, LinkInfo
from editor_gui.plugins.connection.usb import UsbTarget
from editor_gui.plugins.mcp.server import build_server

from .test_connection_usb import _DEVICE
from .test_server import _build_ctx, _data

_IP = "192.0.2.1"
_OTHER = "192.0.2.2"
_CONNECTED = {"state": "connected", "connected": True}


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ConnectionPlugin, "_load_saved_settings", lambda self: None)
    conn = cast(Any, ConnectionPlugin(ctx.api))
    conn._save_current_settings = lambda: None
    conn._run_async = lambda coro: coro.close()
    conn._state = ConnectionState.CONNECTED
    conn._controller_ip = _IP
    conn._usb_devices = [_DEVICE]
    conn._gateways = [
        SimpleNamespace(
            ip_addr=ip,
            port=3671,
            supports_tunnelling_tcp=False,
            supports_tunnelling=True,
        )
        for ip in (_IP, _OTHER)
    ]
    conn._configured = (
        ConfiguredConnection("Open", _IP),
        ConfiguredConnection("Other", _IP, 3700),
        ConfiguredConnection("TCP", _IP, protocol="Tcp"),
    )
    ctx.api.connection.link_info = LinkInfo("Open", _IP, 3671, "IpTunneling", "Udp")
    ctx.connection_plugin = conn
    return ctx


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("connection_connect", {}),
        ("connection_connect_gateway", {"ip": _IP}),
        ("connection_connect_configured", {"name": "Open"}),
        ("connection_connect_usb", {"serial_number": _DEVICE.serial_number}),
    ],
)
async def test_repeat_connect_keeps_the_open_interface(
    editor: Any, tool: str, args: dict[str, Any]
) -> None:
    conn = editor.connection_plugin
    if tool == "connection_connect_usb":
        conn._usb_target = UsbTarget.of(_DEVICE)
        editor.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
    async with Client(build_server(editor)) as client:
        assert await _data(client, tool, **args) == _CONNECTED
        if tool == "connection_connect_usb":
            assert await _data(client, tool) == _CONNECTED
            with pytest.raises(ToolError, match="connection_disconnect"):
                await client.call_tool(tool, {"local_device": True})
        assert await _data(client, "connection_connect") == _CONNECTED
    assert conn._session == 0


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("connection_connect", {}),
        ("connection_connect_gateway", {"ip": _OTHER}),
        ("connection_connect_gateway", {"ip": _IP}),
        ("connection_connect_configured", {"name": "Other"}),
        ("connection_connect_usb", {"serial_number": _DEVICE.serial_number}),
    ],
)
async def test_connect_refuses_a_different_target(
    editor: Any, tool: str, args: dict[str, Any]
) -> None:
    conn = editor.connection_plugin
    async with Client(build_server(editor)) as client:
        if tool == "connection_connect":
            conn.configure(_OTHER, "", False)  # Next target differs from the open link.
        if args.get("ip") == _IP:
            conn._gateways[0].port = 3700
        with pytest.raises(ToolError, match=r"connection_disconnect.*state: connected"):
            await client.call_tool(tool, args)
        if tool == "connection_connect_usb":
            conn._usb_target = UsbTarget.of(_DEVICE)
            editor.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
            with pytest.raises(ToolError, match="connection_disconnect"):
                await client.call_tool(tool, {"serial_number": "other"})
    assert conn._session == 0


async def test_repeat_connect_respects_requested_transport(editor: Any) -> None:
    editor.api.connection.link_info = LinkInfo("Open", _IP, 3671, "IpTunneling", "Udp")
    async with Client(build_server(editor)) as client:
        with pytest.raises(ToolError, match="connection_disconnect"):
            await client.call_tool("connection_connect_configured", {"name": "TCP"})
        for transport in ("routing", "tunneling_tcp"):
            with pytest.raises(ToolError, match="connection_disconnect"):
                await client.call_tool(
                    "connection_connect_gateway",
                    {"ip": _IP, "connection_type": transport},
                )
        assert (
            await _data(
                client,
                "connection_connect_gateway",
                ip=_IP,
                connection_type="tunneling",
            )
            == _CONNECTED
        )


async def test_repeat_routing_connect_uses_the_open_gateway(editor: Any) -> None:
    conn = editor.connection_plugin
    conn._gateway_info = conn._gateways[0]
    editor.api.connection.link_info = LinkInfo("Open", "224.0.23.12", 3671, "IpRouting")
    async with Client(build_server(editor)) as client:
        assert (
            await _data(
                client, "connection_connect_gateway", ip=_IP, connection_type="routing"
            )
            == _CONNECTED
        )
        with pytest.raises(ToolError, match="connection_disconnect"):
            await client.call_tool("connection_connect_gateway", {"ip": _OTHER})
        with pytest.raises(ToolError, match="connection_disconnect"):
            await client.call_tool(
                "connection_connect_gateway",
                {"ip": _IP, "connection_type": "tunneling"},
            )


@pytest.mark.parametrize(
    ("usb", "address", "transport"),
    [
        (True, _OTHER, ""),
        (False, _IP, "tunneling_tcp"),
        (False, _OTHER, "tunneling"),
    ],
    ids=["usb-to-ip", "udp-to-tcp", "other-host"],
)
async def test_configure_refuses_to_change_an_active_connection(
    editor: Any, usb: bool, address: str, transport: str
) -> None:
    conn = editor.connection_plugin
    if usb:
        conn._usb_target = UsbTarget.of(_DEVICE)
        editor.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
    async with Client(build_server(editor)) as client:
        with pytest.raises(ToolError, match=r"disconnect first .*state: connected"):
            await _data(
                client,
                "connection_configure",
                controller_ip=address,
                connection_type=transport,
            )
        assert conn.controller_ip == _IP
        assert conn.connection_type == ("usb" if usb else "tunneling")
        assert await _data(client, "connection_connect") == _CONNECTED


@pytest.mark.parametrize(
    "state", [ConnectionState.CONNECTING, ConnectionState.DISCONNECTING]
)
async def test_configure_refuses_a_change_during_transition(
    editor: Any, state: ConnectionState
) -> None:
    conn = editor.connection_plugin
    conn._state = state
    async with Client(build_server(editor)) as client:
        with pytest.raises(
            ToolError, match=rf"disconnect first .*state: {state.value}"
        ):
            await _data(client, "connection_configure", controller_ip=_OTHER)
    assert conn.controller_ip == _IP


async def test_same_configuration_is_allowed(editor: Any) -> None:
    async with Client(build_server(editor)) as client:
        result = await _data(
            client,
            "connection_configure",
            controller_ip=f" {_IP} ",
            connection_type="tunneling",
        )
        assert result["status"] == "configured"
        assert await _data(client, "connection_connect") == _CONNECTED


async def test_usb_without_serial_reuses_the_open_interface_after_rescan(
    editor: Any,
) -> None:
    conn = editor.connection_plugin
    conn._usb_target = UsbTarget.of(_DEVICE)
    conn._usb_devices = []
    editor.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
    async with Client(build_server(editor)) as client:
        assert await _data(client, "connection_connect_usb") == _CONNECTED
    assert conn._session == 0
