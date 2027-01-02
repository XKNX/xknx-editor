"""Another project takes the place of the open project's file, which is given in another way."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file


def _other_case(path: Path) -> Path:
    other = path.with_name(path.name.lower())
    if not other.exists():
        pytest.skip("this file system tells upper and lower case apart")
    return other


def _second_name(path: Path) -> Path:
    other = path.with_name("second.xknx")
    try:
        os.link(path, other)
    except OSError:
        pytest.skip("this file system has no second names")
    return other


@pytest.mark.parametrize("name_again", [_other_case, _second_name])
def test_the_open_project_is_closed_before_its_file_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name_again: Any
) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    path = tmp_path / "House.xknx"
    project.new(path, name="Before")
    dest = name_again(path)
    open_at: list[bool] = []
    replace = os.replace

    def noting(source: Any, target: Any) -> None:
        if Path(target) == dest:
            open_at.append(project.is_open)
        replace(source, target)

    monkeypatch.setattr(project_file.os, "replace", noting)
    project.new(dest, name="After")
    assert open_at == [False]
    assert project.path == dest
    assert project.project_name == "After"
    project.close()
