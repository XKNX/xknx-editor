"""An MCP client sees that the first start's question is open, and answers it."""

from pathlib import Path
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui import settings as app_settings
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.mcp.server import build_server

from .test_server import _build_ctx, _data

_TOOL = "connection_answer_startup_question"


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """An editor on its first start, with the question open."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    ctx = _build_ctx(tmp_path)
    conn = cast(Any, ConnectionPlugin(ctx.api))
    conn.scans = []
    conn.scan = lambda auto_connect=False: conn.scans.append(
        (auto_connect, ctx.api.connection.block_bus_writes)
    )
    conn.autostart()
    ctx.connection_plugin = conn
    return ctx


@pytest.mark.parametrize(
    ("args", "scans", "blocked"),
    [
        ({"connect": True}, [(True, False)], False),
        ({"connect": True, "block_bus_writes": True}, [(True, True)], True),
        ({"connect": False, "block_bus_writes": False}, [], False),
    ],
)
async def test_the_question_is_seen_and_answered(
    editor: Any, args: dict[str, Any], scans: list[Any], blocked: bool
) -> None:
    conn = editor.connection_plugin
    async with Client(build_server(editor)) as client:
        assert (await _data(client, "connection_status"))["startup_question"] is True
        assert conn.scans == []
        assert await _data(client, _TOOL, **args) == {
            "connect_at_startup": args["connect"],
            "block_bus_writes": blocked,
            "state": "disconnected",
        }
        assert conn.scans == scans
        assert (await _data(client, "connection_status"))["startup_question"] is False
        with pytest.raises(ToolError, match="not open"):
            await client.call_tool(_TOOL, args)
    stored = app_settings.load_settings("connection")
    assert stored["connect_at_startup"] is args["connect"]
    assert stored["block_bus_writes"] is blocked


async def test_it_cannot_turn_block_bus_writes_off(editor: Any) -> None:
    conn = editor.connection_plugin
    conn.block_bus_writes_this_start()
    async with Client(build_server(editor)) as client:
        with pytest.raises(ToolError, match="only the user"):
            await client.call_tool(_TOOL, {"connect": True, "block_bus_writes": False})
        assert conn.startup_question_open
        assert conn.scans == []
        answered = await _data(client, _TOOL, connect=True)
    assert answered["block_bus_writes"] is True
    assert conn.scans == [(True, True)]
    # Kept on by the command line, it is not stored.
    assert app_settings.load_settings("connection")["block_bus_writes"] is False


async def test_it_cannot_undo_the_users_tick_in_the_open_dialog(editor: Any) -> None:
    editor.connection_plugin._startup_question_block = True
    async with Client(build_server(editor)) as client:
        with pytest.raises(ToolError, match="only the user"):
            await client.call_tool(_TOOL, {"connect": True, "block_bus_writes": False})
        assert (await _data(client, _TOOL, connect=True))["block_bus_writes"] is True


async def test_without_a_question_there_is_nothing_to_answer(editor: Any) -> None:
    editor.connection_plugin.skip_startup_connect = True
    async with Client(build_server(editor)) as client:
        assert (await _data(client, "connection_status"))["startup_question"] is False
        with pytest.raises(ToolError, match="not open"):
            await client.call_tool(_TOOL, {"connect": True})
