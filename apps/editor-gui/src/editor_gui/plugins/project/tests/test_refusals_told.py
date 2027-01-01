"""An action in the project that is refused or fails: the user gets one message in their language,
the log keeps the technical entry (#1271)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from editor_gui.plugins.project import plugin as plugin_module
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.device import device_label
from xknxeditor.app.device_plugins import PluginConfirmation
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugin_blob_readers.siemens_dali import writer
from xknxeditor.app.plugin_blob_readers.siemens_dali.writer import EditError
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.connection.messages import S as CONNECTION
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.plugins.project import (
    generic_plugin_views,
    param_edits,
    project_file_diff,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.scope import DownloadScope, PartialDownload
from xknxeditor.proj import ProjectPasswordRequired

from .bulk_undo_support import proj as proj
from .duplicate_group_addresses_support import _telling

# pyright: reportPrivateUsage=false


class _Editor:
    def __init__(self, project: ProjectService) -> None:
        self.plugin, self.told = _telling(project)
        self.log = LogService()
        self.api: Any = self.plugin._api
        self.api.log = self.log
        self.project = project
        self.device = project.devices[0]
        self.label = device_label(self.device)
        self.log.take_new()

    def take(self) -> tuple[list[str], LogRecord]:
        """Every message the user sees, and the one log entry."""
        (record,) = [r for r in self.log.take_new() if r.level in ("warning", "error")]
        toast = log_toast(record.level, record.plugin, record.event, record.payload)
        shown = [*self.told, *([toast] if toast is not None else [])]
        self.told.clear()
        return shown, record


@pytest.fixture
def editor(proj: ProjectService) -> _Editor:
    return _Editor(proj)


def _raising(error: Exception) -> Callable[..., Any]:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    return fail


_BINDING = cast(Any, SimpleNamespace(container_tag="SensorList"))
_EDITS: dict[str, Callable[[ProjectPlugin, Any, bool], Any]] = {
    "siemens blob edit: device has no binary_data entry": lambda p, d, r: (
        p.handle_param_change(d, "siemens_blob:x", "1", raise_on_error=r)
    ),
    "dali backup edit: blob not found": lambda p, d, r: p.handle_param_change(
        d, "dali_backup:Name:C:0:A", "1", raise_on_error=r
    ),
    "add collection item: device has no BLOB_PARA": lambda p, d, r: (
        p.add_plugin_collection_item(d, _BINDING, "1", "A", raise_on_error=r)
    ),
    "remove collection item: device has no BLOB_PARA": lambda p, d, r: (
        p.remove_plugin_collection_item(d, _BINDING, "1", raise_on_error=r)
    ),
}


@pytest.mark.parametrize("event", _EDITS)
def test_a_device_without_plugin_settings_is_named(editor: _Editor, event: str) -> None:
    reason = M.PLUGIN_CONFIG_MISSING.format(device=editor.label)
    _EDITS[event](editor.plugin, editor.device, False)
    shown, record = editor.take()
    assert shown == [reason] and record.event == event
    # The window and MCP get it as an error instead.
    with pytest.raises(ValueError) as refused:
        _EDITS[event](editor.plugin, editor.device, True)
    assert str(refused.value) == reason
    assert editor.told == [] and editor.log.take_new() == []


def test_programming_without_plugin_settings_is_told(editor: _Editor) -> None:
    editor.plugin._handle_program_dca(editor.device)
    assert editor.take()[0] == [M.PLUGIN_CONFIG_MISSING.format(device=editor.label)]


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            lambda: EditError("no free slot", M.SIEMENS_LIST_FULL),
            lambda _d: M.SIEMENS_LIST_FULL,
        ),
        (
            lambda: EditError("locator did not resolve: x"),
            lambda d: M.PLUGIN_CONFIG_NOT_CHANGED.format(device=d),
        ),
    ],
)
def test_a_refused_change_of_a_siemens_gateway_is_told(
    editor: _Editor,
    monkeypatch: pytest.MonkeyPatch,
    error: Callable[[], EditError],
    text: Callable[[str], str],
) -> None:
    for name in ("add_item", "remove_item", "apply_edit"):
        monkeypatch.setattr(writer, name, _raising(error()))
    device: Any = SimpleNamespace(
        node_id=editor.device.node_id,
        individual_address=editor.device.individual_address,
        name=editor.device.name,
        app=None,
        binary_data=[SimpleNamespace(name="BLOB_PARA", data=b"x")],
    )
    monkeypatch.setattr(param_edits, "device_label", lambda _d: editor.label)
    plugin = editor.plugin
    edits: list[Callable[[bool], None]] = [
        lambda r: plugin.add_plugin_collection_item(
            device, _BINDING, "1", "A", raise_on_error=r
        ),
        lambda r: plugin.remove_plugin_collection_item(
            device, _BINDING, "1", raise_on_error=r
        ),
        lambda r: plugin._apply_siemens_blob_edit(
            device, "siemens_blob:x", "1", raise_on_error=r
        ),
    ]
    for edit in edits:
        edit(False)
        shown, record = editor.take()
        assert shown == [text(editor.label)]
        assert record.payload["error"] == str(error())
        with pytest.raises(ValueError) as refused:
            edit(True)
        assert str(refused.value) == (error().reason or str(error()))


@pytest.mark.parametrize(
    ("ref_id", "method", "event"),
    [
        ("dali_backup:a:b", "_apply_dali_backup_edit", "dali backup edit rejected"),
        ("triton_lcd:a", "_apply_triton_lcd_edit", "triton lcd edit rejected"),
    ],
)
def test_a_refused_change_of_plugin_settings_is_told(
    editor: _Editor,
    monkeypatch: pytest.MonkeyPatch,
    ref_id: str,
    method: str,
    event: str,
) -> None:
    for error, text in (
        ("Too long", M.PLUGIN_CHANGE_REFUSED.format(error="Too long")),
        # The name of a part of the stored data means nothing to the user.
        (
            f"target not found: '{ref_id}'",
            M.PLUGIN_CONFIG_NOT_CHANGED.format(device=editor.label),
        ),
    ):
        monkeypatch.setattr(editor.plugin, method, _raising(ValueError(error)))
        editor.plugin.handle_param_change(editor.device, ref_id, "1")
        shown, record = editor.take()
        assert shown == [text]
        assert record.event == event and record.payload["error"] == error


def test_a_refused_change_of_a_native_plugin_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import plugin_providers

    monkeypatch.setattr(plugin_providers, "handles_parameter", lambda *_a: True)
    monkeypatch.setattr(
        editor.project, "edit_plugin_parameter", _raising(ValueError("Too long"))
    )
    editor.plugin.handle_param_change(editor.device, "a", "1")
    assert editor.take()[0] == [M.PLUGIN_CHANGE_REFUSED.format(error="Too long")]


@pytest.mark.parametrize("at_field", [False, True])
@pytest.mark.parametrize("channels", [False, True])
def test_a_refused_parameter_is_told_unless_its_field_shows_it(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, at_field: bool, channels: bool
) -> None:
    fail = _raising(ValueError("Out of range"))
    monkeypatch.setattr(editor.project, "set_param", fail)
    monkeypatch.setattr(editor.project, "set_param_in_channels", fail)
    if at_field:
        editor.device.param_errors["P-1"] = "Out of range"
    change = (
        editor.plugin._handle_param_change_channels
        if channels
        else editor.plugin.handle_param_change
    )
    change(editor.device, "P-1", "1")
    shown, record = editor.take()
    assert shown == ([] if at_field else ["Out of range"])
    assert record.event == "parameter change rejected"
    assert record.payload["param"] == "P-1"


def test_a_segment_that_is_gone_is_told(editor: _Editor) -> None:
    editor.plugin._on_move_device_to_segment(
        editor.device, cast(Any, SimpleNamespace(id=999_999))
    )
    shown, record = editor.take()
    assert shown == [S.REFUSED_SEGMENT_GONE]
    assert record.payload["error"] == "no segment with id 999999"


def test_a_line_without_room_for_the_additional_addresses_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj import AdditionalAddressError

    error = AdditionalAddressError(AdditionalAddressError.NOT_ENOUGH, "too few")
    monkeypatch.setattr(editor.project, "move_device_to_segment", _raising(error))
    editor.plugin._on_move_device_to_segment(
        editor.device, cast(Any, SimpleNamespace(id=1))
    )
    assert editor.take()[0] == [M.ADDITIONAL_ADDRESSES_NOT_ENOUGH]


def test_a_triton_file_that_fails_is_told_once(editor: _Editor, tmp_path: Any) -> None:
    editor.plugin._import_triton_prj(editor.device, str(tmp_path / "missing.prj"))
    shown, record = editor.take()
    assert shown == [S.PLUGIN_PARAMS_PRJ_FAILED.format(error=record.payload["error"])]


def test_a_triton_display_that_fails_is_told_once(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    fail = _raising(ValueError("too long"))
    monkeypatch.setattr(editor.project, "setup_triton_display", fail)
    monkeypatch.setattr(editor.project, "export_triton_prj", fail)
    from xknxeditor.vendor.triton import DeviceType

    plugin = cast(Any, editor.plugin)
    plugin._handle_setup_display(editor.device, next(iter(DeviceType)).value)
    assert editor.take()[0] == [S.PLUGIN_PARAMS_PRJ_FAILED.format(error="too long")]
    plugin._triton_prj_save = None
    plugin._handle_export_prj(editor.device)
    failed = S.PLUGIN_PARAMS_PRJ_EXPORT_FAILED
    assert editor.take()[0] == [failed.format(error="too long")]
    target = str(tmp_path / "missing" / "display.prj")
    plugin._triton_prj_save = SimpleNamespace(ready=lambda: True, result=lambda: target)
    plugin._triton_prj_save_data = b"x"
    plugin._poll_triton_prj_save()
    shown, record = editor.take()
    assert shown == [failed.format(error=record.payload["error"])]


def test_plugin_settings_that_cannot_be_read_are_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    device: Any = SimpleNamespace(
        node_id=editor.device.node_id,
        app=SimpleNamespace(
            program=SimpleNamespace(
                static=SimpleNamespace(
                    extension=SimpleNamespace(baggage=[SimpleNamespace(ref_id="b")])
                )
            )
        ),
        binary_data=[SimpleNamespace(name="BLOB", data=b"x")],
    )
    views = generic_plugin_views.GenericPluginViews(editor.api)
    monkeypatch.setattr(generic_plugin_views, "is_xml_baggage", lambda _id: True)
    monkeypatch.setattr(generic_plugin_views, "device_label", lambda _d: editor.label)
    monkeypatch.setattr(
        generic_plugin_views, "read_generic_view", _raising(ValueError("damaged"))
    )
    monkeypatch.setattr(views, "_sources_for", lambda *_a: object())
    assert views._build_view(device, False, "en", None) is None
    assert editor.take()[0] == [
        M.PLUGIN_SETTINGS_UNREADABLE.format(device=editor.label)
    ]


def test_a_project_that_cannot_be_compared_is_told_in_the_window(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        project_file_diff, "_compare_with_file", _raising(OSError("damaged"))
    )
    outcome = project_file_diff.compare_project_file(
        editor.api, "a.xknx", None, None, (None, None)
    )
    assert outcome.error == "damaged"
    assert editor.take()[0] == []


def test_secure_commissioning_without_a_password_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        editor.project, "set_secure_commissioning", _raising(ProjectPasswordRequired())
    )
    editor.plugin._change_secure_commissioning(editor.device, True)
    assert editor.take()[0] == [M.SECURE_DOWNLOAD_PASSWORD_REQUIRED]


def test_a_device_changed_before_the_answer_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone: Any = SimpleNamespace(matches=lambda _project: False)
    editor.plugin._deactivate_secure_commissioning(editor.device, target=gone)
    assert editor.take()[0] == [M.DEVICE_CHANGED]

    answers: list[Callable[[], None]] = []
    monkeypatch.setattr(
        editor.project, "secure_tunnelling_impact", lambda _d: [object()]
    )
    monkeypatch.setattr(editor.plugin, "_assignment_labels", lambda *_a: [])
    monkeypatch.setattr(
        plugin_module.DownloadTarget, "capture", lambda *_a: gone, raising=True
    )
    monkeypatch.setattr(
        editor.plugin,
        "_secure_commissioning_dialog",
        SimpleNamespace(open=lambda *a, **_k: answers.append(a[3])),
        raising=False,
    )
    editor.plugin._deactivate_secure_tunnelling(editor.device)
    answers[0]()
    assert editor.take()[0] == [M.DEVICE_CHANGED]


def test_a_form_that_does_not_open_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_module, "open_url", lambda _url: False)
    editor.plugin._open_bug_report("https://example.org/new")
    assert editor.take()[0] == [S.BUG_REPORT_NOT_OPENED]


def test_help_that_cannot_be_read_is_told_once(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    views = generic_plugin_views.GenericPluginViews(editor.api)
    info = SimpleNamespace(hardware2program_ref_id="H")
    monkeypatch.setattr(editor.project, "get_device_info", lambda _id: info)
    editor.api.catalog = SimpleNamespace(
        get_program_source=lambda _ref: ("p.knxprod", "M")
    )
    monkeypatch.setattr(
        generic_plugin_views.Baggages, "from_archive", _raising(OSError("gone"))
    )
    for _ in range(2):
        views.device_baggages(editor.device)
    assert editor.take()[0] == [M.PRODUCT_HELP_UNAVAILABLE.format(device=editor.label)]


# --- operations in the Operations panel -----------------------------------------------------


def _queue(address: str) -> tuple[OperationsService, ConnectionService, list[str], Any]:
    device = SimpleNamespace(
        node_id=7,
        name="Dimmer",
        individual_address=address,
        app=None,
        download_plugin_required=False,
    )
    project = Mock(
        io_lock=None, download_generation=1, devices=[device], unloaded_devices=[]
    )
    project.path = project.working_path = None
    project.get_project_metadata.return_value = None
    project.get_device_info.return_value = None
    project.download_tool_key.return_value = None
    project.find_device_by_node_id.return_value = device
    project.download_parts.return_value = PartialDownload(DownloadScope.FULL)
    connection = ConnectionService()
    log = LogService()
    connection.set_logger(Logger(log, "connection"))
    connection.set_connection(cast(Any, SimpleNamespace(current_address="1.1.1")), None)
    told: list[str] = []
    connection.tell = told.append
    assert isinstance(connection.identifying, Identifying)
    api = PluginAPI(1, project, Mock(), connection, log)
    return OperationsService(api), connection, told, log


def test_the_operations_panel_alone_tells_why_an_operation_did_not_start() -> None:
    service, _connection, told, log = _queue("")
    item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None and item.state is OperationState.FAILED
    assert item.message == CONNECTION.REFUSED_NO_ADDRESS.format(device="Dimmer")
    assert told == []
    assert all(
        log_toast(r.level, r.plugin, r.event, r.payload) is None for r in log.take_new()
    )


def test_the_operations_panel_tells_that_the_bus_became_busy() -> None:
    service, connection, told, _log = _queue("1.1.7")
    with pytest.MonkeyPatch.context() as patch:
        # Taken by something else between the queue's look and the start.
        patch.setattr(connection, "begin_operation", lambda *_a: False)
        item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None and item.message == CONNECTION.REFUSED_BUSY
    assert told == []


def test_the_operations_panel_does_not_tell_an_older_reason() -> None:
    service, connection, _told, _log = _queue("1.1.7")
    connection._refuse_busy()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(connection, "program_device", lambda *_a, **_k: None)
        item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None and item.state is OperationState.FAILED
    assert item.message != CONNECTION.REFUSED_BUSY


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        (PluginConfirmation.HARDWARE, M.PLUGIN_DOWNLOAD_REQUIRED),
        (PluginConfirmation.CONFIGURATION, M.PLUGIN_DOWNLOAD_OVERWRITES),
        (PluginConfirmation.INCOMPLETE, M.PLUGIN_DOWNLOAD_INCOMPLETE),
    ],
)
def test_a_reason_the_panel_says_in_more_detail_stays(
    reason: PluginConfirmation, text: str
) -> None:
    from xknxeditor.app import device_plugins

    service, _connection, told, _log = _queue("1.1.7")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            device_plugins, "download_needs_plugin_confirmation", lambda _d: True
        )
        patch.setattr(device_plugins, "plugin_confirmation", lambda _d: reason)
        item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None and item.message == text
    assert told == []


@pytest.mark.parametrize("connected", [False, True])
@pytest.mark.parametrize("needs_plugin", [False, True])
def test_blocked_writes_are_the_reason_in_the_panel(
    connected: bool, needs_plugin: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import device_plugins

    monkeypatch.setattr(
        device_plugins, "download_needs_plugin_confirmation", lambda _d: needs_plugin
    )
    service, connection, told, _log = _queue("1.1.7")
    connection.block_bus_writes = True
    opened = Mock()
    connection.operation_connector = cast(
        Any, SimpleNamespace(open=opened, opened_for_operations=lambda: False)
    )
    if not connected:
        connection.set_connection(None, None)
    item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None and item.state is OperationState.FAILED
    assert item.message == CONNECTION.REFUSED_WRITES_BLOCKED
    opened.assert_not_called()
    assert told == []


def test_a_queued_operation_that_waits_for_its_connection_tells_it_in_the_panel() -> (
    None
):
    service, connection, told, _log = _queue("")
    connection.set_connection(None, None)
    opening: Future[None] = Future()
    connection.operation_connector = cast(
        Any,
        SimpleNamespace(
            open=lambda: opening,
            release=lambda: None,
            submit=lambda fn: fn(),
            opened_for_operations=lambda: False,
        ),
    )
    item = service.enqueue_program(7, DownloadScope.FULL, origin=None)
    assert item is not None
    connection.set_connection(cast(Any, SimpleNamespace(current_address="1.1.1")), None)
    opening.set_result(None)
    service.tick()
    assert item.state is OperationState.FAILED
    assert item.message == CONNECTION.REFUSED_NO_ADDRESS.format(device="Dimmer")
    assert told == []
