"""CSV tables of group addresses with columns of their own: read by their headings, or refused when
they are read by position and the content does not fit."""

from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, import_ga_export
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_export import (
    CSV_LAYOUTS,
    CsvHeadings,
    GaCsvMisfit,
    GaCsvNoAddresses,
    GaExport,
    fold_heading,
    read_group_address_file,
    write_ga_csv,
)

_HEADINGS: CsvHeadings = {
    "name": ("Name", "Nom", "Ad"),
    "address": ("Address", "Group Address", "Adresse", "Gruppenadresse"),
    "description": ("Description", "Beschreibung", "Tanım"),  # noqa: RUF001
    "datapoint_type": ("Data Type", "Datentyp", "DPT", "Veri Tipi"),
}
_ROOMS = [
    ["No.", "Name", "Room", "Address", "Data type"],
    ["1", "Ceiling", "Kitchen", "1/0/1", "1.001"],
    ["2", "Socket", "Kitchen", "1/0/2", "DPST-1-1"],
]


def _table(
    tmp_path: Path, rows: list[list[str]], separator: str = ";", bom: bool = False
) -> Path:
    path = tmp_path / "in.csv"
    text = "".join(separator.join(row) + "\r\n" for row in rows)
    path.write_bytes(text.encode("utf-8-sig" if bom else "utf-8"))
    return path


def _read(
    tmp_path: Path, rows: list[list[str]], headings: CsvHeadings | None = _HEADINGS
) -> GaExport:
    return read_group_address_file(_table(tmp_path, rows), headings)


def _values(export: GaExport) -> list[tuple[int, str, str | None, str]]:
    return [
        (a.address, a.name, a.datapoint_type, a.description) for a in export.addresses
    ]


@pytest.mark.parametrize("bom", [False, True])
@pytest.mark.parametrize("separator", [",", ";", "\t"])
def test_a_table_with_columns_of_its_own(
    tmp_path: Path, separator: str, bom: bool
) -> None:
    path = _table(tmp_path, _ROOMS, separator, bom)
    export = read_group_address_file(path, _HEADINGS)
    assert _values(export) == [
        (2049, "Ceiling", "DPST-1-1", ""),
        (2050, "Socket", "DPST-1-1", ""),
    ]
    assert export.left_out == ("No.", "Room")
    assert export.invalid == export.unknown_types == ()


@pytest.mark.parametrize("bom", [False, True])
@pytest.mark.parametrize("separator", [",", ";", "\t"])
def test_the_address_before_the_name(tmp_path: Path, separator: str, bom: bool) -> None:
    path = _table(tmp_path, [["Address", "Name"], ["1/0/1", "A"]], separator, bom)
    export = read_group_address_file(path, _HEADINGS)
    assert _values(export) == [(2049, "A", None, "")]
    assert export.left_out == ()


@pytest.mark.parametrize("bom", [False, True])
@pytest.mark.parametrize("separator", [",", ";", "\t"])
@pytest.mark.parametrize(
    ("heading", "value"), [("Data type", "1.001"), ("Description", "At the door")]
)
def test_name_and_address_first_as_in_an_export(
    tmp_path: Path, separator: str, bom: bool, heading: str, value: str
) -> None:
    rows = [["Name", "Address", heading], ["A", "1/0/1", value]]
    with pytest.raises(GaCsvMisfit) as raised:
        read_group_address_file(_table(tmp_path, rows, separator, bom), _HEADINGS)
    assert (raised.value.column, raised.value.value) == ("central", value)


def test_a_data_type_that_looks_like_a_yes_is_refused_by_its_heading(
    tmp_path: Path,
) -> None:
    rows = [["Name", "Address", "Data type"], ["A", "1/0/1", ""], ["B", "1/0/2", "1"]]
    with pytest.raises(GaCsvMisfit) as raised:
        _read(tmp_path, rows)
    assert (raised.value.column, raised.value.value) == ("central", "1")
    # Without a heading it is one, and an empty column loses nothing.
    export = _read(tmp_path, [["Name", "Address", "Foo"], *rows[1:]])
    assert [a.central for a in export.addresses] == [None, True]
    assert len(_read(tmp_path, rows[:2]).addresses) == 1


@pytest.mark.parametrize("column", ["central", "unfiltered"])
def test_a_text_in_the_place_of_a_flag_is_refused_without_a_header(
    tmp_path: Path, column: str
) -> None:
    cells = ["Kitchen"] if column == "central" else ["", "Kitchen"]
    with pytest.raises(GaCsvMisfit) as raised:
        _read(tmp_path, [["A", "1/0/1", *cells]])
    assert raised.value.column == column


@pytest.mark.parametrize("value", ["", "1", "true", "TRUE", "x", "0", "False", "no"])
def test_a_flag_is_not_refused(tmp_path: Path, value: str) -> None:
    (address,) = _read(tmp_path, [["A", "1/0/1", value]]).addresses
    assert address.central is (
        None if not value else value.lower() in ("1", "true", "x")
    )


@pytest.mark.parametrize(
    ("yes", "no"),
    [
        ("SAND", "FALSK"),
        ("WAHR", "FALSCH"),
        ("ΑΛΗΘΗΣ", "ΨΕΥΔΗΣ"),
        ("VERDADERO", "FALSO"),
        ("TOSI", "EPÄTOSI"),
        ("VRAI", "FAUX"),
        ("IGAZ", "HAMIS"),
        ("SATT", "ÓSATT"),
        ("VERO", "FALSO"),
        ("SANN", "USANN"),
        ("WAAR", "ONWAAR"),
        ("PRAWDA", "FAŁSZ"),
        ("VERDADEIRO", "FALSO"),
        ("ADEVĂRAT", "FALS"),
        ("ИСТИНА", "ЛОЖЬ"),
        ("PRAVDA", "NEPRAVDA"),
        ("SAKTË", "PASAKTË"),
        ("SANT", "FALSKT"),
        ("DOĞRU", "YANLIŞ"),
        ("ІСТИНА", "ХИБНІСТЬ"),
        # Typed by hand.
        ("Doğru", "Yanlış"),  # noqa: RUF001 - Turkish
        (" wahr ", "falsch"),
        ("Αληθής", "Ψευδής"),
    ],
)
def test_a_flag_as_a_spreadsheet_of_another_language_writes_it(
    tmp_path: Path, yes: str, no: str
) -> None:
    rows = [["A", "1/0/1", yes, no], ["B", "1/0/2", no, yes]]
    first, second = _read(tmp_path, rows).addresses
    assert (first.central, first.unfiltered) == (True, False)
    assert (second.central, second.unfiltered) == (False, True)


def test_unknown_headings_are_no_reason_to_refuse(tmp_path: Path) -> None:
    export = _read(tmp_path, [["Foo", "Bar", "Baz"], ["A", "1/0/1", "true"]])
    assert _values(export) == [(2049, "A", None, "")]
    assert export.addresses[0].central is True


@pytest.mark.parametrize(
    "header",
    [
        ["No.", "Name", "Name", "Address"],
        ["Address", "Name", "Room", "Group address"],
    ],
)
def test_a_heading_that_is_there_twice_makes_the_position_count(
    tmp_path: Path, header: list[str]
) -> None:
    export = _read(tmp_path, [header, ["", "", "Third", "1/0/1"]])
    # By position, the third column has the name.
    assert _values(export) == [(2049, "Third", None, "")]


def test_a_data_type_in_the_place_of_the_name_is_refused(tmp_path: Path) -> None:
    """The heading is there twice, so the position counts, and the third column has the name."""
    header = ["DPT", "Name", "Data type", "Address"]
    with pytest.raises(GaCsvMisfit) as raised:
        _read(tmp_path, [header, ["", "A", "1.001", "1/0/1"]])
    assert (raised.value.column, raised.value.value) == ("name", "1.001")


def test_a_word_with_two_meanings_makes_the_position_count(tmp_path: Path) -> None:
    headings: CsvHeadings = {**_HEADINGS, "description": ("Name",)}
    rows = [["No.", "Name", "Room", "Address"], ["1", "A", "Kitchen", "1/0/1"]]
    assert _values(_read(tmp_path, rows, headings)) == [(2049, "Kitchen", None, "")]
    assert _values(_read(tmp_path, rows)) == [(2049, "A", None, "")]


@pytest.mark.parametrize(
    "header",
    [
        ["GRUPPENADRESSE", " beschreibung ", "NAME", "dpt"],
        ["  Group   Address", "TANIM", "ad", "VERİ TİPİ"],
        ["adresse", "Description", "NOM", "Data\N{NO-BREAK SPACE}type"],
    ],
)
def test_headings_of_several_languages_whatever_their_capitals(
    tmp_path: Path, header: list[str]
) -> None:
    export = _read(tmp_path, [header, ["1/0/1", "Text", "A", "5.001"]])
    assert _values(export) == [(2049, "A", "DPST-5-1", "Text")]


def test_headings_are_compared_without_accents() -> None:
    assert fold_heading("Όνομα") == fold_heading("Όνομα".upper())
    assert fold_heading("Όνομα") == fold_heading("ονομα")
    assert fold_heading("Descripción") == fold_heading("DESCRIPCION")
    assert fold_heading("Name") != fold_heading("Nam")


def test_the_headings_of_the_exports_need_no_words(tmp_path: Path) -> None:
    rows = [
        ["DatapointType", "Description", "Address", "Group name"],
        ["1.001", "Text", "1/0/1", "A"],
    ]
    assert _values(_read(tmp_path, rows, None)) == [(2049, "A", "DPST-1-1", "Text")]


def test_a_second_address_column_is_not_taken_for_the_layout(tmp_path: Path) -> None:
    """The fourth column looks like the address of an export with three names."""
    rows = [["Name", "Address", "Room", "Old"], ["A", "1/0/1", "Kitchen", "1/0/9"]]
    export = _read(tmp_path, rows)
    assert _values(export) == [(2049, "A", None, "")]
    assert export.left_out == ("Room", "Old")


def test_free_addresses_beside_a_number(tmp_path: Path) -> None:
    """The three numbers look like an address over three columns."""
    rows = [["Name", "Address", "DPT", "Floor"], ["A", "5", "1", "2"]]
    export = _read(tmp_path, rows)
    assert export.style is GroupAddressStyle.FREE
    assert _values(export) == [(5, "A", "DPT-1", "")]
    # One heading over the three columns of the address is the layout.
    rows = [["Name", "Address", "", ""], ["A", "5", "1", "2"]]
    export = _read(tmp_path, rows)
    assert _values(export) == [((5 << 11) + (1 << 8) + 2, "A", None, "")]


def test_groups_in_a_table(tmp_path: Path) -> None:
    rows = [
        ["Address", "Name", "Description"],
        ["1/-/-", "Light", "All"],
        ["1/2/-", "Ground floor", ""],
        ["1/2/3", "Kitchen", ""],
    ]
    export = _read(tmp_path, rows)
    (main,) = export.ranges
    assert (main.name, main.description) == ("Light", "All")
    assert [middle.name for middle in main.children] == ["Ground floor"]
    assert [a.name for a in export.addresses] == ["Kitchen"]


def test_rows_without_a_valid_address_are_named(tmp_path: Path) -> None:
    rows = [
        ["Address", "Name"],
        ["1/0/1", "A"],
        ["", ""],
        ["tbd", "B"],
        ["", "C"],
        ["32/0/1", "D"],
        ["1/0/2"],
    ]
    export = _read(tmp_path, rows)
    assert [a.name for a in export.addresses] == ["A", ""]
    assert sorted(export.invalid) == ["32/0/1", "C", "tbd"]


def test_a_text_that_is_no_data_type_is_named(tmp_path: Path) -> None:
    rows = [
        ["Address", "Name", "DPT"],
        ["1/0/1", "A", "Switch"],
        ["1/0/2", "B", "Switch"],
        ["1/0/3", "C", "1.001"],
    ]
    export = _read(tmp_path, rows)
    assert export.unknown_types == ("Switch",)
    assert [a.datapoint_type for a in export.addresses] == [None, None, "DPST-1-1"]
    by_position = [["C", "1/0/3", "", "", "", "Switch"]]
    assert _read(tmp_path, by_position).unknown_types == ("Switch",)
    xml = tmp_path / "in.xml"
    xml.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupAddress Name="A" Address="1/0/1" DPTs="Switch" /></GroupAddress-Export>'
    )
    assert read_group_address_file(xml).unknown_types == ("Switch",)


def test_columns_left_out_are_named_only_with_content(tmp_path: Path) -> None:
    rows = [["Address", "Name", "Empty", "", "Room"], ["1/0/1", "A", "", "?", "K"]]
    assert _read(tmp_path, rows).left_out == ("#4", "Room")


def test_columns_a_layout_has_no_use_for_are_named(tmp_path: Path) -> None:
    header = ["Name", "Address", "", "", "Description", "DPT", "Room", "Floor", "Empty"]
    export = _read(tmp_path, [header, ["A", "1/0/1", *[""] * 4, "K", "1", ""]])
    assert export.left_out == ("Room", "Floor")
    export = _read(tmp_path, [header, ["A", "1/0/1", *[""] * 4, "Auto", "", ""]])
    assert export.left_out == ()
    rows = [["No.", "Room", "Name", "Address"], ["1", "Kitchen", "A", "1/0/1"]]
    export = _read(tmp_path, rows)
    assert _values(export) == [(2049, "A", None, "")]
    assert export.left_out == ("No.", "Room")


def test_a_table_without_addresses(tmp_path: Path) -> None:
    for rows in (
        [["Address", "Name"]],
        [["Address", "Name"], ["tbd", "A"]],
        [["Foo", "Bar"], ["1/0/1", "A"]],
        [],
    ):
        with pytest.raises(GaCsvNoAddresses):
            _read(tmp_path, rows)


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("separator", [",", ";", "\t"])
@pytest.mark.parametrize("layout", CSV_LAYOUTS)
@pytest.mark.parametrize("style", list(GroupAddressStyle))
def test_exports_are_read_as_without_the_headings(
    tmp_path: Path,
    layout: str,
    separator: str,
    header: bool,
    style: GroupAddressStyle,
) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0001", group_address_style=style)
    text = {"ThreeLevel": "1/2/3", "TwoLevel": "1/3", "Free": "2563"}[style.value]
    xml = tmp_path / "in.xml"
    xml.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f'<GroupAddress Name="A" Address="{text}" DPTs="DPST-5-1" Central="true"'
        ' Description="Text" Security="On" /></GroupAddress-Export>'
    )
    svc.import_group_addresses(pid, 0, read_group_address_file(xml))
    svc.close(pid)
    out = tmp_path / "out.csv"
    write_ga_csv(
        tmp_path / "p.xknx", out, layout=layout, separator=separator, header=header
    )
    export = read_group_address_file(out, _HEADINGS)
    (address,) = export.addresses
    assert (address.name, address.datapoint_type, address.description) == (
        "A",
        "DPST-5-1",
        "Text",
    )
    assert (address.central, address.security) == (True, "On")
    assert export.left_out == export.invalid == export.unknown_types == ()


def test_a_new_project_from_a_table(tmp_path: Path) -> None:
    made = import_ga_export(
        _table(tmp_path, _ROOMS), tmp_path / "p.xknx", headings=_HEADINGS
    )
    assert (made.added, made.left_out) == (2, ("No.", "Room"))
    svc = ProjectService()
    pid = svc.open(tmp_path / "p.xknx")
    assert [(a.text, a.name) for a in svc.group_addresses(pid)] == [
        ("1/0/1", "Ceiling"),
        ("1/0/2", "Socket"),
    ]
    svc.close(pid)


def test_a_refused_table_leaves_the_file_at_the_destination(tmp_path: Path) -> None:
    dest = tmp_path / "p.xknx"
    dest.write_text("here before")
    source = _table(tmp_path, [["Name", "Address", "DPT"], ["A", "1/0/1", "1.001"]])
    with pytest.raises(GaCsvMisfit):
        import_ga_export(source, dest, headings=_HEADINGS)
    assert dest.read_text() == "here before"
