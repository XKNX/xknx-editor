"""The order in which the views follow an edit.

What an edit changes shows first where the user works: the trees, the editor and the details are
made anew in the next frame. The views that only tell something about the whole project (Health,
the Device Overview, the names in the monitors, the numbers in the status bar) follow after it, one
in each frame, and show what they showed until then. All of them in one frame would keep the window
from answering that much longer.

What an action rests on is never taken from a view that has not followed yet: those views ask the
project again when they are used.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from imgui_bundle import imgui

# From this long on (seconds; set, not measured) a view is also made anew in the frame of an edit:
# else none would follow while one edit comes after the other.
_LONGEST_WAIT = 0.5


class LateViews:
    def __init__(
        self,
        revision: Callable[[], object],
        wake: Callable[[], None] = lambda: None,
        *,
        frame: Callable[[], int] = imgui.get_frame_count,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        """``revision`` changes with every edit; ``wake`` has the next frame drawn at once where
        frames are drawn only now and then."""
        self._get_revision = revision
        self._wake = wake
        self._frame = frame
        self._now = now
        self._revision: object = None
        # The frame the edit was seen in, and the one in which a view had its turn last.
        self._edited = -1
        self._taken = -1
        # The views that wait: since when, the frame that was in, and the one they asked in last.
        self._waiting: dict[str, tuple[float, int, int]] = {}

    def turn(self, view: str) -> bool:
        """Whether ``view`` may be made anew in this frame. It asks only when it is not up to
        date, and again in the next frame when it may not. The one that waits longest is next."""
        frame, revision = self._frame(), self._get_revision()
        if revision != self._revision:
            self._revision, self._edited = revision, frame
        # One that did not ask in the last frame is not shown any more.
        self._waiting = {
            name: wait for name, wait in self._waiting.items() if wait[2] >= frame - 1
        }
        now = self._now()
        since, first, _last = self._waiting.get(view, (now, frame, frame))
        self._waiting[view] = since, first, frame
        # Not in the frame of the edit, unless one edit follows the other for long.
        due = self._edited != frame or (first != frame and now - since >= _LONGEST_WAIT)
        longest = min(self._waiting, key=lambda name: self._waiting[name][0])
        if self._taken == frame or not due or longest != view:
            self._wake()
            return False
        self._taken = frame
        del self._waiting[view]
        return True
