"""Operations without a panel or a main-thread executor."""

from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from xknx.exceptions import ConfirmationError, ManagementConnectionTimeout

from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP, OperationState
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    DownloadError,
    PartialDownloadError,
    SerialNumberTakenOver,
)
from xknxeditor.download.scope import DownloadScope, PartialDownload
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.proj import ProjectWriteError, WriteProblem


def _setup() -> tuple[OperationsService, Mock, Mock]:
    device = SimpleNamespace(
        node_id=7, name="Dimmer", individual_address="1.1.7", app=None
    )
    project = Mock(
        io_lock=None,
        download_generation=1,
        devices=[device],
        unloaded_devices=[],
        path=None,
        working_path=None,
    )
    project.get_project_metadata.return_value = None
    project.get_device_info.return_value = None
    project.find_device_by_node_id.return_value = device
    project.download_parts.return_value = PartialDownload(DownloadScope.FULL)
    connection = Mock(identifying=Identifying())
    connection.busy_for_queue.return_value = False
    connection.take_refusal.return_value = None
    connection.take_ended_operations.return_value = []
    connection.connection_label.return_value = "USB"
    api = PluginAPI(1, project, Mock(), connection, Mock())
    return OperationsService(api), project, connection


@pytest.mark.parametrize("after_connect", [False, True])
def test_mcp_gets_the_missing_certificate_message_without_a_dialog(
    after_connect: bool,
) -> None:
    service, _, connection = _setup()
    ask = service.ask_certificate = Mock()
    error = DeviceCertificateRequired("1.1.7")
    if after_connect:
        future: Future[Any] = Future()
        connection.program_device.return_value = future
        future.set_exception(error)
    else:
        connection.program_device.side_effect = error
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    assert item is not None and item.state is OperationState.FAILED
    assert item.message == S.DEVICE_CERTIFICATE_REQUIRED
    ask.assert_not_called()


@pytest.mark.parametrize(("origin", "button"), [(None, True), (ORIGIN_MCP, False)])
def test_only_the_editor_has_the_user_press_the_button_for_an_unload(
    origin: str | None, button: bool
) -> None:
    """Over MCP nobody is asked to: the address goes by serial number, or the device is switched
    to programming mode."""
    service, project, connection = _setup()
    project.download_parts.return_value = PartialDownload(DownloadScope.UNLOAD_ALL)
    connection.program_device.return_value = Future[Any]()
    service.enqueue_program(7, DownloadScope.UNLOAD_ALL, origin=origin)
    options = connection.program_device.call_args.kwargs
    assert options["in_programming_mode"] is button


def test_the_filter_table_recorded_is_the_one_written() -> None:
    """A link made while the coupler is loaded is not in the table it got."""
    service, project, connection = _setup()
    written = SimpleNamespace(filter_table=b"written")
    project.group_communication_for.return_value = written
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.group_communication_for.return_value = SimpleNamespace(
        filter_table=b"later"
    )
    future.set_result(None)
    service.tick()
    assert connection.program_device.call_args.args[2] is written
    recorded = project.record_download.call_args.kwargs
    assert recorded["filter_table"] == b"written"


def test_takeover_retries_once_with_the_confirmed_serial() -> None:
    service, project, connection = _setup()
    first: Future[Any] = Future()
    retry: Future[Any] = Future()
    connection.program_device.side_effect = [first, retry]
    item = service.enqueue_program(
        7, DownloadScope.FULL, origin=ORIGIN_MCP, serial_number=b"123456"
    )
    assert item is not None
    first.set_exception(SerialNumberTakenOver(b"654321"))
    service.tick()
    service.tick()
    project.set_device_commissioning.assert_called_once()
    assert connection.program_device.call_count == 2
    assert connection.program_device.call_args.kwargs["serial_number"] == b"654321"
    assert service.program_queue.history == [item]
    assert service.program_queue.current is not None


def test_a_cancel_after_the_takeover_starts_no_download_again() -> None:
    """The user answers Yes and cancels before the editor has started the download again."""
    service, project, connection = _setup()
    submitted: list[Any] = []
    service.program_queue._submit = submitted.append  # pyright: ignore[reportPrivateUsage]
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    item = service.enqueue_program(
        7, DownloadScope.FULL, origin=ORIGIN_MCP, serial_number=b"123456"
    )
    assert item is not None
    future.set_exception(SerialNumberTakenOver(b"654321"))
    service.cancel(item)
    submitted.pop()()
    service.tick()
    connection.program_device.assert_called_once()
    project.set_device_commissioning.assert_not_called()
    assert item.state is OperationState.CANCELED
    assert item.message == S.OPERATION_CANCELED_BY_USER
    assert service.program_queue.active == []


@pytest.mark.parametrize("kind", ["download", "test", "info", "restart", "script"])
def test_a_waiting_operation_of_a_deleted_device_says_why_it_did_not_run(
    kind: str,
) -> None:
    service, project, connection = _setup()
    connection.busy_for_queue.return_value = True
    connection.operation_connector = None
    match kind:
        case "info":
            item = service.queue_device_info(7, False)
        case "restart":
            item = service.enqueue_action(7, "restart")
        case "script":
            button = UiButton(id="B-1", text="Run", handler="h", online="1")
            item = service.enqueue_button(project.devices[0], button)
        case _:
            item = service.enqueue_program(
                7, DownloadScope.FULL, origin=ORIGIN_MCP, test=kind == "test"
            )
    project.find_device_by_node_id.return_value = None
    connection.busy_for_queue.return_value = False
    service.tick()
    assert item is not None and item.state is OperationState.FAILED
    assert item.message == S.DEVICE_CHANGED
    connection.program_device.assert_not_called()
    connection.restart_device.assert_not_called()


def test_waiting_downloads_say_that_the_connection_is_lost() -> None:
    service, _, connection = _setup()
    running: Future[Any] = Future()
    connection.program_device.return_value = running
    first = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    second = service.queue_device_info(7, False)
    third = service.queue_device_info(7, True)
    assert first is not None and second is not None and third is not None
    connection.xknx = None
    connection.no_connection_reason.return_value = None
    connection.device_info.return_value = None
    running.set_exception(ConnectionError("connection lost"))
    # None is left waiting, and each says why.
    assert service.program_queue.active == []
    assert service.program_queue.history == [third, second, first]
    assert first.message == "connection lost"
    assert {i.state for i in (first, second, third)} == {OperationState.FAILED}
    assert second.message == third.message == S.SCRIPT_NOT_CONNECTED


def test_a_download_knows_the_serial_number_of_the_project() -> None:
    """Also when the device is not addressed by it, to notice another device at the address."""
    service, project, connection = _setup()
    connection.program_device.return_value = Future[Any]()
    project.get_device_info.return_value = SimpleNamespace(
        serial_number=serial_to_project(b"123456")
    )
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    options = connection.program_device.call_args.kwargs
    assert options["serial_number"] is None
    assert options["project_serial_number"] == b"123456"
    assert options["confirm_other_device"] is not None


def test_changed_address_prevents_a_waiting_device_info_read() -> None:
    service, project, connection = _setup()
    connection.busy_for_queue.return_value = True
    item = service.queue_device_info(7, False, origin=ORIGIN_MCP)
    project.devices[0].individual_address = "1.1.8"
    connection.busy_for_queue.return_value = False
    service.tick()
    assert item is not None and item.message == S.DEVICE_CHANGED
    connection.device_info.assert_not_called()


@pytest.mark.parametrize(
    ("error", "hint"),
    [
        (
            ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out"),
            S.SLOW_CONNECTION_HINT,
        ),
        (ManagementConnectionTimeout("No ACK"), S.NO_RESPONSE_NEW_DEVICE_HINT),
    ],
)
def test_download_hints_reach_the_caller(error: Exception, hint: str) -> None:
    service, _, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    assert item is not None and item.ended is not None
    future.set_exception(error)
    message = item.ended.result(timeout=0).message
    assert message is not None and message.endswith(hint)


@pytest.mark.parametrize("key_loaded", [True, False])
def test_a_download_interrupted_while_writing_is_recorded(key_loaded: bool) -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    assert item is not None
    future.set_exception(
        PartialDownloadError(
            "failed after ...", tool_key_loaded=key_loaded, tool_key_sent=True
        )
    )
    service.tick()
    assert item.state is OperationState.FAILED
    project.record_interrupted_download.assert_called_once_with(
        7,
        "full",
        medium_config=False,
        tool_key=project.download_tool_key.return_value,
        tool_key_loaded=key_loaded,
        tool_key_sent=True,
    )
    project.record_download.assert_not_called()


@pytest.mark.parametrize("error", [DownloadError("no answer"), None])
def test_a_download_that_wrote_nothing_is_not_recorded_as_interrupted(
    error: Exception | None,
) -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    if error is None:
        future.cancel()
    else:
        future.set_exception(error)
    service.tick()
    project.record_interrupted_download.assert_not_called()
    # Nothing runs any more when the project closes.
    _close(project)
    project.record_interrupted_download.assert_not_called()


def test_an_interruption_is_not_recorded_for_another_project() -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.download_generation = 2
    future.set_exception(PartialDownloadError("failed after ..."))
    service.tick()
    project.record_interrupted_download.assert_not_called()


def test_closing_the_project_during_a_download_records_the_interruption() -> None:
    """It goes on, so whether the device takes its new Tool Key is open, however far it is."""
    service, project, connection = _setup()
    connection.program_device.return_value = Future[Any]()
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    _close(project)
    project.record_interrupted_download.assert_called_once_with(
        7,
        "full",
        medium_config=False,
        tool_key=project.download_tool_key.return_value,
        tool_key_loaded=False,
        tool_key_sent=True,
    )


@pytest.mark.parametrize("writable", [True, False])
def test_closing_the_project_right_after_a_download_records_how_it_ended(
    writable: bool,
) -> None:
    """The project closes before the UI thread has taken the result."""
    service, project, connection = _setup()
    project.serial_to_find_ip.return_value = None
    submitted: list[Any] = []
    service.program_queue._submit = submitted.append  # pyright: ignore[reportPrivateUsage]
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    result = DownloadResult(tool_key_loaded=True, secured=True)
    if not writable:
        project.record_download.side_effect = OSError("disk full")
    future.set_result(result)
    _close(project)
    project.record_interrupted_download.assert_not_called()
    project.record_download.assert_called_once()
    project.record_secure_download.assert_called_once_with(
        project.devices[0], result, project.download_tool_key.return_value
    )
    # The queue takes the result now, which is not recorded again.
    submitted.pop()()
    project.record_download.assert_called_once()
    assert item is not None and item.state is OperationState.FINISHED


def test_the_project_closes_when_the_interruption_cannot_be_recorded() -> None:
    service, project, connection = _setup()
    connection.program_device.return_value = Future[Any]()
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.record_interrupted_download.side_effect = ProjectWriteError(
        WriteProblem.CHANGED, "changed"
    )
    _close(project)
    project.record_interrupted_download.assert_called_once()


def test_the_tool_key_is_recorded_when_the_rest_of_a_download_is_refused() -> None:
    """Another editor has changed the project meanwhile. The device uses its new key already."""
    service, project, connection = _setup()
    project.record_download.side_effect = ProjectWriteError(
        WriteProblem.CHANGED, "changed by another editor"
    )
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    assert item is not None
    result = DownloadResult(tool_key_loaded=True, secured=True)
    future.set_result(result)
    service.tick()
    project.record_secure_download.assert_called_once_with(
        project.devices[0], result, project.download_tool_key.return_value
    )
    assert item.state is OperationState.FAILED
    assert item.message == "changed by another editor"


def test_no_device_is_written_after_another_editor_has_changed_the_project() -> None:
    service, project, connection = _setup()
    project.require_unchanged.side_effect = ProjectWriteError(
        WriteProblem.CHANGED, "changed by another editor"
    )
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    assert item is not None and item.state is OperationState.FAILED
    assert item.message == "changed by another editor"
    connection.program_device.assert_not_called()


def _close(project: Mock) -> None:
    """What the project tells its listeners when it closes."""
    for call in project.subscribe.call_args_list:
        event, handler = call.args
        if event == "closing":
            handler()
