"""Duration quantization and packed clock values."""

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation

from xknxeditor.vendor.numbers import parse_decimal

from .blob import RcpError


def duration_text(microseconds: int) -> str:
    return format(Decimal(microseconds) / 1_000_000, "f") + " s"


def parse_duration(text: str) -> int:
    try:
        value = parse_decimal(text.strip().removesuffix("s")) * 1_000_000
        if not value.is_finite() or value < 0 or value != value.to_integral_value():
            raise ValueError
        return int(value)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise RcpError(
            "Duration must be non-negative seconds with microsecond precision"
        ) from exc


def quantize_duration(
    value: int, units: Sequence[int], minimum_factor: int, maximum_factor: int
) -> tuple[int, int]:
    """Select the largest fitting factor; equal factors use the later range."""
    if (
        not units
        or any(unit < 0 for unit in units)
        or not 0 <= minimum_factor <= maximum_factor <= 255
    ):
        raise RcpError("Invalid timer ranges or factor bounds")
    if value < 0:
        raise RcpError("Invalid negative duration")
    if value == 0:
        return 0, 0
    selected: tuple[int, int] | None = None
    for index, unit in enumerate(units):
        if not unit:
            continue
        factor = value // unit
        if minimum_factor <= factor <= maximum_factor and (
            selected is None or factor >= selected[1]
        ):
            selected = index, factor
    if selected is None or selected[0] > 255:
        raise RcpError("Duration cannot be represented by the available ranges")
    return selected


def clock_text(raw: int) -> str:
    hour, minute = raw >> 8, raw & 255
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise RcpError("Invalid stored clock time")
    return f"{hour:02}:{minute:02}"


def parse_clock(text: str) -> int:
    parts = text.split(":")
    if len(parts) != 2 or any(not p.isascii() or not p.isdecimal() for p in parts):
        raise RcpError("Clock time must use HH:MM")
    hour, minute = map(int, parts)
    raw = hour << 8 | minute
    if hour > 23 or minute > 59:
        raise RcpError("Clock time is outside 00:00 through 23:59")
    return raw
