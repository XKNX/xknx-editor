"""The coupler filter-table dialog: its CSV export and a headless render."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import filter_table
from editor_gui.plugins.project.ui.filter_table import (
    DIALOG_WIDTH,
    FilterTableDialog,
)
from xknxeditor.app.dpt_formats import TypeNames
from xknxeditor.app.plugins.project.service import CouplerFilterTable, FilterTableEntry


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _table() -> CouplerFilterTable:
    return CouplerFilterTable(
        "1.1.0",
        "Line Coupler",
        [
            FilterTableEntry(0x0801, "1/0/1", "Shared", None),
            FilterTableEntry(0x0A03, "1/2/3", "Switch", "DPST-1-1"),
        ],
    )


def test_open_ignores_a_device_that_is_no_coupler() -> None:
    dialog = FilterTableDialog(lambda _n: None)
    dialog.open(5)
    assert dialog._table is None  # pyright: ignore[reportPrivateUsage]
    assert dialog._pending is None  # pyright: ignore[reportPrivateUsage]


def test_open_takes_the_table_of_a_coupler() -> None:
    table = _table()
    dialog = FilterTableDialog(lambda _n: table)
    dialog.open(1)
    assert dialog._table is table  # pyright: ignore[reportPrivateUsage]
    assert dialog._pending == 1  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_render_does_not_crash() -> None:
    dialog = FilterTableDialog(lambda _n: _table())
    dialog.open(1)
    for _ in range(4):
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Host")
        dialog.render()
        imgui.end()
        imgui.end_frame()


def _dialog_width(table: CouplerFilterTable, frames: int = 12) -> float:
    """The width the dialog of ``table`` has after ``frames`` frames."""
    dialog = FilterTableDialog(lambda _n: table)
    dialog.open(1)
    for _ in range(frames):
        imgui.new_frame()
        dialog.render()
        imgui.end_frame()
    window = internal.find_window_by_name(S.FILTER_TABLE_TITLE)
    return window.size.x


def _entries(name: str) -> list[FilterTableEntry]:
    return [
        FilterTableEntry(0x0800 + i, f"1/0/{i}", f"{name} {i}", "DPST-1-1")
        for i in range(100)
    ]


@pytest.mark.usefixtures("context")
def test_the_width_does_not_follow_the_names() -> None:
    """The dialog keeps its width whatever the rows hold (#388: it took the width of the rows in
    view, and changed it while the table scrolled); long names are clipped in the table."""
    short = _dialog_width(CouplerFilterTable("1.1.0", "Coupler", _entries("Hall")))
    long = _dialog_width(
        CouplerFilterTable("1.1.0", "Coupler", _entries("Hall.Workshop.Gate " * 12))
    )
    assert short == long == DIALOG_WIDTH


@pytest.mark.usefixtures("context")
def test_a_narrow_screen_gets_a_narrower_dialog() -> None:
    imgui.get_io().display_size = imgui.ImVec2(360, 640)
    table = CouplerFilterTable("1.1.0", "Coupler", _entries("Hall.Workshop " * 12))
    assert _dialog_width(table) <= 360


@pytest.mark.usefixtures("context")
def test_the_types_are_translated_in_the_window_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn: list[str] = []
    monkeypatch.setattr(filter_table, "text_clipped_tooltip", drawn.append)
    names = TypeNames({"DPST-1-1": "switch"}, {"DPST-1-1": "Schalten"})
    dialog = FilterTableDialog(lambda _n: _table(), lambda: names)
    dialog.open(1)
    for _ in range(4):
        imgui.new_frame()
        dialog.render()
        imgui.end_frame()
    assert "1.001 Schalten" in drawn
    # The file is the same in every language.
    assert "1.001 Switch" in filter_table._csv(_table())  # pyright: ignore[reportPrivateUsage]


def test_the_file_keeps_the_text_of_a_type_xknx_does_not_know() -> None:
    entry = FilterTableEntry(0x0A03, "1/2/3", "Fan", "DPST-20-111")
    text = filter_table._csv(CouplerFilterTable("1.1.0", "Coupler", [entry]))  # pyright: ignore[reportPrivateUsage]
    assert "20.111 DPT 20.111" in text


@pytest.mark.usefixtures("context")
def test_an_export_has_the_table_it_was_started_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Another coupler's table is opened before the file is chosen."""
    tables = {
        1: CouplerFilterTable("1.1.0", "First", _entries("Hall")[:1]),
        2: CouplerFilterTable("1.2.0", "Second", _entries("Cellar")[:1]),
    }
    path = tmp_path / "filter-table-1.1.0.csv"
    chosen: list[str] = []
    asked = SimpleNamespace(ready=lambda: bool(chosen), result=lambda: chosen[0])
    monkeypatch.setattr(filter_table.file_dialogs, "save_file", lambda *_a, **_k: asked)
    clicks = [0]
    monkeypatch.setattr(
        filter_table, "dialog_buttons", lambda *_a: clicks.pop() if clicks else None
    )
    dialog = FilterTableDialog(tables.get)

    def frame() -> None:
        imgui.new_frame()
        dialog.render()
        imgui.end_frame()

    dialog.open(1)
    frame()
    dialog.open(2)
    chosen.append(str(path))
    frame()
    text = path.read_text("utf-8-sig")
    assert "Hall 0" in text and "Cellar" not in text
