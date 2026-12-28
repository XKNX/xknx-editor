"""Writing in a rich text field: what is typed is handed back once, for the element it was typed
for; caret, selection and clipboard act on what the user sees; the formatting stays."""

from __future__ import annotations

from collections.abc import Hashable, Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.rich_text_edit import RichTextEdit, active_selection
from editor_gui.widgets.strings import S
from xknxeditor.proj.core.rich_text import (
    RichText,
    Span,
    parse_rich_text,
    plain_text,
    rich_text_rtf,
)

from ._rich_text_input import CTRL, SHIFT, RichTextInput, headless_context, point

_K = imgui.Key
# As ETS stores it, with a color and a font size the editor does not show.
_COLORED = (
    "{\\rtf1\\ansi\\ansicpg1252\\deff0{\\fonttbl{\\f0 Arial;}}{\\colortbl;\\red255\\green0\\blue0;}"
    "\\pard\\cf1\\fs40 Red \\b bold\\b0\\par}"
)


@pytest.fixture
def context() -> Iterator[None]:
    with headless_context():
        yield


class _Field(RichTextInput):
    """A field between two others in a window. Its edits are stored, as the Comment tab does."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        text: str | RichText = "",
        width: float = 600.0,
    ) -> None:
        super().__init__(self._draw, monkeypatch)
        self.key: Hashable = "A"
        self.stored: dict[Hashable, str] = {
            "A": text if isinstance(text, str) else rich_text_rtf(text),
            "B": "Text of B",
        }
        self.commits: list[tuple[Hashable, str]] = []
        self.edit = RichTextEdit("comment")
        self.shown = True
        self.focus_other = False
        self.other = (0.0, 0.0)
        self._width = width
        self.frame()
        self.frame()

    def _draw(self) -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(self._width, 500))
        imgui.begin("Panel", None, imgui.WindowFlags_.no_decoration)
        if self.shown:
            self._store(
                self.edit.render(self.key, self.stored[self.key], 300.0, "Comment")
            )
        if self.focus_other:
            imgui.set_keyboard_focus_here()
            self.focus_other = False
        imgui.input_text("Other", "")
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        self.other = (low.x + 5.0, (low.y + high.y) / 2)
        imgui.end()
        self._store(self.edit.tick())
        imgui.end_frame()
        imgui.render()

    def _store(self, commit: tuple[Hashable, str] | None) -> None:
        if commit is not None:
            self.commits.append(commit)
            self.stored[commit[0]] = commit[1]

    def put_caret(self, line: int, column: int) -> None:
        self.click(point(self.edit, line, column))

    def select(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        self.put_caret(*start)
        self.click(point(self.edit, *end), shift=True)

    @property
    def caret(self) -> tuple[int, int]:
        return self.edit._doc.caret  # pyright: ignore[reportPrivateUsage]

    @property
    def rows(self) -> list[tuple[int, int, int]]:
        rows = self.edit._rows  # pyright: ignore[reportPrivateUsage]
        return [(row.line, row.start, row.end) for row in rows]

    @property
    def shown_text(self) -> str:
        return plain_text(self.edit._doc.rich_text())  # pyright: ignore[reportPrivateUsage]

    def text(self, key: Hashable = "A") -> str:
        return plain_text(self.rich(key))

    def rich(self, key: Hashable = "A") -> RichText:
        return parse_rich_text(self.stored[key])

    def leave(self) -> None:
        self.click(self.other)


@pytest.fixture
def field(context: None, monkeypatch: pytest.MonkeyPatch) -> _Field:
    return _Field(monkeypatch, "One two\nThree")


# --- storing -----------------------------------------------------------------------------------


def _click_elsewhere(field: _Field) -> None:
    field.leave()


def _other_field_by_keyboard(field: _Field) -> None:
    field.focus_other = True
    field.frame()
    field.frame()


def _other_element(field: _Field) -> None:
    field.key = "B"
    field.frame()


def _other_tab(field: _Field) -> None:
    field.shown = False
    field.frame()
    field.frame()


_LEAVE = pytest.mark.parametrize(
    "leave", [_click_elsewhere, _other_field_by_keyboard, _other_element, _other_tab]
)


@_LEAVE
def test_typed_text_is_stored_once_for_its_element(
    field: _Field, leave: object
) -> None:
    assert callable(leave)
    field.put_caret(0, 7)
    field.type(" äß😀\nnew")
    assert field.commits == []
    leave(field)
    for _ in range(3):
        field.frame()
    assert [key for key, _ in field.commits] == ["A"]
    assert field.text() == "One two äß😀\nnew\nThree"
    assert field.stored["B"] == "Text of B"


@_LEAVE
@pytest.mark.parametrize("text", ["One two\nThree", _COLORED], ids=["plain", "colored"])
def test_a_visit_without_a_change_stores_nothing(
    context: None, monkeypatch: pytest.MonkeyPatch, text: str, leave: object
) -> None:
    assert callable(leave)
    field = _Field(monkeypatch, text)
    field.put_caret(0, 3)
    field.press(_K.right_arrow, SHIFT)
    leave(field)
    field.frame()
    assert field.commits == []
    # Nor does text that was typed and removed again.
    field.key, field.shown = "A", True
    field.frame()
    field.put_caret(0, 3)
    field.type("x")
    field.press(_K.backspace)
    leave(field)
    field.frame()
    assert field.commits == []
    assert field.stored["A"] == text


def test_a_click_on_a_formatting_button_keeps_the_edit_open(field: _Field) -> None:
    field.put_caret(1, 5)
    field.click(field.centers["##comment_format1"])
    field.type("!")
    assert field.commits == []
    field.leave()
    assert field.rich()[1] == (Span("Three"), Span("!", bold=True))


# --- changed elsewhere -------------------------------------------------------------------------


@pytest.mark.parametrize("typed", [False, True], ids=["visited", "typed and removed"])
def test_an_unchanged_open_field_shows_a_change_from_elsewhere(
    field: _Field, typed: bool
) -> None:
    field.put_caret(0, 3)
    if typed:
        field.type("x")
        field.press(_K.backspace)
    field.stored["A"] = "Changed"
    field.frame()
    assert field.shown_text == "Changed"
    # The caret stays, so writing goes on in the new text.
    field.type("!")
    field.leave()
    assert len(field.commits) == 1
    assert field.text() == "Cha!nged"


def test_typed_text_outlives_a_change_from_elsewhere(field: _Field) -> None:
    field.put_caret(1, 5)
    field.type(" four")
    field.stored["A"] = "Changed"
    field.frame()
    assert field.shown_text == "One two\nThree four"
    field.leave()
    assert len(field.commits) == 1
    assert field.text() == "One two\nThree four"


# --- formatting --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "flag", "span"),
    [
        (_K.b, 1, Span("two", bold=True)),
        (_K.i, 2, Span("two", italic=True)),
        (_K.u, 4, Span("two", underline=True)),
    ],
    ids=["bold", "italic", "underline"],
)
@pytest.mark.parametrize("by_key", [False, True], ids=["button", "key"])
def test_the_selection_gets_a_format(
    field: _Field, key: imgui.Key, flag: int, span: Span, by_key: bool
) -> None:
    def switch() -> None:
        if by_key:
            field.press(key, CTRL)
        else:
            field.click(field.centers[f"##comment_format{flag}"])

    field.select((0, 4), (0, 7))
    switch()
    field.leave()
    assert field.rich() == ((Span("One "), span), (Span("Three"),))
    field.select((0, 4), (0, 7))
    switch()
    field.leave()
    assert field.rich() == ((Span("One two"),), (Span("Three"),))


def test_an_edit_keeps_the_formats_around_it(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = (
        (Span("b", bold=True), Span(" i", italic=True), Span(" u", underline=True)),
        (),
        (Span("all", bold=True, italic=True, underline=True), Span(" none")),
    )
    field = _Field(monkeypatch, text)
    field.put_caret(2, 8)
    field.type("!")
    field.leave()
    assert field.rich() == (*text[:2], (text[2][0], Span(" none!")))


# --- caret and selection -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "keys", "caret"),
    [
        ((0, 1), (_K.left_arrow,), (0, 0)),
        ((0, 0), (_K.left_arrow,), (0, 0)),
        ((1, 0), (_K.left_arrow,), (0, 12)),
        ((0, 12), (_K.right_arrow,), (1, 0)),
        ((0, 5), (_K.right_arrow,), (0, 6)),
        ((1, 5), (_K.right_arrow,), (1, 5)),
        ((0, 0), (_K.right_arrow, CTRL), (0, 8)),
        ((0, 6), (_K.right_arrow, CTRL), (0, 8)),
        ((0, 12), (_K.left_arrow, CTRL), (0, 8)),
        ((0, 5), (_K.left_arrow, CTRL), (0, 0)),
        ((0, 8), (_K.home,), (0, 0)),
        ((0, 2), (_K.end,), (0, 12)),
        ((1, 3), (_K.home, CTRL), (0, 0)),
        ((0, 3), (_K.end, CTRL), (1, 5)),
        ((0, 3), (_K.down_arrow,), (1, 3)),
        ((1, 3), (_K.up_arrow,), (0, 3)),
        ((0, 3), (_K.up_arrow,), (0, 0)),
        ((1, 3), (_K.down_arrow,), (1, 5)),
        ((0, 3), (_K.page_down,), (1, 3)),
        ((1, 3), (_K.page_up,), (0, 3)),
    ],
)
def test_the_keyboard_moves_the_caret_and_selects(
    context: None,
    monkeypatch: pytest.MonkeyPatch,
    start: tuple[int, int],
    keys: tuple[imgui.Key, ...],
    caret: tuple[int, int],
) -> None:
    # Umlauts belong to a word, an emoji does not and is one character.
    lines = ("Größe 😀 übel", "Three")
    field = _Field(monkeypatch, "\n".join(lines))
    field.put_caret(*start)
    assert field.caret == start
    field.press(*keys)
    assert field.caret == caret
    assert active_selection() == ""
    # With Shift it selects from where the caret was.
    field.put_caret(*start)
    field.press(*keys, SHIFT)
    assert field.caret == caret
    text = "\n".join(lines)
    low, high = (
        sum(len(line) + 1 for line in lines[:line]) + column
        for line, column in sorted((start, caret))
    )
    assert active_selection() == text[low:high]


def test_an_arrow_key_leaves_a_selection_at_its_end(field: _Field) -> None:
    field.select((0, 2), (0, 5))
    field.press(_K.left_arrow)
    assert (field.caret, active_selection()) == ((0, 2), "")
    field.select((0, 2), (0, 5))
    field.press(_K.right_arrow)
    assert (field.caret, active_selection()) == ((0, 5), "")
    field.press(_K.a, CTRL)
    assert active_selection() == "One two\nThree"


def test_up_and_down_keep_the_column_over_a_short_line(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = _Field(monkeypatch, "iiiiiiii\ni\niiiiiiii")
    field.put_caret(0, 6)
    field.press(_K.down_arrow)
    assert field.caret == (1, 1)
    field.press(_K.down_arrow)
    assert field.caret == (2, 6)


_WRAPPED = "one two three four five six seven eight nine ten"


def test_keys_and_mouse_over_wrapped_lines(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = _Field(monkeypatch, _WRAPPED, width=130.0)
    rows = field.rows
    assert len(rows) > 2
    # It wraps after a space, and no character is lost.
    assert "".join(_WRAPPED[a:b] for _, a, b in rows) == _WRAPPED
    assert all(_WRAPPED[b - 1] == " " for _, _, b in rows[:-1])
    _, first, first_end = rows[1]
    field.put_caret(0, first + 2)
    field.press(_K.home)
    assert field.caret == (0, first)
    # The end is before the space it wraps at: after it, the caret would be in the next row.
    field.press(_K.end)
    assert field.caret == (0, first_end - 1)
    field.press(_K.home)
    field.press(_K.down_arrow)
    assert field.caret == (0, rows[2][1])
    field.press(_K.up_arrow)
    field.press(_K.up_arrow, SHIFT)
    assert active_selection() == _WRAPPED[:first]
    field.drag(point(field.edit, 0, 1), point(field.edit, 0, first + 2))
    assert active_selection() == _WRAPPED[1 : first + 2]


def test_a_long_text_scrolls_to_the_caret(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = _Field(monkeypatch, "\n".join(f"Line {n}" for n in range(60)))

    def caret_y() -> float:
        return point(field.edit, *field.caret)[1]

    field.put_caret(0, 0)
    top = caret_y()
    field.press(_K.page_down)
    page = field.caret[0]
    assert 5 < page < 59
    field.press(_K.end, CTRL)
    assert field.caret == (59, 7)
    assert top < caret_y() < top + 300.0
    field.press(_K.home, CTRL)
    assert caret_y() == pytest.approx(top)


def test_the_mouse_selects(context: None, monkeypatch: pytest.MonkeyPatch) -> None:
    field = _Field(monkeypatch, "Größe 😀 übel\nThree")
    field.click(point(field.edit, 0, 2), times=2)
    assert active_selection() == "Größe"
    field.drag(point(field.edit, 0, 6), point(field.edit, 1, 2))
    assert active_selection() == "😀 übel\nTh"
    # Backwards too, and a click with Shift moves the end of the selection.
    field.drag(point(field.edit, 1, 2), point(field.edit, 0, 8))
    assert active_selection() == "übel\nTh"
    field.click(point(field.edit, 0, 10), shift=True)
    assert active_selection() == "el\nTh"
    field.put_caret(1, 1)
    assert active_selection() == ""
    # A click beside or below the text goes to the nearest place in it.
    x, y = point(field.edit, 1, 5)
    row = y - point(field.edit, 0, 0)[1]
    for below in (0.0, row, 2.0 * row):
        field.put_caret(0, 0)
        field.click((x + 200.0, y + below))
        assert field.caret == (1, 5)


def _char_point(
    field: _Field, line: int, column: int, fraction: float
) -> tuple[float, float]:
    """A point on character ``column`` of paragraph ``line``, ``fraction`` across it."""
    edit = field.edit
    rows = edit._rows  # pyright: ignore[reportPrivateUsage]
    for index, row in enumerate(rows):
        if row.line == line and row.start <= column < row.end:
            left = row.xs[column - row.start]
            width = row.xs[column + 1 - row.start] - left
            origin = edit._origin  # pyright: ignore[reportPrivateUsage]
            height = edit._line_height  # pyright: ignore[reportPrivateUsage]
            return (
                origin.x + left + width * fraction,
                origin.y + (index + 0.5) * height,
            )
    raise AssertionError(f"no character {column} in line {line}")


@pytest.mark.parametrize(
    ("text", "column", "fraction", "expected"),
    [
        ("One two. Three", 2, 0.25, "One"),
        ("One two. Three", 2, 0.75, "One"),
        ("One two. Three", 3, 0.25, " "),
        ("One two. Three", 3, 0.75, " "),
        ("One two.", 6, 0.75, "two"),
        ("One two.", 7, 0.75, "."),
    ],
)
def test_a_double_click_selects_the_character_under_the_mouse(
    context: None,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    column: int,
    fraction: float,
    expected: str,
) -> None:
    field = _Field(monkeypatch, text)
    field.click(_char_point(field, 0, column, fraction), times=2)
    assert active_selection() == expected


def test_a_double_click_right_of_the_line_selects_its_last_word(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = _Field(monkeypatch, "One two")
    row = field.edit._rows[0]  # pyright: ignore[reportPrivateUsage]
    origin = field.edit._origin  # pyright: ignore[reportPrivateUsage]
    height = field.edit._line_height  # pyright: ignore[reportPrivateUsage]
    x = row.xs[-1] + 30.0
    field.click((origin.x + x, origin.y + height / 2), times=2)
    assert active_selection() == "two"


def test_a_double_click_at_the_end_of_a_wrapped_row(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "one two three four five six seven eight nine ten"
    field = _Field(monkeypatch, text, width=130.0)
    rows = field.rows
    assert len(rows) > 2
    line, _start, end = rows[1]
    assert text[end - 1] == " "
    last = end - 2
    first = last
    while first > 0 and (text[first - 1].isalnum() or text[first - 1] == "_"):
        first -= 1
    field.click(_char_point(field, line, last, 0.75), times=2)
    assert active_selection() == text[first : end - 1]


def test_a_single_click_keeps_the_caret_after_a_character(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = _Field(monkeypatch, "One two")
    field.click(_char_point(field, 0, 1, 0.75))
    assert field.caret == (0, 2)
    assert active_selection() == ""


# --- deleting and undo within the field --------------------------------------------------------


@pytest.mark.parametrize(
    ("keys", "text"),
    [
        ((_K.backspace,), "Onetwo\nThree"),
        ((_K.backspace, CTRL), "two\nThree"),
        ((_K.delete,), "One wo\nThree"),
        ((_K.delete, CTRL), "One \nThree"),
    ],
)
def test_deleting_and_undoing_it(
    field: _Field, keys: tuple[imgui.Key, ...], text: str
) -> None:
    field.put_caret(0, 4)
    field.press(*keys)
    assert field.shown_text == text
    field.press(_K.z, CTRL)
    assert field.shown_text == "One two\nThree"
    field.press(_K.z, CTRL, SHIFT)
    assert field.shown_text == text
    field.press(_K.z, CTRL)
    field.press(_K.y, CTRL)
    field.leave()
    assert field.text() == text
    assert len(field.commits) == 1


# --- clipboard ---------------------------------------------------------------------------------

_FORMATTED = (
    (Span("One "), Span("two", bold=True), Span(" three", italic=True)),
    (Span("Four", underline=True), Span(" five")),
)


@pytest.fixture
def formatted(context: None, monkeypatch: pytest.MonkeyPatch) -> _Field:
    return _Field(monkeypatch, _FORMATTED)


def _by_key(field: _Field, action: str) -> None:
    key = {"cut": _K.x, "copy": _K.c, "paste": _K.v}[action]
    field.press(key, CTRL)


def _by_older_key(field: _Field, action: str) -> None:
    key, modifier = {
        "cut": (_K.delete, SHIFT),
        "copy": (_K.insert, CTRL),
        "paste": (_K.insert, SHIFT),
    }[action]
    field.press(key, modifier)


def _by_menu(field: _Field, action: str) -> None:
    label = {
        "cut": S.RICH_TEXT_CUT,
        "copy": S.RICH_TEXT_COPY,
        "paste": S.RICH_TEXT_PASTE,
    }[action]
    field.click(point(field.edit, *field.caret), button=1)
    field.click(field.centers[label])


_CLIPBOARD = pytest.mark.parametrize("use", [_by_key, _by_older_key, _by_menu])


@_CLIPBOARD
def test_cut_and_paste_move_the_selection_with_its_format(
    formatted: _Field, use: object
) -> None:
    assert callable(use)
    formatted.select((0, 5), (1, 2))
    assert active_selection() == "wo three\nFo"
    use(formatted, "cut")
    assert imgui.get_clipboard_text() == "wo three\nFo"
    assert formatted.shown_text == "One tur five"
    assert active_selection() == ""
    formatted.press(_K.end, CTRL)
    use(formatted, "paste")
    # Still one edit of the element.
    assert formatted.commits == []
    formatted.leave()
    assert len(formatted.commits) == 1
    assert formatted.rich() == (
        (
            Span("One "),
            Span("t", bold=True),
            Span("ur", underline=True),
            Span(" five"),
            Span("wo", bold=True),
            Span(" three", italic=True),
        ),
        (Span("Fo", underline=True),),
    )


@_CLIPBOARD
def test_copy_changes_nothing_and_paste_replaces_the_selection(
    formatted: _Field, use: object
) -> None:
    assert callable(use)
    formatted.select((0, 4), (0, 7))
    use(formatted, "copy")
    assert imgui.get_clipboard_text() == "two"
    assert active_selection() == "two"
    formatted.leave()
    assert formatted.commits == []
    formatted.select((1, 5), (1, 9))
    use(formatted, "paste")
    formatted.leave()
    assert formatted.rich()[1] == (
        Span("Four", underline=True),
        Span(" "),
        Span("two", bold=True),
    )


def test_copied_text_keeps_its_format_in_another_element(formatted: _Field) -> None:
    formatted.select((0, 4), (0, 7))
    formatted.press(_K.c, CTRL)
    formatted.key = "B"
    formatted.frame()
    formatted.put_caret(0, 9)
    formatted.press(_K.v, CTRL)
    formatted.leave()
    assert formatted.rich("B") == ((Span("Text of B"), Span("two", bold=True)),)


def test_text_from_elsewhere_comes_without_a_format(formatted: _Field) -> None:
    formatted.select((0, 4), (0, 7))
    formatted.press(_K.c, CTRL)
    imgui.set_clipboard_text("{\\b x}\r\ny")
    formatted.put_caret(1, 9)
    formatted.press(_K.v, CTRL)
    formatted.leave()
    assert formatted.rich()[1:] == (
        (Span("Four", underline=True), Span(" five{\\b x}")),
        (Span("y"),),
    )


def test_without_a_selection_the_clipboard_stays(field: _Field) -> None:
    imgui.set_clipboard_text("kept")
    field.put_caret(0, 2)
    field.press(_K.c, CTRL)
    field.press(_K.x, CTRL)
    assert imgui.get_clipboard_text() == "kept"
    imgui.set_clipboard_text("")
    field.press(_K.v, CTRL)
    field.leave()
    assert field.commits == []


@_LEAVE
def test_a_field_left_has_no_selection_for_the_browser(
    field: _Field, leave: object
) -> None:
    assert callable(leave)
    field.select((0, 0), (0, 3))
    assert active_selection() == "One"
    leave(field)
    field.frame()
    assert active_selection() == ""
