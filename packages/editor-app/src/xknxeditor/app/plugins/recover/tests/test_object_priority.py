"""The priority a device holds for a group object comes into the project with its flags."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.programming import download_image
from xknxeditor.recover import RecoveredDevice, RecoveredParameters
from xknxeditor.recover.tables_decode import (
    DecodedLink,
    decode_group_object_table_b,
)

# The group object table of the device (System B): its relative segment, the object count in 2
# octets, then 2 octets per object from number 1 on, the flag byte first.
_OBJECT_TABLE = 2
_ADDRESS = "1.1.50"
_GROUP_ADDRESS = 0x0A03


def _table(proj: ProjectService, device: Device) -> bytes:
    """The group object table a download of ``device`` writes."""
    image = download_image(device, proj.group_communication_for(device))
    return image.relative_segments[_OBJECT_TABLE].data


@pytest.fixture
def source(tmp_path: Path):
    """A project with a device and one of its group objects, linked to a group address."""
    _, proj, _ = _project_with_device(tmp_path)
    (device,) = proj.devices
    co = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
    assert co.priority == "Low" and co.db_id is not None
    ga = proj.create_group_address_value(_GROUP_ADDRESS)
    assert ga is not None
    proj.link_com_object_to_ga(co.db_id, ga, True)
    (device,) = proj.devices
    yield proj, device, co.number
    proj.close()


def _with_priority(table: bytes, number: int, bits: int) -> bytes:
    changed = bytearray(table)
    changed[2 * number] = changed[2 * number] & ~0x03 | bits
    return bytes(changed)


def _recover(proj: ProjectService, device: Device, table: bytes, number: int) -> Device:
    """The device added to the project from one of the same product that holds ``table``."""
    assert device.app is not None
    (product,) = proj._catalog.get_products()  # pyright: ignore[reportPrivateUsage]
    entry = RecoverEntry(
        address=_ADDRESS,
        mask_version=0x07B0,
        application=device.app,
        product_ref_id=product.product_ref_id,
        hardware2program_ref_id=product.hardware2program_ref_id,
        recovered=RecoveredDevice(
            address=_ADDRESS,
            application_id=device.app.id,
            device_address=0x1132,
            group_addresses=[_GROUP_ADDRESS],
            links=[DecodedLink(_GROUP_ADDRESS, number, True)],
            group_objects=decode_group_object_table_b(table),
            parameters=RecoveredParameters(values={}, unknown=[]),
        ),
    )
    catalog = proj._catalog  # pyright: ignore[reportPrivateUsage]
    service = RecoverService(cast(Any, SimpleNamespace(project=proj, catalog=catalog)))
    assert service._add_recovered(entry), entry.error  # pyright: ignore[reportPrivateUsage]
    recovered = proj.find_device_by_address(_ADDRESS)
    assert recovered is not None
    return recovered


def _object(device: Device, number: int) -> ComObject:
    return next(c for c in device.get_visible_com_objects() if c.number == number)


def _stored_priorities(proj: ProjectService, device: Device) -> set[str | None]:
    """The priorities the project file has for the group objects of ``device``."""
    row = next(
        r
        for r in proj._svc.devices(proj._pid)  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        if r.id == device.node_id
    )
    return {co.priority for co in row.com_objects}


@pytest.mark.parametrize(("priority", "bits"), [("High", 1), ("Alert", 2)])
def test_the_priority_read_off_the_device_is_shown_and_downloaded(
    source, priority: str, bits: int
) -> None:
    proj, device, number = source
    held = _with_priority(_table(proj, device), number, bits)

    recovered = _recover(proj, device, held, number)

    assert _object(recovered, number).priority == priority
    # The next download leaves the device's group object table as it was read.
    assert _table(proj, recovered) == held


def test_the_priority_is_in_the_undo_step_of_the_device(source, tmp_path: Path) -> None:
    proj, device, number = source
    held = _with_priority(_table(proj, device), number, 2)
    cursor = proj.cursor
    _recover(proj, device, held, number)

    assert proj.undo()
    assert proj.cursor == cursor
    assert proj.find_device_by_address(_ADDRESS) is None

    assert proj.redo()
    proj.close()
    proj.open(tmp_path / "p.xknx")
    recovered = proj.find_device_by_address(_ADDRESS)
    assert recovered is not None
    assert _object(recovered, number).priority == "Alert"


def test_the_products_priority_is_not_stored_for_the_device(source) -> None:
    proj, device, number = source
    recovered = _recover(proj, device, _table(proj, device), number)
    assert _object(recovered, number).priority == "Low"
    assert _stored_priorities(proj, recovered) == {None}


def test_a_system_priority_keeps_the_products(source) -> None:
    # A project knows only Low, High and Alert; the device is added all the same.
    proj, device, number = source
    held = _with_priority(_table(proj, device), number, 0)
    assert decode_group_object_table_b(held)[number].priority == "System"
    recovered = _recover(proj, device, held, number)
    assert _object(recovered, number).priority == "Low"
    assert _stored_priorities(proj, recovered) == {None}
