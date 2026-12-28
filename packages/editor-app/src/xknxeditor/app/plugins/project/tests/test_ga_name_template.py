from types import SimpleNamespace

from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.ga_name_template import (
    DEFAULT_GA_NAME_TEMPLATE,
    PLACEHOLDERS,
    render_name_template,
)

_FULL = {
    "building": "Haus",
    "floor": "EG",
    "room": "Flur",
    "device": "Taster",
    "devicename": "Taster",
    "devicedescription": "",
    "product": "BE-TAS",
    "manufacturer": "MDT",
    "order": "BE-TAS8",
    "address": "1.1.5",
    "object": "TW 1",
    "ganame": "TW 1",
    "function": "Switch",
    "number": "3",
    "dpt": "1.001",
}


def test_default_template_reproduces_room_device_object_function() -> None:
    assert (
        render_name_template(DEFAULT_GA_NAME_TEMPLATE, _FULL)
        == "Flur-Taster-TW 1-Switch"
    )


def test_no_space_template_keeps_tight_separators_on_empty_middle() -> None:
    values = {**_FULL, "device": ""}
    assert render_name_template("{room}-{device}-{object}", values) == "Flur-TW 1"


def test_space_template_keeps_spaced_separators_on_empty_middle() -> None:
    values = {**_FULL, "device": ""}
    assert render_name_template("{room} - {device} - {object}", values) == "Flur - TW 1"


def test_empty_leading_placeholder_drops_its_separator() -> None:
    values = {**_FULL, "room": ""}
    assert (
        render_name_template("{room} - {device} - {object}", values) == "Taster - TW 1"
    )


def test_empty_middle_placeholder_collapses_separators() -> None:
    values = {**_FULL, "device": ""}
    assert render_name_template("{room} - {device} - {object}", values) == "Flur - TW 1"


def test_empty_trailing_placeholder_drops_its_separator() -> None:
    values = {**_FULL, "function": ""}
    assert render_name_template("{object} - {function}", values) == "TW 1"


def test_slash_template_with_empty_part() -> None:
    assert (
        render_name_template("{building}/{room}: {object}", {**_FULL, "building": ""})
        == "Flur: TW 1"
    )


def test_unknown_placeholder_is_blank_not_an_error() -> None:
    assert render_name_template("{nope} {object}", _FULL) == "TW 1"


def test_all_empty_yields_empty_string() -> None:
    assert render_name_template(DEFAULT_GA_NAME_TEMPLATE, {}) == ""


def test_ganame_alias_equals_object() -> None:
    assert render_name_template("{ganame}", _FULL) == "TW 1"


def test_placeholders_cover_the_default_template_tokens() -> None:
    import re

    for name in re.findall(r"\{(\w+)\}", DEFAULT_GA_NAME_TEMPLATE):
        assert name in PLACEHOLDERS


def test_format_spec_zero_pads_numeric_value() -> None:
    assert render_name_template("{object} {n:02}", {**_FULL, "n": 3}) == "TW 1 03"


def test_format_spec_on_text_value_falls_back() -> None:
    assert render_name_template("{object:02}", _FULL) == "TW 1"


def test_function_values_are_kept_as_they_are() -> None:
    for function in (
        "Licht Ein-/Ausschalten",
        "Sollwertverschiebung +/-",
        "Frost- / Hitzeschutz",
        "Value transmitter - -128...127",
    ):
        values = {**_FULL, "function": function}
        assert (
            render_name_template(DEFAULT_GA_NAME_TEMPLATE, values)
            == f"Flur-Taster-TW 1-{function}"
        )


def test_function_value_is_kept_with_spaced_template_and_empty_placeholder() -> None:
    values = {**_FULL, "room": "", "function": "Frost- / Hitzeschutz"}
    assert (
        render_name_template("{room} - {object} - {function}", values)
        == "TW 1 - Frost- / Hitzeschutz"
    )
    assert (
        render_name_template(
            "{object} - {function}", {**_FULL, "function": "Frost- / Hitzeschutz"}
        )
        == "TW 1 - Frost- / Hitzeschutz"
    )


def test_whitespace_only_value_counts_as_empty() -> None:
    values = {**_FULL, "device": "   "}
    assert render_name_template(DEFAULT_GA_NAME_TEMPLATE, values) == "Flur-TW 1-Switch"


def test_separator_only_value_counts_as_empty() -> None:
    values = {**_FULL, "device": "-"}
    assert render_name_template(DEFAULT_GA_NAME_TEMPLATE, values) == "Flur-TW 1-Switch"


def test_object_with_trailing_colon_drops_it() -> None:
    values = {**_FULL, "object": "Channel B:"}
    assert (
        render_name_template(DEFAULT_GA_NAME_TEMPLATE, values)
        == "Flur-Taster-Channel B-Switch"
    )
    assert render_name_template("{object}", values) == "Channel B"
    assert render_name_template("{object}: {function}", values) == "Channel B: Switch"


def test_colon_within_value_stays() -> None:
    values = {**_FULL, "object": "Channel B: Living Room"}
    assert render_name_template("{object}", values) == "Channel B: Living Room"


def test_value_with_backslash_is_not_interpreted() -> None:
    values = {**_FULL, "function": r"Wert \1"}
    assert (
        render_name_template(DEFAULT_GA_NAME_TEMPLATE, values)
        == r"Flur-Taster-TW 1-Wert \1"
    )


def test_value_with_braces_is_not_interpreted() -> None:
    values = {**_FULL, "function": "{room}"}
    assert (
        render_name_template(DEFAULT_GA_NAME_TEMPLATE, values)
        == "Flur-Taster-TW 1-{room}"
    )


def test_value_with_control_characters_and_marker_is_kept() -> None:
    values = {**_FULL, "function": "a\0b\x01c"}
    assert (
        render_name_template(DEFAULT_GA_NAME_TEMPLATE, values)
        == "Flur-Taster-TW 1-a\0b\x01c"
    )


def test_marker_character_in_template_is_removed() -> None:
    assert render_name_template("\0{room}\0-\0{object}\0", _FULL) == "Flur-TW 1"


def test_object_number_zero_is_rendered() -> None:
    values = {**_FULL, "number": 0}
    assert render_name_template("{object} {number}", values) == "TW 1 0"
    assert render_name_template("{object} {number:02}", values) == "TW 1 00"


def test_ga_object_values_keeps_number_zero() -> None:
    values = BulkEdits._ga_object_values(
        SimpleNamespace(name="Taste", function_text="", number=0)
    )
    assert render_name_template("{object} {number}", values) == "Taste 0"
    assert render_name_template("{object} {number:02}", values) == "Taste 00"


def test_ga_object_values_has_empty_number_when_none() -> None:
    values = BulkEdits._ga_object_values(
        SimpleNamespace(name="Taste", function_text="", number=None)
    )
    assert values["number"] == ""
    assert render_name_template("{object} {number}", values) == "Taste"
