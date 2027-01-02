"""An online operation that finds no open connection connects through the backbone's Bus
Connection, runs, and closes it again; when there is none, or it is not available, the user
selects a connection ("Select Connection"), or cancels the operation."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.plugin import (
    ConnectionState,
    join_endpoint,
    split_endpoint,
    tunnel_host,
)
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.connection.tests.operation_connection_support import (
    _plugin,
    _service,
)
from editor_gui.plugins.project.tests._clicks import Clicks
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import (
    ConnectionService,
    OperationNotStarted,
)

_BUS = 'Type=IpTunneling;HostAddress=192.168.16.88;ProtocolType=Udp;Name="IP-Interface"'
_DEVICE = cast(Any, SimpleNamespace(individual_address="1.1.5", name="Dimmer"))


def test_the_operation_runs_once_connected_and_releases_the_connection() -> None:
    service, connector = _service()
    operation: Future[Any] = Future()
    started: list[int] = []

    def start() -> Future[Any]:
        started.append(1)
        return operation

    result = service.connect_for_operation("program_device", start)
    assert result is not None and not result.done() and started == []
    assert connector.users == 1
    connector.opening.set_result(None)
    assert started == [1] and connector.users == 1
    operation.set_result("done")
    assert result.result() == "done" and connector.users == 0


def test_a_canceled_selection_cancels_the_operation() -> None:
    service, connector = _service()
    result = service.connect_for_operation("program_device", lambda: None)
    assert result is not None
    connector.opening.cancel()
    with pytest.raises(CancelledError):
        result.result()
    assert connector.users == 0


def test_an_operation_that_does_not_start_or_fails() -> None:
    service, connector = _service()
    result = service.connect_for_operation("program_device", lambda: None)
    assert result is not None
    connector.opening.set_result(None)
    with pytest.raises(OperationNotStarted):
        result.result()
    service, connector = _service()
    failing: Future[Any] = Future()
    result = service.connect_for_operation("device_info", lambda: failing)
    assert result is not None
    connector.opening.set_result(None)
    failing.set_exception(ValueError("no answer"))
    with pytest.raises(ValueError, match="no answer"):
        result.result()
    assert connector.users == 0
    # A connection that could not be opened.
    service, connector = _service()
    result = service.connect_for_operation("device_info", lambda: failing)
    assert result is not None
    connector.opening.set_exception(ConnectionError("unreachable"))
    with pytest.raises(ConnectionError):
        result.result()


def test_cancel_stops_the_wait_for_the_connection_or_the_operation() -> None:
    service, connector = _service()
    result = service.connect_for_operation("program_device", lambda: Future())
    assert result is not None
    service.cancel_operation(result)
    assert result.cancelled()
    connector.opening.set_result(None)
    assert connector.users == 0
    service, connector = _service()
    operation: Future[Any] = Future()
    result = service.connect_for_operation("program_device", lambda: operation)
    assert result is not None
    connector.opening.set_result(None)
    service.cancel_operation(result)
    assert operation.cancelled() and result.cancelled()


def test_an_operation_canceled_while_it_waits_needs_no_connection_any_more() -> None:
    service, connector = _service()
    first = service.connect_for_operation("program_device", lambda: Future())
    started: list[int] = []

    def start() -> Future[Any]:
        started.append(1)
        return Future()

    second = service.connect_for_operation("program_device", start)
    assert first is not None and second is not None and connector.users == 2
    service.cancel_operation(first)
    assert connector.users == 1
    connector.opening.set_result(None)
    # Only once, and the other one runs.
    assert connector.users == 1 and started == [1]


def test_an_operation_canceled_before_its_turn_asks_for_no_connection() -> None:
    service, connector = _service()
    tasks: list[Callable[[], None]] = []
    connector.submit = tasks.append  # type: ignore[method-assign]
    result = service.connect_for_operation("program_device", lambda: Future())
    assert result is not None
    service.cancel_operation(result)
    for task in tasks:
        task()
    assert connector.users == 0 and connector.asked == 0


def test_operations_connect_while_none_is_open() -> None:
    service, connector = _service()
    assert service.can_reach_bus()
    device = cast(Any, SimpleNamespace(individual_address="1.1.5", name="Dimmer"))
    result = service.restart_device(device)
    assert isinstance(result, Future) and connector.users == 1
    # Without a connector an operation is refused as before.
    plain = ConnectionService()
    plain.set_logger(cast(Any, SimpleNamespace(error=lambda *_a, **_k: None)))
    assert not plain.can_reach_bus()
    assert plain.restart_device(device) is None
    assert plain.not_connected_notice()


@pytest.mark.parametrize("blocked", [False, True])
@pytest.mark.parametrize("method", ["run_dali", "run_siemens_dali", "run_gira_dali"])
def test_dali_guard_and_write_block_precede_connection(blocked, method):
    from unittest.mock import Mock

    service, connector = _service()
    service.set_logger(Mock())
    service.block_bus_writes = blocked
    operation = Mock()
    operation.validate_device.side_effect = ValueError("changed while queued")
    device = SimpleNamespace(individual_address="1.1.5", name="Gateway")
    run = getattr(service, method)
    if blocked:
        assert run(device, operation, writes=True) is None
        operation.validate_device.assert_not_called()
    else:
        with pytest.raises(ValueError, match="changed while queued"):
            run(device, operation, writes=True)
        operation.validate_device.assert_called_once_with(device)
    assert connector.users == 0


@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        ("program_device", (_DEVICE,)),
        ("restart_device", (_DEVICE,)),
        ("master_reset_device", (_DEVICE, 2)),
        ("assign_individual_address_by_serial", (bytes(6), "1.1.5")),
        ("switch_programming_led_on", (_DEVICE,)),
        ("switch_programming_led_off", ()),
        ("run_siemens_dca_program", (_DEVICE, b"")),
    ],
)
def test_blocked_writes_are_refused_before_connecting(
    method: str, arguments: tuple[Any, ...]
) -> None:
    from unittest.mock import Mock

    service, connector = _service()
    log = Mock()
    service.set_logger(log)
    service.tell = Mock()
    service.block_bus_writes = True
    assert getattr(service, method)(*arguments) is None
    assert connector.asked == 0
    service.tell.assert_called_once_with(M.REFUSED_WRITES_BLOCKED)
    log.error.assert_called_once()
    assert "refused: Block Bus Writes is on" in log.error.call_args.args[0]
    assert service.take_refusal() == M.REFUSED_WRITES_BLOCKED


def test_writes_blocked_while_it_connects_are_refused() -> None:
    service, connector = _service()
    result = service.restart_device(_DEVICE)
    assert result is not None and connector.users == 1
    service.block_bus_writes = True
    connector.opening.set_result(None)
    with pytest.raises(OperationNotStarted, match=re.escape(M.REFUSED_WRITES_BLOCKED)):
        result.result()
    assert connector.users == 0


@pytest.mark.parametrize(
    "app_id",
    [
        "M-0064_A-7313-11-A4B6-O00EF",
        "M-0064_A-7312-40-C823-O00EF",
        "M-0064_A-7312-11-E511-O00EF",
        "M-0048_A-DA22-21-9D41-O00EF",
        "M-0048_A-DA23-21-174E-O00EF",
        "M-00EF_A-DA22-11-9CCD",
        "M-00EF_A-DA23-11-6593",
        "M-00B6_A-DA22-11-489B-O00EF",
        "M-00B6_A-DA23-11-18C6-O00EF",
        "M-019C_A-C030-11-DF04-O00EF",
        "M-019C_A-C02F-40-462D-O00EF",
        "M-019C_A-C030-40-B402-O00EF",
        "M-006C_A-C02F-40-06FB-O00EF",
        "M-0064_A-7311-21-35AD-O00EF",
        "M-006C_A-C031-21-DA28-O00EF",
        "M-019C_A-C031-21-9348-O00EF",
        "M-0077_A-DA11-21-A287-O00EF",
    ],
)
def test_a_write_to_a_read_only_dali_gateway_is_refused_before_connecting(app_id):
    from unittest.mock import Mock

    service, connector = _service()
    service.set_logger(Mock())
    device = SimpleNamespace(
        individual_address="1.1.5",
        name="Gateway",
        app=SimpleNamespace(id=app_id),
    )
    # A caller that does not say whether it writes counts as writing.
    for options in ({"writes": True}, {}):
        assert service.run_dali(device, Mock(), **options) is None
        assert connector.users == 0
        assert service.take_refusal() == M.REFUSED_READ_ONLY
    # A scan goes ahead and opens the connection.
    assert service.run_dali(device, Mock(spec=[]), writes=False) is not None
    assert connector.users == 1


def test_a_write_to_a_schneider_gateway_with_the_verified_version_connects():
    from unittest.mock import Mock

    service, connector = _service()
    service.set_logger(Mock())
    device = SimpleNamespace(
        individual_address="1.1.5",
        name="Gateway",
        app=SimpleNamespace(id="M-0064_A-7313-40-94C6-O00EF"),
    )
    assert service.run_dali(device, Mock(spec=[]), writes=True) is not None
    assert connector.users == 1


@pytest.mark.parametrize("method", ["run_dali", "run_siemens_dali", "run_gira_dali"])
def test_dali_guard_runs_again_after_connection_opens(method):
    from unittest.mock import Mock

    service, connector = _service()
    service.set_logger(Mock())
    operation = Mock(spec=["validate_device"])
    operation.validate_device.side_effect = [
        None,
        ValueError("changed while connecting"),
    ]
    device = SimpleNamespace(individual_address="1.1.5", name="Gateway")
    result = getattr(service, method)(device, operation, writes=False)
    assert result is not None and connector.users == 1
    service._xknx = Mock()
    connector.opening.set_result(None)
    with pytest.raises(ValueError, match="changed while connecting"):
        result.result()
    assert operation.validate_device.call_count == 2
    assert connector.users == 0


def test_the_host_of_a_bus_connection() -> None:
    assert tunnel_host(_BUS) == "192.168.16.88"
    assert tunnel_host("Type=Usb;Name=USB") is None
    assert tunnel_host("Type=IpTunneling") is None
    # Another port than 3671 is kept with the host.
    assert tunnel_host("Type=IpTunneling;HostAddress=10.0.0.5;Port=3700") == (
        "10.0.0.5:3700"
    )


def test_an_interface_address_with_its_port() -> None:
    assert split_endpoint("192.168.16.88") == ("192.168.16.88", 3671)
    assert split_endpoint(" 192.168.16.88:3700 ") == ("192.168.16.88", 3700)
    assert split_endpoint("knx.local:3671") == ("knx.local", 3671)
    # Not a port: the address as it is.
    assert split_endpoint("10.0.0.1:abc") == ("10.0.0.1:abc", 3671)
    assert split_endpoint("10.0.0.1:70000") == ("10.0.0.1:70000", 3671)
    assert split_endpoint("fe80::1") == ("fe80::1", 3671)
    assert join_endpoint("10.0.0.5", 3671) == "10.0.0.5"
    assert join_endpoint("10.0.0.5", 3700) == "10.0.0.5:3700"


def test_the_connection_goes_to_the_port_of_the_interface() -> None:
    plugin = _plugin(("Type=IpTunneling;HostAddress=10.0.0.5;Port=3700", "Remote"))
    plugin._multicast_group = "224.0.23.12"
    plugin.open_for_operation()
    assert plugin._controller_ip == "10.0.0.5:3700"
    config = plugin._connection_config(None)
    assert (config.gateway_ip, config.gateway_port) == ("10.0.0.5", 3700)
    plugin._gateway_info = None
    link = plugin._link_info()
    assert (link.host, link.port) == ("10.0.0.5", 3700)


def test_an_operation_connects_through_a_bus_connection_in_the_older_notation() -> None:
    """As ETS 5 stores it (#2296)."""
    plugin = _plugin(("Name=Example;IpAddr=192.0.2.10;Port=3700;", "Example"))
    plugin.open_for_operation()
    assert plugin.started == ["_connect_for_operation_async"]
    assert (plugin._controller_ip, plugin._connection_type) == (
        "192.0.2.10:3700",
        ConnectionType.TUNNELING,
    )
    assert plugin.select_failures == []


def test_the_bus_connection_is_opened_and_closed_for_the_operations() -> None:
    plugin = _plugin((_BUS, "IP-Interface (192.168.16.88:3671 Udp)"))
    pending = plugin.open_for_operation()
    assert plugin.started == ["_connect_for_operation_async"]
    assert (plugin._controller_ip, plugin._connection_type) == (
        "192.168.16.88",
        ConnectionType.TUNNELING,
    )
    # A second operation waits for the same connection.
    assert plugin.open_for_operation() is pending
    plugin._state = ConnectionState.CONNECTED
    plugin._operation_connected()
    assert pending.done() and plugin.opened_for_operations
    plugin.release_operation()
    assert plugin.started == ["_connect_for_operation_async"]
    plugin.release_operation()
    assert plugin.started[-1] == "_close_for_operations"
    assert plugin._state == ConnectionState.DISCONNECTING
    # The connection the user chose comes back.
    plugin._restore_connection_settings()
    assert (plugin._controller_ip, plugin._connection_type) == (
        "10.0.0.1",
        ConnectionType.ROUTING,
    )


def test_the_connection_opens_and_closes_on_the_bus() -> None:
    """What the connection does in the background: once open, the waiting operations go on;
    once closed, the connection the user chose in the Gateway menu returns."""
    plugin = _plugin((_BUS, "IP-Interface"))
    calls: list[str] = []

    async def connect(reopen: bool = False) -> None:
        calls.append("connect")
        plugin._state = ConnectionState.CONNECTED

    async def disconnect(reopen: bool = False) -> None:
        calls.append("disconnect")
        plugin._state = ConnectionState.DISCONNECTED

    plugin._connect_async = connect
    plugin._disconnect_async = disconnect
    pending = plugin.open_for_operation()
    asyncio.run(plugin._connect_for_operation_async())
    assert pending.done() and plugin.opened_for_operations
    assert plugin._controller_ip == "192.168.16.88"
    plugin.release_operation()
    asyncio.run(plugin._close_for_operations())
    assert calls == ["connect", "disconnect"]
    assert (plugin._controller_ip, plugin._connection_type) == (
        "10.0.0.1",
        ConnectionType.ROUTING,
    )
    assert not plugin.opened_for_operations


def test_the_main_thread_runs_what_the_connection_hands_over() -> None:
    plugin = _plugin(None)
    ran: list[str] = []
    plugin.on_main_thread(lambda: ran.append("at once"))
    with ThreadPoolExecutor(max_workers=1) as main_thread:
        plugin._api.main_thread = main_thread
        plugin.on_main_thread(lambda: ran.append("handed over"))
    assert ran == ["at once", "handed over"]


def test_the_session_is_the_connector_of_the_operations() -> None:
    plugin = _plugin(None)
    connector = plugin.api.connection.operation_connector
    pending = connector.open()
    assert plugin._operation_users == 1 and plugin.select_open
    assert not connector.opened_for_operations()
    ran: list[int] = []
    connector.submit(lambda: ran.append(1))
    assert ran == [1]
    plugin.cancel_select_connection()
    connector.release()
    assert pending.cancelled() and plugin._operation_users == 0


def test_without_a_bus_connection_the_user_selects_one() -> None:
    plugin = _plugin(None)
    pending = plugin.open_for_operation()
    assert plugin.select_open and plugin.select_failures == []
    plugin.cancel_select_connection()
    assert pending.cancelled() and not plugin.select_open


def test_a_bus_connection_that_fails_is_listed_in_the_selection() -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    pending = plugin.open_for_operation()
    plugin._state = ConnectionState.ERROR
    plugin._error_message = "timeout"
    plugin._operation_connected()
    assert plugin.select_open and not pending.done()
    assert plugin.select_failures == [("IP-Interface", "timeout")]
    assert plugin._controller_ip == "10.0.0.1"
    # An unsupported kind of connection is not tried.
    plugin = _plugin(("Type=Usb", "USB"))
    plugin.open_for_operation()
    assert plugin.select_failures == [("USB", M.BUS_CONNECTION_UNSUPPORTED)]
    assert plugin.started == []


def test_an_open_connection_is_used_as_it_is() -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    plugin._state = ConnectionState.CONNECTED
    assert plugin.open_for_operation().done()
    plugin.release_operation()
    assert plugin.started == []


@pytest.mark.parametrize("opens", [True, False])
def test_the_connection_being_opened_is_waited_for(opens: bool) -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    plugin._state = ConnectionState.CONNECTING
    pending = plugin.open_for_operation()
    assert plugin.open_for_operation() is pending
    plugin._serve_waiting_operations()
    assert plugin.started == [] and not pending.done()
    plugin._state = ConnectionState.CONNECTED if opens else ConnectionState.ERROR
    plugin._serve_waiting_operations()
    # The backbone's connection only when it did not open.
    assert pending.done() == opens
    assert plugin.started == ([] if opens else ["_connect_for_operation_async"])
    assert plugin._controller_ip == ("10.0.0.1" if opens else "192.168.16.88")
    if opens:
        plugin.release_operation()
        plugin.release_operation()
        assert plugin.started == [] and plugin._state == ConnectionState.CONNECTED


def test_a_connection_open_by_now_is_used_instead_of_another() -> None:
    plugin = _plugin(None)
    pending = plugin.open_for_operation()
    assert plugin.select_open
    plugin._state = ConnectionState.CONNECTED
    plugin.connect_for_operation("Office", "192.168.16.90", None)
    assert pending.done() and not plugin.select_open
    assert plugin.started == [] and plugin._controller_ip == "10.0.0.1"
    assert not plugin.opened_for_operations


def test_a_second_choice_while_it_connects_changes_nothing() -> None:
    plugin = _plugin(None)
    plugin.open_for_operation()
    plugin.connect_for_operation("Office", "192.168.16.90", None)
    plugin.connect_for_operation("Home", "192.168.16.91", None)
    assert plugin.started == ["_connect_for_operation_async"]
    assert plugin._controller_ip == "192.168.16.90"


def test_closed_by_the_user_it_is_not_closed_again() -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    plugin.open_for_operation()
    plugin._state = ConnectionState.CONNECTED
    plugin._operation_connected()
    plugin.disconnect()
    assert not plugin.opened_for_operations and plugin._controller_ip == "10.0.0.1"
    plugin.release_operation()
    assert plugin.started.count("_close_for_operations") == 0


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clicks]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Clicks(monkeypatch, plugin_module)
    imgui.destroy_context(ctx)


def _frames(plugin: Any, count: int = 3) -> None:
    for _ in range(count):
        imgui.new_frame()
        plugin.window._render_select_connection()
        imgui.end_frame()


def test_the_dialog_connects_to_an_interface_found_or_cancels(clicks: Clicks) -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    gateway = SimpleNamespace(
        name="Office", ip_addr="192.168.16.90", port=3671, supports_tunnelling=True
    )
    plugin._gateways = [gateway]
    pending = plugin.open_for_operation()
    plugin._state = ConnectionState.ERROR
    plugin._error_message = "timeout"
    plugin._operation_connected()
    _frames(plugin)
    clicks.items.add("Office  (192.168.16.90)##select_192.168.16.90")
    _frames(plugin)
    assert (
        plugin._controller_ip == "192.168.16.90" and plugin._selected_gateway is gateway
    )
    plugin._state = ConnectionState.CONNECTED
    plugin._operation_connected()
    _frames(plugin)
    assert pending.done() and not plugin.window._select_shown
    # Cancel ends the wait of the operations.
    plugin = _plugin(None)
    pending = plugin.open_for_operation()
    _frames(plugin)
    clicks.button = S.SELECT_CONNECTION_CANCEL
    _frames(plugin)
    assert pending.cancelled()


def _waiting(plugin: Any) -> tuple[ConnectionService, Callable[[], Future[Any]]]:
    """The service with ``plugin`` as its connector, and what starts an operation that waits."""
    service = plugin._api.connection
    service.set_logger(plugin._log)

    def wait() -> Future[Any]:
        result = service.connect_for_operation("program_device", lambda: Future())
        assert result is not None
        return result

    return service, wait


def test_the_dialog_closes_with_the_last_waiting_operation(clicks: Clicks) -> None:
    plugin = _plugin(None)
    service, wait = _waiting(plugin)
    first, second = wait(), wait()
    _frames(plugin)
    assert plugin.window._select_shown
    service.cancel_operation(first)
    _frames(plugin)
    assert plugin.window._select_shown and not second.done()
    service.cancel_operation(second)
    _frames(plugin)
    assert not plugin.select_open and not plugin.window._select_shown
    # Nothing is left of them: the next operation asks again.
    assert plugin._operation_users == 0 and plugin._operation_pending is None
    wait()
    _frames(plugin)
    assert plugin.window._select_shown


def test_the_dialog_stays_for_an_operation_that_takes_the_place(clicks: Clicks) -> None:
    """The queue starts its next operation when the one waiting is canceled."""
    plugin = _plugin(None)
    service, wait = _waiting(plugin)
    first = wait()
    _frames(plugin)
    plugin.window._select_ip = "192.168.16.9"
    service.cancel_operation(first)
    second = wait()
    _frames(plugin)
    # What was typed is still there.
    assert plugin.window._select_shown and plugin.window._select_ip == "192.168.16.9"
    assert service.waiting_for_connection(second)


@pytest.mark.parametrize("connects", [True, False])
def test_canceled_while_it_connects(clicks: Clicks, connects: bool) -> None:
    plugin = _plugin((_BUS, "IP-Interface"))
    service, wait = _waiting(plugin)
    result = wait()
    assert plugin._state == ConnectionState.CONNECTING
    service.cancel_operation(result)
    _frames(plugin)
    if connects:
        plugin._state = ConnectionState.CONNECTED
    else:
        plugin._state = ConnectionState.ERROR
        plugin._error_message = "timeout"
    plugin._operation_connected()
    _frames(plugin)
    # Nobody uses the connection: it closes, or nobody is asked for another one.
    assert plugin.started.count("_close_for_operations") == connects
    assert not plugin.select_open and not plugin.window._select_shown
    assert plugin._operation_pending is None and plugin._operation_users == 0


def test_an_operation_waits_for_its_connection_until_it_is_open() -> None:
    service, connector = _service()
    operation: Future[Any] = Future()
    result = service.connect_for_operation("program_device", lambda: operation)
    assert service.waiting_for_connection(result)
    connector.opening.set_result(None)
    assert not service.waiting_for_connection(result)
    assert not service.waiting_for_connection(None)
    assert not service.waiting_for_connection(operation)


def test_the_dialog_takes_the_local_device_access_setting(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The connection made for the operations through a USB interface takes the local device
    access of the connection settings; the dialog itself offers no checkbox for it."""
    from xknxeditor.app.plugins.connection.xknx_usb import USBDeviceInfo

    plugin = _plugin(None)
    plugin._usb_local_device = True
    plugin._save_current_settings = lambda: None
    device = USBDeviceInfo(
        0x16DE, 0x008E, b"p", "00C501053FB2", "", "KNX-USB Interface"
    )
    plugin._usb_devices = [device]
    real_checkbox = imgui.checkbox
    drawn: list[str] = []

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        drawn.append(label)
        return real_checkbox(label, value)

    monkeypatch.setattr(imgui, "checkbox", checkbox)
    plugin.open_for_operation()
    _frames(plugin)
    assert not any("local" in label for label in drawn)
    clicks.items.add("KNX-USB Interface  (00C501053FB2)##usb_70")
    _frames(plugin)
    assert plugin._usb_target is not None and plugin._usb_local_device
    assert plugin.started[-1] == "_connect_for_operation_async"
