"""An MCP client sees that the first start's question is open, and answers it with settings_set."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.settings_model import SettingsModel, SettingsPage


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """An editor on its first start, with the question open."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    ctx = _build_ctx(tmp_path)
    conn = cast(Any, editor_session(ctx.api))
    conn.scans = []
    conn.scan = lambda auto_connect=False: conn.scans.append(auto_connect)
    conn.autostart()
    ctx.live_connection = conn.controller
    window = ConnectionPlugin(conn)
    ctx.settings = SettingsModel(
        lambda: [SettingsPage("connection", lambda: "Connection", window.settings())]
    )
    return SimpleNamespace(ctx=ctx, conn=conn)


@pytest.mark.parametrize("connect", [True, False])
async def test_the_question_is_seen_and_answered_with_the_setting(
    editor: Any, connect: bool
) -> None:
    conn = editor.conn
    async with Client(build_server(editor.ctx)) as client:
        assert (await _data(client, "connection_status"))["startup_question"] is True
        await _data(client, "settings_set", key="block_bus_writes", value=True)
        # Another setting does not answer it.
        assert (await _data(client, "connection_status"))["startup_question"] is True
        await _data(client, "settings_set", key="connect_at_startup", value=connect)
        assert (await _data(client, "connection_status"))["startup_question"] is False
    assert conn.scans == []
    assert editor.ctx.api.connection.block_bus_writes is True
    stored = app_settings.load_settings("connection")
    assert stored["connect_at_startup"] is connect
    assert stored["block_bus_writes"] is True


async def test_no_connect_shows_no_question(editor: Any) -> None:
    editor.conn.skip_startup_connect = True
    async with Client(build_server(editor.ctx)) as client:
        assert (await _data(client, "connection_status"))["startup_question"] is False
