"""The menu of a group object lists the parameters that control it, and a click on one opens its
page in the Parameters tab."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._parameter_window import (
    APP,
    MODE,
    ParameterWindow,
    application,
    open_window,
    ref,
)
from editor_gui.plugins.project.tests.device_config_copy_paste_support import _fixture
from editor_gui.widgets import group_objects_widgets, parameter_widgets
from editor_gui.widgets.parameter_jump import ParameterJump
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests._tree_input import RIGHT
from xknxeditor.namespaces.intermediate.parameter_block_layout_t import (
    ParameterBlockLayout,
)
from xknxeditor.prod.loader import load
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui import (
    UiParameter,
    UiParameterBlock,
)
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget

_CHANNEL = "M-0008_A-7072-21-5CC3-O000A_MD-1_M-200_MI-1"
_STATUS = f"{_CHANNEL}_O-2-1_R-2"
_FUNCTION = f"{_CHANNEL}_P-2_R-2"
_PAGE = "K 2 - General (...)"


class _Editor:
    """The editor with a device; ``size``: of the area it is drawn in."""

    def __init__(
        self, window: ParameterWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.window = window
        self.size = (980.0, 660.0)
        self.now = 100.0
        self.jump = window.panel._parameter_jump
        monkeypatch.setattr(self.jump, "_clock", lambda: self.now)
        # The parameters highlighted, with the top of their rows on the screen.
        self.marked: dict[str, float] = {}
        colored: list[int] = []
        mark, color = self.jump.mark, imgui.table_set_bg_color

        def set_color(*args: Any) -> None:
            colored.append(1)
            color(*args)

        def marking(node_id: int, ref_id: str, *args: Any) -> None:
            colored.clear()
            mark(node_id, ref_id, *args)
            if colored:
                self.marked.setdefault(ref_id, imgui.get_cursor_screen_pos().y)

        monkeypatch.setattr(self.jump, "mark", marking)
        monkeypatch.setattr(imgui, "table_set_bg_color", set_color)
        render = window.draw

        def draw() -> None:
            if imgui.begin_child("##area", imgui.ImVec2(*self.size)):
                render()
            imgui.end_child()

        window.draw = draw

    def add(self, app: Any) -> int:
        node = self.window.add("Device", app)
        self.window.select(node)
        return node

    def button(self) -> int:
        """A push button with two channels, each a module."""
        (app,) = load(_fixture()).applications.values()
        return self.add(cast("Any", app))

    def highlighted(self) -> dict[str, float]:
        self.marked.clear()
        self.window.frames()
        return dict(self.marked)

    def page(self, node: int) -> str:
        return self.window.pages[parameter_widgets._selected_pages[node]]  # pyright: ignore[reportPrivateUsage]

    def open_menu(self, node: int, com_object: str) -> None:
        """Open "Controlled by Parameters" in the menu of a group object."""
        window = self.window
        window.click("editor_tab_gos")
        # The name is in the column after the one with the check box.
        _left, top, right, bottom = window.rects[f"##sel_{node}_{com_object}"]
        window.rects["name"] = (right + 60, top, right + 80, bottom)
        window.click("name", button=RIGHT)
        window.click(WIDGET_S.GROUP_OBJECTS_CTX_CONTROLLED_BY)

    def choose(self, text: str) -> None:
        self.window.click(text)


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Editor]:
    real = imgui.begin_menu
    with open_window(tmp_path, monkeypatch) as window:

        def begin_menu(label: str, *args: Any) -> bool:
            low = imgui.get_cursor_screen_pos()
            result = real(label, *args)
            window.rects[label] = (low.x, low.y, low.x + 60, low.y + 12)
            return result

        monkeypatch.setattr(imgui, "begin_menu", begin_menu)
        items = imgui.menu_item

        def menu_item(label: str, *args: Any) -> Any:
            result = items(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            window.rects[label.partition("###")[0]] = (low.x, low.y, high.x, high.y)
            return result

        monkeypatch.setattr(imgui, "menu_item", menu_item)
        yield _Editor(window, monkeypatch)


def test_the_menu_lists_the_parameters_below_their_page(editor: _Editor) -> None:
    node = editor.button()
    editor.open_menu(node, _STATUS)
    window = editor.window
    window.frames()
    listed = [text for text in window.rects if text.startswith("Function: ")]
    assert listed == ["Function: Switching"]
    # Once above the three parameters of the same page.
    assert window.texts.count(f"Channel 2 (...) > {_PAGE}") == 1
    assert (
        window.rects["Function: Switching"][1] < window.rects["When pressed: TOGGLE"][1]
    )


def test_a_click_opens_the_page_and_highlights_the_parameter(editor: _Editor) -> None:
    node = editor.button()
    assert editor.page(node) != _PAGE
    editor.open_menu(node, _STATUS)
    editor.choose("Function: Switching")
    assert editor.page(node) == _PAGE
    assert set(editor.highlighted()) == {_FUNCTION}
    editor.now += 1.9
    assert set(editor.highlighted()) == {_FUNCTION}
    editor.now += 0.2
    assert editor.highlighted() == {}


def test_a_search_that_hides_the_parameter_is_cleared(editor: _Editor) -> None:
    node = editor.button()
    editor.window.panel._param_filter = "nothing has this text"
    editor.window.frames(2)
    editor.open_menu(node, _STATUS)
    editor.choose("Function: Switching")
    assert editor.window.panel._param_filter == ""
    assert editor.page(node) == _PAGE
    assert set(editor.highlighted()) == {_FUNCTION}


def test_the_narrow_layout_opens_the_page_too(editor: _Editor) -> None:
    editor.size = (380.0, 660.0)
    node = editor.button()
    editor.open_menu(node, _STATUS)
    editor.choose("Function: Switching")
    assert editor.window.pages == {}  # a drop-down, not the page tree
    selected = parameter_widgets._selected_pages[node]  # pyright: ignore[reportPrivateUsage]
    assert _CHANNEL in selected
    assert set(editor.highlighted()) == {_FUNCTION}


def test_the_menu_evaluates_the_device_once_and_changes_nothing(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    real = DynamicUI.parameters_controlling

    def counted(self: DynamicUI, ref_id: str) -> list[str]:
        asked.append(ref_id)
        return real(self, ref_id)

    monkeypatch.setattr(DynamicUI, "parameters_controlling", counted)
    node = editor.button()
    device, steps = editor.window.device(node), editor.window.steps
    shown = device.get_ui()
    editor.open_menu(node, _STATUS)
    editor.window.frames(20)
    assert asked == [_STATUS]
    assert editor.window.steps == steps
    assert editor.window.device(node) is device and device.get_ui() is shown
    # An edit made meanwhile, as over MCP, may change the list.
    other = _CHANNEL.replace("M-200", "M-100")
    editor.window.project.set_param(device, f"{other}_UP-3_R-6", "1")
    editor.window.frames(5)
    assert asked == [_STATUS, _STATUS]
    assert "When pressed: TOGGLE" in editor.window.rects


def test_an_object_that_depends_on_nothing_says_so(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        group_objects_widgets, "controlling_parameters", lambda *_args: []
    )
    node = editor.button()
    editor.open_menu(node, _STATUS)
    editor.window.frames()
    assert WIDGET_S.GROUP_OBJECTS_NOT_CONTROLLED in editor.window.texts


@pytest.mark.parametrize("size", [(980.0, 660.0), (380.0, 660.0), (380.0, 300.0)])
def test_the_page_scrolls_to_the_parameter(
    editor: _Editor, size: tuple[float, float]
) -> None:
    editor.size = size
    node = editor.add(application(many=60))
    last = ref(159)
    editor.jump.show(node, last)
    editor.window.frames(4)
    top = editor.highlighted()[last]
    assert 0 < top < 20 + size[1]
    # Once: the user can scroll away.
    page = next(
        window
        for window in imgui.get_current_context().windows
        if "##page_content" in window.name
    )
    page.scroll = imgui.ImVec2(0, 0)
    editor.window.frames(3)
    assert page.scroll.y == 0


def test_a_jump_is_forgotten_with_another_device(editor: _Editor) -> None:
    first = editor.add(application())
    second = editor.add(application())
    editor.window.click("editor_tab_gos")
    editor.jump.show(first, MODE)
    editor.window.frames(2)
    editor.window.select(first)
    assert editor.highlighted() == {}
    assert editor.window.panel._tab == "###editor_tab_gos"
    assert second != first


def test_a_parameter_hidden_meanwhile_is_forgotten(editor: _Editor) -> None:
    node = editor.add(application())
    selected = editor.page(node)
    editor.jump.show(node, f"{APP}_P-99_R-99")
    editor.window.frames(3)
    assert editor.page(node) == selected
    assert editor.jump.wanted(node) is None


def test_the_plugins_parameters_are_not_jumped_to(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tab asks first whether to edit them without the plugin."""
    from editor_gui.plugins.project.ui import configure

    monkeypatch.setattr(configure, "parameters_in_plugin", lambda _device: True)
    node = editor.add(application())
    editor.jump.show(node, MODE)
    editor.window.frames(3)
    assert S.PLUGIN_PARAMETERS_TEXT in editor.window.texts
    editor.window.click(S.PLUGIN_PARAMETERS_EDIT_ANYWAY)
    assert editor.highlighted() == {}


def test_a_parameter_in_a_closed_block_of_a_grid_is_shown(editor: _Editor) -> None:
    def parameter(ref_id: str, cell: str | None = None) -> UiParameter:
        return UiParameter(
            ref_id=ref_id, label=ref_id, value="", widget=TextWidget(), cell=cell
        )

    grid = UiParameterBlock(
        id="PB-2",
        inline=True,
        layout=ParameterBlockLayout.GRID,
        children=(
            parameter("in a cell", "1,1"),
            UiParameterBlock(
                id="PB-3", text="Closed", cell="2,1", children=(parameter("inside"),)
            ),
        ),
    )
    nodes: list[Any] = [UiParameterBlock(id="PB-1", text="Page", children=(grid,))]
    device: Any = SimpleNamespace(
        node_id=77, param_errors={}, param_inputs={}, app=None, order_number=""
    )
    jump: ParameterJump = editor.jump
    editor.window.draw = lambda: parameter_widgets.render_ui_tree(
        device, nodes, lambda *_args: None, jump=jump
    )
    editor.window.frames(2)
    for wanted in ("in a cell", "inside"):
        jump.show(77, wanted)
        editor.window.frames(3)
        assert set(editor.highlighted()) == {wanted}
