"""The operations on a device besides its download stay within what the couplers on the way
pass, too: a longer frame is lost, and the device seems not to answer."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Generator
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app import device_info, memory_read, programming_mdt
from xknxeditor.app.plugin_blob_readers.siemens_dali import download as siemens_download
from xknxeditor.app.plugins.connection import service as service_module
from xknxeditor.app.plugins.connection.tests._download_bus import DownloadBus
from xknxeditor.app.plugins.recover.tests._coupler_bus import LineCoupler
from xknxeditor.download import procedure
from xknxeditor.download.errors import DownloadError
from xknxeditor.vendor.mdt.symbols import encode_symbol

GATEWAY = "1.2.5"
Operation = Callable[[Any], Coroutine[Any, Any, Any]]
Start = Callable[[DownloadBus, Operation], Future[Any] | None]


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> Generator[DownloadBus]:
    bus = DownloadBus(monkeypatch, LineCoupler(55), GATEWAY)
    monkeypatch.setattr(
        service_module, "_siemens_dca_configuration", lambda *_args: None
    )
    yield bus
    bus.close()


def _dali(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_dali(
        bus.device(GATEWAY),
        lambda c: op(c.connection._prog),
        writes=False,
    )


def _siemens(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_siemens_dali(bus.device(GATEWAY), op)


def _siemens_configuration(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            siemens_download, "program_configuration", lambda p, _config: op(p)
        )
        return bus.connection.run_siemens_dca_program(bus.device(GATEWAY), b"")


def _gira(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_gira_dali(bus.device(GATEWAY), op)


def _abb(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_abb_ibus(bus.device(GATEWAY), op)


_STARTS = pytest.mark.parametrize(
    "start", [_dali, _siemens, _siemens_configuration, _gira, _abb]
)


async def _length(programmer: Any) -> int:
    return programmer.max_apdu_length


@_STARTS
def test_the_frames_are_as_long_as_the_coupler_passes(
    bus: DownloadBus, start: Start
) -> None:
    assert bus.wait(start(bus, _length)) == 55
    # What it told is kept for the next operation.
    assert bus.wait(start(bus, _length)) == 55
    assert (bus.questions, bus.lost) == (1, 0)


@_STARTS
def test_the_coupler_is_asked_again_after_an_operation_that_failed(
    bus: DownloadBus, start: Start
) -> None:
    async def fail(_programmer: Any) -> None:
        raise DownloadError("no answer")

    with pytest.raises(DownloadError, match="no answer"):
        bus.wait(start(bus, fail))
    bus.coupler.passes = 40
    assert bus.wait(start(bus, _length)) == 40
    assert bus.questions == 2


@_STARTS
def test_without_a_coupler_in_the_project(bus: DownloadBus, start: Start) -> None:
    bus.connection.project_device = lambda _address: None
    assert bus.wait(start(bus, _length)) > 55
    assert bus.questions == 0


def _device_info(bus: DownloadBus, device: Any) -> Future[Any] | None:
    return bus.connection.device_info(
        device, group_communication=True, resolve_application=lambda _app_id: None
    )


def _memory(bus: DownloadBus, device: Any) -> Future[Any] | None:
    return bus.connection.read_memory(device, cast(Any, None))


def _read_symbols(bus: DownloadBus, device: Any) -> Future[Any] | None:
    return bus.connection.read_mdt_symbols(device)


def _write_symbols(bus: DownloadBus, device: Any) -> Future[Any] | None:
    symbols = {5: encode_symbol(bytes(4096))}
    return bus.connection.run_mdt_symbols(device, symbols, writes=True)


@pytest.mark.parametrize(
    ("module", "function", "start"),
    [
        (device_info, "read_device_info", _device_info),
        (memory_read, "read_memory", _memory),
        (programming_mdt, "read_symbols", _read_symbols),
        (programming_mdt, "run_symbols", _write_symbols),
    ],
)
def test_reading_a_device_and_its_symbols_gets_the_limit_of_the_coupler(
    bus: DownloadBus,
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    function: str,
    start: Callable[[DownloadBus, Any], Future[Any] | None],
) -> None:
    async def limit(*_args: Any, **options: Any) -> int | None:
        return options.get(
            "interface_max_apdu", options.get("interface_max_apdu_length")
        )

    monkeypatch.setattr(module, function, limit)
    monkeypatch.setattr(
        bus.connection,
        "_end_device_info",
        lambda _future, address: bus.connection._clear_busy(),  # pyright: ignore[reportPrivateUsage]
    )
    monkeypatch.setattr(
        procedure, "memory_services", lambda *_args: procedure.MemoryServices()
    )
    device = bus.device(GATEWAY)
    device.app = SimpleNamespace(id="M-0083_A-0098-12-489B")
    assert bus.wait(start(bus, device)) == 55
    bus.connection.project_device = lambda _address: None
    assert bus.wait(start(bus, device)) == 254
    assert bus.questions == 1
