"""Several devices are selected in the Device Overview as in the Topology tree, and it is the one
selection of the project."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from editor_mcp.tests.server_support import _build_ctx
from imgui_bundle import imgui

from editor_gui.plugins.cockpit import ui as cockpit_ui
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.cockpit.service import CockpitRow, Place
from editor_gui.plugins.cockpit.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture

_NAMES = ("Attic", "Bath", "Cellar", "Hall", "Kitchen")
_CTRL = (imgui.Key.mod_ctrl,)
_SHIFT = (imgui.Key.mod_shift,)


class _Overview:
    """The overview of a project with five devices, driven by mouse and keyboard."""

    def __init__(self, ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.api = ctx.api
        self.project = ctx.api.project
        # All but the kitchen are found by "upper".
        self.nodes = {
            name: self._add(name if name == "Kitchen" else f"{name} upper")
            for name in _NAMES
        }
        self.names = {node: name for name, node in self.nodes.items()}
        self.project.set_multi_selection(None, [])
        self.opened = Mock()
        self.project.focus_editor = self.opened
        self.plugin = CockpitPlugin(ctx.api)
        self.panel = self.plugin._panel  # pyright: ignore[reportPrivateUsage]
        self.clicks = Clicks(monkeypatch)
        self.offered: dict[str, bool] = {}
        self.texts: list[str] = []
        # The rows drawn in the last frame: the middle of each, and whether it is highlighted.
        self.places: dict[str, imgui.ImVec2] = {}
        self.marked: set[str] = set()
        row_selectable = cockpit_ui.row_selectable
        menu_item, text_disabled = imgui.menu_item, imgui.text_disabled

        def record_row(label: str, selected: bool, flags: int) -> tuple[bool, bool]:
            result = row_selectable(label, selected, flags)
            top, bottom = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            name = self.names[int(label.rpartition("##cockpit")[2])]
            self.places[name] = imgui.ImVec2(top.x + 10, (top.y + bottom.y) / 2)
            if selected:
                self.marked.add(name)
            return result

        def record_item(label: str, *args: Any) -> tuple[bool, bool]:
            self.offered[label] = args[2] if len(args) > 2 else True
            return menu_item(label, *args)

        def record_text(text: str) -> None:
            self.texts.append(text)
            text_disabled(text)

        monkeypatch.setattr(cockpit_ui, "row_selectable", record_row)
        monkeypatch.setattr(imgui, "menu_item", record_item)
        monkeypatch.setattr(imgui, "text_disabled", record_text)
        self.frames()

    def _add(self, name: str) -> int:
        (product,) = self.api.catalog.get_products()
        node = self.project.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            name,
            self.api.catalog.get_application(product.application_id),
        )
        assert node is not None
        return node

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.places.clear()
            self.marked.clear()
            self.offered.clear()
            self.texts.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1100, 500))
            imgui.begin("Device Overview")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    def click(self, name: str, *keys: imgui.Key, button: int = 0) -> None:
        io = imgui.get_io()
        at = self.places[name]
        io.add_mouse_pos_event(at.x, at.y)
        for key in keys:
            io.add_key_event(key, True)
        self.frames(2)
        io.add_mouse_button_event(button, True)
        self.frames(1)
        io.add_mouse_button_event(button, False)
        self.frames(2)
        for key in keys:
            io.add_key_event(key, False)
        self.frames(2)

    def choose_in_menu(self, name: str, item: str) -> None:
        """A long press on the row, and a tap on an item of its menu."""
        self.click(name, button=1)
        assert self.offered[item]
        self.clicks.items.add(item)
        self.frames(1)
        assert not self.clicks.items
        self.close_menu()

    def close_menu(self) -> None:
        imgui.get_io().add_key_event(imgui.Key.escape, True)
        self.frames(1)
        imgui.get_io().add_key_event(imgui.Key.escape, False)
        self.frames(2)
        assert not self.offered

    def select_all(self) -> None:
        io = imgui.get_io()
        for down in (True, False):
            io.add_key_event(imgui.Key.mod_ctrl, down)
            io.add_key_event(imgui.Key.a, down)
            self.frames(2)

    def filter(self, text: str) -> None:
        self.panel._filter = text  # pyright: ignore[reportPrivateUsage]
        self.frames()

    def select(self, *names: str) -> None:
        """As the Topology tree does it."""
        nodes = [self.nodes[name] for name in names]
        self.project.set_multi_selection(nodes[0], nodes)
        self.frames()

    @property
    def selected(self) -> list[str]:
        """What the project has selected; the overview highlights the same."""
        found = {self.names[node] for node in self.project.selected_node_ids}
        assert self.marked == found & self.places.keys()
        return sorted(found)

    @property
    def shown(self) -> str | None:
        device = self.project.selected_device
        return self.names[device.node_id] if device is not None else None


@pytest.fixture
def overview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Overview]:
    imgui_context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1200, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    # Else Ctrl is the Mac's Cmd key, and Ctrl+click a right click.
    io.config_mac_osx_behaviors = False
    ctx: Any = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod(_fixture())
    ctx.api.project.new(tmp_path / "p.xknx")
    yield _Overview(ctx, monkeypatch)
    ctx.api.project.close()
    imgui.destroy_context(imgui_context)


@pytest.mark.parametrize("key", [imgui.Key.mod_ctrl, imgui.Key.mod_super])
def test_ctrl_click_adds_and_removes_without_opening(
    overview: _Overview, key: imgui.Key
) -> None:
    for name in ("Bath", "Hall", "Attic"):
        overview.click(name, key)
    assert overview.selected == ["Attic", "Bath", "Hall"]
    assert overview.shown == "Attic"
    overview.click("Hall", key)
    assert (overview.selected, overview.shown) == (["Attic", "Bath"], "Attic")
    # The one shown is taken out: another one selected is shown.
    overview.click("Attic", key)
    assert (overview.selected, overview.shown) == (["Bath"], "Bath")
    overview.opened.assert_not_called()


def test_shift_click_selects_the_range_in_the_order_shown(overview: _Overview) -> None:
    overview.click("Bath")
    overview.opened.reset_mock()
    overview.click("Hall", *_SHIFT)
    assert overview.selected == ["Bath", "Cellar", "Hall"]
    # It starts at the same device, also upwards.
    overview.click("Attic", *_SHIFT)
    assert overview.selected == ["Attic", "Bath"]
    # With Ctrl the range is added.
    overview.click("Kitchen", *_CTRL)
    overview.click("Hall", *_CTRL, *_SHIFT)
    assert overview.selected == ["Attic", "Bath", "Hall", "Kitchen"]
    overview.opened.assert_not_called()


def test_a_range_follows_the_sorting_and_leaves_out_what_the_filter_hides(
    overview: _Overview,
) -> None:
    project = overview.project
    project.set_device_name(overview.nodes["Cellar"], "Cellar upper", "Zebra upper")
    overview.panel._sort = (cockpit_ui.Column.NAME, False)  # pyright: ignore[reportPrivateUsage]
    overview.panel._sorted_source = None  # pyright: ignore[reportPrivateUsage]
    overview.frames()
    assert list(overview.places) == ["Attic", "Bath", "Hall", "Kitchen", "Cellar"]
    overview.click("Hall")
    overview.click("Cellar", *_SHIFT)
    assert overview.selected == ["Cellar", "Hall", "Kitchen"]

    overview.filter("upper")
    assert "Kitchen" not in overview.places
    overview.click("Attic")
    overview.click("Cellar", *_SHIFT)
    assert overview.selected == ["Attic", "Bath", "Cellar", "Hall"]


def test_a_range_starts_at_no_hidden_device(overview: _Overview) -> None:
    overview.click("Attic")
    overview.filter("Bath")
    overview.click("Bath", *_SHIFT)
    assert overview.selected == ["Bath"]


def test_a_plain_click_selects_one_and_opens_it(overview: _Overview) -> None:
    overview.select("Bath", "Hall", "Attic")
    # Also the one shown of several.
    overview.click("Bath")
    assert overview.selected == ["Bath"]
    overview.opened.assert_called_once_with()
    overview.click("Kitchen")
    assert (overview.selected, overview.shown) == (["Kitchen"], "Kitchen")


def test_it_is_the_selection_of_the_topology_tree(overview: _Overview) -> None:
    overview.select("Cellar", "Attic")
    assert overview.marked == {"Attic", "Cellar"}
    # A range goes on from the device shown there.
    overview.click("Kitchen", *_SHIFT)
    assert overview.selected == ["Cellar", "Hall", "Kitchen"]
    # A line selected in the tree takes the highlight there, and here.
    overview.project.select_element("line", 1)
    overview.frames()
    assert overview.marked == set()
    overview.click("Bath", *_CTRL)
    assert overview.selected == ["Bath"]


def test_ctrl_a_selects_what_the_filter_shows_with_the_focus_only(
    overview: _Overview,
) -> None:
    overview.filter("upper")
    overview.select("Kitchen", "Bath")
    # The window has the focus, the table has not.
    imgui.new_frame()
    imgui.set_window_focus("Device Overview")
    imgui.end_frame()
    overview.select_all()
    assert overview.selected == ["Bath", "Kitchen"]

    overview.click("Bath", *_CTRL)
    overview.select_all()
    assert overview.selected == ["Attic", "Bath", "Cellar", "Hall"]
    assert overview.shown == "Attic"
    # Nothing shown: nothing changes.
    overview.filter("nothing")
    overview.select_all()
    assert len(overview.project.selected_node_ids) == 4


def test_the_number_shows_for_several(overview: _Overview) -> None:
    def told() -> bool:
        count = len(overview.project.selected_node_ids)
        return S.COCKPIT_SELECTED(count).format(count=count) in overview.texts

    overview.select("Bath")
    assert not told()
    overview.select("Bath", "Hall", "Attic")
    assert told() and "3 devices selected" in overview.texts
    # Also of those the filter hides: they stay selected.
    overview.filter("Bath")
    assert told() and overview.selected == ["Attic", "Bath", "Hall"]


def _in_a_room(overview: _Overview, *names: str) -> int:
    project = overview.project
    house = project.create_space(None, "Building", "House")
    room = project.create_space(house, "Room", "Hall")
    for name in names:
        project.set_device_space(overview.nodes[name], room)
    overview.frames()
    return room


def test_a_right_click_keeps_the_selection_it_is_on(overview: _Overview) -> None:
    _in_a_room(overview, "Attic", "Bath", "Hall")
    overview.select("Bath", "Attic")
    overview.click("Attic", button=1)
    assert overview.selected == ["Attic", "Bath"]
    assert S.COCKPIT_REMOVE_FROM_SELECTION in overview.offered
    assert S.COCKPIT_SHOW_ROOM not in overview.offered
    overview.close_menu()
    # On another device it selects that one, without opening it.
    overview.click("Hall", button=1)
    assert overview.selected == ["Hall"]
    assert S.COCKPIT_SHOW_ROOM in overview.offered
    overview.opened.assert_not_called()


def test_the_menu_does_it_all_by_touch(overview: _Overview) -> None:
    overview.click("Bath", button=1)
    assert overview.selected == ["Bath"]
    # Nothing was selected before.
    assert not overview.offered[S.COCKPIT_ADD_TO_SELECTION]
    assert not overview.offered[S.COCKPIT_SELECT_UP_TO_HERE]
    overview.close_menu()

    overview.choose_in_menu("Hall", S.COCKPIT_ADD_TO_SELECTION)
    assert overview.selected == ["Bath", "Hall"]
    overview.choose_in_menu("Attic", S.COCKPIT_ADD_TO_SELECTION)
    assert overview.selected == ["Attic", "Bath", "Hall"]
    overview.choose_in_menu("Bath", S.COCKPIT_REMOVE_FROM_SELECTION)
    assert overview.selected == ["Attic", "Hall"]
    overview.choose_in_menu("Attic", S.COCKPIT_REMOVE_FROM_SELECTION)
    assert (overview.selected, overview.shown) == (["Hall"], "Hall")
    overview.click("Cellar")
    overview.choose_in_menu("Kitchen", S.COCKPIT_SELECT_UP_TO_HERE)
    assert overview.selected == ["Cellar", "Hall", "Kitchen"]


def test_sorting_and_filtering_keep_the_selection(overview: _Overview) -> None:
    overview.select("Cellar", "Attic")
    before = overview.project.selected_node_ids
    for text in ("Bath", "nothing", ""):
        overview.filter(text)
        assert overview.project.selected_node_ids == before
    overview.panel._sort = (cockpit_ui.Column.NAME, True)  # pyright: ignore[reportPrivateUsage]
    overview.panel._sorted_source = None  # pyright: ignore[reportPrivateUsage]
    overview.frames()
    assert next(iter(overview.places)) == "Kitchen"
    assert (overview.selected, overview.shown) == (["Attic", "Cellar"], "Cellar")


def test_a_deleted_device_leaves_the_selection(overview: _Overview) -> None:
    overview.select("Cellar", "Attic", "Hall")
    overview.project.remove_device(overview.nodes["Cellar"])
    overview.frames()
    assert (overview.selected, overview.shown) == (["Attic", "Hall"], "Attic")
    # It is not selected again when it comes back.
    overview.project.undo()
    overview.frames()
    assert "Cellar" in overview.places and overview.selected == ["Attic", "Hall"]


def test_a_device_gone_since_the_rows_were_made_is_not_selected(
    overview: _Overview,
) -> None:
    attic, bath = overview.nodes["Attic"], overview.nodes["Bath"]
    overview.select("Hall")
    overview.project.remove_device(attic)
    overview.plugin._select_devices(attic, [attic, bath])  # pyright: ignore[reportPrivateUsage]
    assert overview.project.selected_node_ids == {bath}
    overview.plugin._select_devices(attic, [attic])  # pyright: ignore[reportPrivateUsage]
    assert overview.project.selected_node_ids == {bath}


def test_a_device_without_product_data_is_never_selected(
    overview: _Overview, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As in the Topology tree; a click with Ctrl says why, as a plain one does."""
    service = overview.plugin._service  # pyright: ignore[reportPrivateUsage]
    rows = [
        CockpitRow(
            node,
            f"1.1.{i}",
            name,
            "",
            "",
            product_data_missing=name == "Cellar",
            place=Place(1, "Hall", ("Hall",)),
        )
        for i, (name, node) in enumerate(overview.nodes.items(), 1)
    ]
    monkeypatch.setattr(service, "rows", lambda: rows)
    clicked: list[int] = []
    monkeypatch.setattr(overview.panel, "_on_select", clicked.append)
    overview.select("Bath")
    overview.click("Hall", *_SHIFT)
    assert overview.selected == ["Bath", "Hall"]
    overview.click("Cellar", *_CTRL)
    assert (overview.selected, clicked) == (
        ["Bath", "Hall"],
        [overview.nodes["Cellar"]],
    )
    overview.select_all()
    assert overview.selected == ["Attic", "Bath", "Hall", "Kitchen"]
    # Its menu leads to its room and leaves the selection alone.
    overview.click("Cellar", button=1)
    assert list(overview.offered) == [S.COCKPIT_SHOW_ROOM]
    assert overview.selected == ["Attic", "Bath", "Hall", "Kitchen"]
