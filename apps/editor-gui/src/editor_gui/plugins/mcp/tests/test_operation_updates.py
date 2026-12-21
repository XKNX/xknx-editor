"""Clients that start listening before or during a download see the same queue."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastmcp import Client
from mcp.client.subscriptions import ResourceUpdated, Subscription

from editor_gui.plugins.mcp.tools.operations import OPERATIONS_URI

from .test_operations import _item, _setup
from .test_server import _data


async def _updated(stream: Subscription) -> None:
    assert await asyncio.wait_for(anext(stream), 3) == ResourceUpdated(
        uri=OPERATIONS_URI
    )


async def _read(client: Client) -> dict[str, Any]:
    content = await client.read_resource(OPERATIONS_URI)
    return json.loads(content[0].text)


async def test_live_operations(tmp_path: Path) -> None:
    ctx, server, plugin, started = _setup(tmp_path)
    queue = plugin.program_queue
    async with (
        Client(server) as first,
        first.listen(resource_subscriptions=[OPERATIONS_URI]) as updates,
    ):
        queue.enqueue(_item(1, "1.1.1", origin="MCP"))
        plugin.tick_program_queue()
        await _updated(updates)
        queue.enqueue(_item(2, "1.1.2"))
        plugin.tick_program_queue()
        await _updated(updates)
        async with (
            Client(server) as late,
            late.listen(resource_subscriptions=[OPERATIONS_URI]) as more,
        ):
            state = await _data(first, "connection_operations")
            assert state["active"][0]["origin"] == "MCP"
            assert state["active"][1]["state"] == "waiting"
            assert await _read(late) == state
            ctx.api.connection._on_program_progress(2, 5)
            plugin.tick_program_queue()
            await _updated(updates)
            await _updated(more)
            ctx.api.connection._on_memory_progress(700, 900)
            plugin.tick_program_queue()
            await _updated(more)
            entry = (await _read(late))["active"][0]
            assert entry["progress"] == [2, 5]
            assert entry["progress_bytes"] == [700, 900]
            started[1].set_result(None)
            plugin.tick_program_queue()
            await _updated(more)
            state = await _read(late)
            assert state["history"][0]["state"] == "finished"
            assert state["active"][0]["device_address"] == "1.1.2"
    assert not queue._listeners  # pyright: ignore[reportPrivateUsage]


async def test_stop_with_an_open_http_subscription(tmp_path: Path) -> None:
    from editor_gui.plugins.mcp.plugin import McpServerPlugin
    from editor_gui.plugins.project.plugin import ProjectPlugin

    from .test_plugin_lifecycle import _wait
    from .test_server import _build_ctx

    ctx = _build_ctx(tmp_path)
    project = ProjectPlugin(ctx.api)
    plugin = McpServerPlugin(
        ctx.api, ctx.run_on_ui, ctx.connection_plugin, ctx.monitor, ctx.keyring, project
    )

    def started() -> bool:
        server = plugin._server  # pyright: ignore[reportPrivateUsage]
        return server is not None and server.started

    try:
        plugin.start("127.0.0.1", 0)
        await asyncio.to_thread(_wait, started)
        server = plugin._server  # pyright: ignore[reportPrivateUsage]
        assert server is not None
        port = server.config.port
        url = f"http://127.0.0.1:{port}/mcp"
        async with (
            Client(url) as first,
            first.listen(resource_subscriptions=[OPERATIONS_URI]) as updates,
        ):
            assert ctx.api.connection.begin_operation("recover", "1.1.1")
            project.tick_program_queue()
            await _updated(updates)
            await asyncio.wait_for(asyncio.to_thread(plugin.stop), 3)
            assert not plugin.is_running
            assert await asyncio.wait_for(anext(updates, None), 1) is None
        plugin.start("127.0.0.1", port)
        await asyncio.to_thread(_wait, started)
        async with Client(url) as second:
            assert (await _read(second))["bus_operation"]["address"] == "1.1.1"
    finally:
        await asyncio.to_thread(plugin.stop)
