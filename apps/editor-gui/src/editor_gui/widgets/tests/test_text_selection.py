"""Selecting help text: dragging over it selects, a double click a word, Ctrl+A everything, and a
copy keeps the text as written (wrapped lines joined as the text was before wrapping, blocks by
line feeds, list items with their marker)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import text_layout, text_selection, wrapping
from editor_gui.widgets.markdown import render_markdown
from editor_gui.widgets.text_selection import TextSelection

_TEXT = (
    "# Title\n\n"
    "A paragraph long enough to wrap over more than one line of the narrow pane.\n\n"
    "- An item\n"
    "1. A step"
)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    # Keys as on Windows and Linux: on macOS the context swaps Ctrl and Cmd.
    io.config_mac_osx_behaviors = False
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.delta_time = 1 / 60
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def clipboard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    # Not the clipboard of the machine the tests run on.
    copied: list[str] = []
    monkeypatch.setattr(imgui, "set_clipboard_text", copied.append)
    return copied


def _frame(
    selection: TextSelection,
    text: str = _TEXT,
    before: Callable[[], None] = lambda: None,
    *,
    width: float = 260,
) -> None:
    before()
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(width, 400))
    imgui.begin("Help", None, imgui.WindowFlags_.no_saved_settings)
    render_markdown(text, selection=selection)
    imgui.end()
    imgui.end_frame()


def _mouse(x: float, y: float, down: bool | None = None) -> Callable[[], None]:
    def events() -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        if down is not None:
            io.add_mouse_button_event(0, down)

    return events


def _lines(selection: TextSelection) -> list[text_selection._Line]:  # pyright: ignore[reportPrivateUsage]
    return selection._lines  # pyright: ignore[reportPrivateUsage]


@pytest.mark.usefixtures("context")
def test_dragging_over_the_text_selects_it() -> None:
    selection = TextSelection("help")
    _frame(selection)
    lines = _lines(selection)
    paragraph = [
        line
        for line in lines
        if line.joiner == " " or line.text.startswith("A paragraph")
    ]
    assert len(paragraph) > 1, "the paragraph wraps in the narrow pane"
    first, last = paragraph[0], paragraph[-1]
    # Pressed before the paragraph's first letter, released after its last one.
    _frame(selection, before=_mouse(first.x + 1, first.y + first.height / 2))
    _frame(selection, before=_mouse(first.x + 1, first.y + first.height / 2, down=True))
    end_x = last.x + 250
    _frame(selection, before=_mouse(end_x, last.y + last.height / 2))
    _frame(selection, before=_mouse(end_x, last.y + last.height / 2, down=False))
    assert selection.selected_text() == (
        "A paragraph long enough to wrap over more than one line of the narrow pane."
    )


@pytest.mark.usefixtures("context")
def test_a_double_click_selects_a_word() -> None:
    selection = TextSelection("help")
    _frame(selection)
    title = _lines(selection)[0]
    point = (title.x + 3, title.y + title.height / 2)
    _frame(selection, before=_mouse(*point))
    for down in (True, False, True, False):
        _frame(selection, before=_mouse(*point, down=down))
    assert selection.selected_text() == "Title"


def _measured_line(selection: TextSelection, text: str) -> text_selection._Line:  # pyright: ignore[reportPrivateUsage]
    _frame(selection, text=text)
    line = _lines(selection)[0]
    _frame(
        selection,
        text=text,
        before=_mouse(line.x + 1, line.y + line.height / 2),
    )
    return _lines(selection)[0]


def _half_point(
    line: text_selection._Line,  # pyright: ignore[reportPrivateUsage]
    index: int,
    fraction: float,
) -> tuple[float, float]:
    left, right = line.edges[index], line.edges[index + 1]
    return line.x + left + (right - left) * fraction, line.y + line.height / 2


def _double_click_at(
    selection: TextSelection, text: str, point: tuple[float, float]
) -> None:
    _frame(selection, text=text, before=_mouse(*point))
    for down in (True, False, True, False):
        _frame(selection, text=text, before=_mouse(*point, down=down))


@pytest.mark.parametrize(
    ("text", "index", "fraction", "expected"),
    [
        ("One two. Three", 2, 0.25, "One"),
        ("One two. Three", 2, 0.75, "One"),
        ("One two. Three", 3, 0.25, " "),
        ("One two. Three", 3, 0.75, " "),
        ("One two.", 6, 0.75, "two"),
        ("One two.", 7, 0.75, "."),
    ],
)
@pytest.mark.usefixtures("context")
def test_a_double_click_selects_the_character_under_the_mouse(
    text: str, index: int, fraction: float, expected: str
) -> None:
    selection = TextSelection("help")
    line = _measured_line(selection, text)
    _double_click_at(selection, text, _half_point(line, index, fraction))
    assert selection.selected_text() == expected


@pytest.mark.parametrize(("side", "expected"), [("left", "One"), ("right", "two")])
@pytest.mark.usefixtures("context")
def test_a_double_click_beside_the_line_selects_its_end_word(
    side: str, expected: str
) -> None:
    selection = TextSelection("help")
    text = "One two"
    line = _measured_line(selection, text)
    x = line.x + (-3.0 if side == "left" else line.width + 30.0)
    _double_click_at(selection, text, (x, line.y + line.height / 2))
    assert selection.selected_text() == expected


@pytest.mark.usefixtures("context")
def test_a_single_click_keeps_the_gap_after_a_character() -> None:
    selection = TextSelection("help")
    text = "One two"
    line = _measured_line(selection, text)
    x, y = _half_point(line, 1, 0.75)
    _frame(selection, text=text, before=_mouse(x, y))
    _frame(selection, text=text, before=_mouse(x, y, down=True))
    _frame(selection, text=text, before=_mouse(x, y, down=False))
    assert selection._focus == (0, 2)  # pyright: ignore[reportPrivateUsage]
    assert selection.selected_text() == ""


@pytest.mark.usefixtures("context")
def test_a_copy_of_everything_keeps_the_blocks_and_the_list_markers(
    clipboard: list[str],
) -> None:
    selection = TextSelection("help")
    _frame(selection)
    selection.select_all()
    _frame(selection)
    assert selection.selected_text() == (
        "Title\n"
        "A paragraph long enough to wrap over more than one line of the narrow pane.\n"
        "• An item\n"
        "1. A step"
    )
    # Shown in this frame: the web page's copy has it.
    assert text_selection.active_selection() == selection.selected_text()
    selection._copy()  # pyright: ignore[reportPrivateUsage]
    assert clipboard == [selection.selected_text()]


@pytest.mark.usefixtures("context")
def test_ctrl_c_copies_the_selection_of_the_focused_pane(clipboard: list[str]) -> None:
    selection = TextSelection("help")
    _frame(selection)
    title = _lines(selection)[0]
    point = (title.x + 3, title.y + title.height / 2)
    # A click focuses the pane; Ctrl+A selects all of it, Ctrl+C copies it.
    _frame(selection, before=_mouse(*point))
    _frame(selection, before=_mouse(*point, down=True))
    _frame(selection, before=_mouse(*point, down=False))

    def chord(key: imgui.Key, down: bool) -> Callable[[], None]:
        def events() -> None:
            io = imgui.get_io()
            io.add_key_event(imgui.Key.mod_ctrl, down)
            io.add_key_event(key, down)

        return events

    _frame(selection, before=chord(imgui.Key.a, True))
    _frame(selection, before=chord(imgui.Key.a, False))
    _frame(selection, before=chord(imgui.Key.c, True))
    _frame(selection, before=chord(imgui.Key.c, False))
    assert clipboard == [selection.selected_text()]
    assert clipboard[0].startswith("Title\nA paragraph")


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("width", [90.0, 160.0, 700.0])
def test_another_width_keeps_a_selection_within_the_lines(width: float) -> None:
    """Every part selected, then the text wrapped into other lines: drawn and copied without an
    error, and nothing but the text."""
    text = "Extraordinarily long words alternate with a few so so short ones in here."
    selection = TextSelection("help")
    _frame(selection, text)
    places = [
        (number, char)
        for number, line in enumerate(_lines(selection))
        for char in range(0, len(line.text) + 1, 3)
    ]
    assert places[-1][0] > 0
    for start in places:
        for stop in places:
            selection._anchor, selection._focus = start, stop  # pyright: ignore[reportPrivateUsage]
            _frame(selection, text, width=width)
            assert selection.selected_text() in text


@pytest.mark.usefixtures("context")
def test_a_selection_over_everything_stays_when_the_lines_become_fewer() -> None:
    text = "A paragraph long enough to wrap over more than one line of the pane."
    selection = TextSelection("help")
    _frame(selection, text, width=90)
    selection.select_all()
    _frame(selection, text, width=700)
    assert len(_lines(selection)) == 1
    assert selection.selected_text() == text


@pytest.mark.usefixtures("context")
def test_another_text_drops_the_selection() -> None:
    selection = TextSelection("help")
    _frame(selection)
    selection.select_all()
    _frame(selection)
    assert selection.selected_text()
    _frame(selection, text="Another help")
    assert selection.selected_text() == ""
    # Nothing selected anywhere: nothing for the web page's copy (a frame later).
    _frame(selection, text="Another help")
    assert text_selection.active_selection() == ""


def test_the_word_around_a_place() -> None:
    word = text_selection._word_bounds  # pyright: ignore[reportPrivateUsage]
    assert word("one two_3, four", 5) == (4, 9)
    assert word("one two", 3) == (3, 4)
    assert word("a, b", 1) == (1, 2)
    assert word("", 0) == (0, 0)


@contextmanager
def _wrapped_window(font: str) -> Iterator[None]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.delta_time = 1 / 60
    path = text_layout._ASSETS / "fonts" / font  # pyright: ignore[reportPrivateUsage]
    io.fonts.add_font_from_file_ttf(str(path), 14.0)
    imgui.new_frame()
    imgui.begin("Wrapped", None, imgui.WindowFlags_.no_saved_settings)
    try:
        yield
    finally:
        imgui.end()
        imgui.end_frame()
        imgui.destroy_context(context)


@pytest.fixture
def wrapped() -> Iterator[None]:
    with _wrapped_window("XKNXSans-Regular.ttf"):
        yield


@pytest.fixture
def wrapped_chinese() -> Iterator[None]:
    with _wrapped_window("NotoSansSC-Regular.otf"):
        yield


def _copy_wrapped(text: str, width: float) -> tuple[str, list[text_selection._Line]]:  # pyright: ignore[reportPrivateUsage]
    selection = TextSelection("wrapped")
    selection.begin(text)
    wrapping.wrapped_text(text, width, selection)
    selection.select_all()
    copied = selection.selected_text()
    selection.end()
    return copied, _lines(selection)


@pytest.mark.parametrize(
    ("text", "broken_after"),
    [
        (
            "https://github.com/XKNX/xknx-editor/releases/tag/v2026.12.1-beta",
            "https://github.com/XKNX/xknx-",
        ),
        (
            "https://github.com/XKNX/xknx-editor/releases/tag/v2026.12.1-beta",
            "https://github.com/",
        ),
    ],
    ids=["hyphen", "slash"],
)
@pytest.mark.usefixtures("wrapped")
def test_copying_a_link_keeps_it_whole_where_it_breaks(
    text: str, broken_after: str
) -> None:
    copied, lines = _copy_wrapped(text, text_layout.text_width(broken_after) + 1.0)
    assert len(lines) > 1
    assert lines[0].text == broken_after
    assert copied == text


@pytest.mark.usefixtures("wrapped")
def test_copying_a_word_cut_in_two_keeps_it_whole() -> None:
    text = "abcdefgh"
    copied, lines = _copy_wrapped(text, text_layout.text_width("abcd") + 1.0)
    assert len(lines) > 1
    assert lines[0].text == "abcd"
    assert copied == text


@pytest.mark.usefixtures("wrapped_chinese")
def test_copying_chinese_text_keeps_it_whole() -> None:
    text = "设备参数设置说明文本"
    prefix = "设备参数"
    copied, lines = _copy_wrapped(text, text_layout.text_width(prefix) + 1.0)
    assert len(lines) > 1
    assert lines[0].text == prefix
    assert copied == text


@pytest.mark.usefixtures("wrapped")
def test_copying_keeps_several_spaces_at_a_break() -> None:
    text = "one   two"
    copied, lines = _copy_wrapped(text, text_layout.text_width("one") + 1.0)
    assert len(lines) > 1
    assert lines[0].text == "one"
    assert copied == text


@pytest.mark.usefixtures("wrapped")
def test_copying_a_line_feed_keeps_its_indent() -> None:
    text = "First\n    second"
    copied, lines = _copy_wrapped(text, 1000.0)
    assert len(lines) > 1
    assert [line.text for line in lines] == ["First", "    second"]
    assert copied == text


@pytest.mark.usefixtures("wrapped")
def test_copying_an_empty_line_keeps_both_line_feeds() -> None:
    text = "a\n\nb"
    copied, lines = _copy_wrapped(text, 1000.0)
    assert len(lines) > 1
    assert [line.text for line in lines] == ["a", "", "b"]
    assert copied == text


@pytest.mark.usefixtures("wrapped")
def test_a_part_selection_across_a_break_without_a_space_copies_that_part() -> None:
    text = "transfer-operation"
    widest = max(
        text_layout.text_width("transfer-"), text_layout.text_width("operation")
    )
    selection = TextSelection("wrapped")
    selection.begin(text)
    wrapping.wrapped_text(text, widest + 1.0, selection)
    lines = _lines(selection)
    assert [line.text for line in lines] == ["transfer-", "operation"]
    selection._anchor = (0, 4)  # pyright: ignore[reportPrivateUsage]
    selection._focus = (1, 4)  # pyright: ignore[reportPrivateUsage]
    assert selection.selected_text() == "sfer-oper"
    selection.end()


@pytest.mark.usefixtures("wrapped")
def test_copying_a_mixed_text_keeps_it_whole_at_every_width() -> None:
    text = (
        "https://example.org/xknx-editor "
        "Rahmenbedingungen "
        "one   two  \n"
        "    indented line\n\n"
        "before\u2028after"
    )
    line_counts: list[int] = []
    for width in range(10, 401, 7):
        copied, lines = _copy_wrapped(text, width)
        assert copied == text, width
        line_counts.append(len(lines))
    assert line_counts[0] > line_counts[-1]
