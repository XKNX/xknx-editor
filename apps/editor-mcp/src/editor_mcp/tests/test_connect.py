"""MCP connect requests while the editor already has a connection or is changing it."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from xknx.io.connection import ConnectionConfig, ConnectionType

from editor_mcp.server import build_server
from editor_mcp.tests.connection_usb_support import _DEVICE
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection.configured import ConfiguredConnection
from xknxeditor.app.plugins.connection.service import ConnectionState, LinkInfo
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.usb import UsbTarget

_IP = "192.0.2.1"
_OTHER = "192.0.2.2"
_CONNECTED = {"state": "connected", "connected": True, "interrupted": False}


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ConnectionSession, "_load_saved_settings", lambda self: None)
    conn = cast(Any, editor_session(ctx.api))
    conn._run_async = lambda coro: coro.close()
    conn._state = ConnectionState.CONNECTED
    conn._controller_ip = _IP
    conn._usb_devices = [_DEVICE]
    conn._gateways = [
        SimpleNamespace(
            name="Gateway",
            tunnelling_requires_secure=False,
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
    )
    ctx.api.connection.link_info = LinkInfo("Open", _IP, 3671, "IpTunneling", "Udp")
    ctx.live_connection = conn.controller
    return SimpleNamespace(ctx=ctx, conn=conn)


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
    conn = editor.conn
    if tool == "connection_connect_usb":
        conn._usb_target = UsbTarget.of(_DEVICE)
        editor.ctx.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
    async with Client(build_server(editor.ctx)) as client:
        assert await _data(client, tool, **args) == _CONNECTED
        if tool == "connection_connect_usb":
            assert await _data(client, tool) == _CONNECTED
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
    conn = editor.conn
    async with Client(build_server(editor.ctx)) as client:
        if tool == "connection_connect":
            await _data(client, "connection_configure", controller_ip=_OTHER)
        if args.get("ip") == _IP:
            conn._gateways[0].port = 3700
        with pytest.raises(ToolError, match=r"connection_disconnect.*state: connected"):
            await client.call_tool(tool, args)
        if tool == "connection_connect_usb":
            conn._usb_target = UsbTarget.of(_DEVICE)
            editor.ctx.api.connection.link_info = LinkInfo("USB", "", 0, "Usb")
            with pytest.raises(ToolError, match="connection_disconnect"):
                await client.call_tool(tool, {"serial_number": "other"})
    assert conn._session == 0


def _finish_after_start(editor: Any, finish: Callable[[], None]) -> None:
    def run_on_ui(fn: Callable[[], Any]) -> Any:
        result = fn()
        if result == ConnectionState.CONNECTING:
            finish()
        return result

    editor.ctx.run_on_ui = run_on_ui


@pytest.mark.parametrize(
    "state", [ConnectionState.CONNECTING, ConnectionState.DISCONNECTING]
)
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("connection_connect", {}),
        ("connection_connect_gateway", {"ip": _IP}),
        ("connection_connect_configured", {"index": 0}),
        ("connection_connect_usb", {"serial_number": _DEVICE.serial_number}),
    ],
)
async def test_connect_during_startup_or_disconnect(
    editor: Any,
    state: ConnectionState,
    tool: str,
    args: dict[str, Any],
) -> None:
    conn = editor.conn
    conn._state = state
    editor.ctx.api.connection.link_info = None

    def finish() -> None:
        if tool == "connection_connect_usb":
            conn._usb_target = UsbTarget.of(_DEVICE)
        editor.ctx.api.connection.link_info = conn._link_info()
        conn._state = ConnectionState.CONNECTED

    _finish_after_start(editor, finish)
    async with Client(build_server(editor.ctx)) as client:
        if state == ConnectionState.DISCONNECTING:
            with pytest.raises(
                ToolError,
                match=r"wait until disconnected .*connection_status.*state: disconnecting",
            ):
                await client.call_tool(tool, args)
            assert conn.state == state
        else:
            assert await _data(client, tool, **args) == _CONNECTED
    assert conn._session == 0


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (ConnectionState.ERROR, r"connect failed .*state: error"),
        (ConnectionState.CONNECTED, r"connection_disconnect.*state: connected"),
        (ConnectionState.CONNECTING, r"connect failed .*state: connecting"),
    ],
)
async def test_startup_failure_different_gateway_or_timeout(
    editor: Any, outcome: ConnectionState, message: str
) -> None:
    conn = editor.conn
    conn._state = ConnectionState.CONNECTING
    editor.ctx.api.connection.link_info = None

    def finish() -> None:
        if outcome == ConnectionState.CONNECTED:
            editor.ctx.api.connection.link_info = LinkInfo(
                "Other", _OTHER, 3671, "IpTunneling", "Udp"
            )
        conn._state = outcome

    _finish_after_start(editor, finish)
    timeout = 0 if outcome == ConnectionState.CONNECTING else 1
    async with Client(build_server(editor.ctx)) as client:
        with pytest.raises(ToolError, match=message):
            await client.call_tool("connection_connect", {"timeout": timeout})
    assert conn.state == outcome
    assert conn._session == 0


@pytest.mark.parametrize("active", ["usb", "routing", "tunneling"])
async def test_connect_after_configuring_a_different_link(
    editor: Any, active: str
) -> None:
    conn = editor.conn
    if active == "usb":
        conn._usb_target = UsbTarget.of(_DEVICE)
    elif active == "routing":
        conn._connection_type = ConnectionType.ROUTING
    link = editor.ctx.api.connection.link_info = conn._link_info()
    async with Client(build_server(editor.ctx)) as client:
        assert await _data(client, "connection_connect") == _CONNECTED
        await _data(
            client,
            "connection_configure",
            controller_ip=_IP if active != "usb" else _OTHER,
            connection_type="tunneling_tcp" if active == "tunneling" else "tunneling",
        )
        with pytest.raises(ToolError, match="disconnect first"):
            await client.call_tool("connection_connect", {})
    assert editor.ctx.api.connection.link_info == link
    if active == "usb":
        assert conn.usb_target == UsbTarget.of(_DEVICE)


@pytest.mark.parametrize("transport", ["tunneling_tcp", "routing"])
async def test_gateway_refuses_a_different_transport(
    editor: Any, transport: str
) -> None:
    async with Client(build_server(editor.ctx)) as client:
        assert (
            await _data(
                client,
                "connection_connect_gateway",
                ip=_IP,
                connection_type="tunneling",
            )
            == _CONNECTED
        )
        with pytest.raises(ToolError, match="disconnect first"):
            await client.call_tool(
                "connection_connect_gateway", {"ip": _IP, "connection_type": transport}
            )


async def test_routing_needs_a_known_gateway(editor: Any) -> None:
    conn = editor.conn
    conn._connection_type = ConnectionType.ROUTING
    editor.ctx.api.connection.link_info = conn._link_info()
    async with Client(build_server(editor.ctx)) as client:
        with pytest.raises(ToolError, match="disconnect first"):
            await client.call_tool("connection_connect_gateway", {"ip": _IP})
        conn._gateway_info = conn._gateways[0]
        assert (
            await _data(
                client, "connection_connect_gateway", ip=_IP, connection_type="routing"
            )
            == _CONNECTED
        )
        with pytest.raises(ToolError, match="disconnect first"):
            await client.call_tool(
                "connection_connect_gateway",
                {"ip": _IP, "connection_type": "tunneling"},
            )


async def test_configured_connection_checks_the_protocol(editor: Any) -> None:
    conn = editor.conn
    conn._configured = (ConfiguredConnection("TCP", _IP, protocol="Tcp"),)
    async with Client(build_server(editor.ctx)) as client:
        with pytest.raises(ToolError, match="disconnect first"):
            await client.call_tool("connection_connect_configured", {"index": 0})


async def test_auto_reuses_tcp_after_gateway_disappears_from_scan(editor: Any) -> None:
    conn = editor.conn
    conn._gateways[0].supports_tunnelling_tcp = True
    conn._connection_type = conn.tunnel_type_of(conn.configured_connections[0])
    editor.ctx.api.connection.link_info = conn._link_info()
    assert editor.ctx.api.connection.link_info.protocol == "Tcp"
    conn._gateways = []
    async with Client(build_server(editor.ctx)) as client:
        assert (
            await _data(client, "connection_connect_configured", index=0) == _CONNECTED
        )
    assert conn._session == 0


async def test_configured_tunnel_reuses_secure_link_despite_stale_scan(
    editor: Any,
) -> None:
    conn = editor.conn
    conn._configured = (ConfiguredConnection("TCP", _IP, protocol="Tcp"),)
    conn._connection_type = ConnectionType.TUNNELING_TCP
    conn._config = ConnectionConfig(
        connection_type=ConnectionType.TUNNELING_TCP_SECURE, gateway_ip=_IP
    )
    conn._gateway_info = SimpleNamespace(
        name="Gateway", tunnelling_requires_secure=True
    )
    editor.ctx.api.connection.link_info = conn._link_info()
    assert conn._gateways[0].tunnelling_requires_secure is False
    async with Client(build_server(editor.ctx)) as client:
        assert (
            await _data(client, "connection_connect_configured", index=0) == _CONNECTED
        )
    assert conn._session == 0


async def test_configure_replaces_saved_usb_while_disconnected(
    editor: Any,
) -> None:
    conn = editor.conn
    conn._state = ConnectionState.DISCONNECTED
    editor.ctx.api.connection.link_info = None
    conn._usb_target = UsbTarget.of(_DEVICE)
    conn._save_current_settings()
    assert app_settings.load_settings("connection")["usb_interface"] is not None
    async with Client(build_server(editor.ctx)) as client:
        result = await _data(client, "connection_configure", controller_ip=_OTHER)
    assert result["connection_type"] == "tunneling"
    assert conn.usb_target is None
    stored = app_settings.load_settings("connection")
    assert stored["controller_ip"] == _OTHER
    assert stored["usb_interface"] is None


@pytest.mark.parametrize(
    ("args", "connection_type"),
    [
        ({"controller_ip": "", "routing": True}, ConnectionType.ROUTING),
        (
            {"controller_ip": "", "connection_type": "routing"},
            ConnectionType.ROUTING,
        ),
        ({"controller_ip": _OTHER}, ConnectionType.TUNNELING),
        (
            {"controller_ip": _OTHER, "connection_type": "tunneling_tcp"},
            ConnectionType.TUNNELING_TCP,
        ),
    ],
)
async def test_connect_opens_the_configured_transport(
    editor: Any, args: dict[str, Any], connection_type: ConnectionType
) -> None:
    conn = editor.conn
    conn._state = ConnectionState.DISCONNECTED
    # Routing needs no gateway address.
    conn._controller_ip = ""
    editor.ctx.api.connection.link_info = None
    opened: list[ConnectionType] = []

    def open_connection(coro: Any) -> None:
        coro.close()
        opened.append(conn._connection_config(None).connection_type)
        conn._state = ConnectionState.CONNECTED

    conn._run_async = open_connection
    async with Client(build_server(editor.ctx)) as client:
        await _data(client, "connection_configure", **args)
        assert await _data(client, "connection_connect") == _CONNECTED
    assert opened == [connection_type]


async def test_retry_and_disconnect_configured_connection(editor: Any) -> None:
    conn = editor.conn
    conn._state = ConnectionState.DISCONNECTED
    editor.ctx.api.connection.link_info = None
    attempts: list[str] = []

    def finish(coro: Any) -> None:
        coro.close()
        if conn.state == ConnectionState.DISCONNECTING:
            conn._state = ConnectionState.DISCONNECTED
            return
        conn._attempt = conn._current_attempt()
        attempts.append(conn.controller_ip)
        conn._state = (
            ConnectionState.ERROR if len(attempts) == 1 else ConnectionState.CONNECTED
        )

    conn._run_async = finish
    async with Client(build_server(editor.ctx)) as client:
        with pytest.raises(ToolError, match="connect failed"):
            await client.call_tool("connection_connect_configured", {"name": "Other"})
        assert await _data(client, "connection_retry") == _CONNECTED
        result = await _data(client, "connection_disconnect")
    assert result["state"] == "disconnected"
    assert attempts == [f"{_IP}:3700"] * 2


async def test_only_starting_a_connection_requires_the_editor(editor: Any) -> None:
    async with Client(build_server(editor.ctx)) as client:
        editor.ctx.live_connection = None
        assert await _data(client, "connection_connect_gateway", ip=_IP) == _CONNECTED
        editor.conn._state = ConnectionState.DISCONNECTED
        with pytest.raises(
            ToolError, match="Opening or changing a live connection requires the editor"
        ):
            await client.call_tool("connection_connect_gateway", {"ip": _IP})
    assert editor.conn._session == 0


def test_connection_follows_the_live_controller(editor: Any) -> None:
    plugin = editor.conn
    assert editor.ctx.connection is plugin.controller
    editor.ctx.live_connection = None
    session = editor.ctx.connection
    assert session is not plugin.controller
    assert editor.ctx.connection is session
    editor.ctx.live_connection = plugin.controller
    assert editor.ctx.connection is plugin.controller


def test_connect_without_a_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = ConnectionSession(_build_ctx(tmp_path).api)
    monkeypatch.setattr(session, "_run_async", lambda coro: coro.close())
    configured = ConfiguredConnection("Gateway", _IP)
    session.controller.configure(_IP, "", False)
    session.controller.connect(
        connection_type=ConnectionType.TUNNELING_TCP,
        startup=True,
        configured=configured,
    )
    assert session.controller.state == ConnectionState.CONNECTING
    assert session.transport == ConnectionType.TUNNELING_TCP
    assert session._startup_connect
    assert session._current_attempt().configured == configured


async def test_scan_requires_a_loop_before_marking_it_busy(tmp_path: Path) -> None:
    # The session was created without a loop, even though its caller now has one.
    session = ConnectionSession(_build_ctx(tmp_path).api)
    controller = session.controller
    before = controller.discovery_context
    with pytest.raises(RuntimeError, match="requires a running event loop"):
        controller.scan()
    assert not controller.scanning
    assert controller.discovery_context == before

    controller.configure("192.0.2.1", "", False)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="requires a running event loop"):
            controller.maybe_probe_manual(editing=False)
