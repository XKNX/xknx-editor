"""Bus operations through MCP: a call that cannot start says why, and one that does not end in
time is canceled, so it does not keep the bus from the next call."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from xknx.telegram import IndividualAddress

from editor_mcp.server import build_server
from editor_mcp.tests.operations_support import _devices
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from editor_mcp.tools.connection import (
    await_operation,
    finished,
    not_started,
    wait_for_operation,
)
from xknxeditor.app.plugins.connection.service import ConnectionService


class _Service:
    """The parts of the connection service the waits read."""

    busmonitor_active = False

    def __init__(self, busy: tuple[str, str] | None = None, xknx: Any = None) -> None:
        self.busy = busy
        self.xknx = xknx
        self.canceled: list[Future[Any]] = []
        self.refusal: str | None = None

    def take_refusal(self, *, common: bool = False) -> str | None:
        refusal, self.refusal = self.refusal, None
        return refusal

    @property
    def busy_operation(self) -> tuple[str, str] | None:
        return self.busy

    def cancel_operation(self, future: Future[Any]) -> None:
        self.canceled.append(future)
        future.cancel()


def test_another_operation_on_the_bus_is_named() -> None:
    service: Any = _Service(busy=("test", "1.1.25"), xknx=object())
    assert str(not_started(service, "the evaluation")) == (
        "the evaluation could not start: a download preview (1.1.25) is still running on "
        "the bus; wait until it has ended"
    )
    service.busy = ("recover", "1.0.1..1.0.20")
    assert "a project recovery (1.0.1..1.0.20)" in str(
        not_started(service, "programming")
    )
    # An operation kind without a name of its own keeps its kind.
    service.busy = ("calibrate", "1.1.1")
    assert "calibrate (1.1.1)" in str(not_started(service, "the restart"))


def test_a_missing_connection_and_other_reasons() -> None:
    assert str(not_started(_Service(), "the reset")) == (
        "the reset could not start (no KNX connection)"
    )
    service = _Service()
    service.busmonitor_active = True
    assert str(not_started(cast(Any, service), "the reset")).startswith(
        "the reset could not start: the bus monitor is running"
    )
    assert "see the editor log" in str(
        not_started(_Service(xknx=object()), "the reset")
    )
    # the reason the connection refused it with, e.g. local device access
    service = _Service(xknx=object())
    service.refusal = "only the own device 1.0.2 can be reached, not 1.1.9."
    assert str(not_started(cast(Any, service), "the reset")) == (
        "the reset could not start: only the own device 1.0.2 can be reached, not 1.1.9."
    )


def test_an_operation_ending_in_time_returns_its_result() -> None:
    service: Any = _Service()
    future: Future[Any] = Future()
    future.set_result(42)
    assert await_operation(service, future, 1.0, "the read") == 42
    assert service.canceled == []


def test_an_operation_failing_raises_its_error() -> None:
    service: Any = _Service()
    future: Future[Any] = Future()
    future.set_exception(ValueError("no answer"))
    with pytest.raises(ValueError, match="no answer"):
        await_operation(service, future, 1.0, "the read")
    assert service.canceled == []


@pytest.mark.parametrize("ticking", [False, True])
@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            TimeoutError("no answer from the gateway"),
            "the read timed out: no answer from the gateway",
        ),
        (TimeoutError(), "the read timed out"),
    ],
)
def test_an_operation_ending_with_its_own_timeout_is_not_called_canceled(
    error: TimeoutError, text: str, ticking: bool
) -> None:
    service: Any = _Service()
    future: Future[Any] = Future()
    future.set_exception(error)
    with pytest.raises(ToolError) as raised:
        await_operation(
            service, future, 60.0, "the read", (lambda: None) if ticking else None
        )
    assert str(raised.value) == text
    assert service.canceled == []


def test_an_operation_running_too_long_is_canceled() -> None:
    service: Any = _Service()
    future: Future[Any] = Future()
    started = time.monotonic()
    with pytest.raises(ToolError) as raised:
        await_operation(service, future, 0.1, "the evaluation")
    assert str(raised.value) == (
        "the evaluation did not finish within 0.1 s and was canceled"
    )
    assert service.canceled == [future]
    # It does not wait out the unwind time for an operation that is already canceled.
    assert time.monotonic() - started < 5


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_an_evaluation_running_too_long_frees_the_bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview that does not end within its timeout is canceled; until then a second one
    is refused with the running operation named, afterwards it starts again."""
    ctx = _build_ctx(tmp_path)
    connection = ctx.api.connection
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    started: list[Future[Any]] = []

    def evaluate_device(device: Any, *args: Any) -> Future[Any] | None:
        # As the service does: the operation holds the bus until its future ends.
        if not connection.begin_operation("test", device.individual_address):
            return None
        future: Future[Any] = Future()
        future.add_done_callback(lambda _: connection.end_operation())
        started.append(future)
        return future

    monkeypatch.setattr(connection, "evaluate_device", evaluate_device)
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.25")
        with pytest.raises(
            ToolError, match=r"did not finish within 0\.2 s and was canceled"
        ):
            await client.call_tool(
                "connection_evaluate_device", {"node_id": node_id, "timeout": 0.2}
            )
        assert started[0].cancelled()
        assert connection.busy_operation is None

        assert connection.begin_operation("program", "1.1.6")
        with pytest.raises(ToolError, match=r"a download \(1\.1\.6\) is still running"):
            await client.call_tool("connection_evaluate_device", {"node_id": node_id})
        connection.end_operation()

        with pytest.raises(ToolError, match="did not finish"):
            await client.call_tool(
                "connection_evaluate_device", {"node_id": node_id, "timeout": 0.2}
            )
    assert len(started) == 2


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_the_evaluation_defaults_to_the_download_timeout(tmp_path: Path) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        tools = {t.name: t for t in await client.list_tools()}
    evaluate = tools["connection_evaluate_device"].input_schema["properties"]["timeout"]
    program = tools["connection_program_device"].input_schema["properties"]["timeout"]
    assert evaluate["default"] == program["default"] == 300.0


def test_a_progress_wait_ticks_until_the_operation_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a tick callback the wait wakes every poll interval (to push progress) instead of
    blocking on one long ``result`` call, and still returns the result once it arrives."""
    from editor_mcp.tools import connection

    monkeypatch.setattr(connection, "_PROGRESS_POLL", 0.01)
    future: Future[Any] = Future()
    ticks = 0

    def on_tick() -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 3:
            future.set_result("done")

    assert connection._await_result(future, 5.0, on_tick) == "done"
    assert ticks == 3


def test_a_progress_wait_still_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    from editor_mcp.tools.connection import _await_result

    monkeypatch.setattr("editor_mcp.tools.connection._PROGRESS_POLL", 0.01)
    future: Future[Any] = Future()
    with pytest.raises(TimeoutError):
        _await_result(future, 0.05, lambda: None)


def test_a_progress_wait_returns_a_future_that_finished_just_past_the_deadline() -> (
    None
):
    """A result set during a (possibly slow) tick must be returned, not reported as a timeout."""
    from editor_mcp.tools.connection import _await_result

    future: Future[Any] = Future()
    future.set_result("done")
    assert _await_result(future, 0.0, lambda: None) == "done"


def test_a_progress_wait_surfaces_a_future_that_raised_timeout_without_spinning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A future that itself completed with a TimeoutError must surface at once, not spin the poll
    loop (which cannot tell that exception from a per-poll timeout) until the deadline."""
    from editor_mcp.tools import connection

    monkeypatch.setattr(connection, "_PROGRESS_POLL", 0.01)
    future: Future[Any] = Future()
    future.set_exception(TimeoutError("the device did not answer"))
    ticks = 0

    def on_tick() -> None:
        nonlocal ticks
        ticks += 1

    with pytest.raises(TimeoutError, match="did not answer"):
        connection._await_result(future, 5.0, on_tick)
    assert ticks == 0  # surfaced immediately, no spinning


def test_the_download_progress_reporter_forwards_the_running_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reporter reads the running download's ``(done, total)`` for its own address and forwards
    it; it is None without a client context or an address, and sends nothing while nothing runs."""
    from editor_mcp.tools import connection

    sent: list[tuple[float, float | None, str | None]] = []
    monkeypatch.setattr(
        connection, "send_progress", lambda ctx, p, t, m: sent.append((p, t, m))
    )

    class _Download:
        def __init__(self, progress: tuple[int, int] | None) -> None:
            self.progress = progress

        def busy_progress_for(self, address: str) -> tuple[int, int] | None:
            return self.progress if address == "1.1.5" else None

    service = _Download((3, 10))
    tick = connection._download_progress(service, object(), "1.1.5")
    assert tick is not None
    tick()
    assert sent == [(3.0, 10.0, "Programming")]

    service.progress = None  # no load control running yet
    tick()
    assert sent == [(3.0, 10.0, "Programming")]  # unchanged

    # No context, no address -> no reporter.
    assert connection._download_progress(service, None, "1.1.5") is None
    assert connection._download_progress(service, object(), None) is None


def test_a_queued_operation_does_not_report_another_operations_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``busy_progress_for`` ties the ownership check to the read, so a wait for device B reports
    nothing while device A holds the bus, and only B's own progress once B runs."""
    from xknxeditor.app.plugins.connection.service import ConnectionService

    sent: list[tuple[float, float | None, str | None]] = []
    monkeypatch.setattr(
        "editor_mcp.tools.connection.send_progress",
        lambda ctx, p, t, m: sent.append((p, t, m)),
    )
    from editor_mcp.tools import connection

    service = ConnectionService()
    assert service.begin_operation("program", "1.1.1")
    service._on_program_progress(9, 10)

    tick_b = connection._download_progress(service, object(), "1.1.2")  # waiting for B
    assert tick_b is not None
    tick_b()
    assert sent == []  # A's progress is not reported under B's token

    service.end_operation()
    assert service.begin_operation("program", "1.1.2")
    service._on_program_progress(1, 20)
    tick_b()
    assert sent == [(1.0, 20.0, "Programming")]


def test_send_progress_without_a_context_is_a_noop() -> None:
    from editor_mcp.context import send_progress

    assert send_progress(None, 1.0, 2.0, "x") is None


def test_timeout_after_a_successful_download_does_not_claim_cancellation(
    tmp_path: Path,
) -> None:
    from editor_mcp.tests.server_support import _hold_project_lock
    from editor_mcp.tools.connection import wait_for_operation
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        ProgramQueue,
        QueueItem,
    )
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    bus: Future[bytes] = Future()
    saved: list[bytes] = []
    queue = ProgramQueue(
        is_busy=lambda: False, start=lambda item: bus, io_lock=ctx.api.project.io_lock
    )
    ctx.api.cancel_operation = queue.cancel_item
    item = QueueItem(1, "1.1.5", "Dimmer", DownloadScope.FULL, ended=Future())
    item.finish_download = lambda done: saved.append(done.result())
    queue.enqueue(item)
    with _hold_project_lock(ctx):
        bus.set_result(b"123456")
        with pytest.raises(
            ToolError, match=r"device was programmed.*pending.*Do not retry.*bus again"
        ):
            wait_for_operation(ctx, item, 0)
        assert not item.canceled_by_user
        assert not saved
    queue.tick()
    assert item.state is OperationState.FINISHED
    assert saved == [b"123456"]


@pytest.mark.parametrize("completed", [True, False])
def test_queued_timeout_rechecks_completion_before_canceling(
    tmp_path: Path, completed: bool
) -> None:
    from editor_mcp.tools.connection import wait_for_operation
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    bus: Future[bytes] = Future()
    queue = ProgramQueue(is_busy=lambda: False, start=lambda item: bus)
    ctx.api.cancel_operation = queue.cancel_item
    item = QueueItem(1, "1.1.5", "Dimmer", DownloadScope.FULL, ended=Future())
    queue.enqueue(item)

    def run_on_ui(fn: Any) -> Any:
        if completed:
            bus.set_result(b"123456")
        return fn()

    ctx.run_on_ui = run_on_ui
    if completed:
        assert wait_for_operation(ctx, item, 0) is item
        assert not item.canceled_by_user
    else:
        with pytest.raises(ToolError, match="was canceled"):
            wait_for_operation(ctx, item, 0)
        assert bus.cancelled()


@pytest.mark.parametrize("unwind", [0.0, 5.0])
@pytest.mark.parametrize(
    ("asked", "reason"),
    [
        (
            "serial_number_question",
            "it was waiting for an answer: the device has the serial number 00FAD6B25D85, the "
            "project 00FAE70AA822 (connection_answer_serial_number)",
        ),
        (
            "full_download_question",
            "it was waiting for an answer: whether to overwrite the application in the device "
            "(connection_answer_overwrite)",
        ),
        (
            "devices_to_forget",
            "it was waiting for an answer: whether the DALI gateway may forget 2 lamps and "
            "sensors the project does not know (connection_answer_overwrite; to keep them, "
            "answer false and use connection_gira_dali_sync for each DALI line first)",
        ),
        ("answered", None),
        (None, None),
    ],
)
def test_a_timeout_names_the_question_nobody_answered(
    tmp_path: Path, asked: str | None, reason: str | None, unwind: float
) -> None:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    bus: Future[Any] = Future()
    queue = ProgramQueue(is_busy=lambda: False, start=lambda item: bus)
    item = QueueItem(1, "1.1.5", "Dimmer", DownloadScope.FULL, ended=Future())
    queue.enqueue(item)
    item.serial_number_asked = (
        bytes.fromhex("00FAD6B25D85"),
        bytes.fromhex("00FAE70AA822"),
    )
    question: Future[bool] = Future()
    if asked == "full_download_question":
        item.full_download_question = question
    elif asked == "devices_to_forget":
        item.full_download_question, item.devices_to_forget = question, 2
    elif asked is not None:
        item.serial_number_question = question
    if asked == "answered":
        question.set_result(True)

    def cancel(canceled: QueueItem) -> None:
        # The end of the download takes its question back.
        queue.cancel_item(canceled)
        item.full_download_question = item.serial_number_question = None

    ctx.api.cancel_operation = cancel
    with pytest.raises(ToolError) as raised:
        wait_for_operation(ctx, item, 0, unwind=unwind)
    ended = "the operation did not finish within 0 s and was canceled"
    assert str(raised.value) == (f"{ended}; {reason}" if reason else ended)


def test_a_timeout_says_that_a_yes_would_load_more_than_was_started(
    tmp_path: Path,
) -> None:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    bus: Future[Any] = Future()
    queue = ProgramQueue(is_busy=lambda: False, start=lambda item: bus)
    item = QueueItem(1, "1.1.5", "Dimmer", DownloadScope.PARAMETERS, ended=Future())
    queue.enqueue(item)
    item.serial_number_asked = (b"123456", b"654321")
    item.serial_number_question = Future()
    ctx.api.cancel_operation = queue.cancel_item
    with pytest.raises(
        ToolError, match="loads everything into that device, as scope APPLICATION"
    ):
        wait_for_operation(ctx, item, 0)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize("connecting", [False, True])
async def test_download_timeout_names_select_connection(
    tmp_path: Path, connecting: bool
) -> None:
    from xknxeditor.app.plugins.connection.session import ConnectionSession

    ctx = _build_ctx(tmp_path)
    assert ctx.api.operations is not None
    ctx.api.queue_program = ctx.api.operations.enqueue_program
    session = ConnectionSession(ctx.api)
    ctx.live_connection = session.controller

    def select_connection() -> None:
        session.select_open = True
        if connecting:
            from xknxeditor.app.plugins.connection.state import ConnectionState

            ctx.api.connection.state = ConnectionState.CONNECTING

    session.set_dialogs(select_connection, lambda _: "")
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        with pytest.raises(ToolError) as raised:
            await _data(
                client,
                "connection_program_device",
                node_id=node_id,
                scope="FULL",
                timeout=0,
            )
    assert session.select_open
    message = str(raised.value)
    assert "was canceled" in message
    if connecting:
        assert "Select Connection" not in message
        return
    assert "Select Connection" in message
    assert "connection_connect" in message
    assert "connection_set_project_connection" in message


@pytest.mark.parametrize("sent", [True, False, None])
def test_a_reset_that_was_sent_is_not_told_as_canceled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent: bool | None
) -> None:
    """The timeout ends the wait for the device's answer, but not a reset that is on its way."""
    from editor_mcp.tools import connection as connection_tools
    from editor_mcp.tools.connection import run_queued_action
    from xknxeditor.app.plugins.project.program_queue import (
        BusAction,
        ProgramQueue,
        QueueItem,
    )
    from xknxeditor.download.master_reset import MasterResetResult

    ctx = _build_ctx(tmp_path)
    bus: Future[Any] = Future()

    def cancel(future: Future[Any]) -> None:
        if sent:
            future.set_result(MasterResetResult(confirmed=False))
        elif sent is False:
            future.cancel()

    queue = ProgramQueue(is_busy=lambda: False, start=lambda item: bus, cancel=cancel)

    def queue_action(node_id: int, kind: str, **_: Any) -> QueueItem:
        item = QueueItem(node_id, "1.1.5", "Dimmer", None, ended=Future())
        item.action = BusAction(kind, "Master Reset", lambda: bus)
        queue.enqueue(item)
        return item

    ctx.api.queue_action = queue_action
    ctx.api.cancel_operation = queue.cancel_item
    if sent:
        item = run_queued_action(ctx, 1, "reset", 0)
        assert item is not None
        assert item.result == MasterResetResult(confirmed=False)
    elif sent is None:
        # The connection is lost, so the reset has not ended yet.
        monkeypatch.setattr(connection_tools, "_UNWIND_TIMEOUT", 0.05)
        with pytest.raises(
            ToolError, match=r"may have reached the device.*\(operation_id \d+\)"
        ):
            run_queued_action(ctx, 1, "reset", 0)
    else:
        with pytest.raises(ToolError, match="s and was canceled"):
            run_queued_action(ctx, 1, "reset", 0)


def test_a_canceled_operation_that_ended_all_the_same_tells_its_result() -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService

    future: Future[Any] = Future()

    class Service(ConnectionService):
        def cancel_operation(self, future: Future[Any]) -> None:
            future.set_result("done")

    assert await_operation(Service(), future, 0, "the reset") == "done"


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize("scope", ["UNLOAD_ALL", "UNLOAD"])
async def test_an_unload_running_too_long_tells_that_its_reset_was_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, queued: bool
) -> None:
    """Canceled after the reset was sent, it ends as not confirmed a moment later."""
    from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
    from xknxeditor.download.download import DownloadResult

    ctx = _build_ctx(tmp_path)
    connection = ctx.api.connection
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    result = DownloadResult(reset_unconfirmed=True)
    future: Future[Any] = Future()
    monkeypatch.setattr(connection, "program_device", lambda *_a, **_k: future)

    def later(end: Callable[[], None]) -> None:
        threading.Timer(0.1, end).start()

    monkeypatch.setattr(
        connection,
        "cancel_operation",
        lambda _: later(lambda: future.set_result(result)),
    )
    if queued:

        def queue_program(
            node_id: int, scope: Any, *, origin: str, **_options: Any
        ) -> QueueItem:
            return QueueItem(
                node_id, "1.1.5", "D", scope, origin=origin, ended=Future()
            )

        def cancel(item: QueueItem) -> None:
            def end() -> None:
                item.state, item.result = OperationState.FINISHED, result
                assert item.ended is not None
                item.ended.set_result(item)

            later(end)

        ctx.api.queue_program = queue_program
        ctx.api.cancel_operation = cancel
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        unloaded = await _data(
            client,
            "connection_program_device",
            node_id=node_id,
            scope=scope,
            timeout=0.2,
        )
    # Its entry in the operations, which there is none of without the queue.
    assert (unloaded.pop("operation_id", None) is not None) is queued
    assert unloaded == {"status": "not_confirmed", "node_id": node_id, "scope": scope}


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize("queued", [True, False])
async def test_an_overwrite_running_too_long_tells_of_the_programming_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool
) -> None:
    """Canceled, it could not switch the device off again."""
    from xknxeditor.app.plugins.project.download_error_text import download_error_text
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.errors import ProgrammingModeLeftOn

    ctx = _build_ctx(tmp_path)
    connection = ctx.api.connection
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    future: Future[Any] = Future()
    monkeypatch.setattr(connection, "program_device", lambda *_a, **_k: future)
    error = ProgrammingModeLeftOn("Canceled", IndividualAddress("1.1.9"))

    def cancel(_future: Future[Any]) -> None:
        threading.Timer(0.1, lambda: future.set_exception(error)).start()

    monkeypatch.setattr(connection, "cancel_operation", cancel)
    if queued:
        queue = ProgramQueue(
            is_busy=lambda: False,
            start=lambda _item: future,
            cancel=cancel,
            error_text=download_error_text,
        )

        def queue_program(
            node_id: int, scope: Any, *, origin: str, **_options: Any
        ) -> QueueItem:
            item = QueueItem(
                node_id, "1.1.5", "D", scope, origin=origin, ended=Future()
            )
            queue.enqueue(item)
            return item

        ctx.api.queue_program = queue_program
        ctx.api.cancel_operation = lambda _item: queue.cancel_current()
    async with Client(build_server(ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        with pytest.raises(ToolError) as told:
            await _data(
                client,
                "connection_program_device",
                node_id=node_id,
                scope="OVERWRITE_INDIVIDUAL_ADDRESS",
                current_address="1.1.9",
                timeout=0.2,
            )
    assert "was canceled" in str(told.value)
    # In the language of the editor, as the Operations panel shows it.
    assert str(told.value).endswith(S.PROGRAMMING_MODE_LEFT_ON.format(address="1.1.9"))


def test_an_unload_that_could_not_be_recorded_is_not_called_canceled() -> None:
    """Another project was opened meanwhile: its reset was sent all the same."""
    from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem

    item = QueueItem(1, "1.1.5", "D", None, ended=Future())

    def cancel(_item: QueueItem) -> None:
        item.state, item.message = OperationState.FAILED, "not recorded"
        assert item.ended is not None
        item.ended.set_result(item)

    ctx: Any = SimpleNamespace(
        api=SimpleNamespace(cancel_operation=cancel), run_on_ui=lambda fn: fn()
    )
    with pytest.raises(ToolError, match=r"^not recorded$"):
        finished(wait_for_operation(ctx, item, 0.05, unwind=5.0))
