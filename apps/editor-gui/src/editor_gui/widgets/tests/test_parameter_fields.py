"""Entering values into parameter fields, with real mouse and keyboard input: what is entered is
stored once and as the parameter expects it, and nothing is stored that nobody entered."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import parameter_widgets, value_pickers
from editor_gui.widgets.project_session import drop_active_edit
from editor_gui.widgets.strings import S
from editor_gui.widgets.tests._field_input import Fields, fields
from editor_gui.widgets.tests._tree_input import RIGHT
from xknxeditor.app.regional import RegionalFormat
from xknxeditor.namespaces.intermediate import (
    ParameterTypeTypeColorSpace,
    ParameterTypeTypeDateEncoding,
    ParameterTypeTypeFloatEncoding,
    ParameterTypeTypeRestrictionBase,
    ParameterTypeTypeTimeUihint,
    ParameterTypeTypeTimeUnit,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    ColorWidget,
    DateWidget,
    EnumChoice,
    EnumWidget,
    FloatSliderWidget,
    FloatWidget,
    NumberSliderWidget,
    NumberWidget,
    ProgressBarWidget,
    TextWidget,
    TimeWidget,
)

__all__ = ["fields"]

_IEEE = ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE
_NUMBER = NumberWidget(min=-10, max=255)
_FLOAT = FloatWidget(min=-5.5, max=100.5, encoding=_IEEE)
_SLIDER = NumberSliderWidget(min=0, max=100)
_FLOAT_SLIDER = FloatSliderWidget(min=0.0, max=10.0, encoding=_IEEE)
_COLOR = ColorWidget(ParameterTypeTypeColorSpace.RGB)
_DATE = DateWidget(ParameterTypeTypeDateEncoding.DPT_11)
_DAY = DateWidget(ParameterTypeTypeDateEncoding.DPT_11, display_the_year=False)
_CHOICES = (
    EnumChoice(value=3, label="Off", id="a"),
    EnumChoice(value=7, label="On", id="b"),
    EnumChoice(value=9, label="Toggle", id="c"),
)
_ENUM = EnumWidget(_CHOICES, ParameterTypeTypeRestrictionBase.VALUE)
_RADIO = EnumWidget(_CHOICES[:2], ParameterTypeTypeRestrictionBase.VALUE, radio=True)


def _time(
    unit: ParameterTypeTypeTimeUnit,
    hint: ParameterTypeTypeTimeUihint | None,
    low: int = 0,
    high: int = 10_000_000,
) -> TimeWidget:
    return TimeWidget(unit=unit, min=low, max=high, hint=hint)


_U = ParameterTypeTypeTimeUnit
_H = ParameterTypeTypeTimeUihint
_HHMMSS = _time(_U.SECONDS, _H.DURATION_HHMMSS, 60, 7200)


@pytest.fixture(autouse=True)
def _german(monkeypatch: pytest.MonkeyPatch) -> None:
    """A decimal comma and a day-first date, on every system."""
    german = RegionalFormat(
        decimal=",", group=".", short_date="dd.MM.yyyy", day_month="d. MMMM"
    )
    for module in (parameter_widgets, value_pickers):
        monkeypatch.setattr(module, "regional_format", lambda: german)


# --- Fields to type into ---------------------------------------------------


@pytest.mark.parametrize(
    ("widget", "value", "text", "stored"),
    [
        (_NUMBER, "10", "42", "42"),
        (_NUMBER, "10", "-10", "-10"),
        (_NUMBER, "10", "255", "255"),
        # Beyond the limits.
        (_NUMBER, "10", "-11", "-10"),
        (_NUMBER, "10", "256", "255"),
        (ProgressBarWidget(min=0, max=100), "10", "101", "100"),
        # A factor and an offset of the parameter type are not applied: the number is as stored.
        (NumberWidget(0, 255, display_factor=0.1, display_offset=5.0), "10", "42", "42"),
        (_FLOAT, "1", "2,5", "2.5"),
        (_FLOAT, "1", "2.5", "2.5"),
        (_FLOAT, "1", "0,1", "0.1"),
        (_FLOAT, "1", "-5,6", "-5.5"),
        (_FLOAT, "1", "1.000,5", "100.5"),
        (FloatWidget(0, 9, _IEEE, display_factor=0.01), "1", "0,07", "0.07"),
        (TextWidget(), "Hall", "Kitchen", "Kitchen"),
        (TextWidget(), "Hall", "", ""),
        (_HHMMSS, "3600", "01:01:01", "3661"),
        (_HHMMSS, "3600", "00:00:59", "60"),
        (_HHMMSS, "3600", "02:00:01", "7200"),
        (_time(_U.MILLISECONDS, _H.TIME_MMSSFFF), "0", "1:02.003", "62003"),
        (_time(_U.TEN_MILLISECONDS, _H.TIME_SSFF), "0", "1.15", "115"),
        (_time(_U.HUNDRED_MILLISECONDS, _H.TIME_SSF), "0", "16,1", "161"),
        (_time(_U.MINUTES, _H.TIME_DHHMM), "0", "2 03:04", "3064"),
        # Without a format: a number of the unit.
        (_time(_U.SECONDS, None, 0, 90), "5", "91", "90"),
        (_COLOR, "#FF0000", "#00b050", "#00B050"),
        (_COLOR, "#FF0000", "00B050", "#00B050"),
        (_DATE, "2026-12-24", "29.02.2028", "2028-02-29"),
        (_DAY, "2028-12-24", "29. February", "2028-02-29"),
        (_DAY, "2026-12-24", "1.3", "2026-03-01"),
    ],
)  # fmt: skip
def test_a_typed_value_is_stored_once(
    fields: Fields, widget: Any, value: str, text: str, stored: str
) -> None:
    fields.show(widget, value)
    fields.enter(text)
    assert fields.stored == [stored]


@pytest.mark.parametrize(
    ("widget", "value", "text"),
    [
        (_NUMBER, "10", ""),
        (_NUMBER, "10", "-"),
        (_NUMBER, "10", "1.5"),
        (NumberWidget(5, 255), "10", ""),
        (_FLOAT, "1", ""),
        (_FLOAT, "1", "abc"),
        # The separators of another language, and two decimal ones.
        (_FLOAT, "1", "1,000.5"),
        (_FLOAT, "1", "1,5,5"),
        (_HHMMSS, "3600", ""),
        (_HHMMSS, "3600", "soon"),
        (_HHMMSS, "3600", "01:01"),
        (_COLOR, "#FF0000", ""),
        (_COLOR, "#FF0000", "#12345"),
        (_COLOR, "#FF0000", "red"),
        (_DATE, "2026-12-24", ""),
        (_DATE, "2026-12-24", "29.02.2026"),
        (_DATE, "2026-12-24", "tomorrow"),
        # The date keeps its year, which the field does not show and which is no leap year.
        (_DAY, "2026-12-24", "29. February"),
    ],
)
@pytest.mark.parametrize("differs", [False, True])
def test_a_text_that_is_no_value_is_not_stored(
    fields: Fields, widget: Any, value: str, text: str, differs: bool
) -> None:
    fields.show(widget, value, differs=differs)
    fields.enter(text)
    assert fields.stored == []


@pytest.mark.parametrize(
    ("widget", "value"),
    [
        (_NUMBER, "10"),
        (_NUMBER, "300"),  # beyond the limits
        (_FLOAT, "1.5"),
        (_FLOAT, "0.12345678901234567"),  # shown with 15 digits
        (_FLOAT, "500"),
        (TextWidget(), "Hall"),
        (_HHMMSS, "3600"),
        (_time(_U.SECONDS, _H.DURATION_HHMM), "95"),  # shown as 00:01
        (_time(_U.MILLISECONDS, _H.TIME_SSF), "1234"),  # shown as 01.2
        (_time(_U.SECONDS, None, 0, 90), "95"),
        (_COLOR, "#ff0000"),
        (_DATE, "2026-12-24"),
        (_DAY, "2026-12-24"),
    ],
)
@pytest.mark.parametrize("differs", [False, True])
def test_looking_at_a_field_stores_nothing(
    fields: Fields, widget: Any, value: str, differs: bool
) -> None:
    fields.show(widget, value, differs=differs)
    # Clicked into and left with Enter, with Escape, and by a click elsewhere.
    fields.edit()
    fields.key(imgui.Key.enter)
    fields.edit()
    fields.key(imgui.Key.escape)
    fields.edit()
    imgui.get_io().add_mouse_pos_event(480, 680)
    fields.frames()
    fields.button(True)
    fields.button(False)
    assert fields.stored == []
    # Typed into, then taken back.
    fields.edit()
    fields.type("7")
    fields.key(imgui.Key.escape)
    assert fields.stored == []


def test_a_click_elsewhere_stores_the_typed_value(fields: Fields) -> None:
    fields.show(_NUMBER, "10")
    fields.show(TextWidget(), "Hall")
    fields.edit("##p0")
    fields.type("42")
    fields.click("##p1")
    assert fields.stored == ["42"]


# --- Arrows beside a number ------------------------------------------------


@pytest.mark.parametrize(
    ("value", "arrow", "stored"),
    [
        ("10", "##spin0_p0", ["15"]),
        ("10", "##spin1_p0", ["5"]),
        ("253", "##spin0_p0", ["255"]),
        ("-8", "##spin1_p0", ["-10"]),
        ("255", "##spin0_p0", []),
        ("-10", "##spin1_p0", []),
        ("none", "##spin0_p0", []),
    ],
)
def test_an_arrow_is_one_step_within_the_limits(
    fields: Fields, value: str, arrow: str, stored: list[str]
) -> None:
    fields.show(NumberWidget(min=-10, max=255, increment=5), value)
    fields.click(arrow)
    assert fields.stored == stored


@pytest.mark.parametrize(("text", "stored"), [("50", "51"), ("", "11")])
def test_an_arrow_counts_from_the_typed_number(
    fields: Fields, text: str, stored: str
) -> None:
    fields.show(_NUMBER, "10")
    fields.edit()
    fields.type(text)
    fields.click("##spin0_p0")
    assert fields.stored == [stored]


def test_a_held_arrow_goes_on(fields: Fields) -> None:
    fields.show(_NUMBER, "10")
    fields.move("##spin0_p0")
    fields.button(True)
    fields.frames(60)
    fields.button(False)
    assert len(fields.stored) > 3
    assert fields.stored == [str(11 + n) for n in range(len(fields.stored))]


def test_the_arrows_do_nothing_while_the_devices_differ(fields: Fields) -> None:
    fields.show(_NUMBER, "10", differs=True)
    fields.click("##spin0_p0")
    assert fields.stored == []


# --- Sliders ---------------------------------------------------------------


def _drag(fields: Fields, start: float, *stops: float) -> None:
    fields.move("##p0", start)
    fields.button(True)
    for stop in stops:
        fields.move("##p0", stop)
    assert fields.stored == []  # only when it is released
    fields.button(False)


@pytest.mark.parametrize(
    ("widget", "stops", "stored"),
    [
        (_SLIDER, (0.8, 1.0), "100"),
        (_SLIDER, (0.2, 0.0), "0"),
        # The pointer beyond the ends.
        (_SLIDER, (3.0,), "100"),
        (_SLIDER, (-1.0,), "0"),
        (_FLOAT_SLIDER, (1.5,), "10"),
        # The largest value can be reached, also when it is no whole number of steps away.
        (NumberSliderWidget(min=1, max=100, increment=10), (1.5,), "100"),
        (FloatSliderWidget(0.0, 1.0, _IEEE, increment=0.3), (0.9,), "0.9"),
    ],
)
def test_a_dragged_slider_is_stored_once_when_released(
    fields: Fields, widget: Any, stops: tuple[float, ...], stored: str
) -> None:
    fields.show(widget, "50" if widget.max == 100 else "0.5")
    _drag(fields, 0.5, *stops)
    assert fields.stored == [stored]


def test_a_dragged_float_is_no_longer_than_it_is_precise(fields: Fields) -> None:
    fields.show(FloatSliderWidget(0.0, 0.7, _IEEE), "0.1")
    _drag(fields, 0.5, 0.63)
    assert len(fields.stored) == 1
    assert len(fields.stored[0]) <= len("0.123456789")
    assert float(fields.stored[0]) == pytest.approx(0.7 * 0.63, abs=0.02)


@pytest.mark.parametrize(
    ("widget", "value", "text", "stored"),
    [
        (_SLIDER, "10", "42", ["42"]),
        (_SLIDER, "10", "101", ["100"]),
        (_SLIDER, "10", "-1", ["0"]),
        (_SLIDER, "10", "", []),
        (_SLIDER, "10", "x", []),
        (_SLIDER, "10", "10", []),
        (NumberSliderWidget(min=0, max=100, increment=5), "10", "42", ["40"]),
        (NumberSliderWidget(min=0, max=2**31), "10", "16777217", ["16777217"]),
        (_FLOAT_SLIDER, "1", "0,1", ["0.1"]),
        (_FLOAT_SLIDER, "1", "0.123456789", ["0.123456789"]),
        (_FLOAT_SLIDER, "1", "10,5", ["10"]),
        (FloatSliderWidget(0.0, 1.0, _IEEE, increment=0.1), "1", "0,3", ["0.3"]),
    ],
)
def test_a_number_typed_into_a_slider(
    fields: Fields, widget: Any, value: str, text: str, stored: list[str]
) -> None:
    fields.show(widget, value)
    fields.edit_slider()
    fields.type(text)
    assert fields.stored == []
    fields.key(imgui.Key.enter)
    assert fields.stored == stored


@pytest.mark.parametrize("text", ["0,1", "0.1"])
def test_a_decimal_typed_into_a_slider_where_the_system_writes_a_comma(
    fields: Fields, text: str
) -> None:
    imgui.get_platform_io().platform_locale_decimal_point = ord(",")
    fields.show(_FLOAT_SLIDER, "1")
    fields.edit_slider()
    fields.type(text)
    fields.key(imgui.Key.enter)
    assert fields.stored == ["0.1"]


@pytest.mark.parametrize(
    ("widget", "value"),
    [
        (_SLIDER, "50"),
        (_SLIDER, "300"),
        (_SLIDER, "none"),
        (_FLOAT_SLIDER, "5.0004"),  # its text field shows 5.000
        (FloatSliderWidget(0.0, 10.0, _IEEE, increment=1.0), "5.4"),
    ],
)
@pytest.mark.parametrize("differs", [False, True])
def test_looking_at_a_slider_stores_nothing(
    fields: Fields, widget: Any, value: str, differs: bool
) -> None:
    fields.show(widget, value, differs=differs)
    fields.edit_slider()
    fields.key(imgui.Key.enter)
    fields.edit_slider()
    fields.type("7")
    fields.key(imgui.Key.escape)
    assert fields.stored == []


def test_a_click_on_the_grip_of_a_slider_stores_nothing(fields: Fields) -> None:
    fields.show(FloatSliderWidget(0.0, 10.0, _IEEE, increment=1.0), "5.04")
    fields.click("##p0", 0.505)
    assert fields.stored == []


@pytest.mark.parametrize("other", ["##p0", "##p2"])
def test_a_click_into_another_field_stores_what_was_typed_into_a_slider(
    fields: Fields, other: str
) -> None:
    fields.show(TextWidget(), "Hall")
    fields.show(_SLIDER, "10")
    fields.show(TextWidget(), "Hall")
    fields.edit_slider("##p1")
    fields.type("42")
    fields.click(other)
    assert fields.stored == ["42"]


def test_a_slider_left_while_typing_does_not_store_when_shown_again(
    fields: Fields,
) -> None:
    fields.show(_SLIDER, "10")
    fields.edit_slider()
    fields.type("42")
    shown, fields.params = fields.params, []  # another page
    fields.frames(3)
    fields.params = shown
    fields.frames(3)
    # Nor when it is only looked at then.
    fields.edit_slider()
    fields.key(imgui.Key.enter)
    assert fields.stored == []


@pytest.mark.parametrize("typed", [False, True])
def test_a_slider_of_another_project_does_not_go_on_with_the_edit(
    fields: Fields, typed: bool
) -> None:
    """Its parameter can have the same numbers, and so the slider the same id."""
    fields.show(_SLIDER, "10")
    if typed:
        fields.edit_slider()
        fields.type("42")
    else:
        fields.move("##p0")
        fields.button(True)
        fields.move("##p0", 0.8)
    drop_active_edit()
    fields.frames(2)
    fields.button(False)
    fields.edit_slider()
    fields.key(imgui.Key.enter)
    assert fields.stored == []


# --- Choices ---------------------------------------------------------------


@pytest.mark.parametrize("differs", [False, True])
def test_choose_from_a_drop_down(fields: Fields, differs: bool) -> None:
    fields.show(_ENUM, "3", differs=differs)
    fields.click("##p0")
    assert fields.stored == []
    fields.click("Toggle##2")
    assert fields.stored == ["9"]


def test_choose_from_a_drop_down_with_the_keyboard(fields: Fields) -> None:
    fields.show(_ENUM, "3")
    fields.click("##p0")
    fields.key(imgui.Key.down_arrow)
    fields.key(imgui.Key.enter)
    assert fields.stored == ["7"]


def test_a_drop_down_closed_with_escape_stores_nothing(fields: Fields) -> None:
    fields.show(_ENUM, "3")
    fields.click("##p0")
    assert "On##1" in fields.rects
    fields.key(imgui.Key.down_arrow)
    fields.key(imgui.Key.escape)
    assert "On##1" not in fields.rects
    assert fields.stored == []


@pytest.mark.parametrize("differs", [False, True])
def test_choose_a_radio_button(fields: Fields, differs: bool) -> None:
    fields.show(_RADIO, "3", differs=differs)
    fields.click("On##p0_1")
    assert fields.stored == ["7"]


@pytest.mark.parametrize("widget", [_ENUM, _RADIO])
def test_a_stored_value_without_a_choice_is_shown_as_it_is(
    fields: Fields, monkeypatch: pytest.MonkeyPatch, widget: EnumWidget
) -> None:
    previews: list[str] = []
    real = parameter_widgets.begin_combo

    def begin_combo(label: str, preview: str, *args: Any) -> bool:
        previews.append(preview)
        return real(label, preview, *args)

    monkeypatch.setattr(parameter_widgets, "begin_combo", begin_combo)
    fields.show(widget, "42")
    assert set(previews) == {"42"}
    fields.click("##p0")
    fields.key(imgui.Key.escape)
    assert fields.stored == []
    # Also the first choice, which looked as if it were set.
    fields.click("##p0")
    fields.click("Off##0")
    assert fields.stored == ["3"]


def test_tick_and_untick_a_checkbox(fields: Fields) -> None:
    fields.show(CheckBoxWidget(), "0")
    fields.click("##p0")
    fields.click("##p0")
    assert fields.stored == ["1", "0"]


@pytest.mark.parametrize(("label", "stored"), [("PARAM_ON", "1"), ("PARAM_OFF", "0")])
def test_a_checkbox_of_devices_that_differ_offers_both(
    fields: Fields, label: str, stored: str
) -> None:
    fields.show(CheckBoxWidget(), "1", differs=True)
    fields.click("##p0")
    assert fields.stored == []
    fields.click(getattr(S, label))
    assert fields.stored == [stored]


# --- Devices whose values differ -------------------------------------------


@pytest.mark.parametrize(
    ("widget", "value", "text"),
    [
        (_NUMBER, "10", "10"),
        (_FLOAT, "1.5", "1,5"),
        (TextWidget(), "Hall", "Hall"),
        (_HHMMSS, "3600", "01:00:00"),
        (_COLOR, "#FF0000", "#FF0000"),
        (_DATE, "2026-12-24", "24.12.2026"),
    ],
)
def test_the_value_of_the_first_device_can_be_given_to_all(
    fields: Fields, monkeypatch: pytest.MonkeyPatch, widget: Any, value: str, text: str
) -> None:
    hints: list[str] = []
    real = imgui.input_text_with_hint

    def input_text_with_hint(label: str, hint: str, *args: Any) -> Any:
        hints.append(hint)
        return real(label, hint, *args)

    monkeypatch.setattr(imgui, "input_text_with_hint", input_text_with_hint)
    fields.show(widget, value, differs=True)
    assert set(hints) == {S.PARAM_DIFFERS}
    fields.enter(text)
    assert fields.stored == [value]


def test_a_slider_shows_that_the_devices_differ(
    fields: Fields, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    real = imgui.slider_float

    def slider_float(label: str, v: float, low: float, high: float, text: str) -> Any:
        shown.append(text)
        return real(label, v, low, high, text)

    monkeypatch.setattr(imgui, "slider_float", slider_float)
    fields.show(_SLIDER, "10", differs=True)
    assert set(shown) == {S.PARAM_DIFFERS}
    fields.edit_slider()
    fields.type("10")
    fields.key(imgui.Key.enter)
    assert fields.stored == ["10"]
    assert shown[-1] == "10"


@pytest.mark.parametrize("place", [0.0, 0.1, 0.5, 1.0])
def test_a_click_on_a_slider_of_devices_that_differ_stores_nothing(
    fields: Fields, place: float
) -> None:
    fields.show(_SLIDER, "50", differs=True)
    fields.click("##p0", place)
    # Nor does a hand that is not quite still.
    left, top, right, bottom = fields.rects["##p0"]
    fields.button(True)
    imgui.get_io().add_mouse_pos_event(
        left + (right - left) * place + 2, (top + bottom) / 2
    )
    fields.frames(2)
    fields.button(False)
    assert fields.stored == []


@pytest.mark.parametrize(
    ("start", "stop", "low", "high"),
    [
        (0.5, 0.8, 75, 85),
        (0.9, 0.2, 15, 25),
        (0.02, -0.5, 0, 0),  # the minimum, where a slider without a value begins
        (0.9, 1.5, 100, 100),
    ],
)
def test_dragging_a_slider_of_devices_that_differ_chooses_the_value(
    fields: Fields, start: float, stop: float, low: int, high: int
) -> None:
    fields.show(_SLIDER, "50", differs=True)
    _drag(fields, start, stop)
    assert len(fields.stored) == 1
    assert low <= int(fields.stored[0]) <= high


@pytest.mark.parametrize("value", ["0", "50", "100"])
def test_a_slider_of_devices_that_differ_suggests_no_value(
    fields: Fields, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    drawn: list[tuple[float, float]] = []
    real = imgui.slider_float

    def slider_float(label: str, v: float, *args: Any) -> Any:
        drawn.append((v, imgui.get_style_color_vec4(imgui.Col_.slider_grab).w))
        return real(label, v, *args)

    monkeypatch.setattr(imgui, "slider_float", slider_float)
    fields.show(_SLIDER, value, differs=True)
    assert set(drawn) == {(0.0, 0.0)}  # the same for every value, and no grip
    drawn.clear()
    fields.differs = False
    fields.frames()
    assert drawn[0][0] == float(value)
    assert drawn[0][1] > 0


# --- Colour picker ---------------------------------------------------------


def _open_colors(fields: Fields, *, advanced: bool = False) -> None:
    fields.click("##color_open_p0")
    if advanced:
        fields.click(S.COLOR_ADVANCED)


@pytest.mark.parametrize("differs", [False, True])
def test_choose_a_color_swatch(fields: Fields, differs: bool) -> None:
    fields.show(_COLOR, "#FF0000", differs=differs)
    _open_colors(fields)
    fields.click("#00B050##swatch")
    assert fields.stored == ["#00B050"]
    assert "#00B050##swatch" not in fields.rects  # closed


def test_drag_a_color(fields: Fields) -> None:
    fields.show(_COLOR, "#FF0000")
    _open_colors(fields, advanced=True)
    left, top, right, bottom = fields.rects["##color_picker"]
    side = bottom - top
    # The square of the shades of red: to its lower left corner (black), then to its upper left
    # one (white).
    io = imgui.get_io()
    io.add_mouse_pos_event(left + side / 2, top + side / 2)
    fields.frames(2)
    fields.button(True)
    io.add_mouse_pos_event(left + 1, bottom + 50)
    fields.frames(2)
    io.add_mouse_pos_event(left - 50, top - 50)
    fields.frames(2)
    assert fields.stored == []
    fields.button(False)
    assert fields.stored == ["#FFFFFF"]
    assert "##color_picker" not in fields.rects
    assert right > left


def test_a_click_on_the_hues_of_a_grey_changes_nothing(fields: Fields) -> None:
    fields.show(_COLOR, "#808080")
    _open_colors(fields, advanced=True)
    _left, top, right, bottom = fields.rects["##color_picker"]
    # The bar of the hues, right of the square.
    imgui.get_io().add_mouse_pos_event(
        fields.rects["##color_picker"][0] + (bottom - top) + 12, (top + bottom) / 2
    )
    fields.frames(2)
    fields.button(True)
    fields.button(False)
    assert right > top
    assert fields.stored == []


@pytest.mark.parametrize(
    ("text", "stored"),
    [("#12ab34", ["#12AB34"]), ("12AB34", ["#12AB34"]), ("12A", []), ("", [])],
)
def test_type_a_color_into_the_picker(
    fields: Fields, text: str, stored: list[str]
) -> None:
    fields.show(_COLOR, "#FF0000")
    _open_colors(fields, advanced=True)
    fields.edit("##color_hex")
    fields.type(text)
    assert fields.stored == []
    fields.key(imgui.Key.enter)
    assert fields.stored == stored


def test_type_white_into_the_picker_of_devices_that_differ(fields: Fields) -> None:
    fields.show(_COLOR, "#FF0000", differs=True)
    _open_colors(fields, advanced=True)
    fields.edit("##color_hex")
    fields.type("#FFFFFF")
    fields.key(imgui.Key.enter)
    assert fields.stored == ["#FFFFFF"]


@pytest.mark.parametrize("advanced", [False, True])
def test_a_color_popup_closed_without_a_choice(fields: Fields, advanced: bool) -> None:
    fields.show(_COLOR, "#FF0000")
    _open_colors(fields, advanced=advanced)
    if advanced:
        fields.edit("##color_hex")
        fields.type("00FF00")
        fields.key(imgui.Key.escape)
        assert "##color_picker" in fields.rects
    fields.key(imgui.Key.escape)
    assert "#00B050##swatch" not in fields.rects
    assert "##color_picker" not in fields.rects
    assert fields.stored == []


@pytest.mark.parametrize(
    ("value", "red"),
    [
        ("#FF0000", True),
        ("FF0000", True),  # without the "#"
        (" #ff0000 ", True),
        ("", False),
        ("red", False),
        ("#12345", False),
        ("#1234567", False),
    ],
)
def test_a_stored_color_is_shown_as_it_is(
    fields: Fields, monkeypatch: pytest.MonkeyPatch, value: str, red: bool
) -> None:
    fills: list[tuple[float, float, float]] = []
    real = imgui.push_style_color

    def push(index: int, color: Any) -> None:
        if index == imgui.Col_.frame_bg:
            fills.append((color.x, color.y, color.z))
        real(index, color)

    monkeypatch.setattr(imgui, "push_style_color", push)
    fields.show(_COLOR, value)
    assert set(fills) == ({(1.0, 0.0, 0.0)} if red else set())
    # Its picker opens and closes, and the value is kept.
    _open_colors(fields)
    assert "#00B050##swatch" in fields.rects
    fields.key(imgui.Key.escape)
    fields.edit()
    fields.key(imgui.Key.enter)
    assert fields.stored == []
    assert fields.params[0].value == value


# --- Calendar --------------------------------------------------------------


@pytest.mark.parametrize("widget", [_DATE, _DAY])
@pytest.mark.parametrize("value", ["", "2026-02-29", "0000-00-00", "soon"])
def test_a_stored_text_that_is_no_date_is_kept(
    fields: Fields, widget: DateWidget, value: str
) -> None:
    fields.show(widget, value)
    fields.edit()
    fields.key(imgui.Key.enter)
    fields.click("…##date_p0")
    assert "##next_month" in fields.rects
    fields.key(imgui.Key.escape)
    assert "##next_month" not in fields.rects
    assert fields.stored == []
    assert fields.params[0].value == value
    # It can be replaced.
    if widget is _DATE:
        fields.enter("24.12.2026")
        assert fields.stored == ["2026-12-24"]


def test_a_date_is_chosen_with_the_keyboard(fields: Fields) -> None:
    fields.show(_DATE, "2026-01-15")
    fields.click("…##date_p0")
    fields.click("##next_month")
    for _ in range(3):
        fields.key(imgui.Key.down_arrow)
    fields.key(imgui.Key.enter)
    assert len(fields.stored) == 1
    assert fields.stored[0].startswith("2026-02-")


@pytest.mark.parametrize("widget", [_DATE, _DAY])
@pytest.mark.parametrize("differs", [False, True])
def test_choose_a_leap_day_in_the_calendar(
    fields: Fields, widget: DateWidget, differs: bool
) -> None:
    fields.show(widget, "2028-01-31", differs=differs)
    fields.click("…##date_p0")
    fields.click("##next_month")
    assert "February 2028" in fields.rects
    assert fields.stored == []
    fields.click("29##2028-02-29")
    assert fields.stored == ["2028-02-29"]
    assert "February 2028" not in fields.rects


def test_the_calendar_goes_over_the_turn_of_the_year(fields: Fields) -> None:
    fields.show(_DATE, "2026-01-15")
    fields.click("…##date_p0")
    fields.click("##prev_month")
    assert "December 2025" in fields.rects
    fields.click("##next_month")
    fields.click("##next_month")
    assert "February 2026" in fields.rects
    # No choice: closed with Escape, and it opens at the stored date again.
    fields.key(imgui.Key.escape)
    assert "February 2026" not in fields.rects
    fields.click("…##date_p0")
    assert "January 2026" in fields.rects
    assert fields.stored == []


# --- Rows of a page: reset and read-only -----------------------------------


class _Page:
    """A parameter in the row of a list or in the cell of a grid."""

    def __init__(
        self, fields: Fields, param: UiParameter, *, grid: bool, differs: bool = False
    ) -> None:
        differing = frozenset({param.ref_id} if differs else ())
        self.changes: list[tuple[str, str]] = []
        device = cast(Any, SimpleNamespace(node_id=1, param_errors={}, param_inputs={}))

        def change(_device: Any, ref_id: str, value: str) -> None:
            self.changes.append((ref_id, value))

        def draw() -> None:
            if grid:
                parameter_widgets._render_grid_param(  # pyright: ignore[reportPrivateUsage]
                    device, param, change, False, differing
                )
            else:
                parameter_widgets._render_param_table(  # pyright: ignore[reportPrivateUsage]
                    device, [param], change, False, "p", differing
                )

        fields.draw = draw
        fields.frames(3)


@pytest.mark.parametrize("grid", [False, True])
@pytest.mark.parametrize(
    ("widget", "value", "default"),
    [
        (_NUMBER, "10", "0"),
        (_SLIDER, "50", "0"),
        (_FLOAT, "1.5", "0.25"),
        (_HHMMSS, "3600", "60"),
        (_DATE, "2026-12-24", "2000-02-29"),
        (CheckBoxWidget(), "1", "0"),
    ],
)
def test_reset_to_the_default(
    fields: Fields, widget: Any, value: str, default: str, grid: bool
) -> None:
    param = UiParameter("P-1", "Name", value, widget, default_value=default)
    page = _Page(fields, param, grid=grid)
    fields.click("##1_P-1", button=RIGHT)
    assert page.changes == []
    fields.click(S.PARAM_RESET_DEFAULT)
    assert page.changes == [("P-1", default)]


@pytest.mark.parametrize("grid", [False, True])
@pytest.mark.parametrize(
    ("widget", "value"), [(_NUMBER, "10"), (_SLIDER, "50"), (_ENUM, "7")]
)
def test_devices_that_differ_have_no_reset_and_no_mark(
    fields: Fields, monkeypatch: pytest.MonkeyPatch, widget: Any, value: str, grid: bool
) -> None:
    marks: list[str] = []
    real = parameter_widgets.theme.status_color

    def status_color(name: Any) -> Any:
        marks.append(name)
        return real(name)

    monkeypatch.setattr(parameter_widgets.theme, "status_color", status_color)
    param = UiParameter("P-1", "Name", value, widget, default_value="0")
    page = _Page(fields, param, grid=grid, differs=True)
    fields.click("##1_P-1", button=RIGHT)
    assert S.PARAM_RESET_DEFAULT not in fields.rects
    assert marks == []
    assert page.changes == []


@pytest.mark.parametrize("grid", [False, True])
def test_a_default_value_has_no_reset(fields: Fields, grid: bool) -> None:
    param = UiParameter("P-1", "Name", "0", _NUMBER, default_value="0")
    _Page(fields, param, grid=grid)
    fields.click("##1_P-1", button=RIGHT)
    assert S.PARAM_RESET_DEFAULT not in fields.rects


@pytest.mark.parametrize("grid", [False, True])
@pytest.mark.parametrize(
    "widget", [_NUMBER, _SLIDER, _FLOAT, _ENUM, _COLOR, _DATE, TextWidget()]
)
def test_a_read_only_parameter_has_no_field(
    fields: Fields, widget: Any, grid: bool
) -> None:
    param = UiParameter(
        "P-1", "Name", "3", widget, default_value="0", access=Access.READ
    )
    _Page(fields, param, grid=grid)
    assert not [label for label in fields.rects if "P-1" in label]


@pytest.mark.parametrize("grid", [False, True])
def test_a_read_only_checkbox_cannot_be_ticked_or_reset(
    fields: Fields, grid: bool
) -> None:
    param = UiParameter(
        "P-1", "Name", "1", CheckBoxWidget(), default_value="0", access=Access.READ
    )
    page = _Page(fields, param, grid=grid)
    fields.click("##1_P-1")
    fields.click("##1_P-1", button=RIGHT)
    assert S.PARAM_RESET_DEFAULT not in fields.rects
    assert page.changes == []
