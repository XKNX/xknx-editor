"""A group telegram on a secured group address never leaves the connection in the clear."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.exceptions import ConfirmationError
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress, IndividualAddress
from xknx.telegram.apci import APCI, GroupValueRead, GroupValueWrite, SecureAPDU

from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.service import (
    SECURED_OPERATION_RUNS,
    ConnectionService,
)
from xknxeditor.app.plugins.connection.write_guard import (
    BusWritesBlocked,
    ProtectedRefused,
    check_frame,
    set_protected,
)
from xknxeditor.download import group_object_diagnostics
from xknxeditor.download.data_secure import ToolKeyCemiSecure, remove_securer

_KEY = bytes(range(16))
_SECURED, _PLAIN = "1/0/1", "1/0/2"
_TUNNEL = IndividualAddress("1.1.250")
_WRITE, _READ = GroupValueWrite(DPTBinary(1)), GroupValueRead()


class _Line:
    """A connection service on a real ``XKNX`` whose interface keeps what it is given."""

    def __init__(self, *, project: bool) -> None:
        self.frames: list[CEMILData] = []
        self.told: list[str] = []
        self.confirms = True
        self.xknx = XKNX()
        self.xknx.current_address = _TUNNEL
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._send))
        self.service = service = ConnectionService()
        service.set_logger(cast(Any, _Log()))
        service.tell = self.told.append
        self.handler = self.xknx.cemi_handler = DiagnosticCEMIHandler(
            self.xknx,
            mode="",
            target="",
            writes_blocked=lambda: service.block_bus_writes,
        )
        keys, senders = {GroupAddress(_SECURED).raw: _KEY}, {0x1105: 41}
        if project:
            service.project_data_secure = lambda local, rf: (keys, senders, set(keys))
            service.project_secure_sender = lambda address, write: cast(
                Any, SimpleNamespace(individual_address="1.1.5")
            )
            service._security_for = lambda device: None  # type: ignore[method-assign]
        else:
            service.keyring = cast(
                Any, SimpleNamespace(data_secure_tables=lambda: (keys, senders))
            )
        service._update_installation = lambda: None  # type: ignore[method-assign]
        service.set_connection(self.xknx, asyncio.get_running_loop())
        service.refresh_data_secure()

    async def _send(self, cemi: CEMIFrame) -> None:
        check_frame(lambda: self.service.block_bus_writes, cemi)
        assert isinstance(cemi.data, CEMILData)
        self.frames.append(cemi.data)
        if self.confirms:
            self.handler.handle_cemi_frame(
                CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=cemi.data)
            )

    async def send(self, payload: Any, address: str = _SECURED) -> None:
        future = self.service.send_group_telegram(address, payload)
        if future is not None:
            await asyncio.wrap_future(future)

    def session(self) -> ToolKeyCemiSecure:
        """A secured session with the device 1.1.5, as a download has one."""
        hook = ToolKeyCemiSecure(
            cast(Any, SimpleNamespace()),
            IndividualAddress("1.1.5"),
            previous=self.handler.data_secure,
        )
        self.handler.data_secure = cast(Any, hook)
        return hook

    def received(self, frame: CEMILData) -> APCI | None:
        """What a device with the group key and the connection's address in its Security
        Individual Address Table gets."""
        assert isinstance(frame.payload, SecureAPDU)
        device = DataSecure(
            group_key_table={GroupAddress(_SECURED): _KEY},
            individual_address_table={_TUNNEL: 0},
        )
        return device.received_cemi(frame).payload


class _Log:
    def __getattr__(self, level: str) -> Any:
        return lambda *args, **kwargs: None


@pytest.mark.parametrize("session", [False, True])
@pytest.mark.parametrize("payload", [_WRITE, _READ])
async def test_with_only_a_keyring_the_connection_secures_it(
    payload: Any, session: bool
) -> None:
    line = _Line(project=False)
    if session:
        line.session()
    await line.send(payload)
    (frame,) = line.frames
    assert (frame.src_addr, frame.dst_addr) == (_TUNNEL, GroupAddress(_SECURED))
    assert line.received(frame) == payload
    # One without a key goes out as it is.
    await line.send(payload, _PLAIN)
    assert line.frames[1].payload == payload


async def test_block_bus_writes_looks_into_what_the_connection_secures() -> None:
    line = _Line(project=False)
    line.service.block_bus_writes = True
    await line.send(_READ)
    assert len(line.frames) == 1
    with pytest.raises(BusWritesBlocked):
        await line.send(_WRITE)
    line.service.block_bus_writes = False
    set_protected([_SECURED])
    try:
        with pytest.raises(ProtectedRefused):
            await line.send(_READ)
    finally:
        set_protected([])
    assert len(line.frames) == 1
    assert line.told == [S.REFUSED_WRITES_BLOCKED, S.SEND_PROTECTED]


async def test_the_user_is_told_when_the_interface_does_not_confirm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("xknx.cemi.cemi_handler.REQUEST_TO_CONFIRMATION_TIMEOUT", 0.01)
    line = _Line(project=False)
    line.confirms = False
    with pytest.raises(ConfirmationError):
        await line.send(_WRITE)
    assert line.told == [S.SEND_NOT_CONFIRMED]


def _device_sends(line: _Line, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the device 1.1.5 is asked to send, each in a secured session that takes a while."""
    asked: list[str] = []
    running: list[object] = []

    async def send_command(
        xknx: XKNX, address: object, security: object, command: bytes
    ) -> None:
        assert running == []
        hook = line.session()
        running.append(hook)
        await asyncio.sleep(0.01)
        asked.append(command.hex())
        remove_securer(xknx.cemi_handler, hook)
        running.clear()

    monkeypatch.setattr(group_object_diagnostics, "send_command", send_command)
    return asked


async def test_telegrams_in_quick_succession_all_go_through_the_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = _Line(project=True)
    asked = _device_sends(line, monkeypatch)
    raw = GroupAddress(_SECURED).raw
    values = [GroupValueWrite(DPTBinary(on)) for on in (1, 0, 1)]
    sends = [asyncio.ensure_future(line.send(values[0]))]
    while line.handler.data_secure is line.service._group_security():
        await asyncio.sleep(0)
    sends += [asyncio.ensure_future(line.send(value)) for value in values[1:]]
    await asyncio.gather(*sends)
    assert asked == [
        group_object_diagnostics.write_command(raw, value.value).hex()
        for value in values
    ]
    assert line.frames == [] and line.told == []


async def test_nothing_is_sent_while_a_secured_operation_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = _Line(project=True)
    asked = _device_sends(line, monkeypatch)
    service = line.service
    assert service.begin_operation("program", "1.1.5")
    # A plain one is not in the way.
    await line.send(_WRITE)
    assert len(asked) == 1
    hook = line.session()
    assert service.secure_sender_refusal(_SECURED, write=True) == SECURED_OPERATION_RUNS
    assert service.secure_sender_refusal(_PLAIN, write=True) == ""
    for payload in (_WRITE, _READ):
        await line.send(payload)
    assert line.told == [S.REFUSED_BUSY] * 2
    assert len(asked) == 1 and line.frames == []
    remove_securer(line.handler, hook)
    service.end_operation()
    assert service.secure_sender_refusal(_SECURED, write=True) == ""
    await line.send(_READ)
    assert len(asked) == 2


async def test_a_plain_operation_does_not_refuse_the_second_of_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = _Line(project=True)
    asked = _device_sends(line, monkeypatch)
    assert line.service.begin_operation("scan_progmode", "broadcast")
    first = asyncio.ensure_future(line.send(_WRITE))
    while line.handler.data_secure is line.service._group_security():
        await asyncio.sleep(0)
    assert line.service.secure_sender_refusal(_SECURED, write=False) == ""
    await asyncio.gather(first, line.send(_READ))
    assert len(asked) == 2 and line.told == []


@pytest.mark.parametrize("project", [False, True])
async def test_the_secured_group_addresses(project: bool) -> None:
    line = _Line(project=project)
    line.session()
    assert line.service.is_secured(GroupAddress(_SECURED))
    assert not line.service.is_secured(GroupAddress(_PLAIN))
    line.service.set_connection(None, None)
    assert not line.service.is_secured(GroupAddress(_SECURED))


async def test_one_waiting_is_not_sent_when_a_secured_operation_has_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = _Line(project=True)
    asked = _device_sends(line, monkeypatch)
    first = asyncio.ensure_future(line.send(_WRITE))
    second = asyncio.ensure_future(line.send(_READ))
    while line.handler.data_secure is line.service._group_security():
        await asyncio.sleep(0)
    assert line.service.begin_operation("program", "1.1.5")
    line.session()
    results = await asyncio.gather(first, second, return_exceptions=True)
    assert results[0] is None and isinstance(results[1], Exception)
    assert len(asked) == 1 and line.frames == []
    assert len(line.told) == 1 and S.REFUSED_BUSY in line.told[0]
