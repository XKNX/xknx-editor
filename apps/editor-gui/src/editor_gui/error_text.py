"""The text of an exception for a message to the user or for the log."""

from __future__ import annotations


def error_text(error: BaseException) -> str:
    """The kind of ``error`` and what it says; only the kind when it says nothing (a bare
    ``TimeoutError()``)."""
    kind, text = type(error).__name__, str(error).strip()
    return f"{kind}: {text}" if text else kind
