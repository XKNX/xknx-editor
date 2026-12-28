"""Projects opened from the Finder on macOS (a double-click, Open With, a drop on the Dock icon).

Windows and Linux pass the file as an argument. macOS sends the app an event instead, at the start as
well as while it runs, and AppKit hands it to the application's delegate
(``application:openFiles:``). That delegate belongs to GLFW, which does not answer the event, so the
method is added to its class. AppKit calls it on the main thread: at a start while GLFW is set up,
before the app's own setup, later while the render loop handles its events."""

from __future__ import annotations

import importlib
import logging
import os
import sys
from collections.abc import Callable, Iterable
from typing import Any

logger = logging.getLogger(__name__)

_DELEGATE = "GLFWApplicationDelegate"
_REPLY_SUCCESS = 0  # NSApplicationDelegateReplySuccess


def supported(*, web: bool) -> bool:
    """Whether the Finder can open files with this start: only the packaged app declares the file
    types (from the sources, AppKit would report the interpreter's arguments as files), and the
    browser UI (``web``) has no GLFW."""
    return sys.platform == "darwin" and bool(getattr(sys, "frozen", False)) and not web


def install(on_open: Callable[[list[str]], None], left_out: Iterable[str] = ()) -> bool:
    """Call ``on_open`` with the paths of each open event; whether GLFW's delegate was found. Before
    the window is created, so the event of a start is not missed. AppKit can report arguments of the
    command line as files too: those in ``left_out`` are none, and are passed over once each."""
    objc: Any = importlib.import_module("objc")
    not_files = {os.path.realpath(arg) for arg in left_out}

    def open_files(_delegate: Any, application: Any, files: Any) -> None:
        opened: list[str] = []
        for file in map(str, files):
            path = os.path.realpath(file)
            if path in not_files:
                not_files.remove(path)
            else:
                opened.append(file)
        on_open(opened)
        application.replyToOpenOrPrint_(_REPLY_SUCCESS)

    try:
        delegate = objc.lookUpClass(_DELEGATE)
    except objc.error:
        logger.warning("%s not found, files do not open from the Finder", _DELEGATE)
        return False
    method = objc.selector(
        open_files, selector=b"application:openFiles:", signature=b"v@:@@"
    )
    objc.classAddMethods(delegate, [method])
    return True
