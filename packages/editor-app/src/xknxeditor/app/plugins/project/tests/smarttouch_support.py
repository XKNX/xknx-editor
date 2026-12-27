import pytest

from packages.vendor.tests.smarttouch_fixtures import S as SYNTHETIC
from packages.vendor.tests.smarttouch_fixtures import synthetic_xml
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import SmartTouch
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME, ProjectData, write_project_data
from xknxeditor.vendor.smarttouch.project_data import project_data

APP_ID = "M-0007_A-6136-32-0000"


def synthetic_app(app_id: str = APP_ID) -> Application:
    """The small synthetic SmartTouch application, under the application id ``app_id``."""
    manufacturer = app_id.split("_", 1)[0]
    xml = (
        synthetic_xml()
        .replace(SYNTHETIC.encode(), app_id.encode())
        .replace(b'RefId="M-00FA"', f'RefId="{manufacturer}"'.encode())
    )
    return parse_application_xml(xml, manufacturer)[0]


def project_with(tmp_path, monkeypatch, app: Application):
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_second_application_source", lambda _: None)
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SmartTouch", app)
    assert node_id is not None
    return proj, node_id


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic_app())
    yield proj, node_id
    proj.close()


def current(proj, node_id):
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def touch(proj, node_id) -> SmartTouch:
    device = current(proj, node_id)
    dyn = device.dynamic_ui
    active = dyn.active_parameter_ref_ids()
    return SmartTouch(device.app.program, dyn.get_parameter_ref, active.__contains__)


def blob(proj, node_id) -> bytes | None:
    return proj.device_binary_data(current(proj, node_id), BLOB_NAME)


def expected_blob(proj, node_id, previous: ProjectData | None = None) -> bytes:
    device = current(proj, node_id)
    data = project_data(
        touch(proj, node_id),
        device.dynamic_ui.get_parameter_ref,
        device.app.id,
        previous,
    )
    return write_project_data(data)


def values(proj, node_id) -> dict[str, str | None]:
    device = current(proj, node_id)
    return {r: device.get_param_value(r) for r in device.dynamic_ui.parameter_ref_ids()}


def latest_label(proj) -> str:
    return proj.history()[0].display_text


def stored_values(proj, node_id) -> dict[str, str]:
    (row,) = (r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    return {p.ref_id: p.value for p in row.parameters}
