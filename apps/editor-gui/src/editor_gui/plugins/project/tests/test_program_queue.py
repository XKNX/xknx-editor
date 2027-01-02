"""Unit tests for the programming queue (no bus): sequencing, dedupe, cancel, advance, history."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from typing import Any

import pytest
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    ScriptRun,
    answer_question,
    operation_progress,
    operations_pending,
)
from xknxeditor.download.errors import PartialDownloadError, ProgrammingModeLeftOn
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.prod.script import ScriptAborted, ScriptError


class _Harness:
    """Drives a ProgramQueue with a controllable bus + futures, marshaling inline (UI-thread)."""

    def __init__(self, start_returns_none: bool = False) -> None:
        self.busy = False
        self.started: list[int] = []  # node_ids in start order
        self._futures: dict[int, Future[Any]] = {}
        self._start_none = start_returns_none
        # Futures asked to stop; like the connection's cancel_operation they end only later.
        self.cancel_requests: list[Future[Any]] = []
        self.queue = ProgramQueue(
            is_busy=lambda: self.busy,
            start=self._start,
            submit=None,  # run advance inline
            connection=lambda item: f"iface {item.node_id}",
            cancel=self.cancel_requests.append,
        )

    def _start(self, item: QueueItem) -> Future[Any] | None:
        if self._start_none:
            return None
        self.started.append(item.node_id)
        self.busy = True
        fut: Future[Any] = Future()
        self._futures[item.node_id] = fut
        return fut

    def finish(
        self,
        node_id: int,
        *,
        error: bool = False,
        exc: BaseException | None = None,
        cancelled: bool = False,
        result: Any = None,
    ) -> None:
        """Complete a running device's future (bus frees, queue advances)."""
        self.busy = False
        fut = self._futures.pop(node_id)
        if cancelled:
            fut.cancel()
        elif exc is not None:
            fut.set_exception(exc)
        elif error:
            fut.set_exception(RuntimeError("boom"))
        else:
            fut.set_result(result)


def _item(node_id: int, scope: str = "FULL", *, test: bool = False) -> QueueItem:
    return QueueItem(
        node_id=node_id,
        address=f"1.1.{node_id}",
        name=f"D{node_id}",
        scope=DownloadScope[scope],
        test=test,
    )


def test_idle_enqueue_starts_immediately() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    assert h.started == [1]
    current = h.queue.current
    assert current is not None and current.node_id == 1
    assert current.state is OperationState.RUNNING
    assert current.connection == "iface 1"
    assert current.started_at is not None and current.ended_at is None
    assert h.queue.queued == []
    assert h.queue.take_focus_request() is True
    assert h.queue.take_focus_request() is False


def test_a_periodic_refresh_takes_no_focus_and_keeps_one_history_entry() -> None:
    h = _Harness()

    def refresh(node_id: int) -> QueueItem:
        return QueueItem(
            node_id=node_id,
            address=f"1.1.{node_id}",
            name=f"D{node_id}",
            scope=None,
            background=True,
        )

    for _ in range(3):
        h.queue.enqueue(refresh(1))
        h.finish(1)
    h.queue.enqueue(refresh(2))
    h.finish(2)
    h.queue.enqueue(_item(1))
    h.finish(1)
    assert h.queue.take_focus_request() is True  # only the download asked for it
    h.queue.enqueue(refresh(1))
    h.finish(1)
    assert h.queue.take_focus_request() is False
    assert [(i.node_id, i.background) for i in h.queue.history] == [
        (1, True),
        (1, False),
        (2, True),
    ]


def test_second_press_while_busy_queues() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))  # runs
    h.queue.enqueue(_item(2))  # busy -> queued
    assert h.started == [1]
    assert [q.node_id for q in h.queue.queued] == [2]
    assert [q.node_id for q in h.queue.active] == [1, 2]
    assert h.queue.queued[0].state is OperationState.WAITING


def test_fifo_drains_on_completion() -> None:
    h = _Harness()
    for n in (1, 2, 3):
        h.queue.enqueue(_item(n))
    assert h.started == [1]
    h.finish(1)
    assert h.started == [1, 2]
    h.finish(2)
    assert h.started == [1, 2, 3]
    h.finish(3)
    assert h.queue.current is None and h.queue.queued == []
    assert h.queue.active == []
    assert [i.node_id for i in h.queue.history] == [3, 2, 1]
    assert all(i.state is OperationState.FINISHED for i in h.queue.history)
    assert all(i.ended_at is not None for i in h.queue.history)
    h.queue.clear_history()
    assert h.queue.history == []


def test_dedupe_updates_scope_no_duplicate() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))  # running
    h.queue.enqueue(_item(2, scope="FULL"))
    update = _item(2, scope="PARAMETERS")
    update.medium_config = True
    h.queue.enqueue(update)
    assert [q.node_id for q in h.queue.queued] == [2]
    assert h.queue.queued[0].scope is DownloadScope.PARAMETERS
    assert h.queue.queued[0].medium_config
    other = _item(2)
    other.download_target = DownloadTarget(2, 2, "1.1.2", None)
    h.queue.enqueue(other)
    assert h.queue.queued[1] is other


def test_a_test_waits_for_the_bus_and_keeps_its_report() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))  # a download runs
    h.queue.enqueue(_item(2, test=True))
    h.queue.enqueue(_item(3, test=True))
    assert h.started == [1]
    h.finish(1)
    h.finish(2, result="report 2")
    assert h.started == [1, 2, 3]
    test = h.queue.history[0]
    assert (test.node_id, test.state, test.result) == (
        2,
        OperationState.FINISHED,
        "report 2",
    )
    # A download returns no report.
    assert h.queue.history[1].result is None


def test_a_test_and_a_download_of_a_device_stay_separate() -> None:
    h = _Harness()
    h.queue.enqueue(_item(9))  # keeps the bus busy
    h.queue.enqueue(_item(1, test=True))
    h.queue.enqueue(_item(1))
    assert [(q.node_id, q.test) for q in h.queue.queued] == [(1, True), (1, False)]
    # Pressing Test Programming again only updates the waiting test's scope.
    h.queue.enqueue(_item(1, scope="PARAMETERS", test=True))
    assert [(q.node_id, q.test, q.scope) for q in h.queue.queued] == [
        (1, True, DownloadScope.PARAMETERS),
        (1, False, DownloadScope.FULL),
    ]


def test_continue_on_error_advances() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    h.finish(1, error=True)  # device 1 failed
    assert h.started == [1, 2]  # queue still advances to 2
    failed = h.queue.history[0]
    assert failed.state is OperationState.FAILED
    assert failed.message == "boom"


def test_cancel_waiting_items() -> None:
    h = _Harness()
    for n in (1, 2, 3, 4):
        h.queue.enqueue(_item(n))
    h.queue.cancel(2)
    assert [q.node_id for q in h.queue.queued] == [3, 4]
    h.queue.cancel_item(h.queue.queued[0])
    assert [q.node_id for q in h.queue.queued] == [4]
    h.queue.cancel_all()
    assert h.queue.queued == []
    assert [i.node_id for i in h.queue.history] == [4, 3, 2]
    assert all(i.state is OperationState.CANCELED for i in h.queue.history)
    assert all(i.message == S.OPERATION_CANCELED_BY_USER for i in h.queue.history)
    # the running download is asked to stop as well, and ends once it has
    current = h.queue.current
    assert current is not None and current.node_id == 1 and current.canceled_by_user
    h.finish(1, cancelled=True)
    assert h.queue.current is None
    assert [i.node_id for i in h.queue.history] == [1, 4, 3, 2]


def test_start_none_drops_and_advances() -> None:
    h = _Harness(start_returns_none=True)
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    # neither could start; both dropped, nothing left running or queued
    assert h.queue.current is None
    assert h.queue.queued == []
    assert [i.state for i in h.queue.history] == [OperationState.FAILED] * 2


def test_tick_does_not_double_start_when_busy() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))  # running, busy=True
    h.queue.enqueue(_item(2))
    h.queue.tick()  # extra frame ticks must not start a second op
    h.queue.tick()
    assert h.started == [1]


def _script_item(node_id: int) -> QueueItem:
    button = UiButton(id="B-1", text="Run", handler="h", online="ConnectionOriented")
    return QueueItem(
        node_id=node_id,
        address=f"1.1.{node_id}",
        name=f"D{node_id}",
        scope=None,
        script=ScriptRun(button),
    )


def test_script_runs_are_not_deduped() -> None:
    h = _Harness()
    h.queue.enqueue(_script_item(1))
    h.queue.enqueue(_script_item(1))
    h.queue.enqueue(_script_item(1))
    assert len(h.queue.queued) == 2


def test_cancel_current_only_flags_a_script() -> None:
    h = _Harness()
    h.queue.enqueue(_script_item(1))
    current = h.queue.current
    assert current is not None and current.script is not None
    assert not current.script.canceled
    h.queue.cancel_current()
    assert current.script.canceled
    assert h.queue.current is current
    h.finish(1)
    assert h.queue.current is None
    assert current.state is OperationState.CANCELED


def test_script_outcomes() -> None:
    h = _Harness()
    h.queue.enqueue(_script_item(1))
    h.finish(1, exc=ScriptError("Script failed"))
    h.queue.enqueue(_script_item(2))
    h.finish(2, exc=ScriptAborted())
    h.queue.enqueue(_script_item(3))
    h.finish(3)
    finished, aborted, failed = h.queue.history
    assert (failed.state, failed.message) == (OperationState.FAILED, "Script failed")
    assert (aborted.state, aborted.message) == (OperationState.CANCELED, None)
    assert (finished.state, finished.message) == (OperationState.FINISHED, None)


def test_cancel_current_cancels_an_address_download() -> None:
    h = _Harness()
    h.queue.enqueue(
        QueueItem(
            node_id=1,
            address="1.1.1",
            name="D1",
            scope=DownloadScope.INDIVIDUAL_ADDRESS,
        )
    )
    current = h.queue.current
    assert current is not None
    h.queue.cancel_current()
    h.finish(1, cancelled=True)
    assert current.state is OperationState.CANCELED
    assert current.future is None
    assert h.queue.current is None


def test_a_canceled_address_download_tells_of_the_device_left_in_programming_mode() -> (
    None
):
    h = _Harness()
    h.queue.enqueue(QueueItem(1, "1.1.1", "D1", scope=DownloadScope.INDIVIDUAL_ADDRESS))
    current = h.queue.current
    assert current is not None and current.future is not None
    h.queue.cancel_current()
    error = ProgrammingModeLeftOn("Canceled", IndividualAddress("1.1.9"))
    current.future.set_exception(error)
    assert current.state is OperationState.CANCELED
    assert current.message == f"{S.OPERATION_CANCELED_BY_USER} {error}"
    assert "1.1.9" in str(error)


def test_a_canceled_download_ends_only_once_it_stopped() -> None:
    h = _Harness()
    h.queue.enqueue(
        QueueItem(node_id=1, address="1.1.1", name="D1", scope=DownloadScope.FULL)
    )
    h.queue.enqueue(_item(2))
    current = h.queue.current
    assert current is not None
    h.queue.cancel_current()
    h.queue.cancel_current()  # a second click asks nothing more
    assert h.cancel_requests == [current.future]
    # still running (Canceling) until the download has unwound; the next one waits
    assert h.queue.current is current and current.state is OperationState.RUNNING
    assert current.canceled_by_user and h.started == [1]
    h.finish(1, cancelled=True)
    assert current.state is OperationState.CANCELED
    assert current.message == S.OPERATION_CANCELED_BY_USER
    assert h.started == [1, 2]


def test_an_error_of_the_interrupted_exchange_counts_as_canceled() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    current = h.queue.current
    assert current is not None
    h.queue.cancel_current()
    h.finish(1, error=True)
    assert current.state is OperationState.CANCELED
    assert current.message == S.OPERATION_CANCELED_BY_USER


@pytest.mark.parametrize("unload", [False, True])
@pytest.mark.parametrize("cause", [asyncio.CancelledError(), RuntimeError("no answer")])
def test_a_download_canceled_after_it_began_to_write_says_so(
    cause: BaseException, unload: bool
) -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    h.queue.cancel_current()
    error = PartialDownloadError("... was canceled after ...", unload=unload)
    error.__cause__ = cause
    h.finish(1, exc=error)
    (canceled,) = h.queue.history
    assert canceled.state is OperationState.CANCELED
    assert canceled.message == (
        S.UNLOAD_CANCELED_PARTIALLY_UNLOADED
        if unload
        else S.DOWNLOAD_CANCELED_PARTIALLY_LOADED
    )
    assert canceled.canceled_while_writing
    assert h.started == [1, 2]


def test_canceling_a_writing_download_reaches_the_history_from_the_bus_loop() -> None:
    """The connection cancels the download's task on the bus loop; what the download makes of it
    arrives in the queue."""
    connection = ConnectionService()
    loop = asyncio.new_event_loop()
    connection._loop = loop  # pyright: ignore[reportPrivateUsage]
    writing = threading.Event()

    async def download() -> None:
        try:
            writing.set()
            await asyncio.Event().wait()
        except asyncio.CancelledError as exc:
            raise PartialDownloadError("canceled after writing") from exc

    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _item: connection.run_async(download()),
        cancel=connection.cancel_operation,
    )
    item = _waited_item(1)
    bus = threading.Thread(target=loop.run_forever)
    bus.start()
    try:
        queue.enqueue(item)
        assert writing.wait(timeout=60)
        queue.cancel_current()
        assert item.ended is not None
        ended = item.ended.result(timeout=60)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        bus.join()
        loop.close()
    assert ended.state is OperationState.CANCELED
    assert ended.message == S.DOWNLOAD_CANCELED_PARTIALLY_LOADED
    assert ended.canceled_while_writing


def test_a_partial_download_canceled_elsewhere_is_no_failure() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    error = PartialDownloadError("Downloading 1.1.1 was canceled after ...")
    error.__cause__ = asyncio.CancelledError()
    h.finish(1, exc=error)
    (canceled,) = h.queue.history
    assert (canceled.state, canceled.message) == (
        OperationState.CANCELED,
        S.DOWNLOAD_CANCELED_PARTIALLY_LOADED,
    )
    assert canceled.canceled_while_writing


@pytest.mark.parametrize("end", [{"cancelled": True}, {"error": True}])
def test_a_download_canceled_before_it_wrote_left_the_device_as_it_was(
    end: dict[str, bool],
) -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    waiting = h.queue.queued[0]
    h.queue.cancel_item(waiting)
    h.queue.cancel_current()
    h.finish(1, **end)
    running, _ = h.queue.history
    for canceled in (running, waiting):
        assert canceled.state is OperationState.CANCELED
        assert not canceled.canceled_while_writing


def test_operations_are_pending_while_one_runs_or_waits() -> None:
    h = _Harness()
    connection = ConnectionService()
    assert not operations_pending(h.queue, connection)
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    assert operations_pending(h.queue, connection)
    h.finish(1, error=True)
    assert operations_pending(h.queue, connection)
    h.queue.cancel_current()
    # Canceled, but not stopped yet.
    assert operations_pending(h.queue, connection)
    h.finish(2, cancelled=True)
    assert not operations_pending(h.queue, connection)
    # A bus operation without a queue entry.
    assert connection.begin_operation("recover", "1.1.1")
    assert operations_pending(h.queue, connection)
    connection.end_operation("failed", "no answer")
    assert not operations_pending(h.queue, connection)


def test_a_periodic_refresh_is_no_pending_operation() -> None:
    h = _Harness()
    connection = ConnectionService()
    refresh = _item(1)
    refresh.background = True
    h.queue.enqueue(refresh)
    # It holds the bus while it runs.
    assert connection.begin_operation("abb_ibus", "1.1.1")
    assert h.queue.current is refresh
    assert not operations_pending(h.queue, connection)
    # A download waiting behind it is one.
    h.queue.enqueue(_item(2))
    assert operations_pending(h.queue, connection)


def test_a_download_that_fails_without_cancel_still_fails() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    h.finish(1, error=True)
    (failed,) = h.queue.history
    assert (failed.state, failed.message) == (OperationState.FAILED, "boom")


def test_dedupe_keeps_the_latest_current_address() -> None:
    h = _Harness()
    h.queue.enqueue(_item(9))
    scope = DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS
    h.queue.enqueue(QueueItem(1, "1.1.1", "D1", scope, current_address="1.1.20"))
    h.queue.enqueue(QueueItem(1, "1.1.1", "D1", scope, current_address="1.1.21"))
    (queued,) = h.queue.queued
    assert queued.current_address == "1.1.21"


def _waited_item(node_id: int) -> QueueItem:
    return QueueItem(
        node_id=node_id,
        address=f"1.1.{node_id}",
        name=f"D{node_id}",
        scope=DownloadScope.FULL,
        origin="MCP",
        ended=Future(),
    )


def test_a_waiting_caller_learns_how_the_operation_ended() -> None:
    h = _Harness()
    finished, failed, canceled, dropped = (_waited_item(n) for n in (1, 2, 3, 4))
    for item in (finished, failed, canceled, dropped):
        h.queue.enqueue(item)
    h.queue.cancel_item(dropped)  # still waiting: ends at once
    h.finish(1)
    h.finish(2, error=True)
    h.queue.cancel_current()
    h.finish(3, cancelled=True)
    for item, state in (
        (finished, OperationState.FINISHED),
        (failed, OperationState.FAILED),
        (canceled, OperationState.CANCELED),
        (dropped, OperationState.CANCELED),
    ):
        assert item.ended is not None and item.ended.result(timeout=0) is item
        assert item.state is state


def test_a_device_that_cannot_start_ends_the_wait() -> None:
    h = _Harness(start_returns_none=True)
    item = _waited_item(1)
    h.queue.enqueue(item)
    assert item.ended is not None and item.ended.result(timeout=0).state is (
        OperationState.FAILED
    )


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("first_mcp", [True, False])
def test_programming_reserves_the_device_for_one_request(
    running: bool, first_mcp: bool
) -> None:
    h = _Harness()
    if not running:
        h.queue.enqueue(_item(9))
    first = _waited_item(1) if first_mcp else _item(1)
    h.queue.enqueue(first)
    other = _waited_item(1)
    h.queue.enqueue(other)
    assert other.ended is not None and other.ended.result(timeout=0) is other
    assert other.state is OperationState.FAILED
    assert other.message and "1.1.1" in other.message
    if first_mcp:
        click = _item(1)
        h.queue.enqueue(click)
        assert click.state is OperationState.FAILED
    assert [i for i in h.queue.active if i.node_id == 1] == [first]
    h.queue.cancel_item(first)
    if running:
        assert h.queue.programming(1)
        h.finish(1, cancelled=True)
    assert not h.queue.programming(1)
    retry = _waited_item(1)
    h.queue.enqueue(retry)
    assert retry in h.queue.active


def test_overwrite_reserves_both_addresses_but_reads_still_queue() -> None:
    h = _Harness()
    h.queue.enqueue(
        QueueItem(
            1,
            "1.1.1",
            "D1",
            DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
            current_address="1.1.2",
        )
    )
    other = _waited_item(2)
    h.queue.enqueue(other)
    assert other.state is OperationState.FAILED
    h.queue.enqueue(_item(1, test=True))
    h.queue.enqueue(_waited_item(3))
    assert [i.node_id for i in h.queue.queued] == [1, 3]


@pytest.mark.parametrize("current", ["1.1.01", "01.01.01", "4353"])
@pytest.mark.parametrize("overwrite_first", [False, True])
def test_overwrite_reserves_equivalent_addresses(
    current: str, overwrite_first: bool
) -> None:
    h = _Harness()
    overwrite = _waited_item(2)
    overwrite.scope = DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS
    overwrite.current_address = current
    first, second = (
        (overwrite, _waited_item(1))
        if overwrite_first
        else (_waited_item(1), overwrite)
    )
    h.queue.enqueue(first)
    h.queue.enqueue(second)
    assert second.state is OperationState.FAILED
    assert h.queue.active == [first]


def test_invalid_overwrite_source_fails_before_start() -> None:
    h = _Harness()
    item = _waited_item(2)
    item.scope = DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS
    item.current_address = "not an address"
    h.queue.enqueue(item)
    assert item.state is OperationState.FAILED
    assert item.message == S.OVERWRITE_ADDRESS_INVALID
    assert not h.started


def test_editor_can_follow_an_address_download_with_an_application() -> None:
    h = _Harness()
    first, second = _item(1, "INDIVIDUAL_ADDRESS"), _item(1)
    h.queue.enqueue(first)
    h.queue.enqueue(second)
    assert h.queue.active == [first, second]
    h.finish(1)
    assert h.queue.current is second and h.queue.programming(1)
    h.finish(1)
    assert not h.queue.programming(1)


@pytest.mark.parametrize("bus_is_busy", [False, True])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("INDIVIDUAL_ADDRESS", "APPLICATION"),
        ("INDIVIDUAL_ADDRESS", "PARTIAL"),
        # A full download writes the address only when no device answers there, and does not
        # wait for the programming button.
        ("INDIVIDUAL_ADDRESS", "FULL"),
        ("OVERWRITE_INDIVIDUAL_ADDRESS", "FULL"),
        ("FULL", "INDIVIDUAL_ADDRESS"),
        ("UNLOAD", "PARAMETERS"),
        ("UNLOAD_ALL", "FULL"),
        ("FULL", "UNLOAD"),
        ("UNLOAD", "INDIVIDUAL_ADDRESS"),
    ],
)
def test_downloads_that_do_different_things_run_one_after_the_other(
    bus_is_busy: bool, first: str, second: str
) -> None:
    h = _Harness()
    if bus_is_busy:
        h.queue.enqueue(_item(9))
    for scope in (first, second):
        h.queue.enqueue(_item(1, scope))
    if bus_is_busy:
        h.finish(9)
    h.finish(1)
    h.finish(1)
    ended = [i.scope.name for i in h.queue.history if i.scope and i.node_id == 1]
    assert ended == [second, first]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("PARAMETERS", "APPLICATION"),
        ("APPLICATION", "FULL"),
        ("INDIVIDUAL_ADDRESS", "OVERWRITE_INDIVIDUAL_ADDRESS"),
        ("UNLOAD", "UNLOAD_ALL"),
        ("UNLOAD_ALL", "UNLOAD"),
    ],
)
def test_the_last_press_of_the_same_kind_counts(first: str, second: str) -> None:
    h = _Harness()
    h.queue.enqueue(_item(9))
    waiting, press = _item(1, first), _item(1, second)
    press.current_address = "1.1.2"
    h.queue.enqueue(waiting)
    h.queue.enqueue(press)
    assert h.queue.queued == [waiting]
    assert waiting.scope is DownloadScope[second]
    assert waiting.current_address == "1.1.2"


@pytest.mark.parametrize(
    ("presses", "waiting"),
    [
        (
            ["INDIVIDUAL_ADDRESS", "APPLICATION", "PARAMETERS"],
            ["INDIVIDUAL_ADDRESS", "PARAMETERS"],
        ),
        # Updating the first unload would leave the device loaded.
        (["UNLOAD", "FULL", "UNLOAD"], ["UNLOAD", "FULL", "UNLOAD"]),
    ],
)
def test_a_press_updates_only_the_last_waiting_download(
    presses: list[str], waiting: list[str]
) -> None:
    h = _Harness()
    h.queue.enqueue(_item(9))
    for scope in presses:
        h.queue.enqueue(_item(1, scope))
    assert [i.scope.name for i in h.queue.queued if i.scope] == waiting


def test_a_download_that_starts_again_runs_before_what_waits_for_it() -> None:
    """After a taken over serial number the address still comes before the application."""
    h = _Harness()
    address, other, application = (
        _item(1, "INDIVIDUAL_ADDRESS"),
        _item(2),
        _item(1, "APPLICATION"),
    )
    for item in (address, other, application):
        h.queue.enqueue(item)
    again = _item(1, "INDIVIDUAL_ADDRESS")
    again.reservation = address.reservation
    h.queue.enqueue(again)
    assert h.queue.queued == [other, again, application]


@pytest.mark.parametrize("end", ["failed", "canceled"])
@pytest.mark.parametrize("bus_is_busy", [False, True])
def test_the_application_follows_an_address_download_that_did_not_finish(
    bus_is_busy: bool, end: str
) -> None:
    h = _Harness()
    if bus_is_busy:
        h.queue.enqueue(_item(9))
    address, application = _item(1, "INDIVIDUAL_ADDRESS"), _item(1, "APPLICATION")
    h.queue.enqueue(address)
    h.queue.enqueue(application)
    if bus_is_busy:
        h.finish(9)
    if end == "failed":
        h.finish(1, error=True)
    else:
        h.queue.cancel_item(address)
        h.finish(1, cancelled=True)
    assert address.state.value == end
    assert h.queue.current is application


def test_scope_update_cannot_steal_another_target() -> None:
    h = _Harness()
    h.queue.enqueue(_item(9))
    first = _item(1)
    h.queue.enqueue(first)
    h.queue.enqueue(_waited_item(2))
    update = _item(1, "OVERWRITE_INDIVIDUAL_ADDRESS")
    update.current_address = "1.1.2"
    h.queue.enqueue(update)
    assert update.state is OperationState.FAILED
    assert first.current_address is None and first.scope is DownloadScope.FULL
    assert [i.node_id for i in h.queue.queued] == [1, 2]


def test_programming_does_not_lock_a_new_project_by_id() -> None:
    generation = 1
    busy = True
    started: list[QueueItem] = []
    queue = ProgramQueue(
        is_busy=lambda: busy, start=started.append, generation=lambda: generation
    )
    first = _waited_item(1)
    queue.enqueue(first)
    assert queue.programming(1)
    generation += 1
    assert queue.programming(1) is None
    other = _item(1)
    other.address = "1.2.3"
    queue.enqueue(other)
    assert queue.queued == [first, other]
    busy = False
    queue.tick()
    assert started == [other]
    assert first.message == S.DEVICE_CHANGED
    assert first.state is OperationState.FAILED


def test_only_the_confirmed_retry_can_take_over_a_reservation() -> None:
    h = _Harness()
    current, retry = _waited_item(1), _item(1)
    h.queue.enqueue(current)
    retry.reservation = current.reservation
    h.queue.enqueue(retry)
    h.finish(1, error=True)
    assert h.queue.current is retry and h.queue.programming(1)
    h.finish(1)
    assert not h.queue.programming(1)


@pytest.mark.parametrize("waiting", [False, True])
def test_scripts_cannot_race_downloads(waiting: bool) -> None:
    from editor_gui.strings import in_english

    h = _Harness()
    h.busy = waiting
    script = _script_item(1)
    h.queue.enqueue(script)
    assert script.state is (
        OperationState.WAITING if waiting else OperationState.RUNNING
    )
    first = _waited_item(1)
    with in_english():
        h.queue.enqueue(first)
    assert first.message == "A parameter script is queued or running for this device."
    if waiting:
        h.busy = False
        h.queue.tick()
    h.finish(1)
    h.queue.enqueue(_waited_item(1))
    script = _script_item(1)
    h.queue.enqueue(script)
    assert script.state is OperationState.FAILED


def test_preparation_failure_releases_target_and_advances_queue() -> None:
    def start(item: QueueItem) -> Future[Any] | None:
        if item.node_id == 1:
            raise ValueError("configuration unavailable")
        return Future()

    busy = True
    queue = ProgramQueue(is_busy=lambda: busy, start=start)
    first, second = _waited_item(1), _item(2)
    queue.enqueue(first)
    queue.enqueue(second)
    busy = False
    queue.tick()
    assert first.ended is not None and first.ended.result(timeout=0) is first
    assert first.message == "configuration unavailable"
    assert not queue.programming(1)
    assert queue.current is second


def test_force_stop_after_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    item = _script_item(1)
    assert item.script is not None
    monkeypatch.setattr(
        "xknxeditor.app.plugins.project.program_queue.time.monotonic", lambda: 25.0
    )
    item.script.cancel_requested_at = 15.01
    assert not item.can_force_stop
    with pytest.raises(ValueError, match="ignored its cancel"):
        item.force_stop()
    assert not item.script.abort.requested
    item.script.cancel_requested_at = 15.0
    assert item.can_force_stop
    item.force_stop()
    assert item.script.abort.requested


def test_running_offline_script_explains_the_refusal() -> None:
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _: None,
        running_script=lambda node: node == 1,
    )
    item = _item(1)
    queue.enqueue(item)
    assert item.state is OperationState.FAILED
    assert item.message == S.BUTTON_DEVICE_BUSY


def test_operation_updates_cover_edits_progress_and_unsubscribe() -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService

    h = _Harness()
    connection = ConnectionService()
    count = 0

    def changed() -> None:
        nonlocal count
        count += 1

    def tick(expected: int) -> None:
        h.queue.notify_changes(connection)
        h.queue.notify_changes(connection)
        assert count == expected

    unsubscribe = h.queue.subscribe(changed)
    item = _script_item(1)
    h.queue.enqueue(item)
    tick(1)
    assert item.script is not None
    item.script.text = "Reading"
    tick(2)
    item.script.progress = 50
    tick(3)
    h.queue.enqueue(_item(2))
    tick(4)
    h.queue.enqueue(_item(2, "PARAMETERS"))
    tick(5)
    h.queue.cancel(2)
    tick(6)
    h.queue.cancel_current()
    tick(7)
    h.finish(1, cancelled=True)
    tick(8)
    h.queue.clear_history()
    tick(9)
    h.queue.clear_history()
    tick(9)
    assert connection.begin_operation("recover", "1.1.1")
    tick(10)
    connection.end_operation()
    tick(11)
    unsubscribe()
    h.queue.enqueue(_item(3))
    tick(11)


def test_progress_belongs_to_the_running_item() -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService

    connection = ConnectionService()
    assert connection.begin_operation("program", "1.1.1")
    connection._on_program_progress(17, 28)  # pyright: ignore[reportPrivateUsage]
    item = QueueItem(1, "1.1.1", "Lamp", None)
    assert operation_progress(connection, item).download is None
    item.state = OperationState.RUNNING
    assert operation_progress(connection, item).download == ((17, 28), None)
    connection._on_memory_progress(6000, 14968)  # pyright: ignore[reportPrivateUsage]
    assert operation_progress(connection, item).download == ((17, 28), (6000, 14968))
    item.address = "1.1.2"
    assert operation_progress(connection, item).download is None

    script = _script_item(1)
    script.state = OperationState.RUNNING
    assert script.script is not None
    for value, expected in ((-1, 0), (99.7, 99.7), (101, 100)):
        script.script.progress = value
        progress = operation_progress(connection, script)
        assert progress.script_percent == expected
        assert progress.download is None


def _queue_with_delayed_ends(
    starts: list[QueueItem],
) -> tuple[ProgramQueue, list[Any], list[Future[Any]]]:
    """A queue that learns of an end only when the UI thread runs what was submitted."""
    submitted: list[Any] = []
    stopped: list[Future[Any]] = []

    def start(item: QueueItem) -> Future[Any]:
        starts.append(item)
        return Future()

    queue = ProgramQueue(
        is_busy=lambda: False,
        start=start,
        submit=submitted.append,
        cancel=stopped.append,
    )
    return queue, submitted, stopped


@pytest.mark.parametrize("script", [False, True])
@pytest.mark.parametrize("failed", [False, True])
def test_a_cancel_in_the_frame_an_operation_ends_does_not_change_how_it_ended(
    failed: bool, script: bool
) -> None:
    starts: list[QueueItem] = []
    queue, submitted, stopped = _queue_with_delayed_ends(starts)
    item = _script_item(1) if script else _item(1)
    waiting = _item(2)
    queue.enqueue(item)
    queue.enqueue(waiting)
    future = item.future
    assert future is not None
    if failed:
        future.set_exception(RuntimeError("no answer"))
    else:
        future.set_result(None)
    # The panel still shows it as running.
    queue.cancel_item(item)
    assert stopped == []
    submitted.pop()()
    if failed:
        assert (item.state, item.message) == (OperationState.FAILED, "no answer")
    else:
        assert (item.state, item.message) == (OperationState.FINISHED, None)
    # Only the one was canceled.
    assert starts == [item, waiting]


def test_a_partial_download_that_had_failed_before_the_cancel_keeps_its_reason() -> (
    None
):
    queue, submitted, _ = _queue_with_delayed_ends([])
    item = _item(1)
    queue.enqueue(item)
    assert item.future is not None
    item.future.set_exception(PartialDownloadError("failed after writing"))
    queue.cancel_all()
    submitted.pop()()
    assert item.state is OperationState.FAILED
    assert item.message == "failed after writing"
    assert not item.canceled_while_writing


def test_canceling_an_entry_that_has_just_started_stops_it() -> None:
    """The click was meant for the waiting entry; between the frames it began to run."""
    h = _Harness()
    h.queue.enqueue(_item(1))
    second = _item(2)
    h.queue.enqueue(second)
    h.finish(1)
    assert h.queue.current is second
    h.queue.cancel_item(second)
    assert h.cancel_requests == [second.future]
    # One that has ended is not canceled, and nothing else is in its place.
    third = _item(3)
    h.queue.enqueue(third)
    h.finish(2)
    h.queue.cancel_item(second)
    assert h.queue.current is third and not third.canceled_by_user


def test_canceling_one_of_two_alike_operations_leaves_the_other() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    first, second = (
        QueueItem(2, "1.1.2", "D2", None, device_info=False) for _ in range(2)
    )
    h.queue.enqueue(first)
    h.queue.enqueue(second)
    h.queue.cancel_item(second)
    assert [i is first for i in h.queue.queued] == [True]
    assert [i is second for i in h.queue.history] == [True]


def test_a_repeated_download_waits_behind_the_others() -> None:
    h = _Harness()
    h.queue.enqueue(_item(1))
    h.queue.enqueue(_item(2))
    h.finish(1, error=True)
    again = _item(1)
    h.queue.enqueue(again)
    assert h.started == [1, 2]
    h.finish(2)
    assert h.started == [1, 2, 1] and h.queue.current is again
    # The failed one stays as it was.
    assert [i.message for i in h.queue.history] == [None, "boom"]


def test_an_answer_after_the_operation_ended_is_dropped() -> None:
    question: Future[bool] = Future()
    question.cancel()  # the bus loop ended the operation between the frame and the click
    assert not answer_question(question, True)
    question = Future()
    assert answer_question(question, True) and question.result() is True
    assert not answer_question(question, False) and question.result() is True
