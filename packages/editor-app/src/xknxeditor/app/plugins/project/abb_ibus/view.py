"""What the ABB i-bus tab shows of an :class:`AbbIbusSession`, as plain values in the current
language: a user interface draws them and calls the session with their keys."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from xknxeditor.app.plugins.project.abb_ibus.session import (
    AbbIbusSession,
    Entered,
    Snapshot,
    complete,
)
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.programming_abb_ibus import format_value, ibus_device
from xknxeditor.vendor.ibus import missing_descriptions
from xknxeditor.vendor.ibus.model import (
    Action,
    Label,
    Param,
    ParamValue,
    Row,
    Table,
    Value,
    Values,
)


@dataclass(frozen=True)
class ChoiceView:
    value: ParamValue
    text: str


@dataclass(frozen=True)
class InputView:
    """A field to enter a value; ``value`` is None while a number entered is not valid, and when
    the device reported none (not a number, infinity)."""

    key: str
    kind: Literal["int", "float", "choice", "bool"]
    # Beside the field, with the unit.
    text: str
    value: ParamValue | None
    minimum: float
    maximum: float
    choices: tuple[ChoiceView, ...]


@dataclass(frozen=True)
class ActionView:
    """A button with its inputs. ``enabled``: it can be pressed now."""

    key: str
    text: str
    enabled: bool
    inputs: tuple[InputView, ...]


@dataclass(frozen=True)
class ValuesView:
    """Labelled values, one per line."""

    key: str
    title: str
    lines: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class CellView:
    """A cell: its text, or with ``input`` a field, which can be used when ``editable``."""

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
    columns: tuple[str, ...]
    rows: tuple[RowView, ...]
    # Which row is selected, or that one has to be; "" without row actions.
    selection: str
    selected: str | None
    actions: tuple[ActionView, ...]
    apply: ActionView | None
    can_discard: bool


@dataclass(frozen=True)
class PageView:
    """A page as it is now. ``seen`` goes back with what the user does on it."""

    key: str
    seen: int
    channel: int
    # The one item (a lamp, a group) the page is about.
    item: InputView | None
    can_choose: bool
    can_read: bool
    # The page has to be read first; "" when it was.
    hint: str
    notes: tuple[str, ...]
    blocks: tuple[ValuesView | TableView, ...]
    actions: tuple[ActionView, ...]


@dataclass(frozen=True)
class Notice:
    kind: Literal["hint", "warning", "error"]
    text: str


@dataclass(frozen=True)
class QuestionView:
    """What to ask before an action runs; the answer goes back with ``number``."""

    number: int
    text: str


@dataclass(frozen=True)
class TabLabels:
    """The texts that are the same for every device."""

    channel: str
    read: str
    auto_refresh: str
    allow_changes: str
    allow_changes_warning: str
    discard_changes: str
    confirm: str
    proceed: str
    cancel: str
    load_descriptions: str
    load_descriptions_hint: str
    reading_descriptions: str


@dataclass(frozen=True)
class TabView:
    """The tab around its pages."""

    about: str
    # The device descriptions the device lacks; "" when it lacks none.
    descriptions_needed: str
    # An operation runs: nothing but the choice of the page can be used.
    busy: bool
    channels: tuple[str, ...]
    channel: int
    allow_changes: bool
    auto_refresh: bool
    notices: tuple[Notice, ...]
    question: QuestionView | None
    # Their keys and titles.
    pages: tuple[tuple[str, str], ...]
    labels: TabLabels


def value_text(value: Value, unit: str = "") -> str:
    """A value as the tab shows it."""
    return format_value(value, label, unit)


def param_text(param: Param) -> str:
    """The text beside an input, with its unit."""
    text = label(param.label)
    return f"{text} ({param.unit})" if param.unit else text


def action_text(action: Action) -> str:
    """An action's button: one that asks first ends with "…"."""
    text = label(action.label)
    return f"{text}…" if action.confirm and not text.endswith("…") else text


def input_view(param: Param, value: ParamValue | None) -> InputView:
    if isinstance(value, float) and not math.isfinite(value):
        value = None
    choices = [ChoiceView(c.value, label(c.label)) for c in param.choices]
    if (
        param.kind == "choice"
        and value is not None
        and value not in {c.value for c in choices}
    ):
        # A value the device reported that is not a choice stays as it is.
        choices.append(ChoiceView(value, value_text(value)))
    return InputView(
        key=param.key,
        kind=param.kind,
        text=param_text(param),
        value=value,
        minimum=param.minimum,
        maximum=param.maximum,
        choices=tuple(choices),
    )


def tab_view(session: AbbIbusSession, *, connected: bool) -> TabView:
    """What is around the pages; ``connected``: the bus can be reached."""
    device = session.device
    found = ibus_device(device.app.id if device.app else None)
    if found is None:
        raise ValueError("Not a device of the ABB i-bus Tool")
    missing = missing_descriptions(found)
    notices: list[Notice] = []
    if not device.individual_address:
        notices.append(Notice("hint", S.NO_ADDRESS))
    elif not connected:
        notices.append(Notice("hint", S.CONNECT_FIRST))
    busy, error, outdated = session.status()
    if error:
        notices.append(Notice("error", error))
    if outdated and not busy and error != S.ADDRESSES_CHANGED:
        notices.append(Notice("warning", S.ADDRESSES_CHANGED))
    question = session.question
    return TabView(
        about=f"{found.product.name}: {S.NOT_VERIFIED}",
        descriptions_needed="" if missing is None else label(missing.text),
        busy=busy,
        channels=found.channels,
        channel=session.channel,
        allow_changes=session.allow_changes,
        auto_refresh=session.auto_refresh,
        notices=tuple(notices),
        question=None
        if question is None
        else QuestionView(question.number, label(question.action.confirm)),
        pages=tuple((page.key, label(page.title)) for page in found.pages()),
        labels=TabLabels(
            channel=S.CHANNEL,
            read=S.READ,
            auto_refresh=S.AUTO_REFRESH,
            allow_changes=S.ALLOW_CHANGES_OPTION,
            allow_changes_warning=S.ALLOW_CHANGES_WARNING,
            discard_changes=S.DISCARD_CHANGES,
            confirm=S.CONFIRM_TITLE,
            proceed=S.CONTINUE,
            cancel=S.CANCEL,
            load_descriptions=S.LOAD_DESCRIPTIONS,
            load_descriptions_hint=S.DESCRIPTIONS_HINT,
            reading_descriptions=S.READING_DESCRIPTIONS,
        ),
    )


def page_view(session: AbbIbusSession, key: str, *, connected: bool) -> PageView:
    """The page ``key`` for the channel and the item chosen."""
    page = session.definition(key)
    now = session.snapshot(key)
    usable = connected and bool(session.device.individual_address) and not now.busy
    refused = page.item is not None and now.item is None
    current = None if refused else now.state

    def action_view(action: Action, enabled: bool) -> ActionView:
        inputs = session.action_inputs(key, action)
        return ActionView(
            key=action.key,
            text=action_text(action),
            enabled=enabled
            and (now.allow_changes or not action.changes)
            and complete(inputs) is not None,
            inputs=tuple(input_view(p, inputs[p.key]) for p in action.params),
        )

    return PageView(
        key=key,
        seen=now.seen,
        channel=now.channel,
        item=None if page.item is None else input_view(page.item, now.item),
        can_choose=usable,
        can_read=usable and not refused,
        hint=S.READ_FIRST if current is None and not refused else "",
        notes=() if current is None else tuple(label(n.text) for n in current.notes),
        blocks=()
        if current is None
        else tuple(
            _values(block, current.values.get(block.key, {}))
            if isinstance(block, Values)
            else _table(
                block, current.rows.get(block.key, []), now, usable, action_view
            )
            for block in page.blocks
        ),
        # Nothing can be done with an item that is not valid.
        actions=()
        if refused
        else tuple(action_view(action, usable) for action in page.actions),
    )


def _values(block: Values, values: Mapping[str, Value]) -> ValuesView:
    return ValuesView(
        key=block.key,
        title=label(block.title),
        lines=tuple(
            (label(field.label), value_text(values[field.key], field.unit))
            for field in block.fields
            if field.key in values
        ),
    )


def _table(
    table: Table,
    rows: list[Row],
    now: Snapshot,
    usable: bool,
    action_view: Callable[[Action, bool], ActionView],
) -> TableView:
    selected = now.selected.get(table.key)
    row = next((r for r in rows if r.key == selected), None)
    edits = now.edits.get(table.key, {})
    valid = all(complete(cells) is not None for cells in edits.values())
    editable = now.allow_changes and not now.busy
    selection = ""
    if table.actions:
        selection = (
            S.SELECT_ROW
            if row is None
            else S.SELECTED_ROW.format(row=value_text(row.label))
        )
    return TableView(
        key=table.key,
        title=label(table.title),
        columns=tuple(
            label(c.label) + (f" ({c.unit})" if c.unit else "") for c in table.columns
        ),
        rows=tuple(
            RowView(
                r.key,
                value_text(r.label),
                r.key == selected,
                _cells(table, r, edits.get(r.key, {}), editable),
            )
            for r in rows
        ),
        selection=selection,
        selected=None if row is None else row.key,
        actions=tuple(
            action_view(action, usable and row is not None) for action in table.actions
        ),
        apply=None
        if table.apply is None
        else action_view(table.apply, usable and bool(edits) and valid),
        can_discard=bool(edits) and not now.busy,
    )


def _cells(
    table: Table, row: Row, changed: Entered, editable: bool
) -> tuple[CellView, ...]:
    cells: list[CellView] = []
    for column in table.columns:
        value = row.cells.get(column.key)
        if column.edit is None or value is None or isinstance(value, str | Label):
            cells.append(CellView(column.key, value_text(value), None, False))
            continue
        field = input_view(column.edit, changed.get(column.key, value))
        cells.append(CellView(column.key, "", field, editable))
    return tuple(cells)
