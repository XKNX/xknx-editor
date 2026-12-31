from dataclasses import dataclass
from typing import ClassVar, Self

import pytest

from xknxeditor.vendor.griesser.jax.firmware.bitstream import (
    BitReader,
    BitWriter,
    DecodeError,
    decode,
    decode_any,
    decode_choice,
    encode,
    isolated_size,
)


def written(*values: tuple[int, int, bool], flush: bool = True) -> bytes:
    w = BitWriter()
    for value, bits, pack in values:
        w.write(value, bits, pack)
    if flush:
        w.flush()
    return w.getvalue()


def test_values_are_written_most_significant_bit_first():
    assert written((0x1234, 16, False)) == b"\x12\x34"
    assert written((0b101, 3, True), (0b11111, 5, True)) == bytes([0b10111111])


def test_an_unpacked_value_pads_its_last_byte():
    assert written((1, 1, False), (1, 1, False)) == b"\x40\x40"


def test_padding_shifts_by_seven_minus_the_bits_in_the_byte():
    # 101 in 3 bits ends up as 0101 0000, not 1010 0000.
    assert written((0b101, 3, True)) == b"\x50"
    assert written((1, 7, True)) == b"\x01"


def test_an_unpacked_value_continues_the_packed_bits_before_it():
    # 1 + 1010 1011: the first byte is full, the last bit is padded on its own.
    assert written((1, 1, True), (0xAB, 8, False)) == b"\xd5\x40"


def test_negative_values_are_twos_complement():
    assert written((-1, 8, False)) == b"\xff"
    assert written((-2, 16, False)) == b"\xff\xfe"


@pytest.mark.parametrize(("value", "bits"), [(16, 4), (-17, 4), (256, 8)])
def test_values_out_of_range_are_refused(value: int, bits: int):
    with pytest.raises(ValueError, match="exceeds the range"):
        BitWriter().write(value, bits)


def test_the_writer_counts_only_complete_bytes():
    w = BitWriter()
    w.write(0xFFF, 12, pack=True)
    assert w.size == 1
    w.flush()
    assert w.size == 2


@dataclass(kw_only=True)
class _Bits:
    """Three packed bits."""

    ID: ClassVar[int] = 1
    bits: list[int]

    def encode(self, w: BitWriter) -> None:
        for bit in self.bits:
            w.write(bit, 1, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        return cls(bits=[r.read(1, pack=True) for _ in range(3)])


@dataclass(kw_only=True)
class _BitsAndByte:
    """Three packed bits, then an unpacked byte."""

    bits: list[int]
    tail: int

    def encode(self, w: BitWriter) -> None:
        _Bits(bits=self.bits).encode(w)
        w.write(self.tail, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        bits = _Bits.decode(r).bits
        return cls(bits=bits, tail=r.read(8))


@dataclass(kw_only=True)
class _Byte:
    ID: ClassVar[int] = 2
    value: int

    def encode(self, w: BitWriter) -> None:
        w.write(self.value, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        return cls(value=r.read(8))


def test_isolated_size_leaves_out_an_open_byte():
    assert isolated_size(_Bits(bits=[1, 0, 1])) == 0
    assert encode(_Bits(bits=[1, 0, 1])) == b"\x50"


def test_a_padded_byte_reads_back():
    assert decode(_Bits, b"\x50") == _Bits(bits=[1, 0, 1])


def test_packed_bits_before_an_unpacked_value_read_back():
    item = _BitsAndByte(bits=[1, 1, 0], tail=0xAB)
    data = encode(item)
    assert data == bytes([0b11010101, 0b00110000])
    assert decode(_BitsAndByte, data) == item


def test_bytes_left_over_are_an_error():
    with pytest.raises(DecodeError, match="left over"):
        decode(_Byte, b"\x01\x02")


def test_a_value_may_not_reach_into_padding():
    r = BitReader(b"\x50", {0: 3})
    r.read(3, pack=True)
    with pytest.raises(DecodeError, match="padding"):
        r.read(1, pack=True)


def test_the_data_may_not_end_inside_a_value():
    with pytest.raises(DecodeError, match="ends inside"):
        BitReader(b"\x01").read(16)


def test_a_window_limits_what_remains():
    r = BitReader(b"\x01\x02\x03")
    with r.window(2):
        assert r.until_end(lambda: r.read(8)) == [1, 2]
    assert r.remaining() == 8
    assert r.read(8) == 3


def test_expect_checks_a_constant():
    BitReader(b"\x07").expect(7, 8)
    with pytest.raises(DecodeError, match="Expected 7"):
        BitReader(b"\x08").expect(7, 8)


def test_a_choice_is_made_by_id():
    candidates = (_Bits, _Byte)
    assert decode_choice(BitReader(b"\x05"), 2, candidates) == _Byte(value=5)
    with pytest.raises(DecodeError, match="None of"):
        decode_choice(BitReader(b"\x05"), 3, candidates)


def test_decode_any_takes_the_first_candidate_that_reads():
    r = BitReader(b"\x05")
    assert decode_any(r, (_Byte,)) == _Byte(value=5)
    r = BitReader(b"")
    with pytest.raises(DecodeError):
        decode_any(r, (_Byte,))
