"""project_list_devices names the product of each device and finds devices by it."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from sqlalchemy import event

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.device_resolution_support import (
    _project_with_device,
)

_DIMMER = ("Dimming Actuator", "AKD-0201.02", "MDT technologies")


def _add(
    project: ProjectService, octet: int, name: str, product: tuple[str, str, str]
) -> int:
    """A device whose product data is missing."""
    svc, pid = project._svc, project._pid
    assert pid is not None
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0]
    device = svc.add_device(
        pid,
        segment.id,
        "M-1_H-1_P-1",
        address=octet,
        name=name,
        product_name=product[0],
        order_number=product[1],
        manufacturer_name=product[2],
    )
    project._bump()
    return device


@pytest.fixture
async def opened(tmp_path: Path) -> AsyncIterator[tuple[Client[Any], ProjectService]]:
    """A project with the device Button, whose product data is there, and three without."""
    path, node_id, _ = _project_with_device(tmp_path)
    db = sqlite3.connect(path)
    with db:
        db.execute(
            "UPDATE devices SET order_number = '5192 KRM', manufacturer_name = 'JUNG',"
            " product_name = 'Push Button' WHERE id = ?",
            (node_id,),
        )
    db.close()
    mcp, project = _build(tmp_path)
    project.open(path)
    _add(project, 100, "Hall", _DIMMER)
    _add(project, 101, "Kitchen", ("Dimming Actuator", "AKD-0401.02", _DIMMER[2]))
    _add(project, 102, "Unknown", ("", "", ""))
    hall = next(d for d in project.unloaded_devices if d.name == "Hall")
    project.set_device_description(hall.node_id, "", "Main board")
    async with Client(mcp) as client:
        yield client, project
    project.close()


async def test_the_list_names_the_product(
    opened: tuple[Client[Any], ProjectService],
) -> None:
    client, _project = opened
    items = (await _data(client, "project_list_devices"))["items"]
    named = {
        d["name"]: (d["product_name"], d["order_number"], d["manufacturer_name"])
        for d in items
    }
    assert named == {
        "Button": ("Push Button", "5192 KRM", "JUNG"),
        "Hall": _DIMMER,
        "Kitchen": ("Dimming Actuator", "AKD-0401.02", _DIMMER[2]),
        "Unknown": ("", "", ""),
    }
    missing = {d["name"] for d in items if d["product_data_missing"]}
    assert missing == {"Hall", "Kitchen", "Unknown"}
    # The same texts as those of the device itself.
    for item in items:
        device = await _data(client, "project_get_device", node_id=item["node_id"])
        assert {key: device[key] for key in item} == item


@pytest.mark.parametrize(
    ("asked", "names"),
    [
        ({"search": "AKD-0201.02"}, ["Hall"]),
        ({"search": "akd"}, ["Hall", "Kitchen"]),
        ({"search": "mdt 0401 dimming"}, ["Kitchen"]),
        ({"search": "BOARD hall mdt"}, ["Hall"]),
        ({"search": "jung"}, ["Button"]),
        ({"search": "krm push 5192"}, ["Button"]),
        ({"search": "1.1.102"}, ["Unknown"]),
        ({"search": "jung akd"}, []),
        ({"search": "akd", "name_contains": "kit"}, ["Kitchen"]),
        # Names only, as before.
        ({"name_contains": "akd"}, []),
        ({"search": "  "}, ["Button", "Hall", "Kitchen", "Unknown"]),
    ],
)
async def test_search(
    opened: tuple[Client[Any], ProjectService],
    asked: dict[str, str],
    names: list[str],
) -> None:
    client, _project = opened
    listed = await _data(client, "project_list_devices", **asked)
    assert [d["name"] for d in listed["items"]] == names
    assert listed["count"] == len(names)


async def test_a_device_without_product_data_is_found_by_its_new_texts(
    opened: tuple[Client[Any], ProjectService],
) -> None:
    client, project = opened

    async def found(text: str) -> list[str]:
        listed = await _data(client, "project_list_devices", search=text)
        return [d["name"] for d in listed["items"]]

    hall = next(d.node_id for d in project.unloaded_devices if d.name == "Hall")
    assert await found("board") == ["Hall"]
    project.set_device_text(hall, name="Stairs", description="Cellar")
    assert await found("board") == [] == await found("hall")
    assert await found("akd stairs cellar") == ["Stairs"]
    assert project.undo()
    assert await found("board") == ["Hall"] and await found("stairs") == []


async def test_the_search_goes_with_pending_downloads(
    opened: tuple[Client[Any], ProjectService],
) -> None:
    client, project = opened
    hall = next(d for d in project.unloaded_devices if d.name == "Hall")
    project.set_device_commissioning(
        hall.node_id,
        individual_address_loaded=True,
        application_program_loaded=True,
        parameters_loaded=True,
        communication_part_loaded=True,
        medium_config_loaded=True,
    )
    listed = await _data(
        client, "project_list_devices", search="akd", download_pending_only=True
    )
    assert [d["name"] for d in listed["items"]] == ["Kitchen"]


async def test_the_products_of_all_devices_are_read_in_one_query(
    opened: tuple[Client[Any], ProjectService],
) -> None:
    client, project = opened
    svc, pid = project._svc, project._pid
    assert pid is not None
    statements: list[str] = []

    def executed(*args: object) -> None:
        statements.append(str(args[2]))

    async def queries() -> int:
        assert project.devices and project.unloaded_devices
        project.pending_downloads()
        statements.clear()
        await _data(client, "project_list_devices", search="akd")
        return len(statements)

    engine = svc._state(pid).session.get_bind()
    event.listen(engine, "before_cursor_execute", executed)
    try:
        few = await queries()
        for octet in range(110, 130):
            _add(project, octet, f"Lamp {octet}", _DIMMER)
        assert await queries() == few <= 1
        # Nothing is read again until the project changes.
        await _data(client, "project_list_devices", search="mdt")
        assert len(statements) == few
    finally:
        event.remove(engine, "before_cursor_execute", executed)
