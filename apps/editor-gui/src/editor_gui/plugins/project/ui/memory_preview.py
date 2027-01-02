from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from xknxeditor.app.memory_read import PreviewSegment, PreviewTables
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.prod.parser_v2.ui import UiNode

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets import HexView
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import begin_tool_window
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.project_session import (
    GetSession,
    SessionWatch,
    one_session,
)
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.memory_read import (
    MemoryReadResult,
    PlannedMemory,
    planned_memory,
    preview_segments,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.download.errors import ImageError
from xknxeditor.prod.errors import EncodingError


@dataclass
class _Kept:
    """What was worked out for one state of a device's parameters.

    The evaluator drops its ``ui()`` list with every change of its state (values, modules,
    group objects) and never gives an old one for a new state, so the state is the same while
    the list is. The list is held here, so no other one can get its identity. The text encoding
    counts too: the project's codepage changes it without a new evaluation."""

    ui: list[UiNode]
    text_encoding: str
    memory: PlannedMemory | None = None
    # What the group tables of ``memory`` were built from.
    tables: PreviewTables | None = None
    param_maps: dict[str, dict[int, tuple[str, str]]] | None = None


class MemoryPreviewWindow:
    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        prepared_image: Callable[[Device], PreparedDownload | None] | None = None,
        read_memory: Callable[[int, str], QueueItem] | None = None,
        generation: Callable[[], int] = lambda: 0,
        tables: Callable[[Device], PreviewTables | None] = lambda _device: None,
        get_session: GetSession = one_session,
    ) -> None:
        self._session = SessionWatch(get_session)
        self._prepared_image = prepared_image
        self._get_devices = get_devices
        self._read_memory = read_memory
        self._generation = generation
        self._tables = tables
        self._owner: tuple[int, int, str, str | None] | None = None
        self._read_item: QueueItem | None = None
        self._read_data: dict[str, MemoryReadResult] = {}
        self._show_device_memory = True
        self._device: Device | None = None
        # The device to show again when its project goes on in another file (Save As).
        self._released: int | None = None
        self._show: bool = False
        self._segments: dict[str, bytes] = {}
        self._base_addrs: dict[str, int] = {}
        # The bytes of each segment the image does not determine (PreviewSegment.undetermined).
        self._undetermined: dict[str, bytes] = {}
        self._tables_error: str | None = None
        self._param_maps: dict[str, dict[int, tuple[str, str]]] = {}
        self._kept: _Kept | None = None
        self._hex_views: dict[str, HexView] = {}
        self._ref_data: dict[str, bytes] = {}
        self._encode_error: str | None = None
        # File dialogs and the segment each one is for.
        self._save_dialog: file_dialogs.SaveFileDialog | None = None
        self._save_seg_id: str | None = None
        self._ref_dialog: file_dialogs.OpenFileDialog | None = None
        self._ref_seg_id: str | None = None
        self._ref_owner: tuple[int, int, str, str | None] | None = None
        self._file_error: str | None = None
        self._save_data: bytes = b""

    def open(self, device: Device) -> None:
        self._session.switched()
        self._released = None
        self._device = device
        self._sync_device(device)
        self._show = True

    def release(self) -> None:
        """Forget the device chosen last, when its project closes. An empty list of devices does
        not tell that: it is empty too while another thread works on the project."""
        if self._device is not None:
            self._released = self._device.node_id
        self._device = None
        self._kept = None
        self._segments = {}
        self._param_maps = {}

    def _sync_device(self, device: Device) -> None:
        owner = (
            self._generation(),
            device.node_id,
            device.individual_address,
            device.app.id if device.app else None,
        )
        if owner != self._owner:
            self._owner = owner
            self._read_item = None
            self._read_data.clear()
            self._ref_data.clear()
            self._hex_views.clear()
            self._file_error = None

    def _kept_for(self, device: Device) -> _Kept:
        """What is kept for the device's current state: empty after any change, and in every
        frame while a script writes on another thread, which could be halfway through one."""
        # Asked first: a script that ends meanwhile still counts as running.
        running = device.script_running
        dyn = device.dynamic_ui
        # Without parameters there is next to nothing to encode: a new list each time.
        ui = dyn.ui() if dyn is not None else []
        text_encoding = dyn.text_encoding if dyn is not None else ""
        kept = self._kept
        if (
            running
            or kept is None
            or kept.ui is not ui
            or kept.text_encoding != text_encoding
        ):
            kept = _Kept(ui, text_encoding)
        self._kept = None if running else kept
        return kept

    def _planned_memory(
        self, device: Device, prepared: PreparedDownload | None
    ) -> PlannedMemory:
        if prepared is not None:
            # Depends on the links and the plug-in's data as well.
            return PlannedMemory(preview_segments(device, prepared))
        tables = self._tables(device)
        # Asked before encoding: a change by a script meanwhile gives another state next time.
        kept = self._kept_for(device)
        if kept.memory is None or kept.tables != tables:
            kept.memory = (
                PlannedMemory(preview_segments(device, None))
                if tables is None
                else planned_memory(device, None, tables)
            )
            kept.tables = tables
        return kept.memory

    def _memory_param_maps(
        self, device: Device
    ) -> dict[str, dict[int, tuple[str, str]]]:
        kept = self._kept_for(device)
        if kept.param_maps is None:
            kept.param_maps = device.get_memory_param_map()
        return kept.param_maps

    def render(self) -> None:
        if self._session.switched():
            self._show = False
            self._device = self._released = None
        devices = self._get_devices()
        if not devices:
            self._owner = None
            self._kept = None
            self._poll_dialogs()
            return
        selected_id = (
            self._device.node_id if self._device is not None else self._released
        )
        self._released = None
        self._device = next(
            (device for device in devices if device.node_id == selected_id), devices[0]
        )

        device = self._device
        self._sync_device(device)
        self._poll_dialogs()
        if not self._show:
            self._kept = None
            return
        # A parameter that cannot be encoded raises rather than emitting a partial image
        # (see EncodingError). This preview runs every frame, so degrade to an inline
        # message instead of letting the exception tear down the render loop.
        try:
            prepared = self._prepared_image(device) if self._prepared_image else None
            memory = self._planned_memory(device, prepared)
            segments = memory.segments
            self._tables_error = memory.tables_error
            self._undetermined = {
                key: segment.undetermined for key, segment in segments.items()
            }
            self._segments = {key: segment.data for key, segment in segments.items()}
            self._base_addrs = {
                key: segment.request.address for key, segment in segments.items()
            }
            for key, result in tuple(self._read_data.items()):
                if key not in segments or segments[key].request != result.request:
                    self._read_data.pop(key)
                    self._ref_data.pop(key, None)
            self._poll_read(segments)
            self._encode_error = None
        except (EncodingError, ImageError, ValueError) as exc:
            self._segments = {}
            self._tables_error = None
            self._encode_error = str(exc)
        self._param_maps = self._memory_param_maps(device)

        opened, p_open = begin_tool_window(
            S.CONFIGURE_MEMORY_PREVIEW, self._show, width=760, height=540
        )
        if p_open is not None:
            self._show = p_open
        if opened:
            self._render_device_selector(devices)
            if self._device is not device:
                imgui.end()
                return
            imgui.separator()
            if self._file_error is not None:
                imgui.text_colored(status_color("error"), self._file_error)
            if self._tables_error is not None:
                self._render_note(
                    S.MEMORY_TABLES_MISSING.format(reason=self._tables_error),
                    status_color("warning"),
                )
            segments = list(self._segments.items())
            if self._encode_error is not None:
                imgui.text_disabled(
                    S.MEMORY_ENCODE_FAILED.format(error=self._encode_error)
                )
            elif not segments:
                imgui.text_disabled(S.MEMORY_NO_SEGMENTS)
            elif begin_tab_bar("##segs"):
                for i, (seg_id, data) in enumerate(segments):
                    label = f"{seg_id} ({len(data)}B)##seg{i}"
                    if imgui.begin_tab_item(label)[0]:
                        self._render_seg_toolbar(seg_id, data, i)
                        read = self._read_data.get(seg_id)
                        actual = read is not None and self._show_device_memory
                        undetermined = self._undetermined.get(seg_id, b"")
                        count = undetermined.count(1)
                        if count and not actual:
                            self._render_note(
                                S.MEMORY_UNDETERMINED(count).format(count=count),
                                imgui.get_style_color_vec4(imgui.Col_.text_disabled),
                            )
                        imgui.separator()
                        view = self._hex_views.setdefault(seg_id, HexView())
                        view.draw(
                            read.data if actual and read is not None else data,
                            read.address
                            if read is not None
                            else self._base_addrs.get(seg_id, 0),
                            self._param_maps.get(seg_id),
                            data if actual else self._ref_data.get(seg_id),
                            undetermined,
                            unknown_in_ref=actual,
                        )
                        imgui.end_tab_item()
                imgui.end_tab_bar()
        imgui.end()

    def _render_note(self, text: str, color: imgui.ImVec4) -> None:
        imgui.push_text_wrap_pos(0.0)
        imgui.text_colored(color, text)
        imgui.pop_text_wrap_pos()

    def _render_device_selector(self, devices: list[Device]) -> None:
        current_idx = 0
        labels: list[str] = []
        for i, d in enumerate(devices):
            labels.append(device_label(d))
            if self._device is not None and d.node_id == self._device.node_id:
                current_idx = i
        imgui.set_next_item_width(-1)
        changed, new_idx = combo("##mp_device", current_idx, labels)
        if changed:
            self._device = devices[new_idx]
            self._segments = {}
            self._hex_views = {}
            self._ref_data = {}
            self._sync_device(self._device)

    def _render_seg_toolbar(self, seg_id: str, data: bytes, idx: int) -> None:
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.MEMORY_BYTES(len(data)).format(count=len(data)))
        if self._read_memory is not None:
            same_line_if_fits(button_width(M.MEMORY_READ))
            enabled = (
                self._device is not None
                and bool(self._device.individual_address)
                and self._read_item is None
            )
            imgui.begin_disabled(not enabled)
            if imgui.button(f"{M.MEMORY_READ}##rd{idx}") and enabled:
                assert self._device is not None
                try:
                    self._read_item = self._read_memory(self._device.node_id, seg_id)
                    self._file_error = None
                except (ValueError, RuntimeError) as exc:
                    self._file_error = str(exc)
            imgui.end_disabled()
            imgui.set_item_tooltip(S.MEMORY_READ_HINT)
        same_line_if_fits(button_width(S.MEMORY_SAVE))
        idle = self._save_dialog is None and self._ref_dialog is None
        imgui.begin_disabled(not idle)
        if imgui.button(f"{S.MEMORY_SAVE}##sv{idx}"):
            self._save_seg_id = seg_id
            self._save_data = (
                self._read_data[seg_id].data
                if self._show_device_memory and seg_id in self._read_data
                else data
            )
            self._file_error = None
            self._save_dialog = file_dialogs.save_file(
                S.MEMORY_SAVE_DUMP_TITLE,
                self._dump_name(seg_id),
                [S.MEMORY_FILE_FILTER, "*.bin", S.MEMORY_ALL_FILES, "*"],
            )
        same_line_if_fits(
            button_width(
                S.MEMORY_CLEAR_DIFF if seg_id in self._ref_data else S.MEMORY_DIFF
            )
        )
        if seg_id in self._ref_data:
            if imgui.button(f"{S.MEMORY_CLEAR_DIFF}##df{idx}"):
                del self._ref_data[seg_id]
                self._read_data.pop(seg_id, None)
        elif imgui.button(f"{S.MEMORY_DIFF}##df{idx}"):
            self._ref_seg_id = seg_id
            self._ref_owner = self._owner
            self._file_error = None
            self._ref_dialog = file_dialogs.open_file(
                S.MEMORY_LOAD_REF_TITLE,
                "",
                [S.MEMORY_FILE_FILTER, "*.bin", S.MEMORY_ALL_FILES, "*"],
            )
        imgui.end_disabled()
        if seg_id in self._read_data:
            _, self._show_device_memory = checkbox(
                S.MEMORY_SHOW_DEVICE, self._show_device_memory
            )
        if self._read_item is not None:
            from xknxeditor.app.plugins.project.operation_text import state_text

            imgui.text_disabled(state_text(self._read_item))

    def _poll_read(self, segments: dict[str, PreviewSegment]) -> None:
        item = self._read_item
        if item is None or item.ended is None or not item.ended.done():
            return
        self._read_item = None
        if item.state is not OperationState.FINISHED:
            self._file_error = item.message or M.OPERATION_CANCELED
            return
        result = item.result
        if isinstance(result, MemoryReadResult):
            key = result.request.segment
            if key in segments and segments[key].request == result.request:
                self._read_data[key] = result
                self._ref_data[key] = result.data
                self._show_device_memory = True
            else:
                self._file_error = S.MEMORY_LAYOUT_CHANGED

    def _dump_name(self, seg_id: str) -> str:
        """Default file name from device address and segment, e.g. ``1.1.5-RS-04-00000.bin``."""
        address = self._device.individual_address if self._device is not None else ""
        name = "-".join(part for part in (address, seg_id) if part) or "memory"
        return re.sub(r'[<>:"/\\|?*\s]+', "_", name) + ".bin"

    def _poll_dialogs(self) -> None:
        if self._save_dialog is not None and self._save_dialog.ready():
            result = self._save_dialog.result()
            self._save_dialog = None
            seg_id = self._save_seg_id
            if result and seg_id is not None:
                path = Path(result)
                if not path.suffix:
                    path = Path(file_dialogs.with_extension(result, ".bin"))
                try:
                    write_whole(path, self._save_data)
                    file_dialogs.saved(path)
                except OSError as exc:
                    self._file_error = S.MEMORY_FILE_FAILED.format(error=exc)
        if self._ref_dialog is not None and self._ref_dialog.ready():
            result = self._ref_dialog.result()
            self._ref_dialog = None
            seg_id = self._ref_seg_id
            if result and seg_id is not None and self._ref_owner == self._owner:
                try:
                    self._ref_data[seg_id] = Path(result[0]).read_bytes()
                except OSError as exc:
                    self._file_error = S.MEMORY_FILE_FAILED.format(error=exc)
