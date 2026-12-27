"""The names the editor gives what it makes by itself are in the interface language: a new
project's, and the main and middle groups made for a new group address."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def german() -> Iterator[None]:
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    yield proj
    proj.close()


def _name(service: ProjectService) -> str:
    info = service.get_project_metadata()
    assert info is not None
    return info.name


@pytest.mark.usefixtures("german")
def test_a_new_project_and_its_groups_are_named_in_the_interface_language(
    service: ProjectService, tmp_path: Path
) -> None:
    service.new(tmp_path / "p.xknx")
    assert _name(service) == "Neues Projekt"
    assert service.create_group_address("1/2/3", "Licht") is not None
    (main,) = service.get_group_range_tree()
    assert (main.name, [m.name for m in main.children]) == (
        "Hauptgruppe 1",
        ["Mittelgruppe 1/2"],
    )


def test_a_name_given_is_kept(service: ProjectService, tmp_path: Path) -> None:
    service.new(tmp_path / "p.xknx", name="Haus")
    assert _name(service) == "Haus"
    service.new(tmp_path / "q.xknx")
    assert _name(service) == "New project"
