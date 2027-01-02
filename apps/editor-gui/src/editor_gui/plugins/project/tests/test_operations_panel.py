"""The Operations panel also shows the bus operations the queue has no entry for (a restart, a
scan …), with what they do, where, and how far they are."""

from __future__ import annotations

import datetime
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.program_queue import (
    ProgramQueuePanel,
)
from editor_gui.strings import set_locale
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.plugins.connection.service import (
    DownloadProgress,
    OperationNotStarted,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import bus_operation_text
from xknxeditor.app.plugins.project.operations_service import (
    OperationsService,
    _unqueued,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.project.program_queue import (
    OperationProgress,
    OperationState,
    ProgramQueue,
    QueueItem,
    operation_progress,
)
from xknxeditor.download.scope import DownloadScope, PartialDownload


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)
    forget_shown_tab_bars()


def test_bus_operation_text_names_operation_and_address() -> None:
    assert bus_operation_text("test", "1.1.5") == f"{M.BTN_EVAL_DEVICE} 1.1.5"
    assert bus_operation_text("restart", "1.1.5") == f"{M.BTN_RESTART_DEVICE} 1.1.5"
    assert (
        bus_operation_text("recover", "1.0.1..1.0.20")
        == f"{M.OPERATION_RECOVER} 1.0.1..1.0.20"
    )
    assert bus_operation_text("abb_ibus", "1.1.23") == "ABB i-bus 1.1.23"


def test_bus_operation_text_leaves_out_step_names() -> None:
    # Steps of an operation are no address: only the operation is named.
    assert bus_operation_text("scan_progmode", "broadcast") == (
        M.OPERATION_PROGRAMMING_MODE
    )
    assert bus_operation_text("recover", "read-back") == M.OPERATION_RECOVER
    assert bus_operation_text("recover", "verify") == M.OPERATION_RECOVER


def test_bus_operation_text_of_unknown_kind_shows_the_kind() -> None:
    assert bus_operation_text("other", "1.1.5") == "other 1.1.5"


def test_queued_operations_are_left_to_their_queue_entries() -> None:
    assert _unqueued(None) is None
    assert _unqueued(("program", "1.1.5")) is None
    assert _unqueued(("script", "1.1.5")) is None
    assert _unqueued(("device_info", "1.1.5")) is None
    assert _unqueued(("test", "1.1.5")) is None
    for kind in ("restart", "reset", "dali", "siemens_dali", "siemens_dca"):
        assert _unqueued((kind, "1.1.5")) is None
    assert _unqueued(("scan_progmode", "broadcast")) == ("scan_progmode", "broadcast")
    assert _unqueued(("recover", "1.1.1..1.1.9")) == ("recover", "1.1.1..1.1.9")


def test_operations_come_to_front_when_a_bus_operation_starts() -> None:
    connection = SimpleNamespace(busy_operation=None)
    requests = [False]
    selected: list[int] = []
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(connection=connection)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    plugin.operations._api = plugin._api  # pyright: ignore[reportPrivateUsage]
    plugin._shown_bus_operation = None  # pyright: ignore[reportPrivateUsage]
    plugin.operations.program_queue = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        take_focus_request=lambda: requests.pop() if requests else False
    )
    plugin._program_queue_panel = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        select_active=lambda: selected.append(1)
    )
    assert not plugin.take_operations_focus()
    connection.busy_operation = ("scan_progmode", "broadcast")
    assert plugin.take_operations_focus()
    # Once per operation: the user may switch to another panel while it runs.
    assert not plugin.take_operations_focus()
    connection.busy_operation = ("recover", "1.1.1..1.1.9")
    assert plugin.take_operations_focus()
    # The queue shows its own operations, and brings the panel to the front itself.
    for kind in ("program", "restart"):
        connection.busy_operation = (kind, "1.1.5")
        assert not plugin.take_operations_focus()
    requests.append(True)
    assert plugin.take_operations_focus()
    assert len(selected) == 3


def _panel(
    bus_operation: list[tuple[str, str] | None], progress_reads: list[int]
) -> ProgramQueuePanel:
    def progress(address: QueueItem | str) -> OperationProgress:
        assert address == "1.1.5"
        progress_reads.append(1)
        return OperationProgress(download=((3, 20), None))

    return ProgramQueuePanel(
        get_active=lambda: [],
        get_history=lambda: [],
        get_progress=progress,
        on_cancel=lambda _item: None,
        on_cancel_all=lambda: None,
        on_clear_history=lambda: None,
        get_bus_operation=lambda: bus_operation[0],
    )


def _download(node_id: int) -> QueueItem:
    return QueueItem(
        node_id=node_id,
        address=f"1.1.{node_id}",
        name=f"D{node_id}",
        scope=DownloadScope.PARTIAL,
    )


def _frames(panel: ProgramQueuePanel, count: int) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.begin("Operations")
        panel.render()
        imgui.end()
        imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_running_bus_operation_shows_with_its_progress() -> None:
    operation: list[tuple[str, str] | None] = [("restart", "1.1.5")]
    reads: list[int] = []
    _frames(_panel(operation, reads), 3)
    # The Active tab shows the operation with a progress bar every frame.
    assert len(reads) >= 2


def _queued_operations(
    start: Callable[[QueueItem], Future[Any] | None],
) -> tuple[ProjectPlugin, ProgramQueue, ProgramQueuePanel]:
    """The project's operations with their panel, without a bus."""
    queue = ProgramQueue(is_busy=lambda: False, start=start)
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations.program_queue = queue
    plugin.operations._api = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        connection=SimpleNamespace(busy_operation=None)
    )
    plugin._shown_bus_operation = None  # pyright: ignore[reportPrivateUsage]
    panel = _panel([None], [])
    panel._get_active = lambda: queue.active
    panel._get_history = lambda: queue.history
    panel._get_progress = lambda _item: OperationProgress(download=None)
    plugin._program_queue_panel = panel  # pyright: ignore[reportPrivateUsage]
    return plugin, queue, panel


def _texts(monkeypatch: pytest.MonkeyPatch, panel: ProgramQueuePanel) -> list[str]:
    """What the panel shows once its tabs have settled."""
    _frames(panel, 3)
    shown: list[str] = []
    for name in ("text", "text_disabled", "text_wrapped"):
        real = getattr(imgui, name)
        monkeypatch.setattr(
            imgui, name, lambda text, real=real: (shown.append(text), real(text))
        )
    _frames(panel, 1)
    monkeypatch.undo()
    return shown


def _scroll_history_down(
    monkeypatch: pytest.MonkeyPatch, panel: ProgramQueuePanel
) -> None:
    render_items = panel._render_items

    def scrolled(items: list[QueueItem], *, active: bool) -> None:
        render_items(items, active=active)
        imgui.set_scroll_y(imgui.get_scroll_max_y())

    monkeypatch.setattr(panel, "_render_items", scrolled)
    _frames(panel, 2)
    monkeypatch.undo()


@pytest.mark.usefixtures("context")
def test_an_operation_that_cannot_start_shows_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reason = "Block Bus Writes is on"

    def refuse(item: QueueItem) -> None:
        item.message = reason

    plugin, queue, panel = _queued_operations(refuse)
    _frames(panel, 3)
    for node_id in (1, 2):
        queue.enqueue(_download(node_id))
        # The panel comes to the front with the reason, which nothing else tells.
        assert plugin.take_operations_focus()
        shown = _texts(monkeypatch, panel)
        assert shown[:2] == [f"1.1.{node_id} D{node_id}", reason]
    # Also when the user had scrolled down in a long history.
    for node_id in range(3, 23):
        queue.enqueue(_download(node_id))
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    assert "1.1.22 D22" not in _texts(monkeypatch, panel)
    queue.enqueue(_download(23))
    assert plugin.take_operations_focus()
    assert _texts(monkeypatch, panel)[:2] == ["1.1.23 D23", reason]


@pytest.mark.usefixtures("context")
def test_an_operation_refused_once_connected_shows_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connecting: Future[Any] = Future()
    plugin, queue, panel = _queued_operations(lambda _item: connecting)
    _frames(panel, 3)
    queue.enqueue(_download(1))
    assert plugin.take_operations_focus()
    _frames(panel, 3)
    connecting.set_exception(OperationNotStarted("Block Bus Writes is on"))
    assert _texts(monkeypatch, panel)[:2] == ["1.1.1 D1", "Block Bus Writes is on"]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("frames", [1, 3])
def test_one_refused_later_is_shown_in_a_long_history(
    monkeypatch: pytest.MonkeyPatch, frames: int
) -> None:
    """Refused after connecting, or once the operation before it had ended."""
    reason = "Block Bus Writes is on"

    def refuse(item: QueueItem) -> None:
        item.message = reason

    plugin, queue, panel = _queued_operations(refuse)
    for node_id in range(1, 21):
        queue.enqueue(_download(node_id))
    panel._select = False
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    assert "1.1.20 D20" not in _texts(monkeypatch, panel)
    connecting: Future[Any] = Future()
    queue._start = lambda _item: connecting  # pyright: ignore[reportPrivateUsage]
    queue.enqueue(_download(21))
    assert plugin.take_operations_focus()
    _frames(panel, frames)
    connecting.set_exception(OperationNotStarted(reason))
    assert _texts(monkeypatch, panel)[:2] == ["1.1.21 D21", reason]


@pytest.mark.usefixtures("context")
def test_one_refused_among_others_is_shown_in_a_long_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reason = "Block Bus Writes is on"

    def refuse(item: QueueItem) -> None:
        item.message = reason

    plugin, queue, panel = _queued_operations(refuse)
    for node_id in range(1, 21):
        queue.enqueue(_download(node_id))
    panel._select = False
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    futures: list[Future[Any]] = [Future(), Future()]
    waiting = iter(futures)
    queue._start = lambda _item: next(waiting)  # pyright: ignore[reportPrivateUsage]
    queue.enqueue(_download(21))
    # A page that refreshes itself waits behind it, and is the newest entry then.
    refresh = _download(22)
    refresh.background = True
    queue.enqueue(refresh)
    assert plugin.take_operations_focus()
    _frames(panel, 3)
    futures[0].set_exception(OperationNotStarted(reason))
    _frames(panel, 3)
    futures[1].set_result(None)
    shown = _texts(monkeypatch, panel)
    assert shown[:3] == ["1.1.22 D22", "1.1.21 D21", reason]


@pytest.mark.usefixtures("context")
def test_the_history_keeps_its_place_when_an_operation_ran(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(item: QueueItem) -> None:
        item.message = "no address"

    plugin, queue, panel = _queued_operations(refuse)
    for node_id in range(1, 21):
        queue.enqueue(_download(node_id))
    panel._select = False
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    running: Future[Any] = Future()
    queue._start = lambda _item: running  # pyright: ignore[reportPrivateUsage]
    queue.enqueue(_download(21))
    assert plugin.take_operations_focus()
    _frames(panel, 3)
    running.set_result(None)
    assert "1.1.21 D21" not in _texts(monkeypatch, panel)


@pytest.mark.usefixtures("context")
def test_the_history_stays_where_the_user_reads_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(item: QueueItem) -> None:
        item.message = "no address"

    plugin, queue, panel = _queued_operations(refuse)
    for node_id in range(1, 21):
        queue.enqueue(_download(node_id))
    panel._select = False
    _frames(panel, 3)
    running: Future[Any] = Future()
    queue._start = lambda _item: running  # pyright: ignore[reportPrivateUsage]
    queue.enqueue(_download(21))
    assert plugin.take_operations_focus()
    _frames(panel, 3)
    # The user goes back to the History tab and scrolls down while it runs.
    panel._select = False
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    running.set_exception(OperationNotStarted("Block Bus Writes is on"))
    assert "1.1.21 D21" not in _texts(monkeypatch, panel)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("frames", [1, 3])
def test_a_periodic_refresh_does_not_move_the_history(
    monkeypatch: pytest.MonkeyPatch, frames: int
) -> None:
    def refuse(item: QueueItem) -> None:
        item.message = "no address"

    _plugin, queue, panel = _queued_operations(refuse)
    for node_id in range(1, 21):
        queue.enqueue(_download(node_id))
    panel._select = False
    _frames(panel, 3)
    _scroll_history_down(monkeypatch, panel)
    before = _texts(monkeypatch, panel)
    reading: Future[Any] = Future()
    queue._start = lambda _item: reading  # pyright: ignore[reportPrivateUsage]
    refresh = _download(21)
    refresh.background = True
    queue.enqueue(refresh)
    _frames(panel, frames)
    reading.set_result(None)
    shown = _texts(monkeypatch, panel)
    assert "1.1.21 D21" not in shown
    assert "1.1.20 D20" not in shown and shown[1:] == before[1:]


@pytest.mark.usefixtures("context")
def test_a_periodic_refresh_that_cannot_start_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(item: QueueItem) -> None:
        item.message = "no address"

    plugin, queue, panel = _queued_operations(refuse)
    refresh = _download(1)
    refresh.background = True
    queue.enqueue(refresh)
    assert not plugin.take_operations_focus()
    panel._select = False
    assert _texts(monkeypatch, panel) == ["1.1.1 D1"]


@pytest.mark.usefixtures("context")
def test_an_operation_that_runs_shows_in_the_active_tab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running: Future[Any] = Future()
    plugin, queue, panel = _queued_operations(lambda _item: running)
    _frames(panel, 3)
    queue.enqueue(_download(1))
    assert plugin.take_operations_focus()
    monkeypatch.setattr(panel, "_render_history", lambda: pytest.fail("History"))
    _frames(panel, 1)
    _frames(panel, 3)
    monkeypatch.undo()
    # One that failed while it ran is marked in the History tab, with its details closed.
    running.set_exception(RuntimeError("no answer"))
    shown = _texts(monkeypatch, panel)
    assert "1.1.1 D1" in shown and "no answer" not in shown


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(
    ("state", "unconfirmed", "kind", "text"),
    [
        (OperationState.FINISHED, True, "warning", "OPERATION_NOT_CONFIRMED"),
        (OperationState.FAILED, False, "error", "OPERATION_FAILED"),
        (OperationState.FINISHED, False, None, "OPERATION_FINISHED"),
    ],
)
def test_the_history_marks_what_failed_or_was_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
    state: OperationState,
    unconfirmed: bool,
    kind: str | None,
    text: str,
) -> None:
    from editor_gui.plugins.project.ui import program_queue as ui
    from xknxeditor.app.plugins.project.operation_text import state_text

    colors: list[str] = []
    icons: list[int] = []
    status_color = ui.status_color
    monkeypatch.setattr(
        ui, "status_color", lambda name: colors.append(name) or status_color(name)
    )
    monkeypatch.setattr(ui, "_warning_icon", lambda: icons.append(1))
    item = QueueItem(node_id=1, address="1.1.5", name="Sensor", scope=None, state=state)
    item.unconfirmed = unconfirmed
    panel = _panel([None], [])
    panel._get_history = lambda: [item]
    panel._select = False
    _frames(panel, 3)
    assert set(colors) == ({kind} if kind else set())
    assert bool(icons) is (kind is not None)
    assert state_text(item) == getattr(M, text)


@pytest.mark.usefixtures("context")
def test_no_progress_without_a_bus_operation() -> None:
    operation: list[tuple[str, str] | None] = [None]
    reads: list[int] = []
    panel = _panel(operation, reads)
    _frames(panel, 3)
    assert reads == []
    # One starts: the panel shows it, and stops once it has ended.
    operation[0] = ("restart", "1.1.5")
    _frames(panel, 3)
    assert reads
    reads.clear()
    operation[0] = None
    _frames(panel, 3)
    assert reads == []


def test_an_operation_connected_for_that_did_not_start_keeps_its_reason() -> None:
    from concurrent.futures import Future

    from xknxeditor.app.plugins.connection.service import OperationNotStarted
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        QueueItem,
        _outcome,  # pyright: ignore[reportPrivateUsage]
    )

    item = QueueItem(node_id=1, address="1.1.5", name="Dimmer", scope=None)
    item.message = "The device has no valid address."
    future: Future[object] = Future()
    future.set_exception(OperationNotStarted("program_device could not start"))
    assert _outcome(item, future) == (OperationState.FAILED, None)
    item.message = None
    assert _outcome(item, future) == (
        OperationState.FAILED,
        "program_device could not start",
    )


def test_a_certificate_found_missing_after_connecting_is_asked_for() -> None:
    from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
    from xknxeditor.app.plugins.project.program_queue import QueueItem

    asked: list[int] = []
    device = SimpleNamespace(node_id=1)
    plugin = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        project=SimpleNamespace(find_device_by_node_id=lambda _n: device)
    )
    plugin.ask_certificate = lambda d, _item: asked.append(d.node_id)
    error = DeviceCertificateRequired("1.1.5")
    item = QueueItem(node_id=1, address="1.1.5", name="Dimmer", scope=None)
    assert plugin.program_error_text(error) == M.DEVICE_CERTIFICATE_REQUIRED
    assert plugin._describe_program_error(item, error) is None  # pyright: ignore[reportPrivateUsage]
    assert asked == [1]
    # An operation an MCP client started gets the message instead of the dialog.
    item.origin = "MCP"
    plugin._describe_program_error(item, error)  # pyright: ignore[reportPrivateUsage]
    assert asked == [1]


def _test_plugin(
    busy: list[bool], evaluations: list[Future[object]], shown: list[tuple[object, ...]]
) -> ProjectPlugin:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue

    device = SimpleNamespace(
        app=None,
        node_id=1,
        name="Dimmer",
        display_name="Dimmer",
        individual_address="1.1.5",
    )

    def evaluate_device(*_args: object) -> Future[object]:
        future: Future[object] = Future()
        evaluations.append(future)
        return future

    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        connection=SimpleNamespace(
            can_reach_bus=lambda: True,
            evaluate_device=evaluate_device,
            xknx=object(),
            take_refusal=lambda **_: None,
        ),
        project=SimpleNamespace(
            edits=frozenset,
            test_programming_refusal=lambda _n: None,
            download_generation=1,
            is_open=True,
            revision=1,
            state_key=lambda: "opened",
            require_unchanged=lambda: None,
            get_device_info=lambda n: None,
            find_device_by_node_id=lambda _n: device,
            devices=[device],
            unloaded_devices=[],
            group_communication_for=lambda _d: None,
            prepare_backbone_key=lambda: None,
            download_parts=lambda _n, scope: PartialDownload(scope),
            download_ip_config=lambda _d, _parts: None,
        ),
    )
    plugin._preflight_result = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        submit_result=lambda *args: shown.append(("result", *args)),
        submit_error=lambda *args: shown.append(("error", *args)),
        submit_canceled=lambda *args: shown.append(("canceled", *args)),
    )
    plugin.operations._api = plugin._api  # pyright: ignore[reportPrivateUsage]
    plugin.operations.on_eval_done = plugin._on_eval_done  # pyright: ignore[reportPrivateUsage]
    plugin.operations.program_queue = ProgramQueue(  # pyright: ignore[reportPrivateUsage]
        is_busy=lambda: busy[0],
        start=plugin.operations._start_program,  # pyright: ignore[reportPrivateUsage]
        # Like the connection, a canceled operation ends only once it stopped.
        cancel=lambda _future: None,
    )
    return plugin


def test_a_failed_test_shows_the_error_as_the_operations_list() -> None:
    from xknxeditor.download.errors import CompareMismatch, product_message
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    plugin.program_queue.tick()
    message = "Firmware passt nicht."
    evaluations[0].set_exception(
        CompareMismatch(product_message(message), product_text=message)
    )
    # The manufacturer's text, marked as such in the editor's language.
    text = M.PRODUCT_MESSAGE.format(text="Firmware passt nicht")
    assert shown == [("error", "1.1.5  Dimmer", M.SCOPE_FULL, text)]


def test_test_programming_waits_in_the_queue_while_the_bus_is_busy() -> None:
    from xknxeditor.app.plugins.project.program_queue import OperationState
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [True], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    queue = plugin.program_queue
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.PARAMETERS)  # pyright: ignore[reportPrivateUsage]
    # The bus is busy: it waits instead of failing.
    assert evaluations == [] and shown == []
    assert [(i.node_id, i.test, i.scope) for i in queue.queued] == [
        (1, True, DownloadScope.PARAMETERS)
    ]
    busy[0] = False
    queue.tick()
    assert len(evaluations) == 1
    evaluations[0].set_result("report")
    # The report shows in the result window, and the entry ends as finished.
    assert [entry[:5] for entry in shown] == [
        ("result", "1.1.5  Dimmer", M.SCOPE_PARAMETERS, "report", set())
    ]
    # This device's parameters cannot be told: no difference may pass for a mere default.
    driven: Any = shown[0][5]
    assert driven.get(0x4000, 0) == 0xFF
    assert queue.history[0].state is OperationState.FINISHED


def test_a_canceled_test_is_told_as_canceled() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    plugin.program_queue.cancel_current()
    # The interrupted read raises; that is the cancellation, not an error to show.
    evaluations[0].set_exception(RuntimeError("interrupted"))
    assert shown == [("canceled", "1.1.5  Dimmer", M.SCOPE_FULL)]


def test_a_test_canceled_while_it_waits_is_told_as_canceled() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [True], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.PARAMETERS)  # pyright: ignore[reportPrivateUsage]
    plugin.program_queue.cancel(1)
    assert evaluations == []
    assert shown == [("canceled", "1.1.5  Dimmer", M.SCOPE_PARAMETERS)]


def test_a_test_refused_at_its_start_shows_why() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [True], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    # Its address changes while it waits: another device answers there.
    device.individual_address = "1.1.6"
    busy[0] = False
    plugin.program_queue.tick()
    assert evaluations == []
    assert shown == [("error", "1.1.5  Dimmer", M.SCOPE_FULL, M.DEVICE_CHANGED)]


def test_two_requests_for_the_same_test_stay_one() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [True], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    for scope in (DownloadScope.FULL, DownloadScope.PARAMETERS):
        plugin._eval_device(device, scope)  # pyright: ignore[reportPrivateUsage]
    assert [i.scope for i in plugin.program_queue.queued] == [DownloadScope.PARAMETERS]


def test_an_edit_the_device_does_not_hold_refuses_its_test() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [True], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    project: Any = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    device = project.find_device_by_node_id(1)
    refusal: list[str | None] = ["edited"]
    project.test_programming_refusal = lambda _n: refusal[0]
    refused = ("error", "1.1.5  Dimmer", M.SCOPE_FULL, "edited")
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    assert shown == [refused]
    assert plugin.program_queue.queued == []

    # Edited while the test waits for the bus.
    refusal[0] = None
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    refusal[0] = "edited"
    busy[0] = False
    plugin.program_queue.tick()
    assert evaluations == []
    assert shown == [refused, refused]


def test_an_mcp_client_can_preview_its_edits() -> None:
    from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP, QueueItem
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    project: Any = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    project.test_programming_refusal = lambda _n: "edited"
    item = QueueItem(
        1, "1.1.5", "Dimmer", DownloadScope.FULL, origin=ORIGIN_MCP, test=True
    )
    device = project.find_device_by_node_id(1)
    assert plugin.operations._start_test(item, device) is evaluations[0]  # pyright: ignore[reportPrivateUsage]


def test_a_result_of_an_edited_project_is_outdated_by_the_next_edit() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    project: Any = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    # Edited and downloaded before the test.
    project.edits = lambda: frozenset({1})
    device = project.find_device_by_node_id(1)
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    evaluations[0].set_result("report")
    changed: Any = shown[0][-2]
    assert changed() is False
    project.revision += 1
    assert changed() is False
    project.revision += 1
    project.edits = lambda: frozenset({1, 2})
    assert changed() is True


@pytest.mark.parametrize(
    "change", ["edit", "undo", "save", "other project", "closed", "download", "restart"]
)
def test_a_result_is_outdated_by_a_later_change(change: str) -> None:
    from xknxeditor.app.plugins.project.program_queue import BusAction, QueueItem
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    project: Any = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    device = project.find_device_by_node_id(1)
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    evaluations[0].set_result("report")
    changed: Any = shown[0][-2]
    assert changed() is False
    queue = plugin.program_queue

    def edit(edited: bool, key: str = "edited") -> None:
        project.revision += 1
        project.edits = lambda: frozenset({1} if edited else ())
        project.state_key = lambda: key

    match change:
        case "edit":
            edit(True)
        case "undo":
            edit(True)
            assert changed() is True
            edit(False)
        case "save":
            # While a save holds the project it tells neither its state nor its edits.
            edit(False, key="")
            assert changed() is False
            project.state_key = lambda: "edited"
            project.edits = lambda: frozenset({1})
        case "other project":
            project.download_generation += 1
        case "closed":
            project.is_open = False
        case "restart":
            queue._start = lambda _item: Future()  # pyright: ignore[reportPrivateUsage]
            action = BusAction("restart", "Restart", lambda: None)
            queue.enqueue(QueueItem(1, "1.1.5", "Dimmer", None, action=action))
        case _:
            # A download to another device is none, one to this device is, from its start on.
            queue._start = lambda _item: Future()  # pyright: ignore[reportPrivateUsage]
            queue._current = QueueItem(  # pyright: ignore[reportPrivateUsage]
                2, "1.1.6", "", DownloadScope.FULL, started_at=datetime.datetime.now()
            )
            assert changed() is False
            queue._current = None  # pyright: ignore[reportPrivateUsage]
            queue.enqueue(QueueItem(1, "1.1.5", "Dimmer", DownloadScope.FULL))
            assert changed() is True
            # Still so once the list of ended operations is cleared.
            queue._current = None  # pyright: ignore[reportPrivateUsage]
            queue.clear_history()
    assert changed() is (change not in ("undo", "restart"))


def test_test_programming_without_a_bus_connection_is_not_queued() -> None:
    from xknxeditor.download.scope import DownloadScope

    busy, evaluations, shown = [False], [], []
    plugin = _test_plugin(busy, evaluations, shown)
    plugin._api.connection.can_reach_bus = lambda: False  # pyright: ignore[reportPrivateUsage]
    reason: list[str | None] = [None]
    plugin._api.connection.no_connection_reason = lambda: reason[0]  # pyright: ignore[reportPrivateUsage]
    device: Any = plugin._api.project.find_device_by_node_id(1)  # pyright: ignore[reportPrivateUsage]
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    # The hint names the menu with its label, in every language.
    assert shown == [
        (
            "error",
            "1.1.5  Dimmer",
            M.SCOPE_FULL,
            S.PREFLIGHT_NO_CONNECTION.format(menu="Gateway"),
        )
    ]
    assert "(Gateway menu)" in shown[0][3]
    assert plugin.program_queue.active == [] and evaluations == []
    shown.clear()
    set_locale("de")
    try:
        plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    finally:
        set_locale("en")
    assert "(Menü Gateway)" in shown[0][3]
    # The bus monitor holds the interface: connecting is no way out.
    shown.clear()
    reason[0] = "the bus monitor is running"
    plugin._eval_device(device, DownloadScope.FULL)  # pyright: ignore[reportPrivateUsage]
    assert shown[0][3] == reason[0]


def test_a_test_names_its_scope_and_reads_while_it_runs() -> None:
    from xknxeditor.app.plugins.project.operation_text import operation_text, state_text
    from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
    from xknxeditor.download.scope import DownloadScope

    item = QueueItem(
        node_id=1,
        address="1.1.5",
        name="Dimmer",
        scope=DownloadScope.PARAMETERS,
        test=True,
    )
    assert operation_text(item) == f"{M.BTN_EVAL_DEVICE} ({M.SCOPE_PARAMETERS})"
    item.state = OperationState.RUNNING
    assert state_text(item) == M.OPERATION_READING


def test_a_running_operation_waiting_for_its_connection_shows_connecting() -> None:
    from xknxeditor.app.plugins.project.operation_text import state_text
    from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem

    item = QueueItem(node_id=1, address="1.1.5", name="Dimmer", scope=None)
    item.state = OperationState.RUNNING
    assert state_text(item) == M.OPERATION_DOWNLOADING
    assert state_text(item, connecting=True) == M.OPERATION_CONNECTING
    # A waiting one is still waiting for its turn.
    item.state = OperationState.WAITING
    assert state_text(item, connecting=True) == M.OPERATION_WAITING


@pytest.mark.usefixtures("context")
def test_an_operation_waiting_for_its_connection_shows_no_bus_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem

    item = QueueItem(node_id=1, address="1.1.5", name="Dimmer", scope=None)
    item.state = OperationState.RUNNING
    reads: list[int] = []
    connecting = [True]
    connection = ConnectionService()

    def progress(address: str) -> DownloadProgress:
        assert address == item.address
        reads.append(1)
        return (3, 20), None

    monkeypatch.setattr(connection, "waiting_for_connection", lambda _: connecting[0])
    monkeypatch.setattr(connection, "busy_progress_detail_for", progress)
    panel = ProgramQueuePanel(
        get_active=lambda: [item],
        get_history=lambda: [],
        get_progress=lambda op: operation_progress(connection, op),
        on_cancel=lambda _item: None,
        on_cancel_all=lambda: None,
        on_clear_history=lambda: None,
    )
    _frames(panel, 2)
    assert reads == []
    connecting[0] = False
    _frames(panel, 2)
    assert reads


def test_a_partial_download_queues_what_the_device_needs() -> None:
    from editor_gui.plugins.project.ui.configure import ProgramRequest
    from xknxeditor.download.scope import DownloadScope

    queued: list[QueueItem] = []
    device = SimpleNamespace(
        app=None,
        node_id=1,
        name="Dimmer",
        display_name="Dimmer",
        individual_address="1.1.5",
    )
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        connection=SimpleNamespace(use_serial_number=False),
        project=SimpleNamespace(
            download_generation=1,
            require_unchanged=lambda: None,
            get_device_info=lambda n: None,
            prepare_backbone_key=lambda: None,
            download_parts=lambda _n, _scope: PartialDownload(
                DownloadScope.GROUP_COMMUNICATION, medium_config=True
            ),
            find_device_by_node_id=lambda _n: device,
        ),
        log=SimpleNamespace(debug=lambda *_a, **_k: None),
    )
    plugin.operations._api = plugin._api  # pyright: ignore[reportPrivateUsage]
    plugin.operations.program_queue = SimpleNamespace(enqueue=queued.append)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    plugin._program_device(  # pyright: ignore[reportPrivateUsage]
        device,  # pyright: ignore[reportArgumentType]
        ProgramRequest(scope=DownloadScope.PARTIAL),
    )
    plugin.operations.enqueue_program(1, DownloadScope.PARTIAL, origin="MCP")  # pyright: ignore[reportPrivateUsage]
    assert [(i.scope, i.medium_config) for i in queued] == [
        (DownloadScope.GROUP_COMMUNICATION, True),
        (DownloadScope.GROUP_COMMUNICATION, True),
    ]


def test_status_names_the_running_and_next_operation_without_the_panel() -> None:
    from editor_gui.plugins.project.ui.program_queue import (
        download_progress_text,
        operation_status,
    )
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem

    connection = ConnectionService()
    queue = ProgramQueue(
        is_busy=lambda: connection.busy_operation is not None, start=lambda _: Future()
    )
    assert operation_status(queue, connection) == ""
    assert connection.begin_operation("recover", "1.1.1")
    queue.enqueue(QueueItem(2, "1.1.2", "Lamp", None, origin="MCP"))
    assert operation_status(queue, connection) == (
        f"{M.OPERATION_RECOVER} 1.1.1 | {M.OPERATION_WAITING} (1) MCP 1.1.2"
    )
    connection.end_operation()
    queue.tick()
    assert connection.begin_operation("program", "1.1.2")
    connection._on_program_progress(2, 5)  # pyright: ignore[reportPrivateUsage]
    connection._on_memory_progress(700, 900)  # pyright: ignore[reportPrivateUsage]
    queue.enqueue(QueueItem(3, "1.1.3", "Door", None))
    queue.enqueue(QueueItem(4, "1.1.4", "Curtain", None))
    text = operation_status(queue, connection)
    assert text.startswith(f"MCP 1.1.2 {M.OPERATION_DOWNLOAD}")
    assert download_progress_text((2, 5), (700, 900)) in text
    assert text.endswith(f"{M.OPERATION_WAITING} (2) 1.1.3")
    assert queue.current is not None and queue.next_waiting is not None
    queue.current.address = "1.1.8"
    assert "2/5" not in operation_status(queue, connection)
    queue.current.address = queue.next_waiting.address = ""
    text = operation_status(queue, connection)
    assert text.startswith("MCP Lamp ") and text.endswith(" Door")


def test_status_shows_prompts_and_cancel_before_the_operation_name() -> None:
    from editor_gui.plugins.project.ui.program_queue import operation_status
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    connection = ConnectionService()
    # The bus finishes canceling asynchronously, leaving the request visible.
    queue = ProgramQueue(
        is_busy=lambda: False, start=lambda _: Future(), cancel=lambda _: None
    )
    item = QueueItem(1, "1.1.1", "Lamp", DownloadScope.INDIVIDUAL_ADDRESS)
    queue.enqueue(item)
    item.waiting_for_button = True
    assert operation_status(queue, connection).startswith(
        f"1.1.1 {M.OPERATION_PRESS_PROGRAMMING_BUTTON} — {M.OPERATION_DOWNLOAD}"
    )
    item.waiting_for_button = False
    item.full_download_question = Future()
    assert operation_status(queue, connection).startswith(
        f"1.1.1 {M.OPERATION_CONFIRM} — "
    )
    item.full_download_question = None
    item.serial_number_question = Future()
    assert operation_status(queue, connection).startswith(
        f"1.1.1 {M.OPERATION_CONFIRM} — "
    )
    item.serial_number_question = None
    item.waiting_for_button = True
    queue.cancel_current()
    assert operation_status(queue, connection).startswith(
        f"1.1.1 {M.SCRIPT_CANCELING} — "
    )


@pytest.mark.parametrize(
    ("progress", "expected"),
    [
        (None, ""),
        (29, " (29%)"),
        (33.3333, " (33%)"),
        (66.7, " (66%)"),
        (99.7, " (99%)"),
        (110, " (100%)"),
        (-5, " (0%)"),
    ],
)
def test_status_floors_and_clamps_script_progress(
    progress: float | None, expected: str
) -> None:
    from editor_gui.plugins.project.ui.program_queue import operation_status
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import (
        ProgramQueue,
        QueueItem,
        ScriptRun,
    )
    from xknxeditor.prod.parser_v2.ui import UiButton

    queue = ProgramQueue(is_busy=lambda: False, start=lambda _: Future())
    button = UiButton(id="B-1", text="Run", handler="h", online="ConnectionOriented")
    run = ScriptRun(button, progress=progress)
    queue.enqueue(QueueItem(1, "1.1.1", "Lamp", None, script=run))
    assert (
        operation_status(queue, ConnectionService())
        == f"1.1.1 {M.SCRIPT_OPERATION}{expected}"
    )


def test_script_status_while_connecting_and_canceling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui.plugins.project.ui.program_queue import operation_status
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import (
        ProgramQueue,
        QueueItem,
        ScriptRun,
    )
    from xknxeditor.prod.parser_v2.ui import UiButton

    connection = ConnectionService()
    connecting = True
    monkeypatch.setattr(connection, "waiting_for_connection", lambda _: connecting)
    queue = ProgramQueue(is_busy=lambda: False, start=lambda _: Future())
    button = UiButton(id="B-1", text="Run", handler="h", online="ConnectionOriented")
    run = ScriptRun(button, progress=50)
    queue.enqueue(QueueItem(1, "1.1.1", "Lamp", None, script=run))
    assert (
        operation_status(queue, connection)
        == f"1.1.1 {M.OPERATION_CONNECTING} — {M.SCRIPT_OPERATION}"
    )
    connecting = False
    run.cancel()
    assert operation_status(queue, connection).startswith(
        f"1.1.1 {M.SCRIPT_CANCELING} — "
    )


def test_an_ended_bus_operation_goes_to_the_history() -> None:
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.operation_text import operation_text, state_text
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        ProgramQueue,
    )

    connection = ConnectionService()
    plugin = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(connection=connection)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    plugin._waiting = deque()  # pyright: ignore[reportPrivateUsage]
    queue = ProgramQueue(is_busy=lambda: False, start=lambda _item: None)
    plugin.program_queue = queue  # pyright: ignore[reportPrivateUsage]

    assert connection.begin_operation("recover", "1.1.1..1.1.9")
    connection.end_operation()
    assert connection.begin_operation("scan_progmode", "broadcast")
    connection.end_operation("failed", "no answer")
    # The queue's own operations have their own history entries.
    assert connection.begin_operation("restart", "1.1.5")
    connection.end_operation()
    plugin.tick()

    failed, recovered = queue.history
    assert operation_text(recovered) == f"{M.OPERATION_RECOVER} 1.1.1..1.1.9"
    assert recovered.state is OperationState.FINISHED
    assert state_text(recovered) == M.OPERATION_FINISHED
    assert recovered.started_at is not None and recovered.ended_at is not None
    assert operation_text(failed) == M.OPERATION_PROGRAMMING_MODE
    assert (failed.state, failed.message) == (OperationState.FAILED, "no answer")
    # Taken once.
    plugin.tick()
    assert len(queue.history) == 2
    assert connection.take_ended_operations() == []


@pytest.mark.parametrize("test", [False, True])
@pytest.mark.parametrize("change", ["project", "address", "application"])
def test_waiting_download_rejects_retargeting(change: str, test: bool) -> None:
    from xknxeditor.app.plugins.project.program_queue import OperationState
    from xknxeditor.download.scope import DownloadScope

    busy = [True]
    evaluations: list[Future[object]] = []
    plugin: Any = _test_plugin(busy, evaluations, [])
    project = plugin._api.project
    device = project.find_device_by_node_id(1)
    project.get_device_info = lambda n: SimpleNamespace(serial_number="MTIzNDU2")
    item = plugin.operations.enqueue_program(
        1,
        DownloadScope.FULL,
        origin="MCP",
        test=test,
        serial_number=None if test else b"123456",
    )
    if change == "project":
        project.download_generation += 1
    elif change == "address":
        device.individual_address = "1.1.6"
    else:
        device.app = SimpleNamespace(
            id="other", facts=SimpleNamespace(is_secure_enabled=False)
        )
    following = plugin.operations.enqueue_program(
        1, DownloadScope.FULL, origin="MCP", test=True
    )
    busy[0] = False
    plugin.program_queue.tick()
    assert item.ended.result(timeout=0).state is OperationState.FAILED
    assert item.message
    assert plugin.program_queue.current is following
    assert len(evaluations) == 1


@pytest.mark.parametrize(
    ("use_serial", "stored", "updated", "expected"),
    [
        (False, "", "MTIzNDU2", [None]),  # A previous download stored the serial.
        (False, "MTIzNDU2", "", [None]),  # An unload cleared it.
        (True, "MTIzNDU2", "AQIDBAUG", [b"123456"]),  # Address the chosen serial.
        (True, None, "MTIzNDU2", [b"123456"]),  # Project I/O during enqueue.
        (True, None, "", []),  # Never fall back to programming mode when required.
        (None, None, "MTIzNDU2", [b"123456"]),  # Full prefers a serial if available.
        (None, None, "", [None]),
    ],
)
def test_waiting_download_keeps_its_addressing_method(
    use_serial: bool | None,
    stored: str | None,
    updated: str,
    expected: list[bytes | None],
) -> None:
    from editor_gui.plugins.project.ui.configure import ProgramRequest
    from xknxeditor.download.scope import DownloadScope

    busy = [True]
    plugin: Any = _test_plugin(busy, [], [])
    project = plugin._api.project
    project.get_device_info = lambda n: (
        SimpleNamespace(serial_number=stored) if stored is not None else None
    )
    project.download_tool_key = lambda d: None
    project.download_ip_secure = lambda d, parts, keyring: None
    project.download_disables_security = lambda d: False
    project.download_routing_blocking = lambda d: None
    plugin._api.log = SimpleNamespace(debug=lambda *a, **k: None)
    connection = plugin._api.connection
    connection.use_serial_number = use_serial is None
    connection.keyring = None
    writes: list[bytes | None] = []

    def program(*args: Any, **kwargs: Any) -> Future[object]:
        writes.append(kwargs["serial_number"])
        return Future()

    connection.program_device = program
    plugin._program_device(
        project.find_device_by_node_id(1),
        ProgramRequest(
            scope=DownloadScope.FULL
            if use_serial is None
            else DownloadScope.INDIVIDUAL_ADDRESS,
            use_serial_number=use_serial is True,
        ),
    )
    project.get_device_info = lambda n: SimpleNamespace(serial_number=updated)
    busy[0] = False
    plugin.program_queue.tick()
    assert writes == expected
    if not expected:
        assert plugin.program_queue.history[0].message == M.DEVICE_CHANGED


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("address_loaded", [True, False])
def test_partial_download_during_project_io(
    preview: bool, address_loaded: bool
) -> None:
    """A missing read during I/O must not turn a partial download into a full one."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from editor_gui.plugins.project.ui.configure import ProgramRequest
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download.scope import DownloadScope

    plugin: Any = _test_plugin([False], [], [])
    project = plugin._api.project
    lock = project._io_lock = threading.RLock()
    project._pid = project.revision = 1
    project._revision_cache = {}
    project._svc = SimpleNamespace(
        device=lambda p, n: SimpleNamespace(
            individual_address_loaded=address_loaded,
            application_program_loaded=True,
            parameters_loaded=False,
            communication_part_loaded=True,
            medium_config_loaded=False,
            serial_number="MTIzNDU2",
        )
    )
    project.get_device_info = lambda n: ProjectService.get_device_info(project, n)
    project.prepare_backbone_key = lambda: None
    project.download_parts = lambda n, s: ProjectService.download_parts(project, n, s)
    project.couplers_needing_download = frozenset
    project.download_tool_key = lambda d: None
    project.download_ip_secure = lambda d, parts, keyring: None
    project.download_disables_security = lambda d: False
    project.download_routing_blocking = lambda d: None
    project.note_running_download = lambda *args, **kwargs: None
    plugin._api.log = SimpleNamespace(debug=lambda *a, **k: None)
    connection = plugin._api.connection
    connection.use_serial_number = True
    connection.keyring = None
    started: list[tuple[DownloadScope, bytes | None]] = []

    def start(
        device: object, scope: DownloadScope, *args: Any, **kwargs: Any
    ) -> Future[object]:
        started.append((scope, kwargs.get("serial_number")))
        return Future()

    connection.program_device = connection.evaluate_device = start
    queue = plugin.operations.program_queue = ProgramQueue(
        is_busy=lambda: False, start=plugin.operations._start_program, io_lock=lock
    )
    device = project.find_device_by_node_id(1)
    with ThreadPoolExecutor(1) as worker:
        worker.submit(lock.acquire).result()
        try:
            if preview:
                plugin._eval_device(device, DownloadScope.PARTIAL)
            else:
                plugin._program_device(
                    device, ProgramRequest(scope=DownloadScope.PARTIAL)
                )
            assert not started
        finally:
            worker.submit(lock.release).result()
    # A preference change while waiting must not change how a full download addresses it.
    connection.use_serial_number = False
    queue.tick()
    if address_loaded:
        assert started == [(DownloadScope.PARAMETERS, None)]
        assert queue.current is not None and queue.current.medium_config
    else:
        assert started == [(DownloadScope.FULL, None if preview else b"123456")]


@pytest.mark.parametrize("switch", ["queued", "running", "never"])
def test_device_info_does_not_follow_a_project_switch(switch: str) -> None:
    from xknxeditor.app.device_info import DeviceInfo
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        ProgramQueue,
    )
    from xknxeditor.recover import AppId

    busy = [switch == "queued"]
    plugin: Any = _test_plugin(busy, [], [])
    project = plugin._api.project
    device = project.find_device_by_node_id(1)
    device.app = SimpleNamespace(
        id="M-00FA_A-A012-51-9712",
        name="Dimmer",
        facts=SimpleNamespace(is_secure_enabled=False),
    )
    recorded: list[int] = []
    project.set_device_commissioning = lambda n, **kw: recorded.append(n)
    project.group_address_style = "ThreeLevel"
    project.group_address_names = dict
    project.expected_group_addresses = lambda d: None
    project.is_coupler = lambda n: False
    plugin.operations._manufacturer_names = dict
    plugin.operations._application_name = lambda d, r: None
    plugin._api.log = SimpleNamespace(info=lambda *a, **k: None)
    bus: Future[DeviceInfo] = Future()
    reads: list[str] = []

    def read(device: Any, **kwargs: Any) -> Future[DeviceInfo]:
        reads.append(device.individual_address)
        return bus

    plugin._api.connection.device_info = read
    queue = plugin.operations.program_queue = ProgramQueue(
        is_busy=lambda: busy[0],
        start=plugin.operations._start_program,
        on_finished=plugin.operations._on_operation_finished,
    )
    item = plugin.operations.queue_device_info(1, False)
    if switch != "never":
        project.download_generation += 1
    busy[0] = False
    queue.tick()
    assert reads == ([] if switch == "queued" else ["1.1.5"])
    bus.set_result(
        DeviceInfo(
            individual_address="1.1.5",
            serial_number=bytes.fromhex("00FAD6B25D85"),
            application=AppId(
                manufacturer_id="M-00FA",
                application_number=0xA012,
                application_version=0x51,
            ),
        )
    )
    state = item.ended.result(timeout=0).state
    if switch == "never":
        assert recorded == [1]
        assert state is OperationState.FINISHED
        assert item.details
    else:
        assert not recorded
        assert state is OperationState.FAILED
        assert item.message == M.DEVICE_CHANGED


def test_project_plugin_wires_the_operations_service(tmp_path: Path) -> None:
    from editor_mcp.tests.server_support import _build_ctx

    api = _build_ctx(tmp_path).api
    operations = api.operations = OperationsService(api)
    plugin = ProjectPlugin(api)
    assert operations.ask_certificate == plugin._ask_certificate  # pyright: ignore[reportPrivateUsage]
    assert operations.on_eval_done == plugin._on_eval_done  # pyright: ignore[reportPrivateUsage]
