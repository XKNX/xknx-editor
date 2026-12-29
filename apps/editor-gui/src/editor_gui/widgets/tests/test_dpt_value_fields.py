"""A user at the value fields of a group address, headless: what is clicked and typed is sent as
the value shown, and a value from the bus is shown as it is.

The expected payloads are written out from the KNX standard or come from xknx, never from the
code under test."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, get_type_hints

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal
from xknx.dpt.dpt import DPTBase, DPTComplex, DPTNumeric
from xknx.dpt.dpt_19 import KNXDateTime
from xknx.dpt.payload import DPTArray, DPTBinary

from editor_gui.plugins.project.strings import S as S_PROJECT
from editor_gui.plugins.project.ui.group_value import GroupValueActions
from editor_gui.widgets import dpt_select, dpt_value
from editor_gui.widgets.dpt_value import DptValueInput, GroupValueBus
from editor_gui.widgets.strings import S
from xknxeditor.app.dpt_formats import (
    BitFormat,
    CompositeFormat,
    DptFormat,
    EnumFormat,
    FieldFormat,
)
from xknxeditor.app.regional import RegionalFormat

Payload = DPTBinary | DPTArray
Formats = dict[str, DptFormat]

# The same object in every frame, as the editor has it: another one starts the field anew.
_NO_FORMATS: Formats = {}

ENTER = imgui.Key.enter
ESCAPE = imgui.Key.escape


@pytest.fixture(autouse=True)
def _english(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dpt_value, "regional_format", RegionalFormat)


class Field:
    """One value field in a window. Everything is done with the mouse and the keyboard."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.items: list[tuple[str, tuple[float, float]]] = []
        self.texts: list[str] = []
        self.hints: list[str] = []
        self.previews: list[str] = []
        self.submitted = False
        self.value = DptValueInput("value")
        self.token: str | None = None
        self.formats: Formats = {}
        self.options: dict[str, Any] = {}
        for module, name in (
            (imgui, "button"),
            (imgui, "selectable"),
            (imgui, "input_text"),
            (imgui, "input_text_with_hint"),
            (dpt_value, "radio_button"),
            (dpt_value, "checkbox"),
            (dpt_value, "begin_combo"),
        ):
            self._record(monkeypatch, module, name)
        real_text = imgui.text_disabled

        def text_disabled(text: str) -> None:
            self.texts.append(text)
            real_text(text)

        monkeypatch.setattr(imgui, "text_disabled", text_disabled)

    def _record(self, monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> None:
        real = getattr(module, name)

        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            if name == "begin_combo":
                # Before the list opens: then the last item is one of the list.
                pos, height = imgui.get_cursor_screen_pos(), imgui.get_frame_height()
                self.previews.append(args[0])
                self.items.append((label, (pos.x + 12, pos.y + height / 2)))
                return real(label, *args, **kwargs)
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.items.append((label, (low.x + 6, (low.y + high.y) / 2)))
            if name == "input_text_with_hint":
                self.hints.append(args[0])
            return result

        monkeypatch.setattr(module, name, item)

    def show(
        self, token: str | None, formats: Formats | None = None, **options: Any
    ) -> Field:
        self.token, self.formats, self.options = token, formats or _NO_FORMATS, options
        self.frames(3)
        return self

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            for shown in (self.items, self.texts, self.hints, self.previews):
                shown.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(700, 700))
            imgui.begin("Value")
            if self.value.render(self.token, self.formats, **self.options):
                self.submitted = True
            imgui.end()
            imgui.end_frame()
            imgui.render()

    def labels(self) -> list[str]:
        return [label.partition("##")[0] for label, _ in self.items]

    def click(self, label: str) -> None:
        """Click the item with this text or, for a field without one, with this id."""
        self.frames(3)
        x, y = next(
            pos
            for name, pos in self.items
            if label in (name, name.partition("##")[0], name.rpartition("##")[2])
        )
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        # Not the first half of a double click.
        self.frames(30)

    def leave(self) -> None:
        """Click beside everything."""
        io = imgui.get_io()
        io.add_mouse_pos_event(690, 690)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames(2)

    def reset(self) -> None:
        """Empty the field. Left first: imgui gives a field being edited its text again."""
        self.leave()
        self.value.reset()

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames(2)

    def enter(self, text: str, item: str = "value") -> None:
        """Replace the text of the field ``item``."""
        self.click(item)
        io = imgui.get_io()
        for down in (True, False):
            io.add_key_event(imgui.Key.mod_ctrl, down)
            io.add_key_event(imgui.Key.a, down)
            self.frames(2)
        self.key(imgui.Key.delete)
        io.add_input_characters_utf8(text)
        self.frames(4)

    def choose(self, option: str, item: str = "value") -> None:
        """Choose ``option`` in the drop-down ``item``."""
        self.click(item)
        self.click(option)

    def sent(self) -> Payload:
        """What a click on Write sends."""
        payload = self.value.payload()
        assert payload is not None, self.value.error
        assert self.value.error == ""
        return payload

    def refused(self) -> str:
        """The message instead of a payload."""
        assert self.value.payload() is None
        assert self.value.error
        return self.value.error

    def from_bus(
        self, token: str, payload: Payload, formats: Formats | None = None
    ) -> Field:
        self.token, self.formats = token, formats or _NO_FORMATS
        # The telegram is chosen with a click elsewhere: a field being edited keeps its text.
        self.leave()
        self.value.set_payload(self.token, self.formats, payload)
        self.frames(3)
        return self

    def state(self) -> Any:
        """The value as the fields hold it."""
        editor = self.value._editor
        assert editor is not None
        fields = getattr(editor, "fields", [editor])
        return [
            (
                getattr(f, "text", ""),
                getattr(f, "selected", 0),
                getattr(f, "checked", 0),
            )
            for f in fields
        ]


@pytest.fixture
def field(monkeypatch: pytest.MonkeyPatch) -> Iterator[Field]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_input_trickle_event_queue = False
    # Ctrl and not Cmd selects all, on macOS too.
    io.config_mac_osx_behaviors = False
    io.set_ini_filename("")
    dpt_value._saved_fields.clear()
    try:
        yield Field(monkeypatch)
    finally:
        imgui.destroy_context(ctx)


def _xknx(token: str) -> type[DPTBase]:
    number = token.removeprefix("DPST-").removeprefix("DPT-").replace("-", ".")
    transcoder = DPTBase.parse_transcoder(number)
    assert transcoder is not None
    return transcoder


# --- Every kind of field: entered, sent and shown again --------------------------------------


def _type(text: str) -> Callable[[Field], None]:
    return lambda field: field.enter(text)


def _fill(
    texts: dict[str, str],
    options: dict[str, str] | None = None,
    checks: tuple[str, ...] = (),
) -> Callable[[Field], None]:
    def fill(field: Field) -> None:
        for name, option in (options or {}).items():
            field.choose(option, f"value_{name}")
        for name, text in texts.items():
            field.enter(text, f"value_{name}")
        for name in checks:
            field.click(f"value_{name}")

    return fill


_ENTRIES: list[tuple[str, Callable[[Field], None], Payload, Any]] = [
    ("DPST-1-1", lambda f: f.click("On"), DPTBinary(1), None),
    (
        "DPST-3-7",
        _fill({"step_code": "3"}, {"control": "Increase"}),
        DPTBinary(0b1011),
        {"control": "increase", "step_code": 3},
    ),
    ("DPST-5-1", _type("50"), DPTArray((0x80,)), 50),
    ("DPST-5-3", _type("72"), DPTArray((51,)), 72),
    ("DPST-5-10", _type("200"), DPTArray((200,)), 200),
    ("DPST-6-10", _type("-5"), DPTArray((0xFB,)), -5),
    ("DPST-7-1", _type("258"), DPTArray((1, 2)), 258),
    ("DPST-8-1", _type("-2"), DPTArray((0xFF, 0xFE)), -2),
    ("DPST-12-1", _type("4294967294"), DPTArray((0xFF, 0xFF, 0xFF, 0xFE)), 4294967294),
    ("DPST-13-10", _type("-2"), DPTArray((0xFF, 0xFF, 0xFF, 0xFE)), -2),
    ("DPST-9-1", _type("21.5"), DPTArray((0x0C, 0x33)), 21.5),
    ("DPST-9-1", _type("-10"), DPTArray((0x84, 0x18)), -10),
    ("DPST-14-56", _type("-1.5"), DPTArray((0xBF, 0xC0, 0, 0)), -1.5),
    ("DPST-16-1", _type("Grüße"), DPTArray(b"Gr\xfc\xdfe".ljust(14, b"\0")), "Grüße"),
    ("DPST-4-2", _type("ü"), DPTArray((0xFC,)), "ü"),
    (
        "DPST-10-1",
        _fill({"hour": "23", "minutes": "5", "seconds": "59"}, {"day": "Friday"}),
        DPTArray((0xB7, 5, 59)),
        {"hour": 23, "minutes": 5, "seconds": 59, "day": "friday"},
    ),
    (
        "DPST-11-1",
        _fill({"year": "1999", "month": "2", "day": "28"}),
        DPTArray((28, 2, 99)),
        {"year": 1999, "month": 2, "day": 28},
    ),
    (
        "DPST-19-1",
        _fill(
            {
                "year": "2026",
                "month": "12",
                "day": "23",
                "hour": "22",
                "minutes": "7",
                "seconds": "8",
            },
            {"day_of_week": "Wednesday", "working_day": "On"},
            ("dst",),
        ),
        DPTArray((126, 12, 23, 0x76, 7, 8, 0x41, 0)),
        None,
    ),
    (
        "DPST-232-600",
        _fill({"red": "255", "green": "0", "blue": "18"}),
        DPTArray((255, 0, 18)),
        {"red": 255, "green": 0, "blue": 18},
    ),
    (
        "DPST-251-600",
        _fill({"red": "1", "white": "4"}),
        DPTArray((1, 0, 0, 4, 0, 0b1001)),
        {"red": 1, "green": None, "blue": None, "white": 4},
    ),
    ("DPST-17-1", _type("64"), DPTArray((63,)), 64),
    (
        "DPST-18-1",
        _fill({"scene_number": "5"}, checks=("learn",)),
        DPTArray((0x84,)),
        {"scene_number": 5, "learn": True},
    ),
]


@pytest.mark.parametrize(
    ("token", "enter", "payload", "decoded"),
    _ENTRIES,
    ids=[f"{token}-{index}" for index, (token, *_) in enumerate(_ENTRIES)],
)
def test_the_value_entered_is_sent_and_shown_again(
    field: Field,
    token: str,
    enter: Callable[[Field], None],
    payload: Payload,
    decoded: Any,
) -> None:
    enter(field.show(token))
    entered = field.state()
    assert field.sent() == payload
    if decoded is not None:
        value: Any = _xknx(token).from_knx(payload)
        assert (value.as_dict() if hasattr(value, "as_dict") else value) == decoded
    field.reset()
    field.from_bus(token, payload)
    assert field.state() == entered
    assert field.sent() == payload


@pytest.mark.parametrize("token", ["DPST-5-1", "DPST-5-4", "DPST-6-1"])
def test_every_whole_number_of_an_octet_comes_back(token: str) -> None:
    transcoder = _xknx(token)
    assert issubclass(transcoder, DPTNumeric)
    value = DptValueInput("value")
    for number in range(int(transcoder.value_min), int(transcoder.value_max) + 1):
        payload = transcoder.to_knx(number)
        value.set_payload(token, {}, payload)
        editor = value._editor
        assert isinstance(editor, dpt_value._Number)
        assert editor.text == str(number)
        assert value.payload() == payload


# --- Limits ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "low", "below", "high", "above", "shown"),
    [
        ("DPST-5-1", "0", "-1", "100", "101", "from 0 to 100"),
        ("DPST-5-3", "0", "-1", "360", "361", "from 0 to 360"),
        ("DPST-5-10", "0", "-1", "255", "256", "from 0 to 255"),
        ("DPST-6-10", "-128", "-129", "127", "128", "from -128 to 127"),
        ("DPST-7-1", "0", "-1", "65535", "65536", "from 0 to 65535"),
        ("DPST-7-3", "0", "-10", "655350", "655360", "from 0 to 655350"),
        ("DPST-7-4", "0", "-100", "6553500", "6553600", "from 0 to 6553500"),
        ("DPST-8-1", "-32768", "-32769", "32767", "32768", "from -32768 to 32767"),
        ("DPST-8-3", "-327680", "-327690", "327670", "327680", "-327680 to 327670"),
        ("DPST-8-4", "-3276800", "-3276900", "3276700", "3276800", "to 3276700"),
        ("DPST-8-10", "-327.68", "-327.69", "327.67", "327.68", "-327.68 to 327.67"),
        ("DPST-12-1", "0", "-1", "4294967295", "4294967296", "to 4294967295"),
        ("DPST-13-1", "-2147483648", "-2147483649", "2147483647", "2147483648", "to"),
        ("DPST-9-1", "-273", "-273.01", "670433.28", "670433.29", "to 670433.28"),
        ("DPST-17-1", "1", "0", "64", "65", "from 1 to 64"),
    ],
)
def test_the_limits_of_a_number(
    field: Field, token: str, low: str, below: str, high: str, above: str, shown: str
) -> None:
    field.show(token)
    assert field.hints == [f"{low} … {high}"]
    for text in (low, high):
        field.enter(text)
        payload = field.sent()
        # A float of 2 octets has steps: 0.16 K at -273 °C.
        near = 0.08 if token == "DPST-9-1" else 1e-6
        assert _xknx(token).from_knx(payload) == pytest.approx(float(text), abs=near)
    for text in (below, above):
        field.enter(text)
        assert shown in field.refused()


@pytest.mark.parametrize(
    ("token", "item"),
    [("DPST-5-1", "value"), ("DPST-9-1", "value"), ("DPST-10-1", "value_hour")],
)
@pytest.mark.parametrize("text", ["warm", "1,2,3", "nan", "inf", "--1"])
def test_a_text_that_is_no_number_is_refused(
    field: Field, token: str, item: str, text: str
) -> None:
    field.show(token)
    field.enter(text, item)
    assert field.refused().endswith(S.DPT_VALUE_NOT_A_NUMBER)


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_field_is_refused(field: Field, text: str) -> None:
    field.show("DPST-9-1").enter(text)
    assert field.refused() == S.DPT_VALUE_NOT_A_NUMBER
    field.show("DPST-10-1")
    field.enter("12", "value_hour")
    field.enter(text, "value_minutes")
    assert field.refused() == f"Minutes: {S.DPT_VALUE_REQUIRED}"


def test_the_limits_of_a_compound_value(field: Field) -> None:
    field.show("DPST-10-1")
    for name in ("minutes", "seconds"):
        field.enter("0", f"value_{name}")
    assert field.hints == ["0 … 23", "0 … 59", "0 … 59"]
    for text, sent in (("0", 0), ("23", 23)):
        field.enter(text, "value_hour")
        assert field.sent() == DPTArray((sent, 0, 0))
    for text in ("-1", "24"):
        field.enter(text, "value_hour")
        assert field.refused() == "Hour: Enter a value from 0 to 23."
    field.enter("2.5", "value_hour")
    assert field.refused() == f"Hour: {S.DPT_VALUE_WHOLE_NUMBER}"


@pytest.mark.parametrize(
    ("token", "alone", "missing"),
    [("DPST-19-1", "month", "day"), ("DPST-242-600", "x_axis", "y_axis")],
)
def test_a_part_that_is_valid_only_with_another_is_not_left_out(
    field: Field, token: str, alone: str, missing: str
) -> None:
    field.show(token).enter("1", f"value_{alone}")
    assert field.refused() == S.DPT_VALUE_INVALID
    field.enter("1", f"value_{missing}")
    decoded: Any = _xknx(token).from_knx(field.sent())
    assert (decoded.as_dict()[alone], decoded.as_dict()[missing]) == (1, 1)


def test_the_length_of_a_text(field: Field) -> None:
    field.show("DPST-16-1").enter("x" * 14)
    assert field.sent() == DPTArray(b"x" * 14)
    field.enter("x" * 15)
    assert "14" in field.refused()
    field.enter("")
    assert field.sent() == DPTArray(bytes(14))


def test_a_message_goes_with_the_next_good_value(field: Field) -> None:
    field.show("DPST-5-1").enter("101")
    assert field.refused()
    field.enter("100")
    assert field.sent() == DPTArray((0xFF,))


# --- Values that would be sent as others -----------------------------------------------------


@pytest.mark.parametrize("token", ["DPST-16-0", "DPST-4-1"])
def test_a_character_the_type_does_not_have_is_refused(
    field: Field, token: str
) -> None:
    field.show(token).enter("ü")
    assert field.refused() == S.DPT_VALUE_INVALID
    field.enter("u")
    assert bytes(field.sent().value).rstrip(b"\0") == b"u"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("token", "text", "raw"),
    [
        ("DPST-7-3", "655350", 0xFFFF),
        ("DPST-7-4", "1500", 15),
        ("DPST-8-3", "-327680", 0x8000),
        ("DPST-8-4", "-100", 0xFFFF),
        # In floating point, 1.39 / 0.01 is a little less than 139.
        ("DPST-8-10", "1.39", 139),
        ("DPST-8-10", "-0.29", 0x10000 - 29),
        ("DPST-8-10", "100", 10000),
    ],
)
def test_a_number_counted_in_steps_is_sent_exactly(
    field: Field, token: str, text: str, raw: int
) -> None:
    payload = DPTArray(raw.to_bytes(2, "big"))
    field.show(token).enter(text)
    assert field.sent() == payload
    assert _xknx(token).from_knx(payload) == pytest.approx(float(text))
    field.reset()
    field.from_bus(token, payload)
    assert field.state() == [(text, 0, 0)]


@pytest.mark.parametrize(
    ("token", "text"), [("DPST-7-3", "15"), ("DPST-7-4", "150"), ("DPST-8-10", "2.555")]
)
def test_a_number_between_two_steps_is_refused(
    field: Field, token: str, text: str
) -> None:
    field.show(token).enter(text)
    assert field.refused() == S.DPT_VALUE_INVALID


def test_a_number_of_a_compound_value_between_two_steps_is_refused(
    field: Field,
) -> None:
    # Scaling speed: its time period is in steps of 100 ms.
    field.show("DPST-225-1").enter("50", "value_percent")
    field.enter("150", "value_time_period")
    assert field.refused() == S.DPT_VALUE_INVALID
    field.enter("200", "value_time_period")
    assert field.sent() == DPTArray((0, 2, 0x80))


def test_every_percent_value_of_two_octets_comes_back() -> None:
    value = DptValueInput("value")
    for raw in range(0x10000):
        payload = DPTArray((raw >> 8, raw & 0xFF))
        value.set_payload("DPST-8-10", {}, payload)
        assert value.payload() == payload


# --- Values from the bus ---------------------------------------------------------------------


def test_a_part_the_bus_value_leaves_out_is_empty(field: Field) -> None:
    field.from_bus("DPST-251-600", DPTArray((1, 2, 3, 4, 0, 0b1111)))
    only_green = DPTArray((0, 9, 0, 0, 0, 0b0100))
    field.from_bus("DPST-251-600", only_green)
    assert [text for text, *_ in field.state()] == ["", "9", "", ""]
    assert field.sent() == only_green


_MODES: Formats = {
    "DPST-20-102": EnumFormat({0: "auto", 1: "comfort", 3: "economy"}),
    "DPST-99-1": CompositeFormat(
        (
            FieldFormat("enum", 4, name="mode", texts=((0, "auto"), (3, "boost"))),
            FieldFormat("unsigned", 4, name="level"),
        )
    ),
}


def test_a_value_without_a_text_is_not_shown_as_another(field: Field) -> None:
    field.from_bus("DPST-20-102", DPTArray((1,)), _MODES)
    assert field.previews == ["Comfort"]
    field.from_bus("DPST-20-102", DPTArray((7,)), _MODES)
    assert field.previews == [""]
    assert field.refused() == S.DPT_VALUE_REQUIRED
    field.choose("Economy")
    assert field.sent() == DPTArray((3,))


def test_a_field_without_a_text_is_not_shown_as_another(field: Field) -> None:
    field.from_bus("DPST-99-1", DPTArray((0x35,)), _MODES)
    assert field.previews == ["Boost"]
    field.from_bus("DPST-99-1", DPTArray((0x76,)), _MODES)
    assert field.previews == [""]
    assert field.refused() == f"Mode: {S.DPT_VALUE_REQUIRED}"
    field.choose("Auto", "value_0")
    assert field.sent() == DPTArray((0x06,))


def test_an_unknown_option_of_a_compound_value_is_not_shown_as_another(
    field: Field,
) -> None:
    # M-Bus address: manufacturer, identification number, version, medium (0: other).
    head = (0, 1, 0, 0, 0, 2, 3)
    field.from_bus("DPST-230-1000", DPTArray((*head, 0)))
    assert field.previews == ["Other"]
    field.from_bus("DPST-230-1000", DPTArray((*head, 216)))
    assert field.previews == [""]
    assert field.refused() == f"Medium: {S.DPT_VALUE_REQUIRED}"
    field.choose("Other", "value_medium")
    assert field.sent() == DPTArray((*head, 0))


def test_a_bus_value_of_another_size_changes_nothing(field: Field) -> None:
    field.from_bus("DPST-9-1", DPTArray((0x0C, 0x33)))
    field.from_bus("DPST-9-1", DPTArray((0x0C,)))
    assert field.sent() == DPTArray((0x0C, 0x33))


def test_another_type_starts_empty(field: Field) -> None:
    field.from_bus("DPST-9-1", DPTArray((0x0C, 0x33)))
    field.show("DPST-9-4")
    assert field.state() == [("", 0, 0)]
    assert field.refused()
    field.show("DPST-9-1")
    assert field.value.error == ""


# --- Switches that can be not valid ----------------------------------------------------------


# 19.001, 247.600: bit 6 of octet 7 is the working day, bit 5 that it is not valid; the other
# parts of the date and time are left out (0x1E). 27.001: 16 bits of what is valid, 16 states.
_NOT_VALID: list[tuple[str, str, dict[str, str], dict[str, tuple[int, ...]]]] = [
    (
        "DPST-19-1",
        "working_day",
        {},
        {
            "-": (0, 0, 0, 0, 0, 0, 0x3E, 0),
            "Off": (0, 0, 0, 0, 0, 0, 0x1E, 0),
            "On": (0, 0, 0, 0, 0, 0, 0x5E, 0),
        },
    ),
    (
        "DPST-247-600",
        "working_day",
        {"automated_test_interval": "258", "test_execution_time": "3"},
        {
            "-": (0, 0, 0, 0, 0, 0, 0x3E, 0, 1, 2, 0, 3),
            "Off": (0, 0, 0, 0, 0, 0, 0x1E, 0, 1, 2, 0, 3),
            "On": (0, 0, 0, 0, 0, 0, 0x5E, 0, 1, 2, 0, 3),
        },
    ),
    (
        "DPST-27-1",
        "output_2",
        {},
        {"-": (0, 0, 0, 0), "Off": (0, 2, 0, 0), "On": (0, 2, 0, 2)},
    ),
    (
        "DPST-27-1",
        "output_16",
        {},
        {"-": (0, 0, 0, 0), "Off": (0x80, 0, 0, 0), "On": (0x80, 0, 0x80, 0)},
    ),
]


@pytest.mark.parametrize(("token", "name", "texts", "states"), _NOT_VALID)
def test_a_switch_that_can_be_not_valid_has_three_states(
    field: Field,
    token: str,
    name: str,
    texts: dict[str, str],
    states: dict[str, tuple[int, ...]],
) -> None:
    field.show(token)
    _fill(texts)(field)
    # Not chosen, it is sent as not valid.
    assert field.sent() == DPTArray(states["-"])
    for state in ("On", "Off", "-"):
        field.choose(state, f"value_{name}")
        entered = field.state()
        payload = DPTArray(states[state])
        assert field.sent() == payload
        decoded: Any = _xknx(token).from_knx(payload)
        assert decoded.as_dict()[name] is {"-": None, "Off": False, "On": True}[state]
        field.reset()
        field.from_bus(token, payload)
        assert field.state() == entered
        assert field.sent() == payload


def test_the_drop_down_of_a_switch_offers_not_valid_off_and_on(field: Field) -> None:
    field.show("DPST-19-1")
    before = field.labels()
    field.click("value_working_day")
    assert [text for text in field.labels() if text not in before] == ["-", "Off", "On"]
    field.click("On")
    # The day of the week and the working day; the other switches stay a checkbox.
    assert field.previews == ["-", "On"]


def test_outputs_from_the_bus_are_shown_as_they_are(field: Field) -> None:
    # Valid: 1, 2 and 16; on: 1 and 16.
    payload = DPTArray((0x80, 0x03, 0x80, 0x01))
    field.from_bus("DPST-27-1", payload)
    assert field.previews == ["On", "Off", *["-"] * 13, "On"]
    assert field.sent() == payload


def _switches() -> dict[str, tuple[list[str], list[str]]]:
    """The switches of every compound type of xknx: always valid, and possibly not valid (None
    in a value whose fields are all left out)."""
    switches: dict[str, tuple[list[str], list[str]]] = {}
    for transcoder in DPTComplex.dpt_class_tree():
        if not issubclass(transcoder, DPTComplex) or transcoder.dpt_main_number is None:
            continue
        booleans = [
            spec for spec in transcoder.get_dict_schema() if spec["type"] == "boolean"
        ]
        if booleans:
            main, sub = transcoder.dpt_main_number, transcoder.dpt_sub_number
            token = f"DPT-{main}" if sub is None else f"DPST-{main}-{sub}"
            hints = get_type_hints(
                KNXDateTime if token == "DPST-247-600" else transcoder.data_type
            )
            names = [spec["name"] for spec in booleans]
            switches[token] = (
                [name for name in names if hints.get(name) != bool | None],
                [name for name in names if hints.get(name) == bool | None],
            )
    return switches


_SWITCHES = _switches()


def test_only_these_types_have_switches_that_can_be_not_valid() -> None:
    assert {token: names for token, (_, names) in _SWITCHES.items() if names} == {
        "DPST-19-1": ["working_day"],
        "DPST-27-1": [f"output_{number}" for number in range(1, 17)],
        "DPST-247-600": ["working_day"],
    }


@pytest.mark.parametrize("token", [token for token in _SWITCHES if _SWITCHES[token][0]])
def test_a_switch_that_is_always_valid_stays_a_checkbox(token: str) -> None:
    value = DptValueInput("value")
    assert value.can_write(token, {})
    editor = value._editor
    assert isinstance(editor, dpt_value._Fields)
    kinds = {item.name: item.kind for item in editor.fields}
    always, optional = _SWITCHES[token]
    assert {kinds[name] for name in always} == {"boolean"}
    assert {kinds[name] for name in optional} <= {"switch"}
    for item in editor.fields:
        if item.kind in ("integer", "float"):
            item.text = str(item.minimum or 0) if item.required else ""
    for checked in (False, True):
        for item in editor.fields:
            if item.kind == "boolean":
                item.checked = checked
        payload = value.payload()
        if token == "DPST-21-1000" and not checked:
            # xknx refuses it without its first switch (asynchronous).
            assert value.error == S.DPT_VALUE_INVALID
            continue
        assert payload is not None, value.error
        decoded: Any = _xknx(token).from_knx(payload)
        assert {decoded.as_dict()[name] for name in always} == {checked}


class _Screen:
    """The Write Value dialog on a screen of this size."""

    def __init__(
        self,
        field: Field,
        width: int,
        height: int,
        token: str | None = "DPST-27-1",
        names: dict[str, str] | None = None,
    ) -> None:
        self.field = field
        self.size = (width, height)
        self.written: list[tuple[str, Payload]] = []
        self.window = (0.0, 0.0, 0.0, 0.0)
        self.scroll = (0.0, 0.0)
        self.actions = GroupValueActions(
            GroupValueBus(
                connected=lambda: True,
                read=lambda _: None,
                write=lambda address, value: self.written.append((address, value)),
                formats=lambda: _NO_FORMATS,
                names=lambda: names or {},
            ),
            "value",
        )
        self.actions._address, self.actions._name = "1/2/3", "Outputs"
        self.actions._dpt, self.actions._open = token, True
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, height)
        self.frames(12)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.field.items.clear()
            self.field.previews.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.begin("Host")
            self.actions.render()
            imgui.end()
            imgui.end_frame()
            imgui.render()
            window = internal.find_window_by_name(S_PROJECT.GA_WRITE_VALUE_TITLE)
            self.window = (
                window.inner_clip_rect.min.x,
                window.inner_clip_rect.min.y,
                window.inner_clip_rect.max.x,
                window.inner_clip_rect.max.y,
            )
            self.scroll = (window.scroll_max.x, window.scroll_max.y)

    def _place(self, label: str) -> tuple[float, float]:
        return next(
            pos
            for name, pos in self.field.items
            if label in (name, name.partition("##")[0], name.rpartition("##")[2])
        )

    def reach(self, label: str) -> tuple[float, float]:
        """Scroll until this item is seen, as with a finger or the wheel."""
        left, top, right, bottom = self.window
        io = imgui.get_io()
        for _ in range(80):
            x, y = self._place(label)
            if top + 8 <= y <= bottom - 8:
                assert left <= x <= right
                return x, y
            io.add_mouse_pos_event(left + 4, (top + bottom) / 2)
            io.add_mouse_wheel_event(0, 0.5 if y < top + 8 else -0.5)
            self.frames(3)
        raise AssertionError(f"{label} cannot be reached")

    def click(self, label: str, *, listed: bool = False) -> None:
        x, y = self._place(label) if listed else self.reach(label)
        assert 0 <= x <= self.size[0] and 0 <= y <= self.size[1]
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(30)


@pytest.mark.parametrize("size", [(360, 640), (640, 360)], ids=["upright", "across"])
def test_the_outputs_are_set_on_a_small_screen(
    field: Field, size: tuple[int, int]
) -> None:
    screen = _Screen(field, *size)
    # Everything fits its width: only up and down is scrolled.
    assert screen.scroll[0] == 0
    for number in range(1, 17):
        screen.click(f"value_output_{number}")
        screen.click("On" if number % 2 else "Off", listed=True)
    assert field.previews == ["On", "Off"] * 8
    screen.click("Write")
    assert screen.written == [("1/2/3", DPTArray((0xFF, 0xFF, 0x55, 0x55)))]


@pytest.mark.parametrize("size", [(360, 640), (640, 360)], ids=["upright", "across"])
def test_a_type_is_chosen_on_a_small_screen(
    field: Field, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    """For a group address without one: the drop-down, then the field of the chosen type."""
    field._record(monkeypatch, dpt_select, "begin_combo")
    names = {"DPT-5": "8-bit unsigned value", "DPST-5-1": "percentage (0..100%)"}
    screen = _Screen(field, *size, token=None, names=names)
    assert screen.scroll[0] == 0
    screen.click("Write")
    assert screen.written == []
    screen.click("value_type")
    screen.click("5.001 percentage (0..100%)", listed=True)
    assert field.previews == ["5.001 percentage (0..100%)"]
    screen.click("value")
    imgui.get_io().add_input_characters_utf8("50")
    screen.frames(4)
    screen.click("Write")
    assert screen.written == [("1/2/3", DPTArray((0x80,)))]


# --- Decimal comma and point -----------------------------------------------------------------


@pytest.mark.parametrize(
    "regional",
    [RegionalFormat(decimal=",", group="."), RegionalFormat(decimal=".", group=",")],
    ids=["comma", "point"],
)
def test_comma_and_point_give_the_same_number(
    field: Field, monkeypatch: pytest.MonkeyPatch, regional: RegionalFormat
) -> None:
    monkeypatch.setattr(dpt_value, "regional_format", lambda: regional)
    layout: Formats = {"DPST-99-1": CompositeFormat((FieldFormat("float", 16),))}
    for text in ("21,5", "21.5"):
        for token in ("DPST-9-1", "DPST-99-1"):
            field.show(token, layout)
            field.enter(text)
            assert field.sent() == DPTArray((0x0C, 0x33))
        field.show("DPST-242-600")
        field.enter(text.replace("21", "0"), "value_x_axis")
        field.enter("0", "value_y_axis")
        assert field.sent() == DPTArray((0x80, 0, 0, 0, 0, 0b10))
    field.from_bus("DPST-9-1", DPTArray((0x0C, 0x33)))
    assert field.state() == [(f"21{regional.decimal}5", 0, 0)]


@pytest.mark.parametrize(
    ("regional", "text"),
    [
        (RegionalFormat(decimal=",", group="."), "1,000.5"),
        (RegionalFormat(decimal=".", group=","), "1.000,5"),
        (RegionalFormat(decimal=".", group="\u2019"), "1,000.5"),
        (RegionalFormat(decimal=".", group="\u2019"), "1.000,5"),
    ],
    ids=["german", "english", "swiss", "swiss_comma"],
)
@pytest.mark.parametrize("token", ["DPST-14-56", "DPST-99-1"])
def test_the_separators_of_another_language_are_refused(
    field: Field,
    monkeypatch: pytest.MonkeyPatch,
    regional: RegionalFormat,
    text: str,
    token: str,
) -> None:
    monkeypatch.setattr(dpt_value, "regional_format", lambda: regional)
    layout: Formats = {"DPST-99-1": CompositeFormat((FieldFormat("float", 32),))}
    field.show(token, layout).enter(text)
    assert field.refused() == S.DPT_VALUE_NOT_A_NUMBER
    assert field.state() == [(text, 0, 0)]


# --- Drop-downs, radio buttons and the dialog of a one-line bar ------------------------------


def test_two_options_are_radio_buttons_and_more_a_drop_down(field: Field) -> None:
    formats: Formats = {"DPST-1-8": BitFormat("Up", "Down"), **_MODES}
    field.show("DPST-1-8", formats)
    assert field.labels() == ["Up", "Down"]
    field.click("Down")
    assert field.sent() == DPTBinary(1)
    field.click("Up")
    assert field.sent() == DPTBinary(0)
    field.show("DPST-20-102", formats).click("value")
    assert field.labels()[1:] == ["Auto", "Comfort", "Economy"]
    field.click("Economy")
    assert field.previews == ["Economy"]
    assert field.sent() == DPTArray((3,))


def test_the_unit_is_shown_and_enter_submits(field: Field) -> None:
    field.show("DPST-9-1").enter("21.5")
    assert field.texts == ["°C"]
    assert not field.submitted
    field.key(ENTER)
    assert field.submitted


@pytest.mark.parametrize("answer", ["OK", "Enter", "Cancel", "Escape"])
@pytest.mark.parametrize("token", ["DPST-10-1", "DPST-99-1"])
def test_a_compound_value_of_a_one_line_bar_is_edited_in_a_dialog(
    field: Field, token: str, answer: str
) -> None:
    formats: Formats = {
        "DPST-99-1": CompositeFormat(
            tuple(FieldFormat("unsigned", 8, name=name) for name in ("h", "m", "s"))
        )
    }
    before = DPTArray((1, 2, 3))
    field.from_bus(token, before, formats)
    field.show(token, formats, inline=True)
    assert field.labels() == ["Edit…"]
    field.click("Edit…")
    field.enter("7", "value_0" if token == "DPST-99-1" else "value_hour")
    if answer in ("OK", "Cancel"):
        field.click(answer)
    else:
        # Leaves the text field first where that takes the key.
        for _ in range(2):
            if field.labels() != ["Edit…"]:
                field.key(ENTER if answer == "Enter" else ESCAPE)
                field.frames(10)
    assert field.labels() == ["Edit…"]
    kept = answer in ("OK", "Enter")
    assert field.sent() == (DPTArray((7, 2, 3)) if kept else before)
    # Enter in the dialog keeps the value, it does not send it.
    assert not field.submitted


# --- Types described by the KNX master data only ---------------------------------------------


def _layout(*fields: FieldFormat) -> Formats:
    return {"DPST-99-1": CompositeFormat(fields)}


def test_master_fields_of_single_bits(field: Field) -> None:
    formats = _layout(
        FieldFormat("reserved", 5),
        FieldFormat("bit", 1, name="a", cleared="closed", set="open"),
        FieldFormat("bit", 1, name="b", cleared="cold", set="warm"),
        FieldFormat("bit", 1, name="c", cleared="dry", set="wet"),
    )
    field.show("DPST-99-1", formats)
    assert field.texts == ["A", "B", "C"]
    field.click("Open")
    field.click("Wet")
    assert field.sent() == DPTArray((0b101,))
    field.click("Dry")
    assert field.sent() == DPTArray((0b100,))
    # The reserved bits are ignored when read, and sent as 0.
    field.from_bus("DPST-99-1", DPTArray((0b11111010,)), formats)
    assert [selected for _, selected, _ in field.state()[1:]] == [0, 1, 0]
    assert field.sent() == DPTArray((0b010,))


def test_master_fields_of_up_to_six_bits_are_sent_as_bits(field: Field) -> None:
    formats = _layout(FieldFormat("bit", 1, name="up"), FieldFormat("unsigned", 3))
    field.show("DPST-99-1", formats).click("1")
    field.enter("5", "value_1")
    assert field.sent() == DPTBinary(0b1101)
    field.from_bus("DPST-99-1", DPTBinary(0b0110), formats)
    assert field.state() == [("", 0, 0), ("6", 0, 0)]


def test_master_fields_of_whole_octets(field: Field) -> None:
    formats = _layout(
        FieldFormat("unsigned", 16, name="first"),
        FieldFormat("unsigned", 8, name="second", minimum=1, maximum=9),
    )
    field.show("DPST-99-1", formats)
    assert field.hints == ["0 … 65535", "1 … 9"]
    field.enter("258", "value_0")
    for text, octet in (("1", 1), ("9", 9)):
        field.enter(text, "value_1")
        assert field.sent() == DPTArray((1, 2, octet))
    for text in ("0", "10"):
        field.enter(text, "value_1")
        assert field.refused() == "Second: Enter a value from 1 to 9."
    field.enter("2.5", "value_1")
    assert field.refused() == f"Second: {S.DPT_VALUE_WHOLE_NUMBER}"
    field.enter("", "value_1")
    assert field.refused() == f"Second: {S.DPT_VALUE_NOT_A_NUMBER}"
    field.from_bus("DPST-99-1", DPTArray((0xFF, 0xFE, 3)), formats)
    assert [text for text, *_ in field.state()] == ["65534", "3"]


def test_a_master_field_with_a_sign(field: Field) -> None:
    formats = _layout(FieldFormat("signed", 8, unit="K"))
    field.show("DPST-99-1", formats)
    assert field.hints == ["-128 … 127"]
    assert field.texts == ["K"]
    for text, octet in (("-128", 0x80), ("-1", 0xFF), ("127", 0x7F)):
        field.enter(text)
        assert field.sent() == DPTArray((octet,))
        field.reset()
        field.from_bus("DPST-99-1", DPTArray((octet,)), formats)
        assert field.state() == [(text, 0, 0)]
    for text in ("-129", "128"):
        field.enter(text)
        assert field.refused() == "Enter a value from -128 to 127."


def test_a_master_field_with_a_factor(field: Field) -> None:
    formats = _layout(FieldFormat("signed", 16, coefficient=0.1, offset=5.0))
    field.show("DPST-99-1", formats)
    assert field.hints == ["-3271.8 … 3281.7"]
    for text, raw in (("5", 0), ("4.9", 0xFFFF), ("-3271.8", 0x8000), ("8.9", 39)):
        payload = DPTArray(raw.to_bytes(2, "big"))
        field.enter(text)
        assert field.sent() == payload
        field.reset()
        field.from_bus("DPST-99-1", payload, formats)
        assert field.state() == [(text, 0, 0)]
    field.enter("3281.8")
    assert field.refused() == "Enter a value from -3271.8 to 3281.7."


def test_limits_given_as_raw_numbers_are_shown_with_the_factor(field: Field) -> None:
    # As in the KNX master data of 287.600, whose time period is in steps of 100 ms.
    formats = _layout(
        FieldFormat("unsigned", 16, coefficient=100.0, minimum=0.0, maximum=65535.0)
    )
    field.show("DPST-99-1", formats)
    assert field.hints == ["0 … 6553500"]
    field.enter("6553500")
    assert field.sent() == DPTArray((0xFF, 0xFF))
    field.enter("6553600")
    assert field.refused() == "Enter a value from 0 to 6553500."


@pytest.mark.parametrize(
    ("width", "payload"),
    [
        (16, DPTArray((0x0C, 0x33))),
        (32, DPTArray((0x41, 0xAC, 0, 0))),
        (64, DPTArray((0x40, 0x35, 0x80, 0, 0, 0, 0, 0))),
    ],
)
def test_a_master_field_in_floating_point(
    field: Field, width: int, payload: Payload
) -> None:
    formats = _layout(FieldFormat("float", width, minimum=-30.0, maximum=30.0))
    field.show("DPST-99-1", formats).enter("21.5")
    assert field.sent() == payload
    field.reset()
    field.from_bus("DPST-99-1", payload, formats)
    assert field.state() == [("21.5", 0, 0)]
    for text in ("-30.5", "30.5"):
        field.enter(text)
        assert field.refused() == "Enter a value from -30 to 30."


def test_a_master_field_of_text(field: Field) -> None:
    formats = _layout(FieldFormat("string", 32, encoding="us-ascii"))
    field.show("DPST-99-1", formats).enter("ab")
    assert field.sent() == DPTArray(b"ab\0\0")
    for text in ("ü", "abcde"):
        field.enter(text)
        assert field.refused()
    field.from_bus("DPST-99-1", DPTArray(b"xyz\0"), formats)
    assert field.state() == [("xyz", 0, 0)]


def test_master_fields_that_do_not_fill_octets_are_refused(field: Field) -> None:
    field.show("DPST-99-1", _layout(FieldFormat("unsigned", 7))).enter("0")
    assert field.refused() == S.DPT_VALUE_INVALID


# --- No type, or one the editor does not know ------------------------------------------------


@pytest.mark.parametrize("token", [None, "DPST-99-1"])
def test_without_a_known_type_nothing_can_be_entered(
    field: Field, token: str | None
) -> None:
    field.show(token)
    assert field.texts == [S.DPT_VALUE_UNSUPPORTED]
    assert field.items == []
    assert not field.value.can_write(token, {})
    field.value.set_payload(token, {}, DPTArray((1,)))
    assert field.refused() == S.DPT_VALUE_UNSUPPORTED


def test_a_main_type_the_editor_does_not_know_takes_a_number_of_its_size(
    field: Field,
) -> None:
    # What dpt_formats gives a main type whose subtypes have nothing in common.
    formats: Formats = {"DPT-99": CompositeFormat((FieldFormat("unsigned", 16),))}
    field.show("DPT-99", formats).enter("5")
    assert field.sent() == DPTArray((0, 5))
    field.enter("65536")
    assert field.refused() == "Enter a value from 0 to 65535."


class _Anything(DPTBase):
    """A type xknx encodes that is none of its kinds: on/off, a number or a text by its octet."""

    payload_type = DPTArray
    payload_length = 2
    dpt_main_number = None  # not in xknx's list of types

    @classmethod
    def from_knx(cls, payload: Payload) -> Any:
        kind, raw = cls.validate_payload(payload)
        return [bool(raw), raw / 2, chr(raw)][kind]

    @classmethod
    def to_knx(cls, value: Any) -> DPTArray:
        if isinstance(value, bool):
            return DPTArray((0, value))
        if isinstance(value, int | float):
            return DPTArray((1, int(value * 2)))
        return DPTArray((2, ord(value)))


@pytest.mark.parametrize(
    ("text", "payload", "shown"),
    [
        ("on", (0, 1), "on"),
        ("True", (0, 1), "on"),
        ("off", (0, 0), "off"),
        ("no", (0, 0), "off"),
        ("2.5", (1, 5), "2.5"),
        ("2,5", (1, 5), "2.5"),
        (" x ", (2, 120), "x"),
    ],
)
def test_a_type_of_no_known_kind_takes_on_off_a_number_or_a_text(
    field: Field,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    payload: tuple[int, int],
    shown: str,
) -> None:
    monkeypatch.setattr(dpt_value, "transcoder_for", lambda _: _Anything)
    field.show("DPST-99-1").enter(text)
    assert field.sent() == DPTArray(payload)
    field.reset()
    field.from_bus("DPST-99-1", DPTArray(payload))
    assert field.state() == [(shown, 0, 0)]
    field.enter("xyz")
    assert field.refused() == S.DPT_VALUE_INVALID
