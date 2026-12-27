from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.dali_window import APP_ID
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application

from .dali_window import DaliWindow
from .e64pro_window import imgui_screen

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())


@pytest.fixture(name="application", scope="module")
def _application() -> Application:
    sample = parse_application_xml(
        (ROOT / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    return Application(replace(sample.program, id=APP_ID), sample.version, "M-0083")


@pytest.fixture(name="project")
def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, application: Application
) -> Iterator[ProjectService]:
    """A project with two gateways of two DALI channels each."""
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *_: application)
    monkeypatch.setattr(project, "_application_source", lambda *_: None)
    monkeypatch.setattr(
        project, "get_device_info", lambda _: SimpleNamespace(order_number="SCN-DA642")
    )
    try:
        for name in ("First", "Second"):
            project.add_device("P-1", "HP-1", name, application)
        yield project
    finally:
        project.close()


@pytest.fixture(name="window")
def _window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DaliWindow]:
    with imgui_screen():
        window = DaliWindow(project, monkeypatch)
        window.settle()
        yield window
