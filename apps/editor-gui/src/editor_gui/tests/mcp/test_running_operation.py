"""An MCP client does not cut a running download off by closing its connection, unless it says
so."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.connection.tests.downloading_editor import (
    DownloadingEditor,
    downloading_editor,
)
from xknxeditor.app.plugins.connection.service import ConnectionState

_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("connection_disconnect", {}),
    ("connection_switch_type", {"connection_type": "tunneling_tcp"}),
]


@pytest.fixture
def editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DownloadingEditor]:
    yield from downloading_editor(tmp_path, monkeypatch)


def _server(tmp_path: Path, editor: DownloadingEditor) -> Any:
    editor.plugin._gateway_info = SimpleNamespace(
        supports_tunnelling=True, supports_tunnelling_tcp=True, supports_routing=False
    )
    ctx = _build_ctx(tmp_path)
    ctx.live_connection = editor.plugin.controller
    ctx.api.connection = editor.service
    return build_server(ctx)


@pytest.mark.parametrize(("tool", "arguments"), _CALLS)
async def test_the_tool_leaves_a_running_download_alone(
    tmp_path: Path,
    editor: DownloadingEditor,
    tool: str,
    arguments: dict[str, Any],
) -> None:
    download = editor.download()
    async with Client(_server(tmp_path, editor)) as client:
        with pytest.raises(ToolError, match=r"1\.1\.9.*interrupt_operation=true"):
            await client.call_tool(tool, arguments)
        editor.settle()
        assert editor.plugin.connected
        editor.assert_loaded(download)
        # Without one it does what it says.
        await _data(client, tool, **arguments)
    editor.wait_until(lambda: editor.device.closed)


@pytest.mark.parametrize(("tool", "arguments"), _CALLS)
async def test_the_client_can_interrupt_it(
    tmp_path: Path,
    editor: DownloadingEditor,
    tool: str,
    arguments: dict[str, Any],
) -> None:
    download = editor.download()
    async with Client(_server(tmp_path, editor)) as client:
        result = await _data(client, tool, **arguments, interrupt_operation=True)
    assert result["state"] in (
        ConnectionState.DISCONNECTING.value,
        ConnectionState.DISCONNECTED.value,
        ConnectionState.CONNECTED.value,
    )
    editor.assert_cut_off(download)
