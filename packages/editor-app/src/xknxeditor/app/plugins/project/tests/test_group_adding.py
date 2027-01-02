"""The numbers and names new groups and group addresses get, whichever user interface adds them."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.group_adding import (
    AddedRange,
    FreeRangeAdder,
    GroupAdder,
    GroupAddressAdder,
    NoRoomToAdd,
    Numbering,
    adding_target,
    address_room,
    default_capacity,
    free_range_limits,
    group_addresses_fit,
    group_room,
    start_range,
)
from xknxeditor.app.plugins.project.history import step_label
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import Allocation
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

FREE = GroupAddressStyle.FREE
THREE = GroupAddressStyle.THREE_LEVEL

type OpenProject = Callable[[GroupAddressStyle], ProjectService]


@pytest.fixture
def new_project(tmp_path: Path) -> Iterator[OpenProject]:
    opened: list[ProjectService] = []

    def make(style: GroupAddressStyle) -> ProjectService:
        project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
        project.set_logger(Logger(LogService(), "project"))
        opened.append(project)
        project.new(tmp_path / "p.xknx", group_address_style=style)
        for node in project.get_group_range_tree():
            project.remove_group_range(node.id)
        return project

    yield make
    for project in opened:
        project.close()


def _range(
    id_: int, start: int, end: int, *used: int, address: str = ""
) -> GroupRangeInfo:
    addresses = [
        GroupAddressInfo(n, n, str(n), "", None, [], "", "", False) for n in used
    ]
    return GroupRangeInfo(id_, f"Range {id_}", start, end, [], addresses, address)


def _start(number: int) -> Numbering:
    return Numbering(Allocation.START_WITH, number)


def _shown(project: ProjectService) -> dict[str, str]:
    return {node.address: node.name for node in project.get_group_range_tree()}


def test_main_groups_get_free_numbers_and_the_default_name(
    new_project: OpenProject,
) -> None:
    project = new_project(THREE)
    assert project.create_group_range(None, "Mine", 6) is not None

    def adder(numbering: Numbering) -> GroupAdder:
        tree = project.get_group_range_tree()
        return GroupAdder(tree, None, numbering, project.create_group_range)

    adding = adder(_start(5))
    adding.add("  ")
    adding.add(" Blinds ")
    adder(Numbering()).add("Lowest")
    adder(Numbering(Allocation.APPEND)).add("After the highest")
    assert _shown(project) == {
        "0": "Lowest",
        "5": S.GA_DEFAULT_MAIN_GROUP,
        "6": "Mine",
        "7": "Blinds",
        "8": "After the highest",
    }
    assert group_room(project.get_group_range_tree(), None) == 27
    # A number asked for is that one or none.
    adder(Numbering()).add("Asked", number=31)
    with pytest.raises(NoRoomToAdd, match=S.ADD_LIMIT_REACHED):
        adder(Numbering()).add("Taken", number=31)


def test_a_main_group_takes_eight_middle_groups(new_project: OpenProject) -> None:
    project = new_project(THREE)
    main_id = project.create_group_range(None, "Lights", 31)
    (main,) = project.get_group_range_tree()
    adding = GroupAdder([main], main, _start(6), project.create_group_range)
    assert adding.fits(2) and not adding.fits(3)
    ids = [adding.add("") for _ in range(8)]
    with pytest.raises(NoRoomToAdd):
        adding.add("")
    (main,) = project.get_group_range_tree()
    assert main.id == main_id
    numbers = {child.id: child.address for child in main.children}
    # Past the last number it goes on with the lowest free one.
    assert [numbers[i] for i in ids] == [f"31/{n}" for n in (6, 7, 0, 1, 2, 3, 4, 5)]
    assert {child.name for child in main.children} == {S.GA_DEFAULT_MIDDLE_GROUP}
    assert group_room([main], main) == 0


def test_free_ranges_go_beside_the_others(new_project: OpenProject) -> None:
    project = new_project(FREE)

    def adder(parent: GroupRangeInfo | None, numbering: Numbering) -> FreeRangeAdder:
        tree = project.get_group_range_tree()
        return FreeRangeAdder(tree, parent, numbering, project.create_free_group_range)

    at_top = adder(None, _start(5000))
    first = at_top.add("", default_capacity(None))
    second = at_top.add("Small", 10)
    assert (first.start, first.end) == (5000, 6023)
    assert (second.start, second.end) == (6024, 6033)
    parent = next(n for n in project.get_group_range_tree() if n.id == first.id)
    assert parent.name == S.GA_DEFAULT_GROUP_RANGE
    assert free_range_limits(parent) == (5000, 6023)
    assert default_capacity(parent) == 255
    inner = adder(parent, Numbering()).add("Inner", 255)
    assert (inner.start, inner.end) == (5000, 5254)
    # It does not fit beside the one that is there.
    parent = next(n for n in project.get_group_range_tree() if n.id == first.id)
    with pytest.raises(NoRoomToAdd):
        adder(parent, Numbering()).add("Too large", 1024)


def test_ranges_have_to_fit_from_the_start_on() -> None:
    created: list[tuple[int | None, str, int, int]] = []

    def create(parent: int | None, name: str, start: int, end: int) -> int:
        created.append((parent, name, start, end))
        return len(created)

    parent = _range(7, 100, 199)
    parent.children.append(_range(8, 150, 159))
    adding = FreeRangeAdder([parent], parent, _start(140), create)
    assert adding.fits([10, 40])
    assert not adding.fits([10, 41])
    assert not adding.fits([10, 40, 1])
    # Asking takes no place.
    assert adding.add("Here", 10) == AddedRange(1, 140, 149)
    assert created == [(7, "Here", 140, 149)]
    assert not adding.fits([41])


def test_group_addresses_count_within_their_group(new_project: OpenProject) -> None:
    project = new_project(THREE)
    main_id = project.create_group_range(None, "Lights", 1)
    project.create_group_range(main_id, "Ground", 2)
    (main,) = project.get_group_range_tree()
    (middle,) = main.children
    adding = GroupAddressAdder(
        [main], THREE, _start(254), project.create_group_address_in
    )
    added = [adding.add(middle, "") for _ in range(3)]
    assert [each.address for each in added] == [0x0AFE, 0x0AFF, 0x0A00]
    addresses = {ga.id: ga for ga in project.group_addresses}
    assert [addresses[each.id].name for each in added if each.id is not None] == [
        S.GA_DEFAULT_GROUP_ADDRESS
    ] * 3


def test_appended_addresses_go_on_from_the_lowest_past_the_end() -> None:
    main = _range(1, 2048, 4095, 2049, 4093, address="1")
    created: list[int] = []
    adding = GroupAddressAdder(
        [main],
        GroupAddressStyle.TWO_LEVEL,
        Numbering(Allocation.APPEND),
        lambda _group, address, _name: created.append(address),
    )
    for _ in range(4):
        adding.add(main, "")
    assert created == [4094, 4095, 2048, 2050]


def test_in_the_two_level_style_the_start_counts_from_the_main_group() -> None:
    two = GroupAddressStyle.TWO_LEVEL
    main = _range(1, 2048, 4095, address="1")
    assert start_range([main], two) == (0, 2047)
    adding = GroupAddressAdder([main], two, _start(300), lambda *_: 1)
    assert adding.add(main, "").address == 2348


def test_ranges_that_overlap_share_no_address() -> None:
    outer, inner = _range(1, 10, 13, 11), _range(2, 10, 12)
    outer.children.append(inner)
    created: list[tuple[int, int, str]] = []

    def create(group: int, address: int, name: str) -> None:
        if name == "refused":
            raise ValueError("not here")
        created.append((group, address, name))

    adding = GroupAddressAdder([outer], FREE, Numbering(), create)
    with pytest.raises(ValueError, match="not here"):
        adding.add(outer, "refused")
    # The address of the refused one is still free.
    adding.add(outer, "a")
    adding.add(inner, "b")
    assert created == [(1, 10, "a"), (2, 12, "b")]
    with pytest.raises(NoRoomToAdd):
        adding.add(inner, "c")
    adding.add(outer, "c")
    assert created[-1] == (1, 13, "c")


def test_group_addresses_fit_when_each_group_has_the_room() -> None:
    first, second = _range(1, 1, 99, 98), _range(2, 5000, 5099)
    tree = [first, second]

    def fit(start: int, *wanted: tuple[GroupRangeInfo, int]) -> bool:
        return group_addresses_fit(wanted, tree, FREE, _start(start))

    assert fit(97, (first, 2)) and not fit(98, (first, 2))
    assert fit(5098, (second, 1), (second, 1))
    assert not fit(5099, (second, 1), (second, 1))
    assert address_room(first) == 98


def test_the_start_is_within_the_groups_and_never_the_reserved_address() -> None:
    reserved, other = _range(1, 0, 255), _range(2, 0x900, 0x9FF)
    assert start_range([reserved], THREE) == (1, 255)
    assert start_range([other], THREE) == (0, 255)
    assert start_range([_range(1, 1, 99), _range(2, 5000, 5099)], FREE) == (1, 5099)


def test_the_step_is_named_after_what_was_added_where() -> None:
    main = _range(1, 2048, 4095, address="1")
    assert adding_target(None) == S.PANEL_GROUP_ADDRESSES
    assert adding_target(main) == "1 Range 1"
    assert adding_target(_range(3, 1, 9)) == "Range 3"
    several = GroupAdder([main], main, Numbering(), lambda *_: None).several
    assert step_label(several, 1, "1 Range 1") is None
    assert step_label(several, 2, "1 Range 1") == S.HISTORY_EV_ADDED_MIDDLE_GROUPS(
        2
    ).format(count=2, target="1 Range 1")
