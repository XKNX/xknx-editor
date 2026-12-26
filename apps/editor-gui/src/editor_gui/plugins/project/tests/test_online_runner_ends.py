"""How a script that talks to the device ends: with Block Bus Writes, errors, a lost connection,
a cancel or no end at all, and what it may store and log. The operations run through the real
queue and a real ``XKNX`` whose interface is a simulated device; no bus is involved."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMILData
from xknx.management import management
from xknx.telegram import tpci
from xknx.telegram.apci import (
    APCI,
    MemoryWrite,
    PropertyValueRead,
    Restart,
    UserMemoryWrite,
)

from editor_gui.cemi_diagnostics import DiagnosticCEMIHandler
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.service import OperationNotStarted
from editor_gui.plugins.connection.tests.simulated_device import SimulatedDevice
from editor_gui.plugins.connection.write_guard import is_bus_write_telegram
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project import program_queue
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.online_runner import OnlineButtonRunner
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    ScriptRun,
)
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.proj.core.service import DeviceKeys

APP = "M-00FA_A-0001-01-0000"
KEY = bytes.fromhex("00112233445566778899AABBCCDDEE0F")
BLOCKED = "Block Bus Writes is on"


def _ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


def _packages() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages" / "download").exists():
            return parent / "packages"
    raise FileNotFoundError("packages")


def _fake_device() -> Any:
    # By its path: a plain ``import conftest`` gets whichever conftest was imported first.
    spec = importlib.util.spec_from_file_location(
        "download_test_fakes", _packages() / "download" / "tests" / "conftest.py"
    )
    assert spec is not None and spec.loader is not None
    fakes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fakes)
    return fakes.FakeDevice(descriptor=0x07B0)


class _Device(SimulatedDevice):
    """Answers what a script asks from the model of the download tests; ``silent`` names the
    services it takes and never answers."""

    def __init__(self, xknx: XKNX, address: str) -> None:
        super().__init__(xknx, address)
        self.model = _fake_device()
        self.silent: tuple[type[APCI], ...] = ()
        self.on_request: Callable[[APCI], None] = lambda _payload: None

    @property
    def disconnects(self) -> int:
        return sum(isinstance(f.tpci, tpci.TDisconnect) for f in self.frames)

    @property
    def writes(self) -> list[CEMILData]:
        return [f for f in self.frames if is_bus_write_telegram(f.telegram())]

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TConnect):
            self._sequence = 0
        payload = frame.payload
        if payload is None:
            return
        self.on_request(payload)
        if not isinstance(frame.tpci, tpci.TDataConnected):
            return
        self._send(tpci.TAck(frame.tpci.sequence_number))
        if isinstance(payload, self.silent):
            return
        verify = self.model.properties.get((0, 14), b"\0")[0] & 4
        if isinstance(payload, Restart) or (
            isinstance(payload, MemoryWrite | UserMemoryWrite) and not verify
        ):
            self._run(self.model.send_data(payload))
            return
        self._answer(self._run(self.model.request(payload, None)).payload)

    @staticmethod
    def _run(coro: Coroutine[Any, Any, Any]) -> Any:
        """The model waits for nothing, so it ends at its first step."""
        try:
            coro.send(None)
        except StopIteration as done:
            return done.value
        raise AssertionError("the model waited")


class _Connection:
    """What the runner uses of the connection service."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop: asyncio.AbstractEventLoop | None = loop
        self.blocked = False
        self.xknx: XKNX | None = XKNX()
        self.xknx.cemi_handler = DiagnosticCEMIHandler(
            self.xknx,
            mode="tunneling",
            target="test",
            writes_blocked=lambda: self.blocked,
        )
        self.device = _Device(self.xknx, "1.1.5")
        self.master = None
        self.interface_max_apdu_length: int | None = None
        self.busy: tuple[str, str] | None = None
        self.operation_connector: Any = None
        self.security: Callable[[], DeviceSecurity | None] = lambda: None
        self.opened: Callable[[], None] = lambda: None
        self.group_keys: dict[int, bytes] = {}

    def wake_for_progress(self) -> None:
        pass

    def not_connected(self, _op: str) -> bool:
        return self.xknx is None

    def can_reach_bus(self) -> bool:
        return True

    def begin_operation(self, kind: str, address: str) -> bool:
        if self.busy is not None:
            return False
        self.busy = (kind, address)
        return True

    def end_operation(self) -> None:
        self.busy = None

    def security_for(self, _device: Any) -> DeviceSecurity | None:
        return self.security()

    def secure_group_keys(self) -> dict[int, bytes]:
        return self.group_keys

    def run_async(self, coro: Coroutine[Any, Any, Any]) -> Future[Any] | None:
        if self.loop is None:
            coro.close()
            return None
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def connect_for_operation(
        self, op: str, start: Callable[[], Future[Any] | None]
    ) -> Future[Any]:
        """The connection opens at once; ``opened`` is what happens meanwhile."""
        self.opened()
        operation = start()
        if operation is not None:
            return operation
        failed: Future[Any] = Future()
        failed.set_exception(OperationNotStarted(f"{op} could not start"))
        return failed


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()


class _Editor:
    def __init__(self, tmp_path: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.folder = tmp_path
        self.logs = LogService()
        self.project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
        self.project.set_logger(Logger(self.logs, "project"))
        self.project.new(tmp_path / "p.xknx")
        self.connection = _Connection(loop)
        self.pending: list[Callable[[], None]] = []
        self.runner = OnlineButtonRunner(
            self.project,
            cast(Any, self.connection),
            self.pending.append,
            Logger(self.logs, "project"),
        )
        self.queue = ProgramQueue(
            is_busy=lambda: self.connection.busy is not None,
            start=self.runner.start,
            generation=lambda: self.project.download_generation,
            submit=self.pending.append,
            error_text=OperationsService.program_error_text,
        )

    def add(self, script: str, address: int = 5) -> int:
        xml = (
            _packages() / "prod" / "tests" / "fixtures" / "calculations_application.xml"
        )
        text = xml.read_text(encoding="utf-8")
        escaped = script.replace("&", "&amp;").replace("<", "&lt;")
        text = text.replace("</Script>", f"{escaped}\n</Script>")
        app = parse_application_xml(text.encode(), "M-00FA")[0]
        node_id = self.project.add_device("P-1", "HP-1", "Calc", app, address=address)
        assert node_id is not None
        return node_id

    def press(self, node_id: int) -> QueueItem:
        button = UiButton(
            id=f"{APP}_B-2",
            text="Online",
            handler="handler",
            online="ConnectionOriented",
        )
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        item = QueueItem(
            node_id=node_id,
            address=device.individual_address or "",
            name="Calc",
            scope=None,
            script=ScriptRun(button),
            download_target=DownloadTarget.capture(self.project, device),
        )
        self.queue.enqueue(item)
        return item

    def frame(self) -> None:
        while self.pending:
            self.pending.pop(0)()

    def until(self, condition: Callable[[], bool]) -> None:
        # Only a hang takes this long; nothing depends on the time itself.
        deadline = time.monotonic() + 30
        while not condition():
            assert time.monotonic() < deadline, "it never ended"
            self.frame()
            time.sleep(0.005)
        self.frame()

    def finish(self, item: QueueItem) -> None:
        self.until(lambda: item in self.queue.history)

    def run(self, script: str) -> QueueItem:
        item = self.press(self.add(script))
        self.finish(item)
        return item

    def value(self, node_id: int, n: int) -> str | None:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return {p.ref_id: p.value for p in device.parameter_instance_refs}.get(_ref(n))

    def assert_free(self) -> None:
        """Nothing of the ended operation is left, and the next one runs."""
        connection = self.connection
        assert connection.busy is None
        assert connection.device.connections == connection.device.disconnects
        assert self.queue.active == []
        for node in self.project.devices:
            assert not node.script_running

    def logged(self) -> str:
        return "\n".join(f"{r.event} {r.payload}" for r in self.logs.get_records())


@pytest.fixture
def editor(tmp_path: Path, loop: asyncio.AbstractEventLoop) -> _Editor:
    return _Editor(tmp_path, loop)


def _handler(body: str) -> str:
    return f"function handler(device, online, progress, context) {{ {body} }}"


NEXT = _handler('online.connect(); progress.setText("next");')


def _assert_next_runs(editor: _Editor) -> None:
    editor.assert_free()
    for device in list(editor.project.devices):
        editor.project.remove_device(device.node_id)  # frees its address
    item = editor.press(editor.add(NEXT))
    editor.finish(item)
    assert item.state is OperationState.FINISHED, item.message
    assert item.script is not None and item.script.text == "next"
    editor.assert_free()


# --- Block Bus Writes ---------------------------------------------------------------------------

WRITES = [
    "online.writeProperty(1, 60, 0, 1, 1, [1], true);",
    "online.writeProperty(1, 60, 0, 1, 1, [1], false);",
    "online.writeMemory(256, [1, 2], true);",
    "online.writeMemory(256, [1, 2], false);",
    "online.writeUserMemory(256, [1], true);",
    "online.writeUserMemory(256, [1], false);",
    "online.invokeFunctionProperty(160, 1, [1]);",
    "online.restart();",
]


@pytest.mark.parametrize("call", WRITES)
def test_a_blocked_write_is_not_sent_and_fails_the_script(
    editor: _Editor, call: str
) -> None:
    editor.connection.blocked = True
    item = editor.run(_handler(f"online.connect(); {call}"))
    assert editor.connection.device.writes == []
    assert item.state is OperationState.FAILED
    assert item.message is not None and item.message.count(BLOCKED) == 1
    _assert_next_runs(editor)


@pytest.mark.parametrize("call", WRITES)
def test_the_same_write_is_sent_without_the_setting(editor: _Editor, call: str) -> None:
    item = editor.run(_handler(f"online.connect(); {call}"))
    assert editor.connection.device.writes
    assert item.state is OperationState.FINISHED, item.message


@pytest.mark.parametrize("after", ["", 'throw new Error("Writing failed");'])
def test_the_user_is_told_of_a_blocked_write_the_script_hides(
    editor: _Editor, after: str
) -> None:
    editor.connection.blocked = True
    node_id = editor.add(
        _handler(
            "online.connect();"
            f"try {{ {WRITES[3]} }} catch (e) {{ {after} }}"
            'progress.setText("went on");'
        )
    )
    item = editor.press(node_id)
    editor.finish(item)
    assert editor.connection.device.writes == []
    assert item.state is OperationState.FAILED
    assert item.message is not None and BLOCKED in item.message
    assert ("Writing failed" in item.message) == bool(after)
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    assert BLOCKED in device.param_errors[f"{APP}_B-2"]


def test_reads_work_with_block_bus_writes(editor: _Editor) -> None:
    editor.connection.blocked = True
    editor.connection.device.model.properties[(1, 60)] = b"\x07"
    item = editor.run(
        _handler(
            "online.connect();"
            "online.readMemory(256, 2); online.readUserMemory(256, 2);"
            "online.readFunctionProperty(160, 1, [1]);"
            "progress.setText(String(online.readProperty(1, 60, 0, 1, 1)));"
        )
    )
    assert item.state is OperationState.FINISHED, item.message
    assert item.script is not None and item.script.text == "7"


# --- How it ends --------------------------------------------------------------------------------


def test_an_error_in_the_script_ends_the_operation(editor: _Editor) -> None:
    item = editor.run(_handler('online.connect(); throw new Error("broken");'))
    assert (item.state, item.message) == (OperationState.FAILED, "broken")
    _assert_next_runs(editor)


def test_a_device_that_does_not_answer_ends_the_operation(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    node_id = editor.add(_handler("online.connect(); online.readProperty(1,60,0,1,1);"))
    editor.connection.device.silent = (PropertyValueRead,)
    item = editor.press(node_id)
    editor.finish(item)
    assert (item.state, item.message) == (
        OperationState.FAILED,
        S.DEVICE_NOT_RESPONDING,
    )
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    assert device.param_errors[f"{APP}_B-2"] == S.DEVICE_NOT_RESPONDING
    # What exactly was not answered is for the log.
    assert "Timeout while waiting for" in editor.logged()
    editor.connection.device.silent = ()
    _assert_next_runs(editor)


def test_a_value_the_device_does_not_take_is_told_as_the_script_gets_it(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The editor's text would tell to download the device, which does not repeat the write.
    model = editor.connection.device.model
    monkeypatch.setattr(model, "_store_memory", lambda _address, _data: None)
    item = editor.run(
        _handler("online.connect(); online.writeMemory(256, [1, 2], true);")
    )
    assert item.state is OperationState.FAILED
    assert item.message is not None
    assert item.message.startswith("memory verification failed at 0x0100")


def test_a_script_words_a_missing_answer_itself(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    device = editor.connection.device

    def fall_silent(payload: APCI) -> None:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
            device.silent = (PropertyValueRead,)

    device.on_request = fall_silent
    item = editor.run(
        _handler(
            "online.connect();"
            "try { online.readProperty(1, 60, 0, 1, 1); }"
            'catch (e) { throw new Error("Not read: " + e.message); }'
        )
    )
    assert item.state is OperationState.FAILED
    # The script gets the technical text, as before.
    assert item.message is not None
    assert item.message.startswith("Not read: Timeout while waiting for")


def test_a_lost_connection_ends_the_operation(editor: _Editor) -> None:
    connection = editor.connection
    loop = connection.loop

    def lose(payload: APCI) -> None:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
            connection.loop = None

    connection.device.on_request = lose
    connection.device.model.properties[(1, 60)] = b"\x07"
    item = editor.run(
        _handler(
            "online.connect(); online.readProperty(1, 60, 0, 1, 1);"
            "online.readMemory(256, 1);"
        )
    )
    assert (item.state, item.message) == (OperationState.FAILED, S.SCRIPT_NOT_CONNECTED)
    assert connection.busy is None
    # Connected again: a new connection, with nothing of the old one.
    connection.loop = loop
    connection.xknx = XKNX()
    connection.device = _Device(connection.xknx, "1.1.5")
    _assert_next_runs(editor)


def test_a_script_asked_to_cancel_ends_as_canceled(editor: _Editor) -> None:
    item = editor.press(
        editor.add(
            _handler(
                'online.connect(); progress.setText("waiting");'
                "while (!progress.isCanceled()) {}"
            )
        )
    )
    run = item.script
    assert run is not None
    editor.until(lambda: run.text == "waiting")
    editor.queue.cancel_current()
    editor.finish(item)
    assert item.state is OperationState.CANCELED
    _assert_next_runs(editor)


@pytest.mark.parametrize(
    "body",
    [
        "while (true) {}",
        "while (true) { try { online.readMemory(256, 1); } catch (e) {} }",
        "online.readProperty(1, 60, 0, 1, 1);",
    ],
    ids=["loop", "loop that catches everything", "waits for the device"],
)
def test_a_script_that_never_ends_can_be_stopped(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    monkeypatch.setattr(program_queue, "FORCE_STOP_AFTER", 0.0)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 60)
    device = editor.connection.device

    def fall_silent(payload: APCI) -> None:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
            device.silent = (PropertyValueRead,)

    device.on_request = fall_silent
    node_id = editor.add(
        _handler(f'online.connect(); progress.setText("running"); {body}')
    )
    item = editor.press(node_id)
    run = item.script
    assert run is not None
    editor.until(lambda: run.text == "running")
    editor.queue.cancel_current()
    item.force_stop()
    editor.finish(item)
    assert item.state is OperationState.CANCELED
    shown = editor.project.find_device_by_node_id(node_id)
    assert shown is not None
    assert shown.param_errors[f"{APP}_B-2"] == S.SCRIPT_ABORTED
    device.silent = ()
    _assert_next_runs(editor)


def test_a_failed_start_does_not_keep_the_bus(editor: _Editor) -> None:
    def fail() -> DeviceSecurity | None:
        raise ValueError("no key for this device")

    editor.connection.security = fail
    item = editor.run(NEXT)
    assert (item.state, item.message) == (
        OperationState.FAILED,
        "no key for this device",
    )
    editor.connection.security = lambda: None
    _assert_next_runs(editor)


# --- While the connection for it opens ----------------------------------------------------------


class _Connector:
    def opened_for_operations(self) -> bool:
        return True


def test_canceled_while_it_connects_the_script_does_not_run(editor: _Editor) -> None:
    editor.connection.operation_connector = _Connector()
    editor.connection.opened = editor.queue.cancel_current
    item = editor.run(NEXT)
    assert item.state is OperationState.CANCELED
    assert editor.connection.device.frames == []
    editor.connection.opened = lambda: None
    _assert_next_runs(editor)


def test_another_project_opened_while_it_connects(editor: _Editor) -> None:
    node_id = editor.add(NEXT)

    def switch() -> None:
        editor.project.new(editor.folder / "other.xknx")
        # The same number is another device there.
        assert editor.add(NEXT) == node_id

    editor.connection.operation_connector = _Connector()
    editor.connection.opened = switch
    item = editor.press(node_id)
    editor.finish(item)
    assert (item.state, item.message) == (OperationState.FAILED, S.DEVICE_CHANGED)
    assert editor.connection.device.frames == []
    assert editor.connection.busy is None


# --- What it stores -----------------------------------------------------------------------------

# Stores C once the test has done its part: the device answers the read only then.
STORES = _handler(
    "online.connect(); online.readProperty(1, 60, 0, 1, 1);"
    'device.withUndo("Two values", function () {'
    '  device.getParameterByName("C").value = 10;'
    '  device.getParameterByName("D").value = 20;'
    "});"
)


def _while_it_runs(
    editor: _Editor, node_id: int, change: Callable[[], None]
) -> QueueItem:
    """Press the button of ``STORES`` and make ``change`` while it waits for the device."""
    device = editor.connection.device
    device.model.properties[(1, 60)] = b"\x07"
    asked, go_on = threading.Event(), threading.Event()

    def wait(payload: APCI) -> None:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
            asked.set()
            assert go_on.wait(30)

    device.on_request = wait
    item = editor.press(node_id)
    try:
        assert asked.wait(30)
        change()
    finally:
        go_on.set()
    editor.finish(item)
    return item


def test_a_group_of_changes_is_one_undo_step(editor: _Editor) -> None:
    node_id = editor.add(STORES)
    history = len(editor.project.history())
    before = (editor.value(node_id, 3), editor.value(node_id, 4))
    item = _while_it_runs(editor, node_id, lambda: None)
    assert item.state is OperationState.FINISHED, item.message
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == ("10", "20")
    assert len(editor.project.history()) == history + 1
    assert editor.project.history()[0].display_text == "Two values"
    editor.project.undo()
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == before


def test_nothing_is_stored_in_another_project(editor: _Editor) -> None:
    node_id = editor.add(STORES)
    other: list[int] = []

    def switch() -> None:
        editor.project.new(editor.folder / "other.xknx")
        other.append(editor.add(NEXT))

    item = _while_it_runs(editor, node_id, switch)
    assert other == [node_id]
    assert editor.value(node_id, 3) != "10"
    shown = editor.project.find_device_by_node_id(node_id)
    assert shown is not None and shown.param_errors == {}
    # Not named as stored either (the details of the operation, MCP).
    assert item.script is not None and item.script.changes == {}
    assert (item.state, item.message) == (OperationState.FAILED, S.DEVICE_CHANGED)
    editor.assert_free()


def test_save_as_goes_on_with_the_same_project(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = editor.add(STORES)
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    # The copy is opened again, with the application from the catalog.
    catalog = editor.project._catalog  # pyright: ignore[reportPrivateUsage]
    app = device.app
    monkeypatch.setattr(catalog, "get_program_application_id", lambda _ref: APP)
    monkeypatch.setattr(catalog, "get_application", lambda _id: app)
    item = _while_it_runs(
        editor, node_id, lambda: editor.project.save_as(editor.folder / "copy.xknx")
    )
    assert item.state is OperationState.FINISHED, item.message
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == ("10", "20")
    editor.assert_free()


def test_nothing_is_stored_for_a_deleted_device(editor: _Editor) -> None:
    node_id = editor.add(STORES)
    history: list[int] = []

    def delete() -> None:
        editor.project.remove_device(node_id)
        history.append(len(editor.project.history()))

    item = _while_it_runs(editor, node_id, delete)
    assert (item.state, item.message) == (OperationState.FAILED, S.DEVICE_CHANGED)
    assert item.script is not None and item.script.changes == {}
    assert len(editor.project.history()) == history[0]
    _assert_next_runs(editor)


def test_nothing_is_stored_for_another_application(editor: _Editor) -> None:
    node_id = editor.add(NEXT)
    changes: dict[str, tuple[str | None, str | None]] = {_ref(3): ("3", "10")}
    persist = editor.project.persist_script_changes
    history = len(editor.project.history())
    assert not persist(node_id, changes, "Script", app_id="M-00FA_A-0002-01-0000")
    assert editor.value(node_id, 3) != "10"
    assert len(editor.project.history()) == history
    assert persist(node_id, changes, "Script", app_id=APP)
    editor.project.finish_script_changes(node_id, set())
    assert editor.value(node_id, 3) == "10"


def test_changes_that_cannot_be_stored_fail_the_operation(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = editor.add(STORES)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("cannot be stored")

    monkeypatch.setattr(editor.project._svc, "set_parameters", refuse)  # pyright: ignore[reportPrivateUsage]
    item = _while_it_runs(editor, node_id, lambda: None)
    assert (item.state, item.message) == (OperationState.FAILED, "cannot be stored")
    assert item.script is not None and item.script.changes == {}
    assert editor.value(node_id, 3) != "10"
    monkeypatch.undo()
    _assert_next_runs(editor)


# --- What it logs -------------------------------------------------------------------------------


def _forms(key: bytes) -> list[str]:
    return [
        key.hex(),
        key.hex().upper(),
        key.hex(" "),
        key.hex(":"),
        ", ".join(f"0x{b:02X}" for b in key),
        " ".join(f"{b:x}" for b in key),
        ",".join(str(b) for b in key),
        base64.b64encode(key).decode(),
    ]


@pytest.mark.parametrize("source", ["tool key", "stored key", "group key"])
def test_a_key_of_the_project_is_not_logged(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    if source == "stored key":
        monkeypatch.setattr(
            editor.project, "device_keys", lambda _device: DeviceKeys(None, None, KEY)
        )
    elif source == "group key":
        editor.connection.group_keys = {1: KEY}
    else:
        # The key is known to the editor; this device answers in the clear.
        monkeypatch.setattr(
            editor.project, "device_keys", lambda _device: DeviceKeys(KEY, KEY)
        )
    lines = "".join(f'Log.info("<{form}>");' for form in _forms(KEY))
    item = editor.run(_handler(f'{lines} throw new Error("bad {KEY.hex()}");'))
    assert item.script is not None
    assert [text for _level, text in item.script.log] == ["<***>"] * len(_forms(KEY))
    assert item.message == "bad ***"
    logged = editor.logged()
    assert not [form for form in _forms(KEY) if form in logged]


def test_the_log_keeps_what_is_no_key(editor: _Editor) -> None:
    editor.connection.group_keys = {1: KEY}
    other = KEY[:-1] + b"\x10"
    lines = "".join(f'Log.info("{form}");' for form in _forms(other))
    item = editor.run(_handler(lines))
    assert item.script is not None
    assert [text for _level, text in item.script.log] == _forms(other)
