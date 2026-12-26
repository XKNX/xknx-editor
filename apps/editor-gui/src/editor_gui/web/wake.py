"""Wake the browser frame loop from a worker thread."""

import time


def wake_frame() -> None:
    """Request a frame if the browser UI is running."""
    from editor_gui.web import active_hub

    if active_hub is not None:
        active_hub.wake.set()


class TelegramWake:
    """Requests a frame for the first telegram after a silence while a browser is connected, because
    an unchanged UI is drawn only once a second. A telegram that changes the picture keeps the
    idle rate going for the next ones; a frame for each would only be more work. While others that
    change nothing on the screen keep coming, one that does can still show up to a second late.

    Called with every telegram, after the listeners that record it."""

    def __init__(self) -> None:
        self._last = float("-inf")

    def __call__(self, *_frame: object) -> None:
        from editor_gui.web import SETTLE_SECONDS, active_hub

        now = time.monotonic()
        silence, self._last = now - self._last, now
        if (
            silence >= SETTLE_SECONDS
            and active_hub is not None
            and active_hub.connected
        ):
            active_hub.wake.set()
