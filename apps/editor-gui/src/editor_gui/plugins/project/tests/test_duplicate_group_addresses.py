"""A group address that is in use is not created a second time in the editor: the "+" of a group
object, "Create Group Addresses" with a start address and the Mass Linker say which group address
has it and change nothing; copies of a group with duplicates leave the second one out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S as GUI_S
from editor_gui.plugins.project.tests.duplicate_group_addresses_support import (
    _objects,
    _telling,
)
from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    ExtendedCopyOptions,
    General,
    PageOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
    put_directly_into,
)
from xknxeditor.proj import GroupAddressInUseError
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import PasteOptions

from .bulk_undo_support import _plugin
from .bulk_undo_support import proj as proj
from .extended_copy_support import _project


def _state(proj: ProjectService) -> Any:
    return (
        proj.cursor,
        [(ga.address, ga.name) for ga in proj.group_addresses],
        [link.com_object_id for link in proj.device_links()],
    )


def _with_undone_step(proj: ProjectService) -> int:
    """1/1/3 "Light" in use, and an undone step that must stay redoable."""
    light = proj.create_group_address("1/1/3", "Light")
    assert light is not None
    assert proj.create_group_address("5/5/5", "Redo me") is not None
    assert proj.undo()
    return light


def _redoable(proj: ProjectService) -> bool:
    return proj.redo() and proj.group_addresses[-1].name == "Redo me"


_IN_USE = S.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/3 Light")


@pytest.mark.parametrize("dpt", [None, "1.001"])
def test_the_service_refuses_an_address_in_use(
    proj: ProjectService, dpt: str | None
) -> None:
    light = _with_undone_step(proj)
    before = _state(proj)
    with pytest.raises(GroupAddressInUseError) as raised:
        proj.create_group_address("1/1/3", "Blind", dpt)
    assert raised.value.group_address_id == light
    assert _state(proj) == before
    assert _redoable(proj)
    # Without an address, the next free one; by its value, the one there is.
    assert proj.create_group_address(None, "Free") is not None
    assert proj.create_group_address_value(0x0903) == light


def test_the_plus_of_a_group_object_refuses_an_address_in_use(
    proj: ProjectService,
) -> None:
    _with_undone_step(proj)
    before = _state(proj)
    plugin, told = _telling(proj)
    device, co = proj.devices[0], _objects(proj)[0]
    create = plugin._create_and_link_ga  # pyright: ignore[reportPrivateUsage]
    assert create(device, co, "1/1/3", "Blind") == _IN_USE
    assert told == [_IN_USE]
    assert _state(proj) == before
    assert _redoable(proj)
    # So does an address that does not exist, which was only logged before.
    assert create(device, co, "32/0/1", "Blind") == S.GA_RENUMBER_FAILED
    assert told == [_IN_USE, S.GA_RENUMBER_FAILED]
    # A free one is created and linked.
    assert create(device, co, "1/1/4", "Blind") is None
    assert len(told) == 2
    assert co.db_id is not None
    assert len(proj.get_links_for_com_object(co.db_id)) == 1


def test_create_group_addresses_refuses_a_start_address_that_runs_into_one_in_use(
    proj: ProjectService,
) -> None:
    _with_undone_step(proj)
    before = _state(proj)
    plugin, told = _telling(proj)
    device, objects = proj.devices[0], _objects(proj)[:3]
    create = plugin._create_gas_or_tell  # pyright: ignore[reportPrivateUsage]
    # 1/1/1 and 1/1/2 are free, 1/1/3 is not: none is created.
    assert create(device, objects, "1/1/1", "{object}") == _IN_USE
    assert told == [_IN_USE]
    assert _state(proj) == before
    assert _redoable(proj)
    assert create(device, objects[:2], "1/1/1", "{object}") is None
    assert len(told) == 1
    assert {"1/1/1", "1/1/2"} < {ga.address for ga in proj.group_addresses}


def test_the_mass_linker_names_the_pair_whose_address_is_in_use(
    proj: ProjectService,
) -> None:
    light = _with_undone_step(proj)
    first, second, third, *_ = _objects(proj)
    count, errors = _plugin(proj).mass_link_objects(
        [(first, second, "1/1/3", "Taken"), (first, third, "1/1/4", "Free")]
    )
    assert count == 1
    assert errors == [
        f"Taken: group address 1/1/3 is already in use by 'Light' (id {light})"
    ]
    assert [(ga.address, ga.name) for ga in proj.group_addresses] == [
        ("1/1/3", "Light"),
        ("1/1/4", "Free"),
    ]
    assert second.db_id is not None
    assert proj.get_links_for_com_object(second.db_id) == []


def test_a_copied_group_takes_the_address_of_a_duplicate_once(
    proj: ProjectService,
) -> None:
    """A project may hold duplicates; its groups can still be copied."""
    light = proj.create_group_address("1/1/1", "Light")
    second = proj.create_group_address("1/1/2", "Light twice")
    assert light is not None and second is not None
    assert proj.create_group_address("2/0/1", "Other") is not None
    make_duplicate(proj, second, light)
    main_1, main_2 = proj.get_group_range_tree()
    proj.paste(
        "group_range",
        [main_1.children[0].id],
        PasteTarget("group_range", main_2.id),
        PasteOptions(),
    )
    assert [(ga.address, ga.name) for ga in proj.group_addresses] == [
        ("1/1/1", "Light"),
        ("1/1/1", "Light twice"),
        ("2/0/1", "Other"),
        ("2/1/1", "Light"),
    ]


def _in_range(proj: ProjectService, range_id: int | None, value: int, name: str) -> int:
    assert range_id is not None
    ga_id = proj.create_group_address_in(range_id, value, name)
    assert ga_id is not None
    return ga_id


def _planned_and_copied(
    proj: ProjectService, options: ExtendedCopyOptions, ids: list[int], made: int = 1
) -> list[tuple[str, str]]:
    """The group addresses Extended Copy shows before it copies; the copies are the same."""
    plugin = _plugin(proj)
    before = {ga.id for ga in proj.group_addresses}
    preview, errors = plugin.tools_extended_copy_preview(ids, options)
    assert errors == [] and preview is not None
    assert plugin.tools_extended_copy(ids, options) == (made, [])
    copies = sorted(
        (ga.address, ga.name) for ga in proj.group_addresses if ga.id not in before
    )
    planned = [(g["address"], g["name"]) for g in preview["group_addresses"]]
    assert sorted(planned) == copies
    return copies


def test_extended_copy_of_a_free_range_avoids_addresses_in_use(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.FREE)
    try:
        parent = proj.create_free_group_range(None, "Parent", 1, 1000)
        _in_range(proj, parent, 21, "Own")
        child = proj.create_free_group_range(parent, "Child", 100, 149)
        assert child is not None
        _in_range(proj, child, 120, "Source")
        # The copy goes to 1-50, where 21 is in use: the first free address instead.
        options = ExtendedCopyOptions(source=SourceKind.GROUP_RANGES, target_id=parent)
        assert _planned_and_copied(proj, options, [child]) == [("1", "Source")]
    finally:
        proj.close()


def test_extended_copy_of_a_free_range_with_duplicates(tmp_path: Path) -> None:
    proj = _project(tmp_path, GroupAddressStyle.FREE)
    try:
        parent = proj.create_free_group_range(None, "Parent", 100, 199)
        assert parent is not None
        child = proj.create_free_group_range(parent, "Child", 100, 115)
        first = _in_range(proj, child, 110, "One")
        second = _in_range(proj, parent, 150, "Two")
        make_duplicate(proj, second, first)
        # The second one cannot have the same place again, nor one in the range inside.
        assert _planned_and_copied(
            proj, ExtendedCopyOptions(source=SourceKind.GROUP_RANGES), [parent]
        ) == [("210", "One"), ("216", "Two")]
    finally:
        proj.close()


@pytest.mark.parametrize("option", [AddressOption.FILL_UP, AddressOption.OFFSET])
def test_extended_copy_into_groups_that_overlap(
    proj: ProjectService, option: AddressOption
) -> None:
    """A group address directly in a main group has its place among those of the middle groups."""
    inner = proj.create_group_address("1/0/2", "Inner")
    direct = proj.create_group_address("1/0/1", "Direct")
    assert inner is not None and direct is not None
    (main,) = proj.get_group_range_tree()
    put_directly_into(proj, direct, main.id)
    (main,) = proj.get_group_range_tree()
    assert [ga.id for ga in main.group_addresses] == [direct]
    first, second, *_ = _objects(proj)
    for co, ga_id in ((first, direct), (second, inner)):
        assert co.db_id is not None
        proj.link_com_object_to_ga(co.db_id, ga_id, is_sending=True)
    options = ExtendedCopyOptions(
        count=2,
        associations=General.CREATE,
        group_addresses=PageOptions(General.CREATE, option, 1),
    )
    copies = _planned_and_copied(proj, options, [proj.devices[0].node_id], made=2)
    addresses = [address for address, _name in copies]
    assert len(addresses) == len(set(addresses)) == 4


@pytest.mark.parametrize("start", ["1/1/300", "-5", "0/0/0", "no address"])
def test_create_group_addresses_refuses_an_invalid_start_address(
    proj: ProjectService, start: str
) -> None:
    _with_undone_step(proj)
    before = _state(proj)
    plugin, told = _telling(proj)
    device, objects = proj.devices[0], _objects(proj)[:3]
    create = plugin._create_gas_or_tell  # pyright: ignore[reportPrivateUsage]
    allowed = GUI_S.RANGE_ALLOWED.format(
        field=GUI_S.ML_START_ADDRESS, low="0/0/1", high="31/7/255"
    )
    # With a text the dialog stays open, with what was typed.
    assert create(device, objects, start, "{object}") == allowed
    assert told == [allowed]
    with pytest.raises(ValueError):
        plugin.auto_create_gas(device, objects, start)
    assert _state(proj) == before
    assert _redoable(proj)
    # Without one, the next free addresses.
    assert create(device, objects, "", "{object}") is None
    assert told == [allowed]
