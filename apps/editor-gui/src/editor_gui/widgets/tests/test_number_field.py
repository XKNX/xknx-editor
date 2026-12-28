"""The field for a number that chooses what an action reaches, used with mouse and keyboard."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.number_field import number_field

from ._field_input import Fields
from ._field_input import fields as fields

RANGE = "Enter a value from 1 to 64."


class Lamp:
    """The number of a lamp in a field, with a button that acts on it and one for another."""

    def __init__(self, fields: Fields) -> None:
        self.fields = fields
        self.value: int | None = 5
        self.maximum = 64
        self.texts: dict[str, str] = {}
        self.used: list[int | None] = []
        fields.draw = self.draw
        fields.frames(3)

    def draw(self) -> None:
        if imgui.button("Choose 7"):
            self.value = 7
        self.value = number_field(
            "Lamp", self.value, 1, self.maximum, self.texts, "lamp"
        )
        imgui.begin_disabled(self.value is None)
        if imgui.button("Switch"):
            self.used.append(self.value)
        imgui.end_disabled()

    def type(self, text: str) -> None:
        self.fields.edit("##number")
        self.fields.type(text)

    @property
    def refused(self) -> bool:
        return RANGE in self.shown

    @property
    def shown(self) -> list[str]:
        return _texts


_texts: list[str] = []


@pytest.fixture
def lamp(fields: Fields, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lamp]:
    wrapped = imgui.text_wrapped
    new_frame = imgui.new_frame

    def text(shown: str) -> None:
        _texts.append(shown)
        wrapped(shown)

    def frame() -> None:
        _texts.clear()
        new_frame()

    monkeypatch.setattr(imgui, "text_wrapped", text)
    monkeypatch.setattr(imgui, "new_frame", frame)
    yield Lamp(fields)


def test_every_number_in_the_range_is_taken_as_typed(lamp: Lamp) -> None:
    for number in range(1, 65):
        lamp.type(str(number))
        lamp.fields.click("Switch")
    assert lamp.used == list(range(1, 65))
    assert not lamp.refused


OUT_OF_RANGE = ["65", "0", "-1", "", "-", "4294967301", "9" * 60, "5*2", "5.5"]


@pytest.mark.parametrize("typed", OUT_OF_RANGE)
@pytest.mark.parametrize("enter", [True, False])
def test_what_is_out_of_range_is_not_used(lamp: Lamp, typed: str, enter: bool) -> None:
    lamp.type(typed)
    if enter:
        lamp.fields.key(imgui.Key.enter)
    lamp.fields.click("Switch")
    assert lamp.value is None and not lamp.used
    assert lamp.refused
    assert lamp.texts == {"lamp": typed}
    lamp.type("12")
    lamp.fields.click("Switch")
    assert lamp.used == [12]
    assert not lamp.refused and not lamp.texts


def test_what_was_typed_can_be_corrected(lamp: Lamp) -> None:
    lamp.type("640")
    lamp.fields.key(imgui.Key.enter)
    lamp.fields.edit("##number")
    lamp.fields.key(imgui.Key.end)
    lamp.fields.key(imgui.Key.backspace)
    assert lamp.value == 64 and not lamp.refused


def test_escape_brings_the_number_back(lamp: Lamp) -> None:
    lamp.type("99")
    assert lamp.refused
    lamp.fields.key(imgui.Key.escape)
    assert lamp.value == 5 and not lamp.refused


def test_plus_and_minus_stay_in_the_range(lamp: Lamp) -> None:
    lamp.fields.click("+")
    assert lamp.value == 6
    lamp.fields.click("-")
    assert lamp.value == 5
    lamp.type("63")
    lamp.fields.click("+")
    assert lamp.value == 64
    lamp.fields.click("+")
    assert lamp.value == 64 and not lamp.refused
    lamp.type("1")
    lamp.fields.click("-")
    assert lamp.value == 1 and not lamp.refused


@pytest.mark.parametrize(
    ("typed", "sign", "number"),
    [("99", "-", 64), ("99", "+", None), ("-5", "+", 1), ("", "+", None)],
)
def test_plus_and_minus_after_a_number_out_of_range(
    lamp: Lamp, typed: str, sign: str, number: int | None
) -> None:
    lamp.type(typed)
    lamp.fields.click(sign)
    assert lamp.value == number
    assert lamp.refused == (number is None)


@pytest.mark.parametrize("typed", ["12", "99", ""])
def test_a_number_chosen_elsewhere_replaces_what_was_typed(
    lamp: Lamp, typed: str
) -> None:
    lamp.type(typed)
    lamp.fields.click("Choose 7")
    assert lamp.value == 7 and not lamp.refused
    lamp.fields.click("Switch")
    assert lamp.used == [7]


def test_what_was_refused_is_taken_once_the_range_has_it(lamp: Lamp) -> None:
    lamp.type("99")
    lamp.fields.key(imgui.Key.enter)
    lamp.maximum = 128
    lamp.fields.frames(2)
    assert lamp.value == 99 and not lamp.refused


def test_the_range_is_readable_in_a_table_cell(
    fields: Fields, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window goes on beside the cell, but the text ends with it."""
    wrapped = imgui.text_wrapped
    drawn: list[tuple[float, float, float]] = []
    cells: list[tuple[float, float]] = []

    def text(shown: str) -> None:
        wrapped(shown)
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        drawn.append((low.x, high.x, high.y - low.y))

    monkeypatch.setattr(imgui, "text_wrapped", text)
    texts = {"cell": "65"}

    def draw() -> None:
        drawn.clear()
        cells.clear()
        assert imgui.begin_table("rows", 4, imgui.TableFlags_.borders)
        imgui.table_next_row()
        imgui.table_next_column()
        left = imgui.get_cursor_screen_pos().x
        cells.append((left, left + imgui.get_content_region_avail().x))
        imgui.set_next_item_width(-1)
        assert number_field("##cell", None, 1, 64, texts, "cell") is None
        for _ in range(3):
            imgui.table_next_column()
            imgui.text("beside")
        imgui.end_table()

    fields.draw = draw
    fields.frames(3)
    ((left, right, height),) = drawn
    ((cell_left, cell_right),) = cells
    assert cell_left <= left and right <= cell_right + 1
    # A few words in a line, not a letter.
    assert height <= 4 * imgui.get_text_line_height_with_spacing()
