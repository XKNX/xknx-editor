"""Choosing a data point type from the list, with real mouse and keyboard input."""

from __future__ import annotations

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import dpt_select
from editor_gui.widgets.dpt_select import dpt_combo
from editor_gui.widgets.tests._field_input import Fields, fields
from xknxeditor.app.dpt_formats import TypeNames

__all__ = ["fields"]

_NAMES = {
    "DPT-1": "1-bit",
    "DPST-1-1": "switch",
    "DPST-1-2": "boolean",
    "DPT-5": "8-bit unsigned value",
    "DPST-5-1": "percentage (0..100%)",
    "DPT-9": "2-byte float value",
    "DPST-9-1": "temperature (°C)",
}
_SWITCH = "1.001 switch##DPST-1-1"
_BOOLEAN = "1.002 boolean##DPST-1-2"
_BYTE = "5.* 8-bit unsigned value##DPT-5"
_PERCENT = "5.001 percentage (0..100%)##DPST-5-1"
_TEMPERATURE = "9.001 temperature (°C)##DPST-9-1"


class Combo:
    def __init__(self, fields: Fields, monkeypatch: pytest.MonkeyPatch) -> None:
        self.fields = fields
        self.token: str | None = "DPST-1-1"
        self.names: dict[str, str] = _NAMES
        self.mains: frozenset[int] | None = None
        self.chosen: list[str] = []
        self.shown = ""
        real = dpt_select.begin_combo

        def begin(label: str, preview: str) -> bool:
            self.shown = preview
            is_open = real(label, preview)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            if not is_open:
                fields.rects["combo"] = (low.x, low.y, high.x, high.y)
            return is_open

        monkeypatch.setattr(dpt_select, "begin_combo", begin)
        monkeypatch.setattr(dpt_select, "_filters", {})
        monkeypatch.setattr(dpt_select, "_cached", {})
        fields.draw = self._draw
        fields.frames(3)

    def _draw(self) -> None:
        imgui.set_next_item_width(200)
        changed, token = dpt_combo("t", self.token, self.names, "Filter", self.mains)
        if changed:
            self.chosen.append(token)
            self.token = token
        else:
            assert token == (self.token or "")

    def open(self) -> None:
        self.fields.click("combo")

    @property
    def listed(self) -> list[str]:
        return [label for label in self.fields.rects if "##DP" in label or label == "-"]

    def filter(self, text: str) -> None:
        for char in text:
            imgui.get_io().add_input_character(ord(char))
            self.fields.frames()
        self.fields.frames(2)


@pytest.fixture
def combo(fields: Fields, monkeypatch: pytest.MonkeyPatch) -> Combo:
    return Combo(fields, monkeypatch)


def test_a_type_is_chosen_with_a_click(combo: Combo) -> None:
    combo.open()
    assert len(combo.listed) == 1 + len(_NAMES)
    combo.fields.click(_PERCENT)
    assert combo.chosen == ["DPST-5-1"]
    assert combo.shown == "5.001 percentage (0..100%)"
    assert combo.listed == []  # closed


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("5.001", [_PERCENT]),
        ("1.00", [_SWITCH, _BOOLEAN]),
        ("5.*", [_BYTE]),
        ("PERCENT", [_PERCENT]),
        ("  temp ", [_TEMPERATURE]),
        ("(°c)", [_TEMPERATURE]),
        ("no such type", []),
    ],
)
def test_the_filter_finds_by_number_and_name(
    combo: Combo, text: str, found: list[str]
) -> None:
    combo.open()
    combo.filter(text)
    assert combo.listed == found
    assert combo.chosen == []


def test_a_found_type_is_chosen_and_the_filter_is_empty_again(combo: Combo) -> None:
    combo.open()
    combo.filter("temp")
    combo.fields.click(_TEMPERATURE)
    assert combo.chosen == ["DPST-9-1"]
    combo.open()
    assert len(combo.listed) == 1 + len(_NAMES)


@pytest.mark.parametrize("token", ["DPST-1-1", ""])
def test_no_type_can_be_chosen(combo: Combo, token: str) -> None:
    combo.token = token
    combo.fields.frames(2)
    combo.open()
    combo.fields.click("-")
    assert combo.chosen == [""]
    assert combo.shown == "-"
    assert combo.listed == []  # closed


def test_escape_changes_nothing(combo: Combo) -> None:
    combo.open()
    combo.filter("bool")
    combo.fields.key(imgui.Key.escape)
    combo.fields.key(imgui.Key.escape)
    assert combo.listed == []
    assert combo.chosen == []
    assert combo.token == "DPST-1-1"


@pytest.mark.parametrize(
    ("token", "shown"),
    [("DPST-999-7", "999.007"), ("DPT-999", "999.*"), ("strange", "strange")],
)
def test_a_type_the_master_data_does_not_have_is_kept(
    combo: Combo, token: str, shown: str
) -> None:
    combo.token = token
    combo.fields.frames(2)
    assert combo.shown == shown
    combo.open()
    assert len(combo.listed) == 1 + len(_NAMES)
    combo.fields.key(imgui.Key.escape)
    assert combo.chosen == []
    assert combo.token == token


def test_only_some_main_types(combo: Combo) -> None:
    combo.mains = frozenset({5})
    combo.open()
    # No "-": one of them has to be chosen.
    assert combo.listed == [_BYTE, _PERCENT]


def test_other_master_data_replaces_the_list(combo: Combo) -> None:
    combo.open()
    combo.fields.key(imgui.Key.escape)
    # The new names may lie where the old ones were in memory.
    for number in range(20, 40):
        combo.names = {f"DPT-{number}": "new"}
        combo.fields.frames()
        choices = dpt_select._cached_choices(combo.names)  # pyright: ignore[reportPrivateUsage]
        assert [choice.token for choice in choices] == [f"DPT-{number}"]


@pytest.mark.parametrize("text", ["schalt", "SWITCH", "1.001"])
def test_a_translated_type_is_found_by_both_names_and_the_number(
    combo: Combo, text: str
) -> None:
    combo.names = TypeNames(_NAMES, {"DPST-1-1": "Schalten", "DPT-1": "1-Bit"})
    combo.fields.frames(2)
    assert combo.shown == "1.001 Schalten"
    combo.open()
    # In the order of the numbers; one without a translation is listed in English.
    assert combo.listed[1:4] == [
        "1.* 1-Bit##DPT-1",
        "1.001 Schalten##DPST-1-1",
        _BOOLEAN,
    ]
    combo.filter(text)
    assert combo.listed == ["1.001 Schalten##DPST-1-1"]


def test_the_list_follows_the_language(combo: Combo) -> None:
    combo.open()
    assert _SWITCH in combo.listed
    combo.names = TypeNames(_NAMES, {"DPST-1-1": "Schalten"})
    combo.fields.frames(2)
    assert "1.001 Schalten##DPST-1-1" in combo.listed
    assert _SWITCH not in combo.listed
