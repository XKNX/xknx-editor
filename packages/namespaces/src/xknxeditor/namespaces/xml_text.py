"""The characters an XML file cannot hold: control characters other than tabulator, line feed and
carriage return, single surrogates, U+FFFE and U+FFFF. No escape stands for them, and a file with
one cannot be read any more."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any
from xml.etree import ElementTree

_INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]+")

# Zero for each byte of UTF-8 that is a character XML cannot hold.
_BYTES = bytes(byte >= 0x20 or byte in b"\t\n\r" for byte in range(256))


def encode_xml(document: str) -> bytes | None:
    """``document`` in UTF-8, None when it has a character XML cannot hold. Searches documents of
    many megabytes several times faster than :func:`invalid_xml_character`."""
    try:
        data = document.encode("utf-8")
    except UnicodeEncodeError:
        return None  # a single surrogate
    if b"\0" in data.translate(_BYTES):
        return None
    return None if "\ufffe" in document or "\uffff" in document else data


def invalid_xml_character(text: str) -> str | None:
    """The first character of ``text`` that XML cannot hold, None when it holds them all."""
    found = _INVALID.search(text)
    return found[0][0] if found else None


def checked_xml(document: str) -> str:
    """``document`` as it is; ValueError when it has a character XML cannot hold, as it could not
    be read again."""
    if (character := invalid_xml_character(document)) is not None:
        raise ValueError(
            f"a text has the character U+{ord(character):04X}, which an XML file cannot hold"
        )
    return document


def clean_xml_text(text: str) -> str:
    """``text`` without the characters XML cannot hold. Where they stand between words, a space
    takes their place."""

    def replacement(match: re.Match[str]) -> str:
        start, end = match.span()
        between = start > 0 and end < len(text)
        if between and not text[start - 1].isspace() and not text[end].isspace():
            return " "
        return ""

    return _INVALID.sub(replacement, text)


def invalid_xml_attributes(
    root: ElementTree.Element[Any],
) -> Iterator[tuple[ElementTree.Element[Any], str]]:
    """Each element from ``root`` down with the name of each of its attributes whose value XML
    cannot hold."""
    for element in root.iter():
        for name, value in element.attrib.items():
            if invalid_xml_character(value) is not None:
                yield element, name
