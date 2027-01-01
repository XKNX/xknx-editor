"""A replay ends with its connection and its project, and what falls into an outage is left out:
with the services of the editor as it starts, over real tunnels to servers on this computer."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from xknx import XKNX
from xknx.cemi import CEMIFrame
from xknx.dpt import DPTBinary
from xknx.io.connection import ConnectionType
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueWrite

from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.service import ConnectionState
from xknxeditor.app.plugins.connection.tests.server.conftest import FakeInterface
from xknxeditor.app.plugins.connection.xknx_server import (
    KNXIPTunnellingServer,
    tunnelling_server,
)
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.frames import decode_cemi
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.tests.service_support import _raw
from xknxeditor.app.runtime import Runtime, RuntimeHooks, build_runtime
from xknxeditor.app.tests.waiting import until
from xknxeditor.prod import MasterData

# pyright: reportPrivateUsage=false

_UDP = ConnectionType.TUNNELING
_TCP = ConnectionType.TUNNELING_TCP
_GAP = 0.05


class _Gateway:
    """A tunnelling server in front of a simulated bus, which notes what is sent on it."""

    def __init__(self) -> None:
        self.server: KNXIPTunnellingServer | None = None
        self.port = 0
        self.received: list[tuple[int, float]] = []

    async def start(self) -> None:
        xknx = XKNX()
        interface = FakeInterface(xknx)
        xknx.knxip_interface._interface = interface
        send = interface.send_cemi

        async def noted(cemi: CEMIFrame) -> None:
            frame = decode_cemi(cemi.to_knx())
            assert frame is not None and frame.destination is not None
            number = frame.destination - _FIRST
            self.received.append((number, time.monotonic()))
            await send(cemi)

        interface.send_cemi = noted  # type: ignore[method-assign]
        await interface.connect()
        self.server = KNXIPTunnellingServer(
            xknx,
            individual_addresses=["1.1.240", "1.1.241"],
            local_ip="127.0.0.1",
            port=self.port,
            discovery=False,
            tcp=True,
        )
        await self.server.start()
        self.port = self.server.port

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.stop()
            self.server = None

    def counts(self, sent: int) -> bool:
        """Whether ``sent`` are the telegrams received. One can come in while the connection
        closes, which then has no confirmation and does not count."""
        return len(self.received) - sent in (0, 1)

    @property
    def numbers(self) -> list[int]:
        return [number for number, _ in self.received]


_FIRST = GroupAddress("1/2/0").raw


def _recording(count: int, gap: float = _GAP) -> list[MonitorRecord]:
    """``count`` telegrams ``gap`` seconds apart, each to a group address of its own."""
    return [
        MonitorRecord(
            RecordKind.TELEGRAM,
            round(number * gap * TICKS_PER_SECOND),
            _raw(str(GroupAddress(_FIRST + number)), GroupValueWrite(DPTBinary(1))),
        )
        for number in range(count)
    ]


class _Editor:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt
        self.told: list[str] = []
        rt.connection.tell = self.told.append

    async def until(self, done: Callable[[], object], what: str = "") -> None:
        def ticked() -> object:
            self.rt.tick()
            return done()

        await until(ticked, what)

    async def pause(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        await self.until(lambda: time.monotonic() >= end)

    async def connect(self, gateway: _Gateway, transport: ConnectionType) -> None:
        session = self.rt.connection_session
        session.configure(
            f"127.0.0.1:{gateway.port}", "", False, connection_type=transport
        )
        session.connect(connection_type=transport)
        await self.until(
            lambda: self.rt.connection.state is not ConnectionState.CONNECTING,
            "the connection",
        )
        assert self.rt.connection.state is ConnectionState.CONNECTED

    async def disconnect(self) -> None:
        self.rt.connection_session.disconnect()
        await self.until(
            lambda: self.rt.connection.state is ConnectionState.DISCONNECTED,
            "the end of the connection",
        )

    async def ended(self) -> tuple[int, bool]:
        await self.until(lambda: not self.rt.monitor.replaying, "the replay's end")
        result = self.rt.monitor.replay_result
        assert result is not None
        return result


@pytest.fixture
async def gateways() -> AsyncIterator[tuple[_Gateway, _Gateway]]:
    both = _Gateway(), _Gateway()
    for gateway in both:
        await gateway.start()
    yield both
    for gateway in both:
        await gateway.stop()


@pytest.fixture
async def editor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gateways: tuple[_Gateway, _Gateway],  # open until the editor is closed
) -> AsyncIterator[_Editor]:
    monkeypatch.setattr(tunnelling_server, "DISCONNECT_RESPONSE_TIMEOUT", 0.05)
    hooks = frames.secure_group_keys, frames.group_keys_version
    rt = build_runtime(
        tmp_path / "catalog.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )
    editor = _Editor(rt)
    yield editor
    rt.monitor.stop_replay()
    if rt.connection.state is not ConnectionState.DISCONNECTED:
        rt.connection_session.disconnect()
        await editor.until(
            lambda: rt.connection.state is ConnectionState.DISCONNECTED, "the end"
        )
    rt.close()
    frames.secure_group_keys, frames.group_keys_version = hooks


@pytest.fixture(params=[_UDP, _TCP], ids=["udp", "tcp"])
def transport(request: pytest.FixtureRequest) -> ConnectionType:
    return request.param


class _Cable:
    """The network to the servers. Cut, neither side is told. Over TCP the computer sends again
    what was lost once it is back (``restore``), over UDP it is gone."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.is_cut = False
        self._held: list[tuple[Any, bytes]] = []
        datagram = KNXIPTunnellingServer.datagram_received
        self._stream = stream = tunnelling_server._TCPStream.data_received

        def datagram_received(server: Any, *args: Any) -> None:
            if not self.is_cut:
                datagram(server, *args)

        def data_received(receiver: Any, data: bytes) -> None:
            if self.is_cut:
                self._held.append((receiver, data))
            else:
                stream(receiver, data)

        monkeypatch.setattr(
            KNXIPTunnellingServer, "datagram_received", datagram_received
        )
        monkeypatch.setattr(
            tunnelling_server._TCPStream, "data_received", data_received
        )

    def restore(self) -> None:
        self.is_cut = False
        held, self._held = self._held, []
        for receiver, data in held:
            self._stream(receiver, data)


@pytest.fixture
def cable(monkeypatch: pytest.MonkeyPatch) -> _Cable:
    return _Cable(monkeypatch)


async def test_an_undisturbed_replay(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], transport: ConnectionType
) -> None:
    gateway, _ = gateways
    await editor.connect(gateway, transport)
    begin = time.monotonic()
    editor.rt.monitor.start_replay(_recording(60, 0.02))
    assert await editor.ended() == (60, False)
    assert gateway.numbers == list(range(60))
    # None before its time; a busy computer can make them later.
    assert all(at - begin >= n * 0.02 - 0.005 for n, at in gateway.received)
    assert editor.told == []


async def test_disconnect_ends_it(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], transport: ConnectionType
) -> None:
    first, second = gateways
    await editor.connect(first, transport)
    editor.rt.monitor.start_replay(_recording(100))
    await editor.until(lambda: len(first.received) >= 3)
    await editor.disconnect()
    await editor.connect(second, transport)
    await editor.pause(0.5)
    assert second.received == []
    sent, cancelled = await editor.ended()
    assert cancelled and first.counts(sent) and sent < 100
    assert editor.told == []


async def test_closing_the_project_ends_it(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], tmp_path: Path
) -> None:
    gateway, _ = gateways
    editor.rt.project.new(tmp_path / "first.xknx")
    await editor.connect(gateway, _TCP)
    editor.rt.monitor.start_replay(_recording(100))
    await editor.until(lambda: len(gateway.received) >= 3)
    editor.rt.project.new(tmp_path / "second.xknx")
    sent, cancelled = await editor.ended()
    assert cancelled and sent == len(gateway.received) < 100
    await editor.pause(0.3)
    assert sent == len(gateway.received)


async def test_another_interface_without_disconnect_ends_it(
    editor: _Editor,
    gateways: tuple[_Gateway, _Gateway],
    transport: ConnectionType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lost connection is opened anew with the settings changed meanwhile."""
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0.5)
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0.1)
    first, second = gateways
    await editor.connect(first, transport)
    editor.rt.monitor.start_replay(_recording(1000))
    await editor.until(lambda: len(first.received) >= 3)
    editor.rt.connection_session.configure(
        f"127.0.0.1:{second.port}", "", False, connection_type=transport
    )
    await first.stop()

    def on_second() -> bool:
        link = editor.rt.connection.link_info
        return link is not None and link.port == second.port

    await editor.until(on_second, "the second interface")
    sent, cancelled = await editor.ended()
    assert cancelled and first.counts(sent)
    await editor.pause(0.3)
    assert second.received == []


async def test_what_falls_into_an_outage_is_left_out(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], transport: ConnectionType
) -> None:
    gateway, _ = gateways
    await editor.connect(gateway, transport)
    editor.rt.monitor.start_replay(_recording(140))
    await editor.until(lambda: len(gateway.received) >= 3)
    begin = gateway.received[0][1]
    await gateway.stop()
    await editor.until(lambda: editor.rt.connection.interrupted)
    lost_from = time.monotonic() - begin
    await editor.pause(0.5)
    lost_to = time.monotonic() - begin
    await gateway.start()
    sent, cancelled = await editor.ended()
    numbers = gateway.numbers
    assert not cancelled and gateway.counts(sent)
    # Those of the outage are gone, the last ones came, and at their time.
    assert not [n for n in numbers if lost_from + 0.1 < n * _GAP < lost_to - 0.1]
    assert numbers[-1] == 139
    assert all(at - begin >= n * _GAP - 0.05 for n, at in gateway.received)
    assert numbers == sorted(set(numbers))
    assert editor.told == []


async def test_one_started_during_an_outage(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway]
) -> None:
    gateway, _ = gateways
    await editor.connect(gateway, _TCP)
    await gateway.stop()
    await editor.until(lambda: editor.rt.connection.interrupted)
    editor.rt.monitor.start_replay(_recording(100))
    await editor.pause(0.2)
    await gateway.start()
    sent, cancelled = await editor.ended()
    assert not cancelled and sent == len(gateway.received) > 0
    assert gateway.numbers == list(range(100 - sent, 100))


async def test_a_power_cut(
    editor: _Editor,
    gateways: tuple[_Gateway, _Gateway],
    cable: _Cable,
    transport: ConnectionType,
) -> None:
    """Nobody is told of it: xknx notices over UDP after two seconds, over TCP much later."""
    gateway, _ = gateways
    await editor.connect(gateway, transport)
    editor.rt.monitor.start_replay(_recording(140))
    await editor.until(lambda: len(gateway.received) >= 3)
    begin = gateway.received[0][1]
    cut = time.monotonic() - begin
    cable.is_cut = True
    await editor.pause(3)
    back = time.monotonic() - begin
    cable.restore()
    sent, cancelled = await editor.ended()
    numbers = gateway.numbers
    assert not cancelled and sent == len(numbers)
    # What was handed to TCP in the first second can't be taken back.
    assert not [n for n in numbers if cut + 1.2 < n * _GAP < back - 0.1]
    assert numbers[-1] == 139
    assert numbers == sorted(set(numbers))


async def test_stop_takes_back_what_waits(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], cable: _Cable
) -> None:
    gateway, _ = gateways
    await editor.connect(gateway, _UDP)
    editor.rt.monitor.start_replay(_recording(100))
    await editor.until(lambda: len(gateway.received) >= 3)
    cable.is_cut = True
    await editor.pause(0.5)
    before = len(gateway.received)
    editor.rt.monitor.stop_replay()
    assert await editor.ended() == (before, True)
    cable.restore()
    await editor.pause(4)  # xknx's reconnect
    assert len(gateway.received) == before


async def test_an_address_secured_meanwhile(
    editor: _Editor, gateways: tuple[_Gateway, _Gateway], tmp_path: Path
) -> None:
    gateway, _ = gateways
    project = editor.rt.project
    project.new(tmp_path / "p.xknx")
    project.set_project_password("Projekt-Passwort-9")
    address = project.create_group_address(str(GroupAddress(_FIRST + 1)), "Light")
    assert address is not None
    await editor.connect(gateway, _TCP)
    plain, secured = (_raw(f"1/2/{n}", GroupValueWrite(DPTBinary(1))) for n in (2, 1))
    records = [
        MonitorRecord(RecordKind.TELEGRAM, round(at * TICKS_PER_SECOND), raw)
        for at, raw in ((0, secured), (2, secured), (2.1, secured), (2.2, plain))
    ]
    assert len(editor.rt.monitor.start_replay(records).items) == 4
    await editor.until(lambda: gateway.received)
    project.set_group_address_security(address, "On")
    await editor.until(
        lambda: editor.rt.connection.is_secured(GroupAddress(_FIRST + 1))
    )
    assert len(gateway.received) == 1, "secured too late for this test"
    assert await editor.ended() == (2, False)
    assert gateway.numbers == [1, 2]
    assert editor.told == [S.REPLAY_NOW_SECURED]
