"""What a call leaves behind for the garbage collector, without what the rest of the process
leaves."""

from __future__ import annotations

import gc
import tracemalloc
from collections.abc import Callable


def left_in_cycles(call: Callable[[], object]) -> list[object]:
    """The objects created during ``call`` that only the garbage collector can free.

    The collector finds the garbage of the whole process, also of other threads and of earlier
    tests. ``tracemalloc`` knows where each object was created: only those created below the call
    in this function count."""
    # Started here, as tracing with fewer frames could miss this function and find nothing.
    assert not tracemalloc.is_tracing()
    gc.collect()
    gc.disable()
    gc.set_debug(gc.DEBUG_SAVEALL)
    tracemalloc.start(256)
    try:
        call()
        gc.collect()
        return [found for found in gc.garbage if _created_in_the_call(found)]
    finally:
        tracemalloc.stop()
        gc.set_debug(0)
        gc.garbage.clear()
        gc.enable()


def _created_in_the_call(found: object) -> bool:
    trace = tracemalloc.get_object_traceback(found)
    return trace is not None and any(frame.filename == __file__ for frame in trace)
