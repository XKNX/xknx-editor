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

# Common paired brackets (UAX #9 N0) and mirrored punctuation (L4).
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
_MIRROR_MAP: dict[str, str] = {
    **_BRACKET_PAIRS,
    **{close: opener for opener, close in _BRACKET_PAIRS.items()},
}
_BRACKET_CLOSERS: dict[str, str] = {
    close: opener for opener, close in _BRACKET_PAIRS.items()
}
# UAX #9 BD16 canonical equivalence: U+2329/U+3008 and U+232A/U+3009 pair interchangeably.
_CANONICAL_BRACKET: dict[str, str] = {
    "\u2329": "\u3008",
    "\u232a": "\u3009",
}
# UAX #9 BD16 maximum paired-bracket stack depth.
_MAX_BRACKET_DEPTH = 63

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
    """UAX #9 P2/P3 paragraph base level from the first strong directional character."""
    for ch in text:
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
            while k < len(chars) and unicodedata.bidirectional(chars[k]) == "NSM":
                types[k] = resolved
                k += 1


def _reorder_segment(segment: str, base_level: int) -> str:
    """Reorder a single isolate-free line segment according to UAX #9."""
    if not segment:
        return segment

    # Group combining marks with their base character so reversing never detaches niqqud.
    # LRM/RLM/ALM stay in raw_types as strong characters during resolution and emit "" at the end.
    clusters: list[str] = []
    raw_types: list[str] = []
    for ch in segment:
        strong_mark = _BIDI_STRONG_MARKS.get(ch)
        if strong_mark is not None:
            clusters.append("")
            raw_types.append(strong_mark)
            continue
        if ch in _BIDI_FORMAT_CONTROLS:
            continue
        cat = unicodedata.category(ch)
        if clusters and clusters[-1] and cat in ("Mn", "Mc", "Me"):
            clusters[-1] += ch
            continue
        cls = unicodedata.bidirectional(ch)
        if cls in ("BN", "LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"):
            continue
        clusters.append(ch)
        raw_types.append(cls)

    n = len(clusters)
    if n == 0:
        return ""

    embedding_dir = "R" if base_level & 1 else "L"
    sos = embedding_dir
    eos = embedding_dir
    types = list(raw_types)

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

    # N0: Paired brackets.
    base_chars = [c[0] if c else "" for c in clusters]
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

    # I1 / I2: Implicit embedding levels.
    levels = [base_level] * n
    if base_level & 1:
        for i, t in enumerate(types):
            if t in ("L", "EN", "AN"):
                levels[i] = base_level + 1
    else:
        for i, t in enumerate(types):
            if t == "R":
                levels[i] = base_level + 1
            elif t in ("EN", "AN"):
                levels[i] = base_level + 2

    # L1: Reset segment/paragraph separators (S, B), any WS preceding them, and trailing WS
    # at the end of the line to base_level.
    for i, raw in enumerate(raw_types):
        if raw in ("S", "B"):
            levels[i] = base_level
            k = i - 1
            while k >= 0 and raw_types[k] == "WS":
                levels[k] = base_level
                k -= 1
    for i in range(n - 1, -1, -1):
        if raw_types[i] in ("WS", "S", "B"):
            levels[i] = base_level
        else:
            break

    # L4: Mirror paired punctuation at odd levels.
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
    if not has_rtl(line):
        return line
    # Handle explicit Unicode directional isolates (LRI/RLI/FSI..PDI) cleanly if present.
    if "\u2066" in line or "\u2067" in line or "\u2068" in line:
        rebuilt: list[str] = []
        placeholders: dict[str, str] = {}
        i = 0
        n = len(line)
        token_idx = 0
        while i < n:
            ch = line[i]
            if ch in ("\u2066", "\u2067", "\u2068"):
                depth = 1
                j = i + 1
                while j < n and depth > 0:
                    if line[j] in ("\u2066", "\u2067", "\u2068"):
                        depth += 1
                    elif line[j] == "\u2069":
                        depth -= 1
                    j += 1
                inner = line[i + 1 : j - 1] if depth == 0 else line[i + 1 : j]
                inner_level = 0 if ch == "\u2066" else (1 if ch == "\u2067" else None)
                marker = chr(0xE000 + token_idx)
                token_idx += 1
                placeholders[marker] = _reorder_line(inner, inner_level)
                rebuilt.append(marker)
                i = j
            else:
                rebuilt.append(ch)
                i += 1
        outer_text = "".join(rebuilt)
        level = _detect_base_level(outer_text) if base_level is None else base_level
        result = _reorder_segment(outer_text, level)
        for marker, replacement in placeholders.items():
            result = result.replace(marker, replacement)
        return result

    level = _detect_base_level(line) if base_level is None else base_level
    return _reorder_segment(line, level)


def visual_order(text: str, *, base_level: int | None = 0) -> str:
    """Convert logical UTF-8 ``text`` into visual left-to-right order for ImGui rendering.

    Defaults to ``base_level=0`` (LTR UI container): leading addresses/prefixes such as
    ``"1/2/3  תאורה סלון"`` stay aligned on the left while RTL phrases and trailing numbers
    (``"חדר שינה 1"`` -> ``"1 הניש רדח"``) read naturally right-to-left.
    """
    if not has_rtl(text):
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
