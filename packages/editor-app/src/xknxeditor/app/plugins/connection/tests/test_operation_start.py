"""Starting an operation on a real connection object, and what is left when the start fails."""

from __future__ import annotations

import asyncio
import threading
import warnings
from collections.abc import Iterator
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.service import RouteCoupler
from xknxeditor.download.communication_path import communication_paths
from xknxeditor.download.scope import DownloadScope
from xknxeditor.vendor.mdt import encode_symbol

_DEVICE = SimpleNamespace(
    individual_address="1.2.20",
    name="Sensor",
    download_plugin_required=False,
    factory_image=None,
    second_application=None,
)


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """The bus thread's loop."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(60)
    loop.close()


def _service(loop: asyncio.AbstractEventLoop) -> tuple[ConnectionService, XKNX]:
    # A real XKNX: it takes no weak reference and no attribute it has no slot for.
    xknx = XKNX()
    xknx.current_address = IndividualAddress("1.1.250")
    service = ConnectionService()
    service.set_logger(MagicMock())
    service.set_connection(xknx, loop)
    service.project_device = lambda address: None
    service.project_route_couplers = lambda: [
        RouteCoupler("1.2.0", "MT-0", "MT-2", False)
    ]
    return service, xknx


def test_an_operation_runs_with_the_couplers_of_the_project(
    loop: asyncio.AbstractEventLoop,
) -> None:
    service, xknx = _service(loop)

    async def operation() -> str:
        return "done"

    future = service.run_async(operation())
    assert future is not None
    assert future.result(60) == "done"
    paths = communication_paths(xknx)
    assert paths is not None
    assert IndividualAddress("1.2.0") in paths.installation.couplers
    # the paths end with the connection
    service.set_connection(None, None)
    assert communication_paths(xknx) is None


def test_a_device_info_reaches_the_bus(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknx.management import management
    from xknx.telegram import Telegram, tpci

    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.005)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.01)
    monkeypatch.setattr(management, "MANAGEMENT_MAX_REPETITIONS", 1)
    service, xknx = _service(loop)
    sent: list[Telegram] = []

    async def send_telegram(telegram: Telegram) -> None:
        # the device does not answer
        sent.append(telegram)

    xknx.cemi_handler = cast(Any, SimpleNamespace(send_telegram=send_telegram))
    monkeypatch.setattr(service, "_security_for", lambda device: None)
    future = service.device_info(
        cast(Any, _DEVICE),
        group_communication=False,
        resolve_application=lambda app_id: None,
    )
    assert future is not None
    with pytest.raises(Exception) as failure:
        future.result(60)
    assert not isinstance(failure.value, TypeError)
    # the whole way down to the bus, and the bus is free afterwards
    assert any(
        isinstance(telegram.tpci, tpci.TConnect)
        and str(telegram.destination_address) == "1.2.20"
        for telegram in sent
    )
    assert service.busy_operation is None


class _Device:
    """A device of the project, whose key neither the project nor the keyring has."""

    def __init__(self, address: str) -> None:
        self.individual_address = address
        self.name = f"Device {address}"


def test_a_missing_key_is_told_once_for_the_device_and_not_for_the_couplers(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import device as device_module

    monkeypatch.setattr(device_module, "Device", _Device)
    service, xknx = _service(loop)
    warning = MagicMock()
    service.set_logger(MagicMock(warning=warning))
    service.keyring = cast(
        Any, SimpleNamespace(device_security=lambda _a: None, is_loaded=lambda: True)
    )
    devices = {address: _Device(address) for address in ("1.1.0", "1.2.0")}
    service.project_device = lambda address: cast(Any, devices.get(address))
    service.project_route_couplers = lambda: [
        RouteCoupler("1.1.0", "MT-0", "MT-0", False),
        RouteCoupler("1.2.0", "MT-0", "MT-2", False),
    ]
    restarted: list[tuple[str, object]] = []

    async def restart(address: str, security: object) -> None:
        restarted.append((address, security))

    monkeypatch.setattr(service, "_restart", restart)

    async def read() -> None: ...

    for _ in range(3):
        future = service.run_async(read())
        assert future is not None
        future.result(60)
    warning.assert_not_called()
    # Still known as reached in the clear.
    paths = communication_paths(xknx)
    assert paths is not None
    couplers = paths.installation.couplers
    assert [str(address) for address in couplers] == ["1.1.0", "1.2.0"]
    assert all(coupler.security is None for coupler in couplers.values())
    # An operation for a device tells it, once, also when the device is a coupler.
    for address in ("1.2.20", "1.2.0"):
        warning.reset_mock()
        future = service.restart_device(cast(Any, _Device(address)))
        assert future is not None
        future.result(60)
        assert [call.kwargs["address"] for call in warning.call_args_list] == [address]
    assert restarted == [("1.2.20", None), ("1.2.0", None)]


def test_an_operation_that_cannot_be_prepared_is_not_started(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _ = _service(loop)

    def broken() -> None:
        raise TypeError("no paths")

    monkeypatch.setattr(service, "_update_installation", broken)
    ran: list[bool] = []

    async def operation() -> None:
        ran.append(True)

    with warnings.catch_warnings():
        # the coroutine is closed, not left unawaited
        warnings.simplefilter("error", RuntimeWarning)
        assert service.run_async(operation()) is None
    assert ran == []
    service.evaluate_device(cast(Any, _DEVICE), DownloadScope.FULL)
    # the bus is free again for the next one
    assert service.busy_operation is None
    assert service.begin_operation("test", "1.2.20")


def test_an_operation_that_fails_to_start_frees_the_bus(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _ = _service(loop)

    def no_keys(device: object) -> None:
        raise TypeError("cannot read the keys")

    monkeypatch.setattr(service, "_security_for", no_keys)
    with pytest.raises(TypeError, match="cannot read the keys"):
        service.evaluate_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert service.busy_operation is None
    (ended,) = service.take_ended_operations()
    assert (ended.kind, ended.address, ended.outcome) == ("test", "1.2.20", "failed")
    assert ended.message == "cannot read the keys"
    # an operation already running is not ended by one that raises before it gets the bus
    assert service.begin_operation("program", "1.2.21")
    monkeypatch.setattr(service, "not_connected", no_keys)
    with pytest.raises(TypeError):
        service.evaluate_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert service.busy_operation == ("program", "1.2.21")
    assert service.take_ended_operations() == []


@pytest.mark.parametrize("operation", ["firmware", "read", "write"])
@pytest.mark.parametrize("failure", ["start", "bus"])
def test_failed_mdt_operation_releases_the_connection_and_bus_slot(
    loop: asyncio.AbstractEventLoop,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    failure: str,
) -> None:
    from xknxeditor.app import programming_mdt

    service, xknx = _service(loop)
    service.set_connection(None, None)
    opening: Future[None] = Future()
    released = threading.Event()
    connector = MagicMock()
    connector.submit.side_effect = lambda fn: fn()
    connector.open.return_value = opening
    connector.release.side_effect = released.set
    service.operation_connector = connector
    device = cast(
        Any,
        SimpleNamespace(
            name="Display",
            individual_address="1.2.20",
            app=SimpleNamespace(id="M-0083_A-0054-14-0D63", manufacturer_id="M-0083"),
        ),
    )
    entered = threading.Event()
    answer: Future[None] = Future()

    async def exchange(*args: Any, **kwargs: Any) -> None:
        entered.set()
        await asyncio.wrap_future(answer)

    if failure == "start":
        service.project_keys = MagicMock(side_effect=ValueError("project locked"))
    for name in ("read_firmware_version", "read_symbols", "run_symbols"):
        monkeypatch.setattr(programming_mdt, name, exchange)
    if operation == "firmware":
        result = service.read_mdt_firmware(device)
    elif operation == "read":
        result = service.read_mdt_symbols(device)
    else:
        result = service.run_mdt_symbols(
            device, {19: encode_symbol(bytes(4096))}, writes=True
        )
    assert result is not None and service.waiting_for_connection(result)
    service.set_connection(xknx, loop)
    opening.set_result(None)
    if failure == "start":
        with pytest.raises(ValueError, match="project locked"):
            result.result(60)
        assert not entered.is_set()
    else:
        assert entered.wait(60)
        resumed = threading.Event()
        assert service.busy_for_queue(resumed.set)
        answer.set_exception(ConnectionError("link lost"))
        with pytest.raises(ConnectionError, match="link lost"):
            result.result(60)
        assert resumed.wait(60)
    assert released.wait(60)
    connector.release.assert_called_once()
    assert service.busy_operation is None


@pytest.mark.parametrize(
    ("outcome", "notice"), [("success", True), ("failed", False), ("canceled", None)]
)
def test_interface_download_outcome_controls_notice_and_reconnect(
    loop: asyncio.AbstractEventLoop,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    notice: bool | None,
) -> None:
    from xknxeditor.app import programming
    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.errors import PartialDownloadError

    service, _ = _service(loop)
    service.interface_address = _DEVICE.individual_address
    reopen = MagicMock()
    service.set_reopen_controller(reopen)
    writing = threading.Event()
    proceed: Future[None] = Future()

    async def download(*args: Any, **kwargs: Any) -> DownloadResult:
        await asyncio.wrap_future(proceed)
        if outcome == "success":
            return DownloadResult()
        try:
            if outcome == "canceled":
                writing.set()
                await asyncio.Future()
            raise ConnectionError("link lost")
        except (ConnectionError, asyncio.CancelledError) as error:
            raise PartialDownloadError("interrupted while writing") from error

    monkeypatch.setattr(programming, "download_device", download)
    result = service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert result is not None
    finished = threading.Event()
    result.add_done_callback(lambda _: finished.set())
    proceed.set_result(None)
    if outcome == "canceled":
        assert writing.wait(60)
        service.cancel_operation(result)
    assert finished.wait(60)
    if outcome == "success":
        assert isinstance(result.result(), DownloadResult)
        reopen.assert_called_once_with()
    else:
        with pytest.raises(PartialDownloadError):
            result.result()
        reopen.assert_not_called()
    assert service.program_notice() is notice
    assert service.busy_operation is None
