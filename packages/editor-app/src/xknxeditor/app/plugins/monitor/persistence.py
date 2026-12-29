"""Persist a monitor's telegrams per project, reusing the CommunicationLog XML serializer.

The Group Monitor can keep its telegrams across restarts: they are written under the config dir in
a folder per project (so each project reloads its own log) and bounded by an optional size in MB.
Telegrams recorded before the first project opens go to that project.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from xknxeditor.app.plugins.backups.store import project_folder
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import LogState, MonitorRecord, TelegramLog
from xknxeditor.app.plugins.monitor.xmlio import document, export_row, import_xml
from xknxeditor.app.settings import config_dir, load_settings, save_settings

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger, PluginAPI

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
        self,
        path: Path,
        max_file_mb: int,
        previous: Path | None = None,
        keep: Literal["nothing", "unsaved", "new", "all"] = "nothing",
        going_on: Callable[[], list[MonitorRecord]] = list,
    ) -> None:
        """Replace the log with the records in ``path``. Telegrams recorded since the last write
        still go to ``previous``, the file the log belonged to until now. With ``keep`` records
        of the log stay after those in ``path`` (see :meth:`TelegramLog.replace`), and the next
        save writes both; without any that stay, the entries of ``going_on`` follow (see
        :meth:`MonitorService.going_on`)."""
        with self._lock:
            self._finish()
            try:
                records = self._read(path)
            except OSError:  # not even renamed: the next write tries that again
                records = []
            old = self._log.replace(records, keep, going_on())
            self._saved = None if old.kept else (path, old.state, max_file_mb)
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
        self._log.mark_saved(state, in_project=True)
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
        except (
            OSError,
            ValueError,
        ) as error:  # ValueError: a record that cannot be written
            if self._failed is not None and not self._failing:
                self._failed(path, str(error))
            self._failing = True
            return False
        self._failing = False
        return True


_SETTINGS = "monitor"
# Seconds from the end of an autosave of the persisted Group Monitor to the next one.
_AUTOSAVE_SECONDS = 10.0


class ProjectLog:
    """Load and save the Group Monitor recording for the current project."""

    def __init__(
        self,
        api: PluginAPI,
        log: TelegramLog,
        logger: Logger,
        settings: dict[str, Any],
        going_on: Callable[[], list[MonitorRecord]] = list,
    ) -> None:
        """``going_on``: the entries of a recording that runs while a project's telegrams are
        loaded (see :meth:`MonitorService.going_on`)."""
        self._going_on = going_on
        self._api = api
        self._log = log
        self._persist = settings.get("persist") is True
        mb = settings.get("max_file_mb")
        self._max_file_mb = mb if isinstance(mb, int) and mb >= 0 else 10
        # The project whose telegrams the log currently holds (its file is the flush target).
        self._owner_guid = ""
        self._owner_name = ""
        # Unreadable files that were kept under another name, to tell the user about.
        self._kept_files: list[Path] = []
        self._logger = logger
        self._saver = LogSaver(
            self._log,
            lambda path, error: logger.warning(
                "telegrams of the group monitor not saved", path=str(path), error=error
            ),
            self._on_damaged_file,
        )
        self._last_autosave = 0.0
        self._unsubscribe_closing = api.project.subscribe("closing", self.flush_current)

    def close(self) -> None:
        self.flush_current()
        self._unsubscribe_closing()

    @property
    def persist(self) -> bool:
        return self._persist

    @property
    def max_file_mb(self) -> int:
        return self._max_file_mb

    def set_persist(self, value: bool) -> None:
        value = bool(value)
        if value == self._persist:
            return
        if not value:
            # Turn off: switch to a newly-opened project first so its file keeps its own
            # telegrams, then write a final time while still persisting.
            current = self._current_project()
            if current is not None:
                guid, name = current
                if guid != self._owner_guid:
                    self._adopt(guid, name)
                else:
                    self._owner_name = name
            self.flush_current()
            self._persist = False
            self._save_setting("persist", False)
            return
        # Turn on: bind to the open project. Its persisted telegrams come first, then what is
        # recorded already, and both are written out.
        self._persist = True
        self._save_setting("persist", True)
        current = self._current_project()
        if current is None:
            self._owner_guid = ""
            return
        guid, name = current
        # Another project's saved telegrams stay in its own file; only what was recorded since
        # moves into this one.
        keep: Literal["new", "all"] = (
            "new" if self._owner_guid and self._owner_guid != guid else "all"
        )
        self._owner_guid, self._owner_name = guid, name
        self._saver.restore(
            group_file(guid, name), self._max_file_mb, None, keep, self._going_on
        )
        self.flush_current()
        self._last_autosave = time.monotonic()

    def set_max_file_mb(self, value: int) -> None:
        value = max(int(value), 0)
        if value == self._max_file_mb:
            return
        self._max_file_mb = value
        self._save_setting("max_file_mb", value)

    @staticmethod
    def _save_setting(key: str, value: bool | int) -> None:
        """Only the setting changed: another editor may have changed the others."""
        data = load_settings(_SETTINGS)
        data[key] = value
        save_settings(_SETTINGS, data)

    def _current_project(self) -> tuple[str, str] | None:
        """The open project's ``(guid, name)`` while persisting, else None."""
        project = self._api.project
        if not self._persist or not project.is_open or project.loading:
            return None
        info = project.get_project_metadata()
        return project.ensure_guid(), (
            info.name if info is not None else ""
        ) or "Project"

    def flush_current(self) -> None:
        """Write the Group Monitor's log to its owning project's file, if persisting and it
        changed. The file is complete on return, also when it was being written. Flushes to
        the owner the log currently holds (not the project that happens to be open now), so a quick
        close right after a switch cannot write one project's telegrams into another's file."""
        if not self._persist or not self._owner_guid:
            return
        self._saver.save(
            group_file(self._owner_guid, self._owner_name),
            self._max_file_mb,
        )

    def saved_with_project(self) -> bool:
        """Whether the Group Monitor's log is written to a project's file."""
        return self._persist and bool(self._owner_guid)

    def _on_damaged_file(self, kept: Path, error: str) -> None:
        """Maybe on the thread that writes: the next frame tells the user."""
        self._logger.warning(
            "saved telegrams of the group monitor not readable",
            path=str(kept),
            error=error,
            told=S.SAVED_UNREADABLE.format(path=kept),
        )
        self._kept_files.append(kept)

    def _adopt(self, guid: str, name: str) -> None:
        """Adopt ``guid``/``name`` as owner and replace the log with its saved telegrams.
        Unsaved telegrams go to the previous owner's file, or stay after the loaded ones when
        there was no previous owner."""
        previous = (
            group_file(self._owner_guid, self._owner_name) if self._owner_guid else None
        )
        self._owner_guid, self._owner_name = guid, name
        self._saver.restore(
            group_file(guid, name),
            self._max_file_mb,
            previous,
            "unsaved" if previous is None else "nothing",
            self._going_on,
        )
        self._last_autosave = time.monotonic()

    def autosave_tick(self) -> None:
        """Called each frame from the app loop: load a newly-opened project's file, write it
        periodically in the background. Does nothing while a project is loading, so a transient
        import does not make the log reload and drop telegrams recorded since."""
        while self._kept_files:
            path = self._kept_files.pop(0)
            self._api.tell_refused(S.SAVED_UNREADABLE.format(path=path))
        current = self._current_project()
        if current is None:
            return
        guid, name = current
        if guid != self._owner_guid:
            # A different project is open now: switch to it before autosaving.
            self._adopt(guid, name)
            return
        self._owner_name = name  # keep the file name current across a rename
        now = time.monotonic()
        if self._saver.writing:
            self._last_autosave = now
        elif now - self._last_autosave >= _AUTOSAVE_SECONDS and self._saver.changed(
            self._max_file_mb
        ):
            self._saver.start(group_file(guid, name), self._max_file_mb)
            self._last_autosave = now
