"""Parameter byte mappings and their recoverable values."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from .blob import RcpError

_NUMERIC = frozenset((8, 9, 10, 12, 13, 17, 20, 21, 26))
_TEXT = frozenset((11, 22, 24))
_STRUCTURAL = frozenset((6, 7, 15, 16))


@dataclass(frozen=True)
class ParameterSpec:
    offset: int
    size: int
    kind: int
    mask: int = 0xFF
    shift: int = 0
    initial: int = 0

    def span(self, size: int, base: int) -> tuple[int, int]:
        start, end = base + self.offset, base + self.offset + self.size
        if self.size < 0 or base < 0 or self.offset < 0 or end > size:
            raise RcpError("Parameter mapping is outside its segment")
        if not 0 <= self.mask < 1 << 64 or not 0 <= self.shift < 64:
            raise RcpError("Invalid parameter mask or shift")
        return start, end


@dataclass(frozen=True)
class RecoveredParameter:
    value: int | float | str | None
    stored: bytes
    known_mask: int | None
    losses: tuple[str, ...] = ()


def _text_bytes(
    value: str | None, kind: int, utf8: bool, encoding: str | None
) -> bytes:
    text = "" if value is None else value
    if kind == 22:
        return text.encode("utf-16le", errors="surrogatepass")[::2]
    if not utf8 and encoding is None:
        raise RcpError("Non-Unicode parameters require an explicit source encoding")
    try:
        if utf8:
            return (
                text.encode("utf-16le", errors="surrogatepass")
                .decode("utf-16le", errors="replace")
                .encode("utf-8")
            )
        return text.encode(str(encoding), errors="strict")
    except LookupError as exc:
        raise RcpError(f"Unknown parameter encoding {encoding}") from exc
    except UnicodeError as exc:
        raise RcpError(
            "Parameter text is not representable in its source encoding"
        ) from exc


def apply_parameter(
    segment: bytearray,
    spec: ParameterSpec,
    value: int | float | str | None,
    *,
    base: int = 0,
    big_endian: bool = True,
    utf8: bool = True,
    encoding: str | None = None,
) -> None:
    """Apply a resolved parameter value in place, preserving unrelated single-byte bits."""
    if spec.kind in _STRUCTURAL:
        return
    start, end = spec.span(len(segment), base)
    if spec.kind in _NUMERIC:
        if type(value) is not int:
            raise RcpError("Numeric parameter requires an integer raw value")
        if not -(1 << 63) <= value < 1 << 63:
            raise RcpError("Parameter raw value is outside the signed 64-bit range")
        if spec.size == 0:
            return
        if spec.size == 1:
            mask = spec.mask & 255
            segment[start] |= spec.initial & ~mask & 255
            segment[start] = (segment[start] & ~mask) | (value & mask)
        else:
            if spec.size > 8 or spec.shift:
                raise RcpError("Unsupported multi-byte parameter size or shift")
            number = value & ((1 << (8 * spec.size)) - 1)
            segment[start:end] = number.to_bytes(
                spec.size, "big" if big_endian else "little"
            )
    elif spec.kind in _TEXT:
        if value is not None and not isinstance(value, str):
            raise RcpError("Text parameter requires a string")
        if spec.size < 1:
            raise RcpError("Text parameter has no terminator space")
        payload = _text_bytes(value, spec.kind, utf8, encoding)[: spec.size - 1]
        segment[start:end] = payload + bytes(spec.size - len(payload))
    elif spec.kind == 18:
        if (
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or spec.size != 4
        ):
            raise RcpError("Floating parameter requires a four-byte value")
        if not math.isfinite(value):
            raise RcpError("Floating parameter is not finite")
        try:
            segment[start:end] = struct.pack(">f", value)
        except (OverflowError, struct.error) as exc:
            raise RcpError("Floating parameter is outside its storage range") from exc
    else:
        raise RcpError(f"Unsupported compiled parameter kind {spec.kind}")


def recover_parameter(
    segment: bytes,
    spec: ParameterSpec,
    *,
    base: int = 0,
    big_endian: bool = True,
    utf8: bool = True,
    encoding: str | None = None,
) -> RecoveredParameter:
    """Invert a selected mapping and report source bits or text that memory cannot retain."""
    if spec.kind in _STRUCTURAL:
        return RecoveredParameter(
            None, b"", None, ("Structural parameter has no stored value",)
        )
    start, end = spec.span(len(segment), base)
    data = segment[start:end]
    if spec.kind in _NUMERIC:
        if not 1 <= spec.size <= 8 or (spec.size > 1 and spec.shift):
            raise RcpError("Unsupported numeric parameter mapping")
        number = int.from_bytes(data, "big" if big_endian else "little")
        mask = spec.mask & 255 if spec.size == 1 else (1 << (spec.size * 8)) - 1
        number &= mask
        if (spec.kind == 9 or spec.size == 8) and number & (1 << (spec.size * 8 - 1)):
            number -= 1 << (spec.size * 8)
        losses = () if spec.size == 8 else ("Unstored raw bits cannot be recovered",)
        if spec.kind == 21:
            losses += ("Stored symbol index does not identify the original resource",)
        return RecoveredParameter(number, data, mask, losses)
    if spec.kind in _TEXT:
        if not data or data[-1] != 0:
            raise RcpError("Stored text parameter has no final terminator")
        payload, _, suffix = data.partition(b"\0")
        losses = (
            ("Text beyond stored capacity cannot be recovered",)
            if len(payload) == len(data) - 1
            else ()
        )
        if spec.kind == 22:
            return RecoveredParameter(
                payload.decode("latin-1"),
                data,
                None,
                (*losses, "Upper character bytes cannot be recovered"),
            )
        if not utf8 and encoding is None:
            raise RcpError("Non-Unicode parameters require an explicit source encoding")
        try:
            text = payload.decode("utf-8" if utf8 else str(encoding), errors="strict")
        except (UnicodeError, LookupError):
            return RecoveredParameter(
                None,
                data,
                None,
                (*losses, "Stored text has an incomplete or unsupported encoding"),
            )
        if any(suffix):
            losses += ("Text contains bytes after its first terminator",)
        return RecoveredParameter(text, data, None, losses)
    if spec.kind == 18 and spec.size == 4:
        number = struct.unpack(">f", data)[0]
        if not math.isfinite(number):
            return RecoveredParameter(
                None, data, None, ("Stored floating value is not finite",)
            )
        return RecoveredParameter(number, data, None)
    raise RcpError(f"Unsupported recovered parameter kind {spec.kind}")
