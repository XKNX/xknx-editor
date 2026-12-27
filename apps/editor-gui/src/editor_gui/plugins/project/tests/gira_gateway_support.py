from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

APP = "M-0008_A-C020-12-1234"


def ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


@pytest.fixture
def project(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "test.xknx")
    return service
