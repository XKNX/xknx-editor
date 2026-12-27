from __future__ import annotations

from pathlib import Path

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


def _open(cat: CatalogService, path: Path) -> ProjectService:
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.open(path)
    return proj
