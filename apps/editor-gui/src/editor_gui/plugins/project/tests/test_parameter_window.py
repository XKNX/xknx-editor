"""The window around the parameter fields: an edit goes to the device, channel and parameter
shown, also when it is made in several at once, and nothing typed gets into another one."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.device import ComObject, Device
from editor_gui.native_pages import NativeConfirmationRequired
from editor_gui.plugins.project import device_loading
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget

from ._parameter_window import (
    MODE,
    NOTE,
    OTHER,
    OTHER_APP,
    TIME,
    TITLE,
    ParameterWindow,
    application,
    lamp,
    open_window,
    ref,
)

_ALL_CHANNELS = "Apply Changes to All Channels"


def _all_identical(count: int) -> str:
    return f"Apply Changes to All {count} Identical Devices"


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ParameterWindow]:
    with open_window(tmp_path, monkeypatch) as opened:
        yield opened


@pytest.fixture
def nodes(window: ParameterWindow) -> list[int]:
    """Three equal devices; the first one is shown."""
    app = application()
    added = [window.add(name, app) for name in ("A", "B", "C")]
    window.select(added[0])
    return added


# --- Switching ---------------------------------------------------------------


def test_each_device_keeps_its_page_and_the_tab_stays(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, _ = nodes
    window.click("Texts")
    assert window.shown_fields(a) == {TITLE, NOTE}
    window.select(b)
    assert window.shown_fields(b) == {MODE, TIME, OTHER}
    window.open_channels()
    window.select(a)
    assert window.cell(a, 1) in window.rects
    window.click("editor_tab_params")
    assert window.shown_fields(a) == {TITLE, NOTE}
    window.select(b)
    assert window.shown_fields(b) == {MODE, TIME, OTHER}


def test_the_page_is_shown_again_after_a_search(
    window: ParameterWindow, nodes: list[int]
) -> None:
    window.click("Texts")
    window.enter("##param_filter", "mode")
    assert window.shown_fields(nodes[0]) == {MODE}
    window.enter("##param_filter", "")
    assert window.shown_fields(nodes[0]) == {TITLE, NOTE}


@pytest.mark.parametrize("target", ["Texts", "editor_tab_modules", "editor_tab_gos"])
def test_a_click_on_another_page_or_tab_stores_what_was_typed(
    window: ParameterWindow, nodes: list[int], target: str
) -> None:
    window.type(window.field(nodes[0], OTHER), "7")
    window.click(target)
    assert window.values(OTHER) == ["7", "0", "0"]
    assert window.values(TITLE) == ["Hall"] * 3


def _select_elsewhere(window: ParameterWindow, node_id: int) -> None:
    """Another device is selected while a field has the focus, as an MCP client does."""
    window.project.set_multi_selection(node_id, [node_id])
    window.frames(4)


@pytest.mark.parametrize("resident", [3, 1])
@pytest.mark.parametrize("tab", ["parameters", "channels"])
def test_a_value_typed_when_the_selection_changes_is_stored_where_it_was_typed(
    window: ParameterWindow,
    nodes: list[int],
    monkeypatch: pytest.MonkeyPatch,
    tab: str,
    resident: int,
) -> None:
    a, b, _ = nodes
    # With 1 (little memory) the selection releases the device the value was typed for, which is
    # not waited for in the background.
    window.project.set_resident_devices(resident)
    if tab == "channels":
        window.open_channels()
        window.type(window.cell(a, 2), "7")
        ref_id = lamp(2)
        others = ["5", "5"]
    else:
        window.type(window.field(a, OTHER), "7")
        ref_id, others = OTHER, ["0", "0"]
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    _select_elsewhere(window, b)
    assert window.values(ref_id) == ["7", *others]
    # The keyboard no longer goes into a field.
    imgui.get_io().add_input_characters_utf8("9")
    window.key(imgui.Key.enter)
    assert window.values(ref_id) == ["7", *others]
    assert window.steps == 4


_HEADER: dict[str, tuple[str, Callable[[Device], str]]] = {
    "##name": ("New", lambda d: d.name),
    "##individual_address": ("1.1.77", lambda d: d.individual_address),
    "##description": ("Text", lambda d: d.description),
}


def _header(window: ParameterWindow, field: str) -> list[str]:
    devices = sorted(window.project.devices, key=lambda d: d.node_id)
    return [_HEADER[field][1](d) for d in devices]


@pytest.mark.parametrize("field", _HEADER)
def test_a_text_typed_in_the_device_panel_stays_with_its_device(
    window: ParameterWindow, nodes: list[int], field: str
) -> None:
    a, b, _ = nodes
    window.draw = window.panel.render_device
    window.select(a)
    before = _header(window, field)
    text = _HEADER[field][0]
    window.type(field, text)
    _select_elsewhere(window, b)
    assert _header(window, field) == [text, *before[1:]]
    window.key(imgui.Key.enter)
    window.click("##description" if field == "##name" else "##name")
    assert _header(window, field) == [text, *before[1:]]
    assert window.warned == []


@pytest.mark.parametrize("field", _HEADER)
def test_a_text_typed_for_a_deleted_device_goes_to_no_other(
    window: ParameterWindow, nodes: list[int], field: str
) -> None:
    a, b, _ = nodes
    window.draw = window.panel.render_device
    window.select(a)
    before = _header(window, field)
    window.type(field, _HEADER[field][0])
    window.project.remove_device(a)
    _select_elsewhere(window, b)
    window.key(imgui.Key.enter)
    window.click("##description" if field == "##name" else "##name")
    assert _header(window, field) == before[1:]


@pytest.mark.parametrize("field", ["##individual_address", "##description"])
def test_a_field_entered_but_not_edited_does_not_take_its_text_along(
    window: ParameterWindow, nodes: list[int], field: str
) -> None:
    a, b, _ = nodes
    window.project.set_device_description(a, "", "First")
    window.draw = window.panel.render_device
    window.select(a)
    window.click(field, x=0.1)
    before = _header(window, field)
    _select_elsewhere(window, b)
    window.key(imgui.Key.end)
    imgui.get_io().add_input_characters_utf8("7")
    window.frames(2)
    window.click("##name")
    assert _header(window, field) == before
    assert window.warned == []


def test_a_field_of_another_window_keeps_the_keyboard(
    window: ParameterWindow, nodes: list[int]
) -> None:
    text = [""]

    def draw() -> None:
        window.panel.render()
        imgui.end()
        imgui.begin("Other Window")
        _, text[0] = imgui.input_text("##other", text[0])

    window.draw = draw
    window.frames(2)
    window.type("##other", "ab")
    _select_elsewhere(window, nodes[1])
    imgui.get_io().add_input_characters_utf8("c")
    window.frames(2)
    assert text == ["abc"]


# --- Search ------------------------------------------------------------------


def _found(window: ParameterWindow, node_id: int) -> dict[str, set[str]]:
    """The parameters shown on every page the tree lists, by the page."""
    found: dict[str, set[str]] = {}
    for key, text in list(window.pages.items()):
        if text.startswith("Lamp ") and text != "Lamp Settings":
            continue  # a channel: its page follows
        window.click(key)
        found[key] = window.shown_fields(node_id)
    return found


def _search(window: ParameterWindow, node_id: int, text: str) -> list[set[str]]:
    window.enter("##param_filter", text)
    return list(_found(window, node_id).values())


def test_the_search_shows_the_matching_parameters_of_every_page(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a = nodes[0]
    # By the label, in any case.
    assert _search(window, a, "SPEED") == [{lamp(1)}, {lamp(2)}, {lamp(3)}]
    # In labels on two pages: "Mode", "Note", "Other" ("Hall" and "Title" have no "o").
    assert _search(window, a, "o") == [{MODE, OTHER}, {NOTE}]
    # By the value shown.
    assert _search(window, a, "hall") == [{TITLE}]
    # By the name of a page: all of it.
    assert _search(window, a, "main") == [{MODE, OTHER, TIME}]
    assert _search(window, a, "nowhere") == []
    everything = [{lamp(n), lamp(n, 2)} for n in (1, 2, 3)]
    window.enter("##param_filter", "")
    assert window.pages.keys()
    assert _search(window, a, "lamp settings") == everything


def test_a_parameter_the_device_does_not_show_is_not_found(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a = nodes[0]
    assert _search(window, a, "time") == [{TIME}]
    window.project.set_param(window.device(a), OTHER, "9")
    window.frames(2)
    assert _search(window, a, "time") == []
    # It is shown in the other device, also while the same search is on.
    window.select(nodes[1])
    assert window.shown_fields(nodes[1]) == {TIME}


def test_the_search_in_the_channels_shows_the_matching_rows(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a = nodes[0]
    window.open_channels()
    window.enter(window.cell(a, 2, 2), "Kitchen")
    window.enter("##module_filter", "kitchen")
    rows = [n for n in (1, 2, 3) if window.cell(a, n) in window.rects]
    assert rows == [2]


# --- Several at once ---------------------------------------------------------


def test_all_identical_devices_are_changed_and_no_other(
    window: ParameterWindow, nodes: list[int]
) -> None:
    other = window.add("D", application(OTHER_APP))
    window.select(nodes[1])
    window.click(_all_identical(3), x=0.05)
    steps = window.steps
    window.enter(window.field(nodes[1], OTHER), "7")
    assert window.values(OTHER)[:3] == ["7"] * 3
    assert window.device(other).get_param_value(ref(3, OTHER_APP)) == "0"
    assert window.steps == steps + 1
    assert window.project.undo()
    assert window.values(OTHER)[:3] == ["0"] * 3
    assert (window.warned, window.notified) == ([], [])


def test_the_selected_devices_are_changed_and_no_other(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, c = nodes
    window.select(c, a)
    assert any(text.startswith("Editing 2 devices") for text in window.texts)
    assert _ALL_CHANNELS not in window.rects
    steps = window.steps
    window.enter(window.field(c, OTHER), "7")
    assert window.values(OTHER) == ["7", "0", "7"]
    assert window.steps == steps + 1
    assert window.project.undo()
    assert window.values(OTHER) == ["0"] * 3
    window.select(b)
    window.enter(window.field(b, OTHER), "8")
    assert window.values(OTHER) == ["0", "8", "0"]


def test_all_channels_are_changed_and_no_other_device(
    window: ParameterWindow, nodes: list[int]
) -> None:
    window.click(_ALL_CHANNELS, x=0.05)
    window.click("Lamp 2")
    window.click("Lamp Settings")
    steps = window.steps
    window.enter(window.field(nodes[0], lamp(2)), "7")
    assert [window.values(lamp(n)) for n in (1, 2, 3)] == [["7", "5", "5"]] * 3
    assert window.steps == steps + 1
    assert window.notified == [S.CHANNEL_EDIT_RESULT(2, [])]
    assert window.project.undo()
    assert [window.values(lamp(n)) for n in (1, 2, 3)] == [["5"] * 3] * 3


def test_the_channels_tab_changes_the_devices_selected_now(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, c = nodes
    window.select(a, b)
    window.open_channels()
    window.select(c)
    window.enter(window.cell(c, 1), "7")
    assert window.values(lamp(1)) == ["5", "5", "7"]
    window.select(a, b)
    window.enter(window.cell(a, 1), "8")
    assert window.values(lamp(1)) == ["8", "8", "7"]


def test_the_channels_tab_tells_what_an_edit_changes(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, _ = nodes
    window.project.set_param(window.device(b), lamp(2), "9")
    window.open_channels()
    assert _ALL_CHANNELS in window.rects
    assert _all_identical(3) in window.rects
    window.select(a, b)
    assert any(text.startswith("Editing 2 devices") for text in window.texts)
    assert window.differing == [window.cell(a, 2)]


@pytest.mark.parametrize("way", ["identical", "selected"])
def test_the_devices_that_refuse_the_value_are_named(
    window: ParameterWindow, nodes: list[int], way: str
) -> None:
    a, _, c = nodes
    window.project.set_param(window.device(a), MODE, "1")
    if way == "selected":
        window.select(a, c)
    else:
        window.frames(2)
        window.click(_all_identical(3), x=0.05)
    steps = window.steps
    window.enter(window.field(a, TIME), "20")
    assert window.values(TIME) == ["20", "0", "0"]
    assert window.steps == steps + 1
    assert window.warned == [
        "Not changed in 1 device: 1.1.3  C"
        if way == "selected"
        else "Not changed in 2 devices: 1.1.2  B, 1.1.3  C"
    ]


def test_a_long_list_of_devices_is_shortened() -> None:
    names = [f"D{n}" for n in range(1, 13)]
    first, more = S.DEVICES_LEFT_OUT(names).split("\n")
    assert first == f"Not changed in 12 devices: {', '.join(names[:10])}"
    assert more == "+ 2 more"
    assert "\n" not in S.DEVICES_LEFT_OUT(names[:10])


def test_devices_that_all_refuse_a_value_still_differ(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, _ = nodes
    window.project.set_param(window.device(b), TIME, "5")
    window.select(a, b)
    assert window.differing == [window.field(a, TIME)]
    window.enter(window.field(a, TIME), "20")
    assert window.values(TIME) == ["0", "5", "0"]
    assert window.differing == [window.field(a, TIME)]
    window.enter(window.field(a, TIME), "6")
    assert window.values(TIME) == ["6", "6", "0"]
    assert window.differing == []


@pytest.mark.parametrize("selection_changed", [False, True])
def test_a_confirmed_edit_changes_what_was_asked_for(
    window: ParameterWindow,
    nodes: list[int],
    monkeypatch: pytest.MonkeyPatch,
    selection_changed: bool,
) -> None:
    a, b, c = nodes
    window.select(a, b)
    made: list[list[int]] = []

    def change(node_ids: list[int], _ref_id: str, _value: str) -> None:
        made.append(list(node_ids))
        if len(made) == 1:
            raise NativeConfirmationRequired("Remove the links?")

    monkeypatch.setattr(window.panel, "_on_param_change_selected", change)
    window.enter(window.field(a, OTHER), "7")
    assert "Remove the links?" in window.texts
    if selection_changed:
        window.select(a, b, c)
        assert "Remove the links?" not in window.texts
        assert made == [[a, b]]
    else:
        window.click("Yes")
        assert made == [[a, b]] * 2


# --- Reset to the default ----------------------------------------------------


def test_reset_one_parameter(window: ParameterWindow, nodes: list[int]) -> None:
    a = nodes[0]
    window.enter(window.field(a, OTHER), "7")
    window.enter(window.field(a, TIME), "3")
    steps = window.steps
    window.reset(window.field(a, OTHER))
    assert window.values(OTHER) == ["0"] * 3
    assert window.values(TIME) == ["3", "0", "0"]
    assert window.steps == steps + 1
    assert window.project.undo()
    assert window.values(OTHER) == ["7", "0", "0"]


def test_reset_a_parameter_of_the_selected_devices(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, _ = nodes
    for node in nodes:
        window.project.set_param(window.device(node), OTHER, "7")
    window.select(a, b)
    window.reset(window.field(a, OTHER))
    assert window.values(OTHER) == ["0", "0", "7"]


def test_a_reset_that_removes_a_link_names_it(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a = nodes[0]
    window.enter(window.field(a, MODE), "1")
    (switch,) = window.device(a).com_objects
    group = window.project.create_group_address("0/0/1", "Light")
    assert switch.db_id is not None and group is not None
    assert window.project.link_com_object_to_ga(switch.db_id, group, is_sending=True)
    window.frames(2)
    window.reset(window.field(a, MODE))
    assert window.device(a).com_objects == []
    (notice,) = window.warned
    first, link = notice.split("\n")
    assert first == S.PARAMETER_REMOVED_LINKS(1).format(count=1)
    assert link == "1.1.1 #1 Switch: 0/0/1 Light"
    assert window.project.undo()
    (switch,) = window.device(a).com_objects
    assert switch.db_id is not None
    (kept,) = window.project.get_links_for_com_object(switch.db_id)
    assert kept.group_address_id == group


# --- Devices that cannot be edited -------------------------------------------


class _Loading:
    """Devices that are loading until ``done``, and what the window shows of them."""

    def __init__(
        self, window: ParameterWindow, monkeypatch: pytest.MonkeyPatch, *nodes: int
    ) -> None:
        self.done = False
        self.now = 100.0
        self.notices = 0
        self.objects: list[tuple[str, int]] = []
        table = window.panel._group_objects_table
        render = table.render

        def rendered(device: Device, objects: list[ComObject], *args: Any) -> None:
            self.objects.append((device.name, len(objects)))
            render(device, objects, *args)

        def notice() -> None:
            self.notices += 1

        def ready(device: Device) -> bool:
            return self.done or device.node_id not in nodes

        for node in nodes:
            window.device(node).release_dynamic_ui()
        monkeypatch.setattr(table, "render", rendered)
        monkeypatch.setattr(window.panel, "_application_ready", ready)
        monkeypatch.setattr(configure, "_render_loading_application", notice)
        clock = SimpleNamespace(monotonic=lambda: self.now)
        monkeypatch.setattr(configure, "time", clock)


def test_a_device_that_loads_shows_no_fields_and_soon_a_notice(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.select(a)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    assert window.shown_fields(b) == set()
    assert "editor_tab_params" in window.rects
    # Not at once: most devices are ready before anyone could read it.
    assert loading.notices == 0
    loading.now += 0.2
    window.frames(1)
    assert loading.notices == 1
    assert not window.device(b).evaluated
    loading.done = True
    window.frames(2)
    assert window.shown_fields(b) == {MODE, TIME, OTHER}


def test_the_group_objects_show_while_the_parameters_load(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.project.set_param(window.device(b), MODE, "1")
    window.select(a)
    window.click("editor_tab_gos")
    window.frames(2)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    loading.now += 0.2
    window.frames(2)
    name = window.device(b).name
    assert loading.objects and set(loading.objects) == {(name, 1)}
    assert not window.device(b).evaluated
    # The notice belongs to the parameters.
    assert loading.notices == 0
    window.click("editor_tab_params")
    window.frames(2)
    assert loading.notices > 0
    window.click("editor_tab_gos")
    loading.done = True
    loading.objects.clear()
    window.frames(2)
    assert set(loading.objects) == {(name, 1)}


def test_the_search_in_the_group_objects_stays_when_the_device_is_loaded(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when what was calculated for it builds the device again."""
    a, b, _c = nodes
    window.project.set_param(window.device(b), MODE, "1")
    window.select(a)
    window.click("editor_tab_gos")
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    table = window.panel._group_objects_table
    table._object_search = "Swi"
    window.frames(1)
    loading.done = True
    window.project._refresh_device(b)
    window.frames(2)
    assert table._object_search == "Swi"
    window.select(a)
    assert table._object_search == ""


def test_another_open_tab_stays_open_over_a_load(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _c = nodes
    window.select(a)
    window.open_channels()
    window.frames(2)
    loading = _Loading(window, monkeypatch, b)
    window.select(b)
    loading.now += 0.2
    window.frames(2)
    assert loading.notices > 0 and "editor_tab_params" not in window.rects
    loading.done = True
    window.frames(3)
    assert window.panel._tab == ""
    assert "editor_tab_modules" in window.rects and window.shown_fields(b) == set()


def test_devices_selected_together_are_shown_once_all_are_ready(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their values are compared: none is evaluated where they are shown."""
    a, b, _c = nodes
    ready = {a}
    monkeypatch.setattr(
        window.panel, "_application_ready", lambda d: d.node_id in ready
    )
    window.device(b).release_dynamic_ui()
    window.select(a, b)
    assert window.shown_fields(a) == set()
    assert not window.device(b).evaluated
    ready.add(b)
    window.frames(2)
    assert window.shown_fields(a) == {MODE, TIME, OTHER}


def test_without_a_device_the_window_says_so(window: ParameterWindow) -> None:
    window.frames(2)
    assert window.texts == [S.CONFIGURE_NO_DEVICES]


def test_a_device_without_an_application_says_so(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(window.device(nodes[0]), "app", None)
    monkeypatch.setattr(Device, "get_ui", lambda _self: [])
    window.frames(2)
    assert S.CONFIGURE_NO_APPLICATION in window.texts
    assert window.shown_fields(nodes[0]) == set()


@pytest.mark.parametrize("way", ["one", "selected", "channels"])
def test_a_device_being_programmed_keeps_its_values(
    window: ParameterWindow, nodes: list[int], way: str
) -> None:
    a, b, _ = nodes
    refused: list[str] = []
    window.project.set_programming_guard(
        lambda node: "B is being programmed" if node in (None, b) else None,
        refused.append,
    )
    if way == "selected":
        window.select(a, b)
        window.enter(window.field(a, OTHER), "7")
    elif way == "channels":
        window.select(b)
        window.click(_ALL_CHANNELS, x=0.05)
        window.enter(window.field(b, OTHER), "7")
    else:
        window.select(b)
        window.enter(window.field(b, OTHER), "7")
    assert window.values(OTHER) == ["0"] * 3
    assert refused == ["B is being programmed"]
    # The others can be edited meanwhile.
    window.select(a)
    if way == "channels":
        window.click(_ALL_CHANNELS, x=0.05)
    window.enter(window.field(a, OTHER), "8")
    assert window.values(OTHER) == ["8", "0", "0"]


def test_a_device_deleted_meanwhile_is_not_edited(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a, b, c = nodes
    window.select(a, b, c)
    window.type(window.field(a, OTHER), "7")
    window.project.remove_device(b)
    window.frames(2)
    window.key(imgui.Key.enter)
    assert window.values(OTHER) == ["7", "7"]
    window.type(window.field(a, OTHER), "8")
    window.project.remove_device(a)
    window.project.set_multi_selection(c, [c])
    window.frames(3)
    window.key(imgui.Key.enter)
    assert window.values(OTHER) == ["7"]


# --- Large devices -----------------------------------------------------------


def test_only_the_open_page_of_a_large_device_is_drawn(
    window: ParameterWindow,
) -> None:
    node = window.add("Large", application(many=3000))
    window.select(node)
    assert window.shown_fields(node) == {MODE, TIME, OTHER}
    window.enter("##param_filter", "value 2999")
    assert window.shown_fields(node) == {ref(2999)}


def test_only_the_rows_in_view_of_many_channels_are_drawn(
    window: ParameterWindow,
) -> None:
    count = 1500  # with two parameters each
    node = window.add("Large", application(lamps=count))
    window.select(node)
    window.open_channels()

    def rows() -> list[int]:
        return [n for n in range(1, count + 1) if window.cell(node, n) in window.rects]

    drawn = rows()
    assert drawn[0] == 1
    # The window is 700 px high, a row 20 px or more.
    assert 10 < len(drawn) < 40
    # What is typed in a row is stored after the row was scrolled out of view.
    window.type(window.cell(node, 2), "7")
    imgui.get_io().add_mouse_wheel_event(0, -10_000)
    window.frames(4)
    drawn = rows()
    assert drawn[-1] == count
    assert len(drawn) < 40
    window.click(window.cell(node, count), x=0.1)
    assert window.values(lamp(2)) == ["7"]
    assert window.values(lamp(count)) == ["5"]


def test_the_channels_follow_every_change_of_the_parameters() -> None:
    # A new list of pages may get the address of the one it replaces.
    panel = ConfigurePanel.__new__(ConfigurePanel)
    panel._ui_derived_nodes = None
    panel._ui_derived = None

    def pages(count: int) -> list[UiNode]:
        return [
            UiParameter(ref_id=f"P-{n}", label="", value="", widget=TextWidget())
            for n in range(count)
        ]

    for count in range(1, 50):
        nodes = pages(count)
        assert panel._ui_derived_tables(nodes)[0] == count
        del nodes
