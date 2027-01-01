"""How a script that talks to the device ends: with Block Bus Writes, errors, a lost connection,
a cancel or no end at all, and what it may store and log. The operations run through the real
queue and a real ``XKNX`` whose interface is a simulated device; no bus is involved."""

from __future__ import annotations

import asyncio
import base64
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.management import management
from xknx.telegram.apci import (
    APCI,
    PropertyValueRead,
)

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import program_queue
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.online_runner import OnlineButtonRunner
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    ScriptRun,
)
from xknxeditor.app.plugins.project.service import ProjectService, RemovedLink
from xknxeditor.app.plugins.project.tests.online_runner_ends_support import (
    _Connection,
    _Device,
    _packages,
    with_group_object,
)
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.proj.core.service import DeviceKeys

APP = "M-00FA_A-0001-01-0000"
KEY = bytes.fromhex("00112233445566778899AABBCCDDEE0F")
BLOCKED = "Block Bus Writes is on"


def _ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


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
        # The group address links the user was told of, per notice.
        self.told: list[list[RemovedLink]] = []
        self.runner = OnlineButtonRunner(
            self.project,
            cast(Any, self.connection),
            self.pending.append,
            Logger(self.logs, "project"),
            self.told.append,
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
        app = parse_application_xml(with_group_object(text).encode(), "M-00FA")[0]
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
        wait_until(condition, step=self.frame)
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
            assert go_on.wait(60)

    device.on_request = wait
    item = editor.press(node_id)
    try:
        assert asked.wait(60)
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


# Writes three times outside a group: C takes the group object away, D does not.
SEPARATE = _handler(
    "online.connect(); online.readProperty(1, 60, 0, 1, 1);"
    'device.getParameterByName("C").value = 9;'
    'device.getParameterByName("C").value = 10;'
    'device.getParameterByName("D").value = 20;'
)


def _link(editor: _Editor, node_id: int) -> int:
    """Link the device's only group object to a group address; the id of that."""
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    (obj,) = device.com_objects
    group = editor.project.create_group_address("1/1/1", "Light")
    assert obj.db_id is not None and group is not None
    assert editor.project.link_com_object_to_ga(obj.db_id, group, is_sending=True)
    return group


def _links(editor: _Editor, node_id: int) -> list[int]:
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None
    return [
        link.group_address_id
        for obj in device.com_objects
        if obj.db_id is not None
        for link in editor.project.get_links_for_com_object(obj.db_id)
    ]


@pytest.mark.parametrize(
    ("script", "label", "failure"),
    [
        (STORES, "Two values", None),
        (SEPARATE, S.BUTTON_EXECUTED.format("Online"), None),
        # Also when the handler fails after it has written.
        (
            SEPARATE.removesuffix("}") + 'throw new Error("late"); }',
            S.BUTTON_EXECUTED.format("Online"),
            "late",
        ),
    ],
    ids=["group", "separate", "fails"],
)
def test_links_a_script_removes_are_told_and_come_back_with_one_undo(
    editor: _Editor, script: str, label: str, failure: str | None
) -> None:
    node_id = editor.add(script)
    group = _link(editor, node_id)
    history = len(editor.project.history())
    before = (editor.value(node_id, 3), editor.value(node_id, 4))
    item = _while_it_runs(editor, node_id, lambda: None)
    assert item.message == failure
    after = ("10", "20")
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == after
    assert _links(editor, node_id) == []

    (told,) = editor.told
    assert [link.group_address for link in told] == ["1/1/1 Light"]
    assert "Lamp" in told[0].group_object
    assert item.script is not None
    assert [link["address"] for link in item.script.lost_links] == ["1/1/1"]
    assert item.script.changes == {_ref(3): ("3", "10"), _ref(4): ("4", "20")}
    events = [r.event for r in editor.logs.get_records()]
    assert events.count("parameter change removed links") == 1

    assert len(editor.project.history()) == history + 1
    assert editor.project.history()[0].display_text == label
    assert editor.project.undo()
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == before
    assert _links(editor, node_id) == [group]
    assert editor.project.redo()
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == after
    assert _links(editor, node_id) == []


def test_an_edit_while_a_script_runs_stays_a_step_of_its_own(editor: _Editor) -> None:
    node_id = editor.add(STORES)
    _link(editor, node_id)
    other = editor.add(STORES, address=6)

    def rename() -> None:
        # The device of the script is built again too, without what the script wrote.
        editor.project.set_device_name(node_id, "Calc", "Renamed")
        editor.project.set_device_name(other, "Calc", "Other")

    item = _while_it_runs(editor, node_id, rename)
    assert item.state is OperationState.FINISHED, item.message
    assert (editor.value(node_id, 3), editor.value(node_id, 4)) == ("10", "20")
    assert _links(editor, node_id) == []
    assert editor.project.undo()
    assert editor.value(node_id, 3) != "10"
    assert len(_links(editor, node_id)) == 1
    device = editor.project.find_device_by_node_id(node_id)
    assert device is not None and device.name == "Renamed"


def test_nothing_is_told_when_no_link_goes(editor: _Editor) -> None:
    node_id = editor.add(STORES)
    item = _while_it_runs(editor, node_id, lambda: None)
    assert item.script is not None and item.script.lost_links == []
    assert editor.told == []


def test_what_a_script_wrote_is_stored_before_its_project_closes(
    editor: _Editor,
) -> None:
    node_id = editor.add(
        _handler(
            'online.connect(); device.getParameterByName("C").value = 10;'
            "online.readProperty(1, 60, 0, 1, 1);"
            'device.getParameterByName("D").value = 20;'
        )
    )
    project = editor.project
    project.subscribe("closing", editor.runner.store_open_changes)
    item = _while_it_runs(
        editor, node_id, lambda: project.new(editor.folder / "other.xknx")
    )
    assert item.message == S.DEVICE_CHANGED
    project.open(editor.folder / "p.xknx")
    assert project._pid is not None  # pyright: ignore[reportPrivateUsage]
    (row,) = project._svc.devices(project._pid, with_contents=True)  # pyright: ignore[reportPrivateUsage]
    stored = {p.ref_id: p.value for p in row.parameters}
    assert stored.get(_ref(3)) == "10"
    assert stored.get(_ref(4)) != "20"
    # Nothing is left to store for the next project.
    editor.runner.store_open_changes()
    editor.assert_free()


def test_a_project_closes_also_when_the_script_changes_cannot_be_stored(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = editor.add(
        _handler(
            'online.connect(); device.getParameterByName("C").value = 10;'
            "online.readProperty(1, 60, 0, 1, 1);"
        )
    )

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("cannot be stored")

    def close() -> None:
        monkeypatch.setattr(editor.project._svc, "set_parameters", refuse)  # pyright: ignore[reportPrivateUsage]
        editor.runner.store_open_changes()
        monkeypatch.undo()
        editor.project.new(editor.folder / "other.xknx")

    item = _while_it_runs(editor, node_id, close)
    assert item.script is not None and item.script.changes == {}
    assert "script changes not stored" in editor.logged()
    editor.assert_free()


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
