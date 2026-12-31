"""The programming LED goes off before the connection closes, whoever closes it, and a connection
opened only for it stays open that long."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx import XKNX

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.programming_led import (
    ProgrammingLedActions,
    programming_led_button,
    programming_led_state,
)
from xknxeditor.app import programming, programming_led
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.service import ConnectionState
from xknxeditor.app.plugins.connection.tests.led_bus import LedBus, no_pauses
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.tests.identification_stop_support import _WAIT
from xknxeditor.app.plugins.project.tests.programming_led_support import short_stop
from xknxeditor.download.scope import DownloadScope

from ._clicks import Clicks
from .gira_dali_window import imgui_screen
from .identification_disconnect_support import _CLOSINGS, _Monitor, _Online

_FIRST = "1.1.30"


class _LedOnline(_Online):
    """The editor connected through the connection plugin to a device with an LED."""

    leds: LedBus | None = None

    async def _open(self) -> None:
        xknx = XKNX()
        if self.leds is None:
            self.leds = LedBus(xknx)
            self.leds.add(_FIRST)
        else:
            self.leds.lost = False
            self.leds.attach(xknx)
        self.plugin._xknx = xknx
        self.plugin._interface = self.leds
        self.connection.set_connection(xknx, self.loop)
        self.plugin._state = ConnectionState.CONNECTED

    async def _connect_async(self, reopen: bool = False) -> None:
        await super()._connect_async(reopen)
        # As the plugin does, before the operation it connected for starts.
        self.connection.dispatch_connected()

    @property
    def bus_events(self) -> list[object]:
        assert self.leds is not None
        return self.leds.events

    @property
    def closed(self) -> bool:
        return "closed" in self.bus_events

    def queue_on(self, device: Any) -> QueueItem:
        item = self.operations.enqueue_action(device.node_id, "programming_mode_on")
        assert item is not None
        return item

    def lit(self) -> Any:
        device = self.new_project(address=_FIRST)
        self.finish(self.queue_on(device))
        assert self.bus_events == [(_FIRST, True)]
        self.bus_events.clear()
        return device


@pytest.fixture(name="editor")
def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_LedOnline]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(session_module, "BusmonitorConnection", _Monitor)
    no_pauses(monkeypatch)
    # The editor tries only once, and a busy runner may stall for seconds. A test with a silent
    # device shortens this (:func:`short_stop`).
    monkeypatch.setattr(programming_led, "STOP_TIMEOUT", _WAIT)
    editor = _LedOnline(tmp_path, monkeypatch)
    editor.told = []  # type: ignore[attr-defined]
    editor.api.warn = editor.told.append  # type: ignore[attr-defined]
    yield editor
    editor.end()


def _led(editor: _LedOnline) -> programming_led.Led | None:
    return editor.connection.programming_led.led


@pytest.mark.parametrize("closing", _CLOSINGS)
def test_it_goes_off_before_the_connection_closes(
    editor: _LedOnline, closing: str
) -> None:
    editor.lit()
    close = cast("Callable[[_Online], object]", _CLOSINGS[closing][0])
    close(editor)
    editor.until(lambda: editor.closed)
    assert editor.bus_events == [(_FIRST, False), "closed"]
    assert _led(editor) is None
    assert not cast(Any, editor).told


def test_a_device_that_does_not_answer_holds_the_disconnect_up_only_briefly(
    editor: _LedOnline, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.lit()
    assert editor.leds is not None
    (device,) = editor.leds.devices
    device.silent = True
    started = time.monotonic()
    with short_stop(monkeypatch):
        editor.plugin.disconnect()
        editor.until(lambda: editor.closed)
    assert time.monotonic() - started < _WAIT / 4
    editor.until(lambda: bool(cast(Any, editor).told))
    (told,) = cast(Any, editor).told
    assert _FIRST in told
    led = _led(editor)
    assert led is not None and led.unconfirmed
    # Connected again, the editor makes up for it.
    device.silent = False
    editor.until(lambda: editor.plugin.state is ConnectionState.DISCONNECTED)
    editor.reconnect()
    editor.connection.dispatch_connected()
    editor.until(lambda: _led(editor) is None)
    assert not device.lit


def test_a_lost_connection_is_told_at_the_disconnect(editor: _LedOnline) -> None:
    editor.lit()
    editor.connection.dispatch_link_state(False)
    editor.plugin.disconnect()
    editor.until(lambda: editor.closed)
    assert editor.bus_events == ["closed"]
    editor.until(lambda: bool(cast(Any, editor).told))
    led = _led(editor)
    assert led is not None and led.unconfirmed


@pytest.mark.parametrize("ending", ["switched off", "time", "device does not answer"])
def test_a_connection_opened_for_it_stays_open_until_it_is_off(
    editor: _LedOnline, ending: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        programming_led, "ON_SECONDS", 0.6 if ending == "time" else 600.0
    )
    device = editor.new_project(address=_FIRST)
    plugin = editor.plugin
    # As a connection the editor opened for an operation.
    plugin._operation_open = True
    editor.finish(editor.queue_on(device))
    editor.until(lambda: editor.operations.program_queue.current is None)
    for _ in range(20):
        editor.main.drain()
        time.sleep(0.005)
    assert editor.bus_events == [(_FIRST, True)]
    assert plugin.connected
    if ending == "device does not answer":
        assert editor.leds is not None
        editor.leds.devices.clear()
    if ending != "time":
        item = editor.operations.queue_programming_led_off()
        assert item is not None
        editor.finish(item)
        assert (item.state is OperationState.FINISHED) == (ending == "switched off")
    editor.until(lambda: editor.closed)
    assert plugin._operation_users == 0


def test_a_first_attempt_that_fails_closes_the_connection(editor: _LedOnline) -> None:
    device = editor.new_project(address=_FIRST)
    editor.plugin._operation_open = True
    assert editor.leds is not None
    editor.leds.devices.clear()
    editor.finish(editor.queue_on(device))
    editor.until(lambda: editor.closed)
    assert editor.plugin._operation_users == 0


def test_a_connection_opened_for_a_download_is_left_to_it(
    editor: _LedOnline, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching the LED off again at the connect would take the bus before the download."""
    lit_at_start: list[bool] = []

    async def download(*_: Any, **__: Any) -> None:
        assert editor.leds is not None
        lit_at_start.append(editor.leds.devices[0].lit)

    monkeypatch.setattr(programming, "download_device", download)
    editor.lit()
    other = editor.add_gateway("1.1.31")
    editor.connection.dispatch_link_state(False)
    editor.plugin.disconnect()
    editor.until(lambda: editor.plugin.state is ConnectionState.DISCONNECTED)
    editor.connection.dispatch_link_state(True)
    editor.bus_events.clear()
    beside: list[bool] = []
    monkeypatch.setattr(
        editor.connection, "expire_programming_led", lambda: beside.append(True)
    )
    future = editor.connection.program_device(
        other, DownloadScope.APPLICATION, without_plugin=True
    )
    assert future is not None
    editor.until(lambda: editor.plugin.select_open)
    editor.plugin.connect_for_operation("Interface", "127.0.0.1", None)
    editor.until(future.done)
    assert future.exception() is None
    assert lit_at_start == [False]
    assert _led(editor) is None
    assert beside == []


# The button in the device view


def test_the_button_switches_and_the_view_says_so(
    editor: _LedOnline, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = editor.new_project(address=_FIRST)
    other = editor.add_gateway("1.1.31")
    switched: list[tuple[int, bool]] = []
    actions = ProgrammingLedActions(
        current=lambda: _led(editor),
        switch=lambda device, on: switched.append((device.node_id, on)),
    )
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    clicks = Clicks(monkeypatch)

    def frame(shown: Any, label: str) -> None:
        texts.clear()
        clicks.items = {label}
        imgui.new_frame()
        imgui.begin("Device")
        programming_led_button(actions, shown, first=True)
        programming_led_state(actions, shown)
        imgui.end()
        imgui.render()
        assert not clicks.items

    with imgui_screen():
        frame(device, S.BTN_PROGRAMMING_MODE)
        assert switched == [(device.node_id, True)] and texts == []
        editor.finish(editor.queue_on(device))
        frame(device, S.BTN_PROGRAMMING_MODE)
        assert switched[1:] == [(device.node_id, False)]
        assert texts[0].startswith(S.PROGRAMMING_LED_IS_ON.split("{")[0])
        # Another device shows neither.
        frame(other, S.BTN_PROGRAMMING_MODE)
        assert switched[2:] == [(other.node_id, True)] and texts == []
        editor.connection.programming_led.give_up()
        frame(device, S.BTN_PROGRAMMING_MODE)
        assert texts == [
            M.PROGRAMMING_LED_UNCONFIRMED.format(device=f"{_FIRST} {device.name}")
        ]
