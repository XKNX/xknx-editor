"""What the preview of Extended Copy (Tools, #447) shows is what a copy creates: for every kind of
source and every option, the areas, lines, segments, building parts, trades, functions, devices,
groups and group addresses made are the ones shown, with their names, addresses and places, their
group objects and functions link what the options say, and one undo takes all of it back."""

from __future__ import annotations

import random
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.extended_copy_preview_support import (
    _FREE,
    _check,
    _everything,
    _installation,
    _Site,
)
from editor_gui.plugins.project.tests.extended_copy_support import (
    _ga,
    _objects,
    _plugin,
    _project,
    _row,
    _set,
)
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    Extension,
    General,
    Numbering,
    PageOptions,
    RenameOptions,
    Renaming,
    SourceKind,
    offered,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.extended_copy_preview_support import (
    add_supply,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MAX_SEGMENTS, MEDIUM_RF, MEDIUM_TP
from xknxeditor.proj.models import Device, GroupRange, Line

_THREE = GroupAddressStyle.THREE_LEVEL
_TWO = GroupAddressStyle.TWO_LEVEL


# -- a project with something of every kind ------------------------------------------------------


def _addresses(proj: ProjectService, style: GroupAddressStyle) -> list[int]:
    """Three group addresses in two groups, the last one central, and one beside them."""
    if style is _FREE:
        lights = proj.create_free_group_range(None, "Lights", 100, 199)
        inner = proj.create_free_group_range(lights, "Ceiling", 150, 159)
        other = proj.create_free_group_range(None, "Central", 1000, 1099)
        assert lights is not None and inner is not None and other is not None
        made = [
            proj.create_group_address_in(group, address, name)
            for group, address, name in (
                (lights, 110, "Switch"),
                (inner, 152, "Status"),
                (other, 1001, "All Off"),
                (lights, 111, "Taken"),
            )
        ]
    elif style is _TWO:
        made = [
            _ga(proj, address, name)
            for address, name in (
                ("1/10", "Switch"),
                ("2/300", "Status"),
                ("3/1", "All Off"),
                ("1/11", "Taken"),
            )
        ]
    else:
        made = [
            _ga(proj, address, name)
            for address, name in (
                ("1/1/10", "Switch"),
                ("1/2/20", "Status"),
                ("0/0/1", "All Off"),
                ("1/1/11", "Taken"),
            )
        ]
    ids = [ident for ident in made if ident is not None]
    assert len(ids) == 4
    proj.set_group_address_central(ids[2], True)
    return ids


def _site(tmp_path: Path, style: GroupAddressStyle) -> _Site:
    proj = _project(tmp_path, style)
    first = proj.devices[0]
    proj.set_device_name(first.node_id, first.name, "Dimmer 1")
    proj.set_device_description(first.node_id, "", "In room 1")
    (second,) = proj.clone_device(first.node_id)
    proj.set_device_name(second, _row(proj, Device, second).name, "Sensor 1")
    switch, status, central, _taken = _addresses(proj, style)
    for node, linked in (
        (first.node_id, [(0, switch, True), (1, status, True), (1, switch, False)]),
        (second, [(0, switch, True), (1, central, True)]),
    ):
        objects = _objects(proj.find_device_by_node_id(node))
        for index, ga, sending in linked:
            proj.link_com_object_to_ga(objects[index].db_id, ga, is_sending=sending)

    house = proj.create_space(None, "Building", "House 1")
    estate = proj.create_space(None, "Building", "Estate")
    assert house is not None and estate is not None
    floor = proj.create_space(house, "Floor", "Floor 1")
    assert floor is not None
    room = proj.create_space(floor, "Room", "Kitchen 1")
    bath = proj.create_space(floor, "Room", "Bath 1")
    assert room is not None and bath is not None
    assert proj.set_device_space(first.node_id, room) is None
    assert proj.set_device_space(second, bath) is None
    function = proj.create_function(room, "SwitchableLight", "Light 1")
    assert function is not None
    proj.add_function_group_address(function, switch, "SwitchOnOff")
    proj.add_function_group_address(function, central, "SwitchOnOff")

    electric = proj.create_trade(None, "Electric 1")
    other_trade = proj.create_trade(None, "Heating")
    assert electric is not None and other_trade is not None
    lighting = proj.create_trade(electric, "Lighting 1")
    assert lighting is not None
    proj.add_trade_device(lighting, first.node_id)

    line = _row(proj, Device, first.node_id).segment.line
    area = line.area
    assert (
        proj._svc.add_segment(  # pyright: ignore[reportPrivateUsage]
            proj._pid,  # pyright: ignore[reportPrivateUsage]
            line.id,
            medium_type=MEDIUM_TP,
            name="Sub 1",
        )
        is not None
    )
    other_line = proj.create_line(area.id, 9, "Target", MEDIUM_TP)
    assert other_line is not None
    other_area = next(a.id for a in _installation(proj).areas if a.id != area.id)
    segment = _row(proj, Device, first.node_id).segment
    target_segment = next(
        s.id for ln in area.lines if ln.id == other_line for s in ln.segments
    )
    ranges = _installation(proj).group_ranges
    mains = [r.id for r in ranges if r.parent_id is None]
    inner = [r.id for r in ranges if r.parent_id is not None]
    group_ranges = [mains[:1], mains[:2]]
    if inner:
        group_ranges.append(inner[:1])
    if style is _THREE:
        group_ranges.append([mains[0], inner[-1]])
    gas = [switch, status]
    return _Site(
        proj,
        {
            SourceKind.DEVICES: [[first.node_id, second]],
            SourceKind.BUILDING_PARTS: [[house], [floor, bath]],
            SourceKind.TRADES: [[electric], [lighting]],
            SourceKind.AREAS: [[area.id]],
            SourceKind.LINES: [[line.id]],
            SourceKind.SEGMENTS: [[segment.id]],
            SourceKind.GROUP_RANGES: group_ranges,
            SourceKind.GROUP_ADDRESSES: [gas],
        },
        {
            SourceKind.DEVICES: target_segment,
            SourceKind.BUILDING_PARTS: estate,
            SourceKind.TRADES: other_trade,
            SourceKind.LINES: other_area,
            SourceKind.SEGMENTS: other_line,
            SourceKind.GROUP_ADDRESSES: _row(
                proj, GroupRange, (inner if style is _THREE else mains)[-1]
            ).id,
        },
    )


@pytest.fixture(params=[_THREE, _TWO, _FREE], ids=["three", "two", "free"])
def site(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[_Site]:
    made = _site(tmp_path, request.param)
    yield made
    made.proj.close()


# -- what the project has ------------------------------------------------------------------------


# -- the comparison --------------------------------------------------------------------------------


# -- the options ------------------------------------------------------------------------------------

_RENAMES = [
    RenameOptions(Renaming.REPLACE, "1", "2"),
    RenameOptions(Renaming.REGEX, r"^(\w+)", "<$1>"),
    RenameOptions(extension=Extension.PREFIX, text="New "),
    RenameOptions(extension=Extension.SUFFIX, automatic=True, start_value="7"),
    RenameOptions(
        extension=Extension.PREFIX,
        automatic=True,
        numbering=Numbering.ALPHABETICAL,
        restart=False,
    ),
    RenameOptions(
        extension=Extension.SUFFIX, automatic=True, numbering=Numbering.NUMERIC_DOT
    ),
]
_PAGES = (
    "areas",
    "lines",
    "segments",
    "devices",
    "main_groups",
    "middle_groups",
    "group_addresses",
    "group_ranges",
    "building_parts",
    "functions",
    "function_group_addresses",
)
_FIXED = ("areas", "lines", "main_groups", "middle_groups")
_ADDRESSES = [
    (AddressOption.FILL_UP, 0),
    (AddressOption.APPEND, 0),
    (AddressOption.START_WITH, 5),
    (AddressOption.OFFSET, 0),
    (AddressOption.OFFSET, 3),
    (AddressOption.OFFSET, -1),
    (AddressOption.FIXED, 4),
]


def _page_options(kind: SourceKind, page: str) -> list[PageOptions]:
    """Every option of ``page``, each once."""
    out: list[PageOptions] = []
    for general in offered(kind, page):
        out.append(PageOptions(general))
        if general is not General.CREATE:
            continue
        out += [
            PageOptions(general, address, value, reuse)
            for address, value in _ADDRESSES
            if address is not AddressOption.FIXED or page in _FIXED
            for reuse in ((False, True) if page.endswith("e_groups") else (False,))
        ]
        out += [PageOptions(general, rename=rename) for rename in _RENAMES]
    return out


def _variants(kind: SourceKind) -> Iterator[ExtendedCopyOptions]:
    """Options for copies of ``kind``: in each every page has another one of its options, until
    all of every page were used."""
    base = ExtendedCopyOptions(count=2, source=kind)
    for associations in offered(kind, "associations"):
        for central in (True, False):
            yield replace(
                base,
                associations=associations,
                keep_central=central,
                function_keep_central=central,
            )
    for trades in offered(kind, "trades"):
        yield replace(base, trades=trades)
    choices = {page: found for page in _PAGES if (found := _page_options(kind, page))}
    for index in range(max(map(len, choices.values()))):
        yield replace(
            base,
            associations=General.CREATE,
            **{
                # Shifted, so that not every page counts on or renames the same way.
                page: found[(index + shift) % len(found)]
                for shift, (page, found) in enumerate(choices.items())
            },
        )
    # Functions with group addresses of their own.
    for options in _page_options(kind, "function_group_addresses"):
        yield replace(base, associations=General.LOSE, function_group_addresses=options)


@pytest.fixture
def three(tmp_path: Path) -> Iterator[_Site]:
    made = _site(tmp_path, _THREE)
    yield made
    made.proj.close()


@pytest.mark.parametrize("kind", list(SourceKind))
def test_every_option_creates_what_the_preview_shows(
    three: _Site, kind: SourceKind
) -> None:
    for options in _variants(kind):
        _check(three, three.sources[kind][0], options)


@pytest.mark.parametrize("kind", list(SourceKind))
def test_options_together_create_what_the_preview_shows(
    site: _Site, kind: SourceKind
) -> None:
    chosen = random.Random(f"{kind.value} {site.proj.group_address_style.value}")
    for _ in range(4):
        options = ExtendedCopyOptions(
            count=chosen.randint(1, 3),
            source=kind,
            associations=chosen.choice(
                offered(kind, "associations") or (General.KEEP,)
            ),
            keep_central=chosen.random() < 0.5,
            function_keep_central=chosen.random() < 0.5,
            trades=chosen.choice(offered(kind, "trades") or (General.KEEP,)),
            **{
                page: replace(
                    chosen.choice(choices),
                    rename=chosen.choice([RenameOptions(), *_RENAMES]),
                )
                for page in _PAGES
                if (choices := _page_options(kind, page))
            },
        )
        _check(site, site.sources[kind][0], options)


@pytest.mark.parametrize("kind", list(SourceKind))
def test_copies_to_a_target_are_what_the_preview_shows(
    site: _Site, kind: SourceKind
) -> None:
    for ids in site.sources[kind]:
        target = site.targets.get(kind)
        if kind is SourceKind.BUILDING_PARTS and ids == site.sources[kind][0]:
            target = None  # a building goes to the top only
        _check(site, ids, ExtendedCopyOptions(2, kind, target_id=target))


# -- what has no place, no address or no product data ----------------------------------------------


def _first(site: _Site) -> Any:
    """The row of the first device to copy."""
    return _row(site.proj, Device, site.sources[SourceKind.DEVICES][0][0])


def _refused(
    site: _Site, ids: list[int], options: ExtendedCopyOptions, reason: str
) -> None:
    """The copy is refused with ``reason`` and changes nothing until the loss is accepted."""
    before = _everything(site.proj)
    assert _plugin(site.proj).tools_extended_copy(ids, options) == (0, [reason])
    assert _everything(site.proj) == before


def _line(site: _Site, number: int, medium: str) -> tuple[int, int]:
    """A new line in the area of the devices: its id and that of its main segment."""
    area = _first(site).segment.line.area
    line = site.proj.create_line(area.id, number, "Other", medium)
    assert line is not None
    (segment,) = _row(site.proj, Line, line).segments
    return line, segment.id


def test_a_device_goes_on_no_line_whose_medium_it_does_not_support(
    three: _Site,
) -> None:
    _line_id, segment = _line(three, 5, MEDIUM_RF)
    preview = _check(
        three,
        three.sources[SourceKind.DEVICES][0],
        ExtendedCopyOptions(2, target_id=segment),
    )
    assert [
        (d["created"], d["individual_address"], d["no_address"])
        for d in preview["devices"]
    ] == [(True, None, True)] * 4


def test_a_segment_is_lost_where_its_medium_is_not_allowed(three: _Site) -> None:
    line, _segment = _line(three, 5, MEDIUM_RF)
    ids = three.sources[SourceKind.SEGMENTS][0]
    options = ExtendedCopyOptions(source=SourceKind.SEGMENTS, target_id=line)
    preview = _check(three, ids, options)
    assert [s["created"] for s in preview["segments"]] == [False]
    assert {d["lost"] for d in preview["devices"]} == {"place"}
    _refused(three, ids, options, S.COPY_LOST_SEGMENTS)


def test_a_line_takes_no_more_segments_than_it_can_have(three: _Site) -> None:
    ids = three.sources[SourceKind.SEGMENTS][0]
    line = _first(three).segment.line
    with three.proj.one_undo_step():
        for _ in range(MAX_SEGMENTS - len(line.segments) - 1):
            three.proj._svc.add_segment(  # pyright: ignore[reportPrivateUsage]
                three.proj._pid,  # pyright: ignore[reportPrivateUsage, reportArgumentType]
                line.id,
                medium_type=MEDIUM_TP,
            )
    options = ExtendedCopyOptions(2, SourceKind.SEGMENTS)
    preview = _check(three, ids, options)
    assert [s["created"] for s in preview["segments"]] == [True, False]
    _refused(three, ids, options, S.COPY_LOST_SEGMENTS)


def test_a_product_without_an_application_is_copied(
    three: _Site, tmp_path: Path
) -> None:
    proj = three.proj
    supply = add_supply(proj, _first(three), tmp_path / "c.xknxcatalog")
    preview = _check(
        three,
        three.sources[SourceKind.LINES][0],
        ExtendedCopyOptions(2, SourceKind.LINES),
    )
    assert [d["name"] for d in preview["devices"]].count("Supply") == 2
    assert _plugin(proj).tools_extended_copy([supply], ExtendedCopyOptions()) == (1, [])


def test_a_device_without_product_data_is_lost_and_asked_about(three: _Site) -> None:
    proj = three.proj
    first, second = three.sources[SourceKind.DEVICES][0]
    # Its application is in no catalog.
    _set(
        proj,
        "device",
        second,
        {
            "hardware2program_ref_id": "M-0001_H-1_HP-1",
            "application_program_ref_id": None,
        },
    )
    proj.refresh_catalog_resolution(rebuild=True)
    assert [d.node_id for d in proj.unloaded_devices] == [second]
    ids = three.sources[SourceKind.LINES][0]
    options = ExtendedCopyOptions(
        source=SourceKind.LINES, associations=General.CREATE, keep_central=False
    )
    preview = _check(three, ids, options)
    assert {d["source_node_id"]: d["lost"] for d in preview["devices"]} == {
        first: None,
        second: "product_data",
    }
    # Nor is there a new group address for what only it links.
    assert "0/0/1" not in {
        ga["source_group_address"] for ga in preview["group_addresses"]
    }
    _refused(three, ids, options, S.COPY_LOST_PRODUCT_DATA)


def test_no_group_is_left(three: _Site) -> None:
    proj = three.proj
    for number in range(32):
        proj.create_group_range(None, f"Main {number}", number)
    empty = max(
        (r for r in _installation(proj).group_ranges if r.parent_id is None),
        key=lambda r: r.range_start,
    )
    options = ExtendedCopyOptions(source=SourceKind.GROUP_RANGES)
    preview = _check(three, [empty.id], options)
    assert [r["created"] for r in preview["group_ranges"]] == [False]
    _refused(three, [empty.id], options, S.PASTE_NO_RANGE_ROOM)


def test_a_full_line_gives_no_individual_address(three: _Site) -> None:
    proj = three.proj
    line, segment = _line(three, 5, MEDIUM_TP)
    first = _first(three)
    with proj.one_undo_step():
        for number in range(1, 255):
            proj._svc.add_device(  # pyright: ignore[reportPrivateUsage]
                proj._pid,  # pyright: ignore[reportPrivateUsage]
                segment,
                first.product_ref_id,
                name="",
                address=number,
            )
    preview, errors = _plugin(proj).tools_extended_copy_preview(
        [first.id], ExtendedCopyOptions(2, target_id=segment)
    )
    assert preview is not None and errors == []
    assert [(d["individual_address"], d["no_address"]) for d in preview["devices"]] == [
        ("1.5.255", False),
        (None, True),
    ]
    before = {d.id for s in _row(proj, Line, line).segments for d in s.devices}
    assert _plugin(proj).tools_extended_copy(
        [first.id], ExtendedCopyOptions(2, target_id=segment)
    ) == (2, [])
    made = [
        d.address
        for s in _row(proj, Line, line).segments
        for d in s.devices
        if d.id not in before
    ]
    assert made == [255, None]


@pytest.mark.parametrize("extension", [Extension.PREFIX, Extension.SUFFIX])
def test_names_that_get_too_long_are_cut_as_shown(
    three: _Site, extension: Extension
) -> None:
    page = PageOptions(
        General.CREATE, rename=RenameOptions(extension=extension, text="x" * 300)
    )
    for kind in SourceKind:
        pages = {name: page for name in _PAGES if offered(kind, name)}
        options = ExtendedCopyOptions(source=kind, associations=General.CREATE, **pages)
        preview = _check(three, three.sources[kind][0], options)
        assert {
            len(row["name"])
            for name, rows in preview.items()
            # Copied trades have the names of their sources.
            if name not in ("trades", "kept_group_addresses")
            for row in rows
        } == {255}, kind


def test_a_project_changed_after_the_preview_is_copied_as_it_is_then(
    three: _Site,
) -> None:
    proj = three.proj
    ids = three.sources[SourceKind.DEVICES][0]
    options = ExtendedCopyOptions(associations=General.CREATE)
    shown = _check(three, ids, options)
    taken = [ga["address"] for ga in shown["group_addresses"]]
    for address in taken:
        _ga(proj, address, "Taken meanwhile")
    proj.set_device_name(ids[0], "Dimmer 1", "Renamed")
    now = _check(three, ids, options)
    assert not set(taken) & {ga["address"] for ga in now["group_addresses"]}
    assert [d["name"] for d in now["devices"]] == ["Renamed", "Sensor 1"]


def test_a_source_or_target_deleted_meanwhile_is_named(three: _Site) -> None:
    proj = three.proj
    plugin = _plugin(proj)
    first, second = three.sources[SourceKind.DEVICES][0]
    proj.remove_device(second)
    before = _everything(proj)
    for ids, options, reason in (
        ([first, second], ExtendedCopyOptions(), f"No Device with id {second}"),
        ([first], ExtendedCopyOptions(target_id=4711), "No Segment with id 4711"),
        (
            [4711],
            ExtendedCopyOptions(source=SourceKind.BUILDING_PARTS),
            "No Space with id 4711",
        ),
    ):
        assert plugin.tools_extended_copy_preview(ids, options) == (None, [reason])
        assert plugin.tools_extended_copy(ids, options) == (0, [reason])
    assert _everything(proj) == before


# -- KNX Secure and the state of the original --------------------------------------------------------


@pytest.mark.parametrize(
    "kind",
    [
        SourceKind.DEVICES,
        SourceKind.BUILDING_PARTS,
        SourceKind.TRADES,
        SourceKind.AREAS,
        SourceKind.LINES,
        SourceKind.SEGMENTS,
    ],
)
def test_a_copy_has_no_key_serial_number_or_mark_of_the_original(
    three: _Site, kind: SourceKind
) -> None:
    proj = three.proj
    ids = three.sources[SourceKind.DEVICES][0]
    proj.set_project_password("test")
    marks = (
        "individual_address_loaded",
        "application_program_loaded",
        "communication_part_loaded",
        "medium_config_loaded",
        "parameters_loaded",
    )
    keys: set[str] = set()
    for number, node in enumerate(ids):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        assert proj.set_secure_commissioning(device, True)
        stored = proj.device_keys(device)
        assert stored is not None and stored.tool_key is not None
        proj.set_tool_key_loaded(device, stored.tool_key)
        row = _row(proj, Device, node)
        security = ET.fromstring(row.extra_subtrees["Security"])
        security.set("SequenceNumber", f"12345{number}")
        security.set("LoadedIPRoutingBackboneKey", "TG9hZGVk")
        certificate = f'<DeviceCertificate FDSK="RkRTSw=={number}" />'
        _set(
            proj,
            "device",
            node,
            {
                "serial_number": f"AAECAwQ{number}",
                "last_download": "2026-01-01T00:00:00Z",
                "filter_table_digest": "digest",
                **dict.fromkeys(marks, True),
                "extra_subtrees": {
                    **row.extra_subtrees,
                    "Security": ET.tostring(security, "unicode"),
                    "DeviceCertificate": certificate,
                },
            },
        )
        keys |= {security.attrib[name] for name in ("ToolKey", "LoadedToolKey")}
    before = {d.node_id for d in proj.devices}

    options = ExtendedCopyOptions(2, kind)
    count, errors = _plugin(proj).tools_extended_copy(three.sources[kind][0], options)
    assert count and errors == []

    copies = [d for d in proj.devices if d.node_id not in before]
    assert copies
    for copy in copies:
        row = _row(proj, Device, copy.node_id)
        assert row.serial_number == "" and row.last_download is None
        assert not row.filter_table_digest
        assert not any(getattr(row, mark) for mark in marks)
        subtrees = row.extra_subtrees or {}
        assert "DeviceCertificate" not in subtrees
        security = ET.fromstring(subtrees["Security"])
        # Commissioned securely as its source, with a new key of its own nobody loaded.
        assert set(security.attrib) == {"ToolKey"}
        assert security.attrib["ToolKey"] not in keys
        keys.add(security.attrib["ToolKey"])
