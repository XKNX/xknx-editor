"""Operations without a panel."""

import asyncio
from concurrent.futures import Future
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from xknx.exceptions import ConfirmationError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress

from xknxeditor.app.device_info import serial_text, serial_to_project
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP, OperationState
from xknxeditor.app.programming import DeviceProgrammingError
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    DownloadError,
    OtherManufacturer,
    PartialDownloadError,
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberTakenOver,
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.partial import (
    DifferentProgramLoaded,
    GroupTablesNotLoaded,
    ProgramNotLoaded,
)
from xknxeditor.download.preflight import LoadablePart
from xknxeditor.download.scope import DownloadScope, PartialDownload
from xknxeditor.prod.parser_v2.ui import UiButton
from xknxeditor.proj import ProjectWriteError, WriteProblem

_SERIAL = bytes.fromhex("00FAD6B25D85")
_OTHER_SERIAL = bytes.fromhex("00FAE70AA822")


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
    future.set_result(DownloadResult())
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


@pytest.mark.parametrize(
    "scope",
    [
        DownloadScope.PARTIAL,
        DownloadScope.PARAMETERS,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
        DownloadScope.APPLICATION,
        DownloadScope.FULL,
    ],
)
def test_a_takeover_loads_everything_into_the_other_device(
    scope: DownloadScope,
) -> None:
    """A part of the application is not enough: the rest in that device is not the project's."""
    service, project, connection = _setup()
    started = DownloadScope.PARAMETERS if scope is DownloadScope.PARTIAL else scope
    again = (
        DownloadScope.FULL if scope is DownloadScope.FULL else DownloadScope.APPLICATION
    )
    project.download_parts.return_value = PartialDownload(started)
    first: Future[Any] = Future()
    connection.program_device.side_effect = [first, Future[Any]()]
    item = service.enqueue_program(7, scope, origin=ORIGIN_MCP)
    assert item is not None and item.scope_after_takeover is again
    first.set_exception(SerialNumberTakenOver(b"654321", has_address=True))
    service.tick()
    service.tick()
    stored = project.set_device_commissioning.call_args.kwargs
    assert stored["serial_number"] == serial_to_project(b"654321")
    # It answered at its address, which stays loaded.
    assert stored["individual_address_loaded"] is None
    assert [call.args[1] for call in connection.program_device.call_args_list] == [
        started,
        again,
    ]
    # Operations and the log name the new scope.
    current = service.program_queue.current
    assert current is not None and current.scope is again
    assert item.message is not None
    assert (S.SCOPE_APPLICATION in item.message) is (started is not again)
    logged = service._api.log.info.call_args.kwargs  # pyright: ignore
    assert (logged["scope"], logged["before"]) == (again.value, started.value)


@pytest.mark.parametrize(
    "error",
    [
        SerialNumberDeclined("not taken over"),
        SerialNumberDiffers("another device", b"654321", b"123456"),
        OtherManufacturer(IndividualAddress("1.1.7"), 8, 0x64, "GIRA", "Example"),
    ],
)
def test_a_refused_device_does_not_stop_the_downloads_behind_it(
    error: Exception,
) -> None:
    service, project, connection = _setup()
    first: Future[Any] = Future()
    second: Future[Any] = Future()
    connection.program_device.side_effect = [first, second]
    other = SimpleNamespace(
        node_id=8, name="Dimmer 2", individual_address="1.1.8", app=None
    )
    (device,) = project.devices
    project.devices.append(other)
    project.find_device_by_node_id.side_effect = {7: device, 8: other}.get
    refused = service.enqueue_program(7, DownloadScope.PARAMETERS, origin=ORIGIN_MCP)
    loaded = service.enqueue_program(8, DownloadScope.PARAMETERS, origin=ORIGIN_MCP)
    assert refused is not None and loaded is not None
    first.set_exception(error)
    service.tick()
    assert connection.program_device.call_args.args[0] is other
    second.set_result(DownloadResult())
    service.tick()
    assert refused.state in (OperationState.FAILED, OperationState.CANCELED)
    assert loaded.state is OperationState.FINISHED
    if isinstance(error, OtherManufacturer):
        # What connection_operations returns, too.
        assert refused.message is not None
        assert "GIRA" in refused.message and "Example" in refused.message


def test_a_master_reset_knows_the_serial_number_of_the_project() -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.master_reset_device.return_value = future
    project.get_device_info.return_value = SimpleNamespace(
        serial_number=serial_to_project(b"123456")
    )
    item = service.enqueue_action(7, "reset", erase_code=2)
    assert item is not None
    options = connection.master_reset_device.call_args.kwargs
    assert options == {"project_serial_number": b"123456"}
    # Another device was not reset: nothing counts as lost, and both numbers are named.
    future.set_exception(SerialNumberDiffers("other", b"654321", b"123456"))
    service.tick()
    assert item.state is OperationState.FAILED
    assert item.message == S.SERIAL_NUMBER_DIFFERS.format(
        found=serial_text(b"654321"), stored=serial_text(b"123456")
    )
    project.record_master_reset.assert_not_called()


def test_nothing_is_taken_over_when_another_download_waits_for_that_device() -> None:
    service, project, connection = _setup()
    first: Future[Any] = Future()
    connection.program_device.side_effect = [first, Future[Any]()]
    other = SimpleNamespace(
        node_id=8, name="Dimmer 2", individual_address="1.1.8", app=None
    )
    (device,) = project.devices
    project.devices.append(other)
    project.find_device_by_node_id.side_effect = {7: device, 8: other}.get
    item = service.enqueue_program(
        7, DownloadScope.FULL, origin=ORIGIN_MCP, serial_number=b"123456"
    )
    waiting = service.enqueue_program(
        8, DownloadScope.FULL, origin=ORIGIN_MCP, serial_number=b"654321"
    )
    assert item is not None and waiting is not None
    first.set_exception(SerialNumberTakenOver(b"654321"))
    service.tick()
    project.set_device_commissioning.assert_not_called()
    assert item.message == (
        f"{S.SERIAL_NUMBER_NOT_TAKEN_OVER.format(serial=serial_text(b'654321'))} "
        f"{waiting.conflict_message()}"
    )
    assert item.followed_by is None
    assert service.program_queue.history == [item]
    assert service.program_queue.active == [waiting]


def test_a_takeover_does_not_look_for_the_device_in_another_project() -> None:
    """A secured device of the project open now has the number, but the download is not its."""
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    project.get_device_info.return_value = None
    item = service.enqueue_program(7, DownloadScope.PARAMETERS, origin=ORIGIN_MCP)
    assert item is not None
    project.download_generation = 2
    project.devices.append(
        SimpleNamespace(node_id=9, name="Other", individual_address="1.1.9", app=None)
    )
    project.get_device_info.side_effect = lambda _: SimpleNamespace(
        serial_number=serial_to_project(b"654321")
    )
    future.set_exception(SerialNumberTakenOver(b"654321", has_address=True))
    service.tick()
    assert item.message == (
        f"{S.TAKEOVER_DEVICE_CHANGED} "
        f"{S.SERIAL_NUMBER_NOT_TAKEN_OVER.format(serial=serial_text(b'654321'))}"
    )
    project.set_device_commissioning.assert_not_called()
    connection.program_device.assert_called_once()


def test_an_address_download_compares_again_after_the_takeover() -> None:
    """It still goes to the device in programming mode, compared with the number taken over."""
    service, project, connection = _setup()
    project.download_parts.return_value = PartialDownload(
        DownloadScope.INDIVIDUAL_ADDRESS
    )
    numbers = [b"123456", b"654321"]
    project.get_device_info.side_effect = lambda _node_id: SimpleNamespace(
        serial_number=serial_to_project(numbers[connection.program_device.call_count])
    )
    first: Future[Any] = Future()
    connection.program_device.side_effect = [first, Future[Any]()]
    service.enqueue_program(7, DownloadScope.INDIVIDUAL_ADDRESS, origin=ORIGIN_MCP)
    first.set_exception(SerialNumberTakenOver(numbers[1]))
    service.tick()
    service.tick()
    calls = [call.kwargs for call in connection.program_device.call_args_list]
    assert [call.args[1] for call in connection.program_device.call_args_list] == [
        DownloadScope.INDIVIDUAL_ADDRESS
    ] * 2
    assert [call["serial_number"] for call in calls] == [None, None]
    assert [call["project_serial_number"] for call in calls] == numbers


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


@pytest.mark.parametrize(
    ("scope", "starts"),
    [
        (DownloadScope.FULL, True),
        (DownloadScope.INDIVIDUAL_ADDRESS, False),
        (DownloadScope.APPLICATION, True),
    ],
)
def test_an_address_download_by_the_serial_number_of_two_devices_is_refused(
    scope: DownloadScope, starts: bool
) -> None:
    service, project, connection = _setup()
    project.devices.append(
        SimpleNamespace(node_id=8, name="Switch", individual_address="1.1.8", app=None)
    )
    project.get_device_info.return_value = SimpleNamespace(
        serial_number=serial_to_project(_SERIAL)
    )
    project.download_parts.return_value = PartialDownload(scope)
    connection.program_device.return_value = Future[Any]()
    item = service.enqueue_program(7, scope, origin=ORIGIN_MCP, serial_number=_SERIAL)
    assert item is not None
    assert connection.program_device.called is starts
    if not starts:
        assert item.state is OperationState.FAILED
        assert item.message == S.SERIAL_NUMBER_ALREADY_USED.format(
            device="1.1.8 Switch"
        )


async def _ask_shared(origin: str | None) -> tuple[Any, asyncio.Task[bool]]:
    service, project, connection = _setup()
    project.devices.append(
        SimpleNamespace(node_id=8, name="Switch", individual_address="1.1.8", app=None)
    )
    project.get_device_info.return_value = SimpleNamespace(
        serial_number=serial_to_project(_SERIAL)
    )
    connection.program_device.return_value = Future[Any]()
    item = service.enqueue_program(
        7, DownloadScope.FULL, origin=origin, serial_number=_SERIAL
    )
    ask = connection.program_device.call_args.kwargs["confirm_shared_serial_number"]
    return item, asyncio.ensure_future(ask())


@pytest.mark.parametrize("answer", [True, False])
async def test_a_full_download_asks_in_operations_when_it_needs_the_shared_number(
    answer: bool,
) -> None:
    item, asked = await _ask_shared(None)
    await asyncio.sleep(0)
    assert item.shared_serial_number_owner == "1.1.8 Switch"
    question = item.open_overwrite_question
    assert question is not None
    question.set_result(answer)
    assert await asked is answer
    assert item.shared_serial_number_owner is None
    assert item.open_overwrite_question is None


async def test_an_mcp_client_gets_the_shared_number_as_the_error() -> None:
    item, asked = await _ask_shared(ORIGIN_MCP)
    with pytest.raises(DeviceProgrammingError) as raised:
        await asked
    assert str(raised.value) == S.SERIAL_NUMBER_ALREADY_USED.format(
        device="1.1.8 Switch"
    )
    assert item.open_overwrite_question is None


def test_a_confirmed_takeover_from_another_device_is_not_refused() -> None:
    """Its question named the device that has the serial number."""
    service, project, connection = _setup()
    project.devices.append(
        SimpleNamespace(node_id=8, name="Switch", individual_address="1.1.8", app=None)
    )
    project.get_device_info.side_effect = lambda node_id: SimpleNamespace(
        serial_number=serial_to_project(_OTHER_SERIAL) if node_id == 8 else ""
    )
    first: Future[Any] = Future()
    connection.program_device.side_effect = [first, Future[Any]()]
    service.enqueue_program(
        7, DownloadScope.FULL, origin=ORIGIN_MCP, serial_number=_SERIAL
    )
    first.set_exception(SerialNumberTakenOver(_OTHER_SERIAL))
    service.tick()
    service.tick()
    assert connection.program_device.call_count == 2
    assert connection.program_device.call_args.kwargs["serial_number"] == _OTHER_SERIAL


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


# Each kind of ``enqueue_action`` that acts on the project's device, with what it needs and the
# method of the connection that starts it.
_ACTIONS: dict[str, tuple[dict[str, Any], str]] = {
    "restart": ({}, "restart_device"),
    "reset": ({"erase_code": 2}, "master_reset_device"),
    "programming_mode_on": ({}, "switch_programming_led_on"),
    "dali": ({"op": Mock(), "text": "Scan"}, "run_dali"),
    "gira_dali": ({"op": Mock(), "text": "Scan"}, "run_gira_dali"),
    "siemens_dali": ({"op": Mock(), "text": "Scan"}, "run_siemens_dali"),
    "abb_ibus": ({"op": Mock(), "text": "Read"}, "run_abb_ibus"),
    "siemens_dca": ({"data": b"<x/>"}, "run_siemens_dca_program"),
    "mdt_firmware": ({}, "read_mdt_firmware"),
    "read_mdt_symbols": ({}, "read_mdt_symbols"),
    "mdt_symbols": ({"symbols": {}}, "run_mdt_symbols"),
    "read_memory": ({"request": Mock()}, "read_memory"),
    "read_plugin_memory": ({"request": Mock()}, "read_memory"),
}


@pytest.mark.parametrize(
    ("kind", "change"),
    [
        (kind, change)
        for kind in _ACTIONS
        for change in ("address", "no address", "application", "project")
        # These act on the device at the address, whatever its application is.
        if change != "application" or kind not in ("restart", "reset")
    ],
)
def test_a_waiting_action_never_goes_to_another_device(kind: str, change: str) -> None:
    service, project, connection = _setup()
    (device,) = project.devices
    options, method = _ACTIONS[kind]
    ended = Mock()
    connection.busy_for_queue.return_value = True
    item = service.enqueue_action(7, kind, ended=ended, **options)
    following = service.queue_device_info(7, False)
    assert item is not None and item.state is OperationState.WAITING
    match change:
        case "address":
            device.individual_address = "1.1.99"
        case "no address":
            device.individual_address = ""
        case "application":
            device.app = SimpleNamespace(id="other")
        case _:
            project.download_generation += 1
    connection.busy_for_queue.return_value = False
    service.tick()
    service.tick()
    assert (item.state, item.message) == (OperationState.FAILED, S.DEVICE_CHANGED)
    assert item.address == "1.1.7"
    getattr(connection, method).assert_not_called()
    ended.assert_called_once_with()
    # The queue goes on.
    assert following is not None and following.state is not OperationState.WAITING


@pytest.mark.parametrize(
    ("kind", "change"),
    [
        ("restart", "application"),
        ("reset", "application"),
        ("restart", "save as"),
        ("reset", "save as"),
        ("siemens_dca", "save as"),
    ],
)
def test_a_waiting_action_still_reaches_the_same_device(kind: str, change: str) -> None:
    service, project, connection = _setup()
    (device,) = project.devices
    options, method = _ACTIONS[kind]
    project.generation = 1
    connection.busy_for_queue.return_value = True
    item = service.enqueue_action(7, kind, **options)
    if change == "application":
        device.app = SimpleNamespace(id="other")
    else:
        project.generation += 1
    connection.busy_for_queue.return_value = False
    getattr(connection, method).return_value = Future[Any]()
    service.tick()
    assert item is not None and item.state is OperationState.RUNNING
    assert getattr(connection, method).call_args.args[0] is device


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


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize(
    ("error", "message", "marked"),
    [
        (
            GroupTablesNotLoaded([(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED)]),
            S.GROUP_TABLES_NOT_LOADED.format(
                tables=S.TABLE_NAME_ADDRESS, scope=S.SCOPE_APPLICATION
            ),
            True,
        ),
        (
            ProgramNotLoaded("load status=0", LoadState.UNLOADED),
            S.APPLICATION_PROGRAM_NOT_LOADED.format(
                state=S.LOAD_STATE_UNLOADED, scope=S.SCOPE_APPLICATION
            ),
            True,
        ),
        (
            ProgramNotLoaded("load status=0", LoadState.UNLOADED, pei_program=True),
            S.PEI_PROGRAM_NOT_LOADED.format(
                state=S.LOAD_STATE_UNLOADED, scope=S.SCOPE_APPLICATION
            ),
            True,
        ),
        (
            ProgramNotLoaded("load status=7", 7),
            S.APPLICATION_PROGRAM_NOT_LOADED.format(
                state=S.LOAD_STATE_UNKNOWN.format(number=7), scope=S.SCOPE_APPLICATION
            ),
            True,
        ),
        # Another application must not be overwritten by the next partial download.
        (DifferentProgramLoaded("other program"), S.DIFFERENT_PROGRAM_LOADED, False),
    ],
    ids=["table", "application", "pei", "unknown-state", "different-program"],
)
def test_a_device_that_is_not_loaded_is_marked_and_the_next_one_starts(
    error: DownloadError, message: str, marked: bool, changed: bool
) -> None:
    service, project, connection = _setup()
    other = SimpleNamespace(
        node_id=8, name="Switch", individual_address="1.1.8", app=None
    )
    project.devices.append(other)
    devices = {device.node_id: device for device in project.devices}
    project.find_device_by_node_id.side_effect = devices.get
    futures: list[Future[Any]] = [Future(), Future()]
    connection.program_device.side_effect = futures
    first = service.enqueue_program(7, DownloadScope.PARAMETERS, origin=ORIGIN_MCP)
    second = service.enqueue_program(8, DownloadScope.PARAMETERS, origin=ORIGIN_MCP)
    assert first is not None and second is not None
    if changed:
        # Another project is open by now.
        project.download_generation += 1
    futures[0].set_exception(error)
    service.tick()
    assert first.state is OperationState.FAILED
    assert first.message == message
    project.record_interrupted_download.assert_not_called()
    project.record_download.assert_not_called()
    if marked and not changed:
        project.record_application_not_loaded.assert_called_once_with(7)
    else:
        project.record_application_not_loaded.assert_not_called()
    if changed:
        return
    assert second.state is OperationState.RUNNING, second.message


@pytest.mark.parametrize("ending", ["done", "failed", "interrupted", "canceled"])
def test_the_project_knows_of_a_download_while_it_runs(ending: str) -> None:
    """So it is not taken for complete when the editor does not get to record its end."""
    service, project, connection = _setup()
    project.serial_to_find_ip.return_value = None
    project.download_parts.return_value = PartialDownload(
        DownloadScope.PARAMETERS, medium_config=True
    )
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.PARTIAL, origin=ORIGIN_MCP)
    project.note_running_download.assert_called_once_with(7, "par", medium_config=True)
    project.drop_running_download.assert_not_called()
    if ending == "done":
        future.set_result(DownloadResult())
    elif ending == "canceled":
        future.cancel()
    else:
        error = PartialDownloadError if ending == "interrupted" else DownloadError
        future.set_exception(error("no answer"))
    service.tick()
    project.drop_running_download.assert_called_once_with(7)


def test_a_download_that_could_not_be_recorded_stays_known() -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.record_interrupted_download.side_effect = OSError("disk full")
    future.set_exception(PartialDownloadError("failed after ..."))
    service.tick()
    project.drop_running_download.assert_not_called()


def test_a_download_that_does_not_start_is_not_noted() -> None:
    service, project, connection = _setup()
    connection.program_device.return_value = None
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.note_running_download.assert_not_called()


def test_an_interruption_is_not_recorded_for_another_project() -> None:
    service, project, connection = _setup()
    future: Future[Any] = Future()
    connection.program_device.return_value = future
    service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    project.download_generation = 2
    future.set_exception(PartialDownloadError("failed after ..."))
    service.tick()
    project.record_interrupted_download.assert_not_called()
    project.drop_running_download.assert_not_called()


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


def test_cancel_during_reconnect_holds_the_next_operation_until_the_new_connection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from .identification_stop_support import _Editor

    editor = _Editor(tmp_path, monkeypatch)
    try:
        device = editor.new_project()
        address = device.individual_address
        editor.bus.silent.add(address)

        async def scan(gateway: Any) -> str:
            return "scanned"

        first = editor.queue(device, scan)
        editor.until(lambda: bool(editor.bus.opened))
        with editor.connection.queue_held():
            second = editor.operations.enqueue_action(
                device.node_id, "gira_dali", op=scan, text="Scan", origin=ORIGIN_MCP
            )
            assert second is not None
            editor.operations.cancel(first)
            editor.finish(first)
            assert first.state is OperationState.CANCELED
            assert editor.bus.canceled == [address]
            assert second.state is OperationState.WAITING
            assert editor.bus.opened == [address]
            editor.connection.set_connection(None, None)
            editor.bus.silent.clear()
            editor.connect()
        # A sleeping client gets a wake-up without polling the queue.
        editor.main.drain()
        assert second.state is not OperationState.WAITING
        editor.finish(second)
        assert second.state is OperationState.FINISHED
        assert second.result == "scanned"
        assert editor.bus.opened == [address, address]
        assert editor.operations.program_queue.history == [second, first]
    finally:
        editor.end()


@pytest.mark.parametrize("read", [True, False])
def test_changed_symbols_stop_a_queued_transfer_and_release_the_panel(
    read: bool,
) -> None:
    service, project, connection = _setup()
    connection.busy_for_queue.return_value = True
    ended = Mock()
    project.prepare_mdt_symbol_read.return_value = "original"
    item = service.enqueue_action(
        7,
        "read_mdt_symbols" if read else "mdt_symbols",
        writes=not read,
        symbols={19: b"original"},
        ended=ended,
    )
    assert item is not None and item.state is OperationState.WAITING
    project.prepare_mdt_symbol_read.return_value = "edited"
    project.mdt_symbol_payload.return_value = {19: b"edited"}
    connection.busy_for_queue.return_value = False
    service.tick()
    assert item.state is OperationState.FAILED
    assert item.message == "Symbols changed while the operation was queued"
    connection.read_mdt_symbols.assert_not_called()
    connection.run_mdt_symbols.assert_not_called()
    ended.assert_called_once_with()
    assert not service.program_queue.active


@pytest.mark.parametrize("change", ["none", "project", "serial", "timeout"])
def test_ip_discovery_after_download_updates_only_on_a_matching_answer(
    change: str,
) -> None:
    service, project, connection = _setup()
    project.io_lock = Lock()
    project.serial_to_find_ip.return_value = b"123456"
    download: Future[Any] = Future()
    discovery: Future[str | None] = Future()
    connection.program_device.return_value = download
    connection.find_device_ip.return_value = discovery
    item = service.enqueue_program(7, DownloadScope.FULL, origin=ORIGIN_MCP)
    download.set_result(DownloadResult())
    assert item is not None and item.state is OperationState.FINISHED
    connection.find_device_ip.assert_called_once_with(b"123456")
    if change == "project":
        project.download_generation += 1
    elif change == "serial":
        project.serial_to_find_ip.return_value = b"654321"
    if change == "timeout":
        discovery.set_exception(TimeoutError())
    else:
        discovery.set_result("192.0.2.7")
    if change == "none":
        project.record_found_ip.assert_called_once_with(7, "192.0.2.7")
    else:
        project.record_found_ip.assert_not_called()
