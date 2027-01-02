"""A restart that gets lost on the way is noticed: a device that did not get it still answers on
the connection it was sent over. No device is restarted twice."""

from __future__ import annotations

import asyncio
import importlib
import logging
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi import cemi_handler
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.cemi.flags import CEMIFlags, CEMIPriority
from xknx.exceptions import CommunicationError
from xknx.management.procedures.device.dm_restart_r_co import dm_restart
from xknx.telegram import IndividualAddress, apci, tpci

from xknxeditor.download import commissioning, management_transport, response_matching
from xknxeditor.download.commissioning import (
    download_individual_address,
    restart_in_programming_mode,
)
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    ProgrammingModeLeftOn,
    ProgrammingModeStillOn,
    RestartDoubt,
    RestartNotTaken,
    RestartUnconfirmed,
)
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.session import XknxConnectionManager
from xknxeditor.download.unload import ProgrammingModeGuard, write_unloaded_address
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import LdCtrlMasterReset
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.prod import MasterData

from .address_bus import FACTORY, AddressBus, Device, jump_to_the_next_timer
from .awaited_ack import take_only_awaited_acks
from .procedure_support import _application  # pyright: ignore[reportPrivateUsage]
from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_ADDRESS = IndividualAddress("1.1.5")
_SERIAL = bytes.fromhex("00FA12345678")
_TOOL = IndividualAddress("1.1.250")
# A short frame on the bus (TP, 9600 bit/s).
_FRAME = 0.02


@pytest.fixture(autouse=True)
async def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    now = jump_to_the_next_timer(monkeypatch)
    # The pace of the requests is kept by time.time().
    clocks = SimpleNamespace(time=now, monotonic=time.monotonic)
    monkeypatch.setattr(management_transport, "time", clocks)
    monkeypatch.setattr(response_matching, "time", clocks)
    return now


class _Line:
    """The real xknx, a line on which a frame takes its time, and a device that follows the
    transport layer (03.03.04): it executes nothing without a connection, and a frame repeated
    with its old sequence number it only acknowledges."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.xknx = XKNX()
        self.xknx.current_address = _TOOL
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._send))
        self.free_at = 0.0
        self.tool_acknowledged_at = float("-inf")
        # What the tool sent on the connection, with its sequence number, and when.
        self.sent: list[tuple[str, int]] = []
        self.restarts_sent_at: list[float] = []
        self.gaps: list[float] = []
        self.restarts = 0
        self.connected = False
        self.heard_at = 0.0
        self.expected = 0
        self.number = 0
        # What goes wrong, or how the device behaves.
        self.deaf_after_ack = 0.0
        self.lost_restarts = 0
        self.acknowledges_restart = False
        self.disconnects = False
        self.keeps_running = 0.0
        self.refuses_without_connection = False
        self.lost_questions = 0
        # What it refuses with a T_NAK, by the name of the service.
        self.refuses: set[str] = set()
        self.interface_gone: Callable[[], bool] = lambda: False
        # The interface takes frames, but confirms none any more.
        self.interface_silent: Callable[[], bool] = lambda: False
        # Frames the link layer confirms as not acknowledged, by the name of the service.
        self.unacknowledged: set[str] = set()
        # Seconds the next restart or question waits in the interface (a tunnel that is opened
        # again), by the name of the service.
        self.held: dict[str, float] = {}
        self.ack_after = 0.0
        self.answer_after = _FRAME
        # The numbers of the answers the tool acknowledged.
        self.acknowledged: list[int] = []

    async def _send(self, cemi: CEMIFrame) -> None:
        if self.interface_gone():
            raise CommunicationError("The connection is lost")
        data = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(data, CEMILData)
        name = type(data.payload).__name__
        held = self.held.pop(name, 0.0) if self.restarts_wanted(name) else 0.0
        begins = max(self.clock() + held, self.free_at)
        self.free_at = begins + _FRAME
        asyncio.get_running_loop().call_at(self.free_at, self._sent, data, begins)

    def restarts_wanted(self, name: str) -> bool:
        """Whether the frame ``name`` is the restart, or a question after it."""
        return name == "Restart" or "Restart" in [sent for sent, _ in self.sent]

    def _sent(self, data: CEMILData, begins: float) -> None:
        control, payload = data.tpci, data.payload
        name = type(payload).__name__
        if self.restarts_wanted(name) and name in self.unacknowledged:
            data.flags.confirm_error = True
        if not self.interface_silent():
            self.xknx.cemi_handler.handle_cemi_frame(
                CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
            )
        # It ends a connection it hears nothing on.
        if self.clock() - self.heard_at > 6:
            self.connected = False
        self.heard_at = self.clock()
        since_ack = begins - self.tool_acknowledged_at
        if isinstance(control, tpci.TAck):
            self.tool_acknowledged_at = self.clock()
            self.acknowledged.append(control.sequence_number)
        elif isinstance(control, tpci.TConnect):
            self.connected, self.expected, self.number = True, 0, 0
        elif isinstance(control, tpci.TDisconnect):
            self.connected = False
        elif isinstance(control, tpci.TDataConnected):
            self.sent.append((type(payload).__name__, control.sequence_number))
            if isinstance(payload, apci.Restart):
                self.restarts_sent_at.append(self.clock())
                self.gaps.append(since_ack)
                if self.lost_restarts:
                    self.lost_restarts -= 1
                    return
            elif self.restarts_wanted(name) and self.lost_questions:
                self.lost_questions -= 1
                return
            if self.restarts_wanted(name) and name in self.refuses:
                self._answer(tpci.TNak(control.sequence_number), None, self.ack_after)
                return
            if not self.connected and self.refuses_without_connection:
                self._answer(tpci.TDisconnect())
            if since_ack < self.deaf_after_ack or not self.connected:
                return
            self._take(control.sequence_number, payload)

    def _take(self, number: int, payload: object) -> None:
        if number == self.expected - 1 & 0xF:
            self._answer(tpci.TAck(number), None, self.ack_after)
            return
        assert number == self.expected
        self.expected = self.expected + 1 & 0xF
        if isinstance(payload, apci.Restart):
            self.restarts += 1
            if self.acknowledges_restart:
                self._answer(tpci.TAck(number), None, self.ack_after)
            if self.disconnects:
                self._answer(tpci.TDisconnect())
            asyncio.get_running_loop().call_later(self.keeps_running, self._off)
            return
        self._answer(tpci.TAck(number), None, self.ack_after)
        if isinstance(payload, apci.DeviceDescriptorRead):
            answer = apci.DeviceDescriptorResponse(descriptor=0, value=0x0705)
            self._answer(tpci.TDataConnected(self.number), answer, self.answer_after)
            self.number = self.number + 1 & 0xF

    def _off(self) -> None:
        self.connected = False

    def _answer(
        self, control: tpci.TPCI, payload: apci.APCI | None = None, after: float = 0.0
    ) -> None:
        """Put a frame of the device on the line, ``after`` some seconds: until then the line is
        free for others."""
        frame = CEMIFrame(
            code=CEMIMessageCode.L_DATA_IND,
            data=CEMILData(
                flags=CEMIFlags(priority=CEMIPriority.SYSTEM),
                src_addr=_ADDRESS,
                dst_addr=_TOOL,
                tpci=control,
                payload=payload,
            ),
        )
        loop = asyncio.get_running_loop()

        def put() -> None:
            self.free_at = max(self.clock(), self.free_at) + _FRAME
            loop.call_at(self.free_at, self.xknx.cemi_handler.handle_cemi_frame, frame)

        if after:
            loop.call_later(after, put)
        else:
            put()

    async def restart(self) -> tuple[bool, float]:
        """Restart the device right after it answered a request. Returns what the programmer
        knows, and how long that took."""
        manager = XknxConnectionManager(self.xknx, _ADDRESS)
        programmer = DeviceProgrammer(await manager.open())
        assert await programmer.read_device_descriptor() == 0x0705
        begin = self.clock()
        try:
            return await programmer.restart() is None, self.clock() - begin
        finally:
            await manager.close()
            assert management_transport._RESTART_CHECKS == {}
            assert management_transport._RESTARTED == {}
            assert management_transport._CONFIRMATION_WATCHES == {}
            assert cast(Any, self.xknx.management)._connections == {}


@pytest.fixture
def line(clock: Callable[[], float]) -> _Line:
    return _Line(clock)


async def test_a_restart_the_device_acknowledges_is_taken_at_once(line: _Line) -> None:
    line.acknowledges_restart = True
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert line.sent == [("DeviceDescriptorRead", 0), ("Restart", 1)]
    assert seconds < 0.15


async def test_a_device_that_disconnects_at_once_restarted(line: _Line) -> None:
    line.disconnects = True
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert line.sent == [("DeviceDescriptorRead", 0), ("Restart", 1)]
    assert seconds < 0.15


@pytest.mark.parametrize("ack_after", [0.03, 0.105])
async def test_the_acknowledgement_of_a_real_device_is_waited_for(
    line: _Line, ack_after: float
) -> None:
    line.acknowledges_restart = True
    line.ack_after = ack_after
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.sent == [("DeviceDescriptorRead", 0), ("Restart", 1)]
    assert seconds < 0.3


async def test_a_device_that_says_nothing_restarted_and_is_not_restarted_again(
    line: _Line,
) -> None:
    """As a real push-button."""
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    # The question has the number of the restart: the device can only take it for a repetition.
    assert line.sent == [
        ("DeviceDescriptorRead", 0),
        ("Restart", 1),
        ("DeviceDescriptorRead", 1),
        ("DeviceDescriptorRead", 1),
    ]
    assert seconds < 0.9


@pytest.mark.parametrize("ack_after", [0.15, 0.2, 0.25, 0.3, 0.4, 0.45, 0.5])
async def test_a_late_acknowledgement_is_not_taken_for_one_of_the_question(
    line: _Line, ack_after: float
) -> None:
    """It has the same number: the device acknowledged the restart, and is gone."""
    line.acknowledges_restart = True
    line.ack_after = ack_after
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert [name for name, _ in line.sent].count("Restart") == 1
    assert seconds < 2.6


@pytest.mark.parametrize("ack_after", [0.0, 0.2, 0.4])
async def test_a_device_still_there_after_an_acknowledgement_did_not_restart_for_sure(
    line: _Line, ack_after: float
) -> None:
    """The restart and the answer to the question got lost: only the T_ACKs come, late too."""
    line.lost_restarts = 1
    line.ack_after = ack_after
    line.answer_after = 4
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 0


@pytest.mark.parametrize(("keeps_running", "known"), [(0.5, True), (3.0, False)])
async def test_a_device_that_goes_on_for_a_moment_is_not_restarted_again(
    line: _Line, keeps_running: float, known: bool
) -> None:
    """Still connected, it acknowledges the question and does not answer it. While it does, it
    may as well have lost its answer: that is not a failure, but not known either."""
    line.keeps_running = keeps_running
    confirmed, seconds = await line.restart()
    assert confirmed is known
    assert line.restarts == 1
    assert [name for name, _ in line.sent].count("Restart") == 1
    assert seconds < 2.2


async def test_an_old_answer_is_not_taken_for_one_to_the_question(line: _Line) -> None:
    """The device repeats its last answer after it took the restart."""
    line.keeps_running = 1.0
    task = asyncio.create_task(line.restart())
    while not line.restarts and not task.done():
        await asyncio.sleep(0.01)
    line._answer(
        tpci.TDataConnected(0),
        apci.DeviceDescriptorResponse(descriptor=0, value=0x0705),
        0.25,
    )
    await task
    assert line.restarts == 1
    assert [name for name, _ in line.sent].count("Restart") == 1


async def test_a_device_back_already_ends_the_connection_it_does_not_know(
    line: _Line,
) -> None:
    line.refuses_without_connection = True
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert [name for name, _ in line.sent].count("Restart") == 1
    # It is not waited for any longer then.
    assert seconds < 0.4


async def test_the_restart_keeps_its_distance_to_the_last_frame(line: _Line) -> None:
    """A device that hears nothing for 15 ms after the tool's T_ACK gets the restart."""
    line.deaf_after_ack = 0.015
    line.acknowledges_restart = True
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert len(line.gaps) == 1
    assert line.gaps[0] >= 0.015


async def test_without_a_pace_a_pause_is_kept_after_the_frame_before(
    line: _Line,
) -> None:
    connection = await line.xknx.management.connect(_ADDRESS, rate_limit=0)
    await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    # The tool's T_ACK is on its way still.
    assert line.tool_acknowledged_at == float("-inf")
    await connection.send_data(apci.Restart(), wait_for_ack=False)
    assert line.gaps == [pytest.approx(0.01)]
    await line.xknx.management.disconnect(_ADDRESS)


@pytest.mark.parametrize(
    ("ack_after", "answer_after"),
    [(0.0, 0.02), (0.03, 0.3), (0.105, 0.3), (0.2, 0.3), (0.03, 0.9)],
)
async def test_a_lost_restart_is_sent_again(
    line: _Line,
    ack_after: float,
    answer_after: float,
    caplog: pytest.LogCaptureFixture,
) -> None:
    line.lost_restarts = 1
    line.ack_after = ack_after
    line.answer_after = answer_after
    with caplog.at_level(logging.WARNING):
        confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert line.sent == [
        ("DeviceDescriptorRead", 0),
        ("Restart", 1),
        ("DeviceDescriptorRead", 1),
        ("Restart", 2),
        ("DeviceDescriptorRead", 2),
        ("DeviceDescriptorRead", 2),
    ]
    # Unacknowledged, the device would end the connection.
    assert line.acknowledged == [0, 1]
    assert all(gap >= 0.01 for gap in line.gaps)
    assert [r.message for r in caplog.records] == [
        "1.1.5 did not get the restart (1/3)"
    ]


async def test_a_lost_restart_is_noticed_when_the_question_gets_lost_too(
    line: _Line,
) -> None:
    line.lost_restarts = line.lost_questions = 1
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1


async def test_an_answer_that_never_comes_leaves_it_open(line: _Line) -> None:
    line.lost_restarts = 1
    line.answer_after = 3
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 0


async def test_an_xknx_that_takes_only_the_awaited_ack_tells_a_device_that_is_still_there(
    line: _Line, monkeypatch: pytest.MonkeyPatch
) -> None:
    take_only_awaited_acks(monkeypatch)
    line.lost_restarts = 1
    line.answer_after = 3
    confirmed, _ = await line.restart()
    assert not confirmed


async def test_a_refused_restart_is_sent_again(line: _Line) -> None:
    """A T_NAK may come while the answer to the question is on its way still."""
    line.refuses = {"Restart"}
    line.ack_after = 0.21
    line.answer_after = 0.03
    task = asyncio.create_task(line.restart())
    while len(line.restarts_sent_at) < 2 and not task.done():
        await asyncio.sleep(0.01)
    assert len(line.restarts_sent_at) == 2
    line.refuses = set()
    line.ack_after = 0.0
    confirmed, _ = await task
    assert confirmed
    assert line.restarts == 1


@pytest.mark.parametrize(
    ("refused", "lost_restarts", "lost_questions"),
    [
        ({"Restart", "DeviceDescriptorRead"}, 0, 0),
        ({"Restart"}, 0, 2),
        ({"DeviceDescriptorRead"}, 1, 0),
    ],
)
async def test_a_device_that_refuses_a_frame_did_not_restart_for_sure(
    line: _Line, refused: set[str], lost_restarts: int, lost_questions: int
) -> None:
    line.refuses = refused
    line.lost_restarts, line.lost_questions = lost_restarts, lost_questions
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 0


async def test_a_device_that_ends_the_connection_before_it_restarts(
    line: _Line,
) -> None:
    line.keeps_running = 0.5
    task = asyncio.create_task(line.restart())
    # It has acknowledged the question.
    while len(line.sent) < 3 and not task.done():
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    line._answer(tpci.TDisconnect())
    confirmed, seconds = await task
    assert confirmed
    assert line.restarts == 1
    assert seconds < 0.7


async def test_a_restart_nobody_acknowledged_on_the_link_layer(line: _Line) -> None:
    line.unacknowledged = {"Restart", "DeviceDescriptorRead"}
    line.lost_restarts, line.lost_questions = 1, 2
    confirmed, _ = await line.restart()
    assert not confirmed
    # A device that is gone does not take the question: that is as expected.
    line.unacknowledged = {"DeviceDescriptorRead"}
    line.sent.clear()
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1


async def test_a_device_that_never_confirms_on_the_link_layer(line: _Line) -> None:
    line.unacknowledged = {"Restart", "DeviceDescriptorRead"}
    with management_transport.negative_connect_confirmations(
        line.xknx, _ADDRESS, "M-0009_A-2077-10-0000"
    ):
        confirmed, _ = await line.restart()
    assert confirmed


@pytest.mark.parametrize("frame", ["Restart", "DeviceDescriptorRead"])
async def test_a_tunnel_opened_again_meanwhile(
    line: _Line, frame: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device has ended the connection by then, so its silence tells nothing."""
    monkeypatch.setattr(cemi_handler, "REQUEST_TO_CONFIRMATION_TIMEOUT", 20)
    line.lost_restarts = int(frame != "Restart")
    line.held = {frame: 8.0}
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 0


async def test_a_tunnel_with_another_address(line: _Line) -> None:
    line.lost_restarts, line.lost_questions = 1, 2
    task = asyncio.create_task(line.restart())
    while not line.restarts_sent_at and not task.done():
        await asyncio.sleep(0.01)
    line.xknx.current_address = IndividualAddress("1.1.251")
    confirmed, _ = await task
    assert not confirmed


async def test_a_device_that_never_takes_the_restart_is_reported(line: _Line) -> None:
    line.lost_restarts = 100
    with pytest.raises(RestartNotTaken, match=r"1\.1\.5") as raised:
        await line.restart()
    assert raised.value.address == _ADDRESS
    assert line.restarts == 0
    assert [name for name, _ in line.sent].count("Restart") == 3


async def test_an_interface_that_restarts_after_its_acknowledgement(
    line: _Line, clock: Callable[[], float]
) -> None:
    """#390: the device is the interface the connection goes through."""
    line.acknowledges_restart = True
    line.interface_gone = lambda: line.restarts > 0
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1


async def test_an_interface_that_goes_away_without_a_word_leaves_it_open(
    line: _Line, caplog: pytest.LogCaptureFixture
) -> None:
    line.interface_gone = lambda: line.restarts > 0
    with caplog.at_level(logging.WARNING):
        confirmed, _ = await line.restart()
    assert not confirmed
    assert "it is not known whether the device restarted" in caplog.text


async def test_an_interface_that_confirms_nothing_any_more_leaves_it_open(
    line: _Line,
) -> None:
    line.interface_silent = lambda: len(line.sent) >= 2
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 1


@pytest.mark.parametrize("missing", [2, 3])
async def test_a_question_the_interface_does_not_confirm_is_asked_again(
    line: _Line, missing: int
) -> None:
    """As a real KNXnet/IP interface: it confirmed the restart and every frame after the question,
    but not the question itself (the first or the second one)."""
    line.interface_silent = lambda: len(line.sent) == missing
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    # Two questions the interface confirmed, as without the missing confirmation.
    assert line.sent[1:] == [("Restart", 1), *[("DeviceDescriptorRead", 1)] * 3]
    assert seconds < 4


async def test_a_lost_restart_is_noticed_behind_a_question_that_was_not_confirmed(
    line: _Line,
) -> None:
    line.interface_silent = lambda: len(line.sent) == 2
    line.lost_restarts = line.lost_questions = 1
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1
    assert [name for name, _ in line.sent].count("Restart") == 2


async def test_two_questions_the_interface_does_not_confirm_leave_it_open(
    line: _Line,
) -> None:
    line.interface_silent = lambda: len(line.sent) in (2, 3)
    confirmed, _ = await line.restart()
    assert not confirmed
    assert line.restarts == 1


async def test_a_device_heard_without_the_confirmation_of_the_interface(
    line: _Line,
) -> None:
    line.interface_silent = lambda: len(line.sent) == 2
    line.lost_restarts = 1
    confirmed, _ = await line.restart()
    assert confirmed
    assert line.restarts == 1


@pytest.mark.parametrize(
    "behaviour", ["disconnects", "refuses_without_connection", "acknowledges_restart"]
)
async def test_closing_after_a_restart_does_not_fail(
    line: _Line, behaviour: str
) -> None:
    """xknx raises for a connection the device ended: for a restart that is as it should be."""
    setattr(line, behaviour, True)
    await dm_restart(line.xknx, _ADDRESS)
    assert line.restarts == 1
    assert management_transport._RESTARTED == {}
    assert cast(Any, line.xknx.management)._connections == {}


async def test_an_interface_that_goes_away_a_moment_after_its_restart(
    line: _Line, clock: Callable[[], float]
) -> None:
    line.acknowledges_restart = True
    line.ack_after = 0.1
    line.interface_gone = lambda: (
        line.restarts > 0 and clock() > line.restarts_sent_at[0] + 0.05
    )
    await dm_restart(line.xknx, _ADDRESS)
    assert line.restarts == 1


async def test_the_restart_of_xknx_is_checked_as_well(line: _Line) -> None:
    """Sent with xknx alone, without a session."""
    line.lost_restarts = 100
    with pytest.raises(RestartNotTaken):
        await dm_restart(line.xknx, _ADDRESS)
    line.lost_restarts = 1
    await dm_restart(line.xknx, _ADDRESS)
    assert line.restarts == 1
    line.interface_gone = lambda: line.restarts > 1
    with pytest.raises(RestartUnconfirmed) as raised:
        await dm_restart(line.xknx, _ADDRESS)
    assert raised.value.address == _ADDRESS


async def test_canceled_while_the_restart_is_checked(line: _Line) -> None:
    task = asyncio.create_task(line.restart())
    # The question is out.
    while len(line.sent) < 3 and not task.done():
        await asyncio.sleep(0.01)
    assert management_transport._RESTART_CHECKS
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert line.restarts == 1


class _Restarting(CaptureDevice):
    """A device whose restart ends with ``error``."""

    def __init__(self, error: Exception | None) -> None:
        super().__init__()
        self.error = error

    async def send_data(self, payload: apci.APCI, wait_for_ack: bool = True) -> None:
        await super().send_data(payload, wait_for_ack)
        if isinstance(payload, apci.Restart) and self.error is not None:
            raise self.error


async def _download(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> tuple[DownloadResult, CaptureDevice]:
    """A full download of a device whose restart ends with ``error``."""
    device = _Restarting(error)

    async def open_() -> CaptureDevice:
        return device

    async def close() -> None: ...

    monkeypatch.setattr(
        dl, "_connection_manager", lambda *_: SimpleNamespace(open=open_, close=close)
    )
    app, image = capture_application()
    result = await dl.download(
        cast(XKNX, object()),
        _ADDRESS,
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        scope=DownloadScope.FULL,
        max_apdu_length=15,
        expected_descriptor=0x07B0,
    )
    return result, device


@pytest.mark.parametrize(
    "error", [None, RestartUnconfirmed(_ADDRESS), RestartNotTaken(_ADDRESS)]
)
async def test_a_complete_download_tells_that_the_device_may_need_a_restart(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    """Everything is written: it did not fail."""
    result, device = await _download(monkeypatch, error)
    assert device.restarted
    assert result.restart_doubt is error


async def _run(error: Exception, *behind: object) -> LoadProcedureRunner:
    device = _Restarting(error)
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device),
        controls=[LdCtrlRestart(), *behind],
    )
    await runner.run()
    return runner


async def test_a_restart_in_the_middle_that_was_not_taken_fails() -> None:
    """What comes behind it relies on it."""
    error = RestartNotTaken(_ADDRESS)
    with pytest.raises(RestartNotTaken):
        await _run(error, LdCtrlUnload(lsm_idx=1))
    with pytest.raises(RestartNotTaken):
        await _run(error, LdCtrlMasterReset(erase_code=1, channel_number=0))
    runner = await _run(error, LdCtrlDisconnect())
    assert runner.restart_doubt is error
    assert not runner.restarted


@pytest.mark.parametrize("lost", [1, 100])
@pytest.mark.parametrize("secured", [False, True])
async def test_the_restart_after_the_address(secured: bool, lost: int) -> None:
    """A device that does not take the restart stays in programming mode, as before one that
    cannot be restarted."""
    key = bytes(range(16)) if secured else None
    device = Device(
        _ADDRESS,
        _SERIAL,
        programming_mode=True,
        lost_restarts=lost,
        restart_time=5,
        key=key,
        security_mode=secured,
    )
    bus = AddressBus(device)
    security = DeviceSecurity(_ADDRESS, key) if key is not None else None
    await restart_in_programming_mode(bus.xknx, _ADDRESS, security)
    await bus.assert_closed()
    assert device.restarts == (1 if lost == 1 else 0)
    assert device.programming_mode is (lost == 100)
    restarts = [what for _to, what in bus.sent if isinstance(what, apci.Restart)]
    assert len(restarts) == (2 if lost == 1 else 3)


def _lose_the_connection_at_the_restart(bus: AddressBus, frames: int) -> None:
    """The restart gets lost, and the ``frames`` behind it can't be sent."""
    lost_from: list[int] = []

    def before(number: int) -> None:
        bus.lost = bool(lost_from) and number <= lost_from[0] + frames

    def after(number: int) -> None:
        if not lost_from and bus.sent and isinstance(bus.sent[-1][1], apci.Restart):
            lost_from.append(number)

    bus.before, bus.after = before, after


async def test_the_button_was_pressed_and_the_restart_is_not_taken() -> None:
    """The device has its address, but would take the next one too."""
    device = Device(FACTORY, _SERIAL, programming_mode=True, lost_restarts=100)
    bus = AddressBus(device)
    with pytest.raises(ProgrammingModeLeftOn) as raised:
        await download_individual_address(bus.xknx, _ADDRESS)
    assert raised.value.addresses == (_ADDRESS,)
    assert isinstance(raised.value.__cause__, RestartNotTaken)
    await bus.assert_closed()
    assert device.state == ("1.1.5", True)


async def test_the_button_was_pressed_and_the_restart_is_not_known() -> None:
    device = Device(FACTORY, _SERIAL, programming_mode=True, lost_restarts=100)
    bus = AddressBus(device)
    _lose_the_connection_at_the_restart(bus, 100)
    doubts: list[RestartDoubt] = []
    serial = await download_individual_address(
        bus.xknx, _ADDRESS, restart_doubt=doubts.append
    )
    assert serial == _SERIAL
    assert [type(doubt) for doubt in doubts] == [RestartUnconfirmed]
    assert device.state == ("1.1.5", True)


@pytest.mark.parametrize("connection_lost", [False, True])
async def test_a_new_secured_device_addressed_by_its_number_does_not_restart(
    connection_lost: bool,
) -> None:
    """Its button was pressed as well, so it would take the next address too."""
    key = bytes(range(16))
    device = Device(FACTORY, _SERIAL, programming_mode=True, lost_restarts=100, key=key)
    bus = AddressBus(device)
    if connection_lost:
        _lose_the_connection_at_the_restart(bus, 100)
    doubts: list[RestartDoubt] = []
    call = download_individual_address(
        bus.xknx,
        _ADDRESS,
        serial_number=_SERIAL,
        security=DeviceSecurity(_ADDRESS, key),
        restart_doubt=doubts.append,
    )
    if connection_lost:
        await call
    else:
        with pytest.raises(ProgrammingModeLeftOn) as raised:
            await call
        assert raised.value.addresses == (_ADDRESS,)
    assert [type(doubt) for doubt in doubts] == (
        [RestartUnconfirmed] if connection_lost else []
    )
    assert [type(what) for _to, what in bus.writes()] == [
        apci.IndividualAddressSerialWrite
    ]
    assert device.state == ("1.1.5", True)


@pytest.mark.parametrize("connection_lost", [False, True])
async def test_an_overwritten_device_is_switched_off_without_its_restart(
    connection_lost: bool,
) -> None:
    """It has its address, and the restart was only to end the programming mode: doing it all
    again would find the address in use, by this very device."""
    device = Device(IndividualAddress("1.1.9"), _SERIAL, lost_restarts=100)
    bus = AddressBus(device)
    if connection_lost:
        _lose_the_connection_at_the_restart(bus, 1)
    doubts: list[RestartDoubt] = []
    serial = await download_individual_address(
        bus.xknx, _ADDRESS, current_address="1.1.9", restart_doubt=doubts.append
    )
    assert serial == _SERIAL
    assert doubts == []
    await bus.assert_closed()
    assert device.state == ("1.1.5", False)
    assert device.restarts == 0


async def test_an_overwritten_device_out_of_reach_after_its_restart() -> None:
    device = Device(IndividualAddress("1.1.9"), _SERIAL, lost_restarts=100)
    bus = AddressBus(device)
    _lose_the_connection_at_the_restart(bus, 10_000)
    doubts: list[RestartDoubt] = []
    await download_individual_address(
        bus.xknx, _ADDRESS, current_address="1.1.9", restart_doubt=doubts.append
    )
    assert [type(doubt) for doubt in doubts] == [RestartUnconfirmed]


async def test_an_overwritten_device_that_stays_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def not_switched_off(*_args: object) -> bool:
        return False

    monkeypatch.setattr(commissioning, "_switched_off", not_switched_off)
    device = Device(IndividualAddress("1.1.9"), _SERIAL, lost_restarts=100)
    bus = AddressBus(device)
    with pytest.raises(ProgrammingModeLeftOn) as raised:
        await download_individual_address(bus.xknx, _ADDRESS, current_address="1.1.9")
    assert isinstance(raised.value.__cause__, RestartNotTaken)


async def test_an_unloaded_device_that_does_not_restart_is_still_in_programming_mode() -> (
    None
):
    device = Device(FACTORY, _SERIAL, programming_mode=True, lost_restarts=100)
    bus = AddressBus(device)
    guard = ProgrammingModeGuard(FACTORY, None)
    with pytest.raises(ProgrammingModeStillOn):
        await write_unloaded_address(
            bus.xknx, FACTORY, None, current=FACTORY, guard=guard
        )
    assert device.restarts == 0
