"""Gira gateway operations against a project and an offline bus."""

from pathlib import Path

from xknxeditor.app.gira_gateway import discovery_callback, discovery_counts
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import add_device


def test_overlapping_searches_keep_progress_per_gateway(tmp_path: Path) -> None:
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "test.xknx")
    first, second = add_device(project), add_device(project)
    update_first = discovery_callback(project, first)
    update_first(1, 0)
    update_second = discovery_callback(project, second)
    update_second(5, 2)
    update_first(3, 1)
    assert discovery_counts(project, first) == (3, 1)
    assert discovery_counts(project, second) == (5, 2)

    restart = discovery_callback(project, first)
    assert discovery_counts(project, first) is None
    restart(2, 0)
    update_first(4, 2)
    assert discovery_counts(project, first) == (2, 0)
