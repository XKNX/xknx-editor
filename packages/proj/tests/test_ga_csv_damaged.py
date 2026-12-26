"""CSV files of group addresses with stray quotation marks, other line ends and encodings, and
files that are no CSV: every address is read or named, and only a file that is no table is refused."""

import csv
import io
import zipfile
from pathlib import Path

import pytest

from xknxeditor.proj.core.ga_export import (
    GaCsvMisfit,
    GaCsvNoAddresses,
    GaExport,
    format_ga,
    read_group_address_file,
)


def _read(tmp_path: Path, data: str | bytes) -> GaExport:
    path = tmp_path / "in.csv"
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return read_group_address_file(path)


def _names(export: GaExport) -> dict[str, str]:
    return {format_ga(a.address, export.style): a.name for a in export.addresses}


@pytest.mark.parametrize(
    ("text", "names", "swallowed"),
    [
        (
            'A;1/0/1;;;\n"B;1/0/2;;;Foto"\nC;1/0/3;;;\n',
            {"1/0/1": "A", "1/0/3": "C"},
            ("1/0/2",),
        ),
        ('A;1/0/1\nB;1/0/2\n"C;1/0/3\nD;1/0/4\n', {"1/0/1": "A", "1/0/2": "B"}, 2),
        (
            'A;1/0/1\n"B;1/0/2\nC;1/0/3\n"D";1/0/4\n',
            {"1/0/1": "A", "1/0/4": 'B;1/0/2\nC;1/0/3\nD"'},
            ("1/0/2", "1/0/3"),
        ),
        (
            '"A";"1/0/1";"";"";"one\n"B";"1/0/2";"";"";"two"\n"C";"1/0/3"\n',
            {"1/0/1": "A", "1/0/3": "C"},
            ("1/0/2",),
        ),
        (
            'A;1/0/1;;;"one\nB;1/0/2;;;two"\nC;1/0/3;;;\n',
            {"1/0/1": "A", "1/0/3": "C"},
            ("1/0/2",),
        ),
        (
            'A;1/0/1;;;"one\nB;1/0/2;;";;\nC;1/0/3;;;\nD;1/0/4;;;\n',
            {"1/0/1": "A", "1/0/3": "C", "1/0/4": "D"},
            ("1/0/2",),
        ),
        ('A;1;0;1\n"B;1;0;2"\n"C;1;0;3";;;\n', {"1/0/1": "A"}, ("1/0/2", "1/0/3")),
        ('A;1;0;1\n"B;1";0;2\n', {"1/0/1": "A"}, ("1/0/2",)),
        ('"A";"1";"0";"1"\n"B; x;"1";"0";"2"\n', {"1/0/1": "A"}, ("1/0/2",)),
        ('A;5;;;;;\n"B;6;;;;;\nC;7;;;;;"\n', {"5": "A"}, ("6", "7")),
        (
            'Address;Room;Group name\n1/0/1;Hall;A\n;"B;1/0/2"\n',
            {"1/0/1": "A"},
            ("1/0/2",),
        ),
        ('A;1/0/1\nDisplay 5";1/0/2\n', {"1/0/1": "A", "1/0/2": 'Display 5"'}, ()),
    ],
    ids=[
        "a row in one cell",
        "up to the end of the file",
        "up to the next mark",
        "closing one missing",
        "two rows in one description",
        "two rows in one with more columns",
        "address in three columns",
        "part of the address in the name",
        "name with a separator",
        "free style",
        "by heading",
        "inch mark",
    ],
)
def test_an_address_a_stray_quotation_mark_has_swallowed_is_named(
    tmp_path: Path, text: str, names: dict[str, str], swallowed: tuple[str, ...] | int
) -> None:
    export = _read(tmp_path, text)
    assert _names(export) == names
    if isinstance(swallowed, int):
        assert len(export.swallowed) == swallowed
    else:
        assert export.swallowed == swallowed
    # A row is not named a second time with all its text.
    assert export.invalid == ()


def test_a_file_whose_addresses_are_all_swallowed_is_refused(tmp_path: Path) -> None:
    """The main group that is left is no address of the free style."""
    rows = '"House";1;;\nFloor;1;0;"\nA;1;0;1\nB;1;0;2\n'
    with pytest.raises(GaCsvNoAddresses):
        _read(tmp_path, rows)


def test_a_row_without_a_recognizable_address_stays_an_invalid_one(
    tmp_path: Path,
) -> None:
    export = _read(tmp_path, 'Address;Room;Group name\n1/0/1;;A\n;"0;5";Lamp\n')
    assert (export.invalid, export.swallowed) == (("Lamp",), ())


@pytest.mark.parametrize("quoting", [csv.QUOTE_MINIMAL, csv.QUOTE_ALL])
@pytest.mark.parametrize("layout", ["1/1", "1/3", "3/1", "3/3"])
def test_every_address_is_read_or_named_wherever_a_mark_is_missing_or_too_many(
    tmp_path: Path, layout: str, quoting: int
) -> None:
    entries = [
        ("Lamp", ""),
        ('Display 5"', "first\nsecond"),
        ("Decke, links; aus", ""),
        ("Socket", 'the "new" one'),
        ("Blind", ""),
    ]
    names, _, places = layout.partition("/")
    rows = [
        [
            *(["", ""] if names == "3" else []),
            name,
            *(["1", "0", str(sub)] if places == "3" else [f"1/0/{sub}"]),
            *["", "", description, "DPST-1-1", "Auto"],
        ]
        for sub, (name, description) in enumerate(entries, 1)
    ]
    file = io.StringIO()
    csv.writer(file, delimiter=";", quoting=quoting).writerows(rows)  # type: ignore[arg-type]
    text = file.getvalue()
    addresses = {f"1/0/{sub}" for sub in range(1, 6)}
    correct = _read(tmp_path, text)
    assert set(_names(correct)) == addresses
    assert correct.swallowed == ()
    damaged = [text[:at] + '"' + text[at:] for at in range(len(text) + 1)]
    damaged += [text[:at] + text[at + 1 :] for at, c in enumerate(text) if c == '"']
    for case in damaged:
        try:
            export = _read(tmp_path, case)
        except (GaCsvMisfit, GaCsvNoAddresses):
            continue
        assert addresses <= {*_names(export), *export.swallowed, *export.invalid}, case


@pytest.mark.parametrize("end", ["\r\n", "\n"])
@pytest.mark.parametrize(
    "description",
    [
        "first\r\nsecond",
        "first\nsecond\n\nfourth",
        "first\rsecond",
        "left; right\nTaste 1;2;3",
        "see\nB;1/0/9",
        'the "new"\n"one"',
        '"',
        '";"\n";"',
    ],
)
def test_a_description_keeps_its_line_breaks_and_marks(
    tmp_path: Path, description: str, end: str
) -> None:
    text = '"' + description.replace('"', '""') + '"'
    for tail in ("", ";DPST-1-1;Auto"):
        rows = [f"A;1/0/1;;;{text}{tail}", f"B;1/0/2;;;{text}{tail}"]
        export = _read(tmp_path, "".join(row + end for row in rows))
        assert _names(export) == {"1/0/1": "A", "1/0/2": "B"}
        assert {a.description for a in export.addresses} == {description}
        assert export.invalid == export.left_out == export.swallowed == ()


def test_rows_without_an_address_are_no_entries(tmp_path: Path) -> None:
    text = (
        'Group name;Address;Central;Unfiltered;Description\n"Raum ""Nord""";;;;\n;;;;\n'
        'A;1/0/1;;;\nKitchen, 2nd floor;;;;0,5 A\n"Hall; 2nd floor";;;;\n'
    )
    export = _read(tmp_path, text)
    assert _names(export) == {"1/0/1": "A"}
    assert export.invalid == export.swallowed == ()


def test_old_mac_line_ends(tmp_path: Path) -> None:
    export = _read(
        tmp_path, '"Group name";"Address"\r"A";"1/0/1";"";"";"one\rtwo"\rB;1/0/2\r'
    )
    assert [(a.name, a.description) for a in export.addresses] == [
        ("A", "one\ntwo"),
        ("B", ""),
    ]


def test_a_lone_carriage_return_in_a_cell_is_a_space(tmp_path: Path) -> None:
    export = _read(tmp_path, "A;1/0/1;;;one\rtwo;DPST-1-1;Auto\r\nB;1/0/2\r\n")
    assert [(a.name, a.description, a.datapoint_type) for a in export.addresses] == [
        ("A", "one two", "DPST-1-1"),
        ("B", "", None),
    ]
    assert export.swallowed == ()


def test_rows_with_different_line_ends_are_read_or_named(tmp_path: Path) -> None:
    export = _read(tmp_path, "A;1/0/1\nB;1/0/2\rC;1/0/3\nD;1/0/4\n")
    assert _names(export) == {"1/0/1": "A", "1/0/4": "D"}
    assert export.swallowed == ("1/0/2", "1/0/3")


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_utf_16(tmp_path: Path, encoding: str) -> None:
    text = "\ufeffKüche ☀\t1/0/1\r\nB\t1/0/2\r\n"
    export = _read(tmp_path, text.encode(encoding))
    assert _names(export) == {"1/0/1": "Küche ☀", "1/0/2": "B"}


def test_a_very_long_cell(tmp_path: Path) -> None:
    long = "x" * 200_000
    export = _read(tmp_path, f"A;1/0/1;;;{long}\nB;1/0/2;;;\n")
    assert [(a.name, a.description) for a in export.addresses] == [
        ("A", long),
        ("B", ""),
    ]


def _workbook() -> bytes:
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "A;1/0/1\r\nB;1/0/2\r\n")
    return file.getvalue()


@pytest.mark.parametrize(
    "data",
    [
        b"",
        _workbook(),
        b"SQLite format 3\0A;1/0/1\nB;1/0/2\n",
        "A;1/0/1\n".encode("utf-16-le"),
        b"%PDF-1.7\r%\xe2\xe3\xcf\xd3\r\n",
        b'<?xml version="1.0" encoding="nope"?><a/>',
        b"<GroupAddress-Export",
    ],
    ids=["empty", "xlsx", "xknx", "utf-16 without bom", "pdf", "encoding", "xml"],
)
def test_a_file_that_is_no_table_is_refused(tmp_path: Path, data: bytes) -> None:
    with pytest.raises(GaCsvNoAddresses):
        _read(tmp_path, data)
