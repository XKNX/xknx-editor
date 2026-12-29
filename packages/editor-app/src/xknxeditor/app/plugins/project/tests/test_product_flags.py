"""The flags of group objects in their products, without what was changed on the device."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml

from .module_instance_objects_support import _XML, APP, SWITCH
from .powertool_support import current, native_project

_LISTENS = {
    "communication": True,
    "read": False,
    "write": True,
    "transmit": False,
    "update": False,
    "read_on_init": False,
}


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


def _device(project: ProjectService, xml: str) -> Device:
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    node = project.add_device("P-1", "HP-1", "A", app)
    assert node is not None
    device = project.find_device_by_node_id(node)
    assert device is not None
    return device


def test_a_module_object_has_those_of_its_definition(project: ProjectService) -> None:
    device = _device(project, _XML)
    project.set_flag(device, SWITCH, "transmit", True)
    co = device.find_com_object(SWITCH)
    assert co is not None and co.flags.transmit
    assert project.product_flags(device, [SWITCH]) == {SWITCH: _LISTENS}


def test_the_reference_goes_before_the_object(project: ProjectService) -> None:
    ref = f'<ComObjectRef Id="{APP}_MD-1_O-1_R-1"'
    assert ref in _XML
    device = _device(
        project,
        _XML.replace(ref, f'{ref} WriteFlag="Disabled" ReadFlag="Enabled"'),
    )
    assert project.product_flags(device, [SWITCH]) == {
        SWITCH: {**_LISTENS, "write": False, "read": True}
    }


def test_an_unknown_object_is_left_out(project: ProjectService) -> None:
    device = _device(project, _XML)
    assert project.product_flags(device, [f"{APP}_O-99_R-99"]) == {}


def test_a_plugin_gives_its_objects_their_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node = native_project(tmp_path, monkeypatch)
    try:
        project.setup_plugin(current(project, node))
        device = current(project, node)
        refs = [co.id for co in device.com_objects if co.db_id is not None]
        before = project.product_flags(device, refs)
        assert set(before) == set(refs)
        for co in device.com_objects:
            if co.id in before:
                assert before[co.id]["read"] is co.flags.read
        project.set_flag(device, refs[0], "read", not before[refs[0]]["read"])
        device = current(project, node)
        co = device.find_com_object(refs[0])
        assert co is not None and co.flags.read is not before[refs[0]]["read"]
        assert project.product_flags(device, refs) == before
    finally:
        project.close()
