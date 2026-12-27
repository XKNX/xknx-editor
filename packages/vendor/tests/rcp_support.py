from __future__ import annotations

import struct
import zlib


def _section(archive: bytes) -> bytes:
    return b"RCPX" + struct.pack("<I", len(archive)) + archive


def _local_entry(
    payload: bytes, method: int = 8, name: bytes = b"rcpblob.tmp"
) -> bytes:
    data = zlib.compress(payload)[2:-4] if method == 8 else payload
    header = struct.pack(
        "<4sHHHHHIIIHH",
        b"PK\x03\x04",
        20,
        0,
        method,
        0,
        0,
        zlib.crc32(payload),
        len(data),
        len(payload),
        len(name),
        0,
    )
    return header + name + data
