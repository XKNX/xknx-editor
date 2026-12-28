"""The DALI (Siemens) tab as a user has it: drawn headless and used with the mouse and the keyboard,
its operations going through the real operations queue, connection service and commissioner. Only
the session with the device is replaced: its requests reach :class:`Gateway`, no bus."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx import XKNX

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import siemens_dali2
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.base.logger import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._siemens_dali_window import MODERN

MODERN_SINGLE = "M-0001_A-9A1B-02-ABCD"

_Rect = tuple[float, float, float, float]


def _varint(value: int) -> bytes:
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes((*result, value))


def _uint(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def _nested(field: int, value: bytes) -> bytes:
    return _varint((field << 3) | 2) + _varint(len(value)) + value


def _image(devices: dict[int, int], sensors: bool) -> bytes:
    """A discovery result of the devices (short address: random address)."""
    data = _uint(1, 1)
    for address, random_address in devices.items():
        row = _uint(2, address) + _uint(3, random_address) + _uint(4, 2)
        if sensors:
            row += _nested(6, _uint(1, 3) + _uint(2, 4) + _uint(3, 12))
        else:
            row += _nested(5, b"\x06\x08") + _uint(6, 26)
        data += _nested(2, row)
    return data


class Gateway:
    """A gateway with two lines, each with lamps and sensors at the short addresses 7 and 9.

    ``sent`` has every command that is not about the gateway's polling: (address of the gateway,
    line, data). ``fail`` is raised by the next command, or the next read while ``fail_reads``,
    and a command waits while ``hold`` is set."""

    def __init__(self) -> None:
        # (line, sensors) -> short address -> random address.
        self.devices = {
            (line, sensors): {7: base + 7, 9: base + 9}
            for (line, sensors), base in {
                (0, False): 0x100000,
                (0, True): 0x200000,
                (1, False): 0x300000,
                (1, True): 0x400000,
            }.items()
        }
        self.sent: list[tuple[str, int, bytes]] = []
        self.requests = 0
        self.polling = {0: 1, 1: 1}
        self.fail: BaseException | None = None
        self.fail_reads = False
        self.hold = False
        self.lamp_status = 0
        self.level = 120
        self._frame = b""
        self._selected = 0
        self._moving: int | None = None

    @property
    def commands(self) -> list[bytes]:
        return [data for _, _, data in self.sent]

    async def answer(self, read: bool) -> None:
        self.requests += 1
        while self.hold:
            await asyncio.sleep(0.001)
        if self.fail is not None and read == self.fail_reads:
            error, self.fail = self.fail, None
            raise error


class _Session:
    """The connection with the gateway at ``address``."""

    def __init__(self, gateway: Gateway, address: str, twin: bool) -> None:
        self.gateway = gateway
        self.address = address
        self.twin = twin
        self._states: dict[int, int] = {}

    def property_chunk_size(self, element_size: int) -> int:
        return max(1, 10 // element_size)

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        await self.gateway.answer(True)
        if property_id == 246:
            return bytes((5, 139, 18 if self.twin else 17, 0))
        if object_index >= 35:
            return self._classic(object_index - 35, property_id, start_index, count)
        if property_id == 54:
            return bytes((self.gateway.polling[object_index - 16],))
        return (0x1000 * (object_index * 2 + property_id - 55)).to_bytes(4, "big")

    def _classic(self, line: int, property_id: int, start: int, count: int) -> bytes:
        lamps = list(self.gateway.devices[(line, False)].items())
        table = bytearray()
        for slot in range(start - 1, start - 1 + count):
            address, random = lamps[slot] if slot < len(lamps) else (0xFF, 0xFFFFFF)
            table += {
                51: bytes((address,)),
                52: random.to_bytes(3, "big"),
                53: bytes((6, *[0xFF] * 7)),
                57: bytes((85,)),
            }[property_id]
        return bytes(table)

    async def read_user_memory(self, address: int, size: int) -> bytes:
        await self.gateway.answer(True)
        place, sensors = divmod(address // 0x1000, 2)
        image = _image(self.gateway.devices[(place - 16, bool(sensors))], bool(sensors))
        if address % 0x1000 == 0:
            return len(image).to_bytes(4, "little")
        return image[:size]

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        gateway, line, service = self.gateway, object_index - 16, data[1]
        if service == 80:
            gateway.polling[line] = data[2]
            return b"\x00"
        if not command:
            return self._state(line, data)
        gateway.sent.append((self.address, line, data))
        await gateway.answer(False)
        if service == 96:
            return b"\x00"
        self._states[service] = 2
        if service == 65:
            self._dali_frame(line, data)
        return bytes((0, service, 4))

    def _state(self, line: int, data: bytes) -> bytes:
        gateway, service = self.gateway, data[1]
        if service == 96:
            sub = data[2]
            if sub in (1, 5):
                return bytes((0, 96, sub, data[3], line))
            value = bytes((12, 34, 56, 78)) if sub == 3 else (250).to_bytes(2, "big")
            return bytes((0, 96, sub, (line << 6) | data[3])) + value
        state = self._states.get(service, 0)
        if service != 65:
            return bytes((0, service, state))
        value = gateway.lamp_status if gateway._frame[-1:] == b"\x90" else gateway.level
        return bytes((0, 65, state, 0, 0, 0, value, 0, 8, 0))

    def _dali_frame(self, line: int, data: bytes) -> None:
        """Do what a frame on the DALI line asks for, as far as it changes an address."""
        gateway = self.gateway
        frame = gateway._frame = data[8 - data[8] // 8 : 8]
        sensors = len(frame) == 3
        devices = gateway.devices[(line, sensors)]
        if (sensors and frame[1:] == b"\xfe\x14") or (not sensors and frame[1] == 128):
            gateway._moving = devices.pop(frame[0] >> 1)
        elif frame[0] == 193 and sensors and frame[1] == 8:
            assert gateway._moving is not None
            devices[frame[2]] = gateway._moving
        elif frame[0] == 183:
            assert gateway._moving is not None
            devices[frame[1] >> 1] = gateway._moving


class Editor:
    """An editor with two gateways, ``first`` and ``second``, and a connection."""

    def __init__(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch, app_id: str
    ) -> None:
        log = LogService()
        self.catalog = CatalogService(folder / "catalog.xknxcatalog")
        self.project = ProjectService(self.catalog)
        self.connection = ConnectionService()
        self.project.set_logger(Logger(log, "project"))
        self.connection.set_logger(Logger(log, "connection"))
        self.executor = MainThreadExecutor()
        api = self.api = PluginAPI(
            api_version=API_VERSION,
            project=self.project,
            catalog=self.catalog,
            connection=self.connection,
            log=log,
        )
        api.main_thread = self.executor
        self.operations = api.operations = OperationsService(api)
        api.queue_action = self.operations.enqueue_action
        self.plugin = ProjectPlugin(api)
        self.gateway = Gateway()
        self.first, self.second = (
            SimpleNamespace(
                node_id=node_id,
                name=name,
                individual_address=address,
                app=SimpleNamespace(id=app_id),
            )
            for node_id, name, address in (
                (3, "Gateway", "1.1.20"),
                (4, "Other", "1.1.21"),
            )
        )
        self.shown: Any = self.first
        devices = self.devices = {3: self.first, 4: self.second}
        monkeypatch.setattr(self.project, "find_device_by_node_id", devices.get)
        monkeypatch.setattr(
            type(self.project), "devices", property(lambda _: [*devices.values()])
        )
        # The sessions opened, by the address of the device.
        self.sessions: list[str] = []

        async def session(
            _xknx: XKNX, address: str, _security: object, op: Any, **_: Any
        ) -> Any:
            self.sessions.append(address)
            twin = "-9A1C-" in self.shown.app.id
            return await op(_Session(self.gateway, address, twin))

        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.run_siemens_dali_operation", session
        )
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._set_connection("_loop", self._loop)
        self._xknx = XKNX()
        self.connect()

    def _set_connection(self, name: str, value: object) -> None:
        setattr(self.connection, name, value)

    def connect(self) -> None:
        self._set_connection("_xknx", self._xknx)

    def disconnect(self) -> None:
        self._set_connection("_xknx", None)

    @property
    def last(self) -> QueueItem:
        return self.operations.program_queue.history[0]

    def close(self) -> None:
        self.gateway.hold = False
        self._wait(lambda: not self.operations.program_queue.active)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)
        self._loop.close()
        self.project.close()

    def step(self) -> None:
        self.executor.drain()
        self.operations.program_queue.tick()

    def _wait(self, done: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 20
        while not done():
            assert time.monotonic() < deadline, "the operation did not end"
            self.step()
            time.sleep(0.001)


class Window(Editor):
    """The editor's window with the tab of the device ``shown``."""

    def __init__(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch, app_id: str
    ) -> None:
        super().__init__(folder, monkeypatch, app_id)
        self.texts: list[str] = []
        self._items: list[tuple[tuple[str, ...], str, _Rect]] = []
        self._ids: list[str] = []
        self._record(monkeypatch)
        self.frame(3)

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def wrap(name: str, wrapper: Callable[..., Any]) -> None:
            real = getattr(imgui, name)

            def call(*args: Any, **kwargs: Any) -> Any:
                return wrapper(real, *args, **kwargs)

            monkeypatch.setattr(imgui, name, call)

        def push(real: Any, key: Any) -> None:
            self._ids.append(str(key))
            real(key)

        def pop(real: Any) -> None:
            self._ids.pop()
            real()

        def item(real: Any, label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._items.append(
                (tuple(self._ids), label, (low.x, low.y, high.x, high.y))
            )
            return result

        def text(real: Any, shown: str) -> None:
            self.texts.append(shown)
            real(shown)

        def colored(real: Any, color: Any, shown: str) -> None:
            self.texts.append(shown)
            real(color, shown)

        wrap("push_id", push)
        wrap("pop_id", pop)
        for name in (
            "button",
            "checkbox",
            "selectable",
            "input_int",
            "input_text",
            "input_float",
            "input_int4",
            "begin_combo",
            "begin_tab_item",
        ):
            wrap(name, item)
        number_field = siemens_dali2.number_field

        def number(label: str, *args: Any) -> Any:
            result = number_field(label, *args)
            # The text field in it: the range may be drawn last.
            rect = next(r for _, part, r in reversed(self._items) if part == "##number")
            self._items.append((tuple(self._ids), label, rect))
            return result

        monkeypatch.setattr(siemens_dali2, "number_field", number)
        for name in ("text", "text_unformatted", "text_disabled", "text_wrapped"):
            wrap(name, text)
        wrap("text_colored", colored)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.step()
            self.texts, self._items = [], []
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1000, 900))
            imgui.begin("Device")
            self.plugin._render_siemens_dali_tab(  # pyright: ignore[reportPrivateUsage]
                cast(Any, self.shown)
            )
            imgui.end()
            imgui.render()
            assert not self._ids

    def finish(self) -> None:
        """Until the bus operations have ended, and what they gave is shown."""
        self._wait(lambda: not self.operations.program_queue.active)
        self.frame(2)

    def wait_until(self, done: Callable[[], bool]) -> None:
        self._wait(done)

    @property
    def gateway_is_free(self) -> bool:
        return not self.operations.program_queue.active

    def show(self, device: Any) -> None:
        """Select another device in the project."""
        self.shown = device
        self.frame(2)

    def shows(self, text: str) -> bool:
        return any(text in shown for shown in self.texts)

    def rects(self, label: str, *ids: str) -> list[_Rect]:
        """Where the items ``label`` inside the id scopes ``ids`` are."""
        return [
            rect
            for stack, text, rect in self._items
            if (text if text.startswith("##") else text.partition("##")[0]) == label
            and all(i in stack for i in ids)
        ]

    def click(self, label: str, *ids: str, index: int = -1) -> None:
        """Press the item ``label`` inside the id scopes ``ids``, at its left end; the last one
        of several, or the one at ``index``."""
        found = self.rects(label, *ids)
        assert found, f"{label} {ids} is not shown: {[i[:2] for i in self._items]}"
        left, top, _, bottom = found[index]
        io = imgui.get_io()
        io.add_mouse_pos_event(left + 8, (top + bottom) / 2)
        self.frame()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frame()
        # A dialog that opened takes some frames until it has its size and place.
        self.frame(5)

    def type(self, text: str, label: str, *ids: str) -> None:
        """Replace what the number field holds by ``text``, and leave it with Enter."""
        self.click(label, *ids)
        io = imgui.get_io()
        for key in (imgui.Key.mod_ctrl, imgui.Key.a):
            io.add_key_event(key, True)
        self.frame()
        for key in (imgui.Key.a, imgui.Key.mod_ctrl):
            io.add_key_event(key, False)
        self.frame()
        self._press(imgui.Key.delete)
        if text:
            io.add_input_characters_utf8(text)
            self.frame()
        self._press(imgui.Key.enter)

    def _press(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frame()

    def choose(self, entry: str, label: str, *ids: str) -> None:
        self.click(label, *ids)
        self.click(entry)

    def scan(self) -> None:
        """Read the inventory the gateway holds."""
        modern = "-9A1" in self.shown.app.id
        self.click(
            M.E64_BUS_ACTIONS["read"] if modern else M.SIEMENS_DALI_SCAN_BUS, index=0
        )
        self.finish()

    def scan_starts(self) -> None:
        """Read the inventory, and go on without waiting for it."""
        self.click(M.E64_BUS_ACTIONS["read"], index=0)

    def select(self, *, line: int = 0, sensors: bool = False) -> None:
        if line:
            self.choose(M.DALI_CHANNEL_N.format(n=line + 1), M.DALI_CHANNEL)
        if sensors:
            self.choose(M.E64_INPUT_DEVICES, S.E64_DEVICE)


@contextmanager
def window(
    folder: Path, monkeypatch: pytest.MonkeyPatch, app_id: str = MODERN
) -> Iterator[Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_mac_osx_behaviors = False
    io.set_ini_filename("")
    shown = None
    try:
        shown = Window(folder, monkeypatch, app_id)
        yield shown
    finally:
        if shown is not None:
            shown.close()
        imgui.destroy_context(context)
        forget_shown_tab_bars()
