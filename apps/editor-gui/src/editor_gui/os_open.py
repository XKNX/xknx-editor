"""Open a local file or a web address in the OS default handler (exported HTML label sheets,
help pages). In the browser UI both open in the user's browser instead."""

from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path


def open_path(path: str) -> bool:
    """Open ``path`` in the OS default application. Returns whether the request was dispatched.

    Uses :func:`webbrowser.open` on the ``file://`` URI, which is cross-platform stdlib and the right
    handler for HTML output. Best-effort: never raises."""
    from editor_gui import web

    if web.active_hub is not None:
        web.active_hub.offer_file(Path(path), show=True)
        return True
    try:
        return webbrowser.open(Path(path).resolve().as_uri())
    except (OSError, ValueError):
        return False


def open_app_link(url: str) -> bool:
    """Open a link of another program (``cursor://…``) in it. Returns whether there is one, as far
    as the system tells: a web browser, which :mod:`webbrowser` would try next, cannot open it."""
    from editor_gui import web

    if web.active_hub is not None:
        web.active_hub.open_url(url)
        return True
    try:
        if sys.platform == "win32":
            os.startfile(url)
            return True
        command = "open" if sys.platform == "darwin" else "xdg-open"
        process = subprocess.Popen(
            [command, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except OSError:
        return False
    try:
        return process.wait(timeout=2) == 0
    except subprocess.TimeoutExpired:
        return True  # it runs the program itself


def open_url(url: str) -> bool:
    """Open a web address in the default browser. Returns whether the request was dispatched."""
    from editor_gui import web

    if web.active_hub is not None:
        web.active_hub.open_url(url)
        return True
    return webbrowser.open(url)
