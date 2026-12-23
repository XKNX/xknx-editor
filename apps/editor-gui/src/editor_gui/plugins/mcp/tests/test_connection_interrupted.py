"""A connection that is lost while it is open: ``connected`` stays true, ``interrupted`` tells."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import Client

from editor_gui.plugins.connection.service import ConnectionState
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.recover.service import RecoverService

from .test_connection_usb import _UsbConnection
from .test_server import _build_ctx, _data


async def _reported(client: Client[Any]) -> tuple[bool, bool, bool]:
    status = await _data(client, "connection_status")
    overview = (await _data(client, "status"))["connection"]
    recover = await _data(client, "recover_status")
    # The meaning of ``connected`` and ``state`` does not change.
    assert status["state"] == overview["state"]
    assert status["connected"] == overview["connected"]
    return status["interrupted"], overview["interrupted"], recover["interrupted"]


async def test_every_status_tool_reports_it(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    conn: Any = _UsbConnection()
    ctx.connection_plugin = conn
    ctx.api.connection = conn.service
    ctx.recover = RecoverService(ctx.api)
    async with Client(build_server(ctx)) as client:
        assert await _reported(client) == (False, False, False)
        result = await _data(client, "connection_connect_usb", timeout=1)
        assert result == {"state": "connected", "connected": True, "interrupted": False}
        conn.service.dispatch_link_state(False)
        assert await _reported(client) == (True, True, True)
        assert (await _data(client, "connection_status"))["connected"]
        conn.service.dispatch_link_state(True)
        assert await _reported(client) == (False, False, False)
        # Closed while it is lost: nothing is open that could be interrupted.
        conn.service.dispatch_link_state(False)
        conn.service.state = ConnectionState.DISCONNECTED
        assert await _reported(client) == (False, False, False)


async def test_reusing_a_lost_connection_tells(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    conn: Any = _UsbConnection()
    conn.matches_settings = lambda: True
    ctx.connection_plugin = conn
    ctx.api.connection = conn.service
    conn.service.state = ConnectionState.CONNECTED
    conn.service.dispatch_link_state(False)
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "connection_connect", timeout=1)
    assert result == {"state": "connected", "connected": True, "interrupted": True}
