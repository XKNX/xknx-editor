"""The Recover window on a bus made up in the test, with a real catalog, project and connection
service: nothing is sent anywhere. The mouse is moved to what the window shows and clicked, so a
button that is off, or behind a dialog, does nothing."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.core.connection_state import XknxConnectionState
from xknx.telegram import IndividualAddress

from editor_gui.plugins.project.tests.device_config_copy_paste_support import _APP_ID
from editor_gui.plugins.recover import ui
from editor_gui.plugins.recover.plugin import RecoverPlugin
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.service import RecoverEntry
from xknxeditor.recover import (
    AppId,
    DiscoveredDevice,
    Probe,
    ProbeOutcome,
    RecoveredDevice,
    RecoveredParameters,
)

from .project_switch_support import files

__all__ = ["KNOWN", "Bus", "Window", "device_names", "files", "window"]

# What the device of the catalog's product answers.
KNOWN = AppId("M-0008", 0x7072, 0x21)
_MASK = 0x07B0


class Bus:
    """The devices on the bus, by address: the application each answers."""

    def __init__(self) -> None:
        self.devices: dict[str, AppId | None] = {}
        # Those that take the connection and then say nothing.
        self.mute: set[str] = set()
        # Called with each address before it is probed or read: it can wait or raise.
        self.before_probe: Callable[[str], None] = lambda _address: None
        self.before_read: Callable[[str], None] = lambda _address: None
        self.probed: list[str] = []
        self.read: list[tuple[str, str]] = []
        self.parameters = RecoveredParameters(values={}, unknown=[])
        # The parts each device does not give, by address.
        self.unread: dict[str, tuple[str, ...]] = {}

    async def probe(self, _xknx: XKNX, address: Any) -> Probe:
        await asyncio.to_thread(self.before_probe, str(address))
        self.probed.append(str(address))
        if str(address) not in self.devices:
            return Probe(
                ProbeOutcome.UNREADABLE
                if str(address) in self.mute
                else ProbeOutcome.SILENT
            )
        return Probe(
            ProbeOutcome.ANSWERED,
            DiscoveredDevice(str(address), _MASK),
            self.devices[str(address)],
        )

    async def recover(
        self, _xknx: XKNX, address: str, application: Any, **_kwargs: Any
    ) -> RecoveredDevice:
        await asyncio.to_thread(self.before_read, address)
        self.read.append((address, application.id))
        return RecoveredDevice(
            address=address,
            application_id=application.id,
            device_address=0x1100 + int(address.rsplit(".", 1)[1]),
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=self.parameters,
            mask_version=_MASK,
            unread=self.unread.get(address, ()),
        )


class _Chosen:
    """A file dialog the user has closed with ``path`` ("": canceled)."""

    def __init__(self, path: str | list[str]) -> None:
        self._path = path

    def ready(self, timeout: int = 20) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> Any:
        return self._path


class Window:
    def __init__(
        self, folder: Path, loop: asyncio.AbstractEventLoop, patch: pytest.MonkeyPatch
    ) -> None:
        self.folder = folder
        self.loop = loop
        self.bus = Bus()
        log = LogService()
        self.catalog = CatalogService(folder / "c.xknxcatalog")
        self.project = ProjectService(self.catalog)
        self.connection = ConnectionService()
        self.project.set_logger(Logger(log, "project"))
        self.connection.set_logger(Logger(log, "connection"))
        self.plugin = RecoverPlugin(
            PluginAPI(API_VERSION, self.project, self.catalog, self.connection, log)
        )
        self.service = self.plugin.service
        (definition,) = self.plugin.panels
        self._render = definition.render
        self.connect()
        patch.setattr(recover_service, "probe_and_identify", self.bus.probe)
        patch.setattr(recover_service, "_SEARCH_PARALLEL", 1)
        patch.setattr(recover_service, "recover_device_at", self.bus.recover)
        patch.setattr(recover_service, "_SETTLE_SECONDS", 0)
        # The online catalogs have their own tests; nothing here may reach the internet.
        patch.setattr(self.service, "_start_autofetch", lambda: None)
        # Where the controls of the last frame are, by label, and its texts.
        self._places: dict[str, imgui.ImVec2] = {}
        self.texts: list[str] = []
        self._record(patch)
        self._answers: dict[str, str | list[str]] = {}
        self.asked: list[str] = []

        def ask(title: str, *_args: Any, **_kwargs: Any) -> _Chosen:
            self.asked.append(title)
            return _Chosen(self._answers.pop(title))

        patch.setattr(ui.file_dialogs, "save_file", ask)
        patch.setattr(ui.file_dialogs, "open_file", ask)

    def _record(self, patch: pytest.MonkeyPatch) -> None:
        def place(owner: Any, name: str) -> None:
            real = getattr(owner, name)

            def control(label: str, *args: Any, **kwargs: Any) -> Any:
                result = real(label, *args, **kwargs)
                # An open drop-down is its list, no longer the field.
                if name != "begin_combo" or not result:
                    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                    self._places[label] = imgui.ImVec2(
                        (low.x + min(high.x, low.x + 40)) / 2, (low.y + high.y) / 2
                    )
                return result

            patch.setattr(owner, name, control)

        def text(owner: Any, name: str) -> None:
            real = getattr(owner, name)

            def shown(*args: Any, **kwargs: Any) -> Any:
                self.texts.append(str(args[-1]))
                return real(*args, **kwargs)

            patch.setattr(owner, name, shown)

        for name in ("button", "checkbox", "selectable"):
            place(imgui, name)
        place(ui, "begin_combo")
        for name in (
            "text",
            "text_disabled",
            "text_colored",
            "text_wrapped",
            "separator_text",
        ):
            text(imgui, name)
        text(ui, "text_clipped_tooltip")

    def connect(self) -> None:
        xknx = XKNX()
        # On the line of the devices: no coupler is asked what it passes.
        xknx.current_address = IndividualAddress("1.1.250")
        xknx.connection_manager.connection_state_changed(XknxConnectionState.CONNECTED)
        self.connection.set_connection(xknx, self.loop)

    def disconnect(self) -> None:
        self.connection.set_connection(None, None)

    def frame(self, count: int = 1) -> None:
        """Draw the window as the app does: the service first, then the panel."""
        for _ in range(count):
            self._places.clear()
            self.texts.clear()
            self.service.poll()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1600, 800))
            imgui.begin("Recover")
            self._render()
            imgui.end()
            imgui.end_frame()

    def click(self, label: str) -> None:
        self.frame(3)
        at = self._places[label]
        io = imgui.get_io()
        io.add_mouse_pos_event(at.x, at.y)
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame(2)

    def shows(self, label: str) -> bool:
        self.frame(3)
        return label in self._places

    def answer(self, button: str, path: Path | str | list[str]) -> None:
        """Click ``button``, whose file dialog is closed with ``path``."""
        self._answers[button] = str(path) if isinstance(path, Path) else path
        self.click(button)
        assert self.asked[-1:] == [button]
        self.frame(2)

    def wait(self, until: Callable[[], bool]) -> None:
        end = time.monotonic() + 20
        while not until():
            assert time.monotonic() < end, "timed out"
            time.sleep(0.002)
            self.frame()

    def finish(self) -> None:
        """Until the bus operation or search has ended."""
        self.wait(lambda: not self.service.busy)
        self.frame()

    def range(self, start: str, end: str) -> None:
        panel: Any = self._render.__self__  # type: ignore[attr-defined]
        panel._start, panel._end = start, end

    def scan(self, **devices: AppId | None) -> None:
        """Scan 1.1.1 to 1.1.9 with ``devices`` on the bus (``d3``: 1.1.3)."""
        self.bus.devices = {f"1.1.{name[1:]}": app for name, app in devices.items()}
        self.range("1.1.1", "1.1.9")
        self.click("Scan")
        self.finish()

    def read(self, **devices: AppId | None) -> None:
        """Scan ``devices`` and read those selected."""
        self.scan(**devices)
        self.click("Recover Selected")
        self.finish()

    def entry(self, address: str) -> RecoverEntry:
        return next(e for e in self.service.entries if e.address == address)

    def state(self, address: str) -> str:
        return self.service.entry_state(self.entry(address))

    def addresses(self) -> list[str]:
        """The devices listed."""
        return [entry.address for entry in self.service.entries]

    def recovered(self) -> list[str]:
        return [e.address for e in self.service.entries if e.recovered is not None]

    def in_project(self) -> list[str]:
        return sorted(device.individual_address for device in self.project.devices)

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")


def device_names(path: Path) -> list[str]:
    """The devices in a project file."""
    with contextlib.closing(sqlite3.connect(path)) as db:
        return [name for (name,) in db.execute("SELECT name FROM devices ORDER BY id")]


def variants(window: Window, patch: pytest.MonkeyPatch, *names: str) -> None:
    """The catalog has further products ``names`` with the same application."""
    real = recover_service.catalog_candidates

    def candidates(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        return [
            *found,
            *(
                dataclasses.replace(
                    found[0],
                    product_ref_id=f"{found[0].product_ref_id}-{name}",
                    order_number=name,
                )
                for name in names
                if found
            ),
        ]

    patch.setattr(recover_service, "catalog_candidates", candidates)


@pytest.fixture
def window(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Window]:
    for name in ("A.xknx", "B.xknx", "c.xknxcatalog"):
        shutil.copy(files / name, tmp_path / name)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1600, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    made = Window(tmp_path, loop, monkeypatch)
    yield made
    made.service.stop()
    made.project.close()
    made.disconnect()
    loop.call_soon_threadsafe(loop.stop)
    thread.join(10)
    loop.close()
    imgui.destroy_context(context)


assert _APP_ID.startswith("M-0008_A-7072-21-")
