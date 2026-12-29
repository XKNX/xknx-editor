"""A new project from a group address file has every valid address of it: groups the file does not
have are made as by the import into an open project."""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle, RangeNames, parse_ga
from xknxeditor.proj.core.ga_export import (
    CSV_LAYOUTS,
    import_ga_export,
    read_group_address_file,
    write_ga_csv,
    write_ga_export,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress, GroupRange

THREE = GroupAddressStyle.THREE_LEVEL
TWO = GroupAddressStyle.TWO_LEVEL
FREE = GroupAddressStyle.FREE

_ADDRESSES = {
    THREE: ["0/0/1", "1/0/1", "1/2/3", "1/2/4", "31/7/255"],
    TWO: ["0/1", "1/5", "1/2047", "31/2047"],
    FREE: ["1", "300", "65535"],
}
# Group rows of some of the groups only.
_SOME_GROUPS = {
    THREE: [("Main", "1/-/-"), ("Middle", "1/0/-")],
    TWO: [("Main", "1/-")],
}


def _csv(tmp_path: Path, addresses: list[str], groups: list[tuple[str, str]]) -> Path:
    """A CSV as from a spreadsheet: main, middle, address name and address."""
    rows = [
        (name, "", "", text)
        if text.count("-") != 1 or text.count("/") == 1
        # a middle group
        else ("", name, "", text)
        for name, text in groups
    ]
    rows += [("", "", f"Name {text}", text) for text in addresses]
    path = tmp_path / "in.csv"
    path.write_text(
        "".join(";".join(f'"{cell}"' for cell in row) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _content(
    path: Path,
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    """The groups of a project, each with its parent, and its addresses, each with its group."""
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:

            def span(gr: GroupRange | None) -> tuple[int, int] | None:
                return None if gr is None else (gr.range_start, gr.range_end)

            groups = [
                (*(span(gr) or ()), gr.name, gr.security_mode, span(gr.parent))
                for gr in session.query(GroupRange)
            ]
            addresses = [
                (
                    ga.address,
                    ga.name,
                    ga.description,
                    ga.datapoint_type,
                    ga.security_mode,
                    ga.central,
                    ga.unfiltered,
                    span(ga.group_range),
                )
                for ga in session.query(GroupAddress)
            ]
            return sorted(groups, key=repr), sorted(addresses, key=repr)
    finally:
        engine.dispose()


def _imported_into_an_open_project(
    tmp_path: Path, source: Path, style: GroupAddressStyle
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    path = tmp_path / "open.xknx"
    svc = ProjectService()
    pid = svc.create(path, group_address_style=style)
    svc.import_group_addresses(pid, 0, read_group_address_file(source))
    svc.close(pid)
    return _content(path)


@pytest.mark.parametrize("style", [THREE, TWO, FREE])
def test_a_csv_without_groups_keeps_every_address(
    tmp_path: Path, style: GroupAddressStyle
) -> None:
    source = _csv(tmp_path, _ADDRESSES[style], [])
    dest = tmp_path / "p.xknx"
    made = import_ga_export(source, dest)
    assert (made.added, made.invalid, made.repeated) == (len(_ADDRESSES[style]), (), ())
    groups, addresses = _content(dest)
    assert {a[1] for a in addresses} == {f"Name {text}" for text in _ADDRESSES[style]}
    assert (groups, addresses) == _imported_into_an_open_project(
        tmp_path, source, style
    )


@pytest.mark.parametrize("style", [THREE, TWO])
def test_a_csv_with_some_groups_keeps_them_and_every_address(
    tmp_path: Path, style: GroupAddressStyle
) -> None:
    source = _csv(tmp_path, _ADDRESSES[style], _SOME_GROUPS[style])
    dest = tmp_path / "p.xknx"
    assert import_ga_export(source, dest).added == len(_ADDRESSES[style])
    groups, addresses = _content(dest)
    assert {name for name, _ in _SOME_GROUPS[style]} < {g[2] for g in groups}
    assert len(addresses) == len(_ADDRESSES[style])
    assert (groups, addresses) == _imported_into_an_open_project(
        tmp_path, source, style
    )


def test_a_free_file_with_some_groups_keeps_every_address(tmp_path: Path) -> None:
    """The CSV of the free style has no rows for groups, the XML has them."""
    source = tmp_path / "in.xml"
    source.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="House" RangeStart="1" RangeEnd="1000">'
        '<GroupAddress Name="In" Address="5" /></GroupRange>'
        '<GroupAddress Name="Out" Address="2000" />'
        "</GroupAddress-Export>",
        encoding="utf-8",
    )
    dest = tmp_path / "p.xknx"
    assert import_ga_export(source, dest).added == 2
    groups, addresses = _content(dest)
    assert {(a[1], a[-1]) for a in addresses} == {
        ("In", (1, 1000)),
        ("Out", (1001, 0xFFFF)),
    }
    assert (groups, addresses) == _imported_into_an_open_project(tmp_path, source, FREE)


def test_an_address_in_a_main_group_gets_its_middle_group(tmp_path: Path) -> None:
    source = _csv(tmp_path, ["1/2/3"], [("Main", "1/-/-")])
    import_ga_export(source, tmp_path / "p.xknx")
    groups, addresses = _content(tmp_path / "p.xknx")
    middle = (1 << 11 | 2 << 8, 1 << 11 | 2 << 8 | 0xFF)
    assert [a[-1] for a in addresses] == [middle]
    assert [g[-1] for g in groups if g[:2] == middle] == [(2048, 4095)]


def test_the_groups_made_get_the_given_names(tmp_path: Path) -> None:
    names = RangeNames("Haupt {main}", "Mittel {main}/{middle}", "Alle")
    for style, expected in (
        (THREE, {"Haupt 1", "Mittel 1/2"}),
        (TWO, {"Haupt 1"}),
        (FREE, {"Alle"}),
    ):
        text = {THREE: "1/2/3", TWO: "1/5", FREE: "7"}[style]
        dest = tmp_path / f"{style.value}.xknx"
        import_ga_export(_csv(tmp_path, [text], []), dest, range_names=names)
        assert {g[2] for g in _content(dest)[0]} == expected


_NAMES = RangeNames("Haupt {main}", "Mittel {main}/{middle}", "Alle")
_MAIN_1 = (1 << 11, (1 << 11) + 0x7FF)


def _main_group_names(path: Path) -> list[object]:
    return [g[2] for g in _content(path)[0] if g[:2] == _MAIN_1]


def test_a_new_project_names_a_main_group_the_file_has_no_row_for(
    tmp_path: Path,
) -> None:
    source = _csv(tmp_path, ["1/2/3"], [("Middle", "1/2/-")])
    dest = tmp_path / "p.xknx"
    import_ga_export(source, dest, range_names=_NAMES)
    assert [g[2] for g in _content(dest)[0]] == ["Haupt 1", "Middle"]


def test_an_open_project_names_a_main_group_the_file_has_no_row_for(
    tmp_path: Path,
) -> None:
    source = _csv(tmp_path, ["1/2/3"], [("Middle", "1/2/-")])
    path = tmp_path / "open.xknx"
    svc = ProjectService()
    svc.range_names = lambda: _NAMES
    pid = svc.create(path, group_address_style=THREE)
    svc.import_group_addresses(pid, 0, read_group_address_file(source))
    svc.close(pid)
    assert [g[2] for g in _content(path)[0]] == ["Haupt 1", "Middle"]


def test_an_open_project_keeps_the_name_of_a_main_group_the_file_has_no_row_for(
    tmp_path: Path,
) -> None:
    path = tmp_path / "open.xknx"
    svc = ProjectService()
    svc.range_names = lambda: _NAMES
    pid = svc.create(path, group_address_style=THREE)
    for groups in ([("Lights", "1/-/-")], [("Middle", "1/2/-")]):
        source = _csv(tmp_path, ["1/2/3"], groups)
        svc.import_group_addresses(pid, 0, read_group_address_file(source))
    svc.close(pid)
    assert _main_group_names(path) == ["Lights"]


@pytest.mark.parametrize("main_first", [True, False])
def test_a_main_group_with_a_row_keeps_its_name_also_an_empty_one(
    tmp_path: Path, main_first: bool
) -> None:
    for name in ("Lights", ""):
        groups = [(name, "1/-/-"), ("Middle", "1/2/-")]
        source = _csv(tmp_path, ["1/2/3"], groups if main_first else groups[::-1])
        dest = tmp_path / "p.xknx"
        import_ga_export(source, dest, range_names=_NAMES)
        assert _main_group_names(dest) == [name]


def test_an_address_twice_in_the_file_is_there_once_with_the_later_values(
    tmp_path: Path,
) -> None:
    source = tmp_path / "in.csv"
    source.write_text(
        '"";"";"First";"1/0/1";"true";"";"Text";"DPST-1-1";"On"\n'
        '"";"";"Other";"1/0/2";"";"";"";"";""\n'
        '"";"";"Second";"1/0/1";"";"true";"";"DPST-5-1";""\n',
        encoding="utf-8",
    )
    dest = tmp_path / "p.xknx"
    made = import_ga_export(source, dest)
    assert (made.added, made.repeated) == (2, ("1/0/1",))
    content = _content(dest)
    first = content[1][0]
    assert first[1:7] == ("Second", "Text", "DPST-5-1", "On", True, True)
    assert content == _imported_into_an_open_project(tmp_path, source, THREE)


@pytest.mark.parametrize("file_format", ["xml", *CSV_LAYOUTS])
@pytest.mark.parametrize("style", [THREE, TWO, FREE])
def test_a_file_of_the_editor_is_read_back_with_nothing_missing(
    tmp_path: Path, style: GroupAddressStyle, file_format: str
) -> None:
    path = tmp_path / "source.xknx"
    svc = ProjectService()
    pid = svc.create(path, group_address_style=style)
    for number, text in enumerate(_ADDRESSES[style]):
        ga_id = svc.create_group_address(pid, 0, parse_ga(text, style), f"Name {text}")
        if number % 2:
            svc.set_group_description(pid, "group_address", ga_id, "Text")
            svc.set_group_address_datapoint_type(pid, ga_id, "DPST-1-1")
            svc.set_group_address_central(pid, ga_id, True)
    svc.close(pid)

    if file_format == "xml":
        out = tmp_path / "out.xml"
        write_ga_export(path, out)
    else:
        out = tmp_path / "out.csv"
        write_ga_csv(path, out, layout=file_format, header=True)
    dest = tmp_path / "p.xknx"
    made = import_ga_export(out, dest)
    assert (made.added, made.invalid, made.repeated) == (len(_ADDRESSES[style]), (), ())

    def plain(content: tuple[list[tuple[object, ...]], list[tuple[object, ...]]]):  # type: ignore[no-untyped-def]
        # The file writes the default Security as Auto, which is read as none given.
        return [
            [tuple(None if v == "Auto" else v for v in row) for row in rows]
            for rows in content
        ]

    assert plain(_content(dest)) == plain(_content(path))


def test_the_description_and_security_of_a_group_are_kept(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text(
        '"Main";"";"";"1/-/-";"";"";"About main";"";"Off"\n'
        '"";"Middle";"";"1/0/-";"";"";"About middle";"";"Auto"\n'
        '"";"";"A";"1/0/1";"";"";"";"";""\n',
        encoding="utf-8",
    )
    import_ga_export(source, tmp_path / "p.xknx")
    engine = make_engine(url_for(tmp_path / "p.xknx"))
    try:
        with Session(engine) as session:
            assert {
                (gr.name, gr.description, gr.security_mode)
                for gr in session.query(GroupRange)
            } == {("Main", "About main", "Off"), ("Middle", "About middle", None)}
    finally:
        engine.dispose()


def _export_rows(tmp_path: Path, name: str, rows: list[tuple[str, str, str]]) -> Path:
    """A CSV in the layout of the editor's own export from (address, name, security). Its columns:
    main, middle and address name, address, central, unfiltered, description, datapoint type and
    security."""
    lines: list[str] = []
    for text, label, security in rows:
        level = 2 if "-" not in text else 0 if text.split("/")[1] == "-" else 1
        names = ["", "", ""]
        names[level] = label
        cells = [*names, text, "", "", "", "", security]
        lines.append("\t".join(f'"{cell}"' for cell in cells) + "\n")
    path = tmp_path / name
    path.write_text("".join(lines), encoding="utf-8")
    return path


# What an open project has already, also in the group a middle group above 7 runs over into.
_EXISTING = {
    THREE: [
        ("0/-/-", "Central", "Auto"),
        ("1/-/-", "Light", "Auto"),
        ("2/-/-", "Heating", "Auto"),
        ("2/0/-", "Valves", "Auto"),
        ("2/0/1", "Valve", "Auto"),
    ],
    TWO: [("1/-", "Light", "Auto"), ("1/1", "Lamp", "Auto")],
}
_POSSIBLE = {
    THREE: [
        ("0/-/-", "Central 2", "Auto"),
        ("1/7/-", "Garden", "On"),
        ("1/7/1", "Terrace", "Auto"),
        ("31/-/-", "Last", "Auto"),
    ],
    TWO: [("0/-", "First", "Auto"), ("31/-", "Last", "On"), ("1/2", "New", "Auto")],
}


@pytest.mark.parametrize("security", ["Auto", "On"])
@pytest.mark.parametrize(
    ("style", "impossible"),
    [
        (THREE, "1/8/-"),
        (THREE, "0/16/-"),
        (THREE, "40/-/-"),
        (THREE, "32/-/-"),
        (THREE, "40/2/-"),
        (TWO, "32/-"),
    ],
)
def test_a_row_of_a_group_that_cannot_exist_changes_nothing_and_is_named(
    tmp_path: Path, style: GroupAddressStyle, impossible: str, security: str
) -> None:
    good = _export_rows(tmp_path, "good.csv", _POSSIBLE[style])
    bad = _export_rows(
        tmp_path, "bad.csv", [*_POSSIBLE[style], (impossible, "Scenes", security)]
    )
    export = read_group_address_file(bad)
    assert export.invalid == (impossible,)
    assert export.ranges == read_group_address_file(good).ranges

    new = {source: tmp_path / f"new-{source.stem}.xknx" for source in (good, bad)}
    made = {source: import_ga_export(source, dest) for source, dest in new.items()}
    assert (made[good].invalid, made[bad].invalid) == ((), (impossible,))
    assert made[bad].added == made[good].added
    assert _content(new[bad]) == _content(new[good])

    existing = _export_rows(tmp_path, "existing.csv", _EXISTING[style])
    opened: list[object] = []
    for source in (good, bad):
        path = tmp_path / f"open-{source.stem}.xknx"
        svc = ProjectService()
        pid = svc.create(path, group_address_style=style)
        svc.import_group_addresses(pid, 0, read_group_address_file(existing))
        svc.import_group_addresses(pid, 0, read_group_address_file(source))
        svc.close(pid)
        opened.append(_content(path))
    assert opened[1] == opened[0]


def test_the_first_and_last_groups_are_taken_over(tmp_path: Path) -> None:
    source = _export_rows(tmp_path, "good.csv", _POSSIBLE[THREE])
    dest = tmp_path / "p.xknx"
    assert import_ga_export(source, dest).invalid == ()
    groups, _addresses = _content(dest)
    # start, end, name, security, parent
    assert {(1, 2047, "Central 2", None, None), (63488, 65535, "Last", None, None)} < {
        *groups
    }
    assert [g[:4] for g in groups if g[2] == "Garden"] == [(3840, 4095, "Garden", "On")]


@pytest.mark.parametrize("layout", CSV_LAYOUTS)
def test_impossible_groups_are_named_in_every_layout(
    tmp_path: Path, layout: str
) -> None:
    rows = [("Light", "1", "", ""), ("Far", "40", "2", ""), ("Scenes", "1", "8", "")]
    rows.append(("Lamp", "1", "0", "1"))
    lines: list[str] = []
    for name, *numbers in rows:
        level = sum(bool(number) for number in numbers) - 1
        names = [name if at == level else "" for at in range(3)]
        cells = names if layout.startswith("3/") else [name]
        text = "/".join(number or "-" for number in numbers)
        cells = [*cells, *(numbers if layout.endswith("/3") else [text])]
        lines.append(";".join([*cells, "", "", "", "", ""]) + "\n")
    source = tmp_path / "in.csv"
    source.write_text("".join(lines), encoding="utf-8")
    export = read_group_address_file(source)
    assert export.invalid == ("40/2/-", "1/8/-")
    assert [(r.name, r.children) for r in export.ranges] == [("Light", ())]
    assert [a.name for a in export.addresses] == ["Lamp"]
