"""The question a download asks when the secured device in programming mode, or the device at the
address, has another serial number than the one stored for it: shown in Operations, a No cancels the download, a Yes takes
the serial number over and queues the download again."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import program_queue as ui
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.download.errors import (
    SerialNumberDeclined,
    SerialNumberMismatchError,
    SerialNumberTakenOver,
)
from xknxeditor.download.scope import DownloadScope

_FOUND = bytes.fromhex("00FAD6B25D85")
_STORED = bytes.fromhex("00FAE70AA822")


def _item(**fields: Any) -> QueueItem:
    item = QueueItem(
        node_id=7,
        address="1.0.58",
        download_target=DownloadTarget(1, 7, "1.0.58", None),
        name="IP-Interface",
        scope=DownloadScope.FULL,
        **fields,
    )
    item.generation = 1
    return item


def _finish(error: BaseException) -> QueueItem:
    futures: list[Future[Any]] = []

    def start(item: QueueItem) -> Future[Any]:
        futures.append(Future())
        return futures[-1]

    queue = ProgramQueue(is_busy=lambda: False, start=start)
    queue.enqueue(_item())
    futures[0].set_exception(error)
    return queue.history[0]


def test_a_no_cancels_the_download_and_a_yes_ends_it_for_the_next_one() -> None:
    assert (
        _finish(SerialNumberDeclined("not taken over")).state is OperationState.CANCELED
    )
    assert _finish(SerialNumberTakenOver(_FOUND)).state is OperationState.CANCELED
    # without anyone to ask, the download fails with the reason
    failed = _finish(SerialNumberMismatchError("another serial number"))
    assert failed.state is OperationState.FAILED
    assert failed.message == "another serial number"


@pytest.mark.parametrize("at_address", [False, True])
async def test_the_question_waits_for_the_answer(at_address: bool) -> None:
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._resume_queue = lambda: None
    plugin._api = SimpleNamespace(
        log=SimpleNamespace(info=lambda *args, **kwargs: None)
    )
    item = _item()
    ask = asyncio.ensure_future(
        plugin._confirm_serial_number(item, _FOUND, _STORED, at_address=at_address)
    )
    for _ in range(10):
        await asyncio.sleep(0)
        if item.serial_number_question is not None:
            break
    question = item.serial_number_question
    assert question is not None and not ask.done()
    assert item.serial_number_asked == (_FOUND, _STORED)
    assert item.serial_number_at_address is at_address
    item.state = OperationState.RUNNING
    assert ui.state_text(item, connecting=False) == ui.M.OPERATION_CONFIRM
    question.set_result(False)
    assert await ask is False
    assert item.serial_number_question is None


def test_the_other_device_with_the_number_is_named_once_the_project_can_be_read() -> (
    None
):
    lock = threading.Lock()
    item = _item()
    item.serial_number_asked = (_FOUND, _STORED)
    item.serial_number_question = Future()
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin.project_serial = {7: _STORED, 8: _FOUND}.get
    plugin.program_queue = SimpleNamespace(current=item)
    plugin._api = SimpleNamespace(
        project=SimpleNamespace(
            download_generation=1,
            io_lock=lock,
            devices=[
                SimpleNamespace(node_id=7, individual_address="1.0.58", name="This"),
                SimpleNamespace(node_id=8, individual_address="1.0.59", name="Other"),
            ],
            unloaded_devices=[],
        )
    )
    with lock:
        plugin._note_owner()
    assert not item.serial_number_owner_known
    plugin._note_owner()
    assert item.serial_number_owner_known
    assert item.serial_number_owner == "1.0.59 Other"
    assert not lock.locked()


def test_a_taken_over_serial_number_is_recorded_and_the_download_queued_again() -> None:
    from xknxeditor.app.device_info import serial_to_project

    device = SimpleNamespace(node_id=7, app=None, individual_address="1.0.58")
    recorded: list[tuple[object, bytes | None]] = []
    queued: list[QueueItem] = []
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(
        project=SimpleNamespace(
            download_generation=1,
            get_device_info=lambda n: (
                SimpleNamespace(serial_number=serial_to_project(_FOUND))
                if recorded
                else None
            ),
            find_device_by_node_id=lambda node_id: device if node_id == 7 else None,
        ),
        log=Mock(),
    )
    plugin._api.project.download_generation = 1
    plugin.set_serial_number = lambda d, serial, **_how: recorded.append((d, serial))
    plugin.program_queue = SimpleNamespace(
        enqueue=queued.append, conflict=lambda item: None
    )
    plugin._program_again_with(_item(serial_number=_STORED, origin="MCP"), _FOUND)
    assert recorded == [(device, _FOUND)]
    (again,) = queued
    assert (again.node_id, again.scope, again.origin) == (7, DownloadScope.FULL, "MCP")
    assert again.serial_number == _FOUND
    assert again.download_target == DownloadTarget(1, 7, "1.0.58", None)
    recorded.clear()
    # a download that did not go by serial number does not start to
    queued.clear()
    plugin._program_again_with(_item(), _FOUND)
    assert queued[0].serial_number is None
    # nor for a device no longer in the project
    queued.clear()
    plugin._api.project.find_device_by_node_id = lambda node_id: None
    plugin._program_again_with(_item(), _FOUND)
    assert queued == []


@pytest.mark.parametrize("at_address", [False, True])
def test_the_operations_panel_shows_the_question(at_address: bool) -> None:
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.set_ini_filename("")
        io.display_size = imgui.ImVec2(800, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        item = _item()
        item.serial_number_asked = (_FOUND, _STORED)
        item.serial_number_question = Future()
        item.serial_number_at_address = at_address
        item.serial_number_owner = "1.0.59 Other" if at_address else None
        shown: list[str] = []
        real = imgui.text_wrapped

        def text_wrapped(text: str) -> None:
            shown.append(text)
            real(text)

        imgui.text_wrapped = text_wrapped  # type: ignore[assignment]
        try:
            imgui.new_frame()
            imgui.begin("Operations")
            ui._render_serial_number_question(item)  # pyright: ignore[reportPrivateUsage]
            imgui.end()
            imgui.end_frame()
        finally:
            imgui.text_wrapped = real  # type: ignore[assignment]
        numbers = {"found": "00FA:D6B25D85", "stored": "00FA:E70AA822"}
        if at_address:
            assert shown == [
                ui.S.SERIAL_NUMBER_DIFFERENT_AT_ADDRESS.format(
                    address="1.0.58", **numbers
                ),
                ui.M.SERIAL_NUMBER_ALREADY_USED.format(device="1.0.59 Other"),
                ui.S.SERIAL_NUMBER_QUESTION_AT_ADDRESS,
            ]
        else:
            assert shown == [
                ui.S.SERIAL_NUMBER_DIFFERENT.format(**numbers),
                ui.S.SERIAL_NUMBER_QUESTION,
            ]
    finally:
        imgui.destroy_context(context)


def test_takeover_cannot_restart_a_download_in_a_reopened_project(
    tmp_path: Path,
) -> None:
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )

    _, project, _ = _project_with_device(tmp_path)
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=project, log=Mock())
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _: Future(),
        generation=lambda: project.download_generation,
    )
    plugin.program_queue = queue
    device = project.devices[0]
    item = QueueItem(
        device.node_id, device.individual_address, device.name, DownloadScope.FULL
    )
    queue.enqueue(item)
    project.close()
    project.open(tmp_path / "p.xknx")
    before = project.cursor
    message = plugin._program_again_with(item, _FOUND)
    assert message == (
        f"{S.TAKEOVER_DEVICE_CHANGED} "
        f"{S.SERIAL_NUMBER_NOT_TAKEN_OVER.format(serial='00FA:D6B25D85')}"
    )
    assert project.cursor == before
    assert queue.queued == [] and item.followed_by is None
    project.close()


_OTHER_KEY = bytes(range(16))


def _secured(project: Any) -> Any:
    """The project's device, downloaded securely with the serial number stored."""
    device = project.devices[0]
    project.set_project_password("test")
    project.set_secure_commissioning(device, True)
    project.record_download(device.node_id, "full", _STORED)
    project.set_tool_key_loaded(device, project.device_keys(device).tool_key)
    return device


def _taken_over(project: Any, device: Any, **how: Any) -> list[QueueItem]:
    """The downloads queued after a Yes for the device found."""
    queued: list[QueueItem] = []
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=project, log=Mock())
    plugin.program_queue = SimpleNamespace(
        enqueue=queued.append, conflict=lambda item: None
    )
    item = QueueItem(
        device.node_id,
        device.individual_address,
        device.name,
        DownloadScope.FULL,
        download_target=DownloadTarget.capture(project, device),
    )
    item.generation = project.download_generation
    plugin._program_again_with(item, _FOUND, has_address=True, **how)
    return queued


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Any]:
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )

    _, project, _ = _project_with_device(tmp_path)
    yield project
    project.close()


@pytest.mark.parametrize("reached_with", ["its key", "another key", "no key"])
def test_the_device_at_the_address_is_taken_over_with_what_it_holds(
    project: Any, reached_with: str
) -> None:
    """It has the address already, and the Tool Key when it was reached with that one."""
    from xknxeditor.app.device_info import serial_to_project

    device = _secured(project)
    before = project.device_keys(device)
    key = {"its key": before.loaded_tool_key, "another key": _OTHER_KEY}.get(
        reached_with
    )
    assert len(_taken_over(project, device, key=key)) == 1
    info = project.get_device_info(device.node_id)
    assert info.serial_number == serial_to_project(_FOUND)
    assert info.individual_address_loaded
    # What the project counted as loaded is not known to be in this device.
    assert not info.application_program_loaded
    held = before.loaded_tool_key if reached_with == "its key" else None
    assert project.device_keys(device).loaded_tool_key == held


def test_the_device_before_is_still_installed(project: Any) -> None:
    """The number of a replacement was typed in, but the old device answers, with its key: that
    one counts as loaded again."""
    from xknxeditor.app.device_info import serial_to_project

    device = _secured(project)
    key = project.device_keys(device).loaded_tool_key
    project.set_device_commissioning(
        device.node_id, serial_number=serial_to_project(_FOUND)
    )
    project.set_device_commissioning(
        device.node_id, serial_number=serial_to_project(bytes.fromhex("00FA0A0B0C0D"))
    )
    assert project.device_keys(device).loaded_tool_key is None
    assert len(_taken_over(project, device, key=key)) == 1
    assert project.device_keys(device).loaded_tool_key == key


def test_a_device_reached_with_a_key_it_may_have_taken_has_that_one(
    project: Any,
) -> None:
    device = _secured(project)
    project.set_secure_commissioning(device, False)
    project.set_secure_commissioning(device, True)
    sent = project.device_keys(device).tool_key
    project.set_tool_key_unconfirmed(device, sent)
    project.set_secure_commissioning(device, False)
    assert len(_taken_over(project, device, key=sent)) == 1
    assert project.device_keys(device).held == (sent,)


@pytest.mark.parametrize("reached", [False, True])
@pytest.mark.parametrize("other_secured", [False, True])
def test_another_secured_device_of_the_project_is_not_taken_over(
    project: Any, other_secured: bool, reached: bool
) -> None:
    """Two addresses are swapped: it only takes its own Tool Key, so nothing is recorded."""
    first = _secured(project)
    info = project.get_device_info(first.node_id)
    node = project.add_device(
        info.product_ref_id, info.hardware2program_ref_id, "Second", first.app
    )
    second = project.find_device_by_node_id(node)
    project.record_download(node, "full", _FOUND)
    if other_secured:
        project.set_secure_commissioning(second, True)
        project.set_tool_key_loaded(second, project.device_keys(second).tool_key)
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=project, log=Mock())
    item = _item()
    item.node_id = first.node_id
    error = SerialNumberTakenOver(
        _FOUND, has_address=True, key=_OTHER_KEY if reached else None
    )
    assert plugin._held_by_other(item, error) is (other_secured and not reached)
