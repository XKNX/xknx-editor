"""A coupler's filter table must include the project's configured pass-through addresses.

``Unfiltered`` (on a group address or a whole range) and a line's ``AdditionalGroupAddresses`` mean
"route across the coupler regardless of topology". They are imported from the .knxproj and exported
back, so dropping them when programming silently blocks addresses the project says must always pass.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import event
from sqlalchemy.orm import Session

from xknxeditor.proj.core.service import ProjectService
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress, GroupRange, Line, Segment


def _project(tmp_path: Path) -> tuple[ProjectService, str, Path]:
    src = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(src, "P-COUPLER")
    return svc, pid, src


def test_unfiltered_and_additional_are_collected(tmp_path: Path) -> None:
    svc, pid, src = _project(tmp_path)
    area_id = svc.create_area(pid, 0, 2, "Area 1")
    line_id = svc.create_line(pid, area_id, 2, "Line 2")
    plain = svc.create_group_address(pid, 0, 0x0801, "plain")
    flagged = svc.create_group_address(pid, 0, 0x0802, "flagged")
    svc.close(pid)

    with Session(make_engine(url_for(src))) as s:
        s.get(GroupAddress, flagged).unfiltered = True  # type: ignore[union-attr]
        s.get(Line, line_id).additional_group_addresses = "2049,2050"  # type: ignore[union-attr]
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    # coupler 2.2.0 -> area 2, line 2
    unfiltered, additional = svc2.coupler_pass_through(pid2, (2 << 12) | (2 << 8))
    svc2.close(pid2)

    assert 0x0802 in unfiltered
    assert 0x0801 not in unfiltered
    assert additional == [2049, 2050]
    assert plain  # the unflagged address exists but is not passed through


def test_unfiltered_range_is_inherited_by_its_addresses(tmp_path: Path) -> None:
    svc, pid, src = _project(tmp_path)
    ga_id = svc.create_group_address(pid, 0, 0x0901, "in range")
    svc.close(pid)

    with Session(make_engine(url_for(src))) as s:
        ga = s.get(GroupAddress, ga_id)
        assert ga is not None
        rng = s.get(GroupRange, ga.group_range_id)
        assert rng is not None
        rng.unfiltered = True  # mark the whole range, not the address
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    unfiltered, _additional = svc2.coupler_pass_through(pid2, (1 << 12) | (1 << 8))
    svc2.close(pid2)

    assert 0x0901 in unfiltered


def test_a_main_group_passes_the_addresses_of_its_middle_groups(tmp_path: Path) -> None:
    """The flag reaches an address two levels below, and only within its main group."""
    svc, pid, src = _project(tmp_path)
    for raw in (0x0901, 0x0A05, 0x1001):  # 1/1/1, 1/2/5 and 2/0/1
        svc.create_group_address(pid, 0, raw, f"{raw:04x}")
    main = next(r for r in svc.group_ranges(pid, 0) if r.range_start == 0x0800)
    assert not main.group_addresses  # they are all in its middle groups
    svc.close(pid)
    with Session(make_engine(url_for(src))) as s:
        s.get(GroupRange, main.id).unfiltered = True  # type: ignore[union-attr]
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    unfiltered, _additional = svc2.coupler_pass_through(pid2, (1 << 12) | (1 << 8))
    svc2.close(pid2)

    assert unfiltered == [0x0901, 0x0A05]


def test_only_the_addresses_that_pass_are_read(tmp_path: Path) -> None:
    """The hint that a filter table is out of date asks for every coupler after each edit: that
    must not read all group addresses of the project each time."""
    svc, pid, src = _project(tmp_path)
    for i in range(1, 41):
        svc.create_group_address(pid, 0, 0x0800 + i, f"GA {i}")
    svc.close(pid)
    with Session(make_engine(url_for(src))) as s:
        s.query(GroupAddress).filter_by(address=0x0803).one().unfiltered = True
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    loaded: list[object] = []

    def record(target: object, _context: object) -> None:
        loaded.append(target)

    event.listen(GroupAddress, "load", record)
    try:
        unfiltered, _additional = svc2.coupler_pass_through(pid2, (1 << 12) | (1 << 8))
    finally:
        event.remove(GroupAddress, "load", record)
    svc2.close(pid2)

    assert unfiltered == [0x0803]
    assert len(loaded) <= 1


def test_additional_addresses_are_scoped_to_the_couplers_own_line(
    tmp_path: Path,
) -> None:
    svc, pid, src = _project(tmp_path)
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    line_a = svc.create_line(pid, area_id, 1, "Line 1")
    line_b = svc.create_line(pid, area_id, 2, "Line 2")
    svc.close(pid)

    with Session(make_engine(url_for(src))) as s:
        s.get(Line, line_a).additional_group_addresses = "111"  # type: ignore[union-attr]
        s.get(Line, line_b).additional_group_addresses = "222"  # type: ignore[union-attr]
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    _u, additional_a = svc2.coupler_pass_through(pid2, (2 << 12) | (1 << 8))
    _u2, additional_b = svc2.coupler_pass_through(pid2, (2 << 12) | (2 << 8))
    svc2.close(pid2)

    assert additional_a == [111]
    assert additional_b == [222]


def test_additional_addresses_of_the_segment_the_coupler_feeds(
    tmp_path: Path,
) -> None:
    svc, pid, src = _project(tmp_path)
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    line_id = svc.create_line(pid, area_id, 1, "Line 1")
    sub = svc.add_segment(pid, line_id)
    svc.close(pid)

    with Session(make_engine(url_for(src))) as s:
        line = s.get(Line, line_id)
        assert line is not None
        line.additional_group_addresses = "100,200"  # the union kept on the line
        for segment in line.segments:
            segment.additional_group_addresses = "200" if segment.id == sub else "100"
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    # The line coupler feeds the main segment; a segment coupler its own segment.
    _u, line_coupler = svc2.coupler_pass_through(pid2, (2 << 12) | (1 << 8))
    _u2, segment_coupler = svc2.coupler_pass_through(
        pid2, (2 << 12) | (1 << 8) | 100, sub
    )
    svc2.close(pid2)

    assert line_coupler == [100]
    assert segment_coupler == [200]


def test_a_main_segment_without_additional_addresses_adds_none(
    tmp_path: Path,
) -> None:
    svc, pid, src = _project(tmp_path)
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    line_id = svc.create_line(pid, area_id, 1, "Line 1")
    sub = svc.add_segment(pid, line_id)
    svc.close(pid)

    with Session(make_engine(url_for(src))) as s:
        line = s.get(Line, line_id)
        assert line is not None
        line.additional_group_addresses = "200"
        for segment in line.segments:
            if segment.id == sub:
                segment.additional_group_addresses = "200"
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    _u, additional = svc2.coupler_pass_through(pid2, (2 << 12) | (1 << 8))
    svc2.close(pid2)

    # Only the sub segment lists one: it belongs to that segment's coupler.
    assert additional == []


def test_several_couplers_are_read_in_the_queries_of_one(tmp_path: Path) -> None:
    svc, pid, src = _project(tmp_path)
    svc.create_group_address(pid, 0, 0x0802, "flagged")
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    lines = [svc.create_line(pid, area_id, n, f"Line {n}") for n in (1, 2, 3)]
    sub = svc.add_segment(pid, lines[0])
    svc.close(pid)
    with Session(make_engine(url_for(src))) as s:
        s.query(GroupAddress).one().unfiltered = True
        for line_id, listed in zip(lines, ("1", "2,x,70000, 3", ""), strict=True):
            s.get(Line, line_id).additional_group_addresses = listed  # type: ignore[union-attr]
        s.get(Segment, sub).additional_group_addresses = "9"  # type: ignore[union-attr]
        s.commit()

    svc2 = ProjectService()
    pid2 = svc2.open(src)
    state = svc2._state(pid2)  # pyright: ignore[reportPrivateUsage]
    queries: list[str] = []

    def record(*args: object) -> None:
        queries.append(str(args[2]))

    couplers = [(0x2100, None), (0x2200, None), (0x2300, None), (0x2164, sub)]
    unknown = [(0x3100, None), (0x2165, 9999)]
    event.listen(state.engine, "before_cursor_execute", record)
    try:
        one = svc2.coupler_pass_through(pid2, 0x2200)
        for_one = len(queries)
        several = svc2.coupler_pass_throughs(pid2, [*couplers, *unknown])
        for_several = len(queries) - for_one
    finally:
        event.remove(state.engine, "before_cursor_execute", record)
    svc2.close(pid2)

    # A segment of line 2.1 lists its own, so its coupler takes those of the main segment: none.
    assert several == {
        (0x2100, None): ([0x0802], []),
        (0x2200, None): ([0x0802], [2, 3]),
        (0x2300, None): ([0x0802], []),
        (0x2164, sub): ([0x0802], [9]),
        (0x3100, None): ([0x0802], []),
        (0x2165, 9999): ([0x0802], []),
    }
    assert one == several[0x2200, None]
    assert for_several == for_one
