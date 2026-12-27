"""Bounded extraction of product files from folders, ZIPs and installer cabinets."""

from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path, PureWindowsPath

from .blob import RcpError

MAX_INPUT = 256 << 20
MAX_EXPANDED = 512 << 20
MAX_FILES = 8192
_PRODUCT = re.compile(
    r"PDB_(?:6136|6936)_(?:30M|100M|100C)(?:_10[12])?(?:\.resources)?\.dll\d*", re.I
)


def wanted(name: str) -> bool:
    name = PureWindowsPath(name).name
    return bool(_PRODUCT.fullmatch(name)) or bool(
        re.fullmatch(r"SystemResources\.[a-zA-Z]+\.xml", name)
    )


def _zero_string(data: bytes, offset: int) -> tuple[str, int]:
    end = data.find(b"\0", offset, offset + 4097)
    if end < 0:
        raise RcpError("Unterminated cabinet filename")
    return data[offset:end].decode("utf-8", errors="strict"), end + 1


def _checksum(data: bytes) -> int:
    result = 0
    whole = len(data) & ~3
    for (word,) in struct.iter_unpack("<I", data[:whole]):
        result ^= word
    for byte in data[whole:]:
        result = result ^ (byte << (8 * (len(data) - whole - 1)))
        whole += 1
    return result


def _wanted_file(name: str, size: int) -> bool:
    return wanted(name)


def cabinet_files(
    data: bytes, select: Callable[[str, int], bool] = _wanted_file
) -> Iterator[tuple[str, bytes]]:
    """Extract the files ``select`` takes by name and size from uncompressed or MSZIP
    cabinet folders."""
    if len(data) < 36:
        raise RcpError("Truncated cabinet")
    signature, r1, size, r2, files_at, r3, minor, major, folders, count, flags, _, _ = (
        struct.unpack_from("<4sIIIIIBBHHHHH", data)
    )
    if signature != b"MSCF" or r1 or r2 or r3 or (major, minor) != (1, 3):
        raise RcpError("Invalid cabinet header")
    if (
        not 36 <= size <= len(data) <= MAX_INPUT
        or count > MAX_FILES
        or folders > MAX_FILES
    ):
        raise RcpError("Cabinet size or entry count limit exceeded")
    if size < len(data):
        data = data[:size]
    offset = 36
    folder_reserve = block_reserve = 0
    if flags & 4:
        if offset + 4 > len(data):
            raise RcpError("Truncated cabinet reserve header")
        header_reserve, folder_reserve, block_reserve = struct.unpack_from(
            "<HBB", data, offset
        )
        offset += 4 + header_reserve
    for flag in (1, 2):
        if flags & flag:
            _, offset = _zero_string(data, offset)
            _, offset = _zero_string(data, offset)
    folder_info: list[tuple[int, int, int]] = []
    for _ in range(folders):
        if offset + 8 + folder_reserve > len(data):
            raise RcpError("Truncated cabinet folder")
        folder_info.append(struct.unpack_from("<IHH", data, offset))
        offset += 8 + folder_reserve
    files: dict[int, list[tuple[str, int, int]]] = {}
    offset = files_at
    expanded = 0
    for _ in range(count):
        if offset + 16 > len(data):
            raise RcpError("Truncated cabinet file")
        length, start, folder, _, _, _ = struct.unpack_from("<IIHHHH", data, offset)
        name, offset = _zero_string(data, offset + 16)
        if select(name, length):
            if folder >= len(folder_info):
                raise RcpError("Product file spans multiple cabinets")
            if start + length > MAX_EXPANDED:
                raise RcpError("Cabinet expansion limit exceeded")
            files.setdefault(folder, []).append((name, start, length))
    for folder, entries in files.items():
        offset, blocks, compression = folder_info[folder]
        if compression not in (0, 1):
            raise RcpError(f"Unsupported product cabinet compression {compression}")
        # Decompressed as far as the files need, keeping only what they still need.
        pending = sorted(entries, key=lambda entry: entry[1] + entry[2])
        output = bytearray()
        base = 0
        keep = min(start for _, start, _ in pending)
        window = b""
        read = 0
        while True:
            while pending and pending[0][1] + pending[0][2] <= base + len(output):
                name, start, length = pending.pop(0)
                yield name, bytes(output[start - base : start - base + length])
                keep = min((start for _, start, _ in pending), default=keep)
            if not pending:
                break
            if read == blocks:
                raise RcpError("Truncated cabinet product file")
            read += 1
            drop = min(keep - base, len(output))
            if drop > 0:
                del output[:drop]
                base += drop
            if offset + 8 + block_reserve > len(data):
                raise RcpError("Truncated cabinet data block")
            checksum, packed, unpacked = struct.unpack_from("<IHH", data, offset)
            end = offset + 8 + block_reserve + packed
            if end > len(data) or unpacked > 32768:
                raise RcpError("Invalid cabinet data block length")
            if (
                checksum
                and _checksum(data[offset + 8 : end])
                ^ _checksum(data[offset + 4 : offset + 8])
                != checksum
            ):
                raise RcpError("Cabinet data checksum mismatch")
            block = data[offset + 8 + block_reserve : end]
            if compression == 1:
                if not block.startswith(b"CK"):
                    raise RcpError("Invalid MSZIP block")
                inflater = zlib.decompressobj(-15, zdict=window)
                try:
                    block = inflater.decompress(block[2:], 32769)
                except zlib.error as exc:
                    raise RcpError(f"Invalid MSZIP stream: {exc}") from exc
                if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
                    raise RcpError("Invalid MSZIP stream length")
            if len(block) != unpacked:
                raise RcpError("Cabinet uncompressed length mismatch")
            expanded += len(block)
            if expanded > MAX_EXPANDED:
                raise RcpError("Cabinet expansion limit exceeded")
            window = (window + block)[-32768:]
            output.extend(block)
            offset = end


def _wise(data: bytes) -> Iterator[tuple[str, bytes]]:
    if len(data) < 64:
        raise RcpError("Truncated installer")
    pe = int.from_bytes(data[60:64], "little")
    if data[pe : pe + 4] != b"PE\0\0" or pe + 24 > len(data):
        raise RcpError("Invalid installer header")
    count = int.from_bytes(data[pe + 6 : pe + 8], "little")
    offset = pe + 24 + int.from_bytes(data[pe + 20 : pe + 22], "little")
    if count > 96 or offset + 40 * count > len(data):
        raise RcpError("Invalid installer section table")
    found = False
    for index in range(count):
        row = offset + 40 * index
        if data[row : row + 8].rstrip(b"\0") != b".WISE":
            continue
        size, start = struct.unpack_from("<II", data, row + 16)
        if start + size > len(data):
            raise RcpError("Truncated installer section")
        section = data[start : start + size]
        position = 0
        while (position := section.find(b"MSCF\0\0\0\0", position)) >= 0:
            if position + 36 > len(section):
                raise RcpError("Truncated embedded cabinet")
            length = struct.unpack_from("<I", section, position + 8)[0]
            if length < 36 or position + length > len(section):
                raise RcpError("Invalid embedded cabinet length")
            found = True
            yield from cabinet_files(section[position : position + length])
            position += length
    if not found:
        raise RcpError("Installer contains no supported product cabinets")


def extract_files(
    data: bytes, name: str, *, depth: int = 0
) -> Iterator[tuple[str, bytes]]:
    """Read archive data without loading code or writing archive paths to disk."""
    if len(data) > MAX_INPUT or depth > 3:
        raise RcpError("Product archive size or nesting limit exceeded")
    if wanted(name):
        yield name, data
    elif data.startswith(b"PK\x03\x04"):
        from xknxeditor.prod.vd.archive import read_entry

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if (
                    len(infos) > MAX_FILES
                    or sum(i.file_size for i in infos) > MAX_EXPANDED
                ):
                    raise RcpError("Product archive expansion limit exceeded")
                for info in infos:
                    if info.is_dir():
                        continue
                    if wanted(info.filename) or Path(info.filename).suffix.lower() in (
                        ".zip",
                        ".exe",
                        ".cab",
                    ):
                        if info.file_size > MAX_INPUT:
                            raise RcpError("Product archive entry is too large")
                        yield from extract_files(
                            read_entry(archive, info), info.filename, depth=depth + 1
                        )
        except (
            zipfile.BadZipFile,
            RuntimeError,
            NotImplementedError,
            zlib.error,
        ) as exc:
            raise RcpError(f"Invalid product archive: {exc}") from exc
    elif data.startswith(b"MSCF"):
        yield from cabinet_files(data)
    elif data.startswith(b"MZ"):
        yield from _wise(data)
    else:
        raise RcpError(
            "Choose product DLL files, a tool folder, ZIP or supported installer"
        )


def import_files(paths: tuple[Path, ...]) -> dict[str, bytes]:
    """Collect selected user files with content deduplication and a total size bound."""
    import hashlib

    result: dict[str, bytes] = {}
    total = 0
    seen = 0
    for path in paths:
        candidates = path.rglob("*") if path.is_dir() else (path,)
        for candidate in candidates:
            seen += 1
            if seen > MAX_FILES:
                raise RcpError("Product folder file count limit exceeded")
            if path.is_dir() and (
                not candidate.is_file() or not wanted(candidate.name)
            ):
                continue
            try:
                if candidate.stat().st_size > MAX_INPUT:
                    raise RcpError("Product input is too large")
                data = candidate.read_bytes()
            except OSError as exc:
                raise RcpError(f"Cannot read product input: {exc}") from exc
            for _, payload in extract_files(data, candidate.name):
                key = hashlib.sha256(payload).hexdigest()
                if key not in result:
                    total += len(payload)
                    if total > MAX_EXPANDED:
                        raise RcpError("Product input total size limit exceeded")
                    result[key] = payload
    if not result:
        raise RcpError("No RCP product files found")
    return result
