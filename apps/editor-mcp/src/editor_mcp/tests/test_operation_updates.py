"""Clients that start listening before or during a download see the same queue."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.tests.operation_updates_support import _read, _updated
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tools.operations import OPERATIONS_URI


async def test_operations_resource_without_project_panel(tmp_path: Path) -> None:
    from editor_mcp.server import build_server

    ctx = _build_ctx(tmp_path)
    service = ctx.api.operations
    assert service is not None
    async with (
        Client(build_server(ctx)) as client,
        client.listen(resource_subscriptions=[OPERATIONS_URI]) as updates,
    ):
        assert (await _read(client))["bus_operation"] is None
        with pytest.raises(Exception, match="plug-in comparison is not available"):
            await _data(client, "connection_read_plugin_memory", node_id=1)
        assert ctx.api.connection.begin_operation("recover", "1.1.1")
        service.tick()
        await _updated(updates)
        assert (await _read(client))["bus_operation"]["address"] == "1.1.1"
        ctx.api.connection.end_operation()
        service.tick()
        await _updated(updates)
        assert await _read(client) == await _data(client, "connection_operations")
