from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal
from xknx.telegram import GroupAddress, IndividualAddress

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.telegram_view_support import Monitor
from xknxeditor.app.plugins.monitor.address_filter import (
    AddressFilter,
    AddressFilters,
    AddressKind,
)
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    COLUMNS,
    DeviceEntry,
    GroupAddressEntry,
    ProjectIndex,
)
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind


class Table(Monitor):
    """A monitor whose rows and column headers are clicked where they are drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        # The records drawn in the last frame, with a point inside each, and the headers.
        self.rows: dict[int, tuple[float, float]] = {}
        self.headers: dict[int, tuple[float, float]] = {}
        # The records whose cells were asked for in the last frame.
        self.formatted: list[int] = []
        # The text a copy put into the clipboard: not that of the machine the tests run on.
        self.clipboard = ""
        row_selectable = table.row_selectable
        headers = table.data_table_headers
        cells = table.record_cells

        def note_row(label: str, *args: object) -> tuple[bool, bool]:
            result = row_selectable(label, *args)  # pyright: ignore[reportArgumentType]
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.rows[int(label.rpartition("_")[2])] = (
                low.x + 5,
                (low.y + high.y) / 2,
            )
            return result

        def note_headers() -> None:
            headers()
            current = internal.get_current_table()
            for column in range(len(COLUMNS)):
                rect = internal.table_get_cell_bg_rect(current, column)
                self.headers[column] = (
                    (rect.min.x + rect.max.x) / 2,
                    (rect.min.y + rect.max.y) / 2,
                )

        def note_cells(
            record: MonitorRecord, index: ProjectIndex, key: object
        ) -> tuple[str, ...]:
            self.formatted.append(record.number)
            return cells(record, index, key)

        def set_text(_context: object, text: str) -> None:
            self.clipboard = text

        monkeypatch.setattr(table, "row_selectable", note_row)
        monkeypatch.setattr(table, "data_table_headers", note_headers)
        monkeypatch.setattr(table, "record_cells", note_cells)
        imgui.get_platform_io().platform_set_clipboard_text_fn = set_text

    def frame(self) -> None:
        self.rows, self.headers, self.formatted = {}, {}, []
        self.screen.frame()

    def _mouse(self, position: tuple[float, float], down: bool) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(*position)
        io.add_mouse_button_event(0, down)
        self.frame()

    def click(self, record: MonitorRecord, *modifiers: imgui.Key) -> None:
        """Click the row of ``record``, which has to be in view."""
        self.frame()
        self._keys(modifiers, True)
        self._mouse(self.rows[record.number], False)
        self._mouse(self.rows[record.number], True)
        self._mouse(self.rows[record.number], False)
        self._keys(modifiers, False)
        self.frame()

    def key(self, key: imgui.Key, *modifiers: imgui.Key) -> None:
        self._keys(modifiers, True)
        self._keys([key], True)
        self._keys([key], False)
        self._keys(modifiers, False)

    def _keys(self, keys: Sequence[imgui.Key], down: bool) -> None:
        for key in keys:
            imgui.get_io().add_key_event(key, down)
        self.frame()

    def move_column(self, column: str, before: str) -> None:
        """Drag the header of ``column`` onto the one of ``before``."""
        self.frame()
        self._mouse(self.headers[COLUMN_INDEX[column]], False)
        self._mouse(self.headers[COLUMN_INDEX[column]], True)
        x, y = self.headers[COLUMN_INDEX[column]]
        end = self.headers[COLUMN_INDEX[before]][0] - 10
        # imgui moves a column by one place at a time, as the mouse goes on.
        while x > end:
            x -= 10
            self._mouse((x, y), True)
        self._mouse((x, y), False)
        self.frame()

    @property
    def marked(self) -> list[MonitorRecord]:
        return self.view.selected_records()

    def copied(self) -> list[dict[str, str]]:
        """What Copy gives: the rows by their column headers."""
        self.press(table.ICON_COPY, S.TOOL_COPY)
        return self.clipboard_rows()

    def clipboard_rows(self) -> list[dict[str, str]]:
        header, *rows = (line.split("\t") for line in self.clipboard.split("\n"))
        return [dict(zip(header, row, strict=True)) for row in rows]


CTRL, SHIFT = imgui.Key.mod_ctrl, imgui.Key.mod_shift


def sent(source: str, destination: str, ticks: int = 0) -> MonitorRecord:
    """A telegram of a device to a group address ("1/1/1") or to a device ("1.1.1")."""
    group = "/" in destination
    target = (GroupAddress if group else IndividualAddress)(destination).raw
    raw = (
        bytes((0x29, 0, 0xBC, 0xE0 if group else 0x60))
        + IndividualAddress(source).raw.to_bytes(2, "big")
        + target.to_bytes(2, "big")
        # a value for a group, else a read of the device's mask version
        + (b"\x01\x00\x81" if group else b"\x01\x03\x00")
    )
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw)


def group(address: str, hide: bool = False) -> AddressFilter:
    return AddressFilter(AddressKind.GROUP_ADDRESS, GroupAddress(address).raw, hide)


def device(address: str, hide: bool = False) -> AddressFilter:
    return AddressFilter(AddressKind.DEVICE, IndividualAddress(address).raw, hide)


class Filtered(Table):
    """A monitor whose context menu and filter buttons are clicked where they are drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        self.index = ProjectIndex(
            group_addresses={
                GroupAddress("1/1/1").raw: GroupAddressEntry("1/1/1", "Lamp Switch"),
                GroupAddress("1/1/2").raw: GroupAddressEntry("1/1/2", "Lamp Status"),
            },
            devices={IndividualAddress("1.1.1").raw: DeviceEntry("Actuator")},
        )
        # The items of the context menu in the last frame: where, and whether they can be chosen.
        self.menu: dict[str, tuple[float, float]] = {}
        self.enabled: dict[str, bool] = {}
        # Where each button was drawn: left, top, right.
        self.drawn: dict[str, tuple[float, float, float]] = {}
        menu_item, button = imgui.menu_item, imgui.button

        def note_item(
            label: str, shortcut: str, selected: bool, enabled: bool = True
        ) -> tuple[bool, bool]:
            result = menu_item(label, shortcut, selected, enabled)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            text = label.split("##")[0]
            self.menu[text] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            self.enabled[text] = enabled
            return result

        def note_button(label: str, *args: Any) -> bool:
            result = button(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.drawn[label] = (low.x, low.y, high.x)
            return result

        monkeypatch.setattr(imgui, "menu_item", note_item)
        monkeypatch.setattr(imgui, "button", note_button)

    def frame(self) -> None:
        self.menu, self.enabled, self.drawn = {}, {}, {}
        super().frame()

    def right_click(self, record: MonitorRecord) -> list[str]:
        """The items of the menu this opens."""
        self.frame()
        io = imgui.get_io()
        io.add_mouse_pos_event(*self.rows[record.number])
        for down in (True, False):
            io.add_mouse_button_event(1, down)
            self.frame()
        self.frame()
        self.frame()
        return list(self.menu)

    def choose(self, record: MonitorRecord, item: str) -> None:
        self.right_click(record)
        position = self.menu[item]
        for down in (False, True, False):
            self._mouse(position, down)
        self.frame()
        assert not self.menu

    @property
    def chips(self) -> list[str]:
        """The texts of the filters shown above the table."""
        return [
            label.split("##")[0].removeprefix(f"{table.ICON_REMOVE} ")
            for label in self.drawn
            if label.startswith(table.ICON_REMOVE)
        ]

    def shown(self, *filters: AddressFilter) -> list[MonitorRecord]:
        """The rows with these filters."""
        self.view.address_filters = AddressFilters(filters)
        self.frame()
        return self.view.view
