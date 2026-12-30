"""Pure rendering helpers for the Labels tool: field selection, CSV, and printable HTML sheets.

Kept free of imgui and of the project/service types so it is trivially unit-tested. The caller
(``tools.py``) resolves each device into a ``dict[field_id -> str]`` record and supplies the column
labels (for i18n); everything here operates on those records plus the selected field ids.

Printable output is HTML with a millimetre ``@page`` layout — the native app cannot print, so the
user opens the file in a browser and prints (or saves as PDF) from there. One geometry-verified Avery
preset (L7651) ships; a free ``LabelSheet`` lets the user enter any grid in millimetres.
"""

from __future__ import annotations

import html
from dataclasses import dataclass

# Canonical field order. Selected fields are always emitted in this order, regardless of the order
# the user toggled them, so columns/label lines stay stable.
FIELD_IDS: tuple[str, ...] = (
    "ia",
    "name",
    "location",
    "description",
    "order",
    "manufacturer",
    "product",
    "hardware",
    "serial",
    "application",
    "gas",
)

# Sensible default selection = the columns the flat CSV always had.
DEFAULT_FIELDS: tuple[str, ...] = ("ia", "name", "order", "manufacturer", "description")


def order_fields(field_ids: set[str]) -> list[str]:
    """Return the selected field ids in canonical order (unknown ids dropped)."""
    return [f for f in FIELD_IDS if f in field_ids]


def build_table(
    records: list[dict[str, str]],
    field_ids: list[str],
    labels: dict[str, str],
) -> tuple[list[str], list[list[str]]]:
    """Build ``(header, rows)`` from per-device ``records`` and the ordered selected ``field_ids``.

    ``labels`` maps a field id to its (localised) column label. Missing values render as "".
    """
    header = [labels.get(f, f) for f in field_ids]
    rows = [[rec.get(f, "") for f in field_ids] for rec in records]
    return header, rows


@dataclass(frozen=True)
class LabelSheet:
    """Geometry of a printable label sheet, in millimetres (page is A4 by default)."""

    name: str
    cols: int
    rows: int
    label_w_mm: float
    label_h_mm: float
    margin_top_mm: float
    margin_left_mm: float
    gap_x_mm: float
    gap_y_mm: float
    corner_mm: float = 0.0
    page_w_mm: float = 210.0
    page_h_mm: float = 297.0

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    def label_in_range(self, number: int) -> int:
        """``number`` as that of a label of this sheet, counted from 1."""
        return max(1, min(number, self.per_page))

    def place(self, number: int) -> tuple[int, int]:
        """The row and the column of the label ``number``, all counted from 1."""
        row, column = divmod(number - 1, self.cols)
        return row + 1, column + 1


# Geometry verified against Avery's own L7651 template (A4, 5x13 = 65 labels, 38.1x21.2 mm,
# top margin 10.7 mm, left margin 4.75 mm, 2.5 mm horizontal gap, 0 mm vertical gap, r=1.95 mm).
# Additional Avery codes are only added with source-verified geometry — never guessed dimensions.
SHEET_L7651 = LabelSheet(
    name="Avery L7651 (65 / A4)",
    cols=5,
    rows=13,
    label_w_mm=38.1,
    label_h_mm=21.2,
    margin_top_mm=10.7,
    margin_left_mm=4.75,
    gap_x_mm=2.5,
    gap_y_mm=0.0,
    corner_mm=1.95,
)

LABEL_SHEETS: tuple[LabelSheet, ...] = (SHEET_L7651,)


def _num(value: float) -> str:
    """Format a millimetre number compactly (drop trailing ``.0``)."""
    return f"{value:g}"


_HTML_HEAD = (
    "<!DOCTYPE html>\n<html><head><meta charset='utf-8'>\n"
    "<title>{title}</title>\n<style>\n{style}\n</style></head>\n<body>\n"
)
_HTML_TAIL = "</body></html>\n"

# How small the text of a label may get before it is shortened, as a share of its normal size:
# 7 pt become 5 pt, which can still be read on a printed label.
_SMALLEST = 0.72

# Makes the text of each label fit in the browser that prints it, as only that one knows the font
# and so the space the text takes. First all lines of a label get smaller together. Where that is
# not enough, the line that takes the most rows is shortened with "…" as far as needed, then the
# next one; when even one row for each value is too much, the last values are left out and the
# line before them ends with "…". Every shortened label counts in the notice above the sheets.
_FIT_SCRIPT = """
(function () {
  var smallest = SMALLEST;
  // Room left below the text: a printer sets it a little wider or higher than the screen.
  var spare = 1;
  function fit(label) {
    var text = label.firstElementChild;
    if (!text) return false;
    var style = getComputedStyle(label);
    var room = label.clientHeight - parseFloat(style.paddingTop)
      - parseFloat(style.paddingBottom) - spare;
    function fits() { return text.getBoundingClientRect().height <= room; }
    for (var size = 100; size >= smallest * 100; size -= 4) {
      text.style.setProperty("--size", size / 100);
      if (fits()) return false;
    }
    text.style.setProperty("--size", smallest);
    if (fits()) return false;
    var full = Array.prototype.map.call(text.children, function (line) {
      return line.textContent;
    }).join("\\n");
    function height(line) { return line.getBoundingClientRect().height; }
    // The longest beginning of the line, with "…" after it, that passes the test.
    function shorten(line, passes) {
      var letters = Array.from(line.textContent);
      var low = 0, high = letters.length;
      while (low < high) {
        var middle = Math.ceil((low + high) / 2);
        line.textContent = letters.slice(0, middle).join("").trimEnd() + "…";
        if (passes()) low = middle; else high = middle - 1;
      }
      line.textContent = letters.slice(0, low).join("").trimEnd() + "…";
    }
    var lines = Array.prototype.slice.call(text.children);
    lines.sort(function (a, b) { return height(b) - height(a); });
    lines.forEach(function (line) {
      if (fits()) return;
      // Down to one row, as high as "…" alone, but not further than needed.
      var before = line.textContent;
      line.textContent = "…";
      var row = height(line);
      line.textContent = before;
      if (height(line) <= row * 1.5) return;
      shorten(line, function () { return fits() || height(line) <= row * 1.5; });
    });
    while (!fits() && text.children.length > 1) {
      text.removeChild(text.lastElementChild);
      var last = text.lastElementChild;
      if (!last.textContent.endsWith("…")) {
        var row = height(last);
        last.textContent += " …";
        if (height(last) > row) {
          shorten(last, function () { return height(last) <= row; });
        }
      }
    }
    label.title = full;
    label.classList.add("shortened");
    return true;
  }
  function run() {
    var labels = document.querySelectorAll(".label");
    // From here on a label hides what is outside it: nothing should be any more.
    document.body.classList.add("fitted");
    var count = Array.prototype.filter.call(labels, fit).length;
    var notice = document.getElementById("notice");
    notice.querySelector("span").textContent = count;
    notice.hidden = !count;
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(run); else run();
})();
""".replace("SMALLEST", str(_SMALLEST))


def render_labels_html(
    rows: list[list[str]],
    sheet: LabelSheet,
    *,
    title: str,
    shortened: str,
    first: int = 1,
) -> str:
    """Render device ``rows`` (each a list of field values) onto ``sheet`` as printable HTML.

    The first value of each row is shown bold (the individual address); remaining non-empty values
    follow as lines. Rows are paginated ``sheet.per_page`` at a time, one absolutely-positioned grid
    per A4 page. The first page begins at its label ``first`` (counted from 1, row by row), as the
    labels before it are used up already. Text too long for its label is made smaller and then
    shortened by the page itself (``_FIT_SCRIPT``), which tells on the screen how many labels it
    shortened: ``shortened`` with the number at its ``{count}``. Without the script the text runs
    over the edge of its label instead of disappearing.
    """
    style = (
        f"@page {{ size: {_num(sheet.page_w_mm)}mm {_num(sheet.page_h_mm)}mm; margin: 0; }}\n"
        "html, body { margin: 0; padding: 0; -webkit-text-size-adjust: 100%; "
        "text-size-adjust: 100%; }\n"
        f".sheet {{ position: relative; width: {_num(sheet.page_w_mm)}mm; "
        f"height: {_num(sheet.page_h_mm)}mm; page-break-after: always; }}\n"
        ".label { position: absolute; box-sizing: border-box; "
        "padding: 1mm 1.5mm; font-family: 'DejaVu Sans', Arial, sans-serif; "
        "word-break: break-word; overflow-wrap: anywhere; }\n"
        ".fitted .label { overflow: hidden; }\n"
        ".text { --size: 1; }\n"
        ".ia { font-weight: bold; font-size: calc(9pt * var(--size)); line-height: 1.2; }\n"
        ".line { font-size: calc(7pt * var(--size)); line-height: 1.15; }\n"
        "#notice { margin: 0; padding: 3mm 5mm; background: #fff3cd; color: #333; "
        "font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 11pt; }\n"
        "#notice[hidden] { display: none; }\n"
        "@media screen { .shortened { outline: 1px dashed #c60; } }\n"
        "@media print { #notice { display: none; } }\n"
    )
    before, _count, after = shortened.partition("{count}")
    out = [
        _HTML_HEAD.format(title=html.escape(title), style=style),
        f"<p id='notice' hidden>{html.escape(before)}<span></span>{html.escape(after)}</p>\n",
    ]
    per_page = sheet.per_page or 1
    used = sheet.label_in_range(first) - 1
    for start in range(-used if rows else 0, len(rows), per_page):
        out.append("<div class='sheet'>\n")
        page = rows[max(start, 0) : start + per_page]
        for i, row in enumerate(page, max(-start, 0)):
            col = i % sheet.cols
            r = i // sheet.cols
            left = sheet.margin_left_mm + col * (sheet.label_w_mm + sheet.gap_x_mm)
            top = sheet.margin_top_mm + r * (sheet.label_h_mm + sheet.gap_y_mm)
            out.append(
                f"<div class='label' style='left:{_num(left)}mm;top:{_num(top)}mm;"
                f"width:{_num(sheet.label_w_mm)}mm;height:{_num(sheet.label_h_mm)}mm;"
                f"border-radius:{_num(sheet.corner_mm)}mm'>"
            )
            values = [v for v in row if v]
            if values:
                out.append("<div class='text'>")
                out.append(f"<div class='ia'>{html.escape(values[0])}</div>")
                for v in values[1:]:
                    out.append(f"<div class='line'>{html.escape(v)}</div>")
                out.append("</div>")
            out.append("</div>\n")
        out.append("</div>\n")
    out.append(f"<script>{_FIT_SCRIPT}</script>\n")
    out.append(_HTML_TAIL)
    return "".join(out)


# The columns of the legend that stay in one row: broken, their text is hard to read.
_ONE_ROW = frozenset({"ia", "serial"})


def _legend_font_pt(columns: int) -> int:
    """The size of the legend's text: smaller with many columns, which share the page's width."""
    return 9 if columns <= 6 else 8 if columns <= 8 else 7


def render_legend_html(
    header: list[str],
    rows: list[list[str]],
    field_ids: list[str],
    *,
    heading: str,
    title: str,
) -> str:
    """Render a full-page A4 legend table (one row per device) for a distribution-board door,
    below ``heading`` (none when empty); ``title`` names the page in the browser. ``field_ids``
    are the fields of the columns. Long texts wrap, so every column stays on the page."""
    style = (
        "@page { size: 210mm 297mm; margin: 12mm; }\n"
        "body { font-family: 'DejaVu Sans', Arial, sans-serif; "
        f"font-size: {_legend_font_pt(len(header))}pt; }}\n"
        "h1 { font-size: 13pt; overflow-wrap: anywhere; }\n"
        "table { border-collapse: collapse; width: 100%; }\n"
        "th, td { border: 1px solid #999; padding: 2px 5px; text-align: left; "
        "vertical-align: top; min-width: 4.5em; "
        "word-break: break-word; overflow-wrap: anywhere; }\n"
        ".row { white-space: nowrap; }\n"
        "thead { display: table-header-group; }\n"
        "tr { page-break-inside: avoid; }\n"
    )
    kinds = [" class='row'" if f in _ONE_ROW else "" for f in field_ids]
    out = [_HTML_HEAD.format(title=html.escape(title), style=style)]
    if heading:
        out.append(f"<h1>{html.escape(heading)}</h1>\n")
    out.append("<table><thead><tr>")
    out.extend(f"<th>{html.escape(h)}</th>" for h in header)
    out.append("</tr></thead><tbody>\n")
    for row in rows:
        out.append("<tr>")
        out.extend(
            f"<td{kind}>{html.escape(v)}</td>"
            for kind, v in zip(kinds, row, strict=True)
        )
        out.append("</tr>\n")
    out.append("</tbody></table>\n")
    out.append(_HTML_TAIL)
    return "".join(out)


@dataclass
class CustomGrid:
    """A user-entered free label grid (millimetres); converts to a :class:`LabelSheet`."""

    cols: int = 3
    rows: int = 8
    label_w_mm: float = 63.5
    label_h_mm: float = 33.9
    margin_top_mm: float = 12.9
    margin_left_mm: float = 7.2
    gap_x_mm: float = 2.5
    gap_y_mm: float = 0.0

    def to_sheet(self) -> LabelSheet:
        return LabelSheet(
            name="Custom",
            cols=max(1, self.cols),
            rows=max(1, self.rows),
            label_w_mm=self.label_w_mm,
            label_h_mm=self.label_h_mm,
            margin_top_mm=self.margin_top_mm,
            margin_left_mm=self.margin_left_mm,
            gap_x_mm=self.gap_x_mm,
            gap_y_mm=self.gap_y_mm,
        )
