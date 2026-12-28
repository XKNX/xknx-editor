"""The regional settings of Windows, macOS and Linux, replaced by those of the test: also missing
and strange ones give a format every value can be shown in."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import ctypes
import datetime
import importlib
import locale
import sys
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app import local_time, regional
from xknxeditor.app.local_time import (
    date_text,
    date_time_text,
    parse_stamp,
    recent_text,
    stamp_text,
    time_text,
)
from xknxeditor.app.regional import RegionalFormat, without_seconds
from xknxeditor.prod.script.compat import runtime

EVENING = datetime.datetime(2024, 2, 29, 20, 5, 3)


@pytest.fixture(autouse=True)
def _system(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No setting of this computer: an English system without settings of its own."""

    def forget() -> None:
        regional._system_format.cache_clear()
        regional._system_has_locale.cache_clear()
        regional.os_region.cache_clear()

    monkeypatch.setattr(runtime, "system_locale", lambda: "en-US")
    monkeypatch.setattr(regional, "_macos_formats", {})
    monkeypatch.setattr(regional, "_macos_region", "")
    forget()
    yield
    monkeypatch.undo()
    forget()


# --- Linux and the C library of macOS --------------------------------------

_NL_ITEMS = {
    "D_FMT": 1, "T_FMT": 2, "AM_STR": 3, "PM_STR": 4,
    **{f"MON_{month}": 10 + month for month in range(1, 13)},
}  # fmt: skip


@pytest.fixture
def posix(monkeypatch: pytest.MonkeyPatch) -> Callable[..., RegionalFormat]:
    """The format of a system whose C library has these settings, on every platform."""

    def settings(
        date: str = "%d.%m.%Y",
        clock: str = "%H:%M:%S",
        *,
        decimal: str = ",",
        group: str = ".",
        **items: str,
    ) -> RegionalFormat:
        texts = {_NL_ITEMS["D_FMT"]: date, _NL_ITEMS["T_FMT"]: clock}
        texts |= {_NL_ITEMS[name]: text for name, text in items.items()}
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(locale, "getlocale", lambda *_: ("xx_XX", "UTF-8"))
        for name, number in _NL_ITEMS.items():
            monkeypatch.setattr(locale, name, number, raising=False)
        monkeypatch.setattr(
            locale, "nl_langinfo", lambda key: texts.get(key, ""), raising=False
        )
        monkeypatch.setattr(
            locale,
            "localeconv",
            lambda: {"decimal_point": decimal, "thousands_sep": group},
        )
        regional._system_format.cache_clear()
        return regional._system_format()

    return settings


@pytest.mark.parametrize(
    ("pattern", "long", "short"),
    [
        ("%H:%M:%S", "20:05:03", "20:05"),
        ("%T", "20:05:03", "20:05"),
        ("%R", "20:05", "20:05"),
        ("%r", "08:05:03 pm", "08:05 pm"),
        ("%l:%M:%S %p", "8:05:03 pm", "8:05 pm"),
        ("%k.%M.%S", "20.05.03", "20.05"),
        # Japan, China and Korea: the unit follows each number.
        ("%H時%M分%S秒", "20時05分03秒", "20時05分"),
        ("%H时%M分%S秒", "20时05分03秒", "20时05分"),
        ("%H시 %M분 %S초", "20시 05분 03초", "20시 05분"),
        # French Canada: letters that are no tokens.
        ("%H h %M min %S s", "20 h 05 min 03 s", "20 h 05 min"),
        # Directives without a token, and none at all: the table's pattern.
        ("%OH:%OM:%OS", "8:05:03 pm", "8:05 pm"),
        ("%H:%M:%S %Z", "8:05:03 pm", "8:05 pm"),
        ("%", "8:05:03 pm", "8:05 pm"),
        ("", "8:05:03 pm", "8:05 pm"),
    ],
)
def test_times_of_the_c_library(
    posix: Callable[..., RegionalFormat], pattern: str, long: str, short: str
) -> None:
    shown = posix(clock=pattern, AM_STR="am", PM_STR="pm")
    assert time_text(EVENING, regional=shown) == long
    assert time_text(EVENING, seconds=False, regional=shown) == short


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("%d.%m.%Y", "29.02.2024"),
        ("%e/%m/%y", "29/02/24"),
        ("%Y年%m月%d日", "2024年02月29日"),
        ("%d de %B de %Y", "29 de February de 2024"),
        # Directives without a token: the table's pattern.
        ("%Oy/%Om/%Od", "2/29/2024"),
        ("%-d.%-m.%Y", "2/29/2024"),
        ("%a, %d.%m.%Y", "2/29/2024"),
        ("", "2/29/2024"),
    ],
)
def test_dates_of_the_c_library(
    posix: Callable[..., RegionalFormat], pattern: str, expected: str
) -> None:
    assert date_text(EVENING, posix(date=pattern)) == expected


def test_separators_of_the_c_library(posix: Callable[..., RegionalFormat]) -> None:
    def separators(decimal: str, group: str) -> tuple[str, str]:
        shown = posix(decimal=decimal, group=group)
        return shown.decimal, shown.group

    assert separators(",", "\xa0") == (",", "\xa0")
    # Missing ones come from the table.
    assert separators("", "") == (".", ",")
    # The editor writes Latin digits, so it takes their separators too.
    assert separators("\u066b", "\u066c") == (".", ",")


def test_month_names_of_the_c_library(posix: Callable[..., RegionalFormat]) -> None:
    names = {f"MON_{month}": f"m{month}" for month in range(1, 13)}
    assert posix(**names).months == tuple(names.values())
    # One is missing: all are taken from the table.
    assert posix(**names | {"MON_7": ""}).months == RegionalFormat().months


def _raise(error: Exception) -> Callable[..., Any]:
    def call(*_args: object) -> Any:
        raise error

    return call


@pytest.mark.parametrize(
    ("name", "replacement"),
    [
        ("getlocale", lambda *_: (None, None)),
        # A locale somebody made: Python knows no language and character set for it.
        ("getlocale", _raise(ValueError("unknown locale"))),
        ("nl_langinfo", _raise(ValueError("unsupported"))),
        ("localeconv", _raise(locale.Error("unsupported"))),
        ("nl_langinfo", None),
    ],
)
def test_a_c_library_that_does_not_tell(
    posix: Callable[..., RegionalFormat],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    replacement: Any,
) -> None:
    posix()
    if replacement is None:
        monkeypatch.delattr(locale, name)
    else:
        monkeypatch.setattr(locale, name, replacement)
    regional._system_format.cache_clear()
    shown = regional._system_format()
    assert date_time_text(EVENING, regional=shown) == "2/29/2024 8:05 PM"


def test_a_locale_that_cannot_be_read_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(locale, "setlocale", _raise(locale.Error("unsupported")))
    assert regional._system_has_locale() is False


@pytest.mark.parametrize(
    ("found", "lang", "region"),
    [
        (("de_AT", "UTF-8"), "", "AT"),
        (("de", "UTF-8"), "", ""),
        ((None, None), "nl_BE.UTF-8", "BE"),
        ((None, None), "C.UTF-8", ""),
        ((None, None), "", ""),
        (None, "sv_SE.UTF-8", "SE"),
        (None, "", ""),
    ],
)
def test_the_region_of_the_c_library(
    monkeypatch: pytest.MonkeyPatch,
    found: tuple[str | None, str | None] | None,
    lang: str,
    region: str,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("LANG", lang)
    unknown = _raise(ValueError("unknown locale"))
    monkeypatch.setattr(locale, "getlocale", lambda *_: found if found else unknown())
    assert regional.os_region() == region


# --- Windows ---------------------------------------------------------------


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[int, str]], None]:
    """A Windows whose settings are these texts, by the number of the setting."""

    def settings(texts: dict[int, str]) -> None:
        def info(name: object, kind: int, buffer: Any, size: int) -> int:
            assert name is None  # the user's own settings
            text = texts.get(kind)
            if text is None:
                return 0
            assert len(text) < size
            buffer.value = text
            return len(text) + 1

        monkeypatch.setattr(sys, "platform", "win32")
        kernel32 = SimpleNamespace(GetLocaleInfoEx=info)
        monkeypatch.setattr(
            ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False
        )

    return settings


_SWISS = {
    regional._LOCALE_SDECIMAL: ".",
    regional._LOCALE_STHOUSAND: "\u2019",
    regional._LOCALE_SSHORTDATE: "ddd d.M.yy",
    regional._LOCALE_SMONTHDAY: "d. MMMM",
    regional._LOCALE_SSHORTTIME: "HH'h'mm",
    regional._LOCALE_STIMEFORMAT: "HH'h'mm:ss",
    regional._LOCALE_S1159: "vorm.",
    regional._LOCALE_S2359: "nachm.",
    regional._LOCALE_SISO3166CTRYNAME: "ch",
    **{regional._LOCALE_SMONTHNAME1 + i: f"Monat {i + 1}" for i in range(12)},
}


def test_the_settings_of_windows(windows: Callable[[dict[int, str]], None]) -> None:
    windows(_SWISS)
    assert regional._system_has_locale() is True
    shown = regional._system_format()
    assert (shown.decimal, shown.group) == (".", "\u2019")
    assert (shown.am, shown.pm) == ("vorm.", "nachm.")
    assert shown.day_month == "d. MMMM"
    assert shown.months[11] == "Monat 12"
    assert date_time_text(EVENING, regional=shown).strip() == "29.2.24 20h05"
    assert time_text(EVENING, regional=shown) == "20h05:03"
    assert regional.os_region() == "CH"


def test_settings_windows_does_not_have(
    windows: Callable[[dict[int, str]], None],
) -> None:
    windows({})
    shown = regional._system_format()
    assert date_time_text(EVENING, seconds=True, regional=shown) == (
        "2/29/2024 8:05:03 PM"
    )
    assert (shown.decimal, shown.months) == (".", RegionalFormat().months)
    assert regional.os_region() == ""


def test_a_month_windows_does_not_name(
    windows: Callable[[dict[int, str]], None],
) -> None:
    windows({**_SWISS, regional._LOCALE_SMONTHNAME1 + 4: ""})
    assert regional._system_format().months == RegionalFormat().months


def test_the_settings_of_another_system_are_not_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert regional._windows_format() is None
    monkeypatch.setattr(sys, "platform", "win32")
    assert regional._posix_format() is None


@pytest.mark.parametrize(
    ("number", "code"),
    [
        (0x0415, "pl_PL"),
        (0x0414, "nb_NO"),
        (0x0804, "zh_CN"),
        # ctypes reads 32 bits; the language number is 16 bits.
        (0x7FFF0415, "pl_PL"),
        (0x9999, ""),
    ],
)
def test_the_display_language_of_windows(
    monkeypatch: pytest.MonkeyPatch, number: int, code: str
) -> None:
    def language() -> int:
        return number

    monkeypatch.setattr(sys, "platform", "win32")
    kernel32 = SimpleNamespace(GetUserDefaultUILanguage=language)
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False
    )
    assert regional.os_language() == code


def test_another_system_has_no_display_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def asked() -> int:
        raise AssertionError("Windows was asked")

    kernel32 = SimpleNamespace(GetUserDefaultUILanguage=asked)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False
    )
    assert regional.os_language() == ""


# --- macOS -----------------------------------------------------------------


def _mac(
    monkeypatch: pytest.MonkeyPatch,
    *,
    languages: list[str],
    region: str | None,
    clock: str,
    decimal: str = ",",
    group: str = ".",
) -> None:
    class Locale:
        @staticmethod
        def preferredLanguages() -> list[str]:
            return languages

        @staticmethod
        def currentLocale() -> Any:
            return SimpleNamespace(
                regionCode=lambda: region,
                decimalSeparator=lambda: decimal,
                groupingSeparator=lambda: group,
            )

        @staticmethod
        def localeWithLocaleIdentifier_(identifier: str) -> str:
            return identifier

    class Formatter:
        language = ""

        @classmethod
        def alloc(cls) -> Formatter:
            return cls()

        def init(self) -> Formatter:
            return self

        def setDateStyle_(self, _style: int) -> None: ...
        def setTimeStyle_(self, _style: int) -> None: ...

        def setLocale_(self, language: str) -> None:
            self.language = language

        def dateFormat(self) -> str:
            return clock

        def AMSymbol(self) -> str:
            return f"am-{self.language}"

        def PMSymbol(self) -> str:
            return f"pm-{self.language}"

        def monthSymbols(self) -> list[str]:
            return [f"{month}-{self.language}" for month in range(1, 13)]

    classes = {"NSLocale": Locale, "NSDateFormatter": Formatter}
    objc = SimpleNamespace(lookUpClass=classes.__getitem__)
    monkeypatch.setattr(importlib, "import_module", lambda _name: objc)


def test_the_settings_of_a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    _mac(monkeypatch, languages=["de-AT", "en"], region="AT", clock="h:mm:ss\u202fa")
    found = regional._macos_settings()
    assert (found.language, found.region) == ("de-AT", "AT")
    assert found.numbers == {"decimal": ",", "group": "."}
    assert (found.times["long_time"], found.times["short_time"]) == (
        "h:mm:ss tt",
        "h:mm tt",
    )
    assert found.times["pm"] == "pm-de"
    assert found.times["months"] == tuple(f"{month}-de" for month in range(1, 13))


def test_a_mac_without_a_language_and_region(monkeypatch: pytest.MonkeyPatch) -> None:
    _mac(
        monkeypatch,
        languages=[],
        region=None,
        clock="HH 'Uhr' mm",
        decimal="\u066b",
        group="\u066c",
    )
    found = regional._macos_settings()
    assert (found.language, found.region) == ("", "")
    assert found.numbers == {"decimal": ".", "group": ","}
    # A pattern with a text is not used, so the one of the C library stays.
    assert (found.times["long_time"], found.times["short_time"]) == ("", "")


# --- Time patterns ---------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "short"),
    [
        ("HH'h'mm'm'ss's'", "HH'h'mm'm'"),
        ("HH 'h' mm 'min' ss 's'", "HH 'h' mm 'min'"),
        ("H:mm:ss 'ч.'", "H:mm 'ч.'"),
        ("HH:mm:ss 'Uhr'", "HH:mm 'Uhr'"),
        ("HH'hrs'mm:ss", "HH'hrs'mm"),
        ("tth:mm:ss", "tth:mm"),
        ("HH時mm分ss秒", "HH時mm分"),
        ("", ""),
        ("'", "'"),
    ],
)
def test_a_pattern_without_its_seconds(pattern: str, short: str) -> None:
    assert without_seconds(pattern) == short


@pytest.mark.parametrize("pattern", ["", "'", "HH'", "ss", "\\1", "%H", "tttt", "HHH"])
def test_a_strange_time_pattern_raises_nothing(pattern: str) -> None:
    shown = RegionalFormat(long_time=pattern, short_time=pattern, am="", pm="")
    for moment in (EVENING, datetime.time(0, 0), datetime.time(23, 59, 59, 999_999)):
        for millis in (False, True):
            assert isinstance(time_text(moment, millis=millis, regional=shown), str)


# --- The days the clock changes --------------------------------------------


@pytest.fixture
def berlin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    if not hasattr(time, "tzset"):
        pytest.skip("the time zone of a process cannot be set on Windows")
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "Europe/Berlin")
        time.tzset()
        yield
    time.tzset()


_GERMAN = RegionalFormat(short_date="dd.MM.yyyy")


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        # From 02:00 to 03:00 in spring, from 03:00 back to 02:00 in autumn.
        ("2026-03-29T00:59:59Z", "29.03.2026 01:59:59"),
        ("2026-03-29T01:00:00Z", "29.03.2026 03:00:00"),
        ("2026-10-25T00:30:00Z", "25.10.2026 02:30:00"),
        ("2026-10-25T01:30:00Z", "25.10.2026 02:30:00"),
        ("2026-10-25T02:00:00Z", "25.10.2026 03:00:00"),
        # The local day is another one than in UTC.
        ("2028-02-28T23:30:00Z", "29.02.2028 00:30:00"),
        ("2028-02-29T23:30:00Z", "01.03.2028 00:30:00"),
    ],
)
def test_a_stored_time_on_the_days_the_clock_changes(stored: str, shown: str) -> None:
    assert stamp_text(stored, seconds=True, regional=_GERMAN) == shown


@pytest.mark.usefixtures("berlin")
def test_today_is_the_local_day() -> None:
    late = parse_stamp("2026-03-28T23:30:00Z")
    now = parse_stamp("2026-03-29T21:59:00Z")
    after = parse_stamp("2026-03-29T22:00:00Z")
    assert late and now and after
    assert recent_text(late, now, regional=_GERMAN) == "00:30:00"
    assert recent_text(late, after, regional=_GERMAN) == "29.03.2026 00:30:00"
    assert local_time.local(late).date() == datetime.date(2026, 3, 29)
