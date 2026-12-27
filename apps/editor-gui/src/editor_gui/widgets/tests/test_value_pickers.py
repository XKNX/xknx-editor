from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.value_pickers import (
    parse_color,
    parse_date,
    render_color_param,
    render_date_param,
    shade,
)
from xknxeditor.app.local_time import format_date
from xknxeditor.app.regional import RegionalFormat

_DE_MONTHS = (
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
)  # fmt: skip


@pytest.mark.parametrize(
    ("text", "color"),
    [
        ("#ffffff", "#FFFFFF"),
        ("00b050", "#00B050"),
        (" #1F497D ", "#1F497D"),
        ("#12345", None),
        ("red", None),
    ],
)
def test_parse_color(text: str, color: str | None) -> None:
    assert parse_color(text) == color


def test_shade_lightens_and_darkens() -> None:
    assert shade(0x000000, 0.5) == 0x808080
    assert shade(0xFFFFFF, -0.5) == 0x808080
    assert shade(0x4F81BD, 0.0) == 0x4F81BD


_ISO = RegionalFormat(short_date="yyyy-MM-dd", day_month="d. MMMM", months=_DE_MONTHS)
_GERMAN = RegionalFormat(
    short_date="dd.MM.yyyy", day_month="d. MMMM", months=_DE_MONTHS
)
_US = RegionalFormat(short_date="M/d/yyyy", day_month="MMMM d")


@pytest.mark.parametrize(
    ("regional", "year_shown", "shown"),
    [
        (_ISO, True, "2026-12-24"),
        (_ISO, False, "24. Dezember"),
        (_GERMAN, True, "24.12.2026"),
        (_US, True, "12/24/2026"),
        (_US, False, "December 24"),
        (RegionalFormat(short_date="dd.MM.yy"), True, "24.12.26"),
        (RegionalFormat(short_date="d 'de' MMMM yyyy"), True, "24 de December 2026"),
    ],
)
def test_format_date(regional: RegionalFormat, year_shown: bool, shown: str) -> None:
    assert format_date("2026-12-24", year_shown, regional) == shown


@pytest.mark.parametrize(
    ("text", "regional", "year_shown", "date"),
    [
        ("2026-10-09", _ISO, True, "2026-10-09"),
        ("2026-2-3", _ISO, True, "2026-02-03"),
        ("9.10.2026", _GERMAN, True, "2026-10-09"),
        ("2026-10-09", _GERMAN, True, "2026-10-09"),
        ("10/9/2026", _US, True, "2026-10-09"),
        ("30.02.2026", _GERMAN, True, None),
        ("9.10.2026", _ISO, True, None),
        ("24. Dezember", _ISO, False, "2020-12-24"),
        ("24.dezember", _ISO, False, "2020-12-24"),
        ("24.12", _GERMAN, False, "2020-12-24"),
        ("12-24", _ISO, False, "2020-12-24"),
        ("December 24", _US, False, "2020-12-24"),
        ("nonsense", _GERMAN, True, None),
    ],
)
def test_parse_date(
    text: str, regional: RegionalFormat, year_shown: bool, date: str | None
) -> None:
    assert parse_date(text, year_shown, "2020-01-01", regional) == date


@pytest.fixture
def field() -> Iterator[None]:
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("Parameters")
        yield
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(ctx)


@pytest.mark.usefixtures("field")
@pytest.mark.parametrize("color", ["#000000", "#FFFFFF", "#00B050"])
def test_pick_swatch(monkeypatch: pytest.MonkeyPatch, color: str) -> None:
    monkeypatch.setattr(imgui, "arrow_button", lambda *_: True)
    monkeypatch.setattr(
        imgui, "color_button", lambda label, *_: label.split("##")[0] == color
    )
    changes: list[str] = []
    render_color_param("color", "#123456", changes.append, False)
    assert changes == [color]


def test_enter_displayed_month_abbreviation() -> None:
    regional = RegionalFormat(short_date="d MMM yyyy")
    shown = format_date("2026-12-24", True, regional)
    assert parse_date(shown, True, "2026-01-01", regional) == "2026-12-24"


@pytest.mark.usefixtures("field")
@pytest.mark.parametrize(
    ("date", "direction", "expected"),
    [
        ("2025-01-01", imgui.Dir.left, "2024-12-15"),
        ("2025-01-01", imgui.Dir.right, "2025-02-15"),
        ("0001-01-01", imgui.Dir.left, "0001-01-15"),
        ("9999-12-01", imgui.Dir.right, "9999-12-15"),
    ],
)
def test_browse_calendar_and_pick_day(
    monkeypatch: pytest.MonkeyPatch, date: str, direction: imgui.Dir, expected: str
) -> None:
    monkeypatch.setattr(imgui, "button", lambda *_: True)
    monkeypatch.setattr(imgui, "arrow_button", lambda _, arrow: arrow == direction)
    monkeypatch.setattr(
        imgui, "selectable", lambda label, *_: (label.startswith("15"), False)
    )
    changes: list[str] = []
    render_date_param("date", date, True, changes.append, False)
    assert changes == [expected]


@pytest.mark.usefixtures("field")
def test_pick_last_supported_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imgui, "button", lambda *_: True)
    monkeypatch.setattr(
        imgui, "selectable", lambda label, *_: (label.startswith("31"), False)
    )
    changes: list[str] = []
    render_date_param("date", "9999-12-01", True, changes.append, False)
    assert changes == ["9999-12-31"]


@pytest.mark.usefixtures("field")
@pytest.mark.parametrize(
    ("text", "finished", "expected"),
    [(" 00aaff ", True, ["#00AAFF"]), ("#12345", True, []), ("#123456", False, [])],
)
def test_enter_color(
    monkeypatch: pytest.MonkeyPatch, text: str, finished: bool, expected: list[str]
) -> None:
    monkeypatch.setattr(imgui, "input_text", lambda *_: (True, text))
    monkeypatch.setattr(imgui, "is_item_deactivated_after_edit", lambda: finished)
    changes: list[str] = []
    render_color_param("color", "#FFFFFF", changes.append, False)
    assert changes == expected


@pytest.mark.usefixtures("field")
@pytest.mark.parametrize(("year", "expected"), [("2024", ["2024-02-29"]), ("2025", [])])
def test_enter_day_and_month_for_mixed_values(
    monkeypatch: pytest.MonkeyPatch, year: str, expected: list[str]
) -> None:
    monkeypatch.setattr(
        "editor_gui.widgets.value_pickers.regional_format", lambda: _GERMAN
    )
    monkeypatch.setattr(imgui, "input_text_with_hint", lambda *_: (True, "29.02"))
    monkeypatch.setattr(imgui, "is_item_deactivated_after_edit", lambda: True)
    changes: list[str] = []
    render_date_param("date", f"{year}-01-01", False, changes.append, True)
    assert changes == expected
