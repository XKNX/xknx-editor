"""The bus monitor and the normal connection: only one of them is open at a time, and after the bus
monitor the editor is connected as before, or says that it is not. The interface is replaced; the
tunnel itself is tried against a server on this computer."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tests.structure_support import _device, _needs_fixture
from fastmcp import Client
from fastmcp.exceptions import ToolError
from xknx import XKNX
from xknx.exceptions import CommunicationError, RequestResponseError
from xknx.io.connection import ConnectionType
from xknx.knxip.error_code import ErrorCode

from editor_gui.plugins.monitor.strings import S as MONITOR
from editor_gui.plugins.monitor.table import TelegramView
from xknxeditor.app import settings as app_settings
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.busmonitor import (
    BusmonitorConnection,
    build_busmon_ind,
    encode_tp1,
    rejection_reason,
)
from xknxeditor.app.plugins.connection.configured import ConfiguredConnection
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.service import BusmonitorState, ConnectionState
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.tests.server.conftest import (
    FakeInterface as FakeBus,
)
from xknxeditor.app.plugins.connection.tests.simulated_network import _Link, _Network
from xknxeditor.app.plugins.connection.xknx_server import KNXIPTunnellingServer
from xknxeditor.app.plugins.monitor.records import RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.tests.waiting import until

# pyright: reportPrivateUsage=false

_IP = "192.0.2.10"
_WAIT = 60.0
_FRAME = build_busmon_ind(
    encode_tp1(source=0x1101, destination=0x0A03, group=True, tpdu=b"\x00\x81")
)
_DEVICE = Device(node_id=1, name="Actuator", app=None, individual_address="1.1.9")


class _Monitor:
    """Stands for the tunnel in bus monitor mode."""

    def __init__(self, interface: _Interface, on_frame: Any, on_state: Any) -> None:
        self.interface = interface
        self.on_frame = on_frame
        self.on_state = on_state
        self.open = False

    async def connect(self) -> None:
        self.interface.check_free()
        await self.interface.answer_start.wait()
        if self.interface.refusal is not None:
            raise self.interface.refusal
        self.open = True

    async def disconnect(self) -> None:
        # The interface confirms it a moment later.
        await asyncio.sleep(0.01)
        await self.interface.answer_stop.wait()
        self.open = False


class _Interface(_Network):
    """A KNX interface with room for one connection."""

    def __init__(self) -> None:
        super().__init__()
        self.monitors: list[_Monitor] = []
        self.paths: list[dict[str, Any]] = []
        self.refusal: Exception | None = None
        self.answer_start = asyncio.Event()
        self.answer_start.set()
        self.answer_stop = asyncio.Event()
        self.answer_stop.set()
        self.beside: list[str] = []

    def check_free(self) -> None:
        self.beside += self.open + ["monitor" for m in self.monitors if m.open]

    def monitor(self, *_: Any, on_frame: Any, on_state: Any, **path: Any) -> _Monitor:
        self.paths.append(path)
        self.monitors.append(_Monitor(self, on_frame, on_state))
        return self.monitors[-1]

    def ip(self, **kwargs: Any) -> _Link:
        interface = self

        class Link(_Link):
            async def start(self) -> None:
                interface.check_free()
                await super().start()

            async def stop(self) -> None:
                await asyncio.sleep(0.01)
                await super().stop()

        link = Link(self, kwargs["xknx"], _IP, kwargs["connection_config"])
        self.links.append(link)
        return link

    @property
    def everything_open(self) -> list[str]:
        return self.open + ["monitor" for m in self.monitors if m.open]


class _Editor:
    """The connection and the monitors of an editor, its bus loop on a thread of its own."""

    def __init__(self, tmp_path: Path, interface: _Interface) -> None:
        self.ctx = _build_ctx(tmp_path)
        self.interface = interface
        self.service = self.ctx.api.connection
        self.monitor = self.ctx.monitor
        self.conn = cast(Any, editor_session(self.ctx.api))
        self.ctx.live_connection = self.conn.controller
        self.conn._controller_ip = _IP
        self.loop = self.conn._ensure_async_loop()

    def on_bus(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(_WAIT + 5)

    def call(self, fn: Callable[..., Any], *args: Any) -> None:
        self.loop.call_soon_threadsafe(fn, *args)
        self.on_bus(asyncio.sleep(0))

    def wait(self, reached: Callable[[], bool]) -> None:
        self.on_bus(until(reached))

    def wait_for(self, state: BusmonitorState) -> None:
        self.wait(lambda: self.service.busmonitor_state is state)

    def connect(self) -> None:
        self.conn.connect()
        self.wait(lambda: self.conn.connected)

    def start(self) -> None:
        self.monitor.start(MonitorKind.BUS)

    def run(self) -> _Monitor:
        self.start()
        self.wait_for(BusmonitorState.RUNNING)
        return self.interface.monitors[-1]

    def stop(self) -> None:
        self.monitor.stop(MonitorKind.BUS)
        self.wait_for(BusmonitorState.OFF)
        self.on_bus(self._ended())

    async def _ended(self) -> None:
        """Also what the bus monitor does after it is off: connecting again."""
        await asyncio.wait([self.conn._busmonitor_task])

    def kinds(self, kind: MonitorKind = MonitorKind.BUS) -> list[RecordKind]:
        return [r.kind for r in self.monitor.channel(kind).log.snapshot()]

    def errors(self) -> str:
        records = self.ctx.api.log.get_records()
        return "\n".join(
            f"{r.event} {r.payload}" for r in records if r.level == "error"
        )

    def told(self) -> str:
        """What the Bus Monitor's tab says."""
        view = SimpleNamespace(_connection=self.service, _service=self.monitor)
        return TelegramView._busmon_error_text(cast(Any, view))


@pytest.fixture
def interface(monkeypatch: pytest.MonkeyPatch) -> _Interface:
    interface = _Interface()
    monkeypatch.setattr(session_module, "request_description", interface.describe)
    monkeypatch.setattr(
        session_module, "ObservableKNXIPInterfaceThreaded", interface.ip
    )
    monkeypatch.setattr(session_module, "BusmonitorConnection", interface.monitor)
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0.01)
    return interface


@pytest.fixture
def editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interface: _Interface
) -> Iterator[_Editor]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    editor = _Editor(tmp_path, interface)
    yield editor
    if editor.loop.is_running():
        editor.call(interface.answer_start.set)
        editor.call(interface.answer_stop.set)
        editor.conn.shutdown()
    editor.conn._async_thread.join(_WAIT)
    if editor.ctx.api.project.is_open:
        editor.ctx.api.project.close()
    assert interface.beside == [], "two connections at the same time"


def test_the_normal_connection_is_closed_while_it_runs_and_back_after(
    editor: _Editor,
) -> None:
    editor.connect()
    monitor = editor.run()
    assert editor.interface.everything_open == ["monitor"]
    assert editor.service.xknx is None and not editor.conn.connected
    editor.call(monitor.on_frame, _FRAME)
    editor.stop()
    assert editor.interface.everything_open == [_IP]
    assert editor.conn.connected and editor.service.xknx is not None
    assert editor.kinds() == [RecordKind.START, RecordKind.TELEGRAM, RecordKind.STOP]
    # The Group Monitor's recording says when it had no connection.
    assert editor.kinds(MonitorKind.GROUP) == [
        RecordKind.START,
        RecordKind.STOP,
        RecordKind.START,
    ]


@pytest.mark.parametrize(
    ("transport", "nat"),
    [
        (ConnectionType.TUNNELING, False),
        (ConnectionType.TUNNELING, True),
        (ConnectionType.TUNNELING_TCP, False),
        # NAT is for UDP only.
        (ConnectionType.TUNNELING_TCP, True),
    ],
)
def test_it_goes_the_way_of_the_normal_connection(
    editor: _Editor, transport: ConnectionType, nat: bool
) -> None:
    editor.conn._configured = [ConfiguredConnection("Office", _IP, use_nat=nat)]
    editor.conn._connection_type = transport
    editor.connect()
    normal = editor.interface.links[-1].config
    editor.run()
    assert normal.connection_type is transport
    tcp = transport is ConnectionType.TUNNELING_TCP
    assert editor.interface.paths == [{"tcp": tcp, "route_back": nat and not tcp}]
    assert editor.interface.paths[0]["route_back"] == normal.route_back
    link = editor.service.busmonitor_link
    assert link is not None and link.protocol == ("Tcp" if tcp else "Udp")
    editor.stop()


_REFUSALS = {
    "busy": (RequestResponseError("no", ErrorCode.E_NO_MORE_CONNECTIONS), "BUSY"),
    "unsupported": (
        RequestResponseError("no", ErrorCode.E_TUNNELLING_LAYER),
        "UNSUPPORTED",
    ),
    "failed": (CommunicationError("no answer"), "FAILED"),
}


@pytest.mark.parametrize("reason", _REFUSALS)
def test_refused_the_normal_connection_is_back(editor: _Editor, reason: str) -> None:
    editor.interface.refusal, text = _REFUSALS[reason]
    editor.connect()
    editor.start()
    editor.wait(lambda: editor.service.busmonitor_error is not None)
    editor.on_bus(editor._ended())
    assert editor.service.busmonitor_error == reason
    assert editor.service.busmonitor_state is BusmonitorState.OFF
    assert getattr(MONITOR, f"BUSMON_{text}") in editor.told()
    assert editor.interface.everything_open == [_IP]
    assert editor.conn.connected
    assert editor.kinds() == []


@pytest.mark.parametrize("refused", [False, True])
def test_when_the_normal_connection_does_not_come_back_the_user_is_told(
    editor: _Editor, refused: bool
) -> None:
    editor.connect()
    if refused:
        editor.interface.refusal = _REFUSALS["busy"][0]
    editor.interface.fail(_IP, CommunicationError("unreachable"))
    if refused:
        editor.start()
        editor.wait(lambda: editor.service.busmonitor_error is not None)
        editor.on_bus(editor._ended())
    else:
        editor.run()
        editor.stop()
    assert editor.interface.everything_open == []
    # The status bar and the Gateway menu show this state and its reason, and the log a toast.
    assert editor.conn.state is ConnectionState.ERROR
    assert "unreachable" in (editor.conn.connect_error or "")
    assert "unreachable" in editor.errors()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"_connection_type": ConnectionType.ROUTING}, "routing"),
        ({"_usb_local_device": True, "_usb_target": object()}, "local_device"),
        ({"_controller_ip": ""}, "no_address"),
    ],
)
def test_not_supported_the_connection_stays_open(
    editor: _Editor, change: dict[str, Any], error: str
) -> None:
    editor.connect()
    for name, value in change.items():
        setattr(editor.conn, name, value)
    editor.start()
    assert editor.service.busmonitor_error == error
    assert editor.service.busmonitor_state is BusmonitorState.OFF
    editor.on_bus(asyncio.sleep(0))
    assert editor.interface.everything_open == [_IP]
    assert editor.interface.monitors == []


@pytest.mark.parametrize("refused", [False, True])
def test_a_connection_the_user_had_closed_stays_closed(
    editor: _Editor, refused: bool
) -> None:
    editor.connect()
    editor.conn.disconnect()
    editor.wait(lambda: editor.conn.state is ConnectionState.DISCONNECTED)
    if refused:
        editor.interface.refusal = _REFUSALS["busy"][0]
        editor.start()
        editor.wait(lambda: editor.service.busmonitor_error is not None)
        editor.on_bus(editor._ended())
    else:
        editor.run()
        editor.stop()
    assert editor.interface.everything_open == []
    assert editor.conn.state is ConnectionState.DISCONNECTED


def test_started_while_the_normal_connection_opens(editor: _Editor) -> None:
    gate = editor.interface.hold(_IP)
    editor.conn.connect()
    editor.wait(lambda: editor.interface.starting == [_IP])
    editor.run()
    editor.call(gate.set)
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    assert editor.interface.everything_open == [_IP]
    assert editor.conn.connected


def test_started_while_a_lost_connection_is_opened_again(editor: _Editor) -> None:
    editor.connect()
    editor.interface.fail(_IP, CommunicationError("unreachable"))
    editor.conn._run_async(editor.conn._reopen(editor.conn._session))
    editor.wait(lambda: len(editor.interface.starting) >= 3)
    editor.run()
    editor.interface.steps.clear()
    tried = len(editor.interface.starting)
    editor.on_bus(asyncio.sleep(0.1))  # ten times the wait between two attempts
    assert len(editor.interface.starting) == tried
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    assert editor.conn.connected


def test_credentials_that_arrive_meanwhile_do_not_open_the_connection(
    editor: _Editor,
) -> None:
    conn = editor.conn
    conn._state = ConnectionState.ERROR
    conn._retry_on_credentials = True
    editor.run()
    conn._connect_with_credentials()
    editor.on_bus(asyncio.sleep(0))
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    assert editor.interface.everything_open == [_IP]


def test_a_failing_disconnect_does_not_leave_it_starting(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.connect()
    (link,) = editor.interface.links

    async def stop() -> None:
        link.open = False
        raise CommunicationError("not acknowledged")

    monkeypatch.setattr(link, "stop", stop)
    editor.run()
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    assert editor.conn.connected


@pytest.mark.parametrize("back", [False, True])
def test_lost_while_it_runs(editor: _Editor, back: bool) -> None:
    editor.connect()
    monitor = editor.run()
    editor.call(monitor.on_state, False)
    assert editor.service.interrupted
    if back:
        editor.call(monitor.on_state, True)
        assert not editor.service.interrupted
        editor.call(monitor.on_frame, _FRAME)
    editor.stop()
    assert editor.conn.connected and not editor.service.interrupted
    between = [RecordKind.CONNECTION_ESTABLISHED, RecordKind.TELEGRAM] if back else []
    assert editor.kinds() == [
        RecordKind.START,
        RecordKind.CONNECTION_LOST,
        *between,
        RecordKind.STOP,
    ]


def test_disconnect_ends_it_and_stays_disconnected(editor: _Editor) -> None:
    editor.connect()
    editor.run()
    editor.conn.disconnect()
    editor.wait_for(BusmonitorState.OFF)
    editor.on_bus(editor._ended())
    assert editor.interface.everything_open == []
    assert editor.conn.state is ConnectionState.DISCONNECTED


def test_nothing_else_connects_or_is_sent_while_it_runs(editor: _Editor) -> None:
    editor.connect()
    editor.run()
    service = editor.service
    assert not service.can_reach_bus()
    assert service.no_connection_reason() == S.STATUS_BUSMONITOR_BLOCKED
    assert service.program_device(_DEVICE) is None
    assert service.not_connected_notice()
    assert "bus monitor" in editor.errors()
    editor.monitor.send_read("1/2/3")
    assert editor.errors().count("the bus monitor is running") == 2
    editor.conn.connect()
    editor.on_bus(asyncio.sleep(0))
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    assert service.no_connection_reason() is None and service.can_reach_bus()


async def test_mcp_refuses_with_the_reason(editor: _Editor, tmp_path: Path) -> None:
    await asyncio.to_thread(editor.connect)
    await asyncio.to_thread(editor.run)
    project = editor.ctx.api.project
    project.new(tmp_path / "house.xknx")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("monitor_send_read", {"address": "1/2/3"}),
        ("monitor_read_value", {"address": "1/2/3"}),
        ("monitor_send_write", {"address": "1/2/3", "value": "1", "dpt": "1.001"}),
        ("connection_connect", {}),
        ("connection_restart_device", {"node_id": 1}),
    ]
    async with Client(build_server(editor.ctx)) as client:
        for tool, args in calls:
            with pytest.raises(ToolError, match="the bus monitor is running"):
                await _data(client, tool, **args)
        assert (await _data(client, "connection_status"))["busmonitor"] == "running"
        await _data(client, "connection_disconnect")
        await asyncio.to_thread(editor.wait_for, BusmonitorState.OFF)
        with pytest.raises(ToolError, match="no KNX connection"):
            await _data(client, "monitor_send_read", address="1/2/3")
    assert editor.interface.everything_open == []


@_needs_fixture
async def test_a_download_over_mcp_is_refused_with_the_reason(
    editor: _Editor, tmp_path: Path
) -> None:
    await asyncio.to_thread(editor.connect)
    await asyncio.to_thread(editor.run)
    async with Client(build_server(editor.ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "house.xknx"))
        node_id = await _device(client)
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.9"
        )
        with pytest.raises(ToolError, match="the bus monitor is running"):
            await _data(client, "connection_program_device", node_id=node_id)
    assert editor.interface.everything_open == ["monitor"]


def test_closing_the_project_leaves_no_second_connection(
    editor: _Editor, tmp_path: Path
) -> None:
    project = editor.ctx.api.project
    project.new(tmp_path / "house.xknx")
    editor.connect()
    editor.run()
    project.close()
    editor.conn.tick()
    editor.on_bus(asyncio.sleep(0))
    assert editor.interface.everything_open == ["monitor"]
    editor.stop()
    editor.conn.tick()
    editor.on_bus(asyncio.sleep(0))
    assert editor.interface.everything_open == [_IP]


@pytest.mark.parametrize(
    "when", ["running", "starting", "stopping", "connected", "connecting again"]
)
def test_closing_the_editor_leaves_no_connection_open(
    editor: _Editor, when: str
) -> None:
    editor.connect()
    interface = editor.interface
    if when == "starting":
        editor.call(interface.answer_start.clear)
        editor.start()
        editor.wait(lambda: len(interface.monitors) == 1)
        editor.loop.call_soon_threadsafe(
            editor.loop.call_later, 0.05, interface.answer_start.set
        )
    elif when != "connected":
        editor.run()
    if when == "stopping":
        editor.monitor.stop(MonitorKind.BUS)
    if when == "connecting again":
        # The interface takes its time, and is not waited for.
        interface.hold(_IP)
        editor.monitor.stop(MonitorKind.BUS)
        editor.wait(lambda: len(interface.starting) == 2)
    editor.conn.shutdown()
    assert interface.everything_open == []
    late = [r.event for r in editor.ctx.api.log.get_records() if r.level == "warning"]
    assert late == []
    editor.conn._async_thread.join(_WAIT)
    assert not editor.loop.is_running()


def test_shutdown_stops_the_loop_and_cancels_hidapi_once(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = Mock(wraps=editor.loop.stop)
    cancel = Mock()
    monkeypatch.setattr(editor.loop, "stop", stop)
    monkeypatch.setattr(session_module, "cancel_hidapi_atexit", cancel)

    editor.conn.shutdown()
    editor.conn._async_thread.join(_WAIT)
    editor.conn.shutdown()

    assert not editor.loop.is_running()
    stop.assert_called_once_with()
    cancel.assert_called_once_with()


def test_an_interface_that_does_not_answer_does_not_keep_the_editor_open(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_SHUTDOWN_SECONDS", 0.05)
    editor.run()
    editor.call(editor.interface.answer_stop.clear)
    closing = threading.Thread(target=editor.conn.shutdown, daemon=True)
    closing.start()
    closing.join(_WAIT)
    assert not closing.is_alive()
    editor.conn._async_thread.join(_WAIT)
    assert not editor.loop.is_running()
    events = [r.event for r in editor.ctx.api.log.get_records()]
    assert "the interface did not confirm the disconnect in time" in events


# --- the tunnel itself ---------------------------------------------------------------------


class _Server:
    """A KNXnet/IP interface on this computer, in front of a bus that is not there."""

    def __init__(self, busmonitor: bool = True, port: int = 0) -> None:
        xknx = XKNX()
        self.bus = FakeBus(xknx)
        xknx.knxip_interface._interface = self.bus
        self.server = KNXIPTunnellingServer(
            xknx,
            individual_addresses=["1.1.240", "1.1.241"],
            local_ip="127.0.0.1",
            port=port,
            discovery=False,
            tcp=True,
            busmonitor=busmonitor,
        )

    async def start(self) -> _Server:
        await self.bus.connect()
        await self.server.start()
        return self


@pytest.fixture
async def server() -> AsyncIterator[_Server]:
    server = await _Server().start()
    yield server
    await server.server.stop()


def _tunnel(
    server: _Server, tcp: bool = False, **callbacks: Any
) -> BusmonitorConnection:
    callbacks.setdefault("on_frame", lambda _raw: None)
    return BusmonitorConnection("127.0.0.1", server.server.port, tcp=tcp, **callbacks)


@pytest.mark.parametrize("tcp", [False, True])
async def test_the_tunnel_delivers_frames_and_sends_none(
    server: _Server, tcp: bool
) -> None:
    received: list[bytes] = []
    tunnel = _tunnel(server, tcp, on_frame=received.append)
    assert not tunnel.connected
    await tunnel.connect()
    assert tunnel.connected and str(tunnel.individual_address) == "1.1.240"
    server.bus.receive(_FRAME)
    await until(lambda: received == [_FRAME])
    with pytest.raises(CommunicationError):
        await cast(Any, tunnel)._tunnel.send_cemi(cast(Any, None))
    await tunnel.disconnect()
    assert not tunnel.connected and server.server.tunnels == []
    await tunnel.disconnect()  # nothing left to close


@pytest.mark.parametrize("nat", [False, True])
async def test_through_nat_the_interface_answers_to_where_the_request_came_from(
    server: _Server, nat: bool
) -> None:
    received: list[bytes] = []
    tunnel = _tunnel(server, on_frame=received.append, route_back=nat)
    await tunnel.connect()
    assert cast(Any, tunnel)._tunnel.local_hpai.route_back is nat
    server.bus.receive(_FRAME)
    await until(lambda: received == [_FRAME])
    await tunnel.disconnect()


async def test_the_tunnel_is_refused_by_a_used_interface(server: _Server) -> None:
    first, second = _tunnel(server), _tunnel(server)
    await first.connect()
    try:
        with pytest.raises(RequestResponseError) as refused:
            await second.connect()
        assert rejection_reason(refused.value.error_code) == "busy"
        assert not second.connected
    finally:
        await first.disconnect()


async def test_the_tunnel_is_refused_without_a_bus_monitor() -> None:
    server = await _Server(busmonitor=False).start()
    try:
        with pytest.raises(RequestResponseError) as refused:
            await _tunnel(server).connect()
        assert rejection_reason(refused.value.error_code) == "unsupported"
    finally:
        await server.server.stop()


@pytest.mark.parametrize("comes_back", [False, True])
async def test_the_tunnel_is_lost(comes_back: bool) -> None:
    server = await _Server().start()
    port = server.server.port
    states: list[bool] = []
    tunnel = _tunnel(server, on_state=states.append)
    await tunnel.connect()
    inner = cast(Any, tunnel)._tunnel
    inner.auto_reconnect_wait = 0.02
    await server.server.stop()
    await until(lambda: False in states)
    if comes_back:
        server = await _Server(port=port).start()
        await until(lambda: states[-1])
    heard = len(states)
    await tunnel.disconnect()
    # It no longer tries to connect, and nobody hears of the end the user asked for.
    await until(lambda: inner._reconnect_task is None)
    assert len(states) == heard
    if comes_back:
        assert server.server.tunnels == []
        await server.server.stop()
