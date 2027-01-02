"""Monitor service: the recordings of the Group Monitor, Bus Monitor and Bus Activity, the
latest group-address values, and GroupValueWrite / GroupValueRead / replay sending.

Every frame of the normal connection lands in exactly one log: group telegrams in the Group
Monitor, everything else (including every frame the app sends) in Bus Activity.

Frames arrive on the connection threads and are stored raw; decoding and formatting happen on
the UI thread when rows are shown."""

from __future__ import annotations

import socket
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from functools import cached_property
from typing import TYPE_CHECKING, Any

from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.dpt.payload import DPTArray, DPTBinary
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import GroupAddress as XGroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite

from xknxeditor.app.local_time import RecentText
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
from xknxeditor.app.plugins.connection.service import (
    SECURED_OPERATION_RUNS,
    SHOWN_BY_CALLER,
    BusmonitorState,
    send_failure_text,
)
from xknxeditor.app.plugins.connection.write_guard import (
    BusWritesBlocked,
    check_frame,
    is_bus_write,
    protected_allows,
    protected_reason,
)
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.address_filter import AddressFilters
from xknxeditor.app.plugins.monitor.frames import (
    L_DATA_CON,
    L_DATA_IND,
    L_DATA_REQ,
    FrameInfo,
    individual_address_text,
)
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import (
    LogPart,
    Missing,
    Mode,
    MonitorRecord,
    RecordKind,
    TelegramLog,
    datetime_to_ticks,
    match_acknowledgement,
    now_ticks,
)
from xknxeditor.app.plugins.monitor.replay import (
    Replayer,
    ReplayPlan,
    ReplaySends,
    RunningReplay,
    build_plan,
)

if TYPE_CHECKING:
    from xknxeditor.app.net import TelegramSource
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.connection.service import ConnectionService, LinkInfo


@dataclass
class LiveValue:
    payload: Any  # DPTArray | DPTBinary
    timestamp: datetime
    service: str  # "Write" | "Response"

    @cached_property
    def _time(self) -> RecentText:
        # Cached: the conversion to local time does a tzset (getenv/notify) on macOS and the
        # monitor re-renders every frame.
        return RecentText(self.timestamp)

    @property
    def time_str(self) -> str:
        """When the value arrived, in the regional format: the time, with the date when it was not
        today."""
        return self._time.text


@dataclass
class TelegramRecord:
    """A group telegram of the Group Monitor in the shape the MCP tools report."""

    timestamp: datetime
    source: str  # individual address
    destination: str  # group address
    service: str  # "Write" | "Response" | "Read"
    payload: Any  # raw DPTArray/DPTBinary value, or None for Read
    destination_raw: int = 0  # 16-bit group address value


class MonitorKind(Enum):
    GROUP = "group"
    BUS = "bus"
    ACTIVITY = "activity"


# The monitors that record the normal connection; together they hold every frame it carries.
LINK_LAYER_KINDS = (MonitorKind.GROUP, MonitorKind.ACTIVITY)


class Channel:
    """The recording state of one monitor."""

    def __init__(self, kind: MonitorKind) -> None:
        self.kind = kind
        self.log = TelegramLog()
        # The user wants to record (Group Monitor and Bus Activity record while connected).
        self.recording = kind is not MonitorKind.BUS
        # A start entry was written and no stop entry since.
        self.session = False
        # The session has an entry that its connection was lost, and none since that it is back.
        self.lost = False
        self.connection_name = ""
        # The connection of the last session, as its start entry has it.
        self.link: LinkInfo | None = None
        # The start entry of the last session.
        self.start_entry: MonitorRecord | None = None
        # The session records another program's telegrams (see MonitorService.on_foreign_cemi).
        self.foreign = False
        # Which telegrams its table shows; the log has all of them.
        self.address_filters = AddressFilters()


class MonitorService:
    def __init__(
        self,
        connection: ConnectionService,
        clock: Callable[[], int] = now_ticks,
    ) -> None:
        self._connection = connection
        self._clock = clock
        self._log: Logger | None = None
        self._lock = threading.RLock()
        # address string -> latest value seen. Written on the interface thread, read on the UI
        # thread; dict item assignment is atomic under the GIL, which is enough here.
        self._values: dict[str, LiveValue] = {}
        # Grows after every change of the latest values (see latest_values).
        self._values_version = 0
        self.channels = {kind: Channel(kind) for kind in MonitorKind}
        # Monotonic timestamps of every bus frame, for the bus-load (telegrams/s) readout. Kept
        # separate from the logs so clearing a log doesn't reset the load.
        self._load_stamps: deque[float] = deque(maxlen=8192)
        self._replay: RunningReplay | None = None
        # Why the running replay left telegrams out, each reason told once.
        self._replay_told: set[str] = set()
        # Outcome of the last replay: (sent, cancelled).
        self.replay_result: tuple[int, bool] | None = None
        self.host = socket.gethostname()
        # Set by the host to persist a new max_records value.
        self.on_max_records_changed: Callable[[MonitorKind, int], None] | None = None
        # Sends a group telegram through another program's connection while this app has none
        # (Home Assistant's KNX integration); False when it cannot. Set by the host.
        self.send_elsewhere: (
            Callable[[str, GroupValueWrite | GroupValueRead], bool] | None
        ) = None
        # Whether send_elsewhere can send now. Set by the host.
        self.elsewhere_available: Callable[[], bool] | None = None
        # The writers of each group address seen in the Group Monitor (see group_writers): the
        # log's generation and how many of its records were read, and a version that grows with
        # every new writer.
        self._writers: dict[int, set[int]] = {}
        self._writers_read: tuple[int, int] = (-1, 0)
        self._writers_keys = 0
        # Brings the keys of secured telegrams up to date (see GroupKeys.refresh). Set by the host.
        self.refresh_group_keys: Callable[[], None] = lambda: None
        self._writers_version = 0
        # The open connection (or the bus monitor's, while that is on) is lost at the moment.
        self._link_lost = False
        self._busmonitor_on = False
        # The connection last recorded: while it is lost and opened anew, there is no other.
        self._last_link: LinkInfo | None = None

    def can_send(self) -> bool:
        """Whether group telegrams can be sent: over this app's connection or another
        program's (see send_elsewhere)."""
        return self.is_connected() or (
            self.elsewhere_available is not None and self.elsewhere_available()
        )

    def set_logger(self, log: Logger) -> None:
        self._log = log

    def channel(self, kind: MonitorKind) -> Channel:
        return self.channels[kind]

    # --- incoming (connection threads) ------------------------------------

    def on_raw_cemi(
        self, raw_cemi: bytes, _source: TelegramSource | None = None
    ) -> None:
        """A frame received on the normal connection.

        Group telegrams (L_Data.ind, and positive L_Data.con of the app's own) go to the Group
        Monitor and, with a value, to the latest values; every other frame goes to Bus Activity
        (see :func:`is_activity_frame`). A negative L_Data.con is of a telegram no device took."""
        if not raw_cemi:
            return
        record = MonitorRecord(
            kind=RecordKind.TELEGRAM, ticks=self._clock(), raw=raw_cemi
        )
        frame = record.frame
        if (replay := self._replay) is not None:
            replay.sends.heard(frame)
        code = raw_cemi[0]
        if frame is not None and frame.is_data and code in (L_DATA_IND, L_DATA_CON):
            self._load_stamps.append(time.monotonic())
        if frame is not None and is_group_monitor_frame(code, frame):
            payload = frame.value_payload
            if payload is not None and frame.destination is not None:
                kind = (
                    "Write" if isinstance(frame.apci, GroupValueWrite) else "Response"
                )
                self._keep_value(
                    str(XGroupAddress(frame.destination)),
                    LiveValue(payload=payload, timestamp=datetime.now(), service=kind),
                )
            self._append(self.channels[MonitorKind.GROUP], record)
        elif is_activity_frame(code, frame):
            self._append(self.channels[MonitorKind.ACTIVITY], record)

    def on_sent_cemi(self, raw_cemi: bytes) -> None:
        """A frame the app sent (L_Data.req)."""
        if not raw_cemi or raw_cemi[0] != L_DATA_REQ:
            return
        self._append(
            self.channels[MonitorKind.ACTIVITY],
            MonitorRecord(kind=RecordKind.TELEGRAM, ticks=self._clock(), raw=raw_cemi),
        )

    def on_busmonitor_cemi(self, raw_cemi: bytes) -> None:
        """A frame of the bus monitor connection (L_Busmon.ind)."""
        if not raw_cemi:
            return
        channel = self.channels[MonitorKind.BUS]
        record = MonitorRecord(
            kind=RecordKind.TELEGRAM, ticks=self._clock(), raw=raw_cemi
        )
        frame = record.frame
        if frame is not None and frame.ack is not None:
            match_acknowledgement(channel.log.last(), record)
        elif frame is not None and frame.is_data:
            self._load_stamps.append(time.monotonic())
        self._append(channel, record)

    def on_foreign_cemi(
        self, raw_cemi: bytes, when: datetime, link: LinkInfo, *, log: bool = True
    ) -> bool:
        """A group telegram another program's connection carried at ``when`` (Home Assistant's
        KNX integration, ``link``): to the latest values and, with ``log``, the Group Monitor,
        while this app has no connection of its own (that one carries the same telegrams).
        True when taken."""
        if self.is_connected() or not raw_cemi:
            return False
        record = MonitorRecord(
            kind=RecordKind.TELEGRAM, ticks=datetime_to_ticks(when), raw=raw_cemi
        )
        frame = record.frame
        if frame is None or not is_group_monitor_frame(raw_cemi[0], frame):
            return False
        payload = frame.value_payload
        if payload is not None and frame.group_value and frame.destination is not None:
            key = str(XGroupAddress(frame.destination))
            known = self._values.get(key)
            if known is None or known.timestamp <= when:
                kind = (
                    "Write" if isinstance(frame.apci, GroupValueWrite) else "Response"
                )
                self._keep_value(
                    key, LiveValue(payload=payload, timestamp=when, service=kind)
                )
        channel = self.channels[MonitorKind.GROUP]
        if not log or not channel.recording:
            return True
        with self._lock:
            if not channel.session or channel.connection_name != link.endpoint_name:
                self._stop_session(channel)
                self._start_session(channel, link, Mode.LINK_LAYER, foreign=True)
            record.connection_name = channel.connection_name
            channel.log.append(record)
        return True

    def load_foreign(
        self, frames: Iterable[tuple[bytes, datetime]], link: LinkInfo
    ) -> int:
        """Replace the Group Monitor's entries with group telegrams another program's connection
        recorded (``link``), as a loaded recording is (recording stops). Returns how many of them
        the monitor has now: the newest, up to its cap."""
        records: list[MonitorRecord] = []
        for raw, when in sorted(frames, key=lambda item: item[1]):
            record = MonitorRecord(
                kind=RecordKind.TELEGRAM,
                ticks=datetime_to_ticks(when),
                raw=raw,
                connection_name=link.endpoint_name,
            )
            if record.frame is not None and is_group_monitor_frame(
                raw[0], record.frame
            ):
                records.append(record)
        start = MonitorRecord(
            kind=RecordKind.START,
            ticks=records[0].ticks if records else self._clock(),
            connection_name=link.name,
            mode=Mode.LINK_LAYER,
            host=link.host,
            connection_options=link.options,
            connector_type=link.connector,
            medium_type=link.medium,
        )
        left_out = self.load(MonitorKind.GROUP, [start, *records])
        # The first one left out is the start entry.
        return len(records) - max(left_out - 1, 0)

    def _keep_value(self, key: str, value: LiveValue) -> None:
        with self._lock:
            self._values[key] = value
            self._values_version += 1

    def _forget_values(self) -> None:
        with self._lock:
            self._values = {}
            self._values_version += 1

    def _append(self, channel: Channel, record: MonitorRecord) -> None:
        if not channel.session:
            if channel.kind is MonitorKind.BUS or not channel.recording:
                return
            # Frames can arrive before the connected event.
            self._start_session(channel, self._link_info(), Mode.LINK_LAYER)
        record.connection_name = channel.connection_name
        channel.log.append(record)

    def _link_info(self) -> LinkInfo | None:
        link: LinkInfo | None = getattr(self._connection, "link_info", None)
        if link is None and self._link_lost:
            return self._last_link
        return link

    # --- connection events ------------------------------------------------

    def on_connected(self) -> None:
        # Not the connection a replay was started on, which goes on only when that one is back
        # (see on_link_state).
        self.stop_replay()
        self._forget_values()
        self._link_restored()
        for kind in LINK_LAYER_KINDS:
            channel = self.channels[kind]
            if channel.foreign:
                # Another program's telegrams were recorded until now (see on_foreign_cemi).
                self._stop_session(channel)
            if channel.recording and not channel.session:
                self._start_session(channel, self._link_info(), Mode.LINK_LAYER)

    def on_disconnected(self) -> None:
        if (replay := self._replay) is not None:
            replay.cancel()
            replay.sends.lose()
        self._link_lost = False
        for kind in LINK_LAYER_KINDS:
            self._stop_session(self.channels[kind])

    def on_link_state(self, established: bool) -> None:
        """The open connection (or the bus monitor's) is lost or back. A loss is reported again
        with every failed attempt to reconnect: only the first one is recorded."""
        if not established:
            with self._lock:
                self._link_lost = True
                replay = self._replay
                for channel in self.channels.values():
                    self._record_loss(channel)
            if replay is not None:
                replay.sends.lose()
            return
        self._link_restored()
        # Read after that: one that started before has seen the loss.
        if (replay := self._replay) is not None and self._reaches_target(replay):
            replay.sends.resume()
        if self.is_connected():
            for kind in LINK_LAYER_KINDS:
                channel = self.channels[kind]
                if channel.session and channel.foreign:
                    # Recorded while the connection was opened anew.
                    self._stop_session(channel)
                    self._start_session(channel, self._link_info(), Mode.LINK_LAYER)

    def _record_loss(self, channel: Channel) -> None:
        """Record that the connection of ``channel`` is lost, once per loss."""
        if not channel.session or channel.foreign or channel.lost:
            return
        channel.lost = True
        self._append_link_event(channel, RecordKind.CONNECTION_LOST)

    def _link_restored(self) -> None:
        """Record in every monitor that has the loss that the connection is back."""
        with self._lock:
            self._link_lost = False
            for channel in self.channels.values():
                if channel.session and channel.lost:
                    channel.lost = False
                    self._append_link_event(channel, RecordKind.CONNECTION_ESTABLISHED)

    def _append_link_event(self, channel: Channel, kind: RecordKind) -> None:
        channel.log.append(self._link_event(channel, kind))

    def _link_event(self, channel: Channel, kind: RecordKind) -> MonitorRecord:
        return MonitorRecord(
            kind=kind,
            ticks=self._clock(),
            connection_name=channel.connection_name,
        )

    def on_busmonitor_state(self, state: BusmonitorState) -> None:
        channel = self.channels[MonitorKind.BUS]
        self._busmonitor_on = state is not BusmonitorState.OFF
        if state is BusmonitorState.STARTING or state is BusmonitorState.OFF:
            self._link_lost = False
        if state is BusmonitorState.RUNNING:
            channel.recording = True
            if not channel.session:
                self._start_session(
                    channel, self._connection.busmonitor_link, Mode.BUSMONITOR
                )
        elif state is BusmonitorState.OFF:
            channel.recording = False
            self._stop_session(channel)

    def _start_session(
        self,
        channel: Channel,
        link: LinkInfo | None,
        mode: Mode,
        *,
        foreign: bool = False,
    ) -> None:
        """Write a start entry, and right after it that the connection is lost when it is;
        ``foreign``: ``link`` is another program's connection."""
        with self._lock:
            if link is not None and mode is Mode.LINK_LAYER and not foreign:
                self._last_link = link
            channel.connection_name = link.endpoint_name if link is not None else ""
            channel.link = link
            channel.session = True
            channel.foreign = foreign
            channel.lost = False
            channel.start_entry = MonitorRecord(
                kind=RecordKind.START,
                ticks=self._clock(),
                connection_name=link.name if link is not None else "",
                mode=mode,
                host=self.host,
                connection_options=link.options if link is not None else "",
                connector_type=link.connector if link is not None else "",
                medium_type=link.medium if link is not None else "",
            )
            channel.log.append(channel.start_entry)
            if self._link_lost:
                self._record_loss(channel)

    def _stop_session(self, channel: Channel) -> None:
        with self._lock:
            if not channel.session:
                return
            channel.session = False
            channel.log.append(
                MonitorRecord(
                    kind=RecordKind.STOP,
                    ticks=self._clock(),
                    connection_name=channel.connection_name,
                )
            )

    # --- user actions -----------------------------------------------------

    def is_connected(self) -> bool:
        return self._connection.xknx is not None

    def start(self, kind: MonitorKind) -> None:
        """Start recording; the Bus Monitor connects in bus monitor mode."""
        channel = self.channels[kind]
        if kind is MonitorKind.BUS:
            self._connection.start_busmonitor()
            return
        channel.recording = True
        # A lost connection may be closed at the moment, to be opened anew.
        reopening = self._link_lost and not self._busmonitor_on
        if (self.is_connected() or reopening) and not channel.session:
            self._start_session(channel, self._link_info(), Mode.LINK_LAYER)

    def stop(self, kind: MonitorKind) -> None:
        """Stop recording; the Bus Monitor closes its connection and restores the normal one."""
        channel = self.channels[kind]
        if kind is MonitorKind.BUS:
            self._connection.stop_busmonitor()
            return
        channel.recording = False
        self._stop_session(channel)

    def clear_log(self, kind: MonitorKind) -> None:
        """Remove all entries; a running recording continues with a new start entry, one of
        another program's telegrams as such."""
        channel = self.channels[kind]
        with self._lock:
            channel.log.clear()
            if channel.session:
                channel.session = False
                if channel.foreign:
                    link = channel.link
                elif kind is MonitorKind.BUS:
                    link = getattr(self._connection, "busmonitor_link", None)
                else:
                    link = self._link_info()
                mode = Mode.BUSMONITOR if kind is MonitorKind.BUS else Mode.LINK_LAYER
                self._start_session(channel, link, mode, foreign=channel.foreign)

    def load(self, kind: MonitorKind, records: Iterable[MonitorRecord]) -> int:
        """Replace the entries with a loaded recording; recording stops. Returns how many of
        them, the oldest ones, were left out because of the monitor's cap."""
        channel = self.channels[kind]
        if kind is MonitorKind.BUS:
            self._connection.stop_busmonitor()
        else:
            channel.recording = False
        with self._lock:
            channel.session = False
            return channel.log.replace(records).left_out

    def going_on(self, kind: MonitorKind) -> list[MonitorRecord]:
        """The entries with which a running recording goes on after saved ones that replace its
        log: that it starts now, and that its connection is lost when it is. None while nothing
        records. Without them the time between the two recordings would not show."""
        channel = self.channels[kind]
        with self._lock:
            if not channel.session or channel.start_entry is None:
                return []
            entries = [
                replace(channel.start_entry, ticks=self._clock(), cells_key=None)
            ]
            if channel.lost:
                entries.append(self._link_event(channel, RecordKind.CONNECTION_LOST))
            return entries

    # --- latest values and the legacy telegram list -----------------------

    def latest(self, address: str) -> LiveValue | None:
        # Look up by the same canonical key used when storing (str(XGroupAddress(raw))), so an
        # equivalent address written in another style (e.g. 1/515 or 2563 for 1/2/3) still hits
        # the cache instead of missing on an exact string match.
        try:
            key = str(XGroupAddress(address))
        except CouldNotParseAddress:
            key = address
        return self._values.get(key)

    @property
    def values_version(self) -> int:
        """Another number after every change of the latest values."""
        return self._values_version

    def latest_values(self) -> tuple[int, dict[str, LiveValue]]:
        """All latest values by :meth:`value_key`, and the :attr:`values_version` they are of."""
        with self._lock:
            return self._values_version, dict(self._values)

    @staticmethod
    def value_key(raw: int) -> str:
        """The key of the group address ``raw`` in :meth:`latest_values`."""
        return str(XGroupAddress(raw))

    def latest_text(
        self, address: str, dpt: str | None
    ) -> tuple[str, str, float] | None:
        """The last value seen on ``address`` as the Group Monitor shows it in ``dpt`` (with its
        unit), when it arrived (with the date when not today), and that time as a sortable epoch
        (to tell which of several addresses is the most recent); None when nothing has been seen
        there yet."""
        from xknxeditor.app.dpt_formats import cached_master_formats
        from xknxeditor.app.plugins.monitor.formatting import group_value_text
        from xknxeditor.app.regional import regional_format

        value = self.latest(address)
        if value is None:
            return None
        text = group_value_text(
            value.payload,
            dpt,
            cached_master_formats(getattr(self._connection, "master", None)),
            regional_format().decimal,
        )
        return text, value.time_str, value.timestamp.timestamp()

    def merged_log(
        self, kinds: Iterable[MonitorKind] = LINK_LAYER_KINDS
    ) -> list[tuple[MonitorKind, MonitorRecord]]:
        """The telegram entries of the given monitors, merged by time (oldest first)."""
        entries = [
            (kind, record)
            for kind in kinds
            for record in self.channels[kind].log.snapshot()
            if record.is_telegram
        ]
        entries.sort(key=lambda entry: entry[1].ticks)
        return entries

    def read_group_log(self, last: MonitorRecord | None) -> LogPart:
        """The entries of the Group Monitor after ``last`` (see :meth:`TelegramLog.read_on`), so
        a caller can add new ones to what it derived from the others."""
        # The version first: what is decoded with newer keys is only read once more.
        version = frames.group_keys_version()
        part = self.channels[MonitorKind.GROUP].log.read_on(last)
        return part._replace(keys_version=version)

    def is_group_recording(self) -> bool:
        """Whether the Group Monitor records now: it is started, and connected."""
        channel = self.channels[MonitorKind.GROUP]
        return channel.session and not channel.lost

    def clear_address_filters(self) -> None:
        """Show the telegrams of every address again in all monitors."""
        for channel in self.channels.values():
            channel.address_filters = AddressFilters()

    def telegrams(
        self, limit: int = 0, addresses: AddressFilters | None = None
    ) -> list[TelegramRecord]:
        """The group telegrams of the Group Monitor, oldest first; only those that ``addresses``
        lets pass (not the filters set in the window), and of these only the newest ``limit``
        when ``limit`` is positive."""
        result: list[TelegramRecord] = []
        for record in reversed(self.channels[MonitorKind.GROUP].log.snapshot()):
            if 0 < limit <= len(result):
                break
            frame = record.frame if record.is_telegram else None
            if frame is None or not frame.group_value or frame.destination is None:
                continue
            if addresses is not None and not addresses.passes(frame):
                continue
            apci = frame.apci
            if isinstance(apci, GroupValueWrite):
                service, payload = "Write", apci.value
            elif isinstance(apci, GroupValueResponse):
                service, payload = "Response", apci.value
            elif isinstance(apci, GroupValueRead):
                service, payload = "Read", None
            else:
                continue
            result.append(
                TelegramRecord(
                    timestamp=datetime.fromtimestamp(record.ticks / 10_000_000),
                    source=individual_address_text(frame.source or 0),
                    destination=str(XGroupAddress(frame.destination)),
                    service=service,
                    payload=payload,
                    destination_raw=frame.destination,
                )
            )
        result.reverse()
        return result

    def group_writers(self) -> tuple[int, dict[int, set[int]]]:
        """Which individual addresses sent a write or a response to which group address in the
        Group Monitor's log (both raw), received from the bus: the app's own telegrams are left
        out. Read incrementally, only the records added since the last call; the first value
        grows whenever a new pair was seen (or the log was cleared or trimmed), so a caller can
        cache what it derives from the second. All are read again once there are other group keys.
        Call on the UI thread; do not change the dict."""
        self.refresh_group_keys()
        version = frames.group_keys_version()
        if version != self._writers_keys:
            self._writers_keys = version
            self._writers_read = (-1, 0)
        log = self.channels[MonitorKind.GROUP].log
        generation, seen = self._writers_read
        added = log.since(generation, seen)
        if added is None:
            generation = log.generation
            added = log.snapshot()
            seen = 0
            if self._writers:
                self._writers = {}
                self._writers_version += 1
        for record in added:
            frame = record.frame if record.is_telegram and record.from_bus else None
            if (
                frame is None
                or frame.source is None
                or frame.destination is None
                or not frame.group
                or not isinstance(frame.apci, GroupValueWrite | GroupValueResponse)
            ):
                continue
            sources = self._writers.setdefault(frame.destination, set())
            if frame.source not in sources:
                sources.add(frame.source)
                self._writers_version += 1
        self._writers_read = (generation, seen + len(added))
        return self._writers_version, self._writers

    def bus_load(self, window: float = 3.0) -> float:
        """Recent bus load in telegrams/second, averaged over the last ``window`` seconds.

        Counts every bus frame (not just group telegrams). Independent of the telegram logs, so
        clearing a log does not reset it."""
        cutoff = time.monotonic() - window
        stamps = self._load_stamps
        while stamps and stamps[0] < cutoff:
            stamps.popleft()
        return len(stamps) / window

    def clear(self) -> None:
        """Clear the latest values and the Group Monitor's telegrams."""
        self._forget_values()
        self.clear_log(MonitorKind.GROUP)

    def missing(self, kind: MonitorKind) -> Missing:
        """How many of its oldest entries the monitor ``kind`` lacks because of its cap."""
        return self.channels[kind].log.missing

    def max_records(self, kind: MonitorKind) -> int:
        """The cap on the records the monitor ``kind`` keeps; each monitor has its own."""
        return self.channels[kind].log.max_records

    def set_max_records(self, kind: MonitorKind, value: int) -> None:
        """Change the cap of the monitor ``kind`` and trim it down to it right away. Fires
        :attr:`on_max_records_changed` when the value differs from the current one, so the
        host can persist it."""
        previous = self.max_records(kind)
        self.channels[kind].log.set_max_records(value)
        new = self.max_records(kind)
        if new != previous and self.on_max_records_changed is not None:
            self.on_max_records_changed(kind, new)

    # --- outgoing (UI thread) ---------------------------------------------

    def protected_reason(self, address: str) -> str:
        """Why nothing may be sent to ``address`` (any spelling of a group address), "" when
        it may: it is a protected group address (Settings > Connection)."""
        return protected_reason(address)

    def secure_sender_refusal(self, address: str, *, write: bool) -> str:
        """Why a group write (``write``) or read to ``address`` is not sent through the editor's
        connection, "" when it is: it is sent secured by a device that sends on it, and none
        can."""
        if not self.is_connected():
            return ""
        return self._connection.secure_sender_refusal(address, write=write)

    def local_device_reason(self) -> str:
        """Why no group telegram is sent through the editor's connection, "" when they are:
        it reaches only a USB interface's own device (local device access)."""
        return self._connection.local_device_refusal(reaches="group") or ""

    def send_payload(self, address: str, payload: DPTBinary | DPTArray) -> bool:
        """Send an already encoded value as a GroupValueWrite; False when it was refused."""
        return self._send(address, GroupValueWrite(payload))

    def send_read(self, address: str) -> bool:
        """Send a GroupValueRead; False when it was refused."""
        return self._send(address, GroupValueRead())

    def _send(self, address: str, payload: GroupValueWrite | GroupValueRead) -> bool:
        """Send ``payload`` to ``address``; False when it was refused."""
        # Nothing is sent to a protected group address, not even a read; checked here, as the
        # way through Home Assistant's connection never passes the editor's interface.
        if reason := protected_reason(address):
            self._tell_refused(
                "not sent", CONNECTION_S.SEND_PROTECTED, address=address, reason=reason
            )
            return False
        # Block Bus Writes holds also for a write sent through Home Assistant's connection,
        # which never passes the editor's interface.
        if isinstance(payload, GroupValueWrite) and self._connection.writes_refused(
            "group write"
        ):
            return False
        # Through the editor's own connection to a USB interface's own device, none is sent.
        if self._connection.local_device_refused("group telegram", reaches="group"):
            return False
        # One the connection sends secured goes through a device that sends on it; none is sent
        # when no device can.
        write = isinstance(payload, GroupValueWrite)
        if reason := self.secure_sender_refusal(address, write=write):
            text = (
                CONNECTION_S.REFUSED_BUSY
                if reason == SECURED_OPERATION_RUNS
                else CONNECTION_S.NO_SECURE_SENDER_WRITE
                if write
                else CONNECTION_S.NO_SECURE_SENDER_READ
            )
            self._tell_refused(
                "not sent",
                text.format(address=address),
                address=address,
                reason=reason,
            )
            return False
        # Without a connection of its own: through another program's (Home Assistant's), which
        # shows the telegram as its own (see on_foreign_cemi).
        connected = self.is_connected()
        if (
            not connected
            and self.send_elsewhere is not None
            and self.send_elsewhere(address, payload)
        ):
            return True
        # Without a connection nothing is sent; it tells that there is none.
        self._connection.send_group_telegram(address, payload)
        return connected

    def _warn(self, event: str, **kwargs: Any) -> None:
        if self._log is not None:
            self._log.warning(event, **kwargs)

    def _tell_refused(self, event: str, text: str, **fields: Any) -> None:
        """Log ``event`` and tell the user ``text``, from any thread."""
        if self._log is not None:
            self._connection.log_and_tell(self._log.warning, event, text, **fields)

    # --- replay -----------------------------------------------------------

    @property
    def replaying(self) -> bool:
        return self._replay is not None

    def replay_progress(self) -> tuple[int, int] | None:
        replay = self._replay
        return None if replay is None else (replay.sends.sent, replay.replayer.total)

    def start_replay(self, records: Iterable[MonitorRecord]) -> ReplayPlan:
        """Send the group telegrams of ``records`` again with their timing, on a worker thread.
        Data Secure telegrams and those to a secured group address are skipped. It ends when the
        connection or the project is closed; what falls into an outage is left out."""
        plan = build_plan(records, self._connection.is_secured)
        if plan.skipped_secure:
            # The window tells how many, in the user's language.
            self._warn(
                "Data Secure telegrams are not replayed",
                count=plan.skipped_secure,
                shown=SHOWN_BY_CALLER,
            )
        if not plan.items or self._replay is not None:
            return plan
        # A replay with only reads goes through, as single reads do.
        if any(
            is_bus_write(CEMIFrame.from_knx(item.raw)) for item in plan.items
        ) and self._connection.writes_refused("replay"):
            return replace(plan, items=[], blocked=True)
        refused = next(
            (
                reason
                for item in plan.items
                if (reason := protected_allows(CEMIFrame.from_knx(item.raw)))
            ),
            "",
        )
        text = CONNECTION_S.SEND_PROTECTED
        if not refused:
            # Group telegrams don't reach the bus while only the USB interface's own device is.
            refused = text = self.local_device_reason()
        if refused:
            self._tell_refused("replay not started", text, reason=refused)
            return replace(plan, items=[], refused=refused)
        link = self._connection.link_info
        sends = ReplaySends(self._connection.cancel_operation)
        replay = RunningReplay(
            Replayer(lambda raw: self._send_replayed(replay, raw)),
            sends,
            link.target if link is not None else None,
        )
        with self._lock:
            self._replay = replay
            if self._link_lost:
                sends.lose()
        self.replay_result = None
        self._replay_told.clear()

        def run() -> None:
            try:
                replay.replayer.run(plan.items)
            finally:
                # Final only now: a telegram can still wait for the interface.
                sent = sends.settle()
                self.replay_result = (sent, replay.replayer.cancelled)
                self._replay = None

        threading.Thread(target=run, name="Monitor-Replay", daemon=True).start()
        return plan

    def _reaches_target(self, replay: RunningReplay) -> bool:
        """Whether the interface ``replay`` was started on is connected. Ends the replay when it
        is another one, e.g. because the settings changed while the connection was lost."""
        if not self.is_connected():
            return False
        link = self._connection.link_info
        target = link.target if link is not None else None
        if target == replay.target:
            return True
        if target is not None:
            replay.cancel()
        return False

    def _send_replayed(self, replay: RunningReplay, raw: bytes) -> bool:
        """Send a frame of a replay; False when it was not. Block Bus Writes, the protected group
        addresses and the secured ones can change, and the connection can close, while it
        runs."""
        if not self._reaches_target(replay):
            return False
        frame = CEMIFrame.from_knx(raw)
        try:
            check_frame(lambda: self._connection.block_bus_writes, frame)
        except BusWritesBlocked as reason:
            self._tell_left_out(send_failure_text(reason), str(reason))
            return False
        destination = frame.data.dst_addr if isinstance(frame.data, CEMILData) else None
        if isinstance(destination, XGroupAddress) and self._connection.is_secured(
            destination
        ):
            self._tell_left_out(S.REPLAY_NOW_SECURED, f"{destination} is secured now")
            return False
        return replay.sends.send(raw, self._connection.send_cemi)

    def _tell_left_out(self, text: str, reason: str) -> None:
        """Log that a telegram of the replay is not sent; the user is told each ``text`` once."""
        event = "replayed telegram not sent"
        if text in self._replay_told:
            self._warn(event, reason=reason, shown=SHOWN_BY_CALLER)
        else:
            self._replay_told.add(text)
            self._tell_refused(event, text, reason=reason)

    def stop_replay(self) -> None:
        """End the replay, also for the telegrams that wait for the interface. From any thread."""
        if (replay := self._replay) is not None:
            replay.cancel()


def is_group_monitor_frame(code: int, frame: FrameInfo | None) -> bool:
    """A group telegram from the bus, or a positive L_Data.con of one the app sent."""
    if frame is None or not frame.group_value:
        return False
    return code == L_DATA_IND or (code == L_DATA_CON and not frame.confirm_error)


def is_activity_frame(code: int, frame: FrameInfo | None) -> bool:
    """A received frame that Bus Activity records: every frame that is not a Group Monitor
    frame, except a positive L_Data.con, which repeats the L_Data.req already recorded."""
    if is_group_monitor_frame(code, frame):
        return False
    if code != L_DATA_CON or frame is None or not frame.is_data:
        return True
    return frame.confirm_error
