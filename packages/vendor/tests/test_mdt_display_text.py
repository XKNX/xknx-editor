"""Text widths on MDT push button displays, from the widths measured on the devices."""

import pytest

from xknxeditor.vendor.mdt.display_text import (
    GLASS_PUSH_BUTTON_II_SMART,
    PUSH_BUTTON_SMART_55,
    button_text_fields,
    display_for_application,
    fit,
    text_width,
)


def test_glass_push_button_widths_in_pixels() -> None:
    # 14 digits fill a half tile exactly; of 14 "W" only the middle 10 are shown.
    assert text_width("12345678901234", GLASS_PUSH_BUTTON_II_SMART) == 140
    assert text_width("WWWWWWWWWWWWWW", GLASS_PUSH_BUTTON_II_SMART) == 196
    assert text_width("iiiii", GLASS_PUSH_BUTTON_II_SMART) == 25
    assert text_width("Gedimmt 20.4°C", GLASS_PUSH_BUTTON_II_SMART) == 127
    assert text_width("", GLASS_PUSH_BUTTON_II_SMART) == 0


def test_smart_55_widths_in_tenths_of_a_digit() -> None:
    # 7 digits fit in a half tile, 5 "W" no longer do.
    assert text_width("1234567", PUSH_BUTTON_SMART_55) == pytest.approx(69.9)
    assert text_width("WWWWW", PUSH_BUTTON_SMART_55) == pytest.approx(70.0)
    assert fit("1234567", PUSH_BUTTON_SMART_55, "half").fits
    assert not fit("WWWWW", PUSH_BUTTON_SMART_55, "half").fits
    assert fit("1234567890123", PUSH_BUTTON_SMART_55, "line").fits
    assert not fit("WWWWWWWWWWW", PUSH_BUTTON_SMART_55, "line").fits


def test_smart_55_shows_at_most_7_and_13_characters() -> None:
    # "Standard" is narrow enough for a half tile, but the device showed "Standar".
    standard = fit("Standard", PUSH_BUTTON_SMART_55, "half")
    assert standard.width < standard.field
    assert (standard.chars, standard.max_chars) == (8, 7)
    assert not standard.fits
    assert standard.over == 0
    assert fit("Std.", PUSH_BUTTON_SMART_55, "half").fits
    # Of 14 digits on the wide line the 14th was cut off.
    assert not fit("12345678901234", PUSH_BUTTON_SMART_55, "line").fits
    # No character limit is known for the Glass Push Button II Smart.
    long = fit("iiiiiiiiiiiiiiiiiiii", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert long.max_chars is None
    assert long.fits


def test_fit_reports_width_field_and_unknown_characters() -> None:
    result = fit("Beschattung Bereich", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert result.width == 157
    assert result.field == 140
    assert not result.fits
    assert result.over == 17
    assert fit("Beschattung Bereich", GLASS_PUSH_BUTTON_II_SMART, "full").fits
    # Not shown or not measured: counted as wide as the widest character, and named.
    unknown = fit("a§€", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert unknown.unknown == "§€"
    assert unknown.width == 9 + 2 * 15
    with pytest.raises(KeyError):
        fit("x", GLASS_PUSH_BUTTON_II_SMART, "line")


def test_display_for_application() -> None:
    assert (
        display_for_application("M-0083_A-008A-28-7B00") is GLASS_PUSH_BUTTON_II_SMART
    )
    assert display_for_application("M-0083_A-0098-11-29A3") is PUSH_BUTTON_SMART_55
    assert (
        display_for_application("M-0083_A-0098-11-29A3-O0001") is PUSH_BUTTON_SMART_55
    )
    assert display_for_application("M-0083_A-0054-14-0D63") is None
    assert display_for_application("M-0001_A-008A-28-7B00") is None


def test_button_text_fields_follow_the_button_function() -> None:
    rows = [
        ("P-1", "Beschreibung der Objekte", True),
        ("P-2", "Einzel-Tastenfunktion", False),
        ("P-3", "Funktionsname", False),
        ("P-4", "    Text", True),
        ("P-5", "Beschreibung der Objekte", True),
        ("P-6", "Zwei-Tastenfunktion", False),
        ("P-7", "Funktionsname", False),
        ("P-8", "Text", True),
        # A text before any button function says nothing about its field.
        ("P-9", "Zusatztext", True),
    ]
    assert button_text_fields(rows) == {"P-4": "half", "P-8": "full"}
    assert button_text_fields([("P-1", "Text", True)]) == {}
    assert button_text_fields(
        [("P-1", "Single button function", False), ("P-2", "Text", True)]
    ) == {"P-2": "half"}
