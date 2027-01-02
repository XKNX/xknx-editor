"""The reserved group address 0/0/0 in Extended Copy and Paste: a new group does not get the
number 0 when that would move its group addresses by one, all other uses of group 0 stay, and
nothing is placed at 0 in an imported Free style range that starts there."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.extended_copy_support import (
    _objects,
    _plugin,
    _project,
)
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    AddressStrategy,
    ExtendedCopyOptions,
    General,
    PageOptions,
    SourceKind,
    Taken,
)
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import Allocation, PasteOptions


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield service
    service.close()


@pytest.fixture
def free(tmp_path: Path) -> Iterator[ProjectService]:
    service = _project(tmp_path, GroupAddressStyle.FREE)
    yield service
    service.close()


def _groups(proj: ProjectService, *addresses: str) -> dict[str, int]:
    """Make the group addresses, each named as its address; the ids of the groups by number
    ("1", "1/0")."""
    for address in addresses:
        assert proj.create_group_address(address, address) is not None
    ids: dict[str, int] = {}
    for main in proj.get_group_range_tree():
        ids[str(main.range_start >> 11)] = main.id
        for middle in main.children:
            number = f"{middle.range_start >> 11}/{(middle.range_start >> 8) & 7}"
            ids[number] = middle.id
    return ids


def _copied(
    proj: ProjectService,
    ids: list[int],
    source: SourceKind = SourceKind.GROUP_RANGES,
    **values: Any,
) -> dict[str, str]:
    """Extended Copy of ``ids``: the new group addresses, each with the name of its source. The
    preview lists the same."""
    options = ExtendedCopyOptions(source=source, **values)
    before = {ga.id for ga in proj.group_addresses}
    plugin = _plugin(proj)
    preview, errors = plugin.tools_extended_copy_preview(ids, options)
    assert errors == [] and preview is not None
    _count, errors = plugin.tools_extended_copy(ids, options, True)
    assert errors == []
    copies = {ga.address: ga.name for ga in proj.group_addresses if ga.id not in before}
    planned = {
        row["address"]: row["name"]
        for row in preview["group_addresses"]
        if row["created"]
    }
    assert planned == copies
    return copies


def _page(address: AddressOption, value: int = 0, *, reuse: bool = False) -> Any:
    return PageOptions(General.CREATE, address, value, reuse=reuse)


# -- main groups -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "main_groups",
    [
        _page(AddressOption.OFFSET),  # 1 is taken: the first free one
        _page(AddressOption.OFFSET, -1),
        _page(AddressOption.FILL_UP),
        _page(AddressOption.START_WITH),
        _page(AddressOption.FIXED),
        _page(AddressOption.START_WITH, reuse=True),
    ],
)
def test_a_main_group_copy_keeps_the_places_of_its_group_addresses(
    proj: ProjectService, main_groups: PageOptions
) -> None:
    ids = _groups(proj, "1/0/0", "1/0/1")

    copies = _copied(proj, [ids["1"]], main_groups=main_groups)

    if main_groups.reuse:
        # The first group from 0 on that it can have is the existing one.
        assert all(address.startswith("1/") for address in copies)
    else:
        assert copies == {"2/0/0": "1/0/0", "2/0/1": "1/0/1"}


def test_every_copy_skips_main_group_0(proj: ProjectService) -> None:
    ids = _groups(proj, "1/0/0", "1/0/1")

    copies = _copied(proj, [ids["1"]], count=2, main_groups=_page(AddressOption.OFFSET))

    assert set(copies) == {"2/0/0", "2/0/1", "3/0/0", "3/0/1"}


@pytest.mark.parametrize(
    ("addresses", "values", "expected"),
    [
        # Nothing at the first place.
        (("1/0/1",), {}, {"0/0/1"}),
        # It is not in middle group 0, so it does not become 0/0/0.
        (("1/1/0",), {}, {"0/1/0"}),
        # The middle group, or the group address, gets another number in the copy.
        (
            ("1/0/0",),
            {"middle_groups": _page(AddressOption.OFFSET, 1)},
            {"0/1/0"},
        ),
        (
            ("1/0/0", "1/0/1"),
            {"group_addresses": _page(AddressOption.OFFSET, 1)},
            {"0/0/1", "0/0/2"},
        ),
        # These give the next free address, whatever place the source has.
        (
            ("1/0/0", "1/0/1"),
            {"group_addresses": _page(AddressOption.FILL_UP)},
            {"0/0/1", "0/0/2"},
        ),
    ],
)
def test_main_group_0_is_used_where_nothing_becomes_0_0_0(
    proj: ProjectService,
    addresses: tuple[str, ...],
    values: dict[str, Any],
    expected: set[str],
) -> None:
    ids = _groups(proj, *addresses)

    assert set(_copied(proj, [ids["1"]], **values)) == expected


@pytest.mark.parametrize(
    ("addresses", "values", "expected"),
    [
        # Middle group 1 gets the number 0 in the copy, or 0/0/1 would become 0/0/0.
        (
            ("1/1/0",),
            {"middle_groups": _page(AddressOption.FILL_UP)},
            {"2/0/0"},
        ),
        (
            ("1/0/1",),
            {"group_addresses": _page(AddressOption.OFFSET, -1)},
            {"2/0/0"},
        ),
    ],
)
def test_main_group_0_is_skipped_for_what_the_pages_put_first(
    proj: ProjectService,
    addresses: tuple[str, ...],
    values: dict[str, Any],
    expected: set[str],
) -> None:
    ids = _groups(proj, *addresses)

    assert set(_copied(proj, [ids["1"]], **values)) == expected


def test_a_main_group_is_not_copied_when_only_0_is_free(proj: ProjectService) -> None:
    ids = _groups(proj, "1/0/0", *(f"{n}/0/1" for n in range(2, 32)))

    assert _copied(proj, [ids["1"]]) == {}
    assert _copied(proj, [ids["2"]]) == {"0/0/1": "2/0/1"}


def test_an_existing_group_0_is_still_taken_over(proj: ProjectService) -> None:
    """Asked for by its number: the group address falls back to a free one there."""
    ids = _groups(proj, "0/0/5", "1/0/0")
    reuse = _page(AddressOption.OFFSET, -1, reuse=True)

    copies = _copied(
        proj,
        [ids["1"]],
        main_groups=reuse,
        middle_groups=_page(AddressOption.OFFSET, reuse=True),
    )

    assert copies == {"0/0/1": "1/0/0"}


def test_two_level_main_groups_skip_0(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.TWO_LEVEL)
    try:
        ids = _groups(proj, "1/0", "1/1", "2/1")
        assert _copied(proj, [ids["1"]]) == {"3/0": "1/0", "3/1": "1/1"}
        assert _copied(proj, [ids["2"]]) == {"0/1": "2/1"}
    finally:
        proj.close()


# -- middle groups -----------------------------------------------------------------------------


def test_middle_groups_skip_0_only_in_main_group_0(proj: ProjectService) -> None:
    ids = _groups(proj, "0/2/1", "1/0/0", "1/0/1", "1/1/1", "2/3/0")

    assert _copied(proj, [ids["1/0"]], target_id=ids["0"]) == {
        "0/1/0": "1/0/0",
        "0/1/1": "1/0/1",
    }
    # Without a group address at the first place it still gets 0.
    assert set(
        _copied(
            proj,
            [ids["1/1"]],
            target_id=ids["0"],
            middle_groups=_page(AddressOption.FILL_UP),
        )
    ) == {"0/0/1"}
    # In another main group x/0/0 is a group address.
    assert set(_copied(proj, [ids["1/0"]], target_id=ids["2"])) == {"2/0/0", "2/0/1"}


def test_a_middle_group_copied_with_main_groups_skips_main_group_0(
    proj: ProjectService,
) -> None:
    ids = _groups(proj, "1/0/0", "1/1/1", "2/0/1")

    # Of main group 1 only the middle group chosen counts.
    assert set(_copied(proj, [ids["1/1"], ids["2"]])) == {"0/1/1", "3/0/1"}
    assert set(_copied(proj, [ids["1/0"], ids["2"]])) == {"4/0/0", "5/0/1"}


def test_groups_made_for_device_copies_skip_main_group_0(proj: ProjectService) -> None:
    _groups(proj, "1/0/0", "1/0/1", "2/0/1")
    device = proj.devices[0]
    first, second, *_ = _objects(device)
    by_address = {ga.address: ga.id for ga in proj.group_addresses}
    proj.link_com_object_to_ga(first.db_id, by_address["1/0/0"], is_sending=True)
    proj.link_com_object_to_ga(second.db_id, by_address["1/0/1"], is_sending=True)

    copies = _copied(
        proj,
        [device.node_id],
        SourceKind.DEVICES,
        associations=General.CREATE,
        main_groups=_page(AddressOption.OFFSET),
        middle_groups=_page(AddressOption.OFFSET),
    )

    assert copies == {"3/0/0": "1/0/0", "3/0/1": "1/0/1"}


def test_the_number_0_is_only_kept_from_the_element_that_cannot_have_it() -> None:
    strategy = AddressStrategy(AddressOption.FILL_UP, 0, 0, 2)
    assert strategy.take("a", 0, zero=False) == Taken(1)
    assert strategy.take("b", 0) == Taken(2)
    assert strategy.take("c", 0, zero=False) is None
    assert strategy.take("d", 0) == Taken(0)


# -- Free style ranges that start at 0 ---------------------------------------------------------


def _imported_parent(proj: ProjectService) -> tuple[int, int]:
    """A range from 0 on, as a project file can have it, with a range 2000 to 2099 in it that
    has the group address 2000; the ids of both."""
    parent = proj.create_free_group_range(None, "Parent", 1, 4095)
    assert parent is not None
    child = proj.create_free_group_range(parent, "Child", 2000, 2099)
    assert child is not None
    core: Any = proj._svc  # pyright: ignore[reportPrivateUsage]
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    core.create_group_address_in(pid, child, 2000, "Source")
    core.set_fields(pid, [["group_range", parent, {"range_start": 0}]])
    proj._bump()  # pyright: ignore[reportPrivateUsage]
    (top,) = proj.get_group_range_tree()
    assert (top.range_start, top.range_end) == (0, 4095)
    return parent, child


def _spans(proj: ProjectService) -> list[tuple[int, int]]:
    (top,) = proj.get_group_range_tree()
    return sorted((r.range_start, r.range_end) for r in top.children)


@pytest.mark.parametrize(
    "option", [AddressOption.OFFSET, AddressOption.FILL_UP, AddressOption.START_WITH]
)
def test_extended_copy_places_a_range_from_1_on(
    free: ProjectService, option: AddressOption
) -> None:
    parent, child = _imported_parent(free)

    copies = _copied(
        free, [child], target_id=parent, count=2, group_ranges=_page(option)
    )

    assert copies == {"1": "Source", "101": "Source"}
    assert _spans(free) == [(1, 100), (101, 200), (2000, 2099)]


@pytest.mark.parametrize(
    "options",
    [
        PasteOptions(count=2),
        PasteOptions(count=2, allocation=Allocation.START_WITH, start_with=0),
        PasteOptions(count=2, allocation=Allocation.OFFSET, offset=-2000),
    ],
)
def test_paste_places_a_range_from_1_on(
    free: ProjectService, options: PasteOptions
) -> None:
    parent, child = _imported_parent(free)

    made = free.paste(
        "group_range", [child], PasteTarget("group_range", parent), options
    )

    assert len(made) == 2
    assert _spans(free) == [(1, 100), (101, 200), (2000, 2099)]
    assert {ga.address for ga in free.group_addresses} == {"1", "101", "2000"}


def test_group_addresses_copied_into_such_a_range_start_at_1(
    free: ProjectService,
) -> None:
    parent, _child = _imported_parent(free)
    (source,) = [ga.id for ga in free.group_addresses]

    for option, address in ((AddressOption.FILL_UP, "1"), (AddressOption.OFFSET, "2")):
        assert _copied(
            free,
            [source],
            SourceKind.GROUP_ADDRESSES,
            target_id=parent,
            group_addresses=_page(option),
        ) == {address: "Source"}
