from __future__ import annotations

import struct
import zlib

from xknxeditor.prod.vd import archive as vd_archive

BS = "\\"
_PW = b"demo"  # test-only archive password for the fixtures below

_DUMP = "\r\n".join(
    [
        "EX-IM",
        "N C:" + BS + "Ets" + BS + "ets.vd_",
        "K ",
        "D 2015-02-01 10:00:00",
        "V 6.3",
        "H virtual_device",
        "-------------------------------------",
        "T 3 manufacturer",
        "C1 T3 1 4 N MANUFACTURER_ID",
        "C2 T3 3 50 Y MANUFACTURER_NAME",
        "C3 T3 1 4 Y ADDRESS_ID",
        "R 1 T 3 manufacturer",
        "1",
        "Siemens",
        "",
        "R 2 T 3 manufacturer",
        "2",
        "Gr\xfcn " + BS + "'AG" + BS + "' " + BS + BS + " x" + BS + "n2",
        "7",
        "-------------------------------------",
        "T 40 s19_block",
        "C1 T40 1 4 N BLOCK_ID",
        "C2 T40 3 255 Y BLOCK_NAME",
        "C3 T40 8 32767 Y BLOCK_DATA",
        "R 1 T 40 s19_block",
        "5",
        # A value of 40 characters is continued by the next line starting with two backslashes.
        "a" * 40,
        BS + BS + "bc",
        "00ff10",
        "R 2 T 40 s19_block",
        "6",
        # 40 characters not followed by a continuation line: the value ends there.
        "d" * 40,
        "",
        "XXX",
        "",
    ]
).encode("cp1252")


def _zipcrypto(name: str, content: bytes, password: bytes, comment: bytes) -> bytes:
    """A ZIP with one deflated, ZipCrypto-encrypted entry (zipfile cannot write encrypted ZIPs)."""
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    deflated = compressor.compress(content) + compressor.flush()
    crc = zlib.crc32(content)
    keys = vd_archive._keys(password)  # pyright: ignore[reportPrivateUsage]
    plain = bytes(11) + bytes([crc >> 24]) + deflated
    encrypted = bytearray()
    k0, k1, k2 = keys
    for c in plain:
        encrypted.append(c ^ vd_archive._STREAM[k2 & 0xFFFF])  # pyright: ignore[reportPrivateUsage]
        crc_table = vd_archive._CRC  # pyright: ignore[reportPrivateUsage]
        k0 = crc_table[(k0 ^ c) & 0xFF] ^ (k0 >> 8)
        k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        k2 = crc_table[(k2 ^ (k1 >> 24)) & 0xFF] ^ (k2 >> 8)
    raw_name = name.encode()
    local = struct.pack(
        "<IHHHHHIIIHH",
        0x04034B50,
        20,
        1,
        8,
        0,
        0,
        crc,
        len(encrypted),
        len(content),
        len(raw_name),
        0,
    )
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII",
        0x02014B50,
        20,
        20,
        1,
        8,
        0,
        0,
        crc,
        len(encrypted),
        len(content),
        len(raw_name),
        0,
        0,
        0,
        0,
        0,
        0,
    )
    body = local + raw_name + bytes(encrypted)
    directory = central + raw_name
    end = struct.pack(
        "<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(directory), len(body), len(comment)
    )
    return body + directory + end + comment


def central_directory_first(data: bytes) -> bytes:
    """The ZIP ``data`` rewritten with its central directory in front of the entries (as some
    product databases are written): offsets of the entries and of the directory are absolute."""
    end = data.rfind(b"PK\x05\x06")
    size, offset = struct.unpack_from("<II", data, end + 12)
    directory = bytearray(data[offset : offset + size])
    pos = 0
    while pos < len(directory):
        names = struct.unpack_from("<HHH", directory, pos + 28)
        (header,) = struct.unpack_from("<I", directory, pos + 42)
        struct.pack_into("<I", directory, pos + 42, header + size)
        pos += 46 + sum(names)
    record = bytearray(data[end:])
    struct.pack_into("<I", record, 16, 0)
    return bytes(directory) + data[:offset] + bytes(record)
