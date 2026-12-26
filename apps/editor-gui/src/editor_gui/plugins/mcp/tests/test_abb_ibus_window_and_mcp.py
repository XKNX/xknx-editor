"""The ABB i-bus MCP tools beside the tab: the same operations queue, the same refusals, and the
tab keeps what is its own."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.abb_ibus.strings import S
from editor_gui.plugins.project.messages import S as PROJECT
from editor_gui.plugins.project.program_queue import ORIGIN_MCP, OperationState
from editor_gui.plugins.project.tests._abb_ibus_window import Window, window
from xknxeditor.vendor.ibus.model import IbusError

from .test_server import _build_ctx, _data

_READ = "connection_abb_ibus_read"
_RUN = "connection_abb_ibus_run"


@pytest.fixture
def shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    with window(tmp_path, monkeypatch) as found:
        yield found


@asynccontextmanager
async def _client(shown: Window, folder: Path) -> AsyncIterator[Client[Any]]:
    """An MCP client of the editor, whose window goes on drawing meanwhile."""
    other = folder / "mcp"
    other.mkdir()
    ctx = dataclasses.replace(
        _build_ctx(other), api=shown.api, run_on_ui=shown.executor.run
    )

    async def draw() -> None:
        while True:
            shown.frame()
            await asyncio.sleep(0.001)

    drawing = asyncio.create_task(draw())
    try:
        async with Client(build_server(ctx)) as client:
            yield client
    finally:
        drawing.cancel()


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not done():
            await asyncio.sleep(0.001)


async def test_what_mcp_reads_does_not_change_the_tab(
    shown: Window, tmp_path: Path
) -> None:
    shown.read()
    shown.device.count = 77
    async with _client(shown, tmp_path) as client:
        read = await _data(client, _READ, page="status", node_id=3)
    assert read["values"]["info"]["count"] == 77
    assert shown.last.origin == ORIGIN_MCP
    assert "3" in shown.texts and "77" not in shown.texts


@pytest.mark.parametrize(("tool", "args"), [(_READ, {}), (_RUN, {"action": "reset"})])
async def test_block_bus_writes_refuses_a_tool_with_the_reason(
    shown: Window, tmp_path: Path, tool: str, args: dict[str, Any]
) -> None:
    shown.connection.block_bus_writes = True
    async with _client(shown, tmp_path) as client:
        with pytest.raises(ToolError, match="Block Bus Writes is on"):
            await _data(client, tool, page="status", node_id=3, **args)
    assert not shown.sessions
    # The tab started nothing, so it shows no refusal.
    assert not shown.shows("Block Bus Writes")


@pytest.mark.parametrize(("tool", "args"), [(_READ, {}), (_RUN, {"action": "reset"})])
async def test_a_tool_sends_nothing_without_a_connection_or_an_address(
    shown: Window, tmp_path: Path, tool: str, args: dict[str, Any]
) -> None:
    async with _client(shown, tmp_path) as client:
        shown.disconnect()
        with pytest.raises(ToolError, match="No KNX connection"):
            await _data(client, tool, page="status", node_id=3, **args)
        shown.connect()
        shown.first.individual_address = ""
        with pytest.raises(ToolError, match="no individual address"):
            await _data(client, tool, page="status", node_id=3, **args)
    assert not shown.sessions


# The window keeps a number within its limits; a tool refuses one outside of them.
@pytest.mark.parametrize("level", [-1, 101, 1.5, True, "", None])
async def test_a_tool_refuses_a_value_the_cell_does_not_take(
    shown: Window, tmp_path: Path, level: object
) -> None:
    async with _client(shown, tmp_path) as client:
        with pytest.raises(ToolError, match="level must be"):
            await _data(
                client,
                _RUN,
                page="items",
                action="write",
                node_id=3,
                edits={"0": {"level": level}},
            )
    assert not shown.sessions


@pytest.mark.parametrize("request_", [1, 2])
async def test_a_tool_tells_what_the_device_refused(
    shown: Window, tmp_path: Path, request_: int
) -> None:
    async with _client(shown, tmp_path) as client:
        shown.device.fail[request_] = IbusError("The device refused request 7")
        with pytest.raises(ToolError, match="The device refused request 7"):
            await _data(client, _READ, page="status", node_id=3)
        shown.device.fail[len(shown.device.requests) + request_] = IbusError(
            "No answer"
        )
        with pytest.raises(ToolError, match="No answer"):
            await _data(client, _RUN, page="items", action="switch", row="0", node_id=3)
    assert not shown.shows("No answer")


async def test_a_tool_canceled_in_the_editor_says_so(
    shown: Window, tmp_path: Path
) -> None:
    shown.device.hold = True
    async with _client(shown, tmp_path) as client:
        call = asyncio.create_task(_data(client, _READ, page="status", node_id=3))
        await _until(lambda: bool(shown.device.requests))
        shown.operations.program_queue.cancel_current()
        with pytest.raises(ToolError, match=PROJECT.OPERATION_CANCELED_BY_USER):
            await call


@pytest.mark.parametrize("change", ["address", "project"])
async def test_a_tool_waiting_for_the_bus_does_not_reach_a_changed_device(
    shown: Window, tmp_path: Path, change: str
) -> None:
    shown.device.hold = True
    async with _client(shown, tmp_path) as client:
        first = asyncio.create_task(_data(client, _READ, page="status", node_id=4))
        await _until(lambda: bool(shown.device.requests))
        waiting = asyncio.create_task(
            _data(client, _RUN, page="status", action="reset", node_id=3)
        )
        await _until(lambda: shown.operations.program_queue.waiting_count == 1)
        if change == "address":
            shown.first.individual_address = "1.1.30"
        else:
            shown.project.new(tmp_path / "other.xknx")
        shown.device.hold = False
        await first
        with pytest.raises(ToolError, match="changed"):
            await waiting
    assert shown.sessions == ["1.1.21"] and not shown.device.ran
    assert shown.last.state is OperationState.FAILED


async def test_the_tab_waits_for_a_tool(shown: Window, tmp_path: Path) -> None:
    shown.device.hold = True
    async with _client(shown, tmp_path) as client:
        call = asyncio.create_task(
            _data(client, _RUN, page="status", action="blink", node_id=3)
        )
        await _until(lambda: bool(shown.device.requests))
        shown.click(S.READ)
        assert shown.operations.program_queue.waiting_count == 1
        assert shown.device.requests == ["blink"]
        shown.device.hold = False
        await call
        await _until(lambda: not shown.operations.program_queue.active)
    shown.finish()
    assert shown.device.requests[-2:] == ["read status 0 None", "read the rest"]
    assert "3" in shown.texts


def _with_changes(shown: Window) -> None:
    """The page Items read, its first row selected and one of its cells changed."""
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.click("1", "0")
    shown.type("55", "##level", "0", "level")


@pytest.mark.parametrize("fails", [False, True])
async def test_the_tab_drops_its_rows_when_a_tool_gave_the_lamps_other_addresses(
    shown: Window, tmp_path: Path, fails: bool
) -> None:
    _with_changes(shown)
    async with _client(shown, tmp_path) as client:
        if fails:
            shown.device.fail[len(shown.device.requests) + 2] = IbusError("No answer")
            with pytest.raises(ToolError, match="No answer"):
                await _data(
                    client, _RUN, page="items", action="swap", row="0", node_id=3
                )
        else:
            await _data(client, _RUN, page="items", action="swap", row="0", node_id=3)
    shown.finish()
    assert shown.shows(S.ADDRESSES_CHANGED) and shown.shows(S.READ_FIRST)
    assert not shown.shows("Lamp") and not shown.rects("Write Levels")
    shown.read()
    assert shown.shows("Lamp") and not shown.shows(S.ADDRESSES_CHANGED)
    # Neither the change nor the selection came back.
    assert shown.shows(S.SELECT_ROW)
    shown.click("Write Levels")
    shown.finish()
    assert [call[1] for call in shown.device.ran] == ["swap"]


@pytest.mark.parametrize("other", [{"node_id": 4}, {"node_id": 3, "channel": 1}])
async def test_other_addresses_elsewhere_leave_the_tab_as_it_is(
    shown: Window, tmp_path: Path, other: dict[str, int]
) -> None:
    _with_changes(shown)
    async with _client(shown, tmp_path) as client:
        await _data(client, _RUN, page="items", action="swap", row="0", **other)
        await _data(client, _RUN, page="items", action="identify", row="0", node_id=3)
    shown.finish()
    assert shown.shows("Lamp") and not shown.shows(S.ADDRESSES_CHANGED)
    shown.click("Write Levels")
    shown.finish()
    assert shown.device.ran[-1][5] == {"0": {"level": 55}}


async def test_a_question_about_a_row_closes_when_a_tool_changed_the_addresses(
    shown: Window, tmp_path: Path
) -> None:
    _with_changes(shown)
    shown.click("Forget…")
    assert shown.shows("Forget the lamp?")
    async with _client(shown, tmp_path) as client:
        await _data(client, _RUN, page="items", action="swap", row="0", node_id=3)
    shown.finish()
    assert not shown.shows("Forget the lamp?") and not shown.rects(S.CONTINUE)
    assert shown.shows(S.ADDRESSES_CHANGED)
    # The tab can be used again.
    shown.read()
    assert shown.shows("Lamp")
    assert [call[1] for call in shown.device.ran] == ["swap"]


@pytest.mark.parametrize("button", ["Write Levels", "Identify"])
async def test_an_action_of_the_tab_waiting_for_a_swap_of_a_tool_is_refused(
    shown: Window, tmp_path: Path, button: str
) -> None:
    _with_changes(shown)
    requests = len(shown.device.requests)
    async with _client(shown, tmp_path) as client:
        # Another device keeps the bus busy until the swap and the action both wait.
        shown.device.hold = True
        first = asyncio.create_task(_data(client, _READ, page="status", node_id=4))
        await _until(lambda: len(shown.device.requests) > requests)
        swap = asyncio.create_task(
            _data(client, _RUN, page="items", action="swap", row="0", node_id=3)
        )
        await _until(lambda: shown.operations.program_queue.waiting_count == 1)
        shown.click(button)
        assert shown.operations.program_queue.waiting_count == 2
        shown.device.hold = False
        await asyncio.gather(first, swap)
        await _until(lambda: not shown.operations.program_queue.active)
    shown.finish()
    assert [call[1] for call in shown.device.ran] == ["swap"]
    assert shown.last.state is OperationState.FAILED
    assert shown.texts.count(S.ADDRESSES_CHANGED) == 1 and not shown.shows("Lamp")


@pytest.mark.parametrize(
    ("args", "refused"),
    [
        ({"page": "items", "action": "identify", "row": "0"}, True),
        ({"page": "items", "action": "write", "edits": {"0": {"level": 5}}}, True),
        ({"page": "detail", "action": "set", "item": 1}, True),
        ({"page": "status", "action": "reset"}, False),
    ],
)
async def test_a_tool_waiting_for_a_swap_does_not_reach_another_lamp(
    shown: Window, tmp_path: Path, args: dict[str, Any], refused: bool
) -> None:
    async with _client(shown, tmp_path) as client:
        shown.device.hold = True
        first = asyncio.create_task(_data(client, _READ, page="status", node_id=4))
        await _until(lambda: bool(shown.device.requests))
        waiting = [
            asyncio.create_task(
                _data(client, _RUN, page="items", action="swap", row="0", node_id=3)
            )
        ]
        await _until(lambda: shown.operations.program_queue.waiting_count == 1)
        waiting.append(asyncio.create_task(_data(client, _RUN, node_id=3, **args)))
        await _until(lambda: shown.operations.program_queue.waiting_count == 2)
        shown.device.hold = False
        await first
        await waiting[0]
        if refused:
            with pytest.raises(ToolError, match="other addresses now"):
                await waiting[1]
        else:
            await waiting[1]
        # Asked again, it runs.
        await _data(client, _RUN, node_id=3, **args)
    assert [call[1] for call in shown.device.ran] == [
        "swap",
        *[args["action"]] * (1 if refused else 2),
    ]
