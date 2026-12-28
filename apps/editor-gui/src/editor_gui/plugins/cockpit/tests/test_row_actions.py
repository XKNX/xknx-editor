"""Filtering, sorting and clicking in the Device Overview act on the device shown, also when the rows
change under the mouse."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from unittest.mock import Mock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.cockpit import ui as cockpit_ui
from editor_gui.plugins.cockpit.service import CockpitRow, CockpitService, Column
from editor_gui.plugins.cockpit.ui import CockpitPanel
from xknxeditor.app.plugins.health.service import Severity


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1200, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _row(node_id: int, address: str, name: str, *issues: str) -> CockpitRow:
    return CockpitRow(
        node_id,
        address,
        name,
        "Actuator",
        f"ORDER-{node_id}",
        commissioning="loaded" if not issues else "not loaded",
        loaded_count=0 if issues else 5,
        issues=[(Severity.WARNING, text) for text in issues],
    )


class _Screen:
    """The panel in a window, driven by the mouse."""

    def __init__(self, rows: list[CockpitRow], monkeypatch: pytest.MonkeyPatch) -> None:
        self.rows = rows
        service = Mock(spec=CockpitService)
        service.skipped_count.return_value = 0
        service.rows.side_effect = lambda: self.rows
        self.opened: list[int] = []
        self.shown_spaces: list[int] = []
        self.panel = CockpitPanel(
            service, self.opened.append, lambda: True, self.shown_spaces.append
        )
        # The rows drawn in the last frame, with the middle of each on the screen.
        self.places: list[tuple[int, imgui.ImVec2]] = []
        self.headers: dict[int, imgui.ImVec2] = {}
        self.last = imgui.ImVec2(0, 0)
        render_row = self.panel._render_row  # pyright: ignore[reportPrivateUsage]
        row_selectable = cockpit_ui.row_selectable
        data_table_headers = cockpit_ui.data_table_headers

        def record_selectable(label: str, *args: int) -> tuple[bool, bool]:
            result = row_selectable(label, bool(args[0]), *args[1:])
            top, bottom = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.last = imgui.ImVec2(top.x + 10, (top.y + bottom.y) / 2)
            return result

        def record_row(r: CockpitRow) -> None:
            render_row(r)
            self.places.append((r.node_id, self.last))

        def record_headers() -> None:
            data_table_headers()
            for column in range(imgui.table_get_column_count()):
                imgui.table_set_column_index(column)
                at = imgui.get_item_rect_min()
                x = imgui.get_cursor_screen_pos().x + 5
                self.headers[column] = imgui.ImVec2(x, at.y + 5)

        monkeypatch.setattr(self.panel, "_render_row", record_row)
        monkeypatch.setattr(cockpit_ui, "row_selectable", record_selectable)
        monkeypatch.setattr(cockpit_ui, "data_table_headers", record_headers)
        for _ in range(3):
            self.frame()

    def frame(self) -> None:
        self.places.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1100, 500))
        imgui.begin("Device Overview")
        self.panel.render()
        imgui.end()
        imgui.end_frame()

    @property
    def shown(self) -> list[int]:
        return [node_id for node_id, _ in self.places]

    def click(
        self, at: imgui.ImVec2, meanwhile: Callable[[], None] = lambda: None
    ) -> None:
        """Press and release at one place, ``meanwhile`` between the two."""
        io = imgui.get_io()
        io.add_mouse_pos_event(at.x, at.y)
        self.frame()
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        meanwhile()
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame()
        self.frame()

    def place(self, node_id: int) -> imgui.ImVec2:
        return dict(self.places)[node_id]


def _site() -> list[CockpitRow]:
    return [
        _row(1, "1.1.1", "Hall", "Download pending: Parameters"),
        _row(2, "1.1.2", "Attic"),
        _row(3, "1.1.10", "Cellar", "a", "b"),
        _row(4, "", "Bath", "No address"),
        _row(5, "", "Bath", "No address"),
    ]


@pytest.mark.usefixtures("context")
def test_a_click_opens_the_device_of_the_row(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _Screen(_site(), monkeypatch)
    assert screen.shown == [1, 2, 3, 4, 5]
    for node_id in screen.shown:
        screen.click(screen.place(node_id))
    # Also those of two devices that look the same.
    assert screen.opened == [1, 2, 3, 4, 5]


@pytest.mark.usefixtures("context")
def test_a_click_after_filtering_and_sorting_opens_the_device_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = _Screen(_site(), monkeypatch)
    screen.click(screen.headers[Column.NAME])
    assert screen.shown == [2, 4, 5, 3, 1]
    screen.click(screen.headers[Column.NAME])
    assert screen.shown == [1, 3, 5, 4, 2]
    screen.panel._attention_only = True  # pyright: ignore[reportPrivateUsage]
    screen.frame()
    assert screen.shown == [1, 3, 5, 4]
    screen.click(screen.place(3))
    assert screen.opened == [3]
    # The device was loaded meanwhile: it goes from the list, the others stay in order.
    screen.rows = [
        _row(3, "1.1.10", "Cellar") if r.node_id == 3 else r for r in _site()
    ]
    screen.frame()
    assert screen.shown == [1, 5, 4]
    screen.click(screen.place(5))
    assert screen.opened == [3, 5]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("HALL", [1]),
        ("1.1.1", [1, 3]),
        ("order-2", [2]),
        ("actuator", [1, 2, 3, 4, 5]),
        ("not loaded", [1, 3, 4, 5]),
        (" bath ", [4, 5]),
        ("wardrobe", [2]),
        ("ATTIC behind", [2]),
        ("nothing", []),
    ],
)
@pytest.mark.usefixtures("context")
def test_the_filter_finds_what_the_row_shows(
    text: str, found: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _site()
    rows[1].description = "Behind the wardrobe"
    screen = _Screen(rows, monkeypatch)
    screen.panel._filter = text  # pyright: ignore[reportPrivateUsage]
    screen.frame()
    assert screen.shown == found


@pytest.mark.usefixtures("context")
def test_a_device_without_product_data_is_filtered_sorted_and_clicked_like_any_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unknown = CockpitRow(
        6,
        "",
        "Garage",
        "",
        "",
        commissioning="partial (1/5)",
        loaded_count=1,
        issues=[(Severity.WARNING, "Garage: product data missing")],
        parked_address="1.5.-",
        product_data_missing=True,
    )
    screen = _Screen([*_site(), unknown], monkeypatch)
    # No address yet: after those that have one.
    assert screen.shown == [1, 2, 3, 4, 5, 6]
    screen.click(screen.headers[Column.NAME])
    assert screen.shown == [2, 4, 5, 3, 6, 1]
    screen.click(screen.headers[Column.LOADED])
    assert screen.shown == [1, 3, 4, 5, 6, 2]
    for text in ("garage", "1.5", "partial"):
        screen.panel._filter = text  # pyright: ignore[reportPrivateUsage]
        screen.frame()
        assert screen.shown == [6]
    screen.panel._attention_only = True  # pyright: ignore[reportPrivateUsage]
    screen.frame()
    screen.click(screen.place(6))
    assert screen.opened == [6]


@pytest.mark.usefixtures("context")
def test_a_row_that_changes_under_the_mouse_opens_no_other_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device pressed is deleted before the button is released: the next one, which looks the
    same, is in its place then."""
    rows = [_row(node, "", "Bath", "No address") for node in (1, 2, 3)]
    screen = _Screen(rows, monkeypatch)
    place = screen.place(2)

    def delete() -> None:
        screen.rows = [rows[0], rows[2]]

    screen.click(place, delete)
    assert screen.shown == [1, 3]
    assert screen.opened == []
    # A click of its own opens it.
    screen.click(screen.place(3))
    assert screen.opened == [3]


@pytest.mark.usefixtures("context")
def test_the_row_pressed_opens_when_it_only_changes_its_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = _Screen(_site(), monkeypatch)

    def load() -> None:
        screen.rows = [_row(1, "1.1.1", "Hall"), *_site()[1:]]

    screen.click(screen.place(1), load)
    assert screen.opened == [1]
