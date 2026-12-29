"""The next free group addresses in a row, within one middle group, main group or none (#1952)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    format_ga,
    free_block,
    group_capacity,
    in_same_group,
    parse_ga,
)

FREE, TWO, THREE = (
    GroupAddressStyle.FREE,
    GroupAddressStyle.TWO_LEVEL,
    GroupAddressStyle.THREE_LEVEL,
)


def _block(
    style: GroupAddressStyle, start: str, count: int, *used: str | range
) -> str | None:
    taken: set[int] = set()
    for item in used:
        taken |= set(item) if isinstance(item, range) else {parse_ga(item, style)}
    found = free_block(taken, parse_ga(start, style), count, style)
    return None if found is None else format_ga(found, style)


@pytest.mark.parametrize(
    ("style", "start", "count", "used", "found"),
    [
        # Gaps that are too small are skipped, one that is just large enough is not.
        (THREE, "1/1/1", 3, ["1/1/2", "1/1/5", "1/1/9"], "1/1/6"),
        (TWO, "1/1", 3, ["1/2", "1/5", "1/9"], "1/6"),
        (FREE, "1", 3, ["2", "5", "9"], "6"),
        # Not across the end of a group, also when the addresses are free on both sides.
        (THREE, "1/1/254", 2, [], "1/1/254"),
        (THREE, "1/1/254", 3, [], "1/2/0"),
        (THREE, "1/7/255", 2, [], "2/0/0"),
        (TWO, "1/2046", 2, [], "1/2046"),
        (TWO, "1/2046", 3, [], "2/0"),
        # Main groups with two levels have no middle groups to stop at.
        (TWO, "1/255", 2, [], "1/255"),
        (FREE, "255", 2, [], "255"),
        (FREE, "2047", 2, [], "2047"),
        # Whole groups.
        (THREE, "1/1/1", 256, [], "1/2/0"),
        (THREE, "1/1/0", 256, ["1/2/7"], "1/1/0"),
        (THREE, "1/1/0", 256, ["1/1/255", "1/2/7"], "1/3/0"),
        (TWO, "0/1", 2048, [], "1/0"),
        # Up to the last address, and none after it.
        (THREE, "31/7/254", 2, [], "31/7/254"),
        (THREE, "31/7/255", 2, [], None),
        (TWO, "31/2047", 2, [], None),
        (FREE, "65535", 2, [], None),
        (THREE, "31/7/255", 1, ["31/7/255"], None),
        (FREE, "1", 65535, [], "1"),
        (FREE, "1", 65535, ["40000"], None),
    ],
)
def test_the_next_gap_that_is_large_enough(
    style: GroupAddressStyle,
    start: str,
    count: int,
    used: list[str],
    found: str | None,
) -> None:
    assert _block(style, start, count, *used) == found


@pytest.mark.parametrize("style", list(GroupAddressStyle))
def test_address_0_is_never_part_of_it(style: GroupAddressStyle) -> None:
    assert free_block(set(), 0, 1, style) == 1
    assert free_block(set(), 0, 255, style) == 1
    # Group 0/0 has one address less than the others.
    assert free_block(set(), 0, 256, THREE) == 256
    assert free_block(set(), 0, 2048, TWO) == 2048


@pytest.mark.parametrize(("style", "most"), [(THREE, 256), (TWO, 2048), (FREE, 65535)])
def test_more_than_a_group_holds_is_refused(
    style: GroupAddressStyle, most: int
) -> None:
    assert group_capacity(style) == most
    assert free_block(set(), 1, most, style) is not None
    for count in (0, -1, most + 1):
        with pytest.raises(ValueError, match=f"1 to {most}"):
            free_block(set(), 1, count, style)


def test_the_group_two_addresses_share() -> None:
    first, second = parse_ga("1/1/255", THREE), parse_ga("1/2/0", THREE)
    assert not in_same_group(first, second, THREE)
    assert in_same_group(first, second, TWO)
    assert not in_same_group(2047, 2048, TWO)
    assert in_same_group(1, 65535, FREE)


@pytest.mark.parametrize("style", list(GroupAddressStyle))
def test_it_is_the_first_one_that_fits(style: GroupAddressStyle) -> None:
    """Compared with trying every start, close to the end, where all limits meet."""
    rng = random.Random(1952)
    low = 0x10000 - 700
    for _ in range(60):
        share = rng.choice((0.01, 0.05, 0.3))
        used = {value for value in range(low, 0x10000) if rng.random() < share}
        start, count = rng.randrange(low, 0x10000), rng.choice((1, 2, 7, 40, 200))
        expected = next(
            (
                first
                for first in range(start, 0x10000 - count + 1)
                if in_same_group(first, first + count - 1, style)
                and used.isdisjoint(range(first, first + count))
            ),
            None,
        )
        assert free_block(used, start, count, style) == expected


def test_the_project_gives_the_first_of_several_free_ones(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-1952")
    for address in (1, 4, 256 + 3):
        svc.create_group_address(pid, 0, address, "")
    assert svc.next_free_group_address(pid, 0) == 2
    assert svc.next_free_group_address(pid, 0, count=2) == 2
    assert svc.next_free_group_address(pid, 0, count=3) == 5
    assert svc.next_free_group_address(pid, 0, start=254, count=3) == 256
    assert svc.next_free_group_address(pid, 0, start=255, count=4) == 256 + 4
    with pytest.raises(ValueError, match="no 2 free group addresses in a row"):
        svc.next_free_group_address(pid, 0, start=65535, count=2)
    with pytest.raises(ValueError, match="1 to 256"):
        svc.next_free_group_address(pid, 0, count=257)
    svc.close(pid)
