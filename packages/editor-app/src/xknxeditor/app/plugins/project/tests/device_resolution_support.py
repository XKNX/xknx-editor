from __future__ import annotations

from pathlib import Path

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


def _project_with_device(tmp_path: Path) -> tuple[Path, int, str]:
    """A saved project with one device of the fixture product; returns its path, id and program."""
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None and product.hardware2program_ref_id is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    path = tmp_path / "p.xknx"
    proj.new(path)
    device_id = proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    assert device_id is not None
    proj.close()
    return path, device_id, product.hardware2program_ref_id
