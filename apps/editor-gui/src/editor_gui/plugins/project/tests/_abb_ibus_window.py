"""The ABB i-bus tab as a user has it: drawn headless and used with the mouse and the keyboard,
its operations going through the real operations queue and connection service. Only the session
with the device is replaced: its requests reach :class:`IbusDevice`, no bus."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx import XKNX

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.abb_ibus_support import APP
from editor_gui.plugins.project.ui import abb_ibus as tab
from editor_gui.plugins.project.ui import tab_blocks
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.base.logger import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.abb_ibus_support import FakeDevice
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import Label, PageState, ParamValue, Row

_Rect = tuple[float, float, float, float]


class IbusDevice(FakeDevice):
    """A device with ``level`` and ``count`` to read, which each read asks for in two requests.
    ``requests`` are the telegrams it got; ``fail`` breaks the request of that number, and a
    request waits while ``hold`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.level = 40
        self.count = 3
        self.fail: dict[int, Exception] = {}
        self.hold = False
        self.requests: list[str] = []

    async def _request(self, bus: Bus, what: str) -> None:
        await bus.read(0, 1)
        self.requests.append(what)
        while self.hold:
            await asyncio.sleep(0.001)
        error = self.fail.pop(len(self.requests), None)
        if error is not None:
            raise error

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        await self._request(bus, f"read {page} {channel} {item}")
        level, count = self.level, self.count
        await self._request(bus, "read the rest")
        if page == "items":
            return PageState(
                rows={
                    "rows": [
                        Row(
                            str(n),
                            n + 1,
                            {"level": level + n, "on": False, "kind": Label("Lamp")},
                        )
                        for n in range(2)
                    ]
                }
            )
        if page == "groups":
            return PageState(
                rows={"members": [Row("0", 1, {"level": 5, "factor": 0.5, "mode": 1})]}
            )
        return PageState(
            values={"info": {"count": count, "temp": 21.5}, "item": {"value": item}}
        )

    async def run(  # pyright: ignore[reportIncompatibleMethodOverride]
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Mapping[str, Mapping[str, ParamValue]] | None = None,
        item: ParamValue | None = None,
    ) -> PageState | None:
        self.calls.append(
            ("run", page, action, channel, dict(args), row, dict(edits or {}), item)
        )
        await self._request(bus, action)
        await self._request(bus, f"{action} again")
        return None

    @property
    def ran(self) -> list[tuple[Any, ...]]:
        """The actions that reached the device."""
        return [call[1:] for call in self.calls if call[0] == "run"]


class _Programmer:
    async def read_property(self, *_: Any, **__: Any) -> bytes:
        return b"\x00"


class Editor:
    """An editor with two i-bus devices, ``first`` and ``second``, and a connection."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
        self.device = IbusDevice()
        self.first, self.second = (
            SimpleNamespace(
                node_id=node_id,
                name=name,
                individual_address=address,
                app=SimpleNamespace(id=APP),
            )
            for node_id, name, address in (
                (3, "Gateway", "1.1.20"),
                (4, "Other", "1.1.21"),
            )
        )
        self.shown: Any = self.first
        devices = {3: self.first, 4: self.second}
        monkeypatch.setattr(self.project, "find_device_by_node_id", devices.get)
        monkeypatch.setattr(
            type(self.project), "devices", property(lambda _: [*devices.values()])
        )
        monkeypatch.setattr(
            "xknxeditor.app.programming_abb_ibus.device_for",
            lambda app_id: self.device if app_id == APP else None,
        )
        # The sessions opened, by the address of the device.
        self.sessions: list[str] = []

        async def session(
            _xknx: XKNX, address: str, _security: object, op: Any, **_: Any
        ) -> Any:
            self.sessions.append(address)
            return await op(_Programmer())

        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.run_gira_dali_operation", session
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
    def panel(self) -> tab.AbbIbusPanel:
        return self.plugin._abb_ibus_panel  # pyright: ignore[reportPrivateUsage]

    @property
    def last(self) -> QueueItem:
        return self.operations.program_queue.history[0]

    def close(self) -> None:
        self.device.hold = False
        self._wait(lambda: not self.operations.program_queue.active)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(60)
        self._loop.close()
        self.project.close()

    def step(self) -> None:
        self.executor.drain()
        self.operations.program_queue.tick()

    def _wait(self, done: Callable[[], bool]) -> None:
        wait_until(done, step=self.step, pause=0.001)


class Window(Editor):
    """The editor's window with the tab of the device ``shown``."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(folder, monkeypatch)
        self.texts: list[str] = []
        # What the fields for whole numbers hold.
        self.numbers: list[str] = []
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
            if label == "##number":
                self.numbers.append(args[0])
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._items.append(
                (tuple(self._ids), label, (low.x, low.y, high.x, high.y))
            )
            return result

        def text(real: Any, shown: str) -> None:
            self.texts.append(shown)
            real(shown)

        wrap("push_id", push)
        wrap("pop_id", pop)
        for name in (
            "button",
            "checkbox",
            "selectable",
            "input_int",
            "input_text",
            "input_double",
            "begin_combo",
            "begin_tab_item",
        ):
            wrap(name, item)
        number_field = tab_blocks.number_field

        def number(label: str, *args: Any) -> Any:
            result = number_field(label, *args)
            # The text field in it: the range may be drawn last.
            rect = next(r for _, part, r in reversed(self._items) if part == "##number")
            self._items.append((tuple(self._ids), label, rect))
            return result

        monkeypatch.setattr(tab_blocks, "number_field", number)
        for name in ("text", "text_wrapped"):
            wrap(name, text)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.step()
            self.texts, self.numbers, self._items = [], [], []
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1000, 900))
            imgui.begin("Device")
            self.plugin._render_abb_ibus_tab(  # pyright: ignore[reportPrivateUsage]
                cast(Any, self.shown)
            )
            imgui.end()
            imgui.render()
            assert not self._ids

    def finish(self) -> None:
        """Until the bus operations have ended, and what they gave is shown."""
        self._wait(lambda: not self.operations.program_queue.active)
        self.frame(2)

    def wait_for(self, requests: int) -> None:
        """Until the device got so many requests."""
        self._wait(lambda: len(self.device.requests) >= requests)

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

    def click(self, label: str, *ids: str) -> None:
        """Press the item ``label`` inside the id scopes ``ids``, at its left end."""
        found = self.rects(label, *ids)
        assert found, f"{label} {ids} is not shown: {[i[:2] for i in self._items]}"
        left, top, _, bottom = found[-1]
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
        self.press(imgui.Key.delete)
        if text:
            io.add_input_characters_utf8(text)
            self.frame()
        self.press(imgui.Key.enter)

    def press(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frame()

    def choose(self, entry: str, label: str, *ids: str) -> None:
        self.click(label, *ids)
        self.click(entry)

    def open(self, page: str) -> None:
        self.click(page)

    def read(self) -> None:
        self.click(tab.S.READ)
        self.finish()

    def allow_changes(self) -> None:
        self.click(tab.S.ALLOW_CHANGES_OPTION)
        self.click(tab.S.CONTINUE)


@contextmanager
def window(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_mac_osx_behaviors = False
    io.set_ini_filename("")
    shown = None
    try:
        shown = Window(folder, monkeypatch)
        yield shown
    finally:
        if shown is not None:
            shown.close()
        imgui.destroy_context(context)
        forget_shown_tab_bars()
