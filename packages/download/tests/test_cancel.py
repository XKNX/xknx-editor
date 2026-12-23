"""A canceled download tells the caller when it had begun to write the device, which may then be
partially loaded: also in a retry with smaller memory services, and in an unload."""

from __future__ import annotations

import asyncio
import functools
import importlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram.apci import DeviceDescriptorRead, MemoryWrite, PropertyValueWrite

from xknxeditor.download.errors import (
    MemoryWriteNotAcknowledged,
    PartialDownloadError,
    ProgrammingModeError,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

from .test_wire_audit import CaptureDevice, capture_application, capture_master


class _Bus:
    """The simulated device and its connections. ``hold`` stops at the first step it accepts:
    a payload to the device, or ``"open 2"`` / ``"close 1"`` for the connection of an attempt."""

    def __init__(self, hold: Callable[[Any], bool]) -> None:
        self.reached = asyncio.Event()
        self.attempts = 0
        self.lose_memory_writes = False
        self._hold = hold
        bus = self

        class Device(CaptureDevice):
            async def send_data(self, payload, wait_for_ack=True):
                await bus.step(payload)
                await super().send_data(payload, wait_for_ack)

            async def request(self, payload, expected):
                await bus.step(payload)
                return await super().request(payload, expected)

        self.device = Device()

    async def step(self, what: Any) -> None:
        if self._hold(what):
            self.reached.set()
            await asyncio.Event().wait()
        if self.lose_memory_writes and isinstance(what, MemoryWrite):
            raise MemoryWriteNotAcknowledged("no acknowledgement")

    def connection(self, *_args: Any) -> Any:
        self.attempts += 1
        attempt = self.attempts

        async def open_() -> CaptureDevice:
            await self.step(f"open {attempt}")
            return self.device

        async def close() -> None:
            await self.step(f"close {attempt}")

        return SimpleNamespace(open=open_, close=close)


# Read once for all tests: they only read them.
_application = functools.cache(capture_application)
_master = functools.cache(capture_master)


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    bus: _Bus,
    scope: DownloadScope = DownloadScope.APPLICATION,
) -> None:
    dl = importlib.import_module("xknxeditor.download.download")
    app, image = _application()
    monkeypatch.setattr(dl, "_connection_manager", bus.connection)
    monkeypatch.setattr(dl, "_memory_cap_ladder", lambda *_: (None, 12))
    await dl.download(
        cast(XKNX, object()),
        "1.1.5",
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=_master())),
        scope=scope,
        max_apdu_length=15,
        expected_descriptor=0x07B0,
    )


async def _cancel(
    monkeypatch: pytest.MonkeyPatch,
    bus: _Bus,
    scope: DownloadScope = DownloadScope.APPLICATION,
) -> None:
    """Cancel the download once it has reached the step the bus holds; raises what it raised."""
    task = asyncio.create_task(_download(monkeypatch, bus, scope))
    reached = asyncio.create_task(bus.reached.wait())
    await asyncio.wait({task, reached}, return_when=asyncio.FIRST_COMPLETED, timeout=30)
    assert reached.done() and not task.done()
    task.cancel()
    await task


def _memory_write(what: Any) -> bool:
    return isinstance(what, MemoryWrite)


async def test_canceled_while_writing_reports_a_partial_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _Bus(_memory_write)
    with pytest.raises(PartialDownloadError, match="was canceled") as error:
        await _cancel(monkeypatch, bus)
    assert isinstance(error.value.__cause__, asyncio.CancelledError)
    assert not error.value.unload


async def test_canceled_before_writing_is_a_plain_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _Bus(lambda what: isinstance(what, DeviceDescriptorRead) or what == "open 1")
    with pytest.raises(asyncio.CancelledError):
        await _cancel(monkeypatch, bus)
    assert not any(
        isinstance(p, MemoryWrite | PropertyValueWrite) for p in bus.device.sent
    )


@pytest.mark.parametrize("step", ["close 1", "open 2"])
async def test_canceled_in_the_retry_before_it_writes_again(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    bus = _Bus(lambda what: what == step)
    bus.lose_memory_writes = True
    with pytest.raises(PartialDownloadError, match="was canceled"):
        await _cancel(monkeypatch, bus)


async def test_a_retry_that_fails_before_it_writes_again_reports_it_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(what: Any) -> bool:
        if what == "open 2":
            raise ManagementConnectionError("device gone")
        return False

    bus = _Bus(refuse)
    bus.lose_memory_writes = True
    with pytest.raises(PartialDownloadError, match="failed after") as error:
        await _download(monkeypatch, bus)
    assert isinstance(error.value.__cause__, ManagementConnectionError)


_UNLOADS = pytest.mark.parametrize(
    "scope", [DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL]
)


def _property_write(what: Any) -> bool:
    return isinstance(what, PropertyValueWrite)


@_UNLOADS
async def test_an_unload_canceled_while_writing_reports_it(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    # Held once the first unload event is on its way.
    with pytest.raises(PartialDownloadError, match="was canceled") as error:
        await _cancel(monkeypatch, _Bus(_property_write), scope)
    assert error.value.unload
    assert isinstance(error.value.__cause__, asyncio.CancelledError)


@_UNLOADS
async def test_an_unload_that_fails_while_writing_reports_it(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    def lost(what: Any) -> bool:
        if _property_write(what):
            raise ManagementConnectionError("connection lost")
        return False

    with pytest.raises(PartialDownloadError, match="connection lost") as error:
        await _download(monkeypatch, _Bus(lost), scope)
    assert error.value.unload


@_UNLOADS
async def test_an_unload_that_ends_before_writing_is_reported_as_it_is(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    def absent(what: Any) -> bool:
        if what == "open 1":
            raise ManagementConnectionError("no device")
        return False

    with pytest.raises(ManagementConnectionError, match="no device"):
        await _download(monkeypatch, _Bus(absent), scope)
    with pytest.raises(asyncio.CancelledError):
        await _cancel(monkeypatch, _Bus(lambda what: what == "open 1"), scope)


@pytest.mark.parametrize("canceled", [True, False])
async def test_an_unload_that_ends_after_its_procedure_reports_it(
    monkeypatch: pytest.MonkeyPatch, canceled: bool
) -> None:
    """The application is gone, only the address was still to be unloaded."""
    dl = importlib.import_module("xknxeditor.download.download")
    bus = _Bus(lambda what: what == "after")

    async def after(*_args: Any, **_options: Any) -> None:
        if not canceled:
            raise ProgrammingModeError("No device is in programming mode.")
        await bus.step("after")

    monkeypatch.setattr(dl, "_after_unload_procedure", after)
    with pytest.raises(PartialDownloadError) as error:
        await (_cancel if canceled else _download)(
            monkeypatch, bus, DownloadScope.UNLOAD_ALL
        )
    assert error.value.unload
    assert canceled or isinstance(error.value.__cause__, ProgrammingModeError)


@pytest.mark.parametrize("canceled", [True, False])
async def test_an_interrupted_download_tells_whether_the_tool_key_was_written(
    monkeypatch: pytest.MonkeyPatch, canceled: bool
) -> None:
    """Also when a later attempt ends it: the device took the key in the first one."""
    procedure = importlib.import_module("xknxeditor.download.procedure")
    begin = procedure.LoadProcedureRunner.run
    attempts = 0

    async def run(self: Any, *args: Any) -> None:
        nonlocal attempts
        attempts += 1
        self.tool_key_loaded = self.tool_key_sent = attempts == 1
        await begin(self, *args)

    monkeypatch.setattr(procedure.LoadProcedureRunner, "run", run)

    def stop(what: Any) -> bool:
        if what == "open 2" and not canceled:
            raise ManagementConnectionError("device gone")
        return what == "open 2"

    bus = _Bus(stop)
    bus.lose_memory_writes = True
    with pytest.raises(PartialDownloadError) as error:
        await (_cancel if canceled else _download)(monkeypatch, bus)
    assert attempts == 2
    assert error.value.tool_key_loaded and error.value.tool_key_sent


async def test_no_tool_key_without_one_written(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(PartialDownloadError) as error:
        await _cancel(monkeypatch, _Bus(_memory_write))
    assert not error.value.tool_key_loaded and not error.value.tool_key_sent
