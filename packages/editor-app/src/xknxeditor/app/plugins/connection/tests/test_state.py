"""One connection attempt can have several waiting MCP clients."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState


@pytest.mark.parametrize(
    "outcome",
    [ConnectionState.CONNECTED, ConnectionState.ERROR, ConnectionState.DISCONNECTING],
)
def test_all_waiters_see_the_end_of_an_attempt(outcome: ConnectionState) -> None:
    service = ConnectionService()
    service.state = ConnectionState.CONNECTING
    assert service.wait_for_connect(0) == ConnectionState.CONNECTING
    ready = Barrier(3, timeout=60)

    def wait() -> ConnectionState:
        ready.wait()
        # Longer than the test waits: a waiter told of the end answers before.
        return service.wait_for_connect(120)

    with ThreadPoolExecutor(max_workers=2) as pool:
        clients = [pool.submit(wait) for _ in range(2)]
        ready.wait()
        service.state = outcome
        for client in clients:
            assert client.result(timeout=60) == outcome
    assert service.wait_for_connect(0) == outcome
