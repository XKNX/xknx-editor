from __future__ import annotations

from pathlib import Path
from typing import Any

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


def _service(cat: CatalogService) -> ProjectService:
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    return proj


def _project(tmp_path: Path) -> tuple[CatalogService, Path, list[int]]:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = _service(cat)
    path = tmp_path / "p.xknx"
    proj.new(path)
    ids = []
    for name in ("A", "B"):
        node_id = proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
        assert node_id is not None
        ids.append(node_id)
    _ = proj.devices  # evaluated, and the snapshots stored
    proj.close()
    return cat, path, ids


def _state(device: Device) -> tuple[Any, ...]:
    return (
        device.app.id if device.app else None,
        device.app.name if device.app else None,
        device.app.version if device.app else None,
        device.com_objects,
        device.get_visible_com_objects(),
        device.download_plugin_required,
        device.configuration_app,
    )


def _evaluated(cat: CatalogService, path: Path) -> dict[int, tuple[Any, ...]]:
    """Every device evaluated from its application (no snapshots)."""
    proj = _service(cat)
    proj._store_snapshots = lambda: None
    proj.open(path)
    proj._snapshots = {}
    result = {d.node_id: (_state(d), repr(d.get_ui())) for d in proj.devices}
    proj.close()
    return result
