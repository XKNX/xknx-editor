"""Requests run on the main thread and their timeouts."""

import threading
import time

import pytest

from editor_gui.concurrency import MainThreadExecutor
from editor_gui.tests.app_patch import patch_app_global


def test_a_request_returns_the_result_the_main_thread_produced():
    executor = MainThreadExecutor()
    thread = threading.Thread(target=lambda: (time.sleep(0.05), executor.drain()))
    thread.start()
    assert executor.run(lambda: 7, timeout=5) == 7
    thread.join()


def test_a_timeout_the_request_raised_itself_is_passed_on():
    executor = MainThreadExecutor()
    thread = threading.Thread(target=lambda: (time.sleep(0.05), executor.drain()))
    thread.start()

    def work() -> None:
        raise TimeoutError("The bus did not answer")

    with pytest.raises(TimeoutError, match=r"^The bus did not answer$"):
        executor.run(work, timeout=5)
    thread.join()


def test_a_request_the_main_thread_never_took_times_out_with_a_reason():
    executor = MainThreadExecutor()
    ran: list[int] = []
    with pytest.raises(TimeoutError, match=r"within 0\.01 s; it was not run"):
        executor.run(lambda: ran.append(1), timeout=0.01)
    executor.drain()
    assert not ran


def test_a_request_still_running_after_its_timeout_says_so():
    executor = MainThreadExecutor()
    started, release = threading.Event(), threading.Event()

    def work() -> int:
        started.set()
        release.wait(5)
        return 1

    def main() -> None:
        while not started.is_set():
            executor.drain()
            time.sleep(0.001)

    thread = threading.Thread(target=main)
    thread.start()
    try:
        with pytest.raises(TimeoutError, match="still running it"):
            executor.run(work, timeout=0.2)
    finally:
        release.set()
        thread.join()


def test_a_burst_yields_between_requests_and_wakes_the_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui import concurrency

    now = 0.0
    monkeypatch.setattr(concurrency, "perf_counter", lambda: now)
    wake = threading.Event()
    executor = MainThreadExecutor(wake=wake.set)
    ran: list[int] = []

    def work(index: int) -> None:
        nonlocal now
        ran.append(index)
        now += 0.003

    first = executor.submit(lambda: work(1))
    second = executor.submit(lambda: work(2))
    third = executor.submit(lambda: work(3))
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
    from editor_gui import concurrency

    now = 0.0
    monkeypatch.setattr(concurrency, "perf_counter", lambda: now)
    executor = MainThreadExecutor()
    ran: list[str] = []

    def slow() -> None:
        nonlocal now
        now += 1
        executor.submit(lambda: ran.append("nested"))
        raise ValueError("failed")

    first = executor.submit(slow)
    canceled = executor.submit(lambda: ran.append("canceled"))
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

    from editor_gui import main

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
    monkeypatch.setattr(main, "screen_room", lambda: None)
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
