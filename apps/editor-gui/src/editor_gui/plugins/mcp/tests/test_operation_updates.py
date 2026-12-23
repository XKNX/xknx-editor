"""Clients that start listening before or during a download see the same queue."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from mcp.client.subscriptions import ResourceUpdated, Subscription

from editor_gui.plugins.mcp.tools.operations import OPERATIONS_URI

from .test_operations import _devices, _item, _setup
from .test_server import _FIXTURE, _build_ctx, _build_project_plugin, _data


async def _updated(stream: Subscription) -> None:
    assert await asyncio.wait_for(anext(stream), 3) == ResourceUpdated(
        uri=OPERATIONS_URI
    )


async def _read(client: Client) -> dict[str, Any]:
    content = await client.read_resource(OPERATIONS_URI)
    return json.loads(content[0].text)


async def test_operations_resource_without_project_panel(tmp_path: Path) -> None:
    from editor_gui.plugins.mcp.server import build_server
    from editor_gui.plugins.project.operations_service import OperationsService

    ctx = _build_ctx(tmp_path)
    service = ctx.api.operations = OperationsService(ctx.api)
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


async def test_live_operations(tmp_path: Path) -> None:
    ctx, server, plugin, started = _setup(tmp_path)
    queue = plugin.program_queue
    async with (
        Client(server) as first,
        first.listen(resource_subscriptions=[OPERATIONS_URI]) as updates,
    ):
        queue.enqueue(_item(1, "1.1.1", origin="MCP"))
        plugin.operations.tick()
        await _updated(updates)
        queue.enqueue(_item(2, "1.1.2"))
        plugin.operations.tick()
        await _updated(updates)
        async with (
            Client(server) as late,
            late.listen(resource_subscriptions=[OPERATIONS_URI]) as more,
        ):
            state = await _data(first, "connection_operations")
            assert state["active"][0]["origin"] == "MCP"
            assert state["active"][1]["state"] == "waiting"
            assert await _read(late) == state
            assert ctx.api.connection.begin_operation("program", "1.1.1")
            ctx.api.connection._on_program_progress(2, 5)
            plugin.operations.tick()
            await _updated(updates)
            await _updated(more)
            ctx.api.connection._on_memory_progress(700, 900)
            plugin.operations.tick()
            await _updated(more)
            state = await _read(late)
            assert state == await _data(first, "connection_operations")
            entry, waiting = state["active"]
            assert "progress" not in waiting and "progress_bytes" not in waiting
            assert entry["progress"] == [2, 5]
            assert entry["progress_bytes"] == [700, 900]
            started[1].set_result(None)
            plugin.operations.tick()
            await _updated(more)
            state = await _read(late)
            assert state["history"][0]["state"] == "finished"
            assert state["active"][0]["device_address"] == "1.1.2"
            # The queue advanced before the previous device released the bus.
            assert state == await _data(first, "connection_operations")
            assert "progress" not in state["active"][0]
            assert "progress_bytes" not in state["active"][0]
    assert not queue._listeners  # pyright: ignore[reportPrivateUsage]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize("download", [True, False])
async def test_status_tracks_the_dispatched_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, download: bool
) -> None:
    from editor_gui.plugins.mcp.server import build_server
    from editor_gui.plugins.project.program_queue import OperationState
    from editor_gui.plugins.project.ui.program_queue import operation_status
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    project = ctx.project_plugin = _build_project_plugin(ctx.api)
    connection = ctx.api.connection
    targets: list[str] = []

    def start(device: Any, *args: Any, **kwargs: Any) -> Future[Any]:
        targets.append(device.individual_address)
        kind = "program" if download else "device_info"
        assert connection.begin_operation(kind, device.individual_address)
        return Future()

    monkeypatch.setattr(
        connection, "program_device" if download else "device_info", start
    )
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        assert connection.begin_operation("recover", "1.1.1")
        item = (
            project.operations.enqueue_program(
                node_id, DownloadScope.FULL, origin="MCP"
            )
            if download
            else project.operations.queue_device_info(node_id, False, origin="MCP")
        )
        assert item is not None and item.state is OperationState.WAITING
        # Simulate a project refresh while the operation waits for the bus.
        device = ctx.api.project.find_device_by_node_id(node_id)
        assert device is not None
        device.individual_address = "1.1.6"
        connection.end_operation()
        project.operations.tick()
        if not targets:
            # A guard can reject a moved device before any bus access.
            assert item.state is OperationState.FAILED and item.message
            assert (await _read(client))["active"] == []
            return
        assert targets == ["1.1.6"]
        assert operation_status(project.program_queue, connection).startswith(
            "MCP 1.1.6 "
        )
        assert (await _read(client))["active"][0]["device_address"] == "1.1.6"
        connection.end_operation()
        assert connection.begin_operation("recover", "1.1.9")
        assert operation_status(project.program_queue, connection).startswith(
            "MCP 1.1.6 "
        )
        assert (await _read(client))["active"][0]["device_address"] == "1.1.6"


async def test_stop_with_an_open_http_subscription(tmp_path: Path) -> None:
    from editor_gui.plugins.mcp.plugin import McpServerPlugin

    from .test_plugin_lifecycle import _wait

    ctx = _build_ctx(tmp_path)
    project = _build_project_plugin(ctx.api)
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
            project.operations.tick()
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


async def test_bus_release_advances_queue_without_rendering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.concurrency import MainThreadExecutor
    from editor_gui.plugins.project.program_queue import QueueItem

    ctx = _build_ctx(tmp_path)
    wakes: list[bool] = []
    executor = ctx.api.main_thread = MainThreadExecutor(wake=lambda: wakes.append(True))
    connection = ctx.api.connection
    plugin = _build_project_plugin(ctx.api)
    queue = plugin.program_queue
    started: list[int] = []

    def start(item: QueueItem) -> Future[Any]:
        started.append(item.node_id)
        return Future()

    monkeypatch.setattr(plugin.operations, "_start_queued", start)
    updates: list[QueueItem | None] = []
    queue.subscribe(lambda: updates.append(queue.current))
    assert connection.begin_operation("recover", "1.1.9")
    first = _item(1, "1.1.1", origin="MCP")
    queue.enqueue(first)
    queue.enqueue(_item(2, "1.1.2"))
    assert not started
    await asyncio.to_thread(connection.end_operation)
    assert not started
    assert len(wakes) == 1
    # Another operation took the slot before the main thread could run.
    assert connection.begin_operation("scan_progmode", "broadcast")
    executor.drain()
    assert not started
    assert updates == [None]
    await asyncio.to_thread(connection.end_operation, "failed")
    executor.drain()
    assert started == [1]
    assert updates == [None, first]
    assert [item.bus_operation for item in queue.history] == [
        ("scan_progmode", "broadcast"),
        ("recover", "1.1.9"),
    ]


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize(
    "prompt", ["waiting", "confirm_full_download", "confirm_serial_number"]
)
async def test_download_prompt_wakes_main_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt: str
) -> None:
    from editor_gui.concurrency import MainThreadExecutor
    from editor_gui.plugins.mcp.server import build_server
    from editor_gui.plugins.project.strings import S
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    wake = asyncio.Event()
    executor = ctx.api.main_thread = MainThreadExecutor(wake=wake.set)
    plugin = ctx.project_plugin = _build_project_plugin(ctx.api)
    callbacks: dict[str, Any] = {}

    def start(*args: Any, **kwargs: Any) -> Future[Any]:
        callbacks.update(kwargs)
        return Future()

    monkeypatch.setattr(ctx.api.connection, "program_device", start)
    async with (
        Client(build_server(ctx)) as client,
        client.listen(resource_subscriptions=[OPERATIONS_URI]) as updates,
    ):
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        plugin.operations.enqueue_program(node_id, DownloadScope.FULL, origin="MCP")
        plugin.operations.tick()
        await _updated(updates)
        wake.clear()
        changes: list[bool] = []
        plugin.program_queue.subscribe(lambda: changes.append(True))
        ask: asyncio.Task[bool] | None = None
        if prompt == "waiting":
            callbacks[prompt]()
        else:
            args = (
                ("not loaded",)
                if prompt == "confirm_full_download"
                else (b"123456", b"654321")
            )
            ask = asyncio.create_task(callbacks[prompt](*args))
            await asyncio.sleep(0)
        try:
            assert wake.is_set()
            executor.drain()
            await _updated(updates)
            entry = (await _read(client))["active"][0]
            if prompt == "waiting":
                assert entry["state_text"] == S.OPERATION_PRESS_PROGRAMMING_BUTTON
            elif prompt == "confirm_full_download":
                assert entry["awaiting_overwrite_answer"]
            else:
                assert entry["awaiting_serial_number_answer"]
            # The regular frame tick must not publish the same prompt again.
            plugin.operations.tick()
            assert changes == [True]
        finally:
            if ask is not None:
                ask.cancel()
                await asyncio.gather(ask, return_exceptions=True)
