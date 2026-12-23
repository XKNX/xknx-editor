"""The value rules of the Carel gateway's datapoints: Modbus types, KNX types and their group
object sizes, send conditions, scaling, truth values, endianness and string tables."""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

from xknxeditor.vendor.carel.blob import Variable

COIL, DISCRETE_INPUT, HOLDING_REGISTER, INPUT_REGISTER = range(4)
BOOLEAN, SIGNED, UNSIGNED, FLOAT = range(4)

# The KNX types in the order the type list offers them; 200 and 201 are DPT 5 with the
# subtypes 5.003 (angle) and 5.001 (percentage).
KNX_TYPES: tuple[int, ...] = (
    1, 2, 4, 5, 6, 7, 8, 9, 12, 13, 14, 16, 17, 18, 20, 21, 22, 23, 27, 200, 201,
)  # fmt: skip
ANGLE, PERCENT = 200, 201
NOT_USED = 0

# The group object (by its position among the object's six) of each KNX type.
_SIZES: tuple[frozenset[int], ...] = (
    frozenset({1}),
    frozenset({2, 23}),
    frozenset({4, 5, 6, 17, 18, 20, 21, ANGLE, PERCENT}),
    frozenset({7, 8, 9, 22}),
    frozenset({12, 13, 14, 27}),
    frozenset({16}),
)

NO_SEND, ON_CHANGE, ON_DIFFERENCE = range(3)
_DIFFERENCE_TYPES = frozenset({5, 6, 7, 8, 9, 12, 13, 14, ANGLE, PERCENT})

STRING_TABLES = 8
STRING_ENTRIES = 16
NO_STRING_TABLE = 255
UNUSED_ENTRY = -1

MAX_A_B_DECIMALS = 3
_INT32 = (-(2**31), 2**31 - 1)
_UINT32_MAX = 2**32 - 1
_FLOAT32_MAX = 3.4028234663852886e38


def object_size_index(knx_type: int) -> int | None:
    """Which of the object's six group objects a KNX type activates (None: none)."""
    return next((k for k, types in enumerate(_SIZES) if knx_type in types), None)


def knx_type_of(main: int, sub: int | None) -> int:
    """The KNX type a data point type selects."""
    if main == 5 and sub == 1:
        return PERCENT
    if main == 5 and sub == 3:
        return ANGLE
    return main


def datapoint_type(main: int, sub: int | None) -> str:
    return f"DPT-{main}" if sub is None else f"DPST-{main}-{sub}"


def main_type(knx_type: int) -> int:
    return 5 if knx_type in (ANGLE, PERCENT) else knx_type


def modbus_type(variable: Variable) -> int | None:
    """The Modbus type of a variable; None for a type and access the gateway cannot read."""
    if variable.var_type in (1, 4):
        return {1: DISCRETE_INPUT, 3: COIL}.get(variable.rw)
    if variable.var_type in (2, 3):
        return {1: INPUT_REGISTER, 3: HOLDING_REGISTER}.get(variable.rw)
    return None


def value_type(variable: Variable) -> int:
    if variable.var_type == 1:
        return BOOLEAN
    if variable.var_type == 2 and variable.dimension == 32:
        return FLOAT
    return SIGNED if variable.signed == 1 else UNSIGNED


def register_count(dimension: int) -> int:
    return math.ceil(dimension / 16)


def flags_for_access(rw: int) -> dict[str, bool]:
    """The group object flags a new datapoint gets for its variable's access."""
    read = rw != 2
    write = rw != 1
    return {
        "communication": True,
        "read": read,
        "transmit": read,
        "write": write,
        "update": write,
        "read_on_init": False,
    }


def is_register(modbus: int) -> bool:
    return modbus in (HOLDING_REGISTER, INPUT_REGISTER)


# -- send conditions ---------------------------------------------------------------------


def send_conditions(knx_type: int) -> tuple[int, ...]:
    if knx_type in _DIFFERENCE_TYPES:
        return (NO_SEND, ON_CHANGE, ON_DIFFERENCE)
    return (NO_SEND, ON_CHANGE)


@dataclass(frozen=True)
class Limits:
    minimum: Decimal
    maximum: Decimal
    decimals: int


def difference_limits(knx_type: int) -> Limits:
    if knx_type == 9:
        return Limits(Decimal("0.01"), Decimal(repr(_FLOAT32_MAX)), 2)
    if knx_type == 14:
        return Limits(Decimal("0.001"), Decimal(repr(_FLOAT32_MAX)), 3)
    maximum = {5: 128, PERCENT: 50, 6: 63, ANGLE: 180}.get(knx_type, 32767)
    return Limits(Decimal(1), Decimal(maximum), 0)


def parse_decimal(text: str) -> Decimal:
    try:
        value = Decimal(text.strip().replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"{text!r} is not a number") from exc
    if not value.is_finite():
        raise ValueError(f"{text!r} is not a number")
    return value


def _fraction(value: Decimal, decimals: int) -> Decimal:
    """``value`` with at most ``decimals`` digits after the point (the rest is cut off)."""
    # Far beyond every limit of the gateway: refused before any arithmetic overflows.
    if value and value.adjusted() > 99:
        raise ValueError("The number is too large")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent >= -decimals:
        return value
    with localcontext() as context:
        context.prec = max(context.prec, value.adjusted() + decimals + 2)
        return value.quantize(Decimal(1).scaleb(-decimals), rounding="ROUND_DOWN")


def encode_difference(knx_type: int, value: Decimal) -> int:
    """The stored sending difference: hundredths for DPT 9, the float bits for DPT 14."""
    limits = difference_limits(knx_type)
    value = _fraction(value, limits.decimals)
    if not limits.minimum <= value <= limits.maximum:
        raise ValueError(
            f"The sending difference must be from {limits.minimum} to {limits.maximum}"
        )
    if knx_type == 9:
        raw = int(value * 100)
        if raw > _UINT32_MAX:
            raise ValueError("The sending difference is too large")
        return raw
    if knx_type == 14:
        return struct.unpack("<I", struct.pack("<f", float(value)))[0]
    return int(value)


def decode_difference(knx_type: int, raw: int) -> Decimal:
    if knx_type == 9:
        return Decimal(raw) / 100
    if knx_type == 14:
        bits = struct.pack("<I", raw & _UINT32_MAX)
        return Decimal(repr(round(struct.unpack("<f", bits)[0], 6)))
    return Decimal(raw)


def difference_text(value: Decimal) -> str:
    return _plain(value)


def _plain(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text in ("-0", "") else text


# -- scaling: KNX value = (Modbus value * a + b) / c ---------------------------------------


def decimals_of(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def scaling(a_text: str, b_text: str) -> tuple[int, int, int]:
    """The stored ``a``, ``b`` and ``c`` for the factor A and the offset B as typed: both
    with at most three decimals (the rest is cut off), A 0 counts as 1."""
    a_value = _fraction(parse_decimal(a_text), MAX_A_B_DECIMALS)
    b_value = _fraction(parse_decimal(b_text), MAX_A_B_DECIMALS)
    if a_value == 0:
        a_value = Decimal(1)
    c = 10 ** max(decimals_of(a_value), decimals_of(b_value))
    a, b = int(a_value * c), int(b_value * c)
    for value in (a, b):
        if not _INT32[0] <= value <= _INT32[1]:
            raise ValueError("The factor or the offset is too large")
    return a, b, c


def scaled(raw: int, c: int) -> str:
    """A factor or offset as it is shown: its stored value divided by ``c``."""
    return _plain(Decimal(raw) / c) if c else str(raw)


# -- truth value (DPT 1 from a register) ---------------------------------------------------


def bit_count(num_bits: int) -> int:
    return num_bits if num_bits > 0 else 16


def truth_limits(value_kind: int, num_bits: int) -> tuple[int, int]:
    n = bit_count(num_bits)
    if value_kind in (SIGNED, FLOAT):
        return -(2 ** (n - 1)), 2 ** (n - 1) - 1
    return 0, 2**n - 1


def encode_truth(value: int) -> int:
    return value & _UINT32_MAX


def decode_truth(raw: int, value_kind: int) -> int:
    if value_kind in (SIGNED, FLOAT) and raw >= 2**31:
        return raw - 2**32
    return raw


def clamp(value: int, limits: tuple[int, int]) -> int:
    return min(max(value, limits[0]), limits[1])


# -- endianness and bit fields --------------------------------------------------------------


def endianness_choices(dimension: int, registers: int) -> tuple[int, ...]:
    """The byte orders offered; empty when none is offered."""
    if dimension in (1, 8):
        return ()
    if registers == 1:
        return (0, 2)
    if registers == 2:
        return (0, 1, 2, 3)
    return ()


def max_bits(registers: int) -> int:
    return 16 * registers


def max_bit_position(registers: int, num_bits: int) -> int:
    return max(0, max_bits(registers) - num_bits)


# -- string tables --------------------------------------------------------------------------


def entry_count(values: Sequence[int]) -> int:
    """The entries of a string table: those before the first unused one."""
    return next((i for i, v in enumerate(values) if v == UNUSED_ENTRY), len(values))


def with_entry_count(values: Sequence[int], count: int) -> list[int]:
    """The values of a table with ``count`` entries: a new entry gets its index as value, the
    entries from ``count`` on become unused."""
    return [
        (i if v == UNUSED_ENTRY else v) if i < count else UNUSED_ENTRY
        for i, v in enumerate(values)
    ]


# -- read chaining ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChainMember:
    number: int  # the object number, from 1
    modbus: int
    address: int


def chaining(
    members: Sequence[ChainMember], max_coils: int, max_registers: int
) -> dict[int, tuple[int, int]]:
    """``(skipForReading, nextConnectedObj)`` of each enabled object: neighbouring addresses of
    one Modbus type are read with one request, up to the gateway's maximum per request.
    ``nextConnectedObj`` is the index (from 0) of the next object of the request, -1 at its end."""
    ordered = sorted(members, key=lambda m: (m.modbus, m.address, m.number))
    result: dict[int, tuple[int, int]] = {}
    groups: dict[int, list[ChainMember]] = {}
    for member in ordered:
        groups.setdefault(member.modbus, []).append(member)
    for modbus, group in groups.items():
        diff, cap = (
            (16, max_coils) if modbus in (COIL, DISCRETE_INPUT) else (4, max_registers)
        )
        skip, start = 0, group[0].address
        for k, cur in enumerate(group):
            nxt = group[k + 1] if k + 1 < len(group) else None
            if (
                nxt is not None
                and nxt.address - cur.address <= diff
                and nxt.address - start < cap
            ):
                result[cur.number] = (skip, nxt.number - 1)
                skip = 1
            else:
                result[cur.number] = (skip, -1)
                skip = 0
                if nxt is not None:
                    start = nxt.address
    return result
