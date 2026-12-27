from __future__ import annotations

import struct
import zlib


def _segment(
    kind: int,
    ref: int,
    pid: int,
    address: int,
    data: bytes | None,
    mask: bytes | None = None,
    size: int | None = None,
) -> bytes:
    size = len(data if data is not None else mask or b"") if size is None else size
    flags = (1 if data is not None else 0) | (2 if mask is not None else 0)
    return (
        struct.pack("<IHHIIB", kind, ref, pid, address, size, flags)
        + (data or b"")
        + (mask or b"")
    )


def _image(
    *segments: bytes, version: int = 0x00010001, count: int | None = None
) -> bytes:
    raw = struct.pack("<Ii", version, len(segments) if count is None else count)
    raw += b"".join(segments)
    deflate = zlib.compressobj(wbits=-15)
    return deflate.compress(raw) + deflate.flush()
