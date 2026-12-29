"""Downloads and tests of the connection service over the real xknx, to devices behind a line
coupler. The bus is the one of :mod:`~xknxeditor.app.plugins.recover.tests._scan_bus`: its time
passes at once, and nothing is sent anywhere."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, Telegram, apci, tpci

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
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.prod import Application

COUPLER = "1.2.0"
# The application program object, and a property of it with one element.
_OBJECT_TYPE, _OBJECT_INDEX, _PROPERTY = 3, 4, 200
# The device answers these with nothing.
_UNANSWERED = (apci.Restart, apci.MemoryWrite)


class _ExtendedDevice(LongFrameDevice):
    """Takes the property of the application program object over the extended services too."""

    def __init__(self, element_size: int) -> None:
        super().__init__(254)
        self.property_element_sizes[_OBJECT_INDEX, _PROPERTY] = element_size

    async def request(
        self, payload: apci.APCI, expected: type[apci.APCI] | None
    ) -> Telegram:
        if isinstance(payload, apci.PropertyExtDescriptionRead):
            return self._telegram(
                apci.PropertyExtDescriptionResponse(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    property_index=4,
                    writable=True,
                    pdt=16 + self.property_element_sizes[_OBJECT_INDEX, _PROPERTY],
                    max_nr_of_elem=1,
                )
            )
        if isinstance(payload, apci.PropertyExtValueWriteCon):
            assert payload.interface_object_type == _OBJECT_TYPE
            self.properties[_OBJECT_INDEX, payload.property_id] = payload.data
            return self._telegram(
                apci.PropertyExtValueWriteConRes(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    return_code=apci.ReturnCode.E_SUCCESS,
                    nr_of_elem=payload.nr_of_elem,
                    start_index=payload.start_index,
                )
            )
        return await super().request(payload, expected)


class DownloadBus(ScanBus):
    """The editor is on the main line, ``devices`` are behind the line ``coupler``."""

    def __init__(
        self, patch: pytest.MonkeyPatch, coupler: LineCoupler, *devices: str
    ) -> None:
        super().__init__(patch, {}, None)
        self.coupler = coupler
        self.memories: dict[str, LongFrameDevice] = {
            address: LongFrameDevice(254) for address in devices
        }
        # Addresses whose frames the interface confirms as not taken by a device.
        self.not_taken: set[str] = set()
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
        # The application of the devices that have another one.
        self._apps: dict[str, Application] = {}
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

    def add_writing_a_property(self, data: bytes, *devices: str, by_type: bool) -> None:
        """Add ``devices`` whose application writes ``data`` to a property, as one element, before
        it writes its memory: its object is given by type, or else by index."""
        # Not the cached one, as it is changed.
        app, _ = long_frame_application.__wrapped__(True)
        options, procedures = app.program.static.options, app.load_procedures
        assert options is not None and procedures is not None
        options.supports_extended_property_services = True
        control = LdCtrlWriteProp(
            obj_type=_OBJECT_TYPE if by_type else None,
            obj_idx=None if by_type else _OBJECT_INDEX,
            prop_id=_PROPERTY,
            verify=False,
            inline_data=data,
        )
        cast(list[Any], procedures.load_procedure[0].choice).insert(0, control)
        for address in devices:
            self.memories[address] = _ExtendedDevice(len(data))
            self._apps[address] = app

    def device(self, address: str) -> Any:
        return SimpleNamespace(
            individual_address=address,
            name=address,
            app=self._apps.get(address, self.app),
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
        """Queue a download (or test) of each device and wait until all have succeeded."""
        items = self.run_to_end(*addresses, test=test)
        for item in items:
            assert item.state is OperationState.FINISHED, item.message
        return items

    def run_to_end(self, *addresses: str, test: bool = False) -> list[QueueItem]:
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
        confirmed = data
        if address in self.not_taken:
            confirmed = CEMILData(
                flags=replace(data.flags, confirm_error=True),
                src_addr=data.src_addr,
                dst_addr=data.dst_addr,
                tpci=data.tpci,
                payload=payload,
            )
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=confirmed)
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
