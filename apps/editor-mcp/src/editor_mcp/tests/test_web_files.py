"""MCP tools for the browser UI's file folder: listed and deleted as the file dialogs do."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx


async def test_only_in_the_browser_ui(tmp_path: Path) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        with pytest.raises(Exception, match="only in the browser UI"):
            await client.call_tool("web_files_list", {})
        with pytest.raises(Exception, match="only in the browser UI"):
            await client.call_tool("web_file_delete", {"name": "Haus.xknx"})
