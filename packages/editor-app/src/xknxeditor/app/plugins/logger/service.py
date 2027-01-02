from __future__ import annotations

import logging
import re
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

import structlog

from xknxeditor.app.cemi_diagnostics import cemi_error_details, without_frame_keys
from xknxeditor.app.error_text import without_credentials
from xknxeditor.app.local_time import RecentText
from xknxeditor.app.log_file import TIME_FORMAT, PlainTextFile, keep_more, session_log
from xknxeditor.download.log_text import without_keys

if TYPE_CHECKING:
    from xknxeditor.app.frame_log import FrameLogKeys

_MAX_RECORDS = 10_000

# ``shown`` of an entry whose toast is told apart from it, so that it gets no second one.
SHOWN_AS_TOAST = "toast"
# How many entries wait for the toast that tells them: without a window none ever comes.
_MAX_TOLD = 100

# How much of an entry its row shows (wider than any screen): a longer text would be measured
# every frame.
_LINE_LENGTH = 1_000

# What neither the window nor the clipboard can take: control characters (a NUL, which some gateway
# names carry, ends the text there) and halves of a surrogate pair (a file name that is no valid
# Unicode has them; Dear ImGui refuses the whole text).
_NOT_SHOWN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")

# Standard attributes present on every stdlib LogRecord; anything else came from ``extra=`` and is
# surfaced as payload. Computed once from a probe record so it tracks the running Python version.
_STDLIB_RECORD_ATTRS: set[str] = set(logging.makeLogRecord({}).__dict__.keys()) | {
    "message",
    "asctime",
    "taskName",
}

# Library package segment -> user-facing panel label (the library dir names differ from the label).
_PACKAGE_LABELS: dict[str, str] = {
    "proj": "project",
    "prod": "product",
    "datasecure": "keyring",
    "namespaces": "models",
    "editor_gui": "app",
}

# Loggers whose records reach the in-app log, each from the given level on: the packages' own, xknx's
# point-to-point connections (a telegram the device did not acknowledge and its repetitions, an
# unexpected sequence number, a disconnect by the device), the connection's steps (e.g. how a KNX USB
# interface takes reports, the individual address it turned out to have), and the rest of xknx from
# warnings on (a frame the interface did not confirm, a lost tunnel) - its debug output has every bus
# frame. Then the errors the app went on after: while drawing, in an edit on a worker, in work
# another thread handed over, and while storing what came from the bus. Not all editor logs:
# some of its warnings are for developers only.
_BRIDGED_LOGGERS: tuple[tuple[str, int], ...] = (
    ("xknxeditor", logging.DEBUG),
    ("xknx.management", logging.DEBUG),
    ("xknx.log", logging.INFO),
    ("xknx", logging.WARNING),
    ("editor_gui.draw_guard", logging.ERROR),
    ("editor_gui.app.background", logging.ERROR),
    ("xknxeditor.app.concurrency", logging.ERROR),
    ("xknxeditor.app.plugins.project.operations_service", logging.ERROR),
)
# A warning xknx gives for many frames (e.g. each one it cannot read) is logged this often within
# so many seconds; the further ones are counted.
_SAME_WARNINGS = 10
_REPEAT_SECONDS = 60.0
# Every frame sent to and received from the KNX interface, raw but
# without the octets of keys (``--log-frames``).
_FRAME_LOGGER = "xknx.raw_socket"


class _TeeStream:
    def __init__(self, *streams: Any) -> None:
        self._streams = streams

    def write(self, data: str) -> int:
        for stream in self._streams:
            try:
                stream.write(data)
            except UnicodeEncodeError:
                # A console in a legacy code page cannot show every character (e.g. Chinese text);
                # it gets a replacement character, the log file keeps the text.
                encoding = getattr(stream, "encoding", None) or "ascii"
                stream.write(data.encode(encoding, "replace").decode(encoding))
        return len(data)

    def flush(self) -> None:
        for stream in self._streams:
            stream.flush()


class _EditorHandler(logging.Handler):
    """Send editor diagnostics to the root logger, bypassing the library bridge."""

    def emit(self, record: logging.LogRecord) -> None:
        root = logging.getLogger()
        if root.isEnabledFor(record.levelno):
            root.handle(record)


_EDITOR_HANDLER = _EditorHandler()


class _StdlibBridgeHandler(logging.Handler):
    """Forwards the stdlib log records of ``_BRIDGED_LOGGERS`` into a :class:`LogService`."""

    def __init__(self, service: LogService, level: int = logging.DEBUG) -> None:
        super().__init__(level=level)
        self._service = service

    def retarget(self, service: LogService) -> None:
        """Point the (single, shared) bridge at the given service instance."""
        self._service = service

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._service.ingest_stdlib(record)
        except Exception:  # logging must never raise into the emitting call site
            self.handleError(record)


@dataclass
class LogRecord:
    timestamp: float
    level: str
    plugin: str
    event: str
    payload: dict[str, str] = field(default_factory=dict[str, str])
    # The traceback of the exception logged with the record, "" without one.
    traceback: str = ""

    @cached_property
    def _time(self) -> RecentText:
        return RecentText(datetime.fromtimestamp(self.timestamp))

    @property
    def timestamp_str(self) -> str:
        """The local time of the record in the regional format, with the date when it is not from
        today; made once a day (the log renders every frame)."""
        return self._time.text

    @cached_property
    def full_text(self) -> str:
        """The message and its values, as the row and the copied log have them."""
        if not self.payload:
            return self.event
        return "  ".join([self.event, *(f"{k}={v}" for k, v in self.payload.items())])

    @cached_property
    def line_parts(self) -> tuple[str, str]:
        """The message and its values as the row shows them: on one line, as all rows of the
        table have the same height, and cut where they are very long."""
        event = one_line(self.event)
        return event, one_line(self.full_text[len(self.event) :])

    @property
    def shortened(self) -> bool:
        """Whether the row shows the entry differently from what it is."""
        return "".join(self.line_parts) != self.full_text

    def as_text(self) -> str:
        """The record as a line of the copied log, with its traceback below."""
        line = f"{self.timestamp_str} {self.level.upper()} [{self.plugin}] {self.full_text}"
        if self.traceback:
            line += "\n" + self.traceback
        return line


def one_line(text: str) -> str:
    """``text`` for a table row: its line breaks as spaces, cut after ``_LINE_LENGTH``."""
    if len(text) > _LINE_LENGTH:
        text = text[:_LINE_LENGTH] + "…"
    return re.sub(r"[ \t]*[\r\n]+[ \t]*", " ", text)


def _clean(text: str) -> str:
    """``text`` as the log keeps it: without keys, and without what cannot be shown."""
    return _NOT_SHOWN.sub("", _without_keys(text))


def _without_keys(text: str) -> str:
    """``text`` without the keys of telegrams, as xknx describes them or as raw frames."""
    return without_frame_keys(without_keys(text))


def log_text(records: Iterable[LogRecord]) -> str:
    """``records`` as text for the clipboard."""
    return _NOT_SHOWN.sub("", "\n".join(record.as_text() for record in records))


@dataclass
class _Repeats:
    """How often a warning came since it came first (``time.monotonic``)."""

    since: float
    count: int = 0


class LogService:
    """The editor's log. Creating one makes it the one everything is logged to: a part of the
    editor that works on a copy of the project logs to a :class:`SilentLog` instead.

    What an entry has to say can be told in a toast in the user's words: the entry is logged with
    that text as ``told``, which is not logged but finds the entry (see :meth:`log_told`)."""

    def __init__(self) -> None:
        # The warnings of xknx within the last _REPEAT_SECONDS, by logger and message without its
        # values. They come from any thread.
        self._repeats: dict[tuple[str, str], _Repeats] = {}
        self._repeats_lock = threading.Lock()
        self._records: deque[LogRecord] = deque(maxlen=_MAX_RECORDS)
        # Monotonic version bumped on every append/clear. get_records() hands out a fresh list each
        # call, so its id/length are not a safe change signal (a bounded deque keeps a constant length
        # while its contents roll over); the UI caches its filtered view against this instead.
        self._version = 0
        # Records come from any thread. How many of the newest ``take_new`` has not given out.
        self._lock = threading.Lock()
        self._new = 0
        # The entries logged with ``told``, each with that text, until its toast is shown.
        self._told: deque[tuple[str, LogRecord]] = deque(maxlen=_MAX_TOLD)
        self._frame_keys: FrameLogKeys | None = None
        self._configure_structlog()
        self._install_stdlib_bridge()

    def _store(self, record: LogRecord) -> None:
        record.event = _clean(record.event)
        record.payload = {_clean(k): _clean(v) for k, v in record.payload.items()}
        record.traceback = _clean(record.traceback)
        with self._lock:
            self._records.append(record)
            self._new = min(self._new + 1, _MAX_RECORDS)
            self._version += 1

    def _render_line(
        self, logger: Any, method: str, event_dict: MutableMapping[str, Any]
    ) -> str:
        """The line for the console and the log file, without keys as the log."""
        return _without_keys(str(self._renderer(logger, method, event_dict)))

    def _wrap_payload(
        self, logger: Any, method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        plugin = str(event_dict.pop("plugin", "app"))
        if event_dict.get("told") is not None:
            event_dict["shown"] = SHOWN_AS_TOAST
        payload_keys = [k for k in event_dict if k not in ("event", "told")]
        payload = {k: event_dict.pop(k) for k in payload_keys}
        event_dict["plugin"] = plugin
        if payload:
            event_dict["payload"] = payload
        return event_dict

    def _capture(
        self, logger: Any, method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        payload = event_dict.get("payload", {})
        record = LogRecord(
            timestamp=time.time(),
            level=str(event_dict.get("level", method)),
            plugin=str(event_dict.get("plugin", "app")),
            event=str(event_dict.get("event", "")),
            payload={k: str(v) for k, v in payload.items()},
        )
        self._store(record)
        told = event_dict.pop("told", None)
        if told is not None:
            with self._lock:
                self._told.append((str(told), record))
        return event_dict

    def _log_stream(self) -> Any:
        """A console-and-file stream for structlog's WriteLogger: the console as is, the session log
        file without colour codes. The frozen app's console is that file already."""
        log_file = session_log()
        stream = sys.stdout if sys.stdout is not None else sys.stderr
        if stream is None or stream is log_file:
            return PlainTextFile(log_file)
        return _TeeStream(stream, PlainTextFile(log_file))

    def _configure_structlog(self) -> None:
        # Before the renderer: on Windows it wraps sys.stdout for colours, which would hide that the
        # frozen app's console is the log file and write each line to it twice.
        self._stream = self._log_stream()
        # Plain tracebacks: rich ones list the local variables, e.g. a password typed in.
        self._renderer = structlog.dev.ConsoleRenderer(
            exception_formatter=structlog.dev.plain_traceback
        )
        structlog.configure(
            processors=[
                self._wrap_payload,
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt=TIME_FORMAT, utc=False),
                self._capture,
                self._render_line,
            ],
            wrapper_class=structlog.make_filtering_bound_logger(logging.DEBUG),
            context_class=dict,
            # A line and its end in one write: the full log file leaves both out.
            logger_factory=structlog.WriteLoggerFactory(file=self._stream),
            cache_logger_on_first_use=False,
        )

    def _install_stdlib_bridge(self) -> None:
        """Route the packages' stdlib ``logging`` (``xknxeditor.*`` - programming, download, myknx,
        export, import) and xknx's (see ``_BRIDGED_LOGGERS``) into the same in-app log so their
        output shows in the Logger panel.

        We capture each from its level on unconditionally (the panel filters by level client-side)
        and stop propagation so the records neither hit the root last-resort handler nor get
        double-printed.
        """
        for name, level in _BRIDGED_LOGGERS:
            self._bridge_logger(logging.getLogger(name), level)

        # Only the explicitly bridged editor loggers above belong in the panel.
        app = logging.getLogger("xknxeditor.app")
        app.propagate = False
        app.addHandler(_EDITOR_HANDLER)

    def log_frames(self) -> None:
        """Log every frame sent to and received from the KNX interface too, raw, as it is
        exchanged, but without the keys in it (for error reports: it can be a lot)."""
        # Imported here: the monitor and the connection package import this module.
        from xknxeditor.app.frame_log import FrameLogKeys

        keep_more()
        self._frame_keys = FrameLogKeys()
        self._bridge_logger(logging.getLogger(_FRAME_LOGGER), logging.DEBUG)

    def _bridge_logger(self, logger: logging.Logger, level: int) -> None:
        logger.setLevel(level)
        logger.propagate = False
        # Idempotent: reuse the single bridge on the shared logger, re-pointing it at this
        # instance (the app has one LogService; tests create several — the newest is the sink).
        for h in logger.handlers:
            if isinstance(h, _StdlibBridgeHandler):
                h.retarget(self)
                return
        logger.addHandler(_StdlibBridgeHandler(self, level))

    def _count_repeats(self, record: logging.LogRecord) -> int:
        """How often the warning ``record`` came within ``_REPEAT_SECONDS``, itself included."""
        with self._repeats_lock:
            seen = self._repeats.setdefault(
                (record.name, str(record.msg)), _Repeats(time.monotonic())
            )
            seen.count += 1
            return seen.count

    def _tell_repeats(self, *, now_all: bool = False) -> None:
        """Log how many warnings were only counted, once their time is over (or ``now_all``)."""
        if not self._repeats:
            return
        now = time.monotonic()
        with self._repeats_lock:
            over = {
                key: seen
                for key, seen in self._repeats.items()
                if now_all or now - seen.since >= _REPEAT_SECONDS
            }
            for key in over:
                del self._repeats[key]
        for (_name, message), seen in over.items():
            if seen.count > _SAME_WARNINGS:
                self.warning(
                    "the same warning came more often",
                    "xknx",
                    warning=message,
                    not_logged=seen.count - _SAME_WARNINGS,
                )

    def ingest_stdlib(self, record: logging.LogRecord) -> None:
        """Convert a stdlib ``LogRecord`` into our ``LogRecord`` and store it; of the same warning
        of xknx only the first ones within a time."""
        from_xknx = record.name == "xknx" or record.name.startswith("xknx.")
        self._tell_repeats()
        repeats = (
            self._count_repeats(record)
            if from_xknx and record.levelno == logging.WARNING
            else 0
        )
        if repeats > _SAME_WARNINGS:
            return
        parts = record.name.split(".")
        # "xknxeditor.download.procedure" -> "download"; anything else keeps its own short name.
        plugin = parts[1] if len(parts) > 1 and parts[0] == "xknxeditor" else parts[0]
        # Map library package segments to their user-facing panel label.
        plugin = _PACKAGE_LABELS.get(plugin, plugin)
        payload = {
            k: str(v)
            for k, v in record.__dict__.items()
            if k not in _STDLIB_RECORD_ATTRS
        }
        if record.levelno >= logging.WARNING and from_xknx:
            payload = cemi_error_details() | payload
        if repeats == _SAME_WARNINGS:
            payload["repeats"] = "further ones are counted for a minute"
        level = record.levelname.lower()
        event = record.getMessage()
        if record.name == _FRAME_LOGGER and self._frame_keys is not None:
            event = self._frame_keys.without_keys(event)
        trace = ""
        if record.exc_info and record.exc_info[1] is not None:
            error = record.exc_info[1]
            # The exception on the record's line, its traceback in the copied log.
            payload["exception"] = traceback.format_exception_only(error)[-1].strip()
            trace = "".join(traceback.format_exception(error)).rstrip()
        self._store(
            LogRecord(
                timestamp=record.created,
                level=level,
                plugin=plugin,
                event=event,
                payload=payload,
                traceback=trace,
            )
        )
        # Also into the console and the log file, in the app's own format, so a reported log has
        # the libraries' steps too (download, MyKNX signing, export, import).
        line: dict[str, Any] = {
            "event": event,
            "level": level,
            "timestamp": time.strftime(TIME_FORMAT, time.localtime(record.created)),
            "plugin": plugin,
        }
        if payload:
            line["payload"] = payload
        if record.exc_info:
            line["exc_info"] = record.exc_info
        self._stream.write(self._render_line(None, level, line) + "\n")

    def debug(self, event: str, plugin: str, **kwargs: Any) -> None:
        structlog.get_logger().debug(event, plugin=plugin, **kwargs)

    def info(self, event: str, plugin: str, **kwargs: Any) -> None:
        structlog.get_logger().info(event, plugin=plugin, **kwargs)

    def warning(self, event: str, plugin: str, **kwargs: Any) -> None:
        structlog.get_logger().warning(event, plugin=plugin, **kwargs)

    def error(self, event: str, plugin: str, **kwargs: Any) -> None:
        structlog.get_logger().error(event, plugin=plugin, **kwargs)

    def log_told(
        self, text: str, level: str = "warning", plugin: str = "app"
    ) -> LogRecord | None:
        """The entry of the toast ``text``, which is shown now: the one logged with
        ``told=text``, from any thread, else ``text`` is logged as it is."""
        record = self._take_told(text)
        if record is None:
            log = self.error if level in ("error", "critical") else self.warning
            log(without_credentials(text), plugin, told=text)
            record = self._take_told(text)
        return record

    def told_as(self, event: str, text: str) -> None:
        """The newest entry ``event``, logged before its message was known, is told as ``text``."""
        with self._lock:
            for record in reversed(self._records):
                if record.event == event:
                    self._told.append((text, record))
                    return

    def _take_told(self, text: str) -> LogRecord | None:
        with self._lock:
            for i, (told, record) in enumerate(self._told):
                if told == text:
                    del self._told[i]
                    return record
        return None

    def get_records(self) -> list[LogRecord]:
        return list(self._records)

    def holds(self, record: LogRecord) -> bool:
        """Whether ``record`` is still kept: the log can be cleared, and drops the oldest."""
        return any(kept is record for kept in self.get_records())

    def take_new(self) -> list[LogRecord]:
        """The records stored since the last call (those still kept), oldest first. Their times
        do not tell: two can have the same one, and the computer's clock can be set back."""
        self._tell_repeats()
        with self._lock:
            new = list(self._records)[-self._new :] if self._new else []
            self._new = 0
        return new

    def records_between(self, start: float, end: float) -> list[LogRecord]:
        """The records from ``start`` to ``end`` (timestamps, both included)."""
        return [r for r in self.get_records() if start <= r.timestamp <= end]

    def records_version(self) -> int:
        return self._version

    def clear(self) -> None:
        # The cleared log shows a warning that comes again; the file keeps the count.
        self._tell_repeats(now_all=True)
        with self._lock:
            self._records.clear()
            self._new = 0
            self._version += 1


class SilentLog(LogService):
    """Keeps nothing, and leaves the editor's log as it is."""

    def __init__(self) -> None:  # pyright: ignore[reportMissingSuperCall]
        pass

    def debug(self, event: str, plugin: str, **kwargs: Any) -> None:
        pass

    info = warning = error = debug

    def told_as(self, event: str, text: str) -> None:
        pass
