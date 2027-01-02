"""Work on a thread whose result is taken later, and what exiting knows of it."""

from __future__ import annotations

import threading

import pytest

from xknxeditor.app import running_tasks
from xknxeditor.app.tests.waiting import wait_until

_WAIT = 60.0


def _ours(label: str) -> list[running_tasks.RunningTask]:
    return [task for task in running_tasks.tasks() if task.label == label]


def test_the_result_comes_from_a_daemon_thread_of_that_name() -> None:
    go = threading.Event()

    def work() -> threading.Thread:
        assert go.wait(_WAIT)
        return threading.current_thread()

    before = running_tasks.tasks()
    result = running_tasks.start_result(work, name="reader")
    assert not result.done()
    # Nothing that exiting asks about or waits for.
    assert running_tasks.tasks() == before
    go.set()
    thread = result.result(_WAIT)
    assert (thread.name, thread.daemon) == ("reader", True)


def test_an_error_is_kept_for_who_takes_the_result() -> None:
    def work() -> None:
        raise ValueError("damaged")

    result = running_tasks.start_result(work, name="reader")
    with pytest.raises(ValueError, match="damaged"):
        result.result(_WAIT)


@pytest.mark.parametrize("fails", [False, True])
def test_with_a_label_it_is_a_task_until_it_ends(fails: bool) -> None:
    stop = threading.Event()

    def work() -> str:
        assert stop.wait(_WAIT)
        if fails:
            raise OSError
        return "done"

    result = running_tasks.start_result(
        work, name="reader", label="Reading", asks=False, cancel=stop.set
    )
    (task,) = _ours("Reading")
    assert not task.asks and task.cancel is not None
    task.cancel()
    assert isinstance(result.exception(_WAIT), OSError) is fails
    wait_until(lambda: not _ours("Reading"))
