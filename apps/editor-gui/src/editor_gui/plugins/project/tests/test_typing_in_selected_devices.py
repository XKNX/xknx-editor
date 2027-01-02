"""A value typed while several devices are selected goes to exactly these, also when the field is
left by selecting others in a tree."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from xknxeditor.app.plugins.project import device_loading
from xknxeditor.app.tests.waiting import wait_until

from ._parameter_window import (
    MODE,
    OTHER,
    TIME,
    ParameterWindow,
    application,
    lamp,
    open_window,
)

_CTRL = imgui.Key.mod_ctrl
_SHIFT = imgui.Key.mod_shift
_NAMES = ("Hall", "Kitchen", "Bath", "Attic")


class _Trees:
    """The parameter window with a tree beside it, drawn before or after it."""

    def __init__(
        self, window: ParameterWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.window = window
        self.tree = "_topology_panel"
        self.tree_first = True
        app = application()
        self.nodes = [window.add(name, app) for name in _NAMES]
        node, self._editor = imgui.tree_node_ex, window.draw

        def opened(label: str, *args: int) -> bool:
            imgui.set_next_item_open(True)
            return node(label, *args)

        monkeypatch.setattr(imgui, "tree_node_ex", opened)
        window.draw = self._draw
        imgui.get_io().display_size = imgui.ImVec2(1600, 800)
        window.frames(3)

    def _draw(self) -> None:
        if not self.tree_first:
            self._editor()
        imgui.end()
        imgui.set_next_window_pos(imgui.ImVec2(1000, 0))
        imgui.set_next_window_size(imgui.ImVec2(600, 700))
        imgui.begin("Tree")
        getattr(self.window.plugin, self.tree).render()
        imgui.end()
        imgui.begin("Editor")
        if self.tree_first:
            self._editor()

    def click(self, name: str, *held: imgui.Key) -> None:
        io = imgui.get_io()
        row = next(label for label in self.window.rects if name in label)
        left, top, _right, bottom = self.window.rects[row]
        io.add_mouse_pos_event(left + 90, (top + bottom) / 2)
        self.window.frames(2)
        for key in held:
            io.add_key_event(key, True)
        self.window.frames()
        io.add_mouse_button_event(0, True)
        self.window.frames(2)
        io.add_mouse_button_event(0, False)
        self.window.frames(2)
        for key in held:
            io.add_key_event(key, False)
        # Not a double click with the next one.
        self.window.frames(30)

    def selected(self) -> list[str]:
        ids = self.window.project.selected_node_ids
        return [
            name for name, node in zip(_NAMES, self.nodes, strict=True) if node in ids
        ]


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ParameterWindow]:
    with open_window(tmp_path, monkeypatch) as opened:
        yield opened


@pytest.fixture
def trees(window: ParameterWindow, monkeypatch: pytest.MonkeyPatch) -> _Trees:
    return _Trees(window, monkeypatch)


# What is clicked after Hall and Kitchen, which is the device shown, and what is selected then.
_NEXT = {
    "another": (("Bath",), ["Bath"]),
    "one more": (("Bath", _CTRL), ["Hall", "Kitchen", "Bath"]),
    "a range": (("Attic", _SHIFT), ["Kitchen", "Bath", "Attic"]),
    "one less": (("Hall", _CTRL), ["Kitchen"]),
    "the shown one less": (("Kitchen", _CTRL), ["Hall"]),
    "only the shown one": (("Kitchen",), ["Kitchen"]),
}


@pytest.mark.parametrize("tree_first", [True, False])
@pytest.mark.parametrize("tab", ["parameters", "channels"])
@pytest.mark.parametrize("then", _NEXT)
def test_the_devices_selected_while_typing_get_the_value(
    window: ParameterWindow, trees: _Trees, then: str, tab: str, tree_first: bool
) -> None:
    trees.tree_first = tree_first
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    kitchen = trees.nodes[1]
    if tab == "channels":
        window.open_channels()
        ref_id, field, before = lamp(2), window.cell(kitchen, 2), "5"
    else:
        ref_id, field, before = OTHER, window.field(kitchen, OTHER), "0"
    steps = window.steps
    window.type(field, "7")
    (name, *held), selected = _NEXT[then]
    trees.click(name, *held)
    assert trees.selected() == selected
    assert window.values(ref_id) == ["7", "7", before, before]
    assert window.steps == steps + 1
    assert window.project.undo()
    assert window.values(ref_id) == [before] * 4


def test_a_second_device_selected_while_typing_does_not_get_the_value(
    window: ParameterWindow, trees: _Trees
) -> None:
    trees.click("Hall")
    window.type(window.field(trees.nodes[0], OTHER), "7")
    trees.click("Kitchen", _CTRL)
    assert trees.selected() == ["Hall", "Kitchen"]
    assert window.values(OTHER) == ["7", "0", "0", "0"]
    # What is typed next goes to both.
    window.type(window.field(trees.nodes[1], OTHER), "8")
    trees.click("Bath")
    assert window.values(OTHER) == ["8", "8", "0", "0"]


@pytest.mark.parametrize("place", ["room", "trade"])
def test_the_value_is_stored_after_a_click_in_the_buildings(
    window: ParameterWindow, trees: _Trees, place: str
) -> None:
    project = window.project
    _, kitchen, bath, _ = trees.nodes
    if place == "room":
        room = project.create_space(project.get_space_tree()[0].id, "Room", "Wet")
        assert room is not None
        project.set_device_space(bath, room)
    else:
        trade = project.create_trade(None, "Lighting")
        assert trade is not None
        project.add_trade_device(trade, bath)
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    trees.tree = "_spaces_panel"
    window.frames(3)
    window.type(window.field(kitchen, OTHER), "7")
    trees.click("Bath")
    assert trees.selected() == ["Bath"]
    assert window.values(OTHER) == ["7", "7", "0", "0"]


def test_a_device_that_refuses_the_value_is_named(
    window: ParameterWindow, trees: _Trees
) -> None:
    hall, kitchen, *_ = trees.nodes
    window.project.set_param(window.device(kitchen), MODE, "1")
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    window.type(window.field(kitchen, TIME), "20")
    trees.click("Bath")
    assert window.values(TIME) == ["0", "20", "0", "0"]
    (told,) = window.warned
    assert told.startswith("Not changed in 1 device: ") and told.endswith("Hall")
    assert window.device(hall).get_param_value(TIME) == "0"


def test_with_little_memory_the_value_reaches_all(
    window: ParameterWindow, trees: _Trees, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.project.set_resident_devices(1)
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    # The simulated frames in click() can all finish before the loader runs.
    field = window.field(trees.nodes[1], OTHER)
    wait_until(lambda: field in window.rects, "Kitchen's parameter", step=window.frames)
    window.type(field, "7")
    trees.click("Bath")
    assert window.values(OTHER) == ["7", "7", "0", "0"]


def test_a_selection_from_elsewhere_ends_the_typing_for_those_selected_before(
    window: ParameterWindow, trees: _Trees
) -> None:
    """An MCP client selects one more with the same device shown: the field has the keyboard."""
    hall, kitchen, bath, _ = trees.nodes
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    window.type(window.field(kitchen, OTHER), "7")
    window.project.set_multi_selection(kitchen, [hall, kitchen, bath])
    window.frames(4)
    assert window.values(OTHER) == ["7", "7", "0", "0"]
    imgui.get_io().add_input_characters_utf8("9")
    window.key(imgui.Key.enter)
    assert window.values(OTHER) == ["7", "7", "0", "0"]


def test_typing_goes_on_when_a_selected_device_is_deleted(
    window: ParameterWindow, trees: _Trees
) -> None:
    hall, kitchen, bath, _ = trees.nodes
    window.select(kitchen, hall, bath)
    window.type(window.field(kitchen, OTHER), "7")
    window.project.remove_device(bath)
    window.project.set_multi_selection(kitchen, [hall, kitchen])
    window.frames(3)
    imgui.get_io().add_input_characters_utf8("8")
    window.frames(2)
    assert window.values(OTHER) == ["0", "0", "0"]
    window.key(imgui.Key.enter)
    assert window.values(OTHER) == ["78", "78", "0"]


def test_another_tab_of_the_editor_stores_the_value_in_all(
    window: ParameterWindow, trees: _Trees
) -> None:
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    window.type(window.field(trees.nodes[1], OTHER), "7")
    window.click("editor_tab_gos")
    assert window.values(OTHER) == ["7", "7", "0", "0"]


def test_after_a_jump_to_the_shown_device_only_it_gets_the_value(
    window: ParameterWindow, trees: _Trees
) -> None:
    """As from Health, the command palette or a list of linked objects."""
    trees.click("Hall")
    trees.click("Kitchen", _CTRL)
    window.plugin._api.open_device(trees.nodes[1])
    window.frames(4)
    assert trees.selected() == ["Kitchen"]
    window.type(window.field(trees.nodes[1], OTHER), "7")
    window.key(imgui.Key.enter)
    assert window.values(OTHER) == ["0", "7", "0", "0"]
