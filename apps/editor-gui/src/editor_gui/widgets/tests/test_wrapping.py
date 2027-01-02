"""Text broken into lines for the width it has, where a WPF TextBlock breaks it, keeping the indent
a line starts with (separator texts indent sub-headlines with leading spaces)."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.text_layout import widest_word
from editor_gui.widgets.wrapping import (
    colored_text,
    dimmed_text,
    status_text,
    wrap_lines,
    wrapped_text,
)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(400, 300)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    imgui.new_frame()
    yield
    imgui.end_frame()
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
def test_lines_keep_their_indent() -> None:
    assert wrap_lines("  Missing Support", 1000) == ["  Missing Support"]
    assert wrap_lines("First\n    second", 1000) == ["First", "    second"]
    assert wrap_lines("   ", 1000) == [""]


@pytest.mark.usefixtures("context")
def test_lines_break_at_spaces() -> None:
    width = imgui.calc_text_size("three four").x
    assert wrap_lines("one two three four five", width) == [
        "one two",
        "three four",
        "five",
    ]
    # Only the first line is indented; the following ones start at the edge.
    assert wrap_lines("  one two three", imgui.calc_text_size("  one two").x) == [
        "  one two",
        "three",
    ]


@pytest.mark.usefixtures("context")
def test_lines_break_after_hyphens_and_slashes() -> None:
    width = imgui.calc_text_size("of a channel transfer-").x
    assert wrap_lines("of a channel transfer-operation", width) == [
        "of a channel transfer-",
        "operation",
    ]
    assert wrap_lines("heating/cooling", imgui.calc_text_size("heating/").x) == [
        "heating/",
        "cooling",
    ]
    # A hyphen before a digit or a double one is no place to break.
    narrow = imgui.calc_text_size("range ").x
    assert wrap_lines("range 1-2", narrow) == ["range", "1-2"]
    assert wrap_lines("value -5", narrow) == ["value", "-5"]
    # A line that fits keeps the word whole.
    assert wrap_lines("transfer-operation", 1000) == ["transfer-operation"]


@pytest.mark.usefixtures("context")
def test_a_word_too_wide_is_cut() -> None:
    width = imgui.calc_text_size("abcd").x
    assert wrap_lines("abcdefgh", width) == ["abcd", "efgh"]


@pytest.mark.usefixtures("context")
def test_wrapped_text_is_one_item_with_a_line_per_line() -> None:
    imgui.begin("Text")
    width = imgui.calc_text_size("one two").x
    wrapped_text("one two three", width)
    height = imgui.get_item_rect_size().y
    imgui.end()
    assert height > 2 * imgui.get_text_line_height()


@pytest.mark.usefixtures("context")
def test_the_widest_word_is_the_least_width_that_cuts_no_word() -> None:
    text = "Written by a transfer-operation program"
    widest = widest_word(text)
    lines = wrap_lines(text, widest)
    assert " ".join(lines).replace("- ", "-") == text
    assert "operation" in lines
    # A little less, and that word is cut.
    assert "operation" not in wrap_lines(text, widest - 1)
    assert widest_word("") == 0.0


_RED = imgui.ImVec4(1.0, 0.0, 0.0, 1.0)
_LONG = "100 % of the %s devices were read, which needs more than one line"


def _drawn(draw: Callable[[], None]) -> list[tuple[float, float, int]]:
    """Where and in which color ``draw`` draws, always from the same place, and how far it moves
    the cursor."""
    start = imgui.get_cursor_pos()
    vertices = imgui.get_window_draw_list().vtx_buffer
    before = len(vertices)
    draw()
    drawn = [
        (vertices[n].pos.x, vertices[n].pos.y, vertices[n].col)
        for n in range(before, len(vertices))
    ]
    end = imgui.get_cursor_pos()
    imgui.set_cursor_pos(start)
    return [*drawn, (end.x, end.y, 0)]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("in_table", [False, True])
@pytest.mark.parametrize("disabled", [False, True])
@pytest.mark.parametrize("text", ["", "Short", "One\nTwo", _LONG])
def test_colored_text_looks_like_the_text_of_imgui_wrapped_at_the_right_edge(
    text: str, disabled: bool, in_table: bool
) -> None:
    def by_hand(draw: Callable[[], None]) -> Callable[[], None]:
        def wrapped() -> None:
            imgui.push_text_wrap_pos(0.0)
            draw()
            imgui.pop_text_wrap_pos()

        return wrapped

    imgui.set_next_window_size(imgui.ImVec2(300, 200))
    imgui.begin("Text")
    if in_table:
        imgui.begin_table("##table", 2)
        imgui.table_next_row()
        imgui.table_next_column()
    imgui.begin_disabled(disabled)
    pairs: list[tuple[Callable[[], None], Callable[[], None]]] = [
        (
            lambda: colored_text(text, _RED),
            lambda: imgui.text_colored(_RED, text),
        ),
        (
            lambda: status_text(text, "warning"),
            lambda: imgui.text_colored(status_color("warning"), text),
        ),
        (lambda: dimmed_text(text), lambda: imgui.text_disabled(text)),
    ]
    found = [(_drawn(shared), _drawn(by_hand(own))) for shared, own in pairs]
    imgui.end_disabled()
    if in_table:
        imgui.end_table()
    imgui.end()
    for shared, own in found:
        assert shared == own
        # Something was drawn to compare, besides where the cursor ends.
        assert len(shared) > 1 or not text


@pytest.mark.usefixtures("context")
def test_colored_text_wraps_and_leaves_the_color_of_what_follows() -> None:
    before = imgui.get_color_u32(imgui.Col_.text)
    imgui.set_next_window_size(imgui.ImVec2(200, 200))
    imgui.begin("Text")
    status_text(_LONG, "error")
    height = imgui.get_item_rect_size().y
    after = imgui.get_color_u32(imgui.Col_.text)
    imgui.end()
    assert height > 2 * imgui.get_text_line_height()
    assert after == before
