"""History reads only the new payloads while earlier steps stay unchanged."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.models import Event


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "one.xknx")
    yield service
    service.close()


def test_history_reads_only_new_steps(project: ProjectService) -> None:
    project.set_project_name("First")
    before = project.history()
    project.set_project_name("Second")
    project.set_project_name("Third")
    reads: list[int] = []

    def loaded(step: Event, context: object) -> None:
        reads.append(step.id)

    event.listen(Event, "load", loaded)
    try:
        steps = project.history()
        assert steps[2:] == before
        assert project.history() == steps
        assert reads == [steps[0].id, steps[1].id]
    finally:
        event.remove(Event, "load", loaded)


def test_branch_after_undo(project: ProjectService) -> None:
    project.set_project_name("First")
    project.set_project_name("Second")
    steps = project.history()
    assert project.undo()
    assert project.history()[0].reverted
    assert project.redo()
    assert project.history() == steps
    assert project.undo()
    assert project.history()[0].reverted
    project.set_project_name("Replacement")
    latest, first = project.history()
    assert latest.id == steps[0].id
    assert "Replacement" in latest.display_text
    assert not latest.reverted
    assert first == steps[1]


def test_group_and_name_existing_step(project: ProjectService) -> None:
    with project.one_undo_step("Named together"):
        with project.one_undo_step():
            project.set_project_name("First")
            project.set_project_name("Second")
            assert len(project.history()) == 2
        (grouped,) = project.history()
    (named,) = project.history()
    assert named.id == grouped.id
    assert named.display_text == "Named together"


def test_language_change_before_and_after_append(project: ProjectService) -> None:
    previous = get_locale()
    try:
        set_locale("en")
        project.set_project_name("First")
        (english,) = project.history()
        set_locale("de")
        (german,) = project.history()
        assert german.display_text != english.display_text
        project.set_project_name("Second")
        assert project.history()[1] == german
    finally:
        set_locale(previous)


def test_switch_and_restore(project: ProjectService, tmp_path: Path) -> None:
    project.set_project_name("Original")
    original = project.history()
    project.close()
    project.new(tmp_path / "two.xknx")
    project.set_project_name("Other")
    assert "Other" in project.history()[0].display_text
    project.replace_with(tmp_path / "one.xknx", None)
    assert project.history() == original
    project.compact()
    assert project.history() == original
