"""Editing a comment: typing, deleting, formatting the selection and undo."""

from __future__ import annotations

from editor_gui.widgets.rich_document import BOLD, ITALIC, UNDERLINE, RichDocument
from xknxeditor.proj.core.rich_text import Span


def test_typing_and_paragraphs() -> None:
    doc = RichDocument()
    for ch in "Hello":
        doc.insert(ch)
    doc.insert("\n")
    doc.insert("World")
    assert doc.lines == ["Hello", "World"]
    assert doc.caret == (1, 5)
    doc.move_to((0, 5))
    doc.backspace(word=True)
    assert doc.lines == ["", "World"]
    doc.delete()
    assert doc.lines == ["World"]
    assert doc.rich_text() == ((Span("World"),),)
    doc.select_all()
    doc.delete_selection()
    assert doc.rich_text() == ()


def test_formatting_the_selection_and_what_is_typed_next() -> None:
    doc = RichDocument.from_rich_text(((Span("plain bold"),),))
    doc.move_to((0, 6))
    doc.move_to((0, 10), extend=True)
    assert not doc.active(BOLD)
    doc.toggle(BOLD)
    assert doc.active(BOLD)
    assert doc.rich_text() == ((Span("plain "), Span("bold", bold=True)),)
    # Typed after bold text, a character is bold; switched off, the next is not.
    doc.move_to((0, 10))
    doc.insert("!")
    doc.toggle(BOLD)
    doc.insert("?")
    assert doc.rich_text() == ((Span("plain "), Span("bold!", bold=True), Span("?")),)
    # Over two paragraphs, italic and underline add to bold.
    doc.insert("\n")
    doc.insert("next")
    doc.move_to((0, 6))
    doc.move_to((1, 2), extend=True)
    doc.toggle(ITALIC)
    doc.toggle(UNDERLINE)
    assert doc.rich_text() == (
        (
            Span("plain "),
            Span("bold!", bold=True, italic=True, underline=True),
            Span("?", italic=True, underline=True),
        ),
        (Span("ne", italic=True, underline=True), Span("xt")),
    )


def test_undo_takes_back_typing_at_once() -> None:
    doc = RichDocument()
    for ch in "abc":
        doc.insert(ch)
    doc.insert(" ")
    doc.select_all()
    doc.toggle(BOLD)
    assert doc.undo()
    assert doc.rich_text() == ((Span("abc "),),)
    assert doc.undo()
    assert doc.rich_text() == ()
    assert not doc.undo()
    assert doc.redo()
    assert doc.lines == ["abc "]


def test_typing_over_a_selection_uses_its_first_character() -> None:
    # Bold switched on for plain text, then typed over in both directions.
    for start, end in (((0, 6), (0, 10)), ((0, 10), (0, 6))):
        doc = RichDocument.from_rich_text(((Span("plain bold"),),))
        doc.move_to(start)
        doc.move_to(end, extend=True)
        doc.toggle(BOLD)
        doc.insert("x")
        assert doc.rich_text() == ((Span("plain "), Span("x", bold=True)),)
    # A bold word between plain text, typed over from either end, and typed on.
    for start, end in (((0, 6), (0, 10)), ((0, 10), (0, 6))):
        doc = RichDocument.from_rich_text(
            ((Span("plain "), Span("bold", bold=True), Span(" end")),)
        )
        doc.move_to(start)
        doc.move_to(end, extend=True)
        doc.insert("x")
        doc.insert("y")
        assert doc.rich_text() == (
            (Span("plain "), Span("xy", bold=True), Span(" end")),
        )
    # Mixed formats take the first character's format.
    doc = RichDocument.from_rich_text(
        ((Span("a", bold=True), Span("bc", italic=True)),)
    )
    doc.select_all()
    doc.insert("x")
    assert doc.rich_text() == ((Span("x", bold=True),),)
    # Plain text pasted over paragraphs takes the format too.
    doc = RichDocument.from_rich_text(((Span("bold", bold=True),),))
    doc.select_all()
    doc.insert("one\ntwo")
    assert doc.rich_text() == ((Span("one", bold=True),), (Span("two", bold=True),))


def test_selection_first_character_across_paragraphs() -> None:
    # Starting at the end of a paragraph, the next paragraph's first character counts.
    for start, end in (((0, 3), (1, 4)), ((1, 4), (0, 3))):
        doc = RichDocument.from_rich_text(((Span("one"),), (Span("bold", bold=True),)))
        doc.move_to(start)
        doc.move_to(end, extend=True)
        doc.insert("x")
        assert doc.rich_text() == ((Span("one"), Span("x", bold=True)),)
    # A selection of only paragraph ends keeps the typing format.
    doc = RichDocument.from_rich_text(((Span("ab", bold=True),), (Span("cd"),)))
    doc.move_to((0, 2))
    doc.move_to((1, 0), extend=True)
    doc.insert("x")
    assert doc.rich_text() == ((Span("ab", bold=True), Span("xcd")),)


def test_undo_after_typing_over_a_selection() -> None:
    doc = RichDocument.from_rich_text(
        ((Span("plain "), Span("bold", bold=True), Span(" end")),)
    )
    doc.move_to((0, 6))
    doc.move_to((0, 10), extend=True)
    doc.insert("x")
    doc.insert("y")
    assert doc.rich_text() == ((Span("plain "), Span("xy", bold=True), Span(" end")),)
    assert doc.undo()
    assert doc.rich_text() == ((Span("plain "), Span("bold", bold=True), Span(" end")),)


def test_words_and_rich_paste() -> None:
    doc = RichDocument.from_rich_text(((Span("one two"),), (Span("three"),)))
    assert doc.word_at((0, 5)) == ((0, 4), (0, 7))
    assert doc.right((0, 0), word=True) == (0, 4)
    assert doc.left((1, 0)) == (0, 7)
    doc.move_to((0, 4))
    doc.move_to((1, 2), extend=True)
    assert doc.selected_text() == "two\nth"
    copied = doc.selected_rich_text()
    doc.move_to((1, 5))
    doc.insert_rich(((Span("x", bold=True),), (Span("y"),)))
    assert doc.lines == ["one two", "threex", "y"]
    assert doc.rich_text()[1] == (Span("three"), Span("x", bold=True))
    assert copied == ((Span("two"),), (Span("th"),))
