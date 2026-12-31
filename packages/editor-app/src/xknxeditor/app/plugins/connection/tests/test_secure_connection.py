"""The editor's own connection with KNX IP Secure and KNX Data Secure."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from xknx.cemi.cemi_frame import CEMILData
from xknx.dpt import DPTBinary
from xknx.exceptions import DataSecureError
from xknx.io.connection import ConnectionType
from xknx.knxip.dib import TunnelingSlotStatus
from xknx.telegram import GroupAddress, IndividualAddress
from xknx.telegram.apci import GroupValueRead, GroupValueWrite, SecureAPDU
from xknx.telegram.tpci import TDataGroup

from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.group_security import ConnectionDataSecure
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.secured import (
    UnsecuredConnectionError,
    routing_key,
)
from xknxeditor.app.plugins.connection.service import ConnectionService, SecureTunnel
from xknxeditor.app.plugins.connection.session import (
    ConnectionSession,
    MissingCredentialsError,
)
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.plugins.keyring.service import KeyringIpSecrets

_TUNNELS = [
    SecureTunnel(2, "1.1.250", "one", "auth"),
    SecureTunnel(3, "1.1.251", "two", "auth"),
]


def test_a_free_tunnel_of_the_project_first() -> None:
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS if host == "1.1.10" else []
    assert service.secure_tunnel("1.1.10") == _TUNNELS[0]
    assert service.secure_tunnel("1.1.10", ["1.1.251"]) == _TUNNELS[1]
    assert service.secure_tunnel("1.1.11") is None


def test_the_keyring_fills_in() -> None:
    service = ConnectionService()
    service.project_tunnels = lambda host: []
    service.keyring = cast(
        Any,
        SimpleNamespace(
            ip_secrets=lambda host: KeyringIpSecrets(
                "auth", "mgmt", [(4, "1.1.252", "ring")]
            )
        ),
    )
    assert service.secure_tunnel("1.1.10") == SecureTunnel(4, "1.1.252", "ring", "auth")


def test_the_keyring_has_the_authentication_code_the_project_lacks() -> None:
    service = ConnectionService()
    code: list[str | None] = [None]
    service.project_tunnels = lambda host: [
        replace(tunnel, authentication=code[0]) for tunnel in _TUNNELS
    ]
    secrets = KeyringIpSecrets("ring-auth", None, [(4, "1.1.252", "ring")])
    service.keyring = cast(
        Any,
        SimpleNamespace(ip_secrets=lambda host: secrets if host == "1.1.10" else None),
    )
    # The passwords stay the project's.
    assert service.secure_tunnels("1.1.10") == [
        replace(tunnel, authentication="ring-auth") for tunnel in _TUNNELS
    ]
    assert service.secure_tunnels("1.1.11") == [
        replace(tunnel, authentication=None) for tunnel in _TUNNELS
    ]
    code[0] = "auth"
    assert service.secure_tunnels("1.1.10") == _TUNNELS


def test_data_secure_from_the_project() -> None:
    service = ConnectionService()
    asked: list[int | None] = []

    def tables(local: int | None, rf: int | None) -> Any:
        asked.append(local)
        return {0x0801: bytes(16)}, {0x1105: 41}, {0x0801}

    service.project_data_secure = tables
    data_secure = service.data_secure(0x11FF)
    assert isinstance(data_secure, ConnectionDataSecure)
    assert asked == [0x11FF]
    assert service.secure_group_keys() == {0x0801: bytes(16)}
    assert data_secure.sent_secured == {GroupAddress("1/0/1")}
    service.project_data_secure = lambda local, rf: None
    assert service.data_secure() is None
    assert service.secure_group_keys() == {}


def _write(destination: str, source: str = "1.2.5") -> CEMILData:
    return CEMILData(
        src_addr=IndividualAddress(source),
        dst_addr=GroupAddress(destination),
        tpci=TDataGroup(),
        payload=GroupValueWrite(DPTBinary(1)),
    )


def _data_secure(
    senders: dict[IndividualAddress, int], *, via_device: bool = True
) -> ConnectionDataSecure:
    return ConnectionDataSecure(
        group_key_table={
            GroupAddress("1/0/1"): bytes(16),
            GroupAddress("1/0/2"): bytes(16),
        },
        individual_address_table=senders,
        sent_secured={GroupAddress("1/0/1")},
        via_device=via_device,
    )


def test_plain_telegrams_are_always_taken() -> None:
    data_secure = _data_secure({})
    # Also for a group address with a key, secured somewhere or not.
    for destination in ("1/0/1", "1/0/2", "1/0/3"):
        frame = _write(destination)
        assert data_secure.received_cemi(frame) is frame


def test_the_connection_secures_group_telegrams_only_without_a_project() -> None:
    # With the project, a device sends them secured: the connection sends them as they are.
    frame = _write("1/0/1")
    assert _data_secure({}).outgoing_cemi(frame) is frame
    # With a keyring only, the connection secures the ones it sends secured.
    sender = _data_secure({}, via_device=False)
    assert isinstance(sender.outgoing_cemi(_write("1/0/1")).payload, SecureAPDU)
    plain = _write("1/0/2")
    assert sender.outgoing_cemi(plain) is plain
    # Without a choice, secured on every group address with a key.
    every = ConnectionDataSecure(
        group_key_table={GroupAddress("1/0/2"): bytes(16)}, individual_address_table={}
    )
    assert every.sent_secured == {GroupAddress("1/0/2")}


def test_secured_telegrams_decrypted_also_from_unknown_senders() -> None:
    sender = _data_secure({}, via_device=False)
    secured = sender.outgoing_cemi(_write("1/0/1", "1.1.20"))
    # A receiver that doesn't know the sender yet takes it and counts from its number on.
    receiver = _data_secure({})
    decrypted = receiver.received_cemi(secured)
    assert isinstance(decrypted.payload, GroupValueWrite)
    with pytest.raises(DataSecureError, match="Sequence number too low"):
        receiver.received_cemi(secured)
    # A known sender must exceed its last valid Sequence Number.
    known = _data_secure({IndividualAddress("1.1.20"): 1 << 40})
    with pytest.raises(DataSecureError, match="Sequence number too low"):
        known.received_cemi(secured)


def test_the_keyring_alone_sends_secured_on_all_its_keys() -> None:
    service = ConnectionService()
    service.project_data_secure = lambda local, rf: None
    service.keyring = cast(
        Any,
        SimpleNamespace(data_secure_tables=lambda: ({0x0801: bytes(16)}, {})),
    )
    data_secure = service.data_secure()
    assert isinstance(data_secure, ConnectionDataSecure)
    assert data_secure.sent_secured == {GroupAddress("1/0/1")}
    service.keyring = cast(Any, SimpleNamespace(data_secure_tables=lambda: None))
    assert service.data_secure() is None


def _plugin(gateway: Any, *, routing: bool = False, **connection: Any) -> Any:
    plugin = cast(Any, object.__new__(ConnectionSession))
    plugin._usb_target = None
    plugin._usb_addresses = {}
    plugin._usb_info = None
    plugin._usb_devices = []
    plugin._connection_type = (
        ConnectionType.ROUTING if routing else ConnectionType.TUNNELING
    )
    plugin._selected_gateway = gateway
    plugin._controller_ip = "192.0.2.1"
    plugin._multicast_group = "224.0.23.12"
    plugin._api = SimpleNamespace(
        connection=SimpleNamespace(
            busmonitor_active=False,
            log_and_tell=lambda log, event, _text, **fields: log(event, **fields),
            **connection,
        ),
        project=SimpleNamespace(is_open=False, loading=False),
    )
    plugin._credentials_error = None
    plugin._tunnel_users = {}
    return plugin


def _gateway(**fields: Any) -> Any:
    values: dict[str, Any] = {
        "individual_address": IndividualAddress("1.1.10"),
        "tunnelling_requires_secure": False,
        "routing_requires_secure": False,
        "tunnelling_slots": {},
    }
    return SimpleNamespace(**(values | fields))


@pytest.mark.parametrize("authorized", [True, False])
def test_a_secure_tunnel_when_the_interface_requires_it(authorized: bool) -> None:
    gateway = _gateway(
        tunnelling_requires_secure=True,
        tunnelling_slots={
            IndividualAddress("1.1.250"): TunnelingSlotStatus(True, authorized, False),
            IndividualAddress("1.1.251"): TunnelingSlotStatus(True, authorized, True),
        },
    )
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    plugin = _plugin(gateway, secure_tunnel=service.secure_tunnel)
    config = ConnectionSession._connection_config(plugin, plugin._selected_gateway)  # pyright: ignore[reportPrivateUsage]
    assert config.connection_type is ConnectionType.TUNNELING_TCP_SECURE
    assert config.individual_address == IndividualAddress("1.1.251")
    assert config.secure_config is not None
    assert (config.secure_config.user_id, config.secure_config.user_password) == (
        3,
        "two",
    )


def test_plain_tunnel_and_secure_routing() -> None:
    plugin = _plugin(_gateway(), secure_tunnel=lambda *a: None)
    config = ConnectionSession._connection_config(plugin, plugin._selected_gateway)  # pyright: ignore[reportPrivateUsage]
    assert config.connection_type is ConnectionType.TUNNELING
    plugin = _plugin(
        _gateway(routing_requires_secure=True),
        routing=True,
        secure_backbone=lambda: (bytes(range(16)), 1500),
    )
    config = ConnectionSession._connection_config(plugin, plugin._selected_gateway)  # pyright: ignore[reportPrivateUsage]
    assert config.connection_type is ConnectionType.ROUTING_SECURE
    assert config.secure_config is not None
    assert config.secure_config.backbone_key == bytes(range(16))
    assert config.secure_config.latency_ms == 1500


def _reopening(plugin: Any, description: Any, *, link_up: bool = True) -> list[bool]:
    """Run the reopen check of ``plugin`` against ``description``; the reopens it starts."""
    reopened: list[bool] = []

    async def gateway_description() -> Any:
        return description

    async def reopen(session: int, retry: bool = True) -> None:
        reopened.append(retry)

    plugin._session = 1
    plugin._link_up = link_up
    plugin._gateway_description = gateway_description
    plugin._reopen = reopen
    plugin._log = SimpleNamespace(info=lambda *a, **k: None)  # pyright: ignore[reportUnknownLambdaType]
    config = ConnectionSession._connection_config  # pyright: ignore[reportPrivateUsage]
    plugin._config = config(plugin, plugin._selected_gateway)
    assert asyncio.run(ConnectionSession._reopen_if_changed(plugin, 1))  # pyright: ignore[reportPrivateUsage]
    return reopened


def test_reopened_when_the_interface_now_requires_secure_tunnelling() -> None:
    secured = _gateway(tunnelling_requires_secure=True)
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    plugin = _plugin(_gateway(), secure_tunnel=service.secure_tunnel)
    assert _reopening(plugin, _gateway()) == []
    plugin = _plugin(_gateway(), secure_tunnel=service.secure_tunnel)
    assert _reopening(plugin, secured) == [True]
    # Without credentials it is tried once, to show why it fails.
    plugin = _plugin(_gateway(), secure_tunnel=lambda *a: None)
    assert _reopening(plugin, secured) == [False]


def _secured_plugin(**connection: Any) -> Any:
    """A plugin connected with KNX IP Secure to an interface that requires it."""
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    plugin = _plugin(
        _gateway(tunnelling_requires_secure=True),
        secure_tunnel=service.secure_tunnel,
        interface_address="1.1.10",
        **connection,
    )
    plugin._config = plugin._connection_config(plugin._selected_gateway)
    plugin._note_secured(plugin._config)
    return plugin


@pytest.mark.parametrize("description", [_gateway(), None])
def test_an_interface_secured_before_is_not_connected_without_it(
    description: Any,
) -> None:
    plugin = _secured_plugin()
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(description)
    # Over either protocol, but another interface at the same address is another one.
    plugin._connection_type = ConnectionType.TUNNELING_TCP
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(description)
    plugin._controller_ip = "192.0.2.1:3700"
    config = plugin._connection_config(description)
    assert config.connection_type is ConnectionType.TUNNELING_TCP


def test_a_lost_secured_connection_goes_on_only_secured() -> None:
    # Shown as failed and tried again, as the interface may be secured again.
    assert _reopening(_secured_plugin(), _gateway(), link_up=False) == [True]
    # A connection whose link is up does not end for a description.
    assert _reopening(_secured_plugin(), _gateway()) == []


def test_not_secured_after_the_own_download_once_the_interface_says_so() -> None:
    secures = {"1.1.10": True}
    plugin = _secured_plugin(tunnels_secured=secures.__getitem__)
    plugin._session = 1
    secured = _gateway(tunnelling_requires_secure=True)

    def downloaded() -> None:
        asyncio.run(plugin._on_main_thread(lambda: plugin._note_downloaded(1)))

    downloaded()
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(_gateway())
    secures["1.1.10"] = False
    downloaded()
    # Not while it restarts, nor when it is still secured.
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(None)
    config = plugin._connection_config(secured)
    assert config.connection_type is ConnectionType.TUNNELING_TCP_SECURE
    assert set(plugin._secured_interfaces.values()) == {True}
    # Another interface is not meant, and a connection secured again ends it.
    plugin._controller_ip = "192.0.2.2"
    plugin._note_secured(plugin._connection_config(secured))
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(_gateway())
    plugin._controller_ip = "192.0.2.1"
    plugin._note_secured(config)
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(_gateway())
    downloaded()
    config = plugin._connection_config(_gateway())
    assert config.connection_type is ConnectionType.TUNNELING
    assert plugin._secured_interfaces == {"192.0.2.2:3671": True}


async def test_a_download_keeps_the_interface_secured_until_it_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0)
    plugin = _secured_plugin(tunnels_secured=lambda address: False)
    plugin._session, plugin._link_up = 1, True
    plugin._log = Mock()
    plugin._reopen = AsyncMock()
    noted: list[dict[str, bool]] = []
    descriptions = [None, _gateway()]

    async def description() -> Any:
        noted.append(dict(plugin._secured_interfaces))
        return descriptions.pop(0)

    plugin._gateway_description = description
    await plugin._reopen_when_answered(1)
    assert noted == [{"192.0.2.1:3671": True}] * 2
    assert plugin._secured_interfaces == {}
    plugin._reopen.assert_awaited_once_with(1, retry=True)


def test_passwords_alone_do_not_require_a_secured_tunnel() -> None:
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    plugin = _plugin(_gateway(), secure_tunnel=service.secure_tunnel)
    for description in (_gateway(), None):
        config = plugin._connection_config(description)
        assert config.connection_type is ConnectionType.TUNNELING


_KEY, _OTHER_KEY = bytes(range(16)), bytes(range(16, 32))


def _routing_plugin(keys: list[bytes], *, switched_on: bool = False) -> Any:
    """A plugin that routes; the project has the first of ``keys``, or none."""
    return _plugin(
        _gateway(),
        routing=True,
        interface_address="1.1.10",
        secure_backbone=lambda: (keys[0], 1500) if keys else None,
        backbone_must_be_secured=lambda: switched_on,
    )


@pytest.mark.parametrize("switched_on", [True, False])
def test_routing_goes_on_without_the_backbone_key_only_when_allowed(
    switched_on: bool,
) -> None:
    keys = [_KEY]
    plugin = _routing_plugin(keys, switched_on=switched_on)

    def refused() -> str:
        with pytest.raises(UnsecuredConnectionError) as error:
            plugin._connection_config(_gateway())
        return error.value.interface

    def allow(interface: str) -> None:
        plugin._secured_interfaces = {**plugin._secured_interfaces, interface: False}

    def assert_not_secured() -> Any:
        config = plugin._connection_config(_gateway())
        assert config.connection_type is ConnectionType.ROUTING
        return config

    if switched_on:
        refused()
    else:
        assert_not_secured()
    plugin._note_secured(plugin._connection_config(None))
    interface = refused()
    assert all(_KEY.hex() not in key for key in plugin._secured_interfaces)
    # Another installation in the group follows a secured one only when that is allowed too.
    keys[0] = _OTHER_KEY
    assert refused() != interface
    allow(interface)
    other = refused()
    keys[0] = _KEY
    assert_not_secured()
    keys[0] = _OTHER_KEY
    allow(other)
    plugin._note_secured(assert_not_secured())
    # From then on the last connection was not secured, which a third one may follow.
    assert plugin.last_secured is False
    keys[0] = bytes(range(32, 48))
    if switched_on:
        refused()
    else:
        assert_not_secured()


def test_routing_secured_before_asks_for_a_missing_key() -> None:
    keys = [_KEY]
    plugin = _routing_plugin(keys)
    plugin._note_secured(plugin._connection_config(None))
    keys.clear()
    for loading, is_open, reason in (
        (False, False, S.CONNECT_SECURE_NO_CREDENTIALS),
        (True, True, S.CONNECT_SECURE_NO_CREDENTIALS),
        # The project of another installation, or it no longer secures the routing.
        (False, True, S.CONNECT_SECURED_BEFORE),
    ):
        plugin._api.project = SimpleNamespace(is_open=is_open, loading=loading)
        with pytest.raises(MissingCredentialsError) as missing:
            plugin._connection_config(_gateway())
        assert missing.value.interface == routing_key("224.0.23.12")
        assert str(missing.value) == reason
    # Allowed without the key, it still counts with it.
    plugin._secured_interfaces = {
        **plugin._secured_interfaces,
        routing_key("224.0.23.12"): False,
    }
    config = plugin._connection_config(_gateway())
    assert config.connection_type is ConnectionType.ROUTING
    keys.append(_KEY)
    with pytest.raises(UnsecuredConnectionError):
        plugin._connection_config(_gateway())


def test_routing_stays_secured_after_the_download_of_one_interface() -> None:
    keys = [_KEY]
    plugin = _routing_plugin(keys)
    plugin._session = 1
    plugin._config = plugin._connection_config(None)
    plugin._note_secured(plugin._config)
    keys.clear()
    plugin._note_downloaded(1)
    with pytest.raises(MissingCredentialsError):
        plugin._connection_config(_gateway())
    assert set(plugin._secured_interfaces.values()) == {True}


def test_what_the_project_and_the_keyring_secure() -> None:
    service = ConnectionService()
    assert service.tunnels_secured("1.1.10")
    assert not service.backbone_must_be_secured()
    service.project_secures_tunnels = lambda address: address != "1.1.10"
    service.project_secures_routing = lambda: True
    assert not service.tunnels_secured("1.1.10")
    assert service.tunnels_secured("1.1.11")
    assert service.backbone_must_be_secured()
    for secrets, secured in (
        (None, False),
        (KeyringIpSecrets(None, None, []), False),
        (KeyringIpSecrets("code", None, []), True),
        (KeyringIpSecrets(None, None, [(2, "1.1.250", "one")]), True),
    ):
        service.keyring = cast(
            Any, SimpleNamespace(ip_secrets=lambda _host, found=secrets: found)
        )
        assert service.tunnels_secured("1.1.10") is secured


def test_a_tcp_connection_is_checked_against_what_the_interface_requires_now() -> None:
    # What was found before the download is out of date, and a configured connection has none.
    service = ConnectionService()
    service.project_tunnels = lambda host: _TUNNELS
    secured = _gateway(tunnelling_requires_secure=True)

    def over_tcp(found: Any) -> Any:
        plugin = _plugin(found, secure_tunnel=service.secure_tunnel)
        plugin._connection_type = ConnectionType.TUNNELING_TCP
        return plugin

    assert _reopening(over_tcp(_gateway()), secured) == [True]
    assert _reopening(over_tcp(None), secured) == [True]
    assert _reopening(over_tcp(secured), secured) == []
    assert _reopening(over_tcp(None), _gateway()) == []


async def test_a_tcp_connection_is_kept_while_the_interface_does_not_answer() -> None:
    plugin = _plugin(_gateway(), secure_tunnel=lambda *a: None)
    plugin._connection_type = ConnectionType.TUNNELING_TCP
    plugin._session, plugin._link_up = 1, True
    plugin._config = ConnectionSession._connection_config(plugin, None)  # pyright: ignore[reportPrivateUsage]
    plugin._gateway_description = AsyncMock(return_value=None)
    plugin._reopen = AsyncMock()
    # not checked: asked again a little later
    assert not await ConnectionSession._reopen_if_changed(plugin, 1)  # pyright: ignore[reportPrivateUsage]
    plugin._reopen.assert_not_awaited()


@pytest.mark.parametrize(
    ("link_up", "slot_usable", "password_changed", "expected_reopens"),
    [
        (True, True, False, []),
        (False, True, False, [True]),
        (True, False, False, [True]),
        (True, True, True, [True]),
    ],
)
def test_reopen_of_an_occupied_secure_tunnel(
    link_up: bool,
    slot_usable: bool,
    password_changed: bool,
    expected_reopens: list[bool],
) -> None:
    first = IndividualAddress("1.1.250")
    second = IndividualAddress("1.1.251")
    original = _gateway(
        tunnelling_requires_secure=True,
        tunnelling_slots={
            first: TunnelingSlotStatus(usable=True, authorized=False, free=True),
            second: TunnelingSlotStatus(usable=True, authorized=False, free=True),
        },
    )
    refreshed = _gateway(
        tunnelling_requires_secure=True,
        tunnelling_slots={
            first: TunnelingSlotStatus(
                usable=slot_usable, authorized=False, free=False
            ),
            second: TunnelingSlotStatus(usable=True, authorized=False, free=True),
        },
    )
    initial_tunnels = iter((_TUNNELS,))
    refreshed_tunnels = (
        [replace(_TUNNELS[0], password="updated"), _TUNNELS[1]]
        if password_changed
        else _TUNNELS
    )
    service = ConnectionService()
    service.project_tunnels = lambda host: next(initial_tunnels, refreshed_tunnels)
    plugin = _plugin(original, secure_tunnel=service.secure_tunnel)

    assert _reopening(plugin, refreshed, link_up=link_up) == expected_reopens


def test_the_interfaces_download_reopens_the_connection() -> None:
    from concurrent.futures import Future

    service = ConnectionService()
    reopened: list[bool] = []
    service.set_reopen_controller(lambda: reopened.append(True))
    done: Future[Any] = Future()
    done.set_result(None)
    service._reopen_after_interface_download(done)  # pyright: ignore[reportPrivateUsage]
    failed: Future[Any] = Future()
    failed.set_exception(RuntimeError("timeout"))
    service._reopen_after_interface_download(failed)  # pyright: ignore[reportPrivateUsage]
    assert reopened == [True]


def test_connected_once_the_credentials_are_there() -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionState

    tunnels: list[SecureTunnel] = []
    plugin = _plugin(
        None, secure_tunnel=lambda host, free: tunnels[0] if tunnels else None
    )
    started: list[object] = []
    plugin._state = ConnectionState.ERROR
    plugin._session = 1
    plugin._awaiting_credentials = _gateway(tunnelling_requires_secure=True)
    plugin._retry_on_credentials = True
    plugin._attempt = plugin._current_attempt()
    plugin._credentials_check_at = 0.0
    plugin._log = SimpleNamespace(info=lambda *a, **k: None)  # pyright: ignore[reportUnknownLambdaType]
    plugin._run_async = lambda coro: (started.append(coro), coro.close())
    plugin._connect_async = lambda: SimpleNamespace(close=lambda: None)
    plugin._connect_with_credentials()
    assert started == []
    tunnels.append(_TUNNELS[0])
    plugin._credentials_check_at = 0.0
    plugin._connect_with_credentials()
    assert len(started) == 1
    assert plugin._state is ConnectionState.CONNECTING


def _waiting(project: Any) -> tuple[Any, list[tuple[str, str]]]:
    """A plugin whose connection failed for missing credentials, logging into the list."""
    from xknxeditor.app.plugins.connection.service import ConnectionState

    logged: list[tuple[str, str]] = []
    plugin = _plugin(None, secure_tunnel=lambda host, free: None)
    plugin._api.project = project
    plugin._state = ConnectionState.ERROR
    plugin._awaiting_credentials = _gateway(tunnelling_requires_secure=True)
    plugin._retry_on_credentials = True
    plugin._attempt = plugin._current_attempt()
    plugin._credentials_check_at = 0.0
    plugin._log = SimpleNamespace(
        info=lambda event, **_: logged.append(("info", event)),
        error=lambda event, **_: logged.append(("error", event)),
    )
    return plugin, logged


def test_missing_credentials_at_startup_wait_for_the_project() -> None:
    from xknxeditor.app.plugins.connection.session import MissingCredentialsError

    # The project given at startup is still opening: no error (a toast) yet.
    project = SimpleNamespace(loading=True, is_open=False)
    plugin, logged = _waiting(project)
    plugin._report_failure(MissingCredentialsError(None), startup=True)
    assert [level for level, _ in logged] == ["info"]
    plugin._connect_with_credentials()
    assert [level for level, _ in logged] == ["info"]
    # It opened without them: now it is an error, once.
    project.loading, project.is_open = False, True
    plugin._credentials_check_at = 0.0
    plugin._connect_with_credentials()
    plugin._credentials_check_at = 0.0
    plugin._connect_with_credentials()
    assert [level for level, _ in logged] == ["info", "error"]


def test_missing_credentials_are_an_error_when_connecting_later() -> None:
    from xknxeditor.app.plugins.connection.session import MissingCredentialsError

    # Connected by the user, or at startup with the project already open.
    for startup, project in (
        (False, SimpleNamespace(loading=True, is_open=False)),
        (True, SimpleNamespace(loading=False, is_open=True)),
    ):
        plugin, logged = _waiting(project)
        plugin._report_failure(MissingCredentialsError(None), startup=startup)
        assert logged == [("error", "connection failed")]


def test_refresh_gives_the_tables_for_the_connections_own_address() -> None:
    service = ConnectionService()
    asked: list[tuple[int | None, int | None]] = []

    def tables(local: int | None, rf: int | None) -> Any:
        asked.append((local, rf))
        return {0x0801: bytes(16)}, {}, set[int]()

    service.project_data_secure = tables
    # Without a connection there is nothing to refresh.
    service.refresh_data_secure()
    assert asked == []
    handler = SimpleNamespace(data_secure=None)
    service._xknx = cast(  # pyright: ignore[reportPrivateUsage]
        Any,
        SimpleNamespace(
            current_address=IndividualAddress("1.2.250"), cemi_handler=handler
        ),
    )
    # Built for an RF interface: refreshed with its domain address again.
    service.data_secure(None, 0x00FA12345678)
    service.refresh_data_secure()
    assert asked == [
        (None, 0x00FA12345678),
        (IndividualAddress("1.2.250").raw, 0x00FA12345678),
    ]
    assert isinstance(handler.data_secure, ConnectionDataSecure)
    assert handler.data_secure.sent_secured == frozenset()


class _Futures:
    """``run_async`` that records the coroutines instead of running them."""

    def __init__(self) -> None:
        self.started: list[Any] = []
        self.error: Exception | None = None

    def __call__(self, coroutine: Any) -> Any:
        self.started.append(coroutine)
        coroutine.close()
        future: Future[Any] = Future()
        if self.error is None:
            future.set_result(None)
        else:
            future.set_exception(self.error)
        return future


class _Log:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def __getattr__(self, level: str) -> Any:
        return lambda event, **kwargs: self.events.append((level, event))


def _routed_service(
    sender: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[ConnectionService, _Futures, list[tuple[Any, ...]], list[bytes]]:
    from xknxeditor.download import group_object_diagnostics

    service = ConnectionService()
    service.set_logger(cast(Any, _Log()))
    service.project_data_secure = lambda local, rf: ({0x0801: bytes(16)}, {}, {0x0801})
    asked: list[tuple[Any, ...]] = []

    def secure_sender(address: int, write: bool) -> Any:
        asked.append((address, write))
        return sender

    service.project_secure_sender = secure_sender
    handler = SimpleNamespace(data_secure=service.data_secure(0x11FF))
    service._xknx = cast(Any, SimpleNamespace(cemi_handler=handler))  # pyright: ignore[reportPrivateUsage]
    commands: list[bytes] = []

    async def send_command(
        xknx: Any, address: Any, security: Any, command: bytes
    ) -> None:
        commands.append(command)

    monkeypatch.setattr(group_object_diagnostics, "send_command", send_command)
    futures = _Futures()
    monkeypatch.setattr(service, "run_async", futures)
    monkeypatch.setattr(
        ConnectionService, "_connected_xknx", property(lambda self: self._xknx)
    )
    monkeypatch.setattr(service, "_security_for", lambda device: None)
    sent: list[bytes] = []
    monkeypatch.setattr(service, "send_cemi", lambda raw: sent.append(raw))
    return service, futures, asked, sent


def test_a_secured_group_telegram_is_sent_by_a_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sender = SimpleNamespace(individual_address="1.1.5", name="Actuator")
    service, futures, asked, sent = _routed_service(sender, monkeypatch)
    assert (
        service.send_group_telegram("1/0/1", GroupValueWrite(DPTBinary(1))) is not None
    )
    assert service.send_group_telegram("1/0/1", GroupValueRead()) is not None
    assert asked == [(0x0801, True), (0x0801, False)]
    assert len(futures.started) == 2 and sent == []
    log = cast(_Log, service._log)  # pyright: ignore[reportPrivateUsage]
    assert log.events[-1] == ("debug", "Secured group telegram sent")
    futures.error = RuntimeError("refused")
    service.send_group_telegram("1/0/1", GroupValueRead())
    assert log.events[-1] == ("error", "Secured group telegram not sent")
    # One the connection sends in the clear goes out itself.
    service.send_group_telegram("1/0/2", GroupValueRead())
    assert len(sent) == 1


@pytest.mark.parametrize("entry", ["1/0/1", "1/0/", "1/"])
@pytest.mark.parametrize("with_sender", [True, False])
def test_no_device_sends_to_a_protected_group_address(
    monkeypatch: pytest.MonkeyPatch, entry: str, with_sender: bool
) -> None:
    """The frame goes to the device then, so the interface cannot tell the group address."""
    sender = SimpleNamespace(individual_address="1.1.5", name="Actuator")
    service, futures, asked, sent = _routed_service(
        sender if with_sender else None, monkeypatch
    )
    told: list[str] = []
    monkeypatch.setattr(service, "tell", told.append)
    set_protected([entry])
    try:
        # As Write Value and Read Value in the group addresses and group objects.
        write, read = GroupValueWrite(DPTBinary(1)), GroupValueRead()
        assert service.send_group_value("1/0/1", write) is None
        assert service.send_group_value("1/0/1", read) is None
        assert futures.started == [] and sent == [] and asked == []
        assert told == [S.SEND_PROTECTED] * 2
    finally:
        set_protected([])
    if with_sender:
        assert service.send_group_value("1/0/1", write) is not None


def test_nothing_is_sent_without_a_device_to_send_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, futures, _asked, sent = _routed_service(None, monkeypatch)
    log = cast(_Log, service._log)  # pyright: ignore[reportPrivateUsage]
    assert service.send_group_telegram("1/0/1", GroupValueWrite(DPTBinary(1))) is None
    assert service.send_group_telegram("1/0/1", GroupValueRead()) is None
    assert log.events == [
        (
            "error",
            "No suitable device available for sending this secure group value write",
        ),
        (
            "error",
            "No suitable device available for sending this secure group value read",
        ),
    ]
    assert futures.started == [] and sent == []


def test_the_refusal_without_a_device_to_send_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _futures, _asked, _sent = _routed_service(None, monkeypatch)
    assert service.secure_sender_refusal("1/0/1", write=False) == (
        "No suitable device available for sending this secure group value read"
    )
    # Sent in the clear: nothing in the way.
    assert service.secure_sender_refusal("1/0/2", write=True) == ""
    sender = SimpleNamespace(individual_address="1.1.5")
    service, *_rest = _routed_service(sender, monkeypatch)
    assert service.secure_sender_refusal("1/0/1", write=True) == ""
