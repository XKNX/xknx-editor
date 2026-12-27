"""The session log file: one file per run in the per-user log folder (Help > Open Log Folder).

Each run writes ``xknx-editor_<date>_<time>_<pid>.log``, so runs side by side never share a file
and the newest one is the run to report. Only the newest runs' files are kept. The frozen app's
entry point opens it first (for native and Python crash output); the log service writes to the same
file object.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from pathlib import Path
from typing import IO, Any

import platformdirs

from xknxeditor.app.settings import SettingsProblem, report_problem

_APP_NAME = "xknx-editor"
# Session log files kept, the current one included.
_KEEP = 10
_LEGACY_LOG = "xknx-editor.log"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

_session: IO[str] | None = None


def log_dir() -> Path:
    """The per-user log folder (e.g. ``%LOCALAPPDATA%\\xknx-editor\\xknx-editor\\Logs``)."""
    return Path(platformdirs.user_log_dir(_APP_NAME))


def _session_logs(folder: Path) -> list[Path]:
    """The session log files in ``folder``, newest first."""
    return sorted(folder.glob(f"{_APP_NAME}_*.log"), reverse=True)


def _prune(folder: Path) -> None:
    """Delete all but the newest session logs, and the single log older versions appended to in the
    temp folder. A file still open in a running instance stays."""
    for old in [
        *_session_logs(folder)[_KEEP - 1 :],
        Path(tempfile.gettempdir()) / _LEGACY_LOG,
    ]:
        with contextlib.suppress(OSError):
            old.unlink()


def session_log() -> IO[str]:
    """This run's log file, opened (line-buffered, appending) on the first call. When it cannot be
    opened, the editor runs without one, and the user is told."""
    global _session
    if _session is None:
        try:
            _session = _open_log(log_dir())
        except OSError as error:
            _tell_no_log(error)
            _session = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - kept for the run
    return _session


def _open_log(folder: Path) -> IO[str]:
    folder.mkdir(parents=True, exist_ok=True)
    _prune(folder)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    path = folder / f"{_APP_NAME}_{stamp}_{os.getpid()}.log"
    return open(path, "a", encoding="utf-8", errors="backslashreplace", buffering=1)


def _tell_no_log(error: OSError) -> None:
    """Have the user told (once) that nothing is written to the log file."""
    detail = error.strerror or str(error)
    report_problem(SettingsProblem("no_log", log_dir(), detail=detail))


def set_session_log(file: IO[str] | None) -> None:
    """Write this run's log to ``file`` instead (tests, which must not touch the user's log folder);
    None opens the session log file again on the next call of :func:`session_log`."""
    global _session
    _session = file


class PlainTextFile:
    """Writes to a log file without the console's colour codes. The editor goes on when that
    fails, e.g. because the disk is full."""

    def __init__(self, file: IO[str]) -> None:
        self._file = file

    def write(self, data: str) -> int:
        try:
            self._file.write(_ANSI.sub("", data))
        except OSError as error:
            _tell_no_log(error)
        return len(data)

    def flush(self) -> None:
        with contextlib.suppress(OSError):
            self._file.flush()


class LoggedStream:
    """A standard stream (the terminal, /dev/null) whose text also goes to a log file. Each gets all
    of it even when the other fails, e.g. because the terminal was closed or the disk is full."""

    def __init__(self, stream: IO[str], log: IO[str]) -> None:
        self._stream = stream
        self._log = PlainTextFile(log)

    def write(self, data: str) -> int:
        for target in (self._log, self._stream):
            with contextlib.suppress(OSError, ValueError):
                target.write(data)
        return len(data)

    def flush(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self._stream.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)
