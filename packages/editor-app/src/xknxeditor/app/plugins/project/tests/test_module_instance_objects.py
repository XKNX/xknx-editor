"""The group objects of a module instance follow the instance: a change that ends it removes
them, and one that creates it again adds the objects its values select, as a device built from
its stored values shows them."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _without_objects_of,
)
from xknxeditor.app.plugins.project.tests.module_instance_objects_support import (
    _XML,
    APP,
    INSTANCE,
    ON,
    SWITCH,
)
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml

MODE = f"{APP}_MD-1_M-1_MI-1_P-1_R-1"
DIM = f"{INSTANCE}_O-2_R-2"


@pytest.fixture
def app() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def _set(proj: ProjectService, node_id: int, ref: str, value: str) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, ref, value)


def _stored(proj: ProjectService, node_id: int) -> tuple[set[str], set[str]]:
    """The device's saved group objects (qualified) and module instances."""
    assert proj._pid is not None
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    objects = {
        co.instance_ref_id if co.instance_ref_id.startswith("M-") else co.ref_id
        for co in row.com_objects
    }
    return objects, {mi.instance_id for mi in row.module_instances}


def _visible(proj: ProjectService, node_id: int) -> list[str]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [co.id for co in device.get_visible_com_objects()]


def test_an_instance_that_comes_back_has_the_objects_of_its_values(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Channel", app)
    assert node_id is not None
    assert _stored(proj, node_id) == ({SWITCH}, {INSTANCE})
    _set(proj, node_id, MODE, "4")
    assert _stored(proj, node_id) == ({DIM}, {INSTANCE})
    _set(proj, node_id, ON, "0")
    assert _stored(proj, node_id) == (set(), set())
    # The instance comes back with mode 4: its dimming object, not the switching one.
    _set(proj, node_id, ON, "1")
    assert _stored(proj, node_id) == ({DIM}, {INSTANCE})
    assert _visible(proj, node_id) == [DIM]
    # Ending it again leaves no object of it behind.
    _set(proj, node_id, ON, "0")
    assert _stored(proj, node_id) == (set(), set())


def test_a_script_that_ends_an_instance_saves_that_with_its_objects(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Channel", app)
    assert node_id is not None
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    old_active = proj.parameter_driven_com_objects(device)
    # A parameter script changes the value on the device, then the change is stored.
    device.set_param_value(ON, "0")
    proj.persist_script_changes(node_id, {ON: ("1", "0")}, None)
    proj.finish_script_changes(node_id, old_active)
    assert _stored(proj, node_id) == (set(), set())


def test_objects_of_an_ended_instance_leave_even_when_the_change_kept_them() -> None:
    other = f"{APP}_MD-1_M-1_MI-10_O-1_R-1"
    sub = f"{INSTANCE}_SM-1_M-1_MI-1_O-3_R-3"
    device = SimpleNamespace(
        com_objects=[SimpleNamespace(id=ref) for ref in (SWITCH, sub, other, ON)]
    )
    # Saved ids may be relative to the application.
    kept = _without_objects_of(cast("Any", device), None, ["MD-1_M-1_MI-1"], APP)
    assert kept == {other, ON}
    assert _without_objects_of(cast("Any", device), {SWITCH, ON}, [INSTANCE], APP) == {
        ON
    }
    assert _without_objects_of(cast("Any", device), None, [], APP) is None
    assert (
        _without_objects_of(cast("Any", device), None, [f"{APP}_MD-1_M-2_MI-1"], APP)
        is None
    )
