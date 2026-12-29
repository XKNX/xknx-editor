""" "Add > Existing Devices…" of a room: the devices in no building part with a checkbox each,
those ticked all go into the room together."""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.dialog import (
    begin_dialog,
    dialog_buttons,
    dialog_room,
    end_dialog,
    screen_room,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from xknxeditor.app.word_search import has_words, search_text, search_words

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import SpaceDeviceInfo

_LIST_WIDTH = 420.0
_LIST_HEIGHT = 320.0


def _dialog(space_id: int) -> str:
    return f"{S.SPACES_ASSIGN_TITLE}###assigndev{space_id}"


class AssignDevicesDialog:
    """``device_label`` gives a device as the tree shows it. ``on_assign`` puts devices into a
    building part and gives what is to be told about it, which goes to ``notify``."""

    def __init__(
        self,
        device_label: "Callable[[SpaceDeviceInfo], str]",
        on_assign: Callable[[Sequence[int], int], str | None],
        notify: Callable[[str], None],
    ) -> None:
        self._device_label = device_label
        self._on_assign = on_assign
        self._notify = notify
        self._space_id: int | None = None
        self._opening = False
        self._filter = ""
        self._ticked: set[int] = set()
        # The row ticked or unticked last, where a range taken with Shift begins.
        self._range_start: int | None = None
        # The devices last read, and of each its id, its row's text and what the filter searches.
        self._devices: Sequence[SpaceDeviceInfo] | None = None
        self._rows: list[tuple[int, str, str]] = []

    def open(self, space_id: int) -> None:
        self.cancel()
        self._space_id = space_id
        self._opening = True

    def cancel(self) -> None:
        self._space_id = None
        self._opening = False
        self._filter = ""
        self._ticked = set()
        self._range_start = None
        self._devices = None
        self._rows = []

    def render(self, devices: "Sequence[SpaceDeviceInfo]", real: bool) -> None:
        """The dialog, if open. ``devices``: those in no building part; without ``real`` another
        thread holds the project and they are not known, so the ones shown before stay."""
        space_id = self._space_id
        if space_id is None:
            return
        if self._opening:
            self._opening = False
            imgui.open_popup(_dialog(space_id))
        if not begin_dialog(_dialog(space_id)):
            return
        if real:
            self._read(devices)
        width = min(
            px(_LIST_WIDTH), screen_room() - 2 * imgui.get_style().window_padding.x
        )
        # The filter box takes the width there is, which is that of the list.
        imgui.dummy(imgui.ImVec2(width, 0.0))
        self._filter = filter_box("##assign_filter", S.DEVICE_FILTER_HINT, self._filter)
        words = search_words(self._filter)
        shown = [(i, label) for i, label, text in self._rows if has_words(words, text)]
        self._render_all(shown)
        self._render_list(shown, width)
        count = len(self._ticked)
        clicked = dialog_buttons(
            S.SPACES_ASSIGN_ADD(count).format(count=count),
            S.ML_CANCEL,
            enabled=[real and bool(count), True],
        )
        if clicked == 0:
            # In the order of the list; those gone from it are told about.
            order = [i for i, _label, _text in self._rows if i in self._ticked]
            told = self._on_assign(
                [*order, *sorted(self._ticked.difference(order))], space_id
            )
            if told:
                self._notify(told)
        if clicked is not None:
            self.cancel()
            imgui.close_current_popup()
        end_dialog()

    def _read(self, devices: "Sequence[SpaceDeviceInfo]") -> None:
        """Take over ``devices``. The project gives the same list until it changes."""
        if devices is self._devices:
            return
        self._devices = devices
        self._rows = [
            (
                device.id,
                label := self._device_label(device),
                search_text(
                    text
                    for text in (
                        label,
                        device.product_name,
                        device.hardware_name,
                        device.manufacturer_name,
                        device.description,
                    )
                    if text
                ),
            )
            for device in devices
        ]

    def _render_all(self, shown: list[tuple[int, str]]) -> None:
        """The checkbox that ticks all rows shown, or none when they all are ticked."""
        ids = {device_id for device_id, _label in shown}
        count = len(ids & self._ticked)
        everything = bool(ids) and count == len(ids)
        mixed = bool(count) and not everything
        if mixed:
            imgui.push_item_flag(imgui.ItemFlags_.mixed_value, True)
        imgui.begin_disabled(not ids)
        changed, _ = checkbox(
            f"{S.TOOLS_SELECT_ALL} ({len(ids)})###assign_all", everything
        )
        imgui.end_disabled()
        if mixed:
            imgui.pop_item_flag()
        if changed:
            self._tick(ids, not everything)

    def _render_list(self, shown: list[tuple[int, str]], width: float) -> None:
        size = imgui.ImVec2(width, min(px(_LIST_HEIGHT), dialog_room()))
        if imgui.begin_child("##assign_list", size):
            if not shown:
                imgui.text_disabled(
                    S.CONFIGURE_NO_DEVICES if self._rows else S.SPACES_ASSIGN_EMPTY
                )
            clipper = imgui.ListClipper()
            clipper.begin(len(shown), checkbox_row_height())
            while clipper.step():
                for row in range(clipper.display_start, clipper.display_end):
                    device_id, label = shown[row]
                    changed, value = checkbox(
                        f"{label}###assign{device_id}", device_id in self._ticked
                    )
                    if changed:
                        self._click(row, value, [i for i, _label in shown])
        imgui.end_child()

    def _click(self, row: int, value: bool, shown: list[int]) -> None:
        """Tick or untick a row; with Shift also those from the one clicked last."""
        ids = {shown[row]}
        if imgui.get_io().key_shift and self._range_start in shown:
            low, high = sorted((shown.index(self._range_start), row))
            ids = set(shown[low : high + 1])
        self._range_start = shown[row]
        self._tick(ids, value)

    def _tick(self, ids: set[int], value: bool) -> None:
        self._ticked = self._ticked | ids if value else self._ticked - ids
