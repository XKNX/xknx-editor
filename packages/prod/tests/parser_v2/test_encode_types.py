"""Unit tests for the per-type value encoders (_encode_value).

Values are checked against the KNX Datapoint Type byte encodings; the integer the
encoder returns is packed big-endian (MSB first) by _write_bits.
"""

from __future__ import annotations

import base64
import math
import struct

import pytest

from xknxeditor.namespaces.intermediate.parameter_type_t_type_color import (
    ParameterTypeTypeColor,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_color_space import (
    ParameterTypeTypeColorSpace,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date import (
    ParameterTypeTypeDate,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date_encoding import (
    ParameterTypeTypeDateEncoding,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float import (
    ParameterTypeTypeFloat,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float_encoding import (
    ParameterTypeTypeFloatEncoding,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress import (
    ParameterTypeTypeIpaddress,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_address_type import (
    ParameterTypeTypeIpaddressAddressType,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_version import (
    ParameterTypeTypeIpaddressVersion,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number_type import (
    ParameterTypeTypeNumberType,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_raw_data import (
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
    ParameterTypeTypeRestriction,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction_enumeration import (
    ParameterTypeTypeRestrictionEnumeration,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_time import (
    ParameterTypeTypeTime,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_time_unit import (
    ParameterTypeTypeTimeUnit,
)
from xknxeditor.prod.parser_v2.encode import _encode_value


def _number(bits: int = 8, *, signed: bool = False) -> ParameterTypeTypeNumber:
    return ParameterTypeTypeNumber(
        size_in_bit=bits,
        type_value=ParameterTypeTypeNumberType.SIGNED_INT
        if signed
        else ParameterTypeTypeNumberType.UNSIGNED_INT,
        min_inclusive=-(1 << (bits - 1)) if signed else 0,
        max_inclusive=(1 << (bits - int(signed))) - 1,
    )


def _float(encoding: ParameterTypeTypeFloatEncoding) -> ParameterTypeTypeFloat:
    return ParameterTypeTypeFloat(encoding=encoding, min_inclusive=0, max_inclusive=0)


def _text() -> ParameterTypeTypeText:
    return ParameterTypeTypeText(size_in_bit=0)


def _date(display_the_year: bool = True) -> ParameterTypeTypeDate:
    return ParameterTypeTypeDate(
        encoding=ParameterTypeTypeDateEncoding.DPT_11,
        display_the_year=display_the_year,
    )


def _ipaddress(
    version: ParameterTypeTypeIpaddressVersion = ParameterTypeTypeIpaddressVersion.IPV4,
) -> ParameterTypeTypeIpaddress:
    return ParameterTypeTypeIpaddress(
        address_type=ParameterTypeTypeIpaddressAddressType.HOST_ADDRESS,
        version=version,
    )


def _color(space: ParameterTypeTypeColorSpace) -> ParameterTypeTypeColor:
    return ParameterTypeTypeColor(space=space)


def _raw_data() -> ParameterTypeTypeRawData:
    return ParameterTypeTypeRawData(max_size=16)


def test_number_unsigned() -> None:
    assert _encode_value("15", 8, _number()) == 0x0F


def test_number_negative_twos_complement() -> None:
    assert _encode_value("-1", 8, _number(signed=True)) == 0xFF
    assert _encode_value("-2", 16, _number(16, signed=True)) == 0xFFFE


def test_number_invalid_returns_none() -> None:
    assert _encode_value("abc", 8, _number()) is None


def test_number_outside_its_range_is_written_as_its_bits() -> None:
    # A product's own value may lie outside the type's range (a hidden parameter's default of 1
    # for a 129..129 type): written as given, cut to the size when it does not fit.
    only_129 = ParameterTypeTypeNumber(
        size_in_bit=8,
        type_value=ParameterTypeTypeNumberType.UNSIGNED_INT,
        min_inclusive=129,
        max_inclusive=129,
    )
    assert _encode_value("1", 8, only_129) == 0x01
    assert _encode_value("-127", 8, only_129) == 0x81
    assert _encode_value("257", 8, only_129) == 0x01
    assert _encode_value("one", 8, only_129) is None


def test_float_dpt9() -> None:
    # 21.0 -> 0.01 * 1050 * 2^1; encoded 0x0C1A
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("21.0", 16, tc) == 0x0C1A
    assert _encode_value("0", 16, tc) == 0x0000


def test_float_dpt9_negative() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    # -1.0 -> m = -100, exp 0, sign bit set, 11-bit two's complement of -100
    assert _encode_value("-1.0", 16, tc) == (0x8000 | (-100 & 0x7FF))


def test_float_ieee_single() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
    assert _encode_value("1.0", 32, tc) == 0x3F800000


def test_float_dpt9_rounds_scaled_mantissa() -> None:
    # The KNX standard selects the exponent on the real scaled magnitude then rounds
    # once. 21.03 -> scaled 2103 -> /2 = 1051.5 at exp 1 -> round to 1052 (0x0C1C), i.e.
    # 21.04. Truncating (the old >>) would give 1051 (0x0C1B) / 21.02, which diverges.
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("21.03", 16, tc) == 0x0C1C


def test_float_dpt9_zero_mantissa_has_no_sign_bit() -> None:
    # A tiny negative value whose scaled mantissa rounds to 0 must encode as 0x0000, not
    # 0x8000. The KNX standard special-cases a zero mantissa to the no-sign pack:
    # -20.48 (= 0.01 * -2048 * 2^0) is the smallest representable value, so -0.001 -> 0.
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("-0.001", 16, tc) == 0x0000


def test_float_dpt9_negative_reaches_minus_2048() -> None:
    # The mantissa bound is asymmetric per the KNX standard: a negative value may
    # reach magnitude 2048, a positive one only 2047. -20.48 stays at exp 0 (m = -2048),
    # while +20.48 must bump to exp 1 (m = 1024).
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("-20.48", 16, tc) == (0x8000 | (-2048 & 0x7FF))  # 0x8000
    assert _encode_value("20.48", 16, tc) == (1 << 11) | 1024  # 0x0C00


def test_float_dpt9_scales_in_single_precision() -> None:
    # The KNX standard scales in SINGLE precision (round to float32, then multiply by
    # 100 in float32) before widening to double for the exponent search and rounding.
    # 0.295 -> single(0.295) = 0.29499998... -> single(* 100) = 29.4999980...
    # -> round 29 (0x001D). Scaling in float64 gives exactly 29.5 -> banker's round to
    # 30 (0x001E), which diverges.
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("0.295", 16, tc) == 0x001D


def test_float_dpt9_overflow_saturates() -> None:
    # A finite value too large for DPT 9 saturates per the KNX standard: exponent clamped
    # to 15, magnitude to its limit -> 0x7FFF positive, 0xF800 negative.
    # (nan/inf still return None via the finite guard - see test_float_nan_and_inf.)
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    assert _encode_value("670761", 16, tc) == 0x7FFF
    assert _encode_value("-671089", 16, tc) == 0xF800
    # A finite value so large its scaled form overflows binary32 (the float32 scale
    # -> +/-inf) must still saturate, not fall out as unencodable: 1e37 is finite.
    assert _encode_value("1e37", 16, tc) == 0x7FFF
    assert _encode_value("-1e37", 16, tc) == 0xF800


def test_float_nan_and_inf_return_none() -> None:
    # nan/inf survive float() but blow up round() (DPT 9) or are silently accepted by
    # struct.pack (IEEE); they must not leak - the writer relies on None to raise
    # EncodingError instead of programming a bogus image.
    for encoding in (
        ParameterTypeTypeFloatEncoding.DPT_9,
        ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE,
        ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE,
    ):
        tc = _float(encoding)
        assert _encode_value("nan", 32, tc) is None
        assert _encode_value("inf", 32, tc) is None
        assert _encode_value("-inf", 32, tc) is None


def test_text_latin1_padded() -> None:
    assert _encode_value("AB", 24, _text()) == 0x414200


def test_text_truncated() -> None:
    assert _encode_value("ABCD", 16, _text()) == 0x4142


def test_date_dpt11() -> None:
    # 2024-03-15 -> day 15, month 3, year%100 = 24
    assert _encode_value("2024-03-15", 24, _date()) == 0x0F0318


def test_ipaddress_v4() -> None:
    assert _encode_value("192.168.1.1", 32, _ipaddress()) == 0xC0A80101


@pytest.mark.parametrize(
    ("text", "value"),
    [
        # A product default of a single number: the whole address.
        ("0", 0),
        ("3232235777", 0xC0A80101),
        # The last part fills the octets the others leave.
        ("192.168.1", 0xC0A80001),
        ("10.1", 0x0A000001),
        # Octal and hexadecimal parts.
        ("0300.0250.01.01", 0xC0A80101),
        ("0xc0.0xA8.1.1", 0xC0A80101),
    ],
)
def test_ipaddress_v4_short_forms(text: str, value: int) -> None:
    assert _encode_value(text, 32, _ipaddress()) == value


@pytest.mark.parametrize(
    "text",
    [
        "1.2.3.999",
        "1.2.3.4.5",
        "1..2",
        "1.2.",
        "",
        "08.1.1.1",
        "0x.1.1.1",
        "256.1",
        "1.16777216",
        "4294967296",
        "1.2.3.4/24",
    ],
)
def test_ipaddress_invalid(text: str) -> None:
    assert _encode_value(text, 32, _ipaddress()) is None


def test_ipaddress_v6_takes_no_v4_address() -> None:
    assert (
        _encode_value("0", 128, _ipaddress(ParameterTypeTypeIpaddressVersion.IPV6))
        is None
    )
    assert (
        _encode_value("::1", 128, _ipaddress(ParameterTypeTypeIpaddressVersion.IPV6))
        == 1
    )


def test_color_rgb() -> None:
    assert _encode_value("#FF8000", 24, _color(ParameterTypeTypeColorSpace.RGB)) == (
        0xFF8000
    )


def test_color_hsv() -> None:
    # #FF8000 (255,128,0) -> H=30.12deg -> 21, S=255, V=255
    assert _encode_value("#FF8000", 24, _color(ParameterTypeTypeColorSpace.HSV)) == (
        0x15FFFF
    )


def test_color_rgbw() -> None:
    # RGBW encodes to three octets like RGB per the KNX standard; the white channel is
    # not carried in this field, so a trailing #..WW octet is ignored, not written.
    assert (
        _encode_value("#FF800040", 24, _color(ParameterTypeTypeColorSpace.RGBW))
        == 0xFF8000
    )


# RawData value is base64-encoded in the XML; the memory layout is a four octet length
# prefix (the payload byte count) followed by the payload, zero-padded to fill the field.
# Per the KNX standard SizeInBits = 8 * MaxSize and RawData reserves +4 octets, so MaxSize
# bounds the *payload* and the whole field is MaxSize + 4 octets. With MaxSize 16 the field
# is 20 octets (160 bit), the payload capacity is 16, and the length prefix follows the
# program byte order (payload never reversed).
_RAW_DATA_BITS = (16 + 4) * 8


def test_raw_data_base64_big_endian_length_prefix() -> None:
    # "Cgs=" decodes to b"\x0a\x0b" (2 octets) -> big-endian length prefix 0x00000002
    encoded = _encode_value("Cgs=", _RAW_DATA_BITS, _raw_data())
    assert encoded is not None
    assert encoded.to_bytes(20, "big") == b"\x00\x00\x00\x02\x0a\x0b" + b"\x00" * 14


def test_raw_data_base64_little_endian_length_prefix() -> None:
    # only the length prefix follows the program byte order; the payload is never reversed
    encoded = _encode_value("Cgs=", _RAW_DATA_BITS, _raw_data(), little_endian=True)
    assert encoded is not None
    assert encoded.to_bytes(20, "big") == b"\x02\x00\x00\x00\x0a\x0b" + b"\x00" * 14


def test_raw_data_payload_over_max_size_returns_none() -> None:
    # payload capacity is MaxSize = 16; 17 octets no longer fit
    too_long = base64.b64encode(b"\x00" * 17).decode("ascii")
    assert _encode_value(too_long, _RAW_DATA_BITS, _raw_data()) is None


def test_raw_data_invalid_base64_returns_none() -> None:
    assert _encode_value("not valid base64 @@@", _RAW_DATA_BITS, _raw_data()) is None


def test_raw_data_base64_whitespace_is_ignored() -> None:
    # Standard base64 decoding ignores only ASCII space/tab/CR/LF; a line-wrapped value
    # must encode identically to its compact form, but other Unicode whitespace (e.g.
    # NBSP) is rejected.
    compact = _encode_value("Cgs=", _RAW_DATA_BITS, _raw_data())
    wrapped = _encode_value("Cg\n s=\t", _RAW_DATA_BITS, _raw_data())
    assert wrapped is not None
    assert wrapped == compact
    assert _encode_value("Cg\u00a0s=", _RAW_DATA_BITS, _raw_data()) is None


def test_raw_data_property_has_no_length_prefix() -> None:
    # A property value carries no length prefix (the +4 framing is memory-only per the
    # KNX standard). The field is MaxSize octets: the payload zero-padded, no prefix.
    encoded = _encode_value("Cgs=", 16 * 8, _raw_data(), for_property=True)
    assert encoded is not None
    assert encoded.to_bytes(16, "big") == b"\x0a\x0b" + b"\x00" * 14


def test_decode_raw_data_property_round_trip() -> None:
    # Without a prefix the decoder strips the trailing zero padding and re-encodes the rest.
    tc = _raw_data()
    raw = _encode_value("Cgs=", 16 * 8, tc, for_property=True)
    assert raw is not None
    assert (
        _decode_value(raw, 16 * 8, tc, little_endian=False, for_property=True) == "Cgs="
    )


def test_number_little_endian_byte_swap() -> None:
    # 500 = 0x01F4 big-endian; little-endian reverses the two octets
    assert _encode_value("500", 16, _number(16)) == 0x01F4
    assert _encode_value("500", 16, _number(16), little_endian=True) == 0xF401


def test_date_without_year_zeroes_year_octet() -> None:
    assert _encode_value("2024-03-17", 24, _date(display_the_year=False)) == (
        (17 << 16) | (3 << 8)
    )


def test_time_encodes_as_integer() -> None:
    tc = ParameterTypeTypeTime(
        size_in_bit=16,
        unit=ParameterTypeTypeTimeUnit.SECONDS,
        min_inclusive=0,
        max_inclusive=65535,
    )
    assert _encode_value("1000", 16, tc) == 1000
    assert _encode_value("1000", 16, tc, little_endian=True) == 0xE803


def test_restriction_uses_enumeration_binary_value() -> None:
    # An enumeration with an explicit binary value writes those octets verbatim.
    tc = ParameterTypeTypeRestriction(
        base="BinaryValue",
        size_in_bit=24,
        enumeration=[
            ParameterTypeTypeRestrictionEnumeration(
                id="EN-0", value=0, binary_value=b"\x01\x00\x02"
            )
        ],
    )
    assert _encode_value("0", 24, tc) == 0x010002
    # even for a little-endian program the binary value is written as-is
    assert _encode_value("0", 24, tc, little_endian=True) == 0x010002


def test_restriction_without_binary_value_is_numeric() -> None:
    tc = ParameterTypeTypeRestriction(
        base="Value",
        size_in_bit=8,
        enumeration=[ParameterTypeTypeRestrictionEnumeration(id="EN-5", value=5)],
    )
    assert _encode_value("5", 8, tc) == 5


# --- decode round-trips (recover): _decode_value must invert _encode_value -----

from xknxeditor.prod.parser_v2.encode import _decode_value  # noqa: E402


def _signed_number() -> ParameterTypeTypeNumber:
    return ParameterTypeTypeNumber(
        size_in_bit=16,
        type_value=ParameterTypeTypeNumberType.SIGNED_INT,
        min_inclusive=-100,
        max_inclusive=100,
    )


def test_decode_number_signed() -> None:
    tc = _signed_number()
    raw = _encode_value("-2", 16, tc)
    assert raw is not None
    assert _decode_value(raw, 16, tc, little_endian=False) == "-2"


def test_decode_number_outside_its_range_is_not_recovered() -> None:
    # 200 fits 16 bits but not -100..100: the bytes are not a value of this type.
    tc = _signed_number()
    assert _decode_value(200, 16, tc, little_endian=False) is None
    assert _decode_value(100, 16, tc, little_endian=False) == "100"


def test_decode_signed_number_whose_range_reaches_past_its_size() -> None:
    # -127..128 in 8 bits: 128 is written as 0x80, which is no -128 of this type.
    tc = ParameterTypeTypeNumber(
        size_in_bit=8,
        type_value=ParameterTypeTypeNumberType.SIGNED_INT,
        min_inclusive=-127,
        max_inclusive=128,
    )
    raw = _encode_value("128", 8, tc)
    assert raw == 0x80
    assert _decode_value(raw, 8, tc, little_endian=False) == "128"
    assert _decode_value(0x81, 8, tc, little_endian=False) == "-127"
    assert _decode_value(0x7F, 8, tc, little_endian=False) == "127"


def test_decode_signed_number_whose_range_holds_both_readings() -> None:
    # -128..255 in 8 bits: 0x80 is -128 or 128, both written alike; the signed one is read.
    tc = ParameterTypeTypeNumber(
        size_in_bit=8,
        type_value=ParameterTypeTypeNumberType.SIGNED_INT,
        min_inclusive=-128,
        max_inclusive=255,
    )
    assert _decode_value(0x80, 8, tc, little_endian=False) == "-128"
    assert _decode_value(0xFF, 8, tc, little_endian=False) == "-1"


def test_decode_float_dpt9() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    raw = _encode_value("21.0", 16, tc)
    assert raw is not None
    assert _decode_value(raw, 16, tc, little_endian=False) == "21.0"


def test_decode_float_ieee_single() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
    raw = _encode_value("1.5", 32, tc)
    assert raw is not None
    assert _decode_value(raw, 32, tc, little_endian=False) == "1.5"


def test_decode_float_dpt9_gives_the_number_that_was_set() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    not_held: list[str] = []
    for tenths in range(-200, 501):
        text = str(tenths / 10)
        raw = _encode_value(text, 16, tc)
        assert raw is not None
        # Above 40.94 the device holds multiples of 0.04 only.
        if tenths > 409 and tenths * 10 % 4:
            not_held.append(text)
            continue
        assert _decode_value(raw, 16, tc, little_endian=False) == text
    assert len(not_held) == 45


@pytest.mark.parametrize(
    ("value", "held"), [("41.1", "41.12"), ("41.5", "41.52"), ("500", "499.84")]
)
def test_decode_float_dpt9_gives_the_number_the_device_holds(
    value: str, held: str
) -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    raw = _encode_value(value, 16, tc)
    assert raw is not None
    assert _decode_value(raw, 16, tc, little_endian=False) == held


def test_decode_float_dpt9_encodes_as_the_calculated_number() -> None:
    # Some raw values are not the ones the encoder gives for their number (an exponent larger
    # than needed), so the reference is the plain calculation, not the raw value.
    tc = _float(ParameterTypeTypeFloatEncoding.DPT_9)
    for raw in range(0x10000):
        mantissa = (raw & 0x7FF) - (0x800 if raw & 0x8000 else 0)
        calculated = 0.01 * mantissa * (1 << ((raw >> 11) & 0xF))
        text = _decode_value(raw, 16, tc, little_endian=False)
        assert text is not None
        assert len(text.partition(".")[2]) <= 2, text
        assert math.isclose(float(text), calculated, rel_tol=1e-12), hex(raw)
        assert _encode_value(text, 16, tc) == _encode_value(str(calculated), 16, tc), (
            hex(raw)
        )


def _float_range(
    encoding: ParameterTypeTypeFloatEncoding, low: float, high: float
) -> ParameterTypeTypeFloat:
    return ParameterTypeTypeFloat(
        encoding=encoding, min_inclusive=low, max_inclusive=high
    )


_ANY = 1e39  # further than two octets and single precision reach


@pytest.mark.parametrize("little_endian", [False, True])
@pytest.mark.parametrize(
    ("low", "high", "limit", "held"),
    [
        (0, 1500, "1500.0", "1500.16"),
        (0, 100000, "100000.0", "100024.32"),
        (0, 199, "199.0", "199.04"),
        (-99, 99, "-99.0", "-99.04"),
    ],
)
def test_decode_float_dpt9_gives_the_limit_the_device_holds_outside_the_range(
    low: float, high: float, limit: str, held: str, little_endian: bool
) -> None:
    dpt9 = ParameterTypeTypeFloatEncoding.DPT_9
    tc = _float_range(dpt9, low, high)
    raw = _encode_value(limit, 16, tc, little_endian=little_endian)
    assert raw is not None
    everything = _float_range(dpt9, -_ANY, _ANY)
    assert _decode_value(raw, 16, everything, little_endian=little_endian) == held
    assert _decode_value(raw, 16, tc, little_endian=little_endian) == limit


@pytest.mark.parametrize(("low", "high"), [(0, 1500), (-99, 199), (0, 0)])
def test_decode_float_dpt9_changes_only_the_octets_of_a_limit(
    low: float, high: float
) -> None:
    dpt9 = ParameterTypeTypeFloatEncoding.DPT_9
    tc = _float_range(dpt9, low, high)
    everything = _float_range(dpt9, -_ANY, _ANY)
    limits = {_encode_value(str(limit), 16, tc) for limit in (low, high)}
    for raw in range(0x10000):
        text = _decode_value(raw, 16, tc, little_endian=False)
        if raw not in limits:
            # Also one step inside the range (1499.84), one outside (1500.32) and far outside.
            assert text == _decode_value(raw, 16, everything, little_endian=False)
        assert text is not None
        number = float(text)
        assert low <= number <= high or raw not in limits, hex(raw)


@pytest.mark.parametrize("little_endian", [False, True])
@pytest.mark.parametrize(
    ("low", "high", "set_value", "read"),
    [
        # Nine digits are enough for the octets, but lie above or below these limits.
        (0, 0.1234567891, "0.1234567891", "0.1234567891"),
        (-0.1234567891, 0, "-0.1234567891", "-0.1234567891"),
        # Held as 16777220.
        (0, 16777219, "16777219", "16777219.0"),
        # As before: a limit that is held as it is, one inside, one outside the range.
        (0, 1500, "1500", "1500.0"),
        (0, 1500, "1499.9", "1499.9"),
        (0, 1500, "1500.1", "1500.1"),
        (0, 1500, "-3000000", "-3000000.0"),
    ],
)
def test_decode_float_ieee_single_at_the_limits_of_its_range(
    low: float, high: float, set_value: str, read: str, little_endian: bool
) -> None:
    tc = _float_range(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE, low, high)
    raw = _encode_value(set_value, 32, tc, little_endian=little_endian)
    assert raw is not None
    assert _decode_value(raw, 32, tc, little_endian=little_endian) == read


@pytest.mark.parametrize("little_endian", [False, True])
@pytest.mark.parametrize(
    "text",
    ["0.22", "0.1", "21.5", "0.33", "-0.1", "21.0", "0.0", "1234.567", "16777215.0"],
)
def test_decode_float_ieee_single_gives_the_number_that_was_set(
    text: str, little_endian: bool
) -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
    raw = _encode_value(text, 32, tc, little_endian=little_endian)
    assert raw is not None
    assert _decode_value(raw, 32, tc, little_endian=little_endian) == text


def test_decode_float_ieee_single_encodes_to_the_same_bytes() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
    edges = [
        0x00000000,  # 0
        0x00000001,  # the smallest subnormal
        0x007FFFFF,  # the largest subnormal
        0x00800000,  # the smallest normal
        0x3F7FFFFF,  # just below 1
        0x3F800001,  # just above 1
        0x4B800001,  # above 2^24, where not every whole number exists
        0x7F7FFFFF,  # the largest
    ]
    # A step coprime to 2^31 spreads the sample over all exponents and mantissas.
    sample = edges + [i * 1000003 for i in range((1 << 31) // 1000003)]
    checked = 0
    for magnitude in sample:
        for raw in (magnitude, magnitude | 0x80000000):
            text = _decode_value(raw, 32, tc, little_endian=False)
            if not math.isfinite(struct.unpack(">f", raw.to_bytes(4, "big"))[0]):
                assert text is None
                continue
            assert text is not None
            assert _encode_value(text, 32, tc) == raw, hex(raw)
            checked += 1
    assert checked > 4000


@pytest.mark.parametrize("raw", [0x7F800000, 0xFF800000, 0x7FC00000, 0x7F800001])
def test_decode_float_ieee_single_nan_and_inf_give_no_value(raw: int) -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
    assert _decode_value(raw, 32, tc, little_endian=False) is None


def test_decode_float_ieee_double_keeps_every_digit() -> None:
    tc = _float(ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE)
    for text in ("5.6", "5.6000000000000005"):
        raw = _encode_value(text, 64, tc)
        assert raw is not None
        assert _decode_value(raw, 64, tc, little_endian=False) == text


def test_decode_text() -> None:
    tc = _text()
    raw = _encode_value("Aus", 24, tc)
    assert raw is not None
    assert _decode_value(raw, 24, tc, little_endian=False) == "Aus"


def test_decode_ipaddress() -> None:
    tc = _ipaddress()
    raw = _encode_value("192.168.1.5", 32, tc)
    assert raw is not None
    assert _decode_value(raw, 32, tc, little_endian=False) == "192.168.1.5"


def test_decode_date_with_year() -> None:
    tc = _date(display_the_year=True)
    raw = _encode_value("2024-03-07", 24, tc)
    assert raw is not None
    assert _decode_value(raw, 24, tc, little_endian=False) == "2024-03-07"


def test_decode_date_without_year_is_unknown() -> None:
    tc = _date(display_the_year=False)
    raw = _encode_value("2024-03-07", 24, tc)
    assert raw is not None
    assert _decode_value(raw, 24, tc, little_endian=False) is None


def test_decode_date_1990s_century() -> None:
    # KNX DPT 11.001: a stored two-digit year of 90..99 is the 1990s, not the 2090s.
    # The KNX standard reconstructs the same way (year >= 90 -> 1900 + year).
    tc = _date(display_the_year=True)
    raw = _encode_value("1995-06-20", 24, tc)
    assert raw is not None
    assert _decode_value(raw, 24, tc, little_endian=False) == "1995-06-20"


def test_decode_color_rgb() -> None:
    tc = _color(ParameterTypeTypeColorSpace.RGB)
    raw = _encode_value("#0A0B0C", 24, tc)
    assert raw is not None
    assert _decode_value(raw, 24, tc, little_endian=False) == "#0A0B0C"


@pytest.mark.parametrize(
    ("colour", "decoded"),
    [
        ("#808080", "#808080"),
        ("#000000", "#000000"),
        ("#0A0B0C", "#0A0B0C"),
        # Several colours convert to the same octets: one of them, which writes them again.
        ("#FF8000", "#FF7E00"),
        ("#0029C8", "#002AC8"),
        ("#02B87E", "#02B87A"),
    ],
)
def test_decode_color_hsv_gives_a_colour_with_the_same_octets(
    colour: str, decoded: str
) -> None:
    tc = _color(ParameterTypeTypeColorSpace.HSV)
    raw = _encode_value(colour, 24, tc)
    assert raw is not None
    value = _decode_value(raw, 24, tc, little_endian=False)
    assert value == decoded
    assert _encode_value(value, 24, tc) == raw


def test_decode_color_hsv_without_a_colour_of_its_octets_is_unknown() -> None:
    # Saturation 0 with a hue: no colour converts to it.
    tc = _color(ParameterTypeTypeColorSpace.HSV)
    assert _decode_value(0x400080, 24, tc, little_endian=False) is None


def test_decode_raw_data_round_trip_big_endian() -> None:
    tc = _raw_data()
    raw = _encode_value("Cgs=", _RAW_DATA_BITS, tc)
    assert raw is not None
    # decode recovers the base64 payload (using the length prefix, dropping the padding)
    assert _decode_value(raw, _RAW_DATA_BITS, tc, little_endian=False) == "Cgs="


def test_decode_raw_data_round_trip_little_endian() -> None:
    tc = _raw_data()
    raw = _encode_value("Cgs=", _RAW_DATA_BITS, tc, little_endian=True)
    assert raw is not None
    assert _decode_value(raw, _RAW_DATA_BITS, tc, little_endian=True) == "Cgs="


def test_decode_raw_data_length_over_capacity_returns_none() -> None:
    # A framed length that claims more octets than the field can hold is corrupt: the
    # decoder must reject it rather than return a truncated (plausible) base64 payload.
    tc = _raw_data()  # MaxSize 16 -> 20 octet field, payload capacity 16
    field = (100).to_bytes(4, "big") + b"\x0a\x0b" + b"\x00" * 14
    raw = int.from_bytes(field, "big")
    assert _decode_value(raw, _RAW_DATA_BITS, tc, little_endian=False) is None


def test_ipaddress_v6_round_trip() -> None:
    tc = _ipaddress(ParameterTypeTypeIpaddressVersion.IPV6)
    raw = _encode_value("2001:db8::1", 128, tc)
    assert raw is not None
    assert _decode_value(raw, 128, tc, little_endian=False) == "2001:db8::1"


def test_ipaddress_v6_literal_in_v4_field_returns_none() -> None:
    tc = _ipaddress(ParameterTypeTypeIpaddressVersion.IPV4)
    assert _encode_value("2001:db8::1", 32, tc) is None


def test_restriction_decodes_by_the_first_entry_of_a_value() -> None:
    # An entry repeating a value is encoded as the first entry of that value (its binary
    # value), as the encoder looks it up; one that is no valid value decodes nothing.
    tc = ParameterTypeTypeRestriction(
        base="BinaryValue",
        size_in_bit=16,
        enumeration=[
            ParameterTypeTypeRestrictionEnumeration(
                id="EN-1", value=1, binary_value=b"\x12\x34"
            ),
            ParameterTypeTypeRestrictionEnumeration(
                id="EN-1b", value=1, binary_value=b"\x00\x09"
            ),
            ParameterTypeTypeRestrictionEnumeration(id="EN-2", value=2),
        ],
    )
    for value in ("1", "2"):
        raw = _encode_value(value, 16, tc, little_endian=True)
        assert raw is not None
        assert _decode_value(raw, 16, tc, little_endian=True) == value
    assert _decode_value(0x0009, 16, tc, little_endian=True) is None
    assert _decode_value(0x0200, 16, tc, little_endian=True) == "2"
    assert _decode_value(0x0002, 16, tc, little_endian=True) is None


def test_restriction_decodes_alike_again_and_by_its_byte_order() -> None:
    # Two entries writing the same bytes: the first one is read, every time; the values of
    # each size and byte order are looked up apart.
    tc = ParameterTypeTypeRestriction(
        base="Value",
        size_in_bit=16,
        enumeration=[
            ParameterTypeTypeRestrictionEnumeration(id="EN-3", value=3),
            ParameterTypeTypeRestrictionEnumeration(
                id="EN-4", value=4, binary_value=b"\x00\x03"
            ),
            ParameterTypeTypeRestrictionEnumeration(id="EN-x", value="x"),
        ],
    )
    for _ in range(2):
        assert _decode_value(0x0003, 16, tc, little_endian=False) == "3"
        assert _decode_value(0x0300, 16, tc, little_endian=True) == "3"
        assert _decode_value(0x0003, 16, tc, little_endian=True) == "4"
        assert _decode_value(0x0004, 16, tc, little_endian=False) is None
        assert _decode_value(0x03, 8, tc, little_endian=False) == "3"


# --- bit fields ---------------------------------------------------------------

from xknxeditor.prod.parser_v2.encode import _read_bits, _write_bits  # noqa: E402


def test_read_bits_inverts_write_bits() -> None:
    # Sub-octet fields, fields across octets and whole octets, MSB first.
    for offset, bit_offset, size in [
        (0, 0, 1),
        (1, 3, 4),
        (0, 6, 5),
        (2, 0, 16),
        (1, 1, 30),
    ]:
        value = (0b1011 << max(0, size - 4)) % (1 << size) | 1
        buf = bytearray(b"\xa5" * 8)
        _write_bits(buf, offset, bit_offset, size, value)
        assert _read_bits(bytes(buf), offset, bit_offset, size) == value


def test_read_bits_past_the_end_reads_zero_bits() -> None:
    assert _read_bits(b"\xff", 0, 4, 8) == 0xF0
    assert _read_bits(b"\xff", 3, 0, 8) == 0
    assert _read_bits(b"", 0, 0, 0) == 0


def test_read_bits_of_a_large_field() -> None:
    # A field of a megabit (a picture of a touch panel) is read in one go.
    data = bytes(range(256)) * 512
    assert _read_bits(data, 0, 0, len(data) * 8) == int.from_bytes(data, "big")
    assert _read_bits(data, 1, 4, 12) == 0x102


def _write_bits_bit_by_bit(
    buf: bytearray, offset: int, bit_offset: int, size: int, value: int
) -> None:
    """How a field was written before it was written by the octet: bit by bit."""
    start = offset * 8 + bit_offset
    for i in range(size):
        pos = start + i
        bit_mask = 1 << (7 - pos % 8)
        if (value >> (size - 1 - i)) & 1:
            buf[pos // 8] |= bit_mask
        else:
            buf[pos // 8] &= ~bit_mask


def test_a_field_is_written_as_bit_by_bit() -> None:
    import random

    rng = random.Random(7)
    for _ in range(3000):
        offset, bit_offset = rng.randrange(4), rng.randrange(8)
        size = rng.choice([0, 1, 2, 3, 5, 7, 8, 9, 13, 16, 24, 31, 32, 40])
        value = rng.randrange(-(1 << 40), 1 << 41)
        seed = bytes(rng.randrange(256) for _ in range(12))
        written, expected = bytearray(seed), bytearray(seed)
        _write_bits(written, offset, bit_offset, size, value)
        _write_bits_bit_by_bit(expected, offset, bit_offset, size, value)
        assert written == expected, (offset, bit_offset, size, value)
