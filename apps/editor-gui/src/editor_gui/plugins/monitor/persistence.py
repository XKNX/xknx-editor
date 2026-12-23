"""Persist a monitor's telegrams per project, reusing the CommunicationLog XML serializer.

The Group Monitor can keep its telegrams across restarts: they are written under the config dir in
a folder per project (so each project reloads its own log) and bounded by an optional size in MB.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from editor_gui.plugins.backups.store import project_folder
from editor_gui.plugins.monitor.records import LogState, MonitorRecord, TelegramLog
from editor_gui.plugins.monitor.xmlio import document, export_row, import_xml
from editor_gui.settings import config_dir

_MB = 1024 * 1024
# A write in the background pauses after this many records for this long (seconds). Python runs one
# thread at a time, so without the pauses the user interface would wait for it again and again.
_BLOCK = 200
_PAUSE = 0.001


def monitor_dir() -> Path:
    """The folder holding the per-project persistence folders."""
    return config_dir() / "monitor"


def group_file(guid: str, name: str) -> Path:
    """The Group Monitor's persistence file for the project ``guid``/``name`` (readable name as a
    prefix, the short guid making it unique), under ``<config dir>/monitor/``."""
    return project_folder(monitor_dir(), guid, name) / "group.xml"


def load(path: Path) -> list[MonitorRecord]:
    """The telegrams persisted at ``path`` (empty when missing or unreadable)."""
    try:
        return import_xml(path.read_bytes()).records
    except (OSError, ValueError):
        return []


def _set_aside(path: Path) -> Path:
    """Rename the unreadable file at ``path``, so that no save replaces it; returns its new
    path."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    kept = path.with_name(f"{path.stem}-damaged-{stamp}{path.suffix}")
    number = 1
    while kept.exists():
        number += 1
        kept = path.with_name(f"{path.stem}-damaged-{stamp}-{number}{path.suffix}")
    path.rename(kept)
    return kept


def _bounded(
    records: list[MonitorRecord], max_file_mb: int, pause: Callable[[], object]
) -> list[bytes]:
    """The parts of a CommunicationLog with the newest ``records`` that fit into ``max_file_mb``
    (0 = no limit). A single record larger than the limit is kept (it cannot be split). Written
    from the newest to the oldest, so a record that does not fit ends it."""
    # What the document takes without its records.
    left = max_file_mb * _MB - sum(map(len, document([b" "]))) + 1
    blocks: list[bytes] = []
    kept = False
    for end in range(len(records), 0, -_BLOCK):
        rows: list[bytes] = []
        for record in reversed(records[max(end - _BLOCK, 0) : end]):
            row = export_row(record)
            left -= len(row)
            if max_file_mb and left < 0 and kept:
                blocks.append(b"".join(reversed(rows)))
                return document(reversed(blocks))
            rows.append(row)
            kept = kept or bool(row)
        blocks.append(b"".join(reversed(rows)))
        pause()
    return document(reversed(blocks))


class LogSaver:
    """Keeps the file of a log up to date: :meth:`start` writes it in the background, while
    recording goes on, :meth:`save` at once. One write runs at a time and always a newer one after
    an older one, each with the records and the path of the moment it was asked for. The file can
    hold fewer records than the log, which is bounded by its count only."""

    def __init__(
        self,
        log: TelegramLog,
        failed: Callable[[Path, str], None] | None = None,
        damaged: Callable[[Path, str], None] | None = None,
    ) -> None:
        """``failed`` hears of a file that cannot be written (its path and the error), once until
        a write succeeds; it is tried again with the next save. ``damaged`` hears of a file that
        could not be read: the path it is kept at now, and the error. Both are called on the
        thread that writes."""
        self._log = log
        self._failed = failed
        self._damaged = damaged
        # The files known to be readable or absent, which a write may replace.
        self._replaceable: set[Path] = set()
        self._failing = False
        # Held while a write is started or waited for; the thread itself does not take it.
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Set when someone waits for the thread: it makes no more pauses.
        self._hurry = threading.Event()
        # What was written or loaded last: the path, the log's state and the size limit.
        self._saved: tuple[Path, LogState, int] | None = None

    @property
    def writing(self) -> bool:
        """Whether a write runs in the background."""
        thread = self._thread
        return thread is not None and thread.is_alive()

    def changed(self, max_file_mb: int) -> bool:
        """Whether the log or the limit differs from what was written or loaded last."""
        return self._saved is None or self._saved[1:] != (self._log.state, max_file_mb)

    def start(self, path: Path, max_file_mb: int) -> None:
        """Write the log to ``path`` in the background, if it changed and no write runs. Never
        waits."""
        if not self._lock.acquire(blocking=False):
            return
        try:
            if self.writing:
                return
            records, state = self._log.snapshot_state()
            target = (path, state, max_file_mb)
            if target == self._saved:
                return
            self._hurry.clear()
            self._thread = threading.Thread(
                target=self._write,
                args=(records, target, lambda: self._hurry.wait(_PAUSE)),
                name="Monitor-Save",
                daemon=True,
            )
            self._thread.start()
        finally:
            self._lock.release()

    def save(self, path: Path, max_file_mb: int) -> bool:
        """Write the log to ``path`` now, if it changed, after a write that still runs. Returns
        whether the file holds the log."""
        with self._lock:
            self._finish()
            records, state = self._log.snapshot_state()
            target = (path, state, max_file_mb)
            return target == self._saved or self._write(records, target)

    def restore(
        self, path: Path, max_file_mb: int, previous: Path | None = None
    ) -> None:
        """Replace the log with the records in ``path``. Telegrams recorded since the last write
        still go to ``previous``, the file the log belonged to until now."""
        with self._lock:
            self._finish()
            try:
                records = self._read(path)
            except OSError:  # not even renamed: the next write tries that again
                records = []
            old = self._log.replace(records)
            self._saved = (path, old.state, max_file_mb)
            if previous is not None and old.unsaved:
                self._store(old.records, previous, max_file_mb)

    def _read(self, path: Path) -> list[MonitorRecord]:
        """The telegrams in ``path``. A file that cannot be read is kept under another name; raises
        ``OSError`` when that fails."""
        records: list[MonitorRecord] = []
        try:
            records = import_xml(path.read_bytes()).records
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            kept = _set_aside(path)
            if self._damaged is not None:
                self._damaged(kept, str(error))
        self._replaceable.add(path)
        return records

    def _finish(self) -> None:
        if self._thread is not None:
            self._hurry.set()
            self._thread.join()
            self._thread = None

    def _write(
        self,
        records: list[MonitorRecord],
        target: tuple[Path, LogState, int],
        pause: Callable[[], object] = lambda: None,
    ) -> bool:
        path, state, max_file_mb = target
        if not self._store(records, path, max_file_mb, pause):
            return False
        self._saved = target
        self._log.mark_saved(state)
        return True

    def _store(
        self,
        records: list[MonitorRecord],
        path: Path,
        max_file_mb: int,
        pause: Callable[[], object] = lambda: None,
    ) -> bool:
        """Write ``records`` to ``path``; return whether that succeeded. Atomic (a sibling temp
        file is replaced into place), so a crash or a full disk never leaves a half-written file
        that would reload as an empty log."""
        tmp = path.with_name(path.name + ".tmp")
        try:
            if path not in self._replaceable:
                self._read(path)
            parts = _bounded(records, max_file_mb, pause)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as file:
                file.writelines(parts)
            tmp.replace(path)
        except (OSError, ValueError) as error:  # ValueError: text that is no Unicode
            if self._failed is not None and not self._failing:
                self._failed(path, str(error))
            self._failing = True
            return False
        self._failing = False
        return True
