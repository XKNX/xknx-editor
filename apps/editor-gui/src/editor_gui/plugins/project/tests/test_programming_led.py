"""The programming LED goes on to find a device, and never stays on unnoticed.

The real project, operations queue and connection service on a real bus loop; only the devices are
simulated (``led_bus``). The test is the main thread, which draws frames."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from concurrent.futures import CancelledError
from pathlib import Path
from typing import Any

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.management import management

from editor_gui import programming, programming_led
from editor_gui import settings as app_settings
from editor_gui.plugins.connection import service
from editor_gui.plugins.connection.service import LinkInfo, LocalDevice
from editor_gui.plugins.connection.tests.led_bus import LedBus, LedDevice, no_pauses
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.scope import DownloadScope

from .test_identification_stop import _CLOSINGS, _WAIT, _Editor

_FIRST, _SECOND = "1.1.30", "1.1.31"
_KEY = bytes(range(16))
_MASKS = pytest.mark.parametrize("mask", [0x0705, 0x07B0], ids=["memory", "property"])


class LedEditor(_Editor):
    """An editor with two devices in its project and on its bus. ``told`` is what the user read."""

    def __init__(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch, mask: int = 0x07B0
    ) -> None:
        super().__init__(folder, monkeypatch)
        self.told: list[str] = []
        self.api.warn = self.told.append
        self.leds = LedBus(self._xknx())
        self.first = self.new_project(address=_FIRST)
        self.second = self.add_gateway(_SECOND)
        self.at_first = self.leds.add(_FIRST, mask)
        self.at_second = self.leds.add(_SECOND, mask)
        # Connecting again uses the same devices.
        self.connect()

    def _xknx(self) -> XKNX:
        xknx = self.connection.xknx
        assert xknx is not None
        return xknx

    def connect(self) -> None:
        super().connect()
        if hasattr(self, "leds"):
            self.leds.lost = False
            self.leds.attach(self._xknx())

    @property
    def led(self) -> programming_led.Led | None:
        return self.connection.programming_led.led

    def switch(self, device: Any, on: bool = True) -> QueueItem:
        item = (
            self.operations.enqueue_action(device.node_id, "programming_mode_on")
            if on
            else self.operations.queue_programming_led_off()
        )
        assert item is not None
        self.finish(item)
        return item

    def lit(self, device: Any) -> None:
        assert self.switch(device).state is OperationState.FINISHED
        assert self.leds.lit == [device.individual_address]
        self.leds.events.clear()


@pytest.fixture(name="mask")
def _mask() -> int:
    return 0x07B0


@pytest.fixture(name="editor")
def _editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mask: int
) -> Iterator[LedEditor]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    no_pauses(monkeypatch)
    monkeypatch.setattr(programming_led, "STOP_TIMEOUT", 0.4)
    monkeypatch.setattr(programming_led, "_SCAN_SECONDS", 0.05)
    editor = LedEditor(tmp_path, monkeypatch, mask)
    yield editor
    editor.end()


def _secured(editor: LedEditor, *devices: LedDevice) -> None:
    keys = {}
    for device in devices:
        device.tool_key = _KEY
        keys[str(device.address)] = DeviceSecurity(device.address, _KEY)
    editor.connection._security_for = (  # type: ignore[method-assign]
        lambda device: keys.get(device.individual_address)
    )


@_MASKS
def test_the_led_goes_on_and_off(editor: LedEditor) -> None:
    item = editor.switch(editor.first)
    assert item.state is OperationState.FINISHED
    assert item.action is not None and item.action.text == S.BTN_PROGRAMMING_LED_ON
    assert editor.leds.events == [(_FIRST, True)]
    led = editor.led
    assert led is not None and not led.unconfirmed
    assert (led.node_id, led.address) == (editor.first.node_id, _FIRST)
    assert 595 <= led.seconds_left <= 600
    assert editor.switch(editor.first, on=False).state is OperationState.FINISHED
    assert editor.leds.events == [(_FIRST, True), (_FIRST, False)]
    assert editor.led is None
    assert editor.operations.queue_programming_led_off() is None
    assert not editor.told


@_MASKS
def test_a_secured_device_is_switched_with_its_key(editor: LedEditor) -> None:
    _secured(editor, editor.at_first)
    editor.lit(editor.first)
    assert editor.switch(editor.first, on=False).state is OperationState.FINISHED
    assert editor.leds.lit == [] and editor.led is None


@_MASKS
def test_a_secured_device_without_its_key_is_not_written(editor: LedEditor) -> None:
    """It ignores what comes in the clear, so nobody has to be alarmed."""
    editor.at_first.tool_key = _KEY
    item = editor.operations.enqueue_action(editor.first.node_id, "programming_mode_on")
    assert item is not None
    editor.finish(item)
    assert item.state is OperationState.FAILED
    assert not editor.leds.events
    assert editor.led is None
    assert not editor.told


@_MASKS
@pytest.mark.parametrize("secured", [False, True], ids=["plain", "secured"])
@pytest.mark.parametrize("closing", _CLOSINGS)
def test_it_goes_off_before_the_project_closes(
    editor: LedEditor, closing: str, secured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if secured:
        _secured(editor, editor.at_first)
    editor.lit(editor.first)
    open_then: list[bool] = []
    switch = editor.at_first.switch

    def noted(on: bool) -> None:
        open_then.append(editor.project.is_open)
        switch(on)

    monkeypatch.setattr(editor.at_first, "switch", noted)
    _CLOSINGS[closing](editor)
    assert editor.leds.events == [(_FIRST, False)]
    assert open_then == [True]
    assert editor.led is None
    editor.main.drain()
    assert not editor.told


@pytest.mark.parametrize("closing", ["open", "quit"])
def test_a_device_that_does_not_answer_holds_nothing_up_and_is_named(
    editor: LedEditor, closing: str
) -> None:
    editor.lit(editor.first)
    editor.at_first.silent = True
    started = time.monotonic()
    _CLOSINGS[closing](editor)
    assert time.monotonic() - started < 3
    # In the log at once: the window may be gone.
    (record,) = [r for r in editor.log.get_records() if "may still be on" in r.event]
    assert record.payload["address"] == _FIRST
    editor.main.drain()
    (told,) = editor.told
    assert _FIRST in told
    # Its device may take an address in the next project, where the id may be another device's.
    led = editor.led
    assert led is not None and led.unconfirmed and led.node_id is None


@pytest.mark.parametrize("reason", ["no connection", "link lost", "writes blocked"])
def test_closing_without_a_way_to_the_device_tells_at_once(
    editor: LedEditor, reason: str
) -> None:
    editor.lit(editor.first)
    frames = editor.leds.frames
    if reason == "no connection":
        editor.connection.set_connection(None, None)
    elif reason == "link lost":
        editor.connection.dispatch_link_state(False)
    else:
        editor.connection.block_bus_writes = True
    editor.project.close()
    assert editor.leds.frames == frames
    editor.main.drain()
    (told,) = editor.told
    assert _FIRST in told
    assert editor.led is not None and editor.led.unconfirmed


def _expire(editor: LedEditor, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(programming_led, "ON_SECONDS", 0.2)
    editor.lit(editor.first)


def test_it_goes_off_after_its_time(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _expire(editor, monkeypatch)
    editor.until(lambda: editor.led is None)
    assert editor.leds.events == [(_FIRST, False)]
    assert not editor.told


def test_switched_on_again_it_stays_on_longer(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _expire(editor, monkeypatch)
    monkeypatch.setattr(programming_led, "ON_SECONDS", 600.0)
    editor.lit(editor.first)
    time.sleep(0.3)
    editor.main.drain()
    assert editor.leds.lit == [_FIRST]
    assert editor.operations.program_queue.current is None


@pytest.mark.parametrize("ending", ["time", "project closed"])
def test_another_operation_that_uses_the_bus_does_not_keep_it_on(
    editor: LedEditor, ending: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recovery from the bus takes long, and a download waits behind it."""
    monkeypatch.setattr(programming_led, "_SLOT_TIMEOUT", 0.1)
    if ending == "time":
        _expire(editor, monkeypatch)
    else:
        editor.lit(editor.first)
    assert editor.connection.begin_operation("recover", "1.1.1")
    _program(editor, editor.first, DownloadScope.INDIVIDUAL_ADDRESS)
    if ending == "time":
        editor.until(lambda: editor.led is None)
        assert editor.operations.program_queue.waiting_count == 1
    else:
        editor.project.close()
    assert editor.leds.events == [(_FIRST, False)]
    assert not editor.told
    assert editor.connection.busy_operation == ("recover", "1.1.1")


def test_a_switching_off_that_cannot_start_is_told(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_couplers() -> None:
        raise ValueError("the project cannot be read")

    _expire(editor, monkeypatch)
    monkeypatch.setattr(editor.connection, "_update_installation", no_couplers)
    editor.until(lambda: bool(editor.told))
    assert editor.led is not None and editor.led.unconfirmed


def test_a_download_can_be_queued_behind_the_switching(editor: LedEditor) -> None:
    switching = editor.operations.enqueue_action(
        editor.first.node_id, "programming_mode_on"
    )
    program = _program(editor, editor.first, DownloadScope.INDIVIDUAL_ADDRESS)
    assert switching is not None and program.state is OperationState.WAITING


def test_lost_when_its_time_ends_it_goes_off_once_the_connection_is_back(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _expire(editor, monkeypatch)
    editor.connection.dispatch_link_state(False)
    editor.until(lambda: bool(editor.told))
    led = editor.led
    assert led is not None and led.unconfirmed
    assert _FIRST in editor.told[0]
    assert editor.leds.lit == [_FIRST]
    editor.connection.dispatch_link_state(True)
    editor.until(lambda: editor.led is None)
    assert editor.leds.lit == []
    assert len(editor.told) == 1


def test_another_address_or_no_device_in_the_project_changes_nothing(
    editor: LedEditor,
) -> None:
    """The LED is on at the device as it is on the bus."""
    editor.lit(editor.first)
    editor.renumber(editor.first, "1.1.77")
    editor.project.remove_device(editor.first.node_id)
    assert editor.switch(editor.first, on=False).state is OperationState.FINISHED
    assert editor.leds.events == [(_FIRST, False)]


@_MASKS
def test_two_devices_in_turn_never_both(editor: LedEditor) -> None:
    editor.lit(editor.first)
    assert editor.switch(editor.second).state is OperationState.FINISHED
    assert editor.leds.events == [(_FIRST, False), (_SECOND, True)]
    assert editor.led is not None and editor.led.address == _SECOND
    assert editor.switch(editor.first).state is OperationState.FINISHED
    assert editor.leds.lit == [_FIRST]


def test_the_second_stays_off_while_the_first_cannot_be_switched_off(
    editor: LedEditor,
) -> None:
    editor.lit(editor.first)
    editor.at_first.stuck = True
    item = editor.switch(editor.second)
    assert item.state is OperationState.FAILED
    assert item.message is not None and _FIRST in item.message
    assert editor.leds.lit == [_FIRST]
    assert editor.led is not None and editor.led.unconfirmed
    # It gives in: the second attempt works.
    editor.at_first.stuck = False
    assert editor.switch(editor.second).state is OperationState.FINISHED
    assert editor.leds.lit == [_SECOND]


def test_a_device_taken_off_the_bus_does_not_block_the_next(editor: LedEditor) -> None:
    editor.lit(editor.first)
    editor.leds.devices.remove(editor.at_first)
    # The user has to look first: it may only be hard to reach.
    item = editor.switch(editor.second)
    assert item.state is OperationState.FAILED
    label = f"{_FIRST} {editor.first.name}"
    assert (item.message or "").startswith(
        S.PROGRAMMING_LED_CHECK_FIRST.format(device=label)
    )
    assert editor.led is not None and editor.led.unconfirmed
    assert editor.switch(editor.second).state is OperationState.FINISHED
    assert editor.leds.lit == [_SECOND]
    assert all(_FIRST in told for told in editor.told)


def _program(editor: LedEditor, device: Any, scope: DownloadScope) -> QueueItem:
    item = editor.operations.enqueue_program(device.node_id, scope, origin="MCP")
    assert item is not None
    return item


@_MASKS
def test_an_address_goes_to_the_device_whose_button_is_pressed(
    editor: LedEditor,
) -> None:
    """Not to the one whose LED the editor left on."""
    editor.lit(editor.first)
    # The project has a third device, not yet on the bus with its address.
    third = editor.add_gateway("1.1.32")
    new = editor.leds.add("15.15.255", editor.at_first.mask)
    item = _program(editor, third, DownloadScope.INDIVIDUAL_ADDRESS)
    editor.until(lambda: item.waiting_for_button)
    assert editor.leds.events == [(_FIRST, False)]
    assert editor.led is None
    new.lit = True
    editor.finish(item)
    assert editor.leds.events[1] == ("15.15.255", "1.1.32")
    assert str(editor.at_first.address) == _FIRST


@pytest.mark.parametrize("stuck", [False, True])
def test_a_download_starts_only_with_the_led_off(
    editor: LedEditor, stuck: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    lit_at_start: list[list[str]] = []

    async def download(*_: Any, **__: Any) -> None:
        lit_at_start.append(editor.leds.lit)

    monkeypatch.setattr(programming, "download_device", download)
    editor.lit(editor.first)
    editor.at_first.stuck = stuck
    future = editor.connection.program_device(
        editor.second, DownloadScope.APPLICATION, without_plugin=True
    )
    assert future is not None
    error = future.exception(_WAIT)
    if stuck:
        assert isinstance(error, programming_led.ProgrammingLedStillOn)
        assert _FIRST in (editor.operations.program_error_text(error) or "")
        assert lit_at_start == []
    else:
        assert error is None
        assert lit_at_start == [[]]
    assert editor.connection.busy_operation is None


def test_it_waits_while_the_bus_is_used(editor: LedEditor) -> None:
    """As a restart or a reset does."""
    assert editor.connection.begin_operation("program", _SECOND)
    led, restart = (
        editor.operations.enqueue_action(editor.first.node_id, kind)
        for kind in ("programming_mode_on", "restart")
    )
    assert led is not None and restart is not None
    for _ in range(5):
        editor.main.drain()
        editor.operations.program_queue.tick()
    assert (led.state, restart.state) == (OperationState.WAITING,) * 2
    assert not editor.leds.events
    editor.operations.program_queue.cancel_item(restart)
    editor.connection.end_operation()
    editor.finish(led)
    assert led.state is OperationState.FINISHED
    assert editor.leds.lit == [_FIRST]


def test_it_is_refused_while_bus_writes_are_blocked(editor: LedEditor) -> None:
    editor.connection.block_bus_writes = True
    item = editor.switch(editor.first)
    assert item.state is OperationState.FAILED
    assert "Block Bus Writes" in item.message
    assert not editor.leds.events and editor.led is None


@pytest.mark.parametrize("ended", ["canceled", "project closed"])
def test_ended_while_it_goes_on_it_goes_off_again(
    editor: LedEditor, ended: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The LED is on, but the device's answer to that was lost."""
    reply = editor.at_first._reply
    lost: list[Any] = []

    def one_answer_lost(payload: Any) -> Any:
        answer = reply(payload)
        if editor.leds.lit and not lost:
            lost.append(answer)
            return None
        return answer

    monkeypatch.setattr(editor.at_first, "_reply", one_answer_lost)
    item = editor.operations.enqueue_action(editor.first.node_id, "programming_mode_on")
    assert item is not None
    editor.until(lambda: bool(lost))
    if ended == "canceled":
        editor.operations.cancel(item)
        editor.finish(item)
        assert item.state is OperationState.CANCELED
    else:
        editor.project.close()
    assert editor.leds.events == [(_FIRST, True), (_FIRST, False)]
    assert editor.led is None
    editor.main.drain()
    assert not editor.told


def test_a_project_closed_right_after_the_click_leaves_it_off(
    editor: LedEditor,
) -> None:
    """The operation is on its way to the bus loop, which has not begun it yet."""
    busy = threading.Event()
    editor.loop.call_soon_threadsafe(busy.wait, _WAIT)
    future = editor.connection.switch_programming_led_on(editor.first)
    assert future is not None
    editor.project.close()
    busy.set()
    with pytest.raises(CancelledError):
        future.result(_WAIT)
    assert not editor.leds.events
    assert editor.led is None


@pytest.mark.parametrize("same_bus", [True, False])
def test_connected_again_only_the_same_bus_is_made_up_for(
    editor: LedEditor, same_bus: bool
) -> None:
    """Another installation may have another device at the address."""
    link = LinkInfo("House", "192.0.2.1", 3671, "IpTunneling", "Udp")
    editor.connection.link_info = link
    editor.lit(editor.first)
    editor.connection.set_connection(None, None)
    editor.connection.programming_led.give_up()
    editor.connect()
    editor.connection.link_info = (
        link if same_bus else LinkInfo("Office", "192.0.2.2", 3671, "IpTunneling")
    )
    editor.connection.dispatch_connected()
    if same_bus:
        editor.until(lambda: editor.led is None)
        assert editor.leds.lit == []
    else:
        frames = editor.leds.frames
        editor.main.drain()
        time.sleep(0.2)
        assert editor.leds.frames == frames
        # Nor when the project closes: the user was told when the connection was lost.
        editor.project.close()
        assert editor.leds.frames == frames
        assert editor.leds.lit == [_FIRST]


def test_the_device_has_another_address_by_the_time_it_is_queued(
    editor: LedEditor,
) -> None:
    with pytest.raises(ValueError, match=S.DEVICE_CHANGED[:20]):
        editor.operations.enqueue_action(
            editor.first.node_id, "programming_mode_on", address="1.1.99"
        )


def test_the_own_device_of_a_usb_interface_is_refused(editor: LedEditor) -> None:
    editor.connection.local_device = LocalDevice(_FIRST)
    assert editor.connection.switch_programming_led_on(editor.first) is None
    assert _FIRST in (editor.connection.take_refusal() or "")
    assert not editor.leds.events


def test_a_missing_device_alarms_nobody(editor: LedEditor) -> None:
    editor.leds.devices.remove(editor.at_first)
    item = editor.switch(editor.first)
    assert item.state is OperationState.FAILED
    assert editor.led is None
    assert not editor.told


def test_a_reset_device_has_nothing_to_switch_off(editor: LedEditor) -> None:
    editor.lit(editor.first)
    editor.connection.programming_led.forget(_SECOND)
    assert editor.led is not None
    editor.connection.programming_led.forget(_FIRST)
    assert editor.led is None


def test_a_device_left_on_takes_no_address_of_the_next_project(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.lit(editor.first)
    editor.at_first.silent = True
    editor.project.close()
    device = editor.new_project("next", "1.1.40")
    # Only while the device is silent: one that answers has the real time for it.
    with monkeypatch.context() as patch:
        patch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.05)
        item = _program(editor, device, DownloadScope.INDIVIDUAL_ADDRESS)
        editor.finish(item)
    assert item.state is OperationState.FAILED
    assert _FIRST in (item.message or "")
    assert str(editor.at_first.address) == _FIRST
    # Reachable again, it goes off and the download waits for the button.
    editor.at_first.silent = False
    item = _program(editor, device, DownloadScope.INDIVIDUAL_ADDRESS)
    editor.until(lambda: item.waiting_for_button)
    assert editor.leds.lit == [] and editor.led is None
    editor.operations.cancel(item)
    editor.finish(item)


def test_in_the_next_project_the_led_is_known_by_its_address(editor: LedEditor) -> None:
    editor.lit(editor.first)
    editor.at_first.silent = True
    editor.project.close()
    editor.at_first.silent = False
    other = editor.new_project("next", "1.1.40")
    same = editor.add_gateway(_FIRST)
    led = editor.led
    assert led is not None
    assert not led.is_at(other) and led.is_at(same)
    assert editor.switch(same, on=False).state is OperationState.FINISHED
    assert editor.leds.lit == [] and editor.led is None


def test_a_scan_that_fails_blocks_only_the_first_attempt(
    editor: LedEditor, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scan(_address: str) -> bool:
        raise ManagementConnectionError("the coupler 1.1.0 does not answer")

    monkeypatch.setattr(service, "scans_with", lambda _xknx: scan)
    editor.lit(editor.first)
    editor.leds.devices.remove(editor.at_first)
    item = editor.switch(editor.second)
    assert item.state is OperationState.FAILED
    label = f"{_FIRST} {editor.first.name}"
    assert (item.message or "").startswith(
        S.PROGRAMMING_LED_CHECK_FIRST.format(device=label)
    )
    assert editor.switch(editor.second).state is OperationState.FINISHED


@pytest.mark.parametrize("in_programming_mode", [False, True])
def test_on_another_bus_a_download_switches_nothing_off(
    editor: LedEditor, in_programming_mode: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device at the address there is another one, unless it is the same bus after all."""
    started: list[bool] = []

    async def download(*_: Any, **__: Any) -> None:
        started.append(True)

    monkeypatch.setattr(programming, "download_device", download)
    editor.connection.link_info = LinkInfo("A", "192.0.2.1", 3671, "IpTunneling")
    editor.lit(editor.first)
    editor.connection.link_info = LinkInfo("B", "192.0.2.2", 3671, "IpTunneling")
    editor.at_first.lit = in_programming_mode
    future = editor.connection.program_device(
        editor.second, DownloadScope.APPLICATION, without_plugin=True
    )
    assert future is not None
    error = future.exception(_WAIT)
    assert editor.leds.events == []
    # The LED on the other bus is still on.
    assert editor.led is not None and editor.led.unconfirmed
    if in_programming_mode:
        assert isinstance(error, programming_led.ProgrammingLedStillOn)
        assert not started
    else:
        assert error is None and started
