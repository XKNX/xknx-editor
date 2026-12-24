"""What a device shows and offers: pages of values and tables, and the actions on them.

Labels are English texts the user interface translates. A value is shown as it is, except a
:class:`Label`, which is translated too.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from xknxeditor.vendor.ibus.bus import Bus


class IbusError(Exception):
    """The device refused, did not answer or answered something else."""


@dataclass(frozen=True)
class Label:
    """A text from a fixed set (a state, a type) that the user interface translates."""

    text: str

    def __str__(self) -> str:
        return self.text


Value = bool | int | float | str | Label | None
ParamValue = bool | int | float


@dataclass(frozen=True)
class Choice:
    value: int
    label: str


@dataclass(frozen=True)
class Param:
    """An input of an action or an editable table cell. Without a ``default`` it starts at
    the first value it takes: false, the first choice, or the minimum when 0 is out of
    range."""

    key: str
    label: str
    kind: Literal["int", "float", "choice", "bool"] = "int"
    minimum: float = 0
    maximum: float = 255
    choices: tuple[Choice, ...] = ()
    default: ParamValue = 0
    unit: str = ""

    def __post_init__(self) -> None:
        if type(self.default) is int and self.default == 0:
            first: ParamValue = 0
            if self.kind == "bool":
                first = False
            elif self.kind == "choice" and self.choices:
                if all(c.value != 0 for c in self.choices):
                    first = self.choices[0].value
            elif not self.minimum <= 0 <= self.maximum:
                first = int(self.minimum) if self.kind == "int" else self.minimum
            object.__setattr__(self, "default", first)
        self.check(self.default)

    def check(self, value: object) -> ParamValue:
        """``value`` as this input takes it; ValueError when it is out of range."""
        if self.kind == "bool":
            if type(value) is not bool:
                raise ValueError(f"{self.key} must be true or false")
            return value
        if self.kind == "choice":
            if type(value) is not int or value not in {c.value for c in self.choices}:
                raise ValueError(
                    f"{self.key} must be one of "
                    + ", ".join(str(c.value) for c in self.choices)
                )
            return value
        if type(value) is bool or not isinstance(value, int | float):
            raise ValueError(f"{self.key} must be a number")
        if self.kind == "int" and (isinstance(value, float) and not value.is_integer()):
            raise ValueError(f"{self.key} must be a whole number")
        if not math.isfinite(value) or not self.minimum <= value <= self.maximum:
            raise ValueError(
                f"{self.key} must be between {_number(self.minimum)} and "
                f"{_number(self.maximum)}"
            )
        return int(value) if self.kind == "int" else float(value)


def _version(version: int) -> str:
    return f"{version >> 4}.{version & 0xF}"


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


@dataclass(frozen=True)
class Action:
    """Something the device is asked to do. ``changes`` actions change the installation
    (they need the user's consent to changes); ``confirm`` is asked before running; after a
    ``renumbers`` action the rows may stand for other devices (swapped addresses)."""

    key: str
    label: str
    params: tuple[Param, ...] = ()
    changes: bool = True
    confirm: str = ""
    renumbers: bool = False

    def check(self, args: Mapping[str, object]) -> dict[str, ParamValue]:
        unknown = set(args) - {p.key for p in self.params}
        if unknown:
            raise ValueError(f"Unknown argument {sorted(unknown)[0]} of {self.key}")
        return {p.key: p.check(args.get(p.key, p.default)) for p in self.params}


STORE_SCENE_CONFIRM = (
    "The current state replaces what is stored for the scene. Store the scene?"
)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    unit: str = ""


@dataclass(frozen=True)
class Values:
    """Labelled values, one per line."""

    key: str
    title: str
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    unit: str = ""
    # Editable cells: the table's ``apply`` action writes what was changed.
    edit: Param | None = None


@dataclass(frozen=True)
class Table:
    """Rows of the same kind (ECGs, groups, inputs); ``actions`` run on one row."""

    key: str
    title: str
    columns: tuple[Column, ...]
    actions: tuple[Action, ...] = ()
    apply: Action | None = None


Block = Values | Table


@dataclass(frozen=True)
class Page:
    key: str
    title: str
    blocks: tuple[Block, ...] = ()
    actions: tuple[Action, ...] = ()
    # A page about one item at a time (an ECG, a group): the input that chooses it.
    item: Param | None = None

    def __post_init__(self) -> None:
        blocks = [block.key for block in self.blocks]
        actions = [action.key for action in self.actions] + [
            action.key
            for block in self.blocks
            if isinstance(block, Table)
            for action in (*block.actions, *((block.apply,) if block.apply else ()))
        ]
        for kind, keys in (("block", blocks), ("action", actions)):
            if len(keys) != len(set(keys)):
                raise ValueError(f"The {kind} keys of page {self.key} are not unique")

    def block(self, key: str) -> Block:
        for block in self.blocks:
            if block.key == key:
                return block
        raise ValueError(f"Unknown block {key} on page {self.key}")

    def action(self, key: str) -> tuple[Action, Table | None]:
        """The page action or row action ``key``, and the table of a row action."""
        for action in self.actions:
            if action.key == key:
                return action, None
        for block in self.blocks:
            if isinstance(block, Table):
                for action in (
                    *block.actions,
                    *((block.apply,) if block.apply else ()),
                ):
                    if action.key == key:
                        return action, block
        raise ValueError(f"Unknown action {key} on page {self.key}")


@dataclass(frozen=True)
class Row:
    key: str
    label: Value
    cells: Mapping[str, Value] = field(default_factory=dict[str, Value])


@dataclass
class PageState:
    """What a page shows: values per block and field, rows per table, and warnings."""

    values: dict[str, dict[str, Value]] = field(
        default_factory=dict[str, dict[str, Value]]
    )
    rows: dict[str, list[Row]] = field(default_factory=dict[str, list[Row]])
    notes: list[Label] = field(default_factory=list[Label])


@dataclass(frozen=True)
class ReportPart:
    """One part of a report: ``state`` shown as ``page`` shows it, under ``heading``."""

    heading: Label
    page: Page
    state: PageState


@dataclass(frozen=True)
class Report:
    """What an action that writes a report gives: ``name`` is the suggested file name
    without extension."""

    name: str
    parts: tuple[ReportPart, ...]


Edits = Mapping[str, Mapping[str, ParamValue]]


@dataclass(frozen=True)
class Product:
    """The ABB name of an application, e.g. ``DG/S 2.64.1.1``."""

    name: str
    channels: tuple[str, ...] = ()


class Device(ABC):
    """A device the tool knows, as one application version has it."""

    def __init__(self, product: Product, version: int) -> None:
        self.product = product
        self.version = version

    @property
    def channels(self) -> tuple[str, ...]:
        """The names of the outputs or channels the pages are shown for; empty for none."""
        return self.product.channels

    @abstractmethod
    def pages(self) -> tuple[Page, ...]: ...

    def page(self, key: str) -> Page:
        for page in self.pages():
            if page.key == key:
                return page
        raise ValueError(f"Unknown page {key}")

    async def identify(
        self, bus: Bus, number: int, version: int, manufacturers: Collection[int] = ()
    ) -> None:
        """Refuse a device at the address that does not run the project's application
        ``number`` in ``version`` of one of ``manufacturers`` (any when empty): the pages
        and requests are those of that version."""
        found = await bus.application()
        if found is None:
            raise IbusError("The device reports no application")
        maker, running, running_version = found
        if manufacturers and maker not in manufacturers:
            raise IbusError(
                f"The device runs an application of manufacturer {maker:04X}: is the "
                "individual address right?"
            )
        if running != number:
            raise IbusError(
                f"The device runs application {running:04X}, not {number:04X}: is the "
                "individual address right?"
            )
        if running_version != version:
            raise IbusError(
                f"The device runs version {_version(running_version)} of the "
                f"application, the project version {_version(version)}: program the "
                "device first"
            )

    def check_channel(self, channel: int) -> int:
        if type(channel) is not int or not 0 <= channel < max(1, len(self.channels)):
            raise ValueError("Unknown channel")
        return channel

    @abstractmethod
    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        """Read what ``page`` shows for ``channel`` (and ``item`` of a page about one
        item)."""

    @abstractmethod
    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | Report | None:
        """Run ``action`` (its arguments checked already) on ``row`` of a table, with the
        changed cells ``edits`` of a table's apply action, or on ``item`` of a page about
        one item; a page state when the action reads the page again, a report when it
        writes one."""
