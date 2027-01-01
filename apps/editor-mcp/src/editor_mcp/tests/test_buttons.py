"""Buttons of the parameter view pressed through MCP, as a click there does: an offline handler
runs right away as one undo step, an online one is queued as a "Parameter Script" operation;
both with the checks of the parameter view."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.buttons_support import APP, ONLINE, _queue, _setup
from editor_mcp.tests.buttons_support import (
    _offline_handlers_end_in_start as _offline_handlers_end_in_start,
)
from editor_mcp.tests.server_support import _data
from editor_mcp.tools.buttons import shown_button
from xknxeditor.app.plugins.project import button_runner
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    QueueItem,
    ScriptRun,
)
from xknxeditor.app.plugins.project.tests.online_runner_ends_support import (
    _Connection,
    with_group_object,
)
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.prod.script import ScriptError

RUN = f"{APP}_B-1"


def _ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


async def _refused(client: Client, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool("project_press_button", args)


async def test_an_offline_button_runs_as_one_undo_step(tmp_path: Path) -> None:
    ctx, _operations, node_id = _setup(tmp_path)
    async with Client(build_server(ctx)) as client:
        address = (await _data(client, "project_get_device", node_id=node_id))[
            "individual_address"
        ]
        result = await _data(
            client,
            "project_press_button",
            button_id=RUN,
            device_address=address,
            expected_project_revision=ctx.api.project.project_revision,
        )
    assert result["state"] == "finished"
    assert (result["text"], result["online"], result["error"]) == ("Run", None, None)
    changed = {p["ref_id"]: p for p in result["changed_parameters"]}
    # The handler adds 2 to A (1); a calculation derives B from it.
    assert changed[_ref(1)]["new_value"] == "3"
    assert _ref(2) in changed
    assert isinstance(changed[_ref(1)]["label"], str)
    history = ctx.api.project.history()
    assert history[0].display_text == S.BUTTON_EXECUTED.format("Run")
    device = ctx.api.project.find_device_by_node_id(node_id)
    assert device.get_param_value(_ref(1)) == "3"


def _with_link(tmp_path: Path) -> tuple[Any, OperationsService, int, list[str]]:
    """A device whose buttons take away its only group object, which is linked to 1/1/1; the
    notices the window shows."""

    def change(application: str) -> str:
        text = with_group_object(application)
        for name in ("offlineButton", "onlineButton"):
            head = f"function {name}(device, online, progress, context) {{"
            assert head in text
            body = 'device.getParameterByName("C").value = 9; return;'
            text = text.replace(head, f"{head} {body}")
        return text

    ctx, operations, node_id = _setup(tmp_path, change)
    project = ctx.api.project
    (obj,) = project.find_device_by_node_id(node_id).com_objects
    group = project.create_group_address("1/1/1", "Light")
    assert project.link_com_object_to_ga(obj.db_id, group, is_sending=True)
    shown: list[str] = []
    ctx.api.warn = shown.append
    return ctx, operations, node_id, shown


def _check_links_undone(ctx: Any, node_id: int, history: int) -> None:
    """The links are gone with one step, and back after it is undone."""
    project = ctx.api.project
    assert len(project.history()) == history + 1
    assert project.find_device_by_node_id(node_id).com_objects == []
    assert project.undo()
    (obj,) = project.find_device_by_node_id(node_id).com_objects
    assert len(project.get_links_for_com_object(obj.db_id)) == 1


@pytest.fixture
def online_bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., None]]:
    """Runs online handlers of a context on a simulated device, without a connection."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    def connect(ctx: Any, operations: OperationsService, node_id: int) -> None:
        ctx.api.project.set_device_commissioning(
            node_id, individual_address_loaded=True
        )
        monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
        runner = operations._online_runner
        monkeypatch.setattr(runner, "_connection", _Connection(loop))

    yield connect
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()


@pytest.mark.parametrize("button_id", [RUN, ONLINE])
async def test_links_a_button_removes_are_in_its_result(
    tmp_path: Path, online_bus: Callable[..., None], button_id: str
) -> None:
    ctx, operations, node_id, shown = _with_link(tmp_path)
    online_bus(ctx, operations, node_id)
    history = len(ctx.api.project.history())
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=button_id, node_id=node_id
        )
        listed = (await _data(client, "connection_operations"))["history"]
    assert (result["state"], result["error"]) == ("finished", None)
    (lost,) = result["lost_links"]
    assert lost["address"] == "1/1/1"
    assert lost["com_object_ref_id"] == f"{APP}_O-1_R-1"
    assert [e["lost_links"] for e in listed] == (
        [[lost]] if button_id == ONLINE else []
    )
    # Told in the result, not in the window.
    assert shown == []
    _check_links_undone(ctx, node_id, history)


@pytest.mark.parametrize("button_id", [RUN, ONLINE])
def test_links_a_button_removes_are_told_in_the_window(
    tmp_path: Path, online_bus: Callable[..., None], button_id: str
) -> None:
    ctx, operations, node_id, shown = _with_link(tmp_path)
    online_bus(ctx, operations, node_id)
    project = ctx.api.project
    history = len(project.history())
    device = project.find_device_by_node_id(node_id)
    button = shown_button(device, button_id)
    assert button is not None
    operations.press_button(device, button)
    wait_until(
        lambda: not operations.program_queue.active and bool(shown), "the script"
    )
    (notice,) = shown
    first, link = notice.splitlines()
    assert first == S.PARAMETER_REMOVED_LINKS(1).format(count=1)
    assert link.endswith("1/1/1 Light") and "Lamp" in link
    _check_links_undone(ctx, node_id, history)


async def test_an_offline_handler_blocks_programming_until_polled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    pending: Future[Any] = Future()
    worker = Mock()
    worker.submit.return_value = pending
    monkeypatch.setattr(button_runner, "default_worker", lambda: worker)
    monkeypatch.setattr(button_runner.ButtonRunner, "WAIT", 0.0)
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=RUN, node_id=node_id, wait=0
        )
    assert result["state"] == "running"
    item = QueueItem(
        node_id=node_id, address="1.1.5", name="Calc", scope=DownloadScope.FULL
    )
    operations.program_queue.enqueue(item)
    assert item.message == S.BUTTON_DEVICE_BUSY
    pending.set_result({})
    operations.button_runner.poll()
    assert not operations.button_runner.busy


async def test_a_failing_offline_button_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, _operations, node_id = _setup(tmp_path)

    def fail(ui: Any, button: UiButton, *, abort: Any, on_log: Any) -> Any:
        on_log("info", "checked")
        raise ScriptError("stop")

    monkeypatch.setattr(button_runner, "run_offline_button", fail)
    entries = len(ctx.api.project.history())
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=RUN, node_id=node_id
        )
    assert (result["state"], result["error"]) == ("failed", "stop")
    assert result["changed_parameters"] == []
    assert result["log"] == [{"level": "info", "message": "checked"}]
    assert len(ctx.api.project.history()) == entries
    # Shown under the button too, as after a click.
    device = ctx.api.project.find_device_by_node_id(node_id)
    assert device.param_errors[RUN] == "stop"


async def test_buttons_the_view_does_not_offer_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    async with Client(build_server(ctx)) as client:
        await _refused(
            client, "shows no button", button_id=f"{APP}_B-9", node_id=node_id
        )
        # Access None: the view shows no button.
        await _refused(
            client, "shows no button", button_id=f"{APP}_B-3", node_id=node_id
        )
        await _refused(client, "read-only", button_id=f"{APP}_B-4", node_id=node_id)
        await _refused(client, "individual address", button_id=ONLINE, node_id=node_id)
        ctx.api.project.set_device_commissioning(
            node_id, individual_address_loaded=True
        )
        await _refused(client, "no KNX connection", button_id=ONLINE, node_id=node_id)
        device = ctx.api.project.find_device_by_node_id(node_id)
        monkeypatch.setattr(type(device), "script_running", property(lambda _: True))
        await _refused(client, S.BUTTON_DEVICE_BUSY, button_id=RUN, node_id=node_id)
        await _refused(client, "exactly one", button_id=RUN)
    assert operations.program_queue.active == []


async def test_an_online_button_runs_in_the_operations_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    ctx.api.project.set_device_commissioning(node_id, individual_address_loaded=True)
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
    started: list[QueueItem] = []

    def start(item: QueueItem) -> Future[Any]:
        started.append(item)
        assert item.script is not None
        item.script.record({_ref(3): ("3", "10")})
        item.script.log.append(("info", "read"))
        done: Future[Any] = Future()
        done.set_result(None)
        return done

    _queue(operations, start)
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=ONLINE, node_id=node_id
        )
    assert [i.origin for i in started] == ["MCP"]
    # Tied to the device as it was when the button was pressed.
    target = started[0].download_target
    assert target is not None and target.matches(ctx.api.project)
    assert (result["state"], result["online"]) == ("finished", "ConnectionOriented")
    assert result["changed_parameters"][0] | {"label": None} == {
        "ref_id": _ref(3),
        "label": None,
        "old_value": "3",
        "new_value": "10",
    }
    assert result["log"] == [{"level": "info", "message": "read"}]
    assert result["operation"]["origin"] == "MCP"
    assert result["operation"]["operation"] == S.SCRIPT_OPERATION


async def test_wait_returns_while_an_online_handler_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    ctx.api.project.set_device_commissioning(node_id, individual_address_loaded=True)
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
    running: Future[Any] = Future()
    _queue(operations, lambda _item: running)
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=ONLINE, node_id=node_id, wait=0
        )
        assert result["state"] == "running"
        # Not canceled: it goes on and ends later.
        running.set_result(None)
        history = (await _data(client, "connection_operations"))["history"]
    assert [(e["state"], e["origin"]) for e in history] == [("finished", "MCP")]


def test_a_script_run_keeps_the_value_before_the_run() -> None:
    run = ScriptRun(UiButton(id=ONLINE, text="Online"))
    run.record({"a": ("1", "2"), "b": (None, "5")})
    run.record({"a": ("2", "3")})
    assert run.changes == {"a": ("1", "3"), "b": (None, "5")}


async def test_a_handler_slower_than_the_first_wait_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    ctx, _operations, node_id = _setup(tmp_path)
    real = button_runner.run_offline_button

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.5)  # longer than the runner's own 0.2 s, as on a busy machine
        return real(*args, **kwargs)

    monkeypatch.setattr(button_runner, "run_offline_button", slow)
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_press_button", button_id=RUN, node_id=node_id, wait=10
        )
    assert result["state"] == "finished"


async def test_guarded_button_reads_changes_made_after_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    project = ctx.api.project
    project.set_device_commissioning(node_id, individual_address_loaded=True)
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
    running: Future[Any] = Future()
    _queue(operations, lambda _item: running)

    def run_on_ui(fn: Callable[[], Any], *, timeout: float) -> Any:
        result = fn()
        if operations.program_queue.active:
            project.set_project_name("Script edit")
            running.set_result(None)
        return result

    ctx.run_on_ui = run_on_ui
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client,
            "project_press_button",
            button_id=ONLINE,
            node_id=node_id,
            expected_project_revision=project.project_revision,
        )
        assert result["state"] == "finished"
