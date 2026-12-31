"""What the pages of a manufacturer tab are made of, as plain values in the current language. The
tab's own module fills them, and each user interface draws them the same way for every tab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

InputValue = bool | int | float | str


@dataclass(frozen=True)
class ChoiceView:
    """A choice by its ``value``, which the user interface only hands back; ``group``: the heading
    it is listed under."""

    value: InputValue
    text: str
    group: str = ""


@dataclass(frozen=True)
class InputView:
    """A field to enter a value; ``value`` is None while a number entered is not valid, and when
    the device reported none (not a number, infinity). Then ``error`` says what to enter. A choice
    has none while what is set is not one of the choices.

    ``again``: also choosing the choice it has does something."""

    key: str
    kind: Literal["int", "float", "choice", "bool"]
    # Beside the field, with the unit.
    text: str
    value: InputValue | None
    minimum: float
    maximum: float
    choices: tuple[ChoiceView, ...]
    error: str
    again: bool = False


@dataclass(frozen=True)
class ActionView:
    """A button with its inputs. ``enabled``: it can be pressed now; if not, ``reason`` says why.
    ``note`` says what it does."""

    key: str
    text: str
    enabled: bool
    reason: str
    inputs: tuple[InputView, ...]
    note: str = ""


@dataclass(frozen=True)
class ValuesView:
    """Labelled values, one per line."""

    key: str
    title: str
    lines: tuple[tuple[str, str], ...]
    kind: Literal["values"] = "values"


@dataclass(frozen=True)
class ColumnView:
    """``choices``: what every drop-down of the column offers, before those of its own cell."""

    key: str
    text: str
    choices: tuple[ChoiceView, ...] = ()


@dataclass(frozen=True)
class CellView:
    """A cell of the ``column`` with this key: its text, with ``input`` a field, which can be used
    when ``editable``, or with ``action`` a button. A field with a ``text`` shows that for its
    value. ``note`` says more about the value."""

    column: str
    text: str
    input: InputView | None
    editable: bool
    note: str = ""
    action: ActionView | None = None


@dataclass(frozen=True)
class RowView:
    key: str
    text: str
    selected: bool
    cells: tuple[CellView, ...]


@dataclass(frozen=True)
class TableView:
    """Rows of the same kind; ``actions`` run on the selected row, ``apply`` writes the changed
    cells."""

    key: str
    title: str
    # After the first one, which names the row.
    columns: tuple[ColumnView, ...]
    rows: tuple[RowView, ...]
    # Which row is selected, or that one has to be; "" without row actions.
    selection: str = ""
    selected: str | None = None
    actions: tuple[ActionView, ...] = ()
    apply: ActionView | None = None
    can_discard: bool = False
    # The heading of the first column.
    row_title: str = "#"
    kind: Literal["table"] = "table"


@dataclass(frozen=True)
class Notice:
    kind: Literal["hint", "warning", "error"]
    text: str


@dataclass(frozen=True)
class QuestionView:
    """What to ask before an action runs; the answer goes back with ``number``."""

    number: int
    text: str
