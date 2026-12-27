import io
import struct
import zipfile
import zlib

from xknxeditor.vendor.rcp.importer import _checksum


def cabinet_of(files: list[tuple[str, bytes]], *, method: int = 1) -> bytes:
    """A cabinet with one folder holding ``files`` (name, content) one after the other."""
    header = bytearray(
        struct.pack(
            "<4sIIIIIBBHHHHH", b"MSCF", 0, 0, 0, 44, 0, 3, 1, 1, len(files), 0, 0, 0
        )
    )
    file = b""
    payload = b""
    for name, content in files:
        file += struct.pack("<IIHHHH", len(content), len(payload), 0, 0, 0, 0)
        file += name.encode() + b"\0"
        payload += content
    blocks = bytearray()
    for offset in range(0, len(payload), 32768):
        part = payload[offset : offset + 32768]
        if method == 1:
            compressor = zlib.compressobj(
                wbits=-15, zdict=payload[max(0, offset - 32768) : offset]
            )
            packed = b"CK" + compressor.compress(part) + compressor.flush()
        else:
            packed = part
        lengths = struct.pack("<HH", len(packed), len(part))
        blocks.extend(
            struct.pack("<I", _checksum(packed) ^ _checksum(lengths)) + lengths + packed
        )
    header.extend(
        struct.pack("<IHH", 44 + len(file), (len(payload) + 32767) // 32768, method)
    )
    header.extend(file)
    header.extend(blocks)
    struct.pack_into("<I", header, 8, len(header))
    return bytes(header)


def understated(name: str, content: bytes, size: int) -> bytes:
    """A ZIP with the entry ``name``, listed with ``size``."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(name, content)
    data = bytearray(archive.getvalue())
    struct.pack_into("<I", data, 22, size)
    struct.pack_into("<I", data, data.index(b"PK\x01\x02") + 24, size)
    return bytes(data)
