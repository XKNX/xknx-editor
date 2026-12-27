from __future__ import annotations

from pathlib import Path

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_APP = "M-0008_A-7072-21-5CC3-O000A"


def _setup(tmp_path: Path) -> tuple[CatalogService, ProjectService, Path]:
    db = tmp_path / "c.xknxcatalog"
    cat = CatalogService(db)
    cat.import_knxprod(_fixture())
    (product,) = cat.get_products()
    app = cat.get_application(_APP)
    assert app is not None
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    assert proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    return cat, proj, db
