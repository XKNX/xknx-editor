"""The value input for a group address: which input a DPT gets and how the entry is encoded."""

from __future__ import annotations

import pytest
from imgui_bundle import imgui
from xknx.dpt.payload import DPTArray, DPTBinary

from editor_gui.widgets import dpt_value
from editor_gui.widgets.dpt_value import DptValueInput, dpt_label, type_label
from xknxeditor.app.dpt_formats import (
    BitFormat,
    CompositeFormat,
    EnumFormat,
    FieldFormat,
    NumberFormat,
    SubtypeFormat,
    TypeNames,
)


@pytest.fixture(autouse=True)
def _point_decimal(monkeypatch: pytest.MonkeyPatch) -> None:
    from xknxeditor.app.regional import RegionalFormat

    monkeypatch.setattr(
        dpt_value, "regional_format", lambda: RegionalFormat(decimal=",", group=".")
    )


def _editor(token: str, formats: dict | None = None):  # type: ignore[type-arg]
    editor = dpt_value._editor_for(token, formats or {})
    assert editor is not None
    return editor


def test_bit_type_offers_the_master_data_texts() -> None:
    editor = _editor("DPST-1-8", {"DPST-1-8": BitFormat("Up", "Down")})
    assert [label for label, _ in editor.options] == ["Up", "Down"]
    editor.selected = 1
    assert editor.payload() == DPTBinary(1)


def test_bit_type_without_master_data_uses_the_xknx_values() -> None:
    editor = _editor("DPST-1-1")
    assert [label for label, _ in editor.options] == ["Off", "On"]
    assert editor.payload() == DPTBinary(0)


def test_enumeration_offers_every_value() -> None:
    editor = _editor(
        "DPST-20-102", {"DPST-20-102": EnumFormat({1: "Comfort", 0: "Auto"})}
    )
    assert [label for label, _ in editor.options] == ["Auto", "Comfort"]
    editor.selected = 1
    assert editor.payload() == DPTArray((1,))


def test_number_accepts_the_regional_decimal_and_checks_the_range() -> None:
    editor = _editor("DPST-9-1")
    assert editor.unit == "°C"
    editor.text = "21,5"
    assert editor.payload() == DPTArray((0x0C, 0x33))
    editor.text = str(int(editor.transcoder.value_max) + 1)
    with pytest.raises(ValueError, match=str(int(editor.transcoder.value_max))):
        editor.payload()
    editor.text = "warm"
    with pytest.raises(ValueError):
        editor.payload()


def test_integer_types_want_whole_numbers() -> None:
    editor = _editor("DPST-7-1")
    editor.text = "2,5"
    with pytest.raises(ValueError):
        editor.payload()
    editor.text = "65535"
    assert editor.payload() == DPTArray((0xFF, 0xFF))


def test_text_is_limited_to_the_type_length() -> None:
    editor = _editor("DPST-16-0")
    editor.text = "x" * 15
    with pytest.raises(ValueError, match="14"):
        editor.payload()
    editor.text = "Hallo"
    assert editor.payload().value[:5] == tuple(b"Hallo")


def test_compound_type_has_one_input_per_field() -> None:
    editor = _editor("DPST-3-7")
    assert [f.name for f in editor.fields] == ["control", "step_code"]
    control, step = editor.fields
    control.selected = control.options.index("increase")
    step.text = "3"
    assert editor.payload() == DPTBinary(0b1011)
    step.text = "9"
    with pytest.raises(ValueError):
        editor.payload()


def test_value_seen_on_the_bus_prefills_the_input() -> None:
    value = DptValueInput("test")
    value.set_payload("DPST-10-1", {}, DPTArray((12, 5, 0)))
    payload = value.payload()
    assert payload == DPTArray((12, 5, 0))


def test_unknown_type_cannot_be_written() -> None:
    value = DptValueInput("test")
    assert not value.can_write(None, {})
    assert value.payload() is None
    assert value.error


def test_dpt_label() -> None:
    assert dpt_label("DPST-1-1") == "1.001 Switch"
    assert dpt_label(None) == ""


def test_type_without_limits_has_no_range_hint() -> None:
    editor = _editor("DPST-14-56")
    assert (
        dpt_value._range_hint(editor.transcoder.value_min, editor.transcoder.value_max)
        == ""
    )
    assert dpt_value._range_hint(-273.0, 670760.0) == "-273 … 670760"
    editor.text = "inf"
    with pytest.raises(ValueError):
        editor.payload()
    editor.text = "1,5"
    assert editor.payload() == DPTArray((0x3F, 0xC0, 0x00, 0x00))


@pytest.mark.parametrize(
    ("token", "width"), [("DPST-14-56", 32), ("DPST-99-1", 32), ("DPST-99-1", 16)]
)
def test_unencodable_float_reports_an_input_error(
    monkeypatch: pytest.MonkeyPatch, token: str, width: int
) -> None:
    value = DptValueInput("power")
    layout = _layout(FieldFormat("float", width))
    monkeypatch.setattr(dpt_value.imgui, "push_id", lambda *_: None)
    monkeypatch.setattr(dpt_value.imgui, "pop_id", lambda: None)
    monkeypatch.setattr(dpt_value.imgui, "set_next_item_width", lambda *_: None)
    monkeypatch.setattr(dpt_value.imgui, "same_line", lambda: None)
    monkeypatch.setattr(dpt_value.imgui, "text_disabled", lambda *_: None)
    monkeypatch.setattr(
        dpt_value.imgui, "input_text_with_hint", lambda *_: (True, "1e100")
    )
    assert value.render(token, layout)
    assert value.payload() is None
    assert value.error


def _layout(*fields: FieldFormat) -> dict[str, CompositeFormat]:
    return {"DPST-99-1": CompositeFormat(fields)}


def test_utf8_string_without_xknx_class_is_text() -> None:
    layout = {
        "DPST-28-1": CompositeFormat(
            (
                FieldFormat(
                    "string",
                    312,
                    encoding="utf-8",
                    variable_length=True,
                    null_terminated=True,
                ),
            )
        )
    }
    editor = _editor("DPST-28-1", layout)
    editor.fields[0].text = "Grüße"
    assert editor.payload() == DPTArray("Grüße".encode() + b"\x00")
    editor.fields[0].text = "x" * 39
    with pytest.raises(ValueError, match="39"):
        editor.payload()


def test_master_layout_packs_fields_most_significant_first() -> None:
    # DPT 26.001 scene information: reserved bit, active flag, 6-bit scene number.
    layout = _layout(
        FieldFormat("reserved", 1),
        FieldFormat("bit", 1, cleared="scene is active", set="scene is inactive"),
        FieldFormat("unsigned", 6, name="SceneNumber", minimum=0, maximum=63),
    )
    editor = _editor("DPST-99-1", layout)
    _, flag, scene = editor.fields
    flag.selected = 1
    scene.text = "5"
    assert editor.payload() == DPTArray((0x45,))
    scene.text = "64"
    with pytest.raises(ValueError, match="Scene Number"):
        editor.payload()
    scene.text = ""
    flag.selected = 0
    editor.set_payload(DPTArray((0x45,)))
    assert (flag.selected, scene.text) == (1, "5")


def test_truncated_bus_value_keeps_previous_fields_together() -> None:
    layout = _layout(FieldFormat("unsigned", 8), FieldFormat("unsigned", 8))
    value = DptValueInput("pair")
    value.set_payload("DPST-99-1", layout, DPTArray((1, 2)))
    value.set_payload("DPST-99-1", layout, DPTArray((3,)))
    assert value.payload() == DPTArray((1, 2))


def test_master_layout_scales_and_encodes_floats() -> None:
    layout = _layout(
        FieldFormat("unsigned", 8, name="S", unit="%", coefficient=0.3921566),
        FieldFormat("float", 16, name="Temp", unit="°C"),
    )
    editor = _editor("DPST-99-1", layout)
    saturation, temperature = editor.fields
    saturation.text = "100"
    temperature.text = "21,5"
    assert editor.payload() == DPTArray((0xFF, 0x0C, 0x33))


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("index of access identification code", "Index of Access Identification Code"),
        ("SceneNumber", "Scene Number"),
        ("DHW mode", "DHW Mode"),
        ("step code", "Step Code"),
        ("Regulation (blackboard light)", "Regulation (Blackboard Light)"),
        ("time (in seconds)", "Time (in Seconds)"),
    ],
)
def test_title_case(text: str, title: str) -> None:
    assert dpt_value.title_case(text) == title


def test_unnamed_values_are_numbered() -> None:
    digit = FieldFormat("unsigned", 4, minimum=0, maximum=9)
    layout = _layout(
        digit,
        digit,
        FieldFormat("bit", 1, name="read direction", cleared="l", set="r"),
        FieldFormat("reserved", 3),
    )
    editor = _editor("DPST-99-1", layout)
    assert [f.label for f in editor.fields] == [
        "Value 1",
        "Value 2",
        "Read Direction",
        "",
    ]


def test_dpt_label_prefers_the_master_data_name() -> None:
    names = {"DPST-15-0": "entrance access", "DPT-21": "8-bit set"}
    assert dpt_label("DPST-15-0", names) == "15.000 Entrance Access"
    assert dpt_label("DPT-21", names) == "21.xxx 8-bit Set"


def test_value_texts_start_upper_case() -> None:
    editor = _editor("DPST-1-2", {"DPST-1-2": BitFormat("not accepted", "accepted")})
    assert [label for label, _ in editor.options] == ["Not accepted", "Accepted"]
    assert dpt_value.value_text("DHW mode") == "DHW mode"


def test_main_type_is_written_like_its_default_subtype() -> None:
    editor = _editor("DPT-16", {"DPT-16": SubtypeFormat("DPST-16-1")})
    editor.text = "Grüße"
    assert editor.payload().value[:5] == tuple("Grüße".encode("latin-1"))


def _master_type(number: int, size: int, *subtypes: tuple[str, bool, list]) -> object:  # type: ignore[type-arg]
    from types import SimpleNamespace

    return SimpleNamespace(
        number=number,
        size_in_bit=size,
        datapoint_subtypes=SimpleNamespace(
            datapoint_subtype=[
                SimpleNamespace(
                    id=sid, default=default, format=SimpleNamespace(choice=choice)
                )
                for sid, default, choice in subtypes
            ]
        ),
    )


class FormatUnsignedInteger:
    def __init__(self, width: int, name: str = "", unit: str = "") -> None:
        self.width, self.name, self.unit = width, name, unit


class FormatBit:
    def __init__(self, name: str = "") -> None:
        self.name, self.cleared, self.set = name, "off", "on"


class FormatReserved:
    def __init__(self, width: int) -> None:
        self.width = width


def test_main_type_without_default_subtype() -> None:
    from xknxeditor.app import dpt_formats

    marked = _master_type(
        9, 8, ("DPST-9-1", False, [FormatBit()]), ("DPST-9-2", True, [FormatBit()])
    )
    assert dpt_formats._main_format(marked, {}) == SubtypeFormat("DPST-9-2")
    only = _master_type(9, 8, ("DPST-9-5", False, [FormatBit()]))
    assert dpt_formats._main_format(only, {}) == SubtypeFormat("DPST-9-5")
    # Same layout in every subtype: kept, without the subtype's names and units.
    shared = _master_type(
        9,
        16,
        (
            "DPST-9-1",
            False,
            [FormatUnsignedInteger(8, "H", "°"), FormatUnsignedInteger(8, "S")],
        ),
        (
            "DPST-9-2",
            False,
            [FormatUnsignedInteger(8, "R"), FormatUnsignedInteger(8, "G")],
        ),
    )
    assert dpt_formats._main_format(shared, {}) == CompositeFormat(
        (FieldFormat("unsigned", 8), FieldFormat("unsigned", 8))
    )
    # Different layouts: a plain number of the main type's size.
    mixed = _master_type(
        9,
        8,
        ("DPST-9-1", False, [FormatReserved(7), FormatBit()]),
        ("DPST-9-2", False, [FormatBit()] * 8),
    )
    assert dpt_formats._main_format(mixed, {}) == CompositeFormat(
        (FieldFormat("unsigned", 8),)
    )


def test_regional_number_entry_and_bus_display(monkeypatch: pytest.MonkeyPatch) -> None:
    value = DptValueInput("power")
    token = "DPST-14-56"
    formats = {token: NumberFormat("kW")}
    units: list[str] = []
    shown: list[str] = []
    entries = iter(["nan", "1.234,5", "1234.5"])

    def enter(label: str, hint: str, text: str, flags: int) -> tuple[bool, str]:
        shown.append(text)
        return True, next(entries)

    monkeypatch.setattr(imgui, "push_id", lambda *_: None)
    monkeypatch.setattr(imgui, "pop_id", lambda: None)
    monkeypatch.setattr(imgui, "set_next_item_width", lambda *_: None)
    monkeypatch.setattr(imgui, "same_line", lambda: None)
    monkeypatch.setattr(imgui, "text_disabled", units.append)
    monkeypatch.setattr(imgui, "input_text_with_hint", enter)
    assert value.render(token, formats)
    assert value.payload() is None
    assert value.error
    assert value.render(token, formats)
    payload = DPTArray((0x44, 0x9A, 0x50, 0))
    assert value.payload() == payload
    assert not value.error
    value.reset()
    value.set_payload(token, formats, payload)
    assert value.render(token, formats)
    assert shown == ["", "nan", "1234,5"]
    assert units == ["kW"] * 3
    assert value.payload() == payload


def test_render_bus_values_without_editing() -> None:
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        imgui.new_frame()
        try:
            for token, payload in [
                ("DPST-1-1", DPTBinary(1)),
                ("DPST-10-1", DPTArray((0xB7, 59, 59))),
                ("DPST-11-1", DPTArray((29, 2, 24))),
                ("DPST-16-1", DPTArray(b"Gr\xfc\xdfe".ljust(14, b"\0"))),
                ("DPST-20-102", DPTArray((3,))),
            ]:
                value = DptValueInput(token)
                formats = {
                    "DPST-20-102": EnumFormat({0: "auto", 1: "comfort", 3: "economy"})
                }
                value.set_payload(token, formats, payload)
                assert not value.render(token, formats, column=120)
                assert value.payload() == payload
        finally:
            imgui.end_frame()
    finally:
        imgui.destroy_context(ctx)


def test_composite_fields_round_trip() -> None:
    layout = _layout(
        FieldFormat("reserved", 5),
        FieldFormat("bit", 1, cleared="off", set="on"),
        FieldFormat("enum", 2, name="fan mode", texts=((0, "auto"), (3, "boost"))),
        FieldFormat("signed", 8, name="target temperature", coefficient=0.5, offset=10),
        FieldFormat("float", 32, name="power"),
        FieldFormat("string", 32, encoding="utf-8", null_terminated=True),
    )
    payload = DPTArray(b"\x07\xfd\x3f\xc0\0\0A\xc3\xa4\0")
    value = DptValueInput("fan")
    value.set_payload("DPST-99-1", layout, payload)
    assert value.field_labels("DPST-99-1", layout) == [
        "Fan Mode",
        "Target Temperature",
        "Power",
    ]
    assert value.payload() == payload


def test_a_translated_name_is_shown_as_the_master_data_writes_it() -> None:
    english = {"DPST-1-1": "switch", "DPST-1-2": "state of a switch"}
    names = TypeNames(english, {"DPST-1-1": "Zustand der steuerung"})
    assert dpt_label("DPST-1-1", names) == "1.001 Zustand der steuerung"
    # Without a translation: the English one, which gets English title case.
    assert dpt_label("DPST-1-2", names) == "1.002 State of a Switch"
    # Where the English texts are not those of the master data, they stay.
    assert type_label("DPST-1-1", names) == "1.001 Zustand der steuerung"
    assert type_label("DPST-1-2", names) == dpt_label("DPST-1-2")
    assert type_label("DPST-1-1", english) == "1.001 Switch"
    assert type_label("DPT-1", TypeNames({}, {"DPT-1": "1-Bit"})) == "1.xxx 1-Bit"
    assert type_label(None, names) == ""
