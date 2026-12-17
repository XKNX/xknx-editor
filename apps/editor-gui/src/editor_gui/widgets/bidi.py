"""Unicode Bidirectional (UAX #9) visual reordering for Dear ImGui display text.

Dear ImGui renders glyphs strictly left-to-right. Logical UTF-8 project data (Hebrew room,
device, group-address and parameter names) stays untouched in storage, search, sorting,
clipboard copies and MCP responses; this module converts strings containing RTL characters
into visual left-to-right order right before they are handed to ImGui for display.

Call :func:`install` once at GUI startup to wrap ImGui's read-only display functions listed in
:data:`WRAPPED_FUNCTIONS`. Editable text inputs (``imgui.input_text*``) are deliberately left
untouched because visual reordering breaks ImGui's logical cursor indexing.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from functools import lru_cache
from typing import Any, cast

from imgui_bundle import imgui

# Matches Hebrew/Arabic/Syriac/Thaana/NKo/etc. RTL blocks and explicit BiDi format controls.
_RTL_OR_BIDI_RE = re.compile(
    r"[\u0590-\u08FF\u200E\u200F\u202A-\u202E\u2066-\u2069\uFB1D-\uFDFF\uFE70-\uFEFF]"
)

# Explicit BiDi control marks: LRM/RLM/ALM participate as strong types during UAX #9 and are
# removed from the visible output afterwards so ImGui does not draw '?' placeholders.
_BIDI_STRONG_MARKS: dict[str, str] = {
    "\u061c": "AL",  # ALM
    "\u200e": "L",  # LRM
    "\u200f": "R",  # RLM
}

_BIDI_FORMAT_CONTROLS = frozenset(
    {
        *_BIDI_STRONG_MARKS,
        "\u202a",  # LRE
        "\u202b",  # RLE
        "\u202c",  # PDF
        "\u202d",  # LRO
        "\u202e",  # RLO
        "\u2066",  # LRI
        "\u2067",  # RLI
        "\u2068",  # FSI
        "\u2069",  # PDI
    }
)

# Paired brackets for UAX #9 N0 (common ASCII, typographic and canonical CJK angle brackets).
_BRACKET_PAIRS: dict[str, str] = {
    "(": ")",
    "[": "]",
    "{": "}",
    "<": ">",
    "\u00ab": "\u00bb",
    "\u2039": "\u203a",
    "\u2329": "\u232a",
    "\u3008": "\u3009",
}
_BRACKET_CLOSERS: dict[str, str] = {
    close: opener for opener, close in _BRACKET_PAIRS.items()
}
# UAX #9 BD16 canonical equivalence: U+2329/U+3008 and U+232A/U+3009 pair interchangeably.
_CANONICAL_BRACKET: dict[str, str] = {
    "\u2329": "\u3008",
    "\u232a": "\u3009",
}
# UAX #9 BD16 maximum paired-bracket stack depth and maximum explicit isolate depth.
_MAX_BRACKET_DEPTH = 63
_MAX_ISOLATE_DEPTH = 125

_ISOLATE_INITIATORS = frozenset({"\u2066", "\u2067", "\u2068"})
_ISOLATE_CONTROLS = frozenset({"\u2066", "\u2067", "\u2068", "\u2069"})

# Mirroring pairs for UAX #9 L4, generated from Unicode 15.1.0 BidiMirroring.txt and filtered
# to pairs where both glyphs exist in the bundled fonts (XKNX Sans, Noto Sans Hebrew/SC/JP).
_MIRROR_PAIRS: tuple[tuple[int, int], ...] = (
    (0x0028, 0x0029),
    (0x003C, 0x003E),
    (0x005B, 0x005D),
    (0x007B, 0x007D),
    (0x00AB, 0x00BB),
    (0x2039, 0x203A),
    (0x2045, 0x2046),
    (0x207D, 0x207E),
    (0x208D, 0x208E),
    (0x2208, 0x220B),
    (0x2209, 0x220C),
    (0x220A, 0x220D),
    (0x221F, 0x2BFE),
    (0x223C, 0x223D),
    (0x2243, 0x22CD),
    (0x2245, 0x224C),
    (0x2252, 0x2253),
    (0x2254, 0x2255),
    (0x2264, 0x2265),
    (0x2266, 0x2267),
    (0x2268, 0x2269),
    (0x226A, 0x226B),
    (0x226E, 0x226F),
    (0x2270, 0x2271),
    (0x2272, 0x2273),
    (0x2274, 0x2275),
    (0x2276, 0x2277),
    (0x2278, 0x2279),
    (0x227A, 0x227B),
    (0x227C, 0x227D),
    (0x227E, 0x227F),
    (0x2280, 0x2281),
    (0x2282, 0x2283),
    (0x2284, 0x2285),
    (0x2286, 0x2287),
    (0x2288, 0x2289),
    (0x228A, 0x228B),
    (0x228F, 0x2290),
    (0x2291, 0x2292),
    (0x22A2, 0x22A3),
    (0x22B0, 0x22B1),
    (0x22B2, 0x22B3),
    (0x22B4, 0x22B5),
    (0x22B6, 0x22B7),
    (0x22B8, 0x27DC),
    (0x22C9, 0x22CA),
    (0x22CB, 0x22CC),
    (0x22D0, 0x22D1),
    (0x22D6, 0x22D7),
    (0x22D8, 0x22D9),
    (0x22DA, 0x22DB),
    (0x22DC, 0x22DD),
    (0x22DE, 0x22DF),
    (0x22E0, 0x22E1),
    (0x22E2, 0x22E3),
    (0x22E4, 0x22E5),
    (0x22E6, 0x22E7),
    (0x22E8, 0x22E9),
    (0x22EA, 0x22EB),
    (0x22EC, 0x22ED),
    (0x22F0, 0x22F1),
    (0x22F2, 0x22FA),
    (0x22F3, 0x22FB),
    (0x22F4, 0x22FC),
    (0x22F6, 0x22FD),
    (0x22F7, 0x22FE),
    (0x2308, 0x2309),
    (0x230A, 0x230B),
    (0x2329, 0x232A),
    (0x2768, 0x2769),
    (0x276A, 0x276B),
    (0x276C, 0x276D),
    (0x276E, 0x276F),
    (0x2770, 0x2771),
    (0x2772, 0x2773),
    (0x2774, 0x2775),
    (0x27C3, 0x27C4),
    (0x27C5, 0x27C6),
    (0x27C8, 0x27C9),
    (0x27CB, 0x27CD),
    (0x27D5, 0x27D6),
    (0x27DD, 0x27DE),
    (0x27E2, 0x27E3),
    (0x27E4, 0x27E5),
    (0x27E6, 0x27E7),
    (0x27E8, 0x27E9),
    (0x27EA, 0x27EB),
    (0x27EC, 0x27ED),
    (0x27EE, 0x27EF),
    (0x2E02, 0x2E03),
    (0x2E04, 0x2E05),
    (0x2E09, 0x2E0A),
    (0x2E0C, 0x2E0D),
    (0x2E1C, 0x2E1D),
    (0x2E20, 0x2E21),
    (0x2E22, 0x2E23),
    (0x2E24, 0x2E25),
    (0x2E26, 0x2E27),
    (0x2E28, 0x2E29),
    (0x2E55, 0x2E56),
    (0x2E57, 0x2E58),
    (0x2E59, 0x2E5A),
    (0x2E5B, 0x2E5C),
    (0x3008, 0x3009),
    (0x300A, 0x300B),
    (0x300C, 0x300D),
    (0x300E, 0x300F),
    (0x3010, 0x3011),
    (0x3014, 0x3015),
    (0x3016, 0x3017),
    (0x3018, 0x3019),
    (0x301A, 0x301B),
    (0xFE59, 0xFE5A),
    (0xFE5B, 0xFE5C),
    (0xFE5D, 0xFE5E),
    (0xFE64, 0xFE65),
    (0xFF08, 0xFF09),
    (0xFF1C, 0xFF1E),
    (0xFF3B, 0xFF3D),
    (0xFF5B, 0xFF5D),
    (0xFF5F, 0xFF60),
    (0xFF62, 0xFF63),
)
_MIRROR_MAP: dict[str, str] = {
    **{chr(a): chr(b) for a, b in _MIRROR_PAIRS},
    **{chr(b): chr(a) for a, b in _MIRROR_PAIRS},
}

_NEUTRAL_TYPES = frozenset({"B", "S", "WS", "ON"})
_STRONG_R_EQUIV = frozenset({"R", "EN", "AN"})


@lru_cache(maxsize=4096)
def _has_rtl_non_ascii(text: str) -> bool:
    return _RTL_OR_BIDI_RE.search(text) is not None


def has_rtl(text: str) -> bool:
    """Whether ``text`` contains any RTL characters or explicit BiDi format controls.

    Plain ASCII strings return ``False`` immediately; non-ASCII strings (e.g. German/CJK
    labels redrawn every frame) are cached.
    """
    if not text or text.isascii():
        return False
    return _has_rtl_non_ascii(text)


def _detect_base_level(text: str) -> int:
    """UAX #9 P2/P3 paragraph base level from the first strong directional character,
    skipping content inside explicit isolate sequences (LRI/RLI/FSI..PDI)."""
    depth = 0
    for ch in text:
        if ch in ("\u2066", "\u2067", "\u2068"):
            depth += 1
            continue
        if ch == "\u2069":
            if depth > 0:
                depth -= 1
            continue
        if depth > 0:
            continue
        if ch in _BIDI_STRONG_MARKS:
            return 0 if _BIDI_STRONG_MARKS[ch] == "L" else 1
        if ch in _BIDI_FORMAT_CONTROLS:
            continue
        cls = unicodedata.bidirectional(ch)
        if cls == "L":
            return 0
        if cls in ("R", "AL"):
            return 1
    return 0


def _resolve_paired_brackets(
    chars: list[str], types: list[str], embedding_dir: str, sos: str
) -> None:
    """UAX #9 N0 paired-bracket resolution for common ASCII/typographic brackets."""
    stack: list[tuple[int, str]] = []
    pairs: list[tuple[int, int]] = []
    for i, ch in enumerate(chars):
        if types[i] != "ON":
            continue
        if ch in _BRACKET_PAIRS:
            if len(stack) >= _MAX_BRACKET_DEPTH:
                break
            expected_close = _CANONICAL_BRACKET.get(
                _BRACKET_PAIRS[ch], _BRACKET_PAIRS[ch]
            )
            stack.append((i, expected_close))
        elif ch in _BRACKET_CLOSERS:
            canon_close = _CANONICAL_BRACKET.get(ch, ch)
            for j in range(len(stack) - 1, -1, -1):
                if stack[j][1] == canon_close:
                    open_idx = stack[j][0]
                    del stack[j:]
                    pairs.append((open_idx, i))
                    break
    pairs.sort(key=lambda pair: pair[0])

    opposite = "R" if embedding_dir == "L" else "L"
    for open_idx, close_idx in pairs:
        found_embedding = False
        found_opposite = False
        for k in range(open_idx + 1, close_idx):
            t = types[k]
            strong = "R" if t in _STRONG_R_EQUIV else ("L" if t == "L" else "")
            if strong == embedding_dir:
                found_embedding = True
                break
            if strong == opposite:
                found_opposite = True
        if found_embedding:
            resolved = embedding_dir
        elif found_opposite:
            context = sos
            for k in range(open_idx - 1, -1, -1):
                t = types[k]
                if t == "L":
                    context = "L"
                    break
                if t in _STRONG_R_EQUIV:
                    context = "R"
                    break
            resolved = opposite if context == opposite else embedding_dir
        else:
            continue
        types[open_idx] = resolved
        types[close_idx] = resolved
        # Propagate to immediately following NSMs (UAX #9 N0).
        for idx in (open_idx, close_idx):
            k = idx + 1
            while (
                k < len(chars)
                and chars[k]
                and unicodedata.bidirectional(chars[k]) == "NSM"
            ):
                types[k] = resolved
                k += 1


def _resolve_run_levels(
    indices: list[int],
    clusters: list[str],
    raw_types: list[str],
    run_level: int,
    levels: list[int],
    *,
    sos_level: int,
    eos_level: int,
) -> None:
    """Resolve UAX #9 W1-W7, N0-N2, and I1-I2 for one isolating run sequence."""
    n = len(indices)
    if n == 0:
        return

    embedding_dir = "R" if run_level & 1 else "L"
    sos = "R" if max(run_level, sos_level) & 1 else "L"
    eos = "R" if max(run_level, eos_level) & 1 else "L"
    types = [raw_types[idx] for idx in indices]

    # W1: NSM takes the type of the preceding character (or sos).
    for i in range(n):
        if types[i] == "NSM":
            types[i] = types[i - 1] if i > 0 else sos

    # W2: EN -> AN when last strong type is AL.
    last_strong = sos
    for i in range(n):
        t = types[i]
        if t in ("L", "R", "AL"):
            last_strong = t
        elif t == "EN" and last_strong == "AL":
            types[i] = "AN"

    # W3: AL -> R.
    for i in range(n):
        if types[i] == "AL":
            types[i] = "R"

    # W4: Single ES between ENs -> EN; single CS between two ENs or two ANs -> same.
    for i in range(1, n - 1):
        if types[i] == "ES" and types[i - 1] == "EN" and types[i + 1] == "EN":
            types[i] = "EN"
        elif types[i] == "CS":
            if types[i - 1] == "EN" and types[i + 1] == "EN":
                types[i] = "EN"
            elif types[i - 1] == "AN" and types[i + 1] == "AN":
                types[i] = "AN"

    # W5: Sequence of ET adjacent to EN -> EN.
    i = 0
    while i < n:
        if types[i] == "ET":
            j = i
            while j < n and types[j] == "ET":
                j += 1
            before_en = i > 0 and types[i - 1] == "EN"
            after_en = j < n and types[j] == "EN"
            if before_en or after_en:
                for k in range(i, j):
                    types[k] = "EN"
            i = j
        else:
            i += 1

    # W6: Remaining ES, ET, CS -> ON.
    for i in range(n):
        if types[i] in ("ES", "ET", "CS"):
            types[i] = "ON"

    # W7: EN -> L when last strong type is L (including sos == "L").
    last_strong = sos
    for i in range(n):
        t = types[i]
        if t in ("L", "R"):
            last_strong = t
        elif t == "EN" and last_strong == "L":
            types[i] = "L"

    # N0: Paired brackets (invisible marks/isolates have empty cluster -> "").
    base_chars = [clusters[idx][0] if clusters[idx] else "" for idx in indices]
    _resolve_paired_brackets(base_chars, types, embedding_dir, sos)

    # N1 / N2: Neutrals take surrounding strong direction when both sides agree, else e.
    i = 0
    while i < n:
        if types[i] in _NEUTRAL_TYPES:
            j = i
            while j < n and types[j] in _NEUTRAL_TYPES:
                j += 1
            left_t = types[i - 1] if i > 0 else sos
            right_t = types[j] if j < n else eos
            left_dir = "R" if left_t in _STRONG_R_EQUIV else "L"
            right_dir = "R" if right_t in _STRONG_R_EQUIV else "L"
            resolved = left_dir if left_dir == right_dir else embedding_dir
            for k in range(i, j):
                types[k] = resolved
            i = j
        else:
            i += 1

    # I1 / I2: Implicit embedding levels written into the shared flat levels array.
    if run_level & 1:
        for i, t in enumerate(types):
            levels[indices[i]] = run_level + 1 if t in ("L", "EN", "AN") else run_level
    else:
        for i, t in enumerate(types):
            if t == "R":
                levels[indices[i]] = run_level + 1
            elif t in ("EN", "AN"):
                levels[indices[i]] = run_level + 2
            else:
                levels[indices[i]] = run_level


def _detect_level_in_range(
    raw_types: list[str],
    iso_kind: list[str],
    start: int,
    end: int,
) -> int:
    """UAX #9 P2/P3 first strong type inside ``[start, end)``, skipping nested isolates."""
    depth = 0
    for idx in range(start, end):
        kind = iso_kind[idx]
        if kind in _ISOLATE_INITIATORS:
            depth += 1
            continue
        if kind == "\u2069":
            if depth > 0:
                depth -= 1
            continue
        if depth > 0:
            continue
        t = raw_types[idx]
        if t == "L":
            return 0
        if t in ("R", "AL"):
            return 1
    return 0


def _resolve_scope(
    clusters: list[str],
    raw_types: list[str],
    iso_kind: list[str],
    start: int,
    end: int,
    run_level: int,
    levels: list[int],
    *,
    outer_level: int,
    parent_ends_with_pdi: bool = False,
) -> None:
    """Partition ``[start, end)`` into its outer isolating run sequence and nested isolates
    (UAX #9 X5a-X6a, X10, BD13) and resolve every character's level in ``levels``."""
    outer_indices: list[int] = []
    nested: list[tuple[int, int, int, bool]] = []
    idx = start
    while idx < end:
        kind = iso_kind[idx]
        if kind in _ISOLATE_INITIATORS:
            # The initiator itself sits in the outer sequence as ON (BD13 / X5a-X5c).
            outer_indices.append(idx)
            # Find matching PDI within [idx + 1, end).
            depth = 1
            j = idx + 1
            while j < end and depth > 0:
                k = iso_kind[j]
                if k in _ISOLATE_INITIATORS:
                    depth += 1
                elif k == "\u2069":
                    depth -= 1
                j += 1
            matched_pdi = depth == 0
            inner_start = idx + 1
            inner_end = j - 1 if matched_pdi else j
            if kind == "\u2066":
                next_level = (run_level + 2) & ~1
            elif kind == "\u2067":
                next_level = (run_level + 1) | 1
            else:
                first_dir = _detect_level_in_range(
                    raw_types, iso_kind, inner_start, inner_end
                )
                next_level = (
                    (run_level + 1) | 1 if first_dir == 1 else (run_level + 2) & ~1
                )
            if next_level <= _MAX_ISOLATE_DEPTH:
                nested.append((inner_start, inner_end, next_level, matched_pdi))
            else:
                # Overflow beyond max depth: ignore isolate level change (X5a-X5c).
                nested.append((inner_start, inner_end, run_level, matched_pdi))
            if matched_pdi:
                # Matching PDI joins the outer isolating run sequence as ON (X6a / X10).
                outer_indices.append(j - 1)
            idx = j
            continue
        # Plain character or unmatched PDI (stays in the outer sequence as ON).
        outer_indices.append(idx)
        idx += 1

    # X10: sos uses max(run_level, outer_level); eos uses run_level when terminated by a
    # matching PDI (or outer_level at end of paragraph).
    eos_level = run_level if parent_ends_with_pdi else outer_level
    _resolve_run_levels(
        outer_indices,
        clusters,
        raw_types,
        run_level,
        levels,
        sos_level=outer_level,
        eos_level=eos_level,
    )
    for inner_start, inner_end, inner_level, matched_pdi in nested:
        _resolve_scope(
            clusters,
            raw_types,
            iso_kind,
            inner_start,
            inner_end,
            inner_level,
            levels,
            outer_level=run_level,
            parent_ends_with_pdi=matched_pdi,
        )


def _reorder_segment(segment: str, base_level: int) -> str:
    """Reorder a single line according to UAX #9 (X5a-X6a, X10, W1-W7, N0-N2, I1-I2, L1-L4)."""
    if not segment:
        return segment

    # Group combining marks with their base character so reversing never detaches niqqud.
    # Strong marks (LRM/RLM/ALM) and isolate controls (LRI/RLI/FSI/PDI) remain in the token
    # stream during resolution and emit "" in the final rendered output.
    clusters: list[str] = []
    raw_types: list[str] = []
    iso_kind: list[str] = []
    for ch in segment:
        if ch in _ISOLATE_CONTROLS:
            clusters.append("")
            raw_types.append("ON")
            iso_kind.append(ch)
            continue
        strong_mark = _BIDI_STRONG_MARKS.get(ch)
        if strong_mark is not None:
            clusters.append("")
            raw_types.append(strong_mark)
            iso_kind.append("")
            continue
        if ch in _BIDI_FORMAT_CONTROLS:
            continue
        cat = unicodedata.category(ch)
        if clusters and not iso_kind[-1] and clusters[-1] and cat in ("Mn", "Mc", "Me"):
            clusters[-1] += ch
            continue
        cls = unicodedata.bidirectional(ch)
        if cls in ("BN", "LRE", "RLE", "LRO", "RLO", "PDF"):
            continue
        clusters.append(ch)
        raw_types.append(cls)
        iso_kind.append("")

    n = len(clusters)
    if n == 0:
        return ""

    levels = [base_level] * n
    _resolve_scope(
        clusters,
        raw_types,
        iso_kind,
        0,
        n,
        base_level,
        levels,
        outer_level=base_level,
    )

    # L1: Reset segment/paragraph separators (S, B), any sequence of WS and/or isolate
    # formatting characters preceding them, and any sequence of WS and/or isolate formatting
    # characters at the end of the line to the paragraph base_level.
    for i, raw in enumerate(raw_types):
        if raw in ("S", "B"):
            levels[i] = base_level
            k = i - 1
            while k >= 0 and (raw_types[k] == "WS" or bool(iso_kind[k])):
                levels[k] = base_level
                k -= 1
    for i in range(n - 1, -1, -1):
        if raw_types[i] in ("WS", "S", "B") or bool(iso_kind[i]):
            levels[i] = base_level
        else:
            break

    # L4: Mirror paired punctuation and directional symbols at odd levels.
    out_clusters = list(clusters)
    for i, cluster in enumerate(out_clusters):
        if (levels[i] & 1) and cluster and unicodedata.mirrored(cluster[0]):
            out_clusters[i] = _MIRROR_MAP.get(cluster[0], cluster[0]) + cluster[1:]

    # L2: Reverse contiguous runs from highest level down to 1.
    max_level = max(levels, default=0)
    for level in range(max_level, 0, -1):
        i = 0
        while i < n:
            if levels[i] >= level:
                j = i
                while j < n and levels[j] >= level:
                    j += 1
                out_clusters[i:j] = reversed(out_clusters[i:j])
                i = j
            else:
                i += 1

    return "".join(out_clusters)


@lru_cache(maxsize=4096)
def _reorder_line(line: str, base_level: int | None) -> str:
    if not base_level and not has_rtl(line):
        return line
    level = _detect_base_level(line) if base_level is None else base_level
    return _reorder_segment(line, level)


def visual_order(text: str, *, base_level: int | None = 0) -> str:
    """Convert logical UTF-8 ``text`` into visual left-to-right order for ImGui rendering.

    Defaults to ``base_level=0`` (LTR UI container): leading addresses/prefixes such as
    ``"1/2/3  תאורה סלון"`` stay aligned on the left while RTL phrases and trailing numbers
    (``"חדר שינה 1"`` -> ``"1 הניש רדח"``) read naturally right-to-left.
    """
    if not base_level and not has_rtl(text):
        return text
    if "\n" not in text and "\u2028" not in text and "\u2029" not in text:
        return _reorder_line(text, base_level)
    parts = re.split(r"(\n|\u2028|\u2029)", text)
    return "".join(
        part if i & 1 else _reorder_line(part, base_level)
        for i, part in enumerate(parts)
    )


def visual_label(label: str) -> str:
    """Convert an ImGui widget label (preserving any ``##id`` / ``###id`` suffix) to visual order.

    When an RTL label has no explicit ``##`` suffix, ``###`` + the logical label is appended so
    the widget keeps a stable ImGui ID bound to the original logical text.
    """
    if not has_rtl(label):
        return label
    if "##" in label:
        visible, sep, rest = label.partition("##")
        if not has_rtl(visible):
            return label
        return f"{visual_order(visible)}{sep}{rest}"
    return f"{visual_order(label)}###{label}"


def _wrap_logical_lines(
    text: str, max_width: float, measure: Callable[[str], float]
) -> list[str]:
    """Break logical ``text`` into lines at most ``max_width`` wide before BiDi L2 reordering.

    Measures widths on the logical text so line breaks occur in logical reading order rather
    than wrapping an already-reversed paragraph.
    """
    lines: list[str] = []
    for paragraph in text.replace("\u2029", "\n").replace("\u2028", "\n").split("\n"):
        if not paragraph or measure(paragraph) <= max_width:
            lines.append(paragraph)
            continue
        words = re.findall(r"\S+\s*|\s+", paragraph)
        current = ""
        for token in words:
            candidate = current + token
            if current and measure(candidate.rstrip(" ")) > max_width:
                lines.append(current.rstrip(" "))
                current = token.lstrip(" ")
            else:
                current = candidate
        if current or not lines:
            lines.append(current.rstrip(" "))
    return lines


# ---- ImGui display wrapper installation ----------------------------------------------------------

# Every ImGui read-only display function wrapped by ``install()``. Tested against ``imgui`` so
# renamed or removed upstream bindings fail loudly instead of silently bypassing BiDi.
WRAPPED_FUNCTIONS: tuple[str, ...] = (
    "text",
    "text_unformatted",
    "text_disabled",
    "text_wrapped",
    "bullet_text",
    "set_tooltip",
    "set_item_tooltip",
    "separator_text",
    "text_colored",
    "label_text",
    "selectable",
    "button",
    "small_button",
    "menu_item",
    "menu_item_simple",
    "collapsing_header",
    "begin_tab_item",
    "begin_tab_item_simple",
    "begin_menu",
    "checkbox",
    "radio_button",
    "table_setup_column",
    "table_header",
    "tree_node",
    "tree_node_ex",
    "begin_combo",
    "calc_text_size",
)

_originals: dict[str, Any] = {}


def _wrap_text_arg0(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if args and isinstance(args[0], str):
            return fn(visual_order(args[0]), *args[1:], **kwargs)
        for key in ("fmt", "text", "label"):
            if key in kwargs and isinstance(kwargs[key], str):
                kwargs = {**kwargs, key: visual_order(kwargs[key])}
                break
        return fn(*args, **kwargs)

    return wrapper


def _wrap_text_wrapped(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if args and isinstance(args[0], str):
            text = args[0]
            if not has_rtl(text):
                return fn(*args, **kwargs)
            avail = 0.0
            try:
                avail = float(imgui.get_content_region_avail().x)
            except Exception:
                avail = 0.0
            orig_calc = _originals.get("calc_text_size")
            orig_unformatted = _originals.get("text_unformatted")
            if avail > 0.0 and orig_calc is not None and orig_unformatted is not None:
                lines = _wrap_logical_lines(
                    text, avail, lambda s: float(orig_calc(s).x)
                )
                return orig_unformatted("\n".join(visual_order(line) for line in lines))
            return fn(visual_order(text), *args[1:], **kwargs)
        if "fmt" in kwargs and isinstance(kwargs["fmt"], str):
            kwargs = {**kwargs, "fmt": visual_order(kwargs["fmt"])}
        return fn(*args, **kwargs)

    return wrapper


def _wrap_text_arg1(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if len(args) >= 2 and isinstance(args[1], str):
            return fn(args[0], visual_order(args[1]), *args[2:], **kwargs)
        if "fmt" in kwargs and isinstance(kwargs["fmt"], str):
            kwargs = {**kwargs, "fmt": visual_order(kwargs["fmt"])}
        return fn(*args, **kwargs)

    return wrapper


def _wrap_label_arg0(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if args and isinstance(args[0], str):
            return fn(visual_label(args[0]), *args[1:], **kwargs)
        if "label" in kwargs and isinstance(kwargs["label"], str):
            kwargs = {**kwargs, "label": visual_label(kwargs["label"])}
        return fn(*args, **kwargs)

    return wrapper


def _wrap_label_and_text(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(label: str, fmt: str, *args: Any, **kwargs: Any) -> Any:
        return fn(visual_label(label), visual_order(fmt), *args, **kwargs)

    return wrapper


def _wrap_tree_node(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if len(args) == 1 and isinstance(args[0], str):
            return fn(visual_label(args[0]), **kwargs)
        if len(args) >= 2 and isinstance(args[1], str):
            return fn(args[0], visual_order(args[1]), *args[2:], **kwargs)
        return fn(*args, **kwargs)

    return wrapper


def _wrap_tree_node_ex(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if len(args) >= 3 and isinstance(args[2], str):
            return fn(args[0], args[1], visual_order(args[2]), *args[3:], **kwargs)
        if len(args) >= 1 and isinstance(args[0], str):
            return fn(visual_label(args[0]), *args[1:], **kwargs)
        return fn(*args, **kwargs)

    return wrapper


def _wrap_begin_combo(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(label: str, preview_value: str, *args: Any, **kwargs: Any) -> Any:
        return fn(
            visual_label(label),
            visual_order(preview_value),
            *args,
            **kwargs,
        )

    return wrapper


def _wrap_calc_text_size(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(
        text: str,
        hide_text_after_double_hash: bool = False,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        transformed = (
            visual_label(text) if hide_text_after_double_hash else visual_order(text)
        )
        return fn(transformed, hide_text_after_double_hash, *args, **kwargs)

    return wrapper


def install() -> None:
    """Wrap ImGui's read-only display functions so RTL strings render in visual order app-wide.

    Wraps every binding listed in :data:`WRAPPED_FUNCTIONS` once at startup (idempotent).
    Editable input widgets (``input_text*``) are deliberately not wrapped.
    """
    if _originals:
        return

    wrappers: dict[str, Callable[[Callable[..., Any]], Callable[..., Any]]] = {
        "text": _wrap_text_arg0,
        "text_unformatted": _wrap_text_arg0,
        "text_disabled": _wrap_text_arg0,
        "text_wrapped": _wrap_text_wrapped,
        "bullet_text": _wrap_text_arg0,
        "set_tooltip": _wrap_text_arg0,
        "set_item_tooltip": _wrap_text_arg0,
        "separator_text": _wrap_text_arg0,
        "text_colored": _wrap_text_arg1,
        "label_text": _wrap_label_and_text,
        "selectable": _wrap_label_arg0,
        "button": _wrap_label_arg0,
        "small_button": _wrap_label_arg0,
        "menu_item": _wrap_label_arg0,
        "menu_item_simple": _wrap_label_arg0,
        "collapsing_header": _wrap_label_arg0,
        "begin_tab_item": _wrap_label_arg0,
        "begin_tab_item_simple": _wrap_label_arg0,
        "begin_menu": _wrap_label_arg0,
        "checkbox": _wrap_label_arg0,
        "radio_button": _wrap_label_arg0,
        "table_setup_column": _wrap_label_arg0,
        "table_header": _wrap_label_arg0,
        "tree_node": _wrap_tree_node,
        "tree_node_ex": _wrap_tree_node_ex,
        "begin_combo": _wrap_begin_combo,
        "calc_text_size": _wrap_calc_text_size,
    }
    target = cast("Any", imgui)
    for name in WRAPPED_FUNCTIONS:
        orig = getattr(target, name)
        _originals[name] = orig
        setattr(target, name, wrappers[name](orig))


def uninstall() -> None:
    """Restore the original ImGui functions (primarily for tests)."""
    target = cast("Any", imgui)
    for name, orig in _originals.items():
        setattr(target, name, orig)
    _originals.clear()
