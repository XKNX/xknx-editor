"""File > Export Group Addresses as CSV says how much of the text the format cannot hold."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.main import KnxGuiApp
from editor_gui.strings import S
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def log() -> LogService:
    return LogService()


@pytest.fixture
def project(tmp_path: Path, log: LogService) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(log, "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


def _export(project: ProjectService, dest: Path, file_format: str) -> Any:
    app = SimpleNamespace(
        _project_service=project,
        _catalog_service=project._catalog,
        _ga_export_options={
            "format": file_format,
            "csv_layout": "3/1",
            "csv_separator": "tab",
            "csv_header": False,
        },
        _last_export_path=None,
        done=[],
        warned=[],
    )
    app._flash_toast = app.done.append
    app._warn_toast = app.warned.append
    KnxGuiApp._do_export_ga_export(app, str(dest), project.download_generation)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]
    return app


def test_the_csv_export_warns_about_lost_characters(
    project: ProjectService, log: LogService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Światło")
    project.create_group_address("1/0/2", "Освещение")
    project.create_group_address("1/0/3", "Küche")
    main_group = project.get_group_range_tree()[0]
    project.rename_group_range(main_group.id, "Φώτα")

    app = _export(project, tmp_path / "ga.csv", "csv")

    assert app.done == [S.GA_EXPORT_OK(3).format(count=3)]
    (warning,) = app.warned
    assert S.GA_EXPORT_LOSSY_ADDRESSES(2).format(count=2) in warning
    assert S.GA_EXPORT_LOSSY_GROUPS(1).format(count=1) in warning
    assert "XML" in warning
    # In the log too, without a second toast of the same.
    (record,) = [r for r in log.get_records() if r.level == "warning"]
    assert record.payload["addresses"] == "2"
    assert log_toast(record.level, record.plugin, record.event, record.payload) is None


@pytest.mark.parametrize("name", ["Φώτα", "Küche"])
def test_the_xml_export_does_not_warn(
    project: ProjectService, tmp_path: Path, name: str
) -> None:
    project.create_group_address("1/0/1", name)
    app = _export(project, tmp_path / "ga.xml", "xml")
    assert app.done == [S.GA_EXPORT_OK(1).format(count=1)]
    assert app.warned == []
    assert name in (tmp_path / "ga.xml").read_text(encoding="utf-8")


def test_a_csv_export_that_holds_all_texts_does_not_warn(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Küche 5 €")
    app = _export(project, tmp_path / "ga.csv", "csv")
    assert app.done and app.warned == []


def test_only_what_is_affected_is_named(
    project: ProjectService, tmp_path: Path
) -> None:
    project.create_group_address("1/0/1", "Φώτα")
    app = _export(project, tmp_path / "ga.csv", "csv")
    (warning,) = app.warned
    assert S.GA_EXPORT_LOSSY_ADDRESSES(1).format(count=1) in warning
    assert S.GA_EXPORT_LOSSY_GROUPS(0).format(count=0) not in warning
