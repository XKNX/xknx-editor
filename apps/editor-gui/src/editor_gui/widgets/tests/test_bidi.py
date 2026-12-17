"""Tests for Unicode BiDi (UAX #9) visual reordering and ImGui display hooks."""
# ruff: noqa: RUF001

from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import bidi, wrapping
from editor_gui.widgets.bidi import (
    WRAPPED_FUNCTIONS,
    has_rtl,
    visual_label,
    visual_order,
)
from editor_gui.widgets.text_selection import TextSelection

_FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "bidi_character_test_subset.txt"
)


@pytest.fixture
def clean_bidi() -> Iterator[None]:
    bidi.uninstall()
    try:
        yield
    finally:
        bidi.uninstall()


def test_fast_path_leaves_non_rtl_untouched_and_caches_non_ascii() -> None:
    bidi._has_rtl_non_ascii.cache_clear()  # pyright: ignore[reportPrivateUsage]
    for sample in ("", "Living Room 1/2/3"):
        assert not has_rtl(sample)
        assert visual_order(sample) is sample
        assert visual_label(sample) is sample
    # Plain ASCII never touches the regex cache.
    assert bidi._has_rtl_non_ascii.cache_info().currsize == 0  # pyright: ignore[reportPrivateUsage]

    for sample in ("Büro EG", "Geräte", "设备漢字かなカナ"):
        assert not has_rtl(sample)
        assert visual_order(sample) is sample
        assert visual_label(sample) is sample
    info = bidi._has_rtl_non_ascii.cache_info()  # pyright: ignore[reportPrivateUsage]
    assert info.misses == 3
    assert info.hits >= 6


@pytest.mark.parametrize(
    ("logical", "expected"),
    [
        # Pure Hebrew words reverse right-to-left.
        ("שלום", "םולש"),
        ("תאורה סלון", "ןולס הרואת"),
        # Trailing numbers stay LTR internally and sit to the left of Hebrew.
        ("חדר שינה 1", "1 הניש רדח"),
        ("קומה 12", "12 המוק"),
        ("חדר 1 סלון", "ןולס 1 רדח"),
        # Leading KNX addresses stay on the left in the LTR UI container.
        ("1/2/3  תאורה סלון", "1/2/3  ןולס הרואת"),
        ("1.1.5  מתג סלון 2", "1.1.5  2 ןולס גתמ"),
        ("1/2  תאורה", "1/2  הרואת"),
        # Mixed English + Hebrew.
        ("MDT TAS86 סלון", "MDT TAS86 ןולס"),
        ("תאורה (MDT)", "הרואת (MDT)"),
        # Paired bracket mirroring.
        ("סלון (1)", "(1) ןולס"),
        ("(סלון)", "(ןולס)"),
        ("[חדר]", "[רדח]"),
        # Multi-line text reorders line by line.
        ("תאורה סלון\n1/0/1  מטבח", "ןולס הרואת\n1/0/1  חבטמ"),
    ],
)
def test_visual_order_hebrew_and_knx_patterns(logical: str, expected: str) -> None:
    assert visual_order(logical) == expected


def test_combining_marks_stay_attached_to_their_base_letter() -> None:
    # Shin + shin-dot + qamats followed by lamed + holam.
    logical = "ש\u05c1\u05b8ל\u05b9ם"
    assert visual_order(logical) == "םל\u05b9ש\u05c1\u05b8"


def test_lrm_and_rlm_affect_ordering_before_being_removed() -> None:
    # Without LRM, trailing number after Hebrew sits to the left; LRM forces LTR ordering
    # (W7 turns 12 into L) and is stripped from the visible string afterwards.
    assert visual_order("אב 12") == "12 בא"
    assert visual_order("אב \u200e12") == "בא 12"

    # Without RLM, leading KNX address stays on the left (base_level=0); a leading RLM
    # supplies a strong R context so the address participates in the RTL run, then disappears.
    assert visual_order("1/0/1 אב") == "1/0/1 בא"
    assert visual_order("\u200f1/0/1 אב") == "בא 1/0/1"

    # Explicit directional isolates behave as neutral (ON) in the outer sequence (UAX #9
    # X5a-X6a, BD13) and never collide with PUA Font Awesome icons.
    assert visual_order("\u20661/0/1\u2069 \u2068חדר 1\u2069") == "1/0/1 1 רדח"
    assert visual_order("\u05d0 \u2066x\u2069 \u05d1") == "ב x א"
    assert visual_order("\u05d0\ue000 \u2066y\u2069") == "א\ue000 y"
    assert visual_order("\u05d0 \u2067\u05d1 \u2066x\u2069 \u05d2\u2069 \u05d3") == (
        "ד ג x ב א"
    )


def test_brackets_followed_by_marks_or_isolates_do_not_crash() -> None:
    """A closing bracket directly followed by LRM/RLM/ALM or an isolate must not crash in N0."""
    assert visual_order("Raum (1)\u200f") == "Raum (1)"
    assert visual_order("\u05d0 (x)\u2066y\u2069") == "א (x)y"
    assert visual_order("(\u05d0)\u2067\u05d1\u2069") == "(א)ב"


def test_unmatched_pdi_unclosed_isolate_and_l1_before_pdi() -> None:
    """Unmatched PDI and unclosed isolate initiators stay as neutral ON tokens, and L1 resets
    whitespace right before a line-ending PDI to the outer paragraph level."""
    assert visual_order("b\u05d11\u2069%") == "b1ב%"
    assert visual_order("\u05d0 1\u2066%") == "1 א%"
    assert visual_order("\u05d0 \u2067\u05d1 \u2069") == "א ב "
    assert visual_order("\u05d0 \u2067\u05d1 \u2069 \u05d2") == "ג  ב א"


def test_l4_mirrors_non_bracket_directional_symbols() -> None:
    """Non-bracket Bidi_Mirrored glyphs (<=, >=, element-of, lone guillemets, ...) mirror
    in RTL runs so mathematical/relational expressions keep their meaning."""
    assert visual_order("\u05d0 \u2264 \u05d1") == "ב \u2265 א"
    assert visual_order("\u05d0 \u2208 \u05d1") == "ב \u220b א"
    assert visual_order("\u05d0 \u00ab \u05d1") == "ב \u00bb א"
    for ch, mirror in bidi._MIRROR_MAP.items():  # pyright: ignore[reportPrivateUsage]
        assert bidi._MIRROR_MAP[mirror] == ch  # pyright: ignore[reportPrivateUsage]


def test_visual_label_preserves_imgui_ids() -> None:
    assert visual_label("1/2/3  תאורה##ga42") == "1/2/3  הרואת##ga42"
    assert visual_label("סלון###room_1") == "ןולס###room_1"
    assert visual_label("English##סלון") == "English##סלון"
    assert visual_label("תאורה סלון") == "ןולס הרואת###תאורה סלון"


def test_all_wrapped_functions_exist_and_are_wrapped(clean_bidi: None) -> None:
    """Every binding listed in WRAPPED_FUNCTIONS exists on imgui, is replaced by install(),
    and is restored by uninstall(); editable input_text* bindings stay untouched."""
    target = cast("Any", imgui)
    originals = {name: getattr(target, name) for name in WRAPPED_FUNCTIONS}
    untouched = {
        name: getattr(target, name)
        for name in ("input_text", "input_text_multiline", "input_text_with_hint")
    }

    bidi.install()
    bidi.install()  # idempotent

    for name in WRAPPED_FUNCTIONS:
        assert getattr(target, name) is not originals[name], (
            f"imgui.{name} was not wrapped"
        )
    for name, orig in untouched.items():
        assert getattr(target, name) is orig, f"imgui.{name} must not be wrapped"

    bidi.uninstall()
    for name, orig in originals.items():
        assert getattr(target, name) is orig, f"imgui.{name} was not restored"


def test_install_wraps_display_calls_end_to_end(
    clean_bidi: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, tuple[object, ...]]] = []

    def fake_text(s: str) -> None:
        seen.append(("text", (s,)))

    def fake_selectable(label: str, selected: bool = False) -> tuple[bool, bool]:
        seen.append(("selectable", (label, selected)))
        return False, selected

    def fake_combo(label: str, preview: str) -> bool:
        seen.append(("begin_combo", (label, preview)))
        return False

    monkeypatch.setattr(imgui, "text", fake_text)
    monkeypatch.setattr(imgui, "selectable", fake_selectable)
    monkeypatch.setattr(imgui, "begin_combo", fake_combo)

    bidi.install()

    imgui.text("תאורה סלון")
    imgui.selectable("1/2/3  סלון##ga1", False)
    imgui.begin_combo("##room", "חדר שינה 1")

    assert seen == [
        ("text", ("ןולס הרואת",)),
        ("selectable", ("1/2/3  ןולס##ga1", False)),
        ("begin_combo", ("##room", "1 הניש רדח")),
    ]


def test_text_wrapped_breaks_logical_lines_before_bidi_reordering(
    clean_bidi: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Line breaking happens on the logical text first, then each line is reordered (UAX #9
    L1/L2) so line 1 gets the first Hebrew words and line 2 gets the rest."""
    rendered: list[str] = []

    def fake_unformatted(text: str) -> None:
        rendered.append(text)

    def fake_calc(
        text: str,
        _hide: bool = False,
        _wrap: float = -1.0,
    ) -> imgui.ImVec2:
        # 10 px per character so max_width=100 fits at most 10 characters per line.
        return imgui.ImVec2(float(len(text) * 10), 14.0)

    monkeypatch.setattr(imgui, "text_unformatted", fake_unformatted)
    monkeypatch.setattr(imgui, "calc_text_size", fake_calc)
    monkeypatch.setattr(
        imgui, "get_content_region_avail", lambda: imgui.ImVec2(110.0, 100.0)
    )

    bidi.install()
    imgui.text_wrapped("שורה ראשונה שורה שנייה")

    assert rendered == ["הנושאר הרוש\nהיינש הרוש"]


def test_wrapped_text_selection_copies_logical_hebrew_string(clean_bidi: None) -> None:
    """Selectable wrapped text draws visual Hebrew but keeps logical UTF-8 for clipboard copy."""
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    logical = "תאורה ראשית בסלון קומה תחתונה"
    selection = TextSelection("hebrew_help")
    try:
        bidi.install()
        imgui.new_frame()
        imgui.begin("test")
        selection.begin("doc")
        wrapping.wrapped_text(logical, 120.0, selection)
        selection.select_all()
        copied = selection.selected_text()
        selection.end()
        imgui.end()
        imgui.end_frame()
        assert copied == logical
    finally:
        bidi.uninstall()
        imgui.destroy_context(context)


def test_unicode_bidi_character_test_conformance() -> None:
    """Verify conformance against the committed subset of Unicode BidiCharacterTest.txt."""
    checked = 0
    for raw in _FIXTURE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(";")
        cps = [int(cp, 16) for cp in fields[0].split()]
        text = "".join(chr(cp) for cp in cps)
        para_dir = int(fields[1])
        expected_para_level = int(fields[2])
        expected_levels = fields[3].split()
        expected_order = (
            [int(idx) for idx in fields[4].split()] if fields[4].strip() else []
        )

        base = None if para_dir == 2 else para_dir
        resolved_level = (
            bidi._detect_base_level(text) if base is None else base  # pyright: ignore[reportPrivateUsage]
        )
        assert resolved_level == expected_para_level, f"base level mismatch: {line}"

        got = bidi._reorder_segment(text, resolved_level)  # pyright: ignore[reportPrivateUsage]
        expected_chars: list[str] = []
        for idx in expected_order:
            ch = text[idx]
            if ch in bidi._BIDI_FORMAT_CONTROLS:  # pyright: ignore[reportPrivateUsage]
                continue
            lv = int(expected_levels[idx])
            if (lv & 1) and unicodedata.mirrored(ch):
                ch = bidi._MIRROR_MAP.get(ch, ch)  # pyright: ignore[reportPrivateUsage]
            expected_chars.append(ch)
        assert got == "".join(expected_chars), f"visual order mismatch: {line}"
        checked += 1
    assert checked >= 125
