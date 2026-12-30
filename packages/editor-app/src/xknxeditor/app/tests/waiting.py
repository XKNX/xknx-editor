"""Waiting in tests for what happens in the background, on another thread or on the bus loop."""

import asyncio
import inspect
import time
from collections.abc import Callable

# Only a hang takes this long. A test goes on as soon as the thing has happened, so a busy computer
# makes it slower, but does not fail it.
PATIENCE = 60.0


def _told(done: Callable[[], object], what: str) -> str:
    """What is waited for: ``what``, or the code of the condition."""
    if not what:
        try:
            what = " ".join(inspect.getsource(done).split())
        except (OSError, TypeError):
            what = repr(done)
    return f"after {PATIENCE:.0f} s still waiting for: {what}"


def wait_until(
    done: Callable[[], object],
    what: str = "",
    *,
    step: Callable[[], object] | None = None,
    pause: float = 0.005,
) -> None:
    """Wait for ``done``, doing ``step`` in between, such as drawing a frame."""
    end = time.monotonic() + PATIENCE
    while not done():
        assert time.monotonic() < end, _told(done, what)
        time.sleep(pause)
        if step is not None:
            step()


async def until(
    done: Callable[[], object], what: str = "", *, pause: float = 0.005
) -> None:
    """``wait_until`` on an event loop, for what can't set an ``asyncio.Event``."""
    end = time.monotonic() + PATIENCE
    while not done():
        assert time.monotonic() < end, _told(done, what)
        await asyncio.sleep(pause)
