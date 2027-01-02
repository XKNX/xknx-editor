"""Requests run on the main thread and their timeouts."""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.concurrency import (
    MainThreadExecutor,
    raise_on_refusal,
    refusals_raised,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.prod import MasterData
from xknxeditor.proj import ProjectWriteError, WriteProblem


def _drain_once_requested(executor: MainThreadExecutor) -> None:
    """A main thread whose next frame comes after the request."""
    while not executor.pending:
        time.sleep(0.001)
    executor.drain()


def test_a_request_returns_the_result_the_main_thread_produced():
    executor = MainThreadExecutor()
    thread = threading.Thread(target=_drain_once_requested, args=(executor,))
    thread.start()
    assert executor.run(lambda: 7, timeout=60) == 7
    thread.join()


def test_a_timeout_the_request_raised_itself_is_passed_on():
    executor = MainThreadExecutor()
    thread = threading.Thread(target=_drain_once_requested, args=(executor,))
    thread.start()

    def work() -> None:
        raise TimeoutError("The bus did not answer")

    with pytest.raises(TimeoutError, match=r"^The bus did not answer$"):
        executor.run(work, timeout=60)
    thread.join()


def test_a_request_the_main_thread_never_took_times_out_with_a_reason():
    executor = MainThreadExecutor()
    ran: list[int] = []
    with pytest.raises(TimeoutError, match=r"within 0\.01 s; it was not run"):
        executor.run(lambda: ran.append(1), timeout=0.01)
    executor.drain()
    assert not ran


def _run_with_main_thread(work: Callable[[], int], **timeouts: float) -> int:
    """``work`` through :meth:`MainThreadExecutor.run`, with a main thread that has started it
    before the wait begins."""
    taken = threading.Event()

    def request() -> int:
        taken.set()
        return work()

    def frame() -> None:
        thread.start()
        assert taken.wait(60)

    executor = MainThreadExecutor(wake=frame)
    thread = threading.Thread(target=executor.drain)
    try:
        return executor.run(request, **timeouts)
    finally:
        thread.join()


def test_a_request_that_runs_already_is_waited_for():
    # Its effect cannot be stopped any more, so the caller needs its result, not an error (#489).
    def work() -> int:
        time.sleep(0.3)
        return 7

    assert _run_with_main_thread(work, timeout=0.05) == 7


def test_a_request_still_running_after_the_longer_wait_says_so():
    release = threading.Event()

    def work() -> int:
        release.wait(60)
        return 1

    timer = threading.Timer(1, release.set)
    timer.start()
    with pytest.raises(
        TimeoutError, match=r"within 0\.2 s and is still running it; check"
    ):
        _run_with_main_thread(work, timeout=0.05, running_timeout=0.15)
    timer.join()


def test_a_burst_yields_between_requests_and_wakes_the_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.app import concurrency

    now = 0.0
    monkeypatch.setattr(concurrency, "perf_counter", lambda: now)
    wake = threading.Event()
    executor = MainThreadExecutor(wake=wake.set)
    ran: list[int] = []

    def work(index: int) -> None:
        nonlocal now
        ran.append(index)
        now += 0.003

    first = executor.request(lambda: work(1))
    second = executor.request(lambda: work(2))
    third = executor.request(lambda: work(3))
    wake.clear()
    executor.drain()
    assert ran == [1, 2]
    assert first.done() and second.done() and not third.done()
    assert wake.is_set() and executor.pending
    wake.clear()
    executor.drain()
    assert ran == [1, 2, 3]
    assert third.done() and not executor.pending
    assert not wake.is_set()


def test_a_slow_request_can_submit_more_work_without_starving_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.app import concurrency

    now = 0.0
    monkeypatch.setattr(concurrency, "perf_counter", lambda: now)
    executor = MainThreadExecutor()
    ran: list[str] = []

    def slow() -> None:
        nonlocal now
        now += 1
        executor.submit(lambda: ran.append("nested"))
        raise ValueError("failed")

    first = executor.request(slow)
    canceled = executor.request(lambda: ran.append("canceled"))
    executor.submit(lambda: ran.append("next"))
    executor.drain()
    assert isinstance(first.exception(timeout=0), ValueError)
    assert not ran
    assert canceled.cancel()
    executor.drain()
    assert ran == ["next", "nested"]


def test_desktop_keeps_drawing_at_the_active_rate_while_requests_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from editor_gui import classic as main

    executor = MainThreadExecutor()
    app = SimpleNamespace(
        _ui_executor=executor, _progress_running=False, _progress_requested=False
    )
    idling = SimpleNamespace(fps_idle=0.0, fps_max=60.0)
    monkeypatch.setattr(
        main.hello_imgui,
        "get_runner_params",
        lambda: SimpleNamespace(fps_idling=idling),
    )
    patch_app_global(monkeypatch, "screen_room", lambda: None)
    patch_app_global(monkeypatch, "begin_dialog", lambda *args, **kwargs: False)
    monkeypatch.setattr(main.web, "active_hub", None)

    def rate() -> float:
        main.KnxGuiApp._render_progress_modal(cast(Any, app))
        return idling.fps_idle

    idle = rate()
    executor.submit(lambda: 42)
    assert rate() == idling.fps_max > idle
    executor.drain()
    assert rate() == idle


def _fails() -> None:
    raise RuntimeError("broken")


def test_an_error_nobody_waits_for_is_logged_and_shown_once() -> None:
    log = LogService()
    executor = MainThreadExecutor()
    ran: list[int] = []
    executor.submit(_fails)
    executor.submit(lambda: ran.append(1))
    while executor.pending:
        executor.drain()
    assert ran == [1]
    (record,) = log.get_records()
    assert record.level == "error" and "in _fails" in record.traceback
    assert (
        log_toast(record.level, record.plugin, record.event, record.payload)
        == "[app] background work failed: RuntimeError: broken"
    )


def test_an_error_the_caller_waits_for_is_told_only_to_the_caller() -> None:
    log = LogService()
    executor = MainThreadExecutor()
    thread = threading.Thread(target=_drain_once_requested, args=(executor,))
    thread.start()
    with pytest.raises(RuntimeError, match="broken"):
        executor.run(_fails, timeout=60)
    thread.join()
    future = executor.request(_fails)
    executor.drain()
    assert isinstance(future.exception(timeout=0), RuntimeError)
    assert log.get_records() == []


def test_a_change_that_is_not_saved_is_told_in_plain_words() -> None:
    log = LogService()
    told: list[ProjectWriteError] = []
    error = ProjectWriteError(WriteProblem.FULL, "The disk is full.")

    def refused() -> None:
        raise error

    executor = MainThreadExecutor(not_saved=told.append)
    executor.submit(refused)
    executor.submit(_fails)
    while executor.pending:
        executor.drain()
    assert told == [error]
    # Only the other error is one of the app.
    assert [record.payload["error"] for record in log.get_records()] == [
        "RuntimeError: broken"
    ]
    # Without a window, the log tells it.
    headless = MainThreadExecutor()
    headless.submit(refused)
    headless.drain()
    assert "The disk is full." in log.get_records()[-1].payload["error"]


def test_the_editor_tells_a_change_that_is_not_saved_the_same_way_everywhere(
    tmp_path: Path,
) -> None:
    told: list[ProjectWriteError] = []
    error = ProjectWriteError(WriteProblem.FULL, "The disk is full.")

    def refused() -> None:
        raise error

    runtime = build_runtime(
        tmp_path / "catalog.xknxcatalog",
        RuntimeHooks(not_saved=told.append),
        master=cast(MasterData, object()),
    )
    runtime.executor.submit(refused)
    runtime.executor.drain()
    assert told == [error]
    assert runtime.api.not_saved is not None
    runtime.api.not_saved(error)
    assert told == [error, error]


def test_refusals_are_raised_only_within():
    """An error ends it as well, and an inner one leaves the outer one as it was."""
    with refusals_raised():
        with pytest.raises(ValueError, match="refused"), refusals_raised():
            raise ValueError("refused")
        assert raise_on_refusal.get()
    assert not raise_on_refusal.get()
