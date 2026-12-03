"""How wide a text is on the display of an MDT push button.

The displays use a proportional font and cut a text at its width in pixels: "iiiii" takes 25 px,
"WWWWW" 70 px. The Push Button Smart 55 also shows no more than a number of characters per field
(7 in a half tile, 13 on a line), however narrow they are. The widths in ``display-text-widths.json``
were measured on the devices (pairs of each character photographed, the distance between them
taken). A text stands centred in its field; what is wider is cut off on both sides.
"""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class DisplayFont:
    """The character widths of one display, in ``unit``, and the widths of its text fields."""

    key: str
    # Manufacturer and application program, e.g. M-0083_A-008A.
    programs: tuple[str, ...]
    unit: str
    fields: Mapping[str, float]
    widths: Mapping[str, float]
    # The most characters a field shows, where the display has such a limit.
    max_chars: Mapping[str, int]

    @property
    def widest(self) -> float:
        """The width counted for a character that was not measured or is not shown."""
        return max(self.widths.values())


@dataclass(frozen=True)
class TextFit:
    width: float
    field: float
    unknown: str  # characters without a measured width, each counted as the widest one
    chars: int = 0
    max_chars: int | None = None  # None: the field has no character limit

    @property
    def fits(self) -> bool:
        if self.max_chars is not None and self.chars > self.max_chars:
            return False
        return self.width <= self.field

    @property
    def over(self) -> float:
        """How much wider than the field the text is (0 when it fits)."""
        return max(self.width - self.field, 0.0)


@cache
def _fonts() -> dict[str, DisplayFont]:
    data = json.loads(
        files(__package__).joinpath("display-text-widths.json").read_text("utf-8")
    )
    return {
        key: DisplayFont(
            key=key,
            programs=tuple(entry["programs"]),
            unit=entry["unit"],
            fields=dict(entry["fields"]),
            widths=dict(entry["widths"]),
            max_chars=dict(entry.get("max_chars", {})),
        )
        for key, entry in data.items()
    }


GLASS_PUSH_BUTTON_II_SMART = _fonts()["glass_push_button_ii_smart"]
PUSH_BUTTON_SMART_55 = _fonts()["push_button_smart_55"]
DISPLAYS = (GLASS_PUSH_BUTTON_II_SMART, PUSH_BUTTON_SMART_55)


def display_for_application(application_id: str) -> DisplayFont | None:
    """The display of the MDT application program ``application_id`` (any version), if its
    widths are known."""
    match = re.match(r"M-0083_A-[0-9A-F]{4}", application_id)
    if match is None:
        return None
    return next((d for d in DISPLAYS if match[0] in d.programs), None)


def unknown_characters(text: str, font: DisplayFont) -> str:
    seen: dict[str, None] = {}
    for char in text:
        if char not in font.widths:
            seen[char] = None
    return "".join(seen)


def text_width(text: str, font: DisplayFont) -> float:
    """The width of ``text`` in the font's unit; an unknown character counts as the widest."""
    total = sum(font.widths.get(char, font.widest) for char in text)
    return round(total, 1)


def fit(text: str, font: DisplayFont, field: str) -> TextFit:
    """``text`` against the field ``field`` of the display (KeyError for a field it lacks)."""
    return TextFit(
        width=text_width(text, font),
        field=font.fields[field],
        unknown=unknown_characters(text, font),
        chars=len(text),
        max_chars=font.max_chars.get(field),
    )


# The parameter that chooses the button function says how wide the function name is shown:
# one button gets half a tile, a button pair the whole width. German and English labels.
_HALF = ("einzel-tastenfunktion", "single button function")
_FULL = ("zwei-tastenfunktion", "two button function", "dual button function")
_TEXT = ("text",)


def button_text_fields(rows: Iterable[tuple[str, str, bool]]) -> dict[str, str]:
    """The field ("half" or "full") of each function name text of a Glass Push Button II Smart.

    ``rows`` are the visible parameters in their order as (ref id, label, is a text). A text
    labelled "Text" gets the field of the button function chosen last before it.
    """
    fields: dict[str, str] = {}
    current: str | None = None
    for ref_id, label, is_text in rows:
        name = label.strip().lower()
        if name in _HALF:
            current = "half"
        elif name in _FULL:
            current = "full"
        elif is_text and name in _TEXT and current is not None:
            fields[ref_id] = current
    return fields
