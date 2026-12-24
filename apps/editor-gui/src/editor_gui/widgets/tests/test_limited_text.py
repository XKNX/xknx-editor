"""Typing and pasting into a field that takes a limited number of characters."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import limited_text
from editor_gui.widgets.strings import S
from editor_gui.widgets.tests._field_input import WIDTH, Fields, fields

__all__ = ["fields"]

_LIMIT = 10


class _Name:
    """The field "##name", stored when it is left, as the panels do."""

    def __init__(self, fields: Fields, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fields = fields
        self.name = self.buffer = ""
        self.stored: list[str] = []
        # What the message at the field says in the last frame.
        self.message = ""
        tell = limited_text._tell_at_field  # pyright: ignore[reportPrivateUsage]

        def told(message: str) -> None:
            self.message = message
            tell(message)

        monkeypatch.setattr(limited_text, "_tell_at_field", told)
        fields.draw = self._draw

    def _draw(self) -> None:
        self.message = ""
        imgui.set_next_item_width(WIDTH)
        _, self.buffer = limited_text.limited_input("##name", self.buffer, _LIMIT)
        if imgui.is_item_deactivated_after_edit() and self.buffer != self.name:
            self.name = self.buffer
            self.stored.append(self.name)
        if not imgui.is_item_active():
            self.buffer = self.name
        imgui.button("Other")

    def open(self, name: str) -> None:
        """Show ``name`` and put the cursor at its end."""
        self.name = self.buffer = name
        self.fields.frames(3)
        self.fields.edit("##name")
        self.fields.key(imgui.Key.end)

    def paste(self, text: str) -> None:
        imgui.set_clipboard_text(text)
        self.fields.key(imgui.Key.v, imgui.Key.mod_ctrl)

    def left(self, count: int) -> None:
        for _ in range(count):
            self.fields.key(imgui.Key.left_arrow)

    def undo(self) -> None:
        self.fields.key(imgui.Key.z, imgui.Key.mod_ctrl)

    def leave(self) -> None:
        self.fields.click("Other")


@pytest.fixture
def name(fields: Fields, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Name]:
    clipboard = [""]
    platform = imgui.get_platform_io()
    platform.platform_set_clipboard_text_fn = lambda _ctx, text: clipboard.__setitem__(
        0, text
    )
    platform.platform_get_clipboard_text_fn = lambda _ctx: clipboard[0]
    limited_text.take_notices()
    yield _Name(fields, monkeypatch)
    limited_text.take_notices()


_CUT = S.TEXT_CUT.format(limit=_LIMIT)


def test_typing_ends_at_the_limit(name: _Name) -> None:
    name.open("")
    name.fields.type("ABCDEFGHIJ")
    assert name.buffer == "ABCDEFGHIJ"
    assert name.message == ""
    name.fields.type("ABCDEFGHIJK")
    assert name.buffer == "ABCDEFGHIJ"
    assert name.message == _CUT
    name.leave()
    assert name.stored == ["ABCDEFGHIJ"]
    assert limited_text.take_notices() == [_CUT]
    assert limited_text.take_notices() == []


def test_a_message_goes_once_there_is_room_again(name: _Name) -> None:
    name.open("ABCDEFGHIJ")
    name.fields.type("ABCDEFGHIJK")
    name.fields.key(imgui.Key.backspace)
    assert name.message == ""
    name.leave()
    assert name.stored == ["ABCDEFGHI"]
    assert limited_text.take_notices() == []


@pytest.mark.parametrize(
    ("pasted", "kept"),
    [
        ("0123456789", "0123456789"),
        ("0123456789abc", "0123456789"),
        ("äöüÄÖÜßéñç", "äöüÄÖÜßéñç"),
        ("äöüÄÖÜßéñçx", "äöüÄÖÜßéñç"),
        ("😀" * 10, "😀" * 10),
        ("😀" * 11, "😀" * 10),
    ],
)
def test_pasting_keeps_what_fits_in_characters(
    name: _Name, pasted: str, kept: str
) -> None:
    name.open("")
    name.paste(pasted)
    assert name.buffer == kept
    assert name.message == (_CUT if pasted != kept else "")
    name.leave()
    assert name.stored == [kept]


def test_pasting_in_the_middle_keeps_the_end(name: _Name) -> None:
    name.open("Lüster")
    name.left(3)
    name.paste("-ä😀ö-😀")
    assert name.buffer == "Lüs-ä😀öter"
    # The cursor is behind what was pasted.
    name.fields.key(imgui.Key.backspace)
    name.fields.key(imgui.Key.x)
    assert name.buffer == "Lüs-ä😀ter"
    name.leave()
    assert name.stored == ["Lüs-ä😀ter"]


def test_a_text_too_long_before_stays_until_it_is_changed(name: _Name) -> None:
    long = "Ä" * 15
    name.open(long)
    assert name.buffer == long
    assert name.message == S.TEXT_TOO_LONG.format(length=15, limit=10)
    name.leave()
    assert name.buffer == name.name == long
    assert name.stored == []
    assert limited_text.take_notices() == []


def test_a_text_too_long_before_can_only_get_shorter(name: _Name) -> None:
    long = "ABCDEFGHIJKLMNO"
    name.open(long)
    name.paste("xyz")
    assert name.buffer == long
    for _ in range(3):
        name.fields.key(imgui.Key.backspace)
    assert name.message == S.TEXT_TOO_LONG.format(length=12, limit=10)
    name.paste("xyz")
    assert name.buffer == "ABCDEFGHIJKL"
    # Left before it is short enough: the name stays, and the user is told.
    name.leave()
    assert name.stored == []
    assert name.buffer == long
    assert limited_text.take_notices() == [
        S.TEXT_NOT_STORED.format(length=12, limit=10)
    ]


def test_a_shortened_text_is_stored(name: _Name) -> None:
    name.open("ABCDEFGHIJKLMNO")
    for _ in range(5):
        name.fields.key(imgui.Key.backspace)
    assert name.message == ""
    name.leave()
    assert name.stored == ["ABCDEFGHIJ"]
    assert limited_text.take_notices() == []


def test_undo_brings_a_long_text_back(name: _Name) -> None:
    long = "ABCDEFGHIJKLMNO"
    name.open(long)
    name.fields.key(imgui.Key.a, imgui.Key.mod_ctrl)
    name.fields.key(imgui.Key.delete)
    assert name.buffer == ""
    name.undo()
    assert name.buffer == long
    name.leave()
    assert name.stored == []
    assert limited_text.take_notices() == []


def test_escape_restores_the_text(name: _Name) -> None:
    long = "ABCDEFGHIJKLMNO"
    name.open(long)
    name.fields.key(imgui.Key.backspace)
    name.fields.key(imgui.Key.escape)
    name.fields.frames(3)
    assert name.buffer == name.name == long
    assert limited_text.take_notices() == []


def test_another_text_in_the_field_starts_anew(name: _Name) -> None:
    name.open("ABCDEFGHIJKLMNO")
    name.leave()
    name.open("Short")
    name.paste("0123456789")
    assert name.buffer == "Short01234"
