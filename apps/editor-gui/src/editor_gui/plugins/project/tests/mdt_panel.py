"""Exercise the MDT panel without a vendor project or a KNX connection."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import mdt_dca
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.application import parse_application_xml


@pytest.fixture
def project(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[ProjectService]:
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "project.xknx")
    try:
        fixture = Path(__file__).resolve().parents[7] / "packages/prod/tests/fixtures"
        xml = (fixture / "calculations_application.xml").read_bytes()
        identity = getattr(request, "param", b"M-0083_A-0054-00")
        xml = xml.replace(b"M-00FA_A-0001-01", identity).replace(b"M-00FA", b"M-0083")
        app = parse_application_xml(xml, "M-0083")[0]
        assert service.add_device("P-1", "HP-1", "Display", app) is not None
        yield service
    finally:
        service.close()
        catalog.close_snapshot_catalog()


@pytest.fixture
def frame(project, monkeypatch):
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 1000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename(None)
    panel = mdt_dca.MdtDcaPanel()

    def render(click="", *, window=panel):
        texts = []
        monkeypatch.setattr(imgui, "button", lambda label: label == click)
        monkeypatch.setattr(imgui, "text_wrapped", texts.append)
        monkeypatch.setattr(imgui, "text", texts.append)
        imgui.new_frame()
        imgui.set_next_window_size(io.display_size)
        imgui.begin("MDT")
        window.render(project.devices[0], project)
        imgui.end()
        imgui.end_frame()
        return texts

    try:
        yield render
    finally:
        imgui.destroy_context(context)
