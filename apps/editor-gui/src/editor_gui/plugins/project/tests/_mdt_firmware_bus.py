"""An editor reading the firmware of a simulated MDT device: the project, the operations queue
and the connection are the real ones, over a real ``XKNX``. The device keeps every frame it gets,
so a test can tell that it was only read."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.management import management
from xknx.telegram import IndividualAddress, tpci
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    FunctionPropertyStateResponse,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyValueRead,
    PropertyValueResponse,
)

from editor_gui.concurrency import MainThreadExecutor
from editor_gui.plugins.base import API_VERSION, Logger, PluginAPI
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.tests.simulated_device import SimulatedDevice
from editor_gui.plugins.connection.write_guard import check_frame
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.program_queue import QueueItem
from editor_gui.plugins.project.service import DeviceProduct, ProjectService
from editor_gui.plugins.project.ui import mdt_firmware
from packages.vendor.tests.test_mdt_firmware import bsl_info, packets
from xknxeditor.download import management_transport, session
from xknxeditor.prod.application import Application, parse_application_xml

ADDRESS = "1.1.1"
OTHER_ADDRESS = "1.1.2"
PRODUCT = "AKD-0424R.02"
# How long a test waits for something that always comes; never how long it takes.
_WAIT = 30
_FIXTURES = Path(__file__).resolve().parents[7] / "packages/prod/tests/fixtures"


def application(identity: bytes = b"M-0083_A-0054-00") -> Application:
    xml = (_FIXTURES / "calculations_application.xml").read_bytes()
    manufacturer = identity[:6]
    xml = xml.replace(b"M-00FA_A-0001-01", identity)
    xml = xml.replace(b"M-00FA", manufacturer)
    return parse_application_xml(xml, manufacturer.decode())[0]


class MdtDevice(SimulatedDevice):
    """Answers the reads of the version (4.10) and the identity of an LED controller. From request
    number ``fails_from`` on it does what ``failure`` says: stay silent, drop the connection
    (``"hang up"``: after it acknowledged the request), or wait until the test lets it go on."""

    def __init__(self, xknx: XKNX, address: str = ADDRESS) -> None:
        super().__init__(xknx, address)
        self.properties = {
            12: b"\x00\x83",
            15: bytes(8) + b"\x00\x4a",
            25: b"\x08\x83",
            78: bytes.fromhex("000000000340"),
        }
        self.identity: list[bytes] | None = packets(bsl_info())
        self.failure = ""
        self.fails_from = 0
        self.requests = 0
        # Block Bus Writes, which the editor's own interfaces look at for every frame.
        self.writes_blocked: Callable[[], bool] = lambda: False
        self.waiting = threading.Event()
        self._held: list[Callable[[], None]] = []

    def fail(self, how: str, request: int) -> None:
        self.failure, self.fails_from, self.requests = how, request, 0

    def work(self) -> None:
        self.failure = ""

    def go_on(self) -> None:
        """On the bus loop: answer what was held back, and everything after it."""
        self.failure = ""
        held, self._held = self._held, []
        for answer in held:
            answer()

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        check_frame(self.writes_blocked, cemi)
        data = cemi.data
        assert isinstance(data, CEMILData)
        if isinstance(data.tpci, tpci.TDataConnected) and data.payload is not None:
            self.requests += 1
            gone = self.failure in ("silent", "drop", "hang up") and (
                self.requests >= self.fails_from
            )
            # Nothing comes any more, so there is nothing to wait for; an answer that does
            # come is never cut off by a slow computer.
            waited = 0.001 if gone else 60.0
            management.MANAGEMENT_ACK_TIMEOUT = waited  # pyright: ignore[reportConstantRedefinition]
            management.MANAGEMENT_CONNECTION_TIMEOUT = waited  # pyright: ignore[reportConstantRedefinition]
        await super().send_cemi(cemi)

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TConnect):
            self._sequence = 0
        control, payload = frame.tpci, frame.payload
        if not isinstance(control, tpci.TDataConnected) or payload is None:
            return
        failure = self.failure if self.requests >= self.fails_from else ""
        if failure == "silent":
            return
        if failure == "hang up":
            self._send(tpci.TAck(control.sequence_number))
        if failure in ("drop", "hang up"):
            self._send(tpci.TDisconnect())
            return

        def answer() -> None:
            self._send(tpci.TAck(control.sequence_number))
            response = self._response(payload)
            if response is not None:
                self._answer(response)

        if failure == "wait":
            self._held.append(answer)
            self.waiting.set()
        else:
            answer()

    def _response(self, payload: APCI) -> APCI | None:
        if isinstance(payload, PropertyValueRead):
            data = self.properties.get(payload.property_id, b"")
            return PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                count=1 if data else 0,
                start_index=payload.start_index,
                data=data,
            )
        if isinstance(payload, PropertyDescriptionRead):
            return PropertyDescriptionResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                type_=62,
                max_count=0 if self.identity is None else 1,
            )
        if isinstance(payload, FunctionPropertyCommand) and self.identity is not None:
            return FunctionPropertyStateResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                return_code=0,
                data=self.identity[payload.data[2]],
            )
        return None


def not_a_read(frame: CEMILData) -> bool:
    """Whether ``frame`` is anything but opening, keeping and closing a connection, reading a
    property, or MDT's identity request (command 11h with the number of the part)."""
    payload = frame.payload
    if payload is None:
        return not isinstance(
            frame.tpci, tpci.TConnect | tpci.TDisconnect | tpci.TAck | tpci.TNak
        )
    if type(payload) is FunctionPropertyCommand:
        return not (
            (payload.object_index, payload.property_id) == (0, 242)
            and len(payload.data) == 3
            and payload.data[:2] == b"\x00\x11"
        )
    return type(payload) not in (PropertyValueRead, PropertyDescriptionRead)


class FirmwareEditor:
    """The services of an editor with one MDT device in its project, connected to it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.log = LogService()
        self.catalog = CatalogService(folder / "catalog.xknxcatalog")
        self.project = ProjectService(self.catalog)
        self.project.set_logger(Logger(self.log, "project"))
        self.connection = ConnectionService()
        self.connection.set_logger(Logger(self.log, "connection"))
        self.main_thread = MainThreadExecutor()
        self.api = PluginAPI(
            API_VERSION,
            self.project,
            self.catalog,
            self.connection,
            self.log,
            main_thread=self.main_thread,
        )
        self.operations = OperationsService(self.api)
        self.project.new(folder / "project.xknx")
        self.node = self.add_device(ADDRESS)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self.device = self.on_bus(self._connect())
        # Every device there was, to look at what they all got.
        self.devices = [self.device]

    async def _connect(self) -> MdtDevice:
        xknx = XKNX()
        xknx.current_address = IndividualAddress("1.1.250")
        self.connection.set_connection(xknx, self._loop)
        device = MdtDevice(xknx)
        device.writes_blocked = self.connection.writes_blocked
        return device

    def on_bus(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(_WAIT)

    def let_go_on(self) -> None:
        async def go_on() -> None:
            self.device.go_on()

        self.on_bus(go_on())

    def move_device(self, address: str) -> None:
        """Another device answers from now on, at ``address``."""
        assert self.connection.xknx is not None
        self.device = MdtDevice(self.connection.xknx, address)
        self.devices.append(self.device)

    def add_device(
        self,
        address: str,
        app: Application | None = None,
        order_number: str = PRODUCT,
        product_ref: str = "P-1",
    ) -> int:
        node = self.project.add_device(
            product_ref,
            "HP-1",
            "LED Controller",
            app or application(),
            address=int(address.rpartition(".")[2]),
            product=DeviceProduct(order_number=order_number),
        )
        assert node is not None
        self.give_address(node, address)
        device = self.project.find_device_by_node_id(node)
        assert device is not None
        assert (device.individual_address, device.order_number) == (
            address,
            order_number,
        )
        return node

    def give_address(self, node: int, address: str) -> None:
        device = self.project.find_device_by_node_id(node)
        assert device is not None
        if (old := device.individual_address or "") != address:
            assert self.project.set_device_individual_address(node, old, address)

    def store_catalog(self, data: bytes) -> None:
        """A firmware catalog in the project file, as another program could have left it."""
        self.project._svc.set_project_user_file(
            self.project._pid, "MDT-Firmware-Catalog.json", data, label="Catalog"
        )
        self.project._bump(structural=False)

    def frame(self) -> None:
        """What the editor does in every frame besides drawing."""
        self.main_thread.drain()
        self.operations.tick()

    def wait(self, until: Callable[[], bool]) -> None:
        deadline = time.monotonic() + _WAIT
        while not until():
            assert time.monotonic() < deadline
            self.frame()
            time.sleep(0.001)

    def wait_for(self, item: QueueItem | None) -> QueueItem:
        assert item is not None and item.ended is not None
        self.wait(item.ended.done)
        return item

    def read(self) -> QueueItem:
        return self.wait_for(self.operations.enqueue_action(self.node, "mdt_firmware"))

    def start_and_hold(
        self, start: Callable[[], QueueItem | None], request: int = 3
    ) -> QueueItem:
        """The read ``start`` starts, waiting for an answer of the device."""
        self.device.fail("wait", request)
        self.device.waiting.clear()
        item = start()
        assert item is not None
        self.wait(self.device.waiting.is_set)
        return item

    def stored(self) -> tuple[int, int]:
        """Changes with everything the user could undo or would have to save."""
        return self.project.cursor, self.project.revision

    def close(self) -> None:
        self.project.close()
        self.catalog.close_snapshot_catalog()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(_WAIT)
        self._loop.close()


@contextmanager
def firmware_editor(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FirmwareEditor]:
    """The editor for a fixture. At the end it fails when a device got anything but a read."""
    # Restored at the end: the device shortens them once it stays silent.
    for name in ("MANAGEMENT_ACK_TIMEOUT", "MANAGEMENT_CONNECTION_TIMEOUT"):
        monkeypatch.setattr(management, name, getattr(management, name))

    async def connect(xknx: XKNX, address: IndividualAddress) -> Any:
        # Without the pause between two requests, which a real bus needs.
        connection = await xknx.management.connect(address, rate_limit=0)
        return session.XknxBusConnection(connection)

    monkeypatch.setattr(session, "connect", connect)
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0)
    editor = FirmwareEditor(folder)
    try:
        yield editor
    finally:
        editor.close()
    written = [f for d in editor.devices for f in d.frames if not_a_read(f)]
    assert not written, f"not only read: {written}"


class FirmwareWindow:
    """The firmware part of Plugin Config, drawn and clicked with the mouse."""

    def __init__(self, editor: FirmwareEditor, monkeypatch: pytest.MonkeyPatch) -> None:
        self.editor = editor
        self.panel = mdt_firmware.MdtFirmwarePanel(editor.operations.enqueue_action)
        self.node = editor.node
        self.texts: list[str] = []
        self._buttons: dict[str, tuple[float, float]] = {}
        self._mouse = (-1.0, -1.0)
        real_button, real_text = imgui.button, imgui.text_wrapped

        def button(label: str, *args: Any) -> bool:
            clicked = real_button(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._buttons[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            return clicked

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            real_text(text)

        monkeypatch.setattr(imgui, "button", button)
        monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
        self._context = imgui.create_context()
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1000, 1000)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def draw(self) -> list[str]:
        """The texts shown for the device chosen, after a frame of the editor."""
        self.editor.frame()
        self.texts = []
        self._buttons = {}
        device = self.editor.project.find_device_by_node_id(self.node)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 1000))
        imgui.begin("Plugin Config")
        if device is not None:
            self.panel.render(device, self.editor.project, default_open=True)
        imgui.end()
        imgui.end_frame()
        return self.texts

    def click(self, label: str) -> None:
        self.draw()
        io = imgui.get_io()
        io.add_mouse_pos_event(*self._buttons[label])
        self.draw()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.draw()

    def item(self) -> QueueItem | None:
        """The newest operation, running, waiting or ended."""
        queue = self.editor.operations.program_queue
        found = [*queue.queued, *([queue.current] if queue.current else [])]
        return (found or [*queue.history, None])[0]

    def close(self) -> None:
        imgui.destroy_context(self._context)
