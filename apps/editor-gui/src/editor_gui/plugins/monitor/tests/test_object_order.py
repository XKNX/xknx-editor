"""The sorted table of the Group Objects tab: the order of its rows, and that a row can be clicked
while telegrams arrive. Nothing reaches a bus."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTArray, DPTBinary, DPTTemperature
from xknx.telegram import GroupAddress

from editor_gui.plugins.monitor import object_order
from editor_gui.plugins.monitor.address_menu import RowMenu
from editor_gui.plugins.monitor.object_order import ObjectColumn, ObjectOrder, Sorting
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.panel_support import Panel, panel
from editor_gui.plugins.monitor.tests.telegram_view_support import NotedPlaces
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry, ProjectIndex
from xknxeditor.app.plugins.monitor.service import LiveValue, MonitorService

__all__ = ["panel"]

_START = datetime(2026, 1, 20, 9, 0, 0)
# In the order of the project: address, name, data type.
_ROWS: list[tuple[str, str, str | None]] = [
    ("1/1/10", "Light 10", "DPST-9-1"),
    ("1/1/2", "light 2", "DPST-1-1"),
    ("1/2/1", "Blind", None),
    ("1/1/9", "Light 1", "DPST-9-1"),
    ("0/7/1", "Door", "DPT-9"),
    ("1/1/3", "Fan", "DPST-1-1"),
]


class Rows:
    def __init__(self) -> None:
        self.service = MonitorService(ConnectionService())
        self.index = ProjectIndex()
        self.gas = cast(
            Any,
            [
                SimpleNamespace(
                    id=n,
                    address=address,
                    raw=GroupAddress(address).raw,
                    name=name,
                    datapoint_type=dpt,
                )
                for n, (address, name, dpt) in enumerate(_ROWS)
            ],
        )
        self.order = ObjectOrder(self.service)

    def keep(self, address: str, payload: Any, seconds: int, kind: str) -> None:
        self.service._keep_value(  # pyright: ignore[reportPrivateUsage]
            self.service.value_key(GroupAddress(address).raw),
            LiveValue(payload, _START + timedelta(seconds=seconds), kind),
        )

    def by(
        self, column: ObjectColumn, descending: bool = False, *, hold: bool = False
    ) -> list[str]:
        sorting = Sorting(column, descending)
        rows = self.order.rows(self.gas, self.index, sorting, hold=hold)
        return [ga.address for ga in rows]


@pytest.fixture
def rows() -> Rows:
    rows = Rows()
    rows.keep("1/1/9", DPTTemperature.to_knx(9.5), 30, "Write")
    rows.keep("1/1/10", DPTTemperature.to_knx(21), 10, "Response")
    rows.keep("1/1/3", DPTBinary(1), 20, "Write")
    return rows


def test_without_sorting_the_rows_are_those_of_the_project(rows: Rows) -> None:
    assert rows.order.rows(rows.gas, rows.index, None) is rows.gas


@pytest.mark.parametrize(
    ("column", "ascending"),
    [
        (
            ObjectColumn.ADDRESS,
            ["0/7/1", "1/1/2", "1/1/3", "1/1/9", "1/1/10", "1/2/1"],
        ),
        (ObjectColumn.NAME, ["1/2/1", "0/7/1", "1/1/3", "1/1/9", "1/1/2", "1/1/10"]),
    ],
)
def test_addresses_are_sorted_as_numbers_and_names_naturally(
    rows: Rows, column: ObjectColumn, ascending: list[str]
) -> None:
    assert rows.by(column) == ascending
    assert rows.by(column, descending=True) == ascending[::-1]


def test_types_are_sorted_as_numbers_and_none_is_last(rows: Rows) -> None:
    last = ["1/2/1"]
    # Equal ones stay in the order of the project, in both directions.
    assert rows.by(ObjectColumn.DPT) == [
        *("1/1/2", "1/1/3", "0/7/1", "1/1/10", "1/1/9"),
        *last,
    ]
    assert rows.by(ObjectColumn.DPT, descending=True) == [
        *("1/1/10", "1/1/9", "0/7/1", "1/1/2", "1/1/3"),
        *last,
    ]
    # The type of the linked group objects is shown, so it counts.
    raw = GroupAddress("1/2/1").raw
    rows.index = ProjectIndex(
        group_addresses={raw: GroupAddressEntry("1/2/1", "", object_dpt="DPST-1-8")}
    )
    assert rows.by(ObjectColumn.DPT)[2] == "1/2/1"


@pytest.mark.parametrize(
    ("column", "ascending", "descending"),
    [
        # 9.5 before 21, though "9" is after "2".
        (
            ObjectColumn.VALUE,
            ["1/1/3", "1/1/9", "1/1/10"],
            ["1/1/10", "1/1/9", "1/1/3"],
        ),
        (
            ObjectColumn.KIND,
            ["1/1/9", "1/1/3", "1/1/10"],
            ["1/1/10", "1/1/9", "1/1/3"],
        ),
        (
            ObjectColumn.TIME,
            ["1/1/10", "1/1/3", "1/1/9"],
            ["1/1/9", "1/1/3", "1/1/10"],
        ),
    ],
)
def test_addresses_without_a_value_stay_at_the_end(
    rows: Rows, column: ObjectColumn, ascending: list[str], descending: list[str]
) -> None:
    without = ["1/1/2", "1/2/1", "0/7/1"]
    assert rows.by(column) == ascending + without
    assert rows.by(column, descending=True) == descending + without


def test_a_new_value_moves_its_row_unless_the_rows_are_held(rows: Rows) -> None:
    newest = Sorting(ObjectColumn.TIME, True)
    assert rows.by(*newest)[:2] == ["1/1/9", "1/1/3"]
    rows.keep("1/2/1", DPTArray((1,)), 40, "Write")
    assert rows.by(*newest, hold=True)[:2] == ["1/1/9", "1/1/3"]
    assert rows.by(*newest)[:2] == ["1/2/1", "1/1/9"]
    # Another order, or other rows, are shown at once.
    assert rows.by(ObjectColumn.TIME, hold=True)[0] == "1/1/10"
    rows.gas = rows.gas[:2]
    assert rows.by(ObjectColumn.TIME, hold=True) == ["1/1/10", "1/1/2"]
    # Without values again, as after another connection was opened.
    rows.service.on_connected()
    assert rows.by(ObjectColumn.TIME, True) == ["1/1/10", "1/1/2"]


def test_the_place_of_a_value_is_found_once(
    rows: Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    found: list[Any] = []
    real = object_order.value_order

    def value_order(payload: Any, *args: Any) -> Any:
        found.append(payload)
        return real(payload, *args)

    monkeypatch.setattr(object_order, "value_order", value_order)
    first = rows.order.rows(rows.gas, rows.index, Sorting(ObjectColumn.VALUE))
    assert len(found) == 3
    again = rows.order.rows(rows.gas, rows.index, Sorting(ObjectColumn.VALUE))
    assert again is first and len(found) == 3
    off = DPTBinary(0)
    rows.keep("1/1/3", off, 50, "Write")
    rows.by(ObjectColumn.VALUE)
    assert found[3:] == [off]
    # Another data type in the project: all anew.
    rows.index = ProjectIndex()
    rows.by(ObjectColumn.VALUE)
    assert len(found) == 7


# --- the table in its window -----------------------------------------------------------------

LEFT, RIGHT = 0, 1


class Table:
    """The Group Objects tab with a real mouse."""

    def __init__(self, panel: Panel, monkeypatch: pytest.MonkeyPatch) -> None:
        self.panel = panel
        panel.objects = True
        self.places = NotedPlaces()
        panel.panel._row_menu = RowMenu(self.places, "##mon_objects_menu")  # pyright: ignore[reportPrivateUsage]
        self.menu: list[str] = []
        real = imgui.menu_item

        def menu_item(label: str, *args: Any, **kwargs: Any) -> Any:
            self.menu.append(label.split("##")[0])
            return real(label, *args, **kwargs)

        monkeypatch.setattr(imgui, "menu_item", menu_item)
        # The middle of each row and header by their label, and the rows from top to bottom.
        self.at: dict[str, tuple[float, float]] = {}
        self.listed: list[str] = []
        select, header = imgui.selectable, imgui.table_header

        def noted(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.at[label] = (low.x + 5, (low.y + high.y) / 2)

        def selectable(label: str, *args: Any, **kwargs: Any) -> Any:
            result = select(label, *args, **kwargs)
            if "##mon" in label:
                self.listed.append(label.split("##")[0])
                noted(self.listed[-1])
            return result

        def table_header(label: str) -> None:
            header(label)
            noted(label)

        monkeypatch.setattr(imgui, "selectable", selectable)
        monkeypatch.setattr(imgui, "table_header", table_header)
        self.seconds = 0
        self.settle()

    def frame(self) -> None:
        self.menu, self.listed = [], []
        self.panel.screen.frame()

    def settle(self, frames: int = 3) -> None:
        for _ in range(frames):
            self.frame()

    def wait(self) -> None:
        """Until the mouse has been still for long."""
        self.settle(int(2 / imgui.get_io().delta_time))

    def arrive(self, address: str, kind: str = "Write") -> None:
        self.seconds += 1
        service = self.panel.service
        service._keep_value(  # pyright: ignore[reportPrivateUsage]
            service.value_key(GroupAddress(address).raw),
            LiveValue(DPTBinary(1), _START + timedelta(seconds=self.seconds), kind),
        )

    def point_at(self, label: str) -> None:
        imgui.get_io().add_mouse_pos_event(*self.at[label])
        self.frame()

    def button(self, button: int, down: bool) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frame()

    def click(self, label: str) -> None:
        self.point_at(label)
        self.button(LEFT, True)
        self.button(LEFT, False)
        self.settle()

    @property
    def selected(self) -> str | None:
        return self.panel.panel._selected  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def table(panel: Panel, monkeypatch: pytest.MonkeyPatch) -> Table:
    imgui.get_io().set_ini_filename("")
    return Table(panel, monkeypatch)


def test_a_click_on_a_header_sorts_and_the_third_shows_the_order_of_the_project(
    table: Table,
) -> None:
    project = ["3/0/32", "1/2/4", "1/1/44"]
    assert table.listed == project
    for expected in (["1/1/44", "1/2/4", "3/0/32"], project, project):
        table.click(S.ACTIVITY_COL_ADDRESS)
        assert table.listed == expected
    table.click(S.ACTIVITY_COL_NAME)
    assert table.listed == ["1/2/4", "3/0/32", "1/1/44"]
    # The time begins with the newest one.
    table.arrive("1/2/4")
    table.arrive("1/1/44")
    table.click(S.ACTIVITY_COL_TIME)
    assert table.listed == ["1/1/44", "1/2/4", "3/0/32"]


def test_every_header_sorts_by_its_own_column(table: Table) -> None:
    labels = (
        *(S.ACTIVITY_COL_ADDRESS, S.ACTIVITY_COL_NAME, S.ACTIVITY_COL_DPT),
        *(S.ACTIVITY_COL_VALUE, S.OBJECTS_COL_KIND, S.ACTIVITY_COL_TIME),
    )
    for column, label in zip(ObjectColumn, labels, strict=True):
        table.click(label)
        sorting = table.panel.panel._order._sorting  # pyright: ignore[reportPrivateUsage]
        assert sorting == (column, column is ObjectColumn.TIME)


def test_the_table_shows_whether_a_value_was_sent_or_read(table: Table) -> None:
    table.frame()
    assert not table.panel.screen.shows(S.OBJECTS_RESPONSE)
    table.arrive("1/2/4", "Response")
    table.frame()
    assert table.panel.screen.shows(S.OBJECTS_RESPONSE)
    assert not table.panel.screen.shows(S.MONITOR_WRITE)
    table.arrive("1/2/4", "Write")
    table.frame()
    assert table.panel.screen.shows(S.MONITOR_WRITE)
    assert not table.panel.screen.shows(S.OBJECTS_RESPONSE)


def _newest_first(table: Table) -> None:
    for address in ("3/0/32", "1/2/4", "1/1/44"):
        table.arrive(address)
    table.click(S.ACTIVITY_COL_TIME)
    assert table.listed == ["1/1/44", "1/2/4", "3/0/32"]


def test_a_table_sorted_by_time_stays_up_to_date(table: Table) -> None:
    _newest_first(table)
    imgui.get_io().add_mouse_pos_event(1150, 790)
    table.frame()
    table.arrive("3/0/32")
    table.frame()
    assert table.listed == ["3/0/32", "1/1/44", "1/2/4"]


@pytest.mark.parametrize("button", [LEFT, RIGHT])
def test_the_row_under_the_mouse_can_be_clicked_while_telegrams_arrive(
    table: Table, button: int
) -> None:
    _newest_first(table)
    table.wait()
    table.point_at("1/2/4")
    for down in (True, False):
        table.arrive("3/0/32")
        table.arrive("1/2/4")
        table.settle()
        assert table.listed == ["1/1/44", "1/2/4", "3/0/32"]
        table.button(button, down)
    table.settle()
    if button == LEFT:
        assert table.selected == "1/2/4"
    else:
        assert table.menu == ["Show Group Address 1/2/4"]
    # The mouse stays where it is: the rows move again, the selection stays with its address.
    table.wait()
    assert table.listed == ["1/2/4", "3/0/32", "1/1/44"]
    assert table.selected == ("1/2/4" if button == LEFT else None)


def test_the_rows_stay_as_long_as_a_button_is_down(table: Table) -> None:
    _newest_first(table)
    table.point_at("1/2/4")
    table.button(LEFT, True)
    table.arrive("3/0/32")
    table.wait()
    assert table.listed == ["1/1/44", "1/2/4", "3/0/32"]
    table.button(LEFT, False)
    assert table.selected == "1/2/4"


def test_the_filter_and_the_sorting_go_together(table: Table) -> None:
    _newest_first(table)
    table.panel.panel._filter = "1/"  # pyright: ignore[reportPrivateUsage]
    table.frame()
    assert table.listed == ["1/1/44", "1/2/4"]
    table.panel.panel._filter = ""  # pyright: ignore[reportPrivateUsage]
    table.frame()
    assert table.listed == ["1/1/44", "1/2/4", "3/0/32"]
