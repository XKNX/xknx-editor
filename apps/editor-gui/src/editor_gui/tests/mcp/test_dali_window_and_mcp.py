"""The DALI commissioning window and the MCP tools on the same gateway (MDT, Theben): after one of
them gave the lamps new addresses, the other programs nothing from its old scan. Both share the
real project, the real operations queue and a simulated gateway."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from fastmcp import Client

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.dali_window import DaliWindow
from editor_gui.plugins.project.tests.dali_window_support import (
    _application as _application,
)
from editor_gui.plugins.project.tests.dali_window_support import _project as _project
from editor_gui.plugins.project.tests.dali_window_support import _window as _window
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.dali_window import lamp
from xknxeditor.app.plugins.project.tests.dali_window_support import (
    GROUPS,
    NEW,
    POST,
    REPLACE,
    SCENES,
)

_INSTALL = "connection_dali_installation"
_PROGRAM = "connection_dali_program_groups"
_SCAN = "connection_dali_scan"
_SCAN_FIRST = "scan the channel first"
_SWAPPED = [lamp(0, 2, 0xA1), lamp(1, 1, 0xA0), lamp(2, 16, 0xA2)]


class _Mcp:
    """An MCP client of the editor the window belongs to."""

    def __init__(self, window: DaliWindow, tmp_path: Path) -> None:
        self.window = window
        ctx = _build_ctx(tmp_path / "mcp")
        operations = window.plugin.operations
        api = replace(
            ctx.api,
            project=window.project,
            connection=window.connection,
            queue_action=operations.enqueue_action,
        )
        self.server = build_server(replace(ctx, api=api))

    def call(self, tool: str, device: int = 0, **options: Any) -> Any:
        node_id = self.window.project.devices[device].node_id

        async def run() -> Any:
            async with Client(self.server) as client:
                return (
                    await client.call_tool(tool, {"node_id": node_id, **options})
                ).data

        return asyncio.run(run())

    def fails(self, match: str, tool: str, **options: Any) -> None:
        with pytest.raises(Exception, match=match):
            self.call(tool, **options)

    def replace_ecg(self) -> Any:
        state = self.call("project_dali_replacement_state")
        return self.call("connection_dali_replace", revision=state["revision"])


@pytest.fixture(name="mcp")
def _mcp(window: DaliWindow, tmp_path: Path) -> _Mcp:
    (tmp_path / "mcp").mkdir()
    return _Mcp(window, tmp_path)


@pytest.fixture(name="background")
def _background(window: DaliWindow) -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(1) as pool:
        yield pool
        if (
            window.held
        ):  # a test that failed: the call would wait for the gateway forever
            window.release()


def _until(done: Callable[[], bool], call: Future[Any]) -> None:
    """Wait until the MCP ``call`` in the background got as far as ``done``."""
    while not done():
        assert not call.done(), call.exception()
        time.sleep(0.005)


def _change(slot: int = 0, group: int = 6) -> dict[str, Any]:
    return {"groups": [{"slot": slot, "group": group}]}


def _scan(window: DaliWindow) -> None:
    window.click(M.DALI_SCAN)
    window.settle()


def _edit(window: DaliWindow) -> None:
    """Changes in the window that are not programmed yet."""
    _scan(window)
    window.group(0, "7")
    window.level(2, 50)


_BY_MCP: dict[str, Callable[[_Mcp], Any]] = {
    "new": lambda mcp: mcp.call(_INSTALL, installation="new"),
    "post": lambda mcp: mcp.call(_INSTALL, installation="post"),
    "replace": _Mcp.replace_ecg,
}


@pytest.mark.parametrize("failure", [None, RuntimeError("no answer")])
@pytest.mark.parametrize("kind", _BY_MCP)
def test_after_an_installation_over_mcp_the_window_waits_for_a_scan(
    window: DaliWindow, mcp: _Mcp, kind: str, failure: Exception | None
) -> None:
    _edit(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    window.gateway.found[0] = _SWAPPED
    window.gateway.failure = failure
    if failure is None:
        _BY_MCP[kind](mcp)
    else:
        with pytest.raises(Exception, match="no answer"):
            _BY_MCP[kind](mcp)
    assert window.gateway.sent == [(kind, 0)]
    assert M.DALI_SCAN_OUTDATED in window.settle()
    assert window.groups()[0] == "7"  # the change is still there
    for button, question in (
        (GROUPS, S.DALI_CONFIRM_ASSIGNMENT),
        (SCENES, S.DALI_CONFIRM_SCENES),
    ):
        window.click(button)
        assert question not in window.settle()
    assert window.gateway.sent == [(kind, 0)]


def test_the_next_scan_keeps_the_changes_of_the_same_lamps_and_names_the_others(
    window: DaliWindow, mcp: _Mcp
) -> None:
    _edit(window)
    window.group(2, "9")
    window.gateway.found[0] = _SWAPPED
    _BY_MCP["new"](mcp)
    _scan(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    assert S.DALI_LAMP_EDITS_LOST.format(changes="#0 (7)") in window.texts
    assert window.groups() == {0: "2", 1: "1", 2: "9"}
    window.confirm(GROUPS)
    window.confirm(SCENES)
    assert window.gateway.sent[1:] == [
        ("groups", 0, {2: (2, 9)}),
        ("scenes", 0, {0: {2: 50}}),
    ]


@pytest.mark.parametrize("button", [GROUPS, SCENES])
def test_a_question_open_during_the_installation_programs_nothing(
    window: DaliWindow, mcp: _Mcp, button: str
) -> None:
    _edit(window)
    window.click(button)
    window.settle()
    _BY_MCP["new"](mcp)
    started = window.started
    window.click(S.DALI_CONTINUE)
    assert M.DALI_SCAN_OUTDATED in window.settle()
    assert window.started == started and window.gateway.sent == [("new", 0)]


@pytest.mark.parametrize("button", [GROUPS, SCENES])
def test_what_the_window_queued_behind_the_installation_is_refused(
    window: DaliWindow, mcp: _Mcp, background: ThreadPoolExecutor, button: str
) -> None:
    _edit(window)
    window.gateway.found[0] = _SWAPPED
    window.hold = True
    call = background.submit(_BY_MCP["new"], mcp)
    _until(lambda: bool(window.held), call)
    window.confirm(button)
    window.release()
    call.result()
    assert any(M.DALI_SCAN_OUTDATED in text for text in window.settle())
    assert window.gateway.sent == [("new", 0)]
    assert window.groups()[0] == "7"
    assert (
        window.project.device_binary_data(window.device, "DaliGC16-Backup-Store")
        is None
    )


def test_an_installation_that_never_started_leaves_the_scan_good(
    window: DaliWindow, mcp: _Mcp
) -> None:
    _edit(window)
    window.connection.block_bus_writes = True
    mcp.fails("Block Bus Writes", _INSTALL, installation="new")
    window.connection.block_bus_writes = False
    assert M.DALI_SCAN_OUTDATED not in window.settle()
    window.confirm(GROUPS)
    assert window.gateway.sent == [("groups", 0, {0: (0, 7)})]


@pytest.mark.parametrize("failure", [None, RuntimeError("no answer")])
@pytest.mark.parametrize("button", [NEW, POST, REPLACE])
def test_after_an_installation_in_the_window_mcp_needs_a_scan(
    window: DaliWindow, mcp: _Mcp, button: str, failure: Exception | None
) -> None:
    mcp.call(_SCAN)
    window.gateway.found[0] = _SWAPPED
    window.gateway.failure = failure
    window.confirm(button)
    window.gateway.sent.clear()
    mcp.fails(_SCAN_FIRST, _PROGRAM, **_change())
    assert not window.gateway.sent
    mcp.call(_SCAN)
    mcp.call(_PROGRAM, **_change())
    assert window.gateway.sent == [("groups", 0, {0: (0, 6)})]


def test_what_mcp_queued_behind_the_installation_is_refused(
    window: DaliWindow, mcp: _Mcp, background: ThreadPoolExecutor
) -> None:
    mcp.call(_SCAN)
    window.hold = True
    window.confirm(NEW)
    call = background.submit(mcp.call, _PROGRAM, **_change())
    queue = window.plugin.operations.program_queue
    _until(lambda: bool(queue.queued), call)
    window.release()
    with pytest.raises(Exception, match="new addresses"):
        call.result()
    assert window.gateway.sent == [("new", 0)]


def test_a_scan_queued_behind_the_installation_is_good(
    window: DaliWindow, mcp: _Mcp, background: ThreadPoolExecutor
) -> None:
    window.gateway.found[0] = _SWAPPED
    window.hold = True
    window.confirm(NEW)
    call = background.submit(mcp.call, _SCAN)
    queue = window.plugin.operations.program_queue
    _until(lambda: bool(queue.queued), call)
    window.release()
    call.result()
    mcp.call(_PROGRAM, **_change())
    assert window.gateway.sent == [("new", 0), ("groups", 0, {0: (0, 6)})]


def test_the_other_channel_and_the_other_gateway_keep_their_scan(
    window: DaliWindow, mcp: _Mcp
) -> None:
    _edit(window)
    window.channel(1)
    _scan(window)
    window.group(0, "8")
    mcp.call(_SCAN, device=1)
    _BY_MCP["new"](mcp)
    assert M.DALI_SCAN_OUTDATED not in window.settle()
    window.confirm(GROUPS)
    mcp.call(_PROGRAM, device=1, **_change())
    assert window.gateway.sent == [
        ("new", 0),
        ("groups", 1, {0: (0, 8)}),
        ("groups", 0, {0: (0, 6)}),
    ]
    window.channel(0)
    assert M.DALI_SCAN_OUTDATED in window.settle()
    _scan(window)
    mcp.call(_INSTALL, installation="new", channel=1)
    assert M.DALI_SCAN_OUTDATED not in window.settle()
    window.channel(1)
    assert M.DALI_SCAN_OUTDATED in window.settle()


def test_an_installation_of_the_project_before_changes_nothing_in_the_next(
    window: DaliWindow, mcp: _Mcp, background: ThreadPoolExecutor, tmp_path: Path
) -> None:
    window.hold = True
    call = background.submit(_BY_MCP["new"], mcp)
    _until(lambda: bool(window.held), call)
    window.project.save_as(tmp_path / "copy.xknx")
    window.release()
    with pytest.raises(Exception, match="project"):
        call.result()
    assert window.gateway.sent == [("new", 0)]
    assert window.project.dali_lamps.version(window.device.node_id, 0) == 0
    _edit(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    window.confirm(GROUPS)
    assert window.gateway.sent[1:] == [("groups", 0, {0: (0, 7)})]


def test_after_numbers_changed_over_mcp_the_window_waits_for_a_scan(
    window: DaliWindow, mcp: _Mcp
) -> None:
    """The window would give the lamps their old numbers back with the next group."""
    _edit(window)
    mcp.call(_SCAN)
    done = mcp.call(_PROGRAM, groups=[{"slot": 0, "ecg_number": 1}])
    assert [(a["slot"], a["ecg_number"], a["group"]) for a in done["assignments"]] == [
        (0, 1, 2),
        (1, 0, 1),
    ]
    assert M.DALI_SCAN_OUTDATED in window.settle()
    window.click(GROUPS)
    assert S.DALI_CONFIRM_ASSIGNMENT not in window.settle()
    # The client that did it goes on with its own scan.
    mcp.call(_PROGRAM, **_change(1, 9))
    assert window.gateway.sent[1:] == [("groups", 0, {1: (0, 9)})]


@pytest.mark.parametrize("change", ["group", "number"])
def test_after_the_window_programmed_an_assignment_the_client_needs_a_scan(
    window: DaliWindow, mcp: _Mcp, change: str
) -> None:
    """The client would write the group back that the lamp had in its scan."""
    mcp.call(_SCAN)
    _scan(window)
    if change == "group":
        window.group(0, "7")
    else:
        window.number(0, "9")
    window.confirm(GROUPS)
    number = {"groups": [{"slot": 0, "ecg_number": 9}]}
    mcp.fails(_SCAN_FIRST, _PROGRAM, **number)
    mcp.call(_SCAN)
    done = mcp.call(_PROGRAM, **number)
    group = 7 if change == "group" else 1
    assert done["assignments"] == [{"slot": 0, "ecg_number": 9, "group": group}]


def test_after_a_group_programmed_over_mcp_the_window_waits_for_a_scan(
    window: DaliWindow, mcp: _Mcp
) -> None:
    _edit(window)
    mcp.call(_SCAN)
    mcp.call(_PROGRAM, **_change(1, 9))
    assert M.DALI_SCAN_OUTDATED in window.settle()
    _scan(window)
    assert window.groups()[1] == "9" and window.groups()[0] == "7"
