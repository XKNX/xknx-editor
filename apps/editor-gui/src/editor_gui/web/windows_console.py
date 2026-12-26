"""Ctrl+C in the Windows terminal that the packaged editor was started from (``--web``).

The packaged app is a window program that attaches itself to that terminal (see
``tools/desktop_entry.py``). Windows then forgets the console handler Python set up when it
started, and ``signal.signal`` does not bring it back: Ctrl+C would cut the process off in the
middle of its work, and with a project open it can stay behind and keep its port. So the app
registers a handler of its own.
"""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

assert sys.platform == "win32"

_CTRL_C, _CTRL_BREAK, _CTRL_CLOSE = 0, 1, 2
# Windows ends the process when the handler for a closed terminal returns, and after about five
# seconds in any case.
_CLOSE_SECONDS = 10.0

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
_kernel32.SetConsoleCtrlHandler.argtypes = (_HANDLER, wintypes.BOOL)
_kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
# Kept alive for as long as Windows may call them.
_handlers: list[object] = []


def on_console_stop(stop: Callable[[], None]) -> None:
    """Call ``stop`` (on a thread of its own) for Ctrl+C, Ctrl+Break and a closed terminal."""

    def handle(event: int) -> bool:
        if event not in (_CTRL_C, _CTRL_BREAK, _CTRL_CLOSE):
            return False
        stop()
        if event == _CTRL_CLOSE:
            time.sleep(_CLOSE_SECONDS)  # the app ends meanwhile
        return True

    handler = _HANDLER(handle)
    if not _kernel32.SetConsoleCtrlHandler(handler, True):
        raise ctypes.WinError(ctypes.get_last_error())
    _handlers.append(handler)
