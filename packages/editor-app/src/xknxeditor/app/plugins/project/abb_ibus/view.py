"""What the ABB i-bus tab shows of an :class:`AbbIbusSession`, as plain values in the current
language: a user interface draws them and calls the session with their keys."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from xknxeditor.app.plugins.project.abb_ibus.session import (
    AbbIbusSession,
    Entered,
    Snapshot,
    complete,
)
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.plugins.project.tab_blocks import (
    ActionView,
    CellView,
    ChoiceView,
    ColumnView,
    InputView,
    Notice,
    QuestionView,
    RowView,
    TableView,
    ValuesView,
)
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
        error=S.ENTER_NUMBER.format(
            minimum=format_value(param.minimum, label),
            maximum=format_value(param.maximum, label),
        )
        if value is None
        else "",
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
    why_not = _why_no_bus(session, now, connected)
    refused = page.item is not None and now.item is None
    current = None if refused else now.state

    def action_view(action: Action, why_not: str) -> ActionView:
        """``why_not``: why it cannot run besides the consent and its inputs, "" when it can."""
        inputs = session.action_inputs(key, action)
        if not why_not and action.changes and not now.allow_changes:
            why_not = S.ALLOW_FIRST
        if not why_not and complete(inputs) is None:
            why_not = S.VALID_FIRST
        return ActionView(
            key=action.key,
            text=action_text(action),
            enabled=not why_not,
            reason=why_not,
            inputs=tuple(input_view(p, inputs[p.key]) for p in action.params),
        )

    return PageView(
        key=key,
        seen=now.seen,
        channel=now.channel,
        item=None if page.item is None else input_view(page.item, now.item),
        can_choose=not why_not,
        can_read=not why_not and not refused,
        hint=S.READ_FIRST if current is None and not refused else "",
        notes=() if current is None else tuple(label(n.text) for n in current.notes),
        blocks=()
        if current is None
        else tuple(
            _values(block, current.values.get(block.key, {}))
            if isinstance(block, Values)
            else _table(
                block, current.rows.get(block.key, []), now, why_not, action_view
            )
            for block in page.blocks
        ),
        # Nothing can be done with an item that is not valid.
        actions=()
        if refused
        else tuple(action_view(action, why_not) for action in page.actions),
    )


def _why_no_bus(session: AbbIbusSession, now: Snapshot, connected: bool) -> str:
    """Why nothing can be sent to the device now, "" when it can."""
    if now.busy:
        return S.BUSY
    if not session.device.individual_address:
        return S.NO_ADDRESS
    return "" if connected else S.CONNECT_FIRST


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
    why_not: str,
    action_view: Callable[[Action, str], ActionView],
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
            ColumnView(c.key, label(c.label) + (f" ({c.unit})" if c.unit else ""))
            for c in table.columns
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
            action_view(action, why_not or (S.SELECT_ROW if row is None else ""))
            for action in table.actions
        ),
        apply=None
        if table.apply is None
        else action_view(
            table.apply,
            why_not
            or ("" if edits else S.NOTHING_CHANGED)
            or ("" if valid else S.VALID_FIRST),
        ),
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
