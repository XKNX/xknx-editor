import contextlib
import datetime
import hashlib
import os
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from collections.abc import (
    Callable,
    Collection,
)
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import psutil

from xknxeditor.app import exit_notes
from xknxeditor.app.concurrency import (
    io_guarded,
)
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.device import address_order
from xknxeditor.app.device_info import serial_from_project, serial_text
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.instances import others, with_project
from xknxeditor.app.messages import S as APP_S
from xknxeditor.app.plugins.backups.messages import S as BACKUP_S
from xknxeditor.app.plugins.backups.store import (
    damaged_name,
    move_aside,
    project_damage,
    unique,
)
from xknxeditor.app.plugins.project.code_page import (
    assumed_code_page,
    checked_code_page,
)
from xknxeditor.app.plugins.project.group_address_files import (
    csv_headings,
    explaining_csv,
)
from xknxeditor.app.plugins.project.import_failure import (
    ImportReplacesSource,
    ImportReport,
)
from xknxeditor.app.plugins.project.local_copy import (
    Choice,
    DamagedCopy,
    LocalCopy,
    Newer,
    OpenProblem,
    WriteBack,
    copy_atomic,
    copy_to_read,
    is_damaged,
    tells_damage,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.history_labels import (
    _History,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _ProductSecurity,
)
from xknxeditor.app.settings import config_dir, load_settings
from xknxeditor.prod.application import unload_idle_applications
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.prod.gc_pause import gc_paused, release_long_lived
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj import (
    ProjectStorageError,
    WriteProblem,
    ensure_sqlite_writable,
)
from xknxeditor.proj import import_ga_export as _import_ga_export
from xknxeditor.proj import is_ga_export as _is_ga_export
from xknxeditor.proj import write_ga_export as _write_ga_export
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
)
from xknxeditor.proj.core.carry_loaded import Carried, LostKey
from xknxeditor.proj.core.export_inputs import (
    ExportCacheRows,
)
from xknxeditor.proj.core.ga_export import GaCsvExport, GaExport, NewGaProject
from xknxeditor.proj.core.ga_export import write_ga_csv as _write_ga_csv
from xknxeditor.proj.core.project_secrets import (
    InvalidProjectPassword,
    ProjectPasswordRequired,
    check_project_password,
)
from xknxeditor.proj.db import NewerProject, is_newer

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
    from xknxeditor.proj.core.control_characters import CleanedText

__all__ = [
    "_UNTITLED_NAME",
    "DeviceWithKey",
    "KeysLost",
    "ProjectFileMixin",
    "_keep_file",
    "_keep_source",
    "_same_file",
    "_with_save_as",
    "_write_error_text",
]


# The log entry about characters a CSV list could not keep.
LOSSY_GA_CSV = "ga csv: characters outside Windows-1252 became question marks"
# The file of a project not saved under a name yet (see ProjectService.new_untitled).
_UNTITLED_NAME = re.compile(r"untitled-\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?\.xknx")


@dataclass(frozen=True)
class DeviceWithKey:
    """A device with a KNX Secure key, as a question about the key names it. ``serial_number``
    ("" for the device's own key) is that of the device it was before or after a replacement.
    ``id_reused``: it was removed, and ``node_id`` is that of another device by now. ``node_id`` None:
    not a key a device holds, but the scanned certificate for the device with this serial number."""

    node_id: int | None
    individual_address: str
    name: str
    serial_number: str = ""
    id_reused: bool = False

    @property
    def is_certificate(self) -> bool:
        return self.node_id is None

    @property
    def label(self) -> str:
        """Its address and name, with the serial number the key belongs to; of a certificate only
        that."""
        if self.is_certificate:
            return self.serial_number
        serial = f"({self.serial_number})" if self.serial_number else ""
        texts = self.individual_address, self.name or "-", serial
        return " ".join(filter(None, texts))


class KeysLost(Exception):
    """With a backup restored, the project would not have the KNX Secure keys of ``devices`` (among
    them the certificates), which the backup does not have. The project is as it was."""

    def __init__(self, devices: list[DeviceWithKey]) -> None:
        names = ", ".join(device.label for device in devices)
        super().__init__(
            f"the backup lacks the KNX Secure keys or certificates of: {names}"
        )
        self.devices = devices


def _from_damage(error: Exception) -> bool:
    """Whether reading a project known to be damaged failed for that: not for the disk, the access
    to the file or its password."""
    from sqlalchemy.exc import DBAPIError

    cause = error.orig if isinstance(error, DBAPIError) else error
    if isinstance(cause, sqlite3.Error):
        return tells_damage(cause)
    # A RuntimeError is what the core raises for the state of the file.
    refused = OSError, RuntimeError, ProjectPasswordRequired, InvalidProjectPassword
    return not isinstance(cause, refused)


def _same_file(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` name the same file (also in another spelling or case)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a.resolve(strict=False) == b.resolve(strict=False)


def _serial(key: LostKey) -> str:
    return serial_text(serial_from_project(key.serial_number)) or key.serial_number


def _keep_source(source: Path, dest: Path) -> None:
    """Refuse to import ``source`` into a project that would take its place."""
    if _same_file(source, dest):
        raise ImportReplacesSource(
            "The new project would replace the file it is imported from. Choose another name."
        )


def _keep_file(path: Path, kept: Path) -> None:
    """Give the file ``path`` the second name ``kept``, so it stays when another file takes its
    place; a copy where the drive has no such names."""
    if not path.is_symlink():
        try:
            os.link(path, kept)
            return
        except OSError:
            pass
    shutil.copy2(path, kept, follow_symlinks=False)


def _with_save_as(text: str, path: Path | str) -> str:
    """``text`` with the project file ``path`` and the menu command that saves the project
    somewhere else."""
    return text.format(path=path, save_as=f'"{APP_S.MENU_FILE} > {APP_S.MENU_SAVE_AS}"')


def _write_error_text(problem: WriteProblem, path: Path | str) -> str:
    """Why a change was not written to the project file ``path``, and what helps."""
    text = {
        WriteProblem.MOVED: S.WRITE_ERROR_MOVED,
        WriteProblem.READ_ONLY: S.WRITE_ERROR_READ_ONLY,
        WriteProblem.FULL: S.WRITE_ERROR_FULL,
        WriteProblem.IN_USE: S.WRITE_ERROR_IN_USE,
        WriteProblem.FAILED: S.WRITE_ERROR_FAILED,
        WriteProblem.UNREACHABLE: S.PROJECT_UNREACHABLE,
        WriteProblem.CHANGED: S.WRITE_ERROR_CHANGED,
        WriteProblem.KEY_NOT_STORED: S.WRITE_ERROR_KEY_NOT_STORED,
    }[problem]
    return _with_save_as(text, path)


class ProjectFileMixin(Declared):
    def is_open_at(self, path: Path) -> bool:
        """Whether ``path`` is the file of the open project (or its local copy)."""
        return any(
            own is not None and _same_file(path, own)
            for own in (self._path, self._working_path)
        )

    def copy_to(self, dest: Path) -> None:
        """Write the open project as it is now to the new file ``dest``, also when its own file is
        not in its place any more (raises ``sqlite3.Error`` when that fails). Called where the
        project may be read."""
        if self._pid is None:
            raise ValueError("no project is open")
        with self._io_lock:
            self._svc.copy_to(self._pid, dest)

    def file_damaged(self) -> bool:
        """Whether SQLite finds the file of the open project damaged (the whole file is read). Not
        when it cannot be read for now. Called where the project may be read."""
        if self._pid is None or self._working_path is None:
            return False
        with self._io_lock:
            if self.file_in_place:
                return is_damaged(self._working_path)
            # Only the open connection still reads the project.
            try:
                db = self._svc.connection(self._pid).connection.driver_connection
                assert isinstance(db, sqlite3.Connection)
                return project_damage(db) is not None
            except Exception as e:
                return _from_damage(e)

    def _named_file(self, working: Path) -> Path | str:
        """The open project's file ``working`` as a message names it: a local copy by the project
        file it belongs to, as the user does not know its own name."""
        home = self.mirror_home
        return working if home is None else S.LOCAL_COPY_OF.format(path=home)

    def unwritable_notice(self, path: Path) -> str | None:
        """What to tell the user when the folder of the project file ``path`` cannot be written,
        so changes stay in the local copy. ``None`` when a plain file can be written there, as on
        a drive that only SQLite cannot use."""
        probe = path.with_name(f".xknx-writeprobe-{secrets.token_hex(8)}.tmp")
        try:
            probe.write_bytes(b"x")
        except OSError:
            return _with_save_as(S.LOCAL_COPY_STAYS, path.parent)
        finally:
            with contextlib.suppress(OSError):
                probe.unlink(missing_ok=True)
        return None

    def location_needs_local_copy(self, path: Path) -> bool:
        """Whether ``path`` is a location SQLite can't run on (network share) and would be mirrored.

        The GUI calls this before open/import to ask the user for consent; the mirroring itself
        happens inside open/import."""
        return self._needs_mirror(self.opened_file(path))

    def is_on_network_drive(self, path: Path) -> bool:
        """Whether ``path`` is on a network drive, as far as the system tells."""
        return self._is_network_fs(path)

    def opened_file(self, path: Path) -> Path:
        """The project file :meth:`open` takes for ``path``: the file itself, also without the
        extension, as earlier versions saved a name with a dot. Else the one with ``.xknx`` added,
        if there is one (or a local copy of it). A file that cannot be accessed counts as none
        (see :meth:`access_error`)."""
        named = with_ending(path, ".xknx")
        for file in (path, named):
            # Path.is_file() raises when the server is off or the folder may not be read.
            if os.path.isfile(file):
                return file
        for file in (path, named):
            if self._mirror_path(file).is_file():
                return file
        return path if path.suffix else named

    def can_open(self, path: Path) -> bool:
        """Whether opening ``path`` can succeed — the home file exists, OR a local mirror exists for
        it (a mirrored project whose home was not yet written back, e.g. after a crash)."""
        home = self.opened_file(path)
        return os.path.isfile(home) or self._mirror_path(home).exists()

    def access_error(self, path: Path) -> OSError | None:
        """Why the system cannot tell whether there is a project file at ``path``: its server is
        off, or its folder may not be read. ``None`` when it can, also when there is none."""
        try:
            self.opened_file(path).stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            return e
        return None

    def why_not_opened(self, path: Path) -> OpenProblem:
        """Why opening ``path`` failed, looked up afterwards. For a project on a network drive it
        is the local copy that was opened, so SQLite never reads the file on the drive here."""
        home = self.opened_file(path)
        if not self.can_open(home):
            return "missing" if self.access_error(home) is None else "inaccessible"
        opened = self._working_for(home)
        if opened != home and opened.is_file():
            return "damaged copy" if is_damaged(opened) else "other"
        return "damaged" if opened == home and is_damaged(home) else "other"

    # Filesystem types that cannot host a reliable live SQLite db (locking is unreliable → hangs or
    # corruption), even when a quick write probe happens to succeed.
    _NETWORK_FS = frozenset(
        {
            "smbfs",
            "cifs",
            "smb3",
            "nfs",
            "nfs4",
            "afpfs",
            "webdav",
            "fusefs.sshfs",
            "osxfuse",
            "macfuse",
            "ftp",
            # Linux reports a FUSE mount as "fuse." and the name the program gives. "fuse" and
            # "fuseblk" alone are left out, because local drives such as NTFS use them too.
            "fuse.sshfs",
            "fuse.rclone",
            "fuse.glusterfs",
            "fuse.curlftpfs",
            "fuse.s3fs",
            "fuse.gvfsd-fuse",  # shares opened in the file manager of GNOME
            "fuse.kio-fuse",  # and of KDE
        }
    )

    def _needs_mirror(self, home: Path) -> bool:
        """True when ``home`` can't host a live SQLite db → work on a local mirror.

        Two independent signals, OR-ed: (1) the location is a network filesystem (SMB/NFS/…), which
        is unreliable for SQLite even when a write probe passes — this is the important one, because
        some SMB mounts accept the probe's create+write but then HANG on real locking; (2) the write
        probe itself fails (read-only dir, or a mount that rejects writes outright)."""
        net = self._is_network_fs(home)
        probe_fail = False
        if not net:
            try:
                ensure_sqlite_writable(home)
            except ProjectStorageError:
                probe_fail = True
        result = net or probe_fail
        log = getattr(self, "_log", None)
        if log is not None:
            log.debug(
                "mirror decision",
                home=str(home),
                network_fs=net,
                probe_failed=probe_fail,
                needs_mirror=result,
            )
        return result

    @classmethod
    def _is_network_fs(cls, home: Path) -> bool:
        """Whether ``home`` lives on a network filesystem. Best-effort per OS; on any error returns
        False (falls back to the write probe)."""
        try:
            target = home if home.exists() else home.parent
            target = target.resolve(strict=False)
        except OSError:
            return False
        system = platform.system()
        try:
            if system == "Windows":
                return cls._is_network_fs_windows(target)
            if system == "Darwin":
                return cls._is_network_fs_darwin(target)
            return cls._is_network_fs_linux(target)
        except Exception:
            return False  # detection is best-effort; the write probe is the fallback

    @staticmethod
    def _is_network_fs_windows(target: Path) -> bool:
        import ctypes

        if str(target).startswith("\\\\"):  # UNC path (\\server\share)
            return True
        drive = os.path.splitdrive(str(target))[0]
        if not drive:
            return False
        DRIVE_REMOTE = 4
        return ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\") == DRIVE_REMOTE  # type: ignore[attr-defined]

    @classmethod
    def _is_network_fs_darwin(cls, target: Path) -> bool:
        # Parse `mount`: lines look like "//user@host/share on /Volumes/backup (smbfs, nodev, ...)".
        out = subprocess.run(
            ["/sbin/mount"], capture_output=True, text=True, timeout=5
        ).stdout
        best_mp = ""
        best_type = ""
        s = str(target)
        for line in out.splitlines():
            if " on " not in line or "(" not in line:
                continue
            mp = line.split(" on ", 1)[1].rsplit(" (", 1)[0]
            fstype = line.rsplit("(", 1)[1].split(",", 1)[0].strip()
            if (s == mp or s.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(
                best_mp
            ):
                best_mp, best_type = mp, fstype
        return best_type in cls._NETWORK_FS

    @classmethod
    def _is_network_fs_linux(cls, target: Path) -> bool:
        # /proc/self/mountinfo: fstype is after " - "; mountpoint is field 5 (0-based 4).
        # The kernel writes a space, tab, line feed and backslash in it as \040, \011, \012, \134.
        best_mp = ""
        best_type = ""
        s = str(target)
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                fields = left.split()
                if len(fields) < 5 or not right:
                    continue
                mp = re.sub(
                    r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), fields[4]
                )
                fstype = right.split(maxsplit=1)[0]
                if (s == mp or s.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(
                    best_mp
                ):
                    best_mp, best_type = mp, fstype
        return best_type in cls._NETWORK_FS

    @staticmethod
    def _mirror_dir() -> Path:
        d = config_dir() / "mirrors"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _mirror_path(self, home: Path) -> Path:
        """Deterministic local mirror path for a network ``home`` (full resolved path → no collision
        between same-named files on different shares)."""
        key = hashlib.sha1(str(home.resolve(strict=False)).encode("utf-8")).hexdigest()
        return self._mirror_dir() / f"{key}.xknx"

    _copy_atomic = staticmethod(copy_atomic)

    def _local_copy(self, home: Path, working: Path) -> LocalCopy:
        return LocalCopy(home, working, self._is_network_fs)

    def _working_for(self, path: Path) -> Path:
        """The file to open for the project at ``path``: a local copy when ``path`` needs one, and
        also when an earlier one is all there is or has changes that were never written back."""
        mirror = self._mirror_path(path)
        if self._needs_mirror(path) or (
            mirror.is_file()
            and (not os.path.exists(path) or self._local_copy(path, mirror).unwritten)
        ):
            return mirror
        return path

    def _as_opened(self, path: Path) -> Path:
        """``path``, or the path of the open project when both name its file on a network drive:
        its local copy is found by the spelling of the path."""
        if (
            self.mirroring_active
            and self._path is not None
            and _same_file(path, self._path)
        ):
            return self._path
        return path

    def _make_room(self, home: Path) -> None:
        """Another project is about to take the place of the one at ``home``: an earlier local copy
        of it must not shadow the new one."""
        mirror = self._mirror_path(home)
        if mirror != self._working_path and (
            mirror.is_file() or self._needs_mirror(home)
        ):
            self._notice_kept(self._local_copy(home, mirror).release())

    def _notice_kept(self, kept: Path | None, damaged_of: Path | None = None) -> None:
        """Tell where the version of the project not opened is ``kept``. ``damaged_of``: it is the
        damaged local copy of that file."""
        if kept is not None and damaged_of is not None:
            text = S.LOCAL_COPY_DAMAGED.format(home=damaged_of, path=kept)
            self._log.warning(
                "the local copy is damaged: opened the file on the network drive",
                home=str(damaged_of),
                kept=str(kept),
                told=text,
            )
            self._notices.append(("warning", text))
        elif kept is not None:
            text = S.LOCAL_COPY_KEPT.format(path=kept)
            self._log.info(
                "kept the other version of the project", path=str(kept), told=text
            )
            self._notices.append(("warning", text))

    @property
    def notices(self) -> list[tuple[str, str]]:
        """The messages about local copies and replaced files not shown yet, as (level, text)."""
        return list(self._notices)

    def take_notices(self) -> list[tuple[str, str]]:
        """The messages since the last call, as (level, text): about local copies, about projects
        that were replaced, about group addresses edits put in the clear, about devices whose
        security tables are too small after an edit, about group addresses whose data point type
        an edit made one of another size than their group objects, and about group objects linked
        to a group address of another data point type."""
        taken = self.notices
        del self._notices[: len(taken)]
        for text in (
            self._unsecured_notice(),
            self._outgrown_notice(),
            self._size_mismatch_notice(),
            self._other_types_notice(),
        ):
            if text is not None:
                taken.append(("warning", text))
        return taken

    def _write_back(self, home: Path, working: Path) -> WriteBack:
        """Write the local copy of a closed project back to ``home``, if it changed and ``home`` is
        still the file it came from. The copy stays, so nothing is lost otherwise."""
        try:
            result = self._local_copy(home, working).write_back()
        except OSError as e:
            error = f"{type(e).__name__}: {e}"
            self.damaged_copy = e.file if isinstance(e, DamagedCopy) else None
            text = (
                S.LOCAL_COPY_NOT_WRITTEN.format(home=home, error=e)
                if self.damaged_copy is None
                else S.LOCAL_COPY_DAMAGED_NOT_WRITTEN.format(
                    home=home, path=self.damaged_copy
                )
            )
            self._log.error(
                "could not write the project back to its network location; your changes are "
                "kept in the local copy"
                if self.damaged_copy is None
                else "the project was not written back: the local copy is damaged",
                home=str(home),
                working=str(working),
                error=error,
                told=text,
            )
            self._notices.append(("error", text))
            self.last_write_back_error = str(e)
            return "failed"
        if result == "conflict":
            text = S.LOCAL_COPY_CONFLICT.format(home=home)
            self._log.error(
                "the project was not written back: the file changed meanwhile",
                home=str(home),
                working=str(working),
                told=text,
            )
            self._notices.append(("error", text))
        else:
            self._log.info("local copy of the project", home=str(home), result=result)
            exit_notes.settled(home, backup=False)
        return result

    def store_open_edits(self) -> bool:
        """Store what the user is still typing, before the project is copied. Called where the
        fields are drawn (the UI thread), with no wait: does nothing while another thread holds the
        project, and returns False then."""
        with self.reading() as held:
            if held and self._pid is not None:
                self._store_open_edits()
            return held

    def _store_open_edits(self) -> None:
        """Before the project is closed or copied: listeners of ``storing`` store what the user is
        still typing. A failure is logged and does not keep the project open."""
        try:
            self._emit("storing")
        except Exception as e:
            self._log.error(
                "could not store the text being edited",
                error=f"{type(e).__name__}: {e}",
            )

    def _teardown_current(
        self,
        *,
        write_back: bool = True,
        before_close: Callable[[], None] | None = None,
    ) -> None:
        """End the active project: close the engine, then (if mirroring) write the local working
        file back to the network home (see :meth:`_write_back`; not when it is replaced right
        after or could not be opened, ``write_back`` False). The single place project teardown
        happens, so every switch (open/new/import) and app exit writes the mirror back.

        Listeners hear ``storing`` first (see :meth:`_store_open_edits`), ``closing`` while the
        project is still open and ``closed`` (with the working file, complete and no longer
        written to) once it is closed. ``before_close`` runs between the two, when the listeners
        have stored what they had left, like a download that is cut off."""
        if self._pid is None:
            return
        working, home = self._working_path, self._path
        self._log.debug(
            "teardown: closing project",
            home=str(home) if home else None,
            working=str(working) if working else None,
            mirroring=working is not None and home is not None and working != home,
        )
        self._store_open_edits()
        self._finish_product_data()
        self._store_calculated(refresh=False)
        self._emit("closing")
        if before_close is not None:
            before_close()
        self._svc.close(self._pid)
        if working is not None:
            self._emit("closed", working)
        self.last_write_back = None
        self.last_write_back_error = ""
        self.damaged_copy = None
        if write_back and working is not None and home is not None and working != home:
            self.last_write_back = self._write_back(home, working)
        self._dali_reports.clear()
        self.dali_lamps = LampNumbers()
        self._pid = None
        self._path = None
        self._working_path = None
        self._read_only = False
        self._told_unwritable = False
        self._generation += 1
        self._download_generation = self._generation
        self._mdt_firmware_reads.clear()
        self._reset()
        # The project's applications and devices are no longer used. The applications first: the
        # collection of the cycles left then does not have to look at them.
        unload_idle_applications()
        release_long_lived()

    @staticmethod
    def _remove_project_file(path: Path) -> None:
        """Delete a project's SQLite file and its DELETE-mode ``-journal`` sidecar, so a fresh create
        never seeds into a leftover database (a stale sidecar over a new db also corrupts it)."""
        path.unlink(missing_ok=True)
        Path(f"{path}-journal").unlink(missing_ok=True)

    def _remove_leftovers(self, working: Path) -> None:
        """Delete the temporary files that editors killed while they wrote ``working`` left beside
        it, now that it is written. Those stay whose process still runs on this computer (this one
        has written its own), and those in Open Recent or open in another editor: the user opened
        them as a project, to rescue what is in them. The ``.old`` file of an import stays too, as
        it can be the only copy of the project before."""
        # Imported here: the runtime imports this module.
        from xknxeditor.app.runtime.projects import recent_files

        ours = re.compile(
            re.escape(working.name)
            + r"\.(?:new|save-as|import)-(\d{1,9})\.tmp(?:-journal)?"
        )
        recent = recent_files(load_settings("app").get("recent_files"))
        opened = [Path(p) for p in recent if p.casefold().endswith(".tmp")]
        with contextlib.suppress(OSError):
            for path in list(working.parent.iterdir()):
                match = ours.fullmatch(path.name)
                if match is None:
                    continue
                writer = int(match.group(1))
                if writer != os.getpid() and psutil.pid_exists(writer):
                    continue
                project = path.with_name(path.name.removesuffix("-journal"))
                if any(_same_file(p, project) for p in opened) or with_project(
                    str(project), others()
                ):
                    continue
                with contextlib.suppress(OSError):  # another program holds it
                    path.unlink()
                    self._log.info("removed an unfinished file", path=str(path))

    def new(
        self,
        path: Path,
        *,
        name: str | None = None,
        group_address_style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
        building_name: str | None = None,
    ) -> None:
        """Create a new project at ``path`` and open it; without ``name`` it is called "New
        project" in the UI language, without ``building_name`` its building is named after the
        file. A file at ``path`` is replaced, the project in it saved as a backup before (see
        :meth:`_place_project`). When that fails, or the new one cannot be written or put in its
        place, that file stays as it was and the project open before is open again."""
        name = name or S.PROJECT_DEFAULT_NAME
        path = self._as_opened(with_ending(path, ".xknx"))
        with self.switching_project():
            working = self._mirror_path(path) if self._needs_mirror(path) else path
            # Written beside the destination first, as an import: a failure leaves the file there
            # and the open project as they were.
            tmp = working.with_name(f"{working.name}.new-{os.getpid()}.tmp")
            self._remove_project_file(tmp)
            try:
                # Not with the service of the open project, whose id the new one could have.
                creator = _ProjectService()
                creator.close(
                    creator.create(
                        tmp,
                        name=name,
                        group_address_style=group_address_style,
                        # Not left to create(), which would take the name of ``tmp``.
                        building_name=path.stem
                        if building_name is None
                        else building_name,
                    )
                )
                self._place_project(tmp, working, path, None)
            finally:
                self._remove_project_file(tmp)
            self._remove_leftovers(working)
        self._log.info("project created", path=str(path))

    @staticmethod
    def _untitled_dir() -> Path:
        return config_dir() / "untitled"

    @property
    def is_untitled(self) -> bool:
        """Whether the open project is one of :meth:`new_untitled`, not saved under a name yet."""
        return (
            self._path is not None
            # Not one the user saved in this folder.
            and _UNTITLED_NAME.fullmatch(self._path.name) is not None
            and _same_file(self._path.parent, self._untitled_dir())
        )

    def new_untitled(self) -> Path:
        """Create and open a project the user has not named yet; returns its file. It lies in the
        app's data folder, which no system cleans up like the temporary one; the time in its name
        tells several apart."""
        folder = self._untitled_dir()
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"untitled-{datetime.datetime.now():%Y-%m-%d-%H%M%S}"
        path, number = folder / f"{stem}.xknx", 1
        while True:
            try:
                # Taken at once, so two editors never use the same file.
                path.touch(exist_ok=False)
                break
            except FileExistsError:
                number += 1
                path = folder / f"{stem}-{number}.xknx"
        self.new(path, building_name=S.PROJECT_DEFAULT_NAME)
        return path

    def save_as(self, new_path: Path) -> Path | None:
        """Save the open project to ``new_path`` and continue there ("Save as").

        The project persists to its .xknx file continuously (event-sourced), so this snapshots the
        current file to the chosen location and re-opens it there — how an untitled project
        (:meth:`new_untitled`) gets a real, user-chosen home. It works also when the project's own
        file was moved or deleted meanwhile. Returns the final path (``.xknx`` suffix ensured), or
        ``None`` when no project is open. The project in a file at ``new_path`` is saved as a backup
        before that is replaced (see :meth:`_keep_replaced`), but for the project's own file. When
        that fails or the new file cannot be written, the project stays open where it is."""
        if self._pid is None or self._working_path is None:
            return None
        new_path = with_ending(new_path, ".xknx")
        password = self.project_password
        home = self._path
        if home is not None and _same_file(new_path, home) and self.file_in_place:
            # Its own file: already saved, as every change is.
            return new_path
        with self.switching_project():
            # What is stored when a project closes belongs in the copy too.
            self._store_open_edits()
            self._finish_product_data()
            self._store_calculated(refresh=False)
            working = (
                self._mirror_path(new_path)
                if self._needs_mirror(new_path)
                else new_path
            )
            # The new file is complete before the project closes. Written beside the destination
            # first, so a failed copy leaves a file there as it was; then it replaces any stale
            # destination db/mirror (a leftover mirror for this home must not shadow the
            # just-saved data).
            tmp = working.with_name(f"{working.name}.save-as-{os.getpid()}.tmp")
            tmp.unlink(missing_ok=True)
            backups: list[Path] = []
            damaged: list[Path] = []
            self.replaced_backups = ()
            replaced = False
            try:
                self._svc.copy_to(self._pid, tmp)
                self._keep_replaced(
                    new_path, new_path, backups, damaged, network=working != new_path
                )
                self._make_room(new_path)
                if working != new_path:
                    # Also where the user wants it, at once: a folder that cannot be written
                    # at all looks like a network location too.
                    self._copy_atomic(tmp, new_path)
                    replaced = True
                os.replace(tmp, working)
                replaced = True
            finally:
                if replaced:
                    # Also when the project cannot be opened there: the former one is gone.
                    self.replaced_backups = tuple(backups)
                    self._tell_replaced(new_path, backups, damaged)
                else:
                    for file in damaged:
                        self._remove_project_file(file)
                tmp.unlink(missing_ok=True)
            Path(f"{working}-journal").unlink(missing_ok=True)
            # Save As continues the session: the same project with the same IDs.
            session = self._download_generation
            navigation = self._navigation
            update_results = self._update_results
            selection = (
                self._selected_node_id,
                self._selected_node_ids,
                self._selected_space_id,
                self._selected_element,
                self._comment_target,
            )
            # What was copied still names the group addresses removed since by their ids.
            removed_address = self._svc.highest_removed_address(self._pid)
            old = self.mirror_home
            self._saved_session = session
            try:
                if old and self._told_unwritable and self.unwritable_notice(old):
                    # The user knows that the old file stays as it is. The new one has the changes.
                    self._teardown_current(write_back=False)
                self.open(new_path, password, placed=True)
                self._svc.keep_removed_addresses(self._pid, removed_address)
                self._download_generation = session
                self._navigation = navigation
                self._update_results = update_results
                (
                    self._selected_node_id,
                    self._selected_node_ids,
                    self._selected_space_id,
                    self._selected_element,
                    self._comment_target,
                ) = selection
            finally:
                self._saved_session = None
            self._remove_leftovers(working)
        self._log.info("project saved as", path=str(new_path))
        return new_path

    def open(
        self,
        path: Path,
        password: str | None = None,
        *,
        on_conflict: Choice | None = None,
        newer: Newer | None = "anyway",
        placed: bool = False,
    ) -> None:
        """Open the project at ``path``; a password-protected one needs its ``password`` (raises
        ``ProjectPasswordRequired``/``InvalidProjectPassword``, with the open project kept). It is
        kept too when the file is missing (``FileNotFoundError``).

        For a project on a network drive, the newer one of the file there and its local copy is
        opened. When both changed, ``on_conflict`` names the one to open, and the other is kept as
        a file of its own; without it, ``LocalCopyConflict`` is raised, with the open project
        kept. A damaged local copy is kept as a file of its own too, and the file on the drive
        opened, when that is intact and has not changed. "network" opens the file on the drive also
        when only the copy changed.

        ``newer`` tells what to do with a project that a newer version of the editor has written:
        "copy" opens a copy made beside it, "anyway" the project itself, None raises
        ``NewerProject``, with the open project kept. ``placed``: this editor has just put the project there, so its
        version is the one to open, and its file may not be on the drive before the project is
        closed."""
        if placed:
            on_conflict = "local"
        # Hold the shared lock for the whole open (incl. the device-view build) so per-frame UI reads
        # on other threads bail to empty placeholders instead of racing it — lets a background open
        # run behind a progress spinner. Re-entrant, so our own nested reads still work.
        path = self.opened_file(path)
        self._log.debug("project open requested", path=str(path))
        with self.switching_project():
            self._log.debug("opening project", path=str(path))
            # Tear down (and write back) the previous project BEFORE opening the new one. Two
            # different files can carry the same project-id (P-XXXX); the core keys engines by id,
            # so opening-before-closing could collide and then close the just-opened project. The
            # trade-off — a corrupt target leaves nothing open — is acceptable for this fallback.
            # A missing one is found before that.
            path = self._as_opened(path)
            working = self._working_for(path)
            copy = self._local_copy(path, working) if working != path else None
            incoming = copy.fetch(on_conflict) if copy is not None else None
            try:
                replaces = incoming is not None and incoming.replaces
                opened = incoming.file if incoming is not None and replaces else working
                # Check the file and the password before closing the current project, so a mistyped
                # path or a wrong password keeps it.
                if not opened.is_file():
                    raise FileNotFoundError(f"{path} is missing")
                if newer != "anyway" and is_newer(opened):
                    if newer is None:
                        raise NewerProject(path)
                    check_project_password(opened, password)
                    copied = self._copy_beside(path, opened)
                    self.open(copied, password)
                    self._notices.append(
                        ("warning", S.NEWER_COPY_OPENED.format(path=copied))
                    )
                    return
                check_project_password(opened, password)
                if copy is not None and incoming is not None and not replaces:
                    self._notice_kept(copy.settle(incoming))
                self._teardown_current(
                    write_back=not (replaces and working == self._working_path)
                )
                if copy is not None and incoming is not None and replaces:
                    self._log.info(
                        "taking the file on the network drive",
                        home=str(path),
                        working=str(working),
                    )
                    self._notice_kept(
                        copy.settle(incoming), path if incoming.damaged else None
                    )
            finally:
                if incoming is not None:
                    incoming.file.unlink(missing_ok=True)
            named = str(path)
            if incoming is not None and not replaces:
                # The file on the drive may be intact.
                named += " (the editor's local copy of it)"
            with gc_paused():
                new_pid = self._svc.open(working, password, copy_of=named)
                self._pid = new_pid
                self._generation += 1
                self._download_generation = self._generation
                self._path = path
                self._working_path = working
                self._read_only = not os.access(working, os.W_OK)
                self._reset()
                self._svc.set_security_context(new_pid, _ProductSecurity(self))
                self._opened_history = self._read_history()
                self._ensure_origin()
                if self.mirroring_active:
                    self._log.info(
                        "network location: working on a local copy",
                        home=str(path),
                        working=str(working),
                    )
                self._import_product_data()
                self._repair_bus_interfaces()
                self._sync_product_data()
                self._note_loaded_filter_tables()
                self._record_downloads_cut_off()
                self.prepare_backbone_key()
                self._emit("opened")
                self._log.info(
                    "project opened",
                    path=str(path),
                    devices=len(self.devices),
                    group_range_roots=len(self.get_group_range_tree()),
                )
                # Only now, as damage further inside the file is found up to here.
                if copy is not None and copy.home_missing and not placed:
                    self._notices.append(
                        ("warning", S.LOCAL_COPY_ONLY.format(home=path))
                    )
                elif copy is not None and (notice := self.unwritable_notice(path)):
                    self._notices.append(("warning", notice))
                    self._told_unwritable = True

    def _copy_beside(self, home: Path, opened: Path) -> Path:
        """Copy the project of ``home``, whose current state is in the file ``opened``, to a new
        file beside ``home``. Raises ``ProjectStorageError``."""
        name = home.with_name(f"{home.stem} (copy){home.suffix}")
        copy, reserved = unique(name), False
        try:
            with tempfile.TemporaryDirectory(prefix="xknx-copy-") as folder:
                # Not straight to the target, which can be on a network drive.
                whole = Path(folder) / "project.xknx"
                # ``opened`` is on this computer, also for a project on a network drive.
                copy_to_read(opened, whole, network=False, check=lambda: None)
                with contextlib.closing(sqlite3.connect(whole)) as db:
                    # Restores it from the journal a crash left, which is not copied along.
                    db.execute("SELECT count(*) FROM sqlite_master").fetchone()
                while not reserved:
                    try:
                        # Another editor may take the name at the same time.
                        copy.touch(exist_ok=False)
                        reserved = True
                    except FileExistsError:
                        copy = unique(name)
                copy_atomic(whole, copy)
        except (OSError, sqlite3.Error) as e:
            if reserved:
                copy.unlink(missing_ok=True)
            raise ProjectStorageError(
                S.NEWER_COPY_FAILED.format(path=copy, error=e)
            ) from e
        self._log.info("copied a newer project", source=str(home), copy=str(copy))
        return copy

    def _ensure_origin(self) -> None:
        """Give a project of an earlier version an origin (see :meth:`state_key`)."""
        if self._pid is None or self._read_only:
            return
        try:
            self._svc.ensure_origin(self._pid)
        except Exception as e:
            # The project opens without it, and is given one the next time.
            self._log.warning(
                "origin of the project not stored", error=f"{type(e).__name__}: {e}"
            )

    def open_model_snapshot(
        self, path: Path, password: str | None, calculated_devices: frozenset[int]
    ) -> None:
        """Open a private database copy for reading a project model on its owning thread."""
        self._model_snapshot = True
        self._pid = self._svc.open(path, password)
        self._path = self._working_path = path
        self._reset()
        self._calculated_anew.update(calculated_devices)
        self._svc.set_security_context(self._pid, _ProductSecurity(self))

    def close_model_snapshot(self) -> None:
        """Close the copy without export, backup or product synchronization hooks."""
        if self._pid is not None:
            self._svc.close(self._pid)
            self._pid = None
            applications = list(self._app_cache.values())
            self._reset()
            # Only those of the copy: the open project still uses its own.
            for app in applications:
                app.discard()

    @property
    def model_catalog_stamp(self) -> tuple[int, str]:
        return self._catalog.generation, self._catalog.product_languages()

    @io_guarded(lambda: None)
    def capture_model_snapshot(
        self, copy: Path | None = None, *, scratch: Path | None = None
    ) -> "ProjectModelSnapshot | None":
        """Capture the committed project to copy on a worker, without resolving devices.
        ``copy`` is a copy of the project the caller has made (:meth:`copy_to`). Without one, the
        worker reads the project's file, or a copy made here when that file is not in its place
        any more."""
        from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot

        if self._working_path is None or self.loading:
            return None
        # A calculation with unstored values must run again on the committed copy.
        with self._calculated_lock:
            calculated = frozenset(
                self._calculated_anew.difference(self._calculated_pending)
            )
        snapshot = ProjectModelSnapshot(
            copy or self._working_path,
            self.project_password,
            self._catalog.snapshot_catalog(),
            self._catalog.product_languages(),
            calculated,
            scratch=scratch,
        )
        if copy is not None:
            return snapshot
        with contextlib.suppress(OSError):
            file = self._working_path.stat()
            if self.file_in_place:
                return replace(snapshot, file=file)
        return snapshot.with_own_copy(self.copy_to)

    def capture_edit_preview(
        self,
        *,
        scratch: Path | None = None,
    ) -> "tuple[ProjectModelSnapshot, dict[int | None, str]] | None":
        """The project to copy and try edits on beside the window, and which devices are being
        programmed (see ``ProjectModelSnapshot.preview_edits``)."""
        snapshot = self.capture_model_snapshot(scratch=scratch)
        if snapshot is None or self._pid is None:
            return None
        busy: dict[int | None, str] = {}
        if (reason := self.programming_conflict(None)) is not None:
            busy[None] = reason
            # The stored devices: building them here could store calculated values.
            for device in self._svc.devices(self._pid):
                if (reason := self.programming_conflict(device.id)) is not None:
                    busy[device.id] = reason
        return snapshot, busy

    def model_export_cache(self) -> ExportCacheRows:
        return (
            self._svc.device_export_input_snapshots(self._pid)
            if self._pid is not None
            else {}
        )

    @io_guarded(lambda: None)
    def store_model_export_cache(self, rows: ExportCacheRows) -> None:
        """Keep cache results of a build whose project revision and catalog still match."""
        if self._pid is not None:
            try:
                self._svc.store_device_export_input_snapshots(self._pid, rows)
            except Exception as exc:
                self._log.debug("export inputs not cached", error=str(exc))

    def prepare_views(self) -> None:
        """Read what the views show right after a project opened, on the worker that opened it
        (behind its progress dialog): the first frame then finds it in the caches instead of
        reading it while the app does not respond."""
        if self._pid is None:
            return
        with self._io_lock:
            _ = self.group_addresses
            _ = self.group_address_style
            self.device_links()
            self.device_lines()
            self.has_project_log()
            self.get_project_metadata()
            for device in self.devices:
                self.get_device_info(device.node_id)

    def import_knxproj(
        self,
        source: Path,
        dest: Path,
        *,
        password: str | None = None,
        project_password: str | None = None,
        cancel: threading.Event | None = None,
        committing: Callable[[], None] | None = None,
        report: ImportReport | None = None,
    ) -> None:
        """Import a ``.knxproj`` into a new project at ``dest`` and open it. When that fails,
        ``report`` has what it did to the files.

        Setting ``cancel`` stops the import with ``ImportCancelled`` up to the moment the new
        project replaces ``dest``, leaving the open project and ``dest`` unchanged (the catalog keeps
        the embedded product data only when its import had already finished); ``committing`` is
        called right before that moment (from then on it runs to the end).

        A ``.knxproj`` bundles the (unencrypted) manufacturer/application data for the products it
        uses, so we also ingest it into the catalog — without it the device view cannot resolve the
        applications and would skip every imported device.

        The parse-and-write goes into a sibling temp file the live service never references, so the
        whole schema build/DDL happens off to the side; only once it is complete do we close any
        engine on ``dest``, atomically ``os.replace`` the temp into place, and open it. This is what
        keeps a re-import safe: we never rewrite the file under an open SQLite connection, and the UI
        keeps reading the previous project (stable, no schema mutation) until the swap."""
        dest = with_ending(dest, ".xknx")
        dest = self._as_opened(dest)
        _keep_source(source, dest)
        self._log.debug(
            "knxproj import requested",
            source=str(source),
            dest=str(dest),
            encrypted=password is not None,
        )
        # When ``dest`` is a network share, SQLite can't run there, so import into a local mirror and
        # write it back to ``dest`` on close (see open/_teardown_current). ``ensure_sqlite_writable``
        # still guards via make_engine if even the local mirror dir were unusable (never, in
        # practice — it is config_dir()).
        working = self._mirror_path(dest) if self._needs_mirror(dest) else dest
        # Hold the shared lock for the whole import so per-frame UI reads on other threads bail to
        # empty placeholders (see xknxeditor.app.concurrency) instead of racing these writes. This method is
        # meant to run on a worker thread; the lock is re-entrant, so our own nested reads still work.
        with self.switching_project():
            self._log.debug(
                "importing knxproj",
                source=str(source),
                dest=str(dest),
                encrypted=password is not None,
            )
            tmp = working.with_name(f"{working.name}.import-{os.getpid()}.tmp")
            try:
                # Parse + write into a sibling temp of the WORKING file (never next to a network
                # dest). On a wrong password this raises before writing, so the currently-open
                # project is left untouched.
                check_cancelled(cancel)
                # Imported here: the importer pulls in xknxproject, which start-up does not need.
                from xknxeditor.proj import import_knxproj as _import_knxproj

                # The import creates many objects that stay until its end; the garbage collector
                # would go through them over and over.
                with (
                    self._parsing_products_ahead(source, password, cancel) as products,
                    gc_paused(),
                ):
                    _import_knxproj(
                        source,
                        tmp,
                        password=password,
                        project_password=project_password,
                    )
                    check_cancelled(cancel)
                    parsed = products()
                check_cancelled(cancel)
                self._log.debug(
                    "knxproj parsed",
                    source=str(source),
                    temp=str(tmp),
                )
                # Enrich the catalog from the embedded product data only AFTER a successful parse
                # (the password is validated above), so a wrong password / failed import never
                # mutates the catalog. Best effort: topology and group addresses load regardless, and
                # any parser bug on odd product data must not block the project import.
                unreadable: set[str] = set()
                try:
                    added = self._catalog.import_project_products(
                        source,
                        cancel=cancel,
                        progress=self.product_import_progress,
                        parsed_share=self.product_import_share,
                        parsed=parsed,
                        unreadable=unreadable.add,
                    )
                    self._log.info("catalog updated from knxproj", added=len(added))
                except ImportCancelled:
                    raise
                except Exception as e:
                    self._log.warning(
                        "could not populate catalog from knxproj",
                        source=str(source),
                        error=f"{type(e).__name__}: {e}",
                    )
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                # The new project is protected with the archive's password, else the one given for it.
                self._place_project(
                    tmp, working, dest, project_password or password, report
                )
                self._note_unreadable_products(unreadable)
            finally:
                # Clean up the temp file if it survived a failure (a successful replace consumed it).
                Path(tmp).unlink(missing_ok=True)
            self._remove_leftovers(working)
            self._note_loaded_filter_tables(imported=True)
        self._log.info("project imported", source=str(source), path=str(dest))

    def _place_project(
        self,
        tmp: Path,
        working: Path,
        dest: Path,
        password: str | None,
        report: ImportReport | None = None,
    ) -> None:
        """Put the finished import or new project ``tmp`` in the place of ``working``, the file
        (or local copy) of ``dest``, and open it. When that fails, the file there before is put
        back and the project open before is opened again. The project in ``dest`` is saved as a
        backup first (see :meth:`_keep_replaced`); without one, nothing is replaced."""
        before, before_password = self._path, self.project_password
        update_results = self._update_results
        journal = Path(f"{working}-journal")
        kept = tmp.with_suffix(".old")
        number = 1
        while kept.exists() or Path(f"{kept}-journal").exists():
            # What an earlier import could not put back: the only copy of that project.
            number += 1
            kept = tmp.with_suffix(f".{number}.old")
        # If we are overwriting the working file the live service currently has open, tear it down
        # first so no engine holds its inode when we replace it (old-inode/new-file +
        # pooled-connection hazard). A different working file needs no early close: open() tears
        # down the previous project after the swap.
        replaces_open = self._working_path is not None and (
            self._working_path.resolve()
            # Open from its local copy, which the folder no longer needs.
            in (working.resolve(), self._mirror_path(dest).resolve())
        )
        placed = False
        generation = self._generation
        # The open project, when its file is not in its place any more: nothing else has it then.
        unplaced = tmp.with_suffix(".open")
        backups: list[Path] = []
        # Where files without an intact project are kept.
        damaged: list[Path] = []
        self.replaced_backups = ()
        try:
            if replaces_open:
                if self.back_up_replaced and not self.file_in_place:
                    self._store_open_edits()
                    self._remove_project_file(unplaced)
                    self.copy_to(unplaced)
                    self._keep_replaced(unplaced, dest, backups, damaged)
                self.being_replaced = self.back_up_replaced is not None
                try:
                    self._teardown_current()
                finally:
                    self.being_replaced = False
            generation = self._generation
            self._keep_replaced(dest, dest, backups, damaged, network=working != dest)
            self._make_room(dest)
            if working.is_file():
                _keep_file(working, kept)
            os.replace(tmp, working)
            placed = True
            # Move away the journal a crash left for the replaced project, so SQLite can't replay
            # it into the imported file on open (see _copy_atomic).
            if journal.exists():
                os.replace(journal, f"{kept}-journal")
            self._log.debug("new project file in place", working=str(working))
            self.open(dest, password, placed=True)
        except Exception:
            if placed:
                self._undo_import(
                    working, kept, report, opened=self._generation != generation
                )
            else:
                kept.unlink(missing_ok=True)
            for path in damaged:
                self._remove_project_file(path)
            if before is not None and not self.is_open:
                self._reopen(before, before_password, report=report)
                self._update_results = update_results
                if not self.is_open:
                    # Its file was gone, so only the backup still has it.
                    self._tell_replaced(dest, backups, [])
            raise
        finally:
            self._remove_project_file(unplaced)
        if report is not None:
            report.installed = True
        self._remove_project_file(kept)
        self.replaced_backups = tuple(backups)
        self._tell_replaced(dest, backups, damaged)

    def _keep_replaced(
        self,
        file: Path,
        dest: Path,
        backups: list[Path],
        damaged: list[Path],
        *,
        network: bool = False,
    ) -> None:
        """Before another project replaces the project file ``dest``: save the project in ``file``,
        what is in it, as a backup, added to ``backups``. Without an intact project ``file`` gets a second
        name beside ``dest`` instead, added to ``damaged``. ``network``: ``file`` is on a drive
        SQLite cannot use."""
        if self.back_up_replaced is None or not file.is_file():
            return
        if file.stat().st_size == 0:
            return  # Nothing is lost.
        backup = self.back_up_replaced(file, dest, network)
        if backup is not None:
            backups.append(backup)
            return
        aside = damaged_name(dest, datetime.datetime.now(datetime.UTC))
        damaged.append(aside)
        _keep_file(file, aside)
        journal = Path(f"{file}-journal")
        if journal.is_file():
            shutil.copy2(journal, f"{aside}-journal")

    def _tell_replaced(
        self, dest: Path, backups: list[Path], damaged: list[Path]
    ) -> None:
        """Tell where the project that was in the file ``dest`` can be found."""
        menu = f'"{APP_S.MENU_FILE} > {BACKUP_S.MENU}"'
        for backup in backups:
            text = BACKUP_S.REPLACED_KEPT.format(name=dest.name, menu=menu, path=backup)
            self._notices.append(("success", text))
        for kept in damaged:
            self._log.warning(
                "a file without an intact project was replaced",
                path=str(dest),
                kept=str(kept),
                shown=True,
            )
            text = BACKUP_S.REPLACED_MOVED.format(name=dest.name, path=kept)
            self._notices.append(("warning", text))

    def _undo_import(
        self, working: Path, kept: Path, report: ImportReport | None, *, opened: bool
    ) -> None:
        """Put the file ``kept`` (None was there without it) back in the place of the import at
        ``working``, which could not be opened, or was only in part (``opened``)."""
        replaced = kept.exists()
        try:
            if opened and self._working_path == working:
                self.close(write_back=False)
            Path(f"{working}-journal").unlink(missing_ok=True)
            if kept.exists():
                os.replace(kept, working)
            else:
                working.unlink(missing_ok=True)
            kept_journal = Path(f"{kept}-journal")
            if kept_journal.exists():
                os.replace(kept_journal, f"{working}-journal")
        except Exception as e:
            shown = {}
            if report is not None:
                shown = {"shown": True}
                files = kept, Path(f"{kept}-journal")
                report.kept = [file for file in files if file.exists()]
                if not replaced and working.exists():
                    report.unfinished = working
            self._log.error(
                "could not put back the file that was replaced",
                path=str(working),
                kept=str(kept) if kept.exists() else "",
                error=f"{type(e).__name__}: {e}",
                **shown,
            )

    def _reopen(
        self,
        path: Path,
        password: str | None,
        *,
        placed: bool = False,
        report: ImportReport | None = None,
    ) -> None:
        """Open the project again that was closed for one which could not take its place."""
        try:
            self.open(path, password, placed=placed)
        except Exception as e:
            shown = {}
            if report is not None:
                shown = {"shown": True}
                report.not_reopened = path
            self._log.error(
                "could not open the previous project again",
                path=str(path),
                error=f"{type(e).__name__}: {e}",
                **shown,
            )

    @staticmethod
    def is_ga_export(path: Path) -> bool:
        """Whether ``path`` is an ETS group-address export (routed to import_ga_export)."""
        return _is_ga_export(path)

    def import_ga_export(
        self,
        source: Path,
        dest: Path,
        *,
        encoding: str | None = None,
        cancel: threading.Event | None = None,
        committing: Callable[[], None] | None = None,
    ) -> NewGaProject:
        """Import a GA export (XML or CSV) into a new project at ``dest`` and open it. Returns
        how many addresses were taken over and which were not (see the core).

        A GA export carries only the group-address tree (no devices, topology or product
        data), so there is no catalog ingest and no password - unlike import_knxproj. The
        build goes into a sibling temp file and is atomically swapped into place, so the
        currently-open project keeps reading until the import is complete. ``encoding`` works as
        in :meth:`import_group_addresses`, ``cancel`` and ``committing`` as in
        :meth:`import_knxproj`."""
        code_page = checked_code_page(encoding) if encoding else None
        dest = with_ending(dest, ".xknx")
        dest = self._as_opened(dest)
        _keep_source(source, dest)
        working = self._mirror_path(dest) if self._needs_mirror(dest) else dest
        with self.switching_project():
            self._log.debug("importing ga export", source=str(source), dest=str(dest))
            tmp = working.with_name(f"{working.name}.import-{os.getpid()}.tmp")
            try:
                # Name the project after the user-chosen dest, not the temp file we build into.
                check_cancelled(cancel)
                with explaining_csv():
                    made = _import_ga_export(
                        source,
                        tmp,
                        project_name=dest.stem,
                        range_names=self._svc.range_names(),
                        headings=csv_headings(),
                        encoding=code_page,
                        assumed_encoding=assumed_code_page(),
                    )
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                self._place_project(tmp, working, dest, None)
            finally:
                Path(tmp).unlink(missing_ok=True)
            self._remove_leftovers(working)
        self._log.info("ga export imported", source=str(source), path=str(dest))
        self._log_left_out(source, made)
        return made

    def _log_left_out(self, source: Path, result: GaExport | NewGaProject) -> None:
        """The result dialog names the first of what was left out, the log has all of it."""
        if result.invalid:
            self._log.warning(
                "group addresses left out, as they are not valid",
                file=source.name,
                addresses=", ".join(result.invalid),
                shown=True,
            )
        if result.swallowed:
            self._log.warning(
                "group addresses left out, as a quotation mark is missing or in the wrong place",
                file=source.name,
                addresses=", ".join(result.swallowed),
                shown=True,
            )
        if result.left_out:
            self._log.warning(
                "columns left out",
                file=source.name,
                columns=", ".join(result.left_out),
                shown=True,
            )
        if result.unknown_types:
            self._log.warning(
                "data types left out, as they are not valid",
                file=source.name,
                data_types=", ".join(result.unknown_types),
                shown=True,
            )

    def export_ga_export(
        self, dest: Path, cleaned: "list[CleanedText] | None" = None
    ) -> int:
        """Write the open project's group-address tree to ``dest`` as a ga-export .xml.

        Reads the open project, whatever is at the place of its file by now. Returns the number of
        addresses written; the texts written without control characters are added to
        ``cleaned``."""
        dest = with_ending(dest, ".xml")
        if self._pid is None:
            raise RuntimeError("no project open")
        with self._io_lock:
            count = _write_ga_export(self._svc.connection(self._pid), dest, cleaned)
        self._log.info("ga export written", path=str(dest), addresses=count)
        return count

    def export_ga_csv(
        self, dest: Path, *, layout: str, separator: str, header: bool
    ) -> GaCsvExport:
        """Write the open project's group-address tree to ``dest`` as CSV (see
        :func:`write_ga_csv`), read as in :meth:`export_ga_export`. Returns the number of
        addresses written, and of the addresses and groups that lost characters."""
        dest = with_ending(dest, ".csv")
        if self._pid is None:
            raise RuntimeError("no project open")
        with self._io_lock:
            written = _write_ga_csv(
                self._svc.connection(self._pid),
                dest,
                layout=layout,
                separator=separator,
                header=header,
            )
        self._log.info("ga csv written", path=str(dest), addresses=written.addresses)
        if written.lossy_addresses or written.lossy_groups:
            # The caller tells the user.
            self._log.warning(
                LOSSY_GA_CSV,
                path=str(dest),
                addresses=written.lossy_addresses,
                groups=written.lossy_groups,
                shown="toast",
            )
        return written

    def close(self, *, write_back: bool = True) -> None:
        """Close the open project. ``write_back`` False: its local copy is not written to the
        network drive, as after a failed open, where the copy may be damaged."""
        if self._pid is not None:
            with self.switching_project():
                # Teardown writes the local working file back to a network home (if mirroring).
                self._teardown_current(write_back=write_back)
                self._opened_history = _History({}, {})
                self._log.info("project closed")

    def keys_lost_by(self, source: Path, password: str | None) -> list[DeviceWithKey]:
        """The devices downloaded with KNX Secure whose key the project would not have after
        :meth:`replace_with` with the same arguments, as ``source`` does not have the device; in
        the order of their addresses. Then the scanned certificates it would not have."""
        if self._pid is None:
            return []
        with self._io_lock:
            return self._with_keys(self._svc.keys_lost_by(self._pid, source, password))

    def readable_keys_lost_by(
        self, source: Path, password: str | None
    ) -> tuple[list[DeviceWithKey], bool]:
        """:meth:`keys_lost_by` of an open project that is damaged, as far as its keys can be read,
        and whether all of them can."""
        if self._pid is None:
            return [], True
        lost: list[DeviceWithKey] = []
        try:
            lost = self.keys_lost_by(source, password)
            with self._io_lock:
                return lost, self._svc.devices_intact(self._pid)
        except Exception as e:
            if not _from_damage(e):
                raise
            return lost, False

    def _with_keys(self, lost: Collection[LostKey]) -> list[DeviceWithKey]:
        if not lost:
            return []
        devices = {d.node_id: d for d in (*self.devices, *self.unloaded_devices)}
        found: list[DeviceWithKey] = []
        for key in lost:
            node_id = None if key.id_reused else key.device_id
            device = devices.get(node_id) if node_id is not None else None
            address = (device.individual_address if device else None) or ""
            name = (device.name or device.product_name if device else None) or key.name
            found.append(
                DeviceWithKey(key.device_id, address, name, _serial(key), key.id_reused)
            )
        return sorted(
            found, key=lambda d: (d.is_certificate, address_order(d.individual_address))
        )

    def replace_with(
        self,
        source: Path,
        password: str | None,
        without_keys: Collection[DeviceWithKey] = (),
    ) -> tuple[int, ...]:
        """Replace the open project by the project file ``source`` (a restored backup) at the
        same location, and open it: with ``password`` when it is protected (raises
        ``ProjectPasswordRequired``/``InvalidProjectPassword`` before anything changes). When
        ``source`` cannot be written there, the project as it was is opened again. The selected
        device stays selected when it is the same one there.

        What was loaded into the devices since goes into ``source`` first, with their KNX Secure
        keys and serial numbers (see ``carry_loaded_state`` of the core service); when that fails,
        the project as it was is opened again too. A ``source`` without a password gets the open
        project's when it is given a key. A key that would be lost and is not one of
        ``without_keys`` raises :class:`KeysLost`, with the project open as it was: a download cut
        off by the closing notes the key it had sent. Returns the devices that hold something other than the project says now
        and need a download for it."""
        return self._replace(source, password, without_keys)[0]

    def replace_damaged_with(
        self,
        source: Path,
        password: str | None,
        without_keys: Collection[DeviceWithKey] | None = (),
    ) -> tuple[tuple[int, ...], Path]:
        """:meth:`replace_with` for an open project whose file is damaged (see
        :meth:`file_damaged`). That file is kept under another name, for a project on a network
        drive its local copy; it is back in its place when ``source`` cannot be put there or opened.
        ``without_keys`` None: without any key that ``source`` lacks, also when the keys the devices
        hold cannot be read, or not all of them.

        Returns the devices that need a download as far as the damaged file tells, and where that is
        kept."""
        devices, kept = self._replace(source, password, without_keys, damaged=True)
        assert kept is not None
        return devices, kept

    def _carry_from_damaged(
        self, pid: str, source: Path, password: str | None, *, without_keys: bool
    ) -> Carried:
        """Take over what can still be read from the open project, which is damaged. The keys have to
        be among it, unless ``without_keys``."""
        try:
            return self._svc.carry_loaded_state(pid, source, password)
        except Exception as e:
            if not _from_damage(e):
                raise
            self._log.warning(
                "what the devices hold could not be read from the damaged project",
                error=type(e).__name__,
            )
        try:
            return self._svc.carry_keys_only(pid, source, password)
        except Exception as e:
            if not without_keys or not _from_damage(e):
                raise
            self._log.warning(
                "the keys could not be read from the damaged project",
                error=type(e).__name__,
            )
        return Carried({}, frozenset())

    def _copy_aside(self, home: Path) -> Path:
        """Write the open project, which is damaged and whose own file is not in its place any more,
        to a file beside ``home``."""
        kept = damaged_name(home, datetime.datetime.now(datetime.UTC))
        try:
            self.copy_to(kept)
        except Exception:
            kept.unlink(missing_ok=True)
            raise
        return kept

    def _put_back(self, kept: Path, working: Path) -> None:
        """Put the damaged file ``kept`` back in the place of ``working``."""
        try:
            try:
                os.replace(kept, working)
            except OSError:
                # A local copy can be kept on the network drive.
                copy_atomic(kept, working)
                kept.unlink()
        except OSError as e:
            self._log.error(
                "could not put back the damaged project file",
                path=str(working),
                kept=str(kept),
                error=f"{type(e).__name__}: {e}",
            )

    def _replace(
        self,
        source: Path,
        password: str | None,
        without_keys: Collection[DeviceWithKey] | None,
        *,
        damaged: bool = False,
    ) -> tuple[tuple[int, ...], Path | None]:
        if self._pid is None or self._path is None or self._working_path is None:
            raise ValueError("no project is open")
        check_project_password(source, password)
        home, working = self._path, self._working_path
        password_before = self.project_password
        update_results = self._update_results
        pid = self._pid
        carried: list[Carried] = []
        failed: list[Exception] = []
        confirmed = {(d.node_id, d.serial_number) for d in without_keys or ()}
        lost: list[LostKey] = []
        in_place = self.file_in_place
        # Where the damaged file is kept. Before the project is closed when nothing reads it then.
        kept = self._copy_aside(home) if damaged and not in_place else None

        def move_away() -> None:
            nonlocal kept
            if kept is None:
                kept = move_aside(working, datetime.datetime.now(datetime.UTC))

        def carry() -> None:
            try:
                carried.append(
                    self._carry_from_damaged(
                        pid, source, password, without_keys=without_keys is None
                    )
                    if damaged
                    else self._svc.carry_loaded_state(pid, source, password)
                )
                if without_keys is not None:
                    lost.extend(
                        key
                        for key in carried[0].lost_keys
                        if (key.device_id, _serial(key)) not in confirmed
                    )
                if lost:
                    raise KeysLost([])
            except Exception as e:
                # The listeners have been told that the project closes, so it closes first.
                failed.append(e)

        def open_restored() -> None:
            protected = carried[0].protected
            self.open(home, password_before if protected else password, placed=True)
            if self._working_path is not None and is_newer(self._working_path):
                self._notices.append(("warning", S.NEWER_BACKUP))

        with self.switching_project():
            # What tells whether it is the same one can be damaged.
            selected = None if damaged else self._selected_node_id
            identity = self._device_identity(selected)
            self._teardown_current(write_back=False, before_close=carry)
            try:
                if failed:
                    raise failed[0]
                if working == home and damaged:
                    self._copy_atomic(source, working, before_replace=move_away)
                elif working == home:
                    self._copy_atomic(source, working)
                else:
                    copy = self._local_copy(home, working)
                    if damaged and kept is None:
                        kept = copy.keep_damaged()
                    copy.replace(source)
                if damaged:
                    # No backup has the state before, so it returns when this one does not open.
                    open_restored()
            except Exception:
                if damaged:
                    if self.is_open:
                        self.close(write_back=False)
                    if kept is not None and in_place:
                        self._put_back(kept, working)
                    self._reopen(home, password_before, placed=True)
                else:
                    self.open(home, password_before, placed=True)
                self._update_results = update_results
                self._select_same_device(selected, identity)
                if lost:
                    # Named with the devices as they are now.
                    raise KeysLost(self._with_keys(carried[0].lost_keys)) from None
                raise
            if not damaged:
                open_restored()
            self._select_same_device(selected, identity)
            devices = self._needing_download(carried[0])
        self._log.info(
            "project replaced",
            path=str(home),
            source=str(source),
            devices_to_download=len(devices),
            **({"damaged_file_kept": str(kept)} if kept else {}),
        )
        return devices, kept

    def _needing_download(self, carried: Carried) -> tuple[int, ...]:
        """The devices whose loaded state changed with ``carried`` and that need a download now:
        one with another filter table only when that is not the table the project has."""
        tables = carried.tables & self.couplers_needing_download()
        return tuple(
            node_id
            for node_id in self.pending_downloads()
            if node_id in carried.parts or node_id in tables
        )

    def _device_identity(self, node_id: int | None) -> tuple[str | None, ...] | None:
        """What tells, together with its node id, whether a device is the same one in another
        state of the project: the id of a device whose adding was undone is given again. None
        without such a device."""
        device = self.find_device_by_node_id(node_id) if node_id is not None else None
        if device is None:
            return None
        info = self.get_device_info(device.node_id)
        return (
            device.individual_address,
            device.app.id if device.app else None,
            info.product_ref_id if info is not None else None,
        )

    def _select_same_device(
        self, node_id: int | None, identity: tuple[str | None, ...] | None
    ) -> None:
        """Select the device ``node_id`` when it still has ``identity`` (see
        :meth:`_device_identity`)."""
        if (
            node_id is not None
            and identity is not None
            and self._device_identity(node_id) == identity
        ):
            self.selected_device = self.find_device_by_node_id(node_id)
