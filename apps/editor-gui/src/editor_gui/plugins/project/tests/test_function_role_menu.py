"""What a group address of a building function is for: chosen in its menu, and while linking it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.tree_keys_and_links_support import (
    _frames,
    _project,
)
from editor_gui.plugins.project.ui import add_dialog, spaces, tools
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.app.plugins.project.project_diff import DetailRow, DiffEntry
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

from ._clicks import Clicks

_SWITCH, _STATE = "SwitchOnOff", "InfoOnOff"


@pytest.fixture(autouse=True)
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield proj
    proj.close()


class _View:
    """The Buildings view with one function, clicked as a user would; ``ticks`` has whether each
    menu item drawn last was checked."""

    def __init__(
        self, project: ProjectService, monkeypatch: pytest.MonkeyPatch, code: str
    ) -> None:
        self.project = project
        self.clicks = Clicks(monkeypatch, spaces, add_dialog)
        self.ticks: dict[str, bool] = {}
        clicked_item = imgui.menu_item

        def menu_item(label: str, *args: Any) -> Any:
            if len(args) > 1:
                self.ticks[label.partition("##")[0]] = args[1]
            return clicked_item(label, *args)

        monkeypatch.setattr(imgui, "menu_item", menu_item)
        building = project.get_space_tree()[0].id
        function = project.create_function(building, code, "Light")
        assert function is not None
        self.function = function
        self.panel = SpacesPanel(
            get_buildings_view=project.buildings_view,
            on_select_device_id=lambda _n: None,
            on_remove_function=project.remove_function,
            on_add_function_ga=project.add_function_group_address,
            on_remove_function_ga=project.remove_function_group_address,
            on_set_function_ga_role=project.set_function_group_address_role,
            get_ga_range_tree=project.get_group_range_tree,
            one_undo_step=project.one_undo_step,
            group_style=lambda: project.group_address_style,
            on_create_ga_in=project.create_group_address_in,
        )
        _frames(self.panel.render)

    def link(self, address: str, role: str = "") -> int:
        ga = self.project.create_group_address(address, "")
        assert ga is not None
        link = self.project.add_function_group_address(self.function, ga, role)
        assert link is not None
        return link

    def roles(self) -> list[tuple[str, str]]:
        """The group addresses of the function, with the role stored for each."""
        function = self.project.find_function(self.function)
        assert function is not None
        return [(ref.text, ref.role) for ref in function.group_addresses]

    def menu(self, link: int, choose: str | None = None) -> dict[str, bool]:
        """What "Used For" of a link has and whether it is checked; ``choose`` clicks a role."""
        self.ticks.clear()
        found = self.project.find_function(self.function)
        assert found is not None
        self.clicks.open.add(f"{spaces.function_text(found)}###fn{self.function}")
        self.clicks.context = f"##fnga_ctx{link}"
        self.clicks.menus.add(S.SPACES_FN_ROLE)
        if choose is not None:
            self.clicks.items.add(choose)
        _frames(self.panel.render, 1)
        ticks = dict(self.ticks)
        entered = S.SPACES_FN_ROLE not in self.clicks.menus
        self.clicks.menus.clear()

        def closed() -> None:
            # Nothing chosen: the menu is still open.
            if imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
                imgui.internal.close_popup_to_level(0, False)
            self.panel.render()

        _frames(closed)
        return ticks if entered else {}


def _only_roles(menu: dict[str, bool]) -> dict[str, bool]:
    names = {"Automatic", "Switching", "State", "Special"}
    return {k: v for k, v in menu.items() if k.removesuffix(" (automatic)") in names}


def test_the_menu_chooses_a_role_and_takes_it_away(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _View(project, monkeypatch, "FT-1")
    state, switch = view.link("1/1/1"), view.link("1/1/2")
    # Derived from the order: the wrong way round, which is seen.
    assert _only_roles(view.menu(state)) == {
        "Automatic": True,
        "Switching (automatic)": True,
        "State": False,
    }
    view.menu(state, choose=f"State##role_{_STATE}")
    assert view.roles() == [("1/1/1", _STATE), ("1/1/2", "")]
    assert "1/1/1" in project.history()[0].display_text
    assert _only_roles(view.menu(state)) == {
        "Automatic": False,
        "Switching": False,
        "State": True,
    }
    assert _only_roles(view.menu(switch)) == {
        "Automatic": True,
        "Switching (automatic)": True,
        "State": False,
    }
    # Two can have the same.
    view.menu(switch, choose=f"State##role_{_STATE}")
    assert view.roles() == [("1/1/1", _STATE), ("1/1/2", _STATE)]
    assert project.undo()
    view.menu(state, choose=f"{S.SPACES_FN_ROLE_AUTOMATIC}##role")
    assert view.roles() == [("1/1/1", ""), ("1/1/2", "")]


def test_a_role_not_known_is_shown_and_kept(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _View(project, monkeypatch, "FT-1")
    link = view.link("1/1/1", "Special")
    assert _only_roles(view.menu(link)) == {
        "Automatic": False,
        "Switching (automatic)": True,
        "State": False,
        "Special": True,
    }
    assert view.roles() == [("1/1/1", "Special")]


def test_a_custom_function_has_no_roles_to_choose(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _View(project, monkeypatch, "FT-0")
    assert view.menu(view.link("1/1/1")) == {}
    # One from an import can be taken away.
    special = view.link("1/1/2", "Special")
    assert _only_roles(view.menu(special)) == {"Automatic": False, "Special": True}


@pytest.mark.parametrize("role", ["", _STATE])
def test_link_with_offers_the_role(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    view = _View(project, monkeypatch, "FT-1")
    ga = project.create_group_address("1/1/5", "Ceiling")
    offered: list[list[str]] = []

    def combo(_label: str, current: int, items: list[str]) -> tuple[bool, int]:
        offered.append(items)
        return (True, 2) if role else (False, current)

    monkeypatch.setattr(spaces, "combo", combo)
    view.clicks.context = f"##fnctx{view.function}"
    view.clicks.items.add(S.SPACES_FN_LINK)
    _frames(view.panel.render)
    view.panel._link_filter = "ceiling"  # pyright: ignore[reportPrivateUsage]
    view.clicks.items.add(f"1/1/5  Ceiling##fngapick{view.function}_{ga}")
    _frames(view.panel.render)
    assert offered[0] == ["Automatic", "Switching", "State"]
    assert view.roles() == [("1/1/5", role)]


def test_add_group_addresses_offers_the_role_of_each_row(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _View(project, monkeypatch, "FT-1")
    project.create_group_address("1/2/5", "Other")
    adder = view.panel._adder  # pyright: ignore[reportPrivateUsage]
    view.clicks.context = f"##fnctx{view.function}"
    view.clicks.items.add(S.GA_ADD_GROUP_ADDRESSES)
    _frames(view.panel.render)
    rows = adder.request.rows
    assert [row.second for row in rows] == [""]
    rows[0].second = _STATE
    # A new row goes into the same group, but is for something else.
    view.clicks.items.add(S.ADD_ROW)
    _frames(view.panel.render)
    assert [(row.choice, row.second) for row in rows] == [
        (rows[0].choice, _STATE),
        (rows[0].choice, ""),
    ]
    rows[1].second = _SWITCH
    view.clicks.items.add(S.ADD_ROW)
    _frames(view.panel.render)
    view.clicks.button = S.BTN_OK
    _frames(view.panel.render)
    assert [role for _text, role in view.roles()] == [_STATE, _SWITCH, ""]
    # Each row with its link is one step.
    assert project.undo()
    assert [role for _text, role in view.roles()] == [_STATE, _SWITCH]


@pytest.mark.parametrize("width", [375, 1000])
def test_the_role_leaves_room_for_the_name(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    imgui.get_io().display_size = imgui.ImVec2(width, 800)
    view = _View(project, monkeypatch, "FT-1")
    project.create_group_address("1/2/5", "Other")
    names: list[float] = []
    fields: list[tuple[str, float]] = []
    real_input, real_choice = add_dialog.limited_input, add_dialog.combo

    def limited_input(*args: Any) -> Any:
        result = real_input(*args)
        names.append(imgui.get_item_rect_size().x)
        return result

    def combo(label: str, *args: Any) -> Any:
        result = real_choice(label, *args)
        fields.append((label, imgui.get_item_rect_max().x))
        return result

    monkeypatch.setattr(add_dialog, "limited_input", limited_input)
    monkeypatch.setattr(add_dialog, "combo", combo)
    view.clicks.context = f"##fnctx{view.function}"
    view.clicks.items.add(S.GA_ADD_GROUP_ADDRESSES)
    _frames(view.panel.render, 5)
    assert names[-1] >= 60
    assert {label for label, _right in fields[-2:]} == {"##choice0", "##second0"}
    assert all(right <= width for _label, right in fields[-2:])


def test_a_custom_function_adds_group_addresses_without_a_role(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _View(project, monkeypatch, "FT-0")
    project.create_group_address("1/2/5", "Other")
    view.clicks.context = f"##fnctx{view.function}"
    view.clicks.items.add(S.GA_ADD_GROUP_ADDRESSES)
    _frames(view.panel.render)
    assert view.panel._adder._second is None  # pyright: ignore[reportPrivateUsage]
    view.clicks.button = S.BTN_OK
    _frames(view.panel.render)
    assert [role for _text, role in view.roles()] == [""]


def test_project_diff_shows_the_names_of_the_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    monkeypatch.setattr(tools.imgui, "text_wrapped", texts.append)
    monkeypatch.setattr(tools, "tree_node", lambda label: imgui.tree_node(label))
    panel: Any = object.__new__(ToolsPanel)
    panel._diff_other_name = "Other"
    row = DetailRow(
        "group_address",
        "Lamp",
        "changed",
        f"1/1/1 ({_STATE})",
        f"1/1/1 ({_SWITCH})",
        roles=(_STATE, _SWITCH),
    )
    entry = DiffEntry("House > Light", "changed", "", (row,), type="FT-1")

    def render() -> None:
        imgui.set_next_item_open(True)
        panel._render_diff_rows(entry)

    _frames(render, 1)
    assert texts == ["Lamp", "1/1/1 (State)", "1/1/1 (Switching)"]
