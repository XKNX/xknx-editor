"""Typing in an open drop-down, and how many rows it shows, with real mouse and keyboard input."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import combo as combo_module
from editor_gui.widgets import parameter_widgets
from editor_gui.widgets.combo import begin_combo, combo, combo_entry, end_combo
from editor_gui.widgets.icons import Icon
from editor_gui.widgets.tests._field_input import Fields, fields
from xknxeditor.prod.parser_v2.ui import EnumWidget
from xknxeditor.prod.parser_v2.ui.parameter import EnumChoice

__all__ = ["fields"]


class Choice:
    """A drop-down of ``items`` at the height ``top`` of a 500 by 700 window."""

    def __init__(self, fields: Fields, items: list[str], current: int = 0) -> None:
        self.fields = fields
        self.items = items
        self.current = current
        self.chosen: list[int] = []
        self.top = 40.0
        self.render: Callable[[], None] = self._render
        fields.draw = self._draw
        fields.frames(3)

    def _draw(self) -> None:
        imgui.set_cursor_pos_y(self.top)
        imgui.set_next_item_width(200)
        self.render()

    def _render(self) -> None:
        changed, self.current = combo("##choice", self.current, self.items)
        if changed:
            self.chosen.append(self.current)

    def open(self) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(50, self.top + 5)
        self.fields.frames(2)
        self.fields.button(True)
        self.fields.button(False)
        # Away from the list, so that the pointer chooses nothing.
        io.add_mouse_pos_event(490, 5)
        self.fields.frames(3)
        assert self.is_open

    def type(self, text: str) -> None:
        io = imgui.get_io()
        for char in text:
            # As on a real keyboard, the space is a key too.
            if char == " ":
                io.add_key_event(imgui.Key.space, True)
            io.add_input_character(ord(char))
            self.fields.frames()
            if char == " ":
                io.add_key_event(imgui.Key.space, False)
            self.fields.frames()

    def wait(self, seconds: float) -> None:
        self.fields.frames(round(seconds * 60))

    def enter(self) -> None:
        self.fields.key(imgui.Key.enter)

    @property
    def is_open(self) -> bool:
        return imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup_id | imgui.PopupFlags_.any_popup_level
        )

    @property
    def window(self) -> imgui.internal.Window:
        return next(
            window
            for window in imgui.get_current_context().windows
            if window.name.startswith("##Combo")
        )

    @property
    def rows(self) -> float:
        """How many entries fit into the open list."""
        style = imgui.get_style()
        row = imgui.get_font_size() + style.item_spacing.y
        return (self.window.size.y - 2 * combo_module.list_padding()) / row

    @property
    def at(self) -> str:
        """The entry with the keyboard, which has to be in view."""
        context = imgui.get_current_context()
        inner = self.window.inner_rect
        for label, (_left, top, _right, bottom) in self.fields.rects.items():
            if imgui.internal.im_hash_str(label, 0, self.window.id_) == context.nav_id:
                assert inner.min.y <= top and bottom <= inner.max.y
                return label.split("##")[0]
        return ""


SCENES = [f"Scene {number}" for number in range(1, 65)]
WORDS = ["Attic", "Hall", "Zone 1", "Cellar", "zebra", "Zone 2", "Small hall"]


def test_typing_goes_to_the_next_entry_that_starts_with_it(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    choice.type("Z")
    assert choice.at == "Zone 1"
    choice.type("e")
    assert choice.at == "zebra"
    assert choice.chosen == []
    choice.enter()
    assert choice.chosen == [4]
    assert not choice.is_open


def test_without_one_it_goes_to_the_first_that_contains_it(fields: Fields) -> None:
    choice = Choice(fields, SCENES, 40)
    choice.open()
    assert choice.at == "Scene 41"
    choice.type("27")
    assert choice.at == "Scene 27"


def test_the_same_letter_again_goes_to_the_next_match(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    seen: list[str] = []
    for _ in range(4):
        choice.type("z")
        seen.append(choice.at)
    assert seen == ["Zone 1", "zebra", "Zone 2", "Zone 1"]


def test_the_same_letter_again_goes_on_among_those_that_contain_it(
    fields: Fields,
) -> None:
    choice = Choice(fields, ["None", "Relay", "Array", "Off"])
    choice.open()
    seen: list[str] = []
    for _ in range(3):
        choice.type("y")
        seen.append(choice.at)
    assert seen == ["Relay", "Array", "Relay"]


def test_the_same_digit_again_is_a_number_if_there_is_one(fields: Fields) -> None:
    choice = Choice(fields, SCENES)
    choice.open()
    choice.type("22")
    assert choice.at == "Scene 22"

    choice.fields.key(imgui.Key.escape)
    choice.items = ["Off", "1 s", "10 s", "100 s"]
    choice.current = 0
    choice.open()
    choice.type("1")
    assert choice.at == "1 s"
    choice.type("1")
    assert choice.at == "10 s"


def test_a_second_without_a_key_starts_anew(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    choice.type("z")
    choice.wait(0.7)
    choice.type("e")
    assert choice.at == "zebra"
    choice.wait(1.2)
    choice.type("c")
    assert choice.at == "Cellar"


def test_a_space_belongs_to_what_is_typed(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    choice.type("zone 2")
    assert choice.at == "Zone 2"
    assert choice.is_open and choice.chosen == []
    # Alone it chooses the entry, as before.
    choice.wait(1.2)
    choice.type(" ")
    assert choice.chosen == [5]


def test_escape_closes_without_a_change(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    choice.type("z")
    fields.key(imgui.Key.escape)
    assert not choice.is_open
    assert choice.chosen == []
    # What was typed is forgotten.
    choice.open()
    assert choice.at == "Attic"
    choice.type("h")
    assert choice.at == "Hall"


def test_typing_without_a_match_stays(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    choice.type("x")
    assert choice.at == "Attic"
    assert choice.is_open


def test_entries_that_cannot_be_chosen_are_passed_over(fields: Fields) -> None:
    choice = Choice(fields, [])
    picked: list[str] = []

    def render() -> None:
        if begin_combo("##choice", "Zero"):
            for name in ("Zero", "Zone 1", "Zone 2"):
                imgui.begin_disabled(name == "Zone 1")
                if combo_entry(name, name == "Zero"):
                    picked.append(name)
                imgui.end_disabled()
            end_combo()

    choice.render = render
    choice.open()
    choice.type("zo")
    choice.enter()
    assert picked == ["Zone 2"]


def test_text_typed_into_a_field_of_the_list_stays_there(fields: Fields) -> None:
    choice = Choice(fields, [])
    typed = [""]

    def render() -> None:
        if begin_combo("##choice", "Attic"):
            if imgui.is_window_appearing():
                imgui.set_keyboard_focus_here()
            typed[0] = imgui.input_text("##filter", typed[0])[1]
            for name in WORDS:
                combo_entry(name)
            end_combo()

    choice.render = render
    choice.open()
    choice.type("zone 2")
    assert typed == ["zone 2"]
    assert choice.at == ""


def test_entries_with_an_icon_are_found_by_their_text(
    fields: Fields, monkeypatch: pytest.MonkeyPatch
) -> None:
    choices = tuple(
        EnumChoice(value, name, f"C-{value}")
        for value, name in enumerate(["Lamp", "Red", "Blind"])
    )
    icon = Icon(imgui.ImTextureRef(1), tinted=True)
    monkeypatch.setattr(parameter_widgets, "_choice_icon", lambda _choice: icon)
    fields.show(EnumWidget(choices=choices, base=None), "0")
    fields.click("##p0")
    fields.move("##p0")
    imgui.get_io().add_input_character(ord("b"))
    fields.frames(2)
    assert fields.stored == []
    fields.key(imgui.Key.enter)
    assert fields.stored == ["2"]


def test_a_long_list_shows_twenty_rows_with_the_chosen_entry(fields: Fields) -> None:
    choice = Choice(fields, SCENES, 50)
    choice.open()
    assert choice.rows == pytest.approx(20)
    assert choice.at == "Scene 51"


def test_a_short_list_is_as_high_as_its_entries(fields: Fields) -> None:
    choice = Choice(fields, WORDS)
    choice.open()
    assert choice.rows == pytest.approx(len(WORDS), abs=0.5)


@pytest.mark.parametrize("top", [20.0, 150.0, 280.0])
def test_a_long_list_stays_in_a_low_window(fields: Fields, top: float) -> None:
    imgui.get_io().display_size = imgui.ImVec2(1000, 320)
    choice = Choice(fields, SCENES, 63)
    choice.top = top
    fields.frames(2)
    choice.open()
    window = choice.window
    assert window.pos.y >= 0
    assert window.pos.y + window.size.y <= 320
    assert 8 <= round(choice.rows, 3) < 20
    assert choice.at == "Scene 64"


def test_a_height_of_its_own_is_kept(fields: Fields) -> None:
    choice = Choice(fields, [])

    def render() -> None:
        imgui.set_next_window_size_constraints(
            imgui.ImVec2(0, 0), imgui.ImVec2(imgui.FLT_MAX, 60)
        )
        if begin_combo("##choice", ""):
            for name in SCENES:
                combo_entry(name)
            end_combo()

    choice.render = render
    choice.open()
    assert choice.window.size.y == 60
