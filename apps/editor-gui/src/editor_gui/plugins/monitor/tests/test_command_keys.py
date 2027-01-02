"""Up and Down in the command bar of the Group Monitor bring back what was sent before. The keys
are pressed in imgui's own text fields."""

from __future__ import annotations

from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.command_bar_support import Bar
from editor_gui.plugins.monitor.tests.panel_support import (
    _READ,
    _WRITE,
    Panel,
    _focus_telegram,
    panel,
)
from editor_gui.widgets import dpt_value
from editor_gui.widgets.dpt_value import DptValueInput
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests.typing_support import Typist
from xknxeditor.app.dpt_formats import BitFormat, DptFormat, EnumFormat, FieldFormat
from xknxeditor.app.dpt_formats import CompositeFormat as Composite
from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.regional import RegionalFormat

# pyright: reportPrivateUsage=false

__all__ = ["panel"]

_SWITCH, _NUMBER, _DATE = "3/0/32", "1/2/4", "1/1/44"


class Keys(Bar):
    """The command bar, used with the keyboard."""

    def __init__(self, panel: Panel, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(panel, monkeypatch, False)
        imgui.get_io().config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
        self.set_type(_NUMBER, "DPST-9-1")
        self.set_type(_DATE, "DPST-11-1")
        self.typists = {
            name: Typist(monkeypatch, self.frame, f"mon_cmd_{name}")
            for name in ("address", "value")
        }

    def press(self, *keys: imgui.Key) -> None:
        for key in keys:
            for down in (True, False):
                imgui.get_io().add_key_event(key, down)
                self.frame()
            # A field brought back takes the keyboard in the next frames.
            for _ in range(3):
                self.frame()

    def up(self, times: int = 1) -> None:
        self.press(*[imgui.Key.up_arrow] * times)

    def down(self, times: int = 1) -> None:
        self.press(*[imgui.Key.down_arrow] * times)

    def enter_value(self, text: str) -> None:
        cast(dpt_value._Number, self.value._editor).text = text

    def send(self, address: str, value: str | int | None, label: str = _WRITE) -> None:
        self.go_to(address)
        if isinstance(value, int):
            cast(dpt_value._Choice, self.value._editor).selected = value
        elif value is not None:
            self.enter_value(value)
        self.panel.screen.click(label)

    @property
    def shows(self) -> tuple[str, object]:
        """The address, and the value as entered."""
        editor = self.value._editor
        value: object = None
        if isinstance(editor, dpt_value._Choice):
            value = editor.selected
        elif isinstance(editor, dpt_value._Number):
            value = editor.text
        return self.panel.panel._cmd_address, value


@pytest.fixture
def bar(panel: Panel, monkeypatch: pytest.MonkeyPatch) -> Keys:
    return Keys(panel, monkeypatch)


def test_the_address_field_goes_through_what_was_sent(bar: Keys) -> None:
    bar.send(_SWITCH, 1)
    bar.send(_NUMBER, "21.50")
    bar.send(_SWITCH, 0, _READ)
    sent = list(bar.panel.sent)
    bar.go_to("")
    bar.typists["address"].type("1/2")
    seen: list[tuple[str, object]] = []
    for key in (bar.up, bar.up, bar.up, bar.up, bar.down, bar.down):
        key()
        seen.append(bar.shows)
    assert seen == [
        (_SWITCH, 0),
        (_NUMBER, "21.50"),
        (_SWITCH, 1),
        (_SWITCH, 1),
        (_NUMBER, "21.50"),
        (_SWITCH, 0),
    ]
    bar.down()
    assert bar.shows[0] == "1/2"
    # The field kept the keyboard all the time.
    imgui.get_io().add_input_characters_utf8("/4")
    bar.frame()
    assert bar.shows[0] == _NUMBER
    assert (
        bar.panel.sent
        == sent
        == [
            (_SWITCH, GroupValueWrite(DPTBinary(1))),
            (_NUMBER, GroupValueWrite(DPTArray((0x0C, 0x33)))),
            (_SWITCH, GroupValueRead()),
        ]
    )


def test_what_is_brought_back_can_be_sent_again(bar: Keys) -> None:
    bar.send(_NUMBER, "21.5")
    bar.send(_SWITCH, 1)
    bar.typists["address"].click()
    bar.up()
    bar.panel.screen.click(_WRITE)
    assert bar.panel.sent[-1] == (_NUMBER, GroupValueWrite(DPTArray((0x0C, 0x33))))
    # It is the newest one now, so the first Up goes to the one sent before it.
    bar.typists["address"].click()
    bar.up()
    assert bar.shows == (_SWITCH, 1)
    bar.up()
    assert bar.shows == (_NUMBER, "21.5")


def test_the_value_field_goes_through_what_was_sent(bar: Keys) -> None:
    bar.send(_NUMBER, "1")
    bar.send(_NUMBER, "2")
    bar.enter_value("")
    bar.typists["value"].type("3")
    seen: list[object] = []
    for key in (bar.up, bar.up, bar.up, bar.down, bar.down):
        key()
        seen.append(bar.shows)
    assert seen == [(_NUMBER, text) for text in ("2", "1", "1", "2", "3")]
    # The keyboard is in the value field still: Enter sends what it shows, once.
    bar.up()
    count = len(bar.panel.sent)
    bar.press(imgui.Key.enter)
    assert bar.panel.sent[count:] == [(_NUMBER, bar.panel.sent[1][1])]


def test_the_keys_go_on_where_the_value_brought_back_has_no_text_field(
    bar: Keys,
) -> None:
    bar.send(_NUMBER, "1")
    bar.send(_SWITCH, 1)
    bar.go_to(_NUMBER)
    bar.enter_value("")
    bar.typists["value"].type("7")
    bar.up()
    assert bar.shows == (_SWITCH, 1)
    bar.up()
    assert bar.shows == (_NUMBER, "1")
    bar.down(2)
    assert bar.shows == (_NUMBER, "7")


def test_a_list_keeps_the_keys_for_itself(bar: Keys) -> None:
    """Up and Down move through the options of a value, and never through what was sent."""
    bar.panel.index.formats = {}
    bar.set_type(_SWITCH, "DPST-20-102")
    bar.send(_NUMBER, "1")
    bar.go_to(_SWITCH)
    place: list[imgui.ImVec2] = []
    real = dpt_value.begin_combo

    def noted(*args: str) -> bool:
        opened = real(*args)
        if not opened:
            place.append((imgui.get_item_rect_min() + imgui.get_item_rect_max()) * 0.5)
        return opened

    bar.monkeypatch.setattr(dpt_value, "begin_combo", noted)
    bar.frame()
    imgui.get_io().add_mouse_pos_event(place[-1].x, place[-1].y)
    bar.frame()
    for down in (True, False):
        imgui.get_io().add_mouse_button_event(0, down)
        bar.frame()
    assert len(imgui.get_current_context().open_popup_stack) == 1
    bar.up()
    bar.down()
    assert bar.shows[0] == _SWITCH


def test_the_fields_of_a_date_bring_back_too(bar: Keys) -> None:
    bar.send(_NUMBER, "1")
    bar.go_to(_DATE)
    editor = bar.value._editor
    assert isinstance(editor, dpt_value._Fields)
    name = editor.fields[1].name
    Typist(bar.monkeypatch, bar.frame, f"mon_cmd_value_{name}").type("5")
    bar.up()
    assert bar.shows == (_NUMBER, "1")
    bar.down()
    editor = bar.value._editor
    assert bar.shows[0] == _DATE and isinstance(editor, dpt_value._Fields)
    assert [field.text for field in editor.fields] == ["", "5", ""]


@pytest.mark.parametrize("label", [_WRITE, _READ])
def test_a_protected_address_is_brought_back_but_stays_blocked(
    bar: Keys, label: str
) -> None:
    bar.send(_NUMBER, "1", label)
    count = len(bar.panel.sent)
    bar.go_to("")
    set_protected([_NUMBER])
    bar.typists["address"].click()
    bar.up()
    assert bar.shows == (_NUMBER, "1")
    buttons = bar.panel.screen.buttons
    assert not buttons[_WRITE] and not buttons[_READ]
    assert bar.panel.screen.shows(S.MONITOR_PROTECTED)
    assert len(bar.panel.sent) == count


def test_what_was_refused_is_not_remembered(
    bar: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    bar.panel.connection.block_bus_writes = True
    bar.send(_NUMBER, "1")
    assert bar.panel.sent == []
    # Neither what is no value of the type.
    bar.panel.connection.block_bus_writes = False
    bar.send(_NUMBER, "abc")
    assert bar.panel.sent == []
    bar.go_to("")
    bar.typists["address"].click()
    bar.up()
    assert bar.shows[0] == ""


def test_a_chosen_type_is_brought_back(bar: Keys) -> None:
    bar.set_type(_NUMBER, None)
    bar.go_to(_NUMBER)
    bar.choose("DPST-5-1")
    bar.enter_value("50")
    bar.panel.screen.click(_WRITE)
    bar.send(_SWITCH, 1)
    bar.typists["address"].click()
    bar.up()
    assert bar.shown == "DPST-5-1" and bar.shows == (_NUMBER, "50") and bar.can_write


def test_a_read_without_a_type_brings_back_the_address(bar: Keys) -> None:
    bar.send("9/1/30", None, _READ)
    bar.send(_NUMBER, "1")
    bar.typists["address"].click()
    bar.up()
    assert bar.shows[0] == "9/1/30" and bar.shown == "" and not bar.can_write


@pytest.mark.parametrize(
    ("now", "value"),
    [
        # Of the same size: the same octets.
        ("DPST-9-4", "21.5"),
        ("DPST-7-1", str(0x0C33)),
        # Of another one: empty.
        ("DPST-5-1", ""),
        ("DPST-14-68", ""),
        ("DPST-1-1", -1),
    ],
)
@pytest.mark.parametrize("chosen", [False, True])
def test_the_type_of_today_counts(
    bar: Keys, now: str, value: object, chosen: bool
) -> None:
    if chosen:
        bar.set_type(_NUMBER, None)
        bar.go_to(_NUMBER)
        bar.choose("DPST-9-1")
        bar.enter_value("21.5")
        bar.panel.screen.click(_WRITE)
    else:
        bar.send(_NUMBER, "21.5")
    bar.go_to("")
    bar.set_type(_NUMBER, now)
    bar.typists["address"].click()
    bar.up()
    assert bar.shows == (_NUMBER, value) and bar.shown is None
    assert bar.panel.panel._cmd_type.of(bar.panel.index.group_address_raw(_NUMBER)) is (
        None
    )
    # And back again to nothing, not to the value of the type of then.
    bar.down()
    assert bar.shows[0] == ""


def test_a_value_that_does_not_fit_is_not_sent_as_the_first_option(bar: Keys) -> None:
    bar.send(_NUMBER, "21.5")
    bar.go_to("")
    bar.set_type(_NUMBER, "DPST-1-1")
    bar.typists["address"].click()
    bar.up()
    count = len(bar.panel.sent)
    assert not bar.can_write
    bar.panel.screen.frame()
    assert not bar.panel.screen.buttons[_WRITE] and len(bar.panel.sent) == count


def test_another_project_starts_empty(bar: Keys) -> None:
    bar.send(_NUMBER, "1")
    bar.send(_SWITCH, 1)
    bar.typists["address"].click()
    bar.up()
    bar.panel.session += 1
    bar.frame()
    before = bar.shows
    bar.up()
    bar.down()
    assert bar.shows == before


def test_a_clicked_telegram_is_what_down_comes_back_to(bar: Keys) -> None:
    bar.send(_NUMBER, "1")
    bar.go_to("")
    _focus_telegram(bar.panel)
    assert bar.shows == (_SWITCH, 1)
    bar.typists["address"].click()
    bar.up()
    assert bar.shows == (_NUMBER, "1")
    bar.down()
    assert bar.shows == (_SWITCH, 1)


@pytest.mark.parametrize("now", ["DPST-2-1", "DPST-16-0", "DPST-232-600"])
def test_write_waits_for_a_value_of_the_type_of_today(bar: Keys, now: str) -> None:
    bar.send(_NUMBER, "21")
    bar.go_to("")
    bar.set_type(_NUMBER, now)
    bar.typists["address"].click()
    bar.up()
    assert bar.shows[0] == _NUMBER and not bar.can_write
    bar.frame()
    assert not bar.panel.screen.buttons[_WRITE]
    editor = bar.value._editor
    if isinstance(editor, dpt_value._Text):
        # Enter in the empty field sends nothing either.
        bar.typists["value"].click()
        bar.press(imgui.Key.enter)
    assert len(bar.panel.sent) == 1
    _enter(editor)
    bar.frame()
    assert bar.panel.screen.buttons[_WRITE]


def test_the_field_tells_about_the_keys(bar: Keys) -> None:
    bar.frame()
    assert S.MONITOR_HISTORY_KEYS in bar.tooltips


# --- What is kept of a value, without a command bar ------------------------------------------


def _value(token: str, formats: dict[str, DptFormat]) -> DptValueInput:
    value = DptValueInput("value")
    value._sync(token, formats)
    return value


def test_a_kept_value_does_not_follow_the_field() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-9-1", formats)
    editor = cast(dpt_value._Number, value._editor)
    editor.text = "1"
    kept = value.keep("DPST-9-1")
    assert kept is not None and value.keep("DPST-9-4") is None
    editor.text = "2"
    for _ in range(2):
        value.bring_back("DPST-9-1", formats, kept)
        shown = cast(dpt_value._Number, value._editor)
        assert shown.text == "1"
        shown.text = "3"


def test_a_number_is_not_read_with_other_separators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "1,234" is another number once the comma is no decimal separator."""
    formats: dict[str, DptFormat] = {}
    regional = [RegionalFormat(decimal=",", group=".")]
    monkeypatch.setattr(dpt_value, "regional_format", lambda: regional[0])
    value = _value("DPST-14-68", formats)
    cast(dpt_value._Number, value._editor).text = "1,5"
    kept = value.keep("DPST-14-68")
    regional[0] = RegionalFormat()
    value.bring_back("DPST-14-68", formats, kept)
    assert cast(dpt_value._Number, value._editor).text == "1.5"


def test_the_options_are_in_the_language_of_today() -> None:
    formats: dict[str, DptFormat] = {}
    before = get_locale()
    try:
        set_locale("en")
        value = _value("DPST-1-1", formats)
        cast(dpt_value._Choice, value._editor).selected = 1
        kept = value.keep("DPST-1-1")
        set_locale("de")
        value.bring_back("DPST-1-1", formats, kept)
        editor = cast(dpt_value._Choice, value._editor)
        fresh = cast(dpt_value._Choice, _value("DPST-1-1", formats)._editor)
    finally:
        set_locale(before)
    assert editor.selected == 1 and editor.options == fresh.options


def _bits(*widths: int) -> Composite:
    return Composite(tuple(FieldFormat("unsigned", w, name=f"f{w}") for w in widths))


@pytest.mark.parametrize(
    ("old", "new", "fits"),
    [
        ("DPST-250-1", "DPST-250-2", True),  # 16 bits both
        ("DPST-250-1", "DPST-250-3", False),  # 16 and 24 bits
        ("DPST-9-1", "DPST-250-1", True),
        ("DPST-250-3", "DPST-9-1", False),
        # A few bits do not tell their size: only within the main type.
        ("DPST-2-1", "DPST-2-2", True),
        ("DPST-3-7", "DPST-2-1", False),
    ],
)
def test_only_a_value_of_the_same_size_fits(old: str, new: str, fits: bool) -> None:
    formats: dict[str, DptFormat] = {
        "DPST-250-1": _bits(8, 8),
        "DPST-250-2": _bits(4, 12),
        "DPST-250-3": _bits(8, 16),
    }
    payload = {
        "DPST-2-1": DPTBinary(3),
        "DPST-3-7": DPTBinary(9),
        "DPST-250-3": DPTArray((1, 2, 3)),
    }.get(old, DPTArray((0x0C, 0x33)))
    value = _value(old, formats)
    value.set_payload(old, formats, payload)
    kept = value.keep(old)
    assert kept is not None and kept.payload == payload
    value.bring_back(new, formats, kept)
    assert value.can_write(new, formats) is fits
    assert value.payload() == (payload if fits else None)


_BIT = FieldFormat("bit", 1, name="c", cleared="No control", set="Control")
_TEXT = FieldFormat("string", 112, encoding="iso-8859-1")


def _enter(editor: object) -> None:
    """One entry in the first field of ``editor``."""
    field = editor
    if isinstance(editor, dpt_value._Fields | dpt_value._Master):
        field = editor.fields[0]
    if isinstance(field, dpt_value._Field) and field.kind == "boolean":
        field.checked = False
    elif hasattr(field, "selected") and cast(Any, field).selected < 0:
        cast(Any, field).selected = 0
    else:
        cast(Any, field).text = "1"


@pytest.mark.parametrize(
    "new",
    [
        "DPST-1-1",  # a choice
        "DPST-14-68",  # a number
        "DPST-16-0",  # a text, where no letters are a value too
        "DPST-2-1",  # a control bit and a value
        "DPST-3-7",
        "DPST-10-1",
        "DPST-232-600",
        "DPST-242-600",  # every field can be left out
        "DPST-251-600",
        "DPST-250-1",  # fields of the master data
        "DPST-250-2",  # a text of the master data
    ],
)
def test_a_value_that_does_not_fit_leaves_nothing_to_write(new: str) -> None:
    formats: dict[str, DptFormat] = {
        "DPST-250-1": Composite((_BIT, FieldFormat("unsigned", 23, name="v"))),
        "DPST-250-2": Composite((_TEXT,)),
    }
    value = _value("DPST-9-1", formats)
    cast(dpt_value._Number, value._editor).text = "21"
    kept = value.keep("DPST-9-1")
    value.bring_back(new, formats, kept)
    assert not value.can_write(new, formats)
    assert value.payload() is None and value.error == WIDGET_S.DPT_VALUE_REQUIRED
    # Nor when the empty field is itself brought back.
    empty = value.keep(new)
    assert empty is not None and empty.payload is None
    value.bring_back(new, formats, empty)
    assert not value.can_write(new, formats) and value.payload() is None
    _enter(value._editor)
    assert value.can_write(new, formats)


def test_a_half_entered_value_is_not_completed() -> None:
    """21 °C brought back for a type with a control bit: each of its fields has to be chosen."""
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-9-1", formats)
    cast(dpt_value._Number, value._editor).text = "21"
    value.bring_back("DPST-2-1", formats, value.keep("DPST-9-1"))
    editor = cast(dpt_value._Fields, value._editor)
    for field in editor.fields:
        assert value.payload() is None
        field.checked, field.selected = True, 1
    assert value.payload() == DPTBinary(3)


def test_a_switch_does_not_take_the_bits_of_another_type() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-2-1", formats)
    value.set_payload("DPST-2-1", formats, DPTBinary(1))
    value.bring_back("DPST-1-1", formats, value.keep("DPST-2-1"))
    assert cast(dpt_value._Choice, value._editor).selected == -1
    assert not value.can_write("DPST-1-1", formats)


def test_an_empty_text_that_was_sent_can_be_sent_again() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-16-0", formats)
    kept = value.keep("DPST-16-0")
    for token in ("DPST-16-0", "DPST-16-1"):
        value.bring_back(token, formats, kept)
        assert value.can_write(token, formats)
        assert value.payload() == DPTArray((0,) * 14)


def test_a_telegram_fills_a_field_left_empty() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-9-1", formats)
    cast(dpt_value._Number, value._editor).text = "21"
    value.bring_back("DPST-16-0", formats, value.keep("DPST-9-1"))
    value.set_payload("DPST-16-0", formats, DPTArray((0,) * 14))
    assert value.can_write("DPST-16-0", formats)


def test_a_field_left_empty_stays_so_in_another_language() -> None:
    formats: dict[str, DptFormat] = {}
    before = get_locale()
    try:
        set_locale("en")
        value = _value("DPST-9-1", formats)
        cast(dpt_value._Number, value._editor).text = "21"
        value.bring_back("DPST-2-1", formats, value.keep("DPST-9-1"))
        set_locale("de")
        assert not value.can_write("DPST-2-1", formats)
    finally:
        set_locale(before)


@pytest.mark.parametrize("new", ["DPST-2-1", "DPST-1-1", "DPST-16-0", "DPST-250-1"])
def test_a_field_left_empty_stays_so_with_new_master_data(new: str) -> None:
    def formats() -> dict[str, DptFormat]:
        return {"DPST-250-1": Composite((_BIT, FieldFormat("unsigned", 23, name="v")))}

    known = formats()
    value = _value("DPST-9-1", known)
    cast(dpt_value._Number, value._editor).text = "21"
    value.bring_back(new, known, value.keep("DPST-9-1"))
    # The same master data, loaded again, then other texts and no layout of their own.
    other: dict[str, DptFormat] = {
        "DPST-1-1": BitFormat(cleared="Aus", set="An"),
        "DPST-250-1": Composite((FieldFormat("unsigned", 24, name="w"),)),
    }
    for again in (formats(), other):
        assert not value.can_write(new, again)
        assert value.payload() is None and value.error == WIDGET_S.DPT_VALUE_REQUIRED
    _enter(value._editor)
    assert value.can_write(new, other)


def test_what_is_entered_stays_with_new_master_data() -> None:
    """The value, not its place in a list that has another order or other entries now."""
    some: dict[str, DptFormat] = {"DPST-20-102": EnumFormat({0: "Auto", 2: "Standby"})}
    value = _value("DPST-20-102", some)
    value.set_payload("DPST-20-102", some, DPTArray((2,)))
    more: dict[str, DptFormat] = {
        "DPST-20-102": EnumFormat({0: "Auto", 1: "Comfort", 2: "Standby"})
    }
    assert value.can_write("DPST-20-102", more)
    assert value.payload() == DPTArray((2,))
    less: dict[str, DptFormat] = {"DPST-20-102": EnumFormat({0: "Auto", 1: "Comfort"})}
    assert not value.can_write("DPST-20-102", less)
    assert value.payload() is None


def test_a_half_entered_value_stays_so_with_new_master_data() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-9-1", formats)
    cast(dpt_value._Number, value._editor).text = "21"
    value.bring_back("DPST-2-1", formats, value.keep("DPST-9-1"))
    fields = cast(dpt_value._Fields, value._editor).fields
    fields[0].checked, fields[0].selected = True, 1
    again: dict[str, DptFormat] = {}
    value.can_write("DPST-2-1", again)
    assert value.payload() is None
    fields = cast(dpt_value._Fields, value._editor).fields
    fields[1].checked, fields[1].selected = True, 1
    assert value.payload() == DPTBinary(3)


def test_what_no_longer_fits_new_master_data_is_not_written() -> None:
    formats: dict[str, DptFormat] = {"DPST-250-1": _bits(8, 8)}
    value = _value("DPST-250-1", formats)
    value.set_payload("DPST-250-1", formats, DPTArray((1, 2)))
    wider: dict[str, DptFormat] = {"DPST-250-1": _bits(8, 16)}
    assert not value.can_write("DPST-250-1", wider)
    assert value.payload() is None


def test_an_empty_text_can_still_be_sent_with_new_master_data() -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-16-0", formats)
    again: dict[str, DptFormat] = {}
    assert value.can_write("DPST-16-0", again)
    assert value.payload() == DPTArray((0,) * 14)


@pytest.mark.parametrize("token", [None, "DPST-9-1"])
def test_nothing_kept_leaves_an_empty_field(token: str | None) -> None:
    formats: dict[str, DptFormat] = {}
    value = _value("DPST-9-1", formats)
    cast(dpt_value._Number, value._editor).text = "1"
    value.bring_back(token, formats, None)
    if token is None:
        assert value._editor is None
    else:
        assert cast(dpt_value._Number, value._editor).text == ""
