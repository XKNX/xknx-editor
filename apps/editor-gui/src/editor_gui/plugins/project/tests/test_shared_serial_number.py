"""A download that can give a device its individual address by serial number asks first when another
device of the project has the same number, and one that cannot ask is refused. With a real project,
nothing reaches a bus."""

from __future__ import annotations

from concurrent.futures import Future
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.download.scope import DownloadScope

from ._clicks import Clicks
from .project_switch_support import _FIRST, _SECOND, Editor, _frames, _popup_open
from .project_switch_support import editor as editor
from .project_switch_support import files as files

_SERIAL = bytes.fromhex("00FAD6B25D85")
# Devices share it, so a download never addresses one by it.
_UNUSABLE = bytes(6)

_BY_SERIAL = pytest.mark.parametrize(
    "scope",
    [DownloadScope.FULL, DownloadScope.PARTIAL, DownloadScope.INDIVIDUAL_ADDRESS],
)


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
        real_colored = configure.imgui.text_colored

        def text_colored(color: Any, text: str) -> None:
            self.warned.append(text)
            real_colored(color, text)

        def program(
            _device: object, scope: DownloadScope, *_args: object, **options: Any
        ) -> Future[Any]:
            self.started.append((scope, options["serial_number"]))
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


def _run(scope: DownloadScope) -> DownloadScope:
    """A device never loaded needs everything."""
    return DownloadScope.FULL if scope is DownloadScope.PARTIAL else scope


@_BY_SERIAL
def test_a_yes_uses_the_serial_number(bench: _Bench, scope: DownloadScope) -> None:
    bench.press(scope)
    assert bench.started == []
    assert _popup_open()
    assert _used_by("1.1.1 A device 1") in bench.warned
    bench.answer(S.BTN_PROGRAM_DEVICE)
    assert bench.started == [(_run(scope), _SERIAL)]
    assert not _popup_open()


@_BY_SERIAL
def test_without_the_serial_number_the_button_is_waited_for(
    bench: _Bench, scope: DownloadScope
) -> None:
    bench.press(scope)
    bench.clicks.boxes.add(S.PROGRAM_USE_SERIAL_NUMBER)
    bench.frames(1)
    bench.answer(S.BTN_PROGRAM_DEVICE)
    assert bench.started == [(_run(scope), None)]


@_BY_SERIAL
def test_a_cancel_starts_nothing(bench: _Bench, scope: DownloadScope) -> None:
    bench.press(scope)
    bench.answer(S.BTN_CANCEL)
    assert not _popup_open()
    assert bench.started == [] and bench.queue.history == []


@pytest.mark.parametrize(
    ("scope", "numbers", "setting"),
    [
        (DownloadScope.FULL, (bytes.fromhex("00FAE70AA822"), _SERIAL), True),
        (DownloadScope.FULL, (_SERIAL, _SERIAL), False),
        (DownloadScope.FULL, (_UNUSABLE, _UNUSABLE), True),
        (DownloadScope.PARAMETERS, (_SERIAL, _SERIAL), True),
    ],
    ids=["another number", "setting off", "number never used", "writes no address"],
)
def test_any_other_download_starts_right_away(
    bench: _Bench,
    scope: DownloadScope,
    numbers: tuple[bytes, bytes],
    setting: bool,
) -> None:
    bench.store(*numbers)
    bench.connection.use_serial_number = setting
    bench.press(scope)
    assert [started for started, _serial in bench.started] == [scope]
    assert not _popup_open()


@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.PARTIAL])
def test_of_several_devices_the_ones_with_the_same_number_are_refused(
    bench: _Bench, scope: DownloadScope
) -> None:
    """Program Linked Devices opens no dialog per device."""
    bench.plugin._program_devices([_FIRST, _SECOND], scope)
    assert bench.started == []
    assert [(item.state, item.message) for item in bench.queue.history] == [
        # The newest first.
        (OperationState.FAILED, _used_by("1.1.1 A device 1")),
        (OperationState.FAILED, _used_by("1.1.2 A device 2")),
    ]


def test_a_number_that_got_used_twice_while_waiting_is_refused(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.store(bytes.fromhex("00FAE70AA822"), _SERIAL)
    busy = [True]
    monkeypatch.setattr(bench.queue, "_is_busy", lambda: busy[0])
    bench.press(DownloadScope.FULL)
    assert len(bench.queue.active) == 1
    bench.store(_SERIAL, _SERIAL)
    busy[0] = False
    bench.queue.tick()
    assert bench.started == []
    assert bench.queue.history[0].message == _used_by("1.1.1 A device 1")


def test_an_answer_stays_when_a_waiting_download_is_pressed_again(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    busy = [True]
    monkeypatch.setattr(bench.queue, "_is_busy", lambda: busy[0])
    bench.plugin._program_devices([_SECOND], DownloadScope.FULL)
    bench.press(DownloadScope.FULL)
    bench.answer(S.BTN_PROGRAM_DEVICE)
    assert len(bench.queue.active) == 1
    busy[0] = False
    bench.queue.tick()
    assert bench.started == [(DownloadScope.FULL, _SERIAL)]
