from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from xknx import XKNX

from xknxeditor.app import programming_dali
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.gira_dali import GiraIdentified, gira_identifies, set_identifying
from xknxeditor.app.identifying import IdentifyingOperation
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.tests.waiting import wait_until

from .gira_dali_support import _gateway_app
from .gira_dali_window import Gateway

_WAIT = 60.0
# So long a silent device keeps its session, unless it is canceled.
_SILENT = 20.0


class _Bus:
    """The sessions the editor opens with devices, by individual address."""

    def __init__(self) -> None:
        self.gateways: dict[str, Any] = {}
        # Addresses that do not answer, and how many sessions were opened with each.
        self.silent: set[str] = set()
        self.opened: list[str] = []
        self.canceled: list[str] = []
        # A session waits here before anything is sent in it.
        self.hold: asyncio.Event | None = None

    async def session(
        self, _xknx: Any, address: str, _security: Any, *args: Any, **_: Any
    ) -> Any:
        self.opened.append(address)
        try:
            if address in self.silent:
                await asyncio.sleep(_SILENT)
            if self.hold is not None:
                await self.hold.wait()
            return await args[-1](self.gateways.setdefault(address, Gateway()))
        except asyncio.CancelledError:
            self.canceled.append(address)
            raise

    def sent(self, address: str = "1.1.30") -> list[bytes]:
        gateway = self.gateways.get(address)
        return [] if gateway is None else [data for _, data in gateway.sent]


class _Editor:
    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = folder
        self.bus = _Bus()
        for name in ("dali", "gira_dali", "siemens_dali"):
            monkeypatch.setattr(
                programming_dali, f"run_{name}_operation", self.bus.session
            )
        log = LogService()
        self.log = log
        self.project = ProjectService(CatalogService(folder / "catalog.xknxcatalog"))
        self.project.set_logger(Logger(log, "project"))
        self.connection = ConnectionService()
        self.connection.set_logger(Logger(log, "connection"))
        self.main = MainThreadExecutor()
        self.api = PluginAPI(
            API_VERSION,
            self.project,
            cast(Any, None),
            self.connection,
            log,
            main_thread=self.main,
        )
        self.operations = OperationsService(self.api)
        self.api.operations = self.operations
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._thread.start()
        self.connect()

    def connect(self) -> None:
        async def make() -> XKNX:
            return XKNX()

        xknx = asyncio.run_coroutine_threadsafe(make(), self.loop).result(_WAIT)
        self.connection.set_connection(xknx, self.loop)
        self.connection.state = ConnectionState.CONNECTED

    def new_project(self, name: str = "house", address: str = "1.1.30") -> Any:
        self.project.new(self.folder / f"{name}.xknx")
        return self.add_gateway(address)

    def add_gateway(self, address: str) -> Any:
        known = {d.node_id for d in self.project.devices}
        assert self.project.add_device(
            "M-0008_H-C030-1_P-1",
            "M-0008_H-C030-1_HP-C030-22-0000",
            "Gira GW",
            _gateway_app(),
        )
        (device,) = (d for d in self.project.devices if d.node_id not in known)
        self.renumber(device, address)
        return next(d for d in self.project.devices if d.individual_address == address)

    def renumber(self, device: Any, address: str) -> None:
        assert self.project.set_device_individual_address(
            device.node_id, device.individual_address, address
        )

    def queue(self, device: Any, op: Any, kind: str = "gira_dali") -> QueueItem:
        item = self.operations.enqueue_action(
            device.node_id, kind, op=op, text="Blink", writes=True
        )
        assert item is not None
        return item

    def blink(self, device: Any, *what: GiraIdentified) -> QueueItem:
        """Queue what makes ``what`` blink."""

        async def op(programmer: Any) -> None:
            for one in what:
                await set_identifying(programmer, one, True)

        return self.queue(device, IdentifyingOperation(op, gira_identifies(start=what)))

    def until(self, reached: Callable[[], bool]) -> None:
        """Draw frames until ``reached``."""

        def frame() -> None:
            self.main.drain()
            self.operations.program_queue.tick()

        wait_until(reached, step=frame, pause=0.002)

    def finish(self, item: QueueItem) -> None:
        assert item.ended is not None
        self.until(item.ended.done)

    def blinking(self, device: Any, *what: GiraIdentified) -> None:
        self.finish(self.blink(device, *what))

    def warnings(self) -> list[str]:
        return [r.event for r in self.log.get_records() if "go on blinking" in r.event]

    def end(self) -> None:
        self.project.close()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(_WAIT)
