"""Project Info shows the project number, the contract number and the comment of the project, and
stores what is typed as the comment once the field is left, as one undo step."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import project_info
from editor_gui.plugins.project.ui.comment import ProjectCommentField
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.widgets.rich_text_edit import RichTextEdit
from editor_gui.widgets.tests._rich_text_input import (
    CTRL,
    RichTextInput,
    headless_context,
    point,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectInfo, ProjectService
from xknxeditor.proj.core.rich_text import (
    Span,
    parse_rich_text,
    plain_text,
    rich_text_rtf,
)


class _Panel(RichTextInput):
    """Project Info beside an empty part of the window."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(self._draw, monkeypatch)
        self.folder = folder
        self.numbers = ("", "")
        self.project = ProjectService(CatalogService(folder / "c.xknxcatalog"))
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(folder / "a.xknx")
        self.panel = ProjectInfoPanel(
            self._info,
            on_rename=self.project.set_project_name,
            get_session=lambda: self.project.download_generation,
            comment=ProjectCommentField(self.project),
        )
        self.shown = True
        self.rows: list[str] = []
        wrapped = imgui.text_wrapped

        def text_wrapped(text: str) -> None:
            self.rows.append(text)
            wrapped(text)

        monkeypatch.setattr(project_info.imgui, "text_wrapped", text_wrapped)

    def _info(self) -> ProjectInfo | None:
        info = self.project.get_project_metadata()
        project_number, contract_number = self.numbers
        return info and replace(
            info, project_number=project_number, contract_number=contract_number
        )

    def _draw(self) -> None:
        self.rows.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(600, 700))
        imgui.begin("Info", None, imgui.WindowFlags_.no_decoration)
        if self.shown:
            self.panel.render()
        imgui.end()
        self.panel.tick()
        imgui.end_frame()
        imgui.render()

    @property
    def edit(self) -> RichTextEdit:
        field = self.panel._comment  # pyright: ignore[reportPrivateUsage]
        assert field is not None
        return field._edit  # pyright: ignore[reportPrivateUsage]

    def value(self, label: str) -> str:
        """What is shown beside ``label``."""
        return self.rows[self.rows.index(label) + 1]

    def write(self, text: str) -> None:
        """Type ``text`` at the end of the comment, which keeps the focus."""
        self.frame()
        self.frame()
        self.click(point(self.edit, 0, 0))
        self.press(imgui.Key.end, CTRL)
        self.type(text)

    def leave(self) -> None:
        self.click((800.0, 750.0))

    def text(self) -> str:
        return plain_text(parse_rich_text(self.project.comment("project", 0) or ""))

    def steps(self) -> int:
        return len(self.project.history())


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Panel]:
    with headless_context():
        made = _Panel(tmp_path, monkeypatch)
        yield made
        made.project.close()


def test_the_numbers_are_shown_and_empty_ones_like_other_empty_fields(
    panel: _Panel,
) -> None:
    panel.frame()
    assert S.GA_COMMENT in panel.rows
    for label in (S.PROJECT_INFO_PROJECT_NUMBER, S.PROJECT_INFO_CONTRACT_NUMBER):
        assert panel.value(label) == panel.value(S.PROJECT_INFO_INSTALLATION) == "-"
    panel.numbers = ("4711", "AB-99")
    panel.frame()
    assert panel.value(S.PROJECT_INFO_PROJECT_NUMBER) == "4711"
    assert panel.value(S.PROJECT_INFO_CONTRACT_NUMBER) == "AB-99"


@pytest.mark.parametrize("other_tab", [False, True], ids=["elsewhere", "other tab"])
def test_a_typed_comment_is_one_undo_step(panel: _Panel, other_tab: bool) -> None:
    before = panel.steps()
    panel.write("Größe 1\nplain ")
    panel.press(imgui.Key.b, CTRL)
    panel.type("bold")
    assert panel.steps() == before
    if other_tab:
        panel.shown = False
        panel.frame()
        panel.frame()
    else:
        panel.leave()
    assert panel.steps() == before + 1
    assert parse_rich_text(panel.project.comment("project", 0) or "") == (
        (Span("Größe 1"),),
        (Span("plain "), Span("bold", bold=True)),
    )
    panel.project.undo()
    assert panel.text() == ""
    panel.project.redo()
    assert panel.text() == "Größe 1\nplain bold"


def test_a_visit_changes_nothing(panel: _Panel) -> None:
    stored = r"{\rtf1\ansi{\colortbl;\red255\green0\blue0;}\pard\cf1 Red\par}"
    panel.project.set_comment("project", 0, stored)
    before = panel.steps()
    panel.write("")
    panel.leave()
    assert panel.steps() == before
    assert panel.project.comment("project", 0) == stored


def test_a_comment_being_typed_stays_in_its_project(panel: _Panel) -> None:
    panel.project.save_as(panel.folder / "b.xknx")
    panel.write("typed in b")
    panel.project.open(panel.folder / "a.xknx")
    panel.frame()
    panel.frame()
    panel.leave()
    assert panel.text() == ""
    panel.write("a")
    panel.leave()
    assert panel.text() == "a"
    panel.project.open(panel.folder / "b.xknx")
    assert panel.text() == "typed in b"


def test_nothing_is_stored_or_lost_while_the_project_is_busy(
    panel: _Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel.write("typed")
    with monkeypatch.context() as busy:
        busy.setattr(ProjectService, "loading", property(lambda _self: True))
        for _ in range(3):
            panel.frame()
        assert panel.text() == ""
    panel.frame()
    panel.leave()
    assert panel.text() == "typed"


def test_the_field_is_as_high_as_its_text_up_to_a_limit(panel: _Panel) -> None:
    def height(lines: int) -> float:
        text = tuple((Span(f"Line {n}"),) for n in range(lines))
        panel.project.set_comment("project", 0, rich_text_rtf(text))
        panel.frame()
        panel.frame()
        return drawn[-1]

    drawn: list[float] = []
    begin_child = imgui.begin_child

    def recorded(name: str, size: imgui.ImVec2, flags: int) -> bool:
        drawn.append(size.y)
        return begin_child(name, size, flags)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(imgui, "begin_child", recorded)
        assert height(1) < height(5) < height(30) == height(60)
        assert height(5) >= panel.edit.text_height()
