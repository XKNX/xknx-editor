"""Extended Copy tells which group addresses the copies share with their source (#1970): those the
copied devices and functions really link, not whatever the option "Keep" stands beside."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.extended_copy_preview_support import (
    _check,
    _Site,
)
from editor_gui.plugins.project.tests.extended_copy_support import (
    _ga,
    _objects,
    _project,
    _set,
)
from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    General,
    SourceKind,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

_ROOMS = SourceKind.BUILDING_PARTS


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    made = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield made
    made.close()


def _room(proj: ProjectService, *addresses: int) -> tuple[int, int]:
    """A room with a function that links the group addresses, and the floor it is on."""
    house = proj.create_space(None, "Building", "House")
    floor = proj.create_space(house, "Floor", "Floor")
    room = proj.create_space(floor, "Room", "Room 01")
    assert room is not None and floor is not None
    function = proj.create_function(room, "SwitchableLight", "Light")
    assert function is not None
    for address in addresses:
        proj.add_function_group_address(function, address, "SwitchOnOff")
    return room, floor


def _shared(
    proj: ProjectService, ids: list[int], options: ExtendedCopyOptions
) -> tuple[bool, list[str]]:
    """Whether the window tells it before the copy, and what the preview, compared with the
    copy, lists."""
    told = proj.extended_copy_keeps_group_addresses(ids, options)
    return told, _check(_Site(proj, {}, {}), ids, options)["kept_group_addresses"]


def test_a_room_shares_what_its_device_and_its_function_link(
    proj: ProjectService,
) -> None:
    switch, status = _ga(proj, "1/1/1", "Switch"), _ga(proj, "1/2/1", "Status")
    _ga(proj, "1/1/2", "Other")
    device = proj.devices[0]
    room, floor = _room(proj, switch, status)
    assert proj.set_device_space(device.node_id, room) is None
    proj.link_com_object_to_ga(_objects(device)[0].db_id, switch, is_sending=True)
    options = ExtendedCopyOptions(3, _ROOMS, floor)
    assert _shared(proj, [room], options) == (True, ["1/1/1", "1/2/1"])
    create = ExtendedCopyOptions(3, _ROOMS, floor, associations=General.CREATE)
    assert _shared(proj, [room], create) == (False, [])


def test_a_room_with_only_a_function_shares_nothing(proj: ProjectService) -> None:
    room, floor = _room(proj, _ga(proj, "1/1/1", "Switch"))
    for associations in (General.KEEP, General.LOSE):
        options = ExtendedCopyOptions(2, _ROOMS, floor, associations=associations)
        assert _shared(proj, [room], options) == (False, [])


def test_a_central_address_of_a_function_alone_is_listed(proj: ProjectService) -> None:
    central = _ga(proj, "0/0/1", "All Off")
    proj.set_group_address_central(central, True)
    room, floor = _room(proj, _ga(proj, "1/1/1", "Switch"), central)
    # Not because of Associations, where the hint would send the user in vain.
    options = ExtendedCopyOptions(2, _ROOMS, floor)
    assert _shared(proj, [room], options) == (False, ["0/0/1"])


def test_a_device_without_product_data_shares_nothing(proj: ProjectService) -> None:
    device = proj.devices[0]
    ga = _ga(proj, "1/1/1", "Switch")
    proj.link_com_object_to_ga(_objects(device)[0].db_id, ga, is_sending=True)
    options = ExtendedCopyOptions()
    assert _shared(proj, [device.node_id], options) == (True, ["1/1/1"])
    _set(
        proj,
        "device",
        device.node_id,
        {
            "hardware2program_ref_id": "M-0001_H-1_HP-1",
            "application_program_ref_id": None,
        },
    )
    proj.refresh_catalog_resolution(rebuild=True)
    assert _shared(proj, [device.node_id], options) == (False, [])


def test_no_hint_for_what_cannot_be_copied(proj: ProjectService) -> None:
    device = proj.devices[0].node_id
    for ids, options in (
        ([], ExtendedCopyOptions()),
        ([4711], ExtendedCopyOptions()),
        ([device], ExtendedCopyOptions(target_id=4711)),
    ):
        assert proj.extended_copy_keeps_group_addresses(ids, options) is False
    proj.close()
    assert not proj.extended_copy_keeps_group_addresses([device], ExtendedCopyOptions())


def test_a_long_list_names_the_first_and_how_many_more() -> None:
    addresses = [f"1/1/{number}" for number in range(300)]
    first = ", ".join(addresses[:10])
    assert S.COPY_SHARED(addresses[:1]) == (
        "The copies use 1 group address of the source: 1/1/0"
    )
    assert S.COPY_SHARED(addresses[:10]).endswith(f"source: {first}")
    assert S.COPY_SHARED(addresses) == (
        f"The copies use 300 group addresses of the source: {first}, + 290 more"
    )


def test_the_count_has_the_right_plural() -> None:
    before = get_locale()
    try:
        set_locale("pl")
        texts = [S.COPY_SHARED(["1/1/1"] * count) for count in (1, 2, 5)]
    finally:
        set_locale(before)
    assert [text.split(" źródła")[0] for text in texts] == [
        "Kopie używają 1 adresu grupowego",
        "Kopie używają 2 adresów grupowych",
        "Kopie używają 5 adresów grupowych",
    ]
