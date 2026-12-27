"""Evaluated module instances and group object trees supplied to the archive exporter."""

from __future__ import annotations

import re
import zipfile
from collections import OrderedDict
from pathlib import Path
from threading import Event

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.project_model import build_project_model
from xknxeditor.app.plugins.project.service import BuildCancelled, ProjectService
from xknxeditor.app.plugins.project.tests.module_instance_objects_support import (
    _XML,
    APP,
    INSTANCE,
    SWITCH,
)
from xknxeditor.prod import Application
from xknxeditor.prod import application as residency
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.proj import ExportInputs
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.object_tree import group_object_tree_xml


@pytest.fixture
def app() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def _without_stored_instances(proj: ProjectService, node_id: int) -> None:
    """Make the device look like one of a project saved before module instances were stored."""
    assert proj._pid is not None  # pyright: ignore[reportPrivateUsage]
    core = proj._svc  # pyright: ignore[reportPrivateUsage]
    row = next(r for r in core.devices(proj._pid) if r.id == node_id)  # pyright: ignore[reportPrivateUsage]
    assert [mi.instance_id for mi in row.module_instances] == [INSTANCE]
    session = core._state(proj._pid).session  # pyright: ignore[reportPrivateUsage]
    for mi in list(row.module_instances):
        session.delete(mi)
    session.commit()
    proj._refresh_device(node_id)  # pyright: ignore[reportPrivateUsage]


def test_a_device_without_stored_instances_gives_the_export_its_evaluated_ones(
    proj: ProjectService, app: Application, tmp_path: Path
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Channel", app)
    assert node_id is not None
    _without_stored_instances(proj, node_id)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    assert device.module_instances == []
    device.release_dynamic_ui()
    assert set(proj.module_arguments()[node_id]) == {INSTANCE}
    # The evaluation does not keep the evaluator of a device not in use.
    assert not device.evaluated

    # Its module group object is linked; the export writes it with its instance.
    assert proj._pid is not None  # pyright: ignore[reportPrivateUsage]
    core = proj._svc  # pyright: ignore[reportPrivateUsage]
    row = next(r for r in core.devices(proj._pid) if r.id == node_id)  # pyright: ignore[reportPrivateUsage]
    (co,) = row.com_objects
    ga = core.create_group_address(proj._pid, 0, 0x0801, "Light")  # pyright: ignore[reportPrivateUsage]
    core.link_com_object(proj._pid, co.id, ga, sending=True)  # pyright: ignore[reportPrivateUsage]
    out = tmp_path / "out.knxproj"
    export_knxproj(tmp_path / "p.xknx", out, module_arguments=proj.module_arguments())
    with zipfile.ZipFile(out) as zf:
        zero = next(n for n in zf.namelist() if n.endswith("/0.xml"))
        xml = zf.read(zero).decode("utf-8")
    relative = SWITCH.removeprefix(f"{APP}_")
    assert re.search(rf'<ComObjectInstanceRef RefId="{relative}"[^>]*Links="', xml)
    assert re.search(
        rf'<ModuleInstance Id="{INSTANCE.removeprefix(f"{APP}_")}" RefId="MD-1_M-1"',
        xml,
    )


def test_a_device_without_module_values_gets_no_evaluation(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Channel", app)
    assert node_id is not None
    # The instance ends: nothing of a module instance is left on the device.
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_param(device, f"{APP}_P-1_R-1", "0")
    assert proj.module_arguments() == {}


def test_group_object_trees_release_temporary_evaluators(
    proj: ProjectService, app: Application
) -> None:
    devices = []
    for name in ("temporary", "recent", "selected", "dirty", "resident"):
        node_id = proj.add_device("P-1", "HP-1", name, app)
        assert node_id is not None
        device = proj.find_device_by_node_id(node_id)
        assert device is not None
        devices.append(device)
    temporary, recent, selected, dirty, resident = devices
    proj.set_resident_devices(2)
    proj.selected_device = recent
    proj.selected_device = selected
    dirty.set_param_value(f"{APP}_P-1_R-1", "1")

    expected: dict[int, str] = {}
    for device in devices:
        ui = device.dynamic_ui
        assert ui is not None
        expected[device.node_id] = group_object_tree_xml(ui.group_object_tree())
        if device is not resident:
            device.release_dynamic_ui()
    assert [device.evaluated for device in devices] == [False, False, False, True, True]

    assert proj.group_object_trees() == expected
    assert not temporary.evaluated
    assert all(device.evaluated for device in (recent, selected, dirty, resident))


@pytest.fixture
def loads(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A project whose devices use three applications in turn, with room for one application in
    memory; the application ids loaded since."""
    monkeypatch.setattr(residency, "_resident", OrderedDict())
    monkeypatch.setattr(residency, "_budget", [residency.resident_budget()])
    residency.set_resident_budget(0)
    loaded: list[str] = []

    def application(number: int) -> Application:
        xml = _XML.replace("_A-0006", f"_A-000{number}").encode()

        def load() -> Application:
            loaded.append(app.id)
            return parse_application_xml(xml, "M-00FA")[0]

        app = parse_application_xml(xml, "M-00FA")[0]
        app.set_reloader(load)
        return app

    apps = [application(number) for number in (6, 7, 8)]
    ids: list[int] = []
    for i in range(9):
        node_id = proj.add_device(
            "P-1", f"HP-{i % 3}", f"Channel {i}", apps[i % 3], address=20 - i
        )
        assert node_id is not None
        ids.append(node_id)
    # In the address order of the project, not in the one they were added in.
    assert [d.node_id for d in proj.devices] == ids[::-1]
    for device in proj.devices:
        device.release_dynamic_ui()
    loaded.clear()
    return loaded


def test_the_export_loads_each_application_once(
    proj: ProjectService, loads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluators: list[object] = []
    create = DynamicUI.__init__

    def counted(self: DynamicUI, *args: object, **kwargs: object) -> None:
        evaluators.append(None)
        create(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(DynamicUI, "__init__", counted)
    inputs = proj.export_inputs()
    assert len(loads) <= 3
    assert len(evaluators) == 9
    assert not any(device.evaluated for device in proj.devices)

    # Both inputs as each evaluated on its own gives them, in the order of the project.
    assert inputs == ExportInputs(proj.group_object_trees(), proj.module_arguments())
    order = [device.node_id for device in proj.devices]
    assert list(inputs.module_arguments) == order
    assert list(inputs.group_object_trees) == sorted(order)


def test_the_project_model_loads_each_application_once(
    proj: ProjectService, loads: list[str]
) -> None:
    model = build_project_model(proj, tool_version="test")
    assert len(loads) <= 3
    assert len(model["devices"]) == 9


def test_the_export_stops_between_devices_when_cancelled(
    proj: ProjectService, loads: list[str]
) -> None:
    proj.build_cancelled = lambda: bool(loads)
    with pytest.raises(BuildCancelled):
        proj.export_inputs()
    assert len(loads) == 1
    assert not any(device.evaluated for device in proj.devices)


def test_the_project_model_stops_between_devices_when_cancelled(
    proj: ProjectService, loads: list[str]
) -> None:
    class Cancel(Event):
        def is_set(self) -> bool:
            return bool(loads)

    with pytest.raises(ImportCancelled):
        build_project_model(proj, tool_version="test", cancel=Cancel())
    assert len(loads) == 1
