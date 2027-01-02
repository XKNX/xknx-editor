"""Keep failed point-to-point exchanges from reusing a broken connection."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.cemi_handler import CEMIHandler
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
)
from xknx.management import management
from xknx.management.management import Management, P2PConnection
from xknx.telegram import Telegram, TelegramDirection
from xknx.telegram.apci import (
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    IndividualAddressResponse,
    Restart,
    SecureAPDU,
)
from xknx.telegram.tpci import TAck, TConnect, TDataConnected, TDisconnect, TNak

from .data_secure import TransmittedFrame
from .errors import (
    ConnectionDisturbed,
    ConnectionEndedUnanswered,
    ConnectionNotTaken,
    FrameNotSent,
    ManagementAckTimeout,
    RestartNotTaken,
    RestartUnconfirmed,
)
from .log_text import payload_text, without_keys

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from xknx import XKNX
    from xknx.telegram.address import IndividualAddress
    from xknx.telegram.apci import APCI

logger = logging.getLogger("xknx.management")
_RECONNECT_DELAY = 2.5
_FAILED_AT: dict[tuple[XKNX, int], float] = {}
# Devices that restart, by their address: when (time.monotonic()) they are reachable again. Not by
# the xknx: a connection opened for one operation is closed after it, the next one gets another.
_RESTARTED_AT: dict[int, float] = {}
_PENDING_SEQUENCE: dict[int, int] = {}
# Where a newer xknx (XKNX/xknx#2026) notes the sequence number whose T_ACK it waits for: it
# ignores every other one. xknx up to 4.2.0 has no such field.
_AWAITED_SEQUENCE = "_sequence_awaiting_ack"
# Connections closed here after a failed exchange (T_Disconnect sent), by id until they are
# closed (P2PConnection has slots without weak references): closing them again ends them quietly.
# xknx's disconnect() raises for a closed connection, which suits a peer that disconnected, but
# would turn every unanswered NM_IndividualAddress_Check (a timeout: the address is free) into
# "occupied", as that procedure takes a refusal on closing for an answer.
_CLOSED_HERE: dict[int, P2PConnection] = {}
# Connections no device took (a negative L_Data.con of their T_Connect), by id until their first
# exchange: it fails at once as unanswered (ManagementAckTimeout), as xknx's procedures take a
# timeout for "no device there" (NM_IndividualAddress_Check: the address is free), instead of
# waiting for every repetition of its frame to go unacknowledged.
_UNCONFIRMED: dict[int, P2PConnection] = {}

# How long a device whose answer was not acknowledged is given to repeat it: it does so after 3 s
# (acknowledgement timeout, 03.03.04 §5.2), and the repeated answer may have to wait for the line.
_ANSWER_REPETITION_WAIT = 3.5


@dataclass(slots=True, eq=False)
class _AnswerAck:
    """The T_ACK sent for an answer of a device."""

    # Done once it was sent: when the link layer reported that nobody took it (a negative
    # L_Data.con; the time of the loop), None when it did not.
    not_taken_at: asyncio.Future[float | None]
    # Done once the device repeated its answer, sent another one or ended the connection.
    superseded: asyncio.Future[None]
    # Not when the device did not repeat an answer whose T_ACK was reported as not taken: it
    # seems to have got that one, so the reports on this connection are not waited for, until
    # it does repeat an answer.
    report_counts: bool = True

    def supersede(self) -> None:
        if not self.superseded.done():
            self.superseded.set_result(None)


# The last T_ACK of an answer, by id of its connection until that is closed.
_ANSWER_ACKS: dict[int, _AnswerAck] = {}

# A_Restart (see ``send_restart``). In ETS 6 recordings at bus speed about 10 ms pass between the
# tool's last T_ACK and the restart; a device may miss a frame that follows at once.
_RESTART_PAUSE = 0.01
# The waits for the device begin when the interface confirmed the frame, so a slow way to the
# interface is not in them. A push-button (mask 0705) on a real bus, behind one coupler,
# acknowledged frames within 30 to 105 ms and answered within 80 to 300 ms. This is the wait for
# the T_ACK of the restart, with room for more couplers.
_RESTART_ACK_WAIT = 0.2
# The question whether the device is still connected is sent twice when nothing comes back, as it
# may get lost like the restart. The wait after each:
_RESTART_QUESTIONS = 2
_RESTART_QUESTION_WAIT = 0.25
# The wait for the answer once the question is acknowledged.
_RESTART_ANSWER_WAIT = 1.0
# How often a restart is sent that the device demonstrably did not get.
_RESTART_TRANSMISSIONS = 3
# A device ends a connection it hears nothing on after 6 s (03.03.04 §5.2). When sending took
# about that long (a tunnel that was opened again meanwhile), its silence tells nothing.
_RESTART_CONNECTION_LIFETIME = 4.0


@dataclass(slots=True)
class _RestartCheck:
    """What is heard of a device that is asked whether it is still connected."""

    answer: asyncio.Future[None]
    # It refused a frame (T_NAK), so it is still there.
    refused: bool = False


# The checks that run, by id of their connection.
_RESTART_CHECKS: dict[int, _RestartCheck] = {}
# Connections whose device took a restart, by id until they are closed: the device, and the
# interface it may be, goes away, so closing them does not fail.
_RESTARTED: dict[int, P2PConnection] = {}


def _expire_failure(key: tuple[XKNX, int], failed_at: float) -> None:
    if _FAILED_AT.get(key) == failed_at:
        _FAILED_AT.pop(key)


def _mark_failed(connection: P2PConnection) -> None:
    key = (connection.xknx, connection.address.raw)
    failed_at = time.monotonic()
    _FAILED_AT[key] = failed_at
    asyncio.get_running_loop().call_later(
        _RECONNECT_DELAY, _expire_failure, key, failed_at
    )


# How often a frame without a T_ACK is sent again in this task, when not as often as KNX says.
_FEWER_REPETITIONS: ContextVar[int | None] = ContextVar(
    "fewer_repetitions", default=None
)


def _repetitions() -> int:
    fewer = _FEWER_REPETITIONS.get()
    return management.MANAGEMENT_MAX_REPETITIONS if fewer is None else fewer


@contextlib.contextmanager
def repeating(times: int) -> Generator[None]:
    """Send a frame nobody acknowledges only ``times`` more, in the task that enters this. For
    asking whether a device is there at all, never for a download."""
    token = _FEWER_REPETITIONS.set(times)
    try:
        yield
    finally:
        _FEWER_REPETITIONS.reset(token)


def hold_connections(address: IndividualAddress, seconds: float) -> None:
    """Let the next connection to ``address`` wait until ``seconds`` from now, when the device
    has restarted; the connections to other devices do not wait."""
    _RESTARTED_AT[address.raw] = time.monotonic() + seconds


async def _await_restart(address: IndividualAddress) -> None:
    until = _RESTARTED_AT.get(address.raw)
    if until is None:
        return
    delay = until - time.monotonic()
    if delay > 0:
        logger.info("%s restarts: waiting %.0f s", address, delay)
        await asyncio.sleep(delay)
    if _RESTARTED_AT.get(address.raw) == until:
        del _RESTARTED_AT[address.raw]


def _acknowledged(waiter: asyncio.Future[TAck | TNak] | None) -> bool:
    """Whether the device acknowledged the frame ``waiter`` waits for (a positive ACK; only
    one of that frame's sequence reaches the waiter)."""
    return (
        waiter is not None
        and waiter.done()
        and not waiter.cancelled()
        and waiter.exception() is None
        and isinstance(waiter.result(), TAck)
    )


def _await_ack(connection: P2PConnection, sequence: int) -> None:
    """Let xknx take the T_ACK of ``sequence`` (see ``_AWAITED_SEQUENCE``). It takes one: a frame
    sent again after its T_ACK needs this again."""
    if hasattr(connection, _AWAITED_SEQUENCE):
        setattr(connection, _AWAITED_SEQUENCE, sequence)


def _numbered(connection: P2PConnection, payload: APCI, sequence: int) -> Telegram:
    return Telegram(
        destination_address=connection.address,
        source_address=connection.xknx.current_address,
        payload=payload,
        tpci=TDataConnected(sequence_number=sequence),
    )


async def _send_answer_ack(
    connection: P2PConnection, telegram: Telegram, ack: _AnswerAck
) -> None:
    """Send the T_ACK, and note in ``ack`` whether the link layer took it."""
    handler = connection.xknx.cemi_handler
    watch = _ConfirmationWatch(connection.address.raw, TAck)
    try:
        with _watched(handler, watch):
            await handler.send_telegram(telegram)
    finally:
        now = asyncio.get_running_loop().time()
        ack.not_taken_at.set_result(now if watch.negative else None)


async def _answer_acknowledged(connection: P2PConnection) -> None:
    """Wait until the device got the T_ACK of its last answer.

    A device that did not get it repeats its answer, which is acknowledged again (03.03.04
    §5.4: A3). A Schneider DALI gateway acknowledges a request it gets before that, but never
    answers it. The T_ACK is not sent again without such a repetition: when only its confirmation
    was lost, a second one ends the connection."""
    while (
        connection._connected  # pyright: ignore[reportPrivateUsage]
        and (ack := _ANSWER_ACKS.get(id(connection))) is not None
    ):
        if not ack.not_taken_at.done():
            await asyncio.wait({ack.not_taken_at}, timeout=_ANSWER_REPETITION_WAIT)
        if not ack.not_taken_at.done():
            # xknx was stopped meanwhile, which cancels what it sends.
            return
        not_taken_at = ack.not_taken_at.result()
        if not_taken_at is None or not ack.report_counts or _accepting(connection):
            return
        # Not from now on: the device repeats its answer whatever the tool does meanwhile, and
        # ends a connection it hears nothing on after 6 s.
        rest = (
            not_taken_at + _ANSWER_REPETITION_WAIT - asyncio.get_running_loop().time()
        )
        if rest > 0 and not ack.superseded.done():
            logger.info(
                "%s did not take the acknowledgement of its answer (negative L_Data.con); "
                "waiting for it to repeat the answer",
                connection.address,
            )
            await asyncio.wait({ack.superseded}, timeout=rest)
        if not ack.superseded.done():
            ack.report_counts = False


async def _pause_before_restart(connection: P2PConnection) -> None:
    """Wait until the device got the T_ACK of its last answer, which may still be on its way, and
    keep the distance of any request to that answer, and ``_RESTART_PAUSE`` to the T_ACK."""
    await _answer_acknowledged(connection)
    if connection.rate_limit:
        since = time.time() - connection._last_response_time  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(max(0.0, 1 / connection.rate_limit - since))
    # Held until the interface confirmed the frame before.
    async with connection.xknx.cemi_handler._send_lock:  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(_RESTART_PAUSE)


async def _restart_taken(
    connection: P2PConnection,
    sequence: int,
    ack: asyncio.Future[TAck | TNak],
    in_doubt: Callable[[], bool],
) -> bool:
    """Whether the device got the A_Restart sent with ``sequence``, ``ack`` waiting for its T_ACK.

    One that acknowledges it or ends the connection got it. Many do neither, so it is asked for
    its descriptor, with the sequence number of the restart: only a device that waits for that
    number, as it never got the restart, answers. One that restarted has no connection any more,
    and one that still has it takes the question for a repetition (KNX v01.02.03 - Transport
    Layer 03.03.04 - §5.4: E05, A3): it acknowledges it and answers nothing. When the T_ACK of
    the restart comes late it looks the same, so the question follows once more: a device that
    restarted meanwhile stays silent.

    Raises :class:`.RestartUnconfirmed` when that can't be told: the question could not be sent
    (a missing confirmation of the interface is accepted once, and the question asked again),
    the device is still there but does not answer, or it is silent and ``in_doubt`` tells that
    this may have another reason than the restart."""

    def connected() -> bool:
        return connection._connected  # pyright: ignore[reportPrivateUsage]

    loop = asyncio.get_running_loop()
    begun = loop.time()
    await asyncio.wait({ack}, timeout=_RESTART_ACK_WAIT)
    if _acknowledged(ack):
        return True
    check = _RestartCheck(loop.create_future(), refused=connected() and ack.done())
    _RESTART_CHECKS[id(connection)] = check
    question = _numbered(connection, DeviceDescriptorRead(descriptor=0), sequence)
    frame = TransmittedFrame()
    waits = [_RESTART_QUESTION_WAIT] * _RESTART_QUESTIONS
    # Whether a question was acknowledged, and whether the one behind that was as well.
    acknowledged = still_there = False
    # Whether the interface left a question without a confirmation.
    unconfirmed = False
    try:
        while waits and connected() and not check.answer.done():
            ack = connection._ack_waiter = loop.create_future()  # pyright: ignore[reportPrivateUsage]
            _await_ack(connection, sequence)
            try:
                with frame.sending():
                    await connection.xknx.cemi_handler.send_telegram(question)
            except (ConfirmationError, CommunicationError) as exc:
                if not ack.done() and not check.answer.done():
                    if unconfirmed or not isinstance(exc, ConfirmationError):
                        raise RestartUnconfirmed(connection.address) from exc
                    # Seen with a KNXnet/IP interface that confirmed the restart and the frames
                    # after the question at once. It does not count as asked.
                    logger.info(
                        "%s: the interface did not confirm the question after the restart, "
                        "asking again",
                        connection.address,
                    )
                    unconfirmed = True
                    continue
            await asyncio.wait(
                {ack, check.answer},
                timeout=waits.pop(0),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not _acknowledged(ack):
                continue
            if acknowledged:
                still_there = True
                break
            # Of the question, or late of the restart, whose number it has. No answer: a device
            # that is still there acknowledges the question again, about as late as this time.
            # Asked only once more: a lost restart stays unnoticed when its answer and this
            # question (or its T_ACK) are lost as well, three losses in a row, as many as when
            # both questions get lost. Another one would delay each device that is late.
            acknowledged = True
            waits = [loop.time() - begun + _RESTART_QUESTION_WAIT]
            await asyncio.wait({check.answer}, timeout=_RESTART_ANSWER_WAIT)
    finally:
        del _RESTART_CHECKS[id(connection)]
    if check.answer.done() and not check.answer.cancelled():
        return False
    if (connected() and (still_there or check.refused)) or in_doubt():
        raise RestartUnconfirmed(connection.address)
    return True


class _TransportP2PConnection(P2PConnection):
    """Holds the transport guards installed on xknx's connections."""

    xknx_process = P2PConnection.process
    xknx_connect = P2PConnection.connect
    xknx_disconnect = P2PConnection.disconnect
    xknx_send_control = P2PConnection._send_control  # pyright: ignore[reportPrivateUsage]

    def watched_send_control(self: P2PConnection, tpci: TAck | TNak) -> None:
        """Note whether the link layer took the T_ACK of an answer (see
        :func:`_answer_acknowledged`)."""
        if not isinstance(tpci, TAck):
            _TransportP2PConnection.xknx_send_control(self, tpci)
            return
        loop = asyncio.get_running_loop()
        ack = _AnswerAck(loop.create_future(), loop.create_future())
        if (before := _ANSWER_ACKS.get(id(self))) is not None:
            repeated = tpci.sequence_number == self._expected_sequence_number - 1 & 0xF
            ack.report_counts = before.report_counts or repeated
            before.supersede()
        _ANSWER_ACKS[id(self)] = ack
        telegram = Telegram(
            destination_address=self.address,
            source_address=self.xknx.current_address,
            tpci=tpci,
        )
        self.xknx.task_registry.background(_send_answer_ack(self, telegram, ack))

    async def delayed_connect(self: P2PConnection) -> None:
        """Let a restarting device come back (see :func:`hold_connections`) and traffic from a
        failed exchange drain before reconnecting to that peer, and note
        when the link layer reports that no device took the T_Connect (a negative L_Data.con),
        unless the device is one that gives it (see :func:`negative_connect_confirmations`):
        the first exchange then fails at once, as unanswered (see ``_UNCONFIRMED``)."""
        key = (self.xknx, self.address.raw)
        await _await_restart(self.address)
        if (failed_at := _FAILED_AT.get(key)) is not None:
            delay = failed_at + _RECONNECT_DELAY - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            _expire_failure(key, failed_at)
        handler = self.xknx.cemi_handler
        watch = _ConfirmationWatch(self.address.raw, TConnect)
        with _watched(handler, watch):
            await _TransportP2PConnection.xknx_connect(self)
        if watch.negative and not _accepting(self):
            logger.info(
                "%s: no device on the bus took the connection (negative L_Data.con)",
                self.address,
            )
            _UNCONFIRMED[id(self)] = self

    def guarded_process(self: P2PConnection, telegram: Telegram) -> None:
        """Wake both waits on disconnect and tolerate already delivered ACKs."""
        if isinstance(telegram.tpci, TDisconnect):
            logger.info("%s disconnected management session.", self.address)
            if self._connected:
                _mark_failed(self)
                self._connected = False
            if (answer_ack := _ANSWER_ACKS.get(id(self))) is not None:
                answer_ack.supersede()
            # Once a frame is acknowledged only its answer is waited for.
            refused = (
                ConnectionEndedUnanswered
                if self._ack_waiter is None or _acknowledged(self._ack_waiter)
                else ManagementConnectionRefused
            )
            for waiter in (self._ack_waiter, self._response_waiter):
                if waiter is not None and not waiter.done():
                    waiter.set_exception(
                        refused(
                            f"Management connection to {self.address} disconnected by the peer."
                        )
                    )
                    # A send without a response has no task awaiting the response future.
                    waiter.exception()
            check = _RESTART_CHECKS.get(id(self))
            if check is not None:
                check.answer.cancel()
            return
        if not self._connected:
            return
        if (
            (check := _RESTART_CHECKS.get(id(self))) is not None
            and not check.answer.done()
            and isinstance(telegram.tpci, TDataConnected)
            and isinstance(telegram.payload, DeviceDescriptorResponse)
            and telegram.tpci.sequence_number == self._expected_sequence_number
        ):
            self._send_control(TAck(telegram.tpci.sequence_number))
            self._expected_sequence_number = self._expected_sequence_number + 1 & 0xF
            self._last_response_time = time.time()
            check.answer.set_result(None)
            return
        # An ACK/NAK of another frame is ignored, not taken as an error that closes the
        # connection: a device acknowledges a repeated frame again, and that late duplicate
        # arrives while the next frame waits (#242).
        if (
            isinstance(telegram.tpci, TAck | TNak)
            and (sequence := _PENDING_SEQUENCE.get(id(self))) is not None
            and telegram.tpci.sequence_number != sequence
        ):
            logger.debug(
                "%s: ignored %s sequence %d, expected %d",
                self.address,
                "ACK" if isinstance(telegram.tpci, TAck) else "NAK",
                telegram.tpci.sequence_number,
                sequence,
            )
            return
        if check is not None and isinstance(telegram.tpci, TNak):
            # The answer may follow all the same.
            check.refused = True
            return
        if isinstance(telegram.tpci, TAck | TNak) and (
            self._ack_waiter is None or self._ack_waiter.done()
        ):
            logger.debug("%s: ignored an ACK/NAK after the wait ended", self.address)
            return
        _TransportP2PConnection.xknx_process(self, telegram)

    async def checked_send_data(
        self: P2PConnection, payload: APCI, wait_for_ack: bool = True
    ) -> None:
        """Repeat the same frame until acknowledged or the retry budget is exhausted. Raises
        :class:`.FrameNotSent` when the interface confirmed none of its transmissions."""
        if not self._connected:
            raise ManagementConnectionRefused(
                f"Management connection to {self.address} is closed."
            )
        if _UNCONFIRMED.pop(id(self), None) is self:
            raise ConnectionNotTaken(
                f"{self.address}: no device on the bus took the connection "
                "(negative L_Data.con)"
            )
        sequence = next(self.sequence_number)
        _PENDING_SEQUENCE[id(self)] = sequence
        _await_ack(self, sequence)
        telegram = _numbered(self, payload, sequence)
        # Whether the interface confirmed a transmission: the device may have got the frame.
        sent = False
        try:
            if not wait_for_ack:
                # An ACK is not waited for, but taken when the device sends one: it shows the
                # device got the frame where the interface does not confirm it. A restart of
                # the interface the connection runs through (#390) acknowledges the A_Restart
                # and restarts before the interface sends its L_Data.con.
                loop = asyncio.get_running_loop()
                ack = self._ack_waiter = loop.create_future()
                begun, tool = loop.time(), self.xknx.current_address
                watch = _ConfirmationWatch(self.address.raw, TDataConnected)
                try:
                    with _watched(self.xknx.cemi_handler, watch):
                        await self.xknx.cemi_handler.send_telegram(telegram)
                except CommunicationError:
                    # Not confirmed, or the connection to the interface is known to be lost.
                    if not _acknowledged(ack):
                        raise
                    logger.info(
                        "%s: the interface did not confirm sequence %d, the device "
                        "acknowledged it",
                        self.address,
                        sequence,
                    )
                if isinstance(payload, Restart) and not await _restart_taken(
                    self,
                    sequence,
                    ack,
                    in_doubt=lambda: (
                        (bool(watch.negative) and not _accepting(self))
                        or self.xknx.current_address != tool
                        or loop.time() - begun > _RESTART_CONNECTION_LIFETIME
                    ),
                ):
                    raise RestartNotTaken(self.address)
                return
            # the last transmission's, when the interface did not confirm it
            unconfirmed: ConfirmationError | None = None
            frame = TransmittedFrame()
            repetitions = _repetitions()
            for repetition in range(repetitions + 1):
                if repetition:
                    if not self._connected:
                        # The peer disconnected in the moment the wait ended.
                        raise ManagementConnectionRefused(
                            f"Management connection to {self.address} disconnected by the "
                            "peer."
                        )
                    logger.info(
                        "%s: no positive ACK for sequence %d; repeating telegram (%d/%d)",
                        self.address,
                        sequence,
                        repetition,
                        repetitions,
                    )
                self._ack_waiter = asyncio.get_running_loop().create_future()
                unconfirmed = None
                try:
                    with frame.sending():
                        await self.xknx.cemi_handler.send_telegram(telegram)
                except ConfirmationError as exc:
                    # The link layer's confirmation of a T_Data_Connected changes nothing (E22:
                    # A0 in OPEN_WAIT); a frame the interface lost is repeated once the
                    # acknowledge timeout passed without an ACK (E17: A9), as any other - KNX
                    # v01.02.03 - Transport Layer 03.03.04 - §5.4.1. Waiting for the
                    # confirmation took that long already.
                    unconfirmed = exc
                    if not self._ack_waiter.done():
                        logger.info(
                            "%s: the interface did not confirm sequence %d",
                            self.address,
                            sequence,
                        )
                        continue
                    sent = True
                    ack = self._ack_waiter.result()
                else:
                    sent = True
                    try:
                        async with asyncio.timeout(management.MANAGEMENT_ACK_TIMEOUT):
                            ack = await self._ack_waiter
                    except TimeoutError:
                        continue
                if not self._connected:
                    raise (
                        ConnectionEndedUnanswered
                        if isinstance(ack, TAck)
                        else ManagementConnectionRefused
                    )(
                        f"Management connection to {self.address} disconnected by the peer."
                    )
                if ack.sequence_number != sequence:
                    raise ConnectionDisturbed(
                        f"{self.address}: received {type(ack).__name__} sequence "
                        f"{ack.sequence_number}, expected ACK sequence {sequence} "
                        f"for {payload_text(payload)}"
                    )
                if isinstance(ack, TNak):
                    if repetition < repetitions:
                        continue
                    raise ConnectionDisturbed(
                        f"{self.address}: repeated NAK for sequence {sequence} for {payload_text(payload)}"
                    )
                return
            if unconfirmed is not None:
                raise (ConnectionDisturbed if sent else FrameNotSent)(
                    f"{self.address}: error sending sequence {sequence} for {payload_text(payload)}: "
                    f"{without_keys(str(unconfirmed))}"
                ) from unconfirmed
            raise ManagementAckTimeout(
                f"{self.address}: no ACK received for sequence {sequence} "
                f"after {repetitions + 1} transmissions of "
                f"{payload_text(payload)}"
            )
        except (ConfirmationError, CommunicationError) as exc:
            raise (ConnectionDisturbed if sent else FrameNotSent)(
                f"{self.address}: error sending sequence {sequence} for {payload_text(payload)}: "
                f"{without_keys(str(exc))}"
            ) from exc
        finally:
            _PENDING_SEQUENCE.pop(id(self), None)
            if self._ack_waiter is not None:
                self._ack_waiter.cancel()
            self._ack_waiter = None

    async def send_restart(self: P2PConnection, payload: Restart) -> None:
        """Send an A_Restart, and again when the device demonstrably did not get it.

        A device does not have to acknowledge it, so its loss has to be found out (see
        :func:`_restart_taken`). No device restarts twice: the restart is only sent again over
        the same connection, and only after the device answered on it, which it cannot do once it
        restarted. Raises :class:`.RestartNotTaken` when the device goes on answering, and
        :class:`.RestartUnconfirmed` when that can't be told."""
        for transmission in range(1, _RESTART_TRANSMISSIONS + 1):
            await _pause_before_restart(self)
            try:
                await _TransportP2PConnection.checked_send_data(
                    self, payload, wait_for_ack=False
                )
                _RESTARTED[id(self)] = self
                return
            except RestartNotTaken:
                logger.warning(
                    "%s did not get the restart (%d/%d)",
                    self.address,
                    transmission,
                    _RESTART_TRANSMISSIONS,
                )
                if transmission == _RESTART_TRANSMISSIONS:
                    raise

    async def guarded_send_data(
        self: P2PConnection, payload: APCI, wait_for_ack: bool = True
    ) -> None:
        """Send once the device got the acknowledgement of its last answer, and clean up a failed
        exchange before allowing another connection. Where no device took the T_Connect there is
        nothing to close on the bus, and an address without a device repeats every frame."""
        try:
            await _answer_acknowledged(self)
            if isinstance(payload, Restart) and not wait_for_ack:
                await _TransportP2PConnection.send_restart(self, payload)
            else:
                await _TransportP2PConnection.checked_send_data(
                    self, payload, wait_for_ack
                )
        except (ManagementConnectionError, asyncio.CancelledError) as exc:
            self._response_waiter.cancel()
            if not self._response_waiter.cancelled():
                self._response_waiter.exception()
            if self._connected:
                _mark_failed(self)
                self._connected = False
                _CLOSED_HERE[id(self)] = self
                if isinstance(exc, ConnectionNotTaken):
                    raise
                with contextlib.suppress(ConfirmationError, CommunicationError):
                    await self.xknx.cemi_handler.send_telegram(
                        Telegram(
                            destination_address=self.address,
                            source_address=self.xknx.current_address,
                            tpci=TDisconnect(),
                        )
                    )
            raise

    async def guarded_disconnect(self: P2PConnection) -> None:
        """End a connection closed here after a failed exchange without another T_Disconnect
        and without raising (see ``_CLOSED_HERE``), one whose device restarted without raising
        (see ``_RESTARTED``); otherwise as xknx does."""
        if (ack := _ANSWER_ACKS.pop(id(self), None)) is not None:
            ack.supersede()
        if _UNCONFIRMED.get(id(self)) is self:
            del _UNCONFIRMED[id(self)]
        if _CLOSED_HERE.get(id(self)) is self:
            del _CLOSED_HERE[id(self)]
            self.disconnect_hook()
            return
        if _RESTARTED.pop(id(self), None) is self:
            with contextlib.suppress(ManagementConnectionError):
                await _TransportP2PConnection.xknx_disconnect(self)
            return
        await _TransportP2PConnection.xknx_disconnect(self)


class _TransportManagement(Management):
    """Holds the transport guard installed on xknx's management."""

    xknx_disconnect = Management.disconnect

    async def quiet_disconnect(self: Management, address: IndividualAddress) -> None:
        """Close the connection to ``address``. One the device ended is refused as xknx does
        (see ``_CLOSED_HERE``), but not logged as an error: nothing is left to close, and that
        the device ended it is in the log already."""
        connection = self._connections.get(address)
        if connection is not None and not connection._connected:  # pyright: ignore[reportPrivateUsage]
            await connection.disconnect()
            return
        await _TransportManagement.xknx_disconnect(self, address)


@dataclass(slots=True)
class _ConfirmationWatch:
    """The link layer confirmation of a frame being sent to ``destination``: a T_Connect, the
    numbered frame of an A_Restart, or the T_ACK of an answer (``control``)."""

    destination: int
    control: type[TConnect | TDataConnected | TAck]
    # Not known before the confirmation.
    negative: bool | None = None


# The watched frames being sent, by id of the cEMI handler sending them, in the order they are
# confirmed in: its send lock lets one frame after the other wait for its confirmation.
_CONFIRMATION_WATCHES: dict[int, list[_ConfirmationWatch]] = {}


@contextlib.contextmanager
def _watched(handler: CEMIHandler, watch: _ConfirmationWatch) -> Generator[None]:
    watches = _CONFIRMATION_WATCHES.setdefault(id(handler), [])
    watches.append(watch)
    try:
        yield
    finally:
        # by identity: two watches of the same kind are equal
        watches[:] = [other for other in watches if other is not watch]
        if not watches:
            del _CONFIRMATION_WATCHES[id(handler)]


def _accepting(connection: P2PConnection) -> bool:
    return bool(_ACCEPTING.get((id(connection.xknx), connection.address.raw)))


# Devices whose negative confirmation of a connection is ignored, by id of their xknx and
# address: the number of operations that asked for it.
_ACCEPTING: dict[tuple[int, int], int] = {}
# Applications whose devices take a connection but may not confirm it on the link layer.
_NEGATIVE_CONNECT_CONFIRMATIONS = ("M-0009_A-2077", "M-0009_A-2078")


def _repeats_last_answer(xknx: XKNX, data: CEMILData) -> bool:
    """Whether the frame is the last one the device sent on its open connection, once more."""
    connection = xknx.management._connections.get(data.src_addr)  # pyright: ignore[reportPrivateUsage]
    return (
        connection is not None
        and data.dst_addr == xknx.current_address
        and isinstance(data.tpci, TDataConnected)
        and data.tpci.sequence_number == connection._expected_sequence_number - 1 & 0xF  # pyright: ignore[reportPrivateUsage]
    )


# xknx drops the hop count when turning an indication into a Telegram.
_ADDRESS_REPLIES: dict[int, list[dict[tuple[int, type[APCI]], int]]] = {}


@contextlib.contextmanager
def address_reply_hops(xknx: XKNX) -> Generator[dict[tuple[int, type[APCI]], int]]:
    """First hop count per source and reply during a programming-button check."""
    replies: dict[tuple[int, type[APCI]], int] = {}
    watches = _ADDRESS_REPLIES.setdefault(id(xknx), [])
    watches.append(replies)
    try:
        yield replies
    finally:
        watches[:] = [watch for watch in watches if watch is not replies]
        if not watches:
            del _ADDRESS_REPLIES[id(xknx)]


def _watched_handle_cemi_frame(self: CEMIHandler, cemi: CEMIFrame) -> None:
    """Note the link layer confirmation of a frame being watched, then handle the frame as
    xknx does - but a T_Connect from a device a connection is open to, which xknx 4.1.1
    answers with a T_Disconnect while it keeps the connection, is ignored."""
    data = cemi.data
    if (
        _ADDRESS_REPLIES
        and cemi.code is CEMIMessageCode.L_DATA_IND
        and isinstance(data, CEMILData)
        and isinstance(
            data.payload, IndividualAddressResponse | DeviceDescriptorResponse
        )
        and (
            isinstance(data.payload, IndividualAddressResponse)
            or data.dst_addr == self.xknx.current_address
        )
    ):
        for replies in _ADDRESS_REPLIES.get(id(self.xknx), ()):
            replies.setdefault(
                (data.src_addr.raw, type(data.payload)), data.flags.hop_count
            )
    if (
        cemi.code is CEMIMessageCode.L_DATA_IND
        and isinstance(data, CEMILData)
        and isinstance(data.tpci, TConnect)
        and data.dst_addr == self.xknx.current_address
        and data.src_addr in self.xknx.management._connections  # pyright: ignore[reportPrivateUsage]
    ):
        # KNX v01.02.03 - Transport Layer 03.03.04 - §5.4.3: E00 in OPEN_IDLE and
        # OPEN_WAIT -> A0, the connection stays as it is (as the xknx PR #2026 does)
        self.xknx.connection_manager.cemi_count_incoming += 1
        logger.debug(
            "Ignoring T_Connect from %s, a connection to it is open.", data.src_addr
        )
        return
    if (
        self.data_secure is not None
        and cemi.code is CEMIMessageCode.L_DATA_IND
        and isinstance(data, CEMILData)
        and isinstance(data.payload, SecureAPDU)
        and _repeats_last_answer(self.xknx, data)
    ):
        # Its KNX Data Secure sequence number was used already, so it is never taken as an
        # answer again. The transport layer below acknowledges it all the same, and drops it.
        self.xknx.connection_manager.cemi_count_incoming += 1
        self.xknx.management.process(data.telegram(TelegramDirection.INCOMING))
        return
    if cemi.code is CEMIMessageCode.L_DATA_CON and isinstance(data, CEMILData):
        for watch in _CONFIRMATION_WATCHES.get(id(self), ()):
            if (
                watch.negative is None
                and isinstance(data.tpci, watch.control)
                and data.dst_addr.raw == watch.destination
            ):
                watch.negative = data.flags.confirm_error
                break
    _XKNX_HANDLE_CEMI_FRAME(self, cemi)


_XKNX_HANDLE_CEMI_FRAME = CEMIHandler.handle_cemi_frame


@contextlib.contextmanager
def negative_connect_confirmations(
    xknx: XKNX, address: IndividualAddress, application_id: str | None
) -> Generator[None]:
    """While open, a connection to ``address`` the link layer does not confirm (a negative
    L_Data.con of its T_Connect) is used as any other when the device's application
    (``application_id``) is one whose devices take a connection without confirming it; for
    every other device its first exchange fails at once, as no device on the bus took it."""
    if not application_id or not application_id.startswith(
        _NEGATIVE_CONNECT_CONFIRMATIONS
    ):
        yield
        return
    key = (id(xknx), address.raw)
    _ACCEPTING[key] = _ACCEPTING.get(key, 0) + 1
    try:
        yield
    finally:
        _ACCEPTING[key] -= 1
        if not _ACCEPTING[key]:
            del _ACCEPTING[key]


def install() -> None:
    """Install transport guards independently of upstream response matching."""
    if P2PConnection.send_data is _TransportP2PConnection.guarded_send_data:
        return
    CEMIHandler.handle_cemi_frame = _watched_handle_cemi_frame  # type: ignore[method-assign]
    P2PConnection.process = _TransportP2PConnection.guarded_process  # type: ignore[method-assign]
    P2PConnection.send_data = _TransportP2PConnection.guarded_send_data  # type: ignore[method-assign]
    P2PConnection.connect = _TransportP2PConnection.delayed_connect  # type: ignore[method-assign]
    P2PConnection.disconnect = _TransportP2PConnection.guarded_disconnect  # type: ignore[method-assign]
    P2PConnection._send_control = _TransportP2PConnection.watched_send_control  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    Management.disconnect = _TransportManagement.quiet_disconnect  # type: ignore[method-assign]
