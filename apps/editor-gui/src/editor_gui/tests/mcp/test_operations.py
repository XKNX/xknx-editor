"""The Operations panel through MCP: what runs, waits and has ended, the bus operations without a
queue entry, and the panel's actions (cancel, Cancel All, Force stop, the overwrite question,
Clear History)."""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, cast

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.operations_support import _devices, _item
from editor_mcp.tests.server_support import (
    _FIXTURE,
    _build_ctx,
    _data,
    _hold_project_lock,
)
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.tests.mcp.operations_support import _setup
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    ScriptRun,
)
from xknxeditor.download.errors import PartialDownloadError

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def test_operations_show_the_queue_and_the_bus_operation(tmp_path: Path) -> None:
    ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        queue = plugin.program_queue
        queue.enqueue(_item(first, "1.1.5"))
        queue.enqueue(_item(second, "1.1.6", origin="MCP"))
        state = await _data(client, "connection_operations")
        assert state["bus_operation"] is None
        assert [(e["device_address"], e["state"]) for e in state["active"]] == [
            ("1.1.5", "running"),
            ("1.1.6", "waiting"),
        ]
        assert state["active"][0]["operation"] == "Download (Full)"
        assert state["active"][1]["origin"] == "MCP"
        assert state["history"] == []
        # The running download writes memory: how far, in octets.
        connection = ctx.api.connection
        assert connection.begin_operation("program", "1.1.5")
        connection._on_program_progress(17, 28)  # pyright: ignore[reportPrivateUsage]
        connection._on_memory_progress(6000, 14968)  # pyright: ignore[reportPrivateUsage]
        running = (await _data(client, "connection_operations"))["active"][0]
        assert (running["progress"], running["progress_bytes"]) == (
            [17, 28],
            [6000, 14968],
        )

        # The running download ends: it moves to the history, the next one runs.
        connection.end_operation()
        started[first].set_result(None)
        state = await _data(client, "connection_operations")
        assert [e["state"] for e in state["active"]] == ["running"]
        assert [(e["device_address"], e["state"]) for e in state["history"]] == [
            ("1.1.5", "finished")
        ]
        assert "history" not in await _data(
            client, "connection_operations", history=False
        )

        # A bus operation without a queue entry, with its progress.
        started[second].set_result(None)
        assert connection.begin_operation("recover", "1.0.1..1.0.20")
        connection._on_program_progress(3, 20)  # pyright: ignore[reportPrivateUsage]
        state = await _data(client, "connection_operations")
        assert state["bus_operation"] == {
            "kind": "recover",
            "address": "1.0.1..1.0.20",
            "text": "Recover Project from Bus 1.0.1..1.0.20",
            "progress": [3, 20],
        }
        connection._on_memory_progress(100, 200)  # pyright: ignore[reportPrivateUsage]
        state = await _data(client, "connection_operations")
        assert state["bus_operation"]["progress_bytes"] == [100, 200]
        connection.end_operation()

        assert await _data(client, "connection_clear_operations_history") == {
            "cleared": 2
        }
        assert (await _data(client, "connection_operations"))["history"] == []


async def test_operations_tell_whether_their_device_is_in_the_project(
    tmp_path: Path,
) -> None:
    ctx, mcp, plugin, started = _setup(tmp_path)
    project = ctx.api.project
    plugin.program_queue._generation = lambda: project.download_generation  # pyright: ignore[reportPrivateUsage]
    async with Client(mcp) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        for node_id, address in ((first, "1.1.5"), (second, "1.1.6")):
            plugin.program_queue.enqueue(_item(node_id, address))
        # A device can't be deleted while it is programmed.
        for node_id in (first, second):
            started[node_id].set_result(None)
        project.remove_device(second)
        entries = (await _data(client, "connection_operations"))["history"][::-1]
        assert [e["node_id"] for e in entries] == [first, second]
        assert "device_missing" not in entries[0]
        assert entries[1]["device_missing"] == "The device was deleted from the project"
        assert project.path is not None
        project.open(project.path)
        entries = (await _data(client, "connection_operations"))["history"]
        assert {e["device_missing"] for e in entries} == {
            "This operation belongs to a project opened before"
        }


async def test_cancel_operations_of_devices_or_all(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        first, second, third = await _devices(
            client, tmp_path, "1.1.5", "1.1.6", "1.1.7"
        )
        queue = plugin.program_queue
        for node_id, address in ((first, "1.1.5"), (second, "1.1.6"), (third, "1.1.7")):
            queue.enqueue(_item(node_id, address))
        # A waiting one by its address ends at once.
        assert await _data(
            client, "connection_cancel_operations", device_addresses=["1.1.6"]
        ) == {"canceled": 1}
        history = (await _data(client, "connection_operations"))["history"]
        assert [(e["device_address"], e["state"]) for e in history] == [
            ("1.1.6", "canceled")
        ]
        # Cancel All: the waiting one ends, the running one is stopped.
        assert await _data(client, "connection_cancel_operations") == {"canceled": 2}
        state = await _data(client, "connection_operations")
        assert [e["state"] for e in state["history"]][:1] == ["canceled"]
        assert all(e["canceled_by_user"] for e in state["history"])
        # Nothing is left to cancel.
        assert await _data(
            client, "connection_cancel_operations", node_ids=[first]
        ) == {"canceled": 0}


async def test_cancel_all_starts_none_of_the_waiting_ones(tmp_path: Path) -> None:
    _ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        nodes = await _devices(client, tmp_path, "1.1.5", "1.1.6", "1.1.7")
        for number, node_id in enumerate(nodes):
            plugin.program_queue.enqueue(_item(node_id, f"1.1.{5 + number}"))
        # The running one ends at once here.
        assert await _data(client, "connection_cancel_operations", node_ids=nodes) == {
            "canceled": 3
        }
        assert list(started) == nodes[:1]
        assert plugin.program_queue.active == []


async def test_an_empty_list_cancels_nothing(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        plugin.program_queue.enqueue(_item(node_id, "1.1.5"))
        for empty in ({"node_ids": []}, {"device_addresses": []}):
            assert await _data(client, "connection_cancel_operations", **empty) == {
                "canceled": 0
            }
        assert len(plugin.program_queue.active) == 1


@pytest.mark.parametrize("by_address", [True, False])
async def test_operations_of_a_deleted_device_can_be_canceled(
    tmp_path: Path, by_address: bool
) -> None:
    """The panel still shows them with the address they had, and so does the tool."""
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        await _devices(client, tmp_path, "1.1.5")
        queue = plugin.program_queue
        queue.enqueue(_item(998, "1.1.8"))
        queue.enqueue(_item(999, "1.1.9"))
        target: dict[str, Any] = (
            {"device_addresses": ["1.1.9"]} if by_address else {"node_ids": [999]}
        )
        assert await _data(client, "connection_cancel_operations", **target) == {
            "canceled": 1
        }
        assert [i.node_id for i in queue.active] == [998]
        with pytest.raises(ToolError, match="no device"):
            await client.call_tool("connection_cancel_operations", target)


async def test_a_canceled_download_takes_no_answer(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        item = _item(node_id, "1.1.5")
        queue = plugin.program_queue
        queue._cancel = lambda _future: None  # it takes a while to stop  # pyright: ignore[reportPrivateUsage]
        queue.enqueue(item)
        overwrite: Future[bool] = Future()
        serial: Future[bool] = Future()
        item.full_download_question = overwrite
        item.serial_number_question = serial
        item.serial_number_asked = (b"123456", b"654321")
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_overwrite_answer"]
        assert "awaiting_serial_number_answer" in entry
        await _data(client, "connection_cancel_operations")
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_overwrite_answer"] is False
        assert "awaiting_serial_number_answer" not in entry
        for tool, answer in (
            ("connection_answer_overwrite", "overwrite"),
            ("connection_answer_serial_number", "take_over"),
        ):
            with pytest.raises(ToolError, match="no download of this device"):
                await client.call_tool(tool, {answer: True, "node_id": node_id})
        assert not overwrite.done() and not serial.done()


async def test_a_question_about_forgotten_lamps_tells_their_number(
    tmp_path: Path,
) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        item = _item(node_id, "1.1.5")
        plugin.program_queue.enqueue(item)
        question: Future[bool] = Future()
        item.full_download_question = question
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_overwrite_answer"] and "devices_to_forget" not in entry
        item.devices_to_forget = 2
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_overwrite_answer"] and entry["devices_to_forget"] == 2
        item.devices_to_forget = None
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["devices_to_forget"] is None
        await _data(
            client, "connection_answer_overwrite", overwrite=False, node_id=node_id
        )
        assert question.result(timeout=0) is False


async def test_force_stop_leaves_the_waiting_operations(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        run = ScriptRun(button=cast(Any, None))
        queue = plugin.program_queue
        queue.enqueue(_item(first, "1.1.5", script=run))
        queue.enqueue(_item(second, "1.1.6"))
        run.cancel_requested_at = time.monotonic() - 11
        result = await _data(client, "connection_cancel_operations", force=True)
        assert result["canceled"] == 1
        assert [left["operation_id"] for left in result["not_stopped"]] == [
            queue.queued[0].operation_id
        ]
        assert run.abort.requested
        assert [i.node_id for i in queue.queued] == [second]


async def test_force_stop_leaves_everything_when_nothing_can_be_forced(
    tmp_path: Path,
) -> None:
    """A running script nobody canceled and a waiting operation go on, and each tells why."""
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        assert await _data(client, "connection_cancel_operations", force=True) == {
            "canceled": 0
        }
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        run = ScriptRun(button=cast(Any, None))
        queue = plugin.program_queue
        for item in (_item(first, "1.1.5", script=run), _item(second, "1.1.6")):
            queue.enqueue(item)
        active = list(queue.active)
        result = await _data(client, "connection_cancel_operations", force=True)
        assert result["canceled"] == 0
        assert [left["operation_id"] for left in result["not_stopped"]] == [
            item.operation_id for item in active
        ]
        assert all(
            "cancel it first (force=false)" in left["reason"]
            for left in result["not_stopped"]
        )
        assert not run.abort.requested and not run.canceled
        assert queue.active == active


@pytest.mark.parametrize("unconfirmed", [True, False])
async def test_an_unconfirmed_reset_is_marked_in_the_history(
    tmp_path: Path, unconfirmed: bool
) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        item = _item(node_id, "1.1.5")
        item.unconfirmed = unconfirmed
        plugin.program_queue._end(item, OperationState.FINISHED)
        (entry,) = (await _data(client, "connection_operations"))["history"]
        assert (entry["state"], entry["unconfirmed"]) == ("finished", unconfirmed)
        assert entry["state_text"] == ("Not confirmed" if unconfirmed else "Finished")


@pytest.mark.parametrize("writing", [True, False])
async def test_a_download_canceled_while_writing_is_marked_in_the_history(
    tmp_path: Path, writing: bool
) -> None:
    _ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        plugin.program_queue.enqueue(_item(node_id, "1.1.5"))
        if writing:
            error = PartialDownloadError("canceled after writing")
            error.__cause__ = asyncio.CancelledError()
            started[node_id].set_exception(error)
        else:
            plugin.program_queue.cancel_current()
        (entry,) = (await _data(client, "connection_operations"))["history"]
        assert (entry["state"], entry["unconfirmed"]) == ("canceled", False)
        assert entry["canceled_while_writing"] is writing


async def test_answer_overwrite_question(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        with pytest.raises(Exception, match="no download of this device is waiting"):
            await client.call_tool(
                "connection_answer_overwrite", {"overwrite": True, "node_id": node_id}
            )
        item = _item(node_id, "1.1.5")
        plugin.program_queue.enqueue(item)
        question: Future[bool] = Future()
        item.full_download_question = question
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_overwrite_answer"] is True
        assert entry["state_text"] == "Waiting for confirmation"
        assert await _data(
            client,
            "connection_answer_overwrite",
            overwrite=False,
            device_address="1.1.5",
        ) == {"answered": True}
        assert question.result() is False


async def test_answer_serial_number_question(tmp_path: Path) -> None:
    from xknxeditor.download.scope import DownloadScope

    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        with pytest.raises(Exception, match="no download of this device is waiting"):
            await client.call_tool(
                "connection_answer_serial_number",
                {"take_over": True, "node_id": node_id},
            )
        item = _item(node_id, "1.1.5")
        plugin.program_queue.enqueue(item)
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert "awaiting_serial_number_answer" not in entry
        question: Future[bool] = Future()
        item.serial_number_asked = (
            bytes.fromhex("00FAD6B25D85"),
            bytes.fromhex("00FAE70AA822"),
        )
        item.serial_number_question = question
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_serial_number_answer"] == {
            "found": "00FAD6B25D85",
            "stored": "00FAE70AA822",
            "at_address": False,
        }
        item.serial_number_owner_known = True
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["awaiting_serial_number_answer"]["other_device"] is None
        item.serial_number_at_address = True
        item.serial_number_owner = "1.1.6 Actuator"
        entry = (await _data(client, "connection_operations"))["active"][0]
        asked = entry["awaiting_serial_number_answer"]
        assert (asked["at_address"], asked["other_device"]) == (True, "1.1.6 Actuator")
        for scope, again in (
            (DownloadScope.PARAMETERS, "APPLICATION"),
            (DownloadScope.FULL, "FULL"),
        ):
            item.scope = scope
            entry = (await _data(client, "connection_operations"))["active"][0]
            asked = entry["awaiting_serial_number_answer"]
            assert asked["scope_after_yes"] == again
        assert entry["state_text"] == "Waiting for confirmation"
        assert await _data(
            client,
            "connection_answer_serial_number",
            take_over=True,
            device_address="1.1.5",
        ) == {"answered": True}
        assert question.result() is True


async def test_force_stop_a_script_that_ignores_its_cancel(tmp_path: Path) -> None:
    _ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        run = ScriptRun(button=cast(Any, None), progress=40.0, text="Reading")
        plugin.program_queue.enqueue(_item(node_id, "1.1.5", script=run))
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert (entry["progress_percent"], entry["script_text"]) == (40.0, "Reading")
        assert entry["force_stop_available"] is False
        for value, expected in ((99.7, 99.7), (101, 100)):
            run.progress = value
            entry = (await _data(client, "connection_operations"))["active"][0]
            assert entry["progress_percent"] == expected
        forced = await _data(
            client, "connection_cancel_operations", node_ids=[node_id], force=True
        )
        assert forced["canceled"] == 0
        assert "not a canceled parameter script" in forced["not_stopped"][0]["reason"]
        # A cancel asks the script to stop; a second one does nothing.
        for expected in (1, 0):
            assert await _data(
                client, "connection_cancel_operations", node_ids=[node_id]
            ) == {"canceled": expected}
        assert run.canceled
        forced = await _data(
            client, "connection_cancel_operations", node_ids=[node_id], force=True
        )
        assert forced["canceled"] == 0
        assert "ignored its cancel for 10 s" in forced["not_stopped"][0]["reason"]
        assert not run.abort.requested
        run.cancel_requested_at = time.monotonic() - 11
        entry = (await _data(client, "connection_operations"))["active"][0]
        assert entry["force_stop_available"] is True
        assert await _data(
            client, "connection_cancel_operations", node_ids=[node_id], force=True
        ) == {"canceled": 1}
        assert run.abort.requested


async def test_read_device_info_rejected_while_project_locked(tmp_path: Path) -> None:
    ctx, mcp, plugin, started = _setup(tmp_path)
    async with Client(mcp) as client:
        await _devices(client, tmp_path, "1.1.47")
        # The busy error must take precedence over a failed address lookup.
        for address in ("1.1.47", "1.1.48"):
            with (
                _hold_project_lock(ctx),
                pytest.raises(Exception, match="project busy"),
            ):
                await client.call_tool(
                    "connection_read_device_info", {"device_address": address}
                )
    assert not plugin.program_queue.active
    assert not plugin.program_queue.history
    assert not started


async def test_read_device_info_runs_in_the_queue_and_returns_its_rows(
    tmp_path: Path,
) -> None:
    from xknxeditor.app.plugins.project.device_info_view import Toned

    _ctx, mcp, plugin, _started = _setup(tmp_path)
    read: list[QueueItem] = []

    def start(item: QueueItem) -> Future[Any]:
        read.append(item)
        future: Future[Any] = Future()
        future.set_result("info")
        return future

    def show(item: QueueItem, _result: Any) -> None:
        item.details = [
            (
                "Group Communication",
                [("Obj#45", Toned("-", "differs")), ("Obj#133 (1 bit)", "3/0/32")],
            )
        ]

    plugin.operations.program_queue = ProgramQueue(  # pyright: ignore[reportPrivateUsage]
        is_busy=lambda: False, start=start, on_finished=show
    )
    async with Client(mcp) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.47")
        result = await _data(
            client, "connection_read_device_info", device_address="1.1.47"
        )
    ((item),) = read
    assert (item.node_id, item.device_info, item.origin) == (node_id, True, "MCP")
    assert result["state"] == "finished"
    assert result["details"] == [
        {
            "section": "Group Communication",
            "rows": [
                {"label": "Obj#45", "value": "-", "tone": "differs"},
                {"label": "Obj#133 (1 bit)", "value": "3/0/32"},
            ],
        }
    ]


async def test_the_refusal_of_an_address_reads_as_in_the_operations_panel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device at the address that only acknowledges, over MCP and in the window."""
    from xknx.telegram import IndividualAddress

    from xknxeditor.app import i18n
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.download.errors import AddressNotAnswering
    from xknxeditor.download.scope import DownloadScope

    # In another language than the error itself.
    monkeypatch.setattr(i18n, "_current_locale", "de")
    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    # The queue the window shows, with its own texts; only the bus is replaced.
    queue = plugin.program_queue
    failed: Future[Any] = Future()
    failed.set_exception(AddressNotAnswering(IndividualAddress("1.1.5")))
    queue._start = lambda _item: failed  # pyright: ignore[reportPrivateUsage]
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        queue.enqueue(
            QueueItem(node_id, "1.1.5", "Dimmer", DownloadScope.INDIVIDUAL_ADDRESS)
        )
        state = await _data(client, "connection_operations")
    (entry,) = state["history"]
    assert entry["state"] == "failed"
    assert entry["message"] == S.ADDRESS_NOT_ANSWERING.format(address="1.1.5")
    assert "nicht frei" in entry["message"]
    assert queue.history[0].message == entry["message"]


async def test_gui_and_mcp_share_the_programming_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.download.scope import DownloadScope

    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))

    ctx, server, plugin, started = _setup(tmp_path)
    warnings: list[str] = []
    ctx.api.warn = warnings.append
    async with Client(server) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        queue = plugin.program_queue
        queue.enqueue(
            QueueItem(first, "1.1.5", "First", DownloadScope.FULL, origin="MCP")
        )
        with pytest.raises(Exception, match=r"1\.1\.5"):
            await _data(
                client,
                "connection_program_device",
                device_address="1.1.5",
                scope="FULL",
                timeout=1,
            )
        assert not queue.queued
        assert queue.current is not None and queue.current.node_id == first
        project = ctx.api.project
        project.remove_device(first)
        assert warnings and "1.1.5" in warnings[0]
        cursor = project.cursor
        with pytest.raises(Exception, match=r"1\.1\.5"):
            await _data(
                client, "project_set_individual_address", node_id=first, address="1.1.7"
            )
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_individual_address",
                    "params": {"node_id": node, "address": address},
                }
                for node, address in [(second, "1.1.8"), (first, "1.1.7")]
            ],
        )
        assert result["rolled_back"] and "1.1.5" in result["results"][1]["error"]
        assert project.cursor == cursor
        assert project.find_device_by_node_id(second).individual_address == "1.1.6"
        started[first].set_result(None)
        await _data(
            client, "project_set_individual_address", node_id=first, address="1.1.7"
        )
        assert project.find_device_by_node_id(first).individual_address == "1.1.7"


async def test_symbol_read_refused_at_completion_fails_mcp_and_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_mcp.tools import connection

    from xknxeditor.app.programming_mdt import SymbolReadTarget
    from xknxeditor.download.scope import DownloadScope

    ctx, mcp, plugin, started = _setup(tmp_path)
    project = ctx.api.project
    monkeypatch.setattr(
        project,
        "prepare_mdt_symbol_read",
        lambda node: SymbolReadTarget(0, node, "1.1.5", "M-0083_A-008A-11-1234", ()),
    )
    async with Client(mcp) as client:
        (node,) = await _devices(client, tmp_path, "1.1.5")
        queue = plugin.program_queue
        download = QueueItem(node, "1.1.5", "Dimmer", DownloadScope.FULL)
        before = project.cursor

        def complete(ended: Future[QueueItem], *_args: Any) -> QueueItem:
            queue.enqueue(download)
            started[node].set_result({0: bytes(516)})
            return ended.result(timeout=0)

        monkeypatch.setattr(connection, "_await_result", complete)
        with pytest.raises(Exception) as error:
            await client.call_tool("project_read_mdt_symbols", {"node_id": node})
        assert download.conflict_message() in str(error.value)
        assert queue.history[0].state is OperationState.FAILED
        assert queue.history[0].message == download.conflict_message()
        assert project.cursor == before
        started[node].cancel()


@pytest.mark.parametrize("stale", [False, True])
async def test_symbol_read_checks_revision_again_before_applying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stale: bool
) -> None:
    from editor_mcp.tools import connection

    from xknxeditor.app.programming_mdt import SymbolReadTarget

    ctx, mcp, plugin, started = _setup(tmp_path)
    project = ctx.api.project
    monkeypatch.setattr(
        project,
        "prepare_mdt_symbol_read",
        lambda node: SymbolReadTarget(0, node, "1.1.5", "M-0083_A-008A-11-1234", ()),
    )

    def apply(target: SymbolReadTarget, symbols: dict[int, bytes]) -> int:
        project.set_project_name("Symbols applied")
        return len(symbols)

    monkeypatch.setattr(project, "apply_mdt_symbol_read", apply)
    monkeypatch.setattr(project, "mdt_symbols", lambda node: {"symbols": []})
    async with Client(mcp) as client:
        (node,) = await _devices(client, tmp_path, "1.1.5")

        def complete(ended: Future[QueueItem], *_args: Any) -> QueueItem:
            if stale:
                project.set_project_name("GUI edit")
            started[node].set_result({0: bytes(516)})
            return ended.result(timeout=0)

        monkeypatch.setattr(connection, "_await_result", complete)
        before = project.project_revision
        args = {"node_id": node, "expected_project_revision": before}
        if stale:
            with pytest.raises(
                ToolError, match="The project changed since you read it"
            ):
                await client.call_tool("project_read_mdt_symbols", args)
            assert plugin.program_queue.history[0].state is OperationState.FAILED
        else:
            view = await _data(client, "project_read_mdt_symbols", **args)
            assert view["symbols"] == []
            assert view["operation_id"] == plugin.program_queue.history[0].operation_id
            assert plugin.program_queue.history[0].state is OperationState.FINISHED
            assert project.project_revision != before


async def test_feedback_links_report_a_failed_operation(tmp_path: Path) -> None:
    from urllib.parse import parse_qs, urlsplit

    from xknxeditor.app import feedback
    from xknxeditor.app.plugins.project.program_queue import BusAction

    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    async with Client(build_server(ctx)) as client:
        assert "log" not in await _data(client, "feedback_links")
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        await _data(client, "project_rename_device", node_id=node_id, name="Kitchen")
        ends: list[Future[Any]] = [Future(), Future()]
        for bus in ends:
            action = BusAction("restart", "Restart Device", lambda bus=bus: bus)
            plugin.program_queue.enqueue(_item(node_id, "1.1.5", action=action))
        ctx.api.log.info("restart sent", plugin="test")
        ends[0].set_exception(RuntimeError("Kitchen does not answer"))
        ends[1].set_result(None)
        finished, failed = (await _data(client, "connection_operations"))["history"]
        assert (finished["state"], failed["state"]) == ("finished", "failed")

        links = await _data(
            client, "feedback_links", failed_operation_ended_at=failed["ended_at"]
        )
        # The same as the panel's button gives.
        report = plugin.operations.problem_report(plugin.program_queue.history[1])
        assert (links["bug_report_url"], links["log"]) == (report.url, report.log)
        assert "restart sent" in links["log"]
        query = {
            k: v[0]
            for k, v in parse_qs(urlsplit(links["bug_report_url"]).query).items()
        }
        info = await _data(client, "project_get_device", node_id=node_id)
        assert info["order_number"] and info["order_number"] in query["devices"]
        assert info["manufacturer_name"] in query["devices"]
        assert info["product_name"] in query["devices"]
        device = ctx.api.project.find_device_by_node_id(node_id)
        assert device is not None and device.app is not None
        assert query["devices"].endswith(device.app.id)
        assert "Kitchen" not in links["bug_report_url"]
        assert links["feature_request_url"] == feedback.feature_request_url()

        # One that did not fail has nothing to report.
        for ended_at in (finished["ended_at"], "2026-01-01T00:00:00"):
            with pytest.raises(ToolError, match="no failed operation ended at"):
                await client.call_tool(
                    "feedback_links", {"failed_operation_ended_at": ended_at}
                )
    ctx.api.operations = None
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="not available here"):
            await client.call_tool(
                "feedback_links", {"failed_operation_ended_at": "2026-01-01T00:00:00"}
            )


@pytest.mark.parametrize("read_only", [False, True])
async def test_a_readout_while_clients_may_only_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_only: bool
) -> None:
    """It tells the serial number the device has, but does not store it in the project."""
    from editor_mcp.tools import connection

    from xknxeditor.app.device_info import DeviceInfo, application_of_id, serial_text

    ctx = _build_ctx(tmp_path)
    ctx.project_plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    bus: Future[Any] = Future()
    monkeypatch.setattr(
        type(ctx.api.connection), "xknx", property(lambda self: object())
    )
    monkeypatch.setattr(
        ctx.api.connection, "device_info", lambda *a, **kw: None if bus.done() else bus
    )
    async with Client(build_server(ctx)) as client:
        (node,) = await _devices(client, tmp_path, "1.1.5")
        (device,) = project.devices
        assert device.app is not None
        result = DeviceInfo(
            "1.1.5",
            serial_number=b"654321",
            application=application_of_id(device.app.id),
        )

        def wait(ended: Future[QueueItem], *_args: Any) -> QueueItem:
            bus.set_result(result)
            return ended.result(timeout=0)

        monkeypatch.setattr(connection, "_await_result", wait)
        ctx.read_only = lambda: read_only
        before = project.project_revision
        ended = await _data(client, "connection_read_device_info", node_id=node)
        assert serial_text(b"654321") in str(ended["details"])
        assert (project.project_revision == before) is read_only


@pytest.mark.parametrize("origin", ["mcp", "user"])
@pytest.mark.parametrize(
    "operation", ["program_device", "device_info", "read_mdt_symbols"]
)
async def test_queued_edit_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, origin: str
) -> None:
    from editor_mcp.tools import connection

    from xknxeditor.app.device_info import DeviceInfo, application_of_id
    from xknxeditor.app.programming_mdt import SymbolReadTarget
    from xknxeditor.download.errors import SerialNumberTakenOver
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.vendor.mdt import profile_for_application
    from xknxeditor.vendor.mdt.symbols import encode_symbol

    ctx = _build_ctx(tmp_path)
    plugin = ctx.project_plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    bus: Future[Any] = Future()

    monkeypatch.setattr(
        type(ctx.api.connection), "xknx", property(lambda self: object())
    )
    monkeypatch.setattr(
        ctx.api.connection, operation, lambda *a, **kw: None if bus.done() else bus
    )
    async with Client(build_server(ctx)) as client:
        (node,) = await _devices(client, tmp_path, "1.1.5")
        before = project.cursor
        serial = b"654321"
        if operation == "read_mdt_symbols":
            target = SymbolReadTarget(0, node, "1.1.5", "M-0083_A-008A-11-1234", ())
            monkeypatch.setattr(project, "prepare_mdt_symbol_read", lambda node: target)
            monkeypatch.setattr(project, "mdt_symbols", lambda node: {})
            profile = profile_for_application(target.application_id)
            assert profile is not None
            result = dict.fromkeys(range(profile.slots), encode_symbol(bytes(4096)))
        else:
            (device,) = project.devices
            assert device.app is not None
            result = DeviceInfo(
                "1.1.5",
                serial_number=serial,
                application=application_of_id(device.app.id),
            )

        def complete() -> None:
            if operation == "program_device":
                bus.set_exception(SerialNumberTakenOver(serial))
            else:
                bus.set_result(result)

        def wait(ended: Future[QueueItem], *_args: Any) -> QueueItem:
            complete()
            return ended.result(timeout=0)

        monkeypatch.setattr(connection, "_await_result", wait)
        if origin == "mcp":
            if operation == "program_device":
                with pytest.raises(ToolError, match="taken over"):
                    await client.call_tool(
                        "connection_program_device", {"node_id": node, "scope": "FULL"}
                    )
            elif operation == "device_info":
                await _data(client, "connection_read_device_info", node_id=node)
            else:
                await _data(client, "project_read_mdt_symbols", node_id=node)
        else:
            if operation == "program_device":
                plugin.program_queue.enqueue(
                    QueueItem(
                        node,
                        "1.1.5",
                        "Button",
                        DownloadScope.FULL,
                        download_target=DownloadTarget.capture(
                            project, project.devices[0]
                        ),
                    )
                )
            elif operation == "device_info":
                plugin.operations.queue_device_info(node, True)
            else:
                plugin.operations.enqueue_action(node, "read_mdt_symbols")
            complete()
        assert project.cursor == before + 1
        assert project.history()[0].origin == origin
