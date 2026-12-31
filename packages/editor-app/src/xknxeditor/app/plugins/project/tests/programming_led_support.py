from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from xknx import XKNX

from xknxeditor.app import programming_led
from xknxeditor.app.plugins.connection import service
from xknxeditor.app.plugins.connection.tests.led_bus import LedBus
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem

from .identification_stop_support import _Editor

_FIRST, _SECOND = "1.1.30", "1.1.31"


def stop_within(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """How long the editor tries to switch an LED off before something closes. It tries only once,
    and a busy runner may stall for seconds, so only a silent device gets a short time
    (:func:`short_stop`)."""
    # The service that waits for it has the name of its own.
    for module in (programming_led, service):
        monkeypatch.setattr(module, "STOP_TIMEOUT", seconds)


@contextmanager
def short_stop(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give up soon on a device that does not answer when its LED has to go off."""
    with monkeypatch.context() as patch:
        stop_within(patch, 0.4)
        yield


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
