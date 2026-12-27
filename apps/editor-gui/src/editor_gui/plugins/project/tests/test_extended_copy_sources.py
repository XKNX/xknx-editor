"""Extended Copy (Tools, #447) of what is not a device: building parts with their building parts,
functions and devices, trades with their devices, areas, lines and segments with what is in
them, main and middle groups and free-style ranges with their group addresses, and group
addresses; where the copies go, how they are numbered and named, what the devices and functions
in them link, the pages of device copies that place them (areas, lines, segments, building
parts, trades), the preview, losses and undo."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.extended_copy_support import (
    _ga,
    _objects,
    _plugin,
    _project,
    _row,
    _set,
    _source,
)
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    CopyOptionsError,
    ExtendedCopyOptions,
    Extension,
    General,
    PageOptions,
    RenameOptions,
    SourceKind,
    copy_sources,
    copy_targets,
    offered,
    pages,
    plan_extended_copy,
    plan_summary,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MEDIUM_PL
from xknxeditor.proj.models import Area, Device, Installation, Line, Space

_SUFFIX = RenameOptions(extension=Extension.SUFFIX, automatic=True, start_value="1")


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield service
    service.close()


def _inst(proj: ProjectService) -> Installation:
    return proj._installation()  # pyright: ignore[reportPrivateUsage]


def _copy(
    proj: ProjectService,
    kind: SourceKind,
    ids: list[int],
    options: ExtendedCopyOptions | None = None,
    *,
    accept_losses: bool = False,
) -> tuple[int, list[str]]:
    chosen = replace(options or ExtendedCopyOptions(), source=kind)
    return _plugin(proj).tools_extended_copy(ids, chosen, accept_losses)


def _preview(
    proj: ProjectService, kind: SourceKind, ids: list[int], **values: Any
) -> dict[str, Any]:
    preview, errors = _plugin(proj).tools_extended_copy_preview(
        ids, ExtendedCopyOptions(source=kind, **values)
    )
    assert errors == [] and preview is not None
    return preview


def _house(proj: ProjectService, device: Any) -> tuple[int, int, int]:
    """A building with a floor and a room holding ``device``, and a function in the room
    linking the device's group address 1/1/10 (returned: building, room, function)."""
    building = proj.create_space(None, "Building", "House")
    assert building is not None
    floor = proj.create_space(building, "Floor", "Ground Floor")
    assert floor is not None
    room = proj.create_space(floor, "Room", "Kitchen")
    assert room is not None
    assert proj.set_device_space(device.node_id, room) is None
    ga = _ga(proj, "1/1/10", "Light")
    proj.link_com_object_to_ga(_objects(device)[0].db_id, ga, is_sending=True)
    function = proj.create_function(room, "SwitchableLight", "Ceiling")
    assert function is not None
    proj.add_function_group_address(function, ga, "SwitchOnOff")
    return building, room, function


def _spaces(proj: ProjectService, name: str) -> list[Space]:
    return sorted((s for s in _inst(proj).spaces if s.name == name), key=lambda s: s.id)


def _ga_text(proj: ProjectService, ident: int) -> str:
    return next(g.address for g in proj.group_addresses if g.id == ident)


# -- pages -----------------------------------------------------------------------------------


def test_each_kind_of_source_gets_its_pages() -> None:
    three = GroupAddressStyle.THREE_LEVEL
    assert pages(SourceKind.BUILDING_PARTS, three) == [
        "areas",
        "lines",
        "segments",
        "devices",
        "associations",
        "building_parts",
        "functions",
        "function_group_addresses",
        "trades",
    ]
    assert pages(SourceKind.TRADES, three, associations=General.CREATE) == [
        "areas",
        "lines",
        "segments",
        "devices",
        "associations",
        "main_groups",
        "middle_groups",
        "group_addresses",
        "building_parts",
    ]
    assert pages(SourceKind.AREAS, GroupAddressStyle.FREE)[:4] == [
        "areas",
        "lines",
        "segments",
        "devices",
    ]
    assert pages(SourceKind.SEGMENTS, three)[0] == "segments"
    assert pages(SourceKind.GROUP_RANGES, three, level="main") == [
        "main_groups",
        "middle_groups",
        "group_addresses",
    ]
    assert pages(SourceKind.GROUP_RANGES, three, level="middle") == [
        "middle_groups",
        "group_addresses",
    ]
    assert pages(
        SourceKind.GROUP_RANGES, GroupAddressStyle.TWO_LEVEL, level="main"
    ) == [
        "main_groups",
        "group_addresses",
    ]
    assert pages(SourceKind.GROUP_RANGES, GroupAddressStyle.FREE, level="free") == [
        "group_ranges"
    ]
    assert pages(SourceKind.GROUP_ADDRESSES, three) == ["group_addresses"]
    # A device copy to a chosen line has no pages that place it.
    assert pages(SourceKind.DEVICES, three, has_target=True)[0] == "devices"
    assert pages(SourceKind.BUILDING_PARTS, three, functions=General.LOSE).count(
        "function_group_addresses"
    ) == (0)
    assert offered(SourceKind.BUILDING_PARTS, "building_parts") == (General.CREATE,)
    assert offered(SourceKind.DEVICES, "trades") == (General.KEEP, General.LOSE)


def test_a_page_set_to_what_it_does_not_offer_takes_its_first() -> None:
    options = ExtendedCopyOptions(
        source=SourceKind.AREAS, building_parts=PageOptions(General.LOSE)
    ).effective()
    assert options.areas.general is General.CREATE
    assert options.lines.general is General.CREATE
    assert options.segments.general is General.CREATE
    assert options.building_parts.general is General.LOSE
    # A new area makes new lines and segments.
    made = ExtendedCopyOptions(areas=PageOptions(General.CREATE)).effective()
    assert made.lines.general is made.segments.general is General.CREATE
    with pytest.raises(CopyOptionsError):
        ExtendedCopyOptions(trades=General.CREATE).validated()
    with pytest.raises(CopyOptionsError):
        ExtendedCopyOptions(functions=PageOptions(General.KEEP)).validated()
    with pytest.raises(CopyOptionsError):
        ExtendedCopyOptions(
            segments=PageOptions(General.CREATE, AddressOption.FIXED)
        ).validated()
    ExtendedCopyOptions(
        lines=PageOptions(General.CREATE, AddressOption.FIXED)
    ).validated()


# -- building parts ---------------------------------------------------------------------------


def test_building_parts_are_copied_with_their_devices_and_functions(
    proj: ProjectService,
) -> None:
    device = _source(proj, "Dimmer")
    building, _room, _function = _house(proj, device)
    target = proj.create_space(None, "Building", "Estate")
    assert target is not None
    floor = next(s for s in _inst(proj).spaces if s.name == "Ground Floor")
    options = ExtendedCopyOptions(
        count=2,
        target_id=building,
        building_parts=PageOptions(General.CREATE, rename=_SUFFIX),
    )
    devices_before = {d.node_id for d in proj.devices}

    assert _copy(proj, SourceKind.BUILDING_PARTS, [floor.id], options) == (2, [])

    floors = _spaces(proj, "Ground Floor1") + _spaces(proj, "Ground Floor2")
    assert [f.parent_id for f in floors] == [building, building]
    # Every building part is renamed, the counter starting over per building part.
    assert [[c.name for c in f.children] for f in floors] == [
        ["Kitchen1"],
        ["Kitchen1"],
    ]
    copies = [d for d in proj.devices if d.node_id not in devices_before]
    assert len(copies) == 2
    rooms = [f.children[0].id for f in floors]
    assert sorted(_row(proj, Device, d.node_id).space_id for d in copies) == rooms
    functions = [fn for room in rooms for fn in _row(proj, Space, room).functions]
    assert [fn.name for fn in functions] == ["Ceiling", "Ceiling"]
    # Associations Keep with devices copied: the functions link the source's group address.
    assert {
        _ga_text(proj, r.group_address_id)
        for fn in functions
        for r in fn.group_addresses
    } == {"1/1/10"}
    assert [r.role for fn in functions for r in fn.group_addresses] == [
        "SwitchOnOff",
        "SwitchOnOff",
    ]


def test_functions_link_the_new_group_addresses_of_their_copy(
    proj: ProjectService,
) -> None:
    device = _source(proj)
    building, _room, _function = _house(proj, device)
    options = ExtendedCopyOptions(count=2, associations=General.CREATE)

    assert _copy(proj, SourceKind.BUILDING_PARTS, [building], options) == (2, [])

    houses = [s for s in _spaces(proj, "House") if s.id != building]
    linked: list[str] = []
    for house in houses:
        room = house.children[0].children[0]
        (function,) = room.functions
        (device_copy,) = room.devices
        links = {
            link.group_address_id for co in device_copy.com_objects for link in co.links
        }
        (reference,) = function.group_addresses
        # Each copy's function links the group address its devices link.
        assert links == {reference.group_address_id}
        linked.append(_ga_text(proj, reference.group_address_id))
    assert sorted(linked) == ["1/1/0", "1/1/1"]


def test_functions_without_devices_get_group_addresses_of_their_own(
    proj: ProjectService,
) -> None:
    building = proj.create_space(None, "Building", "Office")
    assert building is not None
    room = proj.create_space(building, "Room", "Meeting")
    assert room is not None
    light = _ga(proj, "2/0/5", "Light")
    central = _ga(proj, "2/0/6", "Central")
    proj._svc.set_fields(proj._pid, [["group_address", central, {"central": True}]])  # pyright: ignore[reportPrivateUsage]
    function = proj.create_function(room, "SwitchableLight", "Light")
    assert function is not None
    proj.add_function_group_address(function, light, "SwitchOnOff")
    proj.add_function_group_address(function, central, "SwitchOnOff")
    options = ExtendedCopyOptions(
        count=2,
        function_group_addresses=PageOptions(
            General.CREATE,
            AddressOption.START_WITH,
            20,
            rename=RenameOptions(extension=Extension.PREFIX, text="New "),
        ),
    )

    assert _copy(proj, SourceKind.BUILDING_PARTS, [building], options) == (2, [])

    copies = [
        fn
        for space in _inst(proj).spaces
        for fn in space.functions
        if fn.id != function
    ]
    addresses = sorted(
        (_ga_text(proj, r.group_address_id), r.name)
        for fn in copies
        for r in fn.group_addresses
    )
    # One new group address per copy (from 20 on), the central one shared; the references
    # renamed, the group addresses keep their names.
    assert [a for a, _name in addresses] == ["2/0/20", "2/0/21", "2/0/6", "2/0/6"]
    assert {name for _a, name in addresses} == {"New "}
    assert {
        g.name for g in proj.group_addresses if g.address in ("2/0/20", "2/0/21")
    } == {"Light"}


def test_a_building_part_cannot_go_below_itself(proj: ProjectService) -> None:
    building = proj.create_space(None, "Building", "House")
    assert building is not None
    room = proj.create_space(building, "Room", "Hall")
    assert room is not None
    count, errors = _copy(
        proj, SourceKind.BUILDING_PARTS, [building], ExtendedCopyOptions(target_id=room)
    )
    assert count == 0 and errors == ["The copies cannot go to the chosen target."]
    # A room does not go to the top.
    count, errors = _copy(proj, SourceKind.BUILDING_PARTS, [room])
    assert count == 0 and errors


def test_a_building_part_copy_is_undone_in_one_step(proj: ProjectService) -> None:
    device = _source(proj)
    building, _room, _function = _house(proj, device)
    spaces = len(_inst(proj).spaces)
    devices = len(proj.devices)

    assert (
        _copy(
            proj, SourceKind.BUILDING_PARTS, [building], ExtendedCopyOptions(count=3)
        )[0]
        == 3
    )
    # The building with its floor and room, three times.
    assert len(_inst(proj).spaces) == spaces + 9
    assert proj.undo()
    assert len(_inst(proj).spaces) == spaces
    assert len(proj.devices) == devices


# -- trades -----------------------------------------------------------------------------------


def test_trades_are_copied_with_their_trades_and_devices(proj: ProjectService) -> None:
    device = _source(proj)
    trade = proj.create_trade(None, "Lighting")
    assert trade is not None
    child = proj.create_trade(trade, "Outdoor")
    assert child is not None
    proj.add_trade_device(child, device.node_id)
    before = {d.node_id for d in proj.devices}
    options = ExtendedCopyOptions(count=2, target_id=trade)

    assert _copy(proj, SourceKind.TRADES, [child], options) == (2, [])

    copies = [t for t in _inst(proj).trades if t.name == "Outdoor" and t.id != child]
    assert [t.parent_id for t in copies] == [trade, trade]
    devices = [d for d in proj.devices if d.node_id not in before]
    assert sorted(
        link.trade_id
        for d in devices
        for link in _row(proj, Device, d.node_id).trade_links
    ) == sorted(t.id for t in copies)


# -- areas, lines and segments ------------------------------------------------------------------


def test_lines_are_copied_with_their_segments_and_device_numbers(
    proj: ProjectService,
) -> None:
    device = _source(proj)
    source_line = _row(proj, Device, device.node_id).segment.line
    area = source_line.area
    before = {d.node_id for d in proj.devices}
    options = ExtendedCopyOptions(
        count=2, lines=PageOptions(General.CREATE, AddressOption.START_WITH, 5)
    )

    assert _copy(proj, SourceKind.LINES, [source_line.id], options) == (2, [])

    copies = sorted(
        (ln for ln in _row(proj, Area, area.id).lines if ln.address in (5, 6)),
        key=lambda ln: ln.address,
    )
    assert [ln.name for ln in copies] == [source_line.name] * 2
    number = _row(proj, Device, device.node_id).address
    # A new line starts empty: the devices keep their numbers.
    assert sorted(
        proj.find_device_by_node_id(n).individual_address  # type: ignore[union-attr]
        for n in {d.node_id for d in proj.devices} - before
    ) == [f"{area.address}.5.{number}", f"{area.address}.6.{number}"]


def test_line_addresses_run_out(proj: ProjectService) -> None:
    device = _source(proj)
    line = _row(proj, Device, device.node_id).segment.line
    free = 16 - len(line.area.lines)
    options = ExtendedCopyOptions(count=free + 1)
    preview = _preview(proj, SourceKind.LINES, [line.id], count=free + 1)
    assert [r["created"] for r in preview["lines"]].count(False) == 1

    count, errors = _copy(proj, SourceKind.LINES, [line.id], options)
    assert count == 0 and errors == [
        "Some lines get lost, because not all new lines could be created."
    ]
    assert (
        _copy(proj, SourceKind.LINES, [line.id], options, accept_losses=True)[0] == free
    )


def test_areas_are_copied_with_their_lines_and_devices(proj: ProjectService) -> None:
    device = _source(proj)
    area = _row(proj, Device, device.node_id).segment.line.area
    lines = sorted(ln.address for ln in area.lines)
    used = {a.address for a in _inst(proj).areas}
    options = ExtendedCopyOptions(
        areas=PageOptions(
            General.CREATE,
            rename=RenameOptions(extension=Extension.SUFFIX, text=" copy"),
        )
    )

    assert _copy(proj, SourceKind.AREAS, [area.id], options) == (1, [])

    (copy,) = [a for a in _inst(proj).areas if a.address not in used]
    assert copy.address == min(set(range(16)) - used)
    assert copy.name == f"{area.name} copy"
    assert sorted(ln.address for ln in copy.lines) == lines
    assert sum(len(s.devices) for ln in copy.lines for s in ln.segments) == 1


def test_segments_are_copied_into_their_line(proj: ProjectService) -> None:
    device = _source(proj)
    segment = _row(proj, Device, device.node_id).segment
    line_id = segment.line_id
    before = {d.node_id for d in proj.devices}

    assert _copy(proj, SourceKind.SEGMENTS, [segment.id]) == (1, [])

    line = _row(proj, Line, line_id)
    assert len(line.segments) == 2
    new_segment = max(line.segments, key=lambda s: s.number)
    (copy,) = new_segment.devices
    assert copy.id not in before
    # The device number is taken in the line: the first free one.
    assert copy.address != segment.devices[0].address


def test_device_copies_go_to_new_lines_building_parts_and_trades(
    proj: ProjectService,
) -> None:
    device = _source(proj)
    _building, room, _function = _house(proj, device)
    trade = proj.create_trade(None, "Lighting")
    assert trade is not None
    proj.add_trade_device(trade, device.node_id)
    line = _row(proj, Device, device.node_id).segment.line
    lines_before = {ln.id for ln in line.area.lines}
    before = {d.node_id for d in proj.devices}
    options = ExtendedCopyOptions(
        count=2,
        lines=PageOptions(General.CREATE),
        building_parts=PageOptions(General.CREATE),
        trades=General.LOSE,
    )

    assert _copy(proj, SourceKind.DEVICES, [device.node_id], options) == (2, [])

    copies = [_row(proj, Device, n) for n in {d.node_id for d in proj.devices} - before]
    new_lines = {c.segment.line_id for c in copies}
    assert len(new_lines) == 2 and not new_lines & lines_before
    # Each copy in a new copy of the room (with its floor and building) at the top.
    rooms = {c.space_id for c in copies}
    assert len(rooms) == 2 and room not in rooms
    assert all(_row(proj, Space, r).parent.parent.parent_id is None for r in rooms if r)  # type: ignore[union-attr]
    assert all(not c.trade_links for c in copies)
    # Kept: the copy goes into the source's building part and trade.
    before = {d.node_id for d in proj.devices}
    assert _copy(proj, SourceKind.DEVICES, [device.node_id]) == (1, [])
    (kept,) = [
        _row(proj, Device, n) for n in {d.node_id for d in proj.devices} - before
    ]
    assert kept.space_id == room
    assert [link.trade_id for link in kept.trade_links] == [trade]


# -- group ranges and group addresses --------------------------------------------------------------


def test_main_groups_are_copied_with_their_middle_groups_and_addresses(
    proj: ProjectService,
) -> None:
    _ga(proj, "3/2/7", "Blind")
    main = next(
        r
        for r in _inst(proj).group_ranges
        if r.parent_id is None and r.range_start >> 11 == 3
    )
    options = ExtendedCopyOptions(
        count=2,
        main_groups=PageOptions(
            General.CREATE, AddressOption.START_WITH, 10, rename=_SUFFIX
        ),
    )

    preview = _preview(
        proj,
        SourceKind.GROUP_RANGES,
        [main.id],
        **{
            "count": 2,
            "main_groups": options.main_groups,
        },
    )
    assert [r["address"] for r in preview["group_ranges"]] == [
        "10",
        "10/2",
        "11",
        "11/2",
    ]
    assert _copy(proj, SourceKind.GROUP_RANGES, [main.id], options) == (2, [])

    addresses = {g.address: g.name for g in proj.group_addresses}
    assert addresses["10/2/7"] == addresses["11/2/7"] == "Blind"
    names = {
        r.range_start >> 11: r.name
        for r in _inst(proj).group_ranges
        if r.parent_id is None
    }
    assert names[10] == f"{main.name}1" and names[11] == f"{main.name}2"


def test_middle_groups_go_into_the_target_main_group(proj: ProjectService) -> None:
    _ga(proj, "3/2/7", "Blind")
    _ga(proj, "4/0/1", "Other")
    middle = next(
        r
        for r in _inst(proj).group_ranges
        if r.parent_id is not None and (r.range_start >> 11) == 3
    )
    target = next(
        r
        for r in _inst(proj).group_ranges
        if r.parent_id is None and r.range_start >> 11 == 4
    )

    assert _copy(
        proj,
        SourceKind.GROUP_RANGES,
        [middle.id],
        ExtendedCopyOptions(target_id=target.id),
    ) == (1, [])
    # Offset 0: the middle group's own number when it is free there.
    assert "4/2/7" in {g.address for g in proj.group_addresses}
    count, errors = _copy(
        proj,
        SourceKind.GROUP_RANGES,
        [middle.id],
        ExtendedCopyOptions(target_id=middle.id),
    )
    assert count == 0 and errors == ["The copies cannot go to the chosen target."]


def test_middle_groups_copied_with_main_groups_go_into_copies_of_their_main_group(
    proj: ProjectService,
) -> None:
    _ga(proj, "3/2/7", "Blind")
    _ga(proj, "3/4/1", "Not copied")
    _ga(proj, "4/0/1", "Other")
    groups = _inst(proj).group_ranges
    main = next(r for r in groups if r.parent_id is None and r.range_start >> 11 == 4)
    middle = next(
        r
        for r in groups
        if r.parent_id is not None and r.range_start == (3 << 11) + (2 << 8)
    )
    assert proj.extended_copy_level(SourceKind.GROUP_RANGES, [middle.id, main.id]) == (
        "main"
    )

    before = {r.range_start >> 11 for r in groups if r.parent_id is None}

    assert _copy(proj, SourceKind.GROUP_RANGES, [middle.id, main.id]) == (2, [])

    after = {
        r.range_start >> 11 for r in _inst(proj).group_ranges if r.parent_id is None
    }
    contents = sorted(
        tuple(
            sorted(
                g.address.split("/", 1)[1]
                for g in proj.group_addresses
                if g.address.startswith(f"{number}/")
            )
        )
        for number in after - before
    )
    # A new main group for main group 4 (with all of it), one for main group 3 holding only
    # the middle group copied.
    assert contents == [("0/1",), ("2/7",)]


def test_free_style_ranges_are_copied_with_what_is_in_them(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.FREE)
    try:
        source = proj.create_free_group_range(None, "Lights", 100, 109)
        assert source is not None
        proj._svc.create_group_address_in(proj._pid, source, 105, "Hall")  # pyright: ignore[reportPrivateUsage]
        doors = proj.create_free_group_range(source, "Doors", 106, 108)
        assert doors is not None
        proj._svc.create_group_address_in(proj._pid, doors, 107, "Inner")  # pyright: ignore[reportPrivateUsage]
        options = ExtendedCopyOptions(
            count=2,
            group_ranges=PageOptions(
                General.CREATE, AddressOption.OFFSET, 20, rename=_SUFFIX
            ),
        )
        # The preview lists what is in the copies, with their new places.
        preview = _preview(
            proj,
            SourceKind.GROUP_RANGES,
            [source],
            count=2,
            group_ranges=options.group_ranges,
        )
        assert [(r["address"], r["name"]) for r in preview["group_ranges"]] == [
            ("120-129", "Lights1"),
            ("126-128", "Doors"),
            ("140-149", "Lights2"),
            ("146-148", "Doors"),
        ]
        assert [(g["address"], g["name"]) for g in preview["group_addresses"]] == [
            ("127", "Inner"),
            ("125", "Hall"),
            ("147", "Inner"),
            ("145", "Hall"),
        ]
        options = replace(
            options, group_ranges=replace(options.group_ranges, rename=RenameOptions())
        )
        assert _copy(proj, SourceKind.GROUP_RANGES, [source], options) == (2, [])
        spans = sorted(
            (r.range_start, r.range_end)
            for r in _inst(proj).group_ranges
            if r.name.startswith("Lights")
        )
        assert spans == [(100, 109), (120, 129), (140, 149)]
        addresses = {g.address: g.name for g in proj.group_addresses}
        assert addresses["125"] == addresses["145"] == "Hall"
        assert addresses["127"] == addresses["147"] == "Inner"
        inner = sorted(
            r.range_start for r in _inst(proj).group_ranges if r.name == "Doors"
        )
        assert inner == [106, 126, 146]
    finally:
        proj.close()


def test_group_addresses_are_copied_into_the_target_group(proj: ProjectService) -> None:
    ga = _ga(proj, "1/1/10", "Switch")
    _ga(proj, "1/2/1", "Other")
    target = next(
        r
        for r in _inst(proj).group_ranges
        if r.parent_id is not None and r.range_start == (1 << 11) + (2 << 8)
    )
    options = ExtendedCopyOptions(
        count=2,
        target_id=target.id,
        group_addresses=PageOptions(General.CREATE, rename=_SUFFIX),
    )

    assert _copy(proj, SourceKind.GROUP_ADDRESSES, [ga], options) == (2, [])

    addresses = {g.address: g.name for g in proj.group_addresses}
    # The second copy's 1/2/10 is taken: it gets the first free one; named in address order.
    assert addresses["1/2/0"] == "Switch1"
    assert addresses["1/2/10"] == "Switch2"


# -- listing ------------------------------------------------------------------------------------


def test_sources_and_targets_are_listed_in_tree_order(proj: ProjectService) -> None:
    device = _source(proj)
    building, room, _function = _house(proj, device)
    installation = _inst(proj)
    style = GroupAddressStyle.THREE_LEVEL
    spaces = copy_sources(installation, SourceKind.BUILDING_PARTS, style)
    # The project's own building first, then the one made here.
    assert [text for _i, text in spaces[-3:]] == [
        "House",
        "  Ground Floor",
        "    Kitchen",
    ]
    assert spaces[-3][0] == building and spaces[-1][0] == room
    assert copy_targets(installation, SourceKind.BUILDING_PARTS, style) == spaces
    lines = copy_sources(installation, SourceKind.LINES, style)
    assert copy_targets(installation, SourceKind.SEGMENTS, style) == lines
    assert copy_targets(installation, SourceKind.AREAS, style) == []
    gas = copy_sources(installation, SourceKind.GROUP_ADDRESSES, style)
    assert [text for _i, text in gas] == ["1/1/10 Light"]
    middles = copy_targets(installation, SourceKind.GROUP_ADDRESSES, style)
    assert [text.split()[0] for _i, text in middles] == ["1/1"]
    mains = copy_targets(installation, SourceKind.GROUP_RANGES, style, "middle")
    assert [text.split()[0] for _i, text in mains] == ["1"]
    assert proj.extended_copy_sources(SourceKind.TRADES) == []
    assert (
        proj.extended_copy_level(SourceKind.GROUP_RANGES, [middles[0][0]]) == "middle"
    )


# -- device numbers ----------------------------------------------------------------------------


def test_a_copy_in_a_full_line_has_no_individual_address(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _source(proj)
    paster = proj._paster()  # pyright: ignore[reportPrivateUsage]
    assert paster is not None
    monkeypatch.setattr(paster, "line_numbers_in_use", lambda _line: set(range(256)))
    plan = plan_extended_copy(paster, [device.node_id], ExtendedCopyOptions())
    (planned,) = plan.devices
    assert (planned.number, planned.no_address, planned.lost) == (None, True, None)
    assert plan.lost_devices == 0
    summary = plan_summary(plan, paster)
    assert summary["devices"][0]["individual_address"] is None
    assert summary["devices"][0]["no_address"] is True
    (copy_id,) = paster.copy_planned(plan)
    copy = _row(proj, Device, copy_id)
    assert copy.address is None
    assert copy.segment_id == _row(proj, Device, device.node_id).segment_id


def test_a_coupler_keeps_number_0_in_a_line_without_one(proj: ProjectService) -> None:
    device = _source(proj)
    _set(proj, "device", device.node_id, {"address": 0})
    before = {d.node_id for d in proj.devices}
    options = ExtendedCopyOptions(lines=PageOptions(General.CREATE))

    assert _copy(proj, SourceKind.DEVICES, [device.node_id], options) == (1, [])
    (copy,) = [
        _row(proj, Device, n) for n in {d.node_id for d in proj.devices} - before
    ]
    assert copy.address == 0
    # In its own line 0 is taken: the copy gets the first free number.
    before = {d.node_id for d in proj.devices}
    assert _copy(proj, SourceKind.DEVICES, [device.node_id]) == (1, [])
    (kept,) = [
        _row(proj, Device, n) for n in {d.node_id for d in proj.devices} - before
    ]
    assert kept.address not in (None, 0)


def test_powerline_copies_lose_devices_whose_group_addresses_are_too_high(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        proj._catalog,  # pyright: ignore[reportPrivateUsage]
        "program_media",
        lambda _program: ({MEDIUM_PL}, False),
    )
    device = _source(proj)
    ga = _ga(proj, "16/0/1", "High")
    proj.link_com_object_to_ga(_objects(device)[0].db_id, ga, is_sending=True)
    segment = _row(proj, Device, device.node_id).segment
    _set(proj, "segment", segment.id, {"medium_type": MEDIUM_PL})
    options = ExtendedCopyOptions(associations=General.CREATE)
    preview = _preview(
        proj, SourceKind.DEVICES, [device.node_id], associations=General.CREATE
    )
    assert [d["lost"] for d in preview["devices"]] == ["group_addresses"]

    count, errors = _copy(proj, SourceKind.DEVICES, [device.node_id], options)
    assert count == 0 and errors == [
        "Some devices will get lost, because their group objects can not be associated "
        "with extended group addresses."
    ]


def test_function_references_are_renamed_in_name_order(proj: ProjectService) -> None:
    building = proj.create_space(None, "Building", "Office")
    assert building is not None
    room = proj.create_space(building, "Room", "Meeting")
    assert room is not None
    function = proj.create_function(room, "SwitchableLight", "Light")
    assert function is not None
    for address, name in (("2/0/5", "B switch"), ("2/0/6", "A status")):
        link = proj.add_function_group_address(function, _ga(proj, address, name))
        _set(proj, "function_group_address", link, {"name": name})
    options = ExtendedCopyOptions(
        function_group_addresses=PageOptions(General.CREATE, rename=_SUFFIX)
    )

    assert _copy(proj, SourceKind.BUILDING_PARTS, [building], options) == (1, [])

    (copy,) = [
        fn
        for space in _inst(proj).spaces
        for fn in space.functions
        if fn.id != function
    ]
    assert sorted(r.name for r in copy.group_addresses) == ["A status1", "B switch2"]
