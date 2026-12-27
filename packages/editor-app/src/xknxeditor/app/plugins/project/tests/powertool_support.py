from dataclasses import replace
from pathlib import Path

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.powertool.family import FamilyConfig
from xknxeditor.vendor.powertool.native import compile_native, from_original, load

ROOT = (
    next(
        p
        for p in Path(__file__).parents
        if (p / "packages/download/tests/fixtures/powertool").exists()
    )
    / "packages/download/tests/fixtures/powertool"
)


def native_project(tmp_path, monkeypatch, service=None, variant="01"):
    app, pei = [
        parse_application_xml((ROOT / f"{v}.xml").read_bytes(), "M-0007")[0]
        for v in (["21", "31"] if variant == "01" else ["22", "32"])
    ]
    proj = service or ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_second_application_source", lambda _: lambda: pei)
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "Button", app)
    assert node_id is not None
    return proj, node_id


def current(proj, node_id):
    result = proj.find_device_by_node_id(node_id)
    assert result is not None
    return result


def assert_current_blob(proj, node_id):
    device = current(proj, node_id)
    data = proj.device_binary_data(device, "PT2EtsPlugin")
    assert data
    native = load(proj.export_plugin_config(device))
    restored = from_original(data)
    if isinstance(native, FamilyConfig):
        assert isinstance(restored, FamilyConfig)
        restored = replace(
            restored, program_ids=native.program_ids, mask_version=native.mask_version
        )
    assert compile_native(restored).pid == compile_native(native).pid
    assert proj.device_binary_data(device, "PowerTool-Original") is None
    return data
