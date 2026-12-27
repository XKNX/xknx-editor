"""Unpack deflated data of a product or project up to a size."""

from __future__ import annotations

import zlib

MAX_CONTENT = 64 << 20
"""The largest content of one deflated value (a device's plug-in data, a factory image) read, in
bytes; the known ones have a few megabytes."""


def inflate(data: bytes, limit: int = MAX_CONTENT) -> bytes:
    """The content of the raw deflate stream ``data``, as ``zlib.decompress(data, -15)`` gives it.
    ``zlib.error`` also when it is larger than ``limit`` bytes; no more than that is unpacked."""
    unpacker = zlib.decompressobj(-zlib.MAX_WBITS)
    content = unpacker.decompress(data, limit + 1)
    if len(content) > limit:
        raise zlib.error(f"the unpacked data has more than {limit} bytes")
    if not unpacker.eof:
        raise zlib.error("incomplete or truncated stream")
    return content
