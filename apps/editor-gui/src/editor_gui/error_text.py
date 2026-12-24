"""The text of an exception for a message to the user or for the log."""

from __future__ import annotations

import re

# What stands before the server in an address: ``user:password@``.
_CREDENTIALS = re.compile(r"[^\s/@:]*:[^\s/@]*@(?=[^\s/@])")


def without_credentials(text: str) -> str:
    """``text`` without the user name and password an address in it may have before its server."""
    return _CREDENTIALS.sub("", text) if "@" in text else text


def error_text(error: BaseException) -> str:
    """The kind of ``error`` and what it says; only the kind when it says nothing (a bare
    ``TimeoutError()``)."""
    kind, text = type(error).__name__, str(error).strip()
    return f"{kind}: {text}" if text else kind
