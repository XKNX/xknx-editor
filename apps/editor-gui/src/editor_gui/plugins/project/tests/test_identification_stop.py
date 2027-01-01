"""What the editor made blink is stopped before the project closes.

The real project, operations queue and connection service on a real bus loop; only the session with
the gateway is simulated. The test is the main thread: while a project closes, nothing else runs on
it."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.identification_stop_support import _CLOSINGS, _ecg
from editor_gui.plugins.project.ui import e64pro_bus
from editor_gui.plugins.project.ui.dali_commissioning import (
    DaliCommissioningPanel,
    _blink,
)
from editor_gui.plugins.project.ui.siemens_dali2 import SiemensDali2Panel
from xknxeditor.app import gira_gateway, identifying, programming_dali
from xknxeditor.app import settings as app_settings
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.gira_dali import GiraIdentified, gira_identifies, set_identifying
from xknxeditor.app.identifying import Identifies, IdentifyingOperation
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.identification_stop_support import (
    _WAIT,
    _Editor,
)
from xknxeditor.app.programming_dali import PreparedDaliOperation, blink_identifies
from xknxeditor.app.programming_siemens_dali2 import prepare_operation
from xknxeditor.dali.profiles import GIRA_TW

from .gira_dali_window import GiraWindow, imgui_screen

# How long a state may take on a busy runner. Longer than ``_WAIT``, which other tests also use for
# what hangs and for what has to stay well below it.
# Siemens gateways that blink only while the operation runs, and until they are stopped.
_SIEMENS_APPS = ("M-0001_A-9A1C-01-33CF", "M-0001_A-9A1C-30-B1F5")


@pytest.fixture(name="editor")
def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Editor]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    editor = _Editor(tmp_path, monkeypatch)
    yield editor
    editor.end()


@pytest.mark.parametrize("closing", _CLOSINGS)
def test_what_blinks_is_stopped_before_the_project_goes(
    editor: _Editor, closing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5), ("sensor", 0, 3), ("emergency", 0, 7))
    editor.bus.gateways["1.1.30"].sent.clear()
    open_when_sent: list[bool] = []
    session = editor.bus.session

    async def noted(*args: Any, **kwargs: Any) -> Any:
        open_when_sent.append(editor.project.is_open)
        return await session(*args, **kwargs)

    monkeypatch.setattr(programming_dali, "run_gira_dali_operation", noted)
    _CLOSINGS[closing](editor)
    assert editor.bus.sent() == [
        _ecg(5, False),
        _ecg(3, False, function=80),
        _ecg(7, False, function=3),
    ]
    assert open_when_sent == [True]
    # Once only, also when the project closes again.
    editor.project.close()
    assert len(editor.bus.sent()) == 3
    assert not editor.warnings()


def test_the_window_leaves_nothing_blinking(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both the automatic function and the button of the window."""
    device = editor.new_project()
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = editor.api
    plugin.operations = editor.operations
    with imgui_screen():
        window = GiraWindow(monkeypatch, project=editor.project)
        window.device = device
        window.run_with(plugin._run_gira_dali)

        def ended(telegrams: int) -> bool:
            # Looked at first: the frame that starts something still shows the button usable.
            sent = len(editor.bus.sent()) == telegrams
            window.frame()
            return sent and window.usable(M.DALI_BLINK)

        address = f"{M.E64_SHORT_ADDRESS} (0..63)"
        window.inputs[address] = 5
        window.frame()
        window.frame(S.GIRA_DALI_AUTO_BLINK)
        editor.until(lambda: ended(1))
        window.inputs[address] = 6
        window.frame()
        editor.until(lambda: ended(3))
        window.frame(M.GIRA_DALI_EMERGENCY_IDENT)
        assert window.clicked
        editor.until(lambda: ended(4))
        editor.project.close()
    assert editor.bus.sent() == [
        _ecg(5, True),
        _ecg(5, False),
        _ecg(6, True),
        _ecg(6, True, function=3),
        _ecg(6, False),
        _ecg(6, False, function=3),
    ]


def test_nothing_is_sent_when_nothing_blinks(editor: _Editor) -> None:
    device = editor.new_project()
    what: GiraIdentified = ("ecg", 0, 5)
    editor.blinking(device, what)
    stop = IdentifyingOperation(
        lambda programmer: set_identifying(programmer, what, False),
        gira_identifies(stop=(what,)),
    )
    editor.finish(editor.queue(device, stop))
    opened = len(editor.bus.opened)
    editor.project.close()
    assert len(editor.bus.opened) == opened
    assert editor.bus.sent() == [_ecg(5, True), _ecg(5, False)]


@pytest.mark.parametrize("reason", ["not connected", "link lost", "writes blocked"])
def test_nothing_is_sent_and_nothing_waits_when_the_bus_cannot_be_used(
    editor: _Editor, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.blinking(editor.new_project(), ("ecg", 0, 5))
    opened = len(editor.bus.opened)
    if reason == "not connected":
        editor.connection.set_connection(None, None)
    elif reason == "link lost":
        editor.connection.dispatch_link_state(False)
        assert editor.connection.interrupted
    else:
        editor.connection.block_bus_writes = True

    def waits(*_: object) -> None:
        raise AssertionError("it waited")

    monkeypatch.setattr(identifying, "wait", waits)
    monkeypatch.setattr(identifying, "_wait_until_free", waits)
    editor.project.close()
    assert len(editor.bus.opened) == opened
    # Not made up for in another project either.
    editor.connect()
    editor.connection.block_bus_writes = False
    editor.new_project("next")
    editor.project.close()
    assert len(editor.bus.opened) == opened


def test_a_gateway_that_does_not_answer_holds_closing_up_only_briefly(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert identifying.STOP_TIMEOUT <= 3
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 0.6)
    silent = editor.new_project()
    answering = editor.add_gateway("1.1.31")
    editor.blinking(silent, ("ecg", 0, 5))
    editor.blinking(answering, ("ecg", 0, 6))
    editor.bus.silent.add("1.1.30")
    started = time.monotonic()
    editor.project.close()
    # Far from the time the gateway would have been waited for.
    assert time.monotonic() - started < _WAIT / 2
    # Given up before the project was closed, and the other gateway still got its stop.
    assert editor.bus.canceled == ["1.1.30"]
    assert editor.bus.sent() == [_ecg(5, True)]
    assert editor.bus.sent("1.1.31") == [_ecg(6, True), _ecg(6, False)]
    assert len(editor.warnings()) == 1


def test_a_running_start_is_followed_by_its_stop(editor: _Editor) -> None:
    """The start is on its way to the gateway when the project closes."""
    device = editor.new_project()
    sending = threading.Event()
    go = asyncio.Event()

    async def op(programmer: Any) -> None:
        await set_identifying(programmer, ("ecg", 0, 5), True)
        sending.set()
        await go.wait()

    editor.queue(
        device, IdentifyingOperation(op, gira_identifies(start=[("ecg", 0, 5)]))
    )
    assert sending.wait(_WAIT)
    editor.loop.call_soon_threadsafe(editor.loop.call_later, 0.05, go.set)
    editor.project.close()
    assert editor.bus.sent() == [_ecg(5, True), _ecg(5, False)]


def test_a_start_still_connecting_sends_nothing_any_more(editor: _Editor) -> None:
    device = editor.new_project()
    hold = editor.bus.hold = asyncio.Event()
    running = editor.blink(device, ("ecg", 0, 5))
    waiting = editor.blink(device, ("ecg", 0, 6))
    editor.until(lambda: editor.bus.opened == ["1.1.30"])
    editor.project.close()
    editor.loop.call_soon_threadsafe(hold.set)
    editor.finish(running)
    editor.finish(waiting)
    assert editor.bus.opened == ["1.1.30"]
    assert not editor.bus.sent()


def test_a_start_waiting_for_its_connection_is_not_sent_for_a_closed_project(
    editor: _Editor,
) -> None:
    """A connection opened for the operation comes too late: its project is closed."""
    device = editor.new_project()
    editor.connection.set_connection(None, None)
    opening: Any = Future()
    released: list[bool] = []
    editor.connection.operation_connector = cast(
        Any,
        SimpleNamespace(
            open=lambda: opening,
            release=lambda: released.append(True),
            opened_for_operations=lambda: False,
            submit=editor.main.submit,
        ),
    )
    item = editor.blink(device, ("ecg", 0, 5))
    editor.main.drain()
    editor.project.close()
    editor.connect()
    opening.set_result(None)
    editor.finish(item)
    assert not editor.bus.opened
    assert released


def test_a_connection_opened_for_operations_is_used_without_the_main_thread(
    editor: _Editor,
) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))

    def unexpected() -> Any:
        raise AssertionError("the main thread waits for the project to close")

    editor.connection.operation_connector = cast(
        Any,
        SimpleNamespace(
            open=unexpected,
            release=unexpected,
            opened_for_operations=lambda: True,
            submit=editor.main.submit,
        ),
    )
    editor.project.close()
    assert editor.bus.sent() == [_ecg(5, True), _ecg(5, False)]


@pytest.mark.parametrize("change", ["address", "deleted"])
def test_another_device_gets_no_stop(editor: _Editor, change: str) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    opened = len(editor.bus.opened)
    if change == "address":
        editor.renumber(device, "1.1.99")
    else:
        editor.project.remove_device(device.node_id)
    editor.project.close()
    assert len(editor.bus.opened) == opened


def test_a_long_operation_is_left_alone(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing neither cuts it off nor waits for its end."""
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 0.1)
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    done = asyncio.Event()
    ended: list[bool] = []

    async def op(_programmer: Any) -> None:
        await done.wait()
        ended.append(True)

    running = editor.queue(device, op)
    editor.until(lambda: len(editor.bus.opened) == 2)
    editor.project.close()
    assert not editor.bus.canceled
    assert len(editor.warnings()) == 1
    editor.loop.call_soon_threadsafe(done.set)
    editor.finish(running)
    assert ended
    assert editor.bus.sent() == [_ecg(5, True)]


def test_an_operation_that_stops_by_itself_does_so_before_the_project_goes(
    editor: _Editor,
) -> None:
    """The test session of a Gira gateway, an older Siemens gateway: they blink while they run."""
    device = editor.new_project()
    events: list[tuple[str, bool]] = []

    async def op(_programmer: Any) -> None:
        events.append(("start", editor.project.is_open))
        try:
            await asyncio.sleep(_WAIT)
        finally:
            await asyncio.sleep(0.02)
            events.append(("stop", editor.project.is_open))

    editor.queue(device, IdentifyingOperation(op, Identifies(until_canceled=True)))
    editor.until(lambda: bool(events))
    editor.project.close()
    assert events == [("start", True), ("stop", True)]
    assert not editor.warnings()


def test_a_refused_stop_does_not_keep_the_others_from_being_sent(
    editor: _Editor,
) -> None:
    device = editor.new_project()

    async def refused(_programmer: Any) -> None:
        raise ValueError("refused")

    async def nothing(_programmer: Any) -> None:
        pass

    starts = {"first": refused, **gira_identifies(start=[("ecg", 0, 6)]).starts}
    editor.finish(
        editor.queue(device, IdentifyingOperation(nothing, Identifies(starts)))
    )
    editor.project.close()
    assert editor.bus.sent() == [_ecg(6, False)]
    assert len(editor.warnings()) == 1


def test_an_error_does_not_keep_the_project_open(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.blinking(editor.new_project(), ("ecg", 0, 5))

    def fails(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no route")

    monkeypatch.setattr(editor.connection, "run_dali_while_closing", fails)
    editor.project.close()
    assert not editor.project.is_open


class _Commissioner:
    """An MDT, Theben or e64 Pro gateway's commissioner, which notes what it is told."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, bool]] = []

    async def blink_ecg(self, slot: int, start: bool = True) -> None:
        self.calls.append(("ecg", slot, start))

    async def blink_group(self, group: int, start: bool = True) -> None:
        self.calls.append(("group", group, start))

    async def identify_input(self, address: int, start: bool = True) -> None:
        self.calls.append(("input", address, start))


@pytest.mark.parametrize("what", ["ecg", "group", "input"])
@pytest.mark.parametrize("stopped", [False, True])
def test_the_other_gateways_are_stopped_too(
    editor: _Editor, what: Any, stopped: bool
) -> None:
    device = editor.new_project()
    gateway = editor.bus.gateways["1.1.30"] = _Commissioner()

    def operation(start: bool) -> Any:
        if what == "input":
            action = "identify" if start else "stop_identify"
            return IdentifyingOperation(
                lambda c: c.identify_input(4, start),
                programming_dali._input_identifies(4, action),
            )
        blink = {"ecg": "blink_ecg", "group": "blink_group"}[what]
        return IdentifyingOperation(
            lambda c: getattr(c, blink)(4, start), blink_identifies(what, 4, start)
        )

    editor.finish(editor.queue(device, operation(True), "dali"))
    if stopped:
        editor.finish(editor.queue(device, operation(False), "dali"))
    editor.project.close()
    assert gateway.calls == [(what, 4, True), (what, 4, False)]


def test_siemens_names_what_goes_on_blinking() -> None:
    def operation(action: Any, app_id: str) -> Any:
        return prepare_operation(app_id, action, line=0, address=7)

    older, newer = _SIEMENS_APPS
    blink = operation("blink", newer).identifies
    ((what, stop),) = blink.starts.items()
    assert stop.action == "stop" and stop.address == 7
    assert tuple(operation("stop", newer).identifies.stops) == (what,)
    assert operation("on", newer).identifies is None
    assert operation("blink", older).identifies == Identifies(until_canceled=True)


def _panel_marks(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What the operations behind the buttons of the other DALI windows say they leave."""
    monkeypatch.setattr(e64pro_bus, "prepare_workspace_operation", _e64_plan)
    device: Any = SimpleNamespace(
        node_id=3,
        app=SimpleNamespace(id=_SIEMENS_APPS[1]),
        individual_address="1.1.20",
        name="Gateway",
        binary_data=[],
    )
    marks: dict[str, Any] = {}

    def note(name: str) -> Callable[..., None]:
        return lambda _device, op, *_: marks.update({name: op.identifies})

    for start in (True, False):
        mdt = DaliCommissioningPanel(note(f"mdt {start}"))
        mdt._start(device, "blink", M.DALI_BLINK, _blink(4, start))
        siemens = SiemensDali2Panel(
            note(f"siemens {start}"),
            _project=cast(Any, SimpleNamespace(generation=1, dali_lamps=LampNumbers())),
        )
        siemens._start(device, "blink" if start else "stop", M.DALI_BLINK)
        e64pro_bus.BusView().start(
            device,
            cast(Any, SimpleNamespace(generation=1)),
            note(f"e64 {start}"),
            "identify" if start else "stop_identify",
        )
    return marks


def _e64_plan(_device: Any, action: str, *_: Any, **__: Any) -> Any:
    return PreparedDaliOperation(
        b"", cast(Any, None), True, programming_dali._input_identifies(4, action)
    )


def test_the_other_windows_say_what_they_leave_blinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marks = _panel_marks(monkeypatch)
    for window in ("mdt", "siemens", "e64"):
        started, stopped = marks[f"{window} True"], marks[f"{window} False"]
        assert len(started.starts) == 1
        assert list(stopped.stops) == list(started.starts)


def test_a_test_session_of_a_gira_gateway_ends_with_the_project() -> None:
    device: Any = SimpleNamespace(node_id=1, individual_address="1.1.1", app=None)
    project: Any = type("Project", (), {"generation": 1})()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(gira_gateway, "configuration", lambda _device: {})
        patch.setattr(gira_gateway, "device_profile", lambda _device: GIRA_TW)
        _, operation = gira_gateway.start_selection_test(
            project, device, [1], function=2, data=0
        )
    assert operation.identifies == Identifies(until_canceled=True)
