"""Downloads and tests of the connection service over the real xknx, to devices behind a line
coupler. The bus is the one of :mod:`~xknxeditor.app.plugins.recover.tests._scan_bus`: its time
passes at once, and nothing is sent anywhere."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, apci, tpci

import xknxeditor.app.programming as programming
from packages.download.tests.long_frame_support import (
    LongFrameDevice,
    long_frame_application,
    long_frame_master,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.app.plugins.recover.tests._coupler_bus import LineCoupler
from xknxeditor.app.plugins.recover.tests._scan_bus import ScanBus
from xknxeditor.app.runtime.wiring import keep_failed_coupler_answers
from xknxeditor.download import route
from xknxeditor.download.scope import DownloadScope

COUPLER = "1.2.0"
# The device answers these with nothing.
_UNANSWERED = (apci.Restart, apci.MemoryWrite)


class DownloadBus(ScanBus):
    """The editor is on the main line, ``devices`` are behind the line ``coupler``."""

    def __init__(
        self, patch: pytest.MonkeyPatch, coupler: LineCoupler, *devices: str
    ) -> None:
        super().__init__(patch, {}, None)
        self.coupler = coupler
        self.memories = {address: LongFrameDevice(254) for address in devices}
        self.telegrams: list[tuple[str, str]] = []
        self.lost = 0
        # How often the coupler was asked what it passes, and what is called then.
        self.questions = 0
        self.on_question: Callable[[], None] = lambda: None
        ask_coupler = route.ask_coupler

        async def ask(*args: Any) -> route.CouplerAnswer:
            self.questions += 1
            self.on_question()
            return await ask_coupler(*args)

        patch.setattr(route, "ask_coupler", ask)
        self.xknx.current_address = IndividualAddress("1.0.250")
        self.app, image = long_frame_application(True)
        patch.setattr(programming, "_image_for", lambda *_: image)
        self.connection = ConnectionService()
        self.connection.set_logger(MagicMock())
        self.connection.set_connection(self.xknx, self.clock)
        self.connection.interface_max_apdu_length = 254
        self.connection.master = cast(Any, SimpleNamespace(raw=long_frame_master()))
        self.connection.project_device = lambda _address: object()
        self.queue = ProgramQueue(
            is_busy=lambda: self.connection.busy_for_queue(lambda: None),
            start=self._begin,
        )
        keep_failed_coupler_answers(self.connection, self.queue)

    def device(self, address: str) -> Any:
        return SimpleNamespace(
            individual_address=address,
            name=address,
            app=self.app,
            configuration_app=None,
            node_id=int(address.rsplit(".", 1)[1]),
            download_plugin_required=False,
            factory_image=None,
            second_application=None,
            dynamic_ui=None,
        )

    def _begin(self, item: QueueItem) -> Future[Any] | None:
        device = self.device(item.address)
        if item.test:
            return self.connection.evaluate_device(device, item.scope)
        return self.connection.program_device(device, item.scope)

    def run(self, *addresses: str, test: bool = False) -> list[QueueItem]:
        """Queue a download (or test) of each device and wait for the last one."""
        items = [
            QueueItem(int(a[-1]), a, a, DownloadScope.FULL, test=test)
            for a in addresses
        ]
        for item in items:
            self.queue.enqueue(item)

        async def ended() -> None:
            while self.queue.active:
                self.queue.tick()
                await asyncio.sleep(0.1)

        self.clock.run_until_complete(ended())
        for item in items:
            assert item.state is OperationState.FINISHED, item.message
        return items

    def wait(self, future: Future[Any] | None) -> Any:
        assert future is not None
        return self.clock.run_until_complete(
            asyncio.wrap_future(future, loop=self.clock)
        )

    def sent_to(self, address: str) -> list[str]:
        return [text for to, text in self.telegrams if to == address]

    async def _send(self, frame: CEMIFrame) -> None:
        data = frame.data
        assert isinstance(data, CEMILData)
        address, payload = str(data.dst_addr), data.payload
        self.telegrams.append((address, str(payload or data.tpci)))
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        device = self.memories.get(address)
        there = device is not None or (address == COUPLER and self.coupler.there)
        if not there or not isinstance(data.tpci, tpci.TDataConnected):
            return
        assert payload is not None
        if device is not None and payload.calculated_length() > self.coupler.passes:
            self.lost += 1
            return
        self._receive(data, tpci.TAck(data.tpci.sequence_number))
        if device is None:
            answer = self.coupler.answer(payload)
        elif isinstance(payload, _UNANSWERED):
            await device.send_data(payload)
            return
        else:
            answer = cast(Any, (await device.request(payload, None)).payload)
        if answer is None:
            return
        if device is not None and answer.calculated_length() > self.coupler.passes:
            self.lost += 1
            return
        self._receive(data, data.tpci, answer)
