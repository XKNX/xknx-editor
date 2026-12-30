"""The group objects linked with a group address and with a building function."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.bus_diagram.flow import project_hubs
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _lose_product,
    _two_lines,
)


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
