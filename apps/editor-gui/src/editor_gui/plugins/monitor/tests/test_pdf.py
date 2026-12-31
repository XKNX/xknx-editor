"""Tests for the PDF printout writer."""

from __future__ import annotations

import io
import re

import pytest
from pypdf import PdfReader

from editor_gui.plugins.monitor.pdf import (
    BundledFonts,
    fit_text,
    table_pdf,
    text_width,
    wrap_text,
)
from editor_gui.plugins.monitor.strings import S
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets.fonts import text_font_files
from xknxeditor.app.languages import LANGUAGES
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMNS,
    PRINT_COLUMNS,
    PRINT_WEIGHTS,
)

FONTS = text_font_files()


def embedded(reader: PdfReader) -> list[str]:
    """The fonts the first page brings along, without the mark of a part."""
    fonts = reader.pages[0]["/Resources"]["/Font"]  # pyright: ignore[reportIndexIssue, reportUnknownVariableType, reportArgumentType]
    names = [str(font.get_object()["/BaseFont"]) for font in fonts.values()]  # pyright: ignore
    return [name.partition("+")[2] for name in names if "+" in name]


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
        fonts=FONTS,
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
    data = table_pdf(
        ["#"], [], [1], page_label=lambda page: f"Seite {page}", fonts=FONTS
    )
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
            fonts=FONTS,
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


# --- letters outside the Western European languages ------------------------


def printed(text: str, missing: list[set[str]] | None = None) -> PdfReader:
    data = table_pdf(
        ["#", "Name"],
        [["1", text]],
        [1, 9],
        page_label=lambda page: f"Page {page}",
        fonts=FONTS,
        title=text,
        on_missing=None if missing is None else missing.append,
    )
    return PdfReader(io.BytesIO(data))


@pytest.mark.parametrize(
    ("text", "fonts"),
    [
        ("Küche – Licht 21,5 °C", []),  # noqa: RUF001
        ("Światło łazienka", ["XKNXSans-Regular"]),
        ("Žluťoučký kůň, Fürdő, Lumină, Işık", ["XKNXSans-Regular"]),  # noqa: RUF001
        ("Свет ванная Їжак ґанок", ["XKNXSans-Regular"]),
        ("Φως μπάνιου", ["XKNXSans-Regular"]),
        ("浴室灯光（主卧）", ["XKNXSans-Regular", "NotoSansSC-Regular"]),  # noqa: RUF001
        ("浴室の照明 カーテン ３", ["XKNXSans-Regular", "NotoSansSC-Regular"]),  # noqa: RUF001
    ],
)
def test_every_script_can_be_read_back(text: str, fonts: list[str]) -> None:
    missing: list[set[str]] = []
    reader = printed(text, missing)
    assert text in reader.pages[0].extract_text()
    assert reader.metadata is not None and reader.metadata.title == text
    assert embedded(reader) == fonts
    assert missing == []


def test_hebrew_runs_from_right_to_left() -> None:
    name = "תאורה סלון"
    face = BundledFonts(FONTS)

    def codes(text: str) -> str:
        return b"".join(re.findall(rb"<(\w+)>", face.show(text, 10))).decode()

    # The digits come first, then the letters from the last one to the first one.
    letters = [codes(char) for char in f"1/2/3 {name[::-1]}"]
    assert codes(f"1/2/3 {name}") == "".join(letters)
    reader = printed(f"1/2/3 {name}")
    text = reader.pages[0].extract_text()
    assert "תאורה" in text and "סלון" in text
    assert embedded(reader) == ["XKNXSans-Regular", "NotoSansHebrew-Regular"]


def test_characters_without_a_font_are_boxes_and_told_once() -> None:
    missing: list[set[str]] = []
    text = "Лампа 💡 💡 \x01"
    reader = printed(text, missing)
    assert missing == [{"💡", "\x01"}]
    assert "Лампа 💡 💡" in reader.pages[0].extract_text()
    # What cannot be seen in the window either is not missing.
    assert printed("Лампа\u200b\ufe0f\t1\n2", missing)
    assert len(missing) == 1


def test_a_control_character_alone_is_not_left_out_in_silence() -> None:
    missing: list[set[str]] = []
    printed("Lamp\x01", missing)
    assert missing == [{"\x01"}]


@pytest.mark.parametrize("language", [language.code for language in LANGUAGES])
def test_the_titles_of_the_columns_are_shown_in_every_language(language: str) -> None:
    before = get_locale()
    set_locale(language)
    try:
        headers = [COLUMNS[i].label for i in PRINT_COLUMNS]
        page_text = S.PRINT_PAGE
        fonts = text_font_files()
    finally:
        set_locale(before)
    missing: list[set[str]] = []
    data = table_pdf(
        headers,
        [],
        # Wide enough for every title.
        [1] * len(PRINT_WEIGHTS),
        page_label=lambda page: page_text.format(page=page),
        fonts=fonts,
        font_size=2,
        on_missing=missing.append,
    )
    text = PdfReader(io.BytesIO(data)).pages[0].extract_text()
    assert missing == []
    assert page_text.format(page=1) in text
    for header in headers:
        assert header in text


def test_japanese_letters_come_from_the_japanese_font_in_japanese() -> None:
    before = get_locale()
    set_locale("ja")
    try:
        names = [path.stem for path in text_font_files()]
    finally:
        set_locale(before)
    assert names.index("NotoSansJP-Regular") < names.index("NotoSansSC-Regular")
    assert all(path.is_file() for path in FONTS)


@pytest.mark.parametrize(
    "text",
    ["Światło łazienka " * 9, "Кухня " * 20, "תאורה סלון " * 12, "浴室灯光" * 20],
)
def test_other_scripts_are_cut_and_wrapped_to_the_column(text: str) -> None:
    face = BundledFonts(FONTS)
    text = text.strip()
    cut = fit_text(text, 60, 5.5, face)
    assert cut.endswith("…") and text.startswith(cut[:-1])
    assert 50 < text_width(cut, 5.5, face) <= 60
    lines = wrap_text(text, 60, 5.5, face)
    assert len(lines) > 1
    assert all(text_width(line, 5.5, face) <= 60 for line in lines)
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_a_chinese_or_japanese_line_does_not_start_with_a_closing_mark() -> None:
    face = BundledFonts(FONTS)
    text = "長さが違います。「３」バイト（データ）です、確認、してください。" * 3  # noqa: RUF001
    for width in range(30, 90, 3):
        lines = wrap_text(text, width, 5.5, face)
        assert "".join(lines) == text
        assert not any(line[0] in "。、」）ー" for line in lines)  # noqa: RUF001
        assert not any(line[-1] in "「（" for line in lines)  # noqa: RUF001


def test_a_document_with_other_letters_stays_small() -> None:
    names = ["浴室灯光", "Światło", "Кухня", "תאורה", "照明"]
    rows = [[str(i), names[i % 5]] for i in range(1000)]
    data = table_pdf(["#", "Name"], rows, [1, 9], page_label=str, fonts=FONTS)
    assert len(data) < 30_000
