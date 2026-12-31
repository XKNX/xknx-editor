"""A small PDF writer for monitor printouts: A4 portrait tables.

A document whose texts all fit the WinAnsi encoding (the Western European languages) is set in
Helvetica, one of the 14 standard fonts, which no file has to bring along. Any other is set in the
fonts of the editor, of which only the characters shown are embedded (``pdf_fonts``). The text
width is measured with the widths of the font used. Each page has the header row with a rule under
it and a centred page footer; cells that do not fit are cut with an ellipsis, or go on in further
lines where the caller asks for it.
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from editor_gui.plugins.monitor.pdf_fonts import FontFile
from editor_gui.widgets.bidi import visual_order

# A4 in points.
PAGE_WIDTH = 595.28
PAGE_HEIGHT = 841.89

# Helvetica glyph widths (1/1000 em) for WinAnsi codes 32-255; 0 = no glyph.
_WIDTHS_ASCII = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584, 0,
)  # fmt: skip
_WIDTHS_HIGH = (
    556, 0, 222, 556, 333, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0,
    0, 222, 222, 333, 333, 350, 556, 1000, 333, 1000, 500, 333, 944, 0, 500, 667,
    278, 333, 556, 556, 556, 556, 260, 556, 333, 737, 370, 556, 584, 333, 737, 333,
    400, 584, 333, 333, 333, 556, 537, 278, 333, 333, 365, 556, 834, 834, 834, 611,
    667, 667, 667, 667, 667, 667, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278,
    722, 722, 778, 778, 778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611,
    556, 556, 556, 556, 556, 556, 889, 500, 556, 556, 556, 556, 278, 278, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 584, 611, 556, 556, 556, 556, 500, 556, 500,
)  # fmt: skip
_ELLIPSIS = "…"


# Where a line may break in Chinese and Japanese text, which has no spaces: around each character,
# but no line starts with a closing mark or a small kana, or ends with an opening bracket.
_WIDE = r"\u2e80-\u9fff\uf900-\ufaff\uff00-\uff60\U00020000-\U0003ffff"
_OPENING = r"(\[{\u3008\u300a\u300c\u300e\u3010\u3014\uff08\uff3b\uff5b"
_CLOSING = (
    r")\]},.:;!?%\u2026\u3001\u3002\u3005\u3009\u300b\u300d\u300f\u3011\u3015"
    r"\u3041\u3043\u3045\u3047\u3049\u3063\u3083\u3085\u3087"
    r"\u30a1\u30a3\u30a5\u30a7\u30a9\u30c3\u30e3\u30e5\u30e7\u30fb\u30fc"
    r"\uff01\uff05\uff09\uff0c\uff0e\uff1a\uff1b\uff1f\uff3d\uff5d"
)
_PIECE = re.compile(rf" ?[{_OPENING}]*(?:[{_WIDE}]|[^ {_WIDE}]+)?[{_CLOSING}]*")


class Typeface(Protocol):
    """What the texts of a document are set in."""

    def text_width(self, text: str, size: float) -> float:
        """Width of ``text`` in points at font size ``size``."""
        ...

    def show(self, text: str, size: float) -> bytes:
        """The operators that show ``text`` from the current position on."""
        ...

    def resources(self, first: int) -> tuple[bytes, list[bytes]]:
        """The /Font dictionary of the pages and the objects it needs, the first of which gets
        the number ``first``; asked for after the last text is shown."""
        ...


def winansi(text: str) -> bytes:
    """``text`` in WinAnsi encoding; it has to fit (``fits_winansi``)."""
    return text.encode("cp1252")


def fits_winansi(text: str) -> bool:
    """Whether Helvetica can show all of ``text``."""
    try:
        encoded = winansi(text)
    except UnicodeEncodeError:
        return False
    return all(code >= 32 and code != 127 for code in encoded)


def char_width(code: int) -> int:
    if 32 <= code < 128:
        return _WIDTHS_ASCII[code - 32] or 278
    if code >= 128:
        return _WIDTHS_HIGH[code - 128] or 278
    return 0


class _Helvetica:
    """The standard font, for texts in WinAnsi encoding."""

    def text_width(self, text: str, size: float) -> float:
        return sum(char_width(code) for code in winansi(text)) * size / 1000.0

    def show(self, text: str, size: float) -> bytes:
        return b"/F1 %.2f Tf (%s) Tj" % (size, _escape(winansi(text)))

    def resources(self, first: int) -> tuple[bytes, list[bytes]]:
        font = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"
        )
        return b"<< /F1 %d 0 R >>" % first, [font]


HELVETICA: Typeface = _Helvetica()


@dataclass(frozen=True)
class _Glyph:
    font: int
    number: int
    # In 1/1000 em.
    width: float
    missing: bool = False


@dataclass
class _Embedded:
    """A bundled font and the characters shown in it, numbered from 1 in the order of use."""

    file: FontFile
    numbers: dict[str, int] = field(default_factory=dict[str, int])
    glyphs: list[_Glyph] = field(default_factory=list[_Glyph])


class BundledFonts:
    """The fonts at ``paths``: a character is shown in the first one that has it, one that none
    has as the box of the first font. A font is read only when the ones before lack a character.
    """

    def __init__(self, paths: Sequence[Path]) -> None:
        self._paths = paths
        self._fonts: list[_Embedded] = []
        self._glyphs: dict[str, _Glyph | None] = {}
        self.missing: set[str] = set()

    def text_width(self, text: str, size: float) -> float:
        glyphs = map(self._glyph, text)
        return sum(glyph.width for glyph in glyphs if glyph) * size / 1000.0

    def show(self, text: str, size: float) -> bytes:
        parts: list[bytes] = []
        current: int | None = None
        codes: list[int] = []

        def end_run() -> None:
            if current is not None:
                hexadecimal = "".join(f"{code:04X}" for code in codes).encode()
                parts.append(b"/F%d %.2f Tf <%s> Tj" % (current + 1, size, hexadecimal))

        for char in visual_order(text):
            glyph = self._glyph(char)
            if glyph is None:
                continue
            if glyph.missing:
                self.missing.add(char)
            if glyph.font != current:
                end_run()
                current, codes = glyph.font, []
            font = self._fonts[glyph.font]
            # One number per character, also where two share an outline: so each is found and
            # copied as what it is.
            if char not in font.numbers:
                font.numbers[char] = len(font.numbers) + 1
                font.glyphs.append(glyph)
            codes.append(font.numbers[char])
        end_run()
        return b" ".join(parts)

    def _font(self, number: int) -> _Embedded:
        while len(self._fonts) <= number:
            self._fonts.append(_Embedded(FontFile(self._paths[len(self._fonts)])))
        return self._fonts[number]

    def _glyph(self, char: str) -> _Glyph | None:
        """How ``char`` is shown; None when there is nothing to see of it."""
        if char not in self._glyphs:
            self._glyphs[char] = self._find(char)
        return self._glyphs[char]

    def _find(self, char: str) -> _Glyph | None:
        if unicodedata.category(char) == "Cf" or "\ufe00" <= char <= "\ufe0f":
            # Controls the direction, a line break or the form of another character.
            return None
        for number in range(len(self._paths)):
            file = self._font(number).file
            glyph = file.glyphs.get(ord(char))
            if glyph:
                return _Glyph(number, glyph, file.advance(glyph) * 1000 / file.em)
        file = self._font(0).file
        return _Glyph(0, 0, file.advance(0) * 1000 / file.em, missing=True)

    def resources(self, first: int) -> tuple[bytes, list[bytes]]:
        names: list[bytes] = []
        objects: list[bytes] = []
        for number, font in enumerate(self._fonts):
            if font.glyphs:
                names.append(b"/F%d %d 0 R" % (number + 1, first + len(objects)))
                objects += _font_objects(font, first + len(objects))
        return b"<< %s >>" % b" ".join(names), objects


def _font_objects(font: _Embedded, first: int) -> list[bytes]:
    """A font of two-byte codes with its widths, its outlines and the character of each code."""
    file = font.file
    # A part of a font has a name of its own, made of its characters.
    number = zlib.crc32("".join(font.numbers).encode("utf-8", "replace"))
    tag = "".join(chr(ord("A") + number // 26**i % 26) for i in range(6))
    name = f"{tag}+{file.name}".encode()

    def scaled(value: int) -> int:
        return round(value * 1000 / file.em)

    outlines = file.subset([glyph.number for glyph in font.glyphs])
    widths = b" ".join(b"%g" % round(glyph.width, 2) for glyph in font.glyphs)
    kind, program = (
        (b"/CIDFontType0", b"/FontFile3")
        if file.is_cff
        else (b"/CIDFontType2 /CIDToGIDMap /Identity", b"/FontFile2")
    )
    details = (
        b"/Subtype /CIDFontType0C" if file.is_cff else b"/Length1 %d" % len(outlines)
    )
    return [
        b"<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H "
        b"/DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>"
        % (name, first + 1, first + 4),
        b"<< /Type /Font /Subtype %s /BaseFont /%s "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/FontDescriptor %d 0 R /DW 1000 /W [1 [%s]] >>"
        % (kind, name, first + 2, widths),
        b"<< /Type /FontDescriptor /FontName /%s /Flags 4 /FontBBox [%s] /ItalicAngle 0 "
        b"/Ascent %d /Descent %d /CapHeight 700 /StemV 80 %s %d 0 R >>"
        % (
            name,
            b" ".join(b"%d" % scaled(value) for value in file.bbox),
            scaled(file.ascent),
            scaled(file.descent),
            program,
            first + 3,
        ),
        _stream(outlines, details),
        _stream(_to_unicode(font.numbers)),
    ]


def _to_unicode(numbers: dict[str, int]) -> bytes:
    """The character of each code, for searching and copying."""
    entries = [
        f"<{number:04X}> <{char.encode('utf-16-be', 'replace').hex().upper()}>"
        for char, number in numbers.items()
    ]
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for start in range(0, len(entries), 100):  # the most a block may have
        block = entries[start : start + 100]
        lines += [f"{len(block)} beginbfchar", *block, "endbfchar"]
    lines += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    return "\n".join(lines).encode()


def _stream(data: bytes, details: bytes = b"") -> bytes:
    packed = zlib.compress(data)
    return (
        b"<< /Length %d /Filter /FlateDecode %s>>\nstream\n"
        % (len(packed), details + b" " if details else b"")
        + packed
        + b"\nendstream"
    )


def text_width(text: str, size: float, face: Typeface = HELVETICA) -> float:
    """Width of ``text`` in points at font size ``size``."""
    return face.text_width(text, size)


def fit_text(text: str, width: float, size: float, face: Typeface = HELVETICA) -> str:
    """``text`` cut to ``width`` points, ending in an ellipsis when it had to be cut."""
    if face.text_width(text, size) <= width:
        return text
    limit = width - face.text_width(_ELLIPSIS, size)
    total = 0.0
    for index, char in enumerate(text):
        total += face.text_width(char, size)
        if total > limit:
            return text[:index] + _ELLIPSIS
    return text


def wrap_text(
    text: str, width: float, size: float, face: Typeface = HELVETICA
) -> list[str]:
    """``text`` in lines of ``width`` points, broken between words or Chinese and Japanese
    characters; a word that is wider is cut."""
    lines: list[str] = []
    line = ""
    for piece in filter(None, _PIECE.findall(" ".join(text.split()))):
        longer = line + piece
        if line and face.text_width(longer, size) > width:
            lines.append(line)
            line = piece.lstrip()
        else:
            line = longer
    return [fit_text(line, width, size, face) for line in (*lines, line)]


def _escape(data: bytes) -> bytes:
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _text_string(text: str) -> bytes:
    """``text`` for the document information, in any script."""
    if text.isascii():
        return b"(%s)" % _escape(text.encode())
    return b"<%s>" % ("\ufeff" + text).encode("utf-16-be", "replace").hex().encode()


class _Page:
    def __init__(self, face: Typeface) -> None:
        self.face = face
        self.ops: list[bytes] = []

    def text(self, x: float, y: float, size: float, text: str) -> None:
        self.ops.append(b"BT %.2f %.2f Td %s ET" % (x, y, self.face.show(text, size)))

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float) -> None:
        self.ops.append(b"%.2f w %.2f %.2f m %.2f %.2f l S" % (width, x1, y1, x2, y2))

    def content(self) -> bytes:
        return b"\n".join(self.ops)


def write_pdf(
    pages: Sequence[bytes], title: str = "", face: Typeface = HELVETICA
) -> bytes:
    """A PDF document from page content streams whose texts are set in ``face``."""
    objects: list[bytes] = []
    page_count = len(pages) or 1
    fonts, font_objects = face.resources(3)
    first_page = 3 + len(font_objects)
    kids = b" ".join(b"%d 0 R" % (first_page + 2 * i) for i in range(page_count))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, page_count))
    objects += font_objects
    for content in pages or [b""]:
        number = len(objects) + 1
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] "
            b"/Resources << /Font %s >> /Contents %d 0 R >>"
            % (PAGE_WIDTH, PAGE_HEIGHT, fonts, number + 1)
        )
        objects.append(_stream(content))
    info = len(objects) + 1
    objects.append(b"<< /Title %s /Producer (XKNX Editor) >>" % _text_string(title))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (
        b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (
            len(objects) + 1,
            info,
            xref,
        )
    )
    return bytes(out)


def table_pdf(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    weights: Sequence[float],
    *,
    page_label: Callable[[int], str],
    fonts: Sequence[Path],
    title: str = "",
    font_size: float = 5.5,
    margin: float = 28.0,
    wrapped: Collection[int] = (),
    on_missing: Callable[[set[str]], None] | None = None,
) -> bytes:
    """A table over as many A4 portrait pages as it needs.

    ``weights`` share the page width between the columns; ``page_label`` gives the footer text of
    a 1-based page number. The last cell of the rows in ``wrapped`` takes as many lines as its
    text needs. Texts Helvetica cannot show are set in ``fonts`` (``BundledFonts``), and
    ``on_missing`` gets the characters none of them has, where there are any."""
    headers = _one_line(headers)
    rows = [_one_line(row) for row in rows]
    texts = [*headers, page_label(1), *(cell for row in rows for cell in row)]
    bundled = None if all(map(fits_winansi, texts)) else BundledFonts(fonts)
    face = bundled or HELVETICA
    usable = PAGE_WIDTH - 2 * margin
    total = sum(weights) or 1.0
    widths = [usable * weight / total for weight in weights]
    padding = 1.5
    line_height = font_size * 1.45
    top = PAGE_HEIGHT - margin
    footer_y = margin * 0.6
    bottom = margin + line_height
    pages: list[bytes] = []
    index = 0
    while True:
        page = _Page(face)
        y = top - font_size
        _row(page, headers, widths, margin, y, font_size, padding)
        rule_y = y - font_size * 0.45
        page.line(margin, rule_y, margin + usable, rule_y, 0.5)
        y = rule_y - line_height
        page_start = index
        while index < len(rows) and y >= bottom:
            cells, more = rows[index], list[str]()
            if index in wrapped:
                room = widths[len(cells) - 1] - 2 * padding
                last, *more = wrap_text(cells[-1], room, font_size, face)
                if y - len(more) * line_height < bottom and index > page_start:
                    break  # whole on the next page
                cells = [*cells[:-1], last]
            _row(page, cells, widths, margin, y, font_size, padding)
            for line in more:
                y -= line_height
                _row(
                    page,
                    [*[""] * (len(cells) - 1), line],
                    widths,
                    margin,
                    y,
                    font_size,
                    padding,
                )
            index += 1
            y -= line_height
        label = page_label(len(pages) + 1)
        page.text(
            (PAGE_WIDTH - face.text_width(label, font_size + 1)) / 2,
            footer_y,
            font_size + 1,
            label,
        )
        pages.append(page.content())
        if index >= len(rows):
            break
    if bundled and bundled.missing and on_missing is not None:
        on_missing(bundled.missing)
    return write_pdf(pages, title, face)


def _one_line(cells: Iterable[str]) -> list[str]:
    """``cells`` with a space for each tab and line break."""
    return [re.sub(r"[\t-\r\x85\u2028\u2029]", " ", cell) for cell in cells]


def _row(
    page: _Page,
    cells: Sequence[str],
    widths: Sequence[float],
    left: float,
    y: float,
    size: float,
    padding: float,
) -> None:
    x = left
    for text, width in zip(cells, widths, strict=False):
        if text:
            fitted = fit_text(text, width - 2 * padding, size, page.face)
            page.text(x + padding, y, size, fitted)
        x += width
