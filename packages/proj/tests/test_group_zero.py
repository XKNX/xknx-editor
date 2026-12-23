"""Main group 0 and middle group 0/0: their range starts at 1, as group address 0/0/0 is reserved.
Their group addresses keep their number when the group, or one of them, moves."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, ReservedGroupAddressError
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga, parse_ga
from xknxeditor.proj.core.events import MoveGroupRange, SetGroupRangeAddress
from xknxeditor.proj.core.service import GroupRangeInfo

_THREE = GroupAddressStyle.THREE_LEVEL
_TWO = GroupAddressStyle.TWO_LEVEL
_FREE = GroupAddressStyle.FREE


def _project(
    tmp_path: Path, *addresses: str, style: GroupAddressStyle = _THREE
) -> tuple[ProjectService, str]:
    """A project with ``addresses``, each named as it is."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01", group_address_style=style)
    for text in addresses:
        svc.create_group_address(pid, 0, parse_ga(text, style), text)
    return svc, pid


def _addresses(
    svc: ProjectService, pid: str, style: GroupAddressStyle = _THREE
) -> dict[str, str]:
    """The address of each group address by its name, each in the range that holds it."""
    found: dict[str, str] = {}

    def walk(ranges: list[GroupRangeInfo]) -> None:
        for group_range in ranges:
            for ga in group_range.group_addresses:
                assert 1 <= ga.address <= 0xFFFF
                assert group_range.range_start <= ga.address <= group_range.range_end
                found[ga.name] = format_ga(ga.address, style)
            walk(group_range.children)

    walk(svc.group_ranges(pid, 0))
    return found


def _spans(svc: ProjectService, pid: str) -> list[tuple[int, str, int, int]]:
    """Every range as (depth, number, start, end), top down."""
    spans: list[tuple[int, str, int, int]] = []

    def walk(ranges: list[GroupRangeInfo], depth: int) -> None:
        for r in ranges:
            spans.append((depth, r.address, r.range_start, r.range_end))
            walk(r.children, depth + 1)

    walk(svc.group_ranges(pid, 0), 0)
    return spans


def _range(svc: ProjectService, pid: str, number: str) -> int:
    def walk(ranges: list[GroupRangeInfo]) -> int | None:
        for r in ranges:
            if r.address == number:
                return r.id
            if (found := walk(r.children)) is not None:
                return found
        return None

    found = walk(svc.group_ranges(pid, 0))
    assert found is not None
    return found


def _ga(svc: ProjectService, pid: str, name: str) -> int:
    return next(g.id for g in svc.group_addresses(pid) if g.name == name)


def _start_at_zero(svc: ProjectService, pid: str, *numbers: str) -> None:
    """The ranges ``numbers`` start at 0, as an imported file can have them."""
    svc.set_fields(
        pid,
        [["group_range", _range(svc, pid, n), {"range_start": 0}] for n in numbers],
    )


def _check(
    svc: ProjectService,
    pid: str,
    step: Callable[[], object],
    after: dict[str, str],
    style: GroupAddressStyle = _THREE,
) -> None:
    """``step`` gives the group addresses the addresses ``after``, its undo those before, and a
    redo ``after`` again; the ranges as well."""
    addresses, spans = _addresses(svc, pid, style), _spans(svc, pid)
    step()
    assert _addresses(svc, pid, style) == after
    new_spans = _spans(svc, pid)
    for _ in range(2):
        svc.undo(pid)
        assert (_addresses(svc, pid, style), _spans(svc, pid)) == (addresses, spans)
        svc.redo(pid)
        assert (_addresses(svc, pid, style), _spans(svc, pid)) == (after, new_spans)


@pytest.mark.parametrize("zero_start", [False, True])
def test_main_group_0_gets_another_number_and_0_again(
    tmp_path: Path, zero_start: bool
) -> None:
    svc, pid = _project(tmp_path, "0/0/1", "0/0/255", "0/1/0", "0/2/7")
    if zero_start:
        _start_at_zero(svc, pid, "0", "0/0")
    main = _range(svc, pid, "0")
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, main, 5),
        {"0/0/1": "5/0/1", "0/0/255": "5/0/255", "0/1/0": "5/1/0", "0/2/7": "5/2/7"},
    )
    assert _spans(svc, pid) == [
        (0, "5", 10240, 12287),
        (1, "5/0", 10240, 10495),
        (1, "5/1", 10496, 10751),
        (1, "5/2", 10752, 11007),
    ]
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, main, 0),
        {n: n for n in ("0/0/1", "0/0/255", "0/1/0", "0/2/7")},
    )
    # As groups made with the number 0, so that a new group address finds them.
    assert _spans(svc, pid) == [
        (0, "0", 1, 2047),
        (1, "0/0", 1, 255),
        (1, "0/1", 256, 511),
        (1, "0/2", 512, 767),
    ]
    svc.create_group_address(pid, 0, 9, "0/0/9")
    assert len(_spans(svc, pid)) == 4


@pytest.mark.parametrize("zero_start", [False, True])
def test_middle_group_0_gets_another_number_and_moves(
    tmp_path: Path, zero_start: bool
) -> None:
    svc, pid = _project(tmp_path, "0/0/1", "0/0/255", "5/1/4")
    if zero_start:
        _start_at_zero(svc, pid, "0", "0/0")
    middle = _range(svc, pid, "0/0")
    other = {"5/1/4": "5/1/4"}
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, middle, 3),
        {"0/0/1": "0/3/1", "0/0/255": "0/3/255", **other},
    )
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, middle, 0),
        {"0/0/1": "0/0/1", "0/0/255": "0/0/255", **other},
    )
    _check(
        svc,
        pid,
        lambda: svc.move_group_range(pid, middle, _range(svc, pid, "5")),
        {"0/0/1": "5/0/1", "0/0/255": "5/0/255", **other},
    )
    _check(
        svc,
        pid,
        lambda: svc.move_group_range(pid, middle, _range(svc, pid, "0")),
        {"0/0/1": "0/0/1", "0/0/255": "0/0/255", **other},
    )


def test_a_middle_group_0_moves_to_the_next_number_when_0_is_taken(
    tmp_path: Path,
) -> None:
    svc, pid = _project(tmp_path, "0/0/1", "5/0/4")
    svc.move_group_range(pid, _range(svc, pid, "0/0"), _range(svc, pid, "5"))
    assert _addresses(svc, pid) == {"0/0/1": "5/1/1", "5/0/4": "5/0/4"}


@pytest.mark.parametrize("zero_start", [False, True])
def test_the_number_a_group_has_already_changes_nothing(
    tmp_path: Path, zero_start: bool
) -> None:
    svc, pid = _project(tmp_path, "0/0/1")
    if zero_start:
        _start_at_zero(svc, pid, "0", "0/0")
    steps = len(svc.history(pid))
    svc.set_group_range_number(pid, _range(svc, pid, "0"), 0)
    svc.set_group_range_number(pid, _range(svc, pid, "0/0"), 0)
    assert len(svc.history(pid)) == steps
    assert _addresses(svc, pid) == {"0/0/1": "0/0/1"}


def test_two_level_main_group_0(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, "0/1", "0/2047", "3/0", style=_TWO)
    main = _range(svc, pid, "0")
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, main, 5),
        {"0/1": "5/1", "0/2047": "5/2047", "3/0": "3/0"},
        _TWO,
    )
    _check(
        svc,
        pid,
        lambda: svc.set_group_range_number(pid, main, 0),
        {"0/1": "0/1", "0/2047": "0/2047", "3/0": "3/0"},
        _TWO,
    )
    # One group address out of group 0 and back.
    ga = _ga(svc, pid, "0/1")
    svc.move_group_address(pid, ga, _range(svc, pid, "3"))
    assert _addresses(svc, pid, _TWO)["0/1"] == "3/1"
    svc.move_group_address(pid, ga, main)
    assert _addresses(svc, pid, _TWO)["0/1"] == "0/1"
    with pytest.raises(ReservedGroupAddressError):
        svc.set_group_range_number(pid, main, 4)
        svc.set_group_range_number(pid, _range(svc, pid, "3"), 0)


@pytest.mark.parametrize("zero_start", [False, True])
def test_a_group_address_moves_out_of_middle_group_0_and_back(
    tmp_path: Path, zero_start: bool
) -> None:
    svc, pid = _project(tmp_path, "0/0/7", "0/0/8", "5/0/1")
    if zero_start:
        _start_at_zero(svc, pid, "0", "0/0")
    ga = _ga(svc, pid, "0/0/7")
    rest = {"0/0/8": "0/0/8", "5/0/1": "5/0/1"}
    _check(
        svc,
        pid,
        lambda: svc.move_group_address(pid, ga, _range(svc, pid, "5/0")),
        {"0/0/7": "5/0/7", **rest},
    )
    _check(
        svc,
        pid,
        lambda: svc.move_group_address(pid, ga, _range(svc, pid, "0/0")),
        {"0/0/7": "0/0/7", **rest},
    )
    # Into the group that is there, not into a second one with that number.
    assert [number for _, number, *_ in _spans(svc, pid)] == ["0", "0/0", "5", "5/0"]


@pytest.mark.parametrize("zero_start", [False, True])
def test_no_group_address_becomes_0_0_0(tmp_path: Path, zero_start: bool) -> None:
    svc, pid = _project(tmp_path, "0/1/1", "0/0/3", "5/0/0", "5/3/0")
    if zero_start:
        _start_at_zero(svc, pid, "0", "0/0")
    # A single one gets the lowest free number.
    ga = _ga(svc, pid, "5/0/0")
    svc.move_group_address(pid, ga, _range(svc, pid, "0/0"))
    assert _addresses(svc, pid)["5/0/0"] == "0/0/1"
    svc.undo(pid)
    # A middle group with it the next free number.
    svc.remove_group_range(pid, _range(svc, pid, "0/0"))
    svc.move_group_range(pid, _range(svc, pid, "5/0"), _range(svc, pid, "0"))
    assert _addresses(svc, pid)["5/0/0"] == "0/2/0"
    svc.undo(pid)
    # The number 0 is refused.
    svc.remove_group_range(pid, _range(svc, pid, "0/1"))
    svc.set_group_range_number(pid, _range(svc, pid, "0"), 1)
    before, steps = _addresses(svc, pid), len(svc.history(pid))
    with pytest.raises(
        ReservedGroupAddressError, match="5/0/0 would become 0/0/0"
    ) as refused:
        svc.set_group_range_number(pid, _range(svc, pid, "5"), 0)
    assert (refused.value.address, refused.value.reserved) == ("5/0/0", "0/0/0")
    assert (_addresses(svc, pid), len(svc.history(pid))) == (before, steps)
    # x/3/0 is none of the first middle group: it becomes 0/3/0.
    svc.remove_group_address(pid, ga)
    svc.set_group_range_number(pid, _range(svc, pid, "5"), 0)
    assert _addresses(svc, pid)["5/3/0"] == "0/3/0"


def test_a_middle_group_with_number_0_is_refused_in_main_group_0(
    tmp_path: Path,
) -> None:
    svc, pid = _project(tmp_path, "0/3/0")
    middle = _range(svc, pid, "0/3")
    with pytest.raises(ReservedGroupAddressError, match="0/3/0 would become 0/0/0"):
        svc.set_group_range_number(pid, middle, 0)
    assert _addresses(svc, pid) == {"0/3/0": "0/3/0"}


def _free_range(
    svc: ProjectService, pid: str, name: str, start: int, end: int, parent: int | None
) -> int:
    return svc.create_free_group_range(pid, 0, parent, name, start, end)


def test_free_ranges_from_1_move_with_their_group_addresses(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, style=_FREE)
    first = _free_range(svc, pid, "First", 1, 256, None)
    target = _free_range(svc, pid, "Target", 1000, 2000, None)
    for address in (1, 256):
        svc.create_group_address_in(pid, first, address, str(address))
    # By 1000 and by a multiple of 256: a Free style range has no number that skips 0.
    _check(
        svc,
        pid,
        lambda: svc.move_group_range(pid, first, target),
        {"1": "1000", "256": "1255"},
        _FREE,
    )
    assert _spans(svc, pid)[1] == (1, "", 1000, 1255)
    svc.undo(pid)
    svc.undo(pid)
    svc.undo(pid)
    svc.undo(pid)
    target = _free_range(svc, pid, "Target", 257, 2000, None)
    svc.create_group_address_in(pid, first, 1, "1")
    svc.move_group_range(pid, first, target)
    assert _addresses(svc, pid, _FREE) == {"1": "257"}
    assert _spans(svc, pid) == [(0, "", 257, 2000), (1, "", 257, 512)]


def test_free_ranges_that_start_at_0(tmp_path: Path) -> None:
    """As a file can have them. No group address gets 0, and one that stays where it is keeps
    its address."""
    svc, pid = _project(tmp_path, style=_FREE)
    outer = _free_range(svc, pid, "Outer", 1, 999, None)
    inner = _free_range(svc, pid, "Inner", 1, 99, outer)
    other = _free_range(svc, pid, "Other", 2000, 2099, None)
    svc.create_group_address_in(pid, inner, 1, "one")
    svc.create_group_address_in(pid, other, 2099, "other")
    svc.set_fields(
        pid, [["group_range", r, {"range_start": 0}] for r in (outer, inner)]
    )
    _check(
        svc,
        pid,
        lambda: svc.move_group_range(pid, inner, other),
        {"one": "2000", "other": "2099"},
        _FREE,
    )
    assert _spans(svc, pid) == [
        (0, "", 0, 999),
        (0, "", 2000, 2099),
        (1, "", 2000, 2098),
    ]
    # Back into the range that starts at 0: the lowest place there is 1.
    _check(
        svc,
        pid,
        lambda: svc.move_group_range(pid, inner, outer),
        {"one": "1", "other": "2099"},
        _FREE,
    )


@pytest.mark.parametrize("reopen", [False, True])
def test_steps_an_earlier_version_stored_are_undone_and_redone_as_made(
    tmp_path: Path, reopen: bool
) -> None:
    """They hold only the offset, one too low from group 0, and a range that got the number 0
    starts at 0. Undo gives the addresses before them, redo those the later steps were made
    on."""
    svc, pid = _project(tmp_path, "0/0/1", "0/1/1", "5/1/1", "6/1/1")
    start = (_addresses(svc, pid), _spans(svc, pid))
    store = svc._state(pid).store
    steps = [
        SetGroupRangeAddress(
            range_id=_range(svc, pid, "0"), offset=parse_ga("7/0/0", _THREE) - 1
        ),
        SetGroupRangeAddress(
            range_id=_range(svc, pid, "5"), offset=-parse_ga("5/0/0", _THREE)
        ),
    ]
    middle = _range(svc, pid, "0/0")
    states = [start]
    for step in steps:
        store.append(step)
        states.append((_addresses(svc, pid), _spans(svc, pid)))
    store.append(
        MoveGroupRange(
            range_id=middle,
            new_parent_id=_range(svc, pid, "6"),
            offset=-parse_ga("1/0/0", _THREE),
        )
    )
    states.append((_addresses(svc, pid), _spans(svc, pid)))
    assert states[1][0]["0/0/1"] == "7/0/0"
    assert all("starts" not in entry.data for entry in svc.history(pid))
    if reopen:
        svc.close(pid)
        pid = svc.open(tmp_path / "p.xknx")
    for _ in range(2):
        for state in reversed(states[:-1]):
            assert svc.undo(pid)
            assert (_addresses(svc, pid), _spans(svc, pid)) == state
        for state in states[1:]:
            assert svc.redo(pid)
            assert (_addresses(svc, pid), _spans(svc, pid)) == state


def test_a_new_step_is_undone_after_reopening(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, "0/0/1", "0/2/0")
    before = (_addresses(svc, pid), _spans(svc, pid))
    svc.set_group_range_number(pid, _range(svc, pid, "0"), 5)
    svc.close(pid)
    pid = svc.open(tmp_path / "p.xknx")
    assert _addresses(svc, pid) == {"0/0/1": "5/0/1", "0/2/0": "5/2/0"}
    svc.undo(pid)
    assert (_addresses(svc, pid), _spans(svc, pid)) == before


def test_a_group_another_version_numbered_0_stays_right(tmp_path: Path) -> None:
    """Its range starts at 0: it gets another number, new group addresses go into it."""
    svc, pid = _project(tmp_path, "5/0/1")
    main = _range(svc, pid, "5")
    svc._state(pid).store.append(
        SetGroupRangeAddress(range_id=main, offset=-parse_ga("5/0/0", _THREE))
    )
    assert _spans(svc, pid)[0] == (0, "0", 0, 2047)
    svc.create_group_address(pid, 0, 2, "0/0/2")
    assert len(_spans(svc, pid)) == 2
    svc.set_group_range_number(pid, main, 7)
    assert _addresses(svc, pid) == {"5/0/1": "7/0/1", "0/0/2": "7/0/2"}


@pytest.mark.parametrize("style", [_THREE, _TWO, _FREE])
def test_a_group_address_moves_into_the_range_named(
    tmp_path: Path, style: GroupAddressStyle
) -> None:
    """Also where an earlier import put a middle group below middle group 0: not into a new
    group of that number."""
    svc, pid = _project(tmp_path, style=style)
    if style is _FREE:
        source = _free_range(svc, pid, "Source", 10, 19, None)
        target = _free_range(svc, pid, "Target", 20, 29, None)
        svc.create_group_address_in(pid, source, 10, "A")
        after = "20"
    elif style is _TWO:
        svc.create_group_address(pid, 0, parse_ga("0/7", _TWO), "A")
        target = svc.create_group_range(pid, 0, None, "Target", 4)
        after = "4/7"
    else:
        svc.create_group_address(pid, 0, parse_ga("0/0/7", _THREE), "A")
        target = svc.create_group_range(pid, 0, _range(svc, pid, "0"), "Target", 1)
        svc.set_fields(
            pid,
            [["group_range", target, {"parent_id": _range(svc, pid, "0/0")}]],
        )
        after = "0/1/7"
    assert target is not None
    ranges = len(_spans(svc, pid))
    _check(
        svc,
        pid,
        lambda: svc.move_group_address(pid, _ga(svc, pid, "A"), target),
        {"A": after},
        style,
    )
    assert len(_spans(svc, pid)) == ranges
    assert svc.group_address(pid, _ga(svc, pid, "A")).text == after


def test_a_group_address_in_a_main_group_moves_into_its_middle_group(
    tmp_path: Path,
) -> None:
    """An earlier import could leave it in the main group; it keeps its address."""
    svc, pid = _project(tmp_path, "0/0/7", "5/0/7", "5/2/7")
    svc.set_fields(
        pid,
        [
            [
                "group_address",
                _ga(svc, pid, name),
                {"group_range_id": _range(svc, pid, name[0])},
            ]
            for name in ("0/0/7", "5/0/7", "5/2/7")
        ],
    )
    for name in ("0/0/7", "5/0/7", "5/2/7"):
        svc.move_group_address(
            pid, _ga(svc, pid, name), _range(svc, pid, name.rsplit("/", 1)[0])
        )
    assert _addresses(svc, pid) == {n: n for n in ("0/0/7", "5/0/7", "5/2/7")}


@pytest.mark.parametrize("style", [_THREE, _TWO])
def test_a_group_an_earlier_version_numbered_0_again_is_found(
    tmp_path: Path, style: GroupAddressStyle
) -> None:
    """From 0 to 5 and back it left the range from 0 to one too low an end."""
    first = "0/0/7" if style is _THREE else "0/7"
    svc, pid = _project(tmp_path, first, style=style)
    main = _range(svc, pid, "0")
    for offset in ((5 << 11) - 1, -(5 << 11)):
        svc._state(pid).store.append(SetGroupRangeAddress(range_id=main, offset=offset))
    spans = _spans(svc, pid)
    assert spans[0] == (0, "0", 0, 2046)
    svc.create_group_address(pid, 0, 9, "new")
    assert _spans(svc, pid) == spans


def test_the_history_names_main_group_0(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path, "0/0/1")
    svc.rename_group_range(pid, _range(svc, pid, "0/0"), "Middle")
    svc.rename_group_range(pid, _range(svc, pid, "0"), "Main")
    targets = [entry.data["target"] for entry in svc.history(pid)[:2]]
    assert targets == ["0/ Main group 0", "0/0/ Middle group 0/0"]


def test_a_moved_group_takes_no_group_address_twice(tmp_path: Path) -> None:
    """An earlier import put 0/1 below 0/0, so it goes along with it."""
    svc, pid = _project(tmp_path, "0/0/1", "0/1/1", "5/1/1", "0/4/1")
    middle = _range(svc, pid, "0/0")
    svc.set_fields(
        pid, [["group_range", _range(svc, pid, "0/1"), {"parent_id": middle}]]
    )
    before, steps = _addresses(svc, pid), len(svc.history(pid))
    with pytest.raises(ValueError, match="is taken"):
        svc.move_group_range(pid, middle, _range(svc, pid, "5"))
    with pytest.raises(ValueError, match="is taken"):
        svc.set_group_range_number(pid, middle, 3)
    assert (_addresses(svc, pid), len(svc.history(pid))) == (before, steps)
    svc.set_group_range_number(pid, middle, 6)
    assert _addresses(svc, pid)["0/1/1"] == "0/7/1"


def test_a_free_range_with_an_address_outside_it_never_gets_it_to_0(
    tmp_path: Path,
) -> None:
    svc, pid = _project(tmp_path, style=_FREE)
    source = _free_range(svc, pid, "Source", 101, 110, None)
    target = _free_range(svc, pid, "Target", 1, 10, None)
    ga = svc.create_group_address_in(pid, source, 101, "A")
    svc.set_group_address_address(pid, ga, 100)
    steps = len(svc.history(pid))
    with pytest.raises(ValueError, match="does not fit"):
        svc.move_group_range(pid, source, target)
    assert svc.group_address(pid, ga).address == 100
    assert len(svc.history(pid)) == steps
