"""The details of a building, floor, room, trade, function, area, line, segment, group and group
address in the Device tab, used with mouse and keyboard: each field changes the element shown in
one undo step, and a text being typed never goes to another element."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.plugins.project import plugin as plugin_module
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import element_details, name_focus
from editor_gui.strings import get_locale, in_locale, set_locale
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.widgets.finished_edit import (
    _entered,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.widgets.tests._field_input import Fields, fields
from xknxeditor.app.plugins.project.element_status import status_label, usage_label
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.models import Area, Space

__all__ = ["fields"]

Element = tuple[str, int]
_STATED = ("building", "floor", "room", "trade", "function", "area", "line", "segment")


def _made(value: int | None) -> int:
    assert value is not None
    return value


class Window:
    """The Device tab of a project with one element of each kind, drawn as the editor does."""

    def __init__(self, fields: Fields, ctx: McpContext, tmp_path: Path) -> None:
        self.fields = fields
        self.ctx = ctx
        self.tmp_path = tmp_path
        self.project: ProjectService = ctx.api.project
        self.project.new(tmp_path / "p.xknx")
        self.plugin: Any = _build_project_plugin(ctx.api)
        self.elements = self.create()
        fields.draw = self.plugin._render_device

    def create(self) -> dict[str, Element]:
        p = self.project
        building = p.get_space_tree()[0].id
        floor = _made(p.create_space(building, "Floor", "Floor"))
        room = _made(p.create_space(floor, "Room", "Living"))
        area = _made(p.create_area(5, "House"))
        line = _made(p.create_line(area, 3, "Line"))
        main = _made(p.create_group_range(None, "Main", 5))
        middle = _made(p.create_group_range(main, "Middle", 2))
        return {
            "building": ("space", building),
            "floor": ("space", floor),
            "room": ("space", room),
            "trade": ("trade", _made(p.create_trade(None, "Trade"))),
            "function": ("function", _made(p.create_function(room, "FT-1", "Light"))),
            "area": ("area", area),
            "line": ("line", line),
            "segment": ("segment", _made(p.add_segment(line, "Part"))),
            "main group": ("group_range", main),
            "middle group": ("group_range", middle),
            "group address": (
                "group_address",
                _made(p.create_group_address("5/2/7", "Lamp")),
            ),
        }

    def choose(self, element: Element) -> None:
        """Select an element, as a click in a tree does."""
        kind, element_id = element
        if kind == "space":
            self.project.selected_space_id = element_id
        else:
            self.project.select_element(kind, element_id)

    def show(self, name: str) -> Element:
        element = self.elements[name]
        self.choose(element)
        self.fields.frames(3)
        return element

    def stored(self, element: Element) -> Any:
        kind, element_id = element
        found: Any = (
            self.project.find_space(element_id)
            if kind == "space"
            else self.project.element_details(kind, element_id)
        )
        assert found is not None
        return found

    def value(self, element: Element, field: str) -> Any:
        if field == "status":
            return self.project.completion_status(*element)
        names = {"domain": "domain_address", "dpt": "datapoint_type"}
        return getattr(self.stored(element), names.get(field, field))

    def steps(self) -> int:
        return len(self.project.history())

    def item(self, element: Element, field: str) -> str:
        return f"##{'space' if element[0] == 'space' else 'element'}_{field}"

    def begin(self, item: str, text: str) -> None:
        """Type ``text`` in place of a field's text, without leaving the field."""
        self.fields.edit(item)
        self.fields.type(text)

    def tab_to(self, item: str) -> None:
        """Reach the item with the Tab key from the name field."""
        self.fields.edit(self.item(self._shown(), "name"))
        for _ in range(30):
            if item in focused:
                return
            self.fields.key(imgui.Key.tab)
        raise AssertionError(f"{item} is not reached with Tab")

    def _shown(self) -> Element:
        space_id = self.project.selected_space_id
        element = self.project.selected_element
        if space_id is not None:
            return ("space", space_id)
        assert element is not None
        return element

    def pick(self, item: str, entry: str, by: str) -> None:
        """Choose the entry whose label begins with ``entry`` in the drop-down ``item``."""
        if by == "mouse":
            self.fields.click(item)
            self.fields.click(self._entry(entry))
            return
        self.tab_to(item)
        self.fields.key(imgui.Key.space)
        self.fields.frames(3)
        wanted = self._entry(entry)
        # From the first entry down to the one wanted.
        self.fields.key(imgui.Key.home)
        for _ in range(40):
            if wanted in focused:
                break
            self.fields.key(imgui.Key.down_arrow)
        assert wanted in focused
        self.fields.key(imgui.Key.space)
        self.fields.frames(3)

    def _entry(self, text: str) -> str:
        return next(
            label for label in self.fields.rects if label.startswith(f"{text}##")
        )


# The items that had the keyboard in the last frame, and the texts and choices drawn in it.
focused: set[str] = set()
shown: dict[str, Any] = {}
texts: list[str] = []


@pytest.fixture
def window(
    fields: Fields, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Window]:
    def noted(real: Callable[..., Any], is_input: bool) -> Callable[..., Any]:
        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            fields.rects[label] = (low.x, low.y, high.x, high.y)
            (focused.add if imgui.is_item_focused() else focused.discard)(label)
            if is_input:
                shown[label] = result[1]
            elif args:
                shown[label] = args[0]
            return result

        return item

    for name in ("input_text", "input_text_with_hint", "input_text_multiline"):
        monkeypatch.setattr(imgui, name, noted(getattr(imgui, name), True))
    for name in ("begin_combo", "checkbox", "selectable", "button", "text_link"):
        monkeypatch.setattr(imgui, name, noted(getattr(imgui, name), False))

    def text_noted(real: Callable[..., Any], index: int) -> Callable[..., Any]:
        def draw(*args: Any) -> Any:
            texts.append(args[index])
            return real(*args)

        return draw

    monkeypatch.setattr(imgui, "text_colored", text_noted(imgui.text_colored, 1))
    monkeypatch.setattr(imgui, "text_disabled", text_noted(imgui.text_disabled, 0))
    monkeypatch.setattr(imgui, "text_wrapped", text_noted(imgui.text_wrapped, 0))
    for noted_items in (focused, shown, texts, _entered):
        noted_items.clear()
    made = Window(fields, _build_ctx(tmp_path), tmp_path)
    yield made
    made.project.close()


# --- each field of each kind of element ------------------------------------------------------

_ENTRIES = [
    *(
        (name, "name", "New name")
        for name in (*_STATED, "main group", "middle group", "group address")
    ),
    *(
        (name, "description", "Seen from the street")
        for name in (*_STATED, "main group", "middle group", "group address")
    ),
    *((name, "number", "0.07") for name in ("building", "floor", "room", "trade")),
    ("area", "address", "6"),
    ("line", "address", "4"),
    ("main group", "address", "6"),
    ("middle group", "address", "3"),
    ("group address", "address", "5/2/8"),
    ("group address", "dpt", "DPST-1-1"),
]


@pytest.mark.parametrize("way", ["mouse", "keyboard"])
@pytest.mark.parametrize(("name", "field", "text"), _ENTRIES)
def test_a_text_is_stored_for_the_element_in_one_step(
    window: Window, name: str, field: str, text: str, way: str
) -> None:
    element = window.show(name)
    before = window.value(element, field)
    others = {n: window.stored(e).name for n, e in window.elements.items() if n != name}
    steps = window.steps()
    item = window.item(element, field)
    if way == "mouse":
        window.begin(item, text)
        assert window.value(element, field) == before
        # Left with a click beside it.
        window.fields.rects["beside"] = (450.0, 650.0, 451.0, 651.0)
        imgui.get_io().add_mouse_pos_event(450.0, 650.0)
        window.fields.frames(2)
        window.fields.button(True)
        window.fields.button(False)
    else:
        window.tab_to(item)
        window.fields.type(text)
        window.fields.key(imgui.Key.tab)
        if field == "description":
            # The Tab key leaves this field too.
            assert "\t" not in window.value(element, field)
    window.fields.frames(3)
    assert window.value(element, field) == text
    assert shown[item] == text
    assert window.steps() == steps + 1
    assert {
        n: window.stored(e).name for n, e in window.elements.items() if n != name
    } == others
    assert window.project.undo()
    window.fields.frames(3)
    assert window.value(element, field) == before
    assert shown[item] == before


@pytest.mark.parametrize("way", ["mouse", "keyboard"])
@pytest.mark.parametrize("name", _STATED)
def test_a_status_is_chosen_in_one_step(window: Window, name: str, way: str) -> None:
    element = window.show(name)
    steps = window.steps()
    window.pick(window.item(element, "status"), status_label("Tested"), way)
    assert window.value(element, "status") == "Tested"
    assert window.steps() == steps + 1
    assert window.project.undo()
    assert window.value(element, "status") == "Undefined"


@pytest.mark.parametrize("way", ["mouse", "keyboard"])
def test_a_room_s_use_and_current_line_are_chosen_in_one_step_each(
    window: Window, way: str
) -> None:
    room = window.show("room")
    steps = window.steps()
    entries = window.project.line_choices()
    line_id, line_text = next(c for c in entries if c[0] == window.elements["line"][1])
    window.pick("##space_current_line", line_text, way)
    assert window.stored(room).default_line_id == line_id
    assert shown["##space_current_line"] == line_text
    assert window.steps() == steps + 1
    window.pick("##space_current_line", S.CURRENT_LINE_NONE, way)
    assert window.stored(room).default_line_id is None
    assert window.steps() == steps + 2
    # The use with the keyboard; the list is long, so the mouse takes one of the first.
    from xknxeditor.app.plugins.project.element_status import usage_options

    usage, text = usage_options()[2]
    window.pick("##space_usage", text, way)
    assert window.stored(room).usage == usage
    assert window.steps() == steps + 3
    window.pick("##space_usage", "-", way)
    assert window.stored(room).usage == ""
    assert window.steps() == steps + 4


def _functions(window: Window) -> list[str]:
    """The functions in the details of a group address, as shown."""
    return [
        label.partition("##")[0]
        for label in window.fields.rects
        if "##element_function" in label
    ]


def test_a_group_address_shows_its_functions_and_opens_them(window: Window) -> None:
    project = window.project
    _kind, address = window.show("group address")
    assert _functions(window) == []
    _kind, light = window.elements["function"]
    _kind, building = window.elements["building"]
    project.rename_space(building, "House")
    _kind, floor = window.elements["floor"]
    hall = _made(project.create_space(floor, "Room", "Hall"))
    scene = _made(project.create_function(hall, "FT-0", "Scene"))
    project.add_function_group_address(light, address, "SwitchOnOff")
    project.add_function_group_address(light, address, "InfoOnOff")
    project.add_function_group_address(scene, address)
    window.fields.frames(3)
    # What it is for in each, and the room.
    # In the order of the Buildings tree.
    assert _functions(window) == ["Scene", "Light (Switching)", "Light (State)"]
    texts.clear()
    window.fields.frames()
    assert [t for t in texts if t.startswith("House")] == [
        "House > Floor > Hall",
        "House > Floor > Living",
        "House > Floor > Living",
    ]
    with in_locale("de"):
        window.fields.frames(3)
        assert _functions(window)[1] == "Light (Schalten)"
    window.fields.frames(3)
    steps = window.steps()
    window.fields.click(next(r for r in window.fields.rects if r.startswith("Scene")))
    assert project.take_requested_building_element() == ("function", scene)
    assert project.take_focus_buildings()
    # Only shown: nothing changes in the project.
    assert window.steps() == steps


def test_the_functions_of_a_group_address_follow_the_project(window: Window) -> None:
    project = window.project
    _kind, address = window.show("group address")
    _kind, light = window.elements["function"]
    link = _made(project.add_function_group_address(light, address, "SwitchOnOff"))
    project.rename_function(light, "Lamp")
    window.fields.frames(3)
    assert _functions(window) == ["Lamp (Switching)"]
    project.remove_function_group_address(link)
    window.fields.frames(3)
    assert _functions(window) == []


@pytest.mark.parametrize("name", ["building", "floor"])
def test_only_a_room_has_a_use(window: Window, name: str) -> None:
    window.show(name)
    assert "##space_name" in window.fields.rects
    assert "##space_usage" not in window.fields.rects


def test_every_status_and_every_use_can_be_chosen(window: Window) -> None:
    from xknxeditor.app.plugins.project.element_status import (
        status_options,
        usage_options,
    )

    room = window.show("room")
    for status, text in [*status_options()[1:], status_options()[0]]:
        window.pick("##space_status", text, "keyboard")
        assert window.value(room, "status") == status
        assert shown["##space_status"] == text
    for usage, text in usage_options()[1:]:
        window.pick("##space_usage", text, "keyboard")
        assert window.stored(room).usage == usage
        assert shown["##space_usage"] == text


@pytest.mark.parametrize("way", ["mouse", "keyboard"])
def test_the_medium_and_the_domain_address(window: Window, way: str) -> None:
    line = window.show("line")
    window.project.remove_segment(window.elements["segment"][1])
    steps = window.steps()
    window.pick("##element_medium", "PL", way)
    assert window.value(line, "medium") == "MT-1"
    assert window.steps() == steps + 1
    window.fields.enter("77", "##element_domain")
    assert window.value(line, "domain") == "77"
    assert window.steps() == steps + 2
    new = f"{S.DOMAIN_ADDRESS_GENERATE}##element_domain_new"
    if way == "mouse":
        window.fields.click(new)
    else:
        window.tab_to(new)
        window.fields.key(imgui.Key.space)
    window.fields.frames(3)
    generated = window.value(line, "domain")
    assert generated not in ("", "77")
    assert shown["##element_domain"] == generated
    assert window.steps() == steps + 3


@pytest.mark.parametrize("way", ["mouse", "keyboard"])
@pytest.mark.parametrize(
    ("name", "item", "field"),
    [
        ("group address", "##element_central", "central"),
        (
            "group address",
            "##element_written_elsewhere",
            "written_by_another_program",
        ),
        (
            "middle group",
            "##element_written_elsewhere",
            "written_by_another_program",
        ),
        ("main group", "##element_written_elsewhere", "written_by_another_program"),
    ],
)
def test_a_box_is_ticked_in_one_step(
    window: Window, name: str, item: str, field: str, way: str
) -> None:
    element = window.show(name)
    steps = window.steps()
    for expected in (True, False):
        if way == "mouse":
            window.fields.click(item)
        else:
            window.tab_to(item)
            window.fields.key(imgui.Key.space)
        assert window.value(element, field) is expected
    assert window.steps() == steps + 2


@pytest.mark.parametrize("name", ["main group", "middle group", "group address"])
def test_the_security_is_chosen_in_one_step(window: Window, name: str) -> None:
    element = window.show(name)
    steps = window.steps()
    window.pick("##element_security", S.SECURITY_FORCED_OFF, "mouse")
    assert window.value(element, "security") == "Off"
    assert window.steps() == steps + 1


def test_the_data_type_is_chosen_from_the_master_data(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = {"DPST-1-1": "1.001 Switch", "DPST-5-1": "5.001 Percentage"}
    monkeypatch.setattr(plugin_module, "shown_master_names", lambda _master: names)
    element = window.show("group address")
    steps = window.steps()
    window.fields.click("##element_dpt")
    window.fields.frames(3)
    entry = next(i for i in window.fields.rects if i.endswith("##DPST-5-1"))
    window.fields.click(entry)
    assert window.value(element, "dpt") == "DPST-5-1"
    assert window.steps() == steps + 1


def test_blanks_around_a_number_or_a_name_are_no_change(window: Window) -> None:
    for name in ("room", "trade"):
        element = window.show(name)
        for field, text in (("number", "12"), ("name", "Hall")):
            item = window.item(element, field)
            window.fields.enter(text, item)
            steps = window.steps()
            window.fields.enter(f" {text} ", item)
            window.fields.frames(3)
            assert window.value(element, field) == text
            assert shown[item] == text
            assert window.steps() == steps


@pytest.mark.parametrize("name", ["building", "function"])
def test_a_space_and_a_function_keep_a_name(window: Window, name: str) -> None:
    element = window.show(name)
    window.fields.enter("Villa", window.item(element, "name"))
    steps = window.steps()
    window.fields.enter("", window.item(element, "name"))
    window.fields.frames(3)
    assert window.value(element, "name") == "Villa"
    assert shown[window.item(element, "name")] == "Villa"
    assert window.steps() == steps


# --- another element, project or language while a text is being typed ------------------------

_TYPED = [
    ("room", "name", "floor"),
    ("room", "description", "building"),
    ("room", "number", "floor"),
    ("floor", "name", "trade"),
    ("trade", "number", "room"),
    ("trade", "name", "function"),
    ("function", "description", "trade"),
    ("area", "name", "line"),
    ("line", "name", "area"),
    ("line", "address", "area"),
    ("area", "address", "main group"),
    ("segment", "name", "line"),
    ("main group", "address", "middle group"),
    ("middle group", "name", "main group"),
    ("group address", "address", "middle group"),
    ("group address", "description", "line"),
]


@pytest.mark.parametrize("clicked", [True, False], ids=["clicked", "elsewhere"])
@pytest.mark.parametrize(("name", "field", "next_name"), _TYPED)
def test_a_text_being_typed_stays_with_its_element(
    window: Window, name: str, field: str, next_name: str, clicked: bool
) -> None:
    element = window.elements[name]
    other = window.elements[next_name]
    other_before = window.stored(other)
    details = window.fields.draw

    def tree_and_details() -> None:
        # A tree drawn before the details, in a window of its own.
        imgui.end()
        imgui.set_next_window_pos(imgui.ImVec2(600, 0))
        imgui.begin("Tree")
        imgui.button("Other")
        if imgui.is_item_activated():
            window.choose(other)
        imgui.end()
        imgui.begin("Parameters")
        details()

    window.fields.draw = tree_and_details
    window.show(name)
    text = {"group address": "5/2/9"}.get(name, "7") if field == "address" else "Typed"
    window.begin(window.item(element, field), text)
    steps = window.steps()
    assert window.value(element, field) != text
    if clicked:
        # The field loses the focus in the frame the other element is selected in.
        window.fields.click("Other")
    else:
        # Over MCP or from another window: the field still has the focus.
        window.choose(other)
    window.fields.frames(4)
    assert window.value(element, field) == text
    assert window.steps() == steps + 1
    # What is typed next goes nowhere.
    for char in "abc":
        imgui.get_io().add_input_character(ord(char))
    window.fields.key(imgui.Key.enter)
    window.fields.frames(3)
    # A renumbered area or group shows in the address of what is below it only.
    after = window.stored(other)
    assert (after.name, after.description) == (
        other_before.name,
        other_before.description,
    )
    assert window.steps() == steps + 1
    assert shown[window.item(other, "name")] == other_before.name


@pytest.mark.parametrize("name", [*_STATED, "main group", "group address"])
def test_a_text_typed_in_one_project_does_not_go_to_the_next(
    window: Window, name: str
) -> None:
    element = window.show(name)
    item = window.item(element, "name")
    window.begin(item, "Typed")
    window.project.new(window.tmp_path / "next.xknx")
    # The element of the same id in the other project, selected right away.
    window.elements = window.create()
    assert window.elements[name] == element
    window.choose(element)
    before = window.value(element, "name")
    steps = window.steps()
    window.fields.frames(2)
    window.fields.key(imgui.Key.enter)
    window.fields.frames(3)
    assert window.steps() == steps
    assert window.value(element, "name") == before
    assert shown[item] == before


def test_a_reason_does_not_go_to_the_next_project(window: Window) -> None:
    line = window.show("line")
    window.fields.enter("99", "##element_address")
    texts.clear()
    window.fields.frames()
    assert texts == [M.TOPOLOGY_ADDRESS_INVALID]
    window.project.new(window.tmp_path / "next.xknx")
    assert window.create()["line"] == line
    window.choose(line)
    texts.clear()
    window.fields.frames(3)
    assert "##element_address" in window.fields.rects
    assert texts == []


@pytest.fixture
def _language() -> Iterator[None]:
    before = get_locale()
    yield
    set_locale(before)


@pytest.mark.usefixtures("_language")
@pytest.mark.parametrize("name", ["room", "line"])
def test_the_language_changes_while_a_text_is_being_typed(
    window: Window, name: str
) -> None:
    element = window.show(name)
    item = window.item(element, "name")
    window.begin(item, "Kü")
    set_locale("de")
    window.fields.frames(3)
    imgui.get_io().add_input_character(ord("c"))
    window.fields.frames()
    window.fields.key(imgui.Key.enter)
    window.fields.frames(3)
    assert window.value(element, "name") == "Küc"
    window.choose(element)
    window.fields.frames(2)
    with in_locale("de"):
        expected = status_label("Undefined")
    assert shown[window.item(element, "status")] == expected


# --- deleted, renamed or renumbered elsewhere meanwhile --------------------------------------


@pytest.mark.parametrize("name", ["room", "trade", "function", "line", "segment"])
def test_the_element_is_deleted_while_a_text_is_being_typed(
    window: Window, name: str
) -> None:
    project = window.project
    element = window.show(name)
    remove = {
        "room": project.remove_space,
        "trade": project.remove_trade,
        "function": project.remove_function,
        "line": project.remove_line,
        "segment": project.remove_segment,
    }[name]
    window.begin(window.item(element, "name"), "Typed")
    remove(element[1])
    steps = window.steps()
    other = window.elements["building" if element[0] == "space" else "area"]
    window.choose(other)
    window.fields.frames(2)
    window.fields.key(imgui.Key.enter)
    window.fields.frames(3)
    assert window.steps() == steps
    assert window.stored(other).name != "Typed"
    # The step that is undone is the deletion.
    assert project.undo()
    assert window.stored(element).name != "Typed"


@pytest.mark.parametrize(
    ("name", "field", "rename", "elsewhere"),
    [
        ("room", "name", "rename_space", "Elsewhere"),
        ("room", "description", "set_space_description", "Elsewhere"),
        ("room", "number", "set_space_number", "Elsewhere"),
        ("function", "name", "rename_function", "Elsewhere"),
        ("group address", "name", "rename_group_address", "Elsewhere"),
        ("line", "address", "", "9"),
        ("area", "address", "", "9"),
        ("middle group", "address", "", "7"),
        ("group address", "address", "", "5/2/99"),
        ("group address", "dpt", "set_element_dpt", "DPST-5-1"),
    ],
)
def test_a_change_elsewhere_stays_when_the_typing_is_cancelled(
    window: Window, name: str, field: str, rename: str, elsewhere: str
) -> None:
    element = window.show(name)
    item = window.item(element, field)

    def change(text: str) -> None:
        if rename:
            getattr(window.project, rename)(element[1], text)
        else:
            assert window.project.set_element_address(*element, text) is None

    window.begin(item, "8")
    change(elsewhere)
    window.fields.frames(3)
    # The text being typed stays until the field is left.
    assert shown[item] == "8"
    steps = window.steps()
    window.fields.key(imgui.Key.escape)
    window.fields.frames(3)
    assert window.value(element, field) == elsewhere
    assert shown[item] == elsewhere
    assert window.steps() == steps


def test_a_name_typed_on_is_stored_after_a_change_elsewhere(window: Window) -> None:
    room = window.show("room")
    window.begin("##space_name", "Kitchen")
    window.project.rename_space(room[1], "Elsewhere")
    window.project.set_space_number(room[1], "3")
    window.fields.key(imgui.Key.enter)
    window.fields.frames(3)
    assert (window.stored(room).name, window.stored(room).number) == ("Kitchen", "3")
    assert shown["##space_number"] == "3"


# --- refused numbers and addresses -----------------------------------------------------------


def _in_use(address: str) -> str:
    return M.TOPOLOGY_ADDRESS_IN_USE.format(address=address)


def _no_group_address() -> str:
    return M.RANGE_ALLOWED.format(field=M.GA_ADDRESS, low="0/0/1", high="31/7/255")


@pytest.mark.parametrize(
    ("name", "field", "text", "reason"),
    [
        ("area", "address", "16", lambda: M.TOPOLOGY_ADDRESS_INVALID),
        ("area", "address", "", lambda: M.TOPOLOGY_ADDRESS_INVALID),
        ("area", "address", "1", lambda: _in_use("1")),
        ("line", "address", "16", lambda: M.TOPOLOGY_ADDRESS_INVALID),
        ("line", "address", "-1", lambda: M.TOPOLOGY_ADDRESS_INVALID),
        ("line", "address", "4", lambda: _in_use("4")),
        ("main group", "address", "32", lambda: M.GROUP_MAIN_NUMBER_INVALID),
        ("main group", "address", "6", lambda: _in_use("6")),
        ("middle group", "address", "8", lambda: M.GROUP_MIDDLE_NUMBER_INVALID),
        ("middle group", "address", "", lambda: M.GROUP_MIDDLE_NUMBER_INVALID),
        ("middle group", "address", "3", lambda: _in_use("5/3")),
        ("group address", "address", "5/2/256", lambda: _no_group_address()),
        ("group address", "address", "5/8/1", lambda: _no_group_address()),
        ("group address", "address", "5/2/8", lambda: _in_use("5/2/8 Neighbour")),
        ("group address", "address", "lamp", lambda: _no_group_address()),
        ("group address", "dpt", "nonsense", None),
    ],
)
def test_a_refused_entry_tells_why_and_shows_the_stored_value(
    window: Window,
    name: str,
    field: str,
    text: str,
    reason: Callable[[], str] | None,
) -> None:
    project = window.project
    # What has the addresses that are in use.
    _made(project.create_line(window.elements["area"][1], 4, "Neighbour"))
    main = _made(project.create_group_range(None, "Neighbour", 6))
    _made(project.create_group_range(main, "Below", 1))
    _made(project.create_group_range(window.elements["main group"][1], "Beside", 3))
    _made(project.create_group_address("5/2/8", "Neighbour"))
    element = window.show(name)
    before = window.value(element, field)
    steps = window.steps()
    item = window.item(element, field)
    window.fields.enter(text, item)
    texts.clear()
    window.fields.frames()
    told = list(texts)
    assert told == [reason()] if reason is not None else told
    assert told
    assert window.value(element, field) == before
    assert shown[item] == before
    assert window.steps() == steps
    # The reason goes once the field is entered again, and with another element.
    window.fields.edit(item)
    texts.clear()
    window.fields.frames()
    assert texts == []


def test_a_refused_domain_address_shows_the_stored_one(window: Window) -> None:
    line = window.show("line")
    window.project.remove_segment(window.elements["segment"][1])
    assert window.project.set_element_medium("line", line[1], "MT-1") is None
    window.fields.frames(3)
    before = window.value(line, "domain")
    window.fields.enter("999", "##element_domain")
    texts.clear()
    window.fields.frames()
    assert len(texts) == 1
    assert shown["##element_domain"] == before == window.value(line, "domain")
    # Not kept for the next element.
    area = window.elements["area"][1]
    other = _made(window.project.create_line(area, 7, "Other", "MT-1"))
    window.choose(("line", other))
    window.fields.frames(3)
    assert shown["##element_name"] == "Other"
    texts.clear()
    window.fields.frames()
    assert texts == []


def test_a_refused_multicast_address_shows_the_stored_one(window: Window) -> None:
    area = next(a for a in window.project.get_areas() if a.area_number == 0)
    window.elements["backbone"] = ("backbone", area.id)
    backbone = window.show("backbone")
    before = window.stored(backbone).multicast_address
    window.fields.enter("10.0.0.1", "##multicast")
    texts.clear()
    window.fields.frames()
    assert texts == [M.MULTICAST_ADDRESS_INVALID]
    assert shown["##multicast"] == before
    steps = window.steps()
    window.fields.enter("239.1.2.3", "##multicast")
    texts.clear()
    window.fields.frames()
    assert texts == []
    assert window.stored(backbone).multicast_address == "239.1.2.3"
    assert window.steps() == steps + 1


# --- values the editor does not know ---------------------------------------------------------


def _write(window: Window, model: type[Any], element_id: int, **values: Any) -> None:
    """Store values as an import does, without the checks of an edit."""
    svc: Any = window.project._svc  # pyright: ignore[reportPrivateUsage]
    session = svc._state(window.project.pid).session
    row = session.get(model, element_id)
    for name, value in values.items():
        setattr(row, name, value)
    session.commit()
    window.project._bump()  # pyright: ignore[reportPrivateUsage]


def test_an_unknown_use_and_status_stay_until_another_is_chosen(window: Window) -> None:
    room = window.elements["room"]
    _write(
        window,
        Space,
        room[1],
        usage="SU-999",
        usage_text="Observatory",
        completion_status="Paused",
    )
    window.show("room")
    assert shown["##space_usage"] == "Observatory"
    assert shown["##space_status"] == "Paused"
    # Opened, and the one shown chosen again: nothing changes. Another field is changed.
    steps = window.steps()
    window.pick("##space_usage", "Observatory", "keyboard")
    window.pick("##space_status", "Paused", "keyboard")
    assert window.steps() == steps
    window.fields.enter("12", "##space_number")
    space = window.stored(room)
    assert (space.usage, space.usage_text) == ("SU-999", "Observatory")
    assert window.value(room, "status") == "Paused"
    window.pick("##space_usage", "-", "keyboard")
    window.pick("##space_status", status_label("Editing"), "mouse")
    space = window.stored(room)
    assert (space.usage, space.usage_text) == ("", "")
    assert window.value(room, "status") == "Editing"
    assert window.project.undo() and window.project.undo()
    space = window.stored(room)
    assert (space.usage, space.usage_text) == ("SU-999", "Observatory")
    assert window.value(room, "status") == "Paused"


def test_an_unknown_status_of_an_area_stays(window: Window) -> None:
    area = window.elements["area"]
    _write(window, Area, area[1], completion_status="Paused")
    window.show("area")
    assert shown["##element_status"] == "Paused"
    window.fields.enter("Annex", "##element_name")
    assert window.value(area, "status") == "Paused"


def test_a_removed_current_line_shows_the_one_inherited(window: Window) -> None:
    room = window.elements["room"]
    line = window.elements["line"][1]
    window.project.set_space_default_line(room[1], line)
    window.show("room")
    assert shown["##space_current_line"].startswith("5.3")
    window.project.remove_line(line)
    window.fields.frames(3)
    current = window.project.current_line(room[1])
    expected = S.CURRENT_LINE_NONE
    if current is not None:
        expected = S.CURRENT_LINE_INHERITED.format(
            line=dict(window.project.line_choices())[current[0]], space=current[1].name
        )
    assert shown["##space_current_line"] == expected
    assert window.project.undo()
    window.fields.frames(3)
    assert shown["##space_current_line"].startswith("5.3")


# --- the same as over MCP --------------------------------------------------------------------


def _find(spaces: list[dict[str, Any]], space_id: int) -> dict[str, Any]:
    for space in spaces:
        if space["id"] == space_id:
            return space
        found = _find(space.get("children", []), space_id)
        if found:
            return found
    return {}


async def test_the_details_are_the_same_as_over_mcp(window: Window) -> None:
    project = window.project
    usage = "SU-4"
    room_id = window.elements["room"][1]
    project.set_space_usage(room_id, usage)
    middle = window.elements["middle group"][1]
    project.set_element_written_by_another_program("group_range", middle, True)
    project.set_element_dpt(window.elements["group address"][1], "DPST-1-1")
    for name, element in window.elements.items():
        if name in ("building", "floor", "room"):
            project.set_space_description(element[1], f"About the {name}")
            project.set_space_number(element[1], f"No. {name}")
        else:
            project.set_element_description(*element, f"About the {name}")
        if name in _STATED:
            project.set_completion_status(*element, "Editing")
    async with Client(build_server(window.ctx)) as client:
        for name, (kind, element_id) in window.elements.items():
            shown.clear()
            window.show(name)
            if kind == "space":
                over_mcp = _find(
                    (await _data(client, "project_spaces"))["items"], element_id
                )
                status = await _data(
                    client, "project_get_status", kind=kind, element_id=element_id
                )
                line = await _data(
                    client, "project_get_current_line", space_id=element_id
                )
                assert shown["##space_name"] == over_mcp.get("name", "")
                assert shown["##space_description"] == over_mcp["description"]
                assert shown["##space_number"] == over_mcp["number"]
                assert shown["##space_status"] == status_label(status["status"])
                assert line["line"] in shown["##space_current_line"]
                if name == "room":
                    assert over_mcp["usage"] == usage
                    assert shown["##space_usage"] == over_mcp["usage_text"]
                    assert over_mcp["usage_text"] == usage_label(usage)
                continue
            over_mcp = await _data(
                client, "project_get_element", kind=kind, element_id=element_id
            )
            assert shown["##element_name"] == over_mcp["name"]
            assert shown["##element_description"] == over_mcp["description"]
            assert ("##element_status" in shown) == ("status" in over_mcp)
            if "status" in over_mcp:
                assert shown["##element_status"] == status_label(over_mcp["status"])
            assert ("##element_address" in shown) == ("address" in over_mcp)
            if "address" in over_mcp:
                assert shown["##element_address"] == over_mcp["number"]
                assert over_mcp["address"].endswith(over_mcp["number"])
            if name == "trade":
                assert shown["##element_number"] == over_mcp.get("number", "")
            assert ("##element_medium" in shown) == ("medium" in over_mcp)
            if "medium" in over_mcp:
                assert shown["##element_medium"] == over_mcp["medium"]
            assert ("##element_security" in shown) == ("security" in over_mcp)
            if "security" in over_mcp:
                modes = dict(element_details.security_options())
                assert shown["##element_security"] == modes[over_mcp["security"]]
            marked = "##element_written_elsewhere"
            assert (marked in shown) == ("written_by_another_program" in over_mcp)
            if marked in shown:
                assert shown[marked] == bool(
                    over_mcp["written_by_another_program"]
                    or over_mcp["written_by_another_program_from"]
                )
            assert ("##element_central" in shown) == ("central" in over_mcp)
            if "central" in over_mcp:
                assert shown["##element_central"] is over_mcp["central"]
                assert shown["##element_dpt"] == over_mcp["datapoint_type"]
        # The group above marks the group address.
        assert over_mcp["written_by_another_program"] is False
        assert over_mcp["written_by_another_program_from"] == {
            "group_range_id": middle,
            "name": "Middle",
        }


async def test_an_address_is_refused_over_mcp_for_the_same_reason(
    window: Window,
) -> None:
    async with Client(build_server(window.ctx)) as client:
        for name, text in (("area", "1"), ("line", "16"), ("middle group", "8")):
            kind, element_id = window.show(name)
            window.fields.enter(text, "##element_address")
            texts.clear()
            window.fields.frames()
            (reason,) = texts
            with pytest.raises(Exception) as error:
                await _data(
                    client,
                    "project_set_number",
                    kind=kind,
                    element_id=element_id,
                    number=text,
                )
            assert reason.rstrip(".") in str(error.value)


def test_typing_in_another_window_goes_on_when_an_element_is_selected(
    window: Window,
) -> None:
    window.show("room")
    render = window.fields.draw
    typed = [""]

    def draw() -> None:
        render()
        imgui.end()
        imgui.set_next_window_pos(imgui.ImVec2(600, 0))
        imgui.begin("Tree")
        _, typed[0] = imgui.input_text("##filter", typed[0])

    window.fields.draw = draw
    window.fields.frames(3)
    window.begin("##filter", "ab")
    window.choose(window.elements["line"])
    window.fields.frames(3)
    imgui.get_io().add_input_character(ord("c"))
    window.fields.frames(2)
    assert typed == ["abc"]
    assert shown["##element_name"] == "Line"


# --- in the narrow panel of the default layout, where long labels wrap ----------------------


def _narrow(window: Window, width: float) -> None:
    """Show the details in a part of the window as narrow as the panel beside a notebook's."""
    draw = window.fields.draw

    def in_part() -> None:
        imgui.begin_child("narrow", imgui.ImVec2(width, 0))
        draw()
        imgui.end_child()

    window.fields.draw = in_part


@pytest.fixture
def german() -> Iterator[None]:
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


# 236 is what the default layout leaves at 1280 x 800; at 130 the labels stand above the fields.
@pytest.mark.usefixtures("german")
@pytest.mark.parametrize("width", [236.0, 130.0])
def test_f2_tab_and_leaving_a_field_in_a_narrow_panel(
    window: Window, width: float
) -> None:
    _narrow(window, width)
    group = window.show("main group")
    steps = window.steps()
    name_focus.request()
    window.fields.frames(4)
    assert "##element_name" in focused
    # All of the name is selected, so typing replaces it.
    for char in "Licht":
        imgui.get_io().add_input_character(ord(char))
        window.fields.frames()
    window.fields.key(imgui.Key.tab)
    window.fields.frames(3)
    assert window.value(group, "name") == "Licht"
    assert window.steps() == steps + 1
    reached: list[str] = []
    for _ in range(4):
        reached.append(next(iter(focused)))
        window.fields.key(imgui.Key.tab)
    assert reached == [
        "##element_address",
        "##element_description",
        "##element_written_elsewhere",
        "##element_security",
    ]


@pytest.mark.usefixtures("german")
@pytest.mark.parametrize("width", [236.0, 130.0])
def test_generate_new_and_a_refused_domain_address_in_a_narrow_panel(
    window: Window, width: float
) -> None:
    _narrow(window, width)
    line = window.show("line")
    window.project.remove_segment(window.elements["segment"][1])
    assert not window.project.set_element_medium(*line, "MT-1")
    window.fields.frames(3)
    window.fields.enter("77", "##element_domain")
    assert window.value(line, "domain") == "77"
    new = next(i for i in window.fields.rects if i.endswith("##element_domain_new"))
    # Tab goes from the field to the button below it.
    window.tab_to("##element_domain")
    window.fields.key(imgui.Key.tab)
    assert new in focused
    assert window.fields.rects[new][1] >= window.fields.rects["##element_domain"][3]
    window.fields.key(imgui.Key.space)
    window.fields.frames(3)
    assert window.value(line, "domain") not in ("", "77")
    texts.clear()
    stored = window.value(line, "domain")
    window.fields.enter("no address", "##element_domain")
    window.fields.frames(3)
    assert window.value(line, "domain") == stored
    assert texts, "the reason shows below the field"
