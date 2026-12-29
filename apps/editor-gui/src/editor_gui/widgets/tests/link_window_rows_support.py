from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ComObject, ComObjectFlags, Device
from xknxeditor.app.dpt import DPT_UNKNOWN
from xknxeditor.app.plugins.health.type_sizes import datapoint_type_size

_WIDTH = 500
_HEIGHT = 500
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
    return SimpleNamespace(
        id=number, text=f"{main}/{middle}/{sub}", name=name, datapoint_type=None
    )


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
        width: int = _WIDTH,
        folders: bool = True,
        size: str = "",
        keep_open: bool = True,
        **callbacks: Any,
    ) -> None:
        self.tree = _tree(count)
        self.linked: list[tuple[int, int]] = []
        self.links: list[int] = []
        # The texts of group addresses created since.
        self.names_of_new: dict[int, str] = {}
        self.drawn: dict[int, tuple[float, float]] = {}
        # The imgui id of every row drawn so far, and what is open.
        self.ids: dict[int, int] = {}
        self.open: dict[int, bool] = {}
        self._height, self._width = height, width
        # The names of the datapoint types, and per row its texts with their place and color.
        self.names: Mapping[str, str] = {}
        self.texts: dict[int, list[tuple[str, imgui.ImVec2, int]]] = {}
        self.tooltip = ""
        self.boxes: dict[str, imgui.ImVec2] = {}
        self._places: dict[int, imgui.ImVec2] = {}
        flat = [(n, f"{a.text}  {a.name}") for n in range(count) for a in [_address(n)]]
        self.table = widgets.GroupObjectsTable(
            lambda *_: None,
            self._link,
            lambda *_: None,
            get_ga_range_tree=(lambda: self.tree) if folders else None,
            dpt_names=lambda: self.names,
            type_size=datapoint_type_size,
            get_keep_link_window=lambda: keep_open,
            **callbacks,
        )
        table: Any = self.table
        self._record(monkeypatch)
        self.add(size)
        self._render = lambda: table._render_add_window(
            lambda _object: [
                (0, ga, self.names_of_new.get(ga) or flat[ga][1], False)
                for ga in self.links
            ],
            lambda: flat,
        )
        imgui.get_io().display_size = imgui.ImVec2(width, height)
        # Where the "+" was pressed.
        imgui.get_io().add_mouse_pos_event(1, 1)
        self.frames(3)

    def add(self, size: str) -> None:
        """Press the "+" of an object of this size."""
        co = ComObject(
            "o",
            "Switch",
            DPT_UNKNOWN,
            ComObjectFlags(),
            object_size=size,
            db_id=_OBJECT,
        )
        table: Any = self.table
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(widgets, "_link_button", lambda *_: True)
            table._render_add(Device(1, "Button", None, "1.1.1"), co, _OBJECT, [], list)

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

        draw_text, checkbox = widgets._draw_text, widgets.checkbox  # pyright: ignore[reportPrivateUsage]

        def record_text(place: imgui.ImVec2, color: int, text: str) -> None:
            row = self.ids[imgui.get_item_id()]
            self.texts.setdefault(row, []).append((text, place, color))
            draw_text(place, color, text)

        def record_checkbox(label: str, value: bool) -> tuple[bool, bool]:
            result = checkbox(label, value)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.boxes[label] = imgui.ImVec2(low.x + 5, (low.y + high.y) / 2)
            return result

        def record_tooltip(text: str) -> None:
            self.tooltip = text

        monkeypatch.setattr(widgets, "_draw_text", record_text)
        monkeypatch.setattr(widgets, "checkbox", record_checkbox)
        monkeypatch.setattr(widgets, "wrapped_tooltip", record_tooltip)

        def record_node(label: str, *args: Any) -> bool:
            place = imgui.get_cursor_pos_x(), imgui.get_cursor_pos_y()
            opened = tree_node(label, *args)
            if label == S.GA_NAME_TEMPLATE_PLACEHOLDERS:
                # In the form below the list.
                return opened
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
            self.texts.clear()
            self.tooltip = ""
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            # The window chooses its own size and place in its first frame.
            for window in imgui.get_current_context().windows:
                if window.name.endswith("##addga_window"):
                    size = imgui.ImVec2(self._width, self._height)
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

    def hover(self, row: int) -> str:
        """The tooltip with the mouse on a row."""
        self._move(self._places[row])
        self.frames()
        return self.tooltip

    def click(self, row: int) -> None:
        self._click(self._places[row])

    def click_fitting(self) -> None:
        self._click(self.boxes[S.GA_LINK_FITTING_ONLY])

    def _move(self, place: imgui.ImVec2) -> None:
        imgui.get_io().add_mouse_pos_event(place.x, place.y)
        self.frames()

    def _click(self, place: imgui.ImVec2) -> None:
        io = imgui.get_io()
        self._move(place)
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
        """Show what a search finds, without the keyboard in its field."""
        internal.clear_active_id()
        self.table._picker_filter = text  # pyright: ignore[reportPrivateUsage]
        self.frames(3)

    def set_types(self, *types: str | None) -> None:
        """Give the first addresses these datapoint types."""
        for address, token in zip(
            self.tree[0].children[0].group_addresses, types, strict=False
        ):
            address.datapoint_type = token
        # The service returns another tree after a change.
        self.tree = list(self.tree)
        self.frames()

    def gray(self, row: int) -> bool:
        """Whether the number and name of a drawn row are gray."""
        return self.texts[row][0][2] == imgui.get_color_u32(imgui.Col_.text_disabled)

    def open_all(self) -> None:
        """Open every group, the last one first: those above it stay in place."""
        self.open_groups([main.id for main in self.tree])
        self.open_groups([node.id for main in self.tree for node in main.children])

    def open_groups(self, groups: list[int]) -> None:
        tree_node = widgets.tree_node

        def opened(label: str, *args: Any) -> bool:
            if label[-5:].isdigit() and int(label[-5:]) in groups:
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


_TYPES = (
    "DPST-1-1",
    "DPST-1-11",
    "DPT-1",
    "DPST-5-1",
    "DPST-9-1",
    None,
    "DPST-28-1",
    "DPT-9999",
)
