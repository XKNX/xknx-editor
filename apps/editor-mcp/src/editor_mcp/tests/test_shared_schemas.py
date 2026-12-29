"""The tests derive the tools' schemas once per process (see conftest.py)."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.tools import function_tool
from fastmcp.tools.function_parsing import ParsedFunction

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _all_tools_ctx


async def _tools(server: FastMCP) -> dict[str, Any]:
    return {
        tool.name: tool.model_dump(mode="json", exclude={"fn"})
        for tool in await server.list_tools(run_middleware=False)
    }


async def test_a_server_has_the_schemas_fastmcp_derives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_server(_all_tools_ctx(tmp_path))
    server = build_server(_all_tools_ctx(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(function_tool, "ParsedFunction", ParsedFunction)
        real = build_server(_all_tools_ctx(tmp_path))
    assert await _tools(server) == await _tools(real)


async def test_every_server_has_schemas_of_its_own(tmp_path: Path) -> None:
    first = build_server(_all_tools_ctx(tmp_path))
    for tool in await first.list_tools(run_middleware=False):
        tool.parameters.clear()
    second = build_server(_all_tools_ctx(tmp_path))
    assert all(
        tool.parameters for tool in await second.list_tools(run_middleware=False)
    )
