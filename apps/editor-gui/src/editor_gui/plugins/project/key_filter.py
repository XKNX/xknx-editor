"""Keeps the project's keys out of what the script of a product logs."""

from __future__ import annotations

import base64
import re
from collections.abc import Iterable

HIDDEN = "***"


def _spellings(key: bytes) -> Iterable[str]:
    """Patterns for ``key`` in hexadecimal (together or separated, with or without ``0x``), as
    decimal numbers, as Base64 and as characters."""
    octets = [f"{octet:02x}" for octet in key]
    yield "".join(octets)
    # Separated, an octet may lack its leading zero.
    parts = [f"0?{octet[1]}" if octet[0] == "0" else octet for octet in octets]
    yield (
        r"(?<![0-9a-f])(?:0x)?" + r"[^0-9a-z]{1,3}(?:0x)?".join(parts) + r"(?![0-9a-f])"
    )
    yield r"(?<!\d)" + r"\D{1,3}".join(str(octet) for octet in key) + r"(?!\d)"
    text = base64.b64encode(key).decode().rstrip("=")
    # Only Base64 distinguishes upper and lower case.
    yield f"(?-i:{re.escape(text)}={{0,2}})"
    yield f"(?-i:{re.escape(key.decode('latin-1'))})"


class KeyFilter:
    """Replaces the ``keys`` in a text, however a script spells them."""

    def __init__(self, keys: Iterable[bytes]) -> None:
        patterns = [
            spelling for key in sorted(set(keys)) if key for spelling in _spellings(key)
        ]
        self._pattern = (
            re.compile("|".join(patterns), re.IGNORECASE) if patterns else None
        )

    def __call__(self, text: str) -> str:
        return text if self._pattern is None else self._pattern.sub(HIDDEN, text)
