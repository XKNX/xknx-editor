"""Custom symbol editor shared by desktop and browser clients."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.widgets.bidi import visual_order
from editor_gui.widgets.checkbox import checkbox, wrapped_checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.slider import slider_int
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.whole_file import write_whole
from xknxeditor.vendor.mdt.layout import TILE_SIZES, TRANSPARENCY, Tile
from xknxeditor.vendor.mdt.symbols import (
    SymbolImageTooLarge,
    export_symbol_image,
    import_symbol_image,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService


@dataclass
class _SymbolState:
    slot: int = 0
    pixels: bytearray = field(default_factory=lambda: bytearray(b"\xff" * 4096))
    source: tuple[int, int] | None = None
    drawing: bool = False
    ink: bool = True
    error: str = ""
    # The slot and pixels of an imported picture without anything black.
    all_white: tuple[int, bytes] | None = None
    pending_revision: int | None = None
    include_defaults: bool = True
    invert_library: bool = False
    operation: Any = None
    read_prompt: tuple[str, str] | None = None
    confirm_read: bool = False
    operation_target: tuple[str, str] | None = None
    operation_source: tuple[tuple[int, str], ...] = ()
    comparison: dict[int, bool] = field(default_factory=dict[int, bool])


@dataclass
class _LayoutDraft:
    """What the user changed on a page and has not saved."""

    # The stored page the changes were made to. Another one stored now: a conflict.
    base: dict[str, Any]
    page: dict[str, Any]


@dataclass
class _LayoutState:
    # The number of the page shown: its place in the list moves when others are enabled.
    page: int | None = None
    tile: int = 0
    error: str = ""
    # By page number, also of pages that are not enabled at the moment.
    drafts: dict[int, _LayoutDraft] = field(default_factory=dict[int, _LayoutDraft])

    def settle(self, pages: list[dict[str, Any]]) -> None:
        """Forget the drafts that hold nothing to save: as stored now, or changed back."""
        for stored in pages:
            draft = self.drafts.get(stored["number"])
            if draft is not None and _page_content(draft.page) in (
                _page_content(stored),
                _page_content(draft.base),
            ):
                del self.drafts[stored["number"]]

    def conflict(self, stored: dict[str, Any]) -> bool:
        """Whether the stored page was changed since the user began to change it."""
        draft = self.drafts.get(stored["number"])
        return draft is not None and (
            draft.base["orientation"] != stored["orientation"]
            or _page_content(draft.base) != _page_content(stored)
        )


def _page_content(page: dict[str, Any]) -> tuple[str, list[list[tuple[str, int]]]]:
    """What is stored of a page: its tiles are stored by position, not in the order added."""
    tiles = cast(list[dict[str, int]], page["tiles"])
    return page["name"], sorted(
        (sorted(tile.items()) for tile in tiles),
        key=lambda tile: (dict(tile)["x"], dict(tile)["y"], tile),
    )


@lru_cache(maxsize=128)
def _symbol_runs(grayscale_hex: str) -> tuple[tuple[int, int, int], ...]:
    pixels = bytes.fromhex(grayscale_hex)
    runs: list[tuple[int, int, int]] = []
    for y in range(64):
        x = 0
        while x < 64:
            if pixels[y * 64 + x] >= 128:
                x += 1
                continue
            start = x
            while x < 64 and pixels[y * 64 + x] < 128:
                x += 1
            runs.append((y, start, x))
    return tuple(runs)


def _unsaved_pages(state: _LayoutState, pages: list[dict[str, Any]]) -> str:
    """The pages with unsaved changes, as the page slider counts them. One that is not enabled
    any more has only its name."""
    places = {page["number"]: place for place, page in enumerate(pages, 1)}
    names: list[str] = []
    for number, draft in sorted(state.drafts.items()):
        name = draft.page["name"] or str(number)
        if draft.page["status"]:
            name = S.MDT_STATUS_NIGHT if number == -1 else S.MDT_STATUS_DAY
        place = places.get(number)
        names.append(name if place is None else f"{place} ({name})")
    return ", ".join(names)


class MdtDcaPanel:
    def __init__(
        self,
        queue: Callable[..., Any] | None = None,
        *,
        connected: Callable[[], bool] | None = None,
    ) -> None:
        self._queue = queue
        self._connected = connected or (lambda: False)
        self._states: dict[int, _SymbolState] = {}
        self._generation: int | None = None
        self._open: file_dialogs.OpenFileDialog | None = None
        self._save: file_dialogs.SaveFileDialog | None = None
        self._target: tuple[int, int, int, str] | None = None
        self._export = b""
        self._layouts: dict[int, _LayoutState] = {}
        # The project session and revision the unsaved pages were last checked for.
        self._layouts_at: tuple[int, int] | None = None
        self._import_kind = "symbol"
        self._import_revision: int | None = None
        self._import_invert = False

    def render(self, device: Device, project: ProjectService) -> None:
        if self._generation != project.generation:
            self._states.clear()
            self._generation = project.generation
        self.tick(project)
        self._poll(project)
        imgui.begin_disabled(self._open is not None or self._save is not None)
        try:
            self._render_device(device, project)
        finally:
            imgui.end_disabled()

    def tick(self, project: ProjectService) -> None:
        """Once per frame, also while no MDT device is shown: forget the unsaved pages of another
        project and of deleted devices, as a new device can get the id of a deleted one. Save As
        goes on with the same project and keeps them."""
        at = (project.download_generation, project.revision)
        # While a project is opened in the background there are no devices to compare with.
        if at == self._layouts_at or not project.io_lock.acquire(blocking=False):
            return
        try:
            if self._layouts_at is None or self._layouts_at[0] != at[0]:
                self._layouts.clear()
            self._layouts_at = at
            if self._layouts:
                devices = (*project.devices, *project.unloaded_devices)
                for node_id in self._layouts.keys() - {d.node_id for d in devices}:
                    del self._layouts[node_id]
        finally:
            project.io_lock.release()

    def _render_device(self, device: Device, project: ProjectService) -> None:
        profile = project.mdt_dca_profile(device)
        if profile is not None and profile.kind == "visucontrol":
            self._visucontrol(device, project)
            return
        if profile is not None and profile.kind == "layout":
            self._layout(device, project)
            return
        if profile is None or profile.kind != "symbols":
            return
        state = self._states.setdefault(device.node_id, _SymbolState())
        if state.drawing and not imgui.is_mouse_down(0):
            self._finish_drawing(state, device.node_id, project)
        try:
            view = project.mdt_symbols(device.node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        state.slot = min(state.slot, profile.slots - 1)
        self._offer_symbol_read(device, state, view)
        imgui.begin_disabled(
            self._queue is None
            or state.operation is not None
            or not device.individual_address
        )
        if imgui.button(S.MDT_READ_SYMBOLS_BUTTON):
            self._request_symbol_read(device, state)
        imgui.end_disabled()
        self._confirm_symbol_read(device, state)
        imgui.text_wrapped(S.MDT_READ_SYMBOLS_HELP)
        missing = not view["defaults"] and len(view["symbols"]) != view["slots"]
        if missing:
            imgui.text_wrapped(S.MDT_LIBRARY_MISSING)
        self._add_default_library(device, project)
        if collapsing_header(S.MDT_MANAGE_LIBRARY + "###symbol_library"):
            imgui.push_id("symbol_library")
            try:
                if profile.app_id == "M0083-A0041" and view["new_library"] is not None:
                    changed, library = checkbox(S.MDT_NEW_LIBRARY, view["new_library"])
                    if changed:
                        project.set_mdt_symbol_library(device.node_id, library)
                        view = project.mdt_symbols(device.node_id)
                self._symbol_library(device, project, state, view)
            finally:
                imgui.pop_id()
        view = project.mdt_symbols(device.node_id)
        wide = imgui.get_content_region_avail().x >= px(700)
        if imgui.begin_table("##symbols", 2 if wide else 1):
            imgui.table_next_column()
            self._symbol_overview(state, view, wide)
            imgui.table_next_column()
            self._symbol_editor(device, project, state, view)
            imgui.end_table()
        self._symbol_operations(device, project, state, view)
        if state.error:
            imgui.text_wrapped(state.error)

    def _offer_symbol_read(
        self, device: Device, state: _SymbolState, view: dict[str, Any]
    ) -> None:
        identity = (
            device.individual_address or "",
            device.app.id if device.app else "",
        )
        if (
            not view["symbols"]
            and not view["defaults"]
            and identity != state.read_prompt
            and not state.confirm_read
            and self._queue is not None
            and state.operation is None
            and self._connected()
            and self._open is None
            and self._save is None
            and identity[0]
            and identity[1]
        ):
            self._request_symbol_read(device, state)

    @staticmethod
    def _request_symbol_read(device: Device, state: _SymbolState) -> None:
        if not device.individual_address or device.app is None:
            return
        state.read_prompt = (
            device.individual_address or "",
            device.app.id if device.app else "",
        )
        state.confirm_read = True

    def _confirm_symbol_read(self, device: Device, state: _SymbolState) -> None:
        title = f"{M.MDT_READ_SYMBOLS}###mdt_read_symbols_{device.node_id}"
        if closed_by_error(title):
            state.confirm_read = False
        if state.confirm_read and not imgui.is_popup_open(title):
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            identity = (
                device.individual_address or "",
                device.app.id if device.app else "",
            )
            imgui.text_wrapped(
                S.MDT_READ_SYMBOLS_CONFIRM.format(address=device.individual_address)
            )
            clicked = dialog_buttons(M.MDT_READ_SYMBOLS, S.BTN_CANCEL)
            if identity != state.read_prompt or clicked is not None:
                state.confirm_read = False
                imgui.close_current_popup()
                if clicked == 0 and identity == state.read_prompt:
                    self._read_symbols(device, state)
            end_dialog()

    def _read_symbols(self, device: Device, state: _SymbolState) -> None:
        if self._queue is None:
            return
        state.error = ""
        state.comparison.clear()
        try:
            state.operation = self._queue(device.node_id, "read_mdt_symbols")
        except ValueError as exc:
            state.error = str(exc)

    def _add_default_library(self, device: Device, project: ProjectService) -> None:
        if imgui.button(M.MDT_ADD_DEFAULT_LIBRARY):
            self._import_kind = "default_library"
            self._import_revision = project.revision
            self._target = (
                project.generation,
                device.node_id,
                0,
                device.app.id if device.app else "",
            )
            self._open = file_dialogs.open_file(
                title=M.MDT_ADD_DEFAULT_LIBRARY,
                filters=["MDT DCA / Symbol Resources", "*.etsapp *.zip"],
            )
        imgui.text_wrapped(S.MDT_ADD_DEFAULT_LIBRARY_HELP)

    def _symbol_library(
        self,
        device: Device,
        project: ProjectService,
        state: _SymbolState,
        view: dict[str, Any],
    ) -> None:
        choices = [(M.MDT_LOAD_DEFAULTS, False)]
        if view["app_id"] == "M0083-A0041":
            choices = [
                (S.MDT_LOAD_FIRST_LIBRARY, False),
                (S.MDT_LOAD_SECOND_LIBRARY, True),
            ]
        try:
            for index, (label, newer) in enumerate(choices):
                if index:
                    same_line_if_fits(button_width(label))
                imgui.begin_disabled(newer not in view["default_libraries"])
                if imgui.button(label):
                    project.load_mdt_default_symbols(device.node_id, new_library=newer)
                    state.include_defaults = True
                    state.error = ""
                imgui.end_disabled()
            imgui.text_wrapped(S.MDT_LIBRARY_HELP)
            _, state.invert_library = checkbox(
                S.MDT_INVERT_LIBRARY, state.invert_library
            )
            if imgui.button(M.MDT_IMPORT_LIBRARY):
                self._import_kind = "library"
                self._import_revision = project.revision
                self._import_invert = state.invert_library
                self._target = (
                    project.generation,
                    device.node_id,
                    0,
                    device.app.id if device.app else "",
                )
                self._open = file_dialogs.open_file(
                    title=M.MDT_IMPORT_LIBRARY, filters=["ZIP", "*.zip"]
                )
            same_line_if_fits(button_width(S.MDT_EXPORT_LIBRARY))
            if imgui.button(S.MDT_EXPORT_LIBRARY):
                self._export = project.export_mdt_symbol_library(device.node_id)
                self._target = (
                    project.generation,
                    device.node_id,
                    0,
                    device.app.id if device.app else "",
                )
                self._save = file_dialogs.save_file(
                    title=S.MDT_EXPORT_LIBRARY,
                    default_path="symbols.zip",
                    filters=["ZIP", "*.zip"],
                )
            imgui.text_wrapped(
                S.MDT_ZIP_HELP.format(
                    first=view["first_custom_slot"] + 1, last=view["slots"]
                )
            )
        except ValueError as exc:
            state.error = str(exc)

    @staticmethod
    def _symbol_overview(state: _SymbolState, view: dict[str, Any], wide: bool) -> None:
        images = {s["slot"]: s for s in (*view["defaults"], *view["symbols"])}
        if imgui.begin_child(
            "##symbol_overview", imgui.ImVec2(0, px(420 if wide else 240))
        ):
            for group, title in view["groups"].items():
                imgui.separator_text(title)
                width = imgui.get_content_region_avail().x
                columns = max(1, int(width / px(220)))
                if not imgui.begin_table(f"##{group}", columns):
                    continue
                for slot in view["slot_info"]:
                    if slot["group"] != group:
                        continue
                    imgui.table_next_column()
                    origin = imgui.get_cursor_screen_pos()
                    width = imgui.get_content_region_avail().x
                    image_size = px(48)
                    text_x = image_size + px(8)
                    wrap_width = max(px(20), width - text_x)
                    height = max(
                        image_size,
                        imgui.calc_text_size(slot["name"], wrap_width=wrap_width).y,
                    ) + px(8)
                    visible = imgui.is_rect_visible(imgui.ImVec2(width, height))
                    selected, _ = imgui.selectable(
                        f"##symbol_{slot['slot']}",
                        state.slot == slot["slot"],
                        size=imgui.ImVec2(width, height),
                    )
                    if selected and not state.drawing:
                        state.slot = slot["slot"]
                    if not visible:
                        continue
                    draw = imgui.get_window_draw_list()
                    item = images.get(slot["slot"])
                    if item:
                        draw.add_rect_filled(
                            origin,
                            imgui.ImVec2(origin.x + image_size, origin.y + image_size),
                            0xFFFFFFFF,
                        )
                        scale = image_size / 64
                        for y, start, end in _symbol_runs(item["grayscale_hex"]):
                            draw.add_rect_filled(
                                imgui.ImVec2(
                                    round(origin.x + start * scale),
                                    round(origin.y + y * scale),
                                ),
                                imgui.ImVec2(
                                    round(origin.x + end * scale),
                                    round(origin.y + (y + 1) * scale),
                                ),
                                0xFF000000,
                            )
                    else:
                        draw.add_rect(
                            origin,
                            imgui.ImVec2(origin.x + image_size, origin.y + image_size),
                            imgui.get_color_u32(imgui.Col_.text_disabled),
                        )
                        draw.add_text(origin, imgui.get_color_u32(imgui.Col_.text), "?")
                    draw.add_text(
                        imgui.get_font(),
                        imgui.get_font_size(),
                        imgui.ImVec2(origin.x + text_x, origin.y),
                        imgui.get_color_u32(imgui.Col_.text),
                        visual_order(slot["name"]),
                        wrap_width,
                    )
                imgui.end_table()
        imgui.end_child()

    def _symbol_editor(
        self,
        device: Device,
        project: ProjectService,
        state: _SymbolState,
        view: dict[str, Any],
    ) -> None:
        slot = view["slot_info"][state.slot]
        imgui.text_wrapped(slot["name"])
        custom = next((s for s in view["symbols"] if s["slot"] == state.slot), None)
        default = next((s for s in view["defaults"] if s["slot"] == state.slot), None)
        item = custom or default
        if state.source != (project.revision, state.slot) and not state.drawing:
            state.pixels = (
                bytearray.fromhex(item["grayscale_hex"])
                if item
                else bytearray(b"\xff" * 4096)
            )
            state.source = (project.revision, state.slot)
        if not slot["editable"]:
            imgui.text_wrapped(S.MDT_SYMBOL_PROTECTED)
        elif custom is None:
            imgui.text_wrapped(S.MDT_DEFAULT_SYMBOL)
        if item is None:
            imgui.text_wrapped(S.MDT_SYMBOL_UNAVAILABLE)
        if not slot["editable"] and item is None:
            return
        imgui.begin_disabled(not slot["editable"])
        _, state.ink = checkbox(S.MDT_DRAW_SYMBOL, state.ink)
        imgui.end_disabled()
        if item is not None or slot["editable"]:
            # A stroke held while another device or project comes up must not go on in it.
            imgui.push_id(f"{project.generation}_{device.node_id}")
            self._canvas(state, editable=slot["editable"])
            imgui.pop_id()
        if state.all_white == (state.slot, bytes(state.pixels)):
            imgui.text_wrapped(S.MDT_SYMBOL_ALL_WHITE)
        self._symbol_format_help()
        imgui.begin_disabled(not slot["editable"])
        if imgui.button(S.MDT_IMPORT_SYMBOL):
            self._import_kind = "symbol"
            self._import_revision = project.revision
            self._target = (
                project.generation,
                device.node_id,
                state.slot,
                device.app.id if device.app else "",
            )
            self._open = file_dialogs.open_file(
                title=S.MDT_IMPORT_SYMBOL,
                filters=["PNG / BMP / DATA", "*.png *.bmp *.data"],
            )
        imgui.end_disabled()
        imgui.begin_disabled(item is None)
        if imgui.button(S.MDT_EXPORT_SYMBOL):
            self._export = export_symbol_image(bytes(state.pixels))
            self._target = (
                project.generation,
                device.node_id,
                state.slot,
                device.app.id if device.app else "",
            )
            self._save = file_dialogs.save_file(
                title=S.MDT_EXPORT_SYMBOL,
                default_path=f"symbol-{state.slot + 1}.png",
                filters=["PNG", "*.png"],
            )
        imgui.end_disabled()
        imgui.begin_disabled(not slot["editable"] or custom is None)
        if imgui.button(S.PLUGIN_PARAMS_REMOVE):
            project.set_mdt_symbol(device.node_id, state.slot, None)
        imgui.end_disabled()
        imgui.begin_disabled(not slot["editable"] or default is None)
        if imgui.button(S.MDT_RESTORE_SYMBOL):
            project.restore_mdt_symbol(device.node_id, state.slot)
        imgui.end_disabled()

    @staticmethod
    def _symbol_format_help() -> None:
        imgui.text_wrapped(S.MDT_SYMBOL_IMPORT_HINT)
        if collapsing_header(S.MDT_SYMBOL_FORMAT_DETAILS + "###symbol_format"):
            for text in (
                S.MDT_SYMBOL_IMAGE_HELP,
                S.MDT_SYMBOL_COLOR_HELP,
                S.MDT_SYMBOL_DATA_HELP,
                S.MDT_SYMBOL_EXPORT_HELP,
                S.MDT_SYMBOL_IMPORT_PROJECT_HELP.format(button=M.MDT_PROGRAM_SYMBOLS),
            ):
                imgui.text_wrapped(text)

    def _visucontrol(self, device: Device, project: ProjectService) -> None:
        state = self._states.setdefault(device.node_id, _SymbolState())
        if imgui.button(S.PLUGIN_NATIVE_IMPORT):
            self._import_kind = "visucontrol"
            self._import_revision = project.revision
            self._target = (
                project.generation,
                device.node_id,
                0,
                device.app.id if device.app else "",
            )
            self._open = file_dialogs.open_file(
                title=S.PLUGIN_NATIVE_IMPORT, filters=["VisuControl", "*.etsvcp"]
            )
        if imgui.button(S.PLUGIN_NATIVE_EXPORT):
            try:
                self._export = project.export_mdt_visucontrol(device.node_id)
                self._target = (
                    project.generation,
                    device.node_id,
                    0,
                    device.app.id if device.app else "",
                )
                self._save = file_dialogs.save_file(
                    title=S.PLUGIN_NATIVE_EXPORT,
                    default_path="configuration.etsvcp",
                    filters=["VisuControl", "*.etsvcp"],
                )
                state.error = ""
            except ValueError as exc:
                state.error = str(exc)
        if state.error:
            imgui.text_wrapped(state.error)
        for link in device.last_lost_links:
            imgui.text_wrapped(str(link["address"]))

    def _symbol_operations(
        self,
        device: Device,
        project: ProjectService,
        state: _SymbolState,
        view: dict[str, Any],
    ) -> None:
        current = tuple(
            sorted(
                (s["slot"], s["data_hex"])
                for s in {
                    s["slot"]: s for s in (*view["defaults"], *view["symbols"])
                }.values()
            )
        )
        same_source = current == state.operation_source and state.operation_target == (
            device.individual_address or "",
            device.app.id if device.app else "",
        )
        if not same_source:
            state.comparison.clear()
        if state.operation is not None and state.operation.ended.done():
            result = state.operation.ended.result()
            state.error = str(result.message or "")
            payload: object = result.result
            if isinstance(payload, dict) and same_source:
                state.comparison = cast(dict[int, bool], payload)
            state.operation = None
        complete = (
            len({s["slot"] for s in (*view["defaults"], *view["symbols"])})
            == view["slots"]
        )
        _, state.include_defaults = wrapped_checkbox(
            S.MDT_INCLUDE_DEFAULTS, state.include_defaults
        )
        imgui.begin_disabled(self._queue is None or state.operation is not None)
        imgui.begin_disabled(not complete)
        if imgui.button(M.MDT_COMPARE_SYMBOLS):
            self._start_symbols(
                device, project, state, view, False, include_defaults=True
            )
        same_line_if_fits(button_width(M.MDT_SYNCHRONIZE_SYMBOLS))
        if imgui.button(M.MDT_SYNCHRONIZE_SYMBOLS):
            self._start_symbols(
                device,
                project,
                state,
                view,
                False,
                include_defaults=True,
                synchronize=True,
            )
        imgui.end_disabled()
        imgui.text_wrapped(S.MDT_SYNC_HELP)
        imgui.begin_disabled(
            not complete if state.include_defaults else not view["symbols"]
        )
        if imgui.button(M.MDT_PROGRAM_SYMBOLS):
            state.pending_revision = project.revision
        imgui.end_disabled()
        imgui.end_disabled()
        title = M.MDT_PROGRAM_SYMBOLS + "###mdt_symbols_confirm"
        if closed_by_error(title):
            state.pending_revision = None
        if state.pending_revision is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            imgui.text_wrapped(
                S.MDT_PROGRAM_ALL_CONFIRM
                if state.include_defaults
                else S.MDT_PROGRAM_CONFIRM
            )
            clicked = dialog_buttons(S.DALI_CONTINUE, S.BTN_CANCEL)
            stale = state.pending_revision != project.revision
            if clicked == 0 and not stale:
                self._start_symbols(
                    device,
                    project,
                    state,
                    view,
                    True,
                    include_defaults=state.include_defaults,
                )
            if stale or clicked is not None:
                state.pending_revision = None
                imgui.close_current_popup()
            end_dialog()
        for slot, match in state.comparison.items():
            imgui.text(
                f"{view['slot_info'][slot]['name']}: {S.GENERIC_PLUGIN_MATCH if match else S.MDT_SYMBOL_DIFFERS}"
            )

    def _start_symbols(
        self,
        device: Device,
        project: ProjectService,
        state: _SymbolState,
        view: dict[str, Any],
        writes: bool,
        *,
        include_defaults: bool,
        synchronize: bool = False,
    ) -> None:
        if self._queue is not None:
            try:
                symbols = project.mdt_symbol_payload(
                    device.node_id, include_defaults=include_defaults
                )
                state.error = ""
                state.comparison.clear()
                effective = {
                    s["slot"]: s for s in (*view["defaults"], *view["symbols"])
                }
                state.operation_target = (
                    device.individual_address or "",
                    device.app.id if device.app else "",
                )
                state.operation_source = tuple(
                    sorted((s["slot"], s["data_hex"]) for s in effective.values())
                )
                state.operation = self._queue(
                    device.node_id,
                    "mdt_symbols",
                    writes=writes,
                    symbols=symbols,
                    include_defaults=include_defaults,
                    synchronize=synchronize,
                )
            except ValueError as exc:
                state.error = str(exc)

    def _layout(self, device: Device, project: ProjectService) -> None:
        state = self._layouts.setdefault(device.node_id, _LayoutState())
        # imgui keeps what is typed by the field's id: not the same one for another device.
        imgui.push_id(f"{project.download_generation}_{device.node_id}")
        try:
            pages: list[dict[str, Any]] = []
            try:
                view = project.mdt_layout(device.node_id)
            except ValueError as exc:
                imgui.text_wrapped(str(exc))
            else:
                pages = view["pages"]
                state.settle(pages)
                if pages:
                    self._layout_page(device.node_id, project, state, view)
                else:
                    imgui.text_wrapped(S.MDT_NO_PAGES)
            if state.drafts:
                imgui.text_wrapped(
                    S.MDT_UNSAVED_PAGES.format(pages=_unsaved_pages(state, pages))
                )
        finally:
            imgui.pop_id()

    def _layout_page(
        self,
        node_id: int,
        project: ProjectService,
        state: _LayoutState,
        view: dict[str, Any],
    ) -> None:
        pages = cast(list[dict[str, Any]], view["pages"])
        labels = S.MDT_LAYOUT_FIELDS
        index = next((i for i, p in enumerate(pages) if p["number"] == state.page), 0)
        _, page_number = slider_int(labels["page"], index + 1, 1, len(pages))
        stored = pages[page_number - 1]
        if state.page != stored["number"]:
            state.page = stored["number"]
            state.error = ""
        draft = state.drafts.get(stored["number"])
        page = copy.deepcopy(stored if draft is None else draft.page)
        page["orientation"] = stored["orientation"]
        page["tiles"] = list(page["tiles"])
        imgui.push_id(stored["number"])
        try:
            self._layout_fields(page, state, view)
            self._layout_preview(page, state, view["height"])
            # Kept before Save, which may refuse them.
            state.drafts[stored["number"]] = _LayoutDraft(
                copy.deepcopy(stored) if draft is None else draft.base, page
            )
            state.settle([stored])
            self._save_layout(node_id, project, state, stored, page)
        finally:
            imgui.pop_id()
        if state.error:
            imgui.text_wrapped(state.error)
        else:
            for stored_tile in cast(list[dict[str, int]], stored["tiles"]):
                try:
                    Tile(**stored_tile).validate(stored["orientation"], view["height"])
                except ValueError as exc:
                    imgui.text_wrapped(str(exc))
                    break

    @staticmethod
    def _save_layout(
        node_id: int,
        project: ProjectService,
        state: _LayoutState,
        stored: dict[str, Any],
        page: dict[str, Any],
    ) -> None:
        conflict = state.conflict(stored)
        if imgui.button(S.MDT_OVERWRITE_PAGE if conflict else S.BTN_SAVE):
            # The changes stay unsaved when the project refuses them (and tells why); once they
            # are stored, settle() forgets them.
            try:
                project.set_mdt_layout(
                    node_id,
                    page["number"],
                    page["name"],
                    page["orientation"],
                    page["tiles"],
                )
                state.error = ""
            except ValueError as exc:
                state.error = str(exc)
        same_line_if_fits(button_width(S.MDT_DISCARD_PAGE))
        imgui.begin_disabled(stored["number"] not in state.drafts)
        if imgui.button(S.MDT_DISCARD_PAGE):
            del state.drafts[stored["number"]]
            state.error = ""
        imgui.end_disabled()
        if conflict:
            imgui.text_wrapped(S.MDT_PAGE_CHANGED)

    @staticmethod
    def _layout_fields(
        page: dict[str, Any], state: _LayoutState, view: dict[str, Any]
    ) -> None:
        labels = S.MDT_LAYOUT_FIELDS
        if page["status"]:
            imgui.text(S.MDT_STATUS_NIGHT if page["number"] == -1 else S.MDT_STATUS_DAY)
        else:
            _, page["name"] = imgui.input_text(S.PLUGIN_PARAMS_NAME, page["name"])
        tiles = cast(list[dict[str, int]], page["tiles"])
        if imgui.button(S.BTN_ADD) and len(tiles) < 12:
            tiles.append(
                {
                    "x": 19,
                    "y": 29,
                    "kind": 2,
                    "function": 0,
                    "transparency": 255,
                    "color": 0,
                }
            )
            state.tile = len(tiles) - 1
        if tiles:
            state.tile = min(state.tile, len(tiles) - 1)
            _, selected = slider_int(labels["tile"], state.tile + 1, 1, len(tiles))
            state.tile = selected - 1
            tile = tiles[state.tile]
            size_index = tile["kind"] if 0 <= tile["kind"] < len(TILE_SIZES) else -1
            changed, size_index = combo(
                S.PREFLIGHT_COL_SIZE,
                size_index,
                [f"{w} x {h}" for w, h in TILE_SIZES],
            )
            if changed:
                tile["kind"] = size_index
            opacity_index = (
                TRANSPARENCY.index(tile["transparency"])
                if tile["transparency"] in TRANSPARENCY
                else -1
            )
            changed, opacity_index = combo(
                labels["transparency"],
                opacity_index,
                [S.MDT_DEFAULT_VALUE, *(f"{n}%" for n in range(0, 101, 10))],
            )
            if changed:
                tile["transparency"] = TRANSPARENCY[opacity_index]
            for key in ("x", "y") if page["status"] else ("x", "y", "color"):
                _, tile[key] = imgui.input_int(labels.get(key, key.upper()), tile[key])
            key = "status_functions" if page["status"] else "functions"
            choices = [{"number": 0, "name": ""}, *view[key]]
            index = next(
                (i for i, f in enumerate(choices) if f["number"] == tile["function"]), 0
            )
            changed, index = combo(
                M.PANEL_FUNCTION,
                index,
                [f"{f['number']}: {f['name']}" for f in choices],
            )
            if changed:
                tile["function"] = int(choices[index]["number"])
            if imgui.button(S.PLUGIN_PARAMS_REMOVE):
                tiles.pop(state.tile)

    @staticmethod
    def _layout_preview(page: dict[str, Any], state: _LayoutState, height: int) -> None:
        width, height = (720, height) if page["orientation"] == "V" else (height, 720)
        scale = min(px(300), imgui.get_content_region_avail().x) / width
        origin = imgui.get_cursor_screen_pos()
        imgui.invisible_button("##layout", imgui.ImVec2(width * scale, height * scale))
        draw = imgui.get_window_draw_list()
        canvas_end = imgui.ImVec2(origin.x + width * scale, origin.y + height * scale)
        draw.add_rect_filled(origin, canvas_end, 0xFF202020)
        mouse = imgui.get_mouse_pos()
        draw.push_clip_rect(origin, canvas_end, True)
        try:
            for i, tile in enumerate(cast(list[dict[str, int]], page["tiles"])):
                if not 0 <= tile["kind"] < len(TILE_SIZES):
                    continue
                w, h = TILE_SIZES[tile["kind"]]
                x, y = Tile(**tile).position(
                    page["orientation"], height if page["orientation"] == "V" else width
                )
                a = imgui.ImVec2(origin.x + x * scale, origin.y + y * scale)
                b = imgui.ImVec2(a.x + w * scale, a.y + h * scale)
                draw.add_rect_filled(
                    a, b, 0xFF908050 if i == state.tile else 0xFF605040
                )
                draw.add_text(a, 0xFFFFFFFF, visual_order(str(tile["function"])))
                if (
                    imgui.is_item_clicked()
                    and a.x <= mouse.x <= b.x
                    and a.y <= mouse.y <= b.y
                ):
                    state.tile = i
        finally:
            draw.pop_clip_rect()

    @staticmethod
    def _canvas(state: _SymbolState, *, editable: bool) -> None:
        size = min(px(320), max(px(64), imgui.get_content_region_avail().x))
        origin = imgui.get_cursor_screen_pos()
        imgui.invisible_button("##symbol", imgui.ImVec2(size, size))
        draw = imgui.get_window_draw_list()
        scale = size / 64
        for y in range(64):
            for x in range(64):
                black = state.pixels[y * 64 + x] < 128
                draw.add_rect_filled(
                    imgui.ImVec2(origin.x + x * scale, origin.y + y * scale),
                    imgui.ImVec2(
                        origin.x + (x + 1) * scale, origin.y + (y + 1) * scale
                    ),
                    0xFF000000 if black else 0xFFFFFFFF,
                )
        if editable and imgui.is_item_active() and imgui.is_mouse_down(0):
            mouse = imgui.get_mouse_pos()
            x, y = int((mouse.x - origin.x) / scale), int((mouse.y - origin.y) / scale)
            if 0 <= x < 64 and 0 <= y < 64:
                state.pixels[y * 64 + x] = 0 if state.ink else 255
                state.drawing = True

    @staticmethod
    def _finish_drawing(
        state: _SymbolState, node_id: int, project: ProjectService
    ) -> None:
        state.drawing = False
        # Show what is stored, also when the project refuses the stroke (and tells why).
        state.source = None
        try:
            project.set_mdt_symbol(node_id, state.slot, state.pixels.hex())
            state.error = ""
        except ValueError as exc:
            state.error = str(exc)

    def _poll(self, project: ProjectService) -> None:
        if self._open is not None and self._open.ready():
            result = self._open.result()
            self._open = None
            if (
                result
                and self._target is not None
                and self._target[0] == project.generation
            ):
                _, node_id, slot, application_id = self._target
                device = project.find_device_by_node_id(node_id)
                if (
                    device is None
                    or device.app is None
                    or device.app.id != application_id
                ):
                    return
                state = self._states.setdefault(node_id, _SymbolState())
                try:
                    if self._import_revision != project.revision:
                        raise ValueError(S.MDT_IMPORT_STALE)
                    if self._import_kind == "default_library":
                        from xknxeditor.vendor.mdt.symbol_resources import MAX_APP_SIZE

                        with Path(result[0]).open("rb") as stream:
                            data = stream.read(MAX_APP_SIZE + 1)
                    else:
                        data = Path(result[0]).read_bytes()
                    if self._import_kind == "default_library":
                        project.import_mdt_default_library(node_id, data)
                    elif self._import_kind == "library":
                        project.import_mdt_symbol_library(
                            node_id, data, invert=self._import_invert
                        )
                    elif self._import_kind == "visucontrol":
                        project.import_mdt_visucontrol(node_id, data)
                    else:
                        symbol = import_symbol_image(data)
                        project.set_mdt_symbol(node_id, slot, symbol.grayscale.hex())
                        state.all_white = (
                            (slot, symbol.grayscale) if symbol.all_white else None
                        )
                    state.error = ""
                except SymbolImageTooLarge:
                    state.error = S.MDT_SYMBOL_IMAGE_TOO_LARGE
                except (OSError, ValueError) as exc:
                    state.error = str(exc)
        if self._save is not None and self._save.ready():
            result = self._save.result()
            self._save = None
            if result:
                error = ""
                try:
                    write_whole(result, self._export)
                    file_dialogs.saved(result)
                except OSError as exc:
                    error = str(exc)
                if self._target is not None and self._target[0] == project.generation:
                    self._states.setdefault(
                        self._target[1], _SymbolState()
                    ).error = error
