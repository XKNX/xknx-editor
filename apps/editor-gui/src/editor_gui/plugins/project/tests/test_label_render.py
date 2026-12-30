"""Tests for the pure label-rendering helpers (fields, CSV, printable HTML sheets)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from html import unescape
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.ui import label_render as lr


def _records(n: int) -> list[dict[str, str]]:
    return [
        {"ia": f"1.1.{i}", "name": f"Dev {i}", "order": "ORD", "location": "B / F / R"}
        for i in range(1, n + 1)
    ]


def _labels(rows: list[list[str]], sheet: lr.LabelSheet = lr.SHEET_L7651) -> str:
    return lr.render_labels_html(
        rows, sheet, title="KNX Labels: Müller & Söhne", shortened="Shortened: {count}"
    )


def test_order_fields_canonical_regardless_of_input_order():
    ordered = lr.order_fields({"gas", "ia", "name"})
    assert ordered == ["ia", "name", "gas"]  # canonical FIELD_IDS order


def test_build_table_follows_selected_fields_and_labels():
    labels = {"ia": "Address", "name": "Name", "order": "Order"}
    header, rows = lr.build_table(
        [{"ia": "1.1.1", "name": "A", "order": "X"}], ["ia", "order"], labels
    )
    assert header == ["Address", "Order"]
    assert rows == [["1.1.1", "X"]]  # 'name' excluded, missing values would be ""


def test_build_table_missing_value_is_empty():
    header, rows = lr.build_table([{"ia": "1.1.1"}], ["ia", "name"], {})
    assert header == ["ia", "name"]  # falls back to the field id when no label
    assert rows == [["1.1.1", ""]]


def test_l7651_geometry_is_verified_values():
    s = lr.SHEET_L7651
    assert (s.cols, s.rows, s.per_page) == (5, 13, 65)
    assert (s.label_w_mm, s.label_h_mm) == (38.1, 21.2)
    assert (s.margin_top_mm, s.margin_left_mm) == (10.7, 4.75)
    assert (s.gap_x_mm, s.gap_y_mm) == (2.5, 0.0)


def test_render_labels_html_page_size_and_count_and_position():
    rows = [[f"1.1.{i}", f"Dev {i}"] for i in range(1, 4)]
    html = _labels(rows)
    assert "size: 210mm 297mm" in html
    assert html.count("class='label'") == 3
    # First label sits at the sheet's top-left margin.
    assert "left:4.75mm;top:10.7mm" in html
    # Second label is one column over: 4.75 + (38.1 + 2.5) = 45.35mm.
    assert "left:45.35mm;top:10.7mm" in html


def test_render_labels_html_paginates_beyond_one_sheet():
    rows = [[f"1.1.{i}"] for i in range(lr.SHEET_L7651.per_page + 1)]
    html = _labels(rows)
    assert html.count("class='sheet'") == 2  # 66 labels -> 2 pages


def test_render_labels_html_escapes_and_bolds_first_value():
    html = _labels([["1.1.1", "A & B"]])
    assert "<div class='ia'>1.1.1</div>" in html
    assert "A &amp; B" in html  # HTML-escaped


def test_render_legend_html_one_row_per_device():
    header, rows = lr.build_table(_records(3), ["ia", "name"], {})
    html = lr.render_legend_html(
        header, rows, ["ia", "name"], heading="Board", title="KNX Legend"
    )
    assert (
        html.count("</tr>\n") == 3
    )  # 3 data rows (the header row ends "</tr></thead>")
    assert "<th>ia</th>" in html
    assert "<td class='row'>1.1.2</td>" in html


def test_custom_grid_to_sheet():
    sheet = lr.CustomGrid(cols=2, rows=4, label_w_mm=70.0, label_h_mm=36.0).to_sheet()
    assert (sheet.cols, sheet.rows, sheet.per_page) == (2, 4, 8)
    assert sheet.label_w_mm == 70.0


def test_custom_grid_clamps_zero_dimensions():
    sheet = lr.CustomGrid(cols=0, rows=0).to_sheet()
    assert sheet.cols == 1 and sheet.rows == 1  # never divide-by-zero in pagination


def test_the_page_of_labels_tells_shortened_ones_on_the_screen_only():
    html = _labels([["1.1.1", "Küche"]])
    assert "<p id='notice' hidden>Shortened: <span></span></p>" in html
    assert "@media print { #notice { display: none; } }" in html
    assert "<title>KNX Labels: Müller &amp; Söhne</title>" in html


def test_a_label_hides_text_only_once_the_page_made_it_fit():
    """Without the script (switched off in the browser), text runs over instead of vanishing."""
    html = _labels([["1.1.1", "Küche"]])
    label = next(line for line in html.splitlines() if line.startswith(".label {"))
    assert "overflow: hidden" not in label
    assert ".fitted .label { overflow: hidden; }" in html


def test_the_heading_of_the_legend_is_escaped():
    html = lr.render_legend_html(
        ["Name"], [["A"]], ["name"], heading="Board <1> & Söhne", title="A & B"
    )
    assert "<h1>Board &lt;1&gt; &amp; Söhne</h1>" in html
    assert "<title>A &amp; B</title>" in html


def test_a_legend_without_a_heading():
    html = lr.render_legend_html(["Name"], [["A"]], ["name"], heading="", title="T")
    assert "<h1>" not in html


# The text is laid out by a browser, so these tests need one: set the variable to the program of
# Chrome, Chromium or Edge. They are skipped otherwise.
_BROWSER = os.environ.get("XKNX_TEST_BROWSER")
_PLACE = "Gebäude Süd / Erdgeschoß / Schlafzimmer Übergröße Nord-West / Unterverteilung"
_DESCRIPTION = (
    "Beschreibung mit ungefähr siebzig Zeichen für das Etikett im Verteiler, Reihe 3"
)


def _laid_out(html: str, tmp_path: Path, script: str) -> Any:
    """What ``script`` returns in a browser that shows ``html``."""
    assert _BROWSER is not None
    page = tmp_path / "page.html"
    call = (
        "<script>document.fonts.ready.then(() => setTimeout(() => {"
        "const out = document.createElement('pre'); out.id = 'out';"
        f"out.textContent = JSON.stringify((() => {{{script}}})());"
        "document.body.append(out); }))</script></body>"
    )
    page.write_text(html.replace("</body>", call), "utf-8")
    done = subprocess.run(
        [
            _BROWSER,
            "--headless=new",
            f"--user-data-dir={tmp_path / 'profile'}",
            "--no-first-run",
            "--disable-background-networking",
            "--virtual-time-budget=2000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    found = re.search(r'<pre id="out">(.*?)</pre>', done.stdout.decode("utf-8"), re.S)
    assert found is not None
    return json.loads(unescape(found[1]))


_READ_LABELS = """
const over = (label) => label.firstElementChild
  && label.firstElementChild.getBoundingClientRect().bottom
    > label.getBoundingClientRect().bottom;
const labels = [...document.querySelectorAll('.label')];
return {
  over: labels.filter(over).length,
  size: labels.map(l => l.firstElementChild.style.getPropertyValue('--size')),
  lines: labels.map(l => [...l.querySelectorAll('.ia, .line')].map(e => e.textContent)),
  notice: document.getElementById('notice').hidden
    ? null : document.getElementById('notice').textContent,
};
"""


@pytest.mark.skipif(_BROWSER is None, reason="XKNX_TEST_BROWSER is not set")
@pytest.mark.parametrize("font", ["Arial", "'DejaVu Sans', Verdana"])
def test_text_too_long_is_made_smaller_and_then_ends_with_dots(
    font: str, tmp_path: Path
) -> None:
    short = ["1.1.1", "Taster"]
    smaller = [
        "1.1.2",
        "Glastaster Küche, 6-fach",
        _PLACE,
        _DESCRIPTION,
    ]
    cut = ["1.1.3", _PLACE, _DESCRIPTION, _PLACE, _DESCRIPTION, "MDT"]
    many = ["1.1.4", *(f"Wert {i}" for i in range(20))]
    # On two sheets.
    rows = [short, smaller, cut, many] * 17
    html = _labels(rows).replace("'DejaVu Sans', Arial", font)
    seen = _laid_out(html, tmp_path, _READ_LABELS)

    assert seen["over"] == 0
    assert seen["notice"] == "Shortened: 34"
    assert seen["lines"][:2] == [short, smaller]
    assert seen["size"][0] == "1"
    assert 0.72 <= float(seen["size"][1]) < 1
    # Every value is still there, the long ones shortened.
    assert [line[:4] for line in seen["lines"][2]] == [value[:4] for value in cut]
    assert any(line.endswith("…") for line in seen["lines"][2])
    # Too many values: the last line shown says that more follow.
    assert 2 < len(seen["lines"][3]) < len(many)
    assert seen["lines"][3][-1].endswith("…")


@pytest.mark.skipif(_BROWSER is None, reason="XKNX_TEST_BROWSER is not set")
def test_a_tiny_label_and_an_empty_one(tmp_path: Path) -> None:
    sheet = lr.CustomGrid(cols=4, rows=4, label_w_mm=9, label_h_mm=6).to_sheet()
    html = _labels([["15.15.255", _PLACE], ["1.1.1"]], sheet)
    seen = _laid_out(html, tmp_path, _READ_LABELS)
    assert seen["over"] == 0
    assert seen["lines"][0][-1].endswith("…")


@pytest.mark.skipif(_BROWSER is None, reason="XKNX_TEST_BROWSER is not set")
@pytest.mark.parametrize("font", ["Arial", "'DejaVu Sans', Verdana"])
def test_every_column_of_the_legend_is_on_the_page(font: str, tmp_path: Path) -> None:
    fields = list(lr.FIELD_IDS)
    row = ["15.15.255", *([f"{_PLACE} {'W' * 60}"] * (len(fields) - 1))]
    row[fields.index("serial")] = "0083:7AA2039C"
    html = lr.render_legend_html(
        ["Bestellnummer"] * len(fields), [row] * 3, fields, heading="W" * 200, title="T"
    ).replace("'DejaVu Sans', Arial", font)
    # As wide as the page between its margins.
    html = html.replace("<body>", "<body style='margin: 0; width: 186mm'>")
    wide = _laid_out(
        html,
        tmp_path,
        "return [document.body.scrollWidth, document.body.clientWidth,"
        " document.querySelector('table').offsetWidth]",
    )
    assert wide[0] <= wide[1]
    assert wide[2] <= wide[1]


def _printed(first: int, count: int) -> list[list[tuple[str, str, str]]]:
    """Left, top and address of the labels on each sheet."""
    page = lr.render_labels_html(
        [[f"1.1.{i}"] for i in range(1, count + 1)],
        lr.SHEET_L7651,
        title="",
        shortened="",
        first=first,
    )
    return [
        re.findall(r"left:([\d.]+)mm;top:([\d.]+)mm;.*?class='ia'>(.*?)<", sheet)
        for sheet in page.split("<div class='sheet'>")[1:]
    ]


@pytest.mark.parametrize(
    ("first", "left", "top"),
    [
        (1, "4.75", "10.7"),
        (5, "167.15", "10.7"),  # the last one of the first row
        (6, "4.75", "31.9"),
        (33, "85.95", "137.9"),  # row 7, column 3
        (65, "167.15", "265.1"),
    ],
)
def test_the_first_sheet_begins_at_the_label_chosen(
    first: int, left: str, top: str
) -> None:
    sheets = _printed(first, 1)
    assert sheets == [[(left, top, "1.1.1")]]


@pytest.mark.parametrize("first", [2, 33, 65])
def test_the_next_sheets_begin_at_the_top_left(first: int) -> None:
    free = 65 - first + 1
    sheets = _printed(first, free + 65 + 1)
    assert [len(sheet) for sheet in sheets] == [free, 65, 1]
    # Each address once and in order, the first one of a sheet at its top left.
    addresses = [address for sheet in sheets for _left, _top, address in sheet]
    assert addresses == [f"1.1.{i}" for i in range(1, free + 65 + 2)]
    for sheet in sheets[1:]:
        assert sheet[0][:2] == ("4.75", "10.7")
    # No sheet more than needed.
    assert [len(sheet) for sheet in _printed(first, free)] == [free]


def test_a_first_label_the_sheet_does_not_have_is_brought_into_it() -> None:
    assert _printed(66, 2) == _printed(65, 2)
    assert _printed(0, 2) == _printed(-7, 2) == _printed(1, 2)


def test_no_devices_give_no_sheet_wherever_it_begins() -> None:
    assert _printed(1, 0) == _printed(9, 0) == []


@pytest.mark.parametrize(
    ("number", "place"), [(1, (1, 1)), (5, (1, 5)), (6, (2, 1)), (65, (13, 5))]
)
def test_the_place_of_a_label(number: int, place: tuple[int, int]) -> None:
    assert lr.SHEET_L7651.place(number) == place
