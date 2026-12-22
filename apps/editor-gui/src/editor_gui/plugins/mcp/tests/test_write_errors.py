"""A project file that cannot be written: the MCP client gets the message the user sees."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from .test_server import _build, _data


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps an open file in its place")
async def test_change_that_cannot_be_written(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        path.unlink()
        with pytest.raises(ToolError) as caught:
            await client.call_tool("project_create_group_address", {"address": "1/1/1"})
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "create_group_address", "params": {"address": "1/1/1"}}],
        )
    for text in (str(caught.value), batch["results"][0]["error"]):
        assert f"the project file {path} was renamed, moved or deleted" in text
        assert "File > Save As…" in text
        assert "SQL" not in text
    assert project.is_open


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)
async def test_write_protected_project_is_told_on_opening(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        assert (await _data(client, "project_status"))["read_only"] is None
        project.close()
        path.chmod(0o444)
        opened = await _data(client, "project_open", path=str(path))
        status = await _data(client, "project_status")
    assert "is write-protected" in opened["read_only"]
    assert status["read_only"] == opened["read_only"]
