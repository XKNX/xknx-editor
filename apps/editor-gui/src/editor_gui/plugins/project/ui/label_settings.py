"""What Tools > Labels remembers on this computer (``labels.json``): the fields, the kind of output
and the measures of a sheet of one's own. Not the first label to print: it belongs to the sheet that
is in the printer now."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from typing import Any, Literal, cast

from editor_gui.plugins.project.ui import label_render
from xknxeditor.app.settings import load_settings, save_changed_settings

LabelOutput = Literal["csv", "sheet", "legend"]
OUTPUTS: tuple[LabelOutput, ...] = ("csv", "sheet", "legend")

_SETTINGS = "labels"
# The most columns or rows a stored sheet has: with more, a label is not even 2 mm wide.
_MOST_LABELS = 150
# The longest stored measure: the height of the page.
_LONGEST_MM = label_render.LabelSheet.page_h_mm


@dataclass(frozen=True)
class LabelSettings:
    """``fields`` are ids of :data:`label_render.FIELD_IDS` in their order."""

    fields: tuple[str, ...] = tuple(
        label_render.order_fields(set(label_render.DEFAULT_FIELDS))
    )
    output: LabelOutput = "csv"
    own_sheet: bool = False
    cols: int = label_render.CustomGrid.cols
    rows: int = label_render.CustomGrid.rows
    label_w_mm: float = label_render.CustomGrid.label_w_mm
    label_h_mm: float = label_render.CustomGrid.label_h_mm
    margin_top_mm: float = label_render.CustomGrid.margin_top_mm
    margin_left_mm: float = label_render.CustomGrid.margin_left_mm
    gap_x_mm: float = label_render.CustomGrid.gap_x_mm
    gap_y_mm: float = label_render.CustomGrid.gap_y_mm

    def stored(self) -> dict[str, Any]:
        return {**asdict(self), "fields": list(self.fields)}


def _fields(value: object) -> bool:
    if not isinstance(value, list):
        return False
    names = cast(list[object], value)
    # None chosen is a choice too, but not when the list holds only what no field is called.
    return not names or any(name in label_render.FIELD_IDS for name in names)


def _count(value: object) -> bool:
    return type(value) is int and 1 <= value <= _MOST_LABELS


def _length(value: object) -> bool:
    return _distance(value) and cast(float, value) > 0


def _distance(value: object) -> bool:
    """A margin or a gap. A negative one can make up for a printer that is not exact."""
    return type(value) in (int, float) and abs(cast(float, value)) <= _LONGEST_MM


_VALID: dict[str, Callable[[object], bool]] = {
    "fields": _fields,
    "output": lambda value: value in OUTPUTS,
    "own_sheet": lambda value: isinstance(value, bool),
    "cols": _count,
    "rows": _count,
    "label_w_mm": _length,
    "label_h_mm": _length,
    "margin_top_mm": _distance,
    "margin_left_mm": _distance,
    "gap_x_mm": _distance,
    "gap_y_mm": _distance,
}


def from_stored(data: dict[str, Any]) -> LabelSettings:
    """The settings in ``data``. Each value that is missing or makes no sense is the default."""
    valid = {
        field.name: data[field.name]
        for field in fields(LabelSettings)
        if field.name in data and _VALID[field.name](data[field.name])
    }
    if "fields" in valid:
        chosen = {name for name in valid["fields"] if isinstance(name, str)}
        valid["fields"] = tuple(label_render.order_fields(chosen))
    return LabelSettings(**valid)


def load_label_settings() -> LabelSettings:
    return from_stored(load_settings(_SETTINGS))


def save_label_settings(settings: LabelSettings) -> None:
    save_changed_settings(_SETTINGS, settings.stored(), LabelSettings().stored())
