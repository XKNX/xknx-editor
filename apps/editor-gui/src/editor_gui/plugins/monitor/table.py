"""One monitor tab: toolbar, status, filter and the telegram table with multi-selection."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import threading
import time
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from operator import attrgetter
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui import file_dialogs
from editor_gui.os_open import open_path
from editor_gui.plugins.monitor.address_menu import (
    Address,
    ProjectPlaces,
    ShowEntries,
)
from editor_gui.plugins.monitor.missing_note import missing_tooltip
from editor_gui.plugins.monitor.pdf import table_pdf
from editor_gui.plugins.monitor.strings import S
from editor_gui.shortcuts import SHORTCUT
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import radio_button
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.fonts import text_font_files
from editor_gui.widgets.icon_button import ICON_INFO
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import fit_text
from xknxeditor.app.plugins.connection.service import BusmonitorState
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.address_filter import (
    AddressFilter,
    AddressFilters,
    AddressKind,
    frame_address,
)
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    COLUMNS,
    PRINT_COLUMNS,
    PRINT_WEIGHTS,
    Column,
    ProjectIndex,
    raw_reason,
    record_cells,
    sample_text,
    shared_cells,
)
from xknxeditor.app.plugins.monitor.frames import individual_address_text
from xknxeditor.app.plugins.monitor.keys import key_removed, record_without_key
from xknxeditor.app.plugins.monitor.messages import S as M
from xknxeditor.app.plugins.monitor.raw_reason import RawReason
from xknxeditor.app.plugins.monitor.records import LogState, MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml
from xknxeditor.app.word_search import Words, has_words, search_words
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.monitor.service import MonitorService

# FontAwesome 4 glyphs (the icon font the app loads).
ICON_START = ""
ICON_STOP = ""
ICON_CLEAR = ""
ICON_IMPORT = ""
ICON_EXPORT = ""
ICON_PRINT = ""
ICON_REPLAY = ""
ICON_STOP_REPLAY = ""
ICON_COPY = ""
ICON_REMOVE = "\uf00d"

# Seconds of a frame spent filtering a large log before showing what is done.
_FILTER_BUDGET = 0.008
# Narrowest the filter box gets beside the Compact/Extend toggle, at 100 % scaling; else the
# toggle goes below it.
_NARROW_FILTER = 160.0
# Narrowest the value of a telegram gets in the compact set, at 100 % scaling; with less room
# the table scrolls sideways.
_VALUE_MIN_WIDTH = 240.0
# The rows of records that are no telegram, and of telegrams with flags.
_EVENT_COLOR = imgui.ImVec4(0.55, 0.7, 0.95, 1.0)
_FLAGGED_COLOR = imgui.ImVec4(0.95, 0.6, 0.15, 1.0)
# What separates columns and rows in copied text, so a space inside a cell.
_SEPARATORS = str.maketrans("\t\n\r", "   ")
_by_number = attrgetter("number")
_LEFT, _RIGHT = imgui.MouseButton_.left, imgui.MouseButton_.right
_FILE_NAMES = {
    MonitorKind.GROUP: "GroupMonitor",
    MonitorKind.BUS: "BusMonitor",
    MonitorKind.ACTIVITY: "BusActivity",
}
_WRAPPED_COLUMNS = {
    COLUMN_INDEX["source_name"],
    COLUMN_INDEX["destination_name"],
    COLUMN_INDEX["dpt"],
    COLUMN_INDEX["info"],
    COLUMN_INDEX["raw_data"],
    COLUMN_INDEX["building_part"],
    COLUMN_INDEX["building_function"],
}

# The compact column set of each monitor. "Show extended information" reveals every column
# (including date, the full type, the raw hex value and all the optional columns).
_SIMPLE_COLUMNS = {
    kind: frozenset(COLUMN_INDEX[key] for key in keys)
    for kind, keys in (
        (
            MonitorKind.GROUP,
            (
                "time",
                "type_short",
                "source_address",
                "destination_address",
                "destination_name",
                "info",
            ),
        ),
        (
            MonitorKind.BUS,
            (
                "time",
                "type_short",
                "flags",
                "source_address",
                "destination_address",
                "info",
            ),
        ),
        (
            MonitorKind.ACTIVITY,
            (
                "time",
                "service",
                "type_short",
                "source_address",
                "destination_address",
                "info",
            ),
        ),
    )
}


@dataclass
class _Question:
    title: str
    text: str
    on_yes: Callable[[], None]
    opened: bool = False


@dataclass(frozen=True)
class _Place:
    """Where the table is: a telegram, and how many rows below the top edge it is."""

    number: int
    height: float
    # The end is in view, and stays so when telegrams arrive.
    at_end: bool = False


def _cells_key(index: ProjectIndex) -> object:
    """What the cells of a telegram depend on besides the telegram."""
    return index.revision, get_locale(), frames.group_keys_version()


@dataclass(frozen=True)
class _Press:
    """A mouse button pressed on a telegram."""

    record: MonitorRecord
    # It was marked before, so imgui waits with the click until the button is let go.
    marked: bool


@contextmanager
def _out_of_reach(blocked: bool) -> Generator[None]:
    """What is drawn here takes no click of this frame while ``blocked``, and looks the same."""
    imgui.push_item_flag(imgui.ItemFlags_.disabled, blocked)
    try:
        yield
    finally:
        imgui.pop_item_flag()


class TelegramView:
    def __init__(
        self,
        kind: MonitorKind,
        service: MonitorService,
        connection: ConnectionService,
        notify: Callable[[str], None] | None = None,
        places: ProjectPlaces | None = None,
        saved_with_project: Callable[[], bool] | None = None,
        get_current_index: Callable[[], ProjectIndex] | None = None,
    ) -> None:
        """``saved_with_project``: whether the telegrams are kept in a file of the project, which
        is emptied or replaced together with them. ``get_current_index``: for what leaves the
        window (a copy, a printout), as the one it draws can be a few frames behind an edit."""
        self.kind = kind
        self._service = service
        self._connection = connection
        self._notify = notify
        self._places = places
        self._saved_with_project = saved_with_project
        self._channel = service.channel(kind)
        self.filter = ""
        # The rows shown: the log's records that match the filters, oldest first.
        self._source: list[MonitorRecord] = []
        self._view: list[MonitorRecord] = []
        # What is found so far when the same log is filtered anew: the rows shown stay until this
        # is complete. None while the filter adds to the rows shown.
        self._next: list[MonitorRecord] | None = None
        self._pos = 0
        self._view_gen: int = -1
        self._view_filter: Words = ()
        self._view_addresses = AddressFilters()
        self._view_key: object = None
        self._last_rows = 0
        # The place in the table as of the last frame, by its topmost row.
        self._place: _Place | None = None
        self._row_height = 0.0
        self._rows_in_view = 0.0
        # Rows were exchanged: the table goes to this place, as soon as the rows for it are found.
        self._target: _Place | None = None
        # The place every other filter goes back to, so that it outlasts those typed on the way,
        # until the user scrolls or clicks a telegram.
        self._anchor: _Place | None = None
        # The telegram clicked last, also to set a filter with its context menu, and how many
        # rows below the top edge it was in the last frame (None: not in view).
        self._clicked: MonitorRecord | None = None
        self._clicked_height: float | None = None
        # Where the last frame left the table; it is elsewhere once the user has scrolled.
        self._scroll = 0.0
        # The same in rows.
        self._top = 0.0
        # Selected rows by record number, and the row clicked last.
        self.selected: set[int] = set()
        self.focused: MonitorRecord | None = None
        # Counts how often the log was replaced or cleared, as its telegrams are numbered from 1
        # again then: the row a range (Shift) starts from is none of the new rows.
        self._log_count = 0
        self._forget_range_start = False
        # The telegram each mouse button was pressed on. The rest of the click belongs to it (the
        # button let go, a second click), also when the table or its rows have moved since.
        self._pressed: dict[int, _Press] = {}
        # The buttons that go on with such a click in this frame.
        self._going_on: set[int] = set()
        self._last_frame = -1
        self._table_hovered = False
        # The telegram the context menu is of.
        self._menu_record: MonitorRecord | None = None
        self._open_menu = False
        self._show_entries: ShowEntries | None = None
        self._question: _Question | None = None
        self._scope_action: str | None = None
        self._scope_choice = 0
        self._scope_opened = False
        self._save_dialog: file_dialogs.SaveFileDialog | None = None
        self._open_dialog: file_dialogs.OpenFileDialog | None = None
        self._pending_export: list[MonitorRecord] = []
        # The log's state an export of all its telegrams is of; None for an export of a part.
        self._pending_state: LogState | None = None
        self._message: tuple[str, bool] | None = None
        self._replay_reported: tuple[int, bool] | None = None
        self._last_index = ProjectIndex()
        self._get_current_index = get_current_index or (lambda: self._last_index)
        # Columns the user has not hidden, from left to right, as of the last frame.
        self._enabled_columns: list[int] = list(PRINT_COLUMNS)
        # Start in the compact column set; the "Show extended information" toggle next to the
        # filter reveals the full detail table.
        self._extended = False
        # Set by the panel: flips the Compact/Extend bottom-bar layout and the column set together.
        self._toggle_layout: Callable[[], None] | None = None

    @property
    def extended(self) -> bool:
        return self._extended

    @extended.setter
    def extended(self, value: bool) -> None:
        self._extended = value

    def set_layout_toggler(self, toggle: Callable[[], None]) -> None:
        """Wire the Compact/Extend toggle button shown next to the filter."""
        self._toggle_layout = toggle

    # --- view ------------------------------------------------------------

    @property
    def view(self) -> list[MonitorRecord]:
        return self._view

    @property
    def address_filters(self) -> AddressFilters:
        """The group addresses and devices shown or hidden, set with the context menu."""
        return self._channel.address_filters

    @address_filters.setter
    def address_filters(self, value: AddressFilters) -> None:
        self._channel.address_filters = value

    @property
    def filtering(self) -> bool:
        return self._pos < len(self._source)

    def update_view(self, index: ProjectIndex) -> None:
        """Bring the shown rows up to date with the log, filtering in small steps."""
        log = self._channel.log
        key = _cells_key(index)
        words = search_words(self.filter)
        addresses = self.address_filters
        other_filter: bool = (
            words != self._view_filter or addresses != self._view_addresses
        )
        rebuild: bool = (
            other_filter
            or log.generation != self._view_gen
            or (bool(words) and key != self._view_key)
        )
        if not rebuild:
            new = log.since(self._view_gen, len(self._source))
            if new is None:
                rebuild = True
            else:
                self._source.extend(new)
        if rebuild:
            trimmed = log.generation != self._view_gen
            self._view_gen = log.generation
            chosen = self.selected_records()
            last = self._source[-1] if self._source else None
            self._source = log.snapshot()
            same_log = any(record is last for record in reversed(self._source))
            if not same_log:
                self._log_count += 1
                self._forget_range_start = True
                self._pressed.clear()
            self._pos = 0
            if other_filter or not same_log:
                if same_log:
                    self._anchor = self._anchor or self._place_to_keep()
                    self._target = self._anchor
                else:
                    # Its newest telegrams are shown, as after the start of the editor.
                    self._place = self._anchor = self._clicked = None
                    self._clicked_height = None
                    self._target = _Place(0, 0.0, at_end=True)
                self._view = []
                self._next = None
            else:
                self._next = []
                if trimmed:
                    held = {id(record) for record in self._source}
                    self._show([r for r in self._view if id(r) in held])
            self._view_filter = words
            self._view_addresses = addresses
            self._view_key = key
            # By the records, not their numbers: a log that was replaced counts from 1 again, and
            # the selection would go over to other telegrams.
            known = {id(record) for record in self._source} if chosen else set[int]()
            self.selected = {r.number for r in chosen if id(r) in known}
        if not words and not addresses:
            if self._next is not None:
                self._next = None
                self._show(list(self._source))
            else:
                self._view.extend(self._source[self._pos :])
            self._pos = len(self._source)
            return
        deadline = time.perf_counter() + _FILTER_BUDGET
        source = self._source
        found = self._view if self._next is None else self._next
        while self._pos < len(source):
            record = source[self._pos]
            if self._matches(record, words, addresses, index, key):
                found.append(record)
            self._pos += 1
            if self._pos % 256 == 0 and time.perf_counter() > deadline:
                break
        if self._next is not None and not self.filtering:
            self._next = None
            self._show(found)

    def _show(self, rows: list[MonitorRecord]) -> None:
        """Exchange the rows shown for others of the same log, staying at the same place."""
        self._view = rows
        self._target = self._target or self._place

    def _place_to_keep(self) -> _Place | None:
        """The place another filter leaves the table at: that of the telegram clicked last while
        it is in view or still marked, else that of the topmost row; the end only as long as
        telegrams arrive there."""
        clicked = self._clicked
        if clicked is not None:
            if self._clicked_height is not None:
                return _Place(clicked.number, self._clicked_height)
            if clicked.number in self.selected:
                return _Place(clicked.number, self._middle)
        place = self._place
        if place is not None and place.at_end and not self._recording:
            return replace(place, at_end=False)
        return place

    @property
    def _middle(self) -> float:
        return max((self._rows_in_view - 1.0) / 2, 0.0)

    @property
    def _recording(self) -> bool:
        if self.kind is MonitorKind.BUS:
            return self._connection.busmonitor_state is BusmonitorState.RUNNING
        return self._channel.session

    def _keep_clicked(self, record: MonitorRecord) -> None:
        """Stay at the telegram whose context menu sets a filter."""
        source = self._source
        i = bisect_left(source, record.number, key=_by_number)
        # Not when another log was loaded while the menu was open; one dropped since counts.
        if i == len(source) or (source[i] is not record and i > 0):
            return
        self._clicked = record
        self._clicked_height = self._height_in_view(record)
        height = self._clicked_height
        self._anchor = _Place(record.number, self._middle if height is None else height)

    def _height_in_view(self, record: MonitorRecord) -> float | None:
        """How many rows ``record`` is below the top edge; None when it is not in view."""
        i = bisect_left(self._view, record.number, key=_by_number)
        if i == len(self._view) or self._view[i] is not record or not self._row_height:
            return None
        height = i - self._top
        return height if -1.0 < height < self._rows_in_view else None

    @staticmethod
    def _matches(
        record: MonitorRecord,
        words: Words,
        addresses: AddressFilters,
        index: ProjectIndex,
        key: object,
    ) -> bool:
        if addresses and not addresses.passes(
            record.frame if record.is_telegram else None
        ):
            return False
        if not words:
            return True
        record_cells(record, index, key)
        return has_words(words, record.haystack)

    def selected_records(self) -> list[MonitorRecord]:
        return [record for record in self._source if record.number in self.selected]

    # --- render ----------------------------------------------------------

    def render(
        self, index: ProjectIndex, command_bar: Callable[[], None] | None
    ) -> None:
        self._last_index = index
        self.update_view(index)
        self._follow_clicks()
        self._render_toolbar()
        self._render_status()
        # A higher bar can put any of this under the mouse between the two clicks of a double click.
        with _out_of_reach(bool(self._going_on)):
            if command_bar is not None:
                command_bar()
            self._render_filter_row()
            self._render_address_filters(index)
            self._render_table(index)
        self._finish_clicks()
        self._render_menu(index)
        self._handle_copy_shortcut()
        self._render_question()
        self._render_scope()
        self._poll_dialogs()

    def _follow_clicks(self) -> None:
        """Tell the clicks that go on in this frame from the new ones."""
        frame = imgui.get_frame_count()
        if frame != self._last_frame + 1:
            self._pressed.clear()  # not shown meanwhile, so clicks may have been missed
        self._last_frame = frame
        self._going_on = set()
        for button in (_LEFT, _RIGHT):
            if imgui.get_mouse_clicked_count(button) == 1:
                self._pressed.pop(button, None)
            elif button in self._pressed and (
                imgui.is_mouse_clicked(button)
                or (button == _RIGHT and imgui.is_mouse_released(button))
            ):
                self._going_on.add(button)

    def _note_press(self, record: MonitorRecord, marked: bool) -> None:
        """Remember the button pressed on the row just drawn."""
        for button in (_LEFT, _RIGHT):
            if (
                imgui.is_mouse_clicked(button)
                # As imgui's own context menus: also with a menu open.
                and imgui.is_item_hovered(
                    imgui.HoveredFlags_.allow_when_blocked_by_popup
                )
            ):
                self._pressed[button] = _Press(record, marked)
                if button == _RIGHT:
                    # Also one of several marked rows, which imgui leaves as they are.
                    self._focus(record)

    def _focus(self, record: MonitorRecord) -> None:
        self.focused = self._clicked = record
        self._anchor = self._target = None

    def _finish_clicks(self) -> None:
        """What the button let go or a second click does, for the telegram pressed first."""
        press = self._pressed.get(_LEFT)
        if press is not None:
            io = imgui.get_io()
            number = press.record.number
            if _LEFT in self._going_on:
                if not (io.key_ctrl or io.key_shift):
                    self.selected = {number}
                    self._focus(press.record)
                if imgui.is_mouse_double_clicked(_LEFT):
                    self._show_sender(press.record)
            elif (
                # imgui takes this click only while the row is still under the mouse.
                press.marked
                and not io.key_shift
                and imgui.is_mouse_released(_LEFT)
                and not internal.is_mouse_drag_past_threshold(_LEFT)
            ):
                self.selected = self.selected - {number} if io.key_ctrl else {number}
                self._focus(press.record)
        press = self._pressed.get(_RIGHT)
        if (
            press is not None
            and imgui.is_mouse_released(_RIGHT)
            and self._offered_filters(press.record)
            and (
                self._table_hovered or not internal.is_mouse_drag_past_threshold(_RIGHT)
            )
        ):
            self._menu_record = press.record
            self._open_menu = True

    def _show_sender(self, record: MonitorRecord) -> None:
        frame = record.frame if record.is_telegram else None
        if (
            self._places is not None
            and frame is not None
            and frame.is_data
            and frame.source is not None
        ):
            self._places.show(Address(AddressKind.DEVICE, frame.source))

    def _render_filter_row(self) -> None:
        """The filter box, with the Compact/Extend toggle to the right of it."""
        toggle = self._toggle_layout
        reserve = 0.0
        label = ""
        if toggle is not None:
            label = (
                S.MONITOR_HIDE_EXTENDED if self._extended else S.MONITOR_SHOW_EXTENDED
            )
            reserve = (
                imgui.calc_text_size(label).x
                + imgui.get_style().frame_padding.x * 2.0
                + px(4.0)
            )
        # Too narrow for both in one line (a phone): the toggle goes below the filter.
        below = imgui.get_content_region_avail().x - reserve < px(_NARROW_FILTER)
        self.filter = filter_box(
            f"##mon_filter_{self.kind.value}",
            S.MONITOR_FILTER_HINT,
            self.filter,
            0.0 if below else reserve,
        )
        if toggle is not None:
            if not below:
                imgui.same_line(0.0, px(4.0))
            if imgui.button(f"{label}###mon_extend_toggle"):
                toggle()

    def _render_address_filters(self, index: ProjectIndex) -> None:
        """The address filters that are set, each a button that removes it, and one for all; they
        go on in the next line where the panel is narrow."""
        filters = self.address_filters
        if not filters:
            return
        padding = imgui.get_style().frame_padding.x * 2
        for i, entry in enumerate(filters):
            text = S.FILTER_HIDDEN if entry.hide else S.FILTER_ONLY
            address, name = self._address_and_name(entry, index)
            full = text.format(address=f"{address} {name}".rstrip())
            if i:
                # A name longer than the line is shortened there.
                same_line_if_fits(text_width(f"{ICON_REMOVE} {full}") + padding)
            room = imgui.get_content_region_avail().x - padding
            shown = fit_text(f"{ICON_REMOVE} {full}", room)
            # A name may have "##", which would end the text of a button.
            if imgui.button(f"{shown.replace('##', '# #')}##{self._filter_id(entry)}"):
                self.address_filters = self.address_filters.removing(entry)
            imgui.set_item_tooltip(f"{full}\n{S.FILTER_REMOVE_HINT}")
        label = f"{S.FILTER_REMOVE_ALL}##mon_addresses_{self.kind.value}"
        same_line_if_fits(button_width(label))
        if imgui.button(label):
            self.address_filters = AddressFilters()

    def _filter_id(self, entry: AddressFilter) -> str:
        action = "hide" if entry.hide else "only"
        return f"mon_{action}_{entry.kind.value}_{entry.address}_{self.kind.value}"

    @staticmethod
    def _address_and_name(entry: AddressFilter, index: ProjectIndex) -> tuple[str, str]:
        """The address as the table shows it, and its name in the project ("" without one)."""
        if entry.kind is AddressKind.DEVICE:
            device = index.devices.get(entry.address)
            return individual_address_text(entry.address), device.name if device else ""
        group = index.group_addresses.get(entry.address)
        return index.group_address_text(entry.address), group.name if group else ""

    def _render_menu(self, index: ProjectIndex) -> None:
        """The context menu of a telegram. It is no part of its row, so it stays open when new
        telegrams move the row out of view."""
        popup = f"##mon_menu_{self.kind.value}"
        if self._open_menu:
            self._open_menu = False
            imgui.open_popup(popup)
            if self._places is not None and self._menu_record is not None:
                self._show_entries = ShowEntries(
                    self._places, self._addresses(self._menu_record)
                )
        if self._menu_record is None or not imgui.begin_popup(popup):
            self._menu_record = self._show_entries = None
            return
        if self._show_entries is not None:
            self._show_entries.render(index)
            imgui.separator()
        for entry in self._offered_filters(self._menu_record):
            text = {
                (AddressKind.GROUP_ADDRESS, False): S.FILTER_ONLY_GROUP_ADDRESS,
                (AddressKind.DEVICE, False): S.FILTER_ONLY_DEVICE,
                (AddressKind.GROUP_ADDRESS, True): S.FILTER_HIDE_GROUP_ADDRESS,
                (AddressKind.DEVICE, True): S.FILTER_HIDE_DEVICE,
            }[entry.kind, entry.hide]
            address, _ = self._address_and_name(entry, index)
            is_set = entry in self.address_filters
            if imgui.menu_item(
                f"{text.format(address=address)}##{self._filter_id(entry)}",
                "",
                is_set,
                not is_set,
            )[0]:
                self.address_filters = self.address_filters.adding(entry)
                self._keep_clicked(self._menu_record)
        imgui.end_popup()

    @staticmethod
    def _addresses(record: MonitorRecord) -> list[Address]:
        """What the menu can show in the project: the group address of ``record``, its sender, and
        the device it was sent to."""
        frame = record.frame if record.is_telegram else None
        addresses = [
            Address(kind, raw)
            for kind in AddressKind
            if (raw := frame_address(frame, kind)) is not None
        ]
        if frame is not None and not frame.group and frame.destination is not None:
            addresses.append(Address(AddressKind.DEVICE, frame.destination))
        return addresses

    @staticmethod
    def _offered_filters(record: MonitorRecord) -> list[AddressFilter]:
        """The filters by the addresses ``record`` has; none for a row that is no telegram."""
        frame = record.frame if record.is_telegram else None
        return [
            AddressFilter(kind, address, hide)
            for hide in (False, True)
            for kind in AddressKind
            if (address := frame_address(frame, kind)) is not None
        ]

    def _icon_button(self, icon: str, name: str, hint: str, enabled: bool) -> bool:
        label = f"{icon}##{name}_{self.kind.value}"
        # The toolbar goes on in the next line where the panel is narrow.
        if self._toolbar_items:
            same_line_if_fits(button_width(label))
        self._toolbar_items += 1
        imgui.begin_disabled(not enabled)
        clicked = imgui.button(label)
        imgui.end_disabled()
        imgui.set_item_tooltip(f"{name}\n{hint}" if hint else name)
        return clicked and enabled

    def _toolbar_text(self, text: str, color: imgui.ImVec4 | None = None) -> None:
        """A note in the toolbar row, in the next line where it no longer fits."""
        if self._toolbar_items:
            same_line_if_fits(text_width(text))
        self._toolbar_items += 1
        if color is None:
            imgui.text_disabled(text)
        else:
            imgui.text_colored(color, text)

    def _render_toolbar(self) -> None:
        self._toolbar_items = 0
        channel = self._channel
        has_records = len(channel.log) > 0
        busmon = self._connection.busmonitor_state
        idle_dialogs = self._save_dialog is None and self._open_dialog is None
        if self.kind is MonitorKind.BUS:
            can_start = (
                busmon is BusmonitorState.OFF
                and not self._service.replaying
                # Its start closes the connection the operation runs on.
                and self._connection.busmonitor_operation() is None
            )
            can_stop = busmon is BusmonitorState.RUNNING
            start_hint, stop_hint = S.TOOL_START_BUS_HINT, S.TOOL_STOP_BUS_HINT
        else:
            can_start = not channel.recording
            can_stop = channel.recording
            start_hint = (
                S.TOOL_START_GROUP_HINT
                if self.kind is MonitorKind.GROUP
                else S.TOOL_START_ACTIVITY_HINT
            )
            stop_hint = S.TOOL_STOP_HINT
        if self._icon_button(ICON_START, S.TOOL_START, start_hint, can_start):
            self._start()
        if self._icon_button(ICON_STOP, S.TOOL_STOP, stop_hint, can_stop):
            self._service.stop(self.kind)
        if self._icon_button(
            ICON_CLEAR, S.MONITOR_CLEAR, S.TOOL_CLEAR_HINT, has_records
        ):
            self._ask_clear()
        busy = busmon in (BusmonitorState.STARTING, BusmonitorState.STOPPING)
        if self._icon_button(
            ICON_IMPORT, S.TOOL_IMPORT, S.TOOL_IMPORT_HINT, idle_dialogs and not busy
        ):
            self._ask_import()
        if self._icon_button(
            ICON_EXPORT, S.TOOL_EXPORT, S.TOOL_EXPORT_HINT, has_records and idle_dialogs
        ):
            self._open_scope("export")
        if self._icon_button(ICON_PRINT, S.TOOL_PRINT, S.TOOL_PRINT_HINT, has_records):
            self._open_scope("print")
        if self._icon_button(
            ICON_COPY,
            S.TOOL_COPY,
            S.TOOL_COPY_HINT.format(shortcut=SHORTCUT.COPY),
            bool(self._view),
        ):
            self._copy()
        if self.kind is MonitorKind.GROUP:
            replaying = self._service.replaying
            # nothing is replayed through local device access: its reason as the hint
            local = self._service.local_device_reason()
            can_replay = (
                not replaying
                and not local
                and self._service.is_connected()
                and has_records
            )
            if self._icon_button(
                ICON_REPLAY, S.TOOL_REPLAY, local or S.TOOL_REPLAY_HINT, can_replay
            ):
                self._replay()
            if self._icon_button(
                ICON_STOP_REPLAY, S.TOOL_STOP_REPLAY, S.TOOL_STOP_REPLAY_HINT, replaying
            ):
                self._service.stop_replay()
            self._report_replay()
        # The bus load and the telegram count only while recording; otherwise just the state.
        if self._render_state():
            load = S.MONITOR_BUS_LOAD.format(rate=f"{self._service.bus_load():.1f}")
            count = len(self._view)
            text = S.MONITOR_TELEGRAM_COUNT(count).format(count=count)
            # One text, so the two stay together.
            self._toolbar_text(f"{load}, {text}")
        if self.filtering:
            done = self._pos * 100 // max(len(self._source), 1)
            self._toolbar_text(f"({done}%)")
        self._render_missing()

    def _render_missing(self) -> None:
        """An icon in the toolbar row while the oldest entries are missing because of the limit;
        its tooltip says how many, and from when on there are all."""
        missing = self._service.missing(self.kind)
        if missing.complete_from is None:
            return
        self._toolbar_text(ICON_INFO, status_color("info"))
        missing_tooltip(missing)

    def _render_state(self) -> bool:
        """The recording state in the toolbar row; returns whether the monitor records."""
        recording = False
        if self.kind is MonitorKind.BUS:
            state = self._connection.busmonitor_state
            if state is BusmonitorState.STARTING:
                self._toolbar_text(S.STATUS_BUSMON_STARTING, status_color("warning"))
            elif state is BusmonitorState.STOPPING:
                self._toolbar_text(S.STATUS_BUSMON_STOPPING, status_color("warning"))
            elif state is BusmonitorState.RUNNING:
                recording = self._render_recording()
            elif not self._service.is_connected():
                self._toolbar_text(S.MONITOR_DISCONNECTED)
            else:
                self._toolbar_text(S.STATUS_STOPPED)
        elif self._channel.session:
            recording = self._render_recording()
        elif not self._service.is_connected():
            self._toolbar_text(S.MONITOR_DISCONNECTED)
        else:
            self._toolbar_text(S.STATUS_STOPPED)
        if self._service.replaying and self.kind is MonitorKind.GROUP:
            progress = self._service.replay_progress()
            if progress is not None:
                self._toolbar_text(
                    S.STATUS_REPLAYING.format(done=progress[0], total=progress[1]),
                    status_color("warning"),
                )
        return recording

    def _render_recording(self) -> bool:
        """The state of a running recording; False while its connection is lost: it goes on once
        that is back, but no telegram arrives until then."""
        if self._connection.interrupted:
            self._toolbar_text(M.INFO_LOST, status_color("error"))
            return False
        self._toolbar_text(S.STATUS_RECORDING, status_color("success"))
        return True

    def _render_status(self) -> None:
        """Notes below the toolbar: the bus monitor mode, its errors and other messages."""
        if self.kind is MonitorKind.BUS:
            state = self._connection.busmonitor_state
            if state is BusmonitorState.RUNNING:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(status_color("warning"), S.STATUS_BUSMON_RUNNING)
                imgui.pop_text_wrap_pos()
            elif (
                state is BusmonitorState.OFF
                and (operation := self._connection.busmonitor_operation()) is not None
            ):
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(S.BUSMON_OPERATION.format(operation=operation))
                imgui.pop_text_wrap_pos()
            elif state is BusmonitorState.OFF and self._connection.busmonitor_error:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(status_color("error"), self._busmon_error_text())
                imgui.pop_text_wrap_pos()
                detail = self._connection.busmonitor_error_detail
                if detail and imgui.is_item_hovered():
                    imgui.set_tooltip(detail)
        if self._message is not None:
            text, error = self._message
            imgui.push_text_wrap_pos(0.0)
            if error:
                imgui.text_colored(status_color("error"), text)
            else:
                imgui.text_disabled(text)
            imgui.pop_text_wrap_pos()

    def _busmon_error_text(self) -> str:
        error = self._connection.busmonitor_error
        if error == "routing":
            return S.BUSMON_UNSUPPORTED_CONNECTION
        if error == "no_address":
            return S.BUSMON_NO_ADDRESS
        if error == "local_device":
            from xknxeditor.app.plugins.connection.messages import (
                S as connection_strings,
            )

            local = self._connection.local_device
            return connection_strings.LOCAL_DEVICE_NO_BUS_MONITOR.format(
                local=(local.address if local is not None else None)
                or connection_strings.LOCAL_DEVICE_ADDRESS_UNKNOWN
            )
        if error == "secured":
            return S.BUSMON_NOT_SECURED
        text = {
            "unsupported": S.BUSMON_UNSUPPORTED,
            "busy": S.BUSMON_BUSY,
        }.get(error or "", S.BUSMON_FAILED)
        # It is opened again after the bus monitor failed, which can fail too.
        return f"{text} {S.BUSMON_RESTORED}" if self._service.is_connected() else text

    # --- table -----------------------------------------------------------

    @staticmethod
    def _column_width(column: Column) -> float:
        """The width of a fixed column: its own, or as wide as the regional formats make the
        time and date."""
        width = px(column.width)
        sample = sample_text(column.key)
        if sample:
            padding = imgui.get_style().cell_padding.x * 2
            width = max(width, imgui.calc_text_size(sample).x + padding)
        return width

    def _index_near(self, number: int) -> int:
        """The shown row of the telegram ``number``, else of the nearest one."""
        rows = self._view
        i = bisect_left(rows, number, key=_by_number)
        if i == len(rows) or (
            i > 0 and number - rows[i - 1].number < rows[i].number - number
        ):
            i -= 1
        return max(i, 0)

    def _target_scroll(self, target: _Place) -> float:
        """Where to scroll for ``target``, with the rows found so far."""
        rows = self._view
        last = max(len(rows) - self._rows_in_view, 0.0)
        if target.at_end:
            return last * self._row_height
        if self._growing and (not rows or rows[-1].number < target.number):
            return 0.0  # its row, or the nearest one, is still to come
        # Fewer rows may fit than before, as the filters set are shown above the table.
        height = min(target.height, max(self._rows_in_view - 1.0, 0.0))
        top = max(self._index_near(target.number) - height, 0.0)
        return min(top, last) * self._row_height

    @property
    def _growing(self) -> bool:
        """The rows found by another filter are still being added to those shown."""
        return self._next is None and self.filtering

    def _render_table(self, index: ProjectIndex) -> None:
        if internal.get_current_window().skip_items:
            return  # nothing is drawn, and the scroll position would go to another window
        extended = self._extended
        flags = (
            imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.hideable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.sizing_fixed_fit
        )
        # Separate table id per mode so simple/extended keep their own column layout and switching
        # resets cleanly to the mode's defaults. Column settings are stored by index, so the id
        # changes whenever columns are inserted.
        table_id = f"##monitor_{self.kind.value}_{'full' if extended else 'simple'}"
        # Extended scrolls sideways through its many columns; in the compact set the value takes
        # the rest of the width, so the columns end at the panel's edge.
        if extended:
            flags |= imgui.TableFlags_.scroll_x
        widths = [self._column_width(column) for column in COLUMNS]
        # In the compact set the value takes the rest of the width, at least this much; with less
        # room the table scrolls sideways through the columns shown on the frame before.
        needed = (
            0.0
            if extended
            else columns_width(
                [
                    px(_VALUE_MIN_WIDTH) if COLUMNS[i].key == "info" else widths[i]
                    for i in self._enabled_columns
                    if i < len(COLUMNS)
                ]
            )
        )
        if self._target is not None:
            scroll = self._target_scroll(self._target)
            # Only when it is elsewhere, as this would undo what the user scrolls meanwhile.
            if abs(scroll - self._scroll) > 1.0:
                imgui.set_next_window_scroll(imgui.ImVec2(-1.0, scroll))
                self._scroll = scroll
        if not begin_data_table(table_id, len(COLUMNS), flags, needed_width=needed):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        for i, column in enumerate(COLUMNS):
            column_flags = (
                imgui.TableColumnFlags_.width_stretch
                if not extended and column.key == "info"
                else imgui.TableColumnFlags_.width_fixed
            )
            # Extended shows every column; compact shows only the simple set.
            hide = not extended and i not in _SIMPLE_COLUMNS[self.kind]
            if hide:
                column_flags |= imgui.TableColumnFlags_.default_hide
            width = (
                1.0
                if column_flags & imgui.TableColumnFlags_.width_stretch
                else widths[i]
            )
            imgui.table_setup_column(column.label, column_flags, width)
        data_table_headers()
        current = internal.get_current_table()
        # In the order the user moved them to.
        self._enabled_columns = sorted(
            (
                column
                for column in range(len(COLUMNS))
                if imgui.table_get_column_flags(column)
                & imgui.TableColumnFlags_.is_enabled
            ),
            key=lambda column: internal.table_get_cell_bg_rect(current, column).min.x,
        )
        scroll = imgui.get_scroll_y()
        scroll_max = imgui.get_scroll_max_y()
        # imgui goes only as far as the rows of the last frame went.
        scrolled = abs(scroll - min(self._scroll, scroll_max)) > 2.0
        # A table that was at its end is so still when it got lower, as with a higher bar above it.
        place = self._place
        was_at_end = place is not None and place.at_end and self._target is None
        at_bottom = scroll >= scroll_max - 2.0 or (was_at_end and not scrolled)
        if scrolled:
            self._anchor = self._target = None  # the user scrolled
        self._scroll = scroll
        key = _cells_key(index)
        rows = self._view
        ms_flags = (
            imgui.MultiSelectFlags_.clear_on_escape
            | imgui.MultiSelectFlags_.box_select1d
        )
        ms_io = imgui.begin_multi_select(ms_flags, len(self.selected), len(rows))
        if self._forget_range_start:
            self._forget_range_start = False
            ms_io.range_src_reset = True
        self._apply_requests(ms_io)
        clipper = imgui.ListClipper()
        clipper.begin(len(rows))
        if ms_io.range_src_item != -1:
            start = bisect_left(rows, int(ms_io.range_src_item), key=_by_number)
            if start < len(rows):
                clipper.include_item_by_index(start)
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_row(rows[i], record_cells(rows[i], index, key))
        ms_io = imgui.end_multi_select()
        self._apply_requests(ms_io)
        if clipper.items_height > 0.0:
            self._row_height = clipper.items_height
            # The rows begin below the header, which stays when they are scrolled.
            top_edge = clipper.start_pos_y + scroll
            bottom_edge = internal.get_current_window().inner_rect.max.y
            self._rows_in_view = max(bottom_edge - top_edge, 0.0) / self._row_height
        self._top = scroll / self._row_height if self._row_height else 0.0
        target = self._target
        if target is None:
            self._note_place(at_bottom)
            if at_bottom and (len(rows) > self._last_rows or scroll < scroll_max - 2.0):
                self._scroll_to_end()
        elif target.at_end:
            self._target = None
            self._scroll_to_end()
        else:
            goal = self._target_scroll(target)
            at_limit = len(rows) == self._last_rows and scroll >= scroll_max - 1.0
            if abs(goal - scroll) > 1.0 and not (at_limit and goal > scroll):
                # As far as the rows of the last frame went; the rest once imgui knows the new.
                imgui.set_scroll_y(goal)
                self._scroll = goal
            elif not self._growing:
                self._target = None
                self._note_place(at_bottom)
        self._last_rows = len(rows)
        self._table_hovered = imgui.is_window_hovered(
            imgui.HoveredFlags_.allow_when_blocked_by_popup
        )
        imgui.end_table()

    def _scroll_to_end(self) -> None:
        imgui.set_scroll_here_y(1.0)
        self._scroll = float("inf")  # as far as it goes

    def _note_place(self, at_bottom: bool) -> None:
        rows = self._view
        self._place = None
        if rows and self._row_height:
            first = min(int(self._top), len(rows) - 1)
            self._place = _Place(rows[first].number, first - self._top, at_bottom)
        clicked = self._clicked
        self._clicked_height = clicked and self._height_in_view(clicked)

    def _render_row(self, record: MonitorRecord, cells: tuple[str, ...]) -> None:
        imgui.table_next_row()
        # In a column that is shown: in a hidden one, such as the number in the compact set, imgui
        # leaves the row out, and no click reaches it.
        first = self._enabled_columns[0] if self._enabled_columns else 0
        imgui.table_set_column_index(first)
        # Not its index, which changes when old telegrams drop out or the filter changes.
        imgui.set_next_item_selection_user_data(record.number)
        selected = record.number in self.selected
        # A click that goes on reaches no other row than the one it began on.
        others = any(self._pressed[b].record is not record for b in self._going_on)
        with _out_of_reach(others):
            clicked = row_selectable(
                f"##row{self._log_count}_{record.number}",
                selected,
                imgui.SelectableFlags_.span_all_columns
                | imgui.SelectableFlags_.allow_overlap,
            )[0]
        if clicked:
            self._focus(record)
        self._note_press(record, selected)
        color: imgui.ImVec4 | None = None
        if not record.is_telegram:
            color = _EVENT_COLOR
        elif cells[COLUMN_INDEX["flags"]]:
            color = _FLAGGED_COLOR
        imgui.same_line(0.0, 0.0)
        # The first one goes on after the selectable, before another column is begun.
        for column in sorted(range(len(COLUMNS)), key=lambda c: c != first):
            if not imgui.table_set_column_index(column):
                continue
            text = cells[column]
            if not text:
                continue
            width = imgui.get_content_region_avail().x
            if (
                column == COLUMN_INDEX["info"]
                and record.raw_reason is RawReason.WRONG_LENGTH
            ):
                # The other reasons are no fault of the telegram.
                imgui.text_colored(status_color("warning"), text)
            elif color is not None and column != COLUMN_INDEX["number"]:
                imgui.text_colored(color, text)
            else:
                imgui.text_unformatted(text)
            if (
                column in _WRAPPED_COLUMNS
                and imgui.is_item_hovered()
                and imgui.calc_text_size(text).x > width
            ):
                imgui.set_tooltip(text)

    def _apply_requests(self, ms_io: imgui.MultiSelectIO) -> None:
        rows = self._view
        for request in ms_io.requests:
            if request.type == imgui.SelectionRequestType.set_all:
                if request.selected:
                    self.selected = {record.number for record in rows}
                else:
                    self.selected = set()
            elif request.type == imgui.SelectionRequestType.set_range:
                # Record numbers; imgui does not know their order when the row the range starts
                # from is not shown any more in the frame of the click.
                first, last = sorted(
                    (int(request.range_first_item), int(request.range_last_item))
                )
                numbers = {
                    record.number
                    for record in rows[
                        bisect_left(rows, first, key=_by_number) : bisect_right(
                            rows, last, key=_by_number
                        )
                    ]
                }
                if request.selected:
                    self.selected |= numbers
                else:
                    self.selected -= numbers

    # --- actions ---------------------------------------------------------

    def _handle_copy_shortcut(self) -> None:
        """Ctrl+C (Cmd+C) copies the rows while the monitor has focus and no text field does."""
        io = imgui.get_io()
        if (
            imgui.is_window_focused(imgui.FocusedFlags_.root_and_child_windows)
            and not io.want_text_input
            and (io.key_ctrl or io.key_super)
            and imgui.is_key_pressed(imgui.Key.c)
        ):
            self._copy()

    def _copy(self) -> None:
        """Copy the selected rows, also hidden ones (all shown rows if none is selected), as
        tab-separated text."""
        imgui.set_clipboard_text(self.copy_text())

    def copy_text(self) -> str:
        """The selected rows, also those a filter hides (all shown rows if none is selected), with
        a header line, one row per line, the shown columns separated by tabs."""
        records = self.selected_records() or self._view
        columns = self._enabled_columns
        index = self._get_current_index()
        key = _cells_key(index)
        lines = ["\t".join(COLUMNS[column].label for column in columns)]
        for record in records:
            cells = (
                record_cells(record, index, key)
                if record_without_key(record) is record
                else shared_cells(record, index)
            )
            lines.append(
                "\t".join(
                    cells[column].replace("\r\n", " ").translate(_SEPARATORS)
                    for column in columns
                )
            )
        return "\n".join(lines)

    def _start(self) -> None:
        if self.kind is not MonitorKind.BUS:
            self._service.start(self.kind)
            return
        if not self._connection.busmonitor_supported():
            self._connection.busmonitor_error = (
                self._connection.busmonitor_unsupported_error()
            )
            return
        self._question = _Question(
            S.BUSMON_CONFIRM_TITLE,
            S.BUSMON_CONFIRM_TEXT,
            lambda: self._service.start(MonitorKind.BUS),
        )

    def _loses_saved(self) -> bool:
        """Whether telegrams saved with the project go when the log is emptied or replaced."""
        return (
            self._saved_with_project is not None
            and self._saved_with_project()
            and any(record.is_telegram for record in self._channel.log.snapshot())
        )

    def _ask_clear(self) -> None:
        if self._loses_saved():
            self._question = _Question(
                S.MONITOR_CLEAR, S.QUESTION_CLEAR_SAVED, self._clear
            )
        elif self._channel.log.has_unsaved:
            self._question = _Question(
                S.QUESTION_TITLE, S.QUESTION_CLEAR_UNSAVED, self._clear
            )
        else:
            self._clear()

    def _clear(self) -> None:
        self._service.clear_log(self.kind)
        self.selected = set()
        self.focused = None
        self._message = None

    def _ask_import(self) -> None:
        if self._loses_saved():
            self._question = _Question(
                S.TOOL_IMPORT, S.QUESTION_IMPORT_SAVED, self._open_import
            )
        elif self._channel.log.has_unsaved:
            self._question = _Question(
                S.QUESTION_TITLE, S.QUESTION_IMPORT_UNSAVED, self._open_import
            )
        elif self._channel.session or self._channel.recording:
            self._question = _Question(
                S.TOOL_IMPORT, S.QUESTION_IMPORT, self._open_import
            )
        else:
            self._open_import()

    def _open_import(self) -> None:
        self._open_dialog = file_dialogs.open_file(
            S.TOOL_IMPORT, "", [S.FILE_FILTER, "*.xml", S.FILE_ALL, "*"]
        )

    def _open_scope(self, action: str) -> None:
        self._scope_action = action
        self._scope_choice = 0
        self._scope_opened = False

    def _scope_records(self) -> tuple[list[MonitorRecord], LogState | None]:
        """The chosen records, and the state of the log when they are all it holds."""
        if self._scope_choice == 1:
            return self.selected_records(), None
        if self._scope_choice == 2:
            return list(self._view), None
        return self._channel.log.snapshot_state()

    def _export(self, records: list[MonitorRecord], state: LogState | None) -> None:
        self._pending_export = records
        self._pending_state = state
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self._save_dialog = file_dialogs.save_file(
            S.TOOL_EXPORT,
            f"{_FILE_NAMES[self.kind]}-{stamp}.xml",
            [S.FILE_FILTER, "*.xml", S.FILE_ALL, "*"],
        )

    def _print(self, records: list[MonitorRecord], index: ProjectIndex) -> None:
        headers = [COLUMNS[i].label for i in PRINT_COLUMNS]
        title = {
            MonitorKind.GROUP: S.MONITOR_TAB_GROUP,
            MonitorKind.BUS: S.MONITOR_TAB_BUS,
            MonitorKind.ACTIVITY: S.MONITOR_TAB_ACTIVITY,
        }[self.kind]
        page_text = S.PRINT_PAGE
        fonts = text_font_files()
        self._message = None

        def tell_missing(_characters: set[str]) -> None:
            self._message = (S.PRINT_CHARACTERS_MISSING, True)

        def work() -> None:
            try:
                rows = [
                    [cells[i] for i in PRINT_COLUMNS]
                    for cells in (shared_cells(record, index) for record in records)
                ]
                # Else the reason, which stands behind the octets, would be cut off.
                wrapped = {
                    row
                    for row, record in enumerate(records)
                    if raw_reason(record, index) is not None
                }
                data = table_pdf(
                    headers,
                    rows,
                    PRINT_WEIGHTS,
                    page_label=lambda page: page_text.format(page=page),
                    title=title,
                    wrapped=wrapped,
                    fonts=fonts,
                    on_missing=tell_missing,
                )
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                # A folder only the user can read (mode 0700). It stays until the editor ends, as
                # the program or the browser showing the file may read it again.
                folder = tempfile.mkdtemp(prefix="xknx-print-")
                atexit.register(shutil.rmtree, folder, ignore_errors=True)
                path = Path(folder) / (
                    f"xknx-editor-{_FILE_NAMES[self.kind]}-{stamp}-{os.getpid()}.pdf"
                )
                path.write_bytes(data)
                open_path(str(path))
            except Exception as err:
                self._message = (S.PRINT_FAILED.format(error=err), True)

        threading.Thread(target=work, name="Monitor-Print", daemon=True).start()

    def _replay(self) -> None:
        records = self.selected_records() or self._channel.log.snapshot()
        # Before the start: a short replay can have ended when it returns.
        self._replay_reported = self._service.replay_result
        plan = self._service.start_replay(records)
        messages: list[str] = []
        if plan.skipped_secure:
            messages.append(
                S.REPLAY_SECURE_SKIPPED(plan.skipped_secure).format(
                    count=plan.skipped_secure
                )
            )
        # Why it was refused is told already.
        if not (plan.items or plan.blocked or plan.refused):
            messages.append(S.REPLAY_NOTHING)
        self._message = (". ".join(messages), True) if messages else None
        if plan.skipped_secure and self._notify is not None:
            self._notify(
                S.REPLAY_SECURE_SKIPPED(plan.skipped_secure).format(
                    count=plan.skipped_secure
                )
            )

    def _report_replay(self) -> None:
        result = self._service.replay_result
        if result is None or result is self._replay_reported:
            return
        self._replay_reported = result
        sent, cancelled = result
        text = (S.REPLAY_CANCELLED if cancelled else S.REPLAY_FINISHED)(sent).format(
            count=sent
        )
        self._message = (text, False)

    # --- dialogs ---------------------------------------------------------

    def _render_question(self) -> None:
        question = self._question
        if question is None:
            return
        popup = f"{question.title}###mon_question_{self.kind.value}"
        if not question.opened:
            imgui.open_popup(popup)
            question.opened = True
        if not begin_dialog(popup, width=QUESTION_WIDTH):
            self._question = None
            return
        imgui.push_text_wrap_pos(0.0)
        imgui.text_unformatted(question.text)
        imgui.pop_text_wrap_pos()
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO)
        yes = clicked == 0
        no = clicked == 1
        if yes or no:
            self._question = None
            imgui.close_current_popup()
            if yes:
                question.on_yes()
        end_dialog()

    def _render_scope(self) -> None:
        action = self._scope_action
        if action is None:
            return
        title = S.SCOPE_EXPORT_TITLE if action == "export" else S.SCOPE_PRINT_TITLE
        popup = f"{title}###mon_scope_{self.kind.value}"
        if not self._scope_opened:
            imgui.open_popup(popup)
            self._scope_opened = True
        if not begin_dialog(popup, width=360.0):
            self._scope_action = None
            return
        imgui.text_unformatted(S.SCOPE_LABEL)
        if radio_button(
            S.SCOPE_ALL.format(count=len(self._channel.log)), self._scope_choice == 0
        ):
            self._scope_choice = 0
        selected = len(self.selected)
        imgui.begin_disabled(selected == 0)
        if radio_button(
            S.SCOPE_SELECTED.format(count=selected), self._scope_choice == 1
        ):
            self._scope_choice = 1
        imgui.end_disabled()
        if (self.filter.strip() or self.address_filters) and radio_button(
            S.SCOPE_FILTERED.format(count=len(self._view)), self._scope_choice == 2
        ):
            self._scope_choice = 2
        # Not while there is less than the choice says: the selected telegrams dropped out of the
        # log meanwhile, or the filter is not through yet.
        ready = not (
            (self._scope_choice == 1 and selected == 0)
            or (self._scope_choice == 2 and self.filtering)
        )
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL, enabled=[ready, True])
        ok = clicked == 0
        cancel = clicked == 1
        if ok or cancel:
            self._scope_action = None
            imgui.close_current_popup()
            if ok:
                records, state = self._scope_records()
                if action == "export":
                    self._export(records, state)
                else:
                    self._print(records, self._get_current_index())
        end_dialog()

    def _poll_dialogs(self) -> None:
        if self._save_dialog is not None and self._save_dialog.ready():
            path = self._save_dialog.result()
            self._save_dialog = None
            if path:
                self._write_export(path)
        if self._open_dialog is not None and self._open_dialog.ready():
            paths = self._open_dialog.result()
            self._open_dialog = None
            if paths:
                self._read_import(paths[0])

    def _write_export(self, path: str) -> None:
        path = file_dialogs.with_extension(path, ".xml")
        records = self._pending_export
        try:
            write_whole(path, export_xml(records))
        except OSError as err:
            self._message = (S.EXPORT_FAILED.format(error=err), True)
            return
        file_dialogs.saved(path)
        if self._pending_state is not None:
            # Telegrams that arrived while the dialog was open are not in the file.
            self._channel.log.mark_saved(self._pending_state)
        count = sum(1 for record in records if record.kind is RecordKind.TELEGRAM)
        text = S.EXPORTED(count).format(count=count, path=path)
        if any(key_removed(record_without_key(record).raw) for record in records):
            text += ". " + S.EXPORTED_WITHOUT_KEYS
        self._message = (text, False)
        self._pending_export = []

    def _read_import(self, path: str) -> None:
        try:
            result = import_xml(Path(path).read_bytes())
        except (OSError, ValueError) as err:
            self._message = (S.IMPORT_FAILED.format(error=err), True)
            return
        left_out = self._service.load(self.kind, result.records)
        self.selected = set()
        self.focused = None
        count = len(result.records) - left_out
        text = S.IMPORTED(count).format(count=count, path=path)
        if left_out:
            text += ". " + S.IMPORT_LEFT_OUT(left_out).format(count=left_out)
        if result.skipped:
            text += ". " + S.IMPORT_SKIPPED(result.skipped).format(count=result.skipped)
        self._message = (text, False)
