"""Project Diff names the project each difference is in, whichever of the two is newer."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.tests.compare_projects_support import (
    _Editor,  # pyright: ignore[reportPrivateUsage]
)
from editor_mcp.tests.diff_sides_support import (
    CREATED,
    DELETED,
    changed_since_backup,
)
from editor_mcp.tests.server_support import _FIXTURE
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.tools import ToolsPanel
from editor_gui.theme import status_color
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.backups import settings as backup_settings
from xknxeditor.app.plugins.project.project_diff import (
    DiffEntry,
    DiffOutcome,
    DiffResult,
    FieldChange,
)
from xknxeditor.app.plugins.project.project_file_diff import compare_project_file

_WIDTH = 900.0


@pytest.fixture(autouse=True)
def _imgui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    monkeypatch.setattr(backup_settings, "config_dir", lambda: folder)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 4000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    yield
    imgui.destroy_context(ctx)


class _Tab:
    """The Project Diff tab with an outcome; notes the sides and the texts it draws."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, width: float = _WIDTH) -> None:
        self.panel: Any = object.__new__(ToolsPanel)
        self.panel._diff_dialog = self.panel._diff_job = None
        self.panel._diff_password = ""
        self.panel.show_backups = None
        self.width = width
        # Each side as drawn, with its color and the text that follows it.
        self.sides: list[str] = []
        self.colors: list[tuple[float, float, float]] = []
        self.texts: list[str] = []
        # The right end of everything drawn, and where the window's content ends.
        self.ends: list[float] = []
        self.right = 0.0
        self.tooltips: list[str] = []
        # Where the mouse is, and where the first side was drawn.
        self.mouse = imgui.ImVec2(-1, -1)
        self.first: imgui.ImVec2 | None = None
        colored, wrapped = imgui.text_colored, imgui.text_wrapped

        def text_colored(color: imgui.ImVec4, text: str) -> None:
            colored(color, text)
            self.sides.append(text)
            self.colors.append((color.x, color.y, color.z))
            self.ends.append(imgui.get_item_rect_max().x)
            if self.first is None:
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.first = imgui.ImVec2((low.x + high.x) / 2, (low.y + high.y) / 2)

        def text_wrapped(text: str) -> None:
            wrapped(text)
            self.texts.append(text)
            self.ends.append(imgui.get_item_rect_max().x)

        monkeypatch.setattr(tools.imgui, "text_colored", text_colored)
        monkeypatch.setattr(tools.imgui, "text_wrapped", text_wrapped)
        # What the tab is for, above the entries.
        monkeypatch.setattr(tools, "dimmed_text", lambda _text: None)
        monkeypatch.setattr(tools.imgui, "set_tooltip", self.tooltips.append)

    def show(self, name: str, outcome: DiffOutcome) -> None:
        self.panel._diff_other_name = name
        self.panel._show_diff_outcome("file", outcome)
        self.frame()

    def frame(self) -> None:
        # The first frame lays the window out, the second one is looked at.
        for _ in range(2):
            for noted in (
                self.sides,
                self.colors,
                self.texts,
                self.ends,
                self.tooltips,
            ):
                noted.clear()
            self.first = None
            imgui.get_io().add_mouse_pos_event(self.mouse.x, self.mouse.y)
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, 3900))
            imgui.begin("Tools")
            self.right = (
                imgui.get_cursor_screen_pos().x + imgui.get_content_region_avail().x
            )
            self.panel._render_diff_tab()
            imgui.end()
            imgui.render()

    def on(self, side: str) -> list[str]:
        """The texts of the entries on ``side``."""
        assert len(self.sides) == len(self.texts)
        return [
            text
            for tag, text in zip(self.sides, self.texts, strict=True)
            if tag == f"[{side}]"
        ]


def _rgb(kind: str) -> tuple[float, float, float]:
    color = status_color(kind)
    return color.x, color.y, color.z


def _names(entries: set[tuple[str, str]]) -> set[str]:
    return {key for _section, key in entries}


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_every_difference_to_a_backup_and_to_a_newer_file_names_its_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = _Editor(tmp_path)
    async with editor.client:
        changed = await changed_since_backup(editor)
        api = editor.ctx.api
        against_backup = compare_project_file(api, str(changed.backup))
        newer = editor.project.working_path
        assert newer is not None
        older = tmp_path / "older.xknx"
        await editor("backup_export", path=str(changed.backup), dest=str(older))
        await editor("project_open", path=str(older))
        against_newer = compare_project_file(api, str(newer))

    for outcome, name, in_open, in_other, light in (
        (against_backup, "Backup of 1 May", CREATED, DELETED, ("Hall light", "Light")),
        (against_newer, "p.xknx", DELETED, CREATED, ("Light", "Hall light")),
    ):
        tab = _Tab(monkeypatch)
        tab.show(name, outcome)
        for side, entries in (
            ("Only in the open project", in_open),
            (f"Only in {name}", in_other),
        ):
            shown = tab.on(side)
            assert len(shown) == len(entries)
            for key in _names(entries):
                assert any(key in text for text in shown), key
        assert (
            f"1/1/1  Name: '{light[0]}' in the open project, '{light[1]}' in {name}"
            in tab.on("Different")
        )
        assert not any("->" in text for text in tab.texts)
        # Neither side looks like an error or a success.
        for tag, color in zip(tab.sides, tab.colors, strict=True):
            assert color == _rgb("warning" if tag == "[Different]" else "info")

    # The opened rows say it with their columns: the parameter of the changed device.
    monkeypatch.setattr(tools, "tree_node", lambda *_a: True)
    monkeypatch.setattr(tools.imgui, "tree_pop", lambda: None)
    headers: list[str] = []
    setup = imgui.table_setup_column
    monkeypatch.setattr(
        tools.imgui,
        "table_setup_column",
        lambda label: (headers.append(label), setup(label)),
    )
    tab = _Tab(monkeypatch)
    tab.show("p.xknx", against_newer)
    assert headers[:3] == [S.COMPARE_COL_FIELD, S.TOOLS_DIFF_OPEN_PROJECT, "p.xknx"]
    # The older project is the open one here: its value comes first.
    pairs = list(zip(tab.texts, tab.texts[1:], strict=False))
    assert (changed.before, changed.after) in pairs


def _result() -> DiffOutcome:
    renamed = DiffEntry(
        "1/1/1", "changed", "", changes=(FieldChange("name", "Hall light", "Light"),)
    )
    return DiffOutcome(
        DiffResult(
            devices=[],
            group_addresses=[
                DiffEntry("1/1/5", "added", "Old lamp"),
                renamed,
                DiffEntry("1/1/9", "removed", "Garden pump"),
            ],
        )
    )


@pytest.mark.parametrize("width", [260.0, 900.0])
def test_a_long_file_name_does_not_break_the_list(
    monkeypatch: pytest.MonkeyPatch, width: float
) -> None:
    name = f"Customer {'very_long_' * 30}.knxproj"
    tab = _Tab(monkeypatch, width)
    tab.show(name, _result())
    assert len(tab.sides) == len(tab.texts) == 3
    side = tab.sides[0]
    assert side.startswith("[Only in Customer") and side.endswith("…]")
    assert max(tab.ends) <= tab.right + 1
    assert "'Hall light' in the open project, 'Light' in Customer" in tab.texts[1]
    # The whole name is told on its side.
    assert tab.tooltips == []
    assert tab.first is not None
    tab.mouse = tab.first
    tab.frame()
    assert tab.tooltips == [name]


def test_a_short_file_name_is_shown_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    tab = _Tab(monkeypatch)
    tab.show("old.xknx", _result())
    assert tab.sides == [
        "[Only in old.xknx]",
        "[Different]",
        "[Only in the open project]",
    ]
    assert tab.first is not None
    tab.mouse = tab.first
    tab.frame()
    assert tab.tooltips == []
