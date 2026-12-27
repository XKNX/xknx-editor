"""Number, date and time formats of the operating system's regional settings.

The separators, date and time patterns and month names are read from the operating system's
regional settings (including user changes); where they cannot be read, they come from fixed
tables for the regional locale. In the browser UI, and on a system without regional settings, they
come from the tables for the interface language. Date patterns use ``yyyy``/``yy`` (year), ``MMMM``/``MM``/``M``
(month) and ``dd``/``d`` (day); time patterns ``HH``/``H`` (hour, 24 h), ``hh``/``h`` (hour,
12 h), ``mm``/``m`` (minute), ``ss``/``s`` (second) and ``tt``/``t`` (AM/PM).
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

# Short date pattern per locale, else per language, when the system does not tell.
_SHORT_DATES = {
    "de": "dd.MM.yyyy",
    "en-US": "M/d/yyyy",
    "en-GB": "dd/MM/yyyy",
    "nl": "d-M-yyyy",
}
_EN_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
# strftime directives of a POSIX date format and their date pattern tokens.
_STRFTIME = {"%d": "dd", "%e": "d", "%m": "MM", "%Y": "yyyy", "%y": "yy", "%B": "MMMM"}
# strftime directives of a POSIX time format and their time pattern tokens.
_STRFTIME_TIME = {
    "%H": "HH", "%k": "H", "%I": "hh", "%l": "h", "%M": "mm", "%S": "ss", "%p": "tt",
    "%T": "HH:mm:ss", "%R": "HH:mm", "%r": "hh:mm:ss tt",
}  # fmt: skip
# The seconds of a time pattern: with their unit after them (``ss秒``, ``ss 's'``), else with the
# separator before them. Quoted texts are matched too, to be skipped.
_SECONDS = re.compile(
    r"[^\w']*s{1,2}\s*(?:[秒초]|'\s*[s秒초][^']*')|[^\w']?s{1,2}|(?P<text>'[^']*')"
)


@dataclass(frozen=True, slots=True)
class RegionalFormat:
    decimal: str = "."
    group: str = ","
    short_date: str = "yyyy-MM-dd"
    # Day and month name without the year, e.g. "d. MMMM".
    day_month: str = "MMMM d"
    months: tuple[str, ...] = field(default=_EN_MONTHS)
    # Time of day with and without the seconds.
    long_time: str = "HH:mm:ss"
    short_time: str = "HH:mm"
    am: str = "AM"
    pm: str = "PM"


def without_seconds(pattern: str) -> str:
    """A time pattern without its seconds: ``h:mm:ss tt`` -> ``h:mm tt``."""
    return _SECONDS.sub(lambda m: m["text"] or "", pattern)


def regional_format() -> RegionalFormat:
    """The regional format of the operating system; that of the interface language in the browser
    UI (the server's settings are not the user's) and where the system has no regional settings
    (the C or POSIX locale, e.g. in a container)."""
    # A browser session can only be active if the editor already loaded the web UI.
    web = sys.modules.get("editor_gui.web")

    if getattr(web, "active_hub", None) is not None or not _system_has_locale():
        from xknxeditor.app.i18n import get_locale

        return _language_format(get_locale())
    return _system_format()


@cache
def _system_has_locale() -> bool:
    """Whether the operating system has regional settings to read: always on Windows; on other
    systems a time locale other than C or POSIX."""
    if sys.platform == "win32":
        return True
    import locale

    try:
        name = locale.setlocale(locale.LC_TIME)
    except locale.Error:
        return False
    return name.split(".")[0] not in ("", "C", "POSIX")


@cache
def _language_format(language: str) -> RegionalFormat:
    """The regional format of the interface language ``language`` ("de"): its formats where the
    tables know them, else an ISO date and a 24-hour time."""
    tag = {"de": "de-DE", "en": "en-US", "nl": "nl-NL"}.get(language.split("-")[0])
    return _table_format(tag) if tag is not None else RegionalFormat()


@cache
def _system_format() -> RegionalFormat:
    table = _table_format()
    system = _windows_format() if sys.platform == "win32" else _posix_format()
    if system is None:
        return table
    return replace(
        table,
        **{key: value for key, value in system.items() if value},
    )


# Of the macOS settings, once :func:`apply_macos_locale` took the locale from them: the region, and
# the formats shown instead of the C library's (fields of :class:`RegionalFormat`).
_macos_region = ""
_macos_formats: dict[str, object] = {}


def apply_macos_locale() -> None:
    """Take language and region from the macOS settings: an app started from the Finder has no
    ``LANG``, which everything else reads (the interface language, regional formats, the numbers
    of manufacturer scripts). A ``LANG`` or ``LC_ALL`` in the environment wins.

    Must run before the locale is set, i.e. before the editor starts."""
    global _macos_region, _macos_formats
    if os.environ.get("LANG") or os.environ.get("LC_ALL"):
        return
    settings = _macos_settings()
    _macos_region = settings.region
    locales = macos_locales(settings.language, settings.region, _installed_locales())
    # The Terminal may give a character set alone ("UTF-8") when no locale fits the language
    # and region. It would hide the language, and is only needed without one.
    if "_" not in os.environ.get("LC_CTYPE", ""):
        os.environ.pop("LC_CTYPE", None)
        if "LANG" not in locales:
            os.environ["LC_CTYPE"] = "UTF-8"
    # Dear ImGui stores column widths with the C library's decimal separator: a comma would misread
    # the ones stored with a point. The separators shown come from the settings instead.
    locales["LC_NUMERIC"] = "C"
    # Formats chosen in the environment stay.
    _macos_formats = {
        **({} if os.environ.get("LC_NUMERIC") else settings.numbers),
        **({} if os.environ.get("LC_TIME") else settings.times),
    }
    for name, value in locales.items():
        if not os.environ.get(name):
            os.environ[name] = value


def macos_locales(
    language: str, region: str, installed: Collection[str]
) -> dict[str, str]:
    """The locale variables for a ``language`` ("en-DE") and ``region`` ("DE") of the macOS
    settings, of the ``installed`` locales only: one locale for both, else one of the language
    (``en_US.UTF-8``) and one of the region for its formats (``de_DE.UTF-8``)."""
    import locale

    code = language.split("-")[0].lower()

    def first(*names: str) -> str | None:
        return next((n for n in names if n in installed), None)

    both = f"{code}_{region}.UTF-8"
    # The language's main country, e.g. "sv" -> "sv_SE". Traditional Chinese ("zh-Hant") is no
    # language code of its own.
    main = "zh_TW" if "Hant" in language else locale.normalize(code).split(".")[0]
    lang = first(both, f"{main}.UTF-8")
    formats = first(
        both,
        f"{region.lower()}_{region}.UTF-8",
        *sorted(n for n in installed if n.endswith(f"_{region}.UTF-8")),
    )
    found = {"LANG": lang}
    if formats != lang:
        found["LC_TIME"] = formats
    return {name: value for name, value in found.items() if value}


@dataclass(frozen=True, slots=True)
class _MacSettings:
    language: str  # the preferred one, e.g. "en-DE"
    region: str  # e.g. "DE"
    # Fields of :class:`RegionalFormat`, including the user's own choice such as 12 or 24 hours.
    numbers: dict[str, str]
    times: dict[str, object]


def _macos_settings() -> _MacSettings:
    import importlib
    from typing import Any

    from xknxeditor.app.languages import supported

    # Only the classes: importing Foundation's Python wrapper takes half a second.
    objc: Any = importlib.import_module("objc")
    ns_locale = objc.lookUpClass("NSLocale")
    new_format = objc.lookUpClass("NSDateFormatter").alloc
    # Not currentLocale()'s language: that is limited to the languages the app bundle declares.
    languages = ns_locale.preferredLanguages()
    language = str(languages[0]) if languages else ""
    current = ns_locale.currentLocale()
    time = new_format().init()
    time.setDateStyle_(0)  # NSDateFormatterNoStyle
    time.setTimeStyle_(2)  # NSDateFormatterMediumStyle: with the seconds
    long_time = _macos_time_pattern(str(time.dateFormat()))
    # The names in the interface language: the fonts lack the characters of others.
    names = new_format().init()
    names.setLocale_(ns_locale.localeWithLocaleIdentifier_(supported(language)))
    return _MacSettings(
        language,
        str(current.regionCode() or ""),
        {
            "decimal": _latin_separator(str(current.decimalSeparator())),
            "group": _latin_separator(str(current.groupingSeparator())),
        },
        {
            "long_time": long_time,
            "short_time": without_seconds(long_time),
            "am": str(names.AMSymbol()),
            "pm": str(names.PMSymbol()),
            "months": tuple(str(month) for month in names.monthSymbols()),
        },
    )


def _latin_separator(separator: str) -> str:
    """The separator for the Latin digits the editor writes, for one of Arabic or N'Ko digits."""
    return {"\u066b": ".", "\u066c": ",", "\u060c": ",", "\u2e41": ","}.get(
        separator, separator
    )


def _macos_time_pattern(icu: str) -> str:
    """A time pattern of macOS as ours ("h:mm:ss a" -> "h:mm:ss tt"), or "" when it has a text."""
    pattern = re.sub(r"\s", " ", icu).replace("K", "h").replace("k", "H")
    pattern = re.sub("[aB]", "tt", pattern)
    return pattern if re.fullmatch(r"[Hhmst:. ]+", pattern) else ""


def _installed_locales() -> list[str]:
    """The UTF-8 locales of the C library on macOS."""
    return [path.name for path in Path("/usr/share/locale").glob("*_*.UTF-8")]


def os_locale_name() -> str:
    """The name of the user's locale on Windows ("pl-PL", "zh-Hans-CN"), "" on other systems and
    when Windows gives none. ``locale.getlocale`` gives only some Windows languages as a code and
    names others in English ("Polish_Poland")."""
    if sys.platform != "win32":
        return ""
    import ctypes

    # A locale name has at most 85 characters including the end.
    buffer = ctypes.create_unicode_buffer(85)
    found = ctypes.windll.kernel32.GetLocaleInfoEx(None, _LOCALE_SNAME, buffer, 85)
    return buffer.value if found else ""


@cache
def os_region() -> str:
    """The country of the operating system's regional settings as an ISO 3166 code ("DE"), or ""
    when it cannot be read."""
    if _macos_region:
        return _macos_region
    if sys.platform == "win32":
        import ctypes

        buffer = ctypes.create_unicode_buffer(16)
        found = ctypes.windll.kernel32.GetLocaleInfoEx(
            None, _LOCALE_SISO3166CTRYNAME, buffer, 16
        )
        return buffer.value.upper() if found else ""
    import locale

    try:
        name = locale.getlocale(locale.LC_TIME)[0]
    except ValueError:  # a locale Python does not know
        name = None
    name = name or os.environ.get("LANG", "")
    parts = name.split(".")[0].replace("-", "_").split("_")
    return parts[1].upper() if len(parts) > 1 and len(parts[1]) == 2 else ""


def _table_format(locale: str | None = None) -> RegionalFormat:
    """The tables' regional format of ``locale`` ("de-DE"; None: the system locale)."""
    from xknxeditor.prod.script.compat.runtime import (
        date_names,
        number_separators,
        system_locale,
        time_pattern,
    )

    locale = locale or system_locale()
    decimal, group = number_separators(locale)
    short_date = _SHORT_DATES.get(locale) or _SHORT_DATES.get(
        locale.split("-")[0], RegionalFormat.short_date
    )
    long_date, months = date_names(locale)
    day_month = re.sub(r"dddd,?\s*|,?\s*yyyy", "", long_date).strip()
    long_time = time_pattern(locale)
    return RegionalFormat(
        decimal,
        group,
        short_date,
        day_month,
        tuple(months),
        long_time,
        without_seconds(long_time),
    )


def _windows_format() -> dict[str, object] | None:
    if sys.platform != "win32":
        return None
    import ctypes

    get_locale_info = ctypes.windll.kernel32.GetLocaleInfoEx

    def info(kind: int) -> str:
        buffer = ctypes.create_unicode_buffer(128)
        # A null locale name is the user's default locale with the user's own changes.
        return buffer.value if get_locale_info(None, kind, buffer, 128) else ""

    months = tuple(info(_LOCALE_SMONTHNAME1 + i) for i in range(12))
    return {
        "decimal": info(_LOCALE_SDECIMAL),
        "group": info(_LOCALE_STHOUSAND),
        "short_date": info(_LOCALE_SSHORTDATE),
        "day_month": info(_LOCALE_SMONTHDAY),
        "months": months if all(months) else None,
        "long_time": info(_LOCALE_STIMEFORMAT),
        "short_time": info(_LOCALE_SSHORTTIME),
        "am": info(_LOCALE_S1159),
        "pm": info(_LOCALE_S2359),
    }


def _from_strftime(text: str, tokens: dict[str, str]) -> str:
    """The strftime format ``text`` as a pattern of ours, its words quoted (``%H h`` ->
    ``HH' h'``); "" when a directive has no token, so that the table's pattern is kept."""
    pattern = ""
    for part in re.findall(r"%.?|[^%]+", text):
        if part.startswith("%"):
            if part not in tokens:
                return ""
            pattern += tokens[part]
        elif re.search("[A-Za-z]", part):
            pattern += "'" + part.replace("'", "") + "'"
        else:
            pattern += part
    return pattern


def _posix_format() -> dict[str, object] | None:
    if sys.platform == "win32":
        return None
    import locale

    try:
        if locale.getlocale(locale.LC_TIME)[0] is None:
            return None
        conventions = locale.localeconv()
        date_format = locale.nl_langinfo(locale.D_FMT)
        time_format = locale.nl_langinfo(locale.T_FMT)
        am, pm = locale.nl_langinfo(locale.AM_STR), locale.nl_langinfo(locale.PM_STR)
        months = tuple(
            locale.nl_langinfo(getattr(locale, f"MON_{i}")) for i in range(1, 13)
        )
    except (AttributeError, ValueError, locale.Error):
        return None
    long_time = _from_strftime(time_format, _STRFTIME_TIME)
    return {
        "decimal": _latin_separator(str(conventions["decimal_point"])),
        "group": _latin_separator(str(conventions["thousands_sep"])),
        "short_date": _from_strftime(date_format, _STRFTIME),
        "long_time": long_time,
        "short_time": without_seconds(long_time),
        # A 24-hour locale has no AM/PM texts; the table's are kept for a 12-hour pattern.
        "am": am,
        "pm": pm,
        "months": months if all(months) else None,
        **_macos_formats,
    }


# GetLocaleInfoEx information types.
_LOCALE_SDECIMAL = 0x0E
_LOCALE_STHOUSAND = 0x0F
_LOCALE_SSHORTDATE = 0x1F
_LOCALE_SMONTHNAME1 = 0x38
_LOCALE_SMONTHDAY = 0x78
_LOCALE_SSHORTTIME = 0x79
_LOCALE_STIMEFORMAT = 0x1003
_LOCALE_S1159 = 0x28
_LOCALE_S2359 = 0x29
_LOCALE_SISO3166CTRYNAME = 0x5A
_LOCALE_SNAME = 0x5C
