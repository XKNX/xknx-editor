"""An import of free group addresses makes no top-level groups that overlap, and puts each address
where one added by hand goes."""

import json
import sqlite3
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import (
    ProjectService,
    export_knxproj,
    import_knxproj,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_export import import_ga_export, read_group_address_file
from xknxeditor.proj.core.group_range_search import free_gap
from xknxeditor.proj.core.service import GroupRangeInfo
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupRange, Installation

# (name, start, end, addresses, children)
type Tree = list[tuple[str, int, int, list[int], "Tree"]]

NEW = "Group addresses"


def _tree(nodes: list[GroupRangeInfo]) -> Tree:
    return [
        (
            node.name,
            node.range_start,
            node.range_end,
            [ga.address for ga in node.group_addresses],
            _tree(node.children),
        )
        for node in nodes
    ]


def _csv(tmp_path: Path, *addresses: int) -> Path:
    path = tmp_path / "addresses.csv"
    path.write_text(
        "".join(
            f'""\t""\t"A{a}"\t"{a}"\t""\t""\t""\t""\t"Auto"\r\n' for a in addresses
        ),
        encoding="cp1252",
    )
    return path


def _folder(name: str, start: int, end: int, *content: str) -> str:
    return (
        f'<GroupRange Name="{name}" RangeStart="{start}" RangeEnd="{end}">'
        f"{''.join(content)}</GroupRange>"
    )


def _address(address: int) -> str:
    return f'<GroupAddress Name="A{address}" Address="{address}" />'


def _xml(tmp_path: Path, *content: str) -> Path:
    path = tmp_path / "addresses.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        f"{''.join(content)}</GroupAddress-Export>",
        encoding="utf-8",
    )
    return path


def _xml_addresses(tmp_path: Path, *addresses: int) -> Path:
    return _xml(tmp_path, *map(_address, addresses))


def _project(
    tmp_path: Path, *groups: tuple[str, int, int]
) -> tuple[ProjectService, str]:
    svc = ProjectService()
    pid = svc.create(
        tmp_path / "p.xknx", "P-FREE", group_address_style=GroupAddressStyle.FREE
    )
    for name, start, end in groups:
        svc.create_free_group_range(pid, 0, None, name, start, end)
    return svc, pid


def _import(svc: ProjectService, pid: str, path: Path) -> Tree:
    """Import ``path`` and return the groups, which undo and redo have to give again."""
    before = _tree(svc.group_ranges(pid, 0))
    svc.import_group_addresses(pid, 0, read_group_address_file(path))
    after = _tree(svc.group_ranges(pid, 0))
    svc.undo(pid)
    assert _tree(svc.group_ranges(pid, 0)) == before
    svc.redo(pid)
    assert _tree(svc.group_ranges(pid, 0)) == after
    return after


def _new_project(tmp_path: Path, path: Path) -> Tree:
    dest = tmp_path / "new.xknx"
    import_ga_export(path, dest)
    return _read(dest)


def _read(path: Path) -> Tree:
    svc = ProjectService()
    pid = svc.open(path)
    try:
        return _tree(svc.group_ranges(pid, 0))
    finally:
        svc.close(pid)


def _assert_apart(tree: Tree) -> None:
    spans = sorted((start, end) for _, start, end, _, _ in tree)
    assert all(end < start for (_, end), (start, _) in pairwise(spans))


def _add_overlapping(path: Path, *groups: tuple[str, int, int, str | None]) -> None:
    """Groups the editor itself refuses, as an imported project can have them; the last entry is
    the name of the parent."""
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session, session.begin():
            inst_id = session.query(Installation.id).scalar()
            made: dict[str, GroupRange] = {}
            for name, start, end, parent in groups:
                made[name] = GroupRange(
                    installation_id=inst_id,
                    parent_id=None if parent is None else made[parent].id,
                    range_start=start,
                    range_end=end,
                    name=name,
                )
                session.add(made[name])
                session.flush()
    finally:
        engine.dispose()


@pytest.mark.parametrize("write", [_csv, _xml_addresses])
def test_an_address_outside_the_groups_gets_the_free_space(
    tmp_path: Path, write: Callable[..., Path]
) -> None:
    svc, pid = _project(tmp_path, ("Light", 1, 100), ("Heating", 101, 200))

    assert _import(svc, pid, write(tmp_path, 50, 150, 300)) == [
        ("Light", 1, 100, [50], []),
        ("Heating", 101, 200, [150], []),
        (NEW, 201, 65535, [300], []),
    ]


def test_another_group_can_be_added_after_the_import(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, ("Light", 10, 100), ("Heating", 201, 300))
    _import(svc, pid, _csv(tmp_path, 400))

    svc.create_free_group_range(pid, 0, None, "Blinds", 101, 200)

    _assert_apart(_tree(svc.group_ranges(pid, 0)))


@pytest.mark.parametrize("write", [_csv, _xml_addresses])
def test_each_free_space_gets_one_group(
    tmp_path: Path, write: Callable[..., Path]
) -> None:
    svc, pid = _project(tmp_path, ("Light", 10, 20), ("Heating", 50, 60))

    assert _import(svc, pid, write(tmp_path, 49, 5, 21, 30, 61, 9, 65535)) == [
        (NEW, 1, 9, [5, 9], []),
        ("Light", 10, 20, [], []),
        (NEW, 21, 49, [21, 30, 49], []),
        ("Heating", 50, 60, [], []),
        (NEW, 61, 65535, [61, 65535], []),
    ]


def test_the_groups_of_the_file_count_as_well(tmp_path: Path) -> None:
    """Also when a group of the file does not include one of its addresses."""
    path = _xml(
        tmp_path,
        _folder("Light", 1, 100, _address(50), _address(300)),
        _folder("Heating", 401, 500, _address(410), _address(120)),
    )
    in_file: Tree = [
        ("Light", 1, 100, [50], []),
        (NEW, 101, 400, [120, 300], []),
        ("Heating", 401, 500, [410], []),
    ]
    assert _new_project(tmp_path, path) == in_file

    svc, pid = _project(tmp_path, ("Blinds", 201, 250))
    assert _import(svc, pid, path) == [
        ("Light", 1, 100, [50], []),
        (NEW, 101, 200, [120], []),
        ("Blinds", 201, 250, [], []),
        (NEW, 251, 400, [300], []),
        ("Heating", 401, 500, [410], []),
    ]


@pytest.mark.parametrize("write", [_csv, _xml_addresses])
def test_without_groups_one_group_spans_everything(
    tmp_path: Path, write: Callable[..., Path]
) -> None:
    path = write(tmp_path, 5, 300)
    expected: Tree = [(NEW, 1, 65535, [5, 300], [])]
    assert _new_project(tmp_path, path) == expected
    svc, pid = _project(tmp_path)
    assert _import(svc, pid, path) == expected


@pytest.mark.parametrize("address", [15, 120, 220, 300])
def test_nested_groups_take_an_address_as_when_added_by_hand(
    tmp_path: Path, address: int
) -> None:
    """Of groups with the same span the deepest, wherever it is in the project; and one that
    reaches out of its parent holds the address too."""
    trees: list[Tree] = []
    for by_hand in (True, False):
        folder = tmp_path / str(by_hand)
        folder.mkdir()
        svc, pid = _project(folder)
        svc.close(pid)
        _add_overlapping(
            folder / "p.xknx",
            ("Light", 1, 100, None),
            ("Hall", 10, 20, "Light"),
            ("Heating", 101, 200, None),
            ("Floor", 101, 200, "Heating"),
            ("Room", 101, 200, "Floor"),
            ("Outside", 210, 230, "Room"),
        )
        pid = svc.open(folder / "p.xknx")
        if by_hand:
            svc.create_group_address(pid, 0, address, f"A{address}")
            trees.append(_tree(svc.group_ranges(pid, 0)))
        else:
            trees.append(_import(svc, pid, _csv(folder, address)))
        svc.close(pid)
    assert trees[0] == trees[1]


def test_nested_groups_of_a_file_in_a_new_and_an_open_project(tmp_path: Path) -> None:
    path = _xml(
        tmp_path,
        _folder(
            "Heating",
            101,
            200,
            _folder("Floor", 101, 200, _folder("Valve", 110, 119)),
            _address(150),
            _address(115),
        ),
    )
    expected: Tree = [
        (
            "Heating",
            101,
            200,
            [],
            [("Floor", 101, 200, [150], [("Valve", 110, 119, [115], [])])],
        )
    ]
    assert _new_project(tmp_path, path) == expected
    svc, pid = _project(tmp_path)
    assert _import(svc, pid, path) == expected


def test_groups_that_overlap_already_stay(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path)
    svc.close(pid)
    _add_overlapping(
        tmp_path / "p.xknx",
        ("One", 10, 100, None),
        ("Two", 50, 150, None),
        ("Backwards", 400, 300, None),
    )
    pid = svc.open(tmp_path / "p.xknx")

    assert sorted(_import(svc, pid, _csv(tmp_path, 60, 350))) == [
        ("Backwards", 400, 300, [], []),
        (NEW, 151, 65535, [350], []),
        # The smaller of the two, 91 and 101 addresses.
        ("One", 10, 100, [60], []),
        ("Two", 50, 150, [], []),
    ]


def test_a_step_of_an_earlier_version_is_redone_as_it_was(tmp_path: Path) -> None:
    """It made a group over everything, and put an address into the outer of equal groups."""
    path = tmp_path / "p.xknx"
    svc, pid = _project(tmp_path, ("Light", 1, 100))
    outer = svc.group_ranges(pid, 0)[0].id
    svc.create_free_group_range(pid, 0, outer, "Inner", 1, 100)
    svc.import_group_addresses(pid, 0, read_group_address_file(_csv(tmp_path, 50, 300)))
    svc.undo(pid)
    svc.close(pid)

    with sqlite3.connect(path) as db:
        tables = [
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            if "event" in name
        ]
        changed = 0
        for table in tables:
            columns = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            for column in columns:
                for rowid, text in db.execute(
                    f"SELECT rowid, {column} FROM {table}"
                ).fetchall():
                    if not isinstance(text, str) or '"innermost"' not in text:
                        continue
                    data = json.loads(text)
                    for item in data["addresses"]:
                        del item["innermost"]
                    (entry,) = data["ranges"]
                    entry[0], entry[1] = 1, 65535
                    db.execute(
                        f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                        (json.dumps(data), rowid),
                    )
                    changed += 1
        assert changed == 1
    db.close()

    pid = svc.open(path)
    svc.redo(pid)
    assert sorted(_tree(svc.group_ranges(pid, 0))) == [
        (NEW, 1, 65535, [300], []),
        ("Light", 1, 100, [50], [("Inner", 1, 100, [], [])]),
    ]
    svc.close(pid)


def test_the_project_can_be_exported_and_imported_again(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, ("Light", 1, 100), ("Heating", 201, 300))
    tree = _import(svc, pid, _csv(tmp_path, 50, 150, 400))
    svc.close(pid)

    export_knxproj(tmp_path / "p.xknx", tmp_path / "p.knxproj")
    import_knxproj(tmp_path / "p.knxproj", tmp_path / "again.xknx")

    assert _read(tmp_path / "again.xknx") == tree


def test_the_free_space_around_an_address() -> None:
    assert free_gap(300, []) == (1, 65535)
    assert free_gap(300, [(0, 100), (101, 200), (400, 500), (600, 700)]) == (201, 399)
    assert free_gap(300, [(250, 200), (350, 310)]) == (1, 65535)
