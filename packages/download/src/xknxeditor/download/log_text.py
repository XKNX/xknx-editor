"""Texts of what goes to and comes from a device, for the log and for errors, without keys: users
copy the log into public reports."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from .ip_secure import (
    PID_BACKBONE_KEY,
    PID_DEVICE_AUTHENTICATION_CODE,
    PID_PASSWORD_HASHES,
)
from .secure_config import (
    PID_GRP_KEY_TABLE,
    PID_P2P_KEY_TABLE,
    PID_SECURITY_PROXY_GRP_KEY_TABLE,
    PID_TOOL_KEY,
)

if TYPE_CHECKING:
    from xknx.telegram.apci import APCI

#: The properties of the Security, the Router and the KNXnet/IP Parameter Object that hold keys.
_KEY_PROPERTIES: Final = frozenset(
    {
        PID_P2P_KEY_TABLE,
        PID_GRP_KEY_TABLE,
        PID_TOOL_KEY,
        PID_SECURITY_PROXY_GRP_KEY_TABLE,
        PID_BACKBONE_KEY,
        PID_DEVICE_AUTHENTICATION_CODE,
        PID_PASSWORD_HASHES,
    }
)
# Other objects use the same numbers for something else (56 is the maximum APDU length of the
# Device Object); an object index does not tell the object's type, but only a key is this long.
_KEY_LENGTH: Final = 16
# The key tables: the octets of an element, whose key follows two octets (an address or an index).
_KEY_TABLE_WIDTHS: Final = {
    PID_P2P_KEY_TABLE: 20,
    PID_GRP_KEY_TABLE: 18,
    PID_SECURITY_PROXY_GRP_KEY_TABLE: 19,
}
# The key of a device without one of its own (KNX 3/5/2 DM_Authorize).
FREE_ACCESS_KEY: Final = 0xFFFFFFFF


def holds_key(property_id: int, length: int) -> bool:
    """Whether ``length`` octets of a property hold a key."""
    return property_id in _KEY_PROPERTIES and length >= _KEY_LENGTH


def key_octets(property_id: int, length: int) -> Sequence[int]:
    """Which of the ``length`` octets of a property belong to a key; all of them where the key's
    place among them is not known."""
    if not holds_key(property_id, length):
        return ()
    width = _KEY_TABLE_WIDTHS.get(property_id)
    if width is None or length % width:
        return range(length)
    return [
        element + octet
        for element in range(0, length, width)
        for octet in range(2, 2 + _KEY_LENGTH)
    ]


def data_text(property_id: int, data: bytes) -> str:
    """``data`` of a property as hex, or only its length when it holds a key."""
    if holds_key(property_id, len(data)):
        return f"<{len(data)} octets>"
    return data.hex()


def payload_text(payload: APCI | None) -> str:
    """The payload of a telegram as text, without a key it holds."""
    return without_keys(str(payload))


# What xknx writes for a telegram that authorizes, sets a key or writes a property, as text
# (``key="19088743"``) and as ``repr`` (``key=19088743``).
_ACCESS_KEY = re.compile(
    r"((?:AuthorizeRequest|KeyWrite)[ (][^<>()]*?\bkey=\"?)(0x[0-9a-fA-F]+|\d+)"
)
_KEY_PROPERTY = "|".join(map(str, sorted(_KEY_PROPERTIES)))
_PROPERTY_DATA = re.compile(
    rf"(\bproperty_id=\"?(?:{_KEY_PROPERTY})\b[^<>()]*?\bdata=)"
    rf"(?:\"(?P<hex>[0-9a-f]{{{2 * _KEY_LENGTH},}})\""
    # An octet can be a quote (escaped) or a comma: the text ends at the first bare quote.
    r"|(?P<repr>b(?P<quote>['\"])(?:\\.|(?!(?P=quote))[^\\])*(?P=quote)))",
    re.DOTALL,
)


def without_keys(text: str) -> str:
    """``text`` (a log message, the text of an error) without the keys of the telegrams xknx
    describes in it."""
    if "property_id=" in text:
        text = _PROPERTY_DATA.sub(_without_data, text)
    if "key=" in text:
        text = _ACCESS_KEY.sub(
            lambda match: (
                match[0]
                if int(match[2], 0) == FREE_ACCESS_KEY
                else f"{match[1]}<redacted>"
            ),
            text,
        )
    return text


def _without_data(match: re.Match[str]) -> str:
    text = match["hex"]
    return f'{match[1]}"<{len(text) // 2} octets>"' if text else f"{match[1]}<redacted>"
