from __future__ import annotations

import asyncio
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, cast

import pytest
from editor_mcp.tests.operations_support import _devices, _item
from editor_mcp.tests.server_support import _FIXTURE, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.tests.mcp.operations_support import _setup
from xknxeditor.app.plugins.project.program_queue import (
    ORIGIN_MCP,
    ProgramQueue,
    ScriptRun,
)
from xknxeditor.download.download import DownloadResult

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_CANCEL = "connection_cancel_operations"
_ANSWERS = [
    ("connection_answer_overwrite", "overwrite", "full_download_question"),
    ("connection_answer_serial_number", "take_over", "serial_number_question"),
]


async def _operations(client: Client) -> tuple[list[Any], list[Any]]:
    state = await _data(client, "connection_operations")
    return state["active"], state["history"]


async def _three(client: Client, tmp_path: Path, queue: ProgramQueue) -> list[int]:
    """Three operations of one device, the first one running; their ids."""
    (node_id,) = await _devices(client, tmp_path, "1.1.5")
    for _ in range(3):
        queue.enqueue(_item(node_id, "1.1.5", origin=ORIGIN_MCP))
    active, _ = await _operations(client)
    assert [e["state"] for e in active] == ["running", "waiting", "waiting"]
    ids = [e["operation_id"] for e in active]
    assert len(set(ids)) == 3
    return ids


async def test_the_id_stays_from_waiting_to_the_history(tmp_path: Path) -> None:
    _ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        ids = await _three(client, tmp_path, plugin.program_queue)
        for ended in range(3):
            (running,) = started.values()
            running.set_result(None)
            active, history = await _operations(client)
            assert [e["operation_id"] for e in active] == ids[ended + 1 :]
            assert [e["operation_id"] for e in history] == ids[ended::-1]
        # Not given again, neither once the history is empty nor in another project.
        await _data(client, "connection_clear_operations_history")
        await _data(client, "project_new", path=str(tmp_path / "other.xknx"))
        plugin.program_queue.enqueue(_item(1, "1.1.5"))
        ((entry,), _) = await _operations(client)
        assert entry["operation_id"] > max(ids)


@pytest.mark.parametrize("which", [0, 1, 2])
async def test_exactly_the_named_one_is_canceled(tmp_path: Path, which: int) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        ids = await _three(client, tmp_path, plugin.program_queue)
        assert await _data(client, _CANCEL, operation_ids=[ids[which]]) == {
            "canceled": 1
        }
        active, history = await _operations(client)
        assert [(e["operation_id"], e["state"]) for e in history] == [
            (ids[which], "canceled")
        ]
        assert [e["operation_id"] for e in active] == [
            i for i in ids if i != ids[which]
        ]


async def test_ids_and_devices_together_count_each_once(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        first, second, _ = await _three(client, tmp_path, plugin.program_queue)
        assert await _data(client, _CANCEL, operation_ids=[]) == {"canceled": 0}
        assert await _data(client, _CANCEL, operation_ids=[second, second]) == {
            "canceled": 1
        }
        assert await _data(
            client, _CANCEL, operation_ids=[first], device_addresses=["1.1.5"]
        ) == {"canceled": 2}


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("ended", [False, True])
async def test_an_unknown_or_ended_one_cancels_nothing(
    tmp_path: Path, ended: bool, force: bool
) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        running, waiting, refused = await _three(client, tmp_path, plugin.program_queue)
        await _data(client, _CANCEL, operation_ids=[refused])
        if not ended:
            await _data(client, "connection_clear_operations_history")
        reason = (
            rf"operation_id {refused} has ended already \(canceled\)"
            if ended
            else f"no operation with operation_id {refused} "
        )
        with pytest.raises(ToolError, match=reason):
            await client.call_tool(
                _CANCEL,
                {"operation_ids": [running, waiting, refused], "force": force},
            )
        active, _ = await _operations(client)
        assert [(e["operation_id"], e["canceled_by_user"]) for e in active] == [
            (running, False),
            (waiting, False),
        ]


async def test_one_that_ends_in_that_moment_is_told(tmp_path: Path) -> None:
    """It has ended on the bus, only the queue does not know yet."""
    _ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        running, waiting, _ = await _three(client, tmp_path, plugin.program_queue)
        held: list[Any] = []
        plugin.program_queue._submit = held.append
        (future,) = started.values()
        future.set_result(None)
        assert await _data(client, _CANCEL, operation_ids=[running, waiting]) == {
            "canceled": 1,
            "already_ended": [running],
        }
        held[0]()
        _, history = await _operations(client)
        assert [(e["operation_id"], e["state"]) for e in history] == [
            (running, "finished"),
            (waiting, "canceled"),
        ]


async def test_force_stop_takes_the_id(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        run = ScriptRun(button=cast(Any, None))
        script = _item(node_id, "1.1.5", script=run)
        waiting = _item(node_id, "1.1.5")
        for item in (script, waiting):
            plugin.program_queue.enqueue(item)
        run.cancel_requested_at = time.monotonic() - 11
        refused = await _data(
            client, _CANCEL, operation_ids=[waiting.operation_id], force=True
        )
        assert refused["canceled"] == 0
        (left,) = refused["not_stopped"]
        assert left["operation_id"] == waiting.operation_id
        assert "not a canceled parameter script" in left["reason"]
        assert not run.abort.requested
        assert await _data(
            client, _CANCEL, operation_ids=[script.operation_id], force=True
        ) == {"canceled": 1}
        assert run.abort.requested
        assert plugin.program_queue.queued == [waiting]


@pytest.mark.parametrize(("tool", "answer", "question"), _ANSWERS)
async def test_an_answer_goes_to_the_named_one(
    tmp_path: Path, tool: str, answer: str, question: str
) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        running, waiting, ended = await _three(client, tmp_path, plugin.program_queue)
        await _data(client, _CANCEL, operation_ids=[ended])
        item = plugin.program_queue.current
        assert item is not None
        asked: Future[bool] = Future()
        setattr(item, question, asked)
        item.serial_number_asked = (b"123456", b"654321")

        async def refused(match: str, **target: Any) -> None:
            with pytest.raises(ToolError, match=match):
                await client.call_tool(tool, {answer: True, **target})
            assert not asked.done()

        await refused("is not waiting for this answer", operation_id=waiting)
        await refused("has ended already", operation_id=ended)
        await refused("no operation with operation_id 0 ", operation_id=0)
        await refused("not both", operation_id=running, device_address="1.1.5")
        await refused("not both", operation_id=running, node_id=item.node_id)
        assert await _data(client, tool, **{answer: False}, operation_id=running) == {
            "answered": True
        }
        assert asked.result() is False


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("connection_restart_device", {}),
        ("connection_assign_individual_address", {}),
        ("connection_read_device_info", {}),
        ("project_program_mdt_symbols", {}),
        ("project_compare_mdt_symbols", {}),
        ("project_synchronize_mdt_symbols", {}),
    ],
)
async def test_a_tool_returns_the_id_of_what_it_started(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, Any],
) -> None:
    ctx, mcp, plugin, started = _setup(tmp_path)
    operations = plugin.operations
    monkeypatch.setattr(ctx.api, "queue_action", operations.enqueue_action)
    monkeypatch.setattr(ctx.api, "queue_program", operations.enqueue_program)
    monkeypatch.setattr(type(ctx.api.connection), "can_reach_bus", lambda _: True)
    monkeypatch.setattr(ctx.api.project, "mdt_symbol_payload", lambda *_, **__: {})
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        other = _item(node_id + 1, "1.1.6")
        plugin.program_queue.enqueue(other)
        call = asyncio.create_task(
            client.call_tool(tool, {"node_id": node_id, **arguments})
        )
        # It waits behind the other one, and has its id there already.
        async with asyncio.timeout(60):
            while not plugin.program_queue.queued:
                await asyncio.sleep(0.01)
        active, _ = await _operations(client)
        waiting = active[1]["operation_id"]
        started[other.node_id].set_result(None)
        # Only a download has a result of its own.
        download = tool == "connection_assign_individual_address"
        started[node_id].set_result(DownloadResult() if download else None)
        result = (await call).structured_content
        assert result is not None
        assert result["operation_id"] == waiting != other.operation_id
        _, history = await _operations(client)
        assert history[0]["operation_id"] == waiting


async def test_the_descriptions_tell_the_id(tmp_path: Path) -> None:
    _ctx, mcp, _plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        described = {t.name: t.description or "" for t in await client.list_tools()}
    for name in (
        "connection_operations",
        _CANCEL,
        "connection_answer_overwrite",
        "connection_answer_serial_number",
        "connection_program_device",
        "connection_dali_scan",
        "project_press_button",
        "connection_gira_gateway_test_session",
    ):
        assert "operation_id" in described[name], name
    assert "operation_id" not in described["connection_status"]
