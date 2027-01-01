"""A search shows the cells of a grid that are found, with the texts that tell what they are."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import parameter_widgets
from editor_gui.widgets.parameter_widgets import render_ui_tree
from xknxeditor.app.device import Device
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import (
    NumberWidget,
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiSeparator,
)
from xknxeditor.prod.parser_v2.ui.parameter_block import ParameterBlockLayout


def _param(ref_id: str, label: str, cell: str | None, value: str = "0") -> UiParameter:
    return UiParameter(
        ref_id=ref_id,
        label=label,
        value=value,
        default_value="0",
        widget=NumberWidget(min=0, max=99),
        cell=cell,
    )


def _text(text: str, cell: str) -> UiSeparator:
    return UiSeparator(id=f"PS-{cell}", text=text, cell=cell)


def _grid(*children: UiNode, **more: Any) -> UiParameterBlock:
    return UiParameterBlock(
        id=more.pop("id", "G"),
        text=more.pop("text", "Times"),
        children=children,
        layout=ParameterBlockLayout.GRID,
        **more,
    )


# A heading, the heads of the columns, and three rows of two fields after their name.
_CELLS: tuple[UiNode, ...] = (
    _text("Channels", "1,1"),
    _text("On", "2,2"),
    _text("Off", "2,3"),
    _text("Channel A", "3,1"),
    _param("A-on", "Delay on A", "3,2"),
    _param("A-off", "Delay off A", "3,3"),
    _text("Channel B", "4,1"),
    _param("B-on", "Delay on B", "4,2"),
    _param("B-off", "Delay off B", "4,3", "42"),
    _text("Second part", "5,1"),
    _text("Channel C", "6,1"),
    _param("C-on", "Delay on C", "6,2"),
    _param("C-off", "Delay off C", "6,3"),
)


class _Window:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.shown: list[str] = []
        self.height = 0.0
        cell = parameter_widgets._render_grid_param  # pyright: ignore[reportPrivateUsage]
        label = parameter_widgets._render_cell_separator  # pyright: ignore[reportPrivateUsage]
        table = parameter_widgets._render_param_table  # pyright: ignore[reportPrivateUsage]
        cells = parameter_widgets._render_grid_cells  # pyright: ignore[reportPrivateUsage]

        def record_cell(device: Any, param: UiParameter, *args: Any) -> Any:
            self.shown.append(param.ref_id)
            return cell(device, param, *args)

        def record_label(sep: UiSeparator, *args: Any) -> Any:
            self.shown.append(sep.text or "line")
            return label(sep, *args)

        def record_table(device: Any, params: list[Any], *args: Any) -> Any:
            self.shown += [p.ref_id for p in params]
            return table(device, params, *args)

        def measure_cells(*args: Any) -> Any:
            top = imgui.get_cursor_pos_y()
            result = cells(*args)
            self.height = imgui.get_cursor_pos_y() - top
            return result

        for name, recorder in (
            ("_render_grid_param", record_cell),
            ("_render_cell_separator", record_label),
            ("_render_param_table", record_table),
            ("_render_grid_cells", measure_cells),
        ):
            monkeypatch.setattr(parameter_widgets, name, recorder)

    def search(self, text: str, *nodes: UiNode) -> list[str]:
        device = Device(815, "Device", None, "1.1.1")
        for _ in range(3):
            self.shown.clear()
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(900, 600))
            imgui.begin("Parameters")
            render_ui_tree(device, list(nodes), lambda *_: None, filter_text=text)
            imgui.end()
            imgui.end_frame()
        return list(self.shown)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    monkeypatch.setattr(parameter_widgets, "_selected_pages", {})
    try:
        yield _Window(monkeypatch)
    finally:
        monkeypatch.undo()
        imgui.destroy_context(context)


@pytest.mark.parametrize("on_page", [False, True])
def test_only_the_cells_found_show_with_their_texts(
    window: _Window, on_page: bool
) -> None:
    """The grid as a page of its own, and on a page with other things."""
    grid = _grid(*_CELLS, inline=on_page)
    page = (
        UiParameterBlock(id="P", text="Page", children=(_param("X", "X", None), grid))
        if on_page
        else grid
    )
    # By the label, and by the value shown.
    heads = ["Channels", "On", "Off"]
    for text in ("off b", "42"):
        assert window.search(text, page) == [*heads, "Channel B", "B-off"]
    # Below another heading: that one, and the head of the column.
    assert window.search("on c", page) == ["On", "Second part", "Channel C", "C-on"]


def test_the_rows_left_out_take_no_room(window: _Window) -> None:
    window.search("", _grid(*_CELLS))
    whole = window.height
    window.search("on c", _grid(*_CELLS))
    assert 0 < window.height < whole * 0.6


def test_a_heading_with_all_words_keeps_the_grid_whole(window: _Window) -> None:
    assert len(window.search("times", _grid(*_CELLS))) == len(_CELLS)
    found = window.search("times b off", _grid(*_CELLS))
    assert [ref for ref in found if "-" in ref] == ["B-off"]


def test_a_text_that_is_a_read_only_parameter_stays_too(window: _Window) -> None:
    name = replace(_param("N", "x", "1,1", "Hall"), access=Access.READ)
    grid = _grid(name, _param("A", "Delay", "1,2"), _param("B", "Level", "1,3"))
    assert window.search("delay", grid) == ["N", "A"]


def test_what_has_no_cell_and_what_is_in_nested_blocks_is_searched(
    window: _Window,
) -> None:
    inner = _grid(
        _param("I-1", "Delay", "1,1"),
        _param("I-2", "Level", "1,2"),
        id="I",
        text="",
        cell="1,1",
    )
    loose = _grid(
        _param("L-1", "Delay", "1,1"),
        _param("L-2", "Level", "1,2"),
        id="L",
        text="",
        inline=True,
    )
    grid = _grid(inner, loose, _param("U-1", "Delay", None), _param("U-2", "X", None))
    assert window.search("delay", grid) == ["I-1", "U-1", "L-1"]
    assert window.search("x", grid) == ["U-2"]


def test_a_cell_found_that_another_covers_leaves_the_grid_whole(
    window: _Window,
) -> None:
    grid = _grid(
        _param("A", "Delay", "1,1"), _text("Empty", "1,1"), _param("B", "Level", "1,2")
    )
    assert window.search("delay", grid) == ["Empty", "B"]
