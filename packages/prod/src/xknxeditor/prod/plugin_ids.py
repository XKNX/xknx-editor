"""Class ids of manufacturer plug-ins, as a program names them in its ``Extension``."""

from __future__ import annotations

import re

# ABB's download plug-in for programs from before ETS4: it swaps the octets of the numbers while
# it downloads, so the device holds them little-endian.
BYTE_SWAPPER = frozenset(
    {"15053D1A12DE462AAEE9E967A27EFF5B", "A81BCB7611334316929D1409CEA0EC4D"}
)

_GUID = re.compile(
    r"\s*(?:\{(?P<b>[0-9a-fA-F-]{36})\}|\((?P<p>[0-9a-fA-F-]{36})\)|(?P<d>[0-9a-fA-F-]{36})"
    r"|(?P<n>[0-9a-fA-F]{32}))\s*"
)
_HYPHENS = (8, 13, 18, 23)


def guid(text: str) -> str:
    """The class id ``text`` as 32 upper case hex digits (raises ValueError as an invalid one
    fails the conversion of the program)."""
    m = _GUID.fullmatch(text)
    if m is None:
        raise ValueError(f"Unrecognized Guid format: {text}")
    if m["n"] is not None:
        return m["n"].upper()
    value = m["b"] or m["p"] or m["d"] or ""
    if any(value[i] != "-" for i in _HYPHENS) or value.count("-") != 4:
        raise ValueError(f"Unrecognized Guid format: {text}")
    return value.replace("-", "").upper()


def is_byte_swapper(clsid: str | None) -> bool:
    """Whether ``clsid`` names ABB's byte swapper (an empty or unreadable id does not)."""
    if not clsid:
        return False
    try:
        return guid(clsid) in BYTE_SWAPPER
    except ValueError:
        return False
