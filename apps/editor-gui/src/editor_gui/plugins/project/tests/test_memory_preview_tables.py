"""The Memory Preview shows the group tables of a full download, and what the image leaves open."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.widgets.strings import S as WIDGETS
from xknxeditor.app.device import Device
from xknxeditor.app.memory_read import MemoryReadResult
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.planned_memory_support import (
    APP,
    link,
    new_project,
    packed_application,
)

_ADDRESSES = f"{APP}_AS-4000"
_OBJECTS = f"{APP}_AS-4400"
_VALUE = f"{APP}_P-1_R-1"
# The value lies behind the records of the group object table.
_VALUE_AT = 3 + 4 * 4 + 4


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = new_project(tmp_path)
    app = packed_application()
    for name, address in (("A", 5), ("B", 6)):
        assert proj.add_device("P-1", "HP-1", name, app, address=address) is not None
    yield proj
    proj.close()


@pytest.fixture
def frame(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., list[str]]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(900, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    texts: list[str] = []
    colored, disabled = imgui.text_colored, imgui.text_disabled
    wrapped = imgui.text_wrapped

    def note_colored(color: Any, text: str) -> None:
        texts.append(text)
        colored(color, text)

    def note_wrapped(text: str) -> None:
        texts.append(text)
        wrapped(text)

    def note_disabled(text: str) -> None:
        texts.append(text)
        disabled(text)

    monkeypatch.setattr(imgui, "text_colored", note_colored)
    monkeypatch.setattr(imgui, "text_wrapped", note_wrapped)
    monkeypatch.setattr(imgui, "text_disabled", note_disabled)

    def render(window: MemoryPreviewWindow) -> list[str]:
        texts.clear()
        imgui.new_frame()
        window.render()
        imgui.end_frame()
        imgui.render()
        return list(texts)

    yield render
    imgui.destroy_context(context)


def _window(project: ProjectService) -> MemoryPreviewWindow:
    window = MemoryPreviewWindow(
        lambda: project.devices,
        prepared_image=project.prepared_download,
        generation=lambda: project.generation,
        tables=project.preview_tables,
    )
    window.open(project.devices[0])
    return window


def test_every_change_is_shown_at_once(project, frame) -> None:
    window = _window(project)

    def shown() -> tuple[int, int]:
        """The count of the address table and the parameter's value."""
        frame(window)
        return window._segments[_ADDRESSES][0], window._segments[_OBJECTS][_VALUE_AT]

    first, second = project.devices
    assert shown() == (1, 9)
    link(project, first.node_id, 0, "5/0/1")
    assert shown() == (2, 9)
    assert window._segments[_ADDRESSES][3:5] == b"\x28\x01"
    project.set_param(first, _VALUE, "7")
    assert shown() == (2, 7)
    project.undo()
    assert shown() == (2, 9)
    project.redo()
    assert shown() == (2, 7)
    window.open(second)
    assert shown() == (1, 9)
    window.open(first)
    assert shown() == (2, 7)


def test_the_links_are_collected_once_per_change(
    project, frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    collected: list[int] = []
    collect = project.group_communication_for

    def counted(device: Device) -> Any:
        collected.append(device.node_id)
        return collect(device)

    monkeypatch.setattr(project, "group_communication_for", counted)
    window = _window(project)
    node = project.devices[0].node_id
    for _ in range(3):
        frame(window)
    assert collected == [node]
    link(project, node, 0, "5/0/1")
    collected.clear()
    for _ in range(3):
        frame(window)
    assert collected == [node]


def test_undetermined_bytes_are_told_and_not_compared(project, frame) -> None:
    window = _window(project)
    frame(window)
    texts = frame(window)
    undetermined = window._undetermined[_ADDRESSES]
    count = undetermined.count(1)
    # The device's own address, and what lies behind the packed tables.
    assert undetermined[:5] == b"\0\1\1\0\1"
    note = S.MEMORY_UNDETERMINED(count).format(count=count)
    assert note in texts
    # The device holds other bytes there, and one planned byte differs.
    actual = bytearray(
        0xAB if unknown else planned
        for planned, unknown in zip(
            window._segments[_ADDRESSES], undetermined, strict=True
        )
    )
    actual[0] ^= 1
    segments = project.planned_memory(project.devices[0]).segments
    request = segments[_ADDRESSES].request
    item = QueueItem(1, "1.1.5", "", None, ended=Future())
    item.result = MemoryReadResult(request, request.address, bytes(actual))
    item.state = OperationState.FINISHED
    assert item.ended is not None
    item.ended.set_result(item)
    window._read_item = item
    texts = frame(window)
    assert "  " + WIDGETS.HEX_DIFFS(1).format(count=1) in texts
    assert note not in texts  # The device's bytes are shown now.


def test_a_device_without_an_address_says_why_the_tables_are_missing(
    project, frame
) -> None:
    first, second = (device.node_id for device in project.devices)
    project.park_device(first)
    window = _window(project)
    window.open(project.find_device_by_node_id(first))
    texts = frame(window)
    missing = S.MEMORY_TABLES_MISSING.format(reason=M.MEMORY_TABLES_NO_ADDRESS)
    assert missing in texts
    assert window._undetermined[_ADDRESSES] == b"\1" * 64
    assert window._segments[_OBJECTS][_VALUE_AT] == 9
    window.open(project.find_device_by_node_id(second))
    assert missing not in frame(window)
