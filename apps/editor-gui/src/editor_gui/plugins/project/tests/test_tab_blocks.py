"""The blocks of manufacturers' tabs drawn headless and used with the mouse and the keyboard: what
goes back to the tab, and what only the window keeps."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator
from dataclasses import replace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui import tab_blocks as ui
from editor_gui.plugins.project.ui.tab_blocks import BlockDrawer, Discard
from xknxeditor.app.plugins.project.tab_blocks import (
    ActionView,
    CellView,
    ChoiceView,
    ColumnView,
    InputValue,
    InputView,
    RowView,
    TableView,
)

LEVEL = InputView("level", "int", "Level (%)", 40, 0, 100, (), "")
LAMP = InputView("lamp", "bool", "", False, 0, 1, (), "")
MODE = InputView("mode", "choice", "", 1, 0, 0, (ChoiceView(2, "Night", "Dark"),), "")
IDENTIFY = ActionView("identify", "Identify", True, "", (), "Lets it blink")


def row(key: str, *, selected: bool = False) -> RowView:
    return RowView(
        key,
        f"Output {key}",
        selected,
        (
            CellView("level", "", LEVEL, True),
            CellView("lamp", "", LAMP, True),
            CellView("mode", "Day", MODE, True, note="Set by hand"),
            CellView("identify", "", None, False, action=IDENTIFY),
        ),
    )


TABLE = TableView(
    "outputs",
    "Outputs",
    (
        ColumnView("level", "Level"),
        ColumnView("lamp", "Lamp"),
        ColumnView("mode", "Mode", (ChoiceView(1, "Day"),)),
        ColumnView("identify", ""),
    ),
    (row("a"), row("b", selected=True)),
    selection="Output b",
    selected="b",
    actions=(ActionView("switch", "Switch", True, "", ()),),
    apply=ActionView("write", "Write", False, "Nothing was changed", ()),
    can_discard=True,
)


class Screen:
    """Draws with a :class:`BlockDrawer` and uses what it shows, found by its label and its place
    among those with the same one. ``used`` is what came back."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.used: list[tuple[object, ...]] = []
        self.typed: dict[Hashable, str] = {}
        self.tooltips: list[str] = []
        self.page: Hashable = "page"
        self.rows_of: Hashable = None
        self.selectable = True
        self.draw: Callable[[BlockDrawer], None] = lambda drawer: drawer.table(TABLE)
        self._items: list[tuple[str, imgui.ImVec2]] = []
        for module, name in (
            (imgui, "button"),
            (imgui, "selectable"),
            (imgui, "separator_text"),
            (imgui, "input_text"),
            (ui, "checkbox"),
            (ui, "number_field"),
            (ui, "begin_combo"),
            (ui, "combo_entry"),
        ):
            self._record(monkeypatch, module, name)
        real = imgui.set_tooltip

        def set_tooltip(text: str) -> None:
            self.tooltips.append(text)
            real(text)

        monkeypatch.setattr(imgui, "set_tooltip", set_tooltip)

    def _record(self, monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> None:
        real = getattr(module, name)

        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            middle = imgui.ImVec2(low.x + 10, (low.y + high.y) / 2)
            self._items.append((label, middle))
            return result

        monkeypatch.setattr(module, name, call)

    def frame(self, count: int = 1) -> None:
        drawer = BlockDrawer(
            run=lambda *keys: self.used.append(("run", *keys)),
            edit=lambda *keys: self.used.append(("edit", *keys)),
            enter=self._enter,
            select=self._select if self.selectable else None,
            discard=Discard("Discard", lambda key: self.used.append(("discard", key))),
            typed=self.typed,
            page=self.page,
            rows_of=self.rows_of,
        )
        for _ in range(count):
            self._items.clear()
            self.tooltips.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.get_io().display_size)
            imgui.begin("Device")
            self.draw(drawer)
            imgui.end()
            imgui.render()

    def _enter(self, action: str, key: str, value: InputValue | None) -> None:
        self.used.append(("enter", action, key, value))

    def _select(self, table: str, key: str) -> None:
        self.used.append(("select", table, key))

    def labels(self) -> list[str]:
        return [label for label, _ in self._items]

    def hover(self, label: str, index: int = 0) -> None:
        self.frame(3)
        at = [place for found, place in self._items if found == label][index]
        imgui.get_io().add_mouse_pos_event(at.x, at.y)
        self.frame(20)

    def click(self, label: str, index: int = 0) -> None:
        self.hover(label, index)
        for down in (True, False):
            imgui.get_io().add_mouse_button_event(0, down)
            self.frame()

    def type(self, text: str) -> None:
        imgui.get_io().add_input_characters_utf8(text)
        self.frame(2)


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> Iterator[Screen]:
    with imgui_context():
        imgui.get_io().delta_time = 0.05
        yield Screen(monkeypatch)


def test_what_is_used_comes_back_with_its_keys(screen: Screen):
    screen.click("Identify", 1)
    screen.click("##value")
    screen.click("Output a")
    screen.click("Switch")
    screen.click("Discard")
    assert screen.used == [
        ("run", "identify", "b"),
        ("edit", "outputs", "a", "lamp", True),
        ("select", "outputs", "a"),
        ("run", "switch", "b"),
        ("discard", "outputs"),
    ]


def test_a_button_that_is_off_says_why(screen: Screen):
    screen.click("Write")
    assert screen.used == []
    assert screen.tooltips == ["Nothing was changed"]
    screen.hover("Identify")
    assert screen.tooltips == ["Lets it blink"]


def test_a_cell_that_cannot_be_changed_still_tells_its_note(screen: Screen):
    cells = tuple(replace(cell, editable=False) for cell in row("a").cells)
    table = replace(TABLE, rows=(replace(row("a"), cells=cells),))
    screen.draw = lambda drawer: drawer.table(table)
    screen.click("##value")
    screen.click("##mode")
    assert screen.used == []
    assert screen.tooltips == ["Set by hand"]


def test_a_number_out_of_range_stays_with_its_row(screen: Screen):
    screen.click("##level")
    screen.type("400")
    assert screen.used[-1] == ("edit", "outputs", "a", "level", None)
    assert list(screen.typed.values()) == ["400"]
    # The rows of another channel have the same keys.
    (key,) = screen.typed
    screen.rows_of = 1
    screen.click("##level")
    screen.type("500")
    assert screen.typed[key] == "400"
    assert sorted(screen.typed.values()) == ["400", "500"]


def test_tables_and_pages_with_the_same_rows_are_kept_apart(screen: Screen):
    # As after a number that was refused: the field shows what was typed, and the range below it.
    level = replace(row("a").cells[0], input=replace(LEVEL, value=None))
    first = replace(row("a"), cells=(level, *row("a").cells[1:]))
    outputs = replace(TABLE, rows=(first,))
    inputs = replace(outputs, key="inputs", title="Inputs")

    def draw(drawer: BlockDrawer) -> None:
        drawer.table(outputs)
        drawer.table(inputs)

    screen.draw = draw
    screen.click("##number")
    screen.type("400")
    screen.click("##number", 1)
    screen.type("500")
    screen.click("##value", 1)
    assert screen.used[-1] == ("edit", "inputs", "a", "lamp", True)
    screen.click("Identify", 1)
    assert screen.used[-1] == ("run", "identify", "a")
    screen.page = "other page"
    screen.click("##number")
    screen.type("600")
    assert sorted(screen.typed.values()) == ["", "400", "500", "600"]


def test_each_table_keeps_its_own_column_widths(
    screen: Screen, monkeypatch: pytest.MonkeyPatch
):
    # imgui stores the widths by the id of the table.
    ids: list[int] = []
    headers = ui.data_table_headers

    def draw_headers() -> None:
        ids.append(imgui.internal.get_current_table().id_)
        headers()

    def draw(drawer: BlockDrawer) -> None:
        drawer.table(TABLE)
        drawer.table(replace(TABLE, key="inputs", title="Inputs"))

    monkeypatch.setattr(ui, "data_table_headers", draw_headers)
    screen.draw = draw
    screen.frame()
    assert len(ids) == len(set(ids)) == 2


def test_nothing_to_discard(screen: Screen):
    screen.draw = lambda drawer: drawer.table(replace(TABLE, can_discard=False))
    screen.click("Discard")
    assert screen.used == []


def test_a_number_beside_a_button(screen: Screen):
    dim = ActionView("dim", "Dim", True, "", (LEVEL,))
    screen.draw = lambda drawer: drawer.action(dim)
    screen.click("##level")
    screen.type("7")
    screen.click("Dim")
    assert ("enter", "dim", "level", 7) in screen.used
    assert screen.used[-1] == ("run", "dim", None)


def test_a_list_opens_without_the_tooltip_of_its_field_over_it(screen: Screen):
    screen.hover("##mode")
    assert screen.tooltips == ["Set by hand"]
    screen.click("##mode")
    assert {"Dark", "Night##2"} <= set(screen.labels())
    assert screen.tooltips == []


def test_the_choices_of_a_column_and_of_its_cell(screen: Screen):
    screen.click("##mode")
    screen.click("Night##2")
    assert screen.used == [("edit", "outputs", "a", "mode", 2)]


@pytest.mark.parametrize("again", [False, True])
def test_the_current_choice_counts_only_where_it_does_something(
    screen: Screen, again: bool
):
    cell = CellView("mode", "Day", replace(MODE, again=again), True)
    table = replace(
        TABLE, columns=(TABLE.columns[2],), rows=(RowView("a", "A", False, (cell,)),)
    )
    screen.draw = lambda drawer: drawer.table(table)
    screen.click("##mode")
    screen.click("Day##1")
    assert screen.used == ([("edit", "outputs", "a", "mode", 1)] if again else [])


def test_rows_are_only_text_where_none_can_be_selected(screen: Screen):
    screen.selectable = False
    screen.frame(2)
    assert "Output a" not in screen.labels()
    assert "Identify" in screen.labels()
