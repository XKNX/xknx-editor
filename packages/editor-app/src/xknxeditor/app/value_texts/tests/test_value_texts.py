"""The words for the values of the common data point types, in every language."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xknxeditor.app.dpt_formats import BitFormat, EnumFormat, master_formats
from xknxeditor.app.i18n import in_english, in_locale
from xknxeditor.app.languages import TRANSLATED
from xknxeditor.app.value_texts import translated_forced_value, translated_value
from xknxeditor.app.value_texts.messages import S
from xknxeditor.prod import parse_master_xml

_PRODUCT = "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"


def test_the_msgids_are_the_texts_of_the_master_data() -> None:
    path = next(p / _PRODUCT for p in Path(__file__).parents if (p / _PRODUCT).exists())
    with zipfile.ZipFile(path) as archive:
        formats = master_formats(parse_master_xml(archive.read("knx_master.xml")))
    with in_english():
        bits, modes = S.bits(), S.hvac_modes()
    seen = 0
    for token, fmt in formats.items():
        if token.startswith("DPST-1-"):
            assert isinstance(fmt, BitFormat)
            texts = bits[int(token.split("-")[2])]
            assert [t.casefold() for t in texts] == [
                fmt.cleared.casefold(),
                fmt.set.casefold(),
            ]
            seen += 1
    assert seen > 20
    hvac = formats["DPST-20-102"]
    assert isinstance(hvac, EnumFormat)
    assert [t.casefold() for t in hvac.texts.values()] == [t.casefold() for t in modes]


@pytest.mark.parametrize("language", TRANSLATED)
def test_every_value_has_a_word_of_its_own(language: str) -> None:
    with in_english():
        subtypes = list(S.bits())
    with in_locale(language):
        for sub in subtypes:
            texts = [translated_value(1, sub, raw) for raw in (0, 1)]
            assert all(texts)
            assert len(set(texts)) == 2, (sub, texts)
        modes = [translated_value(20, 102, raw) for raw in range(5)]
        assert all(modes)
        assert len(set(modes)) == 5
        # With priority it is the same word.
        assert translated_forced_value(8, True) == translated_value(1, 8, 1)


def test_open_is_a_command_or_a_state() -> None:
    with in_locale("de"):
        assert translated_value(1, 9, 0) == "Öffnen"
        assert translated_value(1, 19, 1) == "Offen"


def test_everything_else_stays_english() -> None:
    assert translated_value(1, 1, 1) is None  # English itself
    with in_locale("de"):
        assert translated_value(1, 1, 1) == "Ein"
        with in_english():
            assert translated_value(1, 1, 1) is None
        assert translated_value(1, 99, 1) is None
        assert translated_value(20, 102, 9) is None
        assert translated_value(20, 1, 0) is None
        assert translated_value(20, None, 0) is None
        assert translated_forced_value(None, True) is None
        assert translated_forced_value(19, True) is None
