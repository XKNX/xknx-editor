"""What the pages of a manufacturer tab are made of, as plain values in the current language. The
tab's own module fills them, and each user interface draws them the same way for every tab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

InputValue = bool | int | float


@dataclass(frozen=True)
class ChoiceView:
    value: InputValue
    text: str


@dataclass(frozen=True)
class InputView:
    """A field to enter a value; ``value`` is None while a number entered is not valid, and when
    the device reported none (not a number, infinity). Then ``error`` says what to enter."""

    key: str
    kind: Literal["int", "float", "choice", "bool"]
    # Beside the field, with the unit.
    text: str
    value: InputValue | None
    minimum: float
    maximum: float
    choices: tuple[ChoiceView, ...]
    error: str


@dataclass(frozen=True)
class ActionView:
    """A button with its inputs. ``enabled``: it can be pressed now; if not, ``reason`` says why."""

    key: str
    text: str
    enabled: bool
    reason: str
    inputs: tuple[InputView, ...]


@dataclass(frozen=True)
class ValuesView:
    """Labelled values, one per line."""

    key: str
    title: str
    lines: tuple[tuple[str, str], ...]
    kind: Literal["values"] = "values"


@dataclass(frozen=True)
class ColumnView:
    key: str
    text: str


@dataclass(frozen=True)
class CellView:
    """A cell of the ``column`` with this key: its text, or with ``input`` a field, which can be
    used when ``editable``."""

    column: str
    text: str
    input: InputView | None
    editable: bool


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
    selection: str
    selected: str | None
    actions: tuple[ActionView, ...]
    apply: ActionView | None
    can_discard: bool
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
