"""What the window of a plug-in shows for an exception."""

from __future__ import annotations

import structlog

from xknxeditor.app.plugins.connection.service import SHOWN_IN_WINDOW
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj import ProjectStorageError

_log = structlog.get_logger(__name__)


def failure(exc: Exception) -> str:
    """Why a change or a file was refused, or that the plug-in failed. What was refused tells why
    itself. Anything else is logged with its traceback, also a change that could not be saved,
    although its own text says all the user needs. The window shows the text, so the log entry
    makes no message of its own."""
    # Not loaded at the start of the editor, see test_startup_imports.
    from xknxeditor.dali.connection import DaliCommissioningError

    if isinstance(exc, (ValueError, OSError, DaliCommissioningError)):
        return str(exc)
    if isinstance(exc, ProjectStorageError):
        _log.error("change not saved", exc_info=exc, shown=SHOWN_IN_WINDOW)
        return str(exc)
    _log.error("plug-in failed", exc_info=exc, shown=SHOWN_IN_WINDOW)
    return S.PLUGIN_CHANGE_FAILED.format(error=f"{type(exc).__name__}: {exc}")
