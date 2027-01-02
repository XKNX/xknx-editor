"""A secured telegram the transport layer sends again is the same frame again.

The device may have taken the first one, when only its T_ACK got lost. Secured anew, with the
next sequence number, the repetition would be a second valid command."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, apci, tpci

from xknxeditor.download import management_transport
from xknxeditor.download.data_secure import (
    DATA_SCF,
    SYNC_REQ_SCF,
    DeviceSecurity,
    SecureManagement,
    ToolKeyCemiSecure,
)
from xknxeditor.download.errors import ManagementAckTimeout
from xknxeditor.download.secure_session import (
    _SYNC_TRIGGER,  # pyright: ignore[reportPrivateUsage]
)

from .address_bus import jump_to_the_next_timer
from .data_secure_support import (
    DEVICE,
    TOOL,
    TOOL_KEY,
    _device_sync_response,  # pyright: ignore[reportPrivateUsage]
)

_FIRST = 0x200
_WRITE = apci.MemoryWrite(address=0x10, count=1, data=b"\x01")


def _session() -> SecureManagement:
    return SecureManagement(device=DeviceSecurity(DEVICE, TOOL_KEY), tool_address=TOOL)


class _Line:
    """The real xknx with a Tool Key session, and what ``answers`` does with each data frame."""

    def __init__(self) -> None:
        self.xknx = XKNX()
        self.xknx.current_address = TOOL
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._send))
        self.session = _session()
        self.session._next_sequence_number = _FIRST  # pyright: ignore[reportPrivateUsage]
        self.session._last_valid_remote = 0  # pyright: ignore[reportPrivateUsage]
        hook = ToolKeyCemiSecure(self.session, DEVICE)
        self.xknx.cemi_handler.data_secure = cast(Any, hook)
        # The data frames sent, as they are on the line.
        self.sent: list[CEMILData] = []
        # What happens to them in turn (none left: each is acknowledged).
        self.answers: list[Callable[[CEMILData], None]] = []
        self.unconfirmed: set[int] = set()

    async def _send(self, cemi: CEMIFrame) -> None:
        data = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(data, CEMILData)
        is_data = isinstance(data.tpci, tpci.TDataConnected)
        if is_data:
            self.sent.append(data)
        loop = asyncio.get_running_loop()
        if not is_data or len(self.sent) not in self.unconfirmed:
            confirmation = CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
            loop.call_soon(self.xknx.cemi_handler.handle_cemi_frame, confirmation)
        if is_data:
            answer = self.answers.pop(0) if self.answers else self.acknowledge
            loop.call_soon(answer, data)

    def put(self, control: tpci.TPCI, payload: apci.APCI | None = None) -> None:
        self.receive(
            CEMILData(src_addr=DEVICE, dst_addr=TOOL, tpci=control, payload=payload)
        )

    def receive(self, data: CEMILData) -> None:
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        )

    def acknowledge(self, data: CEMILData) -> None:
        self.put(tpci.TAck(data.tpci.sequence_number))

    def refuse(self, data: CEMILData) -> None:
        self.put(tpci.TNak(data.tpci.sequence_number))

    def lose(self, _data: CEMILData) -> None:
        """Neither the device nor its T_ACK is heard of."""

    def frames(self) -> list[bytes]:
        return [data.to_knx() for data in self.sent]

    def secured(self) -> list[apci.SecureAPDU]:
        payloads = [data.payload for data in self.sent]
        assert all(isinstance(payload, apci.SecureAPDU) for payload in payloads)
        return cast(list[apci.SecureAPDU], payloads)

    def numbers(self) -> list[int]:
        """The sequence numbers of KNX Data Secure on the line."""
        return [
            int.from_bytes(payload.secured_data.sequence_number_bytes, "big")
            for payload in self.secured()
        ]


@pytest.fixture
async def line(monkeypatch: pytest.MonkeyPatch) -> _Line:
    jump_to_the_next_timer(monkeypatch)
    return _Line()


async def test_a_lost_acknowledgement_repeats_the_same_frame(line: _Line) -> None:
    line.answers = [line.lose, line.lose]
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.send_data(_WRITE)
    frames = line.frames()
    assert len(frames) == 3
    assert len(set(frames)) == 1
    # A new command has the next number: the repetitions used none.
    await connection.send_data(_WRITE)
    assert line.numbers() == [_FIRST] * 3 + [_FIRST + 1]
    await line.xknx.management.disconnect(DEVICE)


async def test_a_refused_frame_is_repeated_as_it_was(line: _Line) -> None:
    line.answers = [line.refuse]
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.send_data(_WRITE)
    assert len(line.sent) == 2
    assert len(set(line.frames())) == 1
    await line.xknx.management.disconnect(DEVICE)


async def test_a_frame_without_confirmation_is_repeated_as_it_was(line: _Line) -> None:
    """The interface may have sent it all the same."""
    line.unconfirmed, line.answers = {1}, [line.lose]
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.send_data(_WRITE)
    assert len(line.sent) == 2
    assert len(set(line.frames())) == 1
    await line.xknx.management.disconnect(DEVICE)


async def test_the_same_command_on_a_new_connection_has_its_own_number(
    line: _Line, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its payload and its transport sequence number are those of the command that failed."""
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    line.answers = [line.lose] * 4
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    with pytest.raises(ManagementAckTimeout):
        await connection.send_data(_WRITE)
    await line.xknx.management.disconnect(DEVICE)
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.send_data(_WRITE)
    assert [data.tpci.sequence_number for data in line.sent] == [0] * 5
    assert line.numbers() == [_FIRST] * 4 + [_FIRST + 1]
    await line.xknx.management.disconnect(DEVICE)


async def test_a_tool_key_write_is_repeated_with_the_key_it_had(line: _Line) -> None:
    """The device answers it with the new key already, while its T_ACK got lost."""
    new_key = bytes(range(16, 32))
    line.session.change_tool_key(new_key)

    def answer_with_the_new_key(_data: CEMILData) -> None:
        device = SecureManagement(
            device=DeviceSecurity(DEVICE, new_key), tool_address=TOOL
        )
        device._next_sequence_number = 1  # pyright: ignore[reportPrivateUsage]
        answer = CEMILData(
            src_addr=DEVICE,
            dst_addr=TOOL,
            tpci=tpci.TDataConnected(0),
            payload=apci.MemoryResponse(address=0x10, count=1, data=b"\x01"),
        )
        line.receive(device.wrap_cemi(answer))

    line.answers = [answer_with_the_new_key]
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.request(_WRITE)
    assert line.session.active_key == new_key
    assert len(line.sent) == 2
    assert len(set(line.frames())) == 1
    await line.xknx.management.disconnect(DEVICE)


@pytest.mark.parametrize("answered", [False, True])
async def test_a_sync_request_is_repeated_as_it_was(
    line: _Line, answered: bool
) -> None:
    """Also when the device answered it, but its T_ACK got lost: the session is synchronized
    then, and the telegram that triggered the request is no command."""
    line.session.arm_sync()

    def answer(data: CEMILData) -> None:
        line.receive(_device_sync_response(data, sending=1, tool_expected=_FIRST))

    def acknowledge_and_answer(data: CEMILData) -> None:
        line.acknowledge(data)
        answer(data)

    line.answers = (
        [answer, line.acknowledge] if answered else [line.lose, acknowledge_and_answer]
    )
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.request(_SYNC_TRIGGER)
    assert line.session.synchronized
    assert len(line.sent) == 2
    assert len(set(line.frames())) == 1
    assert line.secured()[0].scf.service is SYNC_REQ_SCF.service
    # The first command has the number the device expects.
    await connection.send_data(_WRITE)
    assert line.secured()[-1].scf.service is DATA_SCF.service
    assert line.numbers()[-1] == _FIRST
    await line.xknx.management.disconnect(DEVICE)


async def test_the_question_after_a_restart_is_repeated_as_it_was(line: _Line) -> None:
    line.answers = [line.lose] * 3
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    await connection.send_data(apci.Restart(), wait_for_ack=False)
    restart, *questions = line.frames()
    assert len(questions) == 2
    assert len(set(questions)) == 1
    # The question is another command than the restart, although it has its transport number.
    assert questions[0] != restart
    assert line.numbers() == [_FIRST, _FIRST + 1, _FIRST + 1]
    await line.xknx.management.disconnect(DEVICE)


async def test_telegrams_to_two_devices_at_the_same_time_keep_their_frames(
    line: _Line,
) -> None:
    other = IndividualAddress("1.1.7")
    line.answers = [line.lose, line.lose]
    connection = await line.xknx.management.connect(DEVICE, rate_limit=0)
    unsecured = await line.xknx.management.connect(other, rate_limit=0)

    def acknowledge(data: CEMILData) -> None:
        line.receive(
            CEMILData(
                src_addr=data.dst_addr
                if isinstance(data.dst_addr, IndividualAddress)
                else DEVICE,
                dst_addr=TOOL,
                tpci=tpci.TAck(data.tpci.sequence_number),
                payload=None,
            )
        )

    line.acknowledge = acknowledge  # type: ignore[method-assign]
    await asyncio.gather(connection.send_data(_WRITE), unsecured.send_data(_WRITE))
    secured = {d.to_knx() for d in line.sent if d.dst_addr == DEVICE}
    plain = {d.to_knx() for d in line.sent if d.dst_addr == other}
    assert len(line.sent) == 4
    assert len(secured) == len(plain) == 1
    assert {type(d.payload) for d in line.sent if d.dst_addr == other} == {
        apci.MemoryWrite
    }
    await line.xknx.management.disconnect(DEVICE)
    await line.xknx.management.disconnect(other)
