import gc
import threading
import weakref
from collections.abc import Callable

from xknxeditor.prod.gc_pause import (
    gc_paused,
    keep_long_lived,
    release_long_lived,
    short_lived,
)


def test_overlapping_pauses_from_two_threads() -> None:
    assert gc.isenabled()
    entered = threading.Event()
    release = threading.Event()

    def other() -> None:
        with gc_paused():
            entered.set()
            release.wait()

    with gc_paused():
        thread = threading.Thread(target=other)
        thread.start()
        entered.wait()
    # the first pause ended, the other thread's pause still runs
    assert not gc.isenabled()
    release.set()
    thread.join()
    assert gc.isenabled()


def test_keeps_a_disabled_collector_disabled() -> None:
    gc.disable()
    try:
        with gc_paused(), gc_paused():
            assert not gc.isenabled()
        assert not gc.isenabled()
    finally:
        gc.enable()


class _Node:
    """An object the collector tracks."""

    def __init__(self) -> None:
        self.peer: object = None


def test_long_lived_objects_are_left_out_of_collections_until_released() -> None:
    keep_long_lived(True)
    try:
        before = gc.get_freeze_count()
        with gc_paused(long_lived=True):
            kept = [_Node() for _ in range(1000)]
        # Left out of the collections now; a pause for others leaves nothing out.
        assert gc.get_freeze_count() >= before + 1000
        with gc_paused():
            others = [_Node() for _ in range(1000)]
        frozen = gc.get_freeze_count()
        gc.collect()
        assert gc.get_freeze_count() == frozen
        # Still freed when no longer used, cycles aside.
        kept.clear()
        assert gc.get_freeze_count() < frozen
        del others
    finally:
        release_long_lived()
        keep_long_lived(False)
    assert gc.get_freeze_count() == 0


def test_a_cycle_left_out_is_collected_once_released() -> None:
    keep_long_lived(True)
    try:
        with gc_paused(long_lived=True):
            first, second = _Node(), _Node()
            first.peer, second.peer = second, first
        node = weakref.ref(first)
        del first, second
        assert gc.collect() == 0
        assert node() is not None
        release_long_lived()
        assert node() is None
    finally:
        release_long_lived()
        keep_long_lived(False)


def test_releasing_nothing_does_not_collect() -> None:
    gc.disable()
    try:
        node = _Node()
        node.peer = node
        alive = weakref.ref(node)
        del node
        release_long_lived()
        assert alive() is not None
    finally:
        gc.enable()


def test_short_lived_objects_are_collected_and_what_was_left_out_stays_so() -> None:
    keep_long_lived(True)
    gc.disable()
    try:
        with gc_paused(long_lived=True):
            kept = [_Node() for _ in range(1000)]
        frozen = gc.get_freeze_count()
        with short_lived():
            with short_lived():
                pass
            with gc_paused(long_lived=True):
                node = _Node()
                node.peer = node
            alive = weakref.ref(node)
            del node
        assert alive() is None
        assert 1000 <= gc.get_freeze_count() <= frozen
        # Only within the block.
        with gc_paused(long_lived=True):
            later = [_Node() for _ in range(1000)]
        assert gc.get_freeze_count() >= 2000
        del kept, later
    finally:
        gc.enable()
        release_long_lived()
        keep_long_lived(False)


def _in_another_thread(run: Callable[[], None]) -> None:
    thread = threading.Thread(target=run)
    thread.start()
    thread.join()


def test_another_thread_leaves_its_objects_out_once_the_short_lived_are_collected() -> (
    None
):
    kept: list[_Node] = []

    def load() -> None:
        with gc_paused(long_lived=True):
            kept.extend(_Node() for _ in range(1000))

    keep_long_lived(True)
    gc.disable()
    try:
        with short_lived():
            node = _Node()
            node.peer = node
            alive = weakref.ref(node)
            _in_another_thread(load)
            assert gc.get_freeze_count() == 0
            del node
        assert alive() is None
        assert gc.get_freeze_count() >= 1000
    finally:
        gc.enable()
        release_long_lived()
        keep_long_lived(False)


def test_nothing_is_left_out_until_the_last_short_lived_block_ends() -> None:
    entered = threading.Event()
    leave = threading.Event()

    def copy() -> None:
        with short_lived():
            entered.set()
            leave.wait()

    other = threading.Thread(target=copy)
    keep_long_lived(True)
    try:
        other.start()
        entered.wait()
        with gc_paused(long_lived=True):
            kept = [_Node() for _ in range(1000)]
        with short_lived():
            pass
        assert gc.get_freeze_count() == 0
        leave.set()
        other.join()
        assert gc.get_freeze_count() >= 1000
        del kept
    finally:
        leave.set()
        release_long_lived()
        keep_long_lived(False)


def test_the_collector_stays_paused_while_objects_wait_to_be_left_out() -> None:
    def load() -> None:
        with gc_paused(long_lived=True):
            pass

    assert gc.isenabled()
    keep_long_lived(True)
    try:
        with short_lived():
            assert gc.isenabled()
            _in_another_thread(load)
            assert not gc.isenabled()
            _in_another_thread(load)
            assert not gc.isenabled()
        assert gc.isenabled()
        with short_lived():
            _in_another_thread(load)
            release_long_lived()
            assert gc.isenabled()
        assert gc.isenabled()
    finally:
        release_long_lived()
        keep_long_lived(False)


def test_a_pause_outlasting_the_short_lived_block_keeps_the_collector_off() -> None:
    def load() -> None:
        with gc_paused(long_lived=True):
            pass

    keep_long_lived(True)
    try:
        with short_lived():
            _in_another_thread(load)
            pause = gc_paused()
            pause.__enter__()
        assert not gc.isenabled()
        pause.__exit__(None, None, None)
        assert gc.isenabled()
    finally:
        release_long_lived()
        keep_long_lived(False)


def test_what_was_released_meanwhile_is_not_left_out_later() -> None:
    def load_and_close() -> None:
        with gc_paused(long_lived=True):
            pass
        release_long_lived()

    keep_long_lived(True)
    try:
        with short_lived():
            _in_another_thread(load_and_close)
        assert gc.get_freeze_count() == 0
    finally:
        release_long_lived()
        keep_long_lived(False)


def test_without_keeping_nothing_is_left_out() -> None:
    with gc_paused(long_lived=True):
        kept = [_Node() for _ in range(100)]
    assert gc.get_freeze_count() == 0
    del kept
