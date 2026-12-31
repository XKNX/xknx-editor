"""Tests for the PDF printout writer."""

from __future__ import annotations

import io

from pypdf import PdfReader

from editor_gui.plugins.monitor.pdf import fit_text, table_pdf, text_width, wrap_text


def test_text_width_uses_helvetica_metrics() -> None:
    assert text_width("i", 10) == 2.22
    assert text_width("W", 10) == 9.44
    assert text_width("Ä", 1000) == 667


def test_fit_text_adds_an_ellipsis() -> None:
    assert fit_text("short", 100, 8) == "short"
    cut = fit_text("A very long device name that does not fit", 40, 8)
    assert cut.endswith("…")
    assert text_width(cut, 8) <= 40
    assert len(cut) > 2


def test_table_spans_pages_with_footer() -> None:
    rows = [[str(i), f"Device {i}", "x" * 200] for i in range(250)]
    data = table_pdf(
        ["#", "Name", "Info"],
        rows,
        [1, 3, 4],
        page_label=lambda page: f"Page {page}",
        title="Group Monitor",
    )
    assert data.startswith(b"%PDF-1.4")
    assert data.rstrip().endswith(b"%%EOF")
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) >= 2
    first = reader.pages[0].extract_text()
    assert "Name" in first
    assert "Device 0" in first
    assert "Page 1" in first
    assert "Page 2" in reader.pages[1].extract_text()
    assert "…" in first
    box = reader.pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (595, 842)


def test_empty_table_has_one_page() -> None:
    data = table_pdf(["#"], [], [1], page_label=lambda page: f"Seite {page}")
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    assert "Seite 1" in reader.pages[0].extract_text()


def test_wrapped_text_keeps_every_word() -> None:
    text = "0C 1A 00 – Wrong length: 3 bytes received, 2 bytes needed"  # noqa: RUF001
    lines = wrap_text(text, 60, 5.5)
    assert len(lines) > 1
    assert " ".join(lines) == text
    assert all(text_width(line, 5.5) <= 60 for line in lines)
    assert wrap_text("short", 60, 5.5) == ["short"]
    assert wrap_text("", 60, 5.5) == [""]
    [cut] = wrap_text("x" * 200, 60, 5.5)
    assert cut.endswith("…")


def test_only_the_wrapped_rows_of_a_table_take_more_lines() -> None:
    long = "one two three four five six seven eight nine ten eleven twelve"
    rows = [[str(i), long] for i in range(200)]

    def pages(wrapped: set[int]) -> list[str]:
        data = table_pdf(
            ["#", "Info"],
            rows,
            [9, 1],
            page_label=lambda page: f"Page {page}",
            wrapped=wrapped,
        )
        return [page.extract_text() for page in PdfReader(io.BytesIO(data)).pages]

    one = "\n".join(pages({1}))
    assert one.count("twelve") == 1
    assert one.count("…") == len(rows) - 1
    every = pages(set(range(len(rows))))
    assert len(every) > len(pages(set()))
    assert "\n".join(every).count("twelve") == len(rows)
    # No row is torn apart between two pages.
    assert all(page.count("one") == page.count("twelve") for page in every)
