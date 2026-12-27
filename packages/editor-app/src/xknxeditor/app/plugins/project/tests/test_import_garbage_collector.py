"""Importing a .knxproj pauses the cyclic garbage collector while the project is read and written:
that creates many objects that stay until its end, and the collector would go through them over
and over."""

from __future__ import annotations

import gc
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest

import xknxeditor.proj
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_SOURCE = (
    Path(__file__).resolve().parents[8]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


@pytest.mark.parametrize("fails", [False, True])
def test_the_garbage_collector_is_paused_during_the_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    if not _SOURCE.exists():
        pytest.skip("knxproj fixture not available")
    original = xknxeditor.proj.import_knxproj
    running: list[bool] = []

    def import_knxproj(*args: Any, **kwargs: Any) -> str:
        running.append(gc.isenabled())
        if fails:
            raise ValueError("unreadable project")
        return original(*args, **kwargs)

    monkeypatch.setattr(xknxeditor.proj, "import_knxproj", import_knxproj)
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    assert gc.isenabled()
    with pytest.raises(ValueError) if fails else nullcontext():
        project.import_knxproj(_SOURCE, tmp_path / "p.xknx")
    assert running == [False]
    # It runs again afterwards, also after a failed import.
    assert gc.isenabled()
    project.close()
