"""Desktop regional settings override individual parts of the locale tables."""

import datetime
import locale
import sys

import pytest

from xknxeditor.app import regional
from xknxeditor.app.local_time import date_time_text
from xknxeditor.prod.script.compat import runtime


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX locale directives")
@pytest.mark.parametrize(
    ("pattern", "expected"),
    [("%I.%M.%S %p", "29/02/24 08.05.03 pm"), ("%X", "29/02/24 20:05:03")],
)
def test_system_time_and_unsupported_directive_fallback(
    monkeypatch: pytest.MonkeyPatch, pattern: str, expected: str
) -> None:
    monkeypatch.setattr(runtime, "system_locale", lambda: "de-DE")
    monkeypatch.setattr(regional, "_system_has_locale", lambda: True)
    monkeypatch.setattr(regional, "_macos_formats", {})
    monkeypatch.setattr(locale, "getlocale", lambda *_: ("de_DE", "UTF-8"))
    settings = {locale.D_FMT: "%d/%m/%y", locale.T_FMT: pattern, locale.PM_STR: "pm"}
    monkeypatch.setattr(locale, "nl_langinfo", lambda key: settings.get(key, ""))
    monkeypatch.setattr(
        locale, "localeconv", lambda: {"decimal_point": ",", "thousands_sep": "'"}
    )
    regional._system_format.cache_clear()  # pyright: ignore[reportPrivateUsage]
    try:
        fmt = regional.regional_format()
    finally:
        regional._system_format.cache_clear()  # pyright: ignore[reportPrivateUsage]
    assert (fmt.decimal, fmt.group) == (",", "'")
    assert fmt.months[2] == "März"
    assert (
        date_time_text(
            datetime.datetime(2024, 2, 29, 20, 5, 3), seconds=True, regional=fmt
        )
        == expected
    )
