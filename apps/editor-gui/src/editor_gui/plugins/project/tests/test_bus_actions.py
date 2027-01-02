"""A restart, a master reset and the DALI runs are operations of the Operations queue: they wait
behind the others, are named there and end in its history."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.telegram import IndividualAddress

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operation_text import operation_text, state_text
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    MasterResetRefused,
    RestartNotTaken,
    RestartUnconfirmed,
)
from xknxeditor.download.master_reset import MasterResetResult
from xknxeditor.download.scope import DownloadScope

_ADDRESS = IndividualAddress("1.1.5")
_CONFIRMED = MasterResetResult(confirmed=True, process_time=0)


def _done(result: Any = None) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_result(result)
    return future


class _Connection:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.busy = False
        self.xknx: object | None = object()
        self.futures: list[Future[Any]] = []
        self.dali_writes: list[bool] = []

    def _future(self) -> Future[Any]:
        self.futures.append(Future())
        return self.futures[-1]

    # why the connection refused the last operation before it started (take_refusal)
    refusal: str | None = None

    def take_refusal(self, *, common: bool = False) -> str | None:
        refusal, self.refusal = self.refusal, None
        return refusal

    def restart_device(self, device: Any) -> Future[Any] | None:
        self.calls.append(("restart", device.node_id))
        return self._future() if self.xknx is not None else None

    def master_reset_device(
        self,
        device: Any,
        erase_code: int,
        *,
        project_serial_number: bytes | None = None,
    ) -> Future[Any]:
        self.calls.append(("reset", device.node_id, erase_code))
        return self._future()

    def run_dali(
        self, device: Any, op: Any, *, channel: int = 0, writes: bool = True
    ) -> Future[Any]:
        self.calls.append(("dali", device.node_id, channel))
        self.dali_writes.append(writes)
        return self._future()

    def run_gira_dali(
        self, device: Any, op: Any, *, writes: bool = False
    ) -> Future[Any]:
        self.calls.append(("gira_dali", device.node_id))
        self.dali_writes.append(writes)
        return self._future()

    def run_abb_ibus(
        self, device: Any, op: Any, *, writes: bool = False
    ) -> Future[Any]:
        self.calls.append(("abb_ibus", device.node_id, writes))
        return self._future()

    def run_siemens_dali(
        self, device: Any, op: Any, *, writes: bool = False
    ) -> Future[Any]:
        self.calls.append(("siemens_dali", device.node_id))
        return self._future()

    def run_siemens_dca_program(self, device: Any, blob_xml: bytes) -> Future[Any]:
        self.calls.append(("siemens_dca", device.node_id, blob_xml))
        return self._future()


def _plugin(
    order_number: str = "SCN-DA641.03",
) -> tuple[Any, _Connection, list[tuple[int, int, bool]]]:
    connection = _Connection()
    device = SimpleNamespace(
        node_id=1, individual_address="1.1.5", name="Gateway", app=None
    )
    recorded: list[tuple[int, int, bool]] = []
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        connection=connection,
        main_thread=None,
        project=SimpleNamespace(
            generation=0,
            download_generation=0,
            io_lock=threading.RLock(),
            require_unchanged=lambda: None,
            find_device_by_node_id=lambda node_id: device if node_id == 1 else None,
            get_device_info=lambda node_id: SimpleNamespace(
                order_number=order_number, serial_number=None
            ),
            record_master_reset=lambda d, code, *, confirmed: recorded.append(
                (d.node_id, code, confirmed)
            ),
        ),
    )
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations._api = plugin._api
    plugin.operations.program_queue = ProgramQueue(
        is_busy=lambda: connection.busy,
        start=plugin.operations._start_program,
        on_finished=plugin.operations._on_operation_finished,
        error_text=plugin.operations.program_error_text,
    )
    return plugin, connection, recorded


def _queue(plugin: Any) -> ProgramQueue:
    return cast(ProgramQueue, plugin.operations.program_queue)


def test_a_restart_runs_in_the_queue_and_ends_in_its_history() -> None:
    plugin, connection, _ = _plugin()
    plugin._restart_device(SimpleNamespace(node_id=1))
    item = _queue(plugin).current
    assert item is not None and connection.calls == [("restart", 1)]
    assert (operation_text(item), item.address, item.name) == (
        S.BTN_RESTART_DEVICE,
        "1.1.5",
        "Gateway",
    )
    assert state_text(item) == S.OPERATION_RUNNING
    connection.futures[0].set_result(None)
    assert _queue(plugin).history == [item]
    assert item.state is OperationState.FINISHED


def test_a_master_reset_names_its_reset_and_is_recorded() -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 5)
    connection.futures[0].set_result(_CONFIRMED)
    plugin._master_reset_device(SimpleNamespace(node_id=1), 2)
    connection.futures[1].set_result(_CONFIRMED)
    first, second = reversed(_queue(plugin).history)
    assert (state_text(first), first.message) == (S.OPERATION_FINISHED, None)
    assert operation_text(first) == f"{S.RESET_POPUP_TITLE} ({S.RESET_PARAM})"
    assert operation_text(second) == f"{S.RESET_POPUP_TITLE} ({S.RESET_FACTORY})"
    assert connection.calls == [("reset", 1, 5), ("reset", 1, 2)]
    assert recorded == [(1, 5, True), (1, 2, True)]


def test_a_reset_that_ends_in_another_project_is_not_recorded() -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 5)
    plugin._api.project.download_generation += 1
    connection.futures[0].set_result(_CONFIRMED)
    assert recorded == []


def test_a_failed_factory_reset_records_nothing() -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 2)
    connection.futures[0].set_exception(RuntimeError("no ack"))
    assert _queue(plugin).history[0].state is OperationState.FAILED
    assert recorded == []


@pytest.mark.parametrize(
    ("error_code", "text"),
    [
        (1, "The device refused the reset: access denied."),
        (
            2,
            "The device refused the reset: it does not support this reset type.",
        ),
        (3, "The device refused the reset (error code 3)."),
    ],
)
def test_a_refused_factory_reset_failed_and_is_not_recorded(
    error_code: int, text: str
) -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 2)
    connection.futures[0].set_exception(MasterResetRefused(2, 0, error_code))
    (item,) = _queue(plugin).history
    assert (item.state, item.message) == (OperationState.FAILED, text)
    assert recorded == []


def test_an_unconfirmed_reset_says_so_and_is_recorded_as_such() -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 2)
    connection.futures[0].set_result(MasterResetResult(confirmed=False))
    (item,) = _queue(plugin).history
    assert item.state is OperationState.FINISHED
    assert state_text(item) == S.OPERATION_NOT_CONFIRMED
    assert item.message == S.RESET_NOT_CONFIRMED
    assert recorded == [(1, 2, False)]


def test_an_unconfirmed_restart_points_to_the_restart_button() -> None:
    plugin, connection, recorded = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), 1)
    connection.futures[0].set_result(MasterResetResult(confirmed=False))
    (item,) = _queue(plugin).history
    assert state_text(item) == S.OPERATION_NOT_CONFIRMED
    assert item.message == (
        "The restart was sent, but the device did not confirm it. Some devices ignore this "
        "command, others restart without confirming it, so check the device. If it did not "
        "restart, use “Restart”."
    )
    assert recorded == [(1, 1, False)]
    # The hint only names the button: nothing else is sent.
    assert connection.calls == [("reset", 1, 1)]


@pytest.mark.parametrize("erase_code", [2, 3, 4, 5, 6, 7])
def test_an_unconfirmed_reset_does_not_point_to_the_restart_button(
    erase_code: int,
) -> None:
    plugin, connection, _ = _plugin()
    plugin._master_reset_device(SimpleNamespace(node_id=1), erase_code)
    connection.futures[0].set_result(MasterResetResult(confirmed=False))
    (item,) = _queue(plugin).history
    assert item.message == S.RESET_NOT_CONFIRMED


@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD_ALL, DownloadScope.UNLOAD])
@pytest.mark.parametrize("unconfirmed", [True, False])
def test_an_unload_by_an_unconfirmed_reset_says_so(
    scope: DownloadScope, unconfirmed: bool
) -> None:
    plugin, _, _ = _plugin()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda item: _done(DownloadResult(reset_unconfirmed=unconfirmed)),
        on_finished=plugin.operations._on_operation_finished,
    )
    queue.enqueue(QueueItem(1, "1.1.5", "Gateway", scope))
    (item,) = queue.history
    assert item.state is OperationState.FINISHED
    assert (state_text(item), item.message) == (
        (S.OPERATION_NOT_CONFIRMED, S.RESET_NOT_CONFIRMED)
        if unconfirmed
        else (S.OPERATION_FINISHED, None)
    )


@pytest.mark.parametrize(
    ("doubt", "text"),
    [
        (RestartUnconfirmed(_ADDRESS), lambda: S.DONE_RESTART_NOT_KNOWN),
        (RestartNotTaken(_ADDRESS), lambda: S.DONE_RESTART_NOT_TAKEN),
        (None, lambda: None),
    ],
)
def test_a_complete_download_says_that_the_device_may_need_a_restart(
    doubt: Any, text: Callable[[], str | None]
) -> None:
    plugin, _, _ = _plugin()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda item: _done(DownloadResult(restart_doubt=doubt)),
        on_finished=plugin.operations._on_operation_finished,
    )
    queue.enqueue(QueueItem(1, "1.1.5", "Interface", DownloadScope.PARAMETERS))
    (item,) = queue.history
    assert item.state is OperationState.FINISHED
    assert item.unconfirmed is (doubt is not None)
    expected = text()
    assert item.message == (
        expected.format(button=S.BTN_RESTART_DEVICE) if expected is not None else None
    )


@pytest.mark.parametrize("known", [True, False])
def test_a_restart_that_is_not_known_did_not_fail(known: bool) -> None:
    plugin, connection, _ = _plugin()
    plugin._restart_device(SimpleNamespace(node_id=1))
    connection.futures[0].set_result(None if known else RestartUnconfirmed(_ADDRESS))
    (item,) = _queue(plugin).history
    assert item.state is OperationState.FINISHED
    assert (state_text(item), item.message) == (
        (S.OPERATION_FINISHED, None)
        if known
        else (S.OPERATION_NOT_CONFIRMED, S.RESTART_NOT_KNOWN)
    )


def test_operations_wait_behind_the_running_one() -> None:
    plugin, connection, _ = _plugin()
    connection.busy = True
    plugin._restart_device(SimpleNamespace(node_id=1))
    plugin._restart_device(SimpleNamespace(node_id=1))
    # Two restarts stay two operations.
    assert len(_queue(plugin).queued) == 2 and connection.calls == []
    connection.busy = False
    _queue(plugin).tick()
    assert connection.calls == [("restart", 1)]


def test_a_dali_run_is_named_by_its_button_and_tells_its_end() -> None:
    plugin, connection, _ = _plugin(order_number="SCN-DA642.03")
    ended: list[int] = []
    connection.busy = True
    plugin._run_dali(
        SimpleNamespace(node_id=1),
        None,
        1,
        S.DALI_PROGRAM_GROUPS,
        lambda: ended.append(1),
    )
    item = _queue(plugin).queued[0]
    channel = S.DALI_CHANNEL_N.format(n=2)
    assert operation_text(item) == (
        f"{S.EDITOR_TAB_DALI}: {S.DALI_PROGRAM_GROUPS.removesuffix('…')} ({channel})"
    )
    # Canceled while it waits: it never ran, and the tab is told it has ended.
    _queue(plugin).cancel_item(item)
    assert ended == [1] and connection.calls == []
    connection.busy = False
    plugin._run_dali(
        SimpleNamespace(node_id=1),
        None,
        0,
        S.DALI_SCAN,
        lambda: ended.append(2),
        False,
    )
    assert connection.calls == [("dali", 1, 0)]
    # A scan writes nothing: Block Bus Writes does not refuse it.
    assert connection.dali_writes == [False]
    connection.futures[0].set_result(None)
    assert ended == [1, 2]


def test_one_channel_is_not_named() -> None:
    plugin, _, _ = _plugin()
    plugin._run_dali(SimpleNamespace(node_id=1), None, 0, S.DALI_SCAN, lambda: None)
    item = _queue(plugin).current
    assert item is not None
    assert operation_text(item) == f"{S.EDITOR_TAB_DALI}: {S.DALI_SCAN}"


def test_refused_dali_operation_still_notifies_its_panel(monkeypatch):
    plugin, connection, _ = _plugin()
    monkeypatch.setattr(connection, "run_dali", lambda *args, **kwargs: None)
    ended = []
    plugin._run_dali(
        SimpleNamespace(node_id=1), None, 0, S.DALI_SCAN, lambda: ended.append(True)
    )
    assert ended == [True]
    assert plugin.program_queue.current is None
    assert plugin.program_queue.history[0].state is OperationState.FAILED


def test_siemens_dali_runs_are_queued_too() -> None:
    plugin, connection, _ = _plugin()
    plugin._run_siemens_dali(
        SimpleNamespace(node_id=1), None, S.SIEMENS_DALI_SCAN_BUS, lambda: None
    )
    connection.futures[0].set_result("scan")
    device = SimpleNamespace(
        node_id=1,
        individual_address="1.1.5",
        binary_data=[SimpleNamespace(name="BLOB_PARA", data=b"<DaliDevice/>")],
    )
    plugin._handle_program_dca(device)
    connection.futures[1].set_result(3)
    dca, scan = _queue(plugin).history
    assert operation_text(scan) == (
        f"{S.EDITOR_TAB_SIEMENS_DALI}: {S.SIEMENS_DALI_SCAN_BUS}"
    )
    assert scan.result == "scan"
    assert not scan.writes_device and dca.writes_device
    assert (operation_text(dca), dca.result) == (S.PLUGIN_PARAMS_PROGRAM_DCA, 3)
    assert connection.calls[1] == ("siemens_dca", 1, b"<DaliDevice/>")


def test_gira_dali_runs_are_queued_too() -> None:
    plugin, connection, _ = _plugin()
    ended: list[int] = []
    plugin._run_gira_dali(
        SimpleNamespace(node_id=1),
        None,
        S.SIEMENS_DALI_SCAN_BUS,
        lambda: ended.append(1),
    )
    connection.futures[0].set_result("gira_scan")
    item = _queue(plugin).history[0]
    assert (
        operation_text(item) == f"{S.EDITOR_TAB_GIRA_DALI}: {S.SIEMENS_DALI_SCAN_BUS}"
    )
    assert item.result == "gira_scan"
    assert not item.writes_device
    assert connection.calls == [("gira_dali", 1)]
    assert ended == [1]


@pytest.mark.parametrize("reason", [None, "the bus monitor is running"])
def test_without_a_connection_the_history_says_so(reason: str | None) -> None:
    plugin, connection, _ = _plugin()
    connection.xknx = None
    connection.no_connection_reason = lambda: reason  # type: ignore[attr-defined]
    plugin._restart_device(SimpleNamespace(node_id=1))
    item = _queue(plugin).history[0]
    assert (item.state, item.message) == (
        OperationState.FAILED,
        reason or S.SCRIPT_NOT_CONNECTED,
    )


def test_a_refused_operation_names_the_reason() -> None:
    """One the connection refused before it started (e.g. a device that local device access
    can't reach) has the reason in its history."""
    plugin, connection, _ = _plugin()
    connection.refusal = "an older one"

    def refused(device: Any) -> None:
        connection.refusal = "not 1.1.9"

    connection.restart_device = refused  # type: ignore[method-assign]
    plugin._restart_device(SimpleNamespace(node_id=1))
    item = _queue(plugin).history[0]
    assert (item.state, item.message) == (OperationState.FAILED, "not 1.1.9")


def test_a_device_not_in_the_project_is_not_queued() -> None:
    plugin, _, _ = _plugin()
    assert plugin.operations.enqueue_action(2, "restart") is None
    with pytest.raises(ValueError, match="unknown bus operation"):
        plugin.operations.enqueue_action(1, "teleport")


def test_the_device_is_looked_up_when_it_starts() -> None:
    plugin, connection, _ = _plugin()
    connection.busy = True
    item = plugin.operations.enqueue_action(1, "restart")
    assert isinstance(item, QueueItem)
    # Removed from the project while it waited: it fails without touching the bus.
    plugin._api.project.find_device_by_node_id = lambda node_id: None
    connection.busy = False
    _queue(plugin).tick()
    assert item.state is OperationState.FAILED and connection.calls == []


@pytest.mark.parametrize("kind", ["dali", "siemens_dali"])
@pytest.mark.parametrize("change", ["project", "address", "application"])
def test_changed_dali_target_never_reaches_connection(kind, change):
    plugin, connection, _ = _plugin()
    connection.busy = True
    ended = []
    item = plugin.operations.enqueue_action(
        1, kind, op=lambda _: None, text="Scan", ended=lambda: ended.append(True)
    )
    device = plugin._api.project.find_device_by_node_id(1)
    if change == "project":
        plugin._api.project.generation += 1
    elif change == "address":
        device.individual_address = "1.1.6"
    else:
        device.app = SimpleNamespace(id="changed")
    connection.busy = False
    plugin.program_queue.tick()
    assert item.state is OperationState.FAILED
    assert ended == [True]
    assert connection.calls == []
    assert plugin.program_queue.current is None


@pytest.mark.parametrize("writes", [False, True])
def test_abb_refresh_allows_download_but_a_write_explains_the_conflict(
    writes: bool,
) -> None:
    from xknxeditor.download.scope import DownloadScope

    plugin, connection, _ = _plugin()
    connection.busy = True
    device = plugin._api.project.find_device_by_node_id(1)
    plugin._run_abb_ibus(device, None, "Read", lambda: None, writes=writes)
    queue = _queue(plugin)
    operation = queue.queued[0]
    download = QueueItem(1, "1.1.5", "Gateway", DownloadScope.FULL)
    queue.enqueue(download)
    if writes:
        assert download.state is OperationState.FAILED
        assert download.message == operation.conflict_message()
    else:
        assert queue.queued == [operation, download]


def test_mdt_compare_is_read_only_but_synchronizing_writes() -> None:
    plugin, connection, _ = _plugin()
    connection.busy = True
    plugin._api.connection = SimpleNamespace(run_mdt_symbols=lambda **kw: None)
    compare = plugin.operations.enqueue_action(1, "mdt_symbols", symbols={})
    synchronize = plugin.operations.enqueue_action(
        1, "mdt_symbols", symbols={}, synchronize=True
    )
    assert not compare.writes_device
    assert synchronize.writes_device
