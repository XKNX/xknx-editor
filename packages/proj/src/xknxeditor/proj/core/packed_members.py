"""Archive members kept packed in memory.

The product data of a large project is hundreds of MB unpacked, but only about a twentieth of that
packed. :class:`PackedMembers` is a ``{path: bytes}`` map that holds its members packed and unpacks
one each time it is read. What passes members on without reading them uses :func:`held` and
:meth:`PackedMembers.put`; looping over the names costs nothing, ``items()`` unpacks every member.

The members are in memory, not references into their archive: that one can be changed or deleted
as soon as it was read.
"""

from __future__ import annotations

import hashlib
import io
import time
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass, field

from xknxeditor.proj.core.zip_copy import stored_data

# How much packed data is unpacked at a time where a member is only looked through.
_CHUNK = 64 * 1024


@dataclass(frozen=True, slots=True, eq=False)
class PackedMember:
    """A file deflated as in a ZIP. ``data`` was unpacked once and is what the other fields say."""

    data: bytes = field(repr=False)
    size: int
    crc: int
    sha1: bytes

    def read(self) -> bytes:
        return zlib.decompress(self.data, -zlib.MAX_WBITS, max(self.size, 1))

    def head(self, size: int) -> bytes:
        """The first ``size`` bytes, without unpacking the rest."""
        return zlib.decompressobj(-zlib.MAX_WBITS).decompress(self.data, size)

    def chunks(self) -> Iterator[bytes]:
        """The file in pieces, for reading only its head."""
        unpacker = zlib.decompressobj(-zlib.MAX_WBITS)
        for start in range(0, len(self.data), _CHUNK):
            packed = self.data[start : start + _CHUNK]
            while packed:
                yield unpacker.decompress(packed, _CHUNK)
                packed = unpacker.unconsumed_tail
        yield unpacker.flush()


def pack(data: bytes) -> PackedMember:
    """``data`` deflated as :mod:`zipfile` does it."""
    compressor = zlib.compressobj(
        zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -zlib.MAX_WBITS
    )
    packed = compressor.compress(data) + compressor.flush()
    return PackedMember(
        packed, len(data), zlib.crc32(data), hashlib.sha1(data).digest()
    )


def _as_stored(archive: zipfile.ZipFile, name: str) -> PackedMember | None:
    """The member with its packed data as it is in ``archive``; None when it is not deflated,
    encrypted or not what the archive's directory says."""
    info = archive.getinfo(name)
    if info.compress_type != zipfile.ZIP_DEFLATED:
        return None
    data = stored_data(archive, info)
    if data is None:
        return None
    unpacker = zlib.decompressobj(-zlib.MAX_WBITS)
    size, crc, sha1 = 0, 0, hashlib.sha1()
    try:
        for start in range(0, len(data), _CHUNK):
            packed = data[start : start + _CHUNK]
            while packed:
                # So much at most that a wrong size is noticed without unpacking the rest.
                piece = unpacker.decompress(packed, 16 * _CHUNK)
                size += len(piece)
                if size > info.file_size:
                    return None
                crc = zlib.crc32(piece, crc)
                sha1.update(piece)
                if unpacker.eof and (
                    unpacker.unused_data or start + _CHUNK < len(data)
                ):
                    return None
                packed = unpacker.unconsumed_tail
    except zlib.error:
        return None
    if not unpacker.eof or size != info.file_size or crc != info.CRC:
        return None
    return PackedMember(data, size, crc, sha1.digest())


def read_packed(archive: zipfile.ZipFile, name: str) -> PackedMember:
    """The member ``name`` of ``archive``, checked, with its packed data taken over as it is. One
    that cannot be taken over (another compression) is packed again. Raises what
    :meth:`zipfile.ZipFile.read` raises for one that cannot be read."""
    # Opening it checks its entry: the name, the encryption, whether it overlaps with others.
    with archive.open(name):
        pass
    member = _as_stored(archive, name)
    return pack(archive.read(name)) if member is None else member


def write_packed(archive: zipfile.ZipFile, name: str, member: PackedMember) -> None:
    """Add ``member`` to the end of ``archive``, which is being written, without packing it
    again; the entry is as :meth:`zipfile.ZipFile.writestr` makes it."""
    fp = archive.fp
    if fp is None:
        raise ValueError("the archive is closed")
    info = zipfile.ZipInfo(name, time.localtime()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    info.file_size, info.compress_size = member.size, len(member.data)
    info.CRC = member.crc
    info.header_offset = fp.tell()
    fp.write(info.FileHeader())
    fp.write(member.data)
    archive.filelist.append(info)
    archive.NameToInfo[name] = info
    archive.start_dir = fp.tell()


class PackedMembers(MutableMapping[str, bytes]):
    """A ``{path: bytes}`` map whose members may be held packed (see the module). It has the
    order of a dict. A file assigned as ``bytes`` is held as it is."""

    __slots__ = ("_held",)

    def __init__(self, members: Mapping[str, bytes] | None = None) -> None:
        self._held: dict[str, bytes | PackedMember] = {}
        if members is not None:
            self.add_missing(members)

    @classmethod
    def of_archive(
        cls, archive: zipfile.ZipFile, names: Iterable[str]
    ) -> PackedMembers:
        members = cls()
        for name in names:
            members.put(name, read_packed(archive, name))
        return members

    @classmethod
    def of_blob(cls, blob: bytes | None, *, folders: bool = False) -> PackedMembers:
        """The members of a ZIP in memory (empty for none), with ``folders`` also its folders."""
        if not blob:
            return cls()
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            return cls.of_archive(
                archive,
                [n for n in archive.namelist() if folders or not n.endswith("/")],
            )

    def __getitem__(self, name: str) -> bytes:
        member = self._held[name]
        return member.read() if isinstance(member, PackedMember) else member

    def __setitem__(self, name: str, data: bytes) -> None:
        self._held[name] = data

    def __delitem__(self, name: str) -> None:
        del self._held[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._held)

    def __len__(self) -> int:
        return len(self._held)

    def __contains__(self, name: object) -> bool:
        return name in self._held

    def __repr__(self) -> str:
        return f"PackedMembers({list(self._held)})"

    def held(self, name: str) -> bytes | PackedMember:
        return self._held[name]

    def put(self, name: str, member: bytes | PackedMember) -> None:
        self._held[name] = member

    def add_missing(self, members: Mapping[str, bytes]) -> None:
        """Add those of ``members`` whose name is not there yet."""
        for name in members:
            if name not in self._held:
                self._held[name] = held(members, name)

    def select(self, names: Iterable[str]) -> PackedMembers:
        """Only the members ``names``, in that order."""
        selected = PackedMembers()
        for name in names:
            selected.put(name, self._held[name])
        return selected


def held(members: Mapping[str, bytes], name: str) -> bytes | PackedMember:
    """The member ``name`` as ``members`` has it, without unpacking it."""
    return members.held(name) if isinstance(members, PackedMembers) else members[name]


def size_of(member: bytes | PackedMember) -> int:
    """The unpacked size."""
    return member.size if isinstance(member, PackedMember) else len(member)


def head_of(member: bytes | PackedMember, size: int) -> bytes:
    """The first ``size`` bytes of the unpacked file."""
    return member.head(size) if isinstance(member, PackedMember) else member[:size]


def sha1_of(member: bytes | PackedMember) -> bytes:
    """The SHA-1 of the unpacked file."""
    if isinstance(member, PackedMember):
        return member.sha1
    return hashlib.sha1(member).digest()
