"""Only the cycles of the call itself are counted."""

from __future__ import annotations

import threading

from editor_gui.tests.reference_cycles_support import left_in_cycles


class _Node:
    def __init__(self) -> None:
        self.itself = self


def test_a_cycle_the_call_leaves_is_found() -> None:
    left = left_in_cycles(_Node)
    assert [type(found) for found in left if isinstance(found, _Node)] == [_Node]


def test_a_call_without_a_cycle_leaves_nothing() -> None:
    assert left_in_cycles(lambda: [object()]) == []


def test_the_garbage_of_another_thread_does_not_count() -> None:
    start, done = threading.Event(), threading.Event()

    def leave_garbage() -> None:
        start.wait(10)
        for _ in range(1000):
            _Node()
        done.set()

    other = threading.Thread(target=leave_garbage)
    other.start()

    def call() -> None:
        start.set()
        assert done.wait(10)

    left = left_in_cycles(call)
    other.join()
    assert left == []
