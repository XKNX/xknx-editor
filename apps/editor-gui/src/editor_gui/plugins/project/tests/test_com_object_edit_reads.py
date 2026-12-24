"""An edit of one group object reads that object, not every device of the project (#922)."""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable, Iterator
from dataclasses import astuple
from pathlib import Path

import pytest
from sqlalchemy import event

from editor_gui.device import ComObject, Device
from editor_gui.plugins.catalog.tests.test_delete_product import (
    _APP_ID,
    _project_with_device,
)
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.proj.models import ComObject as ComObjectRow
from xknxeditor.proj.models import Device as DeviceRow

Edit = Callable[[ProjectService, Device, str], None]

_EDITS: dict[str, Edit] = {
    "priority": lambda proj, dev, ref: proj.set_com_object_priority(dev, ref, "High"),
    "clear priority": lambda proj, dev, ref: proj.set_com_object_priority(
        dev, ref, None
    ),
    "flag": lambda proj, dev, ref: proj.set_flag(dev, ref, "read", True),
    "datapoint type": lambda proj, dev, ref: proj.set_com_object_datapoint_type(
        dev, ref, "5.001"
    ),
    "clear datapoint type": lambda proj, dev, ref: proj.set_com_object_datapoint_type(
        dev, ref, None
    ),
}


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, project, _ = _project_with_device(tmp_path)
    yield project
    project.close()


def _add_devices(proj: ProjectService, count: int) -> None:
    (product,) = proj._catalog.get_products()
    app = proj._catalog.get_application(_APP_ID)
    assert app is not None
    for _ in range(count):
        assert proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, "Button", app
        )


def _object(proj: ProjectService) -> tuple[Device, ComObject]:
    """The last device and its first group object with a row, as they are now. A search through
    the devices would come to it last."""
    device = max(proj.devices, key=lambda d: d.node_id)
    return device, next(co for co in device.com_objects if co.db_id is not None)


def _prepare(proj: ProjectService, name: str) -> None:
    """Give the object the value a clearing edit takes away."""
    if name.startswith("clear "):
        _EDITS[name.removeprefix("clear ")](proj, *_ids(proj))


def _ids(proj: ProjectService) -> tuple[Device, str]:
    device, co = _object(proj)
    return device, co.id


def _shown(proj: ProjectService) -> tuple[object, ...]:
    """What the edits change: the object as shown and its overrides in the device."""
    device, co = _object(proj)
    return (
        co.priority,
        astuple(co.flags),
        co.dpt,
        co.datapoint_type_override,
        [ref for ref in device.com_object_instance_refs if ref.ref_id == co.id],
    )


def _other_objects(proj: ProjectService) -> list[tuple[object, ...]]:
    changed, _ = _object(proj)
    return [
        (co.id, co.priority, astuple(co.flags), co.dpt)
        for device in proj.devices
        if device.node_id != changed.node_id
        for co in device.com_objects
    ]


def _wait_for_product_data(proj: ProjectService) -> None:
    """Let the background sync of the product data end and store what it read. A clearing edit asks
    for a sync: that takes two statements, but none while the sync of an earlier edit runs."""
    while proj._product_running or proj._product_results or proj._product_again:
        for thread in threading.enumerate():
            if thread.name == "product-data":
                thread.join()
        proj.take_product_data()


def _statements(proj: ProjectService, edit: Edit) -> int:
    statements = 0

    def count(*_args: object) -> None:
        nonlocal statements
        statements += 1

    device, ref = _ids(proj)
    _wait_for_product_data(proj)
    assert proj.pid is not None
    engine = proj._svc._state(proj.pid).engine
    # The session reads a row nobody uses again once it was collected. Only before the edit, so
    # that the count is always the same.
    gc.collect()
    gc.disable()
    event.listen(engine, "before_cursor_execute", count)
    try:
        edit(proj, device, ref)
    finally:
        event.remove(engine, "before_cursor_execute", count)
        gc.enable()
    return statements


@pytest.mark.parametrize("name", _EDITS)
def test_the_statements_do_not_grow_with_the_devices(
    proj: ProjectService, name: str
) -> None:
    _prepare(proj, name)
    steps = len(proj.history())
    few = _statements(proj, _EDITS[name])
    assert len(proj.history()) == steps + 1
    assert proj.undo()

    _add_devices(proj, 12)
    assert len(proj.devices) == 13
    _prepare(proj, name)
    steps = len(proj.history())
    assert _statements(proj, _EDITS[name]) == few > 0
    assert len(proj.history()) == steps + 1


@pytest.mark.parametrize("name", _EDITS)
def test_an_edit_shows_what_is_stored_with_undo_and_redo(
    proj: ProjectService, tmp_path: Path, name: str
) -> None:
    _add_devices(proj, 2)
    _prepare(proj, name)
    before = _shown(proj)
    others = _other_objects(proj)

    _EDITS[name](proj, *_ids(proj))
    after = _shown(proj)
    assert after != before

    assert proj.undo()
    assert _shown(proj) == before
    assert proj.redo()
    assert _shown(proj) == after

    # The device built from the file is the one changed in place.
    proj.close()
    proj.open(tmp_path / "p.xknx")
    assert _shown(proj) == after
    assert _other_objects(proj) == others


def test_the_row_found_is_the_one_among_the_devices(proj: ProjectService) -> None:
    _add_devices(proj, 2)
    assert proj.pid is not None
    rows = [row for d in proj._svc.devices(proj.pid) for row in d.com_objects]
    assert len({row.device_id for row in rows}) == 3
    for row in rows:
        assert proj._find_com_object_row(row.id) is row


def test_an_id_the_project_does_not_have_finds_nothing(
    proj: ProjectService, tmp_path: Path
) -> None:
    assert proj.pid is not None
    ids = [row.id for d in proj._svc.devices(proj.pid) for row in d.com_objects]
    missing = max(ids) + 1
    assert proj._find_com_object_row(missing) is None

    # Nor does one that only another open project has.
    other = proj._svc.create(tmp_path / "other.xknx", "P-0002")
    session = proj._svc._state(other).session
    device = DeviceRow(product_ref_id="P")
    device.com_objects.append(ComObjectRow(id=missing, ref_id="O-1_R-1"))
    session.add(device)
    session.commit()
    try:
        assert proj._svc.row(other, ComObjectRow, missing) is not None
        assert proj._find_com_object_row(missing) is None
    finally:
        proj._svc.close(other)


def test_a_removed_object_is_not_found_until_undo(proj: ProjectService) -> None:
    device, co = _object(proj)
    assert co.db_id is not None
    proj.remove_device(device.node_id)
    assert proj._find_com_object_row(co.db_id) is None
    assert proj.undo()
    assert proj._find_com_object_row(co.db_id) is not None


def test_without_an_open_project_nothing_is_found(proj: ProjectService) -> None:
    proj.close()
    assert proj._find_com_object_row(1) is None
