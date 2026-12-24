"""Archive members held packed are read back octet for octet, whatever they were packed with."""

from __future__ import annotations

import hashlib
import io
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from xknxeditor.proj.core.packed_members import (
    PackedMember,
    PackedMembers,
    head_of,
    pack,
    read_packed,
    sha1_of,
    size_of,
    write_packed,
)
from xknxeditor.proj.core.zip_copy import stored_data

_TEXT = b"".join(b"<Parameter Id='P-%d'/>" % n for n in range(60_000))
_FILES = {
    "M-0001/large.xml": _TEXT,
    "M-0001/empty.bin": b"",
    "M-0001/Baggages/Gr\u00f6\u00dfe \u4e2d.png": bytes(range(256)) * 9,
}


def _zip(files: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> io.BytesIO:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out


@pytest.mark.parametrize(
    "method",
    [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
)
def test_members_are_read_back_and_written_deflated(method: int) -> None:
    with zipfile.ZipFile(_zip(_FILES, method)) as archive:
        members = PackedMembers.of_archive(archive, archive.namelist())
    assert members == _FILES
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in _FILES.items():
            member = members.held(name)
            assert isinstance(member, PackedMember)
            assert b"".join(member.chunks()) == data
            assert size_of(member) == size_of(data)
            assert head_of(member, 100) == head_of(data, 100) == data[:100]
            assert sha1_of(member) == sha1_of(data) == hashlib.sha1(data).digest()
            write_packed(archive, name, member)
        archive.writestr("last", b"after them")
    with zipfile.ZipFile(out) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == [*_FILES, "last"]
        assert {name: archive.read(name) for name in _FILES} == _FILES
        assert {archive.getinfo(n).compress_type for n in _FILES} == {
            zipfile.ZIP_DEFLATED
        }


def test_a_member_with_a_data_descriptor_is_taken_over() -> None:
    """Its sizes follow its data, as a program writes that cannot go back in the file."""

    class _Pipe(io.BytesIO):
        def seekable(self) -> bool:
            return False

        def tell(self) -> int:
            raise OSError

    out = _Pipe()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.xml", _TEXT)
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as archive:
        info = archive.getinfo("a.xml")
        assert info.flag_bits & 0x08
        member = read_packed(archive, "a.xml")
        assert member.data == stored_data(archive, info)
    assert member.read() == _TEXT


def _with_directory_field(packed: bytes, offset: int, value: int) -> io.BytesIO:
    """The ZIP with a field of its first directory entry replaced."""
    at = packed.index(b"PK\x01\x02") + offset
    return io.BytesIO(packed[:at] + struct.pack("<I", value) + packed[at + 4 :])


def test_a_damaged_member_is_refused_as_by_zipfile() -> None:
    packed = _zip({"a.xml": _TEXT}).getvalue()
    for damaged in (
        _with_directory_field(packed, 16, 1),  # another checksum
        io.BytesIO(packed.replace(packed[2000:2100], bytes(100))),
    ):
        with zipfile.ZipFile(damaged) as archive:
            with pytest.raises((zipfile.BadZipFile, zlib.error)) as expected:
                archive.read("a.xml")
            with pytest.raises(expected.type):
                read_packed(archive, "a.xml")


def test_a_member_zipfile_refuses_to_open_is_refused() -> None:
    """Also when its data alone would unpack to what the directory says."""
    packed = _zip({"a.xml": _TEXT}).getvalue()
    directory = packed.index(b"PK\x01\x02")
    renamed = packed.replace(b"a.xml", b"b.xml", 1)
    patched = bytearray(packed)
    patched[6] |= 0x20
    patched[directory + 8] |= 0x20
    for damaged, error in (
        (renamed, zipfile.BadZipFile),
        (bytes(patched), NotImplementedError),
    ):
        with (
            zipfile.ZipFile(io.BytesIO(damaged)) as archive,
            pytest.raises(error),
        ):
            read_packed(archive, "a.xml")


def test_an_encrypted_member_is_refused() -> None:
    packed = bytearray(_zip({"a.xml": _TEXT}).getvalue())
    packed[6] |= 1
    packed[packed.index(b"PK\x01\x02") + 8] |= 1
    with (
        zipfile.ZipFile(io.BytesIO(bytes(packed))) as archive,
        pytest.raises(RuntimeError, match="encrypted"),
    ):
        read_packed(archive, "a.xml")


def test_data_after_the_packed_file_is_not_taken_over() -> None:
    """The archive reads fine, but its data would not be a clean member of another one."""
    data = pack(_TEXT).data
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        write_packed(
            archive,
            "a.xml",
            PackedMember(data + b"more", len(_TEXT), zlib.crc32(_TEXT), b""),
        )
    with zipfile.ZipFile(out) as archive:
        assert archive.read("a.xml") == _TEXT
        assert read_packed(archive, "a.xml").data == data


def test_a_map_passes_members_on_without_unpacking_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "a.zip"
    path.write_bytes(_zip(_FILES | {"M-0001/": b""}).getvalue())
    members = PackedMembers.of_blob(path.read_bytes())
    assert list(members) == list(_FILES)
    assert "M-0001/" in PackedMembers.of_blob(path.read_bytes(), folders=True)

    def unpacked(_member: PackedMember) -> bytes:
        raise AssertionError("unpacked")

    monkeypatch.setattr(PackedMember, "read", unpacked)
    copy = PackedMembers(members)
    copy["M-0001/empty.bin"] = b"changed"
    copy.add_missing({"M-0001/empty.bin": b"kept as it is", "new": b"n"})
    assert "M-0001/large.xml" in copy
    assert list(copy.select(["new", "M-0001/large.xml"])) == ["new", "M-0001/large.xml"]
    assert copy.held("M-0001/large.xml") is members.held("M-0001/large.xml")
    assert copy["M-0001/empty.bin"] == b"changed"
    del copy["new"]
    assert list(copy) == list(members)
