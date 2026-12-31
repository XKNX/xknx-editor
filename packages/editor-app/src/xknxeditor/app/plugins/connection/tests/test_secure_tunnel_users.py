"""A KNX IP Secure interface that refuses the project's tunnel user: the other users are tried."""

from __future__ import annotations

import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest
from xknx.exceptions import CommunicationError, IPSecureError, RequestResponseError
from xknx.io.connection import ConnectionType
from xknx.knxip.error_code import ErrorCode
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.service import (
    ConnectionService,
    ConnectionState,
    SecureTunnel,
)

# user 2 -> tunnel 1.1.251, 3 -> 1.1.254, 4 -> 1.1.253 (the project's mapping)
_TUNNELS = [
    SecureTunnel(2, "1.1.251", "p2", "auth"),
    SecureTunnel(3, "1.1.254", "p3", "auth"),
    SecureTunnel(4, "1.1.253", "p4", "auth"),
    SecureTunnel(5, "1.1.252", "p5", "auth"),
]


class _Interface:
    """Stands for the threaded interface: accepts only the users in ``accepted``."""

    created: ClassVar[list[Any]] = []
    accepted: ClassVar[set[int]] = set()
    cause: ClassVar[Any] = staticmethod(
        lambda: RequestResponseError(
            "refused", error_code=ErrorCode.E_NO_MORE_CONNECTIONS
        )
    )

    def __init__(self, *, connection_config: Any, **_: Any) -> None:
        self.config = connection_config
        self.stopped = False
        _Interface.created.append(self)

    async def start(self) -> None:
        secure = self.config.secure_config
        refused = (
            secure.user_id not in _Interface.accepted
            if secure is not None
            else not _Interface.accepted
        )
        if refused:
            # As xknx raises it: the cause tells a refused Connect request from the rest.
            raise CommunicationError(
                "Tunnel connection could not be established"
            ) from _Interface.cause()

    async def stop(self) -> None:
        self.stopped = True

    def usb_info(self) -> None:
        return None

    async def read_max_apdu_length(self) -> int | None:
        return None


class _Log:
    def __init__(self) -> None:
        self.infos: list[tuple[str, dict[str, Any]]] = []
        self.warnings: list[str] = []

    def info(self, message: str, **fields: Any) -> None:
        self.infos.append((message, fields))

    def warning(self, message: str, **_fields: Any) -> None:
        self.warnings.append(message)

    def debug(self, *a: Any, **k: Any) -> None:
        pass


def _gateway(secure: bool) -> Any:
    return SimpleNamespace(
        name="MDT",
        individual_address=IndividualAddress("1.1.1"),
        tunnelling_requires_secure=secure,
        routing_requires_secure=False,
        tunnelling_slots={},
        supports_tunnelling=True,
        supports_tunnelling_tcp=True,
        supports_routing=False,
        supports_secure=True,
        core_version=1,
    )


async def _inline(fn: Any) -> Any:
    return fn()


def _plugin(monkeypatch: pytest.MonkeyPatch, *, secure: bool = True) -> Any:
    _Interface.created = []
    monkeypatch.setattr(session_module, "ObservableKNXIPInterfaceThreaded", _Interface)
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    service.set_logger(cast(Any, _Log()))
    gateway = _gateway(secure)
    api = SimpleNamespace(
        log=_Log(),
        connection=service,
        project=SimpleNamespace(
            is_open=False,
            generation=0,
            data_secure_stamp=lambda: (0,),
            reading=lambda: contextlib.nullcontext(True),
        ),
    )
    plugin = cast(Any, session_module.ConnectionSession(cast(Any, api)))
    plugin._selected_gateway = gateway
    plugin._controller_ip = "192.0.2.1"
    plugin._session = 1
    plugin._log = _Log()
    plugin._state = ConnectionState.CONNECTING
    plugin._link_info = lambda: None
    plugin._on_main_thread = _inline

    async def description() -> Any:
        return gateway

    async def nothing() -> None:
        return None

    plugin._gateway_description = description
    plugin._start_ip_server = nothing
    plugin._report_failure = lambda error, startup: setattr(plugin, "_failure", error)
    return plugin


def _connect(plugin: Any) -> None:
    api = plugin._api.connection
    api.set_connection = lambda *a: None
    api.dispatch_connected = lambda: None
    api.data_secure = lambda *a: None
    api.dispatch_raw_cemi = lambda *a: None
    api.dispatch_sent_cemi = lambda *a: None
    asyncio.run(plugin._connect_async())


def _users() -> list[int]:
    return [i.config.secure_config.user_id for i in _Interface.created]


def test_the_next_user_is_tried_when_the_interface_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _plugin(monkeypatch)
    _Interface.accepted = {3}
    _connect(plugin)
    assert not hasattr(plugin, "_failure")
    assert plugin._state is ConnectionState.CONNECTED
    assert _users() == [2, 3]
    assert [i.stopped for i in _Interface.created] == [True, False]
    # the requested address and the authentication code are kept
    assert plugin._config is _Interface.created[1].config
    assert plugin._config.individual_address == IndividualAddress("1.1.251")
    assert plugin._config.secure_config.device_authentication_password == "auth"
    assert plugin._config.secure_config.user_password == "p3"
    assert plugin._tunnel_users == {("1.1.1", "1.1.251"): 3}
    assert any(
        message.startswith("the interface took another tunnel user")
        and fields["user"] == 3
        and fields["project_user"] == 2
        for message, fields in plugin._log.infos
    )


@pytest.mark.parametrize("code", ["auth", None])
def test_a_missing_authentication_code_is_told_once(
    monkeypatch: pytest.MonkeyPatch, code: str | None
) -> None:
    plugin = _plugin(monkeypatch)
    plugin._api.connection.project_tunnels = lambda host: [
        replace(tunnel, authentication=code) for tunnel in _TUNNELS
    ]
    _Interface.accepted = {2}
    for _ in range(2):
        _connect(plugin)
        assert plugin._state is ConnectionState.CONNECTED
    told = [w for w in plugin._log.warnings if "authentication code" in w]
    assert len(told) == (0 if code else 1)


def test_every_user_refused_reports_the_first_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _plugin(monkeypatch)
    _Interface.accepted = set()
    _connect(plugin)
    assert _users() == [2, 3, 4, 5]
    assert plugin._state is ConnectionState.ERROR
    assert plugin._failure is not None
    assert isinstance(plugin._failure, CommunicationError)
    assert plugin._tunnel_users == {}
    assert plugin._interface is None


def test_the_remembered_user_is_the_one_of_the_next_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _plugin(monkeypatch)
    _Interface.accepted = {3}
    _connect(plugin)
    config = plugin._connection_config(plugin._selected_gateway)
    assert config.individual_address == IndividualAddress("1.1.251")
    assert config.secure_config.user_id == 3
    assert config.secure_config.user_password == "p3"
    # so the check for another connection finds nothing to change
    assert session_module._config_key(config) == session_module._config_key(  # pyright: ignore[reportPrivateUsage]
        plugin._config
    )
    # a user without credentials any more is ignored
    plugin._tunnel_users = {("1.1.1", "1.1.251"): 9}
    assert (
        plugin._connection_config(plugin._selected_gateway).secure_config.user_id == 2
    )


@pytest.mark.parametrize(
    "cause",
    [
        lambda: OSError("unreachable"),
        lambda: IPSecureError("authentication failed"),
        lambda: None,
        lambda: RequestResponseError("no answer"),
    ],
    ids=["unreachable", "wrong password", "no cause", "timeout"],
)
def test_only_a_refused_connect_tries_the_other_users(
    monkeypatch: pytest.MonkeyPatch, cause: Any
) -> None:
    """An interface that cannot be reached or a wrong password fails for every user alike:
    no other user is tried."""
    plugin = _plugin(monkeypatch)
    _Interface.accepted = {3}
    monkeypatch.setattr(_Interface, "cause", staticmethod(cause))
    _connect(plugin)
    assert _users() == [2]
    assert plugin._state is ConnectionState.ERROR
    assert plugin._tunnel_users == {}


def test_a_plain_connection_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(monkeypatch, secure=False)
    _Interface.accepted = set()
    _connect(plugin)
    assert len(_Interface.created) == 1
    assert plugin._state is ConnectionState.ERROR


@pytest.mark.parametrize("accepted", [True, False])
def test_waiter_sees_the_interface_address_or_failure(
    monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    plugin = _plugin(monkeypatch)
    plugin._error_message = None
    _Interface.accepted = {2} if accepted else set()
    service: ConnectionService = plugin._api.connection
    state: Any = ConnectionService.state

    def snapshot() -> tuple[ConnectionState, str | None, str | None]:
        result = service.wait_for_connect(5)
        return result, service.interface_address, plugin._error_message

    def publish(service: ConnectionService, value: ConnectionState) -> None:
        state.fset(service, value)
        # Let the waiter read the result immediately, before the next line of startup.
        waiter.result(timeout=60)

    with ThreadPoolExecutor(1) as pool:
        waiter = pool.submit(snapshot)
        monkeypatch.setattr(ConnectionService, "state", state.setter(publish))
        _connect(plugin)
    if accepted:
        assert waiter.result() == (ConnectionState.CONNECTED, "1.1.1", None)
    else:
        assert waiter.result() == (
            ConnectionState.ERROR,
            None,
            S.CONNECT_NO_FREE_TUNNEL,
        )


@pytest.mark.parametrize("fails", [True, False])
def test_disconnect_during_server_start_wins(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    plugin = _plugin(monkeypatch)
    _Interface.accepted = {2}
    plugin._operation_open = False
    plugin._run_async = lambda coro: coro.close()

    async def disconnect() -> None:
        assert plugin.state == ConnectionState.CONNECTING
        plugin.disconnect()
        if fails:
            raise ConnectionError("server start interrupted")

    plugin._start_ip_server = disconnect
    _connect(plugin)
    assert plugin.state == ConnectionState.DISCONNECTING


@pytest.mark.parametrize("accepted", [True, False])
def test_switching_the_type_ends_only_with_the_new_connection(
    monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    """The old connection is closed first: who waits for the new one must not take that for the
    result."""
    plugin = _plugin(monkeypatch, secure=False)
    _Interface.accepted = {2}
    _connect(plugin)
    _Interface.accepted = {2} if accepted else set()
    started: list[Any] = []
    plugin._run_async = started.append
    plugin._busmonitor_blocks = lambda _action: False
    plugin._ip_server = _Interface(connection_config=None)
    plugin._ip_after_usb = False
    plugin._error_message = None
    plugin._api.connection.dispatch_link_state = lambda _up: None
    plugin._api.connection.dispatch_disconnected = lambda: None
    state: Any = ConnectionService.state
    states: list[ConnectionState] = []

    def publish(service: ConnectionService, value: ConnectionState) -> None:
        states.append(value)
        state.fset(service, value)

    monkeypatch.setattr(ConnectionService, "state", state.setter(publish))
    plugin.switch_connection_type(ConnectionType.TUNNELING_TCP)
    asyncio.run(started.pop())
    assert _Interface.created[0].stopped
    *before, result = states
    assert set(before) == {ConnectionState.CONNECTING}
    assert result is (ConnectionState.CONNECTED if accepted else ConnectionState.ERROR)
