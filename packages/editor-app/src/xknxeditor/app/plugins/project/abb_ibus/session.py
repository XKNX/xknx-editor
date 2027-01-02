"""Using an ABB i-bus Tool device page by page, without a user interface: what was read, the
changes not written, the consent to changes, the question before an action and the periodic
refresh. A user interface shows the state and calls the methods."""

from __future__ import annotations

import functools
import itertools
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.plugins.project.messages import S as PROJECT
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.tab_blocks import InputValue
from xknxeditor.app.programming_abb_ibus import (
    GuardedOperation,
    ibus_device,
    keep_descriptions,
    prepare_operation,
    report_text,
    with_lamp_numbers,
)
from xknxeditor.app.project_session import SessionWatch
from xknxeditor.app.settings import config_dir
from xknxeditor.vendor.ibus import missing_descriptions, read_descriptions
from xknxeditor.vendor.ibus.bus import Programmer
from xknxeditor.vendor.ibus.model import (
    Action,
    Page,
    PageState,
    Param,
    ParamValue,
    Report,
    Table,
)
from xknxeditor.vendor.ibus.model import Device as IbusDevice

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService

# Device, operation, its name, called once it has ended, whether it writes, whether it is a
# periodic refresh. Returns its entry in the queue, which tells how it ended, None when the
# device is gone.
Runner = Callable[
    [
        Device,
        Callable[[Programmer], Awaitable[object]],
        str,
        Callable[[], None],
        bool,
        bool,
    ],
    QueueItem | None,
]

REFRESH_SECONDS = 5.0
# Page, channel and item a state was read for.
ViewKey = tuple[str, int, ParamValue | None]
# A table of such a page.
TableKey = tuple[str, int, ParamValue | None, str]
# The values of fields by their keys, None for a number that is not valid: no action that uses it
# starts.
Entered = dict[str, ParamValue | None]


def _entered(param: Param, value: object) -> ParamValue | None:
    """``value`` as ``param`` takes it, None when it does not."""
    try:
        return param.check(value)
    except ValueError:
        return None


class ChangesNotAllowed(ValueError):
    """An action that changes the installation was started without the user's consent."""


def complete(entered: Mapping[str, ParamValue | None]) -> dict[str, ParamValue] | None:
    """``entered``, None when one of its numbers is not valid."""
    values = {key: value for key, value in entered.items() if value is not None}
    return values if len(values) == len(entered) else None


def _not_done(operation: QueueItem, error: str) -> str:
    """Why an ended operation did not do what was asked, "" when it did. ``error`` is what the
    device answered; one refused before (Block Bus Writes, no connection) has only the queue's
    reason."""
    if operation.state is OperationState.CANCELED:
        return operation.message or PROJECT.OPERATION_CANCELED
    if operation.state is OperationState.FAILED:
        return error or operation.message or PROJECT.OPERATION_FAILED
    return error


@dataclass(frozen=True)
class Question:
    """What the user is asked before ``action`` runs, for exactly what was chosen then. The
    answer names it by its ``number``."""

    number: int
    page: str
    action: Action
    row: str | None
    args: Mapping[str, ParamValue]
    seen: int


@dataclass(frozen=True)
class Snapshot:
    """A page of a session at one moment; ``state`` is None until it was read. The changes not
    written and the selected rows are by table."""

    seen: int
    channel: int
    item: ParamValue | None
    busy: bool
    allow_changes: bool
    state: PageState | None
    edits: Mapping[str, Mapping[str, Entered]]
    selected: Mapping[str, str]


class AbbIbusSession:
    """One user's work on one device. The consent and the changes not written hold for this
    session only, not for another window or browser."""

    def __init__(self, sessions: AbbIbusSessions, device: Device) -> None:
        self._sessions = sessions
        self._lock = threading.Lock()
        self._run = 0
        # The queue's entry of the last operation, until how it ended was looked at.
        self._operation: QueueItem | None = None
        # Per channel, which addresses of the DALI devices (LampNumbers) what is kept is for.
        self._versions: dict[int, int] = {}
        # Only this device of this project gets what the session sends: a session kept beyond a
        # change of either is refused.
        self._target = (
            sessions.project.generation,
            device.node_id,
            device.app.id if device.app else "",
            device.individual_address,
        )
        self.device = device
        # Another number whenever a row, an item or the channel may stand for something else. A
        # user interface hands back the one its page was drawn with, so that a late click cannot
        # reach another lamp, nor another device: no session has the number of another one.
        self.seen = sessions.number()
        self.channel = 0
        # The page shown, which the periodic refresh reads.
        self.page = ""
        self.busy = False
        self.error = ""
        self.allow_changes = False
        self.auto_refresh = False
        self.finished = 0.0
        self.question: Question | None = None
        self.pages: dict[ViewKey, PageState] = {}
        # Changed cells not written yet, per table: row -> column -> value.
        self.edits: dict[TableKey, dict[str, Entered]] = {}
        # The inputs of the actions and items, per page and action.
        self.inputs: dict[tuple[str, str], Entered] = {}
        self.items: Entered = {}
        self.selected: dict[TableKey, str] = {}
        # Channels whose rows were dropped as the devices may have other addresses now.
        self.outdated: set[int] = set()
        # The device lacked device descriptions when it was looked at last.
        self.lacking = False
        # A report read from the device, not taken for saving yet.
        self.report: Report | None = None

    # --- what the user chooses and enters -----------------------------------

    def choose_channel(self, channel: int) -> None:
        if channel != self.channel:
            self.channel = channel
            self.seen = self._sessions.number()
            self.question = None
        with self._lock:
            self._drop_outdated(channel)

    def item(self, page: str) -> ParamValue | None:
        """The item ``page`` is about; None for a page without one, and while what is entered
        is no valid number."""
        found = self.definition(page)
        return None if found.item is None else self.items.get(page, found.item.default)

    def choose_item(self, page: str, item: InputValue | None) -> None:
        param = self.definition(page).item
        if param is None:
            raise ValueError(f"{page} is not about one item")
        chosen = _entered(param, item)
        if page not in self.items or self.items[page] != chosen:
            self.items[page] = chosen
            self.seen = self._sessions.number()
            self.question = None

    def _view(self, page: str) -> ViewKey:
        return (page, self.channel, self.item(page))

    def snapshot(self, page: str) -> Snapshot:
        """``page`` as it is now, not mixed with what an operation ending meanwhile changes."""
        view = self._view(page)
        with self._lock:
            return Snapshot(
                seen=self.seen,
                channel=self.channel,
                item=view[2],
                busy=self.busy,
                allow_changes=self.allow_changes,
                state=self.pages.get(view),
                edits={
                    key[3]: {row: dict(cells) for row, cells in rows.items()}
                    for key, rows in self.edits.items()
                    if key[:3] == view
                },
                selected={k[3]: r for k, r in self.selected.items() if k[:3] == view},
            )

    def status(self) -> tuple[bool, str, bool]:
        """Whether an operation runs, the error, and whether the rows of the channel were
        dropped as its devices may have other addresses now."""
        with self._lock:
            return self.busy, self.error, self.channel in self.outdated

    def allow(self, changes: bool) -> None:
        """The user's consent to actions that change the installation, or its end."""
        self.allow_changes = changes
        if not changes:
            self.question = None

    def action_inputs(self, page: str, action: Action) -> Entered:
        """What is entered for ``action``, its defaults at first."""
        return self.inputs.setdefault(
            (page, action.key), {p.key: p.default for p in action.params}
        )

    def enter(self, page: str, action: str, key: str, value: InputValue | None) -> None:
        """Enter ``value`` in the input ``key`` of ``action``."""
        chosen, _ = self.definition(page).action(action)
        param = next((p for p in chosen.params if p.key == key), None)
        if param is None:
            raise ValueError(f"{action} has no input {key}")
        self.action_inputs(page, chosen)[key] = _entered(param, value)

    def select(self, page: str, table: str, row: str, *, seen: int) -> None:
        key = (*self._view(page), table)
        with self._lock:
            if not self._is_old(seen):
                self.selected[key] = row

    def edit(
        self,
        page: str,
        table: str,
        row: str,
        column: str,
        value: InputValue | None,
        *,
        seen: int,
    ) -> None:
        """Keep the changed cell until it is written; one set back to what was read is no
        change. Nothing can be changed while an operation runs, as it may write the cells."""
        view = self._view(page)
        block = self.definition(page).block(table)
        columns = block.columns if isinstance(block, Table) else ()
        param = next((c.edit for c in columns if c.key == column), None)
        with self._lock:
            if self.busy or self._is_old(seen):
                return
            shown = self.pages.get(view)
            read = next(
                (
                    found.cells.get(column)
                    for found in (shown.rows.get(table, []) if shown else [])
                    if found.key == row
                ),
                None,
            )
            if read is None or param is None:
                raise ValueError(f"No cell {column} in the row {row} of {table}")
            self.question = None
            rows = self.edits.setdefault((*view, table), {})
            cells = rows.setdefault(row, {})
            if value == read:
                cells.pop(column, None)
            else:
                cells[column] = _entered(param, value)
            if not cells:
                del rows[row]
            if not rows:
                del self.edits[(*view, table)]

    def discard(self, page: str, table: str, *, seen: int) -> None:
        key = (*self._view(page), table)
        with self._lock:
            if self._is_old(seen):
                return
            self.question = None
            self.edits.pop(key, None)

    # --- the bus ------------------------------------------------------------

    def read(self, page: str) -> None:
        self._start(page, S.READ)

    def run(self, page: str, action: str, row: str | None = None, *, seen: int) -> None:
        """Run ``action`` with what is entered, or ask first (``question``) when it is one to ask
        about. Nothing happens while an input holds no valid number, and for a page drawn
        before (``seen``) the error says so."""
        chosen, _ = self.definition(page).action(action)
        args = complete(self.action_inputs(page, chosen))
        if args is None or self.busy:
            return
        self._check_consent(chosen)
        with self._lock:
            if self._is_old(seen):
                return
        if chosen.confirm:
            self.question = Question(
                self._sessions.number(), page, chosen, row, args, seen
            )
            return
        self._start(page, label(chosen.label), action=action, args=args, row=row)

    def answer(self, number: int, yes: bool) -> None:
        """Answer the question ``number``: run its action, or drop it. Nothing happens when it
        is no longer the current ``question``."""
        asked = self.question
        if asked is None or asked.number != number:
            return
        self.question = None
        if not yes:
            return
        self._check_consent(asked.action)
        with self._lock:
            if self._is_old(asked.seen):
                return
        self._start(
            asked.page,
            label(asked.action.label),
            action=asked.action.key,
            args=asked.args,
            row=asked.row,
        )

    def update(self) -> None:
        """Take over how the last operation ended, and drop what is out of date: call it before
        the state is shown."""
        with self._lock:
            if not self.busy and self._operation is not None:
                self.error = _not_done(self._operation, self.error)
                self._operation = None
            lacking = missing_descriptions(self._device()) is not None
            if self.lacking and not lacking:
                # What was read without the descriptions is stale now.
                self.pages.clear()
            self.lacking = lacking
            self._drop_outdated(self.channel)

    def refresh(self, *, connected: bool, typing: bool = False) -> None:
        """Read the page shown again when that is due. A refresh locks the fields, so it waits
        while the user is ``typing``, or what is typed would be lost."""
        clock = self._sessions.clock
        if typing:
            with self._lock:
                self.finished = clock()
            return
        if (
            self.auto_refresh
            and self.page
            and connected
            and self.device.individual_address
            and not self.busy
            and self.question is None
            and clock() - self.finished >= REFRESH_SECONDS
            # A refresh never asks for a connection to be opened.
            and self._sessions.connection_open()
        ):
            self._start(self.page, S.READ, background=True)

    def take_report(self) -> tuple[str, str] | None:
        """The report read from the device, once: the suggested file name and its text."""
        with self._lock:
            report, self.report = self.report, None
        if report is None:
            return None
        return f"{report.name}.txt", report_text(
            report, label, self.device.name, self.device.individual_address
        )

    def definition(self, page: str) -> Page:
        return self._device().page(page)

    def _device(self) -> IbusDevice:
        found = ibus_device(self.device.app.id if self.device.app else None)
        if found is None:
            raise ValueError("Not a device of the ABB i-bus Tool")
        return found

    def _check_consent(self, action: Action) -> None:
        if action.changes and not self.allow_changes:
            raise ChangesNotAllowed(f"{action.key} needs the consent to changes")

    def _is_old(self, seen: int) -> bool:
        """Whether a page drawn with ``seen`` may show other rows than now; says so."""
        if seen == self.seen:
            return False
        self.error = S.ADDRESSES_CHANGED
        return True

    def _drop_outdated(self, channel: int) -> None:
        """Drop what was read, changed, selected and asked on ``channel`` when its DALI
        devices may have got other addresses since, also through MCP."""
        version = self._sessions.lamps.version(self.device.node_id, channel)
        if self._versions.setdefault(channel, version) == version:
            return
        self._versions[channel] = version
        pages = [k for k in self.pages if k[1] == channel]
        asked = self.question is not None and self.channel == channel
        if (
            pages
            or any(k[1] == channel for k in (*self.edits, *self.selected))
            or asked
        ):
            self.outdated.add(channel)
        for key in pages:
            del self.pages[key]
        self._forget(channel)
        if asked:
            self.question = None

    def _ended(self, run: int) -> None:
        with self._lock:
            if self._run == run:
                self.busy = False
                self.finished = self._sessions.clock()

    def _start(
        self,
        page: str,
        text: str,
        *,
        action: str | None = None,
        args: Mapping[str, ParamValue] | None = None,
        row: str | None = None,
        background: bool = False,
    ) -> None:
        """Read ``page`` or run one of its actions on the bus; ``background`` for a periodic
        refresh."""
        device = self.device
        app_id = device.app.id if device.app else None
        with self._lock:
            if self.busy:
                return
            channel = self.channel
            applied = ""
            page_action = renumbers = resets = False
            edits: dict[str, dict[str, ParamValue]] = {}
            try:
                definition = self.definition(page)
                item = self.item(page)
                if definition.item is not None and item is None:
                    return
                if action is not None:
                    chosen, table = definition.action(action)
                    page_action = table is None
                    renumbers = chosen.renumbers
                    # What every page of the channel shows may change, e.g. meters reset.
                    resets = page_action and chosen.changes
                    if (
                        table is not None
                        and table.apply is not None
                        and action == table.apply.key
                    ):
                        applied = table.key
                        cells = self.edits.get((page, channel, item, applied), {})
                        for key, entered in cells.items():
                            values = complete(entered)
                            if values is None:
                                return
                            edits[key] = values
                operation = prepare_operation(
                    app_id,
                    page,
                    channel=channel,
                    action=action,
                    args=args,
                    row=row,
                    edits=edits,
                    item=item,
                )
            except ValueError as exc:
                self.error = str(exc)
                return
            # What the user acts on was shown for these addresses.
            lamps = self._sessions.lamps
            version = self._versions.setdefault(
                channel, lamps.version(device.node_id, channel)
            )
            numbered = with_lamp_numbers(lamps, device.node_id, operation, version)
            self.busy = True
            self.error = ""
            self._operation = None
            self._run += 1
            run = self._run
        view: ViewKey = (page, channel, operation.item)

        def stale() -> None:
            self._drop_outdated(channel)
            # Also when the action failed: it may have run in part.
            if renumbers:
                self._forget(channel)
            if renumbers or resets:
                for key in [k for k in self.pages if k[1] == channel]:
                    del self.pages[key]
            if applied:
                # Some of the cells may be written, so what was read may be old.
                self.pages.pop(view, None)

        async def execute(programmer: Programmer) -> PageState | Report | None:
            try:
                result = await numbered(programmer)
            except BaseException as exc:
                with self._lock:
                    self.error = str(exc) or type(exc).__name__
                    stale()
                raise
            with self._lock:
                stale()
                if applied:
                    self.edits.pop((*view, applied), None)
                if isinstance(result, Report):
                    self.report = result
                elif result is not None:
                    if page_action:
                        # The device may now report other things under the same rows.
                        self._forget(channel, view)
                    self.pages[view] = result
                    self.outdated.discard(channel)
                    self._drop_edits(view, result)
            return result

        try:
            self._operation = self._sessions.run(
                device,
                GuardedOperation(self._sessions.project, self._target, execute),
                text,
                functools.partial(self._ended, run),
                operation.writes,
                background,
            )
        except Exception as exc:
            with self._lock:
                self.error = str(exc)
                self.busy = False

    def _forget(self, channel: int, view: ViewKey | None = None) -> None:
        """Drop the changes not written and the selected rows of every page of ``channel``, or
        only of ``view``."""
        self.seen = self._sessions.number()
        for store in (self.edits, self.selected):
            for key in [k for k in store if k[1] == channel]:
                if view is None or key[:3] == view:
                    del store[key]

    def _drop_edits(self, view: ViewKey, result: PageState) -> None:
        """Changes of rows gone are not kept."""
        for key, edits in list(self.edits.items()):
            if key[:3] != view:
                continue
            rows = {row.key for row in result.rows.get(key[3], [])}
            for row in [r for r in edits if r not in rows]:
                del edits[row]
            if not edits:
                del self.edits[key]


@dataclass
class AbbIbusSessions:
    """The sessions of one user interface, one per device, until another project opens or Save As."""

    run: Runner
    project: ProjectService
    connection_open: Callable[[], bool]
    clock: Callable[[], float] = time.monotonic
    _sessions: dict[tuple[int, str, str], AbbIbusSession] = field(
        default_factory=dict[tuple[int, str, str], AbbIbusSession]
    )
    _numbers: Iterator[int] = field(default_factory=lambda: itertools.count(1))

    def __post_init__(self) -> None:
        self._watch = SessionWatch(lambda: self.project.generation)

    def number(self) -> int:
        """A number that none of the sessions had before."""
        return next(self._numbers)

    @property
    def lamps(self) -> LampNumbers:
        return self.project.dali_lamps

    def __iter__(self) -> Iterator[AbbIbusSession]:
        return iter(self._sessions.values())

    def of(self, device: Device) -> AbbIbusSession:
        """The session of ``device``; a new one after its application or address changed, also
        when it gets back what it had: the consent was given for the device that was there."""
        if self._watch.switched():
            self._sessions.clear()
        key = (
            device.node_id,
            device.app.id if device.app else "",
            device.individual_address,
        )
        session = self._sessions.get(key)
        if session is None:
            for other in [k for k in self._sessions if k[0] == device.node_id]:
                self._sessions.pop(other).allow(False)
            session = self._sessions[key] = AbbIbusSession(self, device)
        session.device = device
        return session


def _in_thread[T](work: Callable[[], T]) -> Future[T]:
    future: Future[T] = Future()

    def run() -> None:
        try:
            future.set_result(work())
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, name="ibus-descriptions", daemon=True).start()
    return future


@dataclass
class DescriptionLoader:
    """Loads device descriptions from a file of the i-bus Tool, read in a thread."""

    folder: Callable[[], Path] = config_dir
    message: str = ""
    failed: bool = False
    _reading: Future[dict[str, bytes]] | None = None

    @property
    def reading(self) -> bool:
        return self._reading is not None

    def start(self, path: str) -> None:
        self.message = ""
        self._reading = _in_thread(functools.partial(read_descriptions, path))

    def update(self) -> None:
        """Load what was read, once the file is read."""
        if self._reading is None or not self._reading.done():
            return
        reading, self._reading = self._reading, None
        try:
            families = keep_descriptions(reading.result(), self.folder())
        except Exception as exc:
            # Whatever a damaged file raises.
            self.message = S.DESCRIPTIONS_FAILED.format(error=exc)
            self.failed = True
            return
        self.message = S.DESCRIPTIONS_NOT_FOR_DEVICE.format(
            families=", ".join(families)
        )
        self.failed = False
