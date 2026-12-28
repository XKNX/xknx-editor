"""Extended Copy (Tools, #1867) with a name for each copy: one text is replaced by it in every
name the copy gets, whatever is copied and also where no page renames; the names and the number
of copies always agree, and without names everything is as before."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from editor_gui.plugins.project.tests.extended_copy_preview_support import (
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
)
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    CopyOptionsError,
    ExtendedCopyOptions,
    Extension,
    General,
    PageOptions,
    RenameOptions,
    Renaming,
    SourceKind,
    copy_options_error_text,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.models import Device

_THREE = GroupAddressStyle.THREE_LEVEL
_ROOM = "Room 01"
_NAMES = ("Kitchen", "Bath", "Hall")
_CREATE = PageOptions(General.CREATE)


class _Place(NamedTuple):
    proj: ProjectService
    device: int
    house: int
    floor: int
    room: int
    group_addresses: list[int]


def _place(
    tmp_path: Path, style: GroupAddressStyle, *, with_device: bool = True
) -> _Place:
    """A house with "Floor Room 01" and in it "Room 01": two lights, each a function with a
    group address to switch it and one for its status, linked by the push-button there."""
    proj = _project(tmp_path, style)
    if style is GroupAddressStyle.FREE:
        group = proj.create_free_group_range(None, f"Lights {_ROOM}", 100, 199)
        assert group is not None
        inner = proj.create_free_group_range(group, f"Status {_ROOM}", 150, 159)
        assert inner is not None
        places = [(group, 110), (inner, 152), (group, 111), (inner, 153)]
    addresses: list[int] = []
    for index, name in enumerate(
        ("Light Switching", "Light Status", "Lamp Switching", "Lamp Status")
    ):
        full = f"{_ROOM} {name}"
        if style is GroupAddressStyle.FREE:
            made = proj.create_group_address_in(*places[index], full)  # pyright: ignore[reportPossiblyUnboundVariable]
            assert made is not None
            addresses.append(made)
        elif style is GroupAddressStyle.TWO_LEVEL:
            addresses.append(_ga(proj, f"1/{10 + index}", full))
        else:
            addresses.append(_ga(proj, f"1/{1 + index % 2}/{10 + index}", full))
    house = proj.create_space(None, "Building", "House")
    assert house is not None
    floor = proj.create_space(house, "Floor", f"Floor {_ROOM}")
    assert floor is not None
    room = proj.create_space(floor, "Room", _ROOM)
    assert room is not None
    for light, first in (("Light", 0), ("Lamp", 2)):
        function = proj.create_function(room, "FT-1", f"{_ROOM} {light}")
        assert function is not None
        proj.add_function_group_address(function, addresses[first], "SwitchOnOff")
        proj.add_function_group_address(function, addresses[first + 1], "InfoOnOff")
    device = proj.devices[0]
    proj.set_device_name(device.node_id, device.name, f"{_ROOM} Push-Button")
    proj.set_device_description(device.node_id, "", f"At the door of {_ROOM}")
    if with_device:
        assert proj.set_device_space(device.node_id, room) is None
    found = proj.find_device_by_node_id(device.node_id)
    for co, ga in zip(_objects(found), addresses, strict=False):
        proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    return _Place(proj, device.node_id, house, floor, room, addresses)


@pytest.fixture(params=list(GroupAddressStyle), ids=lambda style: style.name.lower())
def place(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[_Place]:
    made = _place(tmp_path, request.param)
    yield made
    made.proj.close()


@pytest.fixture
def three(tmp_path: Path) -> Iterator[_Place]:
    made = _place(tmp_path, _THREE)
    yield made
    made.proj.close()


def _options(kind: SourceKind, **values: Any) -> ExtendedCopyOptions:
    return ExtendedCopyOptions(
        **{
            "count": len(_NAMES),
            "source": kind,
            "copy_names_find": _ROOM,
            "copy_names": _NAMES,
            **values,
        }
    )


def _site(place: _Place) -> _Site:
    return _Site(place.proj, {}, {})


def _names(preview: dict[str, Any], kind: str) -> dict[int, list[str]]:
    """The names of ``kind`` in the preview, by copy."""
    out: dict[int, list[str]] = {}
    for row in preview[kind]:
        out.setdefault(row["copy"], []).append(row["name"])
    return out


def _of_each(*names: str) -> dict[int, list[str]]:
    """``names`` with "Room 01" replaced, as each copy has them."""
    return {
        copy: [name.replace(_ROOM, new) for name in names]
        for copy, new in enumerate(_NAMES, 1)
    }


_GAS = [
    f"{_ROOM} {name}"
    for name in ("Light Switching", "Light Status", "Lamp Switching", "Lamp Status")
]


def _refusal(place: _Place, ids: list[int], options: ExtendedCopyOptions) -> str:
    """Why neither a preview nor a copy is made; nothing changes."""
    plugin = _plugin(place.proj)
    before = _everything(place.proj)
    preview, errors = plugin.tools_extended_copy_preview(ids, options)
    assert preview is None
    assert plugin.tools_extended_copy(ids, options, accept_losses=True) == (0, errors)
    assert _everything(place.proj) == before
    (error,) = errors
    return error


# -- every kind of source ------------------------------------------------------------------------


def test_a_room_with_two_lights_gets_its_name_everywhere(place: _Place) -> None:
    options = _options(
        SourceKind.BUILDING_PARTS,
        target_id=place.floor,
        associations=General.CREATE,
    )
    preview = _check(_site(place), [place.room], options)
    assert _names(preview, "building_parts") == _of_each(_ROOM)
    assert _names(preview, "devices") == _of_each(f"{_ROOM} Push-Button")
    assert [d["description"] for d in preview["devices"]] == [
        f"At the door of {name}" for name in _NAMES
    ]
    assert _names(preview, "functions") == _of_each(f"{_ROOM} Light", f"{_ROOM} Lamp")
    gas = _names(preview, "group_addresses")
    assert {copy: sorted(names) for copy, names in gas.items()} == {
        copy: sorted(names) for copy, names in _of_each(*_GAS).items()
    }
    assert "building_parts_without_text" not in preview


def test_the_group_addresses_of_the_copied_functions_get_the_names(
    three: _Place,
) -> None:
    proj = three.proj
    options = _options(
        SourceKind.BUILDING_PARTS, target_id=three.floor, associations=General.CREATE
    )
    source = [
        ref.name
        for space in _installation(proj).spaces
        for function in space.functions
        for ref in function.group_addresses
    ]
    assert _plugin(proj).tools_extended_copy([three.room], options) == (3, [])
    rooms = {s.name: s for s in _installation(proj).spaces if s.space_type == "Room"}
    assert set(rooms) == {_ROOM, *_NAMES}
    for name in _NAMES:
        refs = [r for f in rooms[name].functions for r in f.group_addresses]
        assert [r.name for r in refs] == [n.replace(_ROOM, name) for n in source]
        # Each function links the group addresses of its own copy.
        assert sorted(r.group_address.name for r in refs) == sorted(
            n.replace(_ROOM, name) for n in _GAS
        )


def test_a_floor_is_copied_with_its_rooms(place: _Place) -> None:
    options = _options(
        SourceKind.BUILDING_PARTS, target_id=place.house, associations=General.CREATE
    )
    preview = _check(_site(place), [place.floor], options)
    assert _names(preview, "building_parts") == _of_each(f"Floor {_ROOM}", _ROOM)
    assert _names(preview, "devices") == _of_each(f"{_ROOM} Push-Button")


def test_devices_alone_get_the_names(place: _Place) -> None:
    options = _options(
        SourceKind.DEVICES,
        associations=General.CREATE,
        building_parts=_CREATE,
    )
    preview = _check(_site(place), [place.device], options)
    assert _names(preview, "devices") == _of_each(f"{_ROOM} Push-Button")
    # The new building parts around each copy are its own.
    assert _names(preview, "building_parts") == _of_each(
        "House", f"Floor {_ROOM}", _ROOM
    )
    assert {n for names in _names(preview, "group_addresses").values() for n in names}
    for copy, names in _names(preview, "group_addresses").items():
        assert all(n.startswith(_NAMES[copy - 1]) for n in names)


def test_group_addresses_alone_get_the_names(place: _Place) -> None:
    options = _options(SourceKind.GROUP_ADDRESSES)
    preview = _check(_site(place), place.group_addresses, options)
    names = _names(preview, "group_addresses")
    assert {copy: sorted(n) for copy, n in names.items()} == {
        copy: sorted(n) for copy, n in _of_each(*_GAS).items()
    }


def test_groups_get_the_names_with_what_is_in_them(place: _Place) -> None:
    ranges = _installation(place.proj).group_ranges
    main = next(
        r for r in ranges if r.parent_id is None and r.group_addresses + r.children
    )
    before = {r.id: r.name for r in ranges}
    preview = _check(_site(place), [main.id], _options(SourceKind.GROUP_RANGES))
    if place.proj.group_address_style is GroupAddressStyle.FREE:
        # Also the range inside it, which no page renames.
        assert _names(preview, "group_ranges") == _of_each(
            f"Lights {_ROOM}", f"Status {_ROOM}"
        )
    for copy, names in _names(preview, "group_addresses").items():
        assert names and all(n.startswith(_NAMES[copy - 1]) for n in names)
    assert {r.id: r.name for r in _installation(place.proj).group_ranges} == before


def test_trades_areas_lines_and_segments_get_the_names(three: _Place) -> None:
    proj = three.proj
    trade = proj.create_trade(None, f"Trade {_ROOM}")
    assert trade is not None
    inner = proj.create_trade(trade, f"Lighting {_ROOM}")
    assert inner is not None
    proj.add_trade_device(inner, three.device)
    segment = _row(proj, Device, three.device).segment
    for kind, row in (
        ("segment", segment),
        ("line", segment.line),
        ("area", segment.line.area),
    ):
        proj._svc.set_fields(  # pyright: ignore[reportPrivateUsage]
            proj._pid,  # pyright: ignore[reportPrivateUsage]
            [[kind, row.id, {"name": f"{kind} {_ROOM}"}]],
        )
    site = _site(three)
    preview = _check(site, [trade], _options(SourceKind.TRADES))
    assert _names(preview, "trades") == _of_each(f"Trade {_ROOM}", f"Lighting {_ROOM}")
    preview = _check(site, [segment.line.area.id], _options(SourceKind.AREAS))
    assert _names(preview, "areas") == _of_each(f"area {_ROOM}")
    for copy, names in _names(preview, "lines").items():
        assert f"line {_NAMES[copy - 1]}" in names
    for copy, names in _names(preview, "segments").items():
        assert f"segment {_NAMES[copy - 1]}" in names


# -- what no page renames, and what several copies share ----------------------------------------


@pytest.mark.parametrize("associations", [General.KEEP, General.LOSE])
def test_new_addresses_made_for_the_functions_alone_get_the_names(
    tmp_path: Path, associations: General
) -> None:
    place = _place(tmp_path, _THREE, with_device=False)
    options = _options(
        SourceKind.BUILDING_PARTS, target_id=place.floor, associations=associations
    )
    preview = _check(_site(place), [place.room], options)
    assert preview["devices"] == []
    names = _names(preview, "group_addresses")
    assert {copy: sorted(n) for copy, n in names.items()} == {
        copy: sorted(n) for copy, n in _of_each(*_GAS).items()
    }
    place.proj.close()


def _rename_groups(proj: ProjectService) -> None:
    for group in list(_installation(proj).group_ranges):
        level = "Main" if group.parent_id is None else "Middle"
        proj._svc.set_fields(  # pyright: ignore[reportPrivateUsage]
            proj._pid,  # pyright: ignore[reportPrivateUsage]
            [["group_range", group.id, {"name": f"{level} {_ROOM}"}]],
        )


def test_new_groups_of_one_copy_get_its_name(three: _Place) -> None:
    _rename_groups(three.proj)
    options = _options(
        SourceKind.GROUP_ADDRESSES,
        source=SourceKind.DEVICES,
        associations=General.CREATE,
        main_groups=replace(_CREATE, value=1),
        middle_groups=_CREATE,
    )
    preview = _check(_site(three), [three.device], options)
    for copy, names in _names(preview, "group_ranges").items():
        name = _NAMES[copy - 1]
        assert set(names) == {f"Main {name}", f"Middle {name}"}


def test_a_group_several_copies_share_keeps_its_name(three: _Place) -> None:
    _rename_groups(three.proj)
    options = _options(
        SourceKind.DEVICES,
        associations=General.CREATE,
        # Copy 1 makes main group 5, the others take it over; each has its own middle groups.
        main_groups=PageOptions(General.CREATE, AddressOption.FIXED, 5, reuse=True),
        middle_groups=_CREATE,
    )
    preview = _check(_site(three), [three.device], options)
    mains = [r for r in preview["group_ranges"] if r["level"] == "main"]
    assert [(r["address"], r["name"], r["reused"]) for r in mains] == [
        ("5", f"Main {_ROOM}", False),
        ("5", f"Main {_ROOM}", True),
        ("5", f"Main {_ROOM}", True),
    ]
    middles = [r for r in preview["group_ranges"] if r["level"] == "middle"]
    assert middles
    assert all(r["name"] == f"Middle {_NAMES[r['copy'] - 1]}" for r in middles)
    # Renamed by its page, it shows that name wherever it is taken over.
    renamed = replace(
        options,
        main_groups=replace(
            options.main_groups, rename=RenameOptions(Renaming.REPLACE, _ROOM, "All")
        ),
    )
    preview = _check(_site(three), [three.device], renamed)
    assert {r["name"] for r in preview["group_ranges"] if r["level"] == "main"} == {
        "Main All"
    }


def test_the_names_come_before_the_renaming_of_the_pages(three: _Place) -> None:
    # What a page replaced in the last run no longer finds anything; a suffix still follows.
    old = RenameOptions(
        Renaming.REPLACE, _ROOM, "Room 02", Extension.SUFFIX, text=" (new)"
    )
    options = _options(
        SourceKind.BUILDING_PARTS,
        target_id=three.floor,
        building_parts=PageOptions(rename=old),
    )
    preview = _check(_site(three), [three.room], options)
    assert [s["name"] for s in preview["building_parts"]] == [
        "Kitchen (new)",
        "Bath (new)",
        "Hall (new)",
    ]


def test_the_preview_tells_the_chosen_building_parts_without_the_text(
    three: _Place,
) -> None:
    pantry = three.proj.create_space(three.floor, "Room", "Pantry")
    assert pantry is not None
    options = _options(SourceKind.BUILDING_PARTS, target_id=three.floor)
    plugin = _plugin(three.proj)
    preview, errors = plugin.tools_extended_copy_preview([three.room, pantry], options)
    assert preview is not None and errors == []
    assert preview["building_parts_without_text"] == ["Pantry"]
    # A room that is only in the one chosen is not named.
    preview, _errors = plugin.tools_extended_copy_preview(
        [three.house],
        replace(options, target_id=None, copy_names_find="House"),
    )
    assert preview is not None and "building_parts_without_text" not in preview


# -- what is refused -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "text"),
    [
        ({"count": 2}, "Each copy needs one name. Given: 3 names, 2 copies"),
        (
            {"count": 1, "copy_names": ("A", "B")},
            "Each copy needs one name. Given: 2 names, 1 copy",
        ),
        (
            {"count": 2, "copy_names": ("A",)},
            "Each copy needs one name. Given: 1 name, 2 copies",
        ),
        ({"copy_names": ("A", " ", "C")}, "Enter a name for each copy."),
        ({"copy_names": ()}, "Enter a name for each copy."),
        (
            {"copy_names_find": ""},
            "Enter the text that the names of the copies replace.",
        ),
        (
            {"copy_names": ("A", "B", "x" * MAX_NAME)},
            "This name would be too long: " + f"{'x' * MAX_NAME} Push-Button",
        ),
    ],
)
def test_names_that_do_not_fit_the_copies_are_refused(
    three: _Place, values: dict[str, Any], text: str
) -> None:
    options = _options(SourceKind.DEVICES, **values)
    assert _refusal(three, [three.device], options) == text


def test_the_message_says_where_a_building_part_can_be(three: _Place) -> None:
    options = ExtendedCopyOptions(source=SourceKind.BUILDING_PARTS)
    assert _refusal(three, [three.room], options) == S.COPY_BAD_TARGET_TYPE.format(
        name=_ROOM,
        places=", ".join(
            (S.SPACES_TYPE_BUILDING, S.SPACES_TYPE_BUILDINGPART, S.SPACES_TYPE_FLOOR)
        ),
    )
    # No building part can hold a building: there is none to choose.
    other = three.proj.create_space(None, "Building", "Other")
    assert other is not None
    below = replace(options, target_id=three.house)
    assert _refusal(three, [other], below) == S.COPY_BAD_TARGET
    # A target that is copied itself has the general text.
    itself = replace(options, target_id=three.floor)
    assert _refusal(three, [three.floor], itself) == S.COPY_BAD_TARGET


# -- the options ----------------------------------------------------------------------------------


def test_the_names_are_kept_as_a_list_and_not_remembered() -> None:
    options = _options(SourceKind.DEVICES)
    data = options.to_dict()
    assert data["copy_names"] == list(_NAMES)
    assert ExtendedCopyOptions.from_dict(data) == options
    assert not {"copy_names", "copy_names_find"} & set(options.remembered())


@pytest.mark.parametrize("value", ["Kitchen", [1, 2], None, {"a": "b"}])
def test_names_that_are_no_list_of_texts_are_refused(value: Any) -> None:
    with pytest.raises(CopyOptionsError) as caught:
        ExtendedCopyOptions.from_dict({"copy_names": value})
    assert copy_options_error_text(caught.value) == "copy_names must be a list of texts"
