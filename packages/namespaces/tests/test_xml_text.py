"""The characters XML cannot hold, and what becomes of them."""

from xml.etree import ElementTree as ET

import pytest

from xknxeditor.namespaces import serialize_xml
from xknxeditor.namespaces.files.v23 import Knx
from xknxeditor.namespaces.xml_text import (
    checked_xml,
    clean_xml_text,
    encode_xml,
    invalid_xml_character,
    readable_utf16,
)

# Every character up to U+FFFF that could matter, with the ones beside each range.
_CODES = [*range(0xA0), 0xD7FF, 0xE000, 0xFFFD, 0xFFFE, 0xFFFF, 0x10000]


@pytest.mark.parametrize("code", _CODES)
def test_exactly_what_a_parser_refuses_is_invalid(code: int) -> None:
    character = chr(code)
    document = f"<a>{character}</a>" if character not in "<&" else "<a/>"
    try:
        ET.fromstring(document)
        readable = True
    except ET.ParseError:
        readable = False
    # The parser lets U+FFFF pass, which the standard does not.
    valid = readable and code != 0xFFFF
    text = f"a{character}"
    assert (invalid_xml_character(text) is None) is valid
    assert encode_xml(text) == (text.encode() if valid else None)


def test_single_surrogates_are_invalid() -> None:
    assert invalid_xml_character("a\ud800") == "\ud800"
    assert invalid_xml_character("a\udfff") == "\udfff"
    assert invalid_xml_character("😀") is None
    assert encode_xml("a\ud800") is None


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("Licht\x0bKüche", "Licht Küche"),
        ("Licht\x0b\x00Küche", "Licht Küche"),
        ("Licht \x0bKüche", "Licht Küche"),
        ("Licht\x0b\nKüche", "Licht\nKüche"),
        ("\x00Licht\ufffe", "Licht"),
        ("\x1f", ""),
        ("a\tb\r\nc", "a\tb\r\nc"),
        ("", ""),
    ],
)
def test_a_space_takes_their_place_between_words(text: str, clean: str) -> None:
    assert clean_xml_text(text) == clean


def test_a_document_with_one_is_not_written() -> None:
    assert checked_xml("<a>b</a>") == "<a>b</a>"
    with pytest.raises(ValueError, match=r"U\+000B"):
        checked_xml("<a>\x0b</a>")
    with pytest.raises(ValueError, match=r"U\+0001"):
        serialize_xml(Knx(created_by="a\x01"), "23")


@pytest.mark.parametrize("bom", ["", "\ufeff"])
def test_a_damaged_utf16_document_is_read_without_the_character(bom: str) -> None:
    good = f'{bom}<a name="Hall"/>'.encode("utf-16-le")
    damaged = f'{bom}<a name="Ha\x01ll\x02"/>'.encode("utf-16-le")
    assert readable_utf16(good) is good
    with pytest.raises(ET.ParseError):
        ET.fromstring(damaged)
    assert ET.fromstring(readable_utf16(damaged)).get("name") == "Ha ll"


def test_data_in_another_encoding_is_left_alone() -> None:
    for data in (b"", b"<a/>", b"<a name='\x01'/>", b"\x01\x02\x03"):
        assert readable_utf16(data) is data
