"""Writing a file as a whole: it gets its new content completely, or stays as it was."""

from __future__ import annotations

import contextlib
import ctypes
import os
import secrets
import shutil
import stat
import sys
from collections.abc import Generator
from pathlib import Path

# ReplaceFileW: what cannot be taken over from the old file is no error.
_REPLACEFILE_IGNORE_MERGE_ERRORS = 0x2


@contextlib.contextmanager
def whole_file(path: str | Path) -> Generator[Path]:
    """A file next to ``path`` to write to, moved to ``path`` when the block ends. When it raises,
    the new file is removed and an existing one stays as it was.

    An existing file keeps its permissions; meanwhile only this user can read the new one. One
    that cannot be written to (write-protected, or locked by another program) is refused with an
    ``OSError`` that names ``path``."""
    # Behind a link its target is written, as the link itself would be replaced.
    dest = Path(os.path.realpath(path) if os.path.islink(path) else path)
    try:
        existing = dest.stat()
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if not stat.S_ISREG(existing.st_mode):
            # A device or a pipe has no content to keep and must not be replaced; a folder is
            # refused when it is written to.
            yield dest
            return
        # Opened for writing without changing it: replacing it would need no right to write to it.
        with dest.open("ab"):
            pass
    # A short name of its own: the one of ``dest`` may be as long as a name can be.
    partial = dest.with_name(f".{secrets.token_hex(8)}.part")
    try:
        mode = 0o666 if existing is None else 0o600
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode))
        yield partial
        if existing is None:
            os.replace(partial, dest)
        elif sys.platform == "win32":
            _replace_on_windows(partial, dest)
        else:
            _take_permissions(partial, dest, existing)
            os.replace(partial, dest)
    except OSError as exc:
        if exc.errno is None or str(exc.filename) != str(partial):
            raise
        # The user knows the file by the name they chose.
        raise OSError(exc.errno, exc.strerror, str(path)) from exc
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def _replace_on_windows(partial: Path, dest: Path) -> None:
    """Move ``partial`` to ``dest``, which keeps its access list: a file moved over it would get
    the one of the folder."""
    if sys.platform == "win32":
        replaced = ctypes.windll.kernel32.ReplaceFileW(
            str(dest), str(partial), None, _REPLACEFILE_IGNORE_MERGE_ERRORS, None, None
        )
        if replaced:
            return
    # Refused, e.g. by some network drives. The new file still has its own name then.
    os.replace(partial, dest)


def _take_permissions(partial: Path, dest: Path, existing: os.stat_result) -> None:
    """Give ``partial`` the permissions of ``dest``, and its owner and group where allowed. A file
    system without permissions refuses this, which leaves the file readable for this user."""
    mode = stat.S_IMODE(existing.st_mode)
    if sys.platform != "win32":
        with contextlib.suppress(OSError):
            os.chown(partial, existing.st_uid, -1)
        try:
            os.chown(partial, -1, existing.st_gid)
        except OSError:
            # Another group than before: it gets what everyone has.
            mode = mode & ~0o070 | (mode & 0o007) << 3
    with contextlib.suppress(OSError):
        # Also the access lists of Linux. The times are those of a new file.
        shutil.copystat(dest, partial)
        os.utime(partial)
    with contextlib.suppress(OSError):
        partial.chmod(mode)


def write_whole(path: str | Path, data: bytes) -> None:
    """Write ``data`` to ``path`` as a whole, see :func:`whole_file`."""
    with whole_file(path) as partial:
        partial.write_bytes(data)


def write_whole_text(
    path: str | Path, text: str, *, encoding: str = "utf-8", newline: str | None = None
) -> None:
    """Write ``text`` to ``path`` as a whole, see :func:`whole_file`; ``encoding`` and
    ``newline`` as for ``Path.write_text``."""
    with whole_file(path) as partial:
        partial.write_text(text, encoding=encoding, newline=newline)
