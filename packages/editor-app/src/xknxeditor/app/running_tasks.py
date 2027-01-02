"""The tasks that run beside the user interface (an import, an export, a backup …), whoever started
them: exiting looks here for what it would cut off. Any thread."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Generator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class RunningTask:
    """``label`` tells the user what runs. ``asks``: exiting asks first, as the user would lose
    something; not for what is simply done again (opening a project, looking for updates).
    ``cancel`` stops the task at its next check, without leaving anything half done; None for
    one that can only be waited for."""

    label: str
    asks: bool = True
    cancel: Callable[[], None] | None = None


_running: list[RunningTask] = []
_lock = threading.Lock()


def _end(task: RunningTask) -> None:
    with _lock:
        if task in _running:
            _running.remove(task)


@contextmanager
def running(
    label: str, *, asks: bool = True, cancel: Callable[[], None] | None = None
) -> Generator[None]:
    """The task ``label`` runs in this block (see :class:`RunningTask`)."""
    task = RunningTask(label, asks, cancel)
    with _lock:
        _running.append(task)
    try:
        yield
    finally:
        _end(task)


def start(
    label: str,
    work: Callable[[], None],
    *,
    name: str,
    asks: bool = True,
    cancel: Callable[[], None] | None = None,
) -> threading.Thread:
    """Run ``work`` on a thread ``name`` as the task ``label``, known from now on."""
    task = RunningTask(label, asks, cancel)

    def run() -> None:
        try:
            work()
        finally:
            _end(task)

    thread = threading.Thread(target=run, name=name, daemon=True)
    with _lock:
        _running.append(task)
    try:
        thread.start()
    except BaseException:
        _end(task)
        raise
    return thread


def start_result[T](
    work: Callable[[], T],
    *,
    name: str,
    label: str | None = None,
    asks: bool = True,
    cancel: Callable[[], None] | None = None,
) -> Future[T]:
    """Run ``work`` on a daemon thread ``name``. The future returned gets its result or its error,
    for a later frame to take. With a ``label`` exiting knows it as a task, as with :func:`start`,
    else it is cut off without a word."""
    future: Future[T] = Future()

    def run() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = work()
        except BaseException as exc:
            future.set_exception(exc)
        else:
            future.set_result(result)

    if label is None:
        threading.Thread(target=run, name=name, daemon=True).start()
    else:
        start(label, run, name=name, asks=asks, cancel=cancel)
    return future


def expect(label: str) -> Callable[[], None]:
    """The task ``label`` starts soon: known from now on, until the returned function is called
    (once :func:`start` knows it)."""
    task = RunningTask(label)
    with _lock:
        _running.append(task)
    return lambda: _end(task)


def tasks() -> list[RunningTask]:
    """The tasks running now, the oldest first."""
    with _lock:
        return list(_running)


def end_process_if_stuck(
    seconds: float,
    finish: Callable[[], object],
    *,
    exit_process: Callable[[int], object] = os._exit,
) -> threading.Thread:
    """The app exits now: a task that hangs may hold a lock the shutdown waits for, so end the
    process after ``seconds`` if one still runs then, once ``finish`` (which waits for the backup
    of the closed project) returned."""

    def watch() -> None:
        time.sleep(seconds)
        left = tasks()
        if not left:
            return  # the shutdown goes on by itself
        logger.warning(
            "ending although still running: %s", ", ".join(task.label for task in left)
        )
        finish()
        exit_process(0)

    thread = threading.Thread(target=watch, name="exit-watch", daemon=True)
    thread.start()
    return thread
