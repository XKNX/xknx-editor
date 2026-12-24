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
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.cemi.flags import CEMIFlags, CEMIPriority
from xknx.exceptions import CommunicationError
from xknx.management.procedures.device.dm_restart_r_co import dm_restart
from xknx.telegram import IndividualAddress, apci, tpci

from xknxeditor.download import commissioning, management_transport, response_matching
from xknxeditor.download.commissioning import restart_in_programming_mode
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    PartialDownloadError,
    ProgrammingModeStillOn,
    RestartNotTaken,
    RestartUnconfirmed,
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.session import XknxConnectionManager
from xknxeditor.download.unload import ProgrammingModeGuard, write_unloaded_address
from xknxeditor.prod import MasterData

from .address_bus import FACTORY, AddressBus, Device, jump_to_the_next_timer
from .test_wire_audit import CaptureDevice, capture_application, capture_master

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
        self.expected = 0
        self.number = 0
        # What goes wrong, or how the device behaves.
        self.deaf_after_ack = 0.0
        self.lost_restarts = 0
        self.acknowledges_restart = False
        self.disconnects = False
        self.keeps_running = 0.0
        self.refuses_without_connection = False
        self.interface_gone: Callable[[], bool] = lambda: False
        self.answer_after = _FRAME

    async def _send(self, cemi: CEMIFrame) -> None:
        if self.interface_gone():
            raise CommunicationError("The connection is lost")
        data = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(data, CEMILData)
        begins = max(self.clock(), self.free_at)
        self.free_at = begins + _FRAME
        asyncio.get_running_loop().call_at(self.free_at, self._sent, data, begins)

    def _sent(self, data: CEMILData, begins: float) -> None:
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        control, payload = data.tpci, data.payload
        since_ack = begins - self.tool_acknowledged_at
        if isinstance(control, tpci.TAck):
            self.tool_acknowledged_at = self.clock()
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
            if not self.connected and self.refuses_without_connection:
                self._answer(tpci.TDisconnect())
            if since_ack < self.deaf_after_ack or not self.connected:
                return
            self._take(control.sequence_number, payload)

    def _take(self, number: int, payload: object) -> None:
        if number == self.expected - 1 & 0xF:
            self._answer(tpci.TAck(number))
            return
        assert number == self.expected
        self.expected = self.expected + 1 & 0xF
        if isinstance(payload, apci.Restart):
            self.restarts += 1
            if self.acknowledges_restart:
                self._answer(tpci.TAck(number))
            if self.disconnects:
                self._answer(tpci.TDisconnect())
            asyncio.get_running_loop().call_later(self.keeps_running, self._off)
            return
        self._answer(tpci.TAck(number))
        if isinstance(payload, apci.DeviceDescriptorRead):
            answer = apci.DeviceDescriptorResponse(descriptor=0, value=0x0705)
            self._answer(tpci.TDataConnected(self.number), answer, self.answer_after)
            self.number = self.number + 1 & 0xF

    def _off(self) -> None:
        self.connected = False

    def _answer(
        self, control: tpci.TPCI, payload: apci.APCI | None = None, after: float = 0.0
    ) -> None:
        self.free_at = max(self.clock() + after, self.free_at) + _FRAME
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
        asyncio.get_running_loop().call_at(
            self.free_at, self.xknx.cemi_handler.handle_cemi_frame, frame
        )

    async def restart(self) -> tuple[bool, float]:
        """Restart the device right after it answered a request. Returns what the programmer
        knows, and how long that took."""
        manager = XknxConnectionManager(self.xknx, _ADDRESS)
        programmer = DeviceProgrammer(await manager.open())
        assert await programmer.read_device_descriptor() == 0x0705
        begin = self.clock()
        try:
            return await programmer.restart(), self.clock() - begin
        finally:
            await manager.close()
            assert management_transport._STILL_CONNECTED == {}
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


@pytest.mark.parametrize("keeps_running", [0.0, 0.3, 2.0])
async def test_a_device_that_says_nothing_restarted_and_is_not_restarted_again(
    line: _Line, keeps_running: float
) -> None:
    """As a real push-button. Also one that goes on for a moment, still connected."""
    line.keeps_running = keeps_running
    confirmed, seconds = await line.restart()
    assert confirmed
    assert line.restarts == 1
    # The question has the number of the restart: the device can only take it for a repetition.
    assert line.sent == [
        ("DeviceDescriptorRead", 0),
        ("Restart", 1),
        ("DeviceDescriptorRead", 1),
    ]
    assert seconds < (0.8 if keeps_running == 0 else 1.4)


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


@pytest.mark.parametrize("answer_after", [0.02, 0.3, 0.9])
async def test_a_lost_restart_is_sent_again(
    line: _Line, answer_after: float, caplog: pytest.LogCaptureFixture
) -> None:
    line.lost_restarts = 1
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
    ]
    assert all(gap >= 0.01 for gap in line.gaps)
    assert [r.message for r in caplog.records] == [
        "1.1.5 did not get the restart (1/3)"
    ]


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
    assert "before it was known whether the device restarted" in caplog.text


async def test_the_restart_of_xknx_is_checked_as_well(line: _Line) -> None:
    """The one behind the "Restart" button."""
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
    while not line.restarts:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert line.restarts == 1


async def _download(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> tuple[DownloadResult, CaptureDevice]:
    """A full download of a device whose restart ends with ``error``."""

    class _Restarting(CaptureDevice):
        async def send_data(
            self, payload: apci.APCI, wait_for_ack: bool = True
        ) -> None:
            await super().send_data(payload, wait_for_ack)
            if isinstance(payload, apci.Restart) and error is not None:
                raise error

    device = _Restarting()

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


@pytest.mark.parametrize("error", [None, RestartUnconfirmed(_ADDRESS)])
async def test_the_result_tells_whether_the_restart_is_known(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    result, device = await _download(monkeypatch, error)
    assert device.restarted
    assert result.restart_unconfirmed is (error is not None)


async def test_a_download_whose_restart_was_not_taken_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(
        PartialDownloadError, match="did not take the restart"
    ) as raised:
        await _download(monkeypatch, RestartNotTaken(_ADDRESS))
    assert isinstance(raised.value.__cause__, RestartNotTaken)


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


async def test_an_assigned_address_whose_restart_was_not_taken() -> None:
    device = Device(_ADDRESS, _SERIAL, lost_restarts=100)
    bus = AddressBus(device)
    with pytest.raises(RestartNotTaken):
        await commissioning._verify_and_restart(bus.xknx, _ADDRESS, None)
    await bus.assert_closed()
    assert device.restarts == 0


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
