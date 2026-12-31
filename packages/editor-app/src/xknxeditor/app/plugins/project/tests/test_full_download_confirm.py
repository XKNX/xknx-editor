"""Confirming a full download, and the texts of failed downloads in the operations history."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

from xknx.exceptions import (
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.connection.lost_connection import InterfaceConnectionLost
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.download.errors import (
    AddressNotAnswering,
    AddressUsedByOtherDevice,
    DeviceBusyError,
    PartialDownloadError,
)
from xknxeditor.download.partial import (
    DifferentProgramLoaded,
    FullDownloadDeclined,
    IncompatibleMaskVersion,
    ProgramNotLoaded,
)
from xknxeditor.download.scope import DownloadScope


def _item() -> QueueItem:
    return QueueItem(node_id=1, address="1.0.1", name="", scope=DownloadScope.FULL)


def _plugin() -> Any:
    return SimpleNamespace(
        _resume_queue=lambda: None,
        _api=SimpleNamespace(log=SimpleNamespace(info=lambda *args, **kwargs: None)),
    )


def _finish(
    error: BaseException,
    error_text: Any = None,
    item: QueueItem | None = None,
    describe: Any = None,
) -> QueueItem:
    futures: list[Future[Any]] = []

    def start(item: QueueItem) -> Future[Any]:
        futures.append(Future())
        return futures[-1]

    queue = ProgramQueue(
        is_busy=lambda: False,
        start=start,
        error_text=error_text,
        describe_error=describe,
    )
    queue.enqueue(item or _item())
    futures[0].set_exception(error)
    return queue.history[0]


def test_declining_the_full_download_cancels_it() -> None:
    item = _finish(FullDownloadDeclined("Aborting on user request"))
    assert item.state is OperationState.CANCELED
    assert item.message is None


def _error_text(error: BaseException) -> str | None:
    return OperationsService.program_error_text(error)  # pyright: ignore[reportPrivateUsage]


def _describe(item: QueueItem, error: BaseException) -> str | None:
    plugin = SimpleNamespace(_api=SimpleNamespace(project=SimpleNamespace(devices=[])))
    return OperationsService._describe_program_error(cast(Any, plugin), item, error)  # pyright: ignore[reportPrivateUsage]


def test_partial_download_errors_are_translated() -> None:
    item = _finish(DifferentProgramLoaded("different program"), _error_text)
    assert item.state is OperationState.FAILED
    assert item.message == S.DIFFERENT_PROGRAM_LOADED
    item = _finish(ProgramNotLoaded("load status=0", 0), _error_text)
    assert item.state is OperationState.FAILED
    assert item.message == S.APPLICATION_PROGRAM_NOT_LOADED.format(
        state=S.LOAD_STATE_UNLOADED, scope=S.SCOPE_APPLICATION
    )
    item = _finish(IncompatibleMaskVersion("MV-0705", "MV-07B0"), _error_text)
    assert item.message == S.INCOMPATIBLE_MASK_VERSION.format(
        found="MV-0705", expected="MV-07B0"
    )
    assert _finish(RuntimeError("other"), _error_text).message == "other"


def test_a_device_of_another_type_says_what_to_check() -> None:
    for scope in DownloadScope.FULL, DownloadScope.APPLICATION, DownloadScope.UNLOAD:
        item = _finish(
            IncompatibleMaskVersion("MV-0705", "MV-07B0"),
            _error_text,
            QueueItem(node_id=1, address="1.0.1", name="", scope=scope),
            _describe,
        )
        assert item.state is OperationState.FAILED
        # Which type answered and which was expected, then what to check.
        assert item.message is not None
        assert "MV-0705" in item.message and "MV-07B0" in item.message
        assert item.message.endswith(S.OTHER_DEVICE_TYPE_HINT)


def test_a_device_that_did_not_respond_says_what_to_check() -> None:
    timeout = "No ACK received for repeated telegram."
    not_responding = S.DEVICE_NOT_RESPONDING
    # A full download may be for a new device, which has to be in programming mode.
    item = _finish(ManagementConnectionTimeout(timeout), _error_text, None, _describe)
    assert item.message == f"{not_responding} {S.NO_RESPONSE_NEW_DEVICE_HINT}"
    others = [
        QueueItem(node_id=1, address="1.0.1", name="", scope=DownloadScope.PARAMETERS),
        QueueItem(
            node_id=1, address="1.0.1", name="", scope=DownloadScope.FULL, test=True
        ),
        QueueItem(node_id=1, address="1.0.1", name="", scope=None, device_info=False),
    ]
    for other in others:
        item = _finish(
            ManagementConnectionTimeout(timeout), _error_text, other, _describe
        )
        assert item.message == f"{not_responding} {S.NO_RESPONSE_HINT}"


def test_an_unload_that_failed_after_writing_says_so() -> None:
    error = PartialDownloadError("Unloading 1.0.1 failed after ...", unload=True)
    error.__cause__ = RuntimeError("connection lost")
    item = _finish(error, _error_text, None, _describe)
    assert item.message == S.PARTIAL_UNLOAD_FAILED.format(cause="connection lost")


def test_an_address_in_use_says_so() -> None:
    address = IndividualAddress("1.0.1")
    busy = _finish(DeviceBusyError(address), _error_text, None, _describe)
    assert busy.message == S.DEVICE_BUSY.format(address=address)
    # Also for one that acknowledged, but did not answer: it is powered and can be reached.
    error = AddressUsedByOtherDevice(address, "no response")
    error.__cause__ = ManagementConnectionTimeout("no response")
    other = _finish(error, _error_text, None, _describe)
    used = S.ADDRESS_USED_BY_OTHER_DEVICE.format(address=address)
    assert other.message == f"{used} {S.DEVICE_NOT_RESPONDING}"
    # The download of the address alone. No hint to check the power or the line: it is there.
    silent = _finish(AddressNotAnswering(address), _error_text, None, _describe)
    assert silent.message == S.ADDRESS_NOT_ANSWERING.format(address=address)


def test_a_download_that_failed_after_writing_names_its_cause() -> None:
    timeout = ManagementConnectionTimeout("Timeout while waiting for MemoryResponse")
    error = PartialDownloadError("Downloading 1.0.1 failed after ...")
    error.__cause__ = timeout
    item = _finish(error, _error_text, None, _describe)
    cause = S.DEVICE_NOT_RESPONDING
    assert item.message == (
        f"{S.PARTIAL_DOWNLOAD_FAILED.format(cause=cause)} {S.NO_RESPONSE_HINT}"
    )
    other = PartialDownloadError("Downloading 1.0.1 failed after ...")
    other.__cause__ = RuntimeError("Verification failed")
    assert _finish(other, _error_text, None, _describe).message == (
        S.PARTIAL_DOWNLOAD_FAILED.format(cause="Verification failed")
    )
    # Without its cause the error's own text is shown.
    assert _finish(PartialDownloadError("wrapped"), _error_text).message == "wrapped"


def _not_confirmed() -> ManagementConnectionError:
    """A frame of a download the interface did not confirm, as the transport reports it."""
    try:
        try:
            raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")
        except ConfirmationError as exc:
            raise ManagementConnectionError("1.0.1: error sending sequence 13") from exc
    except ManagementConnectionError as error:
        return error


def test_a_frame_the_interface_did_not_confirm_points_to_the_timeouts() -> None:
    sent = _not_confirmed()
    item = _finish(sent, _error_text, None, _describe)
    assert item.message == (f"{S.INTERFACE_NOT_CONFIRMING} {S.SLOW_CONNECTION_HINT}")
    # Also when it broke off a download that had begun writing.
    error = PartialDownloadError("Downloading 1.0.1 failed after ...")
    error.__cause__ = sent
    cause = S.INTERFACE_NOT_CONFIRMING
    assert _finish(error, _error_text, None, _describe).message == (
        f"{S.PARTIAL_DOWNLOAD_FAILED.format(cause=cause)} {S.SLOW_CONNECTION_HINT}"
    )


def _connection_lost() -> ManagementConnectionError:
    """A frame of a download that found no connection to the interface any more."""
    error = ManagementConnectionError("Error while sending Telegram")
    error.__cause__ = InterfaceConnectionLost("KNX/IP interface not connected")
    return error


def test_a_lost_connection_does_not_blame_the_device() -> None:
    item = _finish(_connection_lost(), _error_text, None, _describe)
    assert item.message == S.CONNECTION_LOST
    # Also one lost while the end of a longer wait was handled, or before anything was sent to
    # a device (looking for one in programming mode).
    silent = ManagementConnectionTimeout("No ACK")
    silent.__cause__ = _connection_lost()
    assert _finish(silent, _error_text, None, _describe).message == S.CONNECTION_LOST
    searching = InterfaceConnectionLost("KNX/IP interface not connected")
    assert _finish(searching, _error_text, None, _describe).message == S.CONNECTION_LOST
    # A download that had begun writing still says what it left behind.
    error = PartialDownloadError("Downloading 1.0.1 failed after ...")
    error.__cause__ = _connection_lost()
    assert _finish(error, _error_text, None, _describe).message == (
        S.PARTIAL_DOWNLOAD_FAILED.format(cause=S.CONNECTION_LOST)
    )


async def test_the_question_waits_for_the_answer() -> None:
    item = _item()
    ask = asyncio.ensure_future(
        OperationsService._confirm_full_download(_plugin(), item, "not loaded")  # pyright: ignore[reportPrivateUsage]
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if item.full_download_question is not None:
            break
    question = item.full_download_question
    assert question is not None and not ask.done()
    question.set_result(True)
    assert await ask is True
    assert item.full_download_question is None


def test_a_coupler_on_the_way_that_could_not_be_prepared_is_named() -> None:
    from xknx.telegram import IndividualAddress

    from xknxeditor.download.communication_path import CommunicationPathError

    error = CommunicationPathError(IndividualAddress("1.2.0"), "no answer")
    item = _finish(error, _error_text, None, _describe)
    assert item.message == S.COMMUNICATION_PATH_NOT_OPENED.format(coupler="1.2.0")


def test_a_coupler_that_stops_the_secured_domain_address_is_named() -> None:
    from xknx.telegram import IndividualAddress

    from xknxeditor.download.communication_path import SecureSystemBroadcastBlocked

    error = SecureSystemBroadcastBlocked(IndividualAddress("1.0.0"))
    item = _finish(error, _error_text, None, _describe)
    assert item.message == S.SECURE_SYSTEM_BROADCAST_BLOCKED.format(coupler="1.0.0")
