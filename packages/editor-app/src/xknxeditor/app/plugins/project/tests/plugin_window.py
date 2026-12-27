# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService


def links(project: ProjectService, node_id: int) -> list[tuple[str, str, bool]]:
    """(group object, group address, sending) of each link of the device."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    found: list[tuple[str, str, bool]] = []
    for co in device.com_objects:
        for link in project.get_links_for_com_object(co.db_id or 0):
            group = project.get_group_address(link.group_address_id)
            assert group is not None
            found.append((co.id, group.address, link.is_sending))
    return sorted(found)


def link_all(project: ProjectService, node_id: int, middle: int = 1) -> int:
    """Link each group object of the device to a group address of its own; how many."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    objects = sorted(device.com_objects, key=lambda co: co.id)
    for n, co in enumerate(objects, 1):
        assert co.db_id is not None
        group = project.create_group_address(f"3/{middle}/{n}", f"Group {n}")
        assert group is not None
        assert project.link_com_object_to_ga(co.db_id, group, is_sending=True)
    return len(objects)


def outcome(project: ProjectService, node_id: int) -> dict[str, Any]:
    """What the project keeps of the device: its plug-in data, group objects and links, and
    what the window shows of them."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    mapping = project.plugin_mapping(device)
    return {
        "data": {entry.name: bytes(entry.data or b"") for entry in device.binary_data},
        "shown": {
            p.ref_id: p.value
            for section in (project.plugin_sections(device, mapping) if mapping else [])
            for p in section.parameters
        },
        "objects": sorted((co.id, co.object_size) for co in device.com_objects),
        "links": links(project, node_id),
        "addresses": sorted(ga.address for ga in project.group_addresses),
    }


def undone(
    project: ProjectService, node_id: int, change: Callable[[], object], steps: int = 1
) -> dict[str, Any]:
    """Make ``change``, which has to be ``steps`` undo steps that take back all of it; what
    the project kept of the device after it."""
    before, history = outcome(project, node_id), len(project.history())
    change()
    after = outcome(project, node_id)
    assert len(project.history()) == history + steps
    for _ in range(steps):
        assert project.undo()
    assert outcome(project, node_id) == before
    for _ in range(steps):
        assert project.redo()
    assert outcome(project, node_id) == after
    return after
