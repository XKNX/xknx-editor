"""Extended Copy (Tools, #447): the copies are named as the preview shows them, and with "Create
Group Addresses for Each Copy" each copy links new group addresses of its own beside the ones the
source links, renamed the same way; objects the source does not link get none."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.paste import PasteError
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


def _source(proj: ProjectService) -> Any:
    device = proj.devices[0]
    proj.set_device_name(device.node_id, device.name, "+UV1-DA3 Dimmer")
    device = proj.find_device_by_node_id(device.node_id)
    assert device is not None
    return device


def _objects(device: Any) -> list[Any]:
    return [co for co in device.get_visible_com_objects() if co.db_id is not None]


def _links(proj: ProjectService, device: Any) -> dict[int, list[str]]:
    """The group addresses each object of ``device`` links, by object number."""
    names = {g.id: f"{g.address} {g.name}" for g in proj.group_addresses}
    return {
        co.number: [
            names[link.group_address_id]
            for link in proj.get_links_for_com_object(co.db_id)
        ]
        for co in _objects(device)
        if proj.get_links_for_com_object(co.db_id)
    }


def _copies(proj: ProjectService, before: set[int]) -> list[Any]:
    return sorted(
        (d for d in proj.devices if d.node_id not in before), key=lambda d: d.node_id
    )


def test_the_copy_is_named_as_the_preview_and_links_nothing(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first = _objects(source)[0]
    ga = proj.create_group_address("1/1/10", "DA3 Switch")
    assert ga is not None
    proj.link_com_object_to_ga(first.db_id, ga, is_sending=True)
    before = {d.node_id for d in proj.devices}

    created, errors = _plugin(proj).tools_extended_copy(
        source.node_id, 1, "DA3", "DA4", False
    )

    assert (created, errors) == (1, [])
    (copy,) = _copies(proj, before)
    assert copy.name == "+UV1-DA4 Dimmer"
    assert _links(proj, copy) == {}
    # In the source's line, at a device number of its own.
    line = source.individual_address.rsplit(".", 1)[0]
    assert copy.individual_address.rsplit(".", 1)[0] == line
    assert copy.individual_address != source.individual_address


def test_each_copy_gets_new_group_addresses_beside_the_sources(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first, second, *_ = _objects(source)
    switch = proj.create_group_address("1/1/10", "DA3 Switch", dpt="1.001")
    central = proj.create_group_address("0/0/1", "All Off")
    assert switch is not None and central is not None
    proj.set_group_address_central(central, True)
    proj.link_com_object_to_ga(first.db_id, switch, is_sending=True)
    proj.link_com_object_to_ga(second.db_id, central, is_sending=True)
    before = {d.node_id for d in proj.devices}
    gas_before = {g.id for g in proj.group_addresses}

    created, errors = _plugin(proj).tools_extended_copy(
        source.node_id, 2, "DA3", "DA4", True
    )

    assert (created, errors) == (2, [])
    copies = _copies(proj, before)
    assert [c.name for c in copies] == ["+UV1-DA4 Dimmer", "+UV1-DA4 Dimmer"]
    new = [g for g in proj.group_addresses if g.id not in gas_before]
    # One new group address per copy for the switching one, in its middle group 1/1 at the
    # lowest free addresses, renamed and with its datapoint type; none for the central one,
    # and no new main group.
    assert sorted((g.address, g.name) for g in new) == [
        ("1/1/0", "DA4 Switch"),
        ("1/1/1", "DA4 Switch"),
    ]
    assert all(g.datapoint_type == "DPST-1-1" for g in new)
    assert [_links(proj, c) for c in copies] == [
        {first.number: ["1/1/0 DA4 Switch"], second.number: ["0/0/1 All Off"]},
        {first.number: ["1/1/1 DA4 Switch"], second.number: ["0/0/1 All Off"]},
    ]
    # The source keeps its own links.
    assert _links(proj, source) == {
        first.number: ["1/1/10 DA3 Switch"],
        second.number: ["0/0/1 All Off"],
    }

    assert proj.undo()
    assert {d.node_id for d in proj.devices} == before
    assert {g.id for g in proj.group_addresses} == gas_before


def test_a_copy_without_room_for_its_group_addresses_is_refused(
    proj: ProjectService,
) -> None:
    source = _source(proj)
    first = _objects(source)[0]
    # A middle group whose every address is taken.
    for sub in range(256):
        assert proj.create_group_address(f"2/3/{sub}", f"Taken {sub}") is not None
    taken = next(g.id for g in proj.group_addresses if g.address == "2/3/7")
    proj.link_com_object_to_ga(first.db_id, taken, is_sending=True)
    before = {d.node_id for d in proj.devices}

    with pytest.raises(PasteError):
        proj.extended_copy(source.node_id, 1, str, new_group_addresses=True)
    assert {d.node_id for d in proj.devices} == before
