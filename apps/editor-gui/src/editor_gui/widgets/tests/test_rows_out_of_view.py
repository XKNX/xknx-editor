"""Rows of a tree far outside its visible part take their room without being drawn: the rows
below them and the scroll range stay where they are, the rows near the visible part and the
selected one are drawn, so are those the keyboard moves to and the one whose menu is open, and
a closed dialog costs nothing."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.dialog import begin_dialog
from editor_gui.widgets.tree import (
    begin_tree_area,
    context_menu,
    keyboard_moved_here,
    row_out_of_view,
    row_selectable,
)

from ._tree_input import RIGHT, TreeInput, input_context

_ROWS = 200
# The rows are this far apart (see tree._ROW_EXTRA).
_ROW_HEIGHT = 21


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _tree(
    *, skip: bool, keep: int | None = None
) -> tuple[list[int], list[float], float]:
    """One frame of a 200-row tree in a 200 px high window: the rows drawn, the top of every
    row and the height of the content."""
    drawn: list[int] = []
    tops: list[float] = []
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(300, 200))
    imgui.begin("tree")
    for row in range(_ROWS):
        tops.append(imgui.get_cursor_pos_y())
        if skip and row_out_of_view(keep=row == keep):
            continue
        row_selectable(f"Row {row}##{row}", row == keep)
        drawn.append(row)
    height = imgui.get_cursor_pos_y()
    imgui.end()
    imgui.end_frame()
    return drawn, tops, height


@pytest.mark.usefixtures("context")
def test_rows_out_of_view_keep_their_room() -> None:
    all_rows, all_tops, all_height = _tree(skip=False)
    drawn, tops, height = _tree(skip=True)
    assert all_rows == list(range(_ROWS))
    # The visible rows and a few below them are drawn, the rest only takes its room.
    assert drawn[0] == 0
    assert 5 < len(drawn) < 30
    assert drawn == list(range(len(drawn)))
    assert tops == pytest.approx(all_tops)
    assert height == pytest.approx(all_height)


@pytest.mark.usefixtures("context")
def test_the_selected_row_is_drawn_wherever_it_is() -> None:
    drawn, _tops, _height = _tree(skip=True, keep=150)
    assert 150 in drawn
    assert 149 not in drawn


@pytest.mark.usefixtures("context")
def test_a_closed_dialog_is_not_begun() -> None:
    imgui.new_frame()
    assert not begin_dialog("Closed")
    imgui.open_popup("Opened")
    assert begin_dialog("Opened")
    imgui.end_popup()
    imgui.end_frame()


class _Area:
    """A tree area of 200 rows. ``skip``: as the panels draw it, else every row is drawn."""

    def __init__(self, *, skip: bool = True) -> None:
        self._skip = skip
        self.selected: int | None = None
        self.chosen: list[int] = []
        self.input = TreeInput(self._render, "area")

    def _render(self) -> None:
        begin_tree_area("area")
        for row in range(_ROWS):
            if self._skip and row_out_of_view(keep=row == self.selected):
                continue
            clicked = row_selectable(f"Row {row}", row == self.selected)[0]
            if clicked or keyboard_moved_here():
                self.selected = row
                self.chosen.append(row)
            if context_menu(f"menu{row}"):
                imgui.text("Menu")
                imgui.end_popup()
        imgui.end_child()


_KEY = imgui.Key


@pytest.mark.parametrize(
    "keys",
    [
        (_KEY.down_arrow, _KEY.down_arrow, _KEY.up_arrow),
        (_KEY.page_down, _KEY.page_down, _KEY.page_down, _KEY.page_up),
        (_KEY.end, _KEY.up_arrow, _KEY.home, _KEY.down_arrow),
        # The last step is less than a page.
        (_KEY.page_down,) * 7,
        (_KEY.end, *(_KEY.page_up,) * 7),
    ],
    ids=["arrows", "page", "end and home", "page to the end", "page to the start"],
)
@pytest.mark.parametrize("scroll", [None, 2500], ids=["in view", "scrolled away"])
def test_the_keyboard_goes_to_the_row_it_would_with_all_drawn(
    keys: tuple[imgui.Key, ...], scroll: int | None
) -> None:
    chosen: list[list[int]] = []
    for skip in (False, True):
        with input_context():
            area = _Area(skip=skip)
            area.input.click(50, 5.5 * _ROW_HEIGHT)
            if scroll is not None:
                area.input.scroll(scroll)
            for key in keys:
                area.input.key(key)
            chosen.append(area.chosen)
    every_row, skipping = chosen
    assert len(every_row) == 1 + len(keys)
    assert skipping == every_row


def test_tab_goes_round_at_the_first_and_the_last_row() -> None:
    with input_context():
        area = _Area()
        area.input.click(50, 0.5 * _ROW_HEIGHT)
        area.input.key(_KEY.tab, _KEY.mod_shift)
        area.input.key(_KEY.tab)
        assert area.chosen == [0, _ROWS - 1, 0]


def test_an_open_menu_stays_when_its_row_scrolls_away() -> None:
    with input_context():
        area = _Area()
        area.input.click(50, 5.5 * _ROW_HEIGHT, RIGHT)
        assert area.input.open_menus == 1
        area.input.scroll(2500)
        assert area.input.open_menus == 1
