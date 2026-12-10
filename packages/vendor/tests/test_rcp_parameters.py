"""Byte mappings, truncation and information loss during parameter recovery."""

import pytest

from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.parameters import (
    ParameterSpec,
    apply_parameter,
    recover_parameter,
)


def test_single_byte_masks_keep_adjacent_bits_and_initial_bits() -> None:
    segment = bytearray(b"\x80\0\0")
    apply_parameter(segment, ParameterSpec(0, 1, 8, mask=0x0F, initial=0x20), 5)
    apply_parameter(segment, ParameterSpec(0, 1, 8, mask=0x30, shift=4), 0x10)
    assert segment == b"\x95\0\0"
    recovered = recover_parameter(
        bytes(segment), ParameterSpec(0, 1, 8, mask=0x30, shift=4)
    )
    assert recovered.value == 0x10
    assert recovered.known_mask == 0x30
    assert recovered.losses


@pytest.mark.parametrize(
    "big_endian,expected", [(True, b"\x12\x34"), (False, b"\x34\x12")]
)
def test_multibyte_values_write_full_width(big_endian: bool, expected: bytes) -> None:
    spec = ParameterSpec(1, 2, 10, mask=1)
    segment = bytearray(b"abcd")
    apply_parameter(segment, spec, 0x1234, big_endian=big_endian)
    assert segment == b"a" + expected + b"d"
    assert (
        recover_parameter(bytes(segment), spec, big_endian=big_endian).value == 0x1234
    )


@pytest.mark.parametrize("size", [1, 2, 4, 8])
def test_signed_storage_and_loss_information(size: int) -> None:
    spec = ParameterSpec(0, size, 9)
    segment = bytearray(size)
    apply_parameter(segment, spec, -2)
    recovered = recover_parameter(bytes(segment), spec)
    assert recovered.value == -2
    assert bool(recovered.losses) == (size != 8)


def test_utf8_is_truncated_by_bytes_and_not_reconstructed_as_valid_text() -> None:
    spec = ParameterSpec(0, 3, 24)
    segment = bytearray(b"xxxxx")
    apply_parameter(segment, spec, "Aä")
    assert segment == b"A\xc3\0xx"
    recovered = recover_parameter(bytes(segment), spec)
    assert recovered.value is None
    assert any("encoding" in loss for loss in recovered.losses)


def test_text_zero_padding_and_explicit_non_unicode_encoding() -> None:
    spec = ParameterSpec(0, 5, 11)
    segment = bytearray(b"abcde")
    apply_parameter(segment, spec, "ä")
    assert segment == b"\xc3\xa4\0\0\0"
    assert recover_parameter(bytes(segment), spec).value == "ä"
    with pytest.raises(RcpError, match="explicit source encoding"):
        apply_parameter(segment, spec, "ä", utf8=False)
    apply_parameter(segment, spec, "ä", utf8=False, encoding="cp1252")
    assert segment == b"\xe4\0\0\0\0"
    recovered = recover_parameter(bytes(segment), spec, utf8=False, encoding="cp1252")
    assert recovered.value == "ä"


def test_pin_uses_low_utf16_bytes_and_reports_irrecoverable_high_bytes() -> None:
    spec = ParameterSpec(0, 4, 22)
    segment = bytearray(4)
    apply_parameter(segment, spec, "\u0131")
    assert segment == b"1\0\0\0"
    result = recover_parameter(bytes(segment), spec)
    assert result.value == "1"
    assert result.losses


def test_float32_remains_big_endian_with_little_endian_integer_mode() -> None:
    spec = ParameterSpec(0, 4, 18)
    segment = bytearray(4)
    apply_parameter(segment, spec, 1.25, big_endian=False)
    assert segment == b"\x3f\xa0\0\0"
    assert recover_parameter(bytes(segment), spec, big_endian=False).value == 1.25


@pytest.mark.parametrize(
    "spec,value",
    [
        (ParameterSpec(4, 2, 10), 2),
        (ParameterSpec(0, 3, 18), 1.0),
        (ParameterSpec(0, 0, 11), "x"),
        (ParameterSpec(0, 2, 10, shift=1), 1),
        (ParameterSpec(0, 1, 23), 1),
        (ParameterSpec(0, 4, 18), float("inf")),
    ],
)
def test_invalid_mapping_does_not_resize_or_change_segment(
    spec: ParameterSpec, value: int | float | str
) -> None:
    segment = bytearray(4)
    with pytest.raises(RcpError):
        apply_parameter(segment, spec, value)
    assert segment == bytes(4)


def test_structural_parameters_do_not_claim_reconstructed_values() -> None:
    spec = ParameterSpec(200, 0, 15)
    segment = bytearray(4)
    apply_parameter(segment, spec, None)
    result = recover_parameter(bytes(segment), spec)
    assert result.value is None
    assert result.losses
