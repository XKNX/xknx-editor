"""Keep the Mac awake while the editor works on the bus.

macOS puts an idle Mac to sleep in the middle of a download, and slows an app down whose window is
not visible (App Nap). An ``NSProcessInfo`` activity prevents both while it is held; the display may
still turn off, and closing the lid still puts the Mac to sleep. Windows and Linux: nothing happens
(PyObjC is installed on the Mac only, so it is imported only there)."""

from __future__ import annotations

import importlib
import sys
from typing import Any

# Shown by ``pmset -g assertions``.
_REASON = "KNX bus operation"


class KeepAwake:
    """Holds at most one activity. ``hold`` is told the wanted state every frame, so whatever way
    an operation ends, the next frame lets the Mac sleep again."""

    def __init__(self) -> None:
        self._activity: Any = None

    def hold(self, wanted: bool) -> None:
        if sys.platform != "darwin" or wanted == (self._activity is not None):
            return
        foundation: Any = importlib.import_module("Foundation")
        process = foundation.NSProcessInfo.processInfo()
        if wanted:
            self._activity = process.beginActivityWithOptions_reason_(
                foundation.NSActivityUserInitiated, _REASON
            )
        else:
            activity, self._activity = self._activity, None
            process.endActivity_(activity)
