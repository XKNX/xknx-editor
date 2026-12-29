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
import threading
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

# How large the file of a run becomes (octets): far more than an ordinary run writes, and all kept
# files stay below half a gigabyte. With every frame logged (--log-frames) it may be larger.
_MAX_SIZE = 50 << 20
_MAX_SIZE_FRAMES = 1 << 30
_max_size = _MAX_SIZE
# The local date and time each line of the log begins with (ISO 8601).
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
# A line of the log below an error, as the log service writes it. Older versions wrote no date.
_NO_ERROR = re.compile(
    r"(?:\d{4}-\d\d-\d\dT)?\d\d:\d\d:\d\d \[(?:debug|info|warning)\b"
)
_FULL = (
    "the log file has reached its largest size, only errors are written from here on"
)

_session: IO[str] | None = None
# The file that has reached its size, once that is written into it.
_full: IO[str] | None = None
_full_lock = threading.Lock()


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


def keep_more() -> None:
    """Let this run's log become larger, as every frame is logged."""
    global _max_size
    _max_size = _MAX_SIZE_FRAMES


def _is_full(file: IO[str]) -> bool:
    try:
        return os.fstat(file.fileno()).st_size >= _max_size
    except (OSError, ValueError):
        return False  # not a file on disk, or closed


def _tell_full(file: IO[str]) -> None:
    """Write once into ``file`` why lines are missing from here on."""
    global _full
    with _full_lock:
        if _full is file:
            return
        _full = file
    file.write(f"{time.strftime(TIME_FORMAT)} [warning  ] {_FULL}\n")


class PlainTextFile:
    """Writes to a log file without the console's colour codes; to one that has reached its largest
    size only errors and what is no line of the log, e.g. a traceback. It stays open and in place
    (crash output goes there too). The editor goes on when writing fails, e.g. because the disk is
    full."""

    def __init__(self, file: IO[str]) -> None:
        self._file = file

    def write(self, data: str) -> int:
        text = _ANSI.sub("", data)
        try:
            if _NO_ERROR.match(text) and _is_full(self._file):
                _tell_full(self._file)
            else:
                self._file.write(text)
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
