"""A tiny FIFO that serialises the bus operations on devices ("Program", "Test Programming", a
device info readout, a parameter script, a restart, a master reset, a DALI run) onto the single KNX
bus slot.

The bus has one exclusive operation slot (``ConnectionService.begin_operation``), so a second
programming started while one runs would be rejected. This queue instead appends it and drains the
queue one device at a time, reusing the normal single-device path (``connection.program_device``)
verbatim — so slot handling, progress, the completion notice and commissioning recording are
unchanged.

Ended operations are kept in a history (newest first) until cleared.

Threading: ``enqueue``/``tick``/``cancel*`` run on the UI thread. The only callback
from the async loop thread is the future's completion, which is marshalled back onto the UI thread
via ``submit`` before advancing — so all state lives on and is mutated from the UI thread only.
"""

from __future__ import annotations

import asyncio
import datetime
import itertools
import math
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass, field
from enum import Enum
from threading import Lock
from typing import TYPE_CHECKING, Any, ClassVar

from xknxeditor.app.canceled_operation import CanceledWithHint, gira_lock_hint
from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.plugins.connection.service import (
    ConnectionService,
    DownloadProgress,
    EndedBusOperation,
    OperationNotStarted,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.preflight_names import TestedProject
from xknxeditor.download.errors import (
    PartialDownloadError,
    ProgrammingModeLeftOn,
    SerialNumberDeclined,
    SerialNumberTakenOver,
)
from xknxeditor.download.partial import FullDownloadDeclined
from xknxeditor.prod.script import AbortToken, ScriptAborted
from xknxeditor.proj.core.event_store import history_from

if TYPE_CHECKING:
    import threading
    from typing import Literal

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.ui import UiButton


FORCE_STOP_AFTER = 10.0


@dataclass(frozen=True)
class DownloadTarget:
    """Identity at confirmation. Reads and downloads can update the stored serial number."""

    generation: int
    node_id: int
    address: str | None
    app_id: str | None

    @classmethod
    def capture(cls, project: ProjectService, device: Device) -> DownloadTarget:
        return cls(
            project.download_generation,
            device.node_id,
            device.individual_address,
            device.app.id if device.app else None,
        )

    def matches(self, project: ProjectService) -> bool:
        device = project.find_device_by_node_id(self.node_id)
        return device is not None and self == self.capture(project, device)


@dataclass
class ScriptRun:
    """State of an online Button handler run ("Parameter Script" operation)."""

    button: UiButton
    progress: float | None = None
    text: str = ""
    cancel_requested_at: float | None = None
    abort: AbortToken = field(default_factory=AbortToken)
    # The parameters the handler stored so far, each with its value before the run and its last
    # value, by ref id; filled on the UI thread.
    changes: ChangeSet = field(default_factory=dict[str, tuple[str | None, str | None]])
    # What the handler logged (info/warn/error), as (level, message).
    log: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def record(self, changes: ChangeSet) -> None:
        """Add stored ``changes``, keeping the value a parameter had before the run."""
        for ref, (old, new) in changes.items():
            first = self.changes.get(ref)
            self.changes[ref] = (first[0] if first is not None else old, new)

    @property
    def canceled(self) -> bool:
        return self.cancel_requested_at is not None

    def cancel(self) -> None:
        if self.cancel_requested_at is None:
            self.cancel_requested_at = time.monotonic()

    def ignored_cancel_for(self) -> float:
        if self.cancel_requested_at is None:
            return 0.0
        return time.monotonic() - self.cancel_requested_at


@dataclass
class BusAction:
    """Any other bus operation on the device: a restart, a master reset, a DALI run. ``start``
    starts it (None: it could not start), ``text`` names it in the Operations panel, ``kind`` is
    its bus operation (``ConnectionService.begin_operation``)."""

    kind: str
    text: str
    start: Callable[[], Future[Any] | None] = field(repr=False)
    finish: Callable[[Any], Any] | None = field(default=None, repr=False)
    writes: bool = False
    ended: Callable[[], None] | None = field(default=None, repr=False)
    # ``text`` in English, for a bug report ("": as ``text``).
    english: str = ""
    # The erase code of a master reset.
    erase_code: int | None = None


@dataclass(frozen=True, slots=True)
class TestView:
    """The project as a test was started with it: what tells the classes of the differences
    found (``runtime_managed_addresses``, ``parameter_driven_bits``), its state's key, and what
    names the differences."""

    # Not a test case, whatever pytest makes of the name.
    __test__: ClassVar[bool] = False

    runtime: set[int]
    driven: Mapping[int, int]
    state_key: str
    project: TestedProject = field(default_factory=TestedProject)


class OperationState(Enum):
    WAITING = "waiting"
    RUNNING = "running"
    FINISHED = "finished"
    CANCELED = "canceled"
    FAILED = "failed"


# Counts on while the editor runs, also over a change of the project: no id is given twice.
_operation_ids = itertools.count(1)


# Compared by identity: two operations can have the same fields, and canceling one must not take
# the other out of the queue.
@dataclass(eq=False)
class QueueItem:
    node_id: int
    address: str
    name: str
    scope: DownloadScope | None
    # A partial download loads the medium configuration (the IP settings) too.
    medium_config: bool = False
    script: ScriptRun | None = None
    # A restart, a master reset or a DALI run instead of a download.
    action: BusAction | None = None
    state: OperationState = OperationState.WAITING
    message: str | None = None
    connection: str | None = None
    started_at: datetime.datetime | None = None
    ended_at: datetime.datetime | None = None
    # A device info readout instead of a download; True also reads the group communication.
    device_info: bool | None = None
    # The serial number it read is stored in the project when it is this device's.
    stores_serial_number: bool = True
    # A test of the programming in ``scope`` (reads the device, writes nothing) instead of a
    # download.
    test: bool = False
    # What a finished operation returned (the report of a test).
    result: Any = field(default=None, repr=False)
    # It ran to its end, but the device did not confirm it (a master reset, or an unload by one);
    # ``message`` says so.
    unconfirmed: bool = False
    # It could not start (no connection, writing to the bus blocked …); ``message`` says why.
    not_started: bool = False
    # Canceled after a download or unload had begun to write the application: the device may be
    # partially loaded or unloaded; ``message`` says so. A cancel after only the individual
    # address was written is not marked.
    canceled_while_writing: bool = False
    # Result rows shown in the details: (section, [(label, value), ...]).
    details: list[tuple[str, list[tuple[str, str]]]] = field(
        default_factory=list[tuple[str, list[tuple[str, str]]]]
    )
    # Confirmed to program a device whose hardware needs the manufacturer's plugin.
    without_plugin: bool = False
    # The device supports KNX Secure and is addressed without a key.
    without_key: bool = False
    # The device's current address, for an individual address overwrite.
    current_address: str | None = None
    # Address the device by its serial number instead of programming mode.
    serial_number: bytes | None = None
    # Confirmed by the user, as another device of the project has that serial number too.
    shared_serial_number: bool = False
    # ``full_download_question`` asks whether to use the serial number this device has too.
    shared_serial_number_owner: str | None = None
    # Only an explicitly confirmed retry may take over a running request's reservation.
    reservation: object = field(default_factory=object, repr=False, compare=False)
    generation: int = field(default=0, init=False)
    # Its device was in the project then: one added later with the same id is another one.
    requested_at: datetime.datetime = field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC), init=False
    )
    # Names it for an MCP client from waiting to the history.
    operation_id: int = field(default_factory=lambda: next(_operation_ids), init=False)
    # An address download waits for the programming button.
    waiting_for_button: bool = False
    # Answered by the user: overwrite the application a download found in the device.
    full_download_question: Future[bool] | None = field(default=None, repr=False)
    # The same question for another reason: a DALI gateway would forget so many lamps and
    # sensors the project does not know (None: it did not tell all).
    devices_to_forget: int | None = 0
    # Answered by the user: take over the serial number of the secured device in programming
    # mode, or of the one at the address, which is not the one stored for the device (found,
    # stored); and the other device of the project that has the number found.
    serial_number_question: Future[bool] | None = field(default=None, repr=False)
    serial_number_asked: tuple[bytes, bytes] | None = None
    serial_number_at_address: bool = False
    serial_number_owner: str | None = None
    # Looked up: the project can't be read while an import or a save runs.
    serial_number_owner_known: bool = False
    future: Future[Any] | None = field(default=None, repr=False)
    # The user canceled it; a running operation shows Canceling until it has ended.
    canceled_by_user: bool = False
    # It had ended already when the user canceled it, only the queue did not know yet: it ends
    # the way it did, but starts nothing further.
    ended_before_cancel: bool = False
    # The operation_id of the download that starts again after this one took over a serial number,
    # for the MCP client that waits for this one.
    followed_by: int | None = None
    # Who started it when not the editor's own UI: ORIGIN_MCP for an MCP client.
    origin: str | None = None
    # Resolved with the item once it has ended (finished, failed or canceled), for a caller that
    # waits for the outcome (an MCP tool).
    ended: Future[QueueItem] | None = field(default=None, repr=False)
    # What a bug report says about the failed operation, as it was when it failed: the device can
    # be changed or deleted and the project closed before the user reports it.
    report_fields: dict[str, str] | None = field(default=None, repr=False)
    # The part of ``connection`` that is an address the user typed; a bug report leaves it out.
    typed_address: str | None = field(default=None, repr=False)
    # The names a bug report leaves out, as they were when the operation started; dropped at its
    # end.
    private_names: Sequence[str] = field(default=(), repr=False)
    # A bus operation the queue had no entry for (a recovery, a scan …), kept in the history as
    # it ended: its kind and address (see ``ConnectionService.begin_operation``).
    bus_operation: tuple[str, str] | None = None
    # Started by a periodic refresh: it takes no focus, and the history keeps only the
    # device's latest one.
    background: bool = False
    download_target: DownloadTarget | None = None
    # Called once the operation has ended in any way, also when it never started. Unlike
    # ``ended`` it does not keep a second request for the same operation separate.
    on_ended: Callable[[QueueItem], None] | None = field(
        default=None, repr=False, compare=False
    )
    # What a test was started with; None until it runs.
    test_view: TestView | None = field(default=None, repr=False)
    # Project I/O prevented reading the serial at enqueue. Resolve it under the start lock.
    read_serial: Literal["required", "preferred"] | None = None
    finish_download: Callable[[Future[Any]], None] | None = field(
        default=None, repr=False
    )

    @property
    def programs_device(self) -> bool:
        return self.scope is not None and not self.test

    @property
    def writes_device(self) -> bool:
        return (
            self.programs_device
            or self.script is not None
            or (self.action is not None and self.action.writes)
        )

    def conflict_message(self) -> str:
        from xknxeditor.app.plugins.connection.messages import S as connection_strings

        return connection_strings.PROGRAMMING_CONFLICT.format(
            device=self.address or self.name or str(self.node_id)
        )

    @property
    def cancel_requested(self) -> bool:
        return self.canceled_by_user or (
            self.script is not None and self.script.canceled
        )

    @property
    def open_overwrite_question(self) -> Future[bool] | None:
        """``full_download_question`` while it waits for an answer."""
        return self._open(self.full_download_question)

    @property
    def open_serial_number_question(self) -> Future[bool] | None:
        """``serial_number_question`` while it waits for an answer."""
        if self.serial_number_asked is None:
            return None
        return self._open(self.serial_number_question)

    @property
    def scope_after_takeover(self) -> DownloadScope | None:
        """What starts again after a Yes to ``serial_number_question``."""
        return self.scope and self.scope.for_another_device

    def _open(self, question: Future[bool] | None) -> Future[bool] | None:
        # A canceled operation asks nothing any more, also while it still unwinds.
        if question is None or question.done() or self.cancel_requested:
            return None
        return question

    @property
    def can_force_stop(self) -> bool:
        return (
            self.script is not None
            and self.script.ignored_cancel_for() >= FORCE_STOP_AFTER
        )

    def force_stop(self) -> None:
        run = self.script
        if run is None or not run.canceled:
            raise ValueError(
                f"the operation of {self.address or self.node_id} is not a canceled parameter "
                "script: cancel it first (force=false)"
            )
        if not self.can_force_stop:
            raise ValueError(
                f"Force stop is offered once a script has ignored its cancel for "
                f"{FORCE_STOP_AFTER:.0f} s; it has for {run.ignored_cancel_for():.0f} s"
            )
        run.abort.request()


def answer_question(question: Future[bool], answer: bool) -> bool:
    """Answer a question of a running operation; False when the operation has ended meanwhile
    (on the bus loop, so also between drawing the question and the click)."""
    try:
        question.set_result(answer)
    except InvalidStateError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class OperationProgress:
    connecting: bool = False
    download: DownloadProgress | None = None
    script_percent: float | None = None


_NO_PROGRESS = OperationProgress()


def operation_progress(
    connection: ConnectionService, operation: QueueItem | str
) -> OperationProgress:
    """Progress of a queue entry or the address of an unqueued bus operation."""
    if isinstance(operation, QueueItem):
        if operation.state is not OperationState.RUNNING:
            return _NO_PROGRESS
        if connection.waiting_for_connection(operation.future):
            return OperationProgress(connecting=True)
        if operation.script is not None:
            percent = operation.script.progress
            if percent is None or not math.isfinite(percent):
                return _NO_PROGRESS
            return OperationProgress(script_percent=min(max(percent, 0.0), 100.0))
        address = operation.address
    else:
        address = operation
    detail = connection.busy_progress_detail_for(address)
    if detail is None or detail[0][1] <= 0:
        return _NO_PROGRESS
    return OperationProgress(download=detail)


def operations_pending(queue: ProgramQueue, connection: ConnectionService) -> bool:
    """Whether a bus operation runs or waits that must not be cut off: the computer stays awake for
    it, and exiting asks first. A periodic refresh (``QueueItem.background``) is none."""
    if any(not item.background for item in queue.active):
        return True
    # A running refresh holds the bus itself; without one, a scan, a recovery … does.
    return queue.current is None and connection.busy_operation is not None


def _replaces(new: DownloadScope | None, waiting: DownloadScope | None) -> bool:
    """Whether a download of ``new`` takes the place of one of ``waiting``: both load the
    application or parts of it, both only write the address, or both unload. A full download does
    not replace an address download: it writes the address only when no device answers there, and
    does not wait for the programming button."""
    if new is None or waiting is None:
        return new is waiting
    from xknxeditor.download.scope import DownloadScope

    unloads = (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL)
    return new.individual_address_only == waiting.individual_address_only and (
        new in unloads
    ) == (waiting in unloads)


# The origin of an operation an MCP client started.
ORIGIN_MCP = "MCP"


class ProgramQueue:
    """Serialises programmings. ``is_busy() -> bool`` reports whether any bus op is running;
    ``start(item) -> Future | None`` starts one programming (``None`` = could not start); ``submit``
    marshals a callable onto the UI thread (``None`` runs it inline, for tests); ``connection``
    names the bus connection an item runs on; ``report_fields`` describes a failed one for a bug
    report, ``private_names`` what that leaves out; ``cancel(future)`` stops a running operation
    so its future ends only once the operation has unwound (``None`` cancels the future itself)."""

    def __init__(
        self,
        *,
        is_busy: Callable[[], bool],
        start: Callable[[QueueItem], Future[Any] | None],
        generation: Callable[[], int] = lambda: 0,
        running_script: Callable[[int], bool] = lambda _: False,
        refused: Callable[[str], None] | None = None,
        submit: Callable[[Callable[[], None]], Any] | None = None,
        connection: Callable[[QueueItem], str | None] | None = None,
        on_finished: Callable[[QueueItem, Any], None] | None = None,
        describe_error: Callable[[QueueItem, BaseException], str | None] | None = None,
        error_text: Callable[[BaseException], str | None] | None = None,
        cancel: Callable[[Future[Any]], None] | None = None,
        io_lock: threading.RLock | None = None,
        report_fields: Callable[[QueueItem], dict[str, str]] | None = None,
        private_names: Callable[[QueueItem], Sequence[str]] | None = None,
    ) -> None:
        # Called when the last operation has ended and none waits.
        self.on_empty: Callable[[], None] | None = None
        self._io_lock = io_lock
        self._report_fields = report_fields
        self._private_names = private_names
        self._completed: tuple[QueueItem, Future[Any]] | None = None
        self._is_busy = is_busy
        self._cancel = cancel
        self._generation = generation
        self._running_script = running_script
        self._refused = refused
        self._start = start
        self._submit = submit
        self._connection = connection
        self._on_finished = on_finished
        self._describe_error = describe_error
        self._error_text = error_text
        self._current: QueueItem | None = None
        self._queued: list[QueueItem] = []
        self._history: list[QueueItem] = []
        self._focus_requested = False
        self._revision = 0
        self._last_update: tuple[object, ...] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._listener_lock = Lock()

    def subscribe(self, changed: Callable[[], None]) -> Callable[[], None]:
        """Get a wake-up when the Operations view changes. May subscribe and unsubscribe
        off the UI thread. The callback must only signal its consumer, never block."""
        with self._listener_lock:
            self._listeners.append(changed)

        def unsubscribe() -> None:
            with self._listener_lock:
                self._listeners.remove(changed)

        return unsubscribe

    def notify_changes(self, connection: ConnectionService) -> None:
        """Once per UI tick, fold queue edits and live bus or script progress into one
        update. Neither the waiting list nor the potentially long history is copied."""
        if not self._listeners:
            return
        item = self._current
        script = item.script if item else None
        overwrite = item.full_download_question if item else None
        serial = item.serial_number_question if item else None
        busy = connection.busy_operation
        key = (
            self._revision,
            busy,
            connection.busy_progress_detail_for(busy[1]) if busy else None,
            item and item.started_at,
            item and item.cancel_requested,
            item and item.waiting_for_button,
            item and connection.waiting_for_connection(item.future),
            overwrite and overwrite.done(),
            serial and serial.done(),
            item and item.serial_number_asked,
            item and item.serial_number_owner,
            item and item.serial_number_owner_known,
            script and script.text,
            script and script.progress,
            item and item.can_force_stop,
        )
        if key == self._last_update:
            return
        self._last_update = key
        # Unsubscribe waits for a pending wake-up before the receiver closes its loop.
        with self._listener_lock:
            for changed in self._listeners:
                changed()

    @property
    def waiting_count(self) -> int:
        return len(self._queued)

    @property
    def next_waiting(self) -> QueueItem | None:
        return self._queued[0] if self._queued else None

    @property
    def current(self) -> QueueItem | None:
        return self._current

    @property
    def queued(self) -> list[QueueItem]:
        return list(self._queued)

    @property
    def history(self) -> list[QueueItem]:
        """Ended operations, newest first."""
        return list(self._history)

    def take_focus_request(self) -> bool:
        """Whether an operation was queued since the last call."""
        requested, self._focus_requested = self._focus_requested, False
        return requested

    @property
    def active(self) -> list[QueueItem]:
        """The running operation followed by the waiting ones."""
        current = [self._current] if self._current is not None else []
        return current + self._queued

    def find(self, operation_id: int) -> QueueItem | None:
        """The running, waiting or ended operation with this id; None when there is none, or none
        any more (Clear History)."""
        for item in (*self.active, *self._history):
            if item.operation_id == operation_id:
                return item
        return None

    def programming(self, node_id: int | None) -> str | None:
        """Why a project edit must wait. A cancel request does not yet free the device."""
        if self._current is None and not self._queued:
            return None
        for item in self.active:
            if (
                item.programs_device
                and (node_id is None or item.node_id == node_id)
                and item.generation == self._generation()
            ):
                return item.conflict_message()
        return None

    def certificate_conflict(
        self, serial: bytes, unknown: Collection[int]
    ) -> str | None:
        """A download can address a serial before the project has stored it."""
        for item in self.active:
            if not item.programs_device or item.generation != self._generation():
                continue
            if (
                item.serial_number == serial
                or (item.serial_number_asked and serial in item.serial_number_asked)
                or (
                    item.node_id in unknown
                    and (item.read_serial or item.waiting_for_button)
                    and item.serial_number is None
                )
            ):
                return item.conflict_message()
        return None

    def conflict(self, item: QueueItem) -> str | None:
        """Why ``enqueue`` would refuse ``item``, whose ``generation`` is set already."""
        return self._conflict(item)

    def _conflict(
        self, item: QueueItem, replacing: QueueItem | None = None
    ) -> str | None:
        if not item.writes_device:
            return None
        if item.programs_device and self._running_script(item.node_id):
            return S.BUTTON_DEVICE_BUSY
        for other in self.active:
            if other is replacing or other.reservation is item.reservation:
                continue
            if not other.writes_device or not (
                other.programs_device or item.programs_device
            ):
                continue
            # The editor supports deliberate sequences, e.g. Address followed by
            # Application. Two calls labelled MCP can come from different clients.
            same_device = (
                other.generation == item.generation and other.node_id == item.node_id
            )
            if (
                same_device
                and other.programs_device
                and item.programs_device
                and other.origin is None
                and item.origin is None
                and other.ended is None
                and item.ended is None
                and other.address == item.address
            ):
                continue
            # An address overwrite uses both the old and new addresses on the bus.
            addresses = (other.address, other.current_address)
            if (
                same_device
                or (item.address and item.address in addresses)
                or (item.current_address and item.current_address in addresses)
                or (item.serial_number and item.serial_number == other.serial_number)
            ):
                if other.script is not None:
                    return S.BUTTON_DEVICE_BUSY
                return other.conflict_message()
        return None

    def _refuse(self, item: QueueItem, reason: str) -> None:
        item.message = reason
        self._end(item, OperationState.FAILED)
        if self._refused is not None and item.origin is None:
            self._refused(reason)

    def enqueue(self, item: QueueItem) -> None:
        """A second click can update a waiting download that does the same (``_replaces``). Never
        replace another client's job."""
        item.generation = self._generation()
        # A caller may use any spelling the bus accepts for the overwrite source.
        # Project addresses are already in dotted decimal form.
        if item.current_address:
            from xknx.exceptions import CouldNotParseAddress
            from xknx.telegram import IndividualAddress

            try:
                item.current_address = str(IndividualAddress(item.current_address))
            except CouldNotParseAddress:
                self._refuse(item, S.OVERWRITE_ADDRESS_INVALID)
                return
        waiting = [
            queued
            for queued in self._queued
            if (
                queued.node_id == item.node_id
                and queued.address == item.address
                and queued.download_target == item.download_target
                and queued.script is None
                and item.script is None
                and queued.action is None
                and item.action is None
                and queued.device_info is None
                and item.device_info is None
                and queued.test == item.test
                and queued.generation == item.generation
                and queued.origin is None
                and item.origin is None
                # A caller waits for each of these, so they stay separate operations.
                and queued.ended is None
                and item.ended is None
            )
        ]
        # The running download starts again: before what waits for its device, which may need it.
        again = (
            self._current is not None and self._current.reservation is item.reservation
        )
        # A new one comes after all that waits for its device, so it can only update the last.
        queued = waiting[0 if again else -1] if waiting else None
        if queued is not None and _replaces(item.scope, queued.scope):
            if conflict := self._conflict(item, replacing=queued):
                self._refuse(item, conflict)
                return
            queued.scope = item.scope
            queued.medium_config = item.medium_config
            queued.without_plugin = item.without_plugin
            queued.current_address = item.current_address
            queued.read_serial = item.read_serial
            queued.serial_number = item.serial_number
            queued.shared_serial_number = item.shared_serial_number
            self._revision += 1
            self.tick()
            return
        if conflict := self._conflict(item):
            self._refuse(item, conflict)
            return
        if again and queued is not None:
            self._queued.insert(self._queued.index(queued), item)
        else:
            self._queued.append(item)
        if not item.background:
            self._focus_requested = True
        self._revision += 1
        self.tick()

    def cancel(self, node_id: int) -> None:
        """Remove a *queued* device; the running one is canceled with ``cancel_current``."""
        for item in [q for q in self._queued if q.node_id == node_id]:
            self._remove_queued(item)

    def cancel_item(self, item: QueueItem) -> None:
        """Cancel one operation: a waiting one ends at once, a running one is stopped (see
        ``cancel_current``)."""
        if item is self._current:
            self.cancel_current()
        elif item in self._queued:
            self._remove_queued(item)

    def cancel_waiting(self, origin: str) -> None:
        """Cancel what ``origin`` started and still waits; a running operation goes on."""
        for item in [q for q in self._queued if q.origin == origin]:
            # Ending one may have ended others.
            if item in self._queued:
                self._remove_queued(item)

    def cancel_all(self) -> None:
        for item in list(self._queued):
            self._remove_queued(item)
        self.cancel_current()

    def _remove_queued(self, item: QueueItem) -> None:
        self._queued.remove(item)
        item.canceled_by_user = True
        self._end(item, OperationState.CANCELED)

    def _end(self, item: QueueItem, state: OperationState) -> None:
        # Panels release their busy state even on cancellation. Some also save
        # readbacks, so run them before publishing success to history or MCP.
        if item.action is not None and item.action.ended is not None:
            token = raise_on_refusal.set(True)
            try:
                item.action.ended()
            except Exception as exc:
                if state is OperationState.FINISHED:
                    state, item.message, item.result = (
                        OperationState.FAILED,
                        str(exc),
                        None,
                    )
            finally:
                raise_on_refusal.reset(token)
        self._revision += 1
        item.state = state
        if (
            state is OperationState.CANCELED
            and item.canceled_by_user
            and not item.message
        ):
            item.message = S.OPERATION_CANCELED_BY_USER
        item.ended_at = datetime.datetime.now()
        self._keep_report_fields(item)
        if item.background:
            self._history = [
                h
                for h in self._history
                if not (h.background and h.node_id == item.node_id)
            ]
        self._history.insert(0, item)
        if item.on_ended is not None:
            item.on_ended(item)
        if item.ended is not None and not item.ended.done():
            item.ended.set_result(item)

    def _keep_report_fields(self, item: QueueItem) -> None:
        if item.state is OperationState.FAILED and self._report_fields is not None:
            item.report_fields = self._report_fields(item)
        item.private_names = ()

    def clear_history(self) -> None:
        if self._history:
            self._revision += 1
            self._history.clear()

    def record_bus_operation(self, ended: EndedBusOperation) -> None:
        """Keep a bus operation the queue had no entry for (a recovery, a scan …) in the history,
        as it ended."""
        state = {
            "canceled": OperationState.CANCELED,
            "failed": OperationState.FAILED,
        }.get(ended.outcome, OperationState.FINISHED)
        self._revision += 1
        item = QueueItem(
            node_id=0,
            address="",
            name="",
            scope=None,
            state=state,
            message=ended.message,
            started_at=ended.started_at,
            ended_at=ended.ended_at,
            bus_operation=(ended.kind, ended.address),
        )
        self._keep_report_fields(item)
        self._history.insert(0, item)

    def cancel_current(self) -> None:
        """Cancel the running operation. A parameter script is asked to stop and decides itself
        when to return; any other operation (a download, an address download, a device info
        read, a restart, a DALI run …) is stopped at its next bus exchange and ends once it has closed its connection, so
        the next one does not start on a bus still in use. A device whose download was canceled
        needs a new download."""
        current = self._current
        if current is None or current.cancel_requested:
            return
        current.ended_before_cancel = (
            current.future is not None and current.future.done()
        )
        if current.script is not None:
            current.script.cancel()
        elif current.future is not None:
            current.canceled_by_user = True
            if current.ended_before_cancel:
                return
            if self._cancel is not None:
                self._cancel(current.future)
            else:
                current.future.cancel()

    def tick(self) -> None:
        """Start the next queued device if the bus is free. Idempotent; safe to call every frame."""
        if self._completed is None and (self._current is not None or not self._queued):
            return
        # During project I/O a guarded read would report a missing device. Keep the
        # completed operation in its slot until a frame can record it and advance.
        if self._io_lock is not None and not self._io_lock.acquire(blocking=False):
            return
        try:
            if self._completed is not None:
                item, future = self._completed
                self._completed = None
                with history_from("mcp" if item.origin == ORIGIN_MCP else "user"):
                    self._advance(item, future)
            while self._current is None and self._queued and not self._is_busy():
                self._start_next()
            if self._current is None and not self._queued and self.on_empty is not None:
                self.on_empty()
        finally:
            if self._io_lock is not None:
                self._io_lock.release()

    def _start_next(self) -> None:
        item = self._queued.pop(0)
        self._current = item
        item.state = OperationState.RUNNING
        item.started_at = datetime.datetime.now()
        try:
            if item.generation != self._generation():
                item.message = S.DEVICE_CHANGED
                future = None
            else:
                if self._connection is not None:
                    item.connection = self._connection(item)
                if self._private_names is not None:
                    item.private_names = self._private_names(item)
                future = self._start(item)
        except Exception as exc:
            # Synchronous preparation can fail before the bus operation returns a future.
            item.message = str(exc)
            future = None
        if future is None:
            # Could not start (e.g. not connected / device gone): drop it and try the next.
            self._current = None
            item.not_started = True
            self._end(item, OperationState.FAILED)
            return
        item.future = future
        future.add_done_callback(lambda f: self._on_done(item, f))

    def _on_done(self, item: QueueItem, future: Future[Any]) -> None:
        # Fires on the async loop thread -> marshal the advance onto the UI thread.
        def complete() -> None:
            # A connection opened for the operation: known since, and closed right after it.
            if item.connection is None and self._connection is not None:
                item.connection = self._connection(item)
            self._completed = item, future
            self.tick()

        if self._submit is not None:
            self._submit(complete)
        else:
            complete()

    def _advance(self, item: QueueItem, future: Future[Any]) -> None:
        finish, item.finish_download = item.finish_download, None
        try:
            if finish is not None:
                finish(future)
        except Exception as exc:
            state, message = OperationState.FAILED, str(exc)
        else:
            state, message = _outcome(
                item, future, self._describe_error, self._error_text
            )
        item.future = None
        if message is not None:
            item.message = message
        if (
            state is OperationState.FINISHED
            and item.canceled_by_user
            and item.action is not None
            and item.action.finish is not None
        ):
            state = OperationState.CANCELED
        if state is OperationState.FINISHED:
            item.result = future.result()
            if item.action is not None and item.action.finish is not None:
                token = raise_on_refusal.set(True)
                try:
                    item.result = item.action.finish(item.result)
                except Exception as exc:
                    item.result = None
                    item.message = str(exc)
                    state = OperationState.FAILED
                finally:
                    raise_on_refusal.reset(token)
            if self._on_finished is not None and state is OperationState.FINISHED:
                try:
                    self._on_finished(item, item.result)
                except Exception as exc:
                    item.message = str(exc)
                    state = OperationState.FAILED
        self._end(item, state)
        self._current = None


def _outcome(
    item: QueueItem,
    future: Future[Any],
    describe: Callable[[QueueItem, BaseException], str | None] | None = None,
    error_text: Callable[[BaseException], str | None] | None = None,
) -> tuple[OperationState, str | None]:
    if future.cancelled():
        return OperationState.CANCELED, None
    error = future.exception()
    # What had ended before the user canceled it was not stopped: its error is its own.
    stopped = item.canceled_by_user and not item.ended_before_cancel
    if isinstance(error, PartialDownloadError) and (
        stopped or isinstance(error.__cause__, asyncio.CancelledError)
    ):
        item.canceled_while_writing = True
        if error.unload:
            return OperationState.CANCELED, S.UNLOAD_CANCELED_PARTIALLY_UNLOADED
        return OperationState.CANCELED, S.DOWNLOAD_CANCELED_PARTIALLY_LOADED
    if isinstance(error, CanceledWithHint) and not stopped:
        return OperationState.CANCELED, str(error)
    if stopped and error is not None:
        # Stopped while it ran: whatever the interrupted exchange raised is the cancellation.
        hint = ""
        if isinstance(error, ProgrammingModeLeftOn):
            hint = (error_text(error) if error_text is not None else None) or str(error)
        elif isinstance(error, CanceledWithHint):
            hint = str(error)
        elif item.action is not None and item.action.kind == "gira_dali":
            hint = gira_lock_hint(error)
        return (
            OperationState.CANCELED,
            f"{S.OPERATION_CANCELED_BY_USER} {hint}" if hint else None,
        )
    if isinstance(
        error,
        ScriptAborted
        | FullDownloadDeclined
        | SerialNumberDeclined
        | SerialNumberTakenOver,
    ):
        # A taken over serial number starts the download again (see ProjectPlugin).
        return OperationState.CANCELED, None
    if isinstance(error, OperationNotStarted):
        # Connected for it, it did not start: for the reason it gave.
        item.not_started = True
        if item.message:
            return OperationState.FAILED, None
    if error is not None:
        message = getattr(error, "message", None)
        text = (error_text(error) if error_text is not None else None) or (
            str(message or error) or type(error).__name__
        )
        extra = describe(item, error) if describe is not None else None
        return OperationState.FAILED, f"{text} {extra}" if extra else text
    if (
        item.script is not None
        and item.script.canceled
        and not item.ended_before_cancel
    ):
        return OperationState.CANCELED, None
    return OperationState.FINISHED, None
