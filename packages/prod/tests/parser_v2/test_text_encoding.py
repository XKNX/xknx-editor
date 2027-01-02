"""Text parameters are encoded the way the application's options say: with its own
``TextParameterEncoding``, the project's ``CodePage`` or the system code page."""

from __future__ import annotations

import locale

import pytest

from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.encode import _encode_value
from xknxeditor.prod.parser_v2.text_encoding import (
    ansi_code_page,
    encode_text_bytes,
    fit_text_bytes,
    project_text_encoding,
    system_code_page,
    text_fits,
    text_parameter_encoding,
)
from xknxeditor.prod.script.values import check_value

_APP = "M-00FA_A-0004-01-0000"
_TEXT = f"{_APP}_P-1_R-1"


def _program(options: str):  # type: ignore[no-untyped-def]
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="4" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Text"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-T" Name="T"><TypeText SizeInBit="32" /></ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Label" ParameterType="{_APP}_PT-T" Text="Label" Value="">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_TEXT}" RefId="{_APP}_P-1" />
            </ParameterRefs>
            {options}
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="Text"><ParameterRefRef RefId="{_TEXT}" /></ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""
    return parse_application_xml(xml.encode(), "M-00FA")[0].program


@pytest.fixture(autouse=True)
def german_system(monkeypatch: pytest.MonkeyPatch) -> None:
    """A system set to German: its code page is cp1252."""
    monkeypatch.setattr(locale, "getlocale", lambda *_: ("de_DE", "UTF-8"))


def _encoded(options: str, value: str, project_code_page: str | None = None) -> bytes:
    ui = DynamicUI(_program(options), project_code_page=project_code_page)
    ui.ui()
    ui.set_parameter_ref(_TEXT, value)
    return ui.encode_to_memory()[f"{_APP}_AS-0000"]


def test_the_application_encoding_wins_by_default() -> None:
    options = '<Options TextParameterEncoding="utf-8" />'
    assert _encoded(options, "é", "iso-8859-5") == "é".encode() + b"\x00\x00"


def test_without_an_application_encoding_the_system_code_page() -> None:
    assert _encoded("", "€", "iso-8859-5") == b"\x80\x00\x00\x00"


def test_the_windows_system_code_page_encodes_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(locale, "getlocale", lambda *_: ("Russian_Russia", "1251"))
    assert _encoded("", "Жук") == "Жук".encode("cp1251") + b"\x00"


def test_the_project_code_page_when_the_application_asks_for_it() -> None:
    options = '<Options TextParameterEncodingSelector="UseProjectCodePage" />'
    assert (
        _encoded(options, "Жук", "iso-8859-5") == "Жук".encode("iso-8859-5") + b"\x00"
    )
    # A project with the system language
    assert _encoded(options, "€", None) == b"\x80\x00\x00\x00"


def test_the_windows_code_page_when_the_application_asks_for_it() -> None:
    options = (
        '<Options TextParameterEncoding="utf-8" '
        'TextParameterEncodingSelector="UseWindowsAnsiCodePage" />'
    )
    assert _encoded(options, "€", "iso-8859-5") == b"\x80\x00\x00\x00"


def test_values_read_from_a_device_are_decoded_with_the_same_encoding() -> None:
    options = '<Options TextParameterEncodingSelector="UseProjectCodePage" />'
    ui = DynamicUI(_program(options), project_code_page="iso-8859-7")
    ui.ui()
    data = {f"{_APP}_AS-0000": "Γεια".encode("iso-8859-7")}
    assert ui.decode_memory_parameters(data) == {f"{_APP}_P-1": "Γεια"}


def test_a_text_that_does_not_fit_in_its_encoding_is_refused() -> None:
    options = '<Options TextParameterEncoding="utf-8" />'
    ui = DynamicUI(_program(options))
    ui.ui()
    with pytest.raises(ValueError, match="4"):
        ui.edit_parameter(_TEXT, "ééé")  # 6 bytes in UTF-8


@pytest.mark.parametrize(
    ("tag", "code_page"),
    [
        ("de_DE", "cp1252"),
        ("en-US", "cp1252"),
        ("ru_RU", "cp1251"),
        ("pl_PL", "cp1250"),
        ("el_GR", "cp1253"),
        ("tr_TR", "cp1254"),
        ("lt_LT", "cp1257"),
        ("ja_JP", "cp932"),
        ("zh_CN", "cp936"),
        ("zh_TW", "cp950"),
        ("ko_KR", "cp949"),
    ],
)
def test_the_system_code_page_by_language(tag: str, code_page: str) -> None:
    assert ansi_code_page(tag) == code_page


@pytest.mark.parametrize(
    ("locale_result", "code_page"),
    [
        (("Russian_Russia", "1251"), "cp1251"),
        (("Polish_Poland", "1250"), "cp1250"),
        (("Greek_Greece", "1253"), "cp1253"),
        (("Japanese_Japan", "932"), "cp932"),
        (("Chinese (Traditional)_Taiwan", "950"), "cp950"),
        (("de_DE", "cp1252"), "cp1252"),
        (("ru_RU", "CP1251"), "cp1251"),
        (("pl_PL", "UTF-8"), "cp1250"),
        (("pl_PL", "ISO8859-2"), "cp1250"),
        (("de_DE", "850"), "cp1252"),
    ],
)
def test_the_system_code_page_from_the_locale(
    monkeypatch: pytest.MonkeyPatch,
    locale_result: tuple[str, str],
    code_page: str,
) -> None:
    monkeypatch.setattr(locale, "getlocale", lambda *_: locale_result)
    assert system_code_page() == code_page


def test_the_name_and_code_page_come_from_the_same_locale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def getlocale(category: int | None = None) -> tuple[str | None, str | None]:
        return (None, "1251") if category == locale.LC_CTYPE else ("de_DE", "cp1252")

    monkeypatch.setattr(locale, "getlocale", getlocale)
    assert system_code_page() == "cp1252"


def test_without_a_locale_the_western_code_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(locale, "getlocale", lambda *_: (None, None))
    assert system_code_page() == "cp1252"


def test_a_locale_error_gives_the_western_code_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def getlocale(*_args: object) -> tuple[str | None, str | None]:
        raise ValueError

    monkeypatch.setattr(locale, "getlocale", getlocale)
    assert system_code_page() == "cp1252"


def test_project_code_pages() -> None:
    assert project_text_encoding("iso-8859-15") == "iso-8859-15"
    assert project_text_encoding("us-ascii") == "ascii"
    assert project_text_encoding("utf-8") == "utf-8"
    assert project_text_encoding(None) == "cp1252"
    assert project_text_encoding("klingon") == "cp1252"


def test_an_application_without_options_uses_the_system_code_page() -> None:
    assert text_parameter_encoding(_program(""), "iso-8859-2") == "cp1252"


@pytest.mark.parametrize(
    ("text", "max_bytes", "encoding", "kept"),
    [
        # One character of 2, 3 and 4 bytes: it fits exactly, or one byte is missing.
        ("abcä", 5, "utf-8", "abcä"),
        ("abcä", 4, "utf-8", "abc"),
        ("ab€", 5, "utf-8", "ab€"),
        ("ab€", 4, "utf-8", "ab"),
        ("ab€", 3, "utf-8", "ab"),
        ("a😀", 5, "utf-8", "a😀"),
        ("a😀", 4, "utf-8", "a"),
        ("a😀", 2, "utf-8", "a"),
        ("äöü", 4, "utf-8", "äö"),
        # What comes behind the character that does not fit is left out too.
        ("abc€d", 5, "utf-8", "abc"),
        ("😀", 3, "utf-8", ""),
        ("abc", 4, "utf-16-le", "ab"),
        ("abc", 5, "utf-16-be", "ab"),
        ("a😀", 6, "utf-16-le", "a😀"),
        ("a😀", 5, "utf-16-le", "a"),
        ("a😀", 4, "utf-16-be", "a"),
        # The byte order mark counts and is written once.
        ("abc", 6, "utf-16", "ab"),
        ("abc", 1, "utf-16", ""),
        # The East Asian code pages have characters of two bytes.
        ("a日本", 4, "cp932", "a日"),
        ("a한국", 4, "cp949", "a한"),
        ("a中文", 4, "cp936", "a中"),
        ("a中文", 4, "cp950", "a中"),
        ("Küche", 3, "latin-1", "Küc"),
        ("5 € x", 3, "cp1252", "5 €"),
        # Written as "?", one byte.
        ("a€b", 2, "latin-1", "a€"),
        ("a\ud800b", 2, "utf-8", "a\ud800"),
        ("", 4, "utf-8", ""),
        ("", 0, "utf-8", ""),
        ("abc", 0, "utf-8", ""),
        ("abc", -1, "latin-1", ""),
    ],
)
def test_a_text_is_cut_between_characters(
    text: str, max_bytes: int, encoding: str, kept: str
) -> None:
    assert fit_text_bytes(text, max_bytes, encoding) == kept
    encoded = encode_text_bytes(text, max_bytes, encoding)
    assert len(encoded) <= max(max_bytes, 0)
    if kept:
        assert encoded == kept.encode(encoding, errors="replace")
    else:
        assert encoded == b""
    assert text_fits(text, max_bytes, encoding) == (kept == text)


_TEXTS = ("abcdefgh", "äöüßäöüß", "a€b€c€", "x😀y😀", "日本語テキスト", "aä€😀")


@pytest.mark.parametrize(
    "encoding",
    ["utf-8", "utf-16-le", "utf-16-be", "cp932", "cp1252", "latin-1", "ascii"],
)
@pytest.mark.parametrize("text", _TEXTS)
def test_a_parameter_of_any_size_holds_whole_characters(
    text: str, encoding: str
) -> None:
    for size in range(1, 30):
        bits = size * 8
        value = _encode_value(
            text, bits, ParameterTypeTypeText(size_in_bit=bits), text_encoding=encoding
        )
        assert value is not None
        memory = value.to_bytes(size, "big")
        kept = encode_text_bytes(text, size, encoding)
        assert memory == kept.ljust(size, b"\x00")
        # What is kept is the start of the text, as the encoding can write it.
        written = text.encode(encoding, errors="replace").decode(encoding)
        assert written.startswith(kept.decode(encoding))
        # And no character that had room is left out.
        rest = written[len(kept.decode(encoding)) :]
        assert not rest or len(kept) + len(rest[0].encode(encoding)) > size


@pytest.mark.parametrize("encoding", ["latin-1", "cp1252", "cp1251", "ascii"])
@pytest.mark.parametrize("text", _TEXTS)
def test_an_encoding_of_single_bytes_cuts_at_the_byte(text: str, encoding: str) -> None:
    for size in range(12):
        assert (
            encode_text_bytes(text, size, encoding)
            == text.encode(encoding, errors="replace")[:size]
        )


def test_an_imported_text_that_is_too_long_stays_as_it_is_stored() -> None:
    options = '<Options TextParameterEncoding="utf-8" />'
    ui = DynamicUI(_program(options), parameter_values={_TEXT: "abcä"})
    ui.ui()
    assert ui.encode_to_memory()[f"{_APP}_AS-0000"] == b"abc\x00"
    assert ui.get_value(_TEXT) == "abcä"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le", "cp932", "latin-1"])
@pytest.mark.parametrize("text", _TEXTS)
def test_a_text_is_accepted_when_nothing_of_it_is_cut(text: str, encoding: str) -> None:
    for size in range(1, 30):
        constraint = ParameterTypeTypeText(size_in_bit=size * 8)
        if fit_text_bytes(text, size, encoding) == text:
            assert check_value(text, constraint, text_encoding=encoding) == text
        else:
            with pytest.raises(ValueError, match=f"longer than {size} "):
                check_value(text, constraint, text_encoding=encoding)


def test_the_refusal_names_bytes_where_a_character_takes_several() -> None:
    constraint = ParameterTypeTypeText(size_in_bit=32)
    with pytest.raises(ValueError, match="longer than 4 bytes in utf-8"):
        check_value("abcä", constraint, text_encoding="utf-8")
    with pytest.raises(ValueError, match="longer than 4 characters"):
        check_value("abcde", constraint, text_encoding="utf-8")
