"""Started from the Finder, the macOS app has no LANG: language, region and formats come from the
system settings, as locales the C library has."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator

import pytest

from xknxeditor.app import regional
from xknxeditor.app.regional import apply_macos_locale, macos_locales

_INSTALLED = [
    f"{name}.UTF-8"
    for name in (
        "ca_ES", "de_AT", "de_CH", "de_DE", "en_GB", "en_US", "es_ES", "eu_ES",
        "fr_CH", "fr_FR", "sv_FI", "sv_SE", "zh_CN", "zh_TW",
    )
]  # fmt: skip
_NUMBERS = {"decimal": ",", "group": "."}
_TIMES = {"long_time": "h:mm:ss tt", "short_time": "h:mm tt", "am": "am", "pm": "pm"}


@pytest.mark.parametrize(
    ("language", "region", "lang", "lc_time"),
    [
        ("de-DE", "DE", "de_DE", None),
        ("de-AT", "AT", "de_AT", None),
        ("zh-Hant-TW", "TW", "zh_TW", None),
        # No locale for the pair: the language's own, and one of the region for its formats.
        ("en-DE", "DE", "en_US", "de_DE"),
        # Traditional Chinese has its own code page.
        ("zh-Hant-DE", "DE", "zh_TW", "de_DE"),
        ("zh-Hans-DE", "DE", "zh_CN", "de_DE"),
        # Several languages in the region: the one named like it, not the first one (Catalan).
        ("en-US", "ES", "en_US", "es_ES"),
        ("en-US", "CH", "en_US", "de_CH"),
        # No locale for the region: the language's formats.
        ("de-LU", "LU", "de_DE", None),
        ("sv", "", "sv_SE", None),
        # No locale for the language: only the region's formats.
        ("sq-AL", "DE", None, "de_DE"),
        ("sq-AL", "AL", None, None),
    ],
)
def test_locales_of_language_and_region(
    language: str, region: str, lang: str | None, lc_time: str | None
) -> None:
    expected = {"LANG": lang, "LC_TIME": lc_time}
    assert macos_locales(language, region, _INSTALLED) == {
        name: f"{value}.UTF-8" for name, value in expected.items() if value
    }


@pytest.fixture
def no_locale(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A Mac set to English and the region Luxembourg, and an environment without a locale."""
    for name in ("LANG", "LC_ALL", "LC_CTYPE", "LC_TIME", "LC_NUMERIC"):
        # Set first, so what the code under test sets is undone as well.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    settings = regional._MacSettings("en-US", "LU", _NUMBERS, _TIMES)
    monkeypatch.setattr(regional, "_macos_settings", lambda: settings)
    monkeypatch.setattr(regional, "_installed_locales", lambda: _INSTALLED)
    monkeypatch.setattr(regional, "_macos_region", "")
    monkeypatch.setattr(regional, "_macos_formats", {})
    regional.os_region.cache_clear()
    yield
    regional.os_region.cache_clear()


@pytest.mark.usefixtures("no_locale")
def test_a_region_without_a_locale_is_known() -> None:
    apply_macos_locale()
    assert os.environ["LANG"] == "en_US.UTF-8"
    assert regional.os_region() == "LU"


@pytest.mark.usefixtures("no_locale")
@pytest.mark.parametrize("name", ["LANG", "LC_ALL"])
def test_a_locale_in_the_environment_wins(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "nl_NL.UTF-8")
    before = dict(os.environ)
    apply_macos_locale()
    assert dict(os.environ) == before
    assert regional._macos_formats == {}


@pytest.mark.usefixtures("no_locale")
def test_the_c_library_keeps_the_decimal_point() -> None:
    apply_macos_locale()
    assert os.environ["LC_NUMERIC"] == "C"
    assert regional._macos_formats == _NUMBERS | _TIMES


@pytest.mark.usefixtures("no_locale")
def test_a_format_in_the_environment_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LC_TIME", "en_GB.UTF-8")
    monkeypatch.setenv("LC_NUMERIC", "fr_FR.UTF-8")
    apply_macos_locale()
    assert os.environ["LC_TIME"] == "en_GB.UTF-8"
    assert os.environ["LC_NUMERIC"] == "fr_FR.UTF-8"
    assert regional._macos_formats == {}


@pytest.mark.usefixtures("no_locale")
@pytest.mark.parametrize(
    ("ctype", "kept"),
    [("UTF-8", False), ("C.UTF-8", False), ("fr_FR.UTF-8", True)],
)
def test_a_character_set_alone_does_not_hide_the_language(
    monkeypatch: pytest.MonkeyPatch, ctype: str, kept: bool
) -> None:
    monkeypatch.setenv("LC_CTYPE", ctype)
    apply_macos_locale()
    assert os.environ.get("LC_CTYPE") == (ctype if kept else None)


@pytest.mark.usefixtures("no_locale")
def test_a_language_without_a_locale_keeps_utf8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Else the texts of the C library and the output of other programs are read as ASCII."""
    settings = regional._MacSettings("sq-AL", "DE", _NUMBERS, _TIMES)
    monkeypatch.setattr(regional, "_macos_settings", lambda: settings)
    apply_macos_locale()
    assert os.environ["LC_TIME"] == "de_DE.UTF-8"
    assert os.environ["LC_CTYPE"] == "UTF-8"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has its own formats")
def test_the_macs_formats_replace_those_of_the_c_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import locale

    monkeypatch.setattr(locale, "getlocale", lambda *_args: ("en_US", "UTF-8"))
    formats = _NUMBERS | _TIMES
    monkeypatch.setattr(regional, "_macos_formats", formats)
    system = regional._posix_format()
    assert system is not None
    assert {name: system[name] for name in formats} == formats


@pytest.mark.parametrize(
    ("icu", "pattern"),
    [
        ("HH:mm:ss", "HH:mm:ss"),
        ("h:mm:ss\u202fa", "h:mm:ss tt"),
        ("a h:mm:ss", "tt h:mm:ss"),
        ("HH.mm.ss", "HH.mm.ss"),
        # Taiwan ("in the morning") and Japan with 12 hours.
        ("Bh:mm:ss", "tth:mm:ss"),
        ("aK:mm:ss", "tth:mm:ss"),
        # A text has no token.
        ("HH 'h' mm", ""),
    ],
)
def test_time_patterns_of_the_mac(icu: str, pattern: str) -> None:
    assert regional._macos_time_pattern(icu) == pattern


@pytest.mark.skipif(sys.platform != "darwin", reason="reads the macOS settings")
def test_interface_region_and_scripts_follow_the_mac() -> None:
    code = """
import json
from xknxeditor.app.regional import apply_macos_locale, os_region, regional_format
apply_macos_locale()
from editor_gui.main import _detect_locale
from xknxeditor.prod.script.compat.runtime import system_locale
from xknxeditor.prod.script.vbscript import culture_for, run_script
language = _detect_locale()
number = run_script('y = CDbl("1,5")', {}, ["y"], culture=culture_for(None))["y"]
shown = regional_format()
print(json.dumps([language, os_region(), system_locale(), number, shown.decimal,
                  shown.group, shown.long_time, shown.pm, shown.months[2]]))
"""
    german = [",", ".", "HH:mm:ss", "PM"]
    expected: dict[tuple[str, str], list[object]] = {
        ("de-DE", "de_DE"): ["de", "DE", "de-DE", 1.5, *german, "März"],
        ("en-US", "en_DE"): ["en", "DE", "de-DE", 1.5, *german, "March"],
        # The preferred language counts, not the one of the region's formats.
        ("en-US", "de_DE"): ["en", "DE", "de-DE", 1.5, *german, "March"],
        # Languages the interface lacks: the texts are English, the fonts have no Arabic.
        ("vi-VN", "vi_DE"): ["en", "DE", "de-DE", 1.5, *german, "March"],
        ("ar-EG", "ar_EG"): [
            *("en", "EG", "en-US", 15.0),
            *(".", ",", "h:mm:ss tt", "PM", "March"),
        ],
        ("en-US", "en_US"): [
            *("en", "US", "en-US", 15.0),
            *(".", ",", "h:mm:ss tt", "PM", "March"),
        ],
    }

    def start(language: str, region: str, *shown: object) -> subprocess.Popen[str]:
        # The symbols of Arabic numbers, which the editor does not write.
        decimal, group = ("\u066b", "\u066c") if region == "ar_EG" else shown[4:6]
        symbols = f'{{0="{decimal}";1="{group}";10="{decimal}";17="{group}";}}'
        settings = {
            "-AppleLanguages": f"({language})",
            "-AppleLocale": region,
            # Else the formats chosen on this Mac would count.
            "-AppleICUNumberSymbols": symbols,
            "-AppleICUForce24HourTime": "<false/>",
            "-AppleICUForce12HourTime": "<false/>",
        }
        arguments = [text for setting in settings.items() for text in setting]
        return subprocess.Popen(
            [sys.executable, "-c", code, *arguments],
            stdout=subprocess.PIPE,
            text=True,
            env={"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin"},
        )

    # Side by side: each imports the whole editor.
    runs = {key: start(*key, *shown) for key, shown in expected.items()}
    outputs = {key: run.communicate(timeout=300)[0] for key, run in runs.items()}
    assert {
        key: json.loads(output.strip().splitlines()[-1])
        for key, output in outputs.items()
    } == expected
