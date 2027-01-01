"""Sending recorded group telegrams again with their original relative timing."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import GroupAddress, Telegram

from xknxeditor.app.plugins.monitor.frames import L_DATA_CON, FrameInfo
from xknxeditor.app.plugins.monitor.keys import key_removed
from xknxeditor.app.plugins.monitor.records import TICKS_PER_SECOND, MonitorRecord

# Every telegram sent is confirmed by the interface (L_Data.con) within milliseconds. When nothing
# at all has come from it for this many seconds since, it is gone, which xknx notices only after
# two seconds (UDP) or more than a minute (TCP).
SILENCE_SECONDS = 1.0
# How long the end of a replay waits for the confirmations still missing.
CONFIRMATION_SECONDS = 3.0


@dataclass(frozen=True, slots=True)
class ReplayItem:
    # Seconds after the first telegram.
    offset: float
    # The L_Data.req to send.
    raw: bytes


@dataclass(frozen=True, slots=True)
class ReplayPlan:
    items: list[ReplayItem]
    # Data Secure telegrams and those to a secured group address, which are not sent.
    skipped_secure: int
    # Why the replay did not start ("" when it did or had nothing to send), e.g. a telegram to a
    # protected group address among them. The user was told.
    refused: str = ""
    # It did not start because Block Bus Writes is on and a telegram among them writes. The user
    # was told.
    blocked: bool = False


def build_plan(
    records: Iterable[MonitorRecord],
    is_secured: Callable[[GroupAddress], bool] = lambda address: False,
) -> ReplayPlan:
    """The group telegrams among ``records`` as L_Data.req, timed relative to the first one.
    One to an address that ``is_secured`` now is left out, also when it was recorded in the clear
    or decrypted: it would go out in the clear."""
    items: list[ReplayItem] = []
    skipped = 0
    first: int | None = None
    for record in records:
        frame = record.frame if record.is_telegram else None
        if frame is None or not frame.group_value:
            continue
        if frame.data_secure:
            skipped += 1
            continue
        # It would set a wrong key, or none.
        if key_removed(record.raw):
            continue
        if frame.apci is None or frame.destination is None:
            continue
        destination = GroupAddress(frame.destination)
        if is_secured(destination):
            skipped += 1
            continue
        telegram = Telegram(destination_address=destination, payload=frame.apci)
        raw = CEMIFrame(
            code=CEMIMessageCode.L_DATA_REQ,
            data=CEMILData.init_from_telegram(telegram),
        ).to_knx()
        if first is None:
            first = record.ticks
        items.append(ReplayItem((record.ticks - first) / TICKS_PER_SECOND, raw))
    return ReplayPlan(items, skipped)


class Replayer:
    """Sends a plan's frames at their offsets until done or cancelled. ``send`` returns ``False``
    for a frame that was not sent, which does not count.

    ``clock`` and ``wait`` can be replaced for tests; ``wait(seconds)`` returns ``True`` when
    the replay was cancelled while waiting."""

    def __init__(
        self,
        send: Callable[[bytes], bool | None],
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        self._send = send
        self._clock = clock
        self._cancel = threading.Event()
        self._wait = wait or self._cancel.wait
        self.sent = 0
        self.total = 0

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self, items: list[ReplayItem]) -> int:
        """Send the items; returns how many were sent."""
        self.total = len(items)
        start = self._clock()
        for item in items:
            if self._cancel.is_set():
                break
            delay = start + item.offset - self._clock()
            if delay > 0 and self._wait(delay):
                break
            if self._cancel.is_set():
                break
            if self._send(item.raw) is not False:
                self.sent += 1
        return self.sent


@dataclass(eq=False, slots=True)
class _Sending:
    """A telegram handed to the connection."""

    frame: CEMILData
    at: float
    future: Future[Any] | None = None
    # The connection has passed it on.
    passed_on: bool = False
    # The interface has confirmed it.
    confirmed: bool = False

    def is_confirmed_by(self, frame: FrameInfo) -> bool:
        destination = self.frame.dst_addr
        return (
            frame.message_code == L_DATA_CON
            and frame.group
            and isinstance(destination, GroupAddress)
            and frame.destination == destination.raw
            and frame.apci == self.frame.payload
        )


class ReplaySends:
    """The telegrams of one replay on their way to the bus. xknx keeps those it cannot send until
    the interface is back: they are taken back (``cancel``) when the connection is lost or the
    replay ends, and count as sent only once the interface has confirmed them.

    Used by the replay's thread, the connection's and the UI's. ``cancel`` and the connection are
    never called with the lock held, as they can wait for the project."""

    def __init__(
        self,
        cancel: Callable[[Future[Any]], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cancel = cancel
        self._clock = clock
        self._changed = threading.Condition()
        self._open: list[_Sending] = []
        self._ended = False
        self._lost = False
        # Grows with every loss, for a telegram handed over while the connection was lost.
        self._losses = 0
        # Since when nothing has come from the interface, None while no telegram is open.
        self._silent_since: float | None = None
        self.sent = 0

    def send(self, raw: bytes, submit: Callable[[bytes], Future[Any] | None]) -> bool:
        """Hand ``raw`` to ``submit``; ``False`` when it is left out, as the replay has ended or
        the interface is gone."""
        data = CEMIFrame.from_knx(raw).data
        assert isinstance(data, CEMILData)
        with self._changed:
            now = self._clock()
            if self._ended or self._lost or self._is_silent(now):
                return False
            losses = self._losses
            # Before it is sent: its confirmation can be here before ``submit`` returns.
            sending = _Sending(data, now)
            self._open.append(sending)
            if self._silent_since is None:
                self._silent_since = now
        future = submit(raw)
        with self._changed:
            if future is None:
                self._close(sending)
                return False
            sending.future = future
            take_back = self._ended or losses != self._losses
        future.add_done_callback(lambda done: self._on_done(sending, done))
        if take_back:
            self._cancel(future)
        return True

    def heard(self, frame: FrameInfo | None) -> None:
        """A frame came from the interface."""
        if not self._open:
            return
        with self._changed:
            now = self._clock()
            for sending in list(self._open):
                if sending.confirmed:
                    continue
                if frame is not None and sending.is_confirmed_by(frame):
                    self._confirm(sending)
                    break
                if sending.passed_on and now - sending.at > SILENCE_SECONDS:
                    # The interface is there, so it has the telegram: only its confirmation is
                    # missing.
                    self._confirm(sending)
            if self._open:
                self._silent_since = now

    def lose(self) -> None:
        """The connection is lost or closed: nothing open gets through any more."""
        with self._changed:
            self._lost = True
            self._losses += 1
            pending = self._pending()
            self._open.clear()
            self._silent_since = None
            self._changed.notify_all()
        self._take_back(pending)

    def resume(self) -> None:
        """The connection is back."""
        with self._changed:
            self._lost = False

    def end(self) -> None:
        """Send nothing more, and take back what waits."""
        with self._changed:
            self._ended = True
            pending = self._pending()
        self._take_back(pending)

    def settle(self, timeout: float = CONFIRMATION_SECONDS) -> int:
        """Wait up to ``timeout`` seconds for the telegrams still open, then take them back;
        returns how many were sent, which is final."""
        with self._changed:
            self._changed.wait_for(lambda: not self._open, timeout)
            self._ended = True
            pending = self._pending()
            self._open.clear()
            sent = self.sent
        self._take_back(pending)
        return sent

    def _is_silent(self, now: float) -> bool:
        return (
            self._silent_since is not None
            and now - self._silent_since > SILENCE_SECONDS
        )

    def _pending(self) -> list[Future[Any]]:
        return [
            sending.future
            for sending in self._open
            if sending.future is not None and not sending.passed_on
        ]

    def _take_back(self, pending: list[Future[Any]]) -> None:
        for future in pending:
            self._cancel(future)

    def _confirm(self, sending: _Sending) -> None:
        sending.confirmed = True
        self.sent += 1
        # Else it stays open: without its acknowledgement xknx would send it again.
        if sending.passed_on:
            self._close(sending)

    def _on_done(self, sending: _Sending, future: Future[Any]) -> None:
        with self._changed:
            sending.passed_on = not future.cancelled() and future.exception() is None
            if sending.confirmed or not sending.passed_on:
                self._close(sending)

    def _close(self, sending: _Sending) -> None:
        if sending in self._open:
            self._open.remove(sending)
        if not self._open:
            self._silent_since = None
            self._changed.notify_all()


@dataclass(frozen=True, slots=True)
class RunningReplay:
    replayer: Replayer
    sends: ReplaySends
    # The interface it was started on (LinkInfo.target); it never goes on through another one.
    target: tuple[str, str, int, str] | None

    def cancel(self) -> None:
        self.replayer.cancel()
        self.sends.end()
