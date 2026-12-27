"""The Device Overview tells where each device is, finds and sorts by it, and leads there."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from editor_mcp.tests.server_support import _build_ctx
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.cockpit import ui as cockpit_ui
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.cockpit.service import (
    CockpitRow,
    CockpitService,
    Column,
    Place,
    device_places,
    sort_rows,
)
from editor_gui.plugins.cockpit.strings import S
from editor_gui.plugins.cockpit.ui import CockpitPanel
from editor_gui.plugins.project.tests._clicks import Clicks
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.local_time import stamp_text
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.space_text import space_type_name
from xknxeditor.app.word_search import has_words, search_words
from xknxeditor.proj.core.service import SpaceInfo

_SHOWN_AT_FIRST = [
    Column.ADDRESS,
    Column.NAME,
    Column.ROOM,
    Column.PRODUCT,
    Column.LOADED,
    Column.STATUS,
]


# --- the place of a device ---


def _space(
    space_id: int,
    name: str,
    *children: SpaceInfo,
    devices: tuple[int, ...] = (),
    kind: str = "Room",
    number: str = "",
) -> SpaceInfo:
    held = [cast(Any, SimpleNamespace(id=node)) for node in devices]
    return SpaceInfo(space_id, name, kind, number, "", "", list(children), held, [])


def _labels(*spaces: SpaceInfo) -> dict[int, str]:
    return {node: place.label for node, place in device_places(spaces).items()}


def test_a_room_is_named_alone_while_no_other_has_its_name() -> None:
    house = _space(
        1,
        "House",
        _space(2, "Ground Floor", _space(3, "Kitchen", devices=(10, 11))),
        _space(4, "Upper Floor", _space(5, "Bath", devices=(12,)), devices=(13,)),
    )
    assert device_places([house])[10] == Place(
        3, "Kitchen", ("House", "Ground Floor", "Kitchen")
    )
    assert _labels(house) == {
        10: "Kitchen",
        11: "Kitchen",
        12: "Bath",
        13: "Upper Floor",
    }


def test_rooms_of_the_same_name_have_their_floor_before_them() -> None:
    house = _space(
        1,
        "House",
        _space(2, "Ground Floor", _space(3, "Bath", devices=(10,))),
        # Also when the other one holds no device.
        _space(4, "Upper Floor", _space(5, "Bath"), _space(6, "Hall", devices=(11,))),
    )
    assert _labels(house) == {10: "Ground Floor / Bath", 11: "Hall"}


def test_the_building_comes_before_floors_of_the_same_name() -> None:
    houses = [
        _space(
            n,
            f"House {n}",
            _space(n + 10, "Floor", _space(n + 20, "Bath", devices=(n,))),
        )
        for n in (1, 2)
    ]
    assert _labels(*houses) == {
        1: "House 1 / Floor / Bath",
        2: "House 2 / Floor / Bath",
    }


def test_names_that_tell_nothing_apart_are_left_out() -> None:
    twins = [_space(n, "Bath", devices=(n,)) for n in (2, 3)]
    assert _labels(_space(1, "House", *twins)) == {2: "Bath", 3: "Bath"}


def test_a_room_is_named_as_in_buildings() -> None:
    """With its number, and by its type when it has no name."""
    house = _space(
        1,
        "House",
        _space(2, "Office", devices=(10,), number="1.07"),
        _space(3, "", devices=(11,)),
    )
    assert _labels(house) == {10: "Office (1.07)", 11: space_type_name("Room")}


# --- filter and order ---


def _row(node_id: int, name: str = "Push-button", **more: Any) -> CockpitRow:
    return CockpitRow(node_id, f"1.1.{node_id}", name, "Actuator", "AB-7", **more)


_KITCHEN = Place(3, "Kitchen", ("House", "Ground Floor", "Kitchen"))


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("kitchen", True),
        ("ground floor", True),
        ("kitchen push", True),
        ("00fa:01020304", True),
        ("00FA01020304", True),
        ("01020304 kitchen ab-7", True),
        ("bath", False),
        ("kitchen bath", False),
        # Not across two names.
        ("floorkitchen", False),
    ],
)
def test_the_filter_searches_the_place_and_the_serial_number(
    text: str, found: bool
) -> None:
    row = _row(1, place=_KITCHEN, serial_number="00FA:01020304")
    assert has_words(search_words(text), row.search_text) is found
    assert not has_words(search_words("kitchen"), _row(2).search_text)


def _order(
    rows: list[CockpitRow], column: Column, descending: bool = False
) -> list[int]:
    return [row.node_id for row in sort_rows(rows, column, descending)]


def test_rooms_sort_as_read_with_no_room_at_the_end() -> None:
    rows = [
        _row(node, place=Place(node, label, (label,)) if label else None)
        for node, label in enumerate(("Room 10", "", "room 2", "Attic", ""), 1)
    ]
    assert _order(rows, Column.ROOM) == [4, 3, 1, 2, 5]
    assert _order(rows, Column.ROOM, descending=True) == [5, 2, 1, 3, 4]


def test_downloads_sort_by_time() -> None:
    stamps = (
        "2026-10-02T08:00:00Z",
        None,
        "2026-09-30T23:59:59.1234567Z",
        # 07:30 UTC, although its text comes last.
        "2026-10-02T09:30:00+02:00",
        "unreadable",
        None,
        "2026-10-01",
    )
    rows = [_row(node, last_download=stamp) for node, stamp in enumerate(stamps, 1)]
    assert _order(rows, Column.LAST_DOWNLOAD) == [3, 7, 4, 1, 5, 2, 6]
    assert _order(rows, Column.LAST_DOWNLOAD, descending=True) == [6, 2, 5, 1, 4, 7, 3]


def test_serial_numbers_sort_with_the_missing_ones_together() -> None:
    rows = [
        _row(node, serial_number=serial)
        for node, serial in enumerate(("0083:02", "", "0083:01", ""), 1)
    ]
    assert _order(rows, Column.SERIAL_NUMBER) == [3, 1, 2, 4]


def test_every_column_can_be_sorted() -> None:
    for column in Column:
        assert _order([_row(2), _row(1)], column) == [1, 2]


# --- the table ---


class _Table:
    """The panel in a window ``width`` wide, driven by the mouse."""

    def __init__(
        self, rows: list[CockpitRow], monkeypatch: pytest.MonkeyPatch, width: int = 1100
    ) -> None:
        service = Mock(spec=CockpitService)
        service.skipped_count.return_value = 0
        service.rows.return_value = rows
        self.width = width
        self.opened: list[int] = []
        self.spaces: list[int] = []
        self.panel = CockpitPanel(
            service, self.opened.append, lambda: True, self.spaces.append
        )
        self.clicks = Clicks(monkeypatch)
        self.enabled: list[Column] = []
        self.scroll_max = 0.0
        # The texts drawn in cells, and the middle of the rows and of the headers.
        self.texts: list[str] = []
        self.rows: dict[str, imgui.ImVec2] = {}
        self.headers: dict[Column, imgui.ImVec2] = {}
        self.tooltips: list[str] = []
        text_clipped = cockpit_ui.text_clipped_tooltip
        row_selectable, end_table = cockpit_ui.row_selectable, imgui.end_table

        def record_text(text: str, **options: Any) -> None:
            self.texts.append(text)
            text_clipped(text, **options)

        def record_row(label: str, *args: int) -> tuple[bool, bool]:
            result = row_selectable(label, bool(args[0]), *args[1:])
            top, bottom = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.rows[label.split("##")[0]] = imgui.ImVec2(
                top.x + 10, (top.y + bottom.y) / 2
            )
            return result

        def record_table() -> None:
            table = internal.get_current_table()
            self.scroll_max = imgui.get_scroll_max_x()
            self.enabled = [
                column
                for column in Column
                if imgui.table_get_column_flags(column)
                & imgui.TableColumnFlags_.is_enabled
            ]
            self.headers = {
                column: imgui.ImVec2(
                    internal.table_get_cell_bg_rect(table, column).min.x + 12,
                    table.outer_rect.min.y + 8,
                )
                for column in self.enabled
            }
            end_table()

        monkeypatch.setattr(cockpit_ui, "text_clipped_tooltip", record_text)
        monkeypatch.setattr(cockpit_ui, "row_selectable", record_row)
        monkeypatch.setattr(imgui, "end_table", record_table)
        monkeypatch.setattr(imgui, "set_tooltip", self.tooltips.append)
        self.frames()

    def frames(self, count: int = 4) -> None:
        for _ in range(count):
            self.texts.clear()
            self.rows.clear()
            self.tooltips.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, 400))
            imgui.begin("Device Overview")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    def click(self, at: imgui.ImVec2, button: int = 0) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(at.x, at.y)
        self.frames(2)
        io.add_mouse_button_event(button, True)
        self.frames(1)
        io.add_mouse_button_event(button, False)
        self.frames(2)

    def choose_in_header_menu(self, label: str) -> None:
        self.click(self.headers[Column.ADDRESS], button=1)
        self.clicks.items.add(label)
        self.frames()
        assert not self.clicks.items, "the menu did not offer it"


def _start(settings: str = "") -> internal.Context:
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1600, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    if settings:
        imgui.load_ini_settings_from_memory(settings)
    return context


@pytest.fixture
def context() -> Iterator[None]:
    ctx = _start()
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
def test_the_room_shows_at_first_and_serial_number_and_download_when_chosen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamp = "2026-01-24T11:38:26.8111136Z"
    row = _row(1, place=_KITCHEN, serial_number="00FA:01020304", last_download=stamp)
    table = _Table([row, _row(2)], monkeypatch, width=1500)
    assert table.enabled == _SHOWN_AT_FIRST
    assert "Kitchen" in table.texts and "-" in table.texts
    assert "00FA:01020304" not in table.texts
    table.choose_in_header_menu(S.COCKPIT_COL_SERIAL_NUMBER)
    table.choose_in_header_menu(S.COCKPIT_COL_LAST_DOWNLOAD)
    assert table.enabled == list(Column)
    assert "00FA:01020304" in table.texts and stamp_text(stamp) in table.texts
    # The filter finds them hidden or not.
    table.choose_in_header_menu(S.COCKPIT_COL_ROOM)
    assert Column.ROOM not in table.enabled and "Kitchen" not in table.texts
    table.panel._filter = "kitchen"  # pyright: ignore[reportPrivateUsage]
    table.frames()
    assert list(table.rows) == ["1.1.1"]


def test_the_chosen_columns_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _start()
    with monkeypatch.context() as patch:
        table = _Table([_row(1)], patch)
        table.choose_in_header_menu(S.COCKPIT_COL_SERIAL_NUMBER)
        table.choose_in_header_menu(S.COCKPIT_COL_PRODUCT)
        chosen = table.enabled
        settings = imgui.save_ini_settings_to_memory()
    imgui.destroy_context(first)
    assert Column.SERIAL_NUMBER in chosen and Column.PRODUCT not in chosen
    second = _start(settings)
    try:
        assert _Table([_row(1)], monkeypatch).enabled == chosen
    finally:
        imgui.destroy_context(second)


@pytest.mark.usefixtures("context")
def test_a_long_room_makes_the_table_no_wider(monkeypatch: pytest.MonkeyPatch) -> None:
    """It fits where it did before it had a column for the room."""
    long = Place(1, "Ground Floor / " + "Living Room " * 9, ("House",))
    table = _Table([_row(1, "Device " * 30, place=long)], monkeypatch, width=850)
    assert table.scroll_max == 0


@pytest.mark.usefixtures("context")
def test_the_menu_of_a_row_leads_to_its_room(monkeypatch: pytest.MonkeyPatch) -> None:
    table = _Table([_row(1, place=_KITCHEN), _row(2)], monkeypatch)
    table.clicks.items.add(S.COCKPIT_SHOW_ROOM)
    # Nothing to offer for a device in no room.
    table.click(table.rows["1.1.2"], button=1)
    table.frames()
    assert (table.spaces, table.clicks.items) == ([], {S.COCKPIT_SHOW_ROOM})
    table.click(table.rows["1.1.1"], button=1)
    table.frames()
    assert (table.spaces, table.opened) == ([3], [])


@pytest.mark.usefixtures("context")
def test_the_room_tells_the_whole_way_on_hover(monkeypatch: pytest.MonkeyPatch) -> None:
    table = _Table([_row(1, place=_KITCHEN)], monkeypatch)

    def hover(column: Column) -> list[str]:
        at = imgui.ImVec2(table.headers[column].x, table.rows["1.1.1"].y)
        imgui.get_io().add_mouse_pos_event(at.x, at.y)
        table.frames()
        return table.tooltips

    assert hover(Column.ROOM) == ["House / Ground Floor / Kitchen"]
    # A hidden column shows nothing of its own.
    table.choose_in_header_menu(S.COCKPIT_COL_ROOM)
    for column in table.enabled:
        assert hover(column) == []


# --- with a project ---


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Any]:
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod(_fixture())
    ctx.api.project.new(tmp_path / "p.xknx")
    yield ctx
    ctx.api.project.close()


def _add(ctx: Any, name: str) -> int:
    (product,) = ctx.api.catalog.get_products()
    node = ctx.api.project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        name,
        ctx.api.catalog.get_application(product.application_id),
    )
    assert node is not None
    return node


def _part(project: ProjectService, parent: int | None, kind: str, name: str) -> int:
    space = project.create_space(parent, kind, name)
    assert space is not None
    return space


def test_the_room_follows_every_edit(ctx: Any, tmp_path: Path) -> None:
    project = ctx.api.project
    node = _add(ctx, "Button")
    house = _part(project, None, "Building", "House")
    ground, upper = (_part(project, house, "Floor", n) for n in ("Ground", "Upper"))
    bath = _part(project, ground, "Room", "Bath")
    hall = _part(project, upper, "Room", "Hall")
    overview = CockpitService(project)

    def room() -> str:
        (row,) = overview.rows()
        return row.room

    def after(edit: Callable[[], object]) -> str:
        edit()
        return room()

    assert room() == ""
    assert after(lambda: project.set_device_space(node, bath)) == "Bath"
    assert after(lambda: project.set_device_space(node, hall)) == "Hall"
    assert after(lambda: project.rename_space(hall, "Bath")) == "Upper / Bath"
    assert after(lambda: project.rename_space(upper, "Attic")) == "Attic / Bath"
    assert after(project.undo) == "Upper / Bath"
    assert after(project.undo) == "Hall"
    assert after(project.redo) == "Upper / Bath"
    assert after(lambda: project.set_device_space(node, None)) == ""
    project.set_device_space(node, bath)
    project.close()
    project.new(tmp_path / "other.xknx")
    _add(ctx, "Other")
    assert room() == ""
    project.close()
    project.open(tmp_path / "p.xknx")
    assert room() == "Ground / Bath"


def test_a_device_without_product_data_has_its_room_and_serial_number(
    ctx: Any, tmp_path: Path
) -> None:
    project = ctx.api.project
    first = _add(ctx, "Button")
    pid = project._pid
    unknown = project._svc.add_device(
        pid,
        project._svc.device_segments(pid)[first],
        "M-0001_H-1-1_P-1",
        address=77,
        name="Unknown product",
        hardware2program_ref_id="M-0001_H-1-1_HP-1",
    )
    serial = serial_to_project(b"\x00\xfa\x01\x02\x03\x04")
    project._svc.set_device_commissioning(pid, unknown, serial_number=serial)
    house = _part(project, None, "Building", "House")
    project.set_device_space(unknown, _part(project, house, "Room", "Cellar"))
    project.close()
    project.open(tmp_path / "p.xknx")
    (row,) = [r for r in CockpitService(project).rows() if r.node_id == unknown]
    assert row.product_data_missing
    assert (row.room, row.serial_number) == ("Cellar", "00FA:01020304")


def test_the_room_is_selected_in_buildings_while_it_exists(ctx: Any) -> None:
    project = ctx.api.project
    house = _part(project, None, "Building", "House")
    room = _part(project, house, "Room", "Hall")
    plugin = CockpitPlugin(ctx.api)
    plugin._show_space(room)  # pyright: ignore[reportPrivateUsage]
    assert project.take_requested_building_element() == ("space", room)
    assert project.take_focus_buildings()
    project.undo()
    plugin._show_space(room)  # pyright: ignore[reportPrivateUsage]
    assert project.take_requested_building_element() is None
    assert not project.take_focus_buildings()
