"""The Group Objects table shows the group address an object sends on first and in its own
colour, and a right click on another one lets the object send there."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.widgets.group_objects_widgets import GroupObjectsTable
from editor_gui.widgets.strings import S
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


class _Table:
    """The table with the menu of the project plugin, driven through ImGui input."""

    def __init__(self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
        self._proj = proj
        plugin: Any = SimpleNamespace(
            _api=SimpleNamespace(project=proj),
            _object_group_value=SimpleNamespace(render_menu_items=lambda *_: None),
        )
        self._links = lambda co_id: ProjectPlugin._links_for_com_object(plugin, co_id)  # pyright: ignore[reportPrivateUsage]
        self._table = GroupObjectsTable(
            set_flag=lambda *_: None,
            on_link=lambda *_: None,
            on_unlink=lambda *_: None,
            ga_menu=lambda ga, co: ProjectPlugin._group_object_ga_menu(plugin, ga, co),  # pyright: ignore[reportPrivateUsage]
        )
        # The middle of the texts and menu items of the last frame, in the order drawn.
        self.places: dict[str, tuple[float, float]] = {}
        self.colored: list[str] = []
        for name, label_at in (("text", 0), ("text_colored", 1), ("menu_item", 0)):
            original = getattr(imgui, name)

            def record(
                *args: Any,
                _original: Any = original,
                _at: int = label_at,
            ) -> Any:
                result = _original(*args)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.places[args[_at]] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
                if _at:
                    self.colored.append(args[_at])
                return result

            monkeypatch.setattr(imgui, name, record)

    def frame(self) -> None:
        self.places.clear()
        self.colored.clear()
        device = self._proj.devices[0]
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 700))
        imgui.begin("Objects", None, imgui.WindowFlags_.no_title_bar)
        self._table.render(
            device, device.get_visible_com_objects(), self._links, lambda: []
        )
        imgui.end()
        imgui.render()

    def click(self, text: str, button: int) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(*self.places[text])
        self.frame()
        for down in (True, False):
            io.add_mouse_button_event(button, down)
            self.frame()
        for _ in range(3):
            self.frame()

    def addresses(self) -> list[str]:
        return [text for text in self.places if text.startswith("0/0/")]


@pytest.fixture
def table(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Table]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    yield _Table(proj, monkeypatch)
    imgui.destroy_context(ctx)


def test_a_right_click_moves_the_sending_address(
    proj: ProjectService, table: _Table
) -> None:
    co = proj.devices[0].get_visible_com_objects()[0]
    assert co.db_id is not None
    for number in (1, 2, 3):
        ga = proj.create_group_address(f"0/0/{number}", f"Light {number}")
        assert ga is not None
        assert proj.link_com_object_to_ga(co.db_id, ga) is not None
    one, two, three = (f"0/0/{n}  Light {n}" for n in (1, 2, 3))
    for _ in range(3):
        table.frame()
    assert table.addresses() == [one, two, three] and table.colored == [one]
    cursor = proj.cursor
    # The sending one offers nothing to click.
    table.click(one, 1)
    table.click(S.GA_SENDING, 0)
    assert proj.cursor == cursor
    # A click beside the menu closes it.
    table.places["beside"] = (900.0, 650.0)
    table.click("beside", 0)
    assert S.GA_SENDING not in table.places

    table.click(three, 1)
    table.click(S.GA_SENDING, 0)
    assert proj.cursor == cursor + 1
    assert table.addresses() == [three, one, two] and table.colored == [three]
    assert proj.undo()
    table.frame()
    assert table.addresses() == [one, two, three] and table.colored == [one]
