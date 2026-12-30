"""The tool's T_ACK of an answer gets lost, which the link layer tells (a negative L_Data.con).

Recorded at a Schneider DALI gateway behind a line coupler: it acknowledges the next request while
it still waits for that T_ACK, but never answers it. After 3 s it repeats its answer."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.management.management import P2PConnection
from xknx.telegram import IndividualAddress, apci, tpci

from xknxeditor.download import management_transport, response_matching
from xknxeditor.download.data_secure import (
    DeviceSecurity,
    SecureManagement,
    ToolKeyCemiSecure,
)

from .address_bus import jump_to_the_next_timer

_ADDRESS = IndividualAddress("1.1.5")
_OTHER = IndividualAddress("1.1.6")
_TOOL = IndividualAddress("1.1.250")
_FRAME = 0.02
_REPETITION = 3.0
_IDLE = 6.0


@pytest.fixture(autouse=True)
async def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    now = jump_to_the_next_timer(monkeypatch)
    clocks = SimpleNamespace(time=now, monotonic=time.monotonic)
    monkeypatch.setattr(management_transport, "time", clocks)
    monkeypatch.setattr(response_matching, "time", clocks)
    # A test that fails before it closes its connection leaves nothing to the next one.
    monkeypatch.setattr(management_transport, "_ANSWER_ACKS", {})
    monkeypatch.setattr(management_transport, "_CONFIRMATION_WATCHES", {})
    return now


class _Device:
    """Answers each read of a property with its number. While an answer is not acknowledged it
    repeats it, and drops what it acknowledges meanwhile."""

    def __init__(self, line: _Line, address: IndividualAddress) -> None:
        self.line, self.address = line, address
        self.connected = False
        self.expected = self.number = 0
        self.open: tuple[int, apci.APCI] | None = None
        self.repetitions = 0
        self.timer: asyncio.TimerHandle | None = None
        # The start index of the reads it executed, and of those it dropped.
        self.executed: list[int] = []
        self.dropped: list[int] = []
        self.restarts = 0
        # Which of its frames get lost: the answer with the number, for the n-th time.
        self.lost_answers: set[tuple[int, int]] = set()
        # Seconds without a frame after which it ends the connection.
        self.idle: asyncio.TimerHandle | None = None
        self.security: SecureManagement | None = None
        self.gives_up_after: float | None = None

    def take(self, control: tpci.TPCI, payload: apci.APCI | None) -> None:
        self.watch_the_connection()
        if isinstance(control, tpci.TConnect):
            self.connected, self.expected, self.number = True, 0, 0
        elif isinstance(control, tpci.TDisconnect):
            self.end()
        elif not self.connected:
            return
        elif isinstance(control, tpci.TAck):
            if self.open is None or control.sequence_number != self.open[0]:
                # 03.03.04 §5.4.4: an acknowledgement it does not wait for ends the connection.
                self.line.put(self.address, tpci.TDisconnect())
                self.end()
                return
            self.stop()
            self.number = self.number + 1 & 0xF
        elif isinstance(control, tpci.TDataConnected):
            assert control.sequence_number == self.expected
            self.expected = self.expected + 1 & 0xF
            self.line.put(self.address, tpci.TAck(control.sequence_number))
            if self.open is not None:
                self.dropped.append(getattr(payload, "start_index", 0))
                return
            if isinstance(payload, apci.Restart):
                self.restarts += 1
                self.end()
                return
            if isinstance(payload, apci.DeviceDescriptorRead):
                self.send(apci.DeviceDescriptorResponse(descriptor=0, value=0x0705))
                return
            assert isinstance(payload, apci.PropertyValueRead)
            self.executed.append(payload.start_index)
            answer = apci.PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                count=1,
                start_index=payload.start_index,
                data=bytes([payload.start_index]),
            )
            self.send(answer)

    def watch_the_connection(self) -> None:
        """Its connection timeout begins again with each frame, also of its own."""
        if self.idle is not None:
            self.idle.cancel()
        self.idle = asyncio.get_running_loop().call_later(_IDLE, self.give_up)

    def send(self, answer: apci.APCI) -> None:
        if self.security is not None:
            control = tpci.TDataConnected(self.number)
            frame = CEMILData(
                src_addr=self.address, dst_addr=_TOOL, tpci=control, payload=answer
            )
            secured = self.security.wrap_cemi(frame).payload
            assert isinstance(secured, apci.SecureAPDU)
            answer = secured
        self.open = self.number, answer
        self.repetitions = 0
        self.answer()

    def answer(self) -> None:
        assert self.open is not None
        self.watch_the_connection()
        if (self.open[0], self.repetitions) not in self.lost_answers:
            self.line.put(self.address, tpci.TDataConnected(self.open[0]), self.open[1])
        loop = asyncio.get_running_loop()
        if self.gives_up_after is not None:
            self.timer = loop.call_later(self.gives_up_after, self.give_up)
        else:
            self.timer = loop.call_later(_REPETITION, self.repeat)

    def repeat(self) -> None:
        self.repetitions += 1
        if self.repetitions > 3:
            self.give_up()
        else:
            self.answer()

    def give_up(self) -> None:
        if not self.connected:
            return
        self.line.put(self.address, tpci.TDisconnect())
        self.end()

    def stop(self) -> None:
        self.open = None
        if self.timer is not None:
            self.timer.cancel()

    def end(self) -> None:
        self.stop()
        self.connected = False
        if self.idle is not None:
            self.idle.cancel()


class _Line:
    """The real xknx, and a line on which one frame follows the other."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.xknx = XKNX()
        self.xknx.current_address = _TOOL
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._send))
        self.free_at = 0.0
        self.devices = {a.raw: _Device(self, a) for a in (_ADDRESS, _OTHER)}
        self.device = self.devices[_ADDRESS.raw]
        # What the tool sent to the device, and when it was on the line.
        self.sent: list[tuple[str, float]] = []
        # Which T_ACK of the tool gets lost, and which one the link layer only reports so.
        self.lost: set[int] = set()
        self.reported: set[int] = set()
        self.acks = 0
        self.lost_restarts = 0

    async def _send(self, cemi: CEMIFrame) -> None:
        data = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(data, CEMILData)
        self.free_at = max(self.clock(), self.free_at) + _FRAME
        asyncio.get_running_loop().call_at(self.free_at, self._sent, data)

    def _sent(self, data: CEMILData) -> None:
        arrives = True
        device = self.devices[data.dst_addr.raw]
        if device is self.device:
            name = type(data.payload or data.tpci).__name__
            self.sent.append((name, self.clock()))
            if isinstance(data.tpci, tpci.TAck):
                self.acks += 1
                arrives = self.acks not in self.lost
                data.flags.confirm_error = not arrives or self.acks in self.reported
            elif isinstance(data.payload, apci.Restart) and self.lost_restarts:
                self.lost_restarts -= 1
                arrives = False
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        if not arrives:
            return
        if isinstance(data.payload, apci.SecureAPDU):
            assert device.security is not None
            data = device.security.unwrap_cemi(data)
        device.take(data.tpci, data.payload)

    def put(
        self,
        source: IndividualAddress,
        control: tpci.TPCI,
        payload: apci.APCI | None = None,
    ) -> None:
        frame = CEMIFrame(
            code=CEMIMessageCode.L_DATA_IND,
            data=CEMILData(
                src_addr=source, dst_addr=_TOOL, tpci=control, payload=payload
            ),
        )
        self.free_at = max(self.clock(), self.free_at) + _FRAME
        asyncio.get_running_loop().call_at(
            self.free_at, self.xknx.cemi_handler.handle_cemi_frame, frame
        )

    async def connect(self, address: IndividualAddress = _ADDRESS) -> P2PConnection:
        return await self.xknx.management.connect(address, rate_limit=0)

    async def close(self, address: IndividualAddress = _ADDRESS) -> None:
        await self.xknx.management.disconnect(address)
        assert management_transport._ANSWER_ACKS == {}
        assert management_transport._CONFIRMATION_WATCHES == {}


@pytest.fixture
def line(clock: Callable[[], float]) -> _Line:
    return _Line(clock)


async def _read(connection: P2PConnection, index: int) -> int:
    answer = await connection.request(
        apci.PropertyValueRead(
            object_index=6, property_id=203, count=1, start_index=index
        )
    )
    assert isinstance(answer.payload, apci.PropertyValueResponse)
    return answer.payload.data[0]


async def _read_all(connection: P2PConnection, last: int) -> None:
    assert [await _read(connection, i) for i in range(1, last + 1)] == list(
        range(1, last + 1)
    )


async def test_the_next_request_waits_until_the_device_repeated_its_answer(
    line: _Line,
) -> None:
    line.lost = {3}
    connection = await line.connect()
    begin = line.clock()
    await _read_all(connection, 20)
    # Each request went out once, and none while the device waited for the T_ACK.
    assert line.device.executed == list(range(1, 21))
    assert line.device.dropped == []
    assert _REPETITION < line.clock() - begin < _REPETITION + 20 * 5 * _FRAME
    await line.close()


async def test_the_t_ack_of_the_repeated_answer_may_get_lost_too(line: _Line) -> None:
    line.lost = {2, 3}
    connection = await line.connect()
    await _read_all(connection, 4)
    assert line.device.executed == [1, 2, 3, 4]
    assert line.device.dropped == []
    await line.close()


async def test_undisturbed_nothing_waits(line: _Line) -> None:
    connection = await line.connect()
    begin = line.clock()
    await _read_all(connection, 20)
    # Request, its T_ACK, the answer and its T_ACK, one right after the other.
    assert line.clock() - begin == pytest.approx((20 * 4 - 1) * _FRAME)
    await line.close()


async def test_a_t_ack_that_arrived_all_the_same_is_not_sent_again(line: _Line) -> None:
    """Another one would end the connection. The device does not repeat its answer, and the
    connection does not wait for that a second time."""
    line.reported = set(range(1, 11))
    connection = await line.connect()
    begin = line.clock()
    await _read_all(connection, 10)
    waited = line.clock() - begin - (10 * 4 - 1) * _FRAME
    await asyncio.sleep(2 * _FRAME)
    assert line.acks == 10
    assert line.device.executed == list(range(1, 11))
    assert line.device.connected
    assert waited == pytest.approx(
        management_transport._ANSWER_REPETITION_WAIT, abs=_FRAME
    )
    await line.close()


async def test_a_device_known_to_confirm_nothing_is_not_waited_for(line: _Line) -> None:
    line.reported = set(range(1, 6))
    begin = line.clock()
    with management_transport.negative_connect_confirmations(
        line.xknx, _ADDRESS, "M-0009_A-2077-10-0000"
    ):
        connection = await line.connect()
        await _read_all(connection, 5)
        await line.close()
    assert line.clock() - begin < 1


async def test_a_device_that_ends_the_connection_meanwhile(line: _Line) -> None:
    line.lost = {1}
    line.device.gives_up_after = 1.0
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    begin = line.clock()
    with pytest.raises(ManagementConnectionRefused):
        await _read(connection, 2)
    assert line.clock() - begin < 1.5
    assert line.device.executed == [1]
    with pytest.raises(ManagementConnectionError):
        await line.close()
    assert management_transport._ANSWER_ACKS == {}


async def test_closing_does_not_wait(line: _Line) -> None:
    line.lost = {1}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    begin = line.clock()
    await line.close()
    assert line.clock() - begin < 0.1


async def test_canceled_while_it_waits(line: _Line) -> None:
    line.lost = {1}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1):
            await _read(connection, 2)
    assert line.device.executed == [1]
    assert not line.device.connected
    await line.close()


async def test_a_restart_waits_too(line: _Line) -> None:
    line.lost = {1}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    await connection.send_data(apci.Restart(), wait_for_ack=False)
    assert line.device.restarts == 1
    assert line.device.dropped == []
    (acknowledged, restarted) = (
        next(at for name, at in reversed(line.sent) if name == wanted)
        for wanted in ("TAck", "Restart")
    )
    pause = _FRAME + management_transport._RESTART_PAUSE
    assert restarted - acknowledged == pytest.approx(pause)
    await line.close()


async def test_another_device_does_not_wait(line: _Line) -> None:
    line.lost = {1}
    connection, other = await line.connect(), await line.connect(_OTHER)
    assert await _read(connection, 1) == 1

    async def read_other() -> float:
        await _read_all(other, 5)
        return line.clock()

    begin = line.clock()
    second, others_done = await asyncio.gather(_read(connection, 2), read_other())
    assert second == 2
    assert others_done - begin < 1
    assert line.clock() - begin > 2.5
    await line.xknx.management.disconnect(_ADDRESS)
    await line.close(_OTHER)


async def test_a_stopped_xknx_does_not_let_it_wait_forever(line: _Line) -> None:
    connection = await line.connect()
    connection._send_control(tpci.TAck(0))  # pyright: ignore[reportPrivateUsage]
    await asyncio.sleep(0)
    line.xknx.task_registry._background_task.copy().pop().cancel()  # pyright: ignore[reportPrivateUsage]
    async with asyncio.timeout(60):
        await management_transport._answer_acknowledged(connection)
    await line.close()


async def test_the_second_restart_waits_as_well(line: _Line) -> None:
    """The first one is lost, and the T_ACK of the answer that shows it too."""
    line.lost_restarts = 1
    line.lost = {2}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    await connection.send_data(apci.Restart(), wait_for_ack=False)
    assert line.device.dropped == []
    assert line.device.restarts == 1
    await line.close()


@pytest.mark.parametrize("pause", [0.0, 2.0, 3.0, 4.0, 5.0])
@pytest.mark.parametrize("arrived", [False, True])
async def test_the_wait_begins_with_the_lost_t_ack(
    line: _Line, pause: float, arrived: bool
) -> None:
    """After a pause of the caller only the rest is waited for: a device ends a connection it
    hears nothing on after 6 s."""
    (line.reported if arrived else line.lost).add(1)
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    begin = line.clock()
    await asyncio.sleep(pause)
    assert await _read(connection, 2) == 2
    wait = management_transport._ANSWER_REPETITION_WAIT
    assert line.clock() - begin < max(pause, wait) + 6 * _FRAME
    assert line.device.dropped == []
    await line.close()


async def test_a_late_repetition_shows_that_the_report_was_right(line: _Line) -> None:
    """The first repetition is lost as well. The next T_ACK that is lost is waited for again."""
    line.lost = {1, 4}
    line.device.lost_answers = {(0, 1)}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    with pytest.raises(ManagementConnectionTimeout):
        await _read(connection, 2)
    assert line.device.dropped == [2]
    assert [await _read(connection, i) for i in range(3, 8)] == [3, 4, 5, 6, 7]
    assert line.device.dropped == [2]
    await line.close()


async def test_closing_from_elsewhere_ends_the_wait(line: _Line) -> None:
    line.lost = {1}
    connection = await line.connect()
    assert await _read(connection, 1) == 1
    begin = line.clock()
    waiting = asyncio.create_task(_read(connection, 2))
    await asyncio.sleep(0.5)
    await line.close()
    with pytest.raises(ManagementConnectionRefused):
        await waiting
    assert line.clock() - begin < 1


async def test_a_secured_device_that_repeats_its_answer(line: _Line) -> None:
    """The repeated frame has the sequence number of KNX Data Secure it had before, which is
    never taken a second time. It is acknowledged all the same."""
    session, device = (
        SecureManagement(
            device=DeviceSecurity(_ADDRESS, bytes(range(16))), tool_address=_TOOL
        )
        for _ in range(2)
    )
    for side in (session, device):
        side._next_sequence_number, side._last_valid_remote = 1, 0  # pyright: ignore[reportPrivateUsage]
    line.xknx.cemi_handler.data_secure = cast(Any, ToolKeyCemiSecure(session, _ADDRESS))
    line.device.security = device
    line.lost = {2}
    connection = await line.connect()
    await _read_all(connection, 6)
    assert line.device.dropped == []
    await line.close()
