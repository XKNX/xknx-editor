"""Requests run on the main thread and their timeouts."""

import threading
import time

import pytest

from editor_gui.concurrency import MainThreadExecutor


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
