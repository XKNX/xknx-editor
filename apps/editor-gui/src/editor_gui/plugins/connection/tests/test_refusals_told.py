"""An action that is refused or fails on the connection: the user gets one message in their
language, the log keeps the technical entry, and MCP gets the reason (#1271)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from editor_mcp.tests.server_support import _build_ctx
from editor_mcp.tools.connection import not_started
from xknx.exceptions import ConfirmationError
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.strings import S
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app import settings as app_settings
from xknxeditor.app.error_text import without_credentials
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection import controller
from xknxeditor.app.plugins.connection import service as service_module
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.lost_connection import UnconfirmedConnectionLost
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import (
    BusmonitorState,
    ConnectionService,
    ConnectionState,
    OperationNotStarted,
    refusals_shown,
)
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.connection.write_guard import (
    BusWritesBlocked,
    ProtectedRefused,
)
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.download.scope import DownloadScope

# pyright: reportPrivateUsage=false

_DEVICE = cast(
    Any,
    SimpleNamespace(
        individual_address="1.1.5",
        name="Dimmer",
        app=None,
        download_plugin_required=False,
    ),
)
_NO_ADDRESS = cast(Any, SimpleNamespace(individual_address="", name="Dimmer", app=None))


class _Editor:
    """A connection with its log, and every message the user sees: ``told``, then toasts of the
    log."""

    def __init__(self, service: ConnectionService, log: LogService) -> None:
        self.service, self.log = service, log
        self.told: list[str] = []
        service.tell = self.told.append

    def take(self) -> tuple[list[str], list[LogRecord]]:
        records = [r for r in self.log.take_new() if r.level in ("warning", "error")]
        toasts = [log_toast(r.level, r.plugin, r.event, r.payload) for r in records]
        shown = [*self.told, *(toast for toast in toasts if toast is not None)]
        self.told.clear()
        return shown, records


@pytest.fixture
def editor() -> _Editor:
    log = LogService()
    service = ConnectionService()
    service.set_logger(Logger(log, "connection"))
    service.set_connection(cast(Any, SimpleNamespace(current_address="1.1.1")), None)
    log.take_new()
    return _Editor(service, log)


def _busy(service: ConnectionService) -> None:
    assert service.begin_operation("program", "1.1.9")


_OPERATIONS: dict[str, Callable[[ConnectionService, Any], Any]] = {
    "restart": lambda s, d: s.restart_device(d),
    "reset": lambda s, d: s.master_reset_device(d, 2),
    "program": lambda s, d: s.program_device(d),
    "address": lambda s, d: s.program_device(d, DownloadScope.INDIVIDUAL_ADDRESS),
    "test": lambda s, d: s.evaluate_device(d),
    "info": lambda s, d: s.device_info(
        d, group_communication=False, resolve_application=lambda _a: None
    ),
    "dali": lambda s, d: s.run_dali(d, lambda _c: cast(Any, None), writes=False),
    "siemens": lambda s, d: s.run_siemens_dali(d, lambda _c: cast(Any, None)),
    "gira": lambda s, d: s.run_gira_dali(d, lambda _c: cast(Any, None), writes=False),
    "abb": lambda s, d: s.run_abb_ibus(d, lambda _c: cast(Any, None)),
}


@pytest.mark.parametrize("name", _OPERATIONS)
def test_a_busy_bus_and_a_missing_address_are_told_once(
    editor: _Editor, name: str
) -> None:
    start = _OPERATIONS[name]
    assert start(editor.service, _NO_ADDRESS) is None
    shown, (record,) = editor.take()
    assert shown == [M.REFUSED_NO_ADDRESS.format(device="Dimmer")]
    assert record.event == "Device has no individual address"
    assert editor.service.take_refusal() == shown[0]

    _busy(editor.service)
    assert start(editor.service, _DEVICE) is None
    shown, (record,) = editor.take()
    assert shown == [M.REFUSED_BUSY]
    assert record.event == "A bus operation is already running"


@pytest.mark.parametrize("name", ["_read_mdt_firmware", "_read_mdt_symbols"])
def test_reading_an_mdt_device_tells_that_the_bus_is_busy(
    editor: _Editor, name: str
) -> None:
    device = SimpleNamespace(
        individual_address="1.1.5", name="Push-button", app=SimpleNamespace(id="M-0083")
    )
    _busy(editor.service)
    assert getattr(editor.service, name)(device) is None
    assert editor.take()[0] == [M.REFUSED_BUSY]


def test_writing_the_symbols_of_an_mdt_device_tells_that_the_bus_is_busy(
    editor: _Editor,
) -> None:
    device: Any = SimpleNamespace(
        individual_address="1.1.5", name="Push-button", app=SimpleNamespace(id="M-0083")
    )
    _busy(editor.service)
    assert editor.service._run_mdt_symbols(device, {}, writes=True) is None
    assert editor.take()[0] == [M.REFUSED_BUSY]


def test_programming_a_siemens_gateway_tells_what_is_in_the_way(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        service_module, "_siemens_dca_configuration", lambda *_a: object()
    )
    assert editor.service.run_siemens_dca_program(_NO_ADDRESS, b"x") is None
    assert editor.take()[0] == [M.REFUSED_NO_ADDRESS.format(device="Dimmer")]
    _busy(editor.service)
    assert editor.service.run_siemens_dca_program(_DEVICE, b"x") is None
    assert editor.take()[0] == [M.REFUSED_BUSY]


@pytest.mark.parametrize("closed", [False, True])
def test_what_changed_while_the_connection_opened_is_told(
    editor: _Editor, closed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    opening: Future[None] = Future()
    editor.service.operation_connector = cast(
        Any,
        SimpleNamespace(
            open=lambda: opening,
            release=lambda: None,
            submit=lambda fn: fn(),
            opened_for_operations=lambda: True,
        ),
    )

    def operation(_commissioner: Any) -> Any: ...

    cast(Any, operation).identifies = "lamp"
    waiting = editor.service.run_siemens_dali(_DEVICE, operation)
    assert waiting is not None
    if closed:
        monkeypatch.setattr(type(editor.service.identifying), "closings", 99)
    else:
        _busy(editor.service)
    opening.set_result(None)
    reason = M.REFUSED_PROJECT_CLOSED if closed else M.REFUSED_BUSY
    with pytest.raises(OperationNotStarted) as refused:
        waiting.result()
    assert str(refused.value) == reason
    assert editor.take()[0] == [reason]


def test_mcp_still_names_what_holds_the_bus(editor: _Editor) -> None:
    _busy(editor.service)
    editor.service.restart_device(_DEVICE)
    text = str(not_started(editor.service, "the restart"))
    assert "(1.1.9) is still running on the bus" in text

    editor.service.end_operation()
    editor.service.restart_device(_NO_ADDRESS)
    text = str(not_started(editor.service, "the restart"))
    assert M.REFUSED_NO_ADDRESS.format(device="Dimmer") in text


def test_mcp_gets_no_older_reason_twice(editor: _Editor) -> None:
    editor.service.restart_device(_NO_ADDRESS)
    assert editor.service.take_refusal() is not None
    assert editor.service.take_refusal(common=True) is None


def test_blocked_writes_and_a_test_of_an_address_are_told(editor: _Editor) -> None:
    editor.service.evaluate_device(_DEVICE, DownloadScope.INDIVIDUAL_ADDRESS)
    assert editor.take()[0] == [M.REFUSED_ADDRESS_TEST]
    editor.service.program_device(_DEVICE, DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS)
    assert editor.take()[0] == [M.REFUSED_NO_CURRENT_ADDRESS.format(device="Dimmer")]
    editor.service.block_bus_writes = True
    editor.service.restart_device(_DEVICE)
    shown, (record,) = editor.take()
    assert shown == [M.REFUSED_WRITES_BLOCKED]
    assert record.event.startswith("restart_device refused: Block Bus Writes is on")


def test_a_device_for_the_plugin_of_its_manufacturer_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import device_plugins

    monkeypatch.setattr(
        device_plugins, "download_needs_plugin_confirmation", lambda _device: True
    )
    editor.service.program_device(_DEVICE)
    assert editor.take()[0] == [M.REFUSED_NEEDS_PLUGIN.format(device="Dimmer")]
    # The user has just confirmed it: nothing more to tell than that the bus is busy.
    _busy(editor.service)
    editor.service.program_device(_DEVICE, without_plugin=True)
    shown, records = editor.take()
    assert shown == [M.REFUSED_BUSY] and len(records) == 2


def test_without_a_connection_the_status_bar_tells_it(editor: _Editor) -> None:
    editor.service.set_connection(None, None)
    assert editor.service.not_connected("restart_device")
    shown, (record,) = editor.take()
    assert shown == [] and record.payload["shown"]
    assert editor.service.not_connected_notice()
    assert editor.service.take_refusal() is None  # MCP says it in more detail
    assert editor.service.take_refusal(common=True) == M.REFUSED_NOT_CONNECTED
    editor.service.set_busmonitor_state(BusmonitorState.RUNNING)
    assert editor.service.not_connected("restart_device")
    assert editor.take()[0] == []
    assert editor.service.take_refusal(common=True) == M.STATUS_BUSMONITOR_BLOCKED


def test_a_reason_the_caller_shows_is_not_told_too(editor: _Editor) -> None:
    with refusals_shown():
        editor.service.restart_device(_NO_ADDRESS)
    shown, (record,) = editor.take()
    assert shown == [] and record.payload["shown"]
    assert editor.service.take_refusal() is not None
    editor.service.restart_device(_NO_ADDRESS)
    assert len(editor.take()[0]) == 1


@pytest.mark.parametrize("shown_by_caller", [False, True])
def test_it_holds_for_an_operation_that_waits_for_its_connection(
    editor: _Editor, shown_by_caller: bool
) -> None:
    opening: Future[None] = Future()
    editor.service.operation_connector = cast(
        Any,
        SimpleNamespace(
            open=lambda: opening,
            release=lambda: None,
            submit=lambda fn: fn(),
            opened_for_operations=lambda: False,
        ),
    )
    with refusals_shown(shown_by_caller):
        waiting = editor.service.connect_for_operation(
            "restart_device",
            lambda: editor.service.start_operation(
                ConnectionService.restart_device, (_NO_ADDRESS,), {}
            ),
        )
    assert waiting is not None
    opening.set_result(None)
    reason = M.REFUSED_NO_ADDRESS.format(device="Dimmer")
    with pytest.raises(OperationNotStarted, match="has no individual address"):
        waiting.result()
    assert editor.take()[0] == ([] if shown_by_caller else [reason])


def _failed(error: Exception) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_exception(error)
    return future


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (ConfirmationError("L_DATA.con"), lambda: M.SEND_NOT_CONFIRMED),
        (UnconfirmedConnectionLost("L_DATA.con"), lambda: M.SEND_NOT_CONFIRMED),
        (BusWritesBlocked("write"), lambda: M.REFUSED_WRITES_BLOCKED),
        (ProtectedRefused("write", "7/0/1"), lambda: M.SEND_PROTECTED),
        (OSError("gone"), lambda: M.SEND_FAILED.format(error="gone")),
        (TimeoutError(), lambda: M.SEND_FAILED.format(error="TimeoutError")),
    ],
)
def test_a_telegram_not_sent_is_told(
    editor: _Editor, error: Exception, text: Callable[[], str]
) -> None:
    editor.service._log_send_cemi_result(_failed(error))
    shown, (record,) = editor.take()
    assert shown == [text()]
    assert record.event == "send_cemi failed" and record.payload["error"] == str(error)


def test_a_secured_telegram_not_sent_is_told(editor: _Editor) -> None:
    editor.service._log_device_send_result(
        _failed(OSError("gone")), address="1/2/3", sender="1.1.7"
    )
    assert editor.take()[0] == [
        M.SECURE_SEND_FAILED.format(sender="1.1.7", address="1/2/3", error="gone")
    ]
    from xknx.dpt import DPTBinary
    from xknx.telegram.apci import GroupValueRead, GroupValueWrite

    editor.service._send_through_device("1/2/3", GroupValueRead())
    assert editor.take()[0] == [M.NO_SECURE_SENDER_READ.format(address="1/2/3")]
    editor.service._send_through_device("1/2/3", GroupValueWrite(DPTBinary(1)))
    assert editor.take()[0] == [M.NO_SECURE_SENDER_WRITE.format(address="1/2/3")]


def test_a_damaged_telegram_is_told(editor: _Editor) -> None:
    assert editor.service.send_cemi(b"\x11") is None
    shown, (record,) = editor.take()
    assert shown == [M.SEND_DAMAGED]
    assert record.event == "send_cemi: could not parse CEMI, not delivered"


def test_a_telegram_sent_in_another_form_is_only_in_the_log(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
    from xknx.telegram import GroupAddress, Telegram
    from xknx.telegram.apci import GroupValueRead

    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_REQ,
        data=CEMILData.init_from_telegram(
            Telegram(
                destination_address=GroupAddress("1/2/3"), payload=GroupValueRead()
            )
        ),
    ).to_knx()

    async def send(_cemi: Any) -> None: ...

    interface = SimpleNamespace(send_cemi=send)
    editor.service.set_connection(
        cast(Any, SimpleNamespace(knxip_interface=interface)), None
    )
    monkeypatch.setattr(CEMIFrame, "to_knx", lambda _self: raw + b"\x00")
    editor.service.send_cemi(raw)
    shown, (record,) = editor.take()
    assert shown == [] and "round-trip mismatch" in record.event


@pytest.mark.parametrize("done", ["_mdt_firmware_done", "_mdt_symbols_done"])
def test_a_failed_read_of_an_mdt_device_is_told_by_the_operations_panel(
    editor: _Editor, done: str
) -> None:
    getattr(editor.service, done)(_failed(OSError("gone")))
    shown, (record,) = editor.take()
    assert shown == [] and record.payload["error"] == "gone"


def test_a_gateway_that_kept_not_everything_is_told(editor: _Editor) -> None:
    done: Future[Any] = Future()
    done.set_result(False)
    editor.service._log_dali_result(done, address="1.1.5")
    assert editor.take()[0] == [M.DALI_NOT_VERIFIED.format(address="1.1.5")]


def test_a_keyring_without_the_key_is_told(editor: _Editor) -> None:
    editor.service.keyring = cast(
        Any,
        SimpleNamespace(device_security=lambda _a: None, is_loaded=lambda: True),
    )
    with refusals_shown():  # no refusal: the operation goes on
        assert editor.service.security_for(_DEVICE) is None
    assert editor.take()[0] == [M.NO_KEY_IN_KEYRING.format(device="Dimmer")]


def test_a_path_that_cannot_be_prepared_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> None:
        raise RuntimeError("no coupler")

    async def operation() -> None: ...

    editor.service._loop = cast(Any, object())
    monkeypatch.setattr(editor.service, "_update_installation", fail)
    assert editor.service.run_async(operation()) is None
    assert editor.take()[0] == [M.REFUSED_NO_PATH.format(error="no coupler")]


def test_without_a_message_the_log_entry_is_shown_as_before(editor: _Editor) -> None:
    editor.service.tell = None
    editor.service.restart_device(_NO_ADDRESS)
    assert editor.take()[0] == ["[connection] Device has no individual address"]
    Logger(editor.log, "connection").warning("something new", error="why")
    assert editor.take()[0] == ["[connection] something new: why"]


def test_messages_follow_the_language(editor: _Editor) -> None:
    before = get_locale()
    try:
        set_locale("de")
        editor.service.restart_device(_NO_ADDRESS)
        shown = editor.take()[0]
    finally:
        set_locale(before)
    assert shown == [
        "Dimmer hat keine physikalische Adresse. Vergeben Sie zuerst eine."
    ]


def test_messages_from_any_thread_wait_for_the_ui_thread(tmp_path: Path) -> None:
    warned: list[str] = []
    runtime = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(warn=warned.append),
        master=cast(Any, object()),
    )
    assert runtime.connection.tell_user("Not sent")
    assert warned == []
    runtime.executor.drain()
    assert warned == ["Not sent"]
    runtime.close()


# --- the connection itself ------------------------------------------------------------------


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The connection plugin; ``run`` keeps what it would do on the network."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    ctx = _build_ctx(tmp_path)
    plugin = cast(Any, editor_session(ctx.api))
    plugin.editor = _Editor(ctx.api.connection, ctx.api.log)
    plugin._run_async = lambda coro: coro.close()
    plugin.editor.take()
    yield plugin
    ctx.api.project.close()


def test_connecting_without_an_address_is_told(window: Any) -> None:
    window.connect()
    shown, (record,) = window.editor.take()
    assert shown == [M.NO_GATEWAY_ADDRESS]
    assert record.event == "connect refused: no gateway address is set"
    asyncio.run(window._open_connection(False))
    assert window.editor.take()[0] == [M.NO_GATEWAY_ADDRESS]


def test_connecting_beside_the_bus_monitor_is_told(window: Any) -> None:
    window._controller_ip = "10.0.0.5"
    window._api.connection.set_busmonitor_state(BusmonitorState.RUNNING)
    window.connect()
    assert window.editor.take()[0] == [M.STATUS_BUSMONITOR_BLOCKED]


def test_an_operation_on_the_connection_is_named(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ConnectionSession, "operation_on_connection", property(lambda _s: "Restart")
    )
    window._state = ConnectionState.CONNECTED
    window.switch_connection_type(ConnectionType.TUNNELING_TCP)
    assert window.editor.take()[0] == [
        M.OPERATION_ON_CONNECTION.format(operation="Restart")
    ]


def test_a_retry_of_a_connection_that_is_gone_is_told(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ConnectionSession, "retry_refusal", property(lambda _s: M.RETRY_CONFIGURED_GONE)
    )
    window._state, window._attempt = ConnectionState.ERROR, object()
    window.retry()
    shown, (record,) = window.editor.take()
    assert shown == [M.RETRY_CONFIGURED_GONE]
    assert record.event == "not connected again"


def test_a_failed_connect_is_told_without_the_password_in_the_address(
    window: Any,
) -> None:
    window._controller_ip = "knx:s3cret@gateway.example:3671"
    window._report_failure(OSError("no route to knx:s3cret@gateway.example"), startup=0)
    shown, records = window.editor.take()
    assert shown == [
        M.CONNECT_FAILED.format(
            target="gateway.example:3671",
            error="OSError: no route to gateway.example",
        )
    ]
    assert records[0].event == "connection failed"
    assert "s3cret" not in records[0].full_text


@pytest.mark.parametrize(
    ("text", "without"),
    [
        ("https://me:pw@host/x", "https://host/x"),
        ("me:p:w@host:3671 failed", "host:3671 failed"),
        ("10.0.0.5:3671", "10.0.0.5:3671"),
        ("mail me@host", "mail me@host"),
    ],
)
def test_credentials_are_left_out(text: str, without: str) -> None:
    assert without_credentials(text) == without


def test_a_search_without_a_result_or_that_fails_is_told(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(*_args: Any) -> list[Any]:
        return []

    async def fail(*_args: Any) -> list[Any]:
        raise OSError("no network")

    monkeypatch.setattr(controller, "search_usb_interfaces", nothing)
    monkeypatch.setattr(controller, "scan_addresses", lambda: [])
    monkeypatch.setattr(controller, "search_gateways", nothing)
    asyncio.run(window._scan_async(auto_connect=True))
    assert window.editor.take()[0] == [M.NO_INTERFACE_FOUND]
    monkeypatch.setattr(controller, "search_gateways", fail)
    asyncio.run(window._scan_async(auto_connect=False))
    shown, (record,) = window.editor.take()
    assert shown == [M.SCAN_FAILED.format(error="no network")]
    assert record.payload["error"] == "OSError: no network"


def test_a_usb_interface_not_plugged_in_is_named(window: Any) -> None:
    target = UsbTarget(vendor_id=1, product_id=2, serial_number="3", name="Interface")
    window.controller._autostart_usb(target)
    assert window.editor.take()[0] == [
        M.USB_NOT_PLUGGED_IN.format(interface=target.label)
    ]


def test_an_invalid_protected_address_is_named(window: Any) -> None:
    window._load_protected("7/0/1 nonsense")
    assert window.editor.take()[0] == [M.PROTECTED_LEFT_OUT.format(entry="nonsense")]
    window._load_protected("")


@pytest.mark.parametrize("asked_for", [False, True])
def test_the_ip_server_tells_why_it_did_not_start(window: Any, asked_for: bool) -> None:
    from dataclasses import replace

    window._ip_settings = replace(window._ip_settings, enabled=True)
    window._xknx = object()
    asyncio.run(window._start_ip_server(asked_for=asked_for))
    shown, (record,) = window.editor.take()
    # Applied in the dialog, that shows it.
    assert shown == ([] if asked_for else [M.IP_SERVER_NEEDS_USB])
    assert record.event == "KNXnet/IP server not started"
    assert window.ip_server_error == M.IP_SERVER_NEEDS_USB


def test_a_scan_for_programming_mode_tells_it_in_its_window(window: Any) -> None:
    service = window._api.connection
    service.set_connection(cast(Any, SimpleNamespace()), None)
    _busy(service)
    plugin = ConnectionPlugin(window)
    plugin._scan_progmode()
    assert plugin._progmode_error == M.REFUSED_BUSY
    assert window.editor.take()[0] == []


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (OSError("gone"), lambda: S.PROGMODE_SCAN_FAILED.format(error="gone")),
        (ConfirmationError("no L_DATA.con"), lambda: S.PROGMODE_NO_CONFIRM),
        (UnconfirmedConnectionLost("no L_DATA.con"), lambda: S.PROGMODE_NO_CONFIRM),
    ],
)
def test_a_failed_scan_for_programming_mode_is_told_in_its_window_only(
    window: Any,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    text: Callable[[], str],
) -> None:
    service = window._api.connection
    scan: Future[Any] = Future()
    scan.add_done_callback(service._log_progmode_scan_result)
    monkeypatch.setattr(service, "scan_programming_mode", lambda: scan)
    plugin = ConnectionPlugin(window)
    plugin._scan_progmode()
    scan.set_exception(error)
    shown, records = window.editor.take()
    assert shown == [] and len(records) == 2
    assert plugin._progmode_error == text()


def test_a_failed_check_of_an_address_is_told_in_the_dialog(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    check: Future[Any] = Future()
    monkeypatch.setattr(
        window._api.connection, "individual_address_occupied", lambda _a: check
    )
    window.check_usb_interface_address("1.1.5")
    check.set_exception(OSError("gone"))
    assert window.editor.take()[0] == []
    assert window.usb_address_error == M.USB_ADDRESS_CHECK_FAILED.format(error="gone")


def test_the_bus_monitor_tells_its_failure_in_its_own_window(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Refusing:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None: ...

        async def connect(self) -> None:
            raise OSError("refused")

        async def disconnect(self) -> None:
            raise OSError("no answer")

    async def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("no answer")

    monkeypatch.setattr(session_module, "BusmonitorConnection", Refusing)
    monkeypatch.setattr(window, "_disconnect_async", fail)
    window._controller_ip, window._xknx = "10.0.0.5", object()
    window._busmonitor_restores = False
    asyncio.run(window._start_busmonitor_async())
    shown, records = window.editor.take()
    assert shown == []
    assert [r.event for r in records] == [
        "disconnect before the bus monitor failed",
        "bus monitor connection rejected",
    ]
    assert window._api.connection.busmonitor_error == "failed"
    window._busmonitor = Refusing()
    asyncio.run(window._stop_busmonitor_async(restore=False))
    shown, (record,) = window.editor.take()
    assert shown == [] and record.event == "bus monitor disconnect failed"
