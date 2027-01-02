"""What is shown can be entered again and gives the same value, in every regional setting."""

from __future__ import annotations

import datetime
import math
from dataclasses import replace

import pytest

from editor_gui.widgets.value_pickers import parse_date
from xknxeditor.app.float_format import format_float, parse_float
from xknxeditor.app.local_time import format_date
from xknxeditor.app.regional import RegionalFormat

_EN = RegionalFormat().months
_DE = tuple(
    [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ]
)
_FR = tuple(
    [
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ]
)
# Numbered names: one is the start of another, and they are no words of their own.
_JA = tuple(f"{month}月" for month in range(1, 13))
_VI = tuple(f"tháng {month}" for month in range(1, 13))

# Decimal and group separator as the systems have them.
_SEPARATORS = [
    (".", ","),
    (",", "."),
    (",", " "),
    (",", "\xa0"),
    (",", "\u202f"),
    (".", "\u2019"),
    (".", "'"),
    # Settings nobody should choose.
    (",", ","),
    (",", ""),
]

# --- Numbers ---------------------------------------------------------------


@pytest.mark.parametrize(("decimal", "group"), _SEPARATORS)
@pytest.mark.parametrize(
    "value",
    ["0", "1", "-1", "0.5", "-0.25", "1234.5", "-1234567.875", "1E+15", "1E-05",
     "-2.5E-07", "3.40282346638529E+38", "1.79769313486231E+308"],
)  # fmt: skip
def test_a_number_entered_as_shown_is_the_same(
    decimal: str, group: str, value: str
) -> None:
    shown = format_float(value, decimal=decimal)
    assert parse_float(shown, decimal=decimal, group=group) == value


def _grouped(value: str, decimal: str, group: str) -> str:
    whole, _, fraction = value.partition(".")
    text = f"{int(whole):,}".replace(",", group)
    return text + (decimal + fraction if fraction else "")


@pytest.mark.parametrize(("decimal", "group"), _SEPARATORS[:7])
@pytest.mark.parametrize("value", ["1234.5", "-1234567.25"])
def test_thousands_separators_are_accepted(
    decimal: str, group: str, value: str
) -> None:
    text = _grouped(value, decimal, group)
    assert parse_float(text, decimal=decimal, group=group) == value


@pytest.mark.parametrize(("decimal", "group"), _SEPARATORS[2:7])
@pytest.mark.parametrize("value", ["1234", "-1234567"])
def test_a_whole_number_with_thousands_separators(
    decimal: str, group: str, value: str
) -> None:
    text = _grouped(value, decimal, group)
    assert parse_float(text, decimal=decimal, group=group) == value


def test_the_apostrophe_of_the_keyboard_groups_like_the_typographic_one() -> None:
    assert parse_float("1'234.5", decimal=".", group="\u2019") == "1234.5"
    assert parse_float("1\u2019234", decimal=".", group="'") == "1234"


@pytest.mark.parametrize("text", ["1_5", "1_000,5", "1'234", "1,2,3", "--1", "inf"])
def test_a_text_that_is_no_number(text: str) -> None:
    assert parse_float(text, decimal=",", group=".") is None


@pytest.mark.parametrize(
    ("decimal", "group", "text"),
    [
        # The separators of another language.
        (",", ".", "1,000.5"),
        (".", ",", "1.000,5"),
        (".", "'", "1,000.5"),
        (".", "\u2019", "1.000,5"),
        # Nothing is grouped behind the decimal separator, wherever the group separator stands.
        (",", ".", "-1,000,000.5"),
        (",", ".", "1.000,5."),
        (",", ".", "1,5E1.0"),
        (".", ",", ".5,0"),
        # More than one decimal separator.
        (",", ".", "1,5,5"),
        (",", ".", "1.000,5,5"),
        (".", ",", "1.5.5"),
        (".", ",", "1,000.5.5"),
        (".", "'", "1'000.5.5"),
        (",", ",", "1,000,5"),
    ],
)
def test_a_separator_behind_the_decimal_one_makes_it_no_number(
    decimal: str, group: str, text: str
) -> None:
    assert parse_float(text, decimal=decimal, group=group) is None


@pytest.mark.parametrize(
    ("decimal", "group", "text", "value"),
    [
        # A single separator is the decimal one.
        (",", ".", "1.234", "1.234"),
        (".", ",", "1,234", "1.234"),
        (".", "'", "1,234", "1.234"),
        # Spaces and apostrophes that group are ignored wherever they stand.
        (",", " ", "1 000,000 5", "1000.0005"),
        (",", "\u202f", "1\u202f000,5", "1000.5"),
        (".", "'", "1'000.000'5", "1000.0005"),
        (".", "\u2019", "1'000.5", "1000.5"),
    ],
)
def test_the_other_separators_are_read_as_before(
    decimal: str, group: str, text: str, value: str
) -> None:
    assert parse_float(text, decimal=decimal, group=group) == value


def test_the_limits_are_values_that_can_be_entered() -> None:
    limits = {"minimum": -670760.96, "maximum": 670760.96}
    german = {"decimal": ",", "group": "."}
    assert parse_float("-670.760,96", **limits, **german) == "-670760.96"
    assert parse_float("670.760,97", **limits, **german) == "670760.96"


# --- Dates -----------------------------------------------------------------

# Short dates of Windows, macOS and Linux.
_SHORT_DATES = [
    "dd.MM.yyyy", "d.M.yyyy", "dd.MM.yy", "M/d/yyyy", "dd/MM/yyyy", "d/MM/yy",
    "yyyy-MM-dd", "yyyy/M/d", "d-M-yyyy", "d. M. yyyy", "yyyy. MM. dd.", "dd.MM.yyyy.",
    "dd-MMM-yy", "d MMM yyyy", "dd MMMM yyyy", "MMMM d, yyyy", "d.MM.yyyy '\u0433.'",
    "yyyy'年'M'月'd'日'", "yyyy年M月d日", "ddd, dd.MM.yyyy", "ddd dddd d.M.yyyy", "dddd, d. MMMM yyyy",
    "d 'de' MMMM 'de' yyyy", "dd.MM.yyyy\xa0", "d.\xa0M.\xa0yyyy",
]  # fmt: skip
_DAYS = [
    # The clock changes on the last Sundays of March and October.
    *("2026-03-29", "2026-10-25", "2024-02-29", "2028-02-29"),
    *("2026-01-01", "2026-12-31", "2000-02-29", "1999-06-07", "2089-07-06"),
]


@pytest.mark.parametrize("months", [_EN, _DE, _FR, _JA, _VI])
@pytest.mark.parametrize("pattern", _SHORT_DATES)
def test_a_date_entered_as_shown_is_the_same(
    pattern: str, months: tuple[str, ...]
) -> None:
    regional = RegionalFormat(short_date=pattern, months=months)
    first = datetime.date(2027, 1, 1)
    every_month = [first.replace(month=month).isoformat() for month in range(1, 13)]
    for day in [*_DAYS, *every_month]:
        shown = format_date(day, True, regional)
        assert parse_date(shown, True, day, regional) == day, shown


@pytest.mark.parametrize("months", [_EN, _DE, _FR, _JA, _VI])
@pytest.mark.parametrize(
    "pattern", ["d. MMMM", "MMMM d", "d MMMM", "M月d日", "d 'de' MMMM", "MMM d"]
)
def test_a_day_without_its_year_keeps_the_year(
    pattern: str, months: tuple[str, ...]
) -> None:
    regional = RegionalFormat(day_month=pattern, months=months)
    for day in _DAYS:
        shown = format_date(day, False, regional)
        assert str(int(day[:4])) not in shown
        assert parse_date(shown, False, day, regional) == day, shown


def test_abbreviated_months_that_start_alike_can_be_told_apart() -> None:
    regional = RegionalFormat(short_date="d MMM yyyy", months=_FR)
    assert format_date("2026-06-01", True, regional) == "1 juin 2026"
    assert format_date("2026-07-01", True, regional) == "1 juil 2026"
    assert format_date("2026-12-01", True, regional) == "1 déc 2026"
    # Both the abbreviation and the whole name can be entered, but none that fits two months.
    assert parse_date("2 JUIL 2026", True, "2026-01-01", regional) == "2026-07-02"
    assert parse_date("2 juillet 2026", True, "2026-01-01", regional) == "2026-07-02"
    assert parse_date("2 jui 2026", True, "2026-01-01", regional) is None


def test_a_weekday_may_be_entered_but_does_not_count() -> None:
    regional = RegionalFormat(short_date="ddd d.M.yyyy")
    for text in ("29.3.2026", "Sun 29.3.2026", "So. 29.3.2026", "Monday 29.3.2026"):
        assert parse_date(text, True, "2026-01-01", regional) == "2026-03-29"


def test_two_digits_of_a_year() -> None:
    regional = RegionalFormat(short_date="dd.MM.yy")
    # The year shown stays when only the day changes; another one is between 1990 and
    # 2089, as a device stores it.
    assert parse_date("08.06.99", True, "1999-06-07", regional) == "1999-06-08"
    assert parse_date("08.06.27", True, "1999-06-07", regional) == "2027-06-08"
    assert parse_date("08.06.27", True, "not a date", regional) == "2027-06-08"
    assert parse_date("08.06.89", True, "2026-06-07", regional) == "2089-06-08"
    assert parse_date("08.06.90", True, "2026-06-07", regional) == "1990-06-08"


@pytest.mark.parametrize(
    "pattern",
    ["", " ", "yyyy", "MM/yyyy", "dd", "MMMM", "d.M.yyyy d", "yyyy yyyy", "M MM MMM",
     "dddd", "'", "'dd", "yyy", "gg yyyy", "[d](M)*y+", "\\d", "d\u200fM\u200fyyyy"],
)  # fmt: skip
@pytest.mark.parametrize("year_shown", [True, False])
def test_a_strange_date_pattern_raises_nothing(pattern: str, year_shown: bool) -> None:
    regional = RegionalFormat(short_date=pattern, day_month=pattern)
    shown = format_date("2024-02-29", year_shown, regional)
    # What the pattern does not show stays as it is stored.
    if shown.strip(" '"):
        assert parse_date(shown, year_shown, "2024-02-29", regional) == "2024-02-29"
    assert parse_date("nonsense", year_shown, "2024-02-29", regional) is None
    # A date in ISO form can be entered with every pattern.
    if year_shown:
        assert parse_date("2026-10-09", True, "2024-02-29", regional) == "2026-10-09"


def test_a_stored_text_that_is_no_date_is_shown_unchanged() -> None:
    for stored in ("", "2026-02-29", "0000-00-00", "soon"):
        assert format_date(stored, True, RegionalFormat()) == stored


def test_every_format_has_a_finite_number() -> None:
    for stored in ("nan", "inf", "-inf"):
        assert not math.isfinite(float(stored))
        assert format_float(stored, decimal=",") == stored


def test_the_same_month_names_in_another_setting_are_used() -> None:
    german = RegionalFormat(short_date="d. MMMM yyyy", months=_DE)
    english = replace(german, months=_EN)
    assert parse_date("1. März 2026", True, "2026-01-01", german) == "2026-03-01"
    assert parse_date("1. März 2026", True, "2026-01-01", english) is None


def test_a_month_name_that_fits_several_months_is_refused() -> None:
    same = RegionalFormat(short_date="d MMMM yyyy", months=("Moon",) * 12)
    assert format_date("2026-07-01", True, same) == "1 Moon 2026"
    assert parse_date("1 Moon 2026", True, "2026-07-01", same) is None
