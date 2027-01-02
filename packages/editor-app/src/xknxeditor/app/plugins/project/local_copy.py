"""The local copy the editor works on when a project's file is on a network drive.

The copy stays after closing, and another computer may change the file meanwhile. So beside each
copy, a small file notes the content (its SHA-256) the file on the drive had when both were last
the same: comparing the file and the copy with it tells which of them changed. Times are not
compared, as the clocks of two computers and a drive differ. A copy in which only what the editor
derived from the project differs (see ``_DERIVED``) counts as unchanged.

Nothing is overwritten that is not known here: a version that has to give way is kept as a file of
its own. So is a damaged copy, for which the file on the drive is opened when that is intact.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from xknxeditor.app.plugins.backups.store import (
    check_project_file,
    project_damage,
    snapshot,
)
from xknxeditor.proj.models import DeviceExportInputSnapshot, DeviceSnapshot

# The tables with what the editor derived from the project. It is written when a project is only
# opened, and differs between computers with other products in their catalogs.
_DERIVED = frozenset(
    {DeviceSnapshot.__tablename__, DeviceExportInputSnapshot.__tablename__}
)

_CHUNK = 1 << 20

# The version to go on with when both changed.
Choice = Literal["local", "network"]
# What to do with a project that a newer version of the editor has written.
Newer = Literal["copy", "anyway"]
# Why a project could not be opened, as far as its files tell.
OpenProblem = Literal["missing", "inaccessible", "damaged", "damaged copy", "other"]
# What became of a copy when its project was closed.
WriteBack = Literal["written", "unchanged", "conflict", "failed"]


class LocalCopyConflict(ValueError):
    """The file on the network drive and the local copy of it differ, and either may have changes
    the other one lacks. ``local_changed`` and ``network_changed`` are when they were last
    written, each by its own clock."""

    def __init__(self, home: Path, copy: Path) -> None:
        self.home = home
        self.local_changed = _modified(copy)
        self.network_changed = _modified(home)
        super().__init__(
            f"{home} and this computer's local copy of it differ, and either may have changes "
            f"the other one lacks (network file last changed {self.network_changed}, local copy "
            f"{self.local_changed})"
        )


class DamagedCopy(OSError):
    """The local copy ``file`` is damaged, so it was not written to the drive."""

    def __init__(self, file: Path) -> None:
        super().__init__("the local copy is damaged")
        self.file = file


class _HomeChanged(Exception):
    """The file on the drive is not the one the copy came from."""


@dataclass(frozen=True)
class Incoming:
    """The file on the network drive, read to the local disk as ``file`` when opening."""

    file: Path
    digest: str
    # Whether it replaces the local copy, else it is only kept.
    replaces: bool
    # Whether the user chose it, so the local copy is kept in any case.
    chosen: bool
    # Whether it replaces the local copy because that is damaged, which is kept too.
    damaged: bool = False


def digest(path: Path) -> str | None:
    """The SHA-256 of the file at ``path``, None without one."""
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def project_digest(path: Path) -> str | None:
    """The SHA-256 of what the project file at ``path`` (on the local disk) holds, without
    ``_DERIVED``; None when it cannot be read."""
    result = hashlib.sha256()
    try:
        with closing(
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        ) as db:
            tables = db.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
            for name, sql in tables:
                if name in _DERIVED:
                    continue
                result.update(repr((name, sql)).encode())
                for row in db.execute(f'SELECT * FROM "{name}" ORDER BY rowid'):
                    for value in row:
                        if isinstance(value, bytes):
                            result.update(b"%d:" % len(value))
                            result.update(value)
                        else:
                            result.update(repr(value).encode())
                    result.update(b"\n")
    # SQLite's own message can hold a damaged byte of the file.
    except (sqlite3.Error, UnicodeDecodeError):
        return None
    return result.hexdigest()


def copy_whole(source: Path, dest: Path) -> None:
    """Copy the project file ``source``, which is on a network drive, to ``dest`` on the local disk
    in its last complete state: a crash can leave it half written, and then only the journal beside
    it restores it. ``source`` and its journal stay as they are. Raises ``OSError`` when the file
    or its journal cannot be read, or the state cannot be restored for now."""
    shutil.copyfile(source, dest)
    journal = Path(f"{dest}-journal")
    try:
        try:
            # SQLite keeps it beside the file itself, and ``source`` may be a link to it.
            shutil.copyfile(f"{source.resolve()}-journal", journal)
        except FileNotFoundError:
            return
        try:
            _restore(dest)
        except (sqlite3.Error, UnicodeDecodeError) as e:
            if not tells_damage(e):
                raise OSError(f"{source} cannot be restored from its journal") from e
    finally:
        journal.unlink(missing_ok=True)


def _restore(path: Path) -> None:
    """Bring the project file at ``path`` back to its last complete state from the journal a crash
    left beside it, if there is one: reading it with write access does that."""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)) as db:
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()


def copy_atomic(
    src: Path, dst: Path, *, before_replace: Callable[[], None] | None = None
) -> None:
    """Copy ``src`` onto ``dst`` without ever truncating ``dst`` in place: write a sibling temp
    then ``os.replace`` (atomic same-dir rename), so an interrupted copy can't leave a torn
    file. Drops a stale ``dst-journal`` so the copied db is never paired with a foreign journal.
    ``before_replace`` runs once the temp is complete; when it raises, ``dst`` stays as it is."""
    # Not named after the process: editors on two computers may have the same number.
    tmp = dst.with_name(f"{dst.name}.writeback-{secrets.token_hex(8)}.tmp")
    try:
        shutil.copyfile(src, tmp)
        if before_replace is not None:
            before_replace()
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    Path(f"{dst}-journal").unlink(missing_ok=True)


def copy_to_read(
    source: Path, dest: Path, *, network: bool, check: Callable[[], None]
) -> None:
    """Copy the project file ``source`` to ``dest`` to read it there: opening a project can update
    its file. ``source`` stays as it is, also when it is write-protected, and the copy is one
    consistent state when another editor has the project open. ``network``: it is on a network
    drive, where SQLite may hang. ``check`` is called again and again and may raise to stop."""
    if not source.is_file() or source.stat().st_size == 0:
        raise FileNotFoundError(f"{source} is missing or empty, not a project")
    if not network and _sqlite_reads(source):
        snapshot(source, dest, lambda _done, _total: check())
        return
    # With the journal a crash left beside the file itself (``source`` may be a link to it):
    # opening the copy restores the project from it.
    source = source.resolve()
    for suffix in ("", "-journal"):
        try:
            with (
                Path(f"{source}{suffix}").open("rb") as file,
                Path(f"{dest}{suffix}").open("wb") as copy,
            ):
                while chunk := file.read(_CHUNK):
                    check()
                    copy.write(chunk)
        except FileNotFoundError:
            if not suffix:
                raise


def _sqlite_reads(path: Path) -> bool:
    """Whether SQLite can read the file without write access, which it cannot after a crash while
    it was writing. Raises ``sqlite3.Error`` when the file is damaged, or locked by another
    program for several seconds."""
    try:
        with closing(
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        ) as db:
            db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError as e:
        if e.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
            raise
        return False
    return True


def is_damaged(path: Path) -> bool:
    """Whether SQLite finds the project file at ``path`` damaged. Not when it cannot be read for
    now, such as while another program has locked it, nor when it is only half written after a
    crash: reading it with write access restores it from the journal beside it."""
    try:
        with closing(
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)
        ) as db:
            # One transaction, so nothing can lock the file between two reads.
            db.execute("BEGIN")
            return project_damage(db) is not None
    except (sqlite3.Error, UnicodeDecodeError) as e:
        return tells_damage(e)


def tells_damage(error: sqlite3.Error | UnicodeDecodeError) -> bool:
    """Whether ``error``, raised by reading a project file, says that its content is damaged, rather
    than that it cannot be read for now."""
    if not isinstance(error, sqlite3.OperationalError):
        return True
    # The general code stands for a content that makes no sense, the others for the access.
    code = getattr(error, "sqlite_errorcode", sqlite3.SQLITE_ERROR)
    return code & 0xFF == sqlite3.SQLITE_ERROR


def _modified(path: Path) -> datetime.datetime | None:
    try:
        seconds = int(path.stat().st_mtime)
    except OSError:
        return None
    return datetime.datetime.fromtimestamp(seconds).astimezone()


def _now() -> str:
    return f"{datetime.datetime.now():%Y-%m-%d %H-%M-%S}"


@dataclass(frozen=True)
class _Common:
    """What was noted when the file on the drive and the copy were last the same."""

    # The SHA-256 of the file.
    digest: str | None
    # Its ``project_digest``.
    project: str | None
    # Whether it was on a network drive.
    network: bool


class LocalCopy:
    """The local copy ``file`` of the project file ``home``. ``is_network`` tells whether a path
    is on a network drive."""

    def __init__(
        self, home: Path, file: Path, is_network: Callable[[Path], bool]
    ) -> None:
        self.home = home
        self.file = file
        self._is_network = is_network
        self._record = file.with_suffix(".json")
        # Set by fetch(): the file on the drive was missing or could not be read.
        self.home_missing = False

    # --- the common state ---------------------------------------------------------

    def _read_record(self) -> _Common:
        """The last common state; without a digest for a copy of an earlier version of the
        editor."""
        try:
            data = json.loads(self._record.read_text(encoding="utf-8"))
            return _Common(str(data["digest"]), data["project"], bool(data["network"]))
        except (OSError, ValueError, KeyError, TypeError):
            return _Common(None, None, False)

    def _write_record(self, common: str | None, local: Path | None = None) -> None:
        """Note ``common``, the digest of the file on the drive, as the common state. ``local`` is
        a file on the local disk with that content, None when there is none."""
        if common is None:
            self._record.unlink(missing_ok=True)
            return
        self._record.write_text(
            json.dumps(
                {
                    "digest": common,
                    "project": project_digest(local) if local is not None else None,
                    "network": self._is_network(self.home),
                }
            ),
            encoding="utf-8",
        )

    def _changed(self, common: _Common) -> bool:
        """Whether the copy has changes since ``common`` (also when that is not known)."""
        if common.digest is not None and digest(self.file) == common.digest:
            return False
        return common.project is None or project_digest(self.file) != common.project

    @property
    def unwritten(self) -> bool:
        """Whether the copy has, or may have, changes that are not in the file on the drive."""
        return self._changed(self._read_record())

    def _drive_away(self, common: _Common) -> bool:
        """Whether the drive is not there, rather than only the file on it."""
        if os.path.exists(self.home):
            return False
        # The folder of a drive that is not mounted may still be there, on the local disk.
        return not os.path.isdir(self.home.parent) or (
            common.network and not self._is_network(self.home)
        )

    def _whole_digest(self) -> str | None:
        """The digest of the file on the drive, None without one: of its last complete state when a
        crash left a journal beside it, as :meth:`fetch` notes it. Raises ``OSError`` when it
        cannot be read."""
        if not os.path.exists(f"{self.home.resolve()}-journal"):
            return digest(self.home)
        file = self._incoming_file()
        try:
            copy_whole(self.home, file)
            return digest(file)
        except FileNotFoundError:
            return None
        finally:
            file.unlink(missing_ok=True)

    def _home_digest(self) -> str | None:
        """As :meth:`_whole_digest`, None also when the file cannot be read."""
        try:
            return self._whole_digest()
        except OSError:
            return None

    def _incoming_file(self) -> Path:
        """A new name beside the copy for what is read from the drive."""
        return self.file.with_name(
            f"{self.file.name}.incoming-{secrets.token_hex(8)}.tmp"
        )

    # --- opening ------------------------------------------------------------------

    def fetch(self, choice: Choice | None) -> Incoming | None:
        """Read the file on the drive and compare it with the copy. None: the copy is opened as it
        is. Otherwise :meth:`settle` puts the result in place, which has to be called before
        ``Incoming.file`` is removed. Raises :class:`LocalCopyConflict` when both changed and
        there is no ``choice``, and ``FileNotFoundError`` when the file on the drive is chosen but
        cannot be read."""
        file = self._incoming_file()
        incoming: Incoming | None = None
        try:
            try:
                copy_whole(self.home, file)
            except OSError as e:
                if choice == "network":
                    raise FileNotFoundError(f"{self.home} cannot be read: {e}") from e
                if not self.file.is_file() and not isinstance(e, FileNotFoundError):
                    raise
                self.home_missing = True
                return None
            theirs = digest(file)
            assert theirs is not None
            ours = digest(self.file)
            common = self._read_record()
            if ours is None:
                incoming = Incoming(file, theirs, replaces=True, chosen=False)
            elif ours == theirs:
                self._write_record(theirs, file)
            elif (
                theirs == common.digest
                # Damage is a change too, but nothing to go on with.
                and is_damaged(self.file)
                and check_project_file(file) is None
            ):
                incoming = Incoming(
                    file, theirs, replaces=True, chosen=False, damaged=True
                )
            elif theirs == common.digest and choice != "network":
                pass  # only the copy changed
            elif (
                not self._changed(common)
                # Else it was noted while the drive was not mounted, for a file in its folder.
                and common.network == self._is_network(self.home)
                and check_project_file(file) is None
            ):
                incoming = Incoming(file, theirs, replaces=True, chosen=False)
            elif choice is None:
                raise LocalCopyConflict(self.home, self.file)
            else:
                incoming = Incoming(
                    file, theirs, replaces=choice == "network", chosen=True
                )
            return incoming
        finally:
            if incoming is None:
                file.unlink(missing_ok=True)

    def settle(self, incoming: Incoming) -> Path | None:
        """Put the file read by :meth:`fetch` in place of the copy, or keep it as a file of its
        own. Returns where the version not opened is kept, if there is one."""
        if not incoming.replaces:
            kept = self._keep(incoming.file, "network file")
            self._write_record(incoming.digest, incoming.file)
        else:
            kept = None
            if incoming.damaged:
                kept = self.keep_damaged()
            elif self.file.is_file() and (incoming.chosen or self.unwritten):
                kept = self._keep(self.file, "local copy")
            os.replace(incoming.file, self.file)
            Path(f"{self.file}-journal").unlink(missing_ok=True)
            self._write_record(incoming.digest, self.file)
        return kept

    def _keep(self, source: Path, label: str) -> Path:
        """Copy ``source`` to a new file beside the project, or in the folder of the local copies
        when that is not possible."""
        # After a crash while SQLite was writing, only the journal beside the file restores it.
        with contextlib.suppress(sqlite3.Error, UnicodeDecodeError):
            _restore(source)
        name = f"{self.home.stem} ({label} {_now()})"
        folders = [self.file.parent]
        if not self._drive_away(self._read_record()):
            folders.insert(0, self.home.parent)
        failed: OSError | None = None
        for folder in folders:
            target, number = folder / f"{name}{self.home.suffix}", 2
            while os.path.exists(target):
                target = folder / f"{name} ({number}){self.home.suffix}"
                number += 1
            try:
                copy_atomic(source, target)
                return target
            except OSError as e:
                failed = e
        assert failed is not None
        raise failed

    # --- closing ------------------------------------------------------------------

    def write_back(self) -> WriteBack:
        """Write a changed copy to the drive, unless the file there changed too ("conflict"): then
        both stay as they are, and :meth:`fetch` asks for a choice. Raises ``OSError`` when the
        drive cannot be reached or written, and :class:`DamagedCopy` when the copy is damaged, also
        when there is no file on the drive any more."""
        common = self._read_record()
        away = self._drive_away(common)
        if (away or os.path.exists(self.home)) and not self._changed(common):
            return "unchanged"
        if away:
            raise FileNotFoundError(f"{self.home.parent} is not available")
        if is_damaged(self.file):
            raise DamagedCopy(self.file)

        ours = digest(self.file)

        def check() -> None:
            if self._whole_digest() not in (None, common.digest, ours):
                raise _HomeChanged

        try:
            copy_atomic(self.file, self.home, before_replace=check)
        except _HomeChanged:
            return "conflict"
        self._write_record(ours, self.file)
        return "written"

    # --- replacing the project ----------------------------------------------------

    def replace(self, source: Path) -> None:
        """Put ``source`` in place of the copy, as a change made here."""
        copy_atomic(source, self.file)
        if self._home_digest() != self._read_record().digest and not self.unwritten:
            # Else it would look unchanged, and a file changed on the drive would replace it.
            self._write_record(None)

    def keep_damaged(self) -> Path:
        """Keep the damaged copy, which is about to be replaced, as a file of its own, and return
        that. Raises ``OSError`` when it cannot be written."""
        return self._keep(self.file, "damaged local copy")

    def release(self) -> Path | None:
        """Remove the copy, as another project takes the place of ``home``: the file there now is
        the one to be replaced, a later one is not. Returns where the copy is kept when it was not
        written to the drive, or the file there is gone."""
        theirs = self._home_digest()
        kept = None
        if self.file.is_file():
            if theirs is None or (digest(self.file) != theirs and self.unwritten):
                kept = self._keep(self.file, "local copy")
            self.file.unlink()
            Path(f"{self.file}-journal").unlink(missing_ok=True)
        self._write_record(theirs)
        return kept
