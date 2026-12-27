from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def mdt_project(tmp_path):
    source = Path(__file__).resolve().parents[7] / ".references/mdtdca/~mdtdca.knxproj"
    if not source.exists():
        pytest.skip("Optional MDT project not installed")
    service = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.import_knxproj(source, tmp_path / "project.xknx")
    yield service
    service.close()
