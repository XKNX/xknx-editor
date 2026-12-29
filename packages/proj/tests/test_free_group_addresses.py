"""Free group-address placement on creation and round-trip import."""

from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import (
    GroupAddressInUseError,
    ProjectService,
    export_knxproj,
    import_knxproj,
)
from xknxeditor.proj.core import knxproj_import
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga
from xknxeditor.proj.core.service import GroupRangeInfo
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupRange, Installation

FREE = GroupAddressStyle.FREE
THREE = GroupAddressStyle.THREE_LEVEL


def _snapshot(nodes: list[GroupRangeInfo]) -> list[tuple[Any, ...]]:
    """Comparable tree snapshot of ranges, their spans and their addresses."""
    return [
        (
            node.name,
            node.range_start,
            node.range_end,
            [(ga.address, ga.name) for ga in node.group_addresses],
            _snapshot(node.children),
        )
        for node in nodes
    ]


def _new_free(tmp_path: Path, name: str = "free.xknx") -> tuple[ProjectService, str]:
    svc = ProjectService()
    pid = svc.create(tmp_path / name, "P-FREE", group_address_style=FREE)
    return svc, pid


def _assert_undo_redo_keeps_tree(svc: ProjectService, pid: str) -> None:
    after = _snapshot(svc.group_ranges(pid, 0))
    svc.undo(pid)
    before = _snapshot(svc.group_ranges(pid, 0))
    assert before != after
    svc.redo(pid)
    assert _snapshot(svc.group_ranges(pid, 0)) == after


def test_create_in_second_group_and_undo_redo(tmp_path: Path) -> None:
    svc, pid = _new_free(tmp_path)
    svc.create_free_group_range(pid, 0, None, "Light", 1, 100)
    svc.create_free_group_range(pid, 0, None, "Heating", 101, 200)

    ga_id = svc.create_group_address(pid, 0, 150, "Valve")
    assert any(ga.id == ga_id and ga.address == 150 for ga in svc.group_addresses(pid))

    tree = _snapshot(svc.group_ranges(pid, 0))
    assert tree == [
        ("Light", 1, 100, [], []),
        ("Heating", 101, 200, [(150, "Valve")], []),
    ]
    _assert_undo_redo_keeps_tree(svc, pid)


def test_create_in_nested_and_moved_group(tmp_path: Path) -> None:
    svc, pid = _new_free(tmp_path)
    # Create the child first so its id is lower than the parent's, then move it below.
    inner = svc.create_free_group_range(pid, 0, None, "Inner", 10, 50)
    outer = svc.create_free_group_range(pid, 0, None, "Outer", 100, 140)
    svc.move_group_range(pid, inner, outer)
    svc.create_free_group_range(pid, 0, inner, "Sub", 110, 120)

    svc.create_group_address(pid, 0, 130, "In Inner")
    svc.create_group_address(pid, 0, 115, "In Sub")

    tree = _snapshot(svc.group_ranges(pid, 0))
    assert tree == [
        (
            "Outer",
            100,
            140,
            [],
            [
                (
                    "Inner",
                    100,
                    140,
                    [(130, "In Inner")],
                    [("Sub", 110, 120, [(115, "In Sub")], [])],
                )
            ],
        )
    ]
    _assert_undo_redo_keeps_tree(svc, pid)


@pytest.mark.parametrize(
    ("existing", "address", "expected_span"),
    [
        ([("Light", 1, 100), ("Heating", 101, 200)], 300, (201, 65535)),
        ([("Low", 10, 20), ("High", 50, 60)], 30, (21, 49)),
        ([("High", 10, 20)], 5, (1, 9)),
    ],
)
def test_create_outside_groups_fills_free_space_without_overlap(
    tmp_path: Path,
    existing: list[tuple[str, int, int]],
    address: int,
    expected_span: tuple[int, int],
) -> None:
    svc, pid = _new_free(tmp_path)
    for name, start, end in existing:
        svc.create_free_group_range(pid, 0, None, name, start, end)

    svc.create_group_address(pid, 0, address, "New")

    roots = svc.group_ranges(pid, 0)
    created = [
        (r.name, r.range_start, r.range_end, [ga.address for ga in r.group_addresses])
        for r in roots
        if r.range_start == expected_span[0] and r.range_end == expected_span[1]
    ]
    assert created == [(svc.range_names().free, *expected_span, [address])]
    # No top-level groups overlap.
    spans = sorted((r.range_start, r.range_end) for r in roots)
    assert all(a_end < b_start for (_, a_end), (b_start, _) in pairwise(spans))
    _assert_undo_redo_keeps_tree(svc, pid)


def test_create_in_empty_free_project_uses_full_range(tmp_path: Path) -> None:
    svc, pid = _new_free(tmp_path)
    svc.create_group_address(pid, 0, 300, "First")

    assert _snapshot(svc.group_ranges(pid, 0)) == [
        (svc.range_names().free, 1, 65535, [(300, "First")], [])
    ]
    _assert_undo_redo_keeps_tree(svc, pid)


def test_create_refuses_used_or_invalid_address_without_side_effects(
    tmp_path: Path,
) -> None:
    svc, pid = _new_free(tmp_path)
    svc.create_free_group_range(pid, 0, None, "Light", 1, 100)
    svc.create_group_address(pid, 0, 50, "Existing")
    before = _snapshot(svc.group_ranges(pid, 0))

    with pytest.raises(GroupAddressInUseError):
        svc.create_group_address(pid, 0, 50, "Duplicate")
    assert _snapshot(svc.group_ranges(pid, 0)) == before

    with pytest.raises(ValueError):
        svc.create_group_address(pid, 0, 0, "Zero")
    with pytest.raises(ValueError):
        svc.create_group_address(pid, 0, 65536, "TooHigh")
    assert _snapshot(svc.group_ranges(pid, 0)) == before


def test_knxproj_roundtrip_keeps_out_of_span_address_and_link(tmp_path: Path) -> None:
    src = tmp_path / "src.xknx"
    svc = ProjectService()
    pid = svc.create(src, "P-RT", group_address_style=FREE)

    svc.create_free_group_range(pid, 0, None, "Light", 1, 100)
    ga_id = svc.create_group_address(pid, 0, 50, "Moved")

    segment_id = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    dev_id = svc.add_device(
        pid,
        segment_id,
        "M-1_H-1_P-1",
        address=1,
        name="Actuator",
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[("M-1_A-1_O-1_R-1", None)],
    )
    co_id = next(
        co.id for dev in svc.devices(pid) if dev.id == dev_id for co in dev.com_objects
    )
    svc.link_com_object(pid, co_id, ga_id, sending=True)

    # Renumber outside "Light" (1-100); the address stays inside "Light".
    svc.set_group_address_address(pid, ga_id, 300)
    svc.close(pid)

    knxproj_path = tmp_path / "out.knxproj"
    export_knxproj(src, knxproj_path)

    imported_path = tmp_path / "imported.xknx"
    import_knxproj(knxproj_path, imported_path)

    svc2 = ProjectService()
    pid2 = svc2.open(imported_path)
    try:
        assert _snapshot(svc2.group_ranges(pid2, 0)) == [
            ("Light", 1, 100, [(300, "Moved")], [])
        ]
        links = [
            link.group_address_id
            for dev in svc2.devices(pid2)
            for co in dev.com_objects
            for link in co.links
        ]
        imported_ga = next(ga for ga in svc2.group_addresses(pid2) if ga.address == 300)
        assert links == [imported_ga.id]
    finally:
        svc2.close(pid2)


def test_three_level_project_behaves_as_before(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "three.xknx", "P-3L", group_address_style=THREE)
    addr = parse_ga("1/2/3", THREE)
    svc.create_group_address(pid, 0, addr, "Ceiling")

    assert _snapshot(svc.group_ranges(pid, 0)) == [
        (
            "Main group 1",
            2048,
            4095,
            [],
            [("Middle group 1/2", 2560, 2815, [(addr, "Ceiling")], [])],
        )
    ]


@pytest.mark.parametrize(
    ("first", "second", "address", "expected_group"),
    [
        (("Light", 1, 100), ("All", 1, 65535), 500, "All"),
        (("All", 1, 65535), ("Light", 1, 100), 50, "Light"),
    ],
)
def test_same_start_top_level_groups_undo_redo_and_reopen(
    tmp_path: Path,
    first: tuple[str, int, int],
    second: tuple[str, int, int],
    address: int,
    expected_group: str,
) -> None:
    path = tmp_path / "same_start.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-SAME", group_address_style=FREE)
    svc.close(pid)

    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session, session.begin():
            inst_id = session.query(Installation.id).scalar()
            for name, start, end in (first, second):
                session.add(
                    GroupRange(
                        installation_id=inst_id,
                        parent_id=None,
                        range_start=start,
                        range_end=end,
                        name=name,
                    )
                )
    finally:
        engine.dispose()

    svc = ProjectService()
    pid = svc.open(path)
    svc.create_group_address(pid, 0, address, "Target")
    after = _snapshot(svc.group_ranges(pid, 0))
    assert any(
        name == expected_group and gas == [(address, "Target")]
        for name, _, _, gas, _ in after
    )

    svc.undo(pid)
    assert all(gas == [] for _, _, _, gas, _ in _snapshot(svc.group_ranges(pid, 0)))
    svc.close(pid)

    svc2 = ProjectService()
    pid2 = svc2.open(path)
    try:
        svc2.redo(pid2)
        assert _snapshot(svc2.group_ranges(pid2, 0)) == after
    finally:
        svc2.close(pid2)


def test_create_in_nested_group_outside_parent_span(tmp_path: Path) -> None:
    path = tmp_path / "nested_outside.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-NEST", group_address_style=FREE)
    parent_id = svc.create_free_group_range(pid, 0, None, "Parent", 1, 100)
    svc.close(pid)

    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session, session.begin():
            inst_id = session.query(Installation.id).scalar()
            session.add(
                GroupRange(
                    installation_id=inst_id,
                    parent_id=parent_id,
                    range_start=200,
                    range_end=250,
                    name="Nested",
                )
            )
    finally:
        engine.dispose()

    svc = ProjectService()
    pid = svc.open(path)
    try:
        svc.create_group_address(pid, 0, 220, "Inside Nested")
        assert _snapshot(svc.group_ranges(pid, 0)) == [
            ("Parent", 1, 100, [], [("Nested", 200, 250, [(220, "Inside Nested")], [])])
        ]
    finally:
        svc.close(pid)


def test_free_roundtrip_listing_wins_over_other_group_span(tmp_path: Path) -> None:
    src = tmp_path / "src.xknx"
    svc = ProjectService()
    pid = svc.create(src, "P-LIST", group_address_style=FREE)
    svc.create_free_group_range(pid, 0, None, "Light", 1, 100)
    svc.create_free_group_range(pid, 0, None, "Heating", 101, 200)
    ga_id = svc.create_group_address(pid, 0, 50, "Moved")
    svc.set_group_address_address(pid, ga_id, 160)
    svc.close(pid)

    knxproj_path = tmp_path / "out.knxproj"
    export_knxproj(src, knxproj_path)
    imported_path = tmp_path / "imported.xknx"
    import_knxproj(knxproj_path, imported_path)

    svc2 = ProjectService()
    pid2 = svc2.open(imported_path)
    try:
        assert _snapshot(svc2.group_ranges(pid2, 0)) == [
            ("Light", 1, 100, [(160, "Moved")], []),
            ("Heating", 101, 200, [], []),
        ]
    finally:
        svc2.close(pid2)


def _fake_parser(
    style: str,
    ranges: list[Any],
    addresses: list[tuple[int, str]],
) -> Any:
    gas = [
        SimpleNamespace(
            raw_address=addr,
            name=name,
            dpt=None,
            identifier=f"GA-{addr}",
            description="",
            comment="",
            data_secure_key=None,
        )
        for addr, name in addresses
    ]
    return SimpleNamespace(
        project_info=SimpleNamespace(
            name="Test",
            group_address_style=SimpleNamespace(value=style),
            guid="GUID-1",
            created_by="ETS6",
            last_modified="2020-01-01",
            schema_version="20",
            tool_version="6.0.0",
        ),
        areas=[],
        group_ranges=ranges,
        group_addresses=gas,
        spaces=[],
        functions=[],
        devices=[],
    )


def test_import_skips_invalid_raw_addresses_listed_in_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = SimpleNamespace(
        range_start=1,
        range_end=100,
        name="Light",
        group_ranges=[],
        group_addresses=[0, 50, 70000],
    )
    parser = _fake_parser(
        "Free", [group], [(0, "Zero"), (50, "Valid"), (70000, "TooHigh")]
    )
    monkeypatch.setattr(
        knxproj_import,
        "_parse",
        lambda *_args, **_kwargs: (parser, knxproj_import._RawExtras()),
    )

    dest = tmp_path / "imported.xknx"
    import_knxproj("unused.knxproj", dest)

    svc = ProjectService()
    pid = svc.open(dest)
    try:
        assert _snapshot(svc.group_ranges(pid, 0)) == [
            ("Light", 1, 100, [(50, "Valid")], [])
        ]
    finally:
        svc.close(pid)


def test_three_level_import_keeps_listed_group_outside_every_span(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    middle = SimpleNamespace(
        range_start=1,
        range_end=255,
        name="Middle",
        group_ranges=[],
        group_addresses=[3000],
    )
    main = SimpleNamespace(
        range_start=1,
        range_end=2047,
        name="Main",
        group_ranges=[middle],
        group_addresses=[],
    )
    parser = _fake_parser("ThreeLevel", [main], [(3000, "Outside")])
    monkeypatch.setattr(
        knxproj_import,
        "_parse",
        lambda *_args, **_kwargs: (parser, knxproj_import._RawExtras()),
    )

    dest = tmp_path / "three_imported.xknx"
    import_knxproj("unused.knxproj", dest)

    svc = ProjectService()
    pid = svc.open(dest)
    try:
        assert _snapshot(svc.group_ranges(pid, 0)) == [
            ("Main", 1, 2047, [], [("Middle", 1, 255, [(3000, "Outside")], [])])
        ]
    finally:
        svc.close(pid)
