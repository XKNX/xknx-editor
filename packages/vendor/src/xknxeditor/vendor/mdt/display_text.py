"""How wide a text is on the display of an MDT push button.

The displays use a proportional font and cut a text at its width in pixels: "iiiii" takes 25 px,
"WWWWW" 70 px. The Push Button Smart 55 also shows no more than a number of characters per field
(7 in a half tile, 13 on a line), however narrow they are. The widths in ``display-text-widths.json``
were measured on one device of each (its ``sources`` say what was measured and what derived), so a
width is an estimate: a text within ``margin`` of its field's width is reported as tight, not as
fitting. A text stands centred in its field; what is wider is cut off on both sides. Nothing here
refuses a text, it only tells how it will probably look.
"""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Literal

Status = Literal["fits", "tight", "too_wide"]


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
    # How close to its field's width a text is reported as tight rather than fitting (or too
    # wide), for the error of the measured widths.
    margin: float = 0.0
    # Applications (with version, e.g. M-0083_A-008A-28) whose function name parameters are
    # known, and the field of each one: its parameter reference without the application id
    # and module instance, e.g. UP-368_R-1201 or MD-2_UP-110_R-442.
    name_applications: tuple[str, ...] = ()
    # Order numbers (their beginning) of the devices whose display was measured: another
    # device on the same application, e.g. the Push Button Smart 60/63 on the Smart 55's, may
    # have another display and gets no widths.
    order_numbers: tuple[str, ...] = ()
    name_fields: Mapping[str, str] = field(default_factory=dict[str, str])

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
    margin: float = 0.0

    @property
    def too_many_chars(self) -> bool:
        return self.max_chars is not None and self.chars > self.max_chars

    @property
    def status(self) -> Status:
        """Too wide when the text is clearly wider than its field or has more characters than
        it shows, tight within ``margin`` of the field's width either way, else fits."""
        if self.too_many_chars or self.width > self.field + self.margin:
            return "too_wide"
        if self.width > self.field - self.margin:
            return "tight"
        return "fits"

    @property
    def fits(self) -> bool:
        """Clearly fits: neither tight nor too wide."""
        return self.status == "fits"

    @property
    def over(self) -> float:
        """How much wider than the field the text is (0 when it is not)."""
        return max(round(self.width - self.field, 1), 0.0)


@cache
def _fonts() -> dict[str, DisplayFont]:
    data = json.loads(
        files(__package__).joinpath("display-text-widths.json").read_text("utf-8")
    )
    fonts: dict[str, DisplayFont] = {}
    for key, entry in data.items():
        names = entry.get("function_names", {})
        fonts[key] = DisplayFont(
            key=key,
            programs=tuple(entry["programs"]),
            unit=entry["unit"],
            fields=dict(entry["fields"]),
            widths=dict(entry["widths"]),
            max_chars=dict(entry.get("max_chars", {})),
            margin=entry.get("margin", 0.0),
            name_applications=tuple(names.get("applications", ())),
            order_numbers=tuple(entry.get("order_numbers", ())),
            name_fields={
                ref: name for name in entry["fields"] for ref in names.get(name, ())
            },
        )
    return fonts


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
        margin=font.margin,
    )


# The module instance in a parameter reference, e.g. _M-3_MI-1 in ..._MD-2_M-3_MI-1_UP-110_R-442.
_INSTANCE = re.compile(r"_M-\d+_MI-\d+(?=_)")


@dataclass(frozen=True)
class FunctionNameFit:
    """A function name text against the display field it is shown in."""

    font: DisplayFont
    field: str
    fit: TextFit


def measured_device(font: DisplayFont, order_number: str | None) -> bool:
    """Whether the device with ``order_number`` is one whose display ``font`` was measured on."""
    if not order_number:
        return False
    number = order_number.strip().upper()
    return any(number.startswith(measured.upper()) for measured in font.order_numbers)


def function_name_fields(
    application_id: str, order_number: str | None
) -> tuple[DisplayFont, Mapping[str, str]] | None:
    """The display of ``application_id`` and the field of each of its function name texts, by
    parameter reference without application id and module instance; None for an application
    (or version of one) whose function name parameters are not known, and for a device
    (``order_number``) whose display was not measured."""
    font = display_for_application(application_id)
    if font is None or not any(
        application_id.startswith(app) for app in font.name_applications
    ):
        return None
    if not measured_device(font, order_number):
        return None
    return font, font.name_fields


def display_text_fits(
    application_id: str | None,
    order_number: str | None,
    parameters: Iterable[tuple[str, str]],
) -> dict[str, FunctionNameFit]:
    """The fit of each function name text among ``parameters`` ((ref id, value) of the visible
    parameters) of a device with the application ``application_id`` and the order number
    ``order_number``, by ref id; empty for other devices. The texts are found by their
    parameter references, so the product's language does not matter."""
    if application_id is None:
        return {}
    known = function_name_fields(application_id, order_number)
    if known is None:
        return {}
    font, fields = known
    prefix = application_id + "_"
    fits: dict[str, FunctionNameFit] = {}
    for ref_id, value in parameters:
        if not ref_id.startswith(prefix):
            continue
        name = fields.get(_INSTANCE.sub("", ref_id[len(prefix) :]))
        if name is not None:
            fits[ref_id] = FunctionNameFit(font, name, fit(value, font, name))
    return fits
