"""Numbers typed into the plug-in configurations, and how 32-bit floats are shown."""

import struct
from decimal import Decimal

import pytest

from xknxeditor.vendor.numbers import (
    float32,
    float32_text,
    parse_decimal,
    parse_integer,
)

NOT_NUMBERS = ["", " ", "abc", "1_0", "1.000,5", "1,000.5", "1,2,3", ",", "nan", "inf"]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("0,1", "0.1"),
        (" 21.5 ", "21.5"),
        ("-,5", "-0.5"),
        ("+3,", "3"),
        ("1,5e-3", "0.0015"),
    ],
)
def test_one_comma_or_point_is_the_decimal_separator(text, value):
    assert parse_decimal(text) == Decimal(value)


@pytest.mark.parametrize("text", [*NOT_NUMBERS, "٣", "1e9999999999999999999"])
def test_other_text_is_no_decimal_number(text):
    with pytest.raises(ValueError, match="is not a number"):
        parse_decimal(text)


@pytest.mark.parametrize("text", [*NOT_NUMBERS, "1,5", "1.5", "1e3", "٣", "9" * 5000])
def test_other_text_is_no_whole_number(text):
    with pytest.raises(ValueError, match="is not a whole number"):
        parse_integer(text)


def test_whole_numbers():
    assert [parse_integer(t) for t in (" 12 ", "-3", "+4", "007")] == [12, -3, 4, 7]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0.1, "0.1"),
        (float32(0.1), "0.1"),
        (21.0, "21"),
        (-12.8, "-12.8"),
        (4_000_000.0, "4000000"),
        (670760.938, "670760.94"),
        (1e-7, "0.0000001"),
    ],
)
def test_a_32_bit_float_is_shown_without_artifacts(value, text):
    assert float32_text(value) == text


def test_the_shown_text_is_the_same_32_bit_float():
    # Every exponent, with bits spread over the whole fraction.
    for bits in range(1, 0x7F800000, 0x000D_4C37):
        value = struct.unpack(">f", bits.to_bytes(4, "big"))[0]
        assert float32(float(float32_text(value))) == value
    assert (
        float32(float(float32_text(value := float32(3.4028234663852886e38)))) == value
    )
