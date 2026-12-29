"""The values of the common data point types in the language of the user interface."""

from __future__ import annotations

from xknxeditor.app.i18n import shown_locale
from xknxeditor.app.value_texts.messages import S

# By language, then by main type, subtype and value.
_tables: dict[str, dict[tuple[int, int, int], str]] = {}


def _table() -> dict[tuple[int, int, int], str]:
    table = {
        (1, sub, raw): text
        for sub, texts in S.bits().items()
        for raw, text in enumerate(texts)
    }
    table.update(((20, 102, raw), text) for raw, text in enumerate(S.hvac_modes()))
    return table


def translated_value(main: int, sub: int | None, raw: int) -> str | None:
    """The word for the value ``raw`` of a type of main type 1 or of 20.102. None in English,
    which the master data has itself, and for any other type or value: those stay in English."""
    locale = shown_locale()
    if locale == "en":
        return None
    table = _tables.get(locale)
    if table is None:
        table = _tables[locale] = _table()
    if main == 1 and sub is None:
        sub = 2  # only the main type: true or false
    return None if sub is None else table.get((main, sub, raw))


def translated_forced_value(sub: int | None, on: bool) -> str | None:
    """:func:`translated_value` for the value bit of a type with priority: 2.001 to 2.012 are
    1.001 to 1.012 with priority."""
    if sub is None or not 1 <= sub <= 12:
        return None
    return translated_value(1, sub, int(on))
