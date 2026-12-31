"""Tests for the parts of the bundled fonts a PDF brings along."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import struct
from itertools import pairwise
from pathlib import Path

import pytest

from editor_gui.plugins.monitor import pdf_fonts
from editor_gui.plugins.monitor.pdf_fonts import FontFile
from editor_gui.widgets.fonts import text_font_files

LATIN, HEBREW, CHINESE, JAPANESE = text_font_files()


def tables(font: bytes) -> dict[bytes, bytes]:
    (count,) = struct.unpack_from(">H", font, 4)
    found: dict[bytes, bytes] = {}
    for i in range(count):
        tag, _, offset, length = struct.unpack_from(">4s3I", font, 12 + 16 * i)
        found[tag] = font[offset : offset + length]
    return found


@pytest.mark.parametrize(
    ("path", "has", "lacks"),
    [
        (LATIN, "aŁЖΩệ°→", "אの浴💡"),
        (HEBREW, "אםץ", "aŁ浴"),
        (CHINESE, "浴灯卧の３", "א💡"),
        (JAPANESE, "浴照カの３𠮷", "א💡"),
    ],
)
def test_the_characters_a_font_has(path: Path, has: str, lacks: str) -> None:
    glyphs = FontFile(path).glyphs
    assert all(glyphs.get(ord(char)) for char in has)
    assert not any(glyphs.get(ord(char)) for char in lacks)


def test_a_truetype_part_has_the_glyphs_asked_for() -> None:
    font = FontFile(LATIN)
    wanted = [font.glyphs[ord(char)] for char in "Łż Ж"]
    part = tables(font.subset(wanted))
    assert struct.unpack_from(">H", part[b"maxp"], 4) == (len(wanted) + 1,)
    widths = [width for width, _ in struct.iter_unpack(">Hh", part[b"hmtx"])]
    assert widths == [font.advance(glyph) for glyph in (0, *wanted)]
    offsets = struct.unpack(f">{len(wanted) + 2}I", part[b"loca"])
    assert offsets[-1] == len(part[b"glyf"])
    sizes = [end - start for start, end in pairwise(offsets)]
    # Only the space has no outline.
    assert [size == 0 for size in sizes] == [False, False, False, True, False]


def test_the_parts_of_a_composite_glyph_come_along() -> None:
    font = FontFile(HEBREW)
    # Shin with a dot, made of two other glyphs.
    part = tables(font.subset([font.glyphs[0xFB2A]]))
    (count,) = struct.unpack_from(">H", part[b"maxp"], 4)
    assert count > 2
    offsets = struct.unpack(f">{count + 1}I", part[b"loca"])
    outlines = [part[b"glyf"][start:end] for start, end in pairwise(offsets)]
    components = [
        struct.unpack_from(">H", outlines[1], position)[0]
        for position in pdf_fonts._components(outlines[1])
    ]
    assert components == list(range(2, count))
    assert all(outlines[component] for component in components)


@pytest.mark.parametrize("path", [CHINESE, JAPANESE])
def test_a_cff_part_keeps_the_subroutines_its_glyphs_call(path: Path) -> None:
    font = FontFile(path)
    text = "浴室の照明カーテン「主」"
    data = font.subset([font.glyphs[ord(char)] for char in text])
    assert len(data) < 40_000

    index, entries = pdf_fonts._Index, pdf_fonts._dict
    names = index(data, data[2])
    tops = index(data, names.end)
    shared = index(data, index(data, tops.end).end)
    top = entries(tops[0])
    outlines = index(data, top[pdf_fonts._CHAR_STRINGS][1][0])
    fonts = index(data, top[pdf_fonts._FD_ARRAY][1][0])
    assert outlines.count == len(text) + 1
    numbers = pdf_fonts._font_dict_of(
        data,
        top[pdf_fonts._FD_SELECT][1][0],
        range(outlines.count),
    )
    assert set(numbers) == set(range(fonts.count))
    called = 0
    for glyph, number in enumerate(numbers):
        size, start = entries(fonts[number])[pdf_fonts._PRIVATE][1]
        subrs = entries(data[start : start + size]).get(pdf_fonts._SUBRS)
        every = pdf_fonts._Subroutines(shared)
        own = pdf_fonts._Subroutines(
            index(data, start + subrs[1][0]) if subrs else None
        )
        ended = pdf_fonts._Reader(every, own).run(outlines[glyph])
        assert not ended  # up to its endchar
        for subroutines in (every, own):
            called += len(subroutines.used)
            assert all(
                subroutines.called(number - bias(subroutines.count)) != b""
                for number in list(subroutines.used)
            )
    assert called


def bias(count: int) -> int:
    return 107 if count < 1240 else 1131 if count < 33900 else 32768


def test_a_font_without_used_subroutines_has_no_empty_list_of_them() -> None:
    """macOS draws nothing of a glyph beside such a list."""
    font = FontFile(CHINESE)
    data = font.subset([font.glyphs[ord("３")]])  # noqa: RUF001
    fonts = pdf_fonts._Index(
        data,
        pdf_fonts._dict(pdf_fonts._Index(data, pdf_fonts._Index(data, data[2]).end)[0])[
            pdf_fonts._FD_ARRAY
        ][1][0],
    )
    for number in range(fonts.count):
        size, start = pdf_fonts._dict(fonts[number])[pdf_fonts._PRIVATE][1]
        private = pdf_fonts._dict(data[start : start + size])
        assert pdf_fonts._SUBRS not in private
