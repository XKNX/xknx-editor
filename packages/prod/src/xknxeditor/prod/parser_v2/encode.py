from __future__ import annotations

import base64
import binascii
import ipaddress
import itertools
import logging
import math
import re
import struct
from bisect import bisect_left
from collections.abc import (
    Callable,
    Collection,
    Container,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from datetime import date
from functools import lru_cache
from itertools import accumulate
from typing import NamedTuple

from xknxeditor.namespaces.intermediate import (
    ApplicationProgram,
    Assign,
    Module,
    ModuleDef,
    Repeat,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_parameter import (
    ApplicationProgramStaticParametersParameter,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
    ApplicationProgramStaticParametersUnion,
)
from xknxeditor.namespaces.intermediate.download_behavior_t import DownloadBehavior
from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
from xknxeditor.namespaces.intermediate.memory_union_t import MemoryUnion
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_parameter import (
    ModuleDefStaticParametersParameter,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_parameter_memory import (
    ModuleDefStaticParametersParameterMemory,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_parameter_property import (
    ModuleDefStaticParametersParameterProperty,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_union import (
    ModuleDefStaticParametersUnion,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_union_memory import (
    ModuleDefStaticParametersUnionMemory,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_union_property import (
    ModuleDefStaticParametersUnionProperty,
)
from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg
from xknxeditor.namespaces.intermediate.parameter_ref_t import ParameterRef
from xknxeditor.namespaces.intermediate.parameter_type_t_type_color import (
    ParameterTypeTypeColor,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_color_space import (
    ParameterTypeTypeColorSpace,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date import (
    ParameterTypeTypeDate,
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
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_version import (
    ParameterTypeTypeIpaddressVersion,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_raw_data import (
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
    ParameterTypeTypeRestriction,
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
from xknxeditor.namespaces.intermediate.property_parameter_t import PropertyParameter
from xknxeditor.namespaces.intermediate.property_union_t import PropertyUnion
from xknxeditor.namespaces.intermediate.segment_base_t import SegmentBase
from xknxeditor.namespaces.intermediate.union_parameter_t import UnionParameter

from ..errors import EncodingError
from ..plugin_ids import is_byte_swapper
from ._name import apply_text_args
from .application_indexer import ApplicationIndexer
from .ip_text import parse_ip_address
from .state import GlobalState, ModuleState
from .text_encoding import text_parameter_encoding
from .ui import UiParameter, resolve_widget

log = logging.getLogger(__name__)
# Out-of-range values already reported, (value, id of its type), so a repeated encode stays quiet.
_out_of_range_logged: set[tuple[str, int]] = set()
# Parameters already reported as placed outside their segment.
_outside_segment_logged: set[str] = set()


class MemWrite(NamedTuple):
    seg_id: str
    offset: int
    bit_offset: int
    param_id: str
    parameter_type: str
    value: str
    # Marks the range as written while keeping its current bytes (an inactive parameter
    # under ``DownloadInvisibleParameters="Background"``).
    keep: bool = False


class PropWrite(NamedTuple):
    object_index: int | None
    property_id: int
    occurrence: int
    offset: int
    bit_offset: int
    param_id: str
    parameter_type: str
    value: str
    # The object type of an object addressed by type (``ObjectType``) instead of index.
    object_type: int | None = None
    keep: bool = False


class Writes:
    __slots__ = ("mem", "prop")

    def __init__(self) -> None:
        self.mem: list[MemWrite] = []
        self.prop: list[PropWrite] = []


PropertyKey = tuple[int | None, int, int]  # keys: object_index, property_id, occurrence
# keys: object_index, object_type, property_id, occurrence
TypedPropertyKey = tuple[int | None, int | None, int, int]


def _program_little_endian(app: ApplicationProgram) -> bool:
    """Whether the application program encodes parameter values little-endian.

    Read from the static options' ``ParameterByteOrder`` (default big-endian). A program that
    names ABB's byte swapper as its download plug-in is little-endian whatever its options say:
    the device holds its numbers that way.
    """
    extension = getattr(app.static, "extension", None)
    if is_byte_swapper(getattr(extension, "ets_download_plugin", None)):
        return True
    options = getattr(app.static, "options", None)
    order = getattr(options, "parameter_byte_order", None)
    return order is not None and order.value == "LittleEndian"


# Bit-widths of the value types that have no ``size_in_bit`` field of their own because
# their encoding fixes the width (see ``type_size_in_bit``).
_FLOAT_ENCODING_SIZE_IN_BIT = {
    ParameterTypeTypeFloatEncoding.DPT_9: 16,  # KNX DPT 9: 2 octets
    ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE: 32,
    ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE: 64,
}
_DATE_SIZE_IN_BIT = 24  # DPT 11: day/month/year octets (the only Date encoding)
_IPADDRESS_SIZE_IN_BIT = {
    ParameterTypeTypeIpaddressVersion.IPV4: 32,
    ParameterTypeTypeIpaddressVersion.IPV6: 128,
}
_COLOR_SIZE_IN_BIT = {
    ParameterTypeTypeColorSpace.RGB: 24,
    ParameterTypeTypeColorSpace.RGBW: 24,
    ParameterTypeTypeColorSpace.HSV: 24,
}
# The types that carry their size themselves (none of the others above).
_SIZED_TYPES: frozenset[type] = frozenset(
    {
        ParameterTypeTypeNumber,
        ParameterTypeTypeRestriction,
        ParameterTypeTypeText,
        ParameterTypeTypeTime,
    }
)


def type_size_in_bit(tc: object, *, for_property: bool = False) -> int | None:
    """Bit-width of a parameter type's encoded value, or ``None`` for an unknown type.

    Several types carry no ``size_in_bit`` attribute because their encoding fixes the
    width: Float (from its encoding), Date (DPT 11 is 3 octets), IP address (4 octets
    for IPv4, 16 for IPv6), Color (3 octets for every colour space) and RawData. RawData
    in a memory address space reserves 4 extra octets for a length prefix
    (``MaxSize + 4``); a property value has no prefix (``MaxSize``) - the framing is
    memory-only, so ``for_property`` selects between the two (see ``_encode_raw_data``).
    Every other type carries ``size_in_bit`` directly. Without this the memory/property
    writers gated on a plain ``getattr(tc, "size_in_bit", None)`` and silently skipped all
    five sizeless types, leaving their cells at the segment seed.
    """
    if type(tc) in _SIZED_TYPES:
        # Most of the types, asked for millions of times in a search.
        return tc.size_in_bit  # type: ignore[union-attr]
    if isinstance(tc, ParameterTypeTypeFloat):
        return _FLOAT_ENCODING_SIZE_IN_BIT.get(tc.encoding)
    if isinstance(tc, ParameterTypeTypeDate):
        return _DATE_SIZE_IN_BIT
    if isinstance(tc, ParameterTypeTypeIpaddress):
        return _IPADDRESS_SIZE_IN_BIT.get(tc.version)
    if isinstance(tc, ParameterTypeTypeColor):
        return _COLOR_SIZE_IN_BIT.get(tc.space)
    if isinstance(tc, ParameterTypeTypeRawData):
        # MaxSize bounds the payload; a memory image reserves 4 extra octets for the
        # length prefix, a property value carries none.
        return tc.max_size * 8 if for_property else (tc.max_size + 4) * 8
    return getattr(tc, "size_in_bit", None)


def segment_seed(seg: SegmentBase) -> bytearray:
    """A code segment's starting bytes: its ``Data``, zero-padded to its declared ``Size`` (``Data``
    may cover only the start of the segment)."""
    data = seg.data or b""
    out = bytearray(max(seg.size or 0, len(data)))
    out[: len(data)] = data
    return out


def _write_bits(
    buf: bytearray, offset: int, bit_offset: int, size_in_bit: int, value: int
) -> None:
    """Pack value big-endian into buf at offset+bit_offset (bit 0 = byte MSB): its lowest
    ``size_in_bit`` bits (of a negative value its two's complement)."""
    if size_in_bit <= 0:
        return
    start = offset * 8 + bit_offset
    first = start // 8
    last = (start + size_in_bit - 1) // 8
    # The bits after the value in its last byte.
    shift = (last + 1) * 8 - start - size_in_bit
    mask = ((1 << size_in_bit) - 1) << shift
    held = int.from_bytes(buf[first : last + 1], "big")
    held = (held & ~mask) | ((value << shift) & mask)
    buf[first : last + 1] = held.to_bytes(last - first + 1, "big")


def _write_param(buf: bytearray, w: MemWrite, size_in_bit: int, value: int) -> bool:
    """Write a parameter's bits. One a product places past its segment's end (e.g. the last
    channel of a module repeat) is left out, as the device holds only the segment's size."""
    end_bit = w.offset * 8 + w.bit_offset + size_in_bit
    if end_bit > len(buf) * 8:
        if w.param_id not in _outside_segment_logged:
            _outside_segment_logged.add(w.param_id)
            log.warning(
                "parameter %s at offset %d lies outside segment %s (%d bytes), not written",
                w.param_id,
                w.offset,
                w.seg_id,
                len(buf),
            )
        return False
    _write_bits(buf, w.offset, w.bit_offset, size_in_bit, value)
    return True


def _encode_value(
    str_value: str,
    size_in_bit: int,
    tc: object,
    *,
    little_endian: bool = False,
    for_property: bool = False,
    text_encoding: str = "latin-1",
) -> int | None:
    """Encode a parameter value string into the integer that ``_write_bits`` packs.

    Values are packed MSB-first. The default byte order is big-endian; when the
    application program selects little-endian (``ParameterByteOrder`` in its static
    options), the byte order of a multi-octet numeric value is reversed, as the
    KNX standard requires (the octets of integer and float values are reversed for
    a little-endian program). Implements the standard's per-type value encoders.

    ``for_property`` selects the RawData framing: a memory value carries a 4-octet
    length prefix, a property value carries none (see ``_encode_raw_data``).
    """
    try:
        str_value = validate_parameter_value(str_value, tc, as_bits=True)
    except ValueError:
        # Values set in the editor are checked before. A number outside the type's range here
        # (a product's own default or Assign, a value imported as it was stored) is written as
        # its two's complement bits, cut to the parameter's size.
        if not isinstance(tc, ParameterTypeTypeNumber):
            return None
        bits = _encode_number(str_value, size_in_bit)
        if bits is None:
            return None
        if (str_value, id(tc)) not in _out_of_range_logged:
            _out_of_range_logged.add((str_value, id(tc)))
            if _fits_in_bits(str_value, size_in_bit):
                log.warning(
                    "parameter value %r outside %s..%s, written as given",
                    str_value,
                    tc.min_inclusive,
                    tc.max_inclusive,
                )
            else:
                log.warning(
                    "parameter value %r does not fit %s bits, written as its lowest bits (%s)",
                    str_value,
                    size_in_bit,
                    bits,
                )
    if _is_packed_dhms(tc, size_in_bit):
        # A packed duration is not a plain integer (see _pack_dhms).
        return _pack_dhms(str_value)
    if _is_packed_sms(tc, size_in_bit):
        # A packed duration is not a plain integer (see _pack_sms).
        return _pack_sms(str_value)
    if isinstance(tc, (ParameterTypeTypeNumber, ParameterTypeTypeTime)):
        # A time value is stored as a plain integer in the type's unit.
        return _apply_byte_order(
            _encode_number(str_value, size_in_bit), size_in_bit, little_endian
        )

    if isinstance(tc, ParameterTypeTypeRestriction):
        return _encode_restriction(str_value, size_in_bit, tc, little_endian)

    if isinstance(tc, ParameterTypeTypeFloat):
        return _apply_byte_order(
            _encode_float(str_value, size_in_bit, tc), size_in_bit, little_endian
        )

    if isinstance(tc, ParameterTypeTypeText):
        return _encode_text(str_value, size_in_bit, text_encoding)

    if isinstance(tc, ParameterTypeTypeDate):
        return _encode_date(str_value, tc)

    if isinstance(tc, ParameterTypeTypeIpaddress):
        return _encode_ipaddress(str_value, tc)

    if isinstance(tc, ParameterTypeTypeColor):
        return _encode_color(str_value, size_in_bit, tc)

    if isinstance(tc, ParameterTypeTypeRawData):
        return _encode_raw_data(
            str_value, tc.max_size, little_endian, with_prefix=not for_property
        )

    return None


def _apply_byte_order(
    value: int | None, size_in_bit: int, little_endian: bool
) -> int | None:
    """Reverse the octet order of a byte-aligned multi-octet numeric ``value``.

    Only applies for a little-endian program and a whole-octet field (at least two
    octets); single-octet and sub-octet fields are unaffected.
    """
    if value is None or not little_endian or size_in_bit < 16 or size_in_bit % 8 != 0:
        return value
    n = size_in_bit // 8
    return int.from_bytes(value.to_bytes(n, "big")[::-1], "big")


def _encode_restriction(
    str_value: str,
    size_in_bit: int,
    tc: ParameterTypeTypeRestriction,
    little_endian: bool,
    *,
    binary: Mapping[str, bytes | None] | None = None,
) -> int | None:
    """Encode an enumeration value of a restricted parameter type.

    An enumeration entry may carry an explicit ``BinaryValue`` (the exact octets to
    store, e.g. a priority ordering); that is written verbatim, big-endian, and is
    not subject to the program byte order. Entries without a binary value fall back
    to encoding the enumeration value as an integer (honouring the byte order).
    ``binary`` is :func:`_first_binary_values` of ``tc``, when the caller has it already.
    """
    if binary is not None:
        binary_value = binary.get(str_value)
    else:
        binary_value = next(
            (
                enumeration.binary_value
                for enumeration in tc.enumeration
                if str(enumeration.value) == str_value
            ),
            None,
        )
    if binary_value:
        return int.from_bytes(binary_value, "big")
    return _apply_byte_order(
        _encode_number(str_value, size_in_bit), size_in_bit, little_endian
    )


def _first_binary_values(tc: ParameterTypeTypeRestriction) -> dict[str, bytes | None]:
    """The ``BinaryValue`` of the first enumeration entry of each value (``None`` or empty:
    the value is encoded as an integer)."""
    binary: dict[str, bytes | None] = {}
    for enumeration in tc.enumeration:
        binary.setdefault(str(enumeration.value), enumeration.binary_value)
    return binary


def _fits_in_bits(str_value: str, size_in_bit: int) -> bool:
    """Whether the integer ``str_value`` is representable in ``size_in_bit`` bits, signed or not."""
    try:
        v = int(str_value, 0) if str_value[:2].lower() == "0x" else int(str_value)
    except ValueError:
        return False
    return -(1 << (size_in_bit - 1)) <= v < (1 << size_in_bit)


def _encode_number(str_value: str, size_in_bit: int) -> int | None:
    """Signed/unsigned integer, masked to ``size_in_bit`` (two's complement)."""
    try:
        v = int(str_value, 0) if str_value[:2].lower() == "0x" else int(str_value)
    except (ValueError, TypeError):
        return None
    return v & ((1 << size_in_bit) - 1)


def _is_packed_dhms(tc: object, size_in_bit: int) -> bool:
    """Whether ``tc`` is a 24-bit ``TypeTime`` with ``Unit="PackedDaysHoursMinutesAndSeconds"``."""
    return (
        isinstance(tc, ParameterTypeTypeTime)
        and getattr(tc, "unit", None)
        == ParameterTypeTypeTimeUnit.PACKED_DAYS_HOURS_MINUTES_AND_SECONDS
        and size_in_bit == 24
    )


def _is_packed_sms(tc: object, size_in_bit: int) -> bool:
    """Whether ``tc`` is a 16-bit ``TypeTime`` with ``Unit="PackedSecondsAndMilliseconds"``."""
    return (
        isinstance(tc, ParameterTypeTypeTime)
        and getattr(tc, "unit", None)
        == ParameterTypeTypeTimeUnit.PACKED_SECONDS_AND_MILLISECONDS
        and size_in_bit == 16
    )


def _parse_int(str_value: str) -> int | None:
    try:
        return int(str_value, 0) if str_value[:2].lower() == "0x" else int(str_value)
    except (ValueError, TypeError):
        return None


def _pack_dhms(str_value: str) -> int | None:
    """Pack a duration in seconds into the three octets of ``PackedDaysHoursMinutesAndSeconds``.

    Octet 1 holds the seconds (0-59), octet 2 the minutes (0-59), octet 3 the days in its
    top three bits and the hours (0-23) in its low five bits:
    ``[s, m, ((days & 7) << 5) | (hours & 0x1F)]``. Values beyond that range are masked.
    Examples: 30 s -> ``1E 00 00``, 300 s -> ``00 05 00``, 3600 s -> ``00 00 01``,
    86400 s -> ``00 00 20``.
    """
    seconds = _parse_int(str_value)
    if seconds is None or seconds < 0:
        return None
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    third = ((days & 0x07) << 5) | (hours & 0x1F)
    return (secs << 16) | (minutes << 8) | third


def _unpack_dhms(raw: int) -> str | None:
    """Inverse of :func:`_pack_dhms`: the duration in seconds; ``None`` for octets whose
    seconds or minutes exceed 59 or whose hours exceed 23."""
    secs, minutes, third = (raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF
    days, hours = third >> 5, third & 0x1F
    if secs > 59 or minutes > 59 or hours > 23:
        return None
    return str(days * 86400 + hours * 3600 + minutes * 60 + secs)


def _pack_sms(str_value: str) -> int | None:
    """Pack a duration in milliseconds into the two octets of ``PackedSecondsAndMilliseconds``.

    With ``ms = value % 1000`` and ``s = value // 1000``: octet 1 holds the low eight bits
    of ``ms``, octet 2 the two high bits of ``ms`` in its top two bits and the seconds in
    its low six bits: ``[ms & 0xFF, ((ms & 0x300) >> 2) | (s & 0x3F)]``.
    Examples: 1500 ms -> ``F4 41``, 59999 ms -> ``E7 FB``.
    """
    value = _parse_int(str_value)
    if value is None or value < 0:
        return None
    secs, ms = divmod(value, 1000)
    first = ms & 0xFF
    second = ((ms & 0x300) >> 2) | (secs & 0x3F)
    return (first << 8) | second


def _unpack_sms(raw: int) -> str | None:
    """Inverse of :func:`_pack_sms`: the duration in milliseconds; ``None`` for octets whose
    milliseconds exceed 999."""
    first, second = (raw >> 8) & 0xFF, raw & 0xFF
    ms = first | ((second & 0xC0) << 2)
    if ms > 999:
        return None
    return str((second & 0x3F) * 1000 + ms)


def _number_bits_in_range(number: int, tc: ParameterTypeTypeNumber) -> bool:
    """Whether ``number``, written into the type's size as two's complement, gives the bits
    of a value in the type's range: -2147483648 in an unsigned 32-bit field is 0x80000000,
    2147483648."""
    size = tc.size_in_bit
    if size <= 0 or not -(1 << (size - 1)) <= number < (1 << size):
        return False
    bits = number & ((1 << size) - 1)
    if _is_signed_number(tc) and bits >= 1 << (size - 1):
        bits -= 1 << size
    return tc.min_inclusive <= bits <= tc.max_inclusive


def validate_parameter_value(
    value: str, tc: object, *, check_range: bool = True, as_bits: bool = False
) -> str:
    """Validate integer domains and resolve restriction labels to numeric values.

    ``check_range=False`` accepts a whole number outside its type's range (it still has to
    be a number). ``as_bits`` accepts a number outside the range whose bits in the type's
    size are a value in it (a signed 32-bit value of an unsigned 32-bit parameter, as a
    product's plug-in may store it), as a download writes it.
    """
    if isinstance(tc, ParameterTypeTypeNumber):
        number = int(value, 16) if value[:2].lower() == "0x" else int(value)
        if (
            check_range
            and not tc.min_inclusive <= number <= tc.max_inclusive
            and not (as_bits and _number_bits_in_range(number, tc))
        ):
            raise ValueError(
                f"value {value!r} outside {tc.min_inclusive}..{tc.max_inclusive}"
            )
    elif isinstance(tc, ParameterTypeTypeRestriction):
        try:
            numeric = int(value)
        except ValueError:
            numeric = -1
        if 0 <= numeric <= 0xFFFFFFFF:
            return value
        for entry in tc.enumeration:
            if entry.text == value:
                return str(entry.value)
        raise ValueError(f"invalid restriction value {value!r}")
    return value


def _to_single(x: float) -> float:
    """Round a double to IEEE-754 single precision (a 32-bit ``float``).

    A value beyond binary32's range yields signed infinity, not an error - the KNX
    standard scales in float32 and lets the DPT 9 exponent loop saturate the result, so
    returning infinity (rather than letting ``struct.pack`` raise) keeps a finite-but-huge
    input on the saturation path instead of failing to encode.
    """
    try:
        return struct.unpack("<f", struct.pack("<f", x))[0]
    except OverflowError:
        return math.inf if x > 0 else -math.inf


def _encode_float(
    str_value: str, size_in_bit: int, tc: ParameterTypeTypeFloat
) -> int | None:
    try:
        f = float(str_value)
    except (ValueError, TypeError):
        return None
    # nan/inf survive float() but blow up round() (DPT 9) or are silently accepted by
    # struct.pack (IEEE) - either way they are not encodable, so reject them up front and
    # let the write path raise EncodingError rather than programming a bogus image.
    if not math.isfinite(f):
        return None
    try:
        if tc.encoding == ParameterTypeTypeFloatEncoding.DPT_9:
            # KNX DPT 9 (2 octet float): value = 0.01 * m * 2^exp, m an 11 bit signed
            # two's complement (its sign is replicated into bit 15), exponent in bits 14..11.
            # The KNX standard picks the smallest exponent whose real scaled value fits
            # the mantissa range, then rounds once on that scaled value (banker's rounding).
            # The bound is asymmetric - a positive value may reach 2047, a negative one 2048 -
            # and a mantissa that rounds to zero carries no sign bit. Rounding the *signed*
            # value and deriving the sign from the result reproduces both: round(-0.1) == 0
            # -> no sign. The scaling is done in SINGLE precision (a float32 multiply by 100)
            # and only then widened to double for the exponent search and rounding. Scaling in
            # float64 instead diverges by an LSB or a whole exponent (0.295 -> 0x1D not 0x1E;
            # 20.4700001 -> 0x07FF not 0x0C00), so reproduce the single-precision scale before
            # widening. A finite input whose scaled value overflows binary32 becomes +/-inf
            # (see _to_single) and falls straight through the loop into the saturation branch.
            scaled = _to_single(_to_single(f) * 100.0)
            negative = scaled < 0.0
            threshold = 2048.0 if negative else 2047.0
            exp = 0
            while abs(scaled) / (1 << exp) > threshold:
                exp += 1
                if exp > 15:
                    # The KNX standard saturates rather than failing: the exponent clamps
                    # to 15 and the magnitude to its range limit, giving 0x7FFF for a positive
                    # overflow and 0xF800 for a negative one.
                    return (0x8000 | (15 << 11)) if negative else ((15 << 11) | 0x7FF)
            mantissa = round(scaled / (1 << exp))
            sign = 0x8000 if mantissa < 0 else 0
            return sign | (exp << 11) | (mantissa & 0x7FF)
        if tc.encoding == ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE:
            return struct.unpack(">I", struct.pack(">f", f))[0]
        if tc.encoding == ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE:
            return struct.unpack(">Q", struct.pack(">d", f))[0]
    except (ValueError, OverflowError):
        return None
    return None


def _encode_text(str_value: str, size_in_bit: int, encoding: str = "latin-1") -> int:
    """Text parameter payload, truncated and zero-padded to the field width.

    The ``encoding`` is the application's in its project (see
    :func:`~xknxeditor.prod.parser_v2.text_encoding.text_parameter_encoding`). A character the
    chosen codec cannot represent falls back to
    ``?`` so the write doesn't abort on a stray glyph. Zero padding also provides the null
    terminator implicitly (the KNX standard relies on the zero-initialised buffer for
    termination).
    """
    encoded = str_value.encode(encoding, errors="replace")
    n_bytes = size_in_bit // 8
    padded = encoded[:n_bytes].ljust(n_bytes, b"\x00")
    return int.from_bytes(padded, "big")


def _encode_date(str_value: str, tc: ParameterTypeTypeDate) -> int | None:
    """KNX date: 3 octets day, month, year mod 100 (value ``YYYY-MM-DD``).

    When the type does not display the year, the year octet stays zero (the
    KNX standard writes only day and month for that formatting).
    """
    parts = str_value.split("-")
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(p) for p in parts)
    except ValueError:
        return None
    year_octet = 0 if tc.display_the_year is False else year % 100
    return (day << 16) | (month << 8) | year_octet


def _encode_ipaddress(str_value: str, tc: ParameterTypeTypeIpaddress) -> int | None:
    """An IP address to its network-order octets: 4 for IPv4, 16 for IPv6.

    The address family must match the type's declared ``version`` (a v4 literal in a
    v6 field, or vice versa, does not encode). The text is read as
    :func:`~xknxeditor.prod.parser_v2.ip_text.parse_ip_address` reads it (``0`` is
    ``0.0.0.0``).
    """
    addr = parse_ip_address(str_value)
    if addr is None:
        return None
    want = 16 if tc.version == ParameterTypeTypeIpaddressVersion.IPV6 else 4
    packed = addr.packed
    if len(packed) != want:
        return None
    return int.from_bytes(packed, "big")


def _encode_color(
    str_value: str, size_in_bit: int, tc: ParameterTypeTypeColor
) -> int | None:
    """Colour from a ``#RRGGBB`` hex string, per the type's space.

    Every colour space encodes to three octets per the KNX standard:

    - RGB: ``[R, G, B]``.
    - RGBW: ``[R, G, B]`` (the white channel is carried out of band, not in this field).
    - HSV: ``[H, S, V]`` converted from the RGB value (H scaled to a single octet), as
      the KNX standard's RGB-to-HSV conversion defines.
    """
    try:
        raw = bytes.fromhex(str_value.lstrip("#"))
    except ValueError:
        return None
    if len(raw) < 3:
        return None
    r, g, b = raw[0], raw[1], raw[2]
    if tc.space == ParameterTypeTypeColorSpace.HSV:
        h, s, v = _rgb_to_hsv(r, g, b)
        return (h << 16) | (s << 8) | v
    return (r << 16) | (g << 8) | b


def _rgb_to_hsv(r: int, g: int, b: int) -> tuple[int, int, int]:
    """Convert an RGB triple to the KNX HSV octet triple (H scaled to 0..255)."""
    low = min(r, g, b)
    high = max(r, g, b)
    if low == high:
        hue = 0.0
    elif high == r:
        hue = 60.0 * (g - b) / (high - low)
    elif high == g:
        hue = 60.0 * (2.0 + (b - r) / (high - low))
    else:
        hue = 60.0 * (4.0 + (r - g) / (high - low))
    if hue < 0.0:
        hue += 360.0
    elif hue > 360.0:
        hue -= 360.0
    saturation = 0 if high == 0 else int(255.0 * (high - low) / high)
    return int(255.0 * hue / 360.0), saturation, high


@lru_cache(maxsize=4096)
def _hsv_to_rgb(h: int, s: int, v: int) -> tuple[int, int, int] | None:
    """An RGB triple :func:`_rgb_to_hsv` converts to the KNX HSV octets ``h``, ``s``, ``v``:
    the usual conversion back when it gives them again, else the first triple that does
    (several colours share the same octets); ``None`` when none does."""
    hue = h * 360.0 / 255.0
    chroma = v * s / 255.0
    second = chroma * (1.0 - abs((hue / 60.0) % 2.0 - 1.0))
    base = v - chroma
    sector = int(hue // 60.0) % 6
    parts = [
        (chroma, second, 0.0),
        (second, chroma, 0.0),
        (0.0, chroma, second),
        (0.0, second, chroma),
        (second, 0.0, chroma),
        (chroma, 0.0, second),
    ][sector]
    for rounding in (round, math.floor, math.ceil):
        r, g, b = (min(255, max(0, int(rounding(base + part)))) for part in parts)
        if _rgb_to_hsv(r, g, b) == (h, s, v):
            return r, g, b
    # The highest channel is the value, the lowest follows from the saturation: only the
    # middle one and which channel takes which are left to search.
    for low in range(v, -1, -1):
        if (0 if v == 0 else int(255.0 * (v - low) / v)) != s:
            continue
        for middle in range(low, v + 1):
            for r, g, b in itertools.permutations((v, middle, low)):
                if _rgb_to_hsv(r, g, b) == (h, s, v):
                    return r, g, b
    return None


# Whitespace characters a standard base64 decoder ignores (ASCII space/tab/CR/LF only).
_BASE64_IGNORED_WHITESPACE = {ord(c): None for c in " \t\r\n"}


def _encode_raw_data(
    str_value: str, max_size: int, little_endian: bool, *, with_prefix: bool
) -> int | None:
    """Variable-length data zero-padded to fill the field.

    ``MaxSize`` bounds the *payload* octets directly. A memory image reserves four extra
    octets for a length prefix (``with_prefix``), so the whole field is ``MaxSize + 4``
    octets; a property value has no prefix and the field is ``MaxSize`` octets (the ``+4``
    framing is applied only for memory address spaces, never for properties).

    The value is base64-encoded in the project XML. When present, the length prefix (the
    payload byte count) follows the program byte order - big-endian for a Motorola/BigEndian
    program, reversed for a LittleEndian one. The payload octets are opaque and never reversed.
    """
    # The value is base64-decoded ignoring only the ASCII whitespace characters
    # space/tab/CR/LF (not other Unicode whitespace), so strip exactly those - a
    # line-wrapped/pretty-printed value still encodes, an NBSP does not.
    try:
        data = base64.b64decode(
            str_value.translate(_BASE64_IGNORED_WHITESPACE), validate=True
        )
    except (binascii.Error, ValueError):
        return None
    if len(data) > max_size:  # the payload must fit MaxSize
        return None
    padded = data.ljust(max_size, b"\x00")
    if not with_prefix:
        return int.from_bytes(padded, "big")
    length_bytes = len(data).to_bytes(4, "little" if little_endian else "big")
    return int.from_bytes(length_bytes + padded, "big")


def _raw_data_written_octets(str_value: str, max_size: int) -> int | None:
    """Octets a RawData memory value actually writes: the 4-octet length prefix plus the
    real payload. The allocated tail (up to ``MaxSize``) is left untouched at the segment
    seed - the KNX standard writes only the prefix and the actual payload length, not the
    full reserved field. Returns ``None`` for an unencodable value (the caller raises)."""
    try:
        data = base64.b64decode(
            str_value.translate(_BASE64_IGNORED_WHITESPACE), validate=True
        )
    except (binascii.Error, ValueError):
        return None
    if len(data) > max_size:
        return None
    return 4 + len(data)


_REF_NUMBER = re.compile(r"_R-(\d+)$")


# Asked for every active ref of every module instance at each encoding and decoding.
@lru_cache(maxsize=1 << 17)
def parameter_ref_order(ref_id: str, tag: str | None) -> tuple[int, int]:
    """Where a ParameterRef comes when a download applies a parameter's refs one after the
    other (the last active one sets the value): the refs without a numeric ``Tag`` by their
    ref number first, then the others by their tag."""
    if tag is not None and tag.strip().isdigit() and int(tag) <= 0xFFFFFFFF:
        return 1, int(tag)
    number = _REF_NUMBER.search(ref_id)
    return 0, int(number.group(1)) if number else 0


def _ref_orders(idx: ApplicationIndexer) -> dict[str, tuple[str, tuple[int, int], int]]:
    """For each ParameterRef of the application of ``idx``: its parameter, where a download
    applies it (:func:`parameter_ref_order`) and its place among the refs (made once per
    indexer: every encoding asks for those of its active refs)."""
    refs = idx.parameter_refs
    found = getattr(idx, "ref_orders", None)
    if found is None or len(found) != len(refs):
        found = idx.ref_orders = {
            ref_id: (ref.ref_id, parameter_ref_order(ref_id, ref.tag), place)
            for place, (ref_id, ref) in enumerate(refs.items())
        }
    return found


def _active_ref_ranks(
    idx: ApplicationIndexer, active: Collection[str]
) -> dict[str, tuple[int, int]]:
    """:func:`last_active_ref_ranks` of the application's ParameterRefs, from the ``active``
    ones alone."""
    orders = _ref_orders(idx)
    ranks: dict[str, tuple[int, int]] = {}
    for ref_id in active:
        entry = orders.get(ref_id)
        if entry is None:
            continue
        parameter, rank, _place = entry
        if parameter not in ranks or rank > ranks[parameter]:
            ranks[parameter] = rank
    return ranks


class _RefLookups:
    """What each encoding and decoding asks of an application's ParameterRefs (``orders``,
    see _ref_orders) again and again, made from them once: their ids in order, and the
    place of each ref of a module definition among its refs (by its id; None for refs with
    an id twice). It holds no part of the application itself."""

    __slots__ = ("orders", "places", "sorted_ids")

    def __init__(self, orders: dict[str, tuple[str, tuple[int, int], int]]) -> None:
        self.orders = orders
        self.sorted_ids = sorted(orders)
        self.places: dict[str, dict[str, int] | None] = {}


# The lookups of the last few applications, by the identity of their orders.
_REF_LOOKUPS: dict[int, _RefLookups] = {}


def _ref_lookups(idx: ApplicationIndexer) -> _RefLookups:
    """The :class:`_RefLookups` of the application of ``idx``."""
    orders = _ref_orders(idx)
    kept = _REF_LOOKUPS.get(id(orders))
    if kept is None or kept.orders is not orders:
        if len(_REF_LOOKUPS) >= 4:
            _REF_LOOKUPS.clear()
        kept = _REF_LOOKUPS[id(orders)] = _RefLookups(orders)
    return kept


def _active_refs_in_order(
    idx: ApplicationIndexer,
    md_id: str,
    refs: Sequence[ParameterRef],
    active: Collection[str],
) -> Sequence[ParameterRef]:
    """The refs of ``refs`` (those of the module definition ``md_id`` of ``idx``'s
    application) whose id is in ``active``, in their order: found from the active ones where
    they are few (a module definition has hundreds of refs, each encoding and decoding asks
    for those of each of its instances)."""
    if 4 * len(active) > len(refs):
        return [ref for ref in refs if ref.id in active]
    lookups = _ref_lookups(idx)
    if md_id in lookups.places:
        places = lookups.places[md_id]
    else:
        places = {ref.id: place for place, ref in enumerate(refs)}
        if len(places) != len(refs):
            places = None
        lookups.places[md_id] = places
    if places is None:
        return [ref for ref in refs if ref.id in active]
    return [refs[place] for place in sorted(places[i] for i in active if i in places)]


def last_active_ref_ranks(
    refs: Iterable[ParameterRef], active: Container[str]
) -> dict[str, tuple[int, int]]:
    """``{parameter id: place of its last active ParameterRef}`` in :func:`parameter_ref_order`:
    where a download writes the parameter's value. Union members active together over the
    same bits are written in this order, so the last one holds the bits."""
    ranks: dict[str, tuple[int, int]] = {}
    for ref in refs:
        if ref.id in active:
            rank = parameter_ref_order(ref.id, ref.tag)
            if ref.ref_id not in ranks or rank >= ranks[ref.ref_id]:
                ranks[ref.ref_id] = rank
    return ranks


def _application_active_refs(idx: ApplicationIndexer, state: GlobalState) -> set[str]:
    """The active refs of ``state`` (see ParameterState.active_param_refs) that are
    ParameterRefs of ``idx``'s application: the application's own and, where one of them
    starts with its id, those of a module instance (each qualified with it, see
    ModuleState.qualify). A state of hundreds of module instances is asked for them at each
    encoding."""
    lookups = _ref_lookups(idx)
    refs = lookups.orders
    ordered = lookups.sorted_ids
    found = {ref for ref in state.local_active_param_refs() if ref in refs}
    scopes = list(state.module_children())
    while scopes:
        scope = scopes.pop()
        mid = scope.module_instance_id
        at = bisect_left(ordered, mid)
        if at < len(ordered) and ordered[at].startswith(mid):
            found.update(
                qualified
                for qualified in map(scope.qualify, scope.local_active_param_refs())
                if qualified in refs
            )
        scopes.extend(scope.module_children())
    return found


def resolve_param_values(idx: ApplicationIndexer, state: GlobalState) -> dict[str, str]:
    """Build {referenced_id: effective_value} for the ACTIVE ParameterRefs.

    The encoder writes each memory/property cell from the ParameterRef that is active in
    the resolved UI, taking its instance value, else its ref default, else the base
    Parameter default (``state.get`` resolves that whole chain). Parameters whose
    ref is not active are not encoded at all - their cells stay at the segment seed.

    Keys are the referenced ``Parameter``/``UnionParameter`` id (``pr.ref_id``),
    matching ``item.id`` in :func:`_collect_param` and ``up.id`` in a union pick.
    Module-qualified active refs are not in ``idx.parameter_refs``; the module
    collection path resolves those from its own instance state instead.
    """
    # When several active refs target the same parameter (one shown on a page, one in a
    # hidden block), the download writes each in turn: the last in parameter_ref_order sets
    # the value (definition order between equal tags).
    # Of the active refs with a value: per parameter the last in that order (the latest
    # place among equal ones), each parameter where its first such ref is.
    orders = _ref_orders(idx)
    chosen: dict[str, tuple[tuple[int, int], int, str]] = {}
    first: dict[str, int] = {}
    # Those of the application's ParameterRefs (the others have no entry).
    for ref_id in _application_active_refs(idx, state):
        entry = orders.get(ref_id)
        if entry is None:
            continue
        value = state.get(ref_id)
        if value is None:
            continue
        parameter, rank, place = entry
        known = chosen.get(parameter)
        if known is None:
            chosen[parameter] = (rank, place, value)
            first[parameter] = place
            continue
        if (rank, place) > known[:2]:
            chosen[parameter] = (rank, place, value)
        first[parameter] = min(first[parameter], place)
    overrides: dict[str, str] = {
        parameter: chosen[parameter][2]
        for parameter in sorted(chosen, key=first.__getitem__)
    }
    # Explicitly configured union alternatives drive the union selection even if
    # the evaluator did not mark their ref active; carry them too. One with an active ref
    # keeps the value of its last active ref: a value set on an earlier ref (shown) does not
    # replace that of a later one (a hidden ref with a fixed value).
    for ref_id, _ in state.relative_param_values():
        pr = idx.parameter_refs.get(ref_id)
        if (
            pr is None
            or pr.ref_id in chosen
            or not isinstance(idx.parameters.get(pr.ref_id), UnionParameter)
        ):
            continue
        value = state.get(ref_id)
        if value is not None:
            overrides[pr.ref_id] = value
    return overrides


def download_behavior(app: ApplicationProgram) -> DownloadBehavior:
    """How a download treats parameters without an active ParameterRef.

    ``DownloadInvisibleParameters`` applies from MinEtsVersion 5.0 with an Options element;
    older applications and applications without Options use ``Background``.
    """
    options = app.static.options
    # Parsed newer schemas keep the attribute as a plain string.
    version = str(getattr(app.min_ets_version, "value", app.min_ets_version) or "")
    match = re.match(r"(\d+)\.(\d+)", version)
    if options is None or match is None or (int(match[1]), int(match[2])) < (5, 0):
        return DownloadBehavior.BACKGROUND
    return options.download_invisible_parameters


def download_param_values(
    app: ApplicationProgram, idx: ApplicationIndexer, state: GlobalState
) -> dict[str, str]:
    """The parameter values a download writes.

    Those of the active ParameterRefs (:func:`resolve_param_values`), those of the parameters
    marked ``LegacyPatchAlways`` whether active or not (:func:`_add_patch_always`) and, with
    ``DownloadInvisibleParameters="DefaultValue"``, the product default of every referenced
    parameter that has no active ParameterRef, and of the default alternative of every union
    none of whose alternatives is active.
    """
    values = resolve_param_values(idx, state)
    _add_patch_always(app, idx, state, values)
    if (
        download_behavior(app) is not DownloadBehavior.DEFAULT_VALUE
        or app.static.parameters is None
    ):
        return values
    referenced = _referenced_parameters(idx)
    for item in app.static.parameters.choice:
        if isinstance(item, ApplicationProgramStaticParametersParameter):
            if item.id in referenced and item.id not in values:
                values[item.id] = item.value
            continue
        members = item.parameter
        if any(up.id in values for up in members) or not any(
            up.id in referenced for up in members
        ):
            continue
        default = next((up for up in members if up.default_union_parameter), None)
        if default is not None:
            values[default.id] = default.value
    return values


def _add_patch_always(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    state: GlobalState,
    values: dict[str, str],
) -> None:
    """Add to ``values`` every parameter marked ``LegacyPatchAlways`` that no active
    ParameterRef gives a value: a download writes it whether it is shown or not. Its value is
    that of its last ParameterRef in :func:`parameter_ref_order` (the project's, else the
    ref's or the parameter's default), the parameter's default when none refers to it."""
    if app.static.parameters is None:
        return
    patched = [
        item
        for item in app.static.parameters.choice
        if isinstance(item, ApplicationProgramStaticParametersParameter)
        and item.legacy_patch_always
        and item.id not in values
    ]
    if not patched:
        return
    wanted = {item.id for item in patched}
    chosen: dict[str, tuple[tuple[int, int], int, str]] = {}
    for ref_id, (parameter, rank, place) in _ref_orders(idx).items():
        if parameter not in wanted:
            continue
        known = chosen.get(parameter)
        if known is not None and (rank, place) <= known[:2]:
            continue
        value = state.get(ref_id)
        if value is not None:
            chosen[parameter] = (rank, place, value)
    for item in patched:
        found = chosen.get(item.id)
        values[item.id] = found[2] if found is not None else item.value


def _resolve_base(base_id: str | None, ms: ModuleState) -> int | None:
    if base_id is None:
        return 0
    arg = ms.arguments.get(base_id)
    if not isinstance(arg, ModuleNumericArg) or arg.value is None:
        return None
    return arg.value


def _build_instance_overrides(
    ms: ModuleState, idx: ApplicationIndexer
) -> dict[str, str]:
    overrides: dict[str, str] = {}
    order: dict[str, tuple[int, int]] = {}
    for pr_id, value in ms.param_ref_id_to_value.items():
        pr = idx.parameter_refs.get(pr_id)
        if pr is not None:
            param = idx.parameters.get(pr.ref_id)
            if param is not None:
                # As in resolve_param_values: the last ref in parameter_ref_order wins.
                rank = parameter_ref_order(pr_id, pr.tag)
                if param.id not in order or rank >= order[param.id]:
                    order[param.id] = rank
                    overrides[param.id] = value
    return overrides


def _union_params_to_write(
    parameters: list[UnionParameter],
    overrides: dict[str, str],
    gated: bool = False,
    ranks: Mapping[str, tuple[int, int]] | None = None,
) -> list[tuple[UnionParameter, str]]:
    """Return the union alternatives to write, each with its value, in the order they are
    written.

    Union alternatives can sit at different bit offsets within the shared cell, so
    more than one may be active at once; each active alternative is written (their
    bits accumulate), as the KNX standard requires. With ``ranks`` (see
    :func:`last_active_ref_ranks`) they are written in ParameterRef order, so where
    active alternatives share bits, the one with the last active ref holds them. When
    nothing is active: in a resolved UI (gated) the cell keeps its seed; a bare caller
    falls back to the union's default alternative so ``collect_writes`` still yields a
    value.
    """
    active = [up for up in parameters if up.id in overrides]
    if ranks is not None:
        active.sort(key=lambda up: ranks.get(up.id, (-1, -1)))
    if active:
        return [(up, overrides[up.id]) for up in active]
    if gated:
        return []
    default_up = next((up for up in parameters if up.default_union_parameter), None)
    return [(default_up, default_up.value)] if default_up is not None else []


def _collect_param(
    item: ApplicationProgramStaticParametersParameter
    | ModuleDefStaticParametersParameter,
    overrides: dict[str, str],
    ms: ModuleState | None,
    out: Writes,
    active_ids: set[str] | None = None,
) -> None:
    # When an active-ref set is given (resolved UI), encode only active parameters;
    # inactive cells are left at the segment seed, as the KNX standard does.
    if active_ids is not None and item.id not in active_ids:
        return
    choice = item.choice
    # An explicit override of "" (empty RawData/Text) is a real value, not "unset", so
    # membership decides the fallback - not truthiness, which would drop it to the default.
    value = overrides.get(item.id, item.value)
    # A module parameter with a BaseValue takes the value of that argument; its own value,
    # stored or default, does not count while the argument has one.
    if (
        isinstance(item, ModuleDefStaticParametersParameter)
        and item.base_value is not None
        and ms is not None
    ):
        bv = _resolve_base(item.base_value, ms)
        if bv is not None:
            value = str(bv)
    # Test subclasses first: module types derive from the top-level ones
    if isinstance(choice, ModuleDefStaticParametersParameterMemory):
        assert ms is not None
        base = _resolve_base(choice.base_offset, ms)
        if base is not None:
            out.mem.append(
                MemWrite(
                    choice.code_segment,
                    base + choice.offset,
                    choice.bit_offset,
                    item.id,
                    item.parameter_type,
                    value,
                )
            )
    elif isinstance(choice, MemoryParameter):
        out.mem.append(
            MemWrite(
                choice.code_segment,
                choice.offset,
                choice.bit_offset,
                item.id,
                item.parameter_type,
                value,
            )
        )
    elif isinstance(choice, ModuleDefStaticParametersParameterProperty):
        assert ms is not None
        bo = _resolve_base(choice.base_offset, ms)
        bi = _resolve_base(choice.base_index, ms)
        boc = _resolve_base(choice.base_occurrence, ms)
        if bo is not None and bi is not None and boc is not None:
            obj_idx = (choice.object_index or 0) + bi if bi else choice.object_index
            out.prop.append(
                PropWrite(
                    obj_idx,
                    choice.property_id,
                    choice.occurrence + boc,
                    bo + choice.offset,
                    choice.bit_offset,
                    item.id,
                    item.parameter_type,
                    value,
                    choice.object_type,
                )
            )
    elif isinstance(choice, PropertyParameter):
        out.prop.append(
            PropWrite(
                choice.object_index,
                choice.property_id,
                choice.occurrence,
                choice.offset,
                choice.bit_offset,
                item.id,
                item.parameter_type,
                value,
                choice.object_type,
            )
        )
    # skip IoPointParameter and None


def _collect_union(
    item: ApplicationProgramStaticParametersUnion | ModuleDefStaticParametersUnion,
    overrides: dict[str, str],
    ms: ModuleState | None,
    out: Writes,
    gated: bool = False,
    ranks: Mapping[str, tuple[int, int]] | None = None,
) -> None:
    choice = item.choice
    if choice is None:
        return
    selected = _union_params_to_write(item.parameter, overrides, gated, ranks)
    # Test subclasses first: module types derive from the top-level ones
    if isinstance(choice, ModuleDefStaticParametersUnionMemory):
        assert ms is not None
        base = _resolve_base(choice.base_offset, ms)
        if base is not None:
            for up, value in selected:
                out.mem.append(
                    MemWrite(
                        choice.code_segment,
                        base + choice.offset + up.offset,
                        choice.bit_offset + up.bit_offset,
                        up.id,
                        up.parameter_type,
                        value,
                    )
                )
    elif isinstance(choice, MemoryUnion):
        for up, value in selected:
            out.mem.append(
                MemWrite(
                    choice.code_segment,
                    choice.offset + up.offset,
                    choice.bit_offset + up.bit_offset,
                    up.id,
                    up.parameter_type,
                    value,
                )
            )
    elif isinstance(choice, ModuleDefStaticParametersUnionProperty):
        assert ms is not None
        bo = _resolve_base(choice.base_offset, ms)
        bi = _resolve_base(choice.base_index, ms)
        boc = _resolve_base(choice.base_occurrence, ms)
        if bo is not None and bi is not None and boc is not None:
            obj_idx = (choice.object_index or 0) + bi if bi else choice.object_index
            for up, value in selected:
                out.prop.append(
                    PropWrite(
                        obj_idx,
                        choice.property_id,
                        choice.occurrence + boc,
                        bo + choice.offset + up.offset,
                        choice.bit_offset + up.bit_offset,
                        up.id,
                        up.parameter_type,
                        value,
                        choice.object_type,
                    )
                )
    else:
        assert isinstance(choice, PropertyUnion)
        for up, value in selected:
            out.prop.append(
                PropWrite(
                    choice.object_index,
                    choice.property_id,
                    choice.occurrence,
                    choice.offset + up.offset,
                    choice.bit_offset + up.bit_offset,
                    up.id,
                    up.parameter_type,
                    value,
                    choice.object_type,
                )
            )


def _collect_scope_writes(
    ms: ModuleState,
    idx: ApplicationIndexer,
    out: Writes,
    behavior: DownloadBehavior | None = None,
    keep: bool = False,
    active_unions: bool = False,
) -> tuple[tuple[MemWrite, ...], tuple[PropWrite, ...]]:
    """Collect one module instance scope's writes (not its children), resolved to
    that instance's offsets; returns the writes added to ``out`` (the same tuples for a scope
    that writes alike, see below).

    Without ``behavior`` every parameter is collected with its instance value or default;
    with ``active_unions`` a union also takes the members whose ParameterRef is active,
    with their value (as :func:`resolve_param_values` does for the application's own).
    With ``behavior``, the instance's active ParameterRefs give the values, and inactive
    parameters are handled as the application's ``DownloadInvisibleParameters`` asks;
    ``keep`` adds the ranges of inactive parameters under ``Background``.

    The writes depend on the module definition, the values taken, the ranks of the active
    refs and the instance's numeric arguments alone: what a scope with the same ones wrote
    before is taken again (a recovery evaluates the instances again and again with the same
    values).
    """
    if ms.ref_id is None:
        return (), ()
    md = idx.module_defs.get(ms.ref_id)
    if md is None or md.static.parameters is None:
        return (), ()
    all_refs = (
        md.static.parameter_refs.parameter_ref if md.static.parameter_refs else []
    )
    active = ms.local_active_param_refs()
    # Of the module definition's refs those that are active, in their order: what each loop
    # over the refs below takes.
    refs = _active_refs_in_order(idx, ms.ref_id, all_refs, active)
    ranks = last_active_ref_ranks(refs, active)
    arguments = tuple(
        (name, arg.value if isinstance(arg, ModuleNumericArg) else None)
        for name, arg in ms.arguments.items()
    )
    if behavior is None:
        instance_overrides = _build_instance_overrides(ms, idx)
        if active_unions and md.static.parameter_refs is not None:
            for ref in refs:
                if (
                    ref.id in active
                    and ref.ref_id not in instance_overrides
                    and isinstance(idx.parameters.get(ref.ref_id), UnionParameter)
                ):
                    value = ms.get(ref.id)
                    if value is not None:
                        instance_overrides[ref.ref_id] = value
        key: tuple[object, ...] = (
            ms.ref_id,
            None,
            False,
            tuple(instance_overrides.items()),
            frozenset(ranks.items()),
            arguments,
        )
        cached = idx.scope_writes.get(key)
        if cached is not None:
            return _added(out, *cached)
        own = Writes()
        for item in md.static.parameters.choice:
            if isinstance(item, ModuleDefStaticParametersParameter):
                _collect_param(item, instance_overrides, ms, own)
            else:
                assert isinstance(item, ModuleDefStaticParametersUnion)
                _collect_union(item, instance_overrides, ms, own, ranks=ranks)
        return _added(out, *_keep_scope_writes(idx, key, own))
    referenced = _referenced_by(idx, ms.ref_id, md)
    # A parameter with several active refs: the download writes each in turn, the last in
    # parameter_ref_order sets the value (as for the application's own parameters).
    values: dict[str, str] = {}
    for ref in refs:
        if ref.id in active and parameter_ref_order(ref.id, ref.tag) == ranks.get(
            ref.ref_id
        ):
            value = ms.get(ref.id)
            if value is not None:
                values[ref.ref_id] = value
    key = (
        ms.ref_id,
        behavior,
        keep,
        tuple(values.items()),
        frozenset(ranks.items()),
        arguments,
    )
    cached = idx.scope_writes.get(key)
    if cached is not None:
        return _added(out, *cached)
    own = Writes()
    first, rest = _split_active(idx, md.static.parameters.choice, set(values))
    defaults = behavior is DownloadBehavior.DEFAULT_VALUE

    def collect(item: object, target: Writes) -> None:
        if isinstance(item, ModuleDefStaticParametersParameter):
            if item.id in values:
                _collect_param(item, values, ms, target)
            elif item.id in referenced and defaults:
                _collect_param(item, {}, ms, target)
            elif item.id in referenced and keep:
                _collect_kept(item, ms, target)
            return
        assert isinstance(item, ModuleDefStaticParametersUnion)
        members = [up for up in item.parameter if up.id in referenced]
        if any(up.id in values for up in item.parameter):
            _collect_union(item, values, ms, target, gated=True, ranks=ranks)
            hidden = [up for up in members if up.id not in values]
            if hidden and keep:
                _collect_kept(item, ms, target, hidden)
        elif members and defaults:
            _collect_union(item, {}, ms, target)
        elif members and keep:
            _collect_kept(item, ms, target, members)

    active = Writes()
    for item in first:
        collect(item, active)
    _extend_in_ref_order(own, active, ranks)
    for item in rest:
        collect(item, own)
    return _added(out, *_keep_scope_writes(idx, key, own))


def _added(
    out: Writes, mem: tuple[MemWrite, ...], prop: tuple[PropWrite, ...]
) -> tuple[tuple[MemWrite, ...], tuple[PropWrite, ...]]:
    """``mem`` and ``prop`` added to ``out``, and returned."""
    out.mem.extend(mem)
    out.prop.extend(prop)
    return mem, prop


def _keep_scope_writes(
    idx: ApplicationIndexer, key: tuple[object, ...], own: Writes
) -> tuple[tuple[MemWrite, ...], tuple[PropWrite, ...]]:
    """The writes ``own`` of a module scope, kept for scopes that write alike (``key``: the
    module definition and what the writes depend on)."""
    mem, prop = tuple(own.mem), tuple(own.prop)
    if len(idx.scope_writes) >= 1024:
        idx.scope_writes.clear()
    idx.scope_writes[key] = (mem, prop)
    return mem, prop


def _referenced_by(
    idx: ApplicationIndexer, md_id: str, md: ModuleDef
) -> frozenset[str]:
    """The parameters the ParameterRefs of the module definition ``md`` (``md_id``) refer
    to."""
    found = idx.module_referenced.get(md_id)
    if found is None:
        container = md.static.parameter_refs
        refs = container.parameter_ref if container is not None else []
        found = idx.module_referenced[md_id] = frozenset(ref.ref_id for ref in refs)
    return found


def _collect_kept(
    item: ApplicationProgramStaticParametersParameter
    | ModuleDefStaticParametersParameter
    | ApplicationProgramStaticParametersUnion
    | ModuleDefStaticParametersUnion,
    ms: ModuleState | None,
    out: Writes,
    members: list[UnionParameter] | None = None,
) -> None:
    """Collect the range of an inactive parameter (or of union ``members``), to be written
    with its current bytes."""
    kept = Writes()
    if isinstance(
        item,
        ApplicationProgramStaticParametersParameter
        | ModuleDefStaticParametersParameter,
    ):
        _collect_param(item, {}, ms, kept)
    else:
        _collect_union(item, {up.id: up.value for up in members or []}, ms, kept)
    out.mem.extend(w._replace(keep=True) for w in kept.mem)
    out.prop.extend(w._replace(keep=True) for w in kept.prop)


def _collect_module_writes(
    ms: ModuleState,
    idx: ApplicationIndexer,
    out: Writes,
    behavior: DownloadBehavior | None = None,
    keep: bool = False,
) -> None:
    _collect_scope_writes(ms, idx, out, behavior, keep)
    for child in ms.module_children():
        _collect_module_writes(child, idx, out, behavior, keep)


def collect_writes(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    *,
    inactive_ranges: bool = False,
    modules: bool = True,
) -> Writes:
    """Gather every parameter write into a Writes bundle, split into mem and prop.

    With ``inactive_ranges``, an application downloading invisible parameters as
    ``Background`` also yields the ranges of inactive parameters, marked ``keep``, those
    of union members hidden beside a shown one included.
    Without ``modules`` those of the module instances are left out.
    """
    out = Writes()
    s = app.static
    behavior = download_behavior(app)
    keep = inactive_ranges and behavior is DownloadBehavior.BACKGROUND
    referenced = _referenced_parameters(idx)
    # Of the active refs those of the application's ParameterRefs (all the ones below ask
    # for).
    active_refs = (
        _application_active_refs(idx, state) if state is not None else set[str]()
    )
    # Active union members over the same bits are written in ParameterRef order.
    ranks = _active_ref_ranks(idx, active_refs) if state is not None else None
    # With a resolved state, gate top-level parameters to the active set (regular
    # parameters present in overrides); inactive cells stay at the segment seed.
    # Without a state (direct callers), no gating: every static parameter encodes
    # as before. Unions keep their explicit-selection behaviour either way.
    active_ids = (
        {k for k in overrides if not isinstance(idx.parameters.get(k), UnionParameter)}
        if state is not None
        else None
    )
    if s.parameters is not None:

        def collect(item: object, target: Writes) -> None:
            if isinstance(item, ApplicationProgramStaticParametersParameter):
                if active_ids is not None and item.id not in active_ids:
                    if keep and item.id in referenced:
                        _collect_kept(item, None, target)
                    return
                _collect_param(item, overrides, None, target)
                return
            assert isinstance(item, ApplicationProgramStaticParametersUnion)
            members = (
                [up for up in item.parameter if up.id in referenced] if keep else []
            )
            if (
                keep
                and active_ids is not None
                and members
                and not any(up.id in overrides for up in item.parameter)
            ):
                _collect_kept(item, None, target, members)
                return
            _collect_union(
                item,
                overrides,
                None,
                target,
                gated=active_ids is not None,
                ranks=ranks,
            )
            hidden = [up for up in members if up.id not in overrides]
            if hidden and active_ids is not None:
                _collect_kept(item, None, target, hidden)

        if state is None or ranks is None:
            for item in s.parameters.choice:
                collect(item, out)
        else:
            # Values of active ParameterRefs come first and the defaults of inactive
            # parameters after them, so a default wins where the two share bits.
            active_params = {
                idx.parameter_refs[ref].ref_id
                for ref in active_refs
                if ref in idx.parameter_refs
            }
            first, rest = _split_active(idx, s.parameters.choice, active_params)
            active = Writes()
            for item in first:
                collect(item, active)
            _extend_in_ref_order(out, active, ranks)
            if keep or active_ids is None or not active_ids <= active_params:
                for item in rest:
                    collect(item, out)
            else:
                # A parameter of none of the active refs writes nothing then (most of a
                # large application's): only the unions are collected.
                for item in rest:
                    if not isinstance(
                        item, ApplicationProgramStaticParametersParameter
                    ):
                        collect(item, out)
    if state is not None and modules:
        for ms in state.module_children():
            _collect_module_writes(ms, idx, out, behavior, keep)
    return out


def _referenced_parameters(idx: ApplicationIndexer) -> frozenset[str]:
    """The parameters some ParameterRef of the application refers to (made once per indexer:
    every encoding and decoding asks)."""
    found = idx.referenced_parameters
    if found is None:
        found = idx.referenced_parameters = frozenset(
            ref.ref_id for ref in idx.parameter_refs.values()
        )
    return found


def _split_active[T](
    idx: ApplicationIndexer, items: list[T], active_params: set[str]
) -> tuple[list[T], list[T]]:
    """The parameters and unions ``items`` of a static section of the application of
    ``idx`` split in those with a parameter in ``active_params`` (a union with one of its
    members there) and the others, each part in its order, with the parameters of each item
    looked up once per indexer."""
    cached = idx.item_parameters.get(id(items))
    if cached is None or cached[0] is not items:
        cached = idx.item_parameters[id(items)] = (
            items,
            tuple(frozenset(_item_parameters(item)) for item in items),
        )
    first: list[T] = []
    rest: list[T] = []
    for item, own in zip(items, cached[1], strict=True):
        (rest if active_params.isdisjoint(own) else first).append(item)
    return first, rest


def _extend_in_ref_order(
    out: Writes, writes: Writes, ranks: Mapping[str, tuple[int, int]]
) -> None:
    """Add the writes of active parameters to ``out`` in the order a download applies the
    ParameterRefs: each at the place of its parameter's last active ref (see
    :func:`last_active_ref_ranks`), a write without one first, equal places in their order.
    Where parameters share bits, also members of different unions, the later one holds
    them."""

    def key(write: MemWrite | PropWrite) -> tuple[int, int]:
        return ranks.get(write.param_id, (-1, -1))

    out.mem.extend(sorted(writes.mem, key=key))
    out.prop.extend(sorted(writes.prop, key=key))


def _item_parameters(item: object) -> tuple[str, ...]:
    """The parameter ids of a static section's parameter or union (its members)."""
    if isinstance(
        item,
        ApplicationProgramStaticParametersParameter
        | ModuleDefStaticParametersParameter,
    ):
        return (item.id,)
    return tuple(up.id for up in getattr(item, "parameter", []))


def _written_width_in_bit(tc: object, value: str) -> int | None:
    """Bits a memory write actually drives, or ``None`` for an unknown type width.

    Equals the full type width, except RawData narrows to its 4-octet length prefix plus
    the real payload - the reserved tail up to ``MaxSize`` stays at the segment seed and is
    never written. Single source of truth shared by the packer and the bit-mask.
    """
    size_in_bit = type_size_in_bit(tc)
    if size_in_bit is None:
        return None
    if isinstance(tc, ParameterTypeTypeRawData):
        written = _raw_data_written_octets(value, tc.max_size)
        if written is not None and written * 8 < size_in_bit:
            return written * 8
    return size_in_bit


def _no_value(tc: object, value: str) -> bool:
    """Whether ``value`` is no value of the number type ``tc``: an empty one (hidden settings a
    manufacturer's plug-in fills in, declared without a value). Nothing is written for it; the
    memory keeps what the segment holds there."""
    return value == "" and isinstance(
        tc, (ParameterTypeTypeNumber, ParameterTypeTypeFloat)
    )


def _plan_memory_write(
    tc: object,
    value: str,
    param_id: str,
    parameter_type: str,
    *,
    little_endian: bool,
    text_encoding: str = "latin-1",
) -> tuple[int, int] | None:
    """Plan one memory cell write: return ``(value_to_pack, bits_to_write)`` or ``None``
    to skip the cell (unknown type width).

    Raises :class:`EncodingError` if the value cannot be encoded against its type. For
    RawData only the 4-octet length prefix plus the real payload is written; the reserved
    tail up to ``MaxSize`` stays at the segment seed, so the returned value is narrowed to
    those leading octets and ``bits_to_write`` shrinks to match.
    """
    size_in_bit = type_size_in_bit(tc)
    if size_in_bit is None or _no_value(tc, value):
        return None
    encoded = _encode_value(
        value,
        size_in_bit,
        tc,
        little_endian=little_endian,
        text_encoding=text_encoding,
    )
    if encoded is None:
        raise EncodingError(
            f"cannot encode parameter {param_id} value {value!r} as {parameter_type}"
        )
    write_bits = _written_width_in_bit(tc, value) or size_in_bit
    if write_bits < size_in_bit:
        # Keep the leading prefix+payload octets (the padded tail is the low bits).
        return encoded >> (size_in_bit - write_bits), write_bits
    return encoded, size_in_bit


def encode_to_memory(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
) -> dict[str, bytes]:
    """Pack parameter values into per-segment byte buffers.

    Yields {segment_id: bytes} for each segment, seeded by :func:`segment_seed`.
    Layout: bit_offset 0 is a byte's MSB; values are big-endian. ``text_encoding`` is the
    codec of ``Text`` parameters (default: :func:`text_parameter_encoding` without a project).
    """
    writes = collect_writes(app, idx, overrides, state)
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    bufs: dict[str, bytearray] = {
        seg_id: segment_seed(seg) for seg_id, seg in idx.code_segments.items()
    }
    # A type writes a value the same way each time (a search encodes thousands of states
    # that differ in a few values).
    plans = idx.memory_plans
    if len(plans) >= _MEMORY_PLANS:
        plans.clear()
    for w in writes.mem:
        buf = bufs.get(w.seg_id)
        if buf is None:
            continue
        key = (w.parameter_type, w.value, little_endian, text_encoding)
        if key in plans:
            plan = plans[key]
        else:
            pt = idx.parameter_types.get(w.parameter_type)
            if pt is None:
                continue
            # A value that cannot be encoded raises, with the parameter of the write, and is
            # not kept.
            plan = _plan_memory_write(
                pt.choice,
                w.value,
                w.param_id,
                w.parameter_type,
                little_endian=little_endian,
                text_encoding=text_encoding,
            )
            plans[key] = plan
        if plan is None:
            continue
        encoded, write_bits = plan
        _write_param(buf, w, write_bits, encoded)
    return {seg_id: bytes(buf) for seg_id, buf in bufs.items()}


# The plans of memory writes kept at most per application (see encode_to_memory).
_MEMORY_PLANS = 65536


def encode_to_memory_masked(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
) -> dict[str, tuple[bytes, bytes]]:
    """Like :func:`encode_to_memory` but also return a write mask per segment.

    Returns ``{segment_id: (data, mask)}`` where ``mask`` has one byte per data
    byte: ``0xFF`` for bytes an encoded parameter actually wrote, ``0x00`` for
    bytes left at the segment seed. A downloader writes only masked bytes, so it
    never overwrites regions this encoder does not produce (e.g. the com object
    table or RAM) - as the KNX standard does, loading only touched
    bytes on a partial download.
    """
    writes = collect_writes(app, idx, overrides, state, inactive_ranges=True)
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    bufs: dict[str, bytearray] = {
        seg_id: segment_seed(seg) for seg_id, seg in idx.code_segments.items()
    }
    masks: dict[str, bytearray] = {
        seg_id: bytearray(len(buf)) for seg_id, buf in bufs.items()
    }
    for w in writes.mem:
        buf = bufs.get(w.seg_id)
        if buf is None:
            continue
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        if w.keep:
            # Written with the bytes the segment already holds.
            size_in_bit = type_size_in_bit(pt.choice)
            if size_in_bit:
                start_bit = w.offset * 8 + w.bit_offset
                mask = masks[w.seg_id]
                for b in range(start_bit // 8, (start_bit + size_in_bit - 1) // 8 + 1):
                    if b < len(mask):
                        mask[b] = 0xFF
            continue
        plan = _plan_memory_write(
            pt.choice,
            w.value,
            w.param_id,
            w.parameter_type,
            little_endian=little_endian,
            text_encoding=text_encoding,
        )
        if plan is None:
            continue
        encoded, write_bits = plan
        if not _write_param(buf, w, write_bits, encoded):
            continue
        start_bit = w.offset * 8 + w.bit_offset
        end_bit = start_bit + write_bits - 1
        mask = masks[w.seg_id]
        for b in range(start_bit // 8, end_bit // 8 + 1):
            if b < len(mask):
                mask[b] = 0xFF
    return {seg_id: (bytes(buf), bytes(masks[seg_id])) for seg_id, buf in bufs.items()}


def build_memory_param_map(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
) -> dict[str, dict[int, tuple[str, str]]]:
    """Map {seg_id: {byte_offset: (param_id, value)}} for hex-viewer hovers."""
    writes = collect_writes(app, idx, overrides, state)
    maps: dict[str, dict[int, tuple[str, str]]] = {
        seg_id: {} for seg_id in idx.code_segments
    }
    for w in writes.mem:
        seg_map = maps.get(w.seg_id)
        if seg_map is None:
            continue
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        size = type_size_in_bit(pt.choice)
        if not size:
            continue
        start_bit = w.offset * 8 + w.bit_offset
        end_bit = start_bit + size - 1
        for b in range(start_bit // 8, end_bit // 8 + 1):
            seg_map[b] = (w.param_id, w.value)
    return maps


class WrittenField(NamedTuple):
    """The field a download writes a parameter's value to (see :class:`WrittenFields`)."""

    write: MemWrite | PropWrite
    # The param-refs of the parameter, those of a module instance qualified with it.
    ref_ids: tuple[str, ...]
    # What the placeholders in the parameter's texts stand for in its scope.
    arguments: Mapping[str, str]
    # The bits of the whole field, and the leading ones the value fills (fewer for RawData).
    size_in_bit: int
    written_bits: int

    @property
    def start_bit(self) -> int:
        """The field's first bit, counted from the start of its segment or property."""
        return self.write.offset * 8 + self.write.bit_offset

    @property
    def octets(self) -> range:
        """The octets of its segment or property the field has bits in."""
        return range(
            self.start_bit // 8, (self.start_bit + self.size_in_bit - 1) // 8 + 1
        )

    @property
    def property_key(self) -> TypedPropertyKey | None:
        """The property the field is in, keyed as by :func:`encode_to_typed_properties`;
        ``None`` for one in memory."""
        w = self.write
        if isinstance(w, MemWrite):
            return None
        return (w.object_index, w.object_type, w.property_id, w.occurrence)


def _placed_modules(dynamic: object) -> Iterator[tuple[Module, bool]]:
    """Every Module the tree ``dynamic`` can place, whatever is selected, and whether that
    depends on a parameter (a choose, or a Repeat with a parameter for its count)."""
    walking: list[tuple[object, bool]] = [(dynamic, False)]
    while walking:
        elem, selected = walking.pop()
        if isinstance(elem, Module):
            yield elem, selected
            continue
        for when in getattr(elem, "when", None) or ():
            walking.extend((child, True) for child in when.choice)
        selected = selected or (
            isinstance(elem, Repeat) and bool(elem.parameter_ref_id)
        )
        walking.extend(
            (child, selected) for child in getattr(elem, "choice", None) or ()
        )


class SharedPlaces:
    """Which places in memory and in properties an application can store several parameters at:
    the members of a union, and parameters or modules it uses instead of one another without a
    union. Worked out from every module the application can place, with the offsets its
    arguments give; the same parameter of two instances at one place counts as one.

    An address an Allocator gives depends on the modules placed before. Where different
    modules take theirs from one Allocator, not all of them always, every parameter placed by
    it counts as shared."""

    def __init__(self, app: ApplicationProgram, idx: ApplicationIndexer) -> None:
        self._idx = idx
        users: dict[str, set[str]] = {}
        selected: set[str] = set()
        trees = [app.dynamic, *(md.dynamic for md in idx.module_defs.values())]
        for tree in trees:
            for module, depends in _placed_modules(tree):
                for arg in module.choice:
                    if isinstance(arg, ModuleNumericArg) and arg.allocator_ref_id:
                        users.setdefault(arg.allocator_ref_id, set()).add(module.ref_id)
                        if depends:
                            selected.add(arg.allocator_ref_id)
        self._mixed = {a for a in selected if len(users[a]) > 1}
        # The parameters at an address of such an Allocator.
        self._allocated: set[str] = set()
        # By address space the first and the end bit of each parameter's fields, with its id.
        self._fields: dict[object, set[tuple[int, int, str]]] = {}
        referenced = _refs_of_parameters(idx)
        own = Writes()
        if app.static.parameters is not None:
            for item in app.static.parameters.choice:
                if isinstance(item, ApplicationProgramStaticParametersParameter):
                    _collect_param(item, {}, None, own)
                else:
                    _collect_union(
                        item, {up.id: up.value for up in item.parameter}, None, own
                    )
        self._add(own, referenced)
        placed: set[tuple[object, ...]] = set()
        # The trees with the numeric arguments of the module they are in: the value, None when
        # it is not known, and whether an Allocator in ``_mixed`` gives it.
        walking: list[tuple[object, dict[str, tuple[int | None, bool]]]] = [
            (app.dynamic, {})
        ]
        while walking:
            tree, outer = walking.pop()
            for module, _depends in _placed_modules(tree):
                arguments = {
                    arg.ref_id: self._argument(arg, outer)
                    for arg in module.choice
                    if isinstance(arg, ModuleNumericArg)
                }
                key = (module.ref_id, *sorted(arguments.items(), key=lambda a: a[0]))
                md = idx.module_defs.get(module.ref_id)
                if md is None or key in placed:
                    continue
                placed.add(key)
                self._place(md, arguments, referenced)
                walking.append((md.dynamic, arguments))
        self._sorted = {space: sorted(fields) for space, fields in self._fields.items()}
        self._reach = {
            space: list(accumulate((end for _, end, _ in fields), max))
            for space, fields in self._sorted.items()
        }

    def _argument(
        self, arg: ModuleNumericArg, outer: Mapping[str, tuple[int | None, bool]]
    ) -> tuple[int | None, bool]:
        base, mixed = (
            outer.get(arg.base_value, (0, False))
            if arg.base_value is not None
            else (0, False)
        )
        if arg.allocator_ref_id is not None:
            return None, mixed or arg.allocator_ref_id in self._mixed
        return (None if base is None else (arg.value or 0) + base), mixed

    def _place(
        self,
        md: ModuleDef,
        arguments: Mapping[str, tuple[int | None, bool]],
        referenced: Mapping[str, list[str]],
    ) -> None:
        if md.static.parameters is None:
            return
        scope = ModuleState(
            md.id,
            {
                ref_id: ModuleNumericArg(ref_id=ref_id, value=value)
                for ref_id, (value, _mixed) in arguments.items()
            },
            ref_id=md.id,
        )
        mixed = {ref_id for ref_id, (_value, by_mixed) in arguments.items() if by_mixed}
        writes = Writes()
        for item in md.static.parameters.choice:
            parameter = isinstance(item, ModuleDefStaticParametersParameter)
            if getattr(item.choice, "base_offset", None) in mixed:
                self._allocated.update(
                    [item.id] if parameter else (up.id for up in item.parameter)
                )
            elif parameter:
                _collect_param(item, {}, scope, writes)
            else:
                members = {up.id: up.value for up in item.parameter}
                _collect_union(item, members, scope, writes)
        self._add(writes, referenced)

    def _add(self, writes: Writes, referenced: Mapping[str, list[str]]) -> None:
        for w in (*writes.mem, *writes.prop):
            pt = self._idx.parameter_types.get(w.parameter_type)
            in_memory = isinstance(w, MemWrite)
            size = (
                type_size_in_bit(pt.choice, for_property=not in_memory)
                if pt is not None
                else None
            )
            if not size or w.param_id not in referenced:
                continue
            start = w.offset * 8 + w.bit_offset
            self._fields.setdefault(_space_of(w), set()).add(
                (start, start + size, w.param_id)
            )

    def shared(self, field: WrittenField) -> bool:
        """Whether another parameter can be stored over bits of ``field``."""
        return self._shared_between(
            field, field.start_bit, field.start_bit + field.size_in_bit
        )

    def shared_octets(self, field: WrittenField) -> Iterator[int]:
        """The octets of ``field``'s segment or property in which another parameter can be
        stored over bits of ``field``: a longer one may share only some of its octets."""
        if not self.shared(field):
            return
        start, end = field.start_bit, field.start_bit + field.size_in_bit
        for octet in field.octets:
            if self._shared_between(
                field, max(start, octet * 8), min(end, octet * 8 + 8)
            ):
                yield octet

    def _shared_between(self, field: WrittenField, start: int, end: int) -> bool:
        """Whether another parameter can be stored over the bits ``start`` to ``end`` (not
        included) of ``field``, counted from the start of its segment or property."""
        own = field.write.param_id
        if own in self._allocated:
            return True
        space = _space_of(field.write)
        fields, reach = self._sorted.get(space, []), self._reach.get(space, [])
        at = bisect_left(fields, (end,)) - 1
        while at >= 0 and reach[at] > start:
            _first, last, other = fields[at]
            if last > start and other != own:
                return True
            at -= 1
        return False


def _space_of(w: MemWrite | PropWrite) -> object:
    """The address space ``w`` writes to: its code segment, or its property."""
    if isinstance(w, MemWrite):
        return w.seg_id
    return (w.object_index, w.object_type, w.property_id, w.occurrence)


class WrittenFields:
    """Every field a download writes a parameter's value to, in the order it writes them (where
    fields share bits, the later one holds them), and what tells the value of bits read from
    one. It stays as the parameters were when it was made, whatever is edited later."""

    def __init__(
        self,
        app: ApplicationProgram,
        idx: ApplicationIndexer,
        overrides: dict[str, str],
        state: GlobalState,
        text_encoding: str | None = None,
    ) -> None:
        self._app = app
        self._idx = idx
        self._little_endian = _program_little_endian(app)
        self._text_encoding = text_encoding or text_parameter_encoding(app)
        refs_of = _refs_of_parameters(idx)
        ends = {sid: len(segment_seed(s)) * 8 for sid, s in idx.code_segments.items()}
        fields: list[WrittenField] = []

        def add(
            writes: Iterable[MemWrite | PropWrite],
            qualify: Callable[[str], str] | None,
            arguments: Mapping[str, str],
        ) -> None:
            for w in writes:
                pt = idx.parameter_types.get(w.parameter_type)
                if pt is None or _no_value(pt.choice, w.value):
                    continue
                in_memory = isinstance(w, MemWrite)
                size = type_size_in_bit(pt.choice, for_property=not in_memory)
                if not size:
                    continue
                written = (
                    _written_width_in_bit(pt.choice, w.value) if in_memory else size
                )
                written = written or size
                if isinstance(w, MemWrite) and (
                    w.offset * 8 + w.bit_offset + written > ends.get(w.seg_id, 0)
                ):
                    # Past its segment's end: left out by the download (see _write_param).
                    continue
                refs = refs_of.get(w.param_id, [])
                fields.append(
                    WrittenField(
                        w,
                        tuple(refs if qualify is None else map(qualify, refs)),
                        arguments,
                        size,
                        written,
                    )
                )

        own = collect_writes(app, idx, overrides, state, modules=False)
        add((*own.mem, *own.prop), None, {})
        behavior = download_behavior(app)

        def visit(scope: ModuleState) -> None:
            mem, prop = _collect_scope_writes(scope, idx, Writes(), behavior)
            add((*mem, *prop), scope.qualify, dict(scope.get_arg_defaults()))
            for child in scope.module_children():
                visit(child)

        for child in state.module_children():
            visit(child)
        self.fields = tuple(fields)

    def encoded(self, field: WrittenField) -> int | None:
        """The bits the download writes for ``field`` (its leading ``written_bits``), ``None``
        for a value its type cannot hold."""
        w = field.write
        tc = self._idx.parameter_types[w.parameter_type].choice
        try:
            encoded = _encode_value(
                w.value,
                field.size_in_bit,
                tc,
                little_endian=self._little_endian,
                for_property=isinstance(w, PropWrite),
                text_encoding=self._text_encoding,
            )
        except (EncodingError, ValueError):
            return None
        if encoded is None:
            return None
        encoded &= (1 << field.size_in_bit) - 1
        return encoded >> (field.size_in_bit - field.written_bits)

    def decoded(self, field: WrittenField, raw: int) -> str | None:
        """The value the bits ``raw`` of the whole ``field`` stand for, ``None`` when they are
        no value of its type or the value cannot be told from them."""
        w = field.write
        try:
            return _decode_value(
                raw,
                field.size_in_bit,
                self._idx.parameter_types[w.parameter_type].choice,
                little_endian=self._little_endian,
                text_encoding=self._text_encoding,
                for_property=isinstance(w, PropWrite),
            )
        except (EncodingError, ValueError):
            return None

    def fits(self, field: WrittenField, value: str) -> bool:
        """Whether ``value`` fills no more bits of ``field`` than the ``written_bits``."""
        tc = self._idx.parameter_types[field.write.parameter_type].choice
        width = _written_width_in_bit(tc, value)
        return width is not None and width <= field.written_bits

    def shares_memory(self, field: WrittenField) -> bool:
        """Whether the application can store other settings at the same place (see
        :class:`SharedPlaces`): a device set up otherwise holds another setting's value
        there."""
        return self._places().shared(field)

    def _places(self) -> SharedPlaces:
        places = self._idx.shared_places
        if places is None:
            places = self._idx.shared_places = SharedPlaces(self._app, self._idx)
        return places

    def cells_following_settings(self) -> set[tuple[str, int]]:
        """The bytes ``(segment id, offset)`` of memory where the value the download writes can
        follow from a setting even if nobody can set the parameter there: another parameter can
        be stored on the same bits of the byte, or a calculation or an Assign writes the
        parameter."""
        places = self._places()
        computed = computed_parameters(self._app, self._idx)
        cells: set[tuple[str, int]] = set()
        for field in self.fields:
            w = field.write
            if isinstance(w, MemWrite):
                octets = (
                    field.octets
                    if w.param_id in computed
                    else places.shared_octets(field)
                )
                cells.update((w.seg_id, octet) for octet in octets)
        return cells

    def ui_parameter(self, field: WrittenField) -> UiParameter:
        """The parameter of ``field`` as the parameter view would show it, for one it does not
        show: with its name where it has no text."""
        parameter = self._idx.parameters[field.write.param_id]
        refs = [
            self._idx.parameter_refs[ref_id]
            for ref_id in _refs_of_parameters(self._idx).get(parameter.id, [])
        ]

        def text(own: str | None, of_refs: Iterable[str | None]) -> str:
            found = next(filter(None, (*of_refs, own)), "")
            return apply_text_args(found, field.arguments).strip()

        return UiParameter(
            ref_id=field.ref_ids[0] if field.ref_ids else parameter.id,
            label=text(parameter.text, (ref.text for ref in refs)) or parameter.name,
            value=field.write.value,
            widget=resolve_widget(
                self._idx.parameter_types[field.write.parameter_type]
            ),
            suffix=text(parameter.suffix_text, (ref.suffix_text for ref in refs))
            or None,
        )


# A named JavaScript function, with the end of its body where that has only comments.
_FUNCTION = re.compile(
    r"\bfunction\s+([\w$]+)\s*\([^)]*\)\s*\{(?:\s|//[^\n]*+|/\*.*?\*/)*+(\})?",
    re.DOTALL,
)


def _empty_functions(script: str) -> set[str]:
    """The names of the functions of ``script`` that do nothing: products name one for the
    direction of a calculation they do not use."""
    empty: set[str] = set()
    filled: set[str] = set()
    for name, end in _FUNCTION.findall(script):
        (empty if end else filled).add(name)
    return empty - filled


def computed_parameters(
    app: ApplicationProgram, idx: ApplicationIndexer
) -> frozenset[str]:
    """The ids of the parameters a calculation or an Assign of the application or of a module
    definition can write, whatever is selected (worked out once per indexer)."""
    found = idx.computed_parameters
    if found is not None:
        return found
    unused = _empty_functions(idx.script or "")

    def computes(func: str | None, inline: str | None) -> bool:
        return func not in unused if func else bool(inline)

    refs = {
        ref_id
        for ref_id in idx.parameter_refs
        if any(
            computes(c.lrtransformation_func, c.lrtransformation)
            for c in idx.calculations_for_r(ref_id)
        )
        or any(
            computes(c.rltransformation_func, c.rltransformation)
            for c in idx.calculations_for_l(ref_id)
        )
    }
    walking: list[object] = [
        app.dynamic,
        *(md.dynamic for md in idx.module_defs.values()),
    ]
    while walking:
        element = walking.pop()
        if isinstance(element, Assign):
            refs.add(element.target_param_ref_ref)
            continue
        walking.extend(getattr(element, "when", None) or ())
        walking.extend(getattr(element, "choice", None) or ())
    found = idx.computed_parameters = frozenset(
        idx.parameter_refs[ref_id].ref_id
        for ref_id in refs
        if ref_id in idx.parameter_refs
    )
    return found


def written_parameter_cells(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
) -> dict[tuple[str, int], set[str]]:
    """The parameter ids each byte ``(segment id, offset)`` is written by, every one of them
    (settings of a few bits each share a byte), unlike :func:`build_memory_param_map`, which
    keeps the last one."""
    cells: dict[tuple[str, int], set[str]] = {}
    for w, _refs, cell_range in _stored_writes(
        idx, collect_writes(app, idx, overrides, state), {}
    ):
        if w.seg_id not in idx.code_segments:
            continue
        for offset in cell_range:
            cells.setdefault((w.seg_id, offset), set()).add(w.param_id)
    return cells


def _stored_writes(
    idx: ApplicationIndexer, writes: Writes, refs_of: Mapping[str, list[str]]
) -> Iterator[tuple[MemWrite, list[str], range]]:
    """Each memory write of ``writes`` with the param-refs of its parameter and the bytes it
    stores to (none for a type without a size)."""
    for w in writes.mem:
        pt = idx.parameter_types.get(w.parameter_type)
        size = type_size_in_bit(pt.choice) if pt is not None else 0
        if not size:
            continue
        start = w.offset * 8 + w.bit_offset
        yield (
            w,
            refs_of.get(w.param_id, []),
            range(start // 8, (start + size - 1) // 8 + 1),
        )


def stored_parameter_cells(
    app: ApplicationProgram, idx: ApplicationIndexer, state: GlobalState
) -> dict[tuple[str, int], frozenset[str]]:
    """The param-refs stored at each byte ``(segment id, offset)``: of every parameter and union
    member of the application and of the module instances ``state`` makes, active or not, those of
    a module instance qualified with it. A layout of where settings live in memory, whatever is
    shown now (what a device's memory can be compared against setting by setting). The dict is
    the caller's; its sets cannot be changed (those of the application's own cells are shared
    by every result)."""
    refs_of = _refs_of_parameters(idx)
    own = idx.stored_cells
    if own is None:
        found: dict[tuple[str, int], set[str]] = {}
        # Without a state every parameter is written, and a union member whenever it has a
        # value.
        for w, refs, cell_range in _stored_writes(
            idx,
            collect_writes(app, idx, dict.fromkeys(idx.parameters, "0"), None),
            refs_of,
        ):
            for offset in cell_range:
                found.setdefault((w.seg_id, offset), set()).update(refs)
        own = idx.stored_cells = {key: frozenset(refs) for key, refs in found.items()}
    # The application's own cells are the same for every state (and large: a picture of a
    # touch panel is a megabit), so they are shared; what module instances add to a cell is
    # gathered apart and joined with it at the end.
    cells = dict(own)

    def walk(ms: ModuleState) -> None:
        stored = _instance_cells(idx, ms, refs_of)
        if cells.keys().isdisjoint(stored):
            cells.update(stored)
        else:
            for cell, refs in stored.items():
                known = cells.get(cell)
                cells[cell] = refs if known is None else known | refs
        for child in ms.module_children():
            walk(child)

    for ms in state.module_children():
        walk(ms)
    return cells


# Module instances whose stored bytes are kept at most (see _instance_cells).
_INSTANCE_CELLS = 1 << 12


def _instance_cells(
    idx: ApplicationIndexer, ms: ModuleState, refs_of: Mapping[str, list[str]]
) -> dict[tuple[str, int], frozenset[str]]:
    """The param-refs of the module instance ``ms`` (qualified with it) stored at each byte, of
    every parameter and union member of its definition, active or not. They depend on the
    definition, the instance's id (which qualifies the refs) and its numeric arguments (which
    place the parameters) alone: an instance with the same ones is not worked out again. The
    dict is shared; it cannot be changed."""
    md = idx.module_defs.get(ms.ref_id) if ms.ref_id is not None else None
    if md is None or md.static.parameters is None:
        return {}
    key: tuple[object, ...] = (
        ms.ref_id,
        ms.module_instance_id,
        tuple(
            (name, arg.value if isinstance(arg, ModuleNumericArg) else None)
            for name, arg in ms.arguments.items()
        ),
    )
    cached = idx.instance_cells.get(key)
    if cached is not None:
        return cached
    writes = Writes()
    for item in md.static.parameters.choice:
        if isinstance(item, ModuleDefStaticParametersParameter):
            _collect_param(item, {}, ms, writes)
        else:
            _collect_union(item, {up.id: up.value for up in item.parameter}, ms, writes)
    found: dict[tuple[str, int], set[str]] = {}
    for w, refs, cell_range in _stored_writes(idx, writes, refs_of):
        qualified = {ms.qualify(r) for r in refs}
        for offset in cell_range:
            found.setdefault((w.seg_id, offset), set()).update(qualified)
    if len(idx.instance_cells) >= _INSTANCE_CELLS:
        idx.instance_cells.clear()
    cached = idx.instance_cells[key] = {
        cell: frozenset(refs) for cell, refs in found.items()
    }
    return cached


def stored_bit_mask(
    app: ApplicationProgram, idx: ApplicationIndexer
) -> dict[str, bytes]:
    """``{seg_id: bit_mask}`` of the bits the application's own parameters and union members
    are stored at, active or not (the bit-granular part of :func:`stored_parameter_cells`
    without module instances), MSB first as in :func:`written_bit_mask`. The same for every
    state, so it is worked out once per application; the dict and its masks are shared."""
    own = idx.stored_bits
    if own is None:
        masks: dict[str, bytearray] = {}
        # Without a state every parameter is written, and a union member whenever it has a
        # value (as stored_parameter_cells gathers them).
        writes = collect_writes(app, idx, dict.fromkeys(idx.parameters, "0"), None)
        for w in writes.mem:
            pt = idx.parameter_types.get(w.parameter_type)
            size = (type_size_in_bit(pt.choice) if pt is not None else None) or 0
            start = w.offset * 8 + w.bit_offset
            mask = masks.setdefault(w.seg_id, bytearray())
            end = (start + size + 7) // 8
            if len(mask) < end:
                mask.extend(bytes(end - len(mask)))
            for pos in range(start, start + size):
                mask[pos // 8] |= 1 << (7 - pos % 8)
        own = idx.stored_bits = {seg_id: bytes(mask) for seg_id, mask in masks.items()}
    return own


class StoredParameter(NamedTuple):
    """A parameter stored at a byte (see :func:`parameters_stored_at`)."""

    param_id: str
    # Its param-refs, those of a module instance qualified with it.
    ref_ids: tuple[str, ...]
    # Its text, else that of one of its refs, else its name.
    label: str
    # The bits of the byte it is stored at.
    mask: int


def parameters_stored_at(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    state: GlobalState,
    cells: Collection[tuple[str | TypedPropertyKey, int]],
) -> dict[tuple[str | TypedPropertyKey, int], list[StoredParameter]]:
    """The parameters stored at each of the bytes ``cells`` (the segment id or the property key
    with the offset): those :func:`stored_parameter_cells` and :func:`stored_property_layout`
    name there, active or not and of module instances too, with the bits each one takes."""
    refs_of = _refs_of_parameters(idx)
    wanted: dict[str | TypedPropertyKey, list[int]] = {}
    for place, offset in sorted(cells, key=lambda cell: cell[1]):
        wanted.setdefault(place, []).append(offset)
    found: dict[tuple[str | TypedPropertyKey, int], list[StoredParameter]] = {}

    def add(writes: Writes, ms: ModuleState | None) -> None:
        for w in (*writes.mem, *writes.prop):
            in_memory = isinstance(w, MemWrite)
            place = (
                w.seg_id
                if in_memory
                else (w.object_index, w.object_type, w.property_id, w.occurrence)
            )
            offsets = wanted.get(place)
            pt = idx.parameter_types.get(w.parameter_type)
            if offsets is None or pt is None:
                continue
            size = type_size_in_bit(pt.choice, for_property=not in_memory)
            if not size:
                continue
            start = w.offset * 8 + w.bit_offset
            end = start + size
            label: str | None = None
            ref_ids: tuple[str, ...] = ()
            for n in range(bisect_left(offsets, start // 8), len(offsets)):
                offset = offsets[n]
                if offset * 8 >= end:
                    break
                if label is None:
                    refs = refs_of.get(w.param_id, [])
                    ref_ids = tuple(refs if ms is None else map(ms.qualify, refs))
                    parameter = idx.parameters[w.param_id]
                    texts = (
                        *(idx.parameter_refs[ref].text for ref in refs),
                        parameter.text,
                    )
                    label = apply_text_args(
                        next(filter(None, texts), ""),
                        {} if ms is None else ms.get_arg_defaults(),
                    ).strip()
                    label = label or parameter.name
                first = max(start - offset * 8, 0)
                last = min(end - offset * 8, 8)
                mask = (0xFF >> first) & (0xFF << (8 - last)) & 0xFF
                found.setdefault((place, offset), []).append(
                    StoredParameter(w.param_id, ref_ids, label, mask)
                )

    # Without a state every parameter is written, and a union member whenever it has a value.
    add(collect_writes(app, idx, dict.fromkeys(idx.parameters, "0"), None), None)

    def walk(ms: ModuleState) -> None:
        md = idx.module_defs.get(ms.ref_id) if ms.ref_id is not None else None
        if md is not None and md.static.parameters is not None:
            writes = Writes()
            for item in md.static.parameters.choice:
                if isinstance(item, ModuleDefStaticParametersParameter):
                    _collect_param(item, {}, ms, writes)
                else:
                    members = {up.id: up.value for up in item.parameter}
                    _collect_union(item, members, ms, writes)
            add(writes, ms)
        for child in ms.module_children():
            walk(child)

    for ms in state.module_children():
        walk(ms)
    return found


class PropertyLayout(NamedTuple):
    """Where settings live in properties, whatever is shown now (see
    :func:`stored_property_layout`)."""

    # The param-refs stored at each byte ``(property key, offset)``, active or not.
    cells: dict[tuple[TypedPropertyKey, int], set[str]]
    # What the parameters that are no member of a union write with their default values,
    # active or not (a property holds its parameter's default until a download writes it).
    defaults: dict[TypedPropertyKey, MaskedProperty]


def stored_property_layout(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    state: GlobalState,
    text_encoding: str | None = None,
) -> PropertyLayout:
    """The property counterpart of :func:`stored_parameter_cells`: the param-refs stored at
    each byte of each property (keyed as by :func:`encode_to_typed_properties`), of every
    property parameter and union member of the application and of the module instances
    ``state`` makes, active or not (those of a module instance qualified with it); and the
    bytes the parameters that are no member of a union write with their default values. A
    default that cannot be encoded writes nothing."""
    refs_of = _refs_of_parameters(idx)

    def stored(writes: Writes) -> Iterator[tuple[PropWrite, range]]:
        for w in writes.prop:
            pt = idx.parameter_types.get(w.parameter_type)
            size = type_size_in_bit(pt.choice, for_property=True) if pt else 0
            if size:
                start = w.offset * 8 + w.bit_offset
                yield w, range(start // 8, (start + size - 1) // 8 + 1)

    def key_of(w: PropWrite) -> TypedPropertyKey:
        return (w.object_index, w.object_type, w.property_id, w.occurrence)

    # The application's own part is the same for every state: made once per indexer; each
    # result has sets of its own (properties hold few bytes).
    own = idx.own_properties
    if own is None:
        found: dict[tuple[TypedPropertyKey, int], set[str]] = {}
        # Without a state every parameter is written, and a union member whenever it has a
        # value.
        for w, cell_range in stored(
            collect_writes(app, idx, dict.fromkeys(idx.parameters, "0"), None)
        ):
            for offset in cell_range:
                found.setdefault((key_of(w), offset), set()).update(
                    refs_of.get(w.param_id, [])
                )
        own_plain = [
            w
            for w in collect_writes(app, idx, {}, None).prop
            if isinstance(
                idx.parameters.get(w.param_id),
                ApplicationProgramStaticParametersParameter,
            )
        ]
        own = idx.own_properties = (
            {key: frozenset(refs) for key, refs in found.items()},
            own_plain,
        )
    own_cells, own_plain = own
    cells = {key: set(refs) for key, refs in own_cells.items()}
    plain: list[PropWrite] = list(own_plain)

    def add(writes: Writes, qualify: Callable[[str], str]) -> None:
        for w, cell_range in stored(writes):
            qualified = {qualify(r) for r in refs_of.get(w.param_id, [])}
            for offset in cell_range:
                cells.setdefault((key_of(w), offset), set()).update(qualified)

    def walk(ms: ModuleState) -> None:
        md = idx.module_defs.get(ms.ref_id) if ms.ref_id is not None else None
        if md is not None and md.static.parameters is not None:
            every = Writes()
            defaults = Writes()
            for item in md.static.parameters.choice:
                if isinstance(item, ModuleDefStaticParametersParameter):
                    _collect_param(item, {}, ms, every)
                    _collect_param(item, {}, ms, defaults)
                else:
                    _collect_union(
                        item, {up.id: up.value for up in item.parameter}, ms, every
                    )
            add(every, ms.qualify)
            plain.extend(defaults.prop)
        for child in ms.module_children():
            walk(child)

    for ms in state.module_children():
        walk(ms)
    return PropertyLayout(
        cells,
        _masked_property_writes(app, idx, plain, key_of, text_encoding, strict=False),
    )


def written_bit_mask(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
) -> dict[str, bytes]:
    """Return ``{seg_id: bit_mask}`` marking which bits an active parameter writes.

    Unlike :func:`encode_to_memory_masked`, whose mask is byte granular (a byte is
    marked as soon as any parameter touches it), this marks the individual **bits**
    a parameter actually drives. Each mask byte holds, MSB first, a ``1`` for every
    bit position covered by a collected write (``1 << (7 - pos % 8)``); every other
    bit stays ``0``.

    A pre-flight uses this to tell apart, within one written byte, the bits that
    carry a real parameter value from the bits it only rewrites to the segment seed
    (the application default) because a neighbouring parameter shares the byte.
    """
    writes = collect_writes(app, idx, overrides, state)
    masks: dict[str, bytearray] = {
        seg_id: bytearray(len(segment_seed(seg)))
        for seg_id, seg in idx.code_segments.items()
    }
    for w in writes.mem:
        mask = masks.get(w.seg_id)
        if mask is None:
            continue
        pt = idx.parameter_types.get(w.parameter_type)
        size_in_bit = (
            _written_width_in_bit(pt.choice, w.value) if pt is not None else None
        )
        if not size_in_bit:
            continue
        start_bit = w.offset * 8 + w.bit_offset
        for pos in range(start_bit, start_bit + size_in_bit):
            byte_index = pos // 8
            if byte_index < len(mask):
                mask[byte_index] |= 1 << (7 - pos % 8)
    return {seg_id: bytes(mask) for seg_id, mask in masks.items()}


def _read_bits(data: bytes, offset: int, bit_offset: int, size_in_bit: int) -> int:
    """Read ``size_in_bit`` bits MSB-first from ``data`` - the inverse of ``_write_bits``."""
    if size_in_bit <= 0:
        return 0
    start = offset * 8 + bit_offset
    end = start + size_in_bit
    first, last = start // 8, (end + 7) // 8
    # The octets the field touches (bits past the end of ``data`` read as 0), in one go: a
    # field can be large (a picture of a touch panel, a megabit).
    chunk = bytes(data[first:last])
    chunk += bytes(last - first - len(chunk))
    return (int.from_bytes(chunk, "big") >> (last * 8 - end)) & ((1 << size_in_bit) - 1)


def _is_signed_number(tc: ParameterTypeTypeNumber) -> bool:
    """Whether a number type encodes signed values (a negative lower bound)."""
    try:
        return int(tc.min_inclusive) < 0
    except (TypeError, ValueError):
        return False


def _field_bytes(raw: int, size_in_bit: int) -> bytes | None:
    """The big-endian octets of a byte-aligned field, or ``None`` if sub-octet."""
    if size_in_bit <= 0 or size_in_bit % 8:
        return None
    return raw.to_bytes(size_in_bit // 8, "big")


def _short_single(value: float) -> float:
    """The number with the fewest significant digits (6 to 9) that is ``value`` in single
    precision: 0.22 for 0.2199999988079071. Nine digits tell all of them apart."""
    for digits in range(6, 9):
        short = float(f"{value:.{digits}g}")
        if _to_single(short) == value:
            return short
    return float(f"{value:.9g}")


def _decode_float(raw: int, size_in_bit: int, tc: ParameterTypeTypeFloat) -> str | None:
    """Inverse of :func:`_encode_float` (DPT9 two-octet float and IEEE single/double).

    A DPT 9 or single precision number is given without the digits that only come from
    calculating or widening it, so a decimal value set reads back as it was written. A
    limit of the type's range that the encoding can only hold as a number outside the range
    (1500 as 1500.16) is given as the limit, which a project can take."""
    text = _decode_float_number(raw, size_in_bit, tc)
    if text is None:
        return None
    number = float(text)
    if number < tc.min_inclusive:
        limit = str(float(tc.min_inclusive))
    elif number > tc.max_inclusive:
        limit = str(float(tc.max_inclusive))
    else:
        return text
    return limit if _encode_float(limit, size_in_bit, tc) == raw else text


def _decode_float_number(
    raw: int, size_in_bit: int, tc: ParameterTypeTypeFloat
) -> str | None:
    """The number the octets of a float stand for, whatever the range of its type."""
    if tc.encoding == ParameterTypeTypeFloatEncoding.DPT_9 and size_in_bit == 16:
        exponent = (raw >> 11) & 0xF
        mantissa = raw & 0x7FF
        if raw & 0x8000:
            mantissa -= 0x800  # 11-bit two's complement
        # A multiple of 0.01, so two decimals are exact.
        return str(round(0.01 * mantissa * (1 << exponent), 2))
    data = _field_bytes(raw, size_in_bit)
    if data is None:
        return None
    if tc.encoding == ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE and len(data) == 4:
        value = struct.unpack(">f", data)[0]
        # Mirror the encoder's finite check: nan/inf cannot be re-encoded, so a device
        # holding such bytes has no recoverable value (returning "inf"/"nan" would make
        # recover record a value that then fails EncodingError on the next image build).
        return str(_short_single(value)) if math.isfinite(value) else None
    if tc.encoding == ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE and len(data) == 8:
        value = struct.unpack(">d", data)[0]
        return str(value) if math.isfinite(value) else None
    return None


def decodable_type(tc: object, size_in_bit: int) -> bool:
    """Whether the bytes of a parameter of this type and size can give back its value at all
    (see :func:`_decode_value`): not for a lossy encoding (a date without its year), a
    text, address, colour or raw-data field that does not fill whole octets, or a float of
    another size than its encoding has. A decodable type can still have bytes that are no
    value of it."""
    octets = size_in_bit > 0 and not size_in_bit % 8
    if isinstance(
        tc,
        ParameterTypeTypeRestriction | ParameterTypeTypeNumber | ParameterTypeTypeTime,
    ):
        return True
    if isinstance(tc, ParameterTypeTypeFloat):
        return (tc.encoding, size_in_bit) in (
            (ParameterTypeTypeFloatEncoding.DPT_9, 16),
            (ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE, 32),
            (ParameterTypeTypeFloatEncoding.IEEE_754_DOUBLE, 64),
        )
    if isinstance(tc, ParameterTypeTypeText | ParameterTypeTypeRawData):
        return octets
    if isinstance(tc, ParameterTypeTypeIpaddress):
        return size_in_bit in (32, 128)
    if isinstance(tc, ParameterTypeTypeDate):
        return tc.display_the_year is not False
    if isinstance(tc, ParameterTypeTypeColor):
        return octets and size_in_bit >= 24
    return False


def _restriction_values(
    tc: ParameterTypeTypeRestriction, size_in_bit: int, little_endian: bool
) -> tuple[Mapping[int, str], Exception | None]:
    """The enumeration value each raw field value of a restricted type decodes to: the first
    entry that encodes to it as _encode_value does (with the BinaryValue of the first entry of
    each value); and what an entry that cannot be encoded raises (the entries before it are
    in the table). Made once per type, size and byte order: a recovery decodes the same
    enumerations (a few hundred icons in every module instance) again and again."""
    key = (id(tc), size_in_bit, little_endian)
    cached = _RESTRICTION_VALUES.get(key)
    if cached is not None and cached[0] is tc:
        return cached[1], cached[2]
    binary = _first_binary_values(tc)
    values: dict[int, str] = {}
    failure: Exception | None = None
    for enumeration in tc.enumeration:
        try:
            str_value = validate_parameter_value(str(enumeration.value), tc)
        except ValueError:
            continue
        try:
            encoded = _encode_restriction(
                str_value, size_in_bit, tc, little_endian, binary=binary
            )
        except Exception as exc:  # raised again where it was raised before
            failure = exc
            break
        if encoded is not None:
            values.setdefault(encoded, str(enumeration.value))
    if len(_RESTRICTION_VALUES) >= 4096:
        _RESTRICTION_VALUES.clear()
    _RESTRICTION_VALUES[key] = (tc, values, failure)
    return values, failure


# The raw values of the restricted types decoded so far (see _restriction_values), by the
# identity of the type (held, so the identity stays its), the size and the byte order.
_RESTRICTION_VALUES: dict[
    tuple[int, int, bool],
    tuple[ParameterTypeTypeRestriction, Mapping[int, str], Exception | None],
] = {}


def _decode_value(
    raw: int,
    size_in_bit: int,
    tc: object,
    *,
    little_endian: bool,
    text_encoding: str = "latin-1",
    for_property: bool = False,
) -> str | None:
    """Best-effort inverse of :func:`_encode_value`; ``None`` when not recoverable.

    Enumerations are matched by re-encoding each candidate (so an explicit
    ``BinaryValue`` or byte order is handled by the same forward path). Integer,
    time, float, text, date, IPv4, RGB/RGBW colour and raw-data types are decoded
    directly, an HSV colour as one of the RGB colours that convert to its octets. The
    result is a canonical string (e.g. a normalised number/float), not necessarily the
    exact original text, but one that encodes to the same bytes. Encodings that drop
    part of the value (a date whose year the type does not display, sub-octet byte
    types) return ``None`` - the original cannot be reconstructed from the bytes alone.

    ``for_property`` selects the RawData framing (memory has a 4-octet length
    prefix, a property value has none - see :func:`_encode_raw_data`); ``text_encoding``
    is the codec of ``Text`` parameters.
    """
    if isinstance(tc, ParameterTypeTypeRestriction):
        values, failure = _restriction_values(tc, size_in_bit, little_endian)
        value = values.get(raw)
        if value is None and failure is not None:
            # An entry after the ones that encode to this value cannot be encoded.
            raise failure
        return value
    if isinstance(tc, ParameterTypeTypeNumber):
        logical = _apply_byte_order(raw, size_in_bit, little_endian) or 0
        if (
            _is_signed_number(tc)
            and logical >= (1 << (size_in_bit - 1))
            and (
                tc.min_inclusive <= logical - (1 << size_in_bit)
                or not logical <= tc.max_inclusive
            )
        ):
            # A signed type whose range reaches past the signed values of its size
            # (-127..128 in 8 bits) writes its top values as the same bits: 0x80 is
            # 128 there, not -128.
            logical -= 1 << size_in_bit
        if not tc.min_inclusive <= logical <= tc.max_inclusive:
            # Not a value of this type (the bytes of another member of a union, or a
            # product default outside the range, which the parameter keeps anyway): a
            # project could not take it.
            return None
        return str(logical)
    if isinstance(tc, ParameterTypeTypeTime):
        if _is_packed_dhms(tc, size_in_bit):
            return _unpack_dhms(raw)
        if _is_packed_sms(tc, size_in_bit):
            return _unpack_sms(raw)
        return str(_apply_byte_order(raw, size_in_bit, little_endian) or 0)
    if isinstance(tc, ParameterTypeTypeFloat):
        # Mirror the encoder: a little-endian program reverses the float octets, so undo
        # that before interpreting them (Number/Time above do the same).
        logical = _apply_byte_order(raw, size_in_bit, little_endian)
        return _decode_float(raw if logical is None else logical, size_in_bit, tc)
    if isinstance(tc, ParameterTypeTypeText):
        data = _field_bytes(raw, size_in_bit)
        if data is None:
            return None
        return data.rstrip(b"\x00").decode(text_encoding, errors="replace")
    if isinstance(tc, ParameterTypeTypeIpaddress):
        data = _field_bytes(raw, size_in_bit)
        if data is None or len(data) not in (4, 16):
            return None
        return str(ipaddress.ip_address(data))
    if isinstance(tc, ParameterTypeTypeDate):
        if tc.display_the_year is False:  # year not stored -> not reconstructable
            return None
        day, month, year = (raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF
        if year > 99:
            return None
        # KNX DPT 11.001 century rule: a stored year of 90..99 maps to 1990..1999,
        # 0..89 to 2000..2089.
        century = 1900 if year >= 90 else 2000
        try:
            return date(century + year, month, day).isoformat()
        except ValueError:
            return None
    if isinstance(tc, ParameterTypeTypeColor):
        data = _field_bytes(raw, size_in_bit)
        if data is None or len(data) < 3:
            return None
        if tc.space == ParameterTypeTypeColorSpace.HSV:
            # Several colours convert to the same octets: one of them, which writes them again.
            rgb = _hsv_to_rgb(data[0], data[1], data[2])
            return None if rgb is None else "#" + bytes(rgb).hex().upper()
        return "#" + data[:3].hex().upper()
    if isinstance(tc, ParameterTypeTypeRawData):
        data = _field_bytes(raw, size_in_bit)
        if data is None:
            return None
        if for_property:
            # A property value has no length prefix; the payload fills the whole field,
            # zero-padded. Drop the trailing zero padding and re-encode what remains.
            return base64.b64encode(data.rstrip(b"\x00")).decode("ascii")
        if len(data) < 4:
            return None
        # The length prefix (payload byte count) follows the program byte order; see
        # _encode_raw_data. The payload octets are opaque and never reversed.
        length = int.from_bytes(data[:4], "little" if little_endian else "big")
        if length > len(data) - 4:  # framed length claims more than the field can hold
            return None
        return base64.b64encode(data[4 : 4 + length]).decode("ascii")
    return None


def decode_writes(
    app: ApplicationProgram, idx: ApplicationIndexer, state: GlobalState | None
) -> Writes:
    """The fields :func:`decode_memory_parameters` and :func:`decode_property_parameters` read.

    Resolving against the evaluated state (not empty overrides) is what makes union members
    appear in the write set: a union only contributes its active alternative once the parameter
    values are resolved. Only the field layout (segment/offset/size) is used for decoding; the
    resolved values themselves are irrelevant here. A parameter marked ``LegacyPatchAlways``
    is read whether active or not: a download writes its value either way (see
    :func:`download_param_values`), so the device holds it."""
    overrides = _decoded_values(app, idx, state) if state is not None else {}
    return collect_writes(app, idx, overrides, state)


def _decoded_values(
    app: ApplicationProgram, idx: ApplicationIndexer, state: GlobalState
) -> dict[str, str]:
    """The parameters a decode reads (with values it does not use): those of the active
    ParameterRefs and those marked ``LegacyPatchAlways``, which a download writes whether
    active or not."""
    values = resolve_param_values(idx, state)
    _add_patch_always(app, idx, state, values)
    return values


def decode_memory_parameters(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    segments: Mapping[str, bytes],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
    *,
    writes: Writes | None = None,
) -> dict[str, str | None]:
    """Best-effort inverse of :func:`encode_to_memory` for recovering parameter values.

    Given the current bytes of each code segment (read off a device), decodes each
    top-level static memory-backed parameter's value using the application's field
    layout. Returns ``{parameter_id: value}`` where ``value`` is ``None`` for a
    parameter whose type cannot be reconstructed from bytes (see
    :func:`_decode_value`).

    Only top-level static memory parameters are handled. Module-instanced
    parameters are deliberately skipped: a module definition's parameter id repeats
    across every instance at different offsets, so decoding it would collapse the
    instances and the values could not be mapped back to instance-qualified project
    references. Recovering those correctly needs the resolved per-instance layout
    and is left to a caller that has it. Property-backed parameters are omitted too.
    ``writes``: :func:`decode_writes` of ``state``, when the caller has them already.
    """
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    result: dict[str, str | None] = {}
    if writes is None:
        writes = decode_writes(app, idx, state)
    for w in writes.mem:
        data = segments.get(w.seg_id)
        if data is None:
            continue
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        size_in_bit = type_size_in_bit(pt.choice)
        if not size_in_bit:
            continue
        if w.offset * 8 + w.bit_offset + size_in_bit > len(data) * 8:
            continue  # field does not fit the bytes we read (do not decode zero-fill)
        raw = _read_bits(data, w.offset, w.bit_offset, size_in_bit)
        result[w.param_id] = _decode_value(
            raw,
            size_in_bit,
            pt.choice,
            little_endian=little_endian,
            text_encoding=text_encoding,
        )
    return result


def decode_memory_values(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    segments: Mapping[str, bytes],
    state: GlobalState,
    parameter_ids: Collection[str],
    text_encoding: str | None = None,
) -> dict[str, str | None] | None:
    """What :func:`decode_memory_parameters` gives the parameters ``parameter_ids`` (those it
    decodes), without laying out the fields of the others: a parameter of the application's
    own is decoded where :func:`decode_writes` reads it, at
    the field it has whatever the state. ``None`` when that does not tell: with module
    instances, for an id that is no memory parameter or union member of the application, or
    when a field the decode reads raises (as it does there)."""
    if state.module_children():
        return None
    fields = _memory_fields(app, idx)
    if not all(parameter in fields for parameter in parameter_ids):
        return None
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    overrides = _decoded_values(app, idx, state)
    if not overrides.keys().isdisjoint(
        _raising_fields(idx, fields, segments, little_endian, text_encoding)
    ):
        return None
    result: dict[str, str | None] = {}
    for parameter in parameter_ids:
        if parameter not in overrides:
            continue
        found = _decoded_field(
            fields[parameter], segments, idx, little_endian, text_encoding
        )
        if found is not _NOT_DECODED:
            result[parameter] = found  # type: ignore[assignment]
    return result


def decode_memory_fields(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    segments: Mapping[str, bytes],
    parameter_ids: Collection[str],
    text_encoding: str | None = None,
) -> dict[str, str | None]:
    """The value each of ``parameter_ids`` (memory parameters or union members of the
    application's own) has in ``segments``, read at its field whatever the state; an id
    without a field is left out, one whose bytes give no value maps to ``None``."""
    fields = _memory_fields(app, idx)
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    result: dict[str, str | None] = {}
    for parameter in parameter_ids:
        field = fields.get(parameter)
        if field is None:
            continue
        found = _decoded_field(field, segments, idx, little_endian, text_encoding)
        if found is not _NOT_DECODED:
            result[parameter] = found  # type: ignore[assignment]
    return result


# What _decoded_field gives a field decode_memory_parameters leaves out.
_NOT_DECODED = object()


def _decoded_field(
    w: MemWrite,
    segments: Mapping[str, bytes],
    idx: ApplicationIndexer,
    little_endian: bool,
    text_encoding: str,
) -> object:
    """The value :func:`decode_memory_parameters` decodes from the field of the write ``w``,
    ``_NOT_DECODED`` where it decodes none."""
    data = segments.get(w.seg_id)
    if data is None:
        return _NOT_DECODED
    pt = idx.parameter_types.get(w.parameter_type)
    if pt is None:
        return _NOT_DECODED
    size_in_bit = type_size_in_bit(pt.choice)
    if not size_in_bit:
        return _NOT_DECODED
    if w.offset * 8 + w.bit_offset + size_in_bit > len(data) * 8:
        return _NOT_DECODED
    raw = _read_bits(data, w.offset, w.bit_offset, size_in_bit)
    return _decode_value(
        raw,
        size_in_bit,
        pt.choice,
        little_endian=little_endian,
        text_encoding=text_encoding,
    )


def _memory_fields(
    app: ApplicationProgram, idx: ApplicationIndexer
) -> dict[str, MemWrite]:
    """The field of each memory parameter and memory union member of the application's own
    (as the write :func:`collect_writes` makes of it, without a value), made once per
    indexer."""
    found = idx.memory_fields
    if found is None:
        # Shared once complete: a decode on another thread meanwhile makes its own.
        found = dict[str, MemWrite]()
        parameters = app.static.parameters
        for item in parameters.choice if parameters is not None else []:
            writes = Writes()
            if isinstance(item, ApplicationProgramStaticParametersParameter):
                _collect_param(item, {}, None, writes)
            else:
                _collect_union(
                    item, {member.id: "" for member in item.parameter}, None, writes
                )
            for w in writes.mem:
                found[w.param_id] = w._replace(value="")
        idx.memory_fields = found
    return found


def _raising_fields(
    idx: ApplicationIndexer,
    fields: Mapping[str, MemWrite],
    segments: Mapping[str, bytes],
    little_endian: bool,
    text_encoding: str,
) -> frozenset[str]:
    """The parameters of ``fields`` whose decode from ``segments`` raises (see
    :func:`_decode_value`), for the last segments asked for (held, so their identity stays
    theirs)."""
    kept = idx.raising_fields
    key = (little_endian, text_encoding)
    if kept is not None and kept[0] is segments and kept[1] == key:
        return kept[2]
    raising: set[str] = set()
    for parameter, w in fields.items():
        try:
            _decoded_field(w, segments, idx, little_endian, text_encoding)
        except Exception:
            # Raised again by the decode that reads it.
            raising.add(parameter)
    found = frozenset(raising)
    idx.raising_fields = (segments, key, found)
    return found


def property_data(
    properties: Mapping[TypedPropertyKey, bytes], write: PropWrite
) -> bytes | None:
    """The bytes of ``properties`` (keyed as by :func:`encode_to_typed_properties`) the
    property parameter ``write`` is stored in, ``None`` if they are absent. An object
    addressed by index is one object whatever the occurrence, so the bytes of its property
    under another occurrence serve too; an object addressed by type is a separate object
    per type and occurrence."""
    data = properties.get(
        (write.object_index, write.object_type, write.property_id, write.occurrence)
    )
    if data is not None or write.object_index is None:
        return data
    return next(
        (
            value
            for (index, object_type, pid, _occurrence), value in properties.items()
            if index == write.object_index
            and object_type == write.object_type
            and pid == write.property_id
        ),
        None,
    )


def decode_property_parameters(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    properties: Mapping[TypedPropertyKey, bytes],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
    *,
    writes: Writes | None = None,
) -> dict[str, str | None]:
    """Best-effort inverse of :func:`encode_to_typed_properties` for property parameters.

    ``properties`` maps ``(object_index, object_type, property_id, occurrence)`` to the
    property value bytes read off the device (see :func:`property_data`). Decodes each
    top-level static property-backed parameter's field from those bytes. Fields that do
    not fit the read bytes are skipped. Module-instanced parameters are omitted for the
    same reason as :func:`decode_memory_parameters`. ``writes`` as there.
    """
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    result: dict[str, str | None] = {}
    if writes is None:
        writes = decode_writes(app, idx, state)
    for w in writes.prop:
        data = property_data(properties, w)
        if data is None:
            continue
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        size_in_bit = type_size_in_bit(pt.choice, for_property=True)
        if not size_in_bit:
            continue
        if w.offset * 8 + w.bit_offset + size_in_bit > len(data) * 8:
            continue  # field does not fit the bytes we read
        raw = _read_bits(data, w.offset, w.bit_offset, size_in_bit)
        result[w.param_id] = _decode_value(
            raw,
            size_in_bit,
            pt.choice,
            little_endian=little_endian,
            text_encoding=text_encoding,
            for_property=True,
        )
    return result


def _decode_field(
    w: MemWrite | PropWrite,
    data: bytes,
    idx: ApplicationIndexer,
    *,
    little_endian: bool,
    text_encoding: str,
    for_property: bool,
) -> str | None:
    """Decode one write's field from ``data`` (its segment/property bytes)."""
    pt = idx.parameter_types.get(w.parameter_type)
    if pt is None:
        return None
    size_in_bit = type_size_in_bit(pt.choice, for_property=for_property)
    if not size_in_bit:
        return None
    if w.offset * 8 + w.bit_offset + size_in_bit > len(data) * 8:
        return None
    raw = _read_bits(data, w.offset, w.bit_offset, size_in_bit)
    return _decode_value(
        raw,
        size_in_bit,
        pt.choice,
        little_endian=little_endian,
        text_encoding=text_encoding,
        for_property=for_property,
    )


def _refs_of_parameters(idx: ApplicationIndexer) -> Mapping[str, list[str]]:
    """The ParameterRef ids of each parameter id, in the indexer's order (made once per
    indexer: a recovery decodes the module instances again and again)."""
    found = idx.refs_of_parameters
    if found is None:
        found = dict[str, list[str]]()
        for ref_id, ref in idx.parameter_refs.items():
            found.setdefault(ref.ref_id, []).append(ref_id)
        idx.refs_of_parameters = found
    return found


def decode_module_parameters(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    state: GlobalState,
    segments: Mapping[str, bytes],
    properties: Mapping[TypedPropertyKey, bytes],
    text_encoding: str | None = None,
) -> dict[str, str | None]:
    """Decode module-instance parameter values from device memory and properties.

    ``state`` must be an evaluated state whose module instances match the device
    (seed it from the recovered top-level parameters first). For every module
    instance scope this resolves that instance's field offsets, decodes each field,
    and returns ``{qualified_parameter_ref_id: value}`` - the same instance-qualified
    reference ids a project stores - with ``None`` for unreconstructable types.
    """
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    param_to_refs = _refs_of_parameters(idx)

    result: dict[str, str | None] = {}
    # The bytes read, by the identity of each value (held below, so the identities stay
    # theirs); None when one can change (not bytes): then nothing is kept.
    read = _identities(segments, properties)

    def visit(scope: ModuleState) -> None:
        mem, prop = _collect_scope_writes(scope, idx, Writes(), active_unions=True)
        if read is None:
            result.update(decode_scope(scope, mem, prop))
        else:
            # The same writes of the same instance read from the same bytes decode alike.
            key = (
                id(mem),
                id(prop),
                scope.module_instance_id,
                read[0],
                little_endian,
                text_encoding,
            )
            cached = idx.scope_decoded.get(key)
            if cached is not None and cached[0] is mem and cached[1] is prop:
                result.update(cached[3])
            else:
                decoded = decode_scope(scope, mem, prop)
                if len(idx.scope_decoded) >= 1024:
                    idx.scope_decoded.clear()
                idx.scope_decoded[key] = (mem, prop, read[1], decoded)
                result.update(decoded)
        for child in scope.module_children():
            visit(child)

    def decode_scope(
        scope: ModuleState,
        mem: tuple[MemWrite, ...],
        prop: tuple[PropWrite, ...],
    ) -> dict[str, str | None]:
        """The values of the instance ``scope`` its writes ``mem`` and ``prop`` read."""
        result: dict[str, str | None] = {}
        for w in mem:
            data = segments.get(w.seg_id)
            if data is not None:
                value = _decode_field(
                    w,
                    data,
                    idx,
                    little_endian=little_endian,
                    text_encoding=text_encoding,
                    for_property=False,
                )
                for ref_id in param_to_refs.get(w.param_id, []):
                    result[scope.qualify(ref_id)] = value
        for w in prop:
            data = property_data(properties, w)
            if data is not None:
                value = _decode_field(
                    w,
                    data,
                    idx,
                    little_endian=little_endian,
                    text_encoding=text_encoding,
                    for_property=True,
                )
                for ref_id in param_to_refs.get(w.param_id, []):
                    result[scope.qualify(ref_id)] = value
        return result

    for child in state.module_children():
        visit(child)
    return result


def _identities(
    segments: Mapping[str, bytes], properties: Mapping[TypedPropertyKey, bytes]
) -> tuple[tuple[object, ...], tuple[bytes, ...]] | None:
    """The keys of ``segments`` and ``properties`` with the identity of each value, and the
    values; None when a value is no ``bytes`` (it can change)."""
    values = (*segments.values(), *properties.values())
    if not all(type(value) is bytes for value in values):
        return None
    return (
        (
            tuple((key, id(value)) for key, value in segments.items()),
            tuple((key, id(value)) for key, value in properties.items()),
        ),
        values,
    )


def encode_to_properties(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
) -> dict[PropertyKey, bytes]:
    """Pack PropertyParameter-backed values into interface-object property data.

    Yields {(object_index, property_id, occurrence): bytes}.
    Layout: bit_offset 0 is a byte's MSB; values are big-endian. Buffers grow to fit.
    ``text_encoding`` as for :func:`encode_to_memory`.
    """
    return _encode_properties(
        app,
        idx,
        overrides,
        state,
        lambda w: (w.object_index, w.property_id, w.occurrence),
        text_encoding,
    )


def encode_to_typed_properties(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
) -> dict[TypedPropertyKey, bytes]:
    """:func:`encode_to_properties` keyed by ``(object_index, object_type, property_id,
    occurrence)``, so properties of objects addressed by type stay apart per type."""
    return _encode_properties(
        app,
        idx,
        overrides,
        state,
        lambda w: (w.object_index, w.object_type, w.property_id, w.occurrence),
        text_encoding,
    )


class MaskedProperty(NamedTuple):
    """A property's encoded value with what its parameters cover."""

    data: bytes
    # The bits a parameter value was written to; the others keep the property's base.
    mask: bytes
    # The bytes any parameter covers, active or not: those a parameters-only download writes,
    # the others keep what the device holds. Bitwise for the active parameters of the
    # applications in ``DO_NOT_FILL_UNUSED_BITS``.
    covered: bytes


# Applications (id prefixes) whose active parameters cover only their own bits, not whole bytes.
DO_NOT_FILL_UNUSED_BITS = ("M-009E_A-1000-01",)


def encode_to_typed_properties_masked(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
    text_encoding: str | None = None,
) -> dict[TypedPropertyKey, MaskedProperty]:
    """:func:`encode_to_typed_properties` with what the parameters cover (see
    :class:`MaskedProperty`). A kept range (an inactive parameter under ``Background``) is
    covered but not masked: it keeps the property's base."""
    return _encode_properties_masked(
        app,
        idx,
        overrides,
        state,
        lambda w: (w.object_index, w.object_type, w.property_id, w.occurrence),
        text_encoding,
    )


def _encode_properties[K](
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None,
    key_of: Callable[[PropWrite], K],
    text_encoding: str | None,
) -> dict[K, bytes]:
    encoded = _encode_properties_masked(
        app, idx, overrides, state, key_of, text_encoding
    )
    return {key: prop.data for key, prop in encoded.items()}


def _encode_properties_masked[K](
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None,
    key_of: Callable[[PropWrite], K],
    text_encoding: str | None,
) -> dict[K, MaskedProperty]:
    writes = collect_writes(app, idx, overrides, state, inactive_ranges=True)
    return _masked_property_writes(app, idx, writes.prop, key_of, text_encoding)


def _masked_property_writes[K](
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    writes: Iterable[PropWrite],
    key_of: Callable[[PropWrite], K],
    text_encoding: str | None,
    *,
    strict: bool = True,
) -> dict[K, MaskedProperty]:
    """The properties the property writes ``writes`` make (see :class:`MaskedProperty`). A
    value that cannot be encoded raises :class:`EncodingError`; not ``strict``, it writes
    nothing."""
    little_endian = _program_little_endian(app)
    text_encoding = text_encoding or text_parameter_encoding(app)
    bitwise = (app.id or "").startswith(DO_NOT_FILL_UNUSED_BITS)
    bufs: dict[K, bytearray] = {}
    masks: dict[K, bytearray] = {}
    covered: dict[K, bytearray] = {}

    def extend(key: K, needed: int) -> tuple[bytearray, bytearray, bytearray]:
        parts = (
            bufs.setdefault(key, bytearray()),
            masks.setdefault(key, bytearray()),
            covered.setdefault(key, bytearray()),
        )
        for part in parts:
            part.extend(bytearray(max(0, needed - len(part))))
        return parts

    for w in writes:
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        tc = pt.choice
        size_in_bit = type_size_in_bit(tc, for_property=True)
        if not size_in_bit:
            continue
        key = key_of(w)
        first = w.offset + w.bit_offset // 8
        needed = w.offset + (w.bit_offset + size_in_bit + 7) // 8
        if w.keep:
            # A kept range keeps the property's base (zero here, the factory contents in a
            # download): covered, not masked.
            _, _, cover = extend(key, needed)
            cover[first:needed] = b"\xff" * (needed - first)
            continue
        if _no_value(tc, w.value):
            continue
        try:
            encoded = _encode_value(
                w.value,
                size_in_bit,
                tc,
                little_endian=little_endian,
                for_property=True,
                text_encoding=text_encoding,
            )
        except (EncodingError, ValueError):
            if strict:
                raise
            encoded = None
        if encoded is None:
            if not strict:
                continue
            raise EncodingError(
                f"cannot encode parameter {w.param_id} value {w.value!r} "
                f"as {w.parameter_type}"
            )
        buf, mask, cover = extend(key, needed)
        bits = (1 << size_in_bit) - 1
        _write_bits(buf, w.offset, w.bit_offset, size_in_bit, encoded)
        _write_bits(mask, w.offset, w.bit_offset, size_in_bit, bits)
        if bitwise:
            _write_bits(cover, w.offset, w.bit_offset, size_in_bit, bits)
        else:
            cover[first:needed] = b"\xff" * (needed - first)
    return {
        key: MaskedProperty(bytes(buf), bytes(masks[key]), bytes(covered[key]))
        for key, buf in bufs.items()
    }


def build_property_param_map(
    app: ApplicationProgram,
    idx: ApplicationIndexer,
    overrides: dict[str, str],
    state: GlobalState | None = None,
) -> dict[PropertyKey, dict[int, tuple[str, str]]]:
    """Map {(object_index, property_id, occurrence): {byte_offset: (param_id, value)}}."""
    writes = collect_writes(app, idx, overrides, state)
    maps: dict[PropertyKey, dict[int, tuple[str, str]]] = {}
    for w in writes.prop:
        pt = idx.parameter_types.get(w.parameter_type)
        if pt is None:
            continue
        size = type_size_in_bit(pt.choice, for_property=True)
        if not size:
            continue
        key: PropertyKey = (w.object_index, w.property_id, w.occurrence)
        byte_map = maps.setdefault(key, {})
        start_bit = w.offset * 8 + w.bit_offset
        end_bit = start_bit + size - 1
        for b in range(start_bit // 8, end_bit // 8 + 1):
            byte_map[b] = (w.param_id, w.value)
    return maps
