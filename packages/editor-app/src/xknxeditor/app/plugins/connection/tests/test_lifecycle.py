"""The editor's connection and its KNX thread, without a window or a gateway."""

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
from threading import Event
from unittest.mock import MagicMock

import pytest
from xknx.exceptions import CommunicationError

from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.tests.simulated_network import _Network
from xknxeditor.app.plugins.connection.tests.simulated_network import network as network
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)

# pyright: reportPrivateUsage=false

_IP = "192.0.2.10"
_WAIT = 60


@pytest.fixture
def session(network: _Network) -> Iterator[ConnectionSession]:
    api = MagicMock()
    api.connection = ConnectionService()
    api.connection.set_logger(api.log)
    api.main_thread = api.operations = None
    api.project.is_open = False
    session = ConnectionSession(api)
    session.bind_service()
    session.controller.configure(_IP, "", routing=False)
    yield session
    session.shutdown()
    thread, loop = session._async_thread, session._async_loop
    if thread and loop:
        thread.join(_WAIT)
        assert not thread.is_alive()
        loop.close()


def test_two_callers_share_one_attempt(
    session: ConnectionSession, network: _Network
) -> None:
    service = session.api.connection
    network.apdu_gate.clear()
    second = Event()

    def connect(started: Event | None = None) -> ConnectionState:
        session.controller.connect()
        if started:
            started.set()
        return service.wait_for_connect(_WAIT)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(connect)
        assert network.reading_apdu.wait(_WAIT)
        other = pool.submit(connect, second)
        assert second.wait(_WAIT)
        assert not first.done() and not other.done()
        loop = session._async_loop
        assert loop is not None
        loop.call_soon_threadsafe(network.apdu_gate.set)
        assert first.result(_WAIT) == other.result(_WAIT) == ConnectionState.CONNECTED
    assert network.starting == [_IP]
    assert network.most_open == 1
    assert service.xknx is network.links[0].xknx


def test_retry_after_failure(session: ConnectionSession, network: _Network) -> None:
    service = session.api.connection
    network.fail(_IP, CommunicationError("Gateway unavailable"))
    session.controller.connect()
    assert service.wait_for_connect(_WAIT) == ConnectionState.ERROR
    assert session.controller.connect_error
    assert service.xknx is None
    assert not network.open

    network.steps.clear()
    session.controller.retry()
    assert service.wait_for_connect(_WAIT) == ConnectionState.CONNECTED
    assert session.controller.connect_error is None
    assert network.starting == [_IP, _IP]
    assert network.open == [_IP]


@pytest.mark.parametrize("connecting", [True, False], ids=["connecting", "connected"])
def test_shutdown(
    session: ConnectionSession, network: _Network, connecting: bool
) -> None:
    if connecting:
        network.apdu_gate.clear()
    session.controller.connect()
    assert network.reading_apdu.wait(_WAIT)
    if connecting:
        assert session.state == ConnectionState.CONNECTING
    else:
        assert (
            session.api.connection.wait_for_connect(_WAIT) == ConnectionState.CONNECTED
        )
    assert network.open == [_IP]
    loop, thread = session._async_loop, session._async_thread
    assert loop and thread
    session.shutdown()
    thread.join(_WAIT)
    assert not thread.is_alive()
    assert not asyncio.all_tasks(loop)
    assert not network.open
    assert session.api.connection.xknx is None
    assert session.state == ConnectionState.DISCONNECTED


def test_disconnect_during_queued_send(
    session: ConnectionSession, network: _Network
) -> None:
    service = session.api.connection
    disconnected = Event()
    service.add_disconnected_listener(disconnected.set)
    frame = bytes.fromhex("11 00 bc e0 00 00 00 12 01 00 00")
    completions: SimpleQueue[Callable[[], None]] = SimpleQueue()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _: service.send_cemi(frame),
        submit=completions.put,
    )
    session.controller.connect()
    assert service.wait_for_connect(_WAIT) == ConnectionState.CONNECTED
    network.hold_send = True
    failed = QueueItem(1, "1.1.1", "Send", None)
    queue.enqueue(failed)
    assert network.sending.wait(_WAIT)
    session.controller.disconnect(interrupt=True)
    assert disconnected.wait(_WAIT)
    completions.get(timeout=_WAIT)()
    assert failed.state == OperationState.FAILED
    assert failed.message == "Interface closed during send"

    network.hold_send = False
    session.controller.connect()
    assert service.wait_for_connect(_WAIT) == ConnectionState.CONNECTED
    next_send = QueueItem(1, "1.1.1", "Send", None)
    queue.enqueue(next_send)
    completions.get(timeout=_WAIT)()
    assert next_send.state == OperationState.FINISHED
    assert queue.current is None
