"""The project's codepage: devices encode their texts with it while it is set, also after an undo,
and the history names it."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.code_page import PROJECT_CODE_PAGES, code_page_text
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.code_page_support import add_text_device


@pytest.fixture
def project(tmp_path: Path) -> ProjectService:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    return proj


def test_devices_follow_the_project_code_page(project: ProjectService) -> None:
    node_id = add_text_device(project)
    device = next(d for d in project.devices if d.node_id == node_id)

    project.set_project_code_page("iso-8859-7")
    ui = device.dynamic_ui
    assert ui is not None and ui.text_encoding == "iso-8859-7"
    assert project.get_project_metadata().code_page == "iso-8859-7"  # type: ignore[union-attr]
    assert any(
        entry.display_text == "Set codepage to Greek (ISO 8859-7)"
        for entry in project.history()
    )

    assert project.undo()
    assert project.project_code_page() is None
    ui = device.dynamic_ui
    assert ui is not None and ui.project_code_page is None
    assert project.redo()
    assert project.project_code_page() == "iso-8859-7"


def test_an_unknown_code_page_is_refused(project: ProjectService) -> None:
    with pytest.raises(ValueError, match="cp1251"):
        project.set_project_code_page("cp1251")
    assert project.project_code_page() is None


def test_the_offered_code_pages_and_their_names() -> None:
    names = [code_page_text(code) for code in PROJECT_CODE_PAGES]
    assert names[0] == "Western European (ISO 8859-1)"
    assert names[-1] == "System language"
    assert len(set(names)) == len(names) == 13
    # Valid in a project file, but not offered: shown as they are.
    assert code_page_text("utf-8") == "UTF-8"


def test_waiting_text_download_guards_code_page_and_history(
    project: ProjectService,
) -> None:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    node = add_text_device(project)
    project.set_project_code_page("utf-8")
    project.set_project_code_page("iso-8859-7")
    assert project.undo()
    queue = ProgramQueue(is_busy=lambda: True, start=lambda _: None)
    project.set_programming_guard(queue.programming)
    item = QueueItem(node, "1.1.5", "Calc", DownloadScope.FULL)
    queue.enqueue(item)
    for operation in (
        lambda: project.set_project_code_page("iso-8859-5"),
        project.undo,
        project.redo,
    ):
        with pytest.raises(ValueError, match=r"1\.1\.5"):
            operation()
        assert project.project_code_page() == "utf-8"
