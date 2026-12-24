"""The window for linking a group object draws only the rows in view: the others keep their room,
the keyboard still reaches them, and a search leaves the open groups as they were."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.device import ComObject, ComObjectFlags, Device
from editor_gui.dpt import DPT_UNKNOWN
from editor_gui.widgets import group_objects_widgets as widgets

_WIDTH = 500
_HEIGHT = 500
# As high as every row of _tree(_FEW) together.
_ALL = 8000
_FEW = 200
_OBJECT = 7
_LONG = "Living room ceiling light, second group from the window, dimmed value " * 3


@pytest.fixture(autouse=True)
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    # Every input reaches the next frame.
    io.config_input_trickle_event_queue = False
    yield
    imgui.destroy_context(ctx)


def _address(number: int) -> Any:
    main, middle, sub = number // 500, number % 500 // 50, number % 50
    name = _LONG if number % 9 == 4 else f"Light {number}"
    return SimpleNamespace(id=number, text=f"{main}/{middle}/{sub}", name=name)


def _tree(count: int) -> list[Any]:
    """Main groups of ten middle groups with 50 addresses each; every address is its id."""
    addresses = [_address(number) for number in range(count)]
    return [
        SimpleNamespace(
            id=10_000 + main,
            name=f"Main {main}",
            address=str(main),
            group_addresses=[],
            children=[
                SimpleNamespace(
                    id=20_000 + start // 50,
                    name=f"Middle {start // 50}",
                    address=f"{main}/{start % 500 // 50}",
                    group_addresses=addresses[start : start + 50],
                    children=[],
                )
                for start in range(main * 500, min(main * 500 + 500, count), 50)
            ],
        )
        for main in range((count + 499) // 500)
    ]


class _Window:
    """The window in ``height`` pixels and the rows its last frame drew: an address by its id, a
    group by its id (from 10,000 on), each with its place in the scrolled content."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        count: int,
        *,
        height: int = _HEIGHT,
        folders: bool = True,
    ) -> None:
        self.tree = _tree(count)
        self.linked: list[tuple[int, int]] = []
        self.links: list[int] = []
        self.drawn: dict[int, tuple[float, float]] = {}
        # The imgui id of every row drawn so far, and what is open.
        self.ids: dict[int, int] = {}
        self.open: dict[int, bool] = {}
        self._height = height
        self._places: dict[int, imgui.ImVec2] = {}
        flat = [(n, f"{a.text}  {a.name}") for n in range(count) for a in [_address(n)]]
        self.table = widgets.GroupObjectsTable(
            lambda *_: None,
            self._link,
            lambda *_: None,
            get_ga_range_tree=(lambda: self.tree) if folders else None,
        )
        table: Any = self.table
        table._add_open = True
        table._add_device = Device(1, "Button", None, "1.1.1")
        table._add_co = ComObject(
            "o", "Switch", DPT_UNKNOWN, ComObjectFlags(), db_id=_OBJECT
        )
        self._render = lambda: table._render_add_window(
            lambda _object: [(0, ga, "", False) for ga in self.links], lambda: flat
        )
        imgui.get_io().display_size = imgui.ImVec2(_WIDTH, height)
        self._record(monkeypatch)
        self.frames(3)

    def _link(self, com_object: int, address: int) -> None:
        self.linked.append((com_object, address))
        self.links.append(address)

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        selectable, tree_node = imgui.selectable, widgets.tree_node

        def note(row: int, place: tuple[float, float]) -> None:
            self.drawn[row] = place
            self.ids[imgui.get_item_id()] = row
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._places[row] = imgui.ImVec2(low.x + 5, (low.y + high.y) / 2)

        def record_selectable(label: str, *args: Any) -> tuple[bool, bool]:
            place = imgui.get_cursor_pos_x(), imgui.get_cursor_pos_y()
            result = selectable(label, *args)
            note(int(label.rsplit("_", 1)[1]), place)
            return result

        def record_node(label: str, *args: Any) -> bool:
            place = imgui.get_cursor_pos_x(), imgui.get_cursor_pos_y()
            opened = tree_node(label, *args)
            row = int(label[-5:])
            note(row, place)
            self.open[row] = opened
            return opened

        monkeypatch.setattr(imgui, "selectable", record_selectable)
        monkeypatch.setattr(widgets, "tree_node", record_node)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.drawn.clear()
            self.open.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            # The window chooses its own size and place in its first frame.
            for window in imgui.get_current_context().windows:
                if window.name.endswith("##addga_window"):
                    size = imgui.ImVec2(_WIDTH, self._height)
                    imgui.set_window_size(window.name, size)
                    imgui.set_window_pos(window.name, imgui.ImVec2(0, 0))
            self._render()
            imgui.end_frame()

    @property
    def list(self) -> Any:
        """The window the rows scroll in."""
        return next(
            window
            for window in imgui.get_current_context().windows
            if "/ga_list" in window.name.replace("##", "")
        )

    def scroll(self, y: float) -> None:
        internal.set_scroll_y(self.list, min(y, self.list.scroll_max.y))
        self.frames(3)

    def in_view(self, row: int) -> bool:
        if row not in self.drawn:
            return False
        top = self.drawn[row][1] - self.list.scroll.y
        return top >= -2 and top + 10 <= self.list.inner_rect.get_height()

    def click(self, row: int) -> None:
        io, place = imgui.get_io(), self._places[row]
        io.add_mouse_pos_event(place.x, place.y)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(2)

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        for down in (True, False):
            io.add_key_event(key, down)
            self.frames()
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(3)

    @property
    def focused(self) -> int | None:
        """The row the keyboard is on, drawn or not."""
        return self.ids.get(imgui.get_current_context().nav_id)

    def search(self, text: str) -> None:
        self.table._picker_filter = text  # pyright: ignore[reportPrivateUsage]
        self.frames(3)

    def open_all(self) -> None:
        """Open every group, the last one first: those above it stay in place."""
        self.open_groups([main.id for main in self.tree])
        self.open_groups([node.id for main in self.tree for node in main.children])

    def open_groups(self, groups: list[int]) -> None:
        tree_node = widgets.tree_node

        def opened(label: str, *args: Any) -> bool:
            if int(label[-5:]) in groups:
                imgui.set_next_item_open(True)
            return tree_node(label, *args)

        widgets.tree_node = opened
        try:
            # Whatever is drawn is opened, so go through the whole list.
            y = 0.0
            while True:
                self.scroll(y)
                if y >= self.list.scroll_max.y:
                    break
                y += self.list.inner_rect.get_height()
        finally:
            widgets.tree_node = tree_node
        self.scroll(0.0)


@pytest.mark.parametrize("search", ["", "/"], ids=["groups opened", "search"])
def test_as_many_rows_are_drawn_with_many_addresses(
    monkeypatch: pytest.MonkeyPatch, search: str
) -> None:
    counts: list[int] = []
    for count in (200, 5000):
        with monkeypatch.context() as patch:
            window = _Window(patch, count)
            if search:
                window.search(search)
            else:
                window.open_all()
            window.scroll(1000)
            counts.append(len(window.drawn))
    assert counts[0] == pytest.approx(counts[1], abs=2)
    assert 10 < counts[0] < 60


def test_a_list_without_groups_draws_the_rows_in_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 5000, folders=False)
    assert 10 < len(window.drawn) < 60
    window.scroll(1e9)
    assert max(window.drawn) == 4999
    assert len(window.drawn) < 60
    window.click(4998)
    assert window.linked == [(_OBJECT, 4998)]
    window.search("light 4998")
    assert not window.drawn
    window.links.clear()
    window.frames()
    assert list(window.drawn) == [4998]


@pytest.mark.parametrize("scale", [1.0, 1.1, 1.25])
@pytest.mark.parametrize("closed", [False, True])
def test_every_row_is_where_it_is_with_all_of_them_drawn(
    monkeypatch: pytest.MonkeyPatch, scale: float, closed: bool
) -> None:
    style = imgui.get_style()
    style.font_scale_main = scale
    # Heights with a fraction, as at most scalings.
    style.item_spacing = imgui.ImVec2(8 * scale, 4 * scale + 0.3)
    # Every other middle group stays closed.
    groups = [10_000, *(20_000 + n for n in range(0, 4, 2 if closed else 1))]
    with monkeypatch.context() as patch:
        whole = _Window(patch, _FEW, height=_ALL)
        whole.open_groups(groups)
        assert whole.list.scroll_max.y == 0
        expected, size = dict(whole.drawn), whole.list.content_size.y
    assert len(expected) == 5 + (100 if closed else 200)

    part = _Window(monkeypatch, _FEW)
    part.open_groups(groups)
    seen: set[int] = set()
    y = 0.0
    while True:
        part.scroll(y)
        assert part.list.content_size.y == pytest.approx(size, abs=1)
        for row, place in part.drawn.items():
            assert place == expected[row]
        # No row in view is left out.
        low, high = y, y + part.list.inner_rect.get_height()
        assert {
            row for row, (_x, top) in expected.items() if low <= top <= high
        } <= part.drawn.keys()
        seen |= part.drawn.keys()
        if y >= part.list.scroll_max.y:
            break
        y = min(y + 150, part.list.scroll_max.y)
    assert seen == expected.keys()


def test_the_arrow_keys_reach_every_row(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 100)
    window.open_all()
    rows = [10_000, 20_000, *range(50), 20_001, *range(50, 100)]
    window.click(20_000)
    window.click(20_000)
    window.key(imgui.Key.up_arrow)
    assert window.focused == 10_000
    for row in rows[1:]:
        window.key(imgui.Key.down_arrow)
        assert window.focused == row
        assert window.in_view(row)
    for row in reversed(rows[:-1]):
        window.key(imgui.Key.up_arrow)
        assert window.focused == row


def test_home_end_page_and_tab_go_through_the_whole_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.click(3)
    window.key(imgui.Key.end)
    assert window.focused == 999 and window.in_view(999)
    window.key(imgui.Key.page_up)
    window.key(imgui.Key.page_up)
    page = window.focused
    assert page is not None and 930 < page < 990 and window.in_view(page)
    window.key(imgui.Key.home)
    assert window.focused == 10_000 and window.in_view(10_000)
    # Tab goes round the list.
    window.key(imgui.Key.tab, imgui.Key.mod_shift)
    assert window.focused == 999 and window.in_view(999)
    window.key(imgui.Key.tab)
    assert window.focused == 10_000 and window.in_view(10_000)


def test_the_row_in_focus_keeps_it_out_of_view(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.click(3)
    assert window.linked == [(_OBJECT, 3)]
    window.key(imgui.Key.down_arrow)
    focused = window.focused
    assert focused is not None
    window.scroll(8000)
    assert not window.in_view(focused)
    assert window.focused == focused
    # Enter links it, wherever the list is.
    window.key(imgui.Key.enter)
    assert window.linked[-1] == (_OBJECT, focused)
    assert len(window.linked) == 2


def test_a_group_opens_and_closes_far_down(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.scroll(1e9)
    window.click(998)
    before = window.list.content_size.y
    window.key(imgui.Key.end)
    target = 20_019
    for _ in range(60):
        if window.focused == target:
            break
        window.key(imgui.Key.up_arrow)
    assert window.focused == target
    window.key(imgui.Key.left_arrow)
    assert window.open[target] is False
    assert 999 not in window.drawn
    assert window.list.content_size.y < before
    window.scroll(0.0)
    window.scroll(1e9)
    assert window.open[target] is False
    # Closing the main group from the top hides what is in it.
    window.scroll(0.0)
    window.click(10_000)
    assert window.open[10_000] is False
    assert not window.drawn.keys() & {0, 20_000}


def test_a_search_leaves_the_groups_open_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.click(10_000)
    window.click(20_002)
    before, was_open = dict(window.drawn), dict(window.open)
    assert was_open[10_000] and was_open[20_002] and not was_open[20_001]
    window.search("light 1")
    assert all(window.open.values())
    assert {1, 10, 100} & window.drawn.keys()
    window.search("")
    assert window.drawn == before
    assert window.open == was_open
    # Also when cleared after another part was looked at.
    window.search("light 9")
    window.scroll(1e9)
    window.search("")
    window.scroll(0.0)
    assert window.open == was_open


def test_a_search_shows_only_what_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.search("LIGHT 0/1/2")
    found = [52, *range(70, 80)]
    assert list(window.drawn) == [10_000, 20_001, *found]
    window.click(77)
    assert window.linked == [(_OBJECT, 77)]
    # Its groups stay: what is linked already matches too, as before.
    window.links.extend(found)
    window.frames()
    assert list(window.drawn) == [10_000, 20_001]


def test_a_search_finds_words_of_the_groups_above_in_any_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.tree[1].name = "Upstairs"
    window.tree[1].children[2].name = "Kitchen\nand hall"
    window.tree[1].children[2].group_addresses[5].name = "Spot"
    window.tree[0].children[0].group_addresses[5].name = "Spot"
    # The service returns another tree after a change.
    window.tree = list(window.tree)
    path = [10_001, 20_012]
    for text in (
        "spot kitchen",
        "KITCHEN spot",
        "upstairs spot",
        "spot hall upstairs",
    ):
        window.search(text)
        assert list(window.drawn) == [*path, 605], text
    # A group that has every word shows what is in it.
    window.search("kitchen upstairs")
    assert list(window.drawn)[:4] == [*path, 600, 601]
    assert not window.drawn.keys() & {10_000, 20_010}
    window.search("kitchen garage")
    assert not window.drawn


def test_a_search_in_a_list_without_groups_finds_words_in_any_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000, folders=False)
    window.search("0/7/28 light")
    assert list(window.drawn) == [378]
    window.search("light 0/7/28")
    assert list(window.drawn) == [378]
    window.search("light garage")
    assert not window.drawn


def test_the_list_follows_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 100)
    window.open_all()
    height = window.list.content_size.y
    window.click(1)
    assert 1 not in window.drawn and 2 in window.drawn
    window.links.clear()
    window.frames()
    assert 1 in window.drawn
    # The service returns another tree after a change.
    window.tree = _tree(100)
    window.tree[0].children[0].group_addresses[0].name = "Light\nin the hall"
    del window.tree[0].children[1]
    window.frames(2)
    assert 20_001 not in window.drawn
    assert window.list.content_size.y < height
    # A name with a line break takes one row like the others.
    assert window.drawn[2][1] - window.drawn[1][1] == pytest.approx(
        window.drawn[1][1] - window.drawn[0][1]
    )
