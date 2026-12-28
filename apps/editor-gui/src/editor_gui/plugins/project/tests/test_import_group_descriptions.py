"""What the window says about the descriptions of groups an import changed."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.group_address_import_support import (
    _import,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path) -> Iterator[ProjectService]:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    yield project
    project.close()


def _table(folder: Path, main: str, middle: str) -> Path:
    path = folder / "groups.csv"
    path.write_text(
        "Address;Name;Description\n"
        f"1/-/-;Light;{main}\n1/0/-;Hall;{middle}\n1/0/1;Lamp;\n",
        encoding="utf-8",
    )
    return path


def test_the_result_counts_groups_with_another_description(
    project: ProjectService, tmp_path: Path
) -> None:
    def descriptions() -> list[str]:
        (main,) = project.get_group_range_tree()
        return [main.description, *(middle.description for middle in main.children)]

    added = _import(project, _table(tmp_path, "All lamps", "Downstairs"))
    assert added == "1 group address added, 0 updated."
    assert descriptions() == ["All lamps", "Downstairs"]

    one = _import(project, _table(tmp_path, "", "Upstairs"))
    assert one == (
        "0 group addresses added, 0 updated.\n1 group got another description."
    )
    both = _import(project, _table(tmp_path, "Lamps", "Cellar"))
    assert both.endswith("\n2 groups got another description.")
    assert descriptions() == ["Lamps", "Cellar"]
    # Named in the history as before, and one step.
    assert [entry.display_text for entry in project.history()][-1] == (
        "Import group addresses from groups.csv"
    )
    project.undo()
    assert descriptions() == ["All lamps", "Upstairs"]
