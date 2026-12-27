"""The connection plugin and its service with a download that has written half of a simulated
device, to try what cuts it off."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.exceptions import CommunicationError, ManagementConnectionError
from xknx.telegram import IndividualAddress, tpci
from xknx.telegram.apci import MemoryWrite

from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from xknxeditor.app import programming
from xknxeditor.app import settings as app_settings
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.tests.simulated_device import SimulatedDevice
from xknxeditor.app.plugins.project.program_queue import ProgramQueue

_ADDRESS = "1.1.9"
_DEVICE = Device(node_id=1, name="Actuator", app=None, individual_address=_ADDRESS)
_BLOCKS = 6
_WAIT = 20


class _Device(SimulatedDevice):
    """Takes memory writes. It holds its acknowledgement of the third one back until ``go``."""

    def __init__(self, xknx: XKNX) -> None:
        super().__init__(xknx, _ADDRESS)
        self.memory: dict[int, bytes] = {}
        self.halfway = threading.Event()
        self.go = asyncio.Event()
        self.closed = False
        self._waiting: set[asyncio.Task[None]] = set()

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        if self.closed:
            raise CommunicationError("KNX/IP interface not connected")
        await super().send_cemi(cemi)

    async def stop(self) -> None:
        """The interface's side of a disconnect: nothing gets through any more."""
        self.closed = True

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TDataConnected) and isinstance(
            frame.payload, MemoryWrite
        ):
            task = asyncio.get_running_loop().create_task(self._write(frame))
            self._waiting.add(task)
            task.add_done_callback(self._waiting.discard)
            return
        super()._react(frame)

    async def _write(self, frame: CEMILData) -> None:
        payload = cast("MemoryWrite", frame.payload)
        if payload.address not in self.memory:
            self.memory[payload.address] = payload.data
        if len(self.memory) == _BLOCKS // 2:
            self.halfway.set()
            await self.go.wait()
        if not self.closed:
            self._send(tpci.TAck(cast("Any", frame.tpci).sequence_number))


async def _write_blocks(xknx: XKNX, device: Device, *_: Any, **_options: Any) -> int:
    """Stands in for the load procedure: writes the device's memory block by block."""
    address = IndividualAddress(device.individual_address)
    async with xknx.management.connection(address, rate_limit=0) as connection:
        for block in range(_BLOCKS):
            await connection.send_data(MemoryWrite(0x4000 + block, bytes([block])))
    return _BLOCKS


class _Monitor:
    """The bus monitor connection, without a gateway."""

    def __init__(self, *_: Any, **__: Any) -> None:
        pass

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass


class DownloadingEditor:
    """The connection plugin and its service, connected to a bus with the device."""

    def __init__(self) -> None:
        self.service = ConnectionService()
        self.service.set_logger(MagicMock())
        self.queue = ProgramQueue(is_busy=lambda: True, start=lambda _item: None)
        api = MagicMock()
        api.connection = self.service
        api.operations = SimpleNamespace(
            program_queue=self.queue,
            # Nothing blinks here.
            stop_identifying_first=lambda _on_main_thread: None,
        )
        api.main_thread = None
        api.project.is_open = False
        self.plugin = cast("Any", editor_session(api))
        self.window = ConnectionPlugin(self.plugin)
        self.plugin._controller_ip = "127.0.0.1"
        self.plugin._connect_async = self._connect
        self.loop = self.plugin._ensure_async_loop()
        self.connects = 0
        self.device = self.on_bus(self._open())

    def on_bus(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(_WAIT)

    async def _open(self) -> _Device:
        xknx = XKNX()
        xknx.current_address = IndividualAddress("1.1.250")
        device = _Device(xknx)
        self.plugin._xknx = xknx
        self.plugin._interface = device
        self.service.set_connection(xknx, asyncio.get_running_loop())
        self.plugin._state = ConnectionState.CONNECTED
        return device

    async def _connect(self, reopen: bool = False) -> None:
        self.connects += 1
        await self._open()

    def download(self) -> Future[Any]:
        """A download that has written half of the device."""
        future = self.service.program_device(_DEVICE)
        assert future is not None
        assert self.device.halfway.wait(_WAIT)
        return future

    def go_on(self) -> None:
        self.loop.call_soon_threadsafe(self.device.go.set)

    def settle(self) -> None:
        """Let what was started on the bus loop run, up to where it waits."""
        for _ in range(20):
            self.on_bus(asyncio.sleep(0))

    def wait_until(self, reached: Callable[[], bool]) -> None:
        async def poll() -> None:
            async with asyncio.timeout(_WAIT):
                while not reached():
                    await asyncio.sleep(0.005)

        self.on_bus(poll())

    def assert_loaded(self, download: Future[Any]) -> None:
        self.go_on()
        assert download.result(_WAIT) == _BLOCKS
        assert len(self.device.memory) == _BLOCKS

    def assert_cut_off(self, download: Future[Any]) -> None:
        """The download failed for the closed connection, the device is loaded in part."""
        device = self.device
        self.wait_until(lambda: device.closed)
        self.go_on()
        with pytest.raises(ManagementConnectionError):
            download.result(_WAIT)
        assert len(device.memory) == _BLOCKS // 2


def downloading_editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DownloadingEditor]:
    """The editor for a fixture, its bus loop stopped afterwards."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(programming, "download_device", _write_blocks)
    monkeypatch.setattr(session_module, "BusmonitorConnection", _Monitor)
    made = DownloadingEditor()
    yield made
    made.go_on()
    made.settle()
    made.loop.call_soon_threadsafe(made.loop.stop)
    made.plugin._async_thread.join(_WAIT)
