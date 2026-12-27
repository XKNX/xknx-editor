"""Group address files: the XML and CSV export formats read alike, and an import into an open
project adds and updates folders and addresses as one undo step."""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import event as sa_event

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_export import (
    CSV_LAYOUTS,
    GaCsvExport,
    read_group_address_file,
    write_ga_csv,
    write_ga_export,
)
from xknxeditor.proj.models import ComObject, GroupAddress, Segment

_XML = """﻿<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">
  <!--GroupRange:-->
  <!--  @Name: The name of the group range (1 to 255 characters)-->
  <!--  @RangeStart: The inclusive start address of the range as specified in free group address style-->
  <!--  @RangeEnd: The inclusive end address of the range as specified in free group address style-->
  <!--  @Description: The group ranges' description if available-->
  <!--GroupAddress:-->
  <!--  @Name: The name of the group range (1 to 255 characters)-->
  <!--  @Address: The address as specified either in three-level (1/2/3 or two-level (1/3) or numeric (12345) or hexadecimal ($1Fa3 or 0x1fa3) group address value-->
  <!--  @Central: True if the group address has the Central flag set-->
  <!--  @Unfiltered: True if the group address has the Unfiltered flag set-->
  <!--  @Description: The group addresses' description if available-->
  <!--  @DTPs: The Data Point Types associated with the group address if available, comma separated, e.g. '1.001, 1.002'-->
  <GroupRange Name="Zentral" RangeStart="1" RangeEnd="2047">
    <GroupRange Name="Szenen" RangeStart="1" RangeEnd="255">
      <GroupAddress Name="Diagnose" Address="0/0/1" DPTs="DPST-5-5" />
      <GroupAddress Name="Binäruhr" Address="0/0/8" DPTs="DPST-1-1" />
    </GroupRange>
  </GroupRange>
  <GroupRange Name="Licht" RangeStart="2048" RangeEnd="4095">
    <GroupRange Name="EG" RangeStart="2048" RangeEnd="2303">
      <GroupAddress Name="Wohnen" Address="1/0/1" DPTs="DPST-1-1" Security="Off" />
    </GroupRange>
  </GroupRange>
</GroupAddress-Export>"""

_XML_WITHOUT_DPT = (
    _XML.replace(' DPTs="DPST-5-5"', "")
    .replace(' DPTs="DPST-1-1"', "")
    .replace(' Security="Off"', "")
)

_CSV_ROWS = [
    ("Zentral", "", "", "0/-/-", "", "", "", "", "Auto"),
    ("", "Szenen", "", "0/0/-", "", "", "", "", "Auto"),
    ("", "", "Diagnose", "0/0/1", "", "", "", "DPST-5-5", "Auto"),
    ("", "", "Binäruhr", "0/0/8", "", "", "", "DPST-1-1", "Auto"),
    ("Licht", "", "", "1/-/-", "", "", "", "", "Auto"),
    ("", "EG", "", "1/0/-", "", "", "", "", "Auto"),
    ("", "", "Wohnen", "1/0/1", "", "", "", "DPST-1-1", "Off"),
]


def _csv(columns: int) -> bytes:
    lines = ["\t".join(f'"{cell}"' for cell in row[:columns]) for row in _CSV_ROWS]
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


def _file(tmp_path: Path, name: str, data: bytes | str) -> Path:
    path = tmp_path / name
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def _tree(export):  # type: ignore[no-untyped-def]
    def flat(ranges, depth=0):  # type: ignore[no-untyped-def]
        for r in ranges:
            yield (depth, r.name, r.range_start, r.range_end)
            yield from flat(r.children, depth + 1)

    return list(flat(export.ranges))


@pytest.fixture(name="files")
def fixture_files(tmp_path: Path) -> dict[str, Path]:
    return {
        "xml": _file(tmp_path, "ga.xml", _XML),
        "xml_without_dpt": _file(tmp_path, "ga4.xml", _XML_WITHOUT_DPT),
        "csv": _file(tmp_path, "ga.csv", _csv(9)),
        "csv_4_columns": _file(tmp_path, "ga3.csv", _csv(4)),
    }


def test_all_formats_read_alike(files: dict[str, Path]) -> None:
    exports = {key: read_group_address_file(path) for key, path in files.items()}
    reference = exports["xml"]
    assert reference.style is GroupAddressStyle.THREE_LEVEL
    for key, export in exports.items():
        assert export.style is GroupAddressStyle.THREE_LEVEL, key
        assert _tree(export) == _tree(reference), key
        assert [(a.address, a.name) for a in export.addresses] == [
            (1, "Diagnose"),
            (8, "Binäruhr"),
            (2049, "Wohnen"),
        ], key
    for key in ("xml", "csv"):
        addresses = exports[key].addresses
        assert [a.datapoint_type for a in addresses] == [
            "DPST-5-5",
            "DPST-1-1",
            "DPST-1-1",
        ]
        assert [a.security for a in addresses] == [None, None, "Off"]
    for key in ("xml_without_dpt", "csv_4_columns"):
        assert all(a.datapoint_type is None for a in exports[key].addresses)


def test_csv_with_semicolons_and_utf8(tmp_path: Path) -> None:
    text = '"Licht";"";"";"1/-/-"\n"";"EG";"";"1/0/-"\n"";"";"Küche";"1/0/2"\n'
    export = read_group_address_file(_file(tmp_path, "semi.csv", text))
    assert [(a.address, a.name) for a in export.addresses] == [(2050, "Küche")]
    assert _tree(export) == [(0, "Licht", 2048, 4095), (1, "EG", 2048, 2303)]


def test_csv_without_addresses_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        read_group_address_file(_file(tmp_path, "empty.csv", '"a";"b"\n'))


def _new(tmp_path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    return svc, svc.create(tmp_path / "p.xknx", "P-0001")


def _state(
    svc: ProjectService, pid: str
) -> tuple[list[tuple[str, str]], dict[str, tuple]]:
    names = [(r.name, str(r.range_start)) for r in svc.group_ranges(pid, 0)]
    gas = {
        ga.text: (ga.name, ga.datapoint_type, ga.description)
        for ga in svc.group_addresses(pid)
    }
    return names, gas


def test_import_adds_updates_and_undoes_in_one_step(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    svc, pid = _new(tmp_path)
    existing = svc.create_group_address(pid, 0, 2049, "Alt")
    before = _state(svc, pid)

    event = svc.import_group_addresses(
        pid, 0, read_group_address_file(files["csv"]), label="Import"
    )
    assert (event.added, event.updated, event.skipped) == (2, 1, 0)
    folders, gas = _state(svc, pid)
    assert [name for name, _start in folders] == ["Zentral", "Licht"]
    assert gas == {
        "0/0/1": ("Diagnose", "DPST-5-5", ""),
        "0/0/8": ("Binäruhr", "DPST-1-1", ""),
        "1/0/1": ("Wohnen", "DPST-1-1", ""),
    }
    assert any(ga.id == existing for ga in svc.group_addresses(pid))

    svc.undo(pid)
    assert _state(svc, pid) == before
    svc.redo(pid)
    assert _state(svc, pid) == (folders, gas)


def test_import_keeps_values_the_file_has_not(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    svc, pid = _new(tmp_path)
    svc.import_group_addresses(pid, 0, read_group_address_file(files["xml"]))
    svc.import_group_addresses(pid, 0, read_group_address_file(files["csv_4_columns"]))
    _folders, gas = _state(svc, pid)
    assert gas["1/0/1"] == ("Wohnen", "DPST-1-1", "")


def test_import_rejects_another_address_style(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "two.xknx", "P-0002", group_address_style=GroupAddressStyle.TWO_LEVEL
    )
    with pytest.raises(ValueError):
        svc.import_group_addresses(pid, 0, read_group_address_file(files["xml"]))


def test_import_then_export_reproduces_the_file(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    svc, pid = _new(tmp_path)
    svc.import_group_addresses(pid, 0, read_group_address_file(files["xml"]))
    project = tmp_path / "p.xknx"
    svc.close(pid)
    with sqlite3.connect(project) as db:
        assert db.execute(
            "select security_mode from group_addresses where address = 2049"
        ).fetchone() == ("Off",)
    out = tmp_path / "out.xml"
    write_ga_export(project, out)
    expected = _XML.replace("\n", "\r\n").encode("utf-8")
    assert out.read_bytes() == expected


def _project_from(tmp_path: Path, source: Path) -> Path:
    svc, pid = _new(tmp_path)
    svc.import_group_addresses(pid, 0, read_group_address_file(source))
    svc.close(pid)
    return tmp_path / "p.xknx"


def test_csv_export_3_1_reproduces_the_file(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    out = tmp_path / "out.csv"
    write_ga_csv(_project_from(tmp_path, files["xml"]), out)
    assert out.read_bytes() == files["csv"].read_bytes()


def test_csv_export_layouts(tmp_path: Path, files: dict[str, Path]) -> None:
    project = _project_from(tmp_path, files["xml"])
    out = tmp_path / "out.csv"
    write_ga_csv(project, out, layout="3/3", separator=";", header=True)
    lines = out.read_bytes().decode("cp1252").split("\r\n")
    assert lines[0] == (
        '"Main";"Middle";"Sub";"Main";"Middle";"Sub";"Central";"Unfiltered";'
        '"Description";"DatapointType";"Security"'
    )
    assert lines[1:4] == [
        '"Zentral";"";"";"0";"";"";"";"";"";"";"Auto"',
        '"";"Szenen";"";"0";"0";"";"";"";"";"";"Auto"',
        '"";"";"Diagnose";"0";"0";"1";"";"";"";"DPST-5-5";"Auto"',
    ]
    write_ga_csv(project, out, layout="1/1", separator=",")
    lines = out.read_bytes().decode("cp1252").split("\r\n")
    assert lines[:3] == [
        '"Zentral","0/-/-","","","","","Auto"',
        '"Szenen","0/0/-","","","","","Auto"',
        '"Diagnose","0/0/1","","","","DPST-5-5","Auto"',
    ]


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("separator", ["\t", ",", ";"])
@pytest.mark.parametrize("layout", CSV_LAYOUTS)
def test_csv_export_reads_back(
    tmp_path: Path, files: dict[str, Path], layout: str, separator: str, header: bool
) -> None:
    out = tmp_path / "out.csv"
    write_ga_csv(
        _project_from(tmp_path, files["xml"]),
        out,
        layout=layout,
        separator=separator,
        header=header,
    )
    export = read_group_address_file(out)
    reference = read_group_address_file(files["xml"])
    assert export.style is GroupAddressStyle.THREE_LEVEL
    assert _tree(export) == _tree(reference)
    assert [
        (a.address, a.name, a.datapoint_type, a.security) for a in export.addresses
    ] == [
        (a.address, a.name, a.datapoint_type, a.security) for a in reference.addresses
    ]
    assert export.invalid == ()


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("layout", CSV_LAYOUTS)
def test_csv_export_of_free_addresses_reads_back(
    tmp_path: Path, layout: str, header: bool
) -> None:
    source = _xml(
        tmp_path,
        "free.xml",
        '<GroupAddress Name="A" Address="2049" DPTs="DPST-1-1" Description="One" />'
        '<GroupAddress Name="B" Address="2050" DPTs="DPST-5-1" Description="Two"'
        ' Central="true" />'
        '<GroupAddress Name="C" Address="5000" DPTs="DPST-9-1" Description="Three" />',
    )
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "p.xknx", "P-0001", group_address_style=GroupAddressStyle.FREE
    )
    svc.import_group_addresses(pid, 0, read_group_address_file(source))
    svc.close(pid)
    out = tmp_path / "out.csv"
    write_ga_csv(tmp_path / "p.xknx", out, layout=layout, header=header)

    export = read_group_address_file(out)

    assert export.style is GroupAddressStyle.FREE
    assert [
        (a.address, a.name, a.datapoint_type, a.description, a.central)
        for a in export.addresses
    ] == [
        (2049, "A", "DPST-1-1", "One", None),
        (2050, "B", "DPST-5-1", "Two", True),
        (5000, "C", "DPST-9-1", "Three", None),
    ]
    assert export.invalid == ()


@pytest.mark.parametrize(
    ("text", "invalid"),
    [
        (
            "Group name;Address\nLicht;1/-/-\nEG;1/0/-\nA;1/0/1\n;\n"
            "B;1.0.2\nC;1/0/2/3\n",
            ("1.0.2", "1/0/2/3"),
        ),
        (
            "Group name;Main;Middle;Sub\nLicht;1;;\nEG;1;0;\nA;1;0;1\nB;1;0;2\n;;;\n"
            "C;1;0;a\n",
            ("1/0/a",),
        ),
        (
            "Main;Middle;Sub;Address\nLicht;;;1/-/-\n;EG;;1/0/-\n;;A;1/0/1\n;;;\n"
            ";;B;1/x/1\n",
            ("1/x/1",),
        ),
    ],
    ids=["1/1", "1/3", "3/1"],
)
def test_csv_rows_that_do_not_fit_the_layout_are_named(
    tmp_path: Path, text: str, invalid: tuple[str, ...]
) -> None:
    export = read_group_address_file(_file(tmp_path, "in.csv", text))
    assert export.addresses[0].address == 2049
    assert _tree(export) == [(0, "Licht", 2048, 4095), (1, "EG", 2048, 2303)]
    assert export.invalid == invalid


_MAIN_AND_MIDDLE = [(0, "Licht", 2048, 4095), (1, "EG", 2048, 2303)]


@pytest.mark.parametrize(
    ("header", "text", "tree", "addresses"),
    [
        (
            "Group name;Main;Middle;Sub;Central;Unfiltered;Description\n",
            "Licht;1;;;;;\nEG;1;0;;;;\nA;1;0;1;;;d\nB;1;0;2;;;d\n",
            _MAIN_AND_MIDDLE,
            [(2049, "A", "d"), (2050, "B", "d")],
        ),
        (
            "Main;Middle;Sub;Address;Central;Unfiltered;Description\n",
            "Licht;;;1/-/-;;;\n;101;;1/0/-;;;\n;;A;1/0/1;;;d\n",
            [(0, "Licht", 2048, 4095), (1, "101", 2048, 2303)],
            [(2049, "A", "d")],
        ),
        (
            "Group name;Main;Middle;Sub;Central;Unfiltered;Description\n",
            "Licht;1;;;;;\nJalousie;2;;;;;\nHeizung;3;;;;;\nEG;1;0;;;;\nA;1;0;1;;;d\n",
            [
                *_MAIN_AND_MIDDLE,
                (0, "Jalousie", 4096, 6143),
                (0, "Heizung", 6144, 8191),
            ],
            [(2049, "A", "d")],
        ),
    ],
    ids=["1/3", "3/1 with a number as name", "1/3 with mostly main groups"],
)
@pytest.mark.parametrize("with_header", [False, True])
def test_csv_with_seven_columns_keeps_its_layout(
    tmp_path: Path,
    header: str,
    text: str,
    tree: list[tuple[int, str, int, int]],
    addresses: list[tuple[int, str, str]],
    with_header: bool,
) -> None:
    """Without datapoint type and security these rows are as long as a full 1/1 row."""
    path = _file(tmp_path, "in.csv", header + text if with_header else text)
    export = read_group_address_file(path)
    assert export.style is GroupAddressStyle.THREE_LEVEL
    assert _tree(export) == tree
    assert [(a.address, a.name, a.description) for a in export.addresses] == addresses
    assert export.invalid == ()


def test_free_style_csv_with_seven_columns_keeps_its_values(tmp_path: Path) -> None:
    """Layout 1/3 without datapoint type and security, not a full 1/1 row."""
    text = "A;2049;;;;;d\nB;2050;;;true;;On\n"
    export = read_group_address_file(_file(tmp_path, "in.csv", text))
    assert export.style is GroupAddressStyle.FREE
    assert [
        (a.address, a.name, a.description, a.central, a.security)
        for a in export.addresses
    ] == [(2049, "A", "d", None, None), (2050, "B", "On", True, None)]


def test_an_address_more_than_once_in_the_file_counts_once(tmp_path: Path) -> None:
    rows = [("A1", "1/0/1"), ("B1", "1/0/2"), ("A2", "1/0/1"), ("B2", "1/0/2")]
    text = "".join(f"{name};{address}\n" for name, address in rows)
    svc, pid = _new(tmp_path)
    svc.create_group_address(pid, 0, 2050, "Old")
    before = _state(svc, pid)

    event = svc.import_group_addresses(
        pid, 0, read_group_address_file(_file(tmp_path, "in.csv", text))
    )

    assert (event.added, event.updated) == (1, 1)
    after = _state(svc, pid)
    assert {address: ga[0] for address, ga in after[1].items()} == {
        "1/0/1": "A2",
        "1/0/2": "B2",
    }
    for _ in range(2):
        svc.undo(pid)
        assert _state(svc, pid) == before
        svc.redo(pid)
        assert _state(svc, pid) == after


@pytest.mark.parametrize("again", [False, True])
def test_undoing_an_import_reads_the_addresses_together(
    tmp_path: Path, again: bool
) -> None:
    """Also those that were in the project as the file has them, which stay as they are."""

    def statements(addresses: int) -> int:
        folder = tmp_path / str(addresses)
        folder.mkdir()
        svc, pid = _new(folder)
        rows = [f"Name {n};0/{n >> 8}/{n & 255}\n" for n in range(1, addresses)]
        if again:
            known = _file(folder, "known.csv", "".join(rows))
            svc.import_group_addresses(pid, 0, read_group_address_file(known))
        before = _state(svc, pid)
        rows.append("New;0/7/255\n")
        source = _file(folder, "in.csv", "".join(rows))
        svc.import_group_addresses(pid, 0, read_group_address_file(source))
        after = _state(svc, pid)
        engine = svc._state(pid).session.get_bind()  # pyright: ignore[reportPrivateUsage]
        count = 0

        def executed(*_args: object) -> None:
            nonlocal count
            count += 1

        sa_event.listen(engine, "after_cursor_execute", executed)
        svc.undo(pid)
        sa_event.remove(engine, "after_cursor_execute", executed)
        assert _state(svc, pid) == before
        svc.redo(pid)
        assert _state(svc, pid) == after
        svc.close(pid)
        return count

    # Both in the middle groups 0/0, 0/1 and 0/7 below one main group.
    assert statements(400) <= statements(260) + 2


def test_two_imports_of_a_linked_address_are_undone_in_one_trial(
    tmp_path: Path,
) -> None:
    """Nothing is read anew between the steps of a trial."""
    svc, pid = _new(tmp_path)
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    segment = session.query(Segment.id).first()
    assert segment is not None
    svc.add_device(pid, segment[0], "P", com_objects=[("O-1_R-1", None)])
    (com_object,) = session.query(ComObject.id).one()
    start = svc.cursor(pid)
    source = tmp_path / "in.csv"

    def import_as(name: str) -> int:
        source.write_text(f"{name};1/0/1\n", encoding="utf-8")
        export = read_group_address_file(source)
        return svc.import_group_addresses(pid, 0, export).ga_ids[0]

    svc.link_com_object(pid, com_object, import_as("First"))
    import_as("Second")
    before = _state(svc, pid)
    held = session.query(GroupAddress).all()
    with svc.trial(pid):
        svc.jump_to(pid, start)
        assert _state(svc, pid)[1] == {}
    assert _state(svc, pid) == before
    assert len(held) == 1


def test_csv_central_and_unfiltered(tmp_path: Path) -> None:
    lines = [
        '"Group name"\t"Address"\t"Central"\t"Unfiltered"\t"Description"\t'
        '"DatapointType"\t"Security"',
        '"Licht"\t"1/-/-"\t""\t""\t""\t""\t"Auto"',
        '"EG"\t"1/0/-"\t""\t""\t""\t""\t"Auto"',
        '"Alles aus"\t"1/0/1"\t"true"\t""\t""\t"DPST-1-1"\t"Auto"',
        '"Wohnen"\t"1/0/2"\t""\t"true"\t""\t"DPST-1-1"\t"Auto"',
    ]
    source = _file(tmp_path, "in.csv", "".join(f"{line}\r\n" for line in lines))
    export = read_group_address_file(source)
    assert [(a.central, a.unfiltered) for a in export.addresses] == [
        (True, None),
        (None, True),
    ]
    out = tmp_path / "out.csv"
    write_ga_csv(_project_from(tmp_path, source), out, layout="1/1", header=True)
    assert out.read_bytes() == source.read_bytes()


def test_xml_central_and_unfiltered(tmp_path: Path) -> None:
    xml = _XML.replace(
        'Address="0/0/1" DPTs', 'Address="0/0/1" Central="true" Unfiltered="true" DPTs'
    )
    source = _file(tmp_path, "in.xml", xml)
    assert [
        (a.central, a.unfiltered) for a in read_group_address_file(source).addresses
    ] == [(True, True), (None, None), (None, None)]
    out = tmp_path / "out.xml"
    write_ga_export(_project_from(tmp_path, source), out)
    assert out.read_bytes() == xml.replace("\n", "\r\n").encode("utf-8")


_MIDDLE_GROUPS = [
    ("Null", "", "", "0/-/-"),
    ("", "Null 0", "", "0/0/-"),
    ("", "", "A", "0/0/1"),
    ("", "Null 1", "", "0/1/-"),
    ("", "", "B", "0/1/1"),
    ("Eins", "", "", "1/-/-"),
    ("", "Eins 0", "", "1/0/-"),
    ("", "", "C", "1/0/1"),
    ("", "Eins 1", "", "1/1/-"),
    ("", "", "D", "1/1/1"),
    ("", "Eins 2", "", "1/2/-"),
    ("", "", "E", "1/2/1"),
    ("Zwei", "", "", "2/-/-"),
    ("", "Zwei 3", "", "2/3/-"),
    ("", "", "F", "2/3/1"),
]
_MIDDLE_GROUPS_TREE = [
    (0, "Null", ()),
    (1, "Null 0", ("A",)),
    (1, "Null 1", ("B",)),
    (0, "Eins", ()),
    (1, "Eins 0", ("C",)),
    (1, "Eins 1", ("D",)),
    (1, "Eins 2", ("E",)),
    (0, "Zwei", ()),
    (1, "Zwei 3", ("F",)),
]


def _groups(svc: ProjectService, pid: str) -> list[tuple[int, str, tuple[str, ...]]]:
    """The project's groups with their depth, name and group addresses."""
    found: list[tuple[int, str, tuple[str, ...]]] = []

    def walk(ranges, depth: int) -> None:  # type: ignore[no-untyped-def]
        for r in ranges:
            found.append((depth, r.name, tuple(g.name for g in r.group_addresses)))
            walk(r.children, depth + 1)

    walk(svc.group_ranges(pid, 0), 0)
    return found


@pytest.fixture(name="middle_groups", params=["csv", "xml"])
def fixture_middle_groups(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """A file with several middle groups per main group, a middle group 0 among them."""
    rows = ["\t".join(f'"{cell}"' for cell in row) for row in _MIDDLE_GROUPS]
    csv = _file(tmp_path, "middle.csv", "\r\n".join(rows))
    if request.param == "csv":
        return csv
    svc = ProjectService()
    pid = svc.create(tmp_path / "source.xknx", "P-0C02")
    svc.import_group_addresses(pid, 0, read_group_address_file(csv))
    svc.close(pid)
    xml = tmp_path / "middle.xml"
    write_ga_export(tmp_path / "source.xknx", xml)
    return xml


def test_middle_groups_after_middle_group_0_go_below_their_main_group(
    tmp_path: Path, middle_groups: Path
) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    export = read_group_address_file(middle_groups)
    svc.import_group_addresses(pid, 0, export)
    assert _groups(svc, pid) == _MIDDLE_GROUPS_TREE
    ids = [r.id for r in svc.group_ranges(pid, 0)]
    # Again, also after it was undone and redone: nothing new.
    for _ in range(2):
        event = svc.import_group_addresses(pid, 0, export)
        assert not any(event.created_ranges)
        assert _groups(svc, pid) == _MIDDLE_GROUPS_TREE
        assert svc.undo(pid)
        assert svc.undo(pid)
        assert _groups(svc, pid) == []
        assert svc.redo(pid)
        assert _groups(svc, pid) == _MIDDLE_GROUPS_TREE
        assert [r.id for r in svc.group_ranges(pid, 0)] == ids


def test_import_into_groups_that_start_at_0_makes_no_second_ones(
    tmp_path: Path, middle_groups: Path
) -> None:
    """A group 0 can start at 0 in the project and at 1 in the file."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    export = read_group_address_file(middle_groups)
    svc.create_group_address(pid, 0, 9, "Z")
    main = svc.group_ranges(pid, 0)[0]
    svc.set_fields(
        pid,
        [["group_range", r.id, {"range_start": 0}] for r in (main, main.children[0])],
    )
    svc.import_group_addresses(pid, 0, export)
    expected = list(_MIDDLE_GROUPS_TREE)
    expected[1] = (1, "Null 0", ("A", "Z"))
    assert _groups(svc, pid) == expected


def _stored_as_before(ranges: list[list[object]]) -> list[list[object]]:
    """The ranges of an import as earlier versions stored them, without the parent's position."""
    return [entry[:5] for entry in ranges]


def test_an_import_an_earlier_version_stored_is_undone_and_redone_as_made(
    tmp_path: Path, middle_groups: Path
) -> None:
    from xknxeditor.proj.core.events import ImportGroupAddresses

    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    export = read_group_address_file(middle_groups)
    made = svc.import_group_addresses(pid, 0, export)
    svc.undo(pid)
    svc._state(pid).store.append(  # pyright: ignore[reportPrivateUsage]
        ImportGroupAddresses(
            installation_id=made.installation_id,
            ranges=_stored_as_before(made.ranges),
            addresses=made.addresses,
        )
    )
    nested = _groups(svc, pid)
    assert (2, "Eins 1", ("D",)) in nested
    middle = next(
        r
        for main in svc.group_ranges(pid, 0)
        for zero in main.children
        for r in zero.children
        if r.name == "Eins 1"
    )
    svc.rename_group_range(pid, middle.id, "Renamed")
    renamed = _groups(svc, pid)
    svc.close(pid)
    pid = svc.open(tmp_path / "p.xknx")
    for _ in range(2):
        assert svc.undo(pid)
        assert _groups(svc, pid) == nested
        assert svc.undo(pid)
        assert _groups(svc, pid) == []
        assert svc.redo(pid)
        assert _groups(svc, pid) == nested
        assert svc.redo(pid)
        assert _groups(svc, pid) == renamed
    # The file once more: it finds the middle groups where they are, and adds no empty ones.
    event = svc.import_group_addresses(pid, 0, export)
    assert not any(event.created_ranges)
    assert _groups(svc, pid) == nested


def test_group_addresses_without_folders_get_the_default_ones(tmp_path: Path) -> None:
    """Also when their main group is there already, which keeps its name."""
    rows = [("", "", "A", "1/0/1"), ("", "", "B", "1/2/1"), ("", "", "C", "0/0/1")]
    path = _file(
        tmp_path,
        "bare.csv",
        "\r\n".join("\t".join(f'"{cell}"' for cell in row) for row in rows),
    )
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    svc.create_group_range(pid, 0, None, "Null", 0)
    expected = [
        (0, "Null", ()),
        (1, "Middle group 0/0", ("C",)),
        (0, "Main group 1", ()),
        (1, "Middle group 1/0", ("A",)),
        (1, "Middle group 1/2", ("B",)),
    ]
    for _ in range(2):
        svc.import_group_addresses(pid, 0, read_group_address_file(path))
        assert _groups(svc, pid) == expected


def _xml(tmp_path: Path, name: str, body: str) -> Path:
    return _file(
        tmp_path,
        name,
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f"{body}</GroupAddress-Export>",
    )


def _folder(name: str, start: int, end: int, *content: str) -> str:
    return (
        f'<GroupRange Name="{name}" RangeStart="{start}" RangeEnd="{end}">'
        f"{''.join(content)}</GroupRange>"
    )


def _address(name: str, address: object) -> str:
    return f'<GroupAddress Name="{name}" Address="{address}" />'


@pytest.mark.parametrize("existing", [False, True])
def test_middle_groups_nested_in_the_file_go_below_their_main_group(
    tmp_path: Path, existing: bool
) -> None:
    """As the XML export writes a project whose middle groups an earlier import nested."""
    path = _xml(
        tmp_path,
        "nested.xml",
        _folder(
            "Eins",
            2048,
            4095,
            _folder(
                "Null",
                2048,
                2303,
                _address("A", "1/0/1"),
                _folder("Zwei", 2560, 2815, _address("B", "1/2/1")),
            ),
        ),
    )
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    if existing:
        svc.create_group_address(pid, 0, 2049, "A")
        svc.create_group_address(pid, 0, 2561, "B")
    event = svc.import_group_addresses(pid, 0, read_group_address_file(path))
    assert event.created_ranges == [not existing] * 3
    assert _groups(svc, pid) == [
        (0, "Eins", ()),
        (1, "Null", ("A",)),
        (1, "Zwei", ("B",)),
    ]


@pytest.mark.parametrize("existing", [False, True])
def test_a_file_with_only_middle_groups(tmp_path: Path, existing: bool) -> None:
    path = _xml(
        tmp_path,
        "middle_only.xml",
        _folder("M1", 256, 511, _address("B", "0/1/1"))
        + _folder("M0", 1, 255, _address("A", "0/0/1")),
    )
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    if existing:
        svc.create_group_range(pid, 0, None, "Null", 0)
    main = "Null" if existing else "Main group 0"
    for _ in range(2):
        svc.import_group_addresses(pid, 0, read_group_address_file(path))
        assert _groups(svc, pid) == [
            (0, main, ()),
            (1, "M0", ("A",)),
            (1, "M1", ("B",)),
        ]


def test_middle_groups_an_earlier_import_left_at_the_top_are_found_there(
    tmp_path: Path,
) -> None:
    path = _xml(
        tmp_path,
        "middle_only.xml",
        _folder("M1", 2304, 2559, _address("A", "1/1/1")),
    )
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    svc.import_group_addresses(pid, 0, read_group_address_file(path))
    main = svc.group_ranges(pid, 0)[0]
    svc.set_fields(pid, [["group_range", main.children[0].id, {"parent_id": None}]])
    svc.remove_group_range(pid, main.id)
    event = svc.import_group_addresses(pid, 0, read_group_address_file(path))
    assert event.created_ranges == [False]
    assert _groups(svc, pid) == [(0, "M1", ("A",))]


def test_free_ranges_with_the_same_start_are_told_apart(tmp_path: Path) -> None:
    """A range from 0 holds one from 1 to the same end, and one beside it starts there too."""
    path = _xml(
        tmp_path,
        "free.xml",
        _folder("Outer", 0, 100, _folder("Inner", 1, 100, _address("A", 5))),
    )
    other = _xml(tmp_path, "other.xml", _address("B", 200))
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "p.xknx", "P-0C01", group_address_style=GroupAddressStyle.FREE
    )
    export = read_group_address_file(path)
    assert export.style is GroupAddressStyle.FREE
    assert svc.import_group_addresses(pid, 0, export).created_ranges == [True, True]
    svc.import_group_addresses(pid, 0, read_group_address_file(other))
    groups = _groups(svc, pid)
    assert svc.import_group_addresses(pid, 0, export).created_ranges == [False, False]
    assert _groups(svc, pid) == groups


def test_a_folder_twice_in_the_file_is_one(tmp_path: Path) -> None:
    path = _xml(
        tmp_path,
        "twice.xml",
        _folder("Eins", 2048, 4095, _folder("Null", 2048, 2303))
        + _folder("", 2048, 4095, _folder("Neu", 2048, 2303)),
    )
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    svc.import_group_addresses(pid, 0, read_group_address_file(path))
    assert _groups(svc, pid) == [(0, "Eins", ()), (1, "Neu", ())]


@pytest.mark.parametrize("layout", CSV_LAYOUTS)
def test_csv_export_counts_what_loses_characters(tmp_path: Path, layout: str) -> None:
    lines = [
        '"Licht"\t"1/-/-"\t""\t""\t""\t""\t"Auto"',
        '"EG"\t"1/0/-"\t""\t""\t""\t""\t"Auto"',
        '"Küche 5 €"\t"1/0/1"\t""\t""\t"Größe"\t""\t"Auto"',
        '"Świątło"\t"1/0/2"\t""\t""\t""\t""\t"Auto"',
        '"Why?"\t"1/0/3"\t""\t""\t"Освещение"\t""\t"Auto"',
        '"Τεχνικά"\t"2/-/-"\t""\t""\t""\t""\t"Auto"',
        '"Φως"\t"2/0/-"\t""\t""\t""\t""\t"Auto"',
        '"Φως"\t"2/0/1"\t""\t""\t"ισόγειο"\t""\t"Auto"',
    ]
    source = _file(tmp_path, "in.csv", "".join(f"{line}\r\n" for line in lines))
    project = _project_from(tmp_path, source)

    result = write_ga_csv(project, tmp_path / "out.csv", layout=layout)

    assert result == GaCsvExport(addresses=4, lossy_addresses=3, lossy_groups=2)
    text = (tmp_path / "out.csv").read_bytes().decode("cp1252")
    assert "Küche 5 €" in text
    assert "?wi?t?o" in text


def test_csv_export_without_a_loss(tmp_path: Path, files: dict[str, Path]) -> None:
    result = write_ga_csv(
        _project_from(tmp_path, files["xml"]), tmp_path / "out.csv", header=True
    )
    assert result == GaCsvExport(addresses=3)
