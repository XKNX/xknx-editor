"""The list of all group addresses and their tree are read as plain values: the same details as a
single read gives, without a database object per address and link."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo
from xknxeditor.proj.models import ComObjectLink, GroupAddress

_TOOL_KEY = base64.b64encode(bytes(range(32, 48))).decode("ascii")


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[ProjectService, str]]:
    """Two installations. In the first, main group 1 forces Security on, but its middle group 1/1
    off, and main group 2 is on Auto and marked as written by another program, as is its middle
    group 2/1. The groups and addresses are not created in address order. A securely
    commissioned device links 2/0/2, one in the clear 2/0/1 and 2/1/1."""
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-READ")
    area = svc.create_area(pid, 0, 2, "A")
    line = svc.create_line(pid, area, 1, "L")
    segment = next(
        ln.segments[0].id
        for a in svc.topology(pid, 0).areas
        for ln in a.lines
        if ln.id == line
    )
    secure, plain = (
        svc.add_device(
            pid,
            segment,
            "M-1_H-1_P-1",
            address=address,
            hardware2program_ref_id="M-1_H-1_HP-1",
            com_objects=[("M-1_A-1_O-1_R-1", None), ("M-1_A-1_O-2_R-2", None)],
        )
        for address in (5, 6)
    )
    gas = {
        raw: svc.create_group_address(pid, 0, raw, f"GA {raw:04x}")
        for raw in (0x1101, 0x1002, 0x1001, 0x0901, 0x0802, 0x0801)
    }
    svc.add_installation(pid, "Second")
    svc.create_group_address(pid, 1, 0x1801, "Elsewhere")
    objects = {d.id: [co.id for co in d.com_objects] for d in svc.devices(pid)}
    svc.link_com_object(pid, objects[secure][1], gas[0x1002], sending=True)
    svc.link_com_object(pid, objects[secure][0], gas[0x1002], sending=True)
    svc.link_com_object(pid, objects[plain][0], gas[0x1001], sending=True)
    svc.link_com_object(pid, objects[plain][1], gas[0x1101], sending=True)
    svc.close(pid)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE devices SET extra_subtrees = ? WHERE id = ?",
            (json.dumps({"Security": f'<Security ToolKey="{_TOOL_KEY}" />'}), secure),
        )
    pid = svc.open(path)
    svc.set_project_password(pid, "Projekt-Passwort-9")
    one, two = svc.group_ranges(pid, 0)
    svc.set_group_range_security(pid, one.id, "On")
    svc.set_group_range_security(pid, one.children[1].id, "Off")
    svc.set_group_range_written_by_another_program(pid, two.id, True)
    svc.set_group_range_written_by_another_program(pid, two.children[1].id, True)
    svc.set_group_address_security(pid, gas[0x0801], "Off")
    svc.set_group_address_central(pid, gas[0x0802], True)
    svc.set_group_description(pid, "group_address", gas[0x0802], "Description")
    svc.set_comment(pid, "group_address", gas[0x0802], "Comment")
    svc.set_group_address_datapoint_type(pid, gas[0x0802], "DPST-1-1")
    svc.set_group_address_written_by_another_program(pid, gas[0x0901], True)
    yield svc, pid
    svc.close(pid)


def _addresses(nodes: list[GroupRangeInfo]) -> Iterator[GroupAddressInfo]:
    for node in nodes:
        yield from node.group_addresses
        yield from _addresses(node.children)


def test_the_list_gives_what_a_single_read_gives(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    listed = svc.group_addresses(pid)
    assert [ga.id for ga in listed] == sorted(ga.id for ga in listed)
    assert listed == [svc.group_address(pid, ga.id) for ga in listed]

    gas = {ga.text: ga for ga in listed}
    assert {text for text, ga in gas.items() if ga.data_secure} == {
        "1/0/1",
        "1/0/2",
        "2/0/2",
    }
    # Its own mode stays stored below a group that forces another one.
    assert gas["1/0/1"].security_mode == "Off"
    assert gas["1/0/1"].effective_security_mode == "On"
    # The nearest forcing group counts, and the outermost marked one.
    assert gas["1/1/1"].effective_security_mode == "Off"
    one, two = svc.group_ranges(pid, 0)
    forced, marked = gas["1/1/1"].forced_by, gas["2/1/1"]
    assert forced is not None and forced.group_range_id == one.children[1].id
    assert marked.written_by_another_program_from is not None
    assert marked.written_by_another_program_from.group_range_id == two.id
    assert not marked.written_by_another_program
    # The links in the order they were made.
    objects = {d.address: [co.id for co in d.com_objects] for d in svc.devices(pid)}
    secure, plain = objects[5], objects[6]
    assert gas["2/0/2"].links == [secure[1], secure[0]]
    assert gas["2/0/1"].links == [plain[0]]
    assert gas["1/0/1"].links == []


def test_the_tree_holds_the_same_addresses_in_address_order(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    tree = svc.group_ranges(pid, 0)
    assert [node.address for node in tree] == ["1", "2"]
    assert [child.address for node in tree for child in node.children] == [
        "1/0",
        "1/1",
        "2/0",
        "2/1",
    ]
    assert [ga.text for ga in _addresses(tree)] == [
        "1/0/1",
        "1/0/2",
        "1/1/1",
        "2/0/1",
        "2/0/2",
        "2/1/1",
    ]
    listed = {ga.id: ga for ga in svc.group_addresses(pid)}
    (elsewhere,) = _addresses(svc.group_ranges(pid, 1))
    assert elsewhere.name == "Elsewhere"
    in_trees = {ga.id: ga for ga in [*_addresses(tree), elsewhere]}
    assert in_trees == listed

    # A group shows what the groups above it force and mark, not what it does itself.
    one, two = tree
    assert one.forced_by is None and one.security_mode == "On"
    for child, own in zip(one.children, (None, "Off"), strict=True):
        assert child.security_mode == own
        assert child.forced_by is not None
        assert child.forced_by.group_range_id == one.id
    assert two.written_by_another_program
    assert two.written_by_another_program_from is None
    for child, marked in zip(two.children, (False, True), strict=True):
        assert child.written_by_another_program == marked
        assert child.written_by_another_program_from is not None
        assert child.written_by_another_program_from.group_range_id == two.id


def test_the_tree_keeps_a_group_moved_below_one_of_another_installation(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    (elsewhere,) = svc.group_ranges(pid, 1)
    middle = elsewhere.children[0]
    two = svc.group_ranges(pid, 0)[1]
    svc.move_group_range(pid, middle.id, two.id)
    moved = next(
        child for child in svc.group_ranges(pid, 0)[1].children if child.id == middle.id
    )
    assert [ga.name for ga in moved.group_addresses] == ["Elsewhere"]


@pytest.mark.parametrize(
    "read",
    [
        lambda svc, pid: svc.group_addresses(pid),
        lambda svc, pid: svc.group_ranges(pid, 0),
    ],
    ids=["list", "tree"],
)
def test_reading_all_builds_no_database_objects(
    project: tuple[ProjectService, str],
    read: Callable[[ProjectService, str], list[object]],
) -> None:
    svc, pid = project
    svc._state(pid).session.expunge_all()  # pyright: ignore[reportPrivateUsage]
    built: list[object] = []

    def record(target: object, _context: object) -> None:
        built.append(target)

    models = (GroupAddress, ComObjectLink)
    for model in models:
        event.listen(model, "load", record)
    try:
        assert read(svc, pid)
    finally:
        for model in models:
            event.remove(model, "load", record)
    assert built == []


def test_the_reads_show_an_edit_and_its_undo(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    before = svc.group_addresses(pid), svc.group_ranges(pid, 0)
    one = before[1][0]
    svc.rename_group_address(pid, one.children[0].group_addresses[0].id, "Renamed")
    svc.set_group_range_security(pid, one.id, "Auto")
    listed = {ga.text: ga for ga in svc.group_addresses(pid)}
    assert listed["1/0/1"].name == "Renamed"
    assert listed["1/0/1"].forced_by is None and not listed["1/0/1"].data_secure
    changed = svc.group_ranges(pid, 0)[0].children[0]
    assert changed.group_addresses[0] == listed["1/0/1"]
    assert changed.forced_by is None
    assert svc.undo(pid) and svc.undo(pid)
    assert (svc.group_addresses(pid), svc.group_ranges(pid, 0)) == before


def test_labels_are_the_numbers_and_names_of_the_list_in_one_read(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    listed = svc.group_addresses(pid)
    # Creating a duplicate is refused, but a project may already have one.
    svc.set_fields(pid, [["group_address", listed[0].id, {"address": 0x1002}]])
    expected = [(ga.id, (ga.address, ga.name)) for ga in svc.group_addresses(pid)]
    assert (listed[0].id, (0x1002, "GA 1101")) in expected
    assert expected[-1][1] == (0x1801, "Elsewhere")
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    engine = svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
    event.listen(engine, "before_cursor_execute", record)
    try:
        labels = svc.group_address_labels(pid)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert list(labels.items()) == expected
    assert len(statements) == 1
