"""The report of a failed operation in the Operations panel ("Report Problem…"): the bug report, the
log on the clipboard and the note in between."""

from __future__ import annotations

import datetime
import time
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from editor_mcp.tests.server_support import _build_ctx
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.plugins.project import plugin as plugin_module
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import problem_report as dialog_ui
from editor_gui.plugins.project.ui import program_queue as panel_ui
from editor_gui.strings import set_locale
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app import feedback
from xknxeditor.app.plugins.connection.service import EndedBusOperation
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.problem_report import (
    NAME_REMOVED,
    operation_log,
    report_fields,
    without_names,
)
from xknxeditor.app.plugins.project.program_queue import (
    BusAction,
    OperationState,
    QueueItem,
)
from xknxeditor.download.scope import DownloadScope

from ._clicks import Clicks

_APP_ID = "M-0083_A-0053-10-E76F-O00EF"


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)
    forget_shown_tab_bars()


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def _plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, known: bool = True
) -> ProjectPlugin:
    """A project "Villa Sample" with the device "Kitchen Lamp" (node 1), whose product is
    ``known`` or not."""
    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    device = SimpleNamespace(
        node_id=1,
        name="Kitchen Lamp",
        product_name="DALI Control IP 64" if known else "",
        individual_address="1.1.5",
        app=SimpleNamespace(id=_APP_ID) if known else None,
    )
    interface = SimpleNamespace(
        node_id=2,
        name="Router in the Basement of the Millers",
        product_name="SCN-IP100.03",
        individual_address="1.1.0",
        app=None,
    )
    product = SimpleNamespace(
        manufacturer_name="MDT",
        product_name="DALI Control IP 64",
        order_number="SCN-DALI64.03",
    )
    fakes: dict[str, Any] = {
        "devices": property(lambda _self: [device, interface]),
        "unloaded_devices": property(lambda _self: []),
        "path": property(lambda _self: tmp_path / "Miller Home.xknx"),
        "working_path": property(lambda _self: tmp_path / "mirror" / "4711.xknx"),
        "get_project_metadata": lambda _self: SimpleNamespace(name="Villa Sample"),
        "get_device_info": lambda _self, _node: product if known else None,
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(type(project), name, fake)
    monkeypatch.setattr(
        ctx.api.connection, "connection_label", lambda **_: "1.1.250 MDT SCN-IP100.03"
    )
    return plugin


def _run(plugin: ProjectPlugin, **fields: Any) -> tuple[QueueItem, Future[Any]]:
    """A running restart of the device; its future ends it."""
    bus: Future[Any] = Future()
    item = QueueItem(
        node_id=1,
        address="1.1.5",
        name="Kitchen Lamp",
        scope=None,
        action=BusAction("restart", M.BTN_RESTART_DEVICE, lambda: bus),
        **fields,
    )
    plugin.program_queue.enqueue(item)
    assert item.state is OperationState.RUNNING
    return item, bus


def _failed(plugin: ProjectPlugin, message: str = "No answer") -> QueueItem:
    log = plugin._api.log  # pyright: ignore[reportPrivateUsage]
    log.info("before the operation", plugin="test")
    item, bus = _run(plugin)
    log.info("during the operation", plugin="test")
    bus.set_exception(RuntimeError(message))
    assert item.state is OperationState.FAILED
    # The clock of the log can be coarser than the time between two lines here.
    assert item.started_at is not None and item.ended_at is not None
    log.info("after the operation", plugin="test")
    records = log.get_records()
    for record in records:
        if record.event.startswith("before"):
            record.timestamp = item.started_at.timestamp() - 1
        elif record.event.startswith("after"):
            record.timestamp = item.ended_at.timestamp() + 1
    return item


def test_the_link_has_the_operation_the_product_and_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    query = _query(plugin.operations.problem_report(item).url)
    assert query["what-happened"] == "Restart failed:\n\nNo answer"
    assert query["devices"] == f"MDT DALI Control IP 64, SCN-DALI64.03, {_APP_ID}"
    assert query["connection"] == "1.1.250 MDT SCN-IP100.03"
    # Next to what every bug report has.
    for field, text in _query(feedback.bug_report_url()).items():
        assert query[field] == text


def test_the_log_is_the_operations_and_not_in_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    report = plugin.operations.problem_report(_failed(plugin))
    assert "during the operation" in report.log
    assert "before the operation" not in report.log
    assert "after the operation" not in report.log
    assert "during" not in report.url


def test_the_names_are_not_in_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin, "Kitchen Lamp of Villa Sample (1.1.5) does not answer")
    url = plugin.operations.problem_report(item).url
    for word in ("Kitchen", "Lamp", "Villa", "Sample"):
        assert word not in url
    assert (
        f"{NAME_REMOVED} of {NAME_REMOVED} (1.1.5) does not answer"
        in (_query(url)["what-happened"])
    )
    # The panel still shows the whole message.
    assert item.message is not None and "Kitchen Lamp" in item.message


def test_without_product_data_the_devices_stay_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch, known=False)
    query = _query(plugin.operations.problem_report(_failed(plugin)).url)
    assert "devices" not in query
    assert query["what-happened"] and query["connection"]


def test_a_device_that_cannot_be_read_does_not_stop_the_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)

    def broken(_self: Any) -> None:
        raise RuntimeError("database is locked")

    project = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(type(project), "get_project_metadata", broken)
    monkeypatch.setattr(type(project), "get_device_info", lambda _self, _n: broken(0))
    path = project.path
    item = _failed(plugin, f"Kitchen Lamp: cannot write {path} (Miller Home_old)")
    assert plugin.program_queue.current is None
    query = _query(plugin.operations.problem_report(item).url)
    assert "devices" not in query
    assert query["what-happened"] == (
        f"Restart failed:\n\n{NAME_REMOVED}: cannot write {NAME_REMOVED} "
        f"({NAME_REMOVED}_old)"
    )


@pytest.mark.parametrize(
    ("label", "shown"),
    [
        # The interface stores 30 characters of its name.
        ("1.1.250 Router in the Basement of the", f"1.1.250 {NAME_REMOVED}"),
        # Named like this before the device was renamed.
        ("1.1.250 Kitchen Lamp of the Millers", f"1.1.250 {NAME_REMOVED}"),
        # A script's connection has no address.
        ("Router in the Basement of the", NAME_REMOVED),
        ("1.1.250 MDT SCN-IP100.03", "1.1.250 MDT SCN-IP100.03"),
        ("1.1.250", "1.1.250"),
    ],
)
def test_the_name_a_download_gave_the_interface_is_not_in_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, shown: str
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    connection = plugin._api.connection  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(connection, "connection_label", lambda **_: label)
    query = _query(plugin.operations.problem_report(_failed(plugin)).url)
    assert query["connection"] == shown


@pytest.mark.parametrize(
    "label",
    [
        # What the current version writes.
        "1.1.250 Mühlenhof 4  Verteiler",
        # What an earlier version wrote: the whole name became ASCII.
        "1.1.250 Muhlenhof 4  Verteiler",
    ],
)
def test_the_interface_name_of_an_earlier_download_is_not_in_the_link(
    label: str,
) -> None:
    item = QueueItem(node_id=1, address="1.1.5", name="", scope=None)
    item.connection = label
    fields = report_fields(item, names=["Mühlenhof 4 \u2013 Verteiler"])
    assert fields["connection"] == f"1.1.250 {NAME_REMOVED}"


def test_a_name_in_another_script_leaves_the_product_words() -> None:
    item = QueueItem(node_id=1, address="", name="", scope=None)
    item.message, item.connection = "No KNX Secure key", "1.1.250 MDT SCN-IP100.03"
    # An interface stores only "MDT" and "KNX" of these.
    fields = report_fields(item, names=["Диммер MDT", "Реле KNX"])
    assert fields["what-happened"].endswith(item.message)
    assert fields["connection"] == item.connection


def test_a_device_named_as_its_product_keeps_the_products_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item, bus = _run(plugin)
    device = plugin._api.project.devices[0]  # pyright: ignore[reportPrivateUsage]
    item.name = device.name = device.product_name
    bus.set_exception(RuntimeError("DALI Control IP 64 refused it"))
    query = _query(plugin.operations.problem_report(item).url)
    assert query["what-happened"].endswith("DALI Control IP 64 refused it")


def test_a_connection_opened_for_the_operation_is_in_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    labels: list[str | None] = [None]
    connection = plugin._api.connection  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(connection, "connection_label", lambda **_: labels[0])
    item, bus = _run(plugin)
    assert item.connection is None
    labels[0] = "1.1.250 MDT SCN-IP100.03"
    bus.set_exception(RuntimeError("No answer"))
    labels[0] = None
    query = _query(plugin.operations.problem_report(item).url)
    assert query["connection"] == "1.1.250 MDT SCN-IP100.03"


@pytest.mark.parametrize("opened_for_it", [False, True])
@pytest.mark.parametrize(
    ("label", "shown"),
    [("1.1.250 knx.miller.example", "1.1.250"), ("knx.miller.example", None)],
)
def test_the_address_the_user_typed_is_not_in_the_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    shown: str | None,
    opened_for_it: bool,
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    connection = plugin._api.connection  # pyright: ignore[reportPrivateUsage]
    # The interface reports no name: the editor shows the address instead.
    labels: list[str | None] = [None if opened_for_it else label]
    monkeypatch.setattr(connection, "connection_label", lambda **_: labels[0])
    connection.typed_address = None if opened_for_it else "knx.miller.example"
    item, bus = _run(plugin)
    labels[0], connection.typed_address = label, "knx.miller.example"
    bus.set_exception(RuntimeError("No answer"))
    connection.typed_address = None
    # The panel still shows it.
    assert item.connection == label
    report = plugin.operations.problem_report(item)
    assert _query(report.url).get("connection") == shown
    assert "miller" not in report.url


def test_the_report_keeps_the_device_as_it_was_when_it_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    before = plugin.operations.problem_report(item)
    # Another project: node 1 is another device there.
    project = plugin._api.project  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(type(project), "devices", property(lambda _self: []))
    monkeypatch.setattr(type(project), "get_device_info", lambda _self, _node: None)
    assert plugin.operations.problem_report(item) == before


def test_an_operation_of_another_project_does_not_get_this_ones_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    api = plugin._api  # pyright: ignore[reportPrivateUsage]
    label = "1.1.250 Router in the Basement of the"
    monkeypatch.setattr(api.connection, "connection_label", lambda **_: label)
    item, bus = _run(plugin)
    # Another project is opened while it runs.
    item.generation -= 1
    monkeypatch.setattr(type(api.project), "devices", property(lambda _self: []))
    monkeypatch.setattr(type(api.project), "path", property(lambda _self: None))
    monkeypatch.setattr(type(api.project), "get_project_metadata", lambda _self: None)
    bus.set_exception(RuntimeError("Villa Sample: Kitchen Lamp does not answer"))
    query = _query(plugin.operations.problem_report(item).url)
    assert "devices" not in query
    # The names are those of the project it was started in.
    assert query["what-happened"] == (
        f"Restart failed:\n\n{NAME_REMOVED}: {NAME_REMOVED} does not answer"
    )
    assert query["connection"] == f"1.1.250 {NAME_REMOVED}"
    assert not item.private_names


def test_a_failed_bus_operation_without_a_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    now = datetime.datetime.now()
    plugin.program_queue.record_bus_operation(
        EndedBusOperation("recover", "1.0.1..1.0.20", now, now, "failed", "No answer")
    )
    item = plugin.program_queue.history[0]
    query = _query(plugin.operations.problem_report(item).url)
    assert query["what-happened"] == (
        "Recover Project from Bus 1.0.1..1.0.20 failed:\n\nNo answer"
    )
    assert "devices" not in query and "connection" not in query


def test_only_a_failed_operation_keeps_what_a_report_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item, bus = _run(plugin)
    bus.set_result(None)
    assert item.state is OperationState.FINISHED
    assert item.report_fields is None


def test_the_operation_is_named_in_english() -> None:
    item = QueueItem(node_id=1, address="1.1.5", name="", scope=DownloadScope.FULL)
    set_locale("de")
    try:
        assert report_fields(item) == {"what-happened": "Download (Full) failed"}
    finally:
        set_locale("en")


def test_an_action_is_named_in_english(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    set_locale("de")
    try:
        # Not connected: they fail at once.
        for kind, options in (
            ("restart", {}),
            ("reset", {"erase_code": 7}),
            ("dali", {"text": "Scannen…", "op": None}),
        ):
            plugin.operations.enqueue_action(1, kind, **options)
        texts = [
            (item.action.text, (item.report_fields or {})["what-happened"])
            for item in reversed(plugin.program_queue.history)
            if item.action is not None
        ]
    finally:
        set_locale("en")
    assert texts[0][0] == "Neustart"
    assert [what.split(" failed")[0] for _, what in texts] == [
        "Restart",
        f"{M.RESET_POPUP_TITLE} ({M.RESET_FACTORY_KEEP_IA})",
        # What the caller named it stays as it was shown.
        f"{M.EDITOR_TAB_DALI}: Scannen",
    ]


def test_names_are_removed_as_whole_words() -> None:
    names = ["Lamp", "Lamp Hall", "WC", "1", "101", " ", ""]
    # A name in another word and a number (part of an address) stay.
    assert without_names("Lamp Hall, Lamp, WC, Lamps, 1.1.101", names) == (
        f"{NAME_REMOVED}, {NAME_REMOVED}, {NAME_REMOVED}, Lamps, 1.1.101"
    )
    # Next to an underscore, as in a file name; and a project named by its job number.
    assert without_names("Villa_old, 2024-117, 1.0", ["Villa", "2024-117", "1.0"]) == (
        f"{NAME_REMOVED}_old, {NAME_REMOVED}, 1.0"
    )
    # Chinese and Japanese put no spaces around a name.
    assert without_names("设备厨房正在编程 Lampを", ["厨房", "Lamp"]) == (
        f"设备{NAME_REMOVED}正在编程 {NAME_REMOVED}を"
    )
    assert without_names("a (b) c+", ["(b) c+"]) == f"a {NAME_REMOVED}"


def _log(*seconds: float) -> LogService:
    log = LogService()
    for second in seconds:
        log._store(LogRecord(second, "info", "test", f"at {second}"))  # pyright: ignore[reportPrivateUsage]
    return log


def test_the_log_lines_include_the_first_and_the_last_moment() -> None:
    start = datetime.datetime(2026, 5, 1, 12, 0, 0)
    end = start + datetime.timedelta(seconds=10)
    first, last = start.timestamp(), end.timestamp()
    item = QueueItem(node_id=1, address="", name="", scope=None)
    log = _log(first - 0.01, first, first + 5, last + 0.0000005, last + 0.01)
    # It never started: nothing in the log is its own.
    item.ended_at = end
    assert operation_log(item, log) == ""
    item.started_at = start
    lines = operation_log(item, log).splitlines()
    assert [line.split("at ")[1] for line in lines] == [
        str(first),
        str(first + 5),
        str(last + 0.0000005),
    ]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="no tzset on Windows")
def test_the_log_in_the_hour_repeated_when_summer_time_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        start = datetime.datetime(2026, 10, 25, 2, 10, fold=1)
        item = QueueItem(node_id=1, address="", name="", scope=None)
        item.started_at, item.ended_at = start, start.replace(second=20)
        assert "at " in operation_log(item, _log(start.timestamp() + 5))
    finally:
        monkeypatch.undo()
        time.tzset()


class _Screen:
    """The Operations panel and the dialogs, drawn as the app does."""

    def __init__(self, plugin: ProjectPlugin, monkeypatch: pytest.MonkeyPatch) -> None:
        self.plugin = plugin
        self.copied: list[str] = []
        self.opened: list[str] = []
        self.texts: list[str] = []
        self.clicks = Clicks(monkeypatch, panel_ui, dialog_ui)
        wrapped = imgui.text_wrapped
        monkeypatch.setattr(
            imgui, "text_wrapped", lambda text: self.texts.append(text) or wrapped(text)
        )
        imgui.get_platform_io().platform_set_clipboard_text_fn = lambda _c, text: (
            self.copied.append(text)
        )

    def frames(self, count: int = 3) -> None:
        self.texts.clear()
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Operations")
            self.plugin._program_queue_panel.render()  # pyright: ignore[reportPrivateUsage]
            imgui.end()
            self.plugin._problem_report_dialog.render()  # pyright: ignore[reportPrivateUsage]
            imgui.end_frame()

    def show(self, item: QueueItem) -> None:
        """The History tab with the details of ``item`` open."""
        from xknxeditor.app.plugins.project.operation_text import (
            operation_text,
            state_text,
        )

        self.plugin._program_queue_panel._select = False  # pyright: ignore[reportPrivateUsage]
        self.clicks.open.add(f"{operation_text(item)}: {state_text(item)}###status")
        self.frames()


_BUTTON = "Report Problem…##report_problem"


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("browser", [False, True])
def test_the_note_comes_before_the_form_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser: bool
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    screen = _Screen(plugin, monkeypatch)
    if browser:
        # The browser UI: the link opens in the user's browser, through the app's page.
        hub = SimpleNamespace(open_url=screen.opened.append)
        monkeypatch.setattr(web, "active_hub", hub)
    else:
        monkeypatch.setattr(
            "webbrowser.open", lambda url: screen.opened.append(url) or True
        )
    report = plugin.operations.problem_report(item)
    screen.show(item)
    assert screen.copied == []
    screen.clicks.items.add(_BUTTON)
    screen.frames()
    assert not screen.clicks.items
    assert screen.copied == [report.log]
    assert S.PROBLEM_REPORT_LOG_COPIED in screen.texts
    assert S.PROBLEM_REPORT_PUBLIC in screen.texts
    assert screen.opened == []
    screen.clicks.button = S.PROBLEM_REPORT_OPEN
    screen.frames()
    assert screen.opened == [report.url]
    screen.frames()
    assert S.PROBLEM_REPORT_PUBLIC not in screen.texts


@pytest.mark.usefixtures("context")
def test_cancel_opens_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    screen = _Screen(plugin, monkeypatch)
    monkeypatch.setattr("webbrowser.open", screen.opened.append)
    screen.show(item)
    screen.clicks.items.add(_BUTTON)
    screen.frames()
    screen.clicks.button = S.BTN_CANCEL
    screen.frames()
    assert screen.clicks.button is None
    assert screen.opened == []


@pytest.mark.usefixtures("context")
def test_a_cleared_log_leaves_the_clipboard_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    plugin._api.log.clear()  # pyright: ignore[reportPrivateUsage]
    screen = _Screen(plugin, monkeypatch)
    screen.show(item)
    screen.clicks.items.add(_BUTTON)
    screen.frames()
    assert screen.copied == []
    assert S.PROBLEM_REPORT_NO_LOG in screen.texts
    assert S.PROBLEM_REPORT_LOG_COPIED not in screen.texts


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("state", list(OperationState))
@pytest.mark.parametrize("unconfirmed", [False, True])
def test_only_a_failed_operation_offers_the_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    state: OperationState,
    unconfirmed: bool,
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)
    item = _failed(plugin)
    item.state, item.unconfirmed = state, unconfirmed
    screen = _Screen(plugin, monkeypatch)
    reported: list[QueueItem] = []
    plugin._program_queue_panel._on_report = reported.append  # pyright: ignore[reportPrivateUsage]
    screen.show(item)
    screen.clicks.items.add(_BUTTON)
    screen.frames()
    assert reported == ([item] if state is OperationState.FAILED else [])


@pytest.mark.parametrize("raises", [False, True])
def test_a_form_that_does_not_open_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raises: bool
) -> None:
    plugin = _plugin(tmp_path, monkeypatch)

    def fail(_url: str) -> bool:
        if raises:
            raise OSError("no browser")
        return False

    monkeypatch.setattr(plugin_module, "open_url", fail)
    plugin._open_bug_report("https://example.org")  # pyright: ignore[reportPrivateUsage]
    records = plugin._api.log.get_records()  # pyright: ignore[reportPrivateUsage]
    # What the user is told goes to the log as well here, as a warning.
    errors = [r.payload["error"] for r in records if r.level == "error"]
    assert errors == ["no browser"]
