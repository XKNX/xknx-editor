"""Two devices of a project have the same serial number: a download of the individual address by it asks
first, a full one gets a question for when it needs the number. With a real project, nothing reaches
a bus."""

from __future__ import annotations

from concurrent.futures import Future
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.download.scope import DownloadScope

from ._clicks import Clicks
from .project_switch_support import _FIRST, _SECOND, Editor, _frames, _popup_open
from .project_switch_support import editor as editor
from .project_switch_support import files as files

_SERIAL = bytes.fromhex("00FAD6B25D85")
# Devices share it, so a download never addresses one by it.
_UNUSABLE = bytes(6)

_ADDRESS = DownloadScope.INDIVIDUAL_ADDRESS


class _Bench:
    """Two devices with the same serial number, the second one shown."""

    def __init__(self, editor: Editor, monkeypatch: pytest.MonkeyPatch) -> None:
        self.project = editor.project
        self.plugin = editor.plugin
        self.panel = editor.configure
        self.panel._application_ready = None
        self.connection = editor.api.connection
        self.queue = self.plugin.operations.program_queue
        self.clicks = Clicks(monkeypatch, configure)
        self.warned: list[str] = []
        self.started: list[tuple[DownloadScope, bytes | None]] = []
        # Whether each was given the question for when it needs the serial number.
        self.can_ask: list[bool] = []
        real_colored = configure.imgui.text_colored

        def text_colored(color: Any, text: str) -> None:
            self.warned.append(text)
            real_colored(color, text)

        def program(
            _device: object, scope: DownloadScope, *_args: object, **options: Any
        ) -> Future[Any]:
            self.started.append((scope, options["serial_number"]))
            self.can_ask.append(options["confirm_shared_serial_number"] is not None)
            return Future()

        monkeypatch.setattr(configure.imgui, "text_colored", text_colored)
        monkeypatch.setattr(self.connection, "program_device", program)
        self.connection.use_serial_number = True
        self.store(_SERIAL, _SERIAL)
        self.project.selected_device = self.project.find_device_by_node_id(_SECOND)

    def store(self, *numbers: bytes) -> None:
        for node_id, serial in zip((_FIRST, _SECOND), numbers, strict=True):
            self.project.set_device_commissioning(
                node_id, serial_number=serial_to_project(serial)
            )

    def frames(self, count: int = 2) -> None:
        self.warned.clear()
        _frames(self.panel.render, count)

    def press(self, scope: DownloadScope) -> None:
        self.panel._download_scope = scope
        self.frames()
        self.clicks.items.add(S.BTN_PROGRAM_DEVICE)
        self.frames(3)

    def answer(self, button: str) -> None:
        self.clicks.button = button
        self.frames()


@pytest.fixture
def bench(editor: Editor, monkeypatch: pytest.MonkeyPatch) -> _Bench:
    return _Bench(editor, monkeypatch)


def _used_by(name: str) -> str:
    return M.SERIAL_NUMBER_ALREADY_USED.format(device=name)


def test_a_yes_uses_the_serial_number(bench: _Bench) -> None:
    bench.press(_ADDRESS)
    assert bench.started == []
    assert _popup_open()
    assert _used_by("1.1.1 A device 1") in bench.warned
    bench.answer(S.BTN_PROGRAM_DEVICE)
    assert bench.started == [(_ADDRESS, _SERIAL)]
    assert not _popup_open()


def test_without_the_serial_number_the_button_is_waited_for(bench: _Bench) -> None:
    bench.press(_ADDRESS)
    bench.clicks.boxes.add(S.PROGRAM_USE_SERIAL_NUMBER)
    bench.frames(1)
    bench.answer(S.BTN_PROGRAM_DEVICE)
    assert bench.started == [(_ADDRESS, None)]


def test_a_cancel_starts_nothing(bench: _Bench) -> None:
    bench.press(_ADDRESS)
    bench.answer(S.BTN_CANCEL)
    assert not _popup_open()
    assert bench.started == [] and bench.queue.history == []


@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.PARTIAL])
def test_a_full_download_starts_and_can_ask_later(
    bench: _Bench, scope: DownloadScope
) -> None:
    """The device may answer at its address. A device never loaded needs everything, so the partial
    one is full."""
    bench.press(scope)
    assert not _popup_open()
    assert bench.started == [(DownloadScope.FULL, _SERIAL)]
    assert bench.can_ask == [True]


@pytest.mark.parametrize(
    ("scope", "numbers", "setting"),
    [
        (DownloadScope.FULL, (bytes.fromhex("00FAE70AA822"), _SERIAL), True),
        (DownloadScope.FULL, (_SERIAL, _SERIAL), False),
        (DownloadScope.FULL, (_UNUSABLE, _UNUSABLE), True),
        (_ADDRESS, (_UNUSABLE, _UNUSABLE), True),
        (DownloadScope.PARAMETERS, (_SERIAL, _SERIAL), True),
    ],
    ids=[
        "another number",
        "setting off",
        "number never used",
        "address, number never used",
        "writes no address",
    ],
)
def test_any_other_download_asks_nothing(
    bench: _Bench,
    scope: DownloadScope,
    numbers: tuple[bytes, bytes],
    setting: bool,
) -> None:
    bench.store(*numbers)
    bench.connection.use_serial_number = setting
    bench.press(scope)
    assert [started for started, _serial in bench.started] == [scope]
    assert bench.can_ask == [False]
    assert not _popup_open()


@pytest.mark.parametrize("node_id", [_FIRST, _SECOND])
def test_a_linked_device_with_the_same_number_is_loaded(
    bench: _Bench, node_id: int
) -> None:
    """Also the one the serial number belongs to. Program Linked Devices opens no dialog."""
    bench.plugin._program_devices([node_id], DownloadScope.FULL)
    assert bench.started == [(DownloadScope.FULL, _SERIAL)]
    assert bench.can_ask == [True]


def test_an_address_download_whose_number_got_used_twice_while_waiting_is_refused(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.store(bytes.fromhex("00FAE70AA822"), _SERIAL)
    busy = [True]
    monkeypatch.setattr(bench.queue, "_is_busy", lambda: busy[0])
    bench.press(_ADDRESS)
    assert len(bench.queue.active) == 1
    bench.store(_SERIAL, _SERIAL)
    busy[0] = False
    bench.queue.tick()
    assert bench.started == []
    assert bench.queue.history[0].message == _used_by("1.1.1 A device 1")
