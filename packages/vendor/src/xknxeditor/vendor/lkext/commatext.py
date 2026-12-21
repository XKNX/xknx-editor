"""A list of items as one line of text, in the comma-separated form of the plug-in's string lists.

Writing quotes an item (wraps it in ``"`` and doubles the quotes inside) when it contains a
character up to the space, a quote or a comma before its first NUL. Empty items stay empty,
except a list of one empty item, which is written as ``""``.

Reading skips blanks between items, ends an unquoted item at a blank or a comma, and treats a
NUL as the end of the text. A trailing comma adds an empty item only if nothing follows it.
"""

from __future__ import annotations

from collections.abc import Sequence

__all__ = ["read", "write"]

_QUOTE = '"'
_DELIMITER = ","


def write(items: Sequence[str]) -> str:
    """The items as one line."""
    if len(items) == 1 and not items[0]:
        return _QUOTE * 2
    return _DELIMITER.join(
        _quoted(item) if _needs_quotes(item) else item for item in items
    )


def read(text: str) -> list[str]:
    """The items of one line."""
    end = text.find("\0")
    if end >= 0:
        text = text[:end]
    size = len(text)
    items: list[str] = []
    position = _skip_blanks(text, 0)
    while position < size:
        if text[position] == _QUOTE:
            item, position = _quoted_item(text, position + 1)
        else:
            start = position
            while (
                position < size
                and text[position] > " "
                and text[position] != _DELIMITER
            ):
                position += 1
            item = text[start:position]
        items.append(item)
        position = _skip_blanks(text, position)
        if position < size and text[position] == _DELIMITER:
            if position + 1 == size:
                items.append("")
            position = _skip_blanks(text, position + 1)
    return items


def _needs_quotes(item: str) -> bool:
    for char in item:
        if char == "\0":
            return False
        if char <= " " or char in (_QUOTE, _DELIMITER):
            return True
    return False


def _quoted(item: str) -> str:
    return _QUOTE + item.replace(_QUOTE, _QUOTE * 2) + _QUOTE


def _quoted_item(text: str, position: int) -> tuple[str, int]:
    """The quoted item whose text starts at ``position`` and the position after its closing
    quote; an item without one runs to the end of the text."""
    chars: list[str] = []
    size = len(text)
    while position < size:
        char = text[position]
        position += 1
        if char == _QUOTE:
            if position == size or text[position] != _QUOTE:
                break
            position += 1
        chars.append(char)
    return "".join(chars), position


def _skip_blanks(text: str, position: int) -> int:
    while position < len(text) and text[position] <= " ":
        position += 1
    return position
