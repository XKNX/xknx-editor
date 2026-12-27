from types import SimpleNamespace

from packages.vendor.tests.rcp_defaults_support import product_database
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import DeviceProduct, ProjectService
from xknxeditor.app.plugins.project.tests.busch_jaeger_rcp_support import (
    application_xml,
)
from xknxeditor.prod import parse_application_xml


def fresh_project(
    tmp_path,
    monkeypatch,
    service=None,
    order_number="6136/30M-101",
    program="22",
    database=None,
):
    xml = application_xml().replace(b"6136-22-", f"6136-{program}-".encode())
    app = parse_application_xml(xml, "M-0007")[0]
    project = service or ProjectService(
        CatalogService(tmp_path / "catalog.xknxcatalog")
    )
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "new.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    database = database or product_database()
    cache = SimpleNamespace(
        status=lambda: (SimpleNamespace(code=7, supported=True),),
        database=lambda profile: database,
    )
    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: cache)
    node_id = project.add_device(
        "P-1", "HP-1", "Panel", app, product=DeviceProduct(order_number=order_number)
    )
    assert node_id is not None
    return project, node_id
