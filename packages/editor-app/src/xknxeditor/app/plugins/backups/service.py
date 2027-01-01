"""Making, listing and restoring the backups of the open project (files: see ``store``).

Backups are written on a thread of their own, one at a time, so the editor keeps going while a
large project is compressed. They are made on request, when a project is closed and at an
interval while it changes (see ``settings``); a project whose state did not change since the
newest backup of its file gets no automatic one. Several files can be of the same project (Save As,
the same ``.knxproj`` imported twice): their backups are listed together, but each file has its own
newest ones."""

from __future__ import annotations

import contextlib
import os
import queue
import shutil
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Generator
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.app import __version__, exit_notes, running_tasks
from xknxeditor.app.plugins.backups import settings as settings_store
from xknxeditor.app.plugins.backups.messages import S
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_HISTORY,
    KIND_IMPORT,
    KIND_INTERVAL,
    KIND_MANUAL,
    KIND_RESTORE,
    NOT_RESTORED,
    Backup,
    BackupError,
    BackupInfo,
    backups_of_file,
    backups_of_project,
    check_backup,
    check_project_file,
    check_writable,
    delete_backup,
    expired,
    extract_project,
    journal_of,
    list_backups,
    machine_name,
    move_aside,
    of_file,
    project_folder,
    project_identity,
    put_back,
    same_path,
    set_pinned,
    snapshot,
    still_at,
    user_name,
    write_backup,
)
from xknxeditor.app.plugins.project.local_copy import (
    copy_to_read,
    is_damaged,
    tells_damage,
)
from xknxeditor.app.plugins.project.service_mixins.device_restore import (
    DeviceNotRestored,
)
from xknxeditor.app.plugins.project.service_mixins.project_file import (
    DeviceWithKey,
    KeysLost,
)
from xknxeditor.proj import ProjectStorageError
from xknxeditor.proj.db import is_newer

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.service_mixins.device_restore import (
        RestoredDevice,
    )
    from xknxeditor.proj.core.device_restore import StoredDeviceInfo

# How often (seconds) the interval backup looks whether one is due.
_INTERVAL_CHECK = 60.0


@dataclass(frozen=True)
class ProjectMeta:
    """What a backup of the open project records, read while it is open. ``file`` is the file at
    ``working`` then, to notice another one put in its place, and ``generation`` tells the
    project from one opened later. ``undone`` is the key of its undone steps, ``steps`` that of
    all its steps."""

    guid: str
    name: str
    source: Path
    working: Path
    state: str
    undone: str
    steps: str
    file: os.stat_result | None
    generation: int


@dataclass(frozen=True)
class RestoredOverDamaged:
    """A backup restored over a damaged project: the ``devices`` that need a download as far as that
    could be read (see :meth:`BackupService.restore`), and where the damaged file is ``kept``."""

    devices: tuple[int, ...]
    kept: Path


class ProjectDamaged(Exception):
    """The file ``path`` of the open project is damaged, so its state cannot be saved as a backup
    before another one is restored; nothing was changed. ``keys_lost``: the devices whose KNX Secure
    keys only that file would have then, None when the keys in it cannot be read completely.
    ``keys_known_lost``: those of these devices that could be read, also then. Both name the scanned
    certificates too."""

    def __init__(
        self, path: Path, keys_lost: list[DeviceWithKey], complete: bool = True
    ) -> None:
        super().__init__(
            f"the open project file {path} is damaged, so its state before cannot be saved"
        )
        self.path = path
        self.keys_known_lost = keys_lost
        self.keys_lost = keys_lost if complete else None


@dataclass(frozen=True)
class UnpackedBackup:
    """The project of ``backup`` in the temporary file ``path``, found intact, with its
    ``password`` (see :meth:`BackupService.unpacked`)."""

    backup: Backup
    path: Path
    password: str | None


class StepsChanged(Exception):
    """The project changed while its steps were saved as a backup, so it did not go to another
    step: that one may be gone."""

    def __init__(self) -> None:
        super().__init__(
            "the project changed while its later steps were saved as a backup, so it was not "
            "brought to that step"
        )


class BackupJob:
    """A backup task on the backup thread: ``step`` says what it does now and ``done`` of
    ``total`` how far it is; ``future`` ends with the backup made (None when none was due) or
    the error. ``kind`` is the kind of the backup, ``project`` the file it is made of,
    ``folder`` the backup folder and ``generation`` that of the open project."""

    def __init__(
        self,
        kind: str,
        project: Path | None = None,
        folder: Path | None = None,
        generation: int = -1,
    ) -> None:
        self.kind = kind
        self.project = project
        self.folder = folder
        self.generation = generation
        self.step = ""
        self.done = 0
        self.total = 0
        self.future: Future[Backup | None] = Future()

    def progress(self, step: str) -> Callable[[int, int], None]:
        def report(done: int, total: int) -> None:
            self.step, self.done, self.total = step, done, total

        return report


@dataclass
class StepRestore:
    """The open project ``generation`` on its way to the step ``event_id`` of its history (see
    :meth:`BackupService.begin_step`). ``job`` saves its ``steps`` first, None when that is not
    needed; ``kept`` is the backup that has them, None when none are left behind."""

    event_id: int
    generation: int
    steps: str
    job: BackupJob | None = None
    kept: Backup | None = None

    @property
    def ready(self) -> bool:
        """Whether :meth:`BackupService.finish_step` need not wait."""
        return self.job is None or self.job.future.done()


def _reason(error: Exception) -> str:
    """What went wrong, of a database error without the statement."""
    from sqlalchemy.exc import DBAPIError

    cause = error.orig if isinstance(error, DBAPIError) else None
    return str(cause or error) or type(error).__name__


class BackupService:
    def __init__(
        self,
        project: ProjectService,
        io_lock: threading.RLock,
        log: Logger,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``io_lock`` is the lock that guards the project (see ``CatalogService.io_lock``)."""
        self._project = project
        self._io_lock = io_lock
        self._log = log
        self._now = now
        self._clock = clock
        self._settings = settings_store.load()
        self._queue: queue.Queue[
            tuple[BackupJob, Callable[[BackupJob], Backup | None]]
        ] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._current: BackupJob | None = None
        self._pending = 0
        self._idle = threading.Event()
        self._idle.set()
        # Jobs that ended and were not taken by the UI yet (see take_finished).
        self._finished: list[BackupJob] = []
        # The jobs asked for that have not ended.
        self._unfinished: list[BackupJob] = []
        # The project being closed, when a backup is to be made of it (see _on_closing).
        self._closing: ProjectMeta | None = None
        # The copy of that project when another file is in the place of its own.
        self._closing_copy: Path | None = None
        # Set while a restore replaces the project: its closing needs no backup.
        self._restoring = False
        self._last_interval_check: float | None = None
        # The backup that has the steps of the open project, and in which backup folder it is, once
        # they were saved or found there.
        self._steps_kept: tuple[Path, Backup] | None = None
        # The generation of a project whose interval backup is due and whose file is not in its
        # place any more: the next tick makes the backup, as the backup thread cannot copy that
        # project.
        self._copy_due: int | None = None
        # The backup folder and the generation of the project whose interval backup failed, until a
        # backup worked or another folder was chosen: that fault is told already.
        self._interval_fault: tuple[Path | None, int] | None = None
        # When the open project was opened (first seen by tick), by its generation.
        self._opened: tuple[int, datetime] = (-1, datetime.min.replace(tzinfo=UTC))
        # The listed backups of the open project: (its GUID, its file, the backups), and whether
        # the list is to be read again.
        self._listing: tuple[str, Path | None, list[Backup]] = ("", None, [])
        self._listing_stale = True
        # The open project's GUID, by the generation of the project it was read from.
        self._guid_of: tuple[int, str] = (-1, "")
        project.subscribe("closing", self._on_closing)
        project.subscribe("closed", self._on_closed)
        project.back_up_replaced = self.back_up_replaced

    # --- settings ---------------------------------------------------------

    @property
    def settings(self) -> BackupSettings:
        return self._settings

    def set_settings(self, settings: BackupSettings) -> BackupSettings:
        folder = self._settings.folder
        self._settings = settings_store.save(settings)
        if self._settings.folder != folder:
            self._interval_fault = None
        self._listing_stale = True
        return self._settings

    @property
    def root(self) -> Path:
        return self._settings.root

    # --- the open project ---------------------------------------------------

    def meta(self) -> ProjectMeta | None:
        """What a backup of the open project records; None with no project open (or while a
        background open holds it). Called where the project may be read (the UI thread)."""
        project = self._project
        source, working = project.path, project.working_path
        if not project.is_open or project.loading or source is None or working is None:
            return None
        with self._io_lock:
            file = None
            with contextlib.suppress(OSError):
                file = working.stat()
            state, undone = project.state_key(), project.undone_key()
            info = project.get_project_metadata()
            if not state or info is None:
                return None
            return ProjectMeta(
                project.ensure_guid(),
                info.name,
                source,
                working,
                state,
                undone,
                project.steps_key(),
                file,
                project.generation,
            )

    def _guid(self) -> str:
        """The open project's GUID, read once per opened project; empty with none open."""
        project = self._project
        if not project.is_open:
            return ""
        if self._guid_of[0] != project.generation and not project.loading:
            self._guid_of = (project.generation, project.ensure_guid())
        return self._guid_of[1] if self._guid_of[0] == project.generation else ""

    def project_guid(self) -> str:
        """The GUID the open project's backups are found by, also when its file is damaged; empty
        with none open (or while a background open holds it). Called where the project may be
        read."""
        return self._guid()

    def backups(self) -> list[Backup]:
        """The open project's backups as last read, the newest first; reads them again in the
        background when they may have changed."""
        guid, source = self._guid(), self._project.path
        if (guid, source) != self._listing[:2]:
            self._listing = (guid, source, [])
            self._listing_stale = True
        if self._listing_stale and guid and source is not None:
            self._listing_stale = False
            root = self.root
            self._submit(
                BackupJob("list"), lambda _job: self._read_listing(root, guid, source)
            )
        return self._listing[2]

    def folder(self) -> Path:
        """The folder of the open project's backups once it has some, else the backup
        folder."""
        guid = self._guid()
        return self.folder_of(
            self._listing[2] if self._listing[0] == guid else [], guid
        )

    def folder_of(self, backups: list[Backup], guid: str) -> Path:
        """The folder with ``backups``, those listed for the project ``guid``: its own one when some
        are in it, as those of a project that was replaced are in another one."""
        own = [b for b in backups if b.info.project_guid == guid]
        return next((b.path.parent for b in own or backups), self.root)

    def _read_listing(self, root: Path, guid: str, source: Path) -> None:
        found = backups_of_project(root, guid, source)
        if self._listing[:2] == (guid, source):
            self._listing = (guid, source, found)

    def list_now(self) -> list[Backup]:
        """The open project's backups, read now (for a caller that may wait)."""
        guid, source = self.project_guid(), self._project.path
        return backups_of_project(self.root, guid, source) if guid and source else []

    def refresh(self) -> None:
        self._listing_stale = True

    # --- jobs ---------------------------------------------------------------

    @property
    def current(self) -> BackupJob | None:
        """The backup being made now (not a list being read)."""
        job = self._current
        return job if job is not None and job.kind != "list" else None

    def take_finished(self) -> list[BackupJob]:
        """The backup jobs that ended since the last call."""
        with self._lock:
            finished, self._finished = self._finished, []
        return finished

    def unfinished(self) -> list[BackupJob]:
        """The backups asked for that are still being made or wait for it."""
        with self._lock:
            return [job for job in self._unfinished if job.kind != "list"]

    def _submit(
        self, job: BackupJob, work: Callable[[BackupJob], Backup | None]
    ) -> BackupJob:
        with self._lock:
            self._pending += 1
            self._unfinished.append(job)
            self._idle.clear()
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="backups", daemon=True
                )
                self._thread.start()
        self._queue.put((job, work))
        return job

    def _run(self) -> None:
        while True:
            job, work = self._queue.get()
            self._current = job
            tell = True
            try:
                # Exiting waits for each backup (wait_idle); the user is told about one asked for.
                with (
                    running_tasks.running(S.STEP["copy"], asks=job.kind == KIND_MANUAL)
                    if job.kind != "list"
                    else contextlib.nullcontext()
                ):
                    backup = work(job)
                job.future.set_result(backup)
            except Exception as e:
                tell = self._to_tell(job)
                if tell:
                    self._log_failed(job, e)
                job.future.set_exception(e)
            finally:
                self._current = None
                with self._lock:
                    self._unfinished.remove(job)
                    # What waits for that backup (an import, a new project, Save As, a restore)
                    # tells the outcome.
                    if tell and job.kind not in ("list", KIND_IMPORT, KIND_RESTORE):
                        self._finished.append(job)
                    self._pending -= 1
                    if self._pending == 0:
                        self._idle.set()

    def _to_tell(self, job: BackupJob) -> bool:
        """Whether the user is told that ``job`` failed: always, but for an interval backup, which
        is tried again every minute, only once (see ``_interval_fault``)."""
        if job.kind != KIND_INTERVAL:
            return True
        fault = (job.folder, job.generation)
        told, self._interval_fault = self._interval_fault, fault
        return fault != told

    def _log_failed(self, job: BackupJob, error: Exception) -> None:
        """Log why ``job`` failed. The user reads it in a toast or a dialog of its own (but for a
        list that could not be read)."""
        reason = str(error)
        if not isinstance(error, BackupError):
            reason = f"{type(error).__name__}: {error}"
        details: dict[str, object] = {}
        if job.kind != "list":
            details = {
                "kind": job.kind,
                "project": str(job.project),
                "folder": str(job.folder),
                "shown": True,
            }
        self._log.error("backup failed", error=reason, **details)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Wait until every backup asked for is written (at exit); False on a timeout."""
        return self._idle.wait(timeout)

    # --- making backups -------------------------------------------------------

    def create(self, comment: str = "", kind: str = KIND_MANUAL) -> BackupJob:
        """Make a backup of the open project as it is now, in the background (raises
        :class:`BackupError` with no project open, or when a project whose file is not in its
        place any more cannot be copied)."""
        meta = self.meta()
        if meta is None:
            raise BackupError("no project is open")
        return self._create(meta, kind, comment)

    def _create(self, meta: ProjectMeta, kind: str, comment: str = "") -> BackupJob:
        root = self.root
        copy = None if self._project.file_in_place else self._copy_open(meta)
        return self._submit(
            BackupJob(kind, meta.source, root, meta.generation),
            lambda job: self._make_live(meta, root, kind, comment, job, copy),
        )

    def _copy_open(self, meta: ProjectMeta) -> Path:
        """The open project ``meta`` as it is now, in a temporary file of its own folder. Its own
        connection writes it, which still reads the project when another program put a file in
        the place of the project's, or deleted it. Called where the project may be read, as the
        backup thread may not use that connection."""
        with self._io_lock:
            if meta.generation != self._project.generation:
                raise BackupError("the project was closed")
            folder: str | None = None
            try:
                folder = tempfile.mkdtemp(prefix="xknx-backup-")
                copy = Path(folder) / "project.xknx"
                self._project.copy_to(copy)
            except (OSError, sqlite3.Error) as e:
                if folder is not None:
                    shutil.rmtree(folder, ignore_errors=True)
                raise BackupError(str(e)) from e
        return copy

    def _failed(self, kind: str, error: Exception, project: Path | None) -> None:
        """Report a backup of ``project`` that failed before it got to the backup thread."""
        folder: Path | None = None
        # The default folder is in the data folder, which is made when it is missing.
        with contextlib.suppress(OSError):
            folder = self.root
        job = BackupJob(kind, project, folder, self._project.generation)
        if not self._to_tell(job):
            return
        self._log_failed(job, error)
        job.future.set_exception(error)
        with self._lock:
            self._finished.append(job)

    def _info(self, meta: ProjectMeta, kind: str, comment: str) -> BackupInfo:
        return BackupInfo(
            project_guid=meta.guid,
            project_name=meta.name,
            created=self._now(),
            kind=kind,
            comment=comment,
            user=user_name(),
            machine=machine_name(),
            source=str(meta.source),
            state=meta.state,
            app_version=__version__,
            undone=meta.undone,
            steps=meta.steps,
        )

    def _make_live(
        self,
        meta: ProjectMeta,
        root: Path,
        kind: str,
        comment: str,
        job: BackupJob,
        copy: Path | None,
    ) -> Backup:
        """A backup of the open project: of ``copy`` (see :meth:`_copy_open`, deleted
        afterwards), else of its file, taken as one consistent state while it stays open."""
        if copy is not None:
            try:
                return self._write(meta, root, copy, kind, comment, job)
            finally:
                shutil.rmtree(copy.parent, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix="xknx-backup-") as tmp:
            copy = Path(tmp) / "project.xknx"
            snapshot(meta.working, copy, job.progress("copy"))
            if meta.file is None or not still_at(meta.working, meta.file):
                raise BackupError(S.FILE_REPLACED.format(name=meta.source))
            return self._write(meta, root, copy, kind, comment, job)

    def _write(
        self,
        meta: ProjectMeta,
        root: Path,
        copy: Path,
        kind: str,
        comment: str,
        job: BackupJob,
    ) -> Backup:
        """Check the project file ``copy`` and write it as a backup; then delete the automatic
        backups that are due."""
        job.progress("check")(0, 0)
        problem = check_project_file(copy)
        if problem is not None:
            raise BackupError(problem)
        return self._store(
            root, copy, self._info(meta, kind, comment), meta.source, job
        )

    def _store(
        self, root: Path, copy: Path, info: BackupInfo, source: Path, job: BackupJob
    ) -> Backup:
        """Write the intact project file ``copy`` of ``source`` as a backup; then delete the
        automatic backups that are due."""
        folder = project_folder(root, info.project_guid, info.project_name)
        backup = write_backup(copy, folder, info, job.progress("write"))
        self._log.info(
            "backup created", kind=info.kind, path=str(backup.path), size=backup.size
        )
        exit_notes.settled(source, backup=True)
        self._interval_fault = None
        self._expire(root, info.project_guid, source)
        self._listing_stale = True
        return backup

    def _expire(self, root: Path, guid: str, source: Path) -> None:
        settings = self._settings
        if not settings.expire:
            return
        due = expired(
            backups_of_project(root, guid, source),
            days=settings.expire_days,
            keep_newest=settings.keep_newest,
            now=self._now(),
        )
        for backup in due:
            try:
                delete_backup(backup)
                self._log.info("old backup deleted", path=str(backup.path))
            except BackupError as e:
                self._log.warning(
                    "old backup not deleted", path=str(backup.path), error=str(e)
                )

    def _of_file(self, root: Path, meta: ProjectMeta) -> list[Backup]:
        """The backups in ``root`` made from the file of the project ``meta`` (on a network drive:
        that file, not its local copy), the newest first."""
        return of_file(list_backups(root, meta.guid), meta.source)

    def _newest(self, root: Path, meta: ProjectMeta) -> Backup | None:
        """The newest backup of the project's file, for the automatic ones. One with a date after
        now does not count: it was made while the clock was wrong, and would be the newest until
        that date."""
        now = self._now()
        found = self._of_file(root, meta)
        return next((b for b in found if b.info.created <= now), None)

    def _unchanged(self, root: Path, meta: ProjectMeta) -> bool:
        """Whether the newest backup of the project's file holds its state already."""
        newest = self._newest(root, meta)
        return newest is not None and newest.info.state == meta.state

    def _kept(self, root: Path, meta: ProjectMeta) -> bool:
        """Whether the newest backup of the project's file holds all that a restore replaces, the
        project's state and the steps undone in it, and is intact. Waits for the backup thread,
        which reads it through."""
        found = self._of_file(root, meta)
        if not found or found[0].info.state != meta.state:
            return False
        if meta.undone and found[0].info.undone != meta.undone:
            return False
        newest = found[0]

        def work(job: BackupJob) -> Backup | None:
            job.progress("check")(0, 0)
            if check_backup(newest.path) is None:
                return newest
            self._log.warning("backup not reused, it is damaged", path=str(newest.path))
            return None

        job = self._submit(BackupJob(KIND_RESTORE, meta.source, root), work)
        return job.future.result() is not None

    # --- before a project file is replaced ---------------------------------------------

    def back_up_replaced(self, file: Path, source: Path, network: bool) -> Path | None:
        """Save the project in ``file``, the content of the project file ``source`` that an import,
        a new project or Save As is about to replace, as a backup, also when automatic backups are
        off, and return where it is. Always a new one: the state alone does not tell whether an
        earlier backup has the undone steps too. ``network``: ``file`` is on a network drive. The
        project need not be open, and a password is not needed.

        None when there is no intact project in ``file``. Raises ``ProjectStorageError`` with the
        reason for the user when the backup cannot be made. Waits for the backup, so it is not
        called where the window is drawn, but for a project tool of MCP."""
        folder: Path | str = self._settings.folder
        try:
            root = folder = self.root
            job = self._submit(
                BackupJob(KIND_IMPORT, source, root),
                lambda job: self._make_replaced(file, source, network, root, job),
            )
            backup = job.future.result()
        except Exception as e:
            raise ProjectStorageError(
                S.NOT_REPLACED.format(name=source, folder=folder, error=_reason(e))
            ) from e
        return backup.path if backup is not None else None

    def _make_replaced(
        self, file: Path, source: Path, network: bool, root: Path, job: BackupJob
    ) -> Backup | None:
        with tempfile.TemporaryDirectory(prefix="xknx-backup-") as tmp:
            copy = Path(tmp) / "project.xknx"
            job.progress("copy")(0, 0)
            try:
                copy_to_read(file, copy, network=network, check=lambda: None)
            except (BackupError, sqlite3.Error) as e:
                cause = e.__cause__ if isinstance(e, BackupError) else e
                if isinstance(cause, sqlite3.Error) and tells_damage(cause):
                    return None
                raise
            job.progress("check")(0, 0)
            # Read with write access, which restores a copy taken after a crash from its journal.
            if is_damaged(copy):
                return None
            guid, name = project_identity(copy)
            info = BackupInfo(
                project_guid=guid,
                project_name=name or source.stem,
                created=self._now(),
                kind=KIND_IMPORT,
                user=user_name(),
                machine=machine_name(),
                source=str(source),
                app_version=__version__,
            )
            return self._store(root, copy, info, source, job)

    def _on_closing(self) -> None:
        self._closing = self._closing_copy = None
        # What replaces the project's file (see _place_project) keeps it as a backup itself.
        if (
            self._restoring
            or self._project.being_replaced
            or not self._settings.on_close
        ):
            return
        try:
            meta = self.meta()
            if meta is not None and not self._project.file_in_place:
                # Nothing reads the project any more once it is closed.
                self._closing_copy = self._copy_open(meta)
            self._closing = meta
        except Exception as e:
            self._failed(KIND_CLOSE, e, self._project.path)

    def _on_closed(self, working: Path) -> None:
        """Write the backup of the closed project in the background, unless the newest backup of its
        file holds the same state: from the copy made on closing, else from a copy of its file (now
        no longer written to)."""
        meta, self._closing = self._closing, None
        copy, self._closing_copy = self._closing_copy, None
        if meta is None:
            return
        folder = copy.parent if copy is not None else None
        try:
            root = self.root
            if folder is None:
                folder = Path(tempfile.mkdtemp(prefix="xknx-backup-"))
                shutil.copyfile(working, folder / "project.xknx")
        except OSError as e:
            # The project closes all the same.
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
            self._failed(KIND_CLOSE, BackupError(str(e)), meta.source)
            return
        copied = folder / "project.xknx"

        def work(job: BackupJob) -> Backup | None:
            try:
                if self._unchanged(root, meta):
                    exit_notes.settled(meta.source, backup=True)
                    return None
                return self._write(meta, root, copied, KIND_CLOSE, "", job)
            finally:
                shutil.rmtree(copied.parent, ignore_errors=True)

        self._submit(BackupJob(KIND_CLOSE, meta.source, root), work)

    def tick(self) -> None:
        """Called every frame: start an interval backup once one is due and the project changed
        since the newest backup of its file."""
        settings = self._settings
        if not settings.interval or not self._project.is_open:
            return
        now = self._clock()
        last = self._last_interval_check
        waiting = last is not None and now - last < _INTERVAL_CHECK
        if waiting and self._copy_due != self._project.generation:
            return
        self._last_interval_check = now
        if self._pending:
            return
        meta = self.meta()
        if meta is None:
            return
        copy_due, self._copy_due = self._copy_due, None
        if copy_due == meta.generation:
            try:
                self._create(meta, KIND_INTERVAL)
            except BackupError as e:
                self._failed(KIND_INTERVAL, e, meta.source)
            return
        in_place = self._project.file_in_place
        root, minutes = self.root, settings.interval_minutes
        opened = self._opened_at()

        def work(job: BackupJob) -> Backup | None:
            newest = self._newest(root, meta)
            if newest is not None and newest.info.state == meta.state:
                return None
            # The interval counts from the newest backup of this file, but not from before the
            # project was opened.
            since = max(newest.info.created, opened) if newest else opened
            if self._now() - since < timedelta(minutes=minutes):
                return None
            # Before the project is copied, which would be for nothing every minute.
            check_writable(project_folder(root, meta.guid, meta.name))
            if not in_place:
                self._copy_due = meta.generation
                return None
            return self._make_live(meta, root, KIND_INTERVAL, "", job, None)

        self._submit(BackupJob(KIND_INTERVAL, meta.source, root, meta.generation), work)

    def _opened_at(self) -> datetime:
        """When the open project was opened (first seen by :meth:`tick`); now when that is later
        than now, as the clock was set back since."""
        generation, now = self._project.generation, self._now()
        if self._opened[0] != generation or self._opened[1] > now:
            self._opened = (generation, now)
        return self._opened[1]

    # --- going back in the history --------------------------------------------------

    def begin_step(self, event_id: int) -> StepRestore:
        """Bring the open project to the step ``event_id`` of its history (0: before the first), as
        the user chose there. The next change deletes the steps left undone after it, so the project
        is saved as a backup first, with all its steps, unless an intact backup of its file has them
        already (one of another file can be deleted with that file's old ones): also when automatic
        backups are off. A backup is only reused once it reads back intact, and a damaged one is
        passed over for an intact one, or for a new backup. Nothing has to be stopped later then,
        neither an edit nor the record of a download.

        Saves in the background: call :meth:`finish_step` once it is ``ready``. Called where the
        project may be read (raises :class:`BackupError` when it cannot be)."""
        with self._io_lock:
            project = self._project
            if not project.is_open or project.loading:
                raise BackupError("no project is open")
            # A project whose file is gone or was replaced cannot be changed: going there says so.
            if not project.file_in_place or not project.leaves_later_steps(event_id):
                return StepRestore(event_id, project.generation, project.steps_key())
            meta = self.meta()
            if meta is None:
                raise BackupError("no project is open")
            root = self.root
            step = StepRestore(event_id, meta.generation, meta.steps)
            known = self._known_with_steps(root, meta)

        def work(job: BackupJob) -> Backup | None:
            # Reusing a backup means reading it through, which takes a while: that is checked on
            # the backup thread, never in the window. The backup kept last comes first, then the
            # others with the same steps, the newest first. A damaged one is skipped, not deleted.
            # Where none is intact, a new backup is made; when that fails too, nothing is kept and
            # finish_step does not jump.
            # Only what the folder holds now: a backup kept before may have been replaced at its
            # path since, by one with other steps.
            found = [b for b in self._of_file(root, meta) if b.info.steps == meta.steps]
            found.sort(key=lambda b: known is None or b.path != known.path)
            for backup in found:
                if check_backup(backup.path) is None:
                    step.kept = backup
                    return None
                self._log.warning(
                    "backup not reused, it is damaged", path=str(backup.path)
                )
            step.kept = self._make_live(meta, root, KIND_HISTORY, "", job, None)
            return step.kept

        step.job = self._submit(BackupJob(KIND_HISTORY, meta.source, root), work)
        return step

    def _known_with_steps(self, root: Path, meta: ProjectMeta) -> Backup | None:
        """The backup of the project's file last kept for its steps, if it is still a file. Not
        yet checked to be intact: :meth:`begin_step` does that in the background."""
        if self._steps_kept is None:
            return None
        folder, backup = self._steps_kept
        same = (folder, backup.info.project_guid, backup.info.steps) == (
            root,
            meta.guid,
            meta.steps,
        )
        if not same or not of_file([backup], meta.source):
            return None
        return backup if backup.path.is_file() else None

    def finish_step(self, step: StepRestore, *, without_backup: bool = False) -> bool:
        """Go to the step of ``step``. Raises why its backup could not be made, with the project as
        it was, unless ``without_backup`` (after the user confirmed it), and
        :class:`StepsChanged` when the project changed since :meth:`begin_step`. Called where the
        project may be changed. Returns whether the project went there (an edit can be refused while
        a device is programmed)."""
        if step.job is not None:
            # Always waited for, so the worker cannot set ``kept`` after the jump has read it.
            try:
                step.job.future.result()
            except BackupError:
                if not without_backup:
                    raise
        with self._io_lock:
            project = self._project
            if (project.generation, project.steps_key()) != (
                step.generation,
                step.steps,
            ):
                raise StepsChanged
            if step.kept is not None:
                if step.kept.path.is_file():
                    self._steps_kept = (self.root, step.kept)
                elif without_backup:
                    step.kept = None
                else:
                    raise BackupError(
                        "the backup that holds the later steps no longer exists"
                    )
            before = project.cursor
            project.jump_to(step.event_id)
            return project.cursor != before

    # --- using backups ----------------------------------------------------------

    def restore(
        self,
        backup: Backup,
        password: str | None = None,
        progress: Callable[[int, int], None] | None = None,
        *,
        without_keys: Collection[DeviceWithKey] = (),
    ) -> tuple[int, ...]:
        """Replace the open project by the state of ``backup``, after saving its current state,
        with its undone steps, as a backup (so the restore can be taken back). ``password`` opens a
        backup protected with another password than the project's now (raises ``ProjectPasswordRequired`` /
        ``InvalidProjectPassword`` before anything changes). Runs in the caller's thread, which
        holds the project meanwhile.

        What the devices hold stays known: a part loaded or unloaded since the backup was made
        shows as not loaded unless its content is the same. Returns the node ids of the devices
        that need a download for that. When the state cannot be put in place, the project as it
        was is open again (raises :class:`BackupError`).

        Their KNX Secure keys and serial numbers are kept too. The keys of devices the backup does
        not have cannot be: that raises :class:`KeysLost`, with the project as it was, unless all
        these devices are in ``without_keys`` (those of an earlier :class:`KeysLost`). So do the
        scanned device certificates of a project imported since. The state with them is always
        written as a new backup then, and pinned: nothing else has them.

        When the file of the open project is damaged, its state cannot be saved: that raises
        :class:`ProjectDamaged` once ``backup`` is found intact. See
        :meth:`restore_over_damaged`."""
        with (
            self._io_lock,
            tempfile.TemporaryDirectory(prefix="xknx-restore-") as tmp,
        ):
            damaged = self._project.file_damaged()
            # What it reads can be damaged.
            meta = None if damaged else self.meta()
            if meta is None and not damaged:
                raise BackupError("no project is open")
            restored = Path(tmp) / "restored.xknx"
            password = self._extract(backup, restored, password, progress)
            if meta is None:
                raise self._project_damaged(backup, restored, password)
            with self._telling_failures(backup):
                lost = self._project.keys_lost_by(restored, password)
            if not set(lost) <= set(without_keys):
                raise KeysLost(lost)
            if lost or not self._kept(self.root, meta):
                root = self.root
                job = BackupJob(KIND_RESTORE, meta.source, root)
                try:
                    copy = (
                        None if self._project.file_in_place else self._copy_open(meta)
                    )
                    before = self._make_live(meta, root, KIND_RESTORE, "", job, copy)
                    if lost:
                        set_pinned(before, True)
                        self._listing_stale = True
                except Exception as e:
                    self._log_failed(job, e)
                    raise
            self._restoring = True
            try:
                with self._telling_failures(backup):
                    devices = self._project.replace_with(restored, password, lost)
            finally:
                self._restoring = False
        self._listing_stale = True
        self._log.info(
            "project restored",
            backup=str(backup.path),
            devices_to_download=len(devices),
        )
        return devices

    def _extract(
        self,
        backup: Backup,
        restored: Path,
        password: str | None,
        progress: Callable[[int, int], None] | None,
    ) -> str | None:
        """Write the project of ``backup`` to ``restored`` and check it. Returns its password: that
        of the open project unless there is another ``password``."""
        from xknxeditor.proj.core.project_secrets import check_project_password

        extract_project(backup.path, restored, progress)
        problem = check_project_file(restored)
        if problem is not None:
            raise BackupError(problem)
        password = password or self._project.project_password
        check_project_password(restored, password)
        return password

    def _project_damaged(
        self, backup: Backup, restored: Path, password: str | None
    ) -> ProjectDamaged:
        path = self._project.path
        assert path is not None
        with self._telling_failures(backup):
            lost, complete = self._project.readable_keys_lost_by(restored, password)
        return ProjectDamaged(path, lost, complete)

    def restore_over_damaged(
        self,
        backup: Backup,
        password: str | None = None,
        progress: Callable[[int, int], None] | None = None,
        *,
        without_keys: Collection[DeviceWithKey] | None = (),
    ) -> RestoredOverDamaged:
        """:meth:`restore` for an open project whose file is damaged. Its state is not saved as a
        backup; the damaged file is kept under another name instead (for a project on a network
        drive its local copy). When the state of ``backup`` cannot be put in place, the damaged file
        is back in its own.

        ``without_keys`` is the ``keys_lost`` of an earlier :class:`ProjectDamaged`, which is raised
        again when other keys would be lost. What the devices hold is carried over as far as the
        damaged file can be read, so the devices returned may not be all that need a
        download."""
        with (
            self._io_lock,
            tempfile.TemporaryDirectory(prefix="xknx-restore-") as tmp,
        ):
            if not self._project.file_damaged():
                raise BackupError("the open project is not damaged")
            restored = Path(tmp) / "restored.xknx"
            password = self._extract(backup, restored, password, progress)
            question = self._project_damaged(backup, restored, password)
            lost = question.keys_lost
            if lost is None:
                confirmed = without_keys is None
            else:
                confirmed = set(lost) <= set(without_keys or ())
            if not confirmed:
                raise question
            self._restoring = True
            try:
                with self._telling_failures(backup):
                    devices, kept = self._project.replace_damaged_with(
                        restored, password, lost
                    )
            except KeysLost as e:
                raise ProjectDamaged(question.path, e.devices) from e
            finally:
                self._restoring = False
        self._listing_stale = True
        self._log.warning(
            "project restored over a damaged one",
            backup=str(backup.path),
            devices_to_download=len(devices),
            kept=str(kept),
            shown=True,
        )
        return RestoredOverDamaged(devices, kept)

    @contextlib.contextmanager
    def _telling_failures(self, backup: Backup) -> Generator[None]:
        """What goes wrong inside, but the questions a restore can have, is a
        :class:`BackupError` and logged."""
        from xknxeditor.proj.core.project_secrets import (
            InvalidProjectPassword,
            ProjectPasswordRequired,
        )

        try:
            yield
        except (KeysLost, ProjectPasswordRequired, InvalidProjectPassword):
            raise
        except Exception as e:
            reason = _reason(e)
            self._log.error(
                NOT_RESTORED,
                backup=str(backup.path),
                error=f"{type(e).__name__}: {reason}",
                shown=True,
            )
            raise BackupError(reason, logged=True) from e

    @contextlib.contextmanager
    def unpacked(
        self, backup: Backup, password: str | None = None
    ) -> Generator[UnpackedBackup]:
        """The project of ``backup`` in a temporary file, which is deleted at the end, for
        :meth:`devices_in` and :meth:`restore_device`. ``password`` opens a backup protected with
        another password than the project's now (raises ``ProjectPasswordRequired`` /
        ``InvalidProjectPassword``). Raises :class:`BackupError` for a damaged backup, and for one
        a newer version of the editor has written: what this one does not know would be missing in
        the device without a word. Takes a while for a large project and does not read the open
        one, so it can be called on any thread."""
        with tempfile.TemporaryDirectory(prefix="xknx-restore-") as tmp:
            path = Path(tmp) / "restored.xknx"
            password = self._extract(backup, path, password, None)
            if is_newer(path):
                raise BackupError(
                    "a newer version of the editor has written this backup, so its devices "
                    "cannot be read or restored one by one with this version"
                )
            yield UnpackedBackup(backup, path, password)

    def devices_in(self, unpacked: UnpackedBackup) -> list[StoredDeviceInfo]:
        """The devices in a backup, in the order of their addresses, each with the same one in the
        open project. Changes nothing. Called where the project may be read."""
        with self._telling_device_failures(
            unpacked.backup, "devices of a backup not read"
        ):
            return self._project.devices_in_backup(unpacked.path, unpacked.password)

    def restore_device(
        self, unpacked: UnpackedBackup, device_id: int
    ) -> RestoredDevice:
        """Bring one device of a backup, with the id ``device_id`` there (see
        :meth:`devices_in`), back into the open project as one undo step (see
        ``ProjectService.restore_device``). The rest of the project stays as it is, so no backup of
        it is made first. Raises :class:`BackupError` with the reason when it cannot be restored;
        nothing is changed then. Called where the project may be changed."""
        with self._telling_device_failures(unpacked.backup, "device not restored"):
            return self._project.restore_device(
                unpacked.path, device_id, unpacked.password
            )

    @contextlib.contextmanager
    def _telling_device_failures(self, backup: Backup, event: str) -> Generator[None]:
        """What goes wrong inside is a :class:`BackupError`, and logged unless it is a refusal."""
        try:
            yield
        except DeviceNotRestored as e:
            raise BackupError(str(e)) from e
        except KeyError as e:
            raise BackupError("the backup has no device with this id") from e
        except ProjectStorageError:
            raise
        except Exception as e:
            reason = _reason(e)
            self._log.error(
                event, backup=str(backup.path), error=f"{type(e).__name__}: {reason}"
            )
            raise BackupError(reason, logged=True) from e

    def restore_file(self, backup: Backup, path: Path) -> Path | None:
        """Write the project of ``backup`` to ``path`` (a project file that is damaged or gone);
        a file there is renamed first, and its new path returned; it gets its name back when
        the backup cannot be written (raises :class:`BackupError`). So is the journal a crash left
        beside it, also without the file: SQLite would apply it to the restored one."""
        had_file, had_journal = path.exists(), journal_of(path).exists()
        aside = move_aside(path, self._now()) if had_file or had_journal else None
        try:
            extract_project(backup.path, path)
        except BackupError:
            if aside is not None:
                put_back(aside, path)
            raise
        kept = aside if had_file else None
        self._log.info(
            "project file restored",
            path=str(path),
            backup=str(backup.path),
            kept=str(kept) if kept else None,
            kept_journal=str(journal_of(aside)) if aside and had_journal else None,
        )
        return kept

    def backups_of_file(self, path: Path) -> list[Backup]:
        """The backups made from the project file ``path``, the newest first."""
        return backups_of_file(self.root, path)

    def of_open_file(self, backup: Backup) -> bool | None:
        """Whether ``backup`` was made from the file of the open project (on a network drive: that
        file, not its local copy); None when the backup does not say from which one. Another file
        is no mistake: the project can have been renamed, moved or backed up on another
        computer. The computer is not compared: a container gets a new name with each update."""
        path = self._project.path
        if not backup.info.source or path is None:
            return None
        return same_path(backup.info.source, str(path))

    def export(self, backup: Backup, dest: Path) -> None:
        """Write the project of ``backup`` as a project file ``dest``."""
        for own in (self._project.path, self._project.working_path):
            if own is not None and dest.resolve() == own.resolve():
                raise BackupError("the backup cannot replace the open project's file")
        extract_project(backup.path, dest)
        self._log.info("backup exported", backup=str(backup.path), path=str(dest))

    def check(self, backup: Backup) -> str | None:
        """Why ``backup`` cannot be restored, or None when it is intact."""
        return check_backup(backup.path)

    def set_pinned(self, backup: Backup, pinned: bool) -> Backup:
        """Pin ``backup`` (or unpin it); one made by hand is never deleted automatically and
        is not pinned (raises :class:`BackupError`)."""
        if pinned and not backup.automatic:
            raise BackupError(
                "a backup made by hand is never deleted automatically and needs no pin"
            )
        changed = set_pinned(backup, pinned)
        self._listing_stale = True
        return changed

    def delete(self, backup: Backup) -> None:
        delete_backup(backup)
        self._log.info("backup deleted", path=str(backup.path))
        self._listing_stale = True

    def find(self, path: str) -> Backup:
        """The open project's backup at ``path`` (raises :class:`BackupError` for another
        file)."""
        for backup in self.list_now():
            with contextlib.suppress(OSError):
                if backup.path.resolve() == Path(path).resolve():
                    return backup
        raise BackupError(f"no backup of the open project at {path}")
