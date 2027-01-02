"""The Gira DALI window and the MCP tools on the same gateway: after a search over MCP, or one that
did not finish, the window neither saves its old scan in the project nor programs groups by it."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.gira_dali_support import _bind_programmer, _FakeGiraProgrammer
from editor_mcp.tests.server_support import _build_ctx
from editor_mcp.tests.structure_support import _error
from fastmcp import Client

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.gira_dali_window import GiraWindow
from editor_gui.plugins.project.tests.gira_dali_window import gira_window as gira_window
from editor_gui.plugins.project.ui import gira_dali as dali_ui
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.dali.gira_model import PID_EVG_ADDRESSES

_SEARCH = "connection_gira_dali_search"
_PROGRAM = "connection_gira_dali_program"
_RESET = "connection_gira_dali_reset"


@pytest.fixture(name="ctx")
def _ctx(
    window: GiraWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> McpContext:
    """MCP on the project and the device of the window."""
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(
        ctx.api.project, "find_device_by_node_id", {30: window.device}.get
    )
    window.panel._project.dali_lamps = ctx.api.project.dali_lamps
    return ctx


async def _call(ctx: McpContext, tool: str, **options: Any) -> None:
    async with Client(build_server(ctx)) as client:
        await client.call_tool(tool, options)


async def _scan(window: GiraWindow) -> None:
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    window.frame()
    assert M.DALI_SCAN_OUTDATED not in window.messages
    assert S.GIRA_DALI_NO_BUS_SCAN not in window.messages


@pytest.mark.parametrize(
    ("tool", "options", "renumbers"),
    [
        (_SEARCH, {"partial": True}, True),
        (_SEARCH, {"partial": False}, True),
        (_SEARCH, {"sensors": True}, True),
        (_PROGRAM, {"mode": "short_addresses", "sync_to_project": False}, True),
        (_RESET, {"target": "evgs"}, True),
        (_RESET, {"target": "groups"}, False),
        (_PROGRAM, {"mode": "groups", "sync_to_project": False}, False),
    ],
)
async def test_an_old_scan_is_neither_saved_nor_programmed(
    window: GiraWindow,
    ctx: McpContext,
    tool: str,
    options: dict[str, Any],
    renumbers: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dali_ui, "dialog_buttons", lambda *_, **_options: None)
    window.gateway._tables[11, PID_EVG_ADDRESSES] = (
        (0x0ABCDE).to_bytes(3, "big") + b"\xff" * 189,
        3,
    )
    await _scan(window)
    _bind_programmer(ctx, _FakeGiraProgrammer())
    await _call(ctx, tool, node_id=30, **options)
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    assert not window.clicked and not window.edits
    assert (S.GIRA_DALI_GROUPS_OUTDATED in window.messages) is not renumbers
    assert (M.DALI_SCAN_OUTDATED in window.messages) is renumbers
    window.frame(M.DALI_PROGRAM_GROUPS)
    assert (S.GIRA_DALI_CONFIRM_PROGRAM_GROUPS in window.messages) is not renumbers
    await _scan(window)
    # The project takes over the ECG the gateway has there now.
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    monkeypatch.setattr(dali_ui, "dialog_buttons", lambda *_, **_options: 0)
    window.frame(M.DALI_PROGRAM_GROUPS)
    await window.execute(writes=True)
    assert window.gateway.writes


async def test_a_search_in_the_window_that_failed_needs_a_scan(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _scan(window)
    monkeypatch.setattr(
        dali_ui, "search_evgs", AsyncMock(side_effect=OSError("no answer"))
    )
    window.frame(M.GIRA_DALI_SEARCH_NEW)
    with pytest.raises(OSError, match="no answer"):
        await window.execute(writes=True)
    window.frame()
    assert M.DALI_SCAN_OUTDATED in window.messages
    await _scan(window)


async def test_groups_queued_behind_a_search_are_refused(
    window: GiraWindow, ctx: McpContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _scan(window)
    monkeypatch.setattr(dali_ui, "dialog_buttons", lambda *_, **_options: 0)
    window.frame(M.DALI_PROGRAM_GROUPS)
    _bind_programmer(ctx, _FakeGiraProgrammer())
    await _call(ctx, _SEARCH, node_id=30)
    with pytest.raises(ValueError, match="new addresses"):
        await window.execute(writes=True)
    assert not window.gateway.writes


async def test_a_result_is_saved_before_a_later_search(
    window: GiraWindow, ctx: McpContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not in the next frame the window is shown in, which can be much later."""
    monkeypatch.setattr(dali_ui, "dialog_buttons", lambda *_, **_options: 0)
    window.frame(M.DALI_PROGRAM_GROUPS)
    await window.execute(writes=True)
    _bind_programmer(ctx, _FakeGiraProgrammer())
    assert len(window.edits) == 1
    await _call(ctx, _SEARCH, node_id=30)
    window.frame()
    assert len(window.edits) == 1
    assert M.DALI_SCAN_OUTDATED in window.messages


async def test_a_question_open_during_the_search_programs_nothing(
    window: GiraWindow, ctx: McpContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _scan(window)
    answers: list[int | None] = [None, 0]
    monkeypatch.setattr(
        dali_ui, "dialog_buttons", lambda *_, **_options: answers.pop(0)
    )
    window.frame(M.DALI_PROGRAM_GROUPS)
    _bind_programmer(ctx, _FakeGiraProgrammer())
    await _call(ctx, _SEARCH, node_id=30)
    window.frame()
    assert not answers and not window.pending
    assert M.DALI_SCAN_OUTDATED in window.messages


async def test_groups_mcp_queued_behind_a_search_are_refused(
    window: GiraWindow, ctx: McpContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    programmer = _FakeGiraProgrammer()
    _bind_programmer(ctx, programmer)
    run = ctx.api.connection.run_gira_dali

    def behind_a_search(device: Any, op: Any, *, writes: bool) -> Future[Any] | None:
        ctx.api.project.dali_lamps.changed(30, 0)
        return run(device, op, writes=writes)

    monkeypatch.setattr(ctx.api.connection, "run_gira_dali", behind_a_search)
    async with Client(build_server(ctx)) as client:
        await _error(client, _PROGRAM, "new addresses", node_id=30, mode="groups")
    assert not programmer.writes
