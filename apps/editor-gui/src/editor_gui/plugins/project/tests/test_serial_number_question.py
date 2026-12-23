"""The question a download asks when the secured device in programming mode, or the device at the
address, has another serial number than the one stored for it: shown in Operations, a No cancels the download, a Yes takes
the serial number over and queues the download again."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from editor_gui.plugins.project.ui import program_queue as ui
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
    submitted: list[Callable[[], None]] = []
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._resume_queue = lambda: None
    plugin.project_serial = {7: _STORED, 8: _FOUND}.get
    plugin._api = SimpleNamespace(
        log=SimpleNamespace(info=lambda *args, **kwargs: None),
        main_thread=SimpleNamespace(submit=submitted.append),
        project=SimpleNamespace(
            download_generation=1,
            devices=[
                SimpleNamespace(node_id=7, individual_address="1.0.58", name="This"),
                SimpleNamespace(node_id=8, individual_address="1.0.59", name="Other"),
            ],
        ),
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
    # The project is only read on the main thread.
    assert item.serial_number_owner is None
    for call in submitted:
        call()
    assert item.serial_number_owner == "1.0.59 Other"
    item.state = OperationState.RUNNING
    assert ui.state_text(item, connecting=False) == ui.S.OPERATION_CONFIRM
    question.set_result(False)
    assert await ask is False
    assert item.serial_number_question is None


def test_a_taken_over_serial_number_is_recorded_and_the_download_queued_again() -> None:
    from editor_gui.device_info import serial_to_project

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
        )
    )
    plugin._api.project.download_generation = 1
    plugin.set_serial_number = lambda d, serial, **_how: recorded.append((d, serial))
    plugin.program_queue = SimpleNamespace(enqueue=queued.append)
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
                ui.S.SERIAL_NUMBER_ALREADY_USED.format(device="1.0.59 Other"),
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
    from editor_gui.plugins.catalog.tests.test_delete_product import (
        _project_with_device,
    )

    _, project, _ = _project_with_device(tmp_path)
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=project)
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
    plugin._program_again_with(item, _FOUND)
    assert project.cursor == before
    assert queue.queued == []
    project.close()


@pytest.mark.parametrize("same_device", [False, True])
def test_the_device_at_the_address_is_taken_over_with_what_it_holds(
    tmp_path: Path, same_device: bool
) -> None:
    """It has the address already, and the key when it was reached with it."""
    from editor_gui.device_info import serial_to_project
    from editor_gui.plugins.catalog.tests.test_delete_product import (
        _project_with_device,
    )

    _, project, _ = _project_with_device(tmp_path)
    project.set_project_password("test")
    device: Any = project.devices[0]
    node = device.node_id
    project.set_secure_commissioning(device, True)
    project.record_download(node, "full", _STORED)
    project.set_tool_key_loaded(device)
    before = project.device_keys(device)
    assert before is not None and before.loaded_tool_key is not None
    queued: list[QueueItem] = []
    plugin: Any = OperationsService.__new__(OperationsService)
    plugin._api = SimpleNamespace(project=project)
    plugin.program_queue = SimpleNamespace(enqueue=queued.append)
    item = QueueItem(
        node,
        device.individual_address,
        device.name,
        DownloadScope.FULL,
        download_target=DownloadTarget.capture(project, device),
    )
    item.generation = project.download_generation
    plugin._program_again_with(item, _FOUND, has_address=True, same_device=same_device)
    assert len(queued) == 1
    info = project.get_device_info(node)
    assert info is not None and info.serial_number == serial_to_project(_FOUND)
    assert info.individual_address_loaded
    # What the project counted as loaded is not known to be in this device.
    assert not info.application_program_loaded
    keys = project.device_keys(device)
    assert keys is not None
    assert keys.loaded_tool_key == (before.loaded_tool_key if same_device else None)
    project.close()
