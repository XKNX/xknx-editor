"""XKNX Sans draws the symbols names from planning tools carry (#448): arrows such as "↠",
mathematical, technical and geometric symbols, enclosed numbers and dingbats, in every face, so
none of them shows as "?"."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.widgets.line_break_table import CLASSES
from editor_gui.widgets.text_layout import FontMetrics

_FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_SYMBOLS = "↠→⇒≤≥≠∞⌀①Ⓐ■●▲☀⚠✓✔✗➤⬆⭐Ⅱ⅓"


@pytest.mark.parametrize("face", ["Regular", "Semilight", "Bold"])
def test_every_face_draws_the_symbols(face: str) -> None:
    advances = FontMetrics((_FONTS / f"XKNXSans-{face}.ttf").read_bytes()).advances
    missing = [c for c in _SYMBOLS if ord(c) not in advances]
    assert missing == []
    assert all(advances[ord(c)] > 0 for c in _SYMBOLS)


def test_the_symbols_have_a_line_break_class() -> None:
    assert all(ord(c) in CLASSES for c in _SYMBOLS if not c.isalnum())
