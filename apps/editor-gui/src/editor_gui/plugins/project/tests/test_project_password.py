"""Project name and password in the editor's project service."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.widgets.tests.screen import Screen
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired


def _service(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    return service


def test_rename_and_password(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.new(tmp_path / "p.xknx", name="Haus")
    service.set_project_name("  Wohnung ")
    service.set_project_name("")  # an empty name keeps the current one
    service.set_project_password("geheim")
    info = service.get_project_metadata()
    assert info is not None
    assert (info.name, info.password_protected) == ("Wohnung", True)

    service.set_project_password(None)
    info = service.get_project_metadata()
    assert info is not None and not info.password_protected
    # A password change is no undo step.
    assert [entry.display_text for entry in service.history()][:1] == [
        "Rename project to 'Wohnung'"
    ]
    service.close()


def test_secure_project_keeps_its_password(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    service = _service(tmp_path)
    service.new(path)
    service.create_group_address("1/0/1", "Secure")
    service.set_project_password("geheim")
    service.close()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE group_addresses SET data_secure = 1")

    service = _service(tmp_path)
    with pytest.raises(ProjectPasswordRequired):
        service.open(path)
    service.open(path, "geheim")
    assert service.project_needs_password()
    assert service.project_password == "geheim"
    with pytest.raises(ValueError):
        service.set_project_password(None)
    service.set_project_password("anders")  # changing it is fine
    info = service.get_project_metadata()
    assert info is not None and info.password_protected
    service.close()
    service.open(path, "anders")
    assert service.project_password == "anders"
    service.close()


@pytest.fixture
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("_context")
def test_the_password_stays_while_the_history_holds_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the Project Info panel: Remove Password is grayed out and tells why, until the undone
    steps with the key are gone."""
    _, service, _ = _project_with_device(tmp_path)
    service.set_project_password("geheim")
    service.set_secure_commissioning(service.devices[0], True)
    panel = ProjectInfoPanel(
        service.get_project_metadata,
        on_set_password=service.set_project_password,
        needs_password=service.project_needs_password,
        history_needs_password=service.history_needs_password,
    )

    def render() -> None:
        imgui.set_next_window_size(imgui.ImVec2(1000, 700))
        imgui.begin("Project")
        panel.render()
        imgui.end()

    tips: list[str] = []
    monkeypatch.setattr(imgui, "set_tooltip", tips.append)
    screen = Screen(monkeypatch, render)

    def click() -> set[str]:
        """What the button tells when it is clicked."""
        tips.clear()
        screen.click(S.PROJECT_REMOVE_PASSWORD)
        return set(tips)

    assert click() == {S.PROJECT_PASSWORD_REQUIRED}
    assert service.undo()
    assert not service.project_needs_password()
    assert click() == {S.PROJECT_PASSWORD_REQUIRED_BY_HISTORY}
    with pytest.raises(ValueError, match="history"):
        service.set_project_password(None)
    assert service.project_password == "geheim"

    service.set_project_name("Haus")
    tips.clear()
    screen.click(S.PROJECT_REMOVE_PASSWORD)
    assert tips == [] and service.project_password is None
    service.close()


def test_a_wrong_password_keeps_the_open_project(tmp_path: Path) -> None:
    protected = tmp_path / "protected.xknx"
    service = _service(tmp_path)
    service.new(protected)
    service.set_project_password("geheim")
    service.close()
    service.new(tmp_path / "other.xknx", name="Other")
    with pytest.raises(InvalidProjectPassword):
        service.open(protected, "falsch")
    info = service.get_project_metadata()
    assert info is not None and info.name == "Other"
    service.close()
