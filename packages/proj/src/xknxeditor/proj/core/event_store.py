"""Undo/redo history layered over a project ``Session``.

A cursor points at the highest non-reverted event. ``undo``/``redo`` toggle the ``reverted`` flag
and move the cursor without deleting rows, so history stays replayable across reopen. ``append``
drops any redo branch, applies the event, and persists it.

What a download recorded stays when its step is undone (see ``SetDeviceCommissioning``). Every step
is also compared with the state before it for KNX Data Secure: a link, an address or a flag at one
device can change the security tables of others, whose group communication is not loaded then. Not
compared are steps that cannot change them: a parameter edit that shows and hides group objects
without links, and those :mod:`.security_steps` tells.

A step brings its rows back with the ids it remembers. SQLite gives the id of a removed row to the
next one, and some rows are stored past the history (what a calculation of a device writes). So
the rows of a device get their ids here, none a second time (see ``EventStore._number_rows``).
Building parts and functions do too, each with their own count, as Home Assistant remembers them by
their ids. They also get their ``Puid`` here (see :mod:`.puids`).
"""

import json
import sqlite3
from collections.abc import Callable, Collection, Generator, Iterable, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple, cast

from sqlalchemy import delete, func, inspect, or_, select
from sqlalchemy import event as sa_event
from sqlalchemy.orm import ORMExecuteState, Session

from xknxeditor.proj.core.events import (
    LOADED_FIELDS,
    AddDevice,
    ChangeDeviceApplication,
    CompositeEvent,
    CreateLine,
    CreateSegment,
    EditDeviceInstances,
    Event,
    ImportGroupAddresses,
    LinkComObject,
    MoveDevice,
    MoveGroupRange,
    MoveLine,
    MoveSegment,
    RebindDeviceComObjects,
    RemoveArea,
    RemoveDevice,
    RemoveDeviceBinaryData,
    RemoveGroupAddress,
    RemoveGroupRange,
    RemoveLine,
    RemoveSegment,
    ResetDeviceParameters,
    SetBusInterfaceGroupAddresses,
    SetComObjectFlag,
    SetComObjectSending,
    SetDeviceAdditionalAddresses,
    SetDeviceSecureCommissioning,
    SetFields,
    SetGroupAddressAddress,
    SetGroupAddressSecurity,
    SetGroupRangeAddress,
    SetGroupRangeSecurity,
    SetParameter,
    SetSecureTunnelling,
    SetSegmentMedium,
    SetTopologyAddress,
    SyncDeviceComObjects,
    SyncDeviceModuleInstances,
    UnlinkComObject,
    UpdateDeviceApplication,
    UpsertDeviceBinaryData,
    before_redo,
    cleared_devices,
    deserialize_event,
    event_data,
    restore_loaded,
)
from xknxeditor.proj.core.ga_security import device_security_tables
from xknxeditor.proj.core.modified import stamp_modified
from xknxeditor.proj.core.puids import (
    RESERVED,
    highest_puid,
    numbered_by_exports,
    raise_last_used,
)
from xknxeditor.proj.core.security_steps import leaves_tables, links_leave_tables
from xknxeditor.proj.models import (
    Area,
    ComObject,
    ComObjectLink,
    Device,
    DeviceBinaryData,
    Function,
    GroupAddress,
    GroupRange,
    HistoryOrigin,
    Line,
    ModuleInstance,
    Parameter,
    Project,
    ProjectTimes,
    Segment,
    Space,
    Trade,
)
from xknxeditor.proj.models import Event as EventModel

# The steps that can change which group addresses are secured, or who sends on them.
_CHANGES_SECURITY = (
    AddDevice,
    ChangeDeviceApplication,
    CreateLine,
    CreateSegment,
    ImportGroupAddresses,
    LinkComObject,
    MoveDevice,
    MoveGroupRange,
    MoveLine,
    MoveSegment,
    RebindDeviceComObjects,
    RemoveArea,
    RemoveDevice,
    RemoveGroupAddress,
    RemoveGroupRange,
    RemoveLine,
    RemoveSegment,
    SetBusInterfaceGroupAddresses,
    SetComObjectFlag,
    SetComObjectSending,
    SetDeviceAdditionalAddresses,
    SetDeviceSecureCommissioning,
    SetFields,
    SetGroupAddressAddress,
    SetGroupAddressSecurity,
    SetGroupRangeAddress,
    SetGroupRangeSecurity,
    SetSecureTunnelling,
    SetSegmentMedium,
    SetTopologyAddress,
    SyncDeviceComObjects,
    UnlinkComObject,
    UpdateDeviceApplication,
)

# What a parameter edit makes beside its ``SyncDeviceComObjects``. The security tables depend on
# nothing these write.
_PARAMETER_EDIT = (
    RemoveDeviceBinaryData,
    EditDeviceInstances,
    ResetDeviceParameters,
    SetParameter,
    SyncDeviceModuleInstances,
    UpsertDeviceBinaryData,
)


# What every step writes and the security tables do not depend on: these rows, and of a device
# these fields.
_NOT_IN_TABLES = (EventModel, Project, ProjectTimes)
_DEVICE_NOT_IN_TABLES = frozenset(
    {*LOADED_FIELDS, "loaded_revision", "last_modified", "filter_table_digest"}
)


# The rows of a device that are also added past the history. Links are not: a step may leave
# their ids to SQLite, which gives its redo the same ones (see RebindDeviceComObjects).
_NUMBERED = (Parameter, ModuleInstance, ComObject, DeviceBinaryData)

# The building parts and functions, with the name a step gives their ids: these are remembered
# outside the project too (the areas and entities Home Assistant made of them), so a new one must
# not get that of a removed one.
_KNOWN_OUTSIDE: dict[type[Space | Function], str] = {
    Space: "space_id",
    Function: "function_id",
}


# What SQLite numbers: the id of a removed one is given again when it was the newest.
_REUSED: tuple[type[Any], ...] = (
    Device,
    GroupAddress,
    GroupRange,
    Area,
    Line,
    Segment,
    Trade,
)


def _highest_number(data: Any) -> int:
    """The highest whole number in the data of an event, so at least the highest row id it
    remembers, wherever it keeps that. Other numbers (addresses, counters) only leave a gap in
    the ids. Domain addresses do not count, as they can have 48 bits."""
    highest = 0
    waiting = [data]
    while waiting:
        node = waiting.pop()
        if isinstance(node, dict):
            for key, value in cast("dict[str, Any]", node).items():
                if key == "renamed":
                    # UpdateDeviceApplication keeps these ids as text: [kind, id, old, new].
                    rows = cast("list[list[Any]]", value)
                    waiting.append([int(row[1]) for row in rows if len(row) == 4])
                elif not key.endswith("domain_address"):
                    waiting.append(value)
        elif isinstance(node, list):
            waiting.extend(cast("list[Any]", node))
        elif type(node) is int and node > highest:
            highest = node
    return highest


def _highest_known_outside(data: Any) -> dict[type[Space | Function], int]:
    """The highest id of a building part and of a function that the data of an event remembers:
    by its name, or in a removed row."""
    highest: dict[type[Space | Function], int] = dict.fromkeys(_KNOWN_OUTSIDE, 0)
    waiting = [data]
    while waiting:
        node = waiting.pop()
        if isinstance(node, dict):
            values = cast("dict[str, Any]", node)
            for model, name in _KNOWN_OUTSIDE.items():
                row_id = (
                    values.get("id")
                    if values.get("__model__") == model.__name__
                    else values.get(name)
                )
                if type(row_id) is int:
                    highest[model] = max(highest[model], row_id)
            waiting.extend(values.values())
        elif isinstance(node, list):
            waiting.extend(cast("list[Any]", node))
    return highest


def _changes_security(event: Event) -> bool:
    if isinstance(event, CompositeEvent):
        return any(_changes_security(inner) for inner in event.events)
    return isinstance(event, _CHANGES_SECURITY)


def _keeps_links(session: Session, event: Event, *, undo: bool) -> bool:
    """Whether ``event`` is a parameter edit that shows and hides only group objects without
    links, which are in no security table. Asked before the step. That holds for a composite too:
    while all its events keep the links, each one meets those of now."""
    if isinstance(event, CompositeEvent):
        return all(_keeps_links(session, inner, undo=undo) for inner in event.events)
    if isinstance(event, SyncDeviceComObjects):
        return not event.changes_links(session, undo=undo)
    return isinstance(event, _PARAMETER_EDIT)


def _has_more(before: Iterable[Any] | None, after: Iterable[Any] | None) -> bool:
    """Whether a device's security table ``after`` a step (see :func:`.device_security_tables`)
    has a group address, or a sender on one, that it had not ``before``."""
    old = {tuple(entry[:-1]): entry[-1] for entry in before or ()}
    return any(
        key not in old or not senders <= old[key]
        for *rest, senders in after or ()
        for key in [tuple(rest)]
    )


def _single(event: Event) -> list[Event]:
    """The events of a composite, those of composites in it included; else the event."""
    if isinstance(event, CompositeEvent):
        return [single for inner in event.events for single in _single(inner)]
    return [event]


def _leaves_tables(session: Session, event: Event, *, undo: bool) -> bool:
    changing = [single for single in _single(event) if _changes_security(single)]
    links = [single for single in changing if isinstance(single, LinkComObject)]
    return all(
        leaves_tables(session, single, undo=undo)
        for single in changing
        if not isinstance(single, LinkComObject)
    ) and (not links or links_leave_tables(session, links))


class StepRefused(Exception):
    """A step was not made: the check of :meth:`EventStore.check_steps` refused it. No
    ``ValueError``, which an edit raises for a value it cannot take."""


class NotAsOneEvent(Exception):
    """Something inside :meth:`EventStore.as_one_event` needs steps of their own. No
    ``ValueError``, which an edit raises for a value it cannot take."""


@dataclass
class _OneEvent:
    """What :meth:`EventStore.as_one_event` has collected."""

    # Per device whether it was loaded before, and its ``loaded_revision``.
    loaded: dict[int, list[Any]]
    events: list[Event] = field(default_factory=list[Event])
    # The security tables before; None while no event could change them.
    tables: dict[int, frozenset[Any]] | None = None
    failed: bool = False


history_origin: ContextVar[HistoryOrigin] = ContextVar("history_origin", default="user")


@contextmanager
def history_from(origin: HistoryOrigin) -> Generator[None]:
    """Attribute edits to the operation that requested them, even on a later frame."""
    token = history_origin.set(origin)
    try:
        yield
    finally:
        history_origin.reset(token)


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    event_type: str
    data: dict[str, Any]
    reverted: bool
    # When the event was made (UTC).
    timestamp: datetime | None = None
    origin: HistoryOrigin = "user"


def _stored(data: dict[str, Any]) -> str:
    """The data as the JSON column stores it, to compare."""
    return json.dumps(data, sort_keys=True)


def _entry(model: EventModel) -> HistoryEntry:
    return HistoryEntry(
        id=model.id,
        event_type=model.type,
        data=model.data,
        reverted=model.reverted,
        origin=model.origin,
        # SQLite keeps no time zone; the store writes UTC.
        timestamp=model.timestamp.replace(tzinfo=UTC)
        if model.timestamp.tzinfo is None
        else model.timestamp,
    )


# Every step made, undone, redone or grouped changes one of the first two. A step is known by its
# time too, as SQLite gives the number of a dropped one to the next.
_HISTORY_STATE = """SELECT
  (SELECT id || ' ' || timestamp FROM events WHERE NOT reverted ORDER BY id DESC LIMIT 1),
  (SELECT id || ' ' || timestamp FROM events ORDER BY id DESC LIMIT 1),
  (SELECT password_check FROM projects LIMIT 1)"""


class _HistoryState(NamedTuple):
    # The last step that is done, and the last one of all.
    done: str | None
    last: str | None
    password: str | None


def _changed_elsewhere() -> Exception:
    return RuntimeError("another program has changed the project")


class EventStore:
    """The redo cache assumes this store is the only writer of the events table. Another editor
    with the same file open can be one too: each step is refused then with the error ``changed``
    makes (see :meth:`_begin_step`), or it would drop the other's steps as a redo branch."""

    def __init__(
        self, session: Session, changed: Callable[[], Exception] = _changed_elsewhere
    ) -> None:
        self._session = session
        self._changed = changed
        self._cursor = self._calculate_cursor()
        # The history in the file as this store left it.
        self._left = self._history_state()
        # The Edit menu asks every frame. Only opening and redoing leave the
        # existence of another reverted event unknown.
        self._can_redo: bool | None = None
        # While a trial runs: the devices its steps affect (see trial).
        self._trial: set[int] | None = None
        self._history_steps = 0
        self._history_base = object()
        self.on_history_change: Callable[[], None] | None = None
        # The security tables as the last step left them, and how many
        # ``keep_security_tables`` run.
        self._tables: dict[int, frozenset[Any]] | None = None
        self._keeping = 0
        # While ``as_one_event`` runs.
        self._as_one: _OneEvent | None = None
        # Where the devices with a grown security table are collected (see grown_tables).
        self._grown: set[int] | None = None
        # Whether the devices a step affects may change (see check_steps).
        self._refusal: Callable[[Collection[int]], str | None] | None = None
        # The highest id of a row of _NUMBERED that is or was there, or that a step remembers.
        # The history is read for it when the first row is added.
        self._highest_id = max(map(self._last_id, _NUMBERED))
        self._history_read = False
        # The same for each of _KNOWN_OUTSIDE.
        self._highest_outside = {m: self._last_id(m) for m in _KNOWN_OUTSIDE}
        self._outside_read = False
        # The highest id of a group address removed since the project was opened (0: none was).
        self.highest_removed_address = 0
        # The highest Puid given, read when the first one is given or a row with one goes.
        self._highest_puid: int | None = None
        # The Puids of the building parts and functions that went, by their ids: redoing the
        # step that added one brings it back with its own.
        self._puids_of_removed: dict[tuple[type[Any], int], int] = {}
        sa_event.listen(session, "before_flush", self._number_rows)

    def _last_id(self, model: type[Any]) -> int:
        return self._session.connection().scalar(select(func.max(model.id))) or 0

    def _number_rows(self, session: Session, *_args: object) -> None:
        """Give new rows of a device ids that no row had before and no step remembers."""
        self._number_known_outside(session)
        self._number_group_addresses(session)
        for row in session.deleted:
            # Another program can have added it. The step remembers it now.
            if isinstance(row, _NUMBERED):
                self._highest_id = max(self._highest_id, row.id)
        new = [row for row in session.new if isinstance(row, _NUMBERED)]
        new = [row for row in new if cast("int | None", row.id) is None]
        if not new:
            return
        self._read_history()
        # Another program can have added rows.
        for model in {type(row) for row in new}:
            self._highest_id = max(self._highest_id, self._last_id(model))
        for row in new:
            self._highest_id += 1
            row.id = self._highest_id

    def keep_ids_unique(self) -> None:
        """From now on no row of _REUSED gets the id of one that was removed, as SQLite gives it
        when that was the newest: for a copy that is compared with its earlier state by the ids.
        The others never do (see :meth:`_number_rows`)."""
        highest = {model: self._last_id(model) for model in _REUSED}

        def number(session: Session, *_args: object) -> None:
            for row in list(session.new):
                model = cast("type[Any]", type(row))
                if model in highest and cast("int | None", row.id) is None:
                    highest[model] = max(highest[model], self._last_id(model)) + 1
                    row.id = highest[model]

        sa_event.listen(self._session, "before_flush", number)

    def _number_group_addresses(self, session: Session) -> None:
        """Give a new group address no id of one removed since the project was opened: what was
        copied remembers group addresses by their ids (see ``DeviceConfigClipboard``)."""
        for row in session.deleted:
            if isinstance(row, GroupAddress):
                self.highest_removed_address = max(self.highest_removed_address, row.id)
        if not self.highest_removed_address:
            return  # SQLite gives each one a higher id than any there is.
        new = [row for row in session.new if isinstance(row, GroupAddress)]
        new = [row for row in new if cast("int | None", row.id) is None]
        if not new:
            return
        highest = max(self.highest_removed_address, self._last_id(GroupAddress))
        for number, row in enumerate(new, highest + 1):
            row.id = number

    def _number_known_outside(self, session: Session) -> None:
        """The same for new building parts and functions, each counted on its own."""
        for row in session.deleted:
            if isinstance(row, (Space, Function)):
                model = type(row)
                self._highest_outside[model] = max(self._highest_outside[model], row.id)
                self._keep_puid(session, row)
        new = [row for row in session.new if isinstance(row, (Space, Function))]
        self._give_puids(session, [row for row in new if row.puid is None])
        new = [row for row in new if cast("int | None", row.id) is None]
        if not new:
            return
        if not self._outside_read:
            for data in self._history():
                self._note_known_outside(data)
            self._outside_read = True
        for model in {type(row) for row in new}:
            self._highest_outside[model] = max(
                self._highest_outside[model], self._last_id(model)
            )
        for row in new:
            self._highest_outside[type(row)] += 1
            row.id = self._highest_outside[type(row)]

    def _keep_puid(self, session: Session, removed: Space | Function) -> None:
        """Keep the ``Puid`` of a row that goes from being given again."""
        if removed.puid is not None:
            self._puids_of_removed[type(removed), removed.id] = removed.puid
            raise_last_used(session.connection(), self._last_puid(session))

    def _last_puid(self, session: Session) -> int:
        if self._highest_puid is None:
            conn = session.connection()
            self._highest_puid = highest_puid(conn) + numbered_by_exports(conn)
        return self._highest_puid

    def _next_puid(self, session: Session) -> int:
        self._highest_puid = self._last_puid(session) + 1
        raise_last_used(session.connection(), self._highest_puid, reserve=RESERVED)
        return self._highest_puid

    def _give_puids(self, session: Session, rows: Iterable[Space | Function]) -> None:
        for row in rows:
            row_id = cast("int | None", row.id)
            if row_id is not None:
                row.puid = self._puids_of_removed.get((type(row), row_id))
            if row.puid is None:
                row.puid = self._next_puid(session)

    def give_missing_puids(self) -> None:
        """Give the building parts and functions without a ``Puid`` one, and those that have
        that of another (the later ones of them): rows of a project that was made, or added to,
        by an earlier version of the editor. No undo step."""
        session = self._session
        missing: list[Space | Function] = []
        for model in _KNOWN_OUTSIDE:
            known = set[int]()
            for row in session.query(model).order_by(model.id):
                if row.puid is None or row.puid <= 0 or row.puid in known:
                    missing.append(row)
                else:
                    known.add(row.puid)
        if not missing:
            return
        try:
            self._begin_step()
            for row in missing:
                row.puid = self._next_puid(session)
            self.commit()
        except Exception:
            session.rollback()
            raise

    def _note_known_outside(self, step: Any) -> None:
        for model, highest in _highest_known_outside(step).items():
            self._highest_outside[model] = max(self._highest_outside[model], highest)

    def _history(self) -> Iterable[Any]:
        """The data of every step of the project."""
        return (
            self._session.connection()
            .execute(select(EventModel.data), execution_options={"yield_per": 100})
            .scalars()
        )

    def _read_history(self) -> None:
        """Learn, once, the ids the steps of the project remember. The ids of later steps are
        known when their rows are added."""
        if self._history_read:
            return
        self._note_ids(self._history())
        self._history_read = self._outside_read = True

    def _note_ids(self, steps: Iterable[Any]) -> None:
        """Take the ids that the data of ``steps`` remembers as given."""
        for data in steps:
            self._highest_id = max(self._highest_id, _highest_number(data))
            self._note_known_outside(data)

    @contextmanager
    def check_steps(
        self, refusal: Callable[[Collection[int]], str | None]
    ) -> Generator[None]:
        """For edits made of many steps, which cannot be tried out first (see :meth:`trial`):
        each step appended inside is only made when ``refusal`` gives no reason against the
        devices whose group communication it changes; else ``StepRefused`` has the reason. The
        steps before it stay."""
        self.require_own_steps()
        outer, self._refusal = self._refusal, refusal
        try:
            yield
        finally:
            self._refusal = outer

    @property
    def checks_steps(self) -> bool:
        return self._refusal is not None

    @contextmanager
    def keep_security_tables(self) -> Generator[None]:
        """For many steps in a row: the security tables after one step serve as those before the
        next, unless something else changed the project in between."""
        listeners: tuple[tuple[str, Callable[..., None]], ...] = (
            ("before_flush", self._flushing),
            ("do_orm_execute", self._executing),
            ("after_rollback", self._forget_tables),
            ("after_soft_rollback", self._forget_tables),
        )
        outermost = not self._keeping
        if outermost:
            for name, listener in listeners:
                sa_event.listen(self._session, name, listener)
        self._keeping += 1
        try:
            yield
        finally:
            self._keeping -= 1
            if outermost:
                self._tables = None
                for name, listener in listeners:
                    sa_event.remove(self._session, name, listener)

    @contextmanager
    def grown_tables(self) -> Generator[set[int]]:
        """Collect the devices (ids) in whose security tables a step made inside puts something:
        all whose table can be larger afterwards. It costs nothing, as each step compares the
        tables anyway. The partners of point-to-point links are not looked at."""
        outer, self._grown = self._grown, set[int]()
        grown = self._grown
        try:
            yield grown
        finally:
            self._grown = outer
            if outer is not None:
                outer |= grown

    @contextmanager
    def taken_back(self) -> Generator[None]:
        """What is changed inside, past the history, is taken back at the end. The tables
        :meth:`keep_security_tables` keeps stay: nothing has changed then."""
        # Writes what waits to be written, which is not taken back.
        self._session.flush()
        driver = self._driver()
        waiting = driver.in_transaction
        nested = self._session.begin_nested()
        tables = self._tables
        try:
            yield
        finally:
            nested.rollback()
            if not waiting:
                # The savepoint began a transaction, which goes on without it: the file stays
                # locked for other programs, and ``ProjectService.copy_to`` waits for its end.
                driver.rollback()
            self._tables = tables

    def _forget_tables(self, *_args: object) -> None:
        self._tables = None

    def _flushing(self, session: Session, *_args: object) -> None:
        if self._tables is None:
            return
        rows = (*session.new, *session.deleted, *session.dirty)
        if not all(self._keeps_tables(session, row) for row in rows):
            self._tables = None

    @staticmethod
    def _keeps_tables(session: Session, row: object) -> bool:
        """Whether writing ``row`` leaves the security tables as they are."""
        if isinstance(row, Device) and row in session.dirty:
            return not any(
                attribute.history.has_changes()
                for attribute in inspect(row).attrs
                if attribute.key not in _DEVICE_NOT_IN_TABLES
            )
        return isinstance(row, _NOT_IN_TABLES)

    def _executing(self, state: ORMExecuteState) -> None:
        """A statement can write past the session's objects."""
        if state.is_select:
            return
        mapper = state.bind_mapper
        if mapper is None or not issubclass(mapper.class_, _NOT_IN_TABLES):
            self._tables = None

    @contextmanager
    def trial(self) -> Generator[set[int]]:
        """Try steps out: what is appended, undone or redone inside is taken back at the end,
        with the history as it was. Yields a set that fills with the devices whose group
        communication the steps change, loaded or not."""
        self.require_own_steps()
        cursor, can_redo, left = self._cursor, self._can_redo, self._left
        self._trial = affected = set[int]()
        try:
            yield affected
        finally:
            self._trial = None
            self._history_base = object()
            self._session.rollback()
            self._cursor, self._can_redo, self._left = cursor, can_redo, left

    def commit(self) -> None:
        """Store what was changed; a trial only tries it out."""
        if self._trial is None:
            self._session.commit()
        else:
            self._session.flush()

    def _driver(self) -> sqlite3.Connection:
        """The connection to the file, past SQLAlchemy."""
        driver = self._session.connection().connection.driver_connection
        assert isinstance(driver, sqlite3.Connection)
        return driver

    def _history_state(self) -> _HistoryState:
        """The history as it is in the file, or will be with what is written so far."""
        # Asked twice at every step, so past the ORM. The password is before the large columns.
        return _HistoryState(*self._driver().execute(_HISTORY_STATE).fetchone())

    @property
    def history_steps(self) -> int:
        """Number of edits committed since this store opened, including undo and redo and the
        edits that are no undo step."""
        return self._history_steps

    def history_base(self) -> object:
        """Stable while the only changes to this history are appends.

        Like :class:`.address_writes.AddressWrites`, this only tracks the open
        project's own writes. Writes by another program are not seen.
        """
        return self._history_base

    def commit_history(self, *, appended: bool = False) -> None:
        """:meth:`commit` a change of the history or of the project's password, or an edit that
        is no undo step."""
        self._session.flush()
        left = self._history_state()
        self.commit()
        # An edit after undo replaces the redo branch and can reuse its ids.
        if (
            not appended
            or self._left.done != self._left.last
            or self._trial is not None
        ):
            self._history_base = object()
        self._left = left
        if self._trial is None:
            self._history_steps += 1
            if self.on_history_change is not None:
                self.on_history_change()

    def _known_state(self) -> _HistoryState:
        """The state in the file, read so that a locked file raises a ``ProjectWriteError``."""
        row = self._session.connection().exec_driver_sql(_HISTORY_STATE).one()
        return _HistoryState(*row)

    def require_unchanged(self) -> None:
        """Raise when another program has changed the history or the password since this store
        did last: what was read before is out of date then, and only opening the project again
        helps. For a change that is no step; a step begins with :meth:`_begin_step`."""
        if self._known_state() != self._left:
            raise self._changed()

    def require_same_password(self) -> None:
        """Raise when another program has changed the project's password: what is encrypted with
        the one known here could not be read any more."""
        if not self.same_password():
            raise self._changed()

    def same_password(self) -> bool:
        """Whether the project still has the password known here."""
        return self._known_state().password == self._left.password

    def steps_elsewhere(self) -> list[Event]:
        """The steps other programs have made since this store did last, without undone ones; the
        events of a composite one by one."""
        query = (
            select(EventModel.type, EventModel.data)
            .where(EventModel.reverted == False)  # noqa: E712
            .order_by(EventModel.id.asc())
        )
        if self._left.last is not None:
            number, _, time = self._left.last.partition(" ")
            # SQLite gives the number of a dropped step to the next.
            query = query.where(
                or_(
                    EventModel.id > int(number),
                    EventModel.timestamp > datetime.fromisoformat(time),
                )
            )
        return [
            event
            for event_type, data in self._session.execute(query)
            for event in _single(deserialize_event(event_type, data))
        ]

    def _begin_step(self) -> None:
        """Keep other programs from writing until the step is committed or rolled back, and
        raise when one has changed the project before (see :meth:`require_unchanged`)."""
        if not self._driver().in_transaction:
            self._session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if self._history_state() != self._left:
            raise self._changed()

    def _run(
        self, event: Event, step: Callable[[Session], None], *, undo: bool
    ) -> None:
        """Apply (or undo) ``event`` with ``step``, and mark the devices whose security tables
        it changed as without their group communication."""
        session = self._session
        if not undo:
            event.cleared = {}
        changed: dict[int, list[Any]] = {}
        if not _changes_security(event):
            step(session)
        else:
            # A link that waits to be written counts too.
            session.flush()
            if _keeps_links(session, event, undo=undo) or _leaves_tables(
                session, event, undo=undo
            ):
                tables = self._tables
                step(session)
                session.flush()
                self._tables = tables
            else:
                with self._changed_tables(mark=not undo) as changed:
                    step(session)
            if undo:
                # A composite has brought back what its events marked.
                known = set(map(int, cleared_devices(event)))
                restore_loaded(
                    session,
                    getattr(event, "cleared", None) or {},
                    also=changed.keys() - known,
                )
            elif changed:
                # With a device the step removed, whose undo brings it back.
                event.cleared = {
                    **getattr(event, "cleared", {}),
                    **{str(device_id): saved for device_id, saved in changed.items()},
                }
        affected = {*changed, *map(int, cleared_devices(event))}
        if self._trial is not None:
            self._trial.update(affected)
        elif not undo and self._refusal is not None and (r := self._refusal(affected)):
            raise StepRefused(r)

    @contextmanager
    def _changed_tables(self, *, mark: bool = True) -> Generator[dict[int, list[Any]]]:
        """Mark the devices whose security tables change inside as without their group
        communication (not with ``mark`` False). Yields a dict that has them at the end, each
        with whether it was loaded before and its ``loaded_revision`` (not for a device that was
        not there before)."""
        session = self._session
        # What waits to be written can change the tables too.
        session.flush()
        before = self._tables
        if before is None:
            before = device_security_tables(session)
        self._tables = None
        # Read now: what runs inside marks devices itself.
        loaded = self._loaded()
        changed: dict[int, list[Any]] = {}
        yield changed
        changed |= self._compared(before, loaded, mark=mark)

    def _loaded(self) -> dict[int, list[Any]]:
        """Per device whether its group communication is loaded, and its ``loaded_revision``."""
        return {
            device_id: [bool(is_loaded), revision]
            for device_id, is_loaded, revision in self._session.query(
                Device.id, Device.communication_part_loaded, Device.loaded_revision
            )
        }

    def _compared(
        self,
        before: dict[int, frozenset[Any]],
        loaded: dict[int, list[Any]],
        *,
        mark: bool,
    ) -> dict[int, list[Any]]:
        """The devices whose security tables were others ``before``, marked as without their
        group communication (not with ``mark`` False), each with what ``loaded`` has for it."""
        session = self._session
        session.flush()
        after = device_security_tables(session)
        changed: dict[int, list[Any]] = {}
        for device_id in sorted(before.keys() | after.keys()):
            if before.get(device_id) == after.get(device_id):
                continue
            if self._grown is not None and _has_more(
                before.get(device_id), after.get(device_id)
            ):
                self._grown.add(device_id)
            if device_id in loaded:
                changed[device_id] = loaded[device_id]
            if mark and (device := session.get(Device, device_id)) is not None:
                device.communication_part_loaded = False
        if self._keeping:
            self._tables = after
        return changed

    @contextmanager
    def unrecorded_change(self, *, senders: bool = False) -> Generator[None]:
        """A change of the project that is no undo step. It marks the devices whose security
        tables it changes like one; the undo of an earlier step does not take that back.

        That undo can also bring to light what it changes for a device whose tables are the same
        now: a plain device linked since keeps a group address in the clear, a device unlinked
        since has no table for it. So once it changes who sends or whether that is secured
        (``senders``, or a link that goes), no earlier step's undo marks a device as loaded."""
        links = self._session.query(ComObjectLink.id).count
        before = links()
        with self._changed_tables() as changed:
            yield
        if senders or changed or links() != before:
            for device in self._session.query(Device):
                device.loaded_revision += 1
        if self._trial is not None:
            self._trial.update(changed)

    def _calculate_cursor(self) -> int:
        row = self._session.execute(
            select(EventModel.id)
            .where(EventModel.reverted == False)  # noqa: E712
            .order_by(EventModel.id.desc())
            .limit(1)
        ).scalar()
        return row if row is not None else 0

    @contextmanager
    def as_one_event(self, *, label_as: str | None = None) -> Generator[None]:
        """Make the events appended inside one event, stored in one transaction at the end: the
        security tables are compared once for all of them, and when the editor ends in the middle
        nothing has changed. The project can be read inside as the events left it, the history
        changes at the end.

        An exception takes back all of them. So does ``NotAsOneEvent``, raised for anything inside
        that is more than an appended event (an undo, a trial, an edit past the history)."""
        self.require_own_steps()
        if self._trial is not None or self._refusal is not None:
            raise NotAsOneEvent  # each step has to tell which devices it changes
        self._as_one = made = _OneEvent(self._loaded())
        sa_event.listen(self._session, "before_commit", self.require_own_steps)
        try:
            try:
                yield
            finally:
                self._as_one = None
                sa_event.remove(self._session, "before_commit", self.require_own_steps)
            if made.failed:
                raise NotAsOneEvent
            if made.events:
                self._store_as_one(made, label_as)
        except BaseException:
            self._session.rollback()
            raise

    def require_own_steps(self, *_args: object) -> None:
        """Raise ``NotAsOneEvent`` inside :meth:`as_one_event`, which then takes back all."""
        if self._as_one is not None:
            self._as_one.failed = True
            raise NotAsOneEvent

    def _apply_as_one(self, made: _OneEvent, event: Event) -> Event:
        session = self._session
        try:
            if not made.events:
                self._begin_step()
                self._drop_undone()
            session.flush()
            if (
                made.tables is None
                and _changes_security(event)
                and not _keeps_links(session, event, undo=False)
                and not _leaves_tables(session, event, undo=False)
            ):
                made.tables = self._tables or device_security_tables(session)
            event.cleared = {}
            event.apply(session)
            stamp_modified(session, event)
            session.flush()
            # The next one reads the rows anew, as after a commit.
            session.expire_all()
        except Exception:
            made.failed = True
            raise
        made.events.append(event)
        return event

    def _store_as_one(self, made: _OneEvent, label_as: str | None) -> None:
        event = made.events[0]
        if len(made.events) > 1 or label_as:
            event = CompositeEvent(
                events=made.events,
                label_as={"type": label_as, "data": {}} if label_as else None,
            )
            event.cleared = {}
        if made.tables is not None:
            changed = self._compared(made.tables, made.loaded, mark=True)
            event.cleared = {
                **event.cleared,
                **{str(device_id): saved for device_id, saved in changed.items()},
            }
        self._add_to_history(event)

    def append(self, event: Event) -> Event:
        if self._as_one is not None:
            return self._apply_as_one(self._as_one, event)
        # A failing apply/commit (e.g. a foreign-key violation from a stale id) must not leave the
        # shared session in a pending-rollback state, or every later operation raises. Roll back and
        # re-raise: the redo-branch truncation is undone too, and the cursor stays put, so the store
        # is left exactly as before the failed append.
        try:
            self._begin_step()
            self._drop_undone()
            self._run(event, event.apply, undo=False)
            stamp_modified(self._session, event)
            self._add_to_history(event)
        except Exception:
            self._session.rollback()
            raise
        return event

    def _drop_undone(self) -> None:
        # Consecutive edits have no redo branch to discard. After opening or
        # redoing it may still be unknown, even with the cursor at zero.
        if self._can_redo is not False:
            dropped = self._session.execute(
                delete(EventModel)
                .where(EventModel.id > self._cursor)
                .returning(EventModel.data)
            )
            # A rollback (of a trial) brings them back.
            self._note_ids(dropped.scalars())

    def _add_to_history(self, event: Event) -> None:
        """Store ``event``, which is applied, and commit it."""
        model = EventModel(
            type=event.event_type,
            data=event_data(event),
            origin=history_origin.get(),
            timestamp=datetime.now(UTC),
            reverted=False,
        )
        self._session.add(model)
        self._session.flush()
        event_id = model.id
        self.commit_history(appended=True)
        self._cursor = event_id
        self._can_redo = False

    @staticmethod
    def _store(model: EventModel, event: Event) -> None:
        """Keep what the undone or redone event has captured this time: the loaded state may
        have changed since it was made."""
        data = event_data(event)
        if _stored(data) != _stored(model.data):
            model.data = data

    def _name_composite(self, model: EventModel, label: str) -> None:
        if model.type != CompositeEvent.event_type:
            return
        if model.data.get("label") is not None or model.data.get("label_as"):
            return
        model.data = {**model.data, "label": label}
        try:
            self._session.commit()
            self._history_base = object()
        except Exception:
            self._session.rollback()
            raise

    def group_since(self, start: int, label: str | None = None) -> None:
        """Make the events appended after the cursor ``start`` one undo step (one composite
        event, ``label`` naming it in the history). They are applied already, with the state
        their undo needs, so nothing is applied again. A single one stays as it is, but gets the
        ``label`` when it is a composite event without a name. A ``start`` the history moved
        below since (undone events) leaves it as it is."""
        models = (
            self._session.execute(
                select(EventModel)
                .where(EventModel.id > start)
                .order_by(EventModel.id.asc())
            )
            .scalars()
            .all()
        )
        if any(model.reverted for model in models):
            return
        if len(models) == 1 and label is not None:
            self.require_unchanged()
            self._name_composite(models[0], label)
        if len(models) < 2:
            return
        events = [deserialize_event(model.type, model.data) for model in models]
        composite = CompositeEvent(events=events, label=label)
        try:
            self._begin_step()
            for model in models:
                self._session.delete(model)
            grouped = EventModel(
                type=composite.event_type,
                data=composite.to_dict(),
                timestamp=models[-1].timestamp,
                origin="mcp"
                if any(model.origin == "mcp" for model in models)
                else "user",
                reverted=False,
            )
            self._session.add(grouped)
            self._session.flush()
            event_id = grouped.id
            self.commit_history()
        except Exception:
            self._session.rollback()
            raise
        self._cursor = event_id
        self._can_redo = False

    def undo(self) -> bool:
        self.require_own_steps()
        if not self.can_undo():
            self.require_unchanged()
            return False

        try:
            self._begin_step()
            model = self._session.get(EventModel, self._cursor)
            if model is None:
                return False

            event = deserialize_event(model.type, model.data)
            self._run(event, event.revert, undo=True)
            stamp_modified(self._session, event, reverting=True)
            self._store(model, event)
            model.reverted = True

            prev = self._session.execute(
                select(EventModel.id)
                .where(EventModel.id < self._cursor)
                .where(EventModel.reverted == False)  # noqa: E712
                .order_by(EventModel.id.desc())
                .limit(1)
            ).scalar()
            self.commit_history()
        except Exception:
            self._session.rollback()
            raise

        self._cursor = prev if prev is not None else 0
        self._can_redo = True
        return True

    def redo_branch(self) -> list[HistoryEntry]:
        """The events ``redo`` would apply again, oldest first (see :meth:`restore_redo`)."""
        models = (
            self._session.execute(
                select(EventModel)
                .where(EventModel.id > self._cursor)
                .order_by(EventModel.id.asc())
            )
            .scalars()
            .all()
        )
        return [_entry(model) for model in models]

    def restore_redo(self, branch: Sequence[HistoryEntry]) -> None:
        """Drop the events above the cursor and put ``branch`` (a :meth:`redo_branch` taken at
        this cursor) back as the events ``redo`` applies again, with their ids."""
        try:
            self._begin_step()
            self._session.execute(
                delete(EventModel).where(EventModel.id > self._cursor)
            )
            self._session.add_all(
                EventModel(
                    id=entry.id,
                    type=entry.event_type,
                    data=entry.data,
                    timestamp=entry.timestamp,
                    origin=entry.origin,
                    reverted=True,
                )
                for entry in branch
            )
            self.commit_history()
        except Exception:
            self._session.rollback()
            raise
        self._can_redo = bool(branch)

    def redo(self) -> bool:
        self.require_own_steps()
        if not self.can_redo():
            self.require_unchanged()
            return False

        try:
            self._begin_step()
            next_id = self._session.execute(
                select(EventModel.id)
                .where(EventModel.id > self._cursor)
                .where(EventModel.reverted == True)  # noqa: E712
                .order_by(EventModel.id.asc())
                .limit(1)
            ).scalar()
            if next_id is None:
                return False

            model = self._session.get(EventModel, next_id)
            if model is None:
                return False

            event = deserialize_event(model.type, model.data)
            before_redo(event)
            self._run(event, event.apply, undo=False)
            stamp_modified(self._session, event)
            self._store(model, event)
            model.reverted = False
            self.commit_history()
        except Exception:
            self._session.rollback()
            raise

        self._cursor = next_id
        self._can_redo = None
        return True

    def can_undo(self) -> bool:
        return self._cursor > 0

    def can_redo(self) -> bool:
        if self._can_redo is None:
            self._can_redo = (
                self._session.execute(
                    select(EventModel.id)
                    .where(EventModel.id > self._cursor)
                    .where(EventModel.reverted == True)  # noqa: E712
                    .limit(1)
                ).scalar()
                is not None
            )
        return self._can_redo

    def peek_undo(self) -> tuple[str, dict[str, Any]] | None:
        """The (type, data) of the event ``undo()`` would revert next, or ``None``."""
        if not self.can_undo():
            return None
        model = self._session.get(EventModel, self._cursor)
        return None if model is None else (model.type, model.data)

    def peek_redo(self) -> tuple[str, dict[str, Any]] | None:
        """The (type, data) of the event ``redo()`` would re-apply next, or ``None``."""
        next_id = self._session.execute(
            select(EventModel.id)
            .where(EventModel.id > self._cursor)
            .where(EventModel.reverted == True)  # noqa: E712
            .order_by(EventModel.id.asc())
            .limit(1)
        ).scalar()
        if next_id is None:
            return None
        model = self._session.get(EventModel, next_id)
        return None if model is None else (model.type, model.data)

    def jump_to(self, target_id: int) -> None:
        with self.keep_security_tables():
            while self._cursor > target_id and self.can_undo():
                self.undo()
            while self._cursor < target_id and self.can_redo():
                self.redo()

    def history(self, *, after: int = 0) -> list[HistoryEntry]:
        """Steps newer than ``after``, newest first. The caller supplies the labels."""
        models = (
            self._session.execute(
                select(EventModel)
                .where(EventModel.id > after)
                .order_by(EventModel.id.desc())
            )
            .scalars()
            .all()
        )
        return [_entry(model) for model in models]

    @property
    def cursor(self) -> int:
        return self._cursor
