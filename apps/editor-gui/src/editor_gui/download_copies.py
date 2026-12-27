"""Copies made for a download in the browser UI.

A project is downloaded as a copy, as its own file is in use, and a folder as an archive. They lie in
one temporary folder per editor, which is deleted when the editor ends. An editor that was killed
leaves its folder there; a later start removes it (:func:`remove_leftovers`).

Several editors can run at the same time, so each holds a lock on a file in its folder. The system
releases it however the editor ends, and unlike a process number it is never taken for the one of
another program, also when editors in several containers share the temporary folder."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import sys
import tempfile
import threading
import weakref
from pathlib import Path

logger = logging.getLogger(__name__)

_PREFIX = "xknx-web-"
_LOCK_FILE = ".in-use"
# Written once the lock is held: a folder without it is being made right now, could not be locked,
# or is not ours.
_MARK = b"XKNX Editor: copies made for downloads, deleted when the editor ends\n"


def _lock(fd: int, *, wait: bool) -> None:
    """Lock the open file ``fd`` until it is closed; OSError when that is not possible."""
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)


def _delete(folder: Path, fd: int) -> None:
    """Delete ``folder`` and close its lock file ``fd``. The lock file goes last: when something
    cannot be deleted, a later start still knows the folder. Windows deletes no open file."""
    try:
        for child in folder.iterdir():
            if child.name != _LOCK_FILE:
                shutil.rmtree(child, ignore_errors=True)
        left = [child.name for child in folder.iterdir() if child.name != _LOCK_FILE]
    except OSError as exc:
        logger.debug("folder of copies not deleted: %s", exc)
        return
    finally:
        os.close(fd)
    if left:
        logger.warning("copies for downloads in %s not deleted: %s", folder, left)
        return
    try:
        (folder / _LOCK_FILE).unlink(missing_ok=True)
        folder.rmdir()
    except OSError as exc:
        logger.debug("folder of copies not deleted: %s", exc)


class DownloadCopies:
    """The folder with the copies of this editor, made when the first one is needed and deleted when
    the editor ends. Thread-safe."""

    def __init__(self) -> None:
        self._making = threading.Lock()
        self._folder: Path | None = None

    def new_folder(self) -> Path:
        """An empty folder for one copy."""
        with self._making:
            if self._folder is None:
                self._folder = self._make()
        return Path(tempfile.mkdtemp(dir=self._folder))

    def _make(self) -> Path:
        folder = Path(tempfile.mkdtemp(prefix=_PREFIX))
        fd = os.open(folder / _LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        weakref.finalize(self, _delete, folder, fd)
        try:
            _lock(fd, wait=True)
            os.write(fd, _MARK)
        except OSError as exc:
            # Without the mark, no other editor takes the folder for left over.
            logger.warning("folder of copies not locked: %s", exc)
        return folder


def remove_leftovers() -> None:
    """Delete the folders editors left that ended without deleting them. One that is not certainly
    ours, or may be in use, stays."""
    try:
        folders = list(Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"))
    except OSError as exc:
        logger.debug("no look for left copies: %s", exc)
        return
    for folder in folders:
        try:
            fd = _take(folder)
        except OSError as exc:  # in use, or not to be read
            logger.debug("copies in %s stay: %s", folder, exc)
            continue
        if fd is not None:
            logger.info(
                "copies for downloads of an editor that was killed deleted: %s", folder
            )
            _delete(folder, fd)


def _take(folder: Path) -> int | None:
    """The lock file of ``folder``, open and locked, when an editor made it that no longer runs; None
    when it is not known to be ours. OSError when it is in use."""
    found = folder.lstat()
    if not stat.S_ISDIR(found.st_mode):  # a link too
        return None
    # The temporary folder may belong to every user of the computer.
    if sys.platform != "win32" and found.st_uid != os.getuid():
        return None
    file = folder / _LOCK_FILE
    if file.is_symlink():
        return None
    fd = os.open(file, os.O_RDWR)
    try:
        _lock(fd, wait=False)
        if os.read(fd, len(_MARK) + 1) == _MARK:
            return fd
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None
