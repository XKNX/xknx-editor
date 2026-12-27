"""Reading the table dump of a ``.vd*`` product database and unpacking the encrypted archive."""

from __future__ import annotations

import io
import struct
import time
import zipfile
import zlib

import pytest

from packages.prod.tests.vd.dump_support import (
    _DUMP,
    _PW,
    BS,
    _zipcrypto,
    central_directory_first,
)
from xknxeditor.prod.errors import (
    ArchiveError,
    DamagedOrWrongPassword,
    PasswordRequired,
)
from xknxeditor.prod.vd import Dump, is_vd_file, read_dump
from xknxeditor.prod.vd import archive as vd_archive


def test_header_tables_and_values() -> None:
    dump = Dump(_DUMP)
    assert dump.version == 0x60003
    assert dump.root_table == "virtual_device"
    assert list(dump.tables) == ["manufacturer", "s19_block"]
    manufacturers = dump.tables["manufacturer"]
    assert [c.name for c in manufacturers.columns] == [
        "MANUFACTURER_ID",
        "MANUFACTURER_NAME",
        "ADDRESS_ID",
    ]
    assert manufacturers.rows == [
        (1, "Siemens", None),
        (2, "Gr\xfcn 'AG' " + BS + " x\n2", 7),
    ]
    blocks = dump.table("S19_BLOCK")
    assert blocks is not None
    assert blocks.rows == [(5, "a" * 40 + "bc", b"\x00\xff\x10"), (6, "d" * 40, None)]
    record = next(blocks.records())
    assert record.int("BLOCK_ID") == 5
    assert record.str("BLOCK_NAME") == "a" * 40 + "bc"
    assert record.bytes("BLOCK_DATA") == b"\x00\xff\x10"
    assert record["MISSING"] is None
    with pytest.raises(TypeError):
        record.str("BLOCK_ID")


def test_memo_columns_keep_escapes_and_text_is_cut_to_size() -> None:
    dump = Dump(
        "\r\n".join(
            [
                "EX-IM",
                "V 6.3",
                "-----",
                "T 1 texts",
                "C1 T1 3 5 Y SHORT",
                "C2 T1 4 32767 Y MEMO",
                "C3 T1 3 3 N CUT",
                "R 1 T 1 texts",
                "1234567890",
                "a" + BS + "nb" + BS + BS,
                "ab" + BS + "nc",
                "XXX",
            ]
        ).encode("cp1252")
    )
    assert dump.tables["texts"].rows == [("12345", "a" + BS + "nb" + BS + BS, "ab\n")]


def test_undefined_code_page_bytes_and_carriage_returns() -> None:
    # The five bytes code page 1252 leaves undefined read as the code points of the same value; a
    # carriage return alone ends a line as well.
    dump = Dump(
        b"\r".join(
            [
                b"EX-IM",
                b"V 6.3",
                b"H root\x8f",
                b"-----",
                b"T 1 texts\x81",
                b"C1 T1 3 50 Y NAME\x9d",
                b"C2 T1 4 32767 Y MEMO",
                b"R 1 T 1 texts",
                b"Schakelen \x8f\x81\x8d\x90\x9d \x80",
                b"m\x8f",
                b"XXX",
            ]
        )
    )
    assert dump.root_table == "root\x8f"
    table = dump.tables["texts\x81"]
    assert table.columns[0].name == "NAME\x9d"
    assert table.rows == [("Schakelen \x8f\x81\x8d\x90\x9d €", "m\x8f")]


def test_row_with_a_text_in_a_number_column_is_damaged() -> None:
    # A row written with fewer lines than columns: two values share a line, so a text lands in an
    # integer column.
    dump = Dump(
        "\r\n".join(
            [
                "EX-IM",
                "V 4.9",
                "-----",
                "T 8 catalog_entry",
                "C1 T8 1 4 N CATALOG_ENTRY_ID",
                "C2 T8 2 2 Y ENTRY_STATUS_CODE",
                "C3 T8 3 42 Y REGISTRATION_TS",
                "R 1 T 8 catalog_entry",
                "1",
                "20 2005-02-28 08:29:33.670",
                "-----",
                "XXX",
            ]
        ).encode("cp1252")
    )
    with pytest.raises(
        ArchiveError,
        match=r"damaged: b'20 2005-02-28 08:29:33\.670' is no valid value of column "
        r"ENTRY_STATUS_CODE in table catalog_entry",
    ):
        _ = dump.tables["catalog_entry"].rows


def test_old_header_and_errors() -> None:
    old = _DUMP.replace(b"V 6.3", b"V EXIM A")
    assert Dump(old).version == 0x10000
    with pytest.raises(ArchiveError, match="EX-IM"):
        Dump(b"something else")
    with pytest.raises(ArchiveError, match="XXX"):
        Dump(_DUMP.replace(b"XXX", b"YYY"))


def test_encrypted_archive() -> None:
    data = _zipcrypto("Ets/ets.vd_", _DUMP, _PW, b"C:" + BS.encode() + b"Ets")
    assert zipfile.ZipFile(io.BytesIO(data)).read("Ets/ets.vd_", pwd=_PW) == _DUMP
    dump = read_dump(data, passwords=(_PW,))
    assert dump.tables["manufacturer"].rows[0] == (1, "Siemens", None)


def test_archive_with_the_central_directory_first() -> None:
    data = central_directory_first(
        _zipcrypto("Ets/ets.vd_", _DUMP, _PW, b"C:" + BS.encode() + b"Ets")
    )
    assert data.startswith(b"PK\x01\x02")
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(io.BytesIO(data))
    with vd_archive.open_zip(data) as zf:
        assert zf.namelist() == ["Ets/ets.vd_"]
    dump = read_dump(data, passwords=(_PW,))
    assert dump.tables["manufacturer"].rows[0] == (1, "Siemens", None)
    # unencrypted and with several entries
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Ets/help.hlp", b"help" * 100)
        zf.writestr("Ets/ets.vd_", _DUMP)
    assert read_dump(central_directory_first(buffer.getvalue())).version == 0x60003


@pytest.mark.parametrize(
    "data",
    [
        b"PK\x01\x02 no end record",
        # the end record points outside the archive / at no central directory
        b"PK\x05\x06" + bytes(8) + struct.pack("<II", 4, 100) + bytes(2),
        b"xxxx" + b"PK\x05\x06" + bytes(8) + struct.pack("<II", 4, 0) + bytes(2),
        # a broken central directory where it belongs
        b"PK\x01\x02" + b"PK\x05\x06" + bytes(8) + struct.pack("<II", 4, 0) + bytes(2),
        # a truncated end record
        b"xxxx" + b"PK\x05\x06" + bytes(4),
    ],
)
def test_broken_archive_is_no_product_database(data: bytes) -> None:
    with pytest.raises(zipfile.BadZipFile):
        vd_archive.open_zip(data)
    with pytest.raises(ArchiveError, match="no ZIP"):
        read_dump(data)


def test_archive_errors() -> None:
    with pytest.raises(ArchiveError, match="unknown password"):
        read_dump(_zipcrypto("ets.vd_", _DUMP, _PW, b""), passwords=(b"other",))
    with pytest.raises(ArchiveError, match="no ZIP"):
        read_dump(b"not a zip")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("readme.txt", "x")
    with pytest.raises(ArchiveError, match="no table dump"):
        read_dump(buffer.getvalue())


def test_no_password_that_fits_asks_for_one() -> None:
    data = _zipcrypto("ets.vd_", _DUMP, _PW, b"")
    with pytest.raises(PasswordRequired):
        read_dump(data, passwords=(b"other",))


def _passes_the_check_byte(data: bytes) -> bytes:
    """A wrong password the check byte of the archive ``data`` does not tell from the right one
    (one in 256 is like that)."""
    start = data.index(b"ets.vd_") + len("ets.vd_")
    check = zlib.crc32(_DUMP) >> 24
    for number in range(100_000):
        password = b"wrong%d" % number
        keys = vd_archive._keys(password)  # pyright: ignore[reportPrivateUsage]
        header = vd_archive._decrypt(data[start : start + 12], keys)  # pyright: ignore[reportPrivateUsage]
        if header[11] == check:
            return password
    raise AssertionError("no such password")


def test_wrong_password_that_passes_the_check_byte() -> None:
    data = _zipcrypto("ets.vd_", _DUMP, _PW, b"")
    wrong = _passes_the_check_byte(data)
    # The right one after it is still tried; alone it is an archive error, not one of zlib.
    opened: list[bytes] = []
    dump = read_dump(data, passwords=(wrong, _PW), opened=opened.append)
    assert dump.version == 0x60003
    with pytest.raises(
        DamagedOrWrongPassword, match=r"damaged.* or the password is wrong"
    ):
        read_dump(data, passwords=(wrong,), opened=opened.append)
    assert opened == [_PW]


def test_unencrypted_dump_and_preferred_folder() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("other/old.vd_", _DUMP.replace(b"V 6.3", b"V 4.9"))
        zf.writestr("Ets/ets.vd_", _DUMP)
        zf.comment = b"C:" + BS.encode() + b"Ets"
    assert read_dump(buffer.getvalue()).version == 0x60003


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a.vd1", True),
        ("B.VD5", True),
        ("c.vd4", True),
        ("d.vd6", False),
        ("e.knxprod", False),
    ],
)
def test_is_vd_file(name: str, expected: bool) -> None:
    assert is_vd_file(name) is expected


def test_a_long_line_of_dashes_is_read_quickly() -> None:
    header, tables = _DUMP.split(b"-------------------------------------", 1)
    start = time.perf_counter()
    dump = Dump(header + b"-" * 200_000 + b"\r\nK\r\n" + b"-" * 37 + tables)
    assert time.perf_counter() - start < 10
    plain = Dump(_DUMP)
    assert list(dump.tables) == list(plain.tables)
    assert [t.rows for t in dump.tables.values()] == [
        t.rows for t in plain.tables.values()
    ]


def test_a_long_table_name_without_a_line_end_is_read_quickly() -> None:
    start = time.perf_counter()
    with pytest.raises(ArchiveError, match="no XXX"):
        Dump(b"EX-IM\n-----\nT 1 " + b"a" * 200_000)
    assert time.perf_counter() - start < 10
