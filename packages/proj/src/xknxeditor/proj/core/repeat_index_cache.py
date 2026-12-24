"""The repeat indexes of the programs exported last, kept for the next export.

Computing them reads the whole XML of a program (see
:func:`~xknxeditor.proj.core.knxproj_export.module_repeat_indexes`), which takes most of the
time of an export with large programs. They depend on nothing but that XML, so they are kept by
its SHA-256: another version of a program, or the same one written for another project schema, is
an entry of its own, and an entry cannot become outdated.

They are kept in memory only and packed, as a program can have thousands of module instances.
"""

from __future__ import annotations

import hashlib
import json
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable

# What all entries take together at most, packed: about two million module instances.
_MAX_BYTES = 16 * 1024 * 1024


class RepeatIndexCache:
    """Repeat indexes by the content of the program, the least recently used removed first."""

    def __init__(self, max_bytes: int = _MAX_BYTES) -> None:
        self._max_bytes = max_bytes
        self._size = 0
        self._entries: OrderedDict[bytes, bytes] = OrderedDict()
        # Exports run in threads of their own.
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        """The bytes all entries take together."""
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
            return json.loads(zlib.decompress(packed))
        indexes = compute(app_xml)
        packed = zlib.compress(json.dumps(indexes, separators=(",", ":")).encode(), 1)
        with self._lock:
            # Another export may have added it meanwhile.
            if key not in self._entries and len(packed) <= self._max_bytes:
                self._entries[key] = packed
                self._size += len(packed)
                while self._size > self._max_bytes:
                    self._size -= len(self._entries.popitem(last=False)[1])
        return indexes

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._size = 0
