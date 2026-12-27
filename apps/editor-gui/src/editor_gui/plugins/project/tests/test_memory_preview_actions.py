"""The memory preview's buttons: reading the device, a reference file and another device."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import memory_preview as module
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.widgets.strings import S as WIDGETS
from xknxeditor.app.memory_read import (
    MemoryReadRequest,
    MemoryReadResult,
    PreviewSegment,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem

_REQUEST = MemoryReadRequest("x", 0x100, 3)


class _Preview:
    """The window with one segment "x" of a device, drawn with one button clicked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._patch = monkeypatch
        self.devices: list[Any] = [
            SimpleNamespace(
                node_id=node,
                individual_address=f"1.1.{node}",
                display_name="Device",
                app=None,
                dynamic_ui=None,
                script_running=False,
                get_memory_param_map=dict,
            )
            for node in (1, 2)
        ]
        self.segments = {"x": PreviewSegment(_REQUEST, b"abc")}
        self.read: Callable[[int, str], QueueItem] = lambda *_: self.item
        self.item = QueueItem(1, "1.1.1", "", None, ended=Future())
        self.texts: list[str] = []
        monkeypatch.setattr(module, "preview_segments", lambda *_: dict(self.segments))
        self.window = MemoryPreviewWindow(
            lambda: self.devices, read_memory=lambda *args: self.read(*args)
        )
        self.window.open(self.devices[0])

    def frame(self, click: str = "") -> list[str]:
        self.texts = []
        with self._patch.context() as patch:
            for name, text_of in (
                ("text", lambda text: text),
                ("text_disabled", lambda text: text),
                ("text_colored", lambda _color, text: text),
            ):
                patch.setattr(imgui, name, self._noted(getattr(imgui, name), text_of))
            button = imgui.button
            patch.setattr(
                imgui,
                "button",
                lambda label, *a: (
                    button(label, *a)
                    or (bool(click) and label.startswith(click + "##"))
                ),
            )
            imgui.new_frame()
            self.window.render()
            imgui.end_frame()
            imgui.render()
        return self.texts

    def _noted(self, real: Any, text_of: Any) -> Any:
        def show(*args: Any) -> None:
            self.texts.append(text_of(*args))
            real(*args)

        return show

    def finish_read(self, data: bytes) -> None:
        self.item.result = MemoryReadResult(_REQUEST, 0x4000, data)
        self.item.state = OperationState.FINISHED
        assert self.item.ended is not None
        self.item.ended.set_result(self.item)


@pytest.fixture
def preview(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Preview]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(900, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Preview(monkeypatch)
    imgui.destroy_context(context)


def _differs(count: int) -> str:
    return "  " + WIDGETS.HEX_DIFFS(count).format(count=count)


_SAME = "  " + WIDGETS.HEX_NO_DIFFS


def test_the_bytes_read_are_compared_with_the_image_and_with_later_edits(
    preview: _Preview,
) -> None:
    preview.frame()
    texts = preview.frame()
    assert _SAME not in texts  # Nothing read, nothing to compare with.
    preview.frame(click=M.MEMORY_READ)
    assert preview.window._read_item is preview.item
    preview.finish_read(b"abc")
    texts = preview.frame()
    assert _SAME in texts and "  4000..4002" in texts
    # An edit changes the image: the bytes read no longer match it.
    preview.segments["x"] = PreviewSegment(_REQUEST, b"aXY")
    assert _differs(2) in preview.frame()
    # Another size or place of the segment: they belong to nothing shown any more.
    preview.segments["x"] = PreviewSegment(MemoryReadRequest("x", 0x100, 4), b"abcd")
    preview.frame()
    texts = preview.frame()  # The tab with the new size is shown a frame later.
    assert _SAME not in texts and not preview.window._read_data
    assert "  0100..0103" in texts


def test_a_read_that_cannot_start_shows_why(preview: _Preview) -> None:
    def refuse(*_: object) -> QueueItem:
        raise ValueError("the bus is blocked")

    preview.read = refuse
    preview.frame()
    preview.frame(click=M.MEMORY_READ)
    assert preview.window._read_item is None
    assert "the bus is blocked" in preview.frame()


@pytest.mark.parametrize(
    ("content", "shown"),
    [(b"abc", _SAME), (b"aXc", _differs(1)), (b"", _differs(3)), (b"ab", _differs(1))],
)
def test_a_reference_file_is_compared_until_it_is_cleared(
    preview: _Preview,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    content: bytes,
    shown: str,
) -> None:
    file = tmp_path / "reference.bin"
    file.write_bytes(content)
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: [str(file)])
    monkeypatch.setattr(module.file_dialogs, "open_file", lambda *_: dialog)
    preview.frame()
    preview.frame(click=S.MEMORY_DIFF)
    assert shown in preview.frame()
    preview.frame(click=S.MEMORY_CLEAR_DIFF)
    texts = preview.frame()
    assert shown not in texts and not preview.window._ref_data


def test_a_reference_file_that_is_gone_is_told(
    preview: _Preview, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dialog = SimpleNamespace(
        ready=lambda: True, result=lambda: [str(tmp_path / "gone.bin")]
    )
    monkeypatch.setattr(module.file_dialogs, "open_file", lambda *_: dialog)
    preview.frame()
    preview.frame(click=S.MEMORY_DIFF)
    start = S.MEMORY_FILE_FAILED.partition("{error}")[0]
    assert any(t.startswith(start) for t in preview.frame())
    assert not preview.window._ref_data


def test_a_dump_that_cannot_be_saved_is_told(
    preview: _Preview, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dialog = SimpleNamespace(
        ready=lambda: True, result=lambda: str(tmp_path / "missing" / "dump")
    )
    monkeypatch.setattr(module.file_dialogs, "save_file", lambda *_: dialog)
    preview.frame()
    preview.frame(click=S.MEMORY_SAVE)
    start = S.MEMORY_FILE_FAILED.partition("{error}")[0]
    assert any(t.startswith(start) for t in preview.frame())


def test_another_device_starts_without_the_bytes_read(
    preview: _Preview, monkeypatch: pytest.MonkeyPatch
) -> None:
    preview.frame()
    preview.frame(click=M.MEMORY_READ)
    preview.finish_read(b"abc")
    assert _SAME in preview.frame()
    with monkeypatch.context() as patch:
        patch.setattr(module, "combo", lambda *_: (True, 1))
        preview.frame()
    assert preview.window._device is preview.devices[1]
    texts = preview.frame()
    assert _SAME not in texts and "  0100..0102" in texts


def test_without_devices_nothing_is_drawn(preview: _Preview) -> None:
    preview.frame()
    preview.devices = []
    assert preview.frame() == []
    window = cast(Any, preview.window)
    assert window._owner is None


def test_an_image_without_segments_says_so(preview: _Preview) -> None:
    preview.segments = {}
    preview.frame()
    assert S.MEMORY_NO_SEGMENTS in preview.frame()
