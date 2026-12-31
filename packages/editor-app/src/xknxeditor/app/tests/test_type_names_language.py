"""The names of the data point types in the language of the user interface."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xknxeditor.app import dpt_formats, i18n
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import (
    TypeNames,
    cached_master_names,
    english_name,
    english_type_name,
    shown_master_names,
    translated_master_names,
    translated_name,
    type_label,
    type_name,
)
from xknxeditor.prod import MasterData, parse_master_xml

_PROJECT = (
    Path(__file__).parents[6]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


def _language(identifier: str, **texts: str) -> str:
    elements = "".join(
        f'<TranslationElement RefId="{ref.replace("_", "-")}">'
        f'<Translation AttributeName="Text" Text="{text}"/></TranslationElement>'
        for ref, text in texts.items()
    )
    return (
        f'<Language Identifier="{identifier}"><TranslationUnit RefId="MD-1">'
        f"{elements}</TranslationUnit></Language>"
    )


def _master(*languages: str) -> MasterData:
    """1.xxx with a subtype that has a translation and one without, and one without any name."""
    return parse_master_xml(
        f"""<KNX xmlns="http://knx.org/xml/project/23">
        <MasterData Id="MD-1" Version="308" Signature="">
          <DatapointTypes>
            <DatapointType Id="DPT-1" Number="1" Name="1.xxx" Text="1-bit" SizeInBit="1">
              <DatapointSubtypes>
                <DatapointSubtype Id="DPST-1-1" Number="1" Name="A" Text="switch"/>
                <DatapointSubtype Id="DPST-1-2" Number="2" Name="B" Text="boolean"/>
                <DatapointSubtype Id="DPST-1-3" Number="3" Name="C"/>
              </DatapointSubtypes>
            </DatapointType>
          </DatapointTypes>
          <Languages>{"".join(languages)}</Languages>
        </MasterData></KNX>""".encode()
    )


_GERMAN = _language(
    "de-DE", DPT_1="1-Bit", DPST_1_1="Schalten", DPST_1_2="", DPST_1_3="Freigeben"
)


def test_a_type_without_a_translation_keeps_its_english_name() -> None:
    names = translated_master_names(_master(_GERMAN), "de-DE")
    # The one without an English name is in no language: the same types can be chosen in all.
    assert names == {"DPT-1": "1-Bit", "DPST-1-1": "Schalten", "DPST-1-2": "boolean"}
    assert translated_name("DPST-1-1", names) == "Schalten"
    assert translated_name("DPST-1-2", names) is None
    assert translated_name("DPST-1-3", names) is None
    assert translated_name(None, names) is None
    assert english_name("DPST-1-1", names) == "switch"
    assert english_name("DPST-1-3", names) == ""
    assert type_name(dpt_from_token("DPT-1"), names) == "1-Bit"
    assert type_name(dpt_from_token("DPST-1-2"), names) == "Bool"
    assert type_name(dpt_from_token(None), names) == "Unknown"


@pytest.mark.parametrize("language", ["en-US", "fr-FR", "cs-CZ"])
def test_a_language_without_translations_is_english(language: str) -> None:
    # One the master data does not have, and one it has without the names of types.
    master = _master(_GERMAN, _language("cs-CZ", M_0001="KNX"))
    names = translated_master_names(master, language)
    assert names == cached_master_names(master)
    assert translated_name("DPST-1-1", names) is None
    assert english_name("DPST-1-1", names) == "switch"


def test_another_region_of_the_language_is_taken() -> None:
    master = _master(_language("de-AT", DPST_1_1="Schalter"))
    assert translated_master_names(master, "de-DE")["DPST-1-1"] == "Schalter"
    both = _master(_language("de-AT", DPST_1_1="Schalter"), _GERMAN)
    assert translated_master_names(both, "de-DE")["DPST-1-1"] == "Schalten"


def test_the_names_follow_the_language_and_are_read_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    master = _master(_GERMAN)
    read: list[object] = []
    real = dpt_formats.master_names

    def count(master: object) -> dict[str, str]:
        read.append(master)
        return real(master)

    monkeypatch.setattr(dpt_formats, "master_names", count)
    for _ in range(3):
        for locale, name in (("de", "Schalten"), ("en", "switch"), ("fr", "switch")):
            monkeypatch.setattr(i18n, "_current_locale", locale)
            names = shown_master_names(master)
            assert names["DPST-1-1"] == name
            assert shown_master_names(master) is names
            # What MCP checks a type with is in English in every language.
            assert cached_master_names(master)["DPST-1-1"] == "switch"
    assert len(read) == 4  # three languages, and English for MCP
    # New master data brings its own names.
    monkeypatch.setattr(i18n, "_current_locale", "de")
    newer = _master(_language("de-DE", DPST_1_1="Ein/Aus"))
    assert shown_master_names(newer)["DPST-1-1"] == "Ein/Aus"
    assert shown_master_names(None) == {}


def test_the_german_names_of_the_knx_master_data() -> None:
    with zipfile.ZipFile(_PROJECT) as archive:
        master = parse_master_xml(archive.read("knx_master.xml"))
    german = translated_master_names(master, "de-DE")
    english = cached_master_names(master)
    assert (german["DPT-1"], german["DPST-1-1"]) == ("1-Bit", "Schalten")
    assert english["DPST-1-1"] == "switch"
    assert german.keys() == english.keys()
    assert translated_master_names(master, "fr-FR") == english


# -- types xknx does not know --------------------------------------------------------------------


_UNKNOWN = {
    "DPT-20": "1-byte",
    "DPST-20-111": "fan mode",
    "DPST-232-601": "RGB value of a lamp",
    "DPST-1-2": "boolean",
}


@pytest.mark.parametrize(
    "names",
    [_UNKNOWN, TypeNames(_UNKNOWN, {"DPST-1-1": "Schalten"})],
    ids=["English", "without a translation"],
)
def test_a_type_xknx_does_not_know_has_the_name_of_the_master_data(
    names: dict[str, str],
) -> None:
    assert type_label("DPST-20-111", names) == "20.111 Fan Mode"
    assert type_label("DPST-232-601", names) == "232.601 RGB Value of a Lamp"
    assert type_label("DPT-20", names) == "20.xxx 1-byte"
    # One that xknx knows keeps its name.
    assert type_label("DPST-1-2", names) == "1.002 Bool"


def test_the_translation_of_a_type_xknx_does_not_know_goes_first() -> None:
    names = TypeNames(_UNKNOWN, {"DPST-20-111": "Lüfterbetriebsart"})
    assert type_label("DPST-20-111", names) == "20.111 Lüfterbetriebsart"
    assert type_label("DPST-232-601", names) == "232.601 RGB Value of a Lamp"
    dpt = dpt_from_token("DPST-20-111")
    assert type_name(dpt, names) == "Lüfterbetriebsart"
    assert english_type_name(dpt, names) == "Fan Mode"
    assert english_type_name(dpt_from_token("DPST-1-2"), names) == "Bool"


@pytest.mark.parametrize("names", [{}, {"DPST-1-1": "switch"}, TypeNames({}, {})])
def test_without_a_name_in_the_master_data_the_text_stays(
    names: dict[str, str],
) -> None:
    assert type_label("DPST-20-111", names) == "20.111 DPT 20.111"
    assert type_label("DPT-20", names) == "20.xxx DPT 20"
    assert type_label(None, names) == ""
    assert type_name(dpt_from_token(None), names) == "Unknown"


def test_every_type_of_the_knx_master_data_has_a_name() -> None:
    with zipfile.ZipFile(_PROJECT) as archive:
        master = parse_master_xml(archive.read("knx_master.xml"))
    for names in (
        cached_master_names(master),
        translated_master_names(master, "de-DE"),
        translated_master_names(master, "fr-FR"),
    ):
        unknown = [t for t in names if not dpt_from_token(t).known]
        assert "DPST-20-1" in unknown and "DPST-1-1" not in unknown
        made_up = {t: dpt_from_token(t).name for t in unknown}
        assert [t for t in unknown if type_label(t, names).endswith(made_up[t])] == []
