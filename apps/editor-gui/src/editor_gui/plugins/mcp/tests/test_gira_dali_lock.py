"""MCP tells when a Gira DALI line may still be locked and when a search has no numbers."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tests.test_gira_dali import (
    _attach_fake_gira_device,
    _FakeGiraProgrammer,
)
from editor_gui.plugins.mcp.tests.test_server import _build_ctx, _data
from editor_gui.plugins.mcp.tools import connection as connection_tools
from editor_gui.plugins.project.messages import S
from editor_gui.tests.gira_bus import (
    FIRST_ERROR,
    RELEASE_ERROR,
    LockProgrammer,
    gira_bus,
    queued_operations,
)
from xknxeditor.dali.gira_commissioning import reset_evgs

# With the operations queue of the editor, and directly as in a server without a window.
both = pytest.mark.parametrize("queued", [True, False])


def _ctx(tmp_path: Path, queued: bool) -> Any:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    if queued:
        operations = queued_operations(ctx.api)
        ctx.api.queue_action = operations.enqueue_action
        ctx.api.cancel_operation = operations.program_queue.cancel_item
    return ctx


async def _refused(ctx: Any) -> str:
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError) as error:
            await _data(client, "connection_gira_dali_reset", node_id=30, target="evgs")
    return str(error.value)


@both
@pytest.mark.parametrize(
    ("command", "releases"), [("fails", False), ("fails", True), ("ends", False)]
)
async def test_the_lock_is_told_after_the_first_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    queued: bool,
    command: str,
    releases: bool,
) -> None:
    ctx = _ctx(tmp_path, queued)
    programmer = LockProgrammer(_FakeGiraProgrammer(), command, releases=releases)
    with gira_bus(monkeypatch, ctx.api.connection, programmer):
        message = await _refused(ctx)
    assert (FIRST_ERROR if command == "fails" else RELEASE_ERROR) in message
    assert message.endswith(S.GIRA_DALI_MAY_BE_LOCKED) == (not releases)


@both
@pytest.mark.parametrize("releases", [False, True])
async def test_the_lock_is_told_after_a_command_that_took_too_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool, releases: bool
) -> None:
    ctx = _ctx(tmp_path, queued)
    programmer = LockProgrammer(_FakeGiraProgrammer(), "hangs", releases=releases)

    def too_long(*_: Any) -> Any:
        assert programmer.reached.wait(30)
        raise TimeoutError

    monkeypatch.setattr(connection_tools, "_await_result", too_long)
    with gira_bus(monkeypatch, ctx.api.connection, programmer):
        message = await _refused(ctx)
    assert "and was canceled" in message
    assert S.OPERATION_CANCELED_BY_USER not in message
    assert message.endswith(S.GIRA_DALI_MAY_BE_LOCKED) == (not releases)


@both
@pytest.mark.parametrize("sensors", [False, True])
async def test_the_numbers_of_a_search_are_null_when_not_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool, sensors: bool
) -> None:
    ctx = _ctx(tmp_path, queued)
    programmer = LockProgrammer(_FakeGiraProgrammer(), "idle", releases=True)
    async with Client(build_server(ctx)) as client:
        with gira_bus(monkeypatch, ctx.api.connection, programmer):
            result = await _data(
                client, "connection_gira_dali_search", node_id=30, sensors=sensors
            )
        (tool,) = [
            t
            for t in await client.list_tools()
            if t.name == "connection_gira_dali_search"
        ]
    assert result["search"] == {
        "sensors": sensors,
        "partial": True,
        "total_found": None,
        "new_found": None,
        "state": None,
    }
    # The scan shows what is there.
    assert (result["ecg_count"], result["control_device_count"]) == (1, 1)
    assert "are null" in (tool.description or "")


async def test_an_error_of_its_own_after_the_time_is_up_tells_of_the_lock() -> None:
    """The command failed by itself while it was canceled."""
    programmer: Any = LockProgrammer(_FakeGiraProgrammer(), "fails", releases=False)
    with pytest.raises(ConnectionError) as error:
        await reset_evgs(programmer)

    class Service(ConnectionService):
        def cancel_operation(self, future: Future[Any]) -> None:
            future.set_exception(error.value)

    with pytest.raises(ToolError) as told:
        connection_tools.await_operation(Service(), Future(), 0, "Reset")
    assert "Reset did not finish within 0 s and was canceled" in str(told.value)
    assert str(told.value).endswith(S.GIRA_DALI_MAY_BE_LOCKED)
