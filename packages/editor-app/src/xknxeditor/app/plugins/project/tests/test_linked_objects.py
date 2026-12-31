"""The group objects linked with a group address and with a building function."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.dpt import DPT_UNKNOWN
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.bus_diagram.flow import project_hubs
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _lose_product,
    _two_lines,
    _TwoLines,
)

# pyright: reportPrivateUsage=false


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    _, project, _ = _project_with_device(tmp_path)
    yield project
    project.close()


def _made(value: int | None) -> int:
    assert value is not None
    return value


def _object(project: ProjectService, number: int) -> int:
    objects = project.devices[0].com_objects
    return _made(next(co.db_id for co in objects if co.number == number))


def test_a_function_has_the_objects_of_each_address(project: ProjectService) -> None:
    building = project.get_space_tree()[0].id
    light = _made(project.create_function(building, "FT-1", "Light"))
    assert project.function_group_objects(light) == ()
    switch = _made(project.create_group_address("1/0/8", "Switch"))
    empty = _made(project.create_group_address("1/0/9", "State"))
    project.add_function_group_address(light, switch, "SwitchOnOff")
    project.add_function_group_address(light, empty)
    # Linked in another order than their numbers.
    project.link_com_object_to_ga(_object(project, 254), switch)
    project.link_com_object_to_ga(_object(project, 253), switch)

    first, second = project.function_group_objects(light) or ()
    assert (first.address, first.name, first.role) == (
        "1/0/8",
        "Switch",
        "SwitchOnOff",
    )
    assert (second.address, second.role, second.objects) == ("1/0/9", "", ())
    device = project.devices[0]
    assert [o.number for o in first.objects] == [253, 254]
    by_number = {co.number: co for co in device.com_objects}
    for linked in first.objects:
        assert linked.number is not None
        assert linked.name == com_object_display_name(by_number[linked.number])
        assert (linked.node_id, linked.device_name) == (device.node_id, "Button")
        assert linked.device_text == "1.1.1  Button"
        assert linked.loaded
    assert project.linked_group_objects(switch) == first.objects
    assert project.function_group_objects(light + 100) is None


def test_the_sending_address_of_an_input_does_not_make_it_send(
    project: ProjectService,
) -> None:
    address = _made(project.create_group_address("1/0/8", "Switch"))
    # 254 only takes values: it has no Transmit flag. 253 sends, and takes updates.
    for number in (253, 254):
        project.link_com_object_to_ga(_object(project, number), address)

    def directions() -> dict[int | None, tuple[bool, bool]]:
        objects = project.linked_group_objects(address) or ()
        assert all(linked.is_sending for linked in objects)
        found = {o.com_object_id: (o.sends, o.receives) for o in objects}
        # The same as in the Bus Diagram, which leaves out what does neither.
        drawn = {
            com_object: (sends, receives)
            for hub in project_hubs(project)
            for member in hub.members
            for com_object, sends, receives in member.objects
        }
        assert {k: v for k, v in found.items() if any(v)} == drawn
        return {o.number: (o.sends, o.receives) for o in objects}

    assert directions() == {253: (True, True), 254: (False, True)}
    device = project.devices[0]
    sender = next(co for co in device.com_objects if co.number == 253)
    project.set_flag(device, sender.id, "update", False)
    assert directions()[253] == (True, False)
    project.set_flag(device, sender.id, "communication", False)
    assert directions()[253] == (False, False)


def test_the_objects_follow_the_links_and_are_read_once(
    project: ProjectService, tmp_path: Path
) -> None:
    address = _made(project.create_group_address("1/0/8", "Switch"))

    def count() -> int:
        return len(project.linked_group_objects(address) or ())

    assert count() == 0
    link = _made(project.link_com_object_to_ga(_object(project, 253), address))
    assert count() == 1
    assert project.linked_group_objects(address) is project.linked_group_objects(
        address
    )
    project.remove_links([link])
    assert count() == 0
    project.undo()
    assert count() == 1
    project.new(tmp_path / "other.xknx")
    assert count() == 0


def test_the_links_are_read_once_for_all_addresses(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    addresses = [
        _made(project.create_group_address(f"1/0/{n}", "Switch")) for n in range(1, 6)
    ]
    reads: list[int] = []
    links = ProjectService.device_links

    def device_links(self: ProjectService) -> object:
        reads.append(self.revision)
        return links(self)

    monkeypatch.setattr(ProjectService, "device_links", device_links)
    for _ in range(3):
        for address in addresses:
            project.linked_group_objects(address)
    assert len(reads) == 1
    project.link_com_object_to_ga(_object(project, 253), addresses[0])
    reads.clear()
    assert len(project.linked_group_objects(addresses[0]) or ()) == 1
    assert project.linked_group_objects(addresses[1]) == ()
    assert len(reads) == 1


def test_a_device_without_product_data_is_named(tmp_path: Path) -> None:
    lines = _two_lines(tmp_path)
    _lose_product(lines.path, lines.inside)
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(lines.path)
    shared = next(ga.id for ga in project.group_addresses if ga.address == "1/0/1")
    # It is last, though its address is the lower one.
    known, unknown = project.linked_group_objects(shared) or ()
    assert (known.node_id, known.loaded) == (lines.outside, True)
    assert (unknown.node_id, unknown.loaded) == (lines.inside, False)
    assert unknown.device_text == "1.1.5  Device 5"
    assert (unknown.number, unknown.name) == (None, "")
    project.close()


def test_nothing_is_told_while_another_thread_holds_the_project(
    project: ProjectService,
) -> None:
    address = _made(project.create_group_address("1/0/8", "Switch"))
    found: list[object] = []
    with project.io_lock:
        thread = threading.Thread(
            target=lambda: found.append(project.linked_group_objects(address))
        )
        thread.start()
        thread.join()
    assert found == [None]
    assert project.linked_group_objects(address) == ()


def _set_type(project: ProjectService, number: int, token: str) -> None:
    device = project.devices[0]
    com_object = next(co for co in device.com_objects if co.number == number)
    project.set_com_object_datapoint_type(device, com_object.id, token)


def test_the_type_of_a_value_is_that_of_the_address_else_of_all_its_objects(
    project: ProjectService,
) -> None:
    address = _made(project.create_group_address("1/0/8", "Temperature"))
    assert project.value_types() == {}  # neither has one
    for number in (253, 254):
        _set_type(project, number, "DPST-9-1")
        project.link_com_object_to_ga(_object(project, number), address)
    # A link can give the address the type of its object: here it has none.
    project.set_group_address_dpt(address, None)
    assert project.value_types() == {address: ValueType("DPST-9-1", from_objects=True)}

    _set_type(project, 254, "DPST-9-4")  # another subtype
    assert project.value_types() == {}
    _set_type(project, 254, "DPT-9")  # only a main type
    assert project.value_types() == {}
    _set_type(project, 253, "DPT-9")  # also when all have the same one
    assert project.value_types() == {}
    for number in (253, 254):
        _set_type(project, number, "DPST-9-4")
    assert project.value_types() == {address: ValueType("DPST-9-4", from_objects=True)}

    project.set_group_address_dpt(address, "DPST-7-1")
    assert project.value_types() == {address: ValueType("DPST-7-1")}
    project.undo()
    assert project.value_types()[address].from_objects


def test_the_addresses_whose_objects_have_different_types(
    project: ProjectService,
) -> None:
    address = _made(project.create_group_address("1/0/8", "Temperature"))
    assert project.addresses_with_differing_objects() == frozenset()
    for number in (253, 254):
        _set_type(project, number, "DPST-9-1")
        project.link_com_object_to_ga(_object(project, number), address)
    project.set_group_address_dpt(address, None)
    for token, differs in (
        ("DPST-9-1", False),
        ("DPST-9-4", True),  # another subtype
        ("DPST-7-1", True),  # another main type with the same subtype
        ("DPT-7", True),
        ("DPT-9", False),  # it may be the same one
    ):
        _set_type(project, 254, token)
        expected = {address} if differs else set[int]()
        assert project.addresses_with_differing_objects() == expected, token

    _set_type(project, 254, "DPST-7-1")
    project.set_group_address_dpt(address, "DPST-9-1")
    assert project.addresses_with_differing_objects() == frozenset()
    project.undo()
    assert project.addresses_with_differing_objects() == {address}
    # An object whose type is not known differs from none.
    (_device, unknown) = project._objects_by_id()[_object(project, 254)]
    unknown.dpt = DPT_UNKNOWN
    project._bump(structural=False)
    assert project.addresses_with_differing_objects() == frozenset()


def test_an_object_without_a_type_is_no_agreement(project: ProjectService) -> None:
    address = _made(project.create_group_address("1/0/8", "Temperature"))
    for number in (253, 254):
        _set_type(project, number, "DPST-9-1")
        project.link_com_object_to_ga(_object(project, number), address)
    project.set_group_address_dpt(address, None)
    (_device, unknown) = project._objects_by_id()[_object(project, 254)]
    unknown.dpt = DPT_UNKNOWN
    project._bump(structural=False)
    assert project.value_types() == {}


def test_showing_a_type_leaves_the_project_as_it_is(project: ProjectService) -> None:
    address = _made(project.create_group_address("1/0/8", "Temperature"))
    _set_type(project, 253, "DPST-9-1")
    project.link_com_object_to_ga(_object(project, 253), address)
    project.set_group_address_dpt(address, None)
    before = (project.revision, project.state_key(), len(project.history()))
    types = project.value_types()
    assert types[address].from_objects
    assert project.value_types() is types  # read once, not for each telegram
    assert before == (project.revision, project.state_key(), len(project.history()))
    shown = project.get_group_address(address)
    assert shown is not None and not shown.datapoint_type


def test_a_device_without_product_data_is_no_agreement(tmp_path: Path) -> None:
    lines = _two_lines(tmp_path)
    _lose_product(lines.path, lines.inside)
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(lines.path)
    for ga in project.group_addresses:
        project.set_group_address_dpt(ga.id, None)
    ids = {ga.address: ga.id for ga in project.group_addresses}
    for co in project.devices[-1].com_objects:
        project.set_com_object_datapoint_type(project.devices[-1], co.id, "DPST-9-1")
    # 1/0/1 is linked with both devices, 1/0/3 with the known one, 1/0/2 with the other.
    assert project.value_types() == {
        ids["1/0/3"]: ValueType("DPST-9-1", from_objects=True)
    }
    project.close()


def _ga(project: ProjectService, address: str) -> int:
    return next(g.id for g in project.group_addresses if g.address == address)


@pytest.fixture
def lines(tmp_path: Path) -> _TwoLines:
    return _two_lines(tmp_path)


def _opened(lines: _TwoLines, tmp_path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(lines.path)
    return project


def test_the_linked_devices_come_once_in_the_order_of_their_addresses(
    lines: _TwoLines, tmp_path: Path
) -> None:
    project = _opened(lines, tmp_path)
    shared, inside, outside = (_ga(project, f"1/0/{n}") for n in (1, 2, 3))
    # Several objects of one device on the same group address.
    device = project.find_device_by_node_id(lines.outside)
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    assert project.link_com_object_to_ga(objects[1], shared) is not None

    def nodes(*ga_ids: int) -> list[int]:
        return [d.node_id for d in project.linked_devices(ga_ids) or ()]

    assert nodes(shared) == [lines.inside, lines.outside]
    assert nodes(outside, shared, inside) == [lines.inside, lines.outside]
    assert nodes(outside) == [lines.outside]
    # By the numbers, not as text, and the id does not count.
    project.set_device_individual_address(lines.inside, "1.1.5", "1.1.200")
    project.set_device_individual_address(lines.outside, "1.2.7", "1.1.30")
    assert nodes(shared) == [lines.outside, lines.inside]
    empty = _made(project.create_group_address("1/0/9", "Empty"))
    assert project.linked_devices([empty]) == project.linked_devices([]) == ()
    project.close()


def test_only_the_linked_devices_that_need_a_download(
    lines: _TwoLines, tmp_path: Path
) -> None:
    project = _opened(lines, tmp_path)
    shared, inside = _ga(project, "1/0/1"), _ga(project, "1/0/2")
    both = project.linked_devices([shared]) or ()
    assert [d.pending for d in both] == [(), ()]
    assert project.linked_devices([shared], pending_only=True) == ()
    device = project.find_device_by_node_id(lines.outside)
    assert device is not None
    linked = next(co.db_id for co in device.com_objects if co.db_id is not None)
    assert project.link_com_object_to_ga(linked, inside) is not None
    (pending,) = project.linked_devices([shared], pending_only=True) or ()
    assert pending.node_id == lines.outside
    assert pending.pending == project.pending_downloads()[lines.outside]
    assert len(project.linked_devices([shared]) or ()) == 2
    project.close()


def test_a_linked_device_says_why_it_cannot_be_programmed(
    lines: _TwoLines, tmp_path: Path
) -> None:
    _lose_product(lines.path, lines.inside)
    project = _opened(lines, tmp_path)
    shared = _ga(project, "1/0/1")

    def obstacles() -> dict[int, str | None]:
        found = project.linked_devices([shared]) or ()
        return {d.node_id: d.obstacle for d in found}

    assert obstacles() == {lines.inside: "no_product_data", lines.outside: None}
    project.unlink_device(lines.outside)
    assert obstacles() == {lines.inside: "no_product_data", lines.outside: "no_address"}
    # Without an address it comes last.
    assert list(obstacles()) == [lines.inside, lines.outside]
    project.close()


def test_the_linked_devices_are_not_known_while_the_project_is_busy(
    lines: _TwoLines, tmp_path: Path
) -> None:
    project = _opened(lines, tmp_path)
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with project.io_lock:
            held.set()
            done.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(60)
        assert project.linked_devices([1]) is None
    finally:
        done.set()
        thread.join()
    project.close()
