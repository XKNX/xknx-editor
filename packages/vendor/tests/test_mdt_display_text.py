"""Text widths on MDT push button displays, from the widths measured on the devices."""

import pytest

from xknxeditor.vendor.mdt.display_text import (
    GLASS_PUSH_BUTTON_II_SMART,
    PUSH_BUTTON_SMART_55,
    display_for_application,
    display_text_fits,
    fit,
    function_name_fields,
    text_width,
)

_GLASS = "M-0083_A-008A-28-7B00"
_SMART_55 = "M-0083_A-0098-11-29A3"
_GLASS_ORDER = "BE-GT2TW.01"
_SMART_55_ORDER = "BE-TAS55T4.01"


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
    # Both were measured at the edge of the field, so neither is reported as fitting.
    assert fit("1234567", PUSH_BUTTON_SMART_55, "half").status == "tight"
    assert fit("WWWWW", PUSH_BUTTON_SMART_55, "half").status == "tight"
    assert fit("123456", PUSH_BUTTON_SMART_55, "half").fits
    assert fit("WWWW", PUSH_BUTTON_SMART_55, "half").fits
    assert fit("123456789012", PUSH_BUTTON_SMART_55, "line").fits
    assert fit("WWWWWWWWWWW", PUSH_BUTTON_SMART_55, "line").status == "too_wide"


def test_smart_55_shows_at_most_7_and_13_characters() -> None:
    # "Standard" is narrow enough for a half tile, but the device showed "Standar".
    standard = fit("Standard", PUSH_BUTTON_SMART_55, "half")
    assert standard.width < standard.field
    assert (standard.chars, standard.max_chars) == (8, 7)
    assert standard.too_many_chars
    assert standard.status == "too_wide"
    assert standard.over == 0
    assert fit("Std.", PUSH_BUTTON_SMART_55, "half").fits
    # Of 14 digits on the wide line the 14th was cut off.
    assert fit("12345678901234", PUSH_BUTTON_SMART_55, "line").status == "too_wide"
    # No character limit is known for the Glass Push Button II Smart.
    long = fit("iiiiiiiiiiiiiiiiiiii", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert long.max_chars is None
    assert not long.too_many_chars
    assert long.width == 100
    assert long.fits


def test_fit_reports_width_field_and_unknown_characters() -> None:
    result = fit("Beschattung Bereich", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert result.width == 157
    assert result.field == 140
    assert result.status == "too_wide"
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


def test_a_text_near_the_edge_is_tight_not_fitting() -> None:
    # The widths are measured, so within the margin a text may or may not be cut off.
    margin = GLASS_PUSH_BUTTON_II_SMART.margin
    assert margin > 0
    digits = fit("12345678901234", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert digits.width == digits.field == 140
    assert digits.status == "tight"
    assert not digits.fits
    assert digits.over == 0
    # The margin is 5 px: 135 px still fits, 136 px to 145 px are tight, 150 px too wide.
    assert fit("1234567890123i", GLASS_PUSH_BUTTON_II_SMART, "half").fits
    assert fit("1234567890123(", GLASS_PUSH_BUTTON_II_SMART, "half").status == "tight"
    assert fit("12345678901234i", GLASS_PUSH_BUTTON_II_SMART, "half").status == "tight"
    wide = fit("12345678901234ii", GLASS_PUSH_BUTTON_II_SMART, "half")
    assert (wide.width, wide.status, wide.over) == (150, "too_wide", 10)


def test_function_name_parameters_only_of_known_application_versions() -> None:
    glass = function_name_fields(_GLASS, _GLASS_ORDER)
    assert glass is not None
    font, fields = glass
    assert font is GLASS_PUSH_BUTTON_II_SMART
    # Button 1 alone, and buttons 1/2 as a two-button function.
    assert fields["UP-368_R-1201"] == "half"
    assert fields["UP-368_R-239"] == "full"
    assert set(fields.values()) == {"half", "full"}
    smart = function_name_fields(_SMART_55, _SMART_55_ORDER)
    assert smart is not None
    assert smart[1]["MD-2_UP-110_R-442"] == "half"
    assert smart[1]["MD-1_UP-144_R-498"] == "line"
    # Another version may number its parameters differently: nothing is guessed.
    assert function_name_fields("M-0083_A-008A-27-1234", _GLASS_ORDER) is None
    assert function_name_fields("M-0083_A-0054-14-0D63", _GLASS_ORDER) is None


def test_display_text_fits_finds_the_texts_by_reference() -> None:
    parameters = [
        # An object description is no function name, whatever its label.
        (f"{_GLASS}_P-12_R-34", "Beschattung Bereich"),
        (f"{_GLASS}_UP-368_R-1201", "#Info#"),
        (f"{_GLASS}_UP-818_R-4315", "Beschattung Bereich"),
        (f"{_GLASS}_UP-88_R-225", "Beschattung Bereich"),
    ]
    fits = display_text_fits(_GLASS, _GLASS_ORDER, parameters)
    assert set(fits) == {
        f"{_GLASS}_UP-368_R-1201",
        f"{_GLASS}_UP-818_R-4315",
        f"{_GLASS}_UP-88_R-225",
    }
    info = fits[f"{_GLASS}_UP-368_R-1201"]
    assert (info.field, info.fit.width, info.fit.status) == ("half", 52, "fits")
    assert fits[f"{_GLASS}_UP-818_R-4315"].field == "full"
    assert fits[f"{_GLASS}_UP-818_R-4315"].fit.fits
    assert fits[f"{_GLASS}_UP-88_R-225"].fit.status == "too_wide"
    assert display_text_fits(None, _GLASS_ORDER, parameters) == {}
    assert display_text_fits("M-0083_A-0054-14-0D63", _GLASS_ORDER, parameters) == {}


def test_display_text_fits_in_module_instances() -> None:
    # The Smart 55 keeps its buttons in modules: the instance is part of the reference.
    single = f"{_SMART_55}_MD-2_M-3_MI-1_UP-110_R-442"
    pair = f"{_SMART_55}_MD-1_M-2_MI-1_UP-144_R-506"
    fits = display_text_fits(
        _SMART_55,
        _SMART_55_ORDER,
        [
            (single, "Standard"),
            (pair, "Licht"),
            (f"{_SMART_55}_MD-2_M-3_MI-1_P-1_R-1", "x"),
        ],
    )
    assert set(fits) == {single, pair}
    assert fits[single].font is PUSH_BUTTON_SMART_55
    assert (fits[single].field, fits[single].fit.max_chars) == ("half", 7)
    assert fits[single].fit.status == "too_wide"
    assert (fits[pair].field, fits[pair].fit.max_chars) == ("line", 13)
    assert fits[pair].fit.fits


def test_only_devices_whose_display_was_measured() -> None:
    # The Glass Push Button's application also serves the Push Button Smart 86, the Smart 55's
    # the Push Button Smart 60/63: their displays were not measured.
    assert function_name_fields(_GLASS, "BE-GT2TS.01") is not None
    assert function_name_fields(_GLASS, " be-gt2tw.01 ") is not None
    assert function_name_fields(_GLASS, "BE-TAS86T.01") is None
    assert function_name_fields(_SMART_55, "BE-TAS63T4.01") is None
    assert function_name_fields(_SMART_55, "BE-TAS60T4.01") is None
    # Without an order number nothing tells which device it is.
    assert function_name_fields(_GLASS, "") is None
    assert function_name_fields(_GLASS, None) is None
    parameters = [(f"{_GLASS}_UP-368_R-1201", "#Info#")]
    assert display_text_fits(_GLASS, "BE-TAS86T.01", parameters) == {}
