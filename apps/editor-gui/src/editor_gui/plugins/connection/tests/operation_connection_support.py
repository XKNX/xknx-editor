from __future__ import annotations

from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any, cast

from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.session import ConnectionSession


class _Connector:
    """An OperationConnector whose connection the test opens."""

    def __init__(self) -> None:
        self.opening: Future[None] = Future()
        self.users = 0
        self.asked = 0
        self.opened = False

    def open(self) -> Future[None]:
        self.asked += 1
        self.users += 1
        return self.opening

    def release(self) -> None:
        self.users -= 1

    def opened_for_operations(self) -> bool:
        return self.opened

    def submit(self, fn: Callable[[], None]) -> None:
        fn()


def _service() -> tuple[ConnectionService, _Connector]:
    service = ConnectionService()
    service.set_logger(cast(Any, SimpleNamespace(error=lambda *_a, **_k: None)))
    connector = _Connector()
    service.operation_connector = connector
    return service, connector


def _plugin(bus: tuple[str, str] | None) -> Any:
    api = SimpleNamespace(
        project=SimpleNamespace(
            is_open=True,
            backbone_bus_connection=lambda: bus,
            reading=lambda: nullcontext(True),
        ),
        connection=ConnectionService(),
        log=None,
        notify=None,
        tell_refused=lambda _text: None,
        main_thread=None,
    )
    plugin = cast(Any, ConnectionSession(cast(Any, api)))
    plugin.bind_service()
    plugin.window = ConnectionPlugin(plugin)
    plugin._log = SimpleNamespace(
        info=lambda *_a, **_k: None, error=lambda *_a, **_k: None
    )
    plugin._controller_ip = "10.0.0.1"
    plugin._connection_type = ConnectionType.ROUTING
    plugin.started = []

    def run_async(coro: Coroutine[Any, Any, None]) -> None:
        plugin.started.append(coro.cr_code.co_name)
        coro.close()

    plugin._run_async = run_async
    plugin.scan = lambda: None
    return plugin
