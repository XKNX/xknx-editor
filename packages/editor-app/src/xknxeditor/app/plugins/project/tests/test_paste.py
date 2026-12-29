"""Paste Special: copies of devices, building parts, trades, functions, group addresses, groups,
lines and segments, with the group address options, one undo step each."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteTarget,
    paste_error_text,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import Allocation, GroupAddressCopy, PasteOptions
from xknxeditor.proj.models import Function, Segment

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent
            / "packages"
            / "prod"
            / "tests"
            / "fixtures"
            / "gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


@pytest.fixture
def setup(tmp_path: Path) -> tuple[ProjectService, CatalogService]:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    return proj, cat


def _add(
    proj: ProjectService, cat: CatalogService, name: str, space_id: int | None = None
) -> int:
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    dev_id = proj.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        name,
        app,
        space_id=space_id,
    )
    assert dev_id is not None
    return dev_id


def _linked(proj: ProjectService, node_id: int) -> dict[str, set[int]]:
    """The group addresses each group object of the device links, by object id."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return {
        co.id: {
            link.group_address_id for link in proj.get_links_for_com_object(co.db_id)
        }
        for co in device.get_visible_com_objects()
        if co.db_id is not None
    }


def _first_object(proj: ProjectService, node_id: int) -> tuple[str, int]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    co = next(co for co in device.get_visible_com_objects() if co.db_id is not None)
    assert co.db_id is not None
    return co.id, co.db_id


def _addresses(proj: ProjectService) -> dict[str, str]:
    """Every group address as shown ("1/1/1") with its name."""
    return {ga.address: ga.name for ga in proj.group_addresses}


def _last_history(proj: ProjectService) -> str:
    return proj.history()[0].display_text


def _add_named_function_link(
    proj: ProjectService,
    function_id: int,
    ga_id: int,
    role: str,
    name: str,
    context: str,
) -> None:
    link_id = proj.add_function_group_address(function_id, ga_id, role)
    assert link_id is not None
    pid = proj._pid
    assert pid is not None
    proj._svc.set_fields(
        pid,
        [["function_group_address", link_id, {"name": name, "context": context}]],
    )


def _function_links(
    proj: ProjectService, function_id: int
) -> list[tuple[int, str, str, str]]:
    """Group address, role, name and context of each link of a function."""
    pid = proj._pid
    assert pid is not None
    function = proj._svc.row(pid, Function, function_id)
    assert function is not None
    return [
        (link.group_address_id, link.role, link.name, link.context)
        for link in sorted(function.group_addresses, key=lambda link: link.id)
    ]


def _room_with_named_function(
    proj: ProjectService,
) -> tuple[int, int, int, int, int]:
    """Building, floor and room ids, a group address id and a function in the room linking
    that address in two roles with their own names and contexts."""
    building = proj.create_space(None, "Building", "House")
    assert building is not None
    floor = proj.create_space(building, "Floor", "Ground floor")
    assert floor is not None
    room = proj.create_space(floor, "Room", "Kitchen")
    assert room is not None
    ga = proj.create_group_address_value(0x0901, "Light")
    assert ga is not None
    function = proj.create_function(room, "FT-1", "Ceiling light")
    assert function is not None
    _add_named_function_link(
        proj, function, ga, "SwitchOnOff", "Ceiling switch", "ctx-1"
    )
    _add_named_function_link(proj, function, ga, "Status", "Ceiling status", "ctx-2")
    return building, floor, room, ga, function


def test_device_copies_keep_name_comment_and_links(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, cat = setup
    source = _add(proj, cat, "Kitchen switch")
    proj.set_comment("device", source, "{\\rtf1 Behind the door}")
    co_id, co_db = _first_object(proj, source)
    ga = proj.create_group_address_value(0x0901, "Light")
    assert ga is not None
    proj.link_com_object_to_ga(co_db, ga, is_sending=True)
    segment = proj.device_segments()[source]
    before = len(proj.history())

    created = proj.paste(
        "device",
        [source],
        PasteTarget("segment", segment),
        PasteOptions(count=2, group_addresses=GroupAddressCopy.KEEP),
    )

    assert len(created) == 2
    addresses = set()
    for node_id in created:
        copy = proj.find_device_by_node_id(node_id)
        assert copy is not None
        assert copy.name == "Kitchen switch"
        assert proj.comment("device", node_id) == "{\\rtf1 Behind the door}"
        assert _linked(proj, node_id)[co_id] == {ga}
        addresses.add(copy.individual_address)
    source_device = proj.find_device_by_node_id(source)
    assert source_device is not None
    assert len(addresses | {source_device.individual_address}) == 3
    # One undo step, named after the copy.
    assert len(proj.history()) == before + 1
    assert _last_history(proj).startswith("Copied 'Kitchen switch' to ")
    proj.undo()
    assert {d.node_id for d in proj.devices} == {source}


def test_dont_copy_links_nothing(setup: tuple[ProjectService, CatalogService]) -> None:
    proj, cat = setup
    source = _add(proj, cat, "Switch")
    co_id, co_db = _first_object(proj, source)
    ga = proj.create_group_address_value(0x0901, "Light")
    assert ga is not None
    proj.link_com_object_to_ga(co_db, ga, is_sending=True)
    segment = proj.device_segments()[source]

    (copy,) = proj.paste(
        "device", [source], PasteTarget("segment", segment), PasteOptions()
    )

    assert _linked(proj, copy)[co_id] == set()


def test_create_new_gives_each_copy_its_own_group_addresses(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, cat = setup
    source = _add(proj, cat, "Switch")
    co_id, co_db = _first_object(proj, source)
    ga = proj.create_group_address_value(0x0901, "Light")  # 1/1/1
    assert ga is not None
    proj.link_com_object_to_ga(co_db, ga, is_sending=True)
    segment = proj.device_segments()[source]
    options = PasteOptions(
        count=2,
        group_addresses=GroupAddressCopy.CREATE_NEW,
        target_range="2/3",
    )

    created = proj.paste("device", [source], PasteTarget("segment", segment), options)

    # The middle group 2/3 was made first; each copy links a new "Light" there.
    assert _addresses(proj) == {"1/1/1": "Light", "2/3/0": "Light", "2/3/1": "Light"}
    new = [next(iter(_linked(proj, node_id)[co_id])) for node_id in created]
    assert len(set(new)) == 2
    assert ga not in new
    assert _linked(proj, source)[co_id] == {ga}


def test_create_new_needs_a_group(setup: tuple[ProjectService, CatalogService]) -> None:
    proj, cat = setup
    source = _add(proj, cat, "Switch")
    segment = proj.device_segments()[source]
    options = PasteOptions(group_addresses=GroupAddressCopy.CREATE_NEW, target_range="")

    with pytest.raises(PasteError) as raised:
        proj.paste("device", [source], PasteTarget("segment", segment), options)

    assert raised.value.reason == "target_range"
    assert {d.node_id for d in proj.devices} == {source}


@pytest.mark.parametrize(
    ("options", "address"),
    [
        (PasteOptions(), "1/1/0"),
        (PasteOptions(allocation=Allocation.APPEND), "1/1/6"),
        (PasteOptions(allocation=Allocation.START_WITH, start_with=10), "1/1/10"),
        (PasteOptions(allocation=Allocation.OFFSET, offset=3), "1/1/4"),
    ],
)
def test_group_address_copies_go_where_the_allocation_says(
    setup: tuple[ProjectService, CatalogService], options: PasteOptions, address: str
) -> None:
    proj, _cat = setup
    source = proj.create_group_address_value(0x0901, "Light")  # 1/1/1
    assert source is not None
    proj.create_group_address_value(0x0905, "Blind")  # 1/1/5
    proj.set_group_address_dpt(source, "DPST-1-1")
    middle = proj.get_group_address(source)
    assert middle is not None
    tree = proj.get_group_range_tree()
    group = tree[0].children[0]

    (copy,) = proj.paste(
        "group_address", [source], PasteTarget("group_range", group.id), options
    )

    info = proj.get_group_address(copy)
    assert info is not None
    assert info.address == address
    assert info.name == "Light"
    assert info.datapoint_type == "DPST-1-1"


def test_middle_and_main_group_copies(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _cat = setup
    proj.create_group_address_value(0x0901, "Light")  # 1/1/1
    proj.create_group_address_value(0x1000, "Other")  # 2/0/0
    tree = proj.get_group_range_tree()
    main_1, main_2 = tree
    middle = main_1.children[0]

    proj.paste(
        "group_range",
        [middle.id],
        PasteTarget("group_range", main_2.id),
        PasteOptions(),
    )
    assert _addresses(proj)["2/1/1"] == "Light"

    proj.paste(
        "group_range", [main_1.id], PasteTarget("group_range", None), PasteOptions()
    )
    # The lowest free main group, its middle groups and addresses at the same places.
    assert _addresses(proj)["0/1/1"] == "Light"
    assert _last_history(proj).startswith("Copied ")


def test_group_copies_refused_without_room(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _cat = setup
    proj.create_group_address_value(0x0901, "Light")
    main = proj.get_group_range_tree()[0]
    middle = main.children[0]

    with pytest.raises(PasteError) as raised:
        proj.paste(
            "group_range",
            [middle.id],
            PasteTarget("group_range", main.id),
            PasteOptions(count=8),
        )

    assert raised.value.reason == "group_ranges"


def _groups(proj: ProjectService, *addresses: int) -> dict[str, int]:
    """Make the group addresses, each named as it is shown; the ids of the main
    groups by number ("1") and of the middle groups ("1/0")."""
    for address in addresses:
        made = proj.create_group_address_value(address, "x")
        assert made is not None
        info = proj.get_group_address(made)
        assert info is not None
        proj.rename_group_address(made, info.address)
    ids: dict[str, int] = {}
    for main in proj.get_group_range_tree():
        ids[str(main.range_start >> 11)] = main.id
        for middle in main.children:
            number = f"{middle.range_start >> 11}/{(middle.range_start >> 8) & 7}"
            ids[number] = middle.id
    return ids


def _copies(proj: ProjectService, before: dict[str, str]) -> dict[str, str]:
    """The new group addresses, each with the one it is a copy of."""
    return {a: name for a, name in _addresses(proj).items() if a not in before}


def _steps(proj: ProjectService) -> int:
    """How many steps can be undone."""
    return sum(not entry.reverted for entry in proj.history())


def _paste_groups(
    proj: ProjectService,
    ids: list[int],
    target: int | None = None,
    options: PasteOptions | None = None,
) -> dict[str, str]:
    before = _addresses(proj)
    steps = _steps(proj)
    proj.paste(
        "group_range",
        ids,
        PasteTarget("group_range", target),
        options or PasteOptions(),
    )
    assert _steps(proj) == steps + 1
    return _copies(proj, before)


def test_a_main_group_copy_keeps_its_first_group_address(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    """0/0/0 is no group address, so a group with x/0/0 does not get number 0."""
    proj, _ = setup
    ids = _groups(proj, 0x0800, 0x0801, 0x0802, 0x0900, 0x0901, 0x0902)
    before, tree = _addresses(proj), proj.get_group_range_tree()

    assert _paste_groups(proj, [ids["1"]]) == {
        "2/0/0": "1/0/0",
        "2/0/1": "1/0/1",
        "2/0/2": "1/0/2",
        "2/1/0": "1/1/0",
        "2/1/1": "1/1/1",
        "2/1/2": "1/1/2",
    }

    assert proj.undo()
    assert (_addresses(proj), proj.get_group_range_tree()) == (before, tree)


def test_a_middle_group_copy_keeps_its_first_group_address_in_main_group_0(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _ = setup
    ids = _groups(proj, 0x0800, 0x0801, 0x0901, 0x0201, 0x1300)  # 0/2/1 and 2/3/0

    assert _paste_groups(proj, [ids["1/0"]], ids["0"]) == {
        "0/1/0": "1/0/0",
        "0/1/1": "1/0/1",
    }
    # Without an address at that place it still gets number 0.
    assert _paste_groups(proj, [ids["1/1"]], ids["0"]) == {"0/0/1": "1/1/1"}
    # In another main group x/0/0 is a group address.
    assert _paste_groups(proj, [ids["1/0"]], ids["2"]) == {
        "2/0/0": "1/0/0",
        "2/0/1": "1/0/1",
    }


def test_a_main_group_copy_keeps_its_first_group_address_in_two_level_style(
    setup: tuple[ProjectService, CatalogService], tmp_path: Path
) -> None:
    proj, _ = setup
    proj.new(tmp_path / "two.xknx", group_address_style=GroupAddressStyle.TWO_LEVEL)
    ids = _groups(proj, 0x0800, 0x0801, 0x1001)

    assert _paste_groups(proj, [ids["1"]]) == {"3/0": "1/0", "3/1": "1/1"}
    assert _paste_groups(proj, [ids["2"]]) == {"0/1": "2/1"}


@pytest.mark.parametrize(
    ("options", "numbers"),
    [
        # In the order pasted: 1/0/0 (not 0), 2/0/1, then both again.
        (PasteOptions(count=2), [3, 0, 4, 5]),
        (PasteOptions(count=2, allocation=Allocation.APPEND), [3, 4, 5, 6]),
        (
            PasteOptions(count=2, allocation=Allocation.START_WITH, start_with=30),
            [30, 31, 3, 0],
        ),
        (
            PasteOptions(count=2, allocation=Allocation.OFFSET, offset=9),
            [10, 11, 3, 0],
        ),
        # The place an offset asks for is taken: the lowest free one.
        (PasteOptions(count=1, allocation=Allocation.OFFSET, offset=0), [3, 0]),
    ],
)
def test_only_a_group_that_would_lose_an_address_skips_number_0(
    setup: tuple[ProjectService, CatalogService],
    options: PasteOptions,
    numbers: list[int],
) -> None:
    proj, _ = setup
    ids = _groups(proj, 0x0800, 0x1001)

    copies = _paste_groups(proj, [ids["1"], ids["2"]], options=options)

    expected = {
        f"{number}/0/{index % 2}": ("1/0/0", "2/0/1")[index % 2]
        for index, number in enumerate(numbers)
    }
    assert copies == expected


@pytest.mark.parametrize(
    "options",
    [
        PasteOptions(count=3),
        PasteOptions(count=3, allocation=Allocation.APPEND),
        PasteOptions(count=3, allocation=Allocation.START_WITH, start_with=5),
        PasteOptions(count=3, allocation=Allocation.OFFSET, offset=1),
    ],
)
def test_groups_without_that_address_get_the_numbers_as_before(
    setup: tuple[ProjectService, CatalogService], options: PasteOptions
) -> None:
    proj, _ = setup
    ids = _groups(proj, 0x0801, 0x1001)
    expected = {
        Allocation.FILL_UP: ["0/0/1", "3/0/1", "4/0/1"],
        Allocation.APPEND: ["3/0/1", "4/0/1", "5/0/1"],
        Allocation.START_WITH: ["5/0/1", "6/0/1", "7/0/1"],
        Allocation.OFFSET: ["0/0/1", "3/0/1", "4/0/1"],
    }

    copies = _paste_groups(proj, [ids["1"]], options=options)

    assert list(copies) == expected[options.allocation]


def test_a_group_leaves_the_last_other_number_to_the_one_that_cannot_have_0(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    """0/0 and 0/7 are free: the group without x/0/0 takes 0, though asked to start with 7."""
    proj, _ = setup
    ids = _groups(proj, *(n << 8 | 1 for n in range(1, 7)), 0x0800, 0x0901)

    copies = _paste_groups(
        proj,
        [ids["1/1"], ids["1/0"]],
        ids["0"],
        PasteOptions(allocation=Allocation.START_WITH, start_with=7),
    )

    assert copies == {"0/0/1": "1/1/1", "0/7/0": "1/0/0"}


def test_a_group_is_refused_when_only_number_0_is_free(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _ = setup
    ids = _groups(proj, *(n << 8 | 1 for n in range(1, 8)), 0x0800, 0x0901)
    _redo_branch(proj)
    before = _state(proj)

    for sources in ([ids["1/0"]], [ids["1/1"], ids["1/0"]]):
        with pytest.raises(PasteError) as raised:
            _paste_groups(proj, sources, ids["0"])
        assert raised.value.reason == "group_ranges"
        assert _state(proj) == before
    with pytest.raises(PasteError) as raised:
        _paste_groups(proj, [ids["1/0"]], ids["0"])
    # The reason is that address, not that every number is taken.
    assert paste_error_text(raised.value) == (
        "Group address 1/0/0 would become 0/0/0, which is not valid. "
        "Give it another number first."
    )
    assert _paste_groups(proj, [ids["1/1"]], ids["0"]) == {"0/0/1": "1/1/1"}


def test_a_group_is_refused_when_number_0_would_not_be_enough(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    """Two copies, 0 and 7 are free: the second one has no number."""
    proj, _ = setup
    ids = _groups(proj, *(n << 8 | 1 for n in range(1, 7)), 0x0800)
    before = _state(proj)

    with pytest.raises(PasteError):
        _paste_groups(proj, [ids["1/0"]], ids["0"], PasteOptions(count=2))
    assert _state(proj) == before

    assert _paste_groups(proj, [ids["1/0"]], ids["0"]) == {"0/7/0": "1/0/0"}


def test_building_part_copies_with_functions_and_devices(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, cat = setup
    building = proj.create_space(None, "Building", "House")
    assert building is not None
    floor = proj.create_space(building, "Floor", "Ground floor")
    assert floor is not None
    room = proj.create_space(floor, "Room", "Kitchen")
    assert room is not None
    device = _add(proj, cat, "Switch", space_id=room)
    ga = proj.create_group_address_value(0x0901, "Light")
    assert ga is not None
    function = proj.create_function(room, "FT-1", "Ceiling light")
    assert function is not None
    proj.add_function_group_address(function, ga, "SwitchOnOff")

    (copy,) = proj.paste(
        "space",
        [room],
        PasteTarget("space", floor),
        PasteOptions(group_addresses=GroupAddressCopy.KEEP),
    )

    house = next(s for s in proj.get_space_tree() if s.id == building)
    new = next(r for r in house.children[0].children if r.id == copy)
    assert new.name == "Kitchen"
    assert [d.name for d in new.devices] == ["Switch"]
    assert new.devices[0].id != device
    (fn,) = new.functions
    assert fn.name == "Ceiling light"
    assert [(r.group_address_id, r.role) for r in fn.group_addresses] == [
        (ga, "SwitchOnOff")
    ]
    assert _last_history(proj) == "Copied 'Kitchen' to 'Ground floor'."


@pytest.mark.parametrize("kind", ["function", "room"])
@pytest.mark.parametrize(
    "group_addresses",
    [GroupAddressCopy.KEEP, GroupAddressCopy.CREATE_NEW],
)
def test_pasted_functions_keep_link_names_and_context(
    setup: tuple[ProjectService, CatalogService],
    kind: Literal["function", "room"],
    group_addresses: GroupAddressCopy,
) -> None:
    proj, _cat = setup
    building, floor, room, ga, function = _room_with_named_function(proj)
    options = PasteOptions(group_addresses=group_addresses, target_range="2/3")

    if kind == "function":
        (copied_function,) = proj.paste(
            "function", [function], PasteTarget("space", room), options
        )
    else:
        (room_copy,) = proj.paste("space", [room], PasteTarget("space", floor), options)
        house = next(space for space in proj.get_space_tree() if space.id == building)
        floor_info = next(space for space in house.children if space.id == floor)
        copied_room = next(
            space for space in floor_info.children if space.id == room_copy
        )
        (copied_info,) = copied_room.functions
        copied_function = copied_info.id

    links = _function_links(proj, copied_function)
    assert len(links) == 2
    assert {(role, name, context) for _, role, name, context in links} == {
        ("SwitchOnOff", "Ceiling switch", "ctx-1"),
        ("Status", "Ceiling status", "ctx-2"),
    }
    addresses = {group_address_id for group_address_id, *_ in links}
    if group_addresses is GroupAddressCopy.KEEP:
        assert addresses == {ga}
    else:
        assert len(addresses) == 1 and ga not in addresses


def test_a_pasted_function_leaves_out_links_without_group_addresses(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _cat = setup
    _building, _floor, room, _ga, function = _room_with_named_function(proj)

    (copied,) = proj.paste(
        "function",
        [function],
        PasteTarget("space", room),
        PasteOptions(group_addresses=GroupAddressCopy.DONT_COPY),
    )

    assert _function_links(proj, copied) == []


def test_pasted_function_link_names_take_one_undo_step(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _cat = setup
    _building, _floor, room, ga, function = _room_with_named_function(proj)
    before = len(proj.history())
    expected = sorted(
        [
            (ga, "SwitchOnOff", "Ceiling switch", "ctx-1"),
            (ga, "Status", "Ceiling status", "ctx-2"),
        ]
    )

    (copied,) = proj.paste(
        "function",
        [function],
        PasteTarget("space", room),
        PasteOptions(group_addresses=GroupAddressCopy.KEEP),
    )

    assert len(proj.history()) == before + 1
    assert sorted(_function_links(proj, copied)) == expected
    assert proj.undo()
    pid = proj._pid
    assert pid is not None
    assert proj._svc.row(pid, Function, copied) is None
    assert proj.redo()
    assert sorted(_function_links(proj, copied)) == expected


def test_trade_copies_hold_device_copies_without_address(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, cat = setup
    trade = proj.create_trade(None, "Lighting")
    assert trade is not None
    device = _add(proj, cat, "Switch")
    proj.add_trade_device(trade, device)

    (copy,) = proj.paste("trade", [trade], PasteTarget("trade", None), PasteOptions())

    new = next(t for t in proj.get_trade_tree() if t.id == copy)
    assert new.name == "Lighting"
    (link,) = new.devices
    assert link.device.id != device
    assert link.device.individual_address is None


def test_segment_and_line_copies(setup: tuple[ProjectService, CatalogService]) -> None:
    proj, cat = setup
    device = _add(proj, cat, "Switch")
    segment = proj.device_segments()[device]
    line = next(
        line
        for area in proj.get_areas()
        for line in proj.get_lines(area.id)
        if line.main_segment_id == segment
    )
    area = next(a for a in proj.get_areas() if a.id == line.area_id)
    before = {d.node_id for d in proj.devices}

    (line_copy,) = proj.paste(
        "line", [line.id], PasteTarget("area", area.id), PasteOptions()
    )

    copied = {d.node_id for d in proj.devices} - before
    assert len(copied) == 1
    copy = proj.find_device_by_node_id(next(iter(copied)))
    assert copy is not None
    assert copy.name == "Switch"
    new_line = next(ln for ln in proj.get_lines(area.id) if ln.id == line_copy)
    assert copy.individual_address == (f"{area.area_number}.{new_line.line_number}.1")

    (segment_copy,) = proj.paste(
        "segment", [segment], PasteTarget("line", line_copy), PasteOptions()
    )
    (sub,) = next(ln for ln in proj.get_lines(area.id) if ln.id == line_copy).segments
    assert sub.id == segment_copy
    # The device copy keeps no number taken in the line: the next free one.
    numbers = {
        d.individual_address
        for d in proj.devices
        if proj.device_segments()[d.node_id] == segment_copy
    }
    assert numbers == {f"{area.area_number}.{new_line.line_number}.2"}


def test_a_pasted_line_keeps_its_main_segment_texts(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, cat = setup
    device = _add(proj, cat, "Switch")
    segment = proj.device_segments()[device]
    line = next(
        line
        for area in proj.get_areas()
        for line in proj.get_lines(area.id)
        if line.main_segment_id == segment
    )
    area = next(a for a in proj.get_areas() if a.id == line.area_id)
    pid = proj._pid
    assert pid is not None
    fields = {
        "name": "Main segment",
        "description": "Main description",
        "comment": "{\\rtf1 Main comment}",
        "completion_status": "FinishedDesign",
    }
    proj._svc.set_fields(pid, [["segment", segment, fields]])

    (line_copy,) = proj.paste(
        "line", [line.id], PasteTarget("area", area.id), PasteOptions()
    )

    new_line = next(ln for ln in proj.get_lines(area.id) if ln.id == line_copy)
    main_segment_id = new_line.main_segment_id
    assert main_segment_id is not None
    copied = proj._svc.row(pid, Segment, main_segment_id)
    assert copied is not None
    assert copied.name == "Main segment"
    assert copied.description == "Main description"
    assert copied.comment == "{\\rtf1 Main comment}"
    assert copied.completion_status == "FinishedDesign"


def _state(proj: ProjectService) -> tuple[object, ...]:
    return (
        proj.get_trade_tree(),
        proj.get_space_tree(),
        proj.get_group_range_tree(),
        _addresses(proj),
        [entry.id for entry in proj.history()],
        proj.can_redo(),
    )


def _redo_branch(proj: ProjectService) -> None:
    """Leave an undone step, which a refused paste has to keep."""
    proj.set_project_name("undone")
    assert proj.undo()


@pytest.mark.parametrize("below", [False, True])
def test_a_trade_is_not_pasted_into_itself(
    setup: tuple[ProjectService, CatalogService], below: bool
) -> None:
    """Its copy would be copied again without end."""
    proj, _ = setup
    trade = proj.create_trade(None, "Light")
    assert trade is not None
    child = proj.create_trade(trade, "Dimmers")
    _redo_branch(proj)
    before = _state(proj)
    target = PasteTarget("trade", child if below else trade)
    with pytest.raises(PasteError, match="into itself"):
        proj.paste("trade", [trade], target, PasteOptions())
    assert _state(proj) == before
    # Beside itself it goes.
    assert len(proj.paste("trade", [trade], PasteTarget("trade", None), PasteOptions()))


def test_a_building_part_is_not_pasted_into_itself(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _ = setup
    building = proj.get_space_tree()[0].id
    part = proj.create_space(building, "BuildingPart", "Wing")
    assert part is not None
    before = _state(proj)
    with pytest.raises(PasteError, match="child building part"):
        proj.paste("space", [part], PasteTarget("space", part), PasteOptions())
    assert _state(proj) == before


def test_a_building_part_that_may_not_go_there_changes_nothing(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    """Also not the copies made before it, and no group for new group addresses."""
    proj, _ = setup
    building = proj.get_space_tree()[0].id
    room = proj.create_space(building, "Room", "Kitchen")
    floor = proj.create_space(building, "Floor", "Upstairs")
    cabinet = proj.create_space(room, "DistributionBoard", "Cabinet")
    assert room is not None and floor is not None and cabinet is not None
    _redo_branch(proj)
    before = _state(proj)
    options = PasteOptions(
        group_addresses=GroupAddressCopy.CREATE_NEW, target_range="9/1"
    )
    with pytest.raises(PasteError, match="cannot be added here"):
        proj.paste("space", [cabinet, floor], PasteTarget("space", room), options)
    assert _state(proj) == before


@pytest.mark.parametrize("target_range", ["1/1", "9/1"])
def test_a_paste_without_any_copy_leaves_nothing(
    setup: tuple[ProjectService, CatalogService], target_range: str
) -> None:
    """No new group addresses, no group for them, no history entry."""
    proj, cat = setup
    source = _add(proj, cat, "Switch")
    _co_id, co_db = _first_object(proj, source)
    ga = proj.create_group_address_value(0x0901, "Light")  # 1/1/1
    assert ga is not None
    proj.link_com_object_to_ga(co_db, ga, is_sending=True)
    segment = proj.device_segments()[source]
    # Without its product data the device cannot be copied.
    pid = proj._pid
    assert pid is not None
    fields = {
        "hardware2program_ref_id": "M-0001_H-1_HP-1",
        "application_program_ref_id": None,
    }
    proj._svc.set_fields(pid, [["device", source, fields]])
    proj.refresh_catalog_resolution(rebuild=True)
    _redo_branch(proj)
    before = _state(proj)
    options = PasteOptions(
        count=2, group_addresses=GroupAddressCopy.CREATE_NEW, target_range=target_range
    )
    lost: list[tuple[str, str]] = []

    created = proj.paste(
        "device",
        [source],
        PasteTarget("segment", segment),
        options,
        on_lost=lambda device, what: lost.append((device, what)),
    )

    assert created == []
    assert len(lost) == 2
    assert _state(proj) == before


def test_a_group_is_only_pasted_on_its_own_level(
    setup: tuple[ProjectService, CatalogService],
) -> None:
    proj, _ = setup
    main = proj.create_group_range(None, "Main")
    other = proj.create_group_range(None, "Other")
    assert main is not None and other is not None
    middle = proj.create_group_range(main, "Middle")
    assert middle is not None
    before = _state(proj)
    for source, target, reason in (
        (main, main, "into itself"),
        (main, middle, "into itself"),
        (main, other, "only a middle group"),
        (middle, None, "only a middle group"),
    ):
        with pytest.raises(PasteError, match=reason):
            proj.paste(
                "group_range",
                [source],
                PasteTarget("group_range", target),
                PasteOptions(),
            )
        assert _state(proj) == before
    assert proj.paste(
        "group_range", [middle], PasteTarget("group_range", other), PasteOptions()
    )


def test_a_paste_that_fails_halfway_changes_nothing(
    setup: tuple[ProjectService, CatalogService], monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.paste import Paster

    proj, cat = setup
    node = _add(proj, cat, "Button")
    trade = proj.create_trade(None, "Lighting")
    _redo_branch(proj)
    before, devices = _state(proj), [d.node_id for d in proj.devices]
    copy, made = Paster._device_copy, 0  # pyright: ignore[reportPrivateUsage]

    def second_fails(self: Paster, *args: Any) -> int | None:
        nonlocal made
        made += 1
        if made == 2:
            raise OSError("disk full")
        return copy(self, *args)

    monkeypatch.setattr(Paster, "_device_copy", second_fails)
    options = PasteOptions(
        count=2, group_addresses=GroupAddressCopy.CREATE_NEW, target_range="9/1"
    )
    with pytest.raises(OSError, match="disk full"):
        proj.paste("device", [node], PasteTarget("trade", trade), options)
    assert made == 2
    assert _state(proj) == before
    assert [d.node_id for d in proj.devices] == devices
