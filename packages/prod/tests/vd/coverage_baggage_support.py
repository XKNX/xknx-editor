from __future__ import annotations

import io
import struct
import zipfile
from typing import Any


def _zip(*entries: tuple[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, content in entries:
            info = zipfile.ZipInfo(name, (2015, 7, 3, 4, 5, 6))
            zf.writestr(info, content)
    return buffer.getvalue()


def program_file(version: tuple[int, int, int, int]) -> bytes:
    """A program file with a version resource."""
    ms = (version[0] << 16) | version[1]
    ls = (version[2] << 16) | version[3]
    info = "VS_VERSION_INFO".encode("utf-16-le") + b"\0\0\0\0"
    fixed = b"\xbd\x04\xef\xfe" + struct.pack("<III", 0x10000, ms, ls)
    return b"MZ" + bytes(100) + info + fixed + bytes(20)


def _bag(ident: int, folder: str | None, name: str, **kw: Any) -> dict[str, Any]:
    return {
        "ID": ident,
        "MANUFACTURERID": kw.get("manufacturer", 131),
        "LOCALFILEDIR": folder,
        "LOCALFILENAME": name,
        "LOCALFILEATTRIBUTES": kw.get("attributes"),
        "LOCALFILETIME": kw.get("time"),
        "LOCALFILEVERSIONHI": kw.get("hi"),
        "LOCALFILEVERSIONLO": kw.get("lo"),
        "COMPRESSION": kw.get("compression"),
        "DATA": kw.get("data"),
    }


def _zip_extra(extra: bytes, when: tuple[int, ...] = (2015, 1, 3, 4, 5, 6)) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        info = zipfile.ZipInfo("f.txt", when)  # type: ignore[arg-type]
        info.extra = extra
        zf.writestr(info, b"zip")
    return buffer.getvalue()
