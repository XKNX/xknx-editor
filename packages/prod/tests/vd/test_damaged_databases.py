"""Damaged and unusual product databases: refused with a reason, or the part that cannot be
converted is left out and named; nothing is converted halfway or without a limit of memory."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import logging
import struct
import zipfile
import zlib
from collections.abc import Callable
from typing import Any

import pytest

from packages.prod.tests.vd.damaged_databases_support import _vd
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.prod.loader import load
from xknxeditor.prod.vd import Dump, read_dump, vd_to_knxprod
from xknxeditor.prod.vd import archive as vd_archive
from xknxeditor.prod.vd import baggage as vd_baggage
from xknxeditor.prod.vd import package as vd_package
from xknxeditor.prod.vd.context import ConversionError
from xknxeditor.prod.vd.msi import (
    _Compound,  # pyright: ignore[reportPrivateUsage]
    cabinets,
    product_version,
)
from xknxeditor.prod.vd.pefile import file_version, pe_version

from .coverage_baggage_support import _bag, _zip, _zip_extra, program_file
from .coverage_files_support import msi
from .coverage_helpers import (
    MASTER,
    Tables,
    base,
    every,
    param,
    program,
    ptype,
    run,
    text,
    xml,
)
from .coverage_package_support import device_tables, ex_im
from .coverage_package_support import master as master
from .dump_support import _DUMP, _PW, _zipcrypto  # pyright: ignore[reportPrivateUsage]


def _convert(tables: Tables, master_xml: bytes = MASTER) -> bytes:
    # (an empty table has no columns here, which the one of the load procedures needs)
    if not tables.get("s19_block"):
        tables = {name: rows for name, rows in tables.items() if name != "s19_block"}
    return vd_to_knxprod(_vd(ex_im(tables)), master_xml)


# --- the table dump ------------------------------------------------------------------------------


def _dump(*rows: str, columns: tuple[str, ...] = ()) -> Dump:
    lines = ["EX-IM", "V 6.3", "-----", "T 3 things"]
    lines += columns or (
        "C1 T3 1 4 N ID",
        "C2 T3 3 50 Y NAME",
        "C3 T3 3 50 Y NOTE",
    )
    return Dump("\r\n".join([*lines, *rows, "XXX", ""]).encode("cp1252"))


def test_rows_that_fit_the_columns_are_read() -> None:
    dump = _dump("R 1 T 3 things", "1", "a", "", "R 2 T 3 things", "2", "R 2", "b")
    assert dump.tables["things"].rows == [(1, "a", None), (2, "R 2", "b")]


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        # the second row was read as the note of the first one, and the third one was lost
        (
            ("R 1 T 3 things", "1", "a", "R 2 T 3 things", "2", "b", "c"),
            "row 1 of table things ends before column NOTE",
        ),
        # everything after a row with a line too many was lost
        (
            ("R 1 T 3 things", "1", "a", "b", "c", "R 2 T 3 things", "2", "d", "e"),
            "row 1 of table things has more values than the table has columns",
        ),
        (("R 1 T 3 things", "1", "a"), "ends inside a row"),
        (("R 1 T 3 things", "x", "a", "b"), "no valid value of column ID"),
        (("R 1 T 3 things", "", "a", "b"), "no valid value of column ID"),
        (("R 1 T 3 things", "1_0", "a", "b"), "no valid value of column ID"),
        # no 32-bit number, neither signed nor unsigned
        (("R 1 T 3 things", "4294967296", "a", "b"), "no valid value of column ID"),
        (("R 1 T 3 things", "-2147483649", "a", "b"), "no valid value of column ID"),
        (("R 1 T 3 things", "9" * 5000, "a", "b"), "no valid value of column ID"),
    ],
)
def test_damaged_rows_are_refused(rows: tuple[str, ...], message: str) -> None:
    with pytest.raises(ArchiveError, match=message):
        _ = _dump(*rows).tables["things"].rows


@pytest.mark.parametrize("number", [-(2**31), -1, 0, 2**31 - 1, 2**32 - 1])
def test_every_32_bit_number_is_read(number: int) -> None:
    dump = _dump("R 1 T 3 things", str(number), "", "")
    assert dump.tables["things"].rows == [(number, None, None)]


@pytest.mark.parametrize("value", ["0g", "123", "é1"])
def test_binary_values_that_are_no_hex_pairs_are_refused(value: str) -> None:
    dump = _dump("R 1 T 3 things", value, columns=("C1 T3 8 32767 Y DATA",))
    with pytest.raises(ArchiveError, match="no valid value of column DATA"):
        _ = dump.tables["things"].rows


@pytest.mark.parametrize(
    "column", ["C1 T3 1 4 N", "C1 T3 x 4 N ID", "C1 T3 1 x N ID", "C1"]
)
def test_damaged_column_lines_are_refused(column: str) -> None:
    with pytest.raises(ArchiveError, match="is no column of table things"):
        _dump(columns=(column,))


@pytest.mark.parametrize("version", ["V 6", "V x.3", "V 6.", "V é.3"])
def test_damaged_schema_version_is_refused(version: str) -> None:
    data = _DUMP.replace(b"V 6.3", version.encode("cp1252"))
    with pytest.raises(ArchiveError, match="is no schema version"):
        Dump(data)


def test_unknown_schema_version_is_refused() -> None:
    data = _DUMP.replace(b"V 6.3", b"V 7.0")
    with pytest.raises(ArchiveError, match=r"Unknown product database schema 7\.0"):
        vd_to_knxprod(_vd(data), MASTER)


def test_table_access() -> None:
    table = _dump("R 1 T 3 things", "1", "a", "").tables["things"]
    assert len(table) == 1
    assert table.has("name")
    assert not table.has("other")
    assert table.column("name") == 1
    with pytest.raises(KeyError):
        table.column("other")
    [record] = table.records()
    for read in (record.int, record.bytes):
        with pytest.raises(TypeError):
            read("NAME")


def test_every_cut_off_dump_is_refused() -> None:
    dump = ex_im(device_tables())
    end = dump.index(b"\r\nXXX") + 5
    for size in [*range(0, end, 97), end - 1]:
        with pytest.raises(ArchiveError):
            vd_to_knxprod(_vd(dump[:size]), MASTER)


# --- the archive ---------------------------------------------------------------------------------


def _damaged_archive(change: Callable[[bytearray, int], None]) -> bytes:
    """An unencrypted archive changed by ``change`` (its bytes, where the content starts)."""
    data = bytearray(_vd(_DUMP))
    change(data, data.index(b"db.vd_") + len(b"db.vd_"))
    return bytes(data)


def _set_method(data: bytearray, _start: int) -> None:
    struct.pack_into("<H", data, 8, 99)
    struct.pack_into("<H", data, data.index(b"PK\x01\x02") + 10, 99)


def _fill(data: bytearray, start: int) -> None:
    data[start : start + 20] = b"\xff" * 20


def _change_crc(data: bytearray, _start: int) -> None:
    data[data.index(b"PK\x01\x02") + 16] ^= 1


@pytest.mark.parametrize("change", [_set_method, _fill, _change_crc])
def test_damaged_archive_is_refused(change: Callable[[bytearray, int], None]) -> None:
    with pytest.raises(ArchiveError, match="The product database is damaged"):
        read_dump(_damaged_archive(change))


def test_every_cut_off_archive_is_refused() -> None:
    data = _zipcrypto("ets.vd_", _DUMP, _PW, b"")
    for size in range(0, len(data), 7):
        with pytest.raises(ArchiveError):
            read_dump(data[:size], passwords=(_PW,))


def _with_sizes(data: bytes, packed: int | None, size: int | None) -> bytes:
    """``data`` whose central directory gives other sizes of its one entry."""
    out = bytearray(data)
    at = out.index(b"PK\x01\x02")
    if packed is not None:
        struct.pack_into("<I", out, at + 20, packed)
    if size is not None:
        struct.pack_into("<I", out, at + 24, size)
    return bytes(out)


@pytest.mark.parametrize("packed", [0, 5, 1 << 20])
def test_encrypted_entry_that_ends_early_is_refused(packed: int) -> None:
    data = _with_sizes(_zipcrypto("ets.vd_", _DUMP, _PW, b""), packed, None)
    with pytest.raises(ArchiveError, match="ends early"):
        read_dump(data, passwords=(_PW,))


@pytest.mark.parametrize("encrypted", [False, True])
def test_too_large_dump_is_refused_before_it_is_unpacked(encrypted: bool) -> None:
    data = _zipcrypto("ets.vd_", _DUMP, _PW, b"") if encrypted else _vd(_DUMP)
    data = _with_sizes(data, None, vd_archive.MAX_DUMP_SIZE + 1)
    with pytest.raises(ArchiveError, match="too large"):
        read_dump(data, passwords=(_PW,))


def test_no_more_is_unpacked_than_the_size_the_entry_gives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 20 MB of zeros in 20 KB, called 100 bytes long
    sizes: list[int] = []
    real = zlib.decompressobj

    class Unpacker:
        def __init__(self, wbits: int) -> None:
            self._real = real(wbits)

        def decompress(self, data: bytes, max_length: int = 0) -> bytes:
            out = self._real.decompress(data, max_length)
            sizes.append(len(out))
            return out

    data = _with_sizes(_zipcrypto("ets.vd_", bytes(20 << 20), _PW, b""), None, 100)
    monkeypatch.setattr(vd_archive.zlib, "decompressobj", Unpacker)
    with pytest.raises(ArchiveError, match="damaged"):
        read_dump(data, passwords=(_PW,))
    assert sizes == [101]


# --- the conversion ------------------------------------------------------------------------------


def _with_section(parent: Any) -> Tables:
    t = base()
    t["functional_entity"][0]["FUN_FUNCTIONAL_ENTITY_ID"] = parent
    return t


def test_catalog_section_inside_itself_is_refused() -> None:
    # (followed without end before)
    own = base()["functional_entity"][0]["FUNCTIONAL_ENTITY_ID"]
    with pytest.raises(ArchiveError, match=f"Catalog section {own} is inside itself"):
        _convert(_with_section(own))


def _parameters(*parents: tuple[int, int | None]) -> Tables:
    """A program with one parameter per (id, id of the parameter it depends on)."""
    t = base()
    t["parameter_type"] = [ptype(100, 1, "t_u8", 8)]
    t["parameter"] = [
        {
            **param(ident, k, f"P{k}", 100, space=2, address=0x4400 + k, bit=0),
            "PAR_PARAMETER_ID": parent,
            "PARENT_PARM_VALUE": None if parent is None else "1",
        }
        for k, (ident, parent) in enumerate(parents)
    ]
    return t


@pytest.mark.parametrize(
    "parents", [((200, 200),), ((200, 201), (201, 200)), ((200, 201), (201, 201))]
)
def test_parameters_that_depend_on_each_other_are_refused(
    parents: tuple[tuple[int, int | None], ...],
) -> None:
    with pytest.raises(ArchiveError, match="A parameter depends on itself"):
        _convert(_parameters(*parents))


def test_parameters_that_depend_on_one_another_in_a_row_are_converted() -> None:
    files, _warnings, errors = run(_parameters((200, None), (201, 200), (202, 201)))
    assert errors == []
    root = xml(files, "M-0083/M-0083_A-1234-01-0000.xml")
    outer, inner = every(root, "choose")
    assert (outer.get("ParamRefId") or "").endswith("_P-0_R-0")
    assert (inner.get("ParamRefId") or "").endswith("_P-1_R-1")
    assert inner in list(outer.iter())


def test_parameter_type_of_an_impossible_size_is_refused() -> None:
    # (a value of 256 MB for each entry of the list before)
    for size in (-1, 2**31 - 1):
        t = base()
        t["parameter_type"] = [ptype(100, 5, "t_big", size)]
        t["parameter_list_of_values"] = [
            {
                "PARAMETER_TYPE_ID": 100,
                "REAL_VALUE": 1,
                "DISPLAYED_VALUE": "On",
                "DISPLAY_ORDER": 1,
                "PARAMETER_VALUE_ID": 110,
                "BINARY_VALUE": b"\x01",
            }
        ]
        with pytest.raises(ArchiveError, match=f"'t_big' has {size} bits"):
            _convert(t)


def _two_programs() -> Tables:
    """A second program whose parameter depends on itself, beside the good one."""
    t = _parameters((200, 200))
    t["application_program"].append(program(program_id=41, device_type=0x2001))
    for row in (*t["parameter_type"], *t["parameter"]):
        row["PROGRAM_ID"] = 41
    return t


def test_program_that_fails_is_left_out_and_named(
    master: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, "xknxeditor.prod.vd"):
        data = _convert(_two_programs(), master)
    [app_id] = load(data).applications
    assert "_A-1234-01-" in app_id
    [message] = [m for m in caplog.messages if "ConversionFailed" in m]
    assert "Id = 41" in message
    assert "A parameter depends on itself" in message


def test_the_log_is_not_flooded(
    monkeypatch: pytest.MonkeyPatch, master: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(vd_package, "_MAX_LOGGED", 2)
    tables = device_tables()
    # Catalog items without a number, which cannot be converted.
    item = tables["virtual_device"][0]
    tables["virtual_device"] += [
        {**item, "VIRTUAL_DEVICE_ID": k, "VIRTUAL_DEVICE_NUMBER": None}
        for k in range(71, 76)
    ]
    # What is missing in the package is named all the same.
    tables["baggage"] = [_bag(k, "..", f"{k}.txt") for k in range(1, 6)]
    with caplog.at_level(logging.WARNING, "xknxeditor.prod.vd"):
        _convert(tables, master)
    *messages, last = caplog.messages
    assert [f"LocalFileName: {k}.txt" in messages[k - 1] for k in range(1, 6)] == (
        [True] * 5
    )
    assert len(messages) == 5 + 2
    assert last.endswith("3 more messages")


def test_old_schema_without_a_column_it_needs_is_refused() -> None:
    dump = ex_im({"product_to_program": [{"PRODUCT_ID": 1}]})
    with pytest.raises(ArchiveError, match=r"cannot be converted: .*PROD2PROG_ID"):
        vd_to_knxprod(_vd(dump.replace(b"V 6.3", b"V 2.7")), MASTER)


def test_nothing_is_reported_for_a_good_database(
    master: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, "xknxeditor.prod.vd"):
        _convert(device_tables(), master)
    assert caplog.messages == []


def _row(table: str, column: str, value: Any) -> Tables:
    t = base()
    t[table][0][column] = value
    return t


@pytest.mark.parametrize(
    ("tables", "message"),
    [
        (_row("application_program", "PROGRAM_TYPE", 3), "Invalid ProgramType"),
        (_row("application_program", "MANUFACTURER_ID", 99), "M-0063"),
        # a number out of range is noticed when the package is signed
        (_row("application_program", "PEI_TYPE", 256), "out of range: '256'"),
        (_row("hw_product", "ORIGINAL_MANUFACTURER_ID", "x"), "'x'"),
        # a character no XML file can hold in an id
        (_row("hw_product", "PRODUCT_SERIAL_NUMBER", "\x01"), "cannot be converted"),
        # one parameter twice
        (_parameters((200, None), (200, None)), "cannot be converted"),
    ],
)
def test_values_that_cannot_be_converted_are_refused(
    tables: Tables, message: str
) -> None:
    if len(tables.get("parameter", ())) == 2:
        tables["parameter"][1] = dict(tables["parameter"][0])
    with pytest.raises(ArchiveError, match=message) as error:
        _convert(tables)
    assert str(error.value).startswith("The product database cannot be converted: ")


@pytest.mark.parametrize(
    ("table", "loaded"),
    [
        # applications linked to hardware, hardware, products, catalog items
        ("manufacturer", (1, 1, 1, 1)),
        ("functional_entity", (1, 1, 1, 0)),
        ("hw_product", (1, 0, 0, 0)),
        ("catalog_entry", (0, 1, 0, 0)),
        ("application_program", (0, 1, 1, 1)),
        ("mask", (1, 1, 1, 1)),
        ("product_to_program", (0, 1, 1, 0)),
        ("product_to_program_to_mt", (1, 1, 1, 1)),
        ("virtual_device", (1, 1, 1, 0)),
        ("ete_language", (1, 1, 1, 1)),
        ("text_attribute", (1, 1, 1, 1)),
        ("parameter", (1, 1, 1, 1)),
        ("parameter_type", None),
        ("communication_object", (1, 1, 1, 1)),
    ],
)
@pytest.mark.parametrize("empty", [False, True])
def test_missing_and_empty_tables(
    table: str, loaded: tuple[int, int, int, int] | None, empty: bool, master: bytes
) -> None:
    tables = device_tables()
    if empty:
        tables[table] = []
    else:
        del tables[table]
    if loaded is None:
        # a parameter whose type is missing
        with pytest.raises(ArchiveError, match="Parameter without id or type"):
            _convert(tables, master)
        return
    registry = load(_convert(tables, master))
    assert (
        len(registry.applications),
        len(registry.hardware),
        len(registry.products),
        len(registry.catalog_items),
    ) == loaded


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("application_program", "has no ApplicationProgram with Id = 40"),
        ("mask", "MaskVersion was set to 'MV-0001'"),
        ("hw_product", "No ProductRefId found for 'virtual_device' DbId 70"),
    ],
)
def test_missing_rows_are_named(
    table: str, message: str, master: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    tables = device_tables()
    del tables[table]
    with caplog.at_level(logging.WARNING, "xknxeditor.prod.vd"):
        _convert(tables, master)
    assert any(message in m for m in caplog.messages)


def test_table_without_columns_does_not_hide_the_next_one() -> None:
    dump = Dump(
        b"EX-IM\nV 6.3\n-----\nT 1 empty\n-----\nT 2 next\nC1 T2 1 4 N ID\n"
        b"R 1 T 2 next\n5\n-----\nT 3 last\nXXX\n"
    )
    assert {name: t.rows for name, t in dump.tables.items()} == {
        "empty": [],
        "next": [(5,)],
        "last": [],
    }


def test_names_without_texts_and_in_other_languages() -> None:
    t = base()
    t["text_attribute"] = [
        text(1, 1049, 80, 40, "Свет".encode("cp1251").decode("cp1252")),
        text(2, 1045, 80, 40, "Żółw".encode("cp1250").decode("cp1252")),
        text(3, 1031, 80, 40, ""),
        text(4, 1036, 80, 40, None),
    ]
    t["application_program"][0]["PROGRAM_NAME"] = None
    data = _convert(t)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        [name] = [n for n in zf.namelist() if "_A-1234-" in n]
        content = zf.read(name).decode("utf-8-sig")
    assert 'Text="Свет"' in content
    assert 'Text="Żółw"' in content
    assert "fr-FR" not in content


# --- baggage files -------------------------------------------------------------------------------


def _baggage(*rows: dict[str, Any]) -> tuple[dict[str, bytes], list[str]]:
    t = base()
    t["baggage"] = list(rows)
    files, _warnings, errors = run(t)
    return {n: c for n, c in files.items() if "/Baggages/" in n}, errors


_GOOD = _bag(2, "docs", "good.txt", data=b"good", time="2014-07-01")
_GOOD_FILE = {"M-0083/Baggages/docs/good.txt": b"good"}


@pytest.mark.parametrize(
    ("folder", "name"),
    [
        ("..", "a.txt"),
        ("..\\..\\..", "a.txt"),
        ("docs\\..\\..", "a.txt"),
        (".. ", "a.txt"),
        ("docs", ".."),
        ("docs", "... "),
    ],
)
def test_baggage_whose_path_leads_out_of_the_folder_is_left_out(
    folder: str, name: str
) -> None:
    files, errors = _baggage(_bag(1, folder, name, data=b"evil"), _GOOD)
    assert files == _GOOD_FILE
    [error] = errors
    assert "leads out of the folder" in error
    assert f"LocalFileName: {name}" in error


@pytest.mark.parametrize("name", ["..a.txt", "a..txt", "a.."])
def test_names_with_dots_stay(name: str) -> None:
    files, errors = _baggage(_bag(1, "v1..2", name, data=b"a"))
    assert files == {f"M-0083/Baggages/v1..2/{name}": b"a"}
    assert errors == []


def _damaged_member() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("f.txt", b"text " * 100)
    data = bytearray(buffer.getvalue())
    start = 30 + len("f.txt")
    data[start : start + 8] = b"\xff" * 8
    return bytes(data)


_NTFS = struct.pack("<HHIHH", 0x000A, 32, 0, 1, 24)


@pytest.mark.parametrize(
    "row",
    [
        {"DATA": b"", "COMPRESSION": "Z"},
        {"DATA": _zip(("a", b"1"))[:-10], "COMPRESSION": "Z"},
        {"DATA": _damaged_member(), "COMPRESSION": "Z"},
        # a file time after the year 9999, before 1601, and one cut off
        {
            "DATA": _zip_extra(_NTFS + struct.pack("<qqq", 2**62, 0, 0)),
            "COMPRESSION": "Z",
        },
        {
            "DATA": _zip_extra(_NTFS + struct.pack("<qqq", -1, 0, 0)),
            "COMPRESSION": "Z",
        },
        {"DATA": _zip_extra(struct.pack("<HHB", 0x5455, 13, 7)), "COMPRESSION": "Z"},
        {"DATA": _zip_extra(struct.pack("<HHi", 0x5855, 8, 1)), "COMPRESSION": "Z"},
        {"DATA": _zip_extra(struct.pack("<HHi", 0x5855, 4, 1)), "COMPRESSION": "Z"},
        # no time in the field that should hold it
        {
            "DATA": _zip_extra(struct.pack("<HHBiii", 0x5455, 13, 0, 1, 0, 0)),
            "COMPRESSION": "Z",
        },
        {"LOCALFILEVERSIONHI": "x"},
        {"LOCALFILEATTRIBUTES": "x"},
        {"LOCALFILETIME": "0001-01-01"},
        {"ID": "x"},
    ],
)
def test_damaged_baggage_is_left_out_and_the_others_stay(
    row: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vd_baggage, "utc_offset", lambda _: dt.timedelta(hours=2))
    files, errors = _baggage(
        {**_bag(1, "x", "bad.txt", data=b"bad"), **row},
        _bag(2, "docs", "good.txt", data=b"good", time="2014-07-01"),
    )
    assert files == _GOOD_FILE
    [error] = errors
    assert error.startswith("CreatingBaggageFailed")
    assert "LocalFileName: bad.txt" in error


def test_too_large_baggage_is_left_out_before_it_is_unpacked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vd_baggage, "MAX_FILE_SIZE", 10)
    monkeypatch.setattr(vd_baggage, "MAX_TOTAL_SIZE", 15)
    unpacked: list[int] = []
    real = vd_baggage.read_entry

    def read(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
        unpacked.append(entry.file_size)
        return real(archive, entry)

    monkeypatch.setattr(vd_baggage, "read_entry", read)

    def zipped(ident: int, *sizes: int) -> dict[str, Any]:
        entries = [(f"f{k}", b"x" * size) for k, size in enumerate(sizes)]
        return _bag(ident, None, f"{ident}.txt", compression="Z", data=_zip(*entries))

    files, errors = _baggage(
        zipped(1, 11), zipped(2, 6, 6), zipped(3, 10), zipped(4, 6), zipped(5, 5)
    )
    # too large alone, all entries together, and with the files before
    assert sorted(files) == ["M-0083/Baggages/3.txt", "M-0083/Baggages/5.txt"]
    assert unpacked == [10, 5]
    assert len(errors) == 3
    assert all("too large" in e for e in errors)


def test_plain_baggage_counts_for_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vd_baggage, "MAX_TOTAL_SIZE", 6)
    zipped = _bag(3, None, "z.txt", compression="Z", data=_zip(("f", b"abc")))
    files, errors = _baggage(_GOOD, zipped)
    assert files == _GOOD_FILE
    assert len(errors) == 1


# --- installer packages and programs -------------------------------------------------------------


def _patched(offset: int, fmt: str, *values: int, **kw: Any) -> bytes:
    data = bytearray(msi({"ProductVersion": "1.0"}, **kw))
    struct.pack_into(fmt, data, offset, *values)
    return bytes(data)


_FAT_LIST = 0x4C
_SECTOR = 512


def _difat_loop() -> bytes:
    """A package whose list of allocation sectors goes round in a circle."""
    data = bytearray(msi({"ProductVersion": "1.0"}, difat=True))
    (first,) = struct.unpack_from("<I", data, 0x44)
    struct.pack_into("<I", data, 0x48, 0xFFFFFFFF)
    struct.pack_into("<I", data, 0x2C, 0xFFFFFFFF)
    struct.pack_into("<128I", data, (first + 1) * _SECTOR, *([0] * 127), first)
    return bytes(data)


@pytest.mark.parametrize(
    "data",
    [
        _patched(0x1E, "<H", 1),
        _patched(0x1E, "<H", 0xFFFF),
        _patched(0x20, "<H", 0xFFFF),
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    ],
)
def test_installer_with_an_impossible_header_has_no_version(data: bytes) -> None:
    assert product_version(data) is None
    with pytest.raises(ValueError, match="damaged"):
        cabinets(data)
    assert file_version("setup.msi", data) is None


def test_installer_whose_sectors_go_in_circles_is_read_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read: list[int] = []
    real = _Compound._sector  # pyright: ignore[reportPrivateUsage]

    def sector(self: _Compound, index: int) -> bytes:
        read.append(index)
        return real(self, index)

    monkeypatch.setattr(_Compound, "_sector", sector)
    data = _difat_loop()
    sectors = len(data) // _SECTOR
    compound = _Compound(data)
    # the list of allocation sectors, then the sectors it names
    assert len(read) <= 2 * sectors
    assert len(compound.fat) <= sectors * (_SECTOR // 4)
    # a directory that leads back to itself
    directory = bytearray(msi({"ProductVersion": "1.0"}))
    struct.pack_into("<I", directory, _SECTOR + 4, 1)
    compound = _Compound(bytes(directory))
    assert len(compound.entries) <= len(directory) // 128 + _SECTOR // 128


@pytest.mark.parametrize("sector", [0, 127])  # within the small sectors, behind them
def test_a_small_stream_that_goes_in_circles_is_read_once(sector: int) -> None:
    data = bytearray(msi({"ProductVersion": "1.0"}, extra=(("!Small", b"MSCF"),)))
    struct.pack_into("<I", data, 0x38, 0xFFFFFFFF)  # every stream counts as small
    (small_sectors,) = struct.unpack_from("<I", data, 0x3C)
    at = (small_sectors + 1) * _SECTOR + 4 * sector
    struct.pack_into("<I", data, at, sector)
    for entry in range(2 * _SECTOR, (small_sectors + 1) * _SECTOR, 128):
        if data[entry + 66] == 2:
            struct.pack_into("<IQ", data, entry + 116, sector, 1 << 20)
    compound = _Compound(bytes(data))
    assert len(compound.read(sector, 1 << 20)) <= len(compound.ministream)
    assert product_version(bytes(data)) is None
    with contextlib.suppress(ValueError):  # the streams overlap
        cabinets(bytes(data))


def test_cabinets_that_share_their_sectors_are_refused() -> None:
    big = b"MSCF" + bytes(range(256)) * 20
    data = bytearray(
        msi({"ProductVersion": "1.0"}, extra=(("!A", big), ("!B", big), ("!C", big)))
    )
    assert cabinets(bytes(data)) == [big, big, big]
    # each of them now covers everything from the first one on
    first = data.index(b"MSCF") // _SECTOR - 1
    fat = list(struct.unpack_from("<128I", data, _SECTOR))
    last = max(k for k, s in enumerate(fat) if s != 0xFFFFFFFF)
    for k in range(first, last):
        fat[k] = k + 1
    struct.pack_into("<128I", data, _SECTOR, *fat)
    for at in range(2 * _SECTOR, len(data), 128):
        start, size = struct.unpack_from("<IQ", data, at + 116)
        if data[at + 66] == 2 and size == len(big) and start >= first:
            struct.pack_into("<IQ", data, at + 116, first, len(big) * 3)
    with pytest.raises(ValueError, match="overlap"):
        cabinets(bytes(data))


def test_installer_with_an_unknown_code_page_reads_as_windows_1252() -> None:
    data = bytearray(msi({"ProductVersion": "1.0é"}))
    pool = data.index(struct.pack("<HHHH", 1252, 0, len("ProductVersion"), 1))
    struct.pack_into("<H", data, pool, 9)
    assert product_version(bytes(data)) == "1.0é"


def test_every_cut_off_installer_is_no_error() -> None:
    data = msi({"ProductVersion": "1.0"}, padding=5000)
    assert product_version(data) == "1.0"
    versions = {product_version(data[:size]) for size in range(0, len(data), 61)}
    assert versions <= {None, "", "1.0"}


def test_program_that_ends_inside_its_version_has_none() -> None:
    data = program_file((1, 2, 3, 4))
    end = data.index(b"\xbd\x04\xef\xfe") + 16
    assert pe_version(data[:end]) == "1.2.3.4"
    for size in range(end):
        assert pe_version(data[:size]) is None
    files, errors = _baggage(_bag(1, None, "tool.dll", data=data[: end - 1]))
    assert files == {"M-0083/Baggages/tool.dll": data[: end - 1]}
    assert errors == []


def test_conversion_errors_name_the_reason() -> None:
    with pytest.raises(ConversionError, match="inside itself"):
        run(_with_section(10))
