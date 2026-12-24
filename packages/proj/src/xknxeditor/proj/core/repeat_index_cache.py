"""The repeat indexes of the programs exported last, kept for the next export.

Computing them reads the whole XML of a program (see
:func:`~xknxeditor.proj.core.knxproj_export.module_repeat_indexes`), which takes most of the
time of an export with large programs. They depend on nothing but that XML, so they are kept by
its SHA-256: another version of a program, or the same one written for another project schema, is
an entry of its own, and an entry cannot become outdated.

They are kept packed, as a program can have thousands of module instances: in memory, and with a
``folder`` also in a file each, so that the first export after a start need not compute them again.
A file only saves time: one that is missing, damaged or cannot be written never stops an export.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import cast

logger = logging.getLogger(__name__)

# What all entries take together at most, packed, in memory and in the folder: about two million
# module instances.
_MAX_BYTES = 16 * 1024 * 1024
# Raise it when module_repeat_indexes gives other indexes for the same program: the files an
# earlier editor version wrote are not used any more then.
CALCULATION = 1


def _unpack(packed: bytes) -> dict[str, str]:
    """The repeat indexes in ``packed``; a :class:`ValueError` when it holds none."""
    try:
        indexes: object = json.loads(zlib.decompress(packed))
    except zlib.error as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(indexes, dict) or not all(
        isinstance(index, str) for index in cast("dict[str, object]", indexes).values()
    ):
        raise ValueError("no repeat indexes")
    return cast("dict[str, str]", indexes)


class RepeatIndexCache:
    """Repeat indexes by the content of the program, the least recently used removed first."""

    def __init__(
        self, max_bytes: int = _MAX_BYTES, *, folder: Path | None = None
    ) -> None:
        # Where the entries are also kept in files; None keeps them in memory only.
        self.folder = folder
        self._max_bytes = max_bytes
        self._size = 0
        self._entries: OrderedDict[bytes, bytes] = OrderedDict()
        # Exports run in threads of their own.
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        """The bytes all entries in memory take together."""
        return self._size

    def __len__(self) -> int:
        return len(self._entries)

    def get(
        self, app_xml: bytes, compute: Callable[[bytes], dict[str, str]]
    ) -> dict[str, str]:
        """The repeat indexes of ``app_xml``, from ``compute`` when they are not kept. What
        ``compute`` raises is passed on, and nothing is kept then."""
        key = hashlib.sha256(app_xml).digest()
        with self._lock:
            packed = self._entries.get(key)
            if packed is not None:
                self._entries.move_to_end(key)
        if packed is not None:
            return _unpack(packed)
        file = (
            self.folder / f"{CALCULATION}_{key.hex()}"
            if self.folder is not None
            else None
        )
        if file is not None and (stored := _read(file)) is not None:
            packed, indexes = stored
            self._keep(key, packed)
            return indexes
        indexes = compute(app_xml)
        packed = zlib.compress(json.dumps(indexes, separators=(",", ":")).encode(), 1)
        self._keep(key, packed)
        if file is not None and len(packed) <= self._max_bytes:
            _write(file, packed)
            _remove_oldest(file.parent, self._max_bytes)
        return indexes

    def _keep(self, key: bytes, packed: bytes) -> None:
        with self._lock:
            # Another export may have added it meanwhile.
            if key not in self._entries and len(packed) <= self._max_bytes:
                self._entries[key] = packed
                self._size += len(packed)
                while self._size > self._max_bytes:
                    self._size -= len(self._entries.popitem(last=False)[1])

    def clear(self) -> None:
        """Forget the entries in memory; the files stay."""
        with self._lock:
            self._entries.clear()
            self._size = 0


def _read(file: Path) -> tuple[bytes, dict[str, str]] | None:
    """What ``file`` holds, packed and unpacked; None without a readable one."""
    try:
        packed = file.read_bytes()
        indexes = _unpack(packed)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.debug("could not read the repeat indexes in %s: %s", file.name, exc)
        return None
    with contextlib.suppress(OSError):
        os.utime(file)  # used now, see _remove_oldest
    return packed, indexes


def _write(file: Path, packed: bytes) -> None:
    """Write ``file`` aside and rename it: another editor never reads half of it."""
    partial = file.with_name(f"{file.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        partial.write_bytes(packed)
        partial.replace(file)
    except OSError as exc:
        logger.debug("could not keep the repeat indexes in %s: %s", file.name, exc)
        with contextlib.suppress(OSError):
            partial.unlink()


def _remove_oldest(folder: Path, max_bytes: int) -> None:
    """Remove the files of other calculations from ``folder``, and of the others those used
    longest ago until they take ``max_bytes`` at most."""
    found: list[tuple[float, int, Path]] = []
    try:
        for file in folder.iterdir():
            with contextlib.suppress(OSError):
                if file.name.startswith(f"{CALCULATION}_"):
                    stat = file.stat()
                    found.append((stat.st_mtime, stat.st_size, file))
                else:
                    file.unlink()
    except OSError:
        return
    size = sum(entry[1] for entry in found)
    for _used, file_size, file in sorted(found):
        if size <= max_bytes:
            return
        with contextlib.suppress(OSError):
            file.unlink()
            size -= file_size


# The cache of the exports of this process. The editor gives it a folder at its start.
repeat_index_cache = RepeatIndexCache()
