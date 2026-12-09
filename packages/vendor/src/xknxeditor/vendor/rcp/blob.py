"""Unpack the ``SystemBDownload`` binary data the RCP tool stores for a panel in ETS.

The data is a sequence of sections, each a four-letter tag and a little-endian 32-bit length:
``RCPX`` holds a ZIP archive with one entry, ``rcpblob.tmp``, the tool's project (a .NET
``BinaryFormatter`` stream); ``SYSB`` the compiled download image. Only the project is read.
"""

from __future__ import annotations

import io
import struct
import zipfile
import zlib

__all__ = ["MAX_PROJECT_SIZE", "RcpError", "project_stream", "sections"]

# The tool writes its project into a 32 MiB buffer; more is not an RCP project.
MAX_PROJECT_SIZE = 64 * 1024 * 1024
_ENTRY = "rcpblob.tmp"
_LOCAL_HEADER = struct.Struct("<4sHHHHHIIIHH")


class RcpError(ValueError):
    """The data is not a readable RCP configuration."""


def sections(data: bytes) -> dict[str, bytes]:
    """The tagged sections of ``SystemBDownload`` data, by tag."""
    found: dict[str, bytes] = {}
    position = 0
    while position + 8 <= len(data):
        tag = data[position : position + 4]
        (length,) = struct.unpack_from("<I", data, position + 4)
        start = position + 8
        if not tag.isalpha() or start + length > len(data):
            break
        found.setdefault(tag.decode("ascii"), data[start : start + length])
        position = start + length
    if "RCPX" not in found:
        raise RcpError("Not a Busch-Jaeger RCP configuration")
    return found


def project_stream(data: bytes) -> bytes:
    """The RCP tool's project (the ``BinaryFormatter`` stream) in ``SystemBDownload`` data."""
    archive = sections(data)["RCPX"]
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            info = package.getinfo(_ENTRY)
            if info.file_size > MAX_PROJECT_SIZE:
                raise RcpError("RCP project is too large")
            return package.read(info)
    except (zipfile.BadZipFile, KeyError, EOFError, zlib.error):
        return _local_entry(archive)


def _local_entry(archive: bytes) -> bytes:
    """The project from the archive's first local entry, for an archive whose central
    directory is missing or damaged."""
    if len(archive) < _LOCAL_HEADER.size:
        raise RcpError("RCP project archive is damaged")
    (
        signature,
        _version,
        flags,
        method,
        _time,
        _date,
        _crc,
        compressed,
        size,
        name_length,
        extra_length,
    ) = _LOCAL_HEADER.unpack_from(archive)
    start = _LOCAL_HEADER.size
    name = archive[start : start + name_length]
    if signature != b"PK\x03\x04" or name != _ENTRY.encode() or flags & 1:
        raise RcpError("RCP project archive is damaged")
    start += name_length + extra_length
    payload = archive[start : start + compressed] if compressed else archive[start:]
    if method == 0:
        return payload[:size] if size else payload
    if method != 8:
        raise RcpError("RCP project archive uses an unknown compression")
    inflater = zlib.decompressobj(-15)
    try:
        result = inflater.decompress(payload, MAX_PROJECT_SIZE + 1)
    except zlib.error as exc:
        raise RcpError("RCP project archive is damaged") from exc
    if len(result) > MAX_PROJECT_SIZE:
        raise RcpError("RCP project is too large")
    return result
