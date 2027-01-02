"""The window around the parameter fields: an edit goes to the device, channel and parameter
shown, also when it is made in several at once, and nothing typed gets into another one."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.widgets import parameter_widgets
from editor_gui.widgets.tests._tree_input import LEFT
from xknxeditor.app.device import Device
from xknxeditor.app.native_pages import NativeConfirmationRequired
from xknxeditor.app.plugins.project import device_loading
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.namespaces.intermediate.application_program_static_t_extension import (
    ApplicationProgramStaticExtension,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_parameter import (
    ApplicationProgramStaticParametersParameter,
)
from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget

from ._parameter_window import (
    APP,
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

_ALL_CHANNELS = "Apply changes to all channels"


def _all_identical(count: int) -> str:
    return f"Apply changes to all {count} identical devices"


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


# --- Manufacturer's Plugin ---------------------------------------------------


def _plugin_device(
    window: ParameterWindow, extension: ApplicationProgramStaticExtension
) -> int:
    """A shown device whose product names a plugin and stores a parameter in memory."""
    node = window.add("A", application())
    app = window.device(node).app
    assert app is not None
    static = app.program.static
    assert static is not None and static.parameters is not None
    static.extension = extension
    mode = static.parameters.choice[0]
    assert isinstance(mode, ApplicationProgramStaticParametersParameter)
    mode.choice = MemoryParameter(code_segment="AS-1", offset=0, bit_offset=0)
    window.select(node)
    return node


def test_a_plugin_with_a_dialog_hides_the_parameters_until_asked(
    window: ParameterWindow,
) -> None:
    node = _plugin_device(
        window,
        ApplicationProgramStaticExtension(
            ets_download_plugin="{A}", ets_ui_plugin="{C}"
        ),
    )
    assert S.PLUGIN_PARAMETERS_TITLE in window.texts
    assert window.shown_fields(node) == set()
    window.click(S.PLUGIN_PARAMETERS_EDIT_ANYWAY)
    assert S.PLUGIN_PARAMETERS_TITLE not in window.texts
    assert window.shown_fields(node) == {MODE, TIME, OTHER}


def test_a_plugin_that_only_downloads_leaves_the_parameters(
    window: ParameterWindow,
) -> None:
    node = _plugin_device(
        window, ApplicationProgramStaticExtension(ets_download_plugin="{A}")
    )
    assert S.PLUGIN_PARAMETERS_TITLE not in window.texts
    assert window.shown_fields(node) == {MODE, TIME, OTHER}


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


def _other_device(window: ParameterWindow, nodes: list[int]) -> None:
    _select_elsewhere(window, nodes[1])


def _other_page(window: ParameterWindow, nodes: list[int]) -> None:
    window.panel._parameter_jump.show(nodes[0], TITLE)
    window.frames(4)


def _other_project(window: ParameterWindow, nodes: list[int]) -> None:
    """One whose devices and parameters have the same numbers."""
    window.project.new(window.project.path.with_name("other.xknx"))
    app = application(sliders=True)
    assert [window.add(name, app) for name in ("A", "B", "C")] == nodes
    window.project.set_multi_selection(nodes[0], [nodes[0]])
    window.frames(4)


@pytest.mark.parametrize("switch", [_other_device, _other_page, _other_project])
@pytest.mark.parametrize("released", [False, True])
def test_a_slider_dragged_when_something_else_is_shown_stores_nothing(
    window: ParameterWindow,
    switch: Callable[[ParameterWindow, list[int]], None],
    released: bool,
) -> None:
    """``released``: the mouse button, before the slider is shown again."""
    app = application(sliders=True)
    nodes = [window.add(name, app) for name in ("A", "B", "C")]
    window.select(nodes[0])
    slider = window.field(nodes[0], OTHER)
    window.press(slider, 0.2)
    left, top, right, bottom = window.rects[slider]
    io = imgui.get_io()
    io.add_mouse_pos_event(left + (right - left) * 0.7, (top + bottom) / 2)
    window.frames(2)
    assert parameter_widgets._slider_values
    switch(window, nodes)
    steps = window.steps
    if released:
        io.add_mouse_button_event(LEFT, False)
        window.frames(3)
    window.select(nodes[0])
    if switch is _other_page:
        window.panel._parameter_jump.show(nodes[0], OTHER)
        window.frames(4)
    io.add_mouse_pos_event(left + (right - left) * 0.9, (top + bottom) / 2)
    window.frames(2)
    io.add_mouse_button_event(LEFT, False)
    window.frames(3)
    assert window.values(OTHER) == ["0", "0", "0"]
    assert not parameter_widgets._slider_values
    # Nor with the next click on it, which is at the end for 0.
    window.click(slider, 0.01)
    assert window.values(OTHER) == ["0", "0", "0"]
    assert window.steps == steps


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
    # Several words in any order: of the label, the value and the page.
    for text in ("main mode", "MODE main"):
        assert _search(window, a, text) == [{MODE}], text
    assert _search(window, a, "hall title") == [{TITLE}]
    assert _search(window, a, "hall main") == []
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
    # Several words in any order, also with the title of the table.
    for text, expected in (
        ("2 kitchen", [2]),
        ("KITCHEN 2", [2]),
        ("kitchen 3", []),
        ("kitchen lamp", [2]),
        ("lamp", [1, 2, 3]),
    ):
        window.enter("##module_filter", text)
        rows = [n for n in (1, 2, 3) if window.cell(a, n) in window.rects]
        assert rows == expected, text
    # A row edited while searching stays, also once it matches no more.
    window.enter("##module_filter", "kitchen")
    window.enter(window.cell(a, 2, 2), "Hall")
    window.frames(2)
    rows = [n for n in (1, 2, 3) if window.cell(a, n) in window.rects]
    assert rows == [2]


# --- The table of the channels -----------------------------------------------

_SPEED, _PLACE, _LIMIT, _SERIAL, _AGE, _DELAY, _LOCK, _RUN_TIME = range(1, 9)


@pytest.fixture
def lamps(window: ParameterWindow) -> int:
    """A shown device whose lamps have more parameters, with the table of its channels open."""
    node = window.add("A", application(more_of_lamps=True))
    window.select(node)
    window.open_channels()
    return node


@pytest.fixture
def tooltips(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The tooltips told since the list was cleared."""
    told: list[str] = []
    monkeypatch.setattr(imgui, "set_tooltip", told.append)
    return told


def _marked_red(window: ParameterWindow) -> bool:
    """Whether the color of a refused input is in the window."""
    window.frames()
    imgui.render()
    red = imgui.get_color_u32(parameter_widgets._ERROR_COLOR)
    return any(
        vertex.col == red
        for part in imgui.get_draw_data().cmd_lists
        for vertex in part.vtx_buffer
    )


def _hover(window: ParameterWindow, label: str) -> None:
    left, top, right, bottom = window.rects[label]
    imgui.get_io().add_mouse_pos_event(left + (right - left) * 0.2, (top + bottom) / 2)
    window.frames(3)


@pytest.mark.parametrize("tab", ["parameters", "channels"])
@pytest.mark.parametrize(
    ("parameter", "typed", "before", "reason"),
    [
        (_PLACE, "A name of 24 characters.", "", None),
        (_LIMIT, "30", "10", "needs more speed"),
    ],
)
def test_a_refused_value_stays_in_its_red_field_with_the_reason(
    window: ParameterWindow,
    lamps: int,
    tooltips: list[str],
    tab: str,
    parameter: int,
    typed: str,
    before: str,
    reason: str | None,
) -> None:
    ref_id = lamp(2, parameter)
    label = window.cell(lamps, 2, parameter)
    if tab == "parameters":
        window.click("editor_tab_params")
        window.click("Lamp 2")
        window.click("Lamp Settings")
        label = window.field(lamps, ref_id)
    steps = window.steps
    assert not _marked_red(window)
    window.enter(label, typed)
    assert window.values(ref_id) == [before]
    assert window.steps == steps
    assert window.shown[label] == typed
    assert _marked_red(window)
    error = window.project.param_error(lamps, ref_id)
    assert error
    assert reason is None or reason in error
    tooltips.clear()
    _hover(window, label)
    assert set(tooltips) == {error}
    # A value the product takes ends it.
    window.enter(label, "12")
    assert window.values(ref_id) == ["12"]
    assert window.shown[label] == "12"
    assert not _marked_red(window)


def test_a_refused_value_in_the_channels_is_tried_again_after_another_edit(
    window: ParameterWindow, lamps: int
) -> None:
    limit = window.cell(lamps, 2, _LIMIT)
    window.enter(limit, "30")
    window.enter(window.cell(lamps, 1, _SPEED), "20")
    # The speed of another lamp does not help: the refused value is still seen.
    assert window.values(lamp(2, _LIMIT)) == ["10"]
    assert window.shown[limit] == "30"
    assert _marked_red(window)
    window.enter(window.cell(lamps, 2, _SPEED), "20")
    assert window.values(lamp(2, _LIMIT)) == ["30"]
    assert window.shown[limit] == "30"
    assert not _marked_red(window)


def test_a_read_only_parameter_in_the_channels_is_text(
    window: ParameterWindow, lamps: int
) -> None:
    for parameter in (_SERIAL, _AGE):
        assert window.cell(lamps, 1, parameter) not in window.rects
    assert window.texts.count("AB12") == 3
    assert window.texts.count("8") == 3
    # A check box stays one, which a click does not change.
    window.click(window.cell(lamps, 1, _LOCK))
    assert window.values(lamp(1, _LOCK)) == ["1"]


def test_the_channels_show_the_unit_after_a_value(
    window: ParameterWindow, lamps: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    units: dict[str, list[tuple[float, float]]] = {}
    cut_off: list[str] = []
    draw_text = parameter_widgets.text_layout.draw_text

    def noting(text: str) -> None:
        start = imgui.get_cursor_screen_pos()
        room = imgui.get_content_region_avail().x
        width = parameter_widgets.text_layout.text_width(text)
        if width > room + 1:  # the end of the column
            cut_off.append(text)
        units.setdefault(text, []).append((start.x, start.y))
        draw_text(text)

    monkeypatch.setattr(parameter_widgets.text_layout, "draw_text", noting)
    window.frames()
    assert cut_off == []
    assert {text: len(places) for text, places in units.items()} == {
        "%": 3,
        "days": 3,
        "Minutes": 3,
        "hh:mm:ss": 3,
    }
    for unit, parameter in (("%", _LIMIT), ("Minutes", _DELAY)):
        for n, (x, y) in enumerate(units[unit], 1):
            left, top, right, bottom = window.rects[window.cell(lamps, n, parameter)]
            assert right < x and top < y < bottom
            assert right - left >= 40
    window.enter(window.cell(lamps, 1, _DELAY), "7")
    assert window.values(lamp(1, _DELAY)) == ["7"]


def test_a_time_in_the_channels_has_room_for_its_format(
    window: ParameterWindow, lamps: int
) -> None:
    label = window.cell(lamps, 1, _RUN_TIME)
    assert window.shown[label] == "00:05:00"
    left, _, right, _ = window.rects[label]
    # The longest time the product takes fits, so the column need not grow for it.
    text = imgui.calc_text_size("100:00:00").x
    assert right - left >= text + 2 * imgui.get_style().frame_padding.x


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("parameter", [_LIMIT, _DELAY])
def test_a_number_with_a_unit_is_not_cut_off_in_the_channels(
    window: ParameterWindow, parameter: int, scale: float
) -> None:
    imgui.get_style().font_scale_main = scale
    node = window.add("A", application(more_of_lamps=True, highest=99999))
    window.select(node)
    window.open_channels()
    window.enter(window.cell(node, 1, _SPEED), "20")
    label = window.cell(node, 1, parameter)
    window.enter(label, "12345")
    assert window.shown[label] == "12345"
    left, top, right, bottom = window.rects[label]
    # The spin arrows cover the right end of the field.
    room = right - left - (bottom - top) * 0.6
    assert room >= imgui.calc_text_size("99999").x


def test_the_channels_measure_a_width_again_only_after_a_change(
    window: ParameterWindow, lamps: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    measured: list[str] = []
    format_time = parameter_widgets.format_time
    line_width = parameter_widgets.text_layout.text_width

    def noting(real: Callable[..., Any]) -> Callable[..., Any]:
        def measure(text: str, *args: Any) -> Any:
            measured.append(text)
            return real(text, *args)

        return measure

    window.frames(2)
    label = window.cell(lamps, 1, _RUN_TIME)
    monkeypatch.setattr(parameter_widgets.text_layout, "text_width", noting(line_width))
    monkeypatch.setattr(parameter_widgets, "format_time", noting(format_time))
    window.frames(2)
    # Only the field itself still asks for its text, once per row and frame.
    assert measured == ["300"] * 6
    window.enter(label, "00:06:00")
    assert "360000" in measured  # the longest time, with the new value
    measured.clear()
    imgui.get_style().font_scale_main = 1.5
    window.frames(3)
    assert "360000" in measured
    assert "hh:mm:ss" in measured
    measured.clear()
    window.frames()
    assert sorted(measured) == ["300", "300", "360"]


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
    assert window.notified == [M.CHANNEL_EDIT_RESULT(2, [])]
    assert window.project.undo()
    assert [window.values(lamp(n)) for n in (1, 2, 3)] == [["5"] * 3] * 3


def _check_both_boxes(window: ParameterWindow) -> None:
    window.click(_all_identical(3), x=0.05)
    window.click(_ALL_CHANNELS, x=0.05)


def _speeds(window: ParameterWindow) -> list[list[str | None]]:
    return [window.values(lamp(n)) for n in (1, 2, 3)]


@pytest.mark.parametrize("tab", ["parameters", "channels"])
def test_all_channels_of_all_identical_devices_are_changed(
    window: ParameterWindow, nodes: list[int], tab: str
) -> None:
    b = nodes[1]
    other = window.add("D", application(OTHER_APP))
    before = window.device(other).get_param_value(lamp(1).replace(APP, OTHER_APP))
    window.select(b)
    _check_both_boxes(window)
    if tab == "channels":
        window.open_channels()
        label = window.cell(b, 2)
    else:
        window.click("Lamp 2")
        window.click("Lamp Settings")
        label = window.field(b, lamp(2))
    steps = window.steps
    window.enter(label, "7")
    assert [values[:3] for values in _speeds(window)] == [["7"] * 3] * 3
    ref_id = lamp(1).replace(APP, OTHER_APP)
    assert window.device(other).get_param_value(ref_id) == before
    assert window.steps == steps + 1
    assert window.notified == ["Changed: 3 devices, 9 channels"]
    assert window.warned == []
    assert window.project.undo()
    assert [values[:3] for values in _speeds(window)] == [["5"] * 3] * 3
    assert window.project.redo()
    assert [values[:3] for values in _speeds(window)] == [["7"] * 3] * 3


def test_a_reset_reaches_all_channels_of_all_identical_devices(
    window: ParameterWindow, nodes: list[int]
) -> None:
    for node in nodes:
        for n in (1, 2, 3):
            window.project.set_param(window.device(node), lamp(n), "7")
    _check_both_boxes(window)
    window.click("Lamp 1")
    window.click("Lamp Settings")
    steps = window.steps
    window.reset(window.field(nodes[0], lamp(1)))
    assert _speeds(window) == [["5"] * 3] * 3
    assert window.steps == steps + 1
    assert window.project.undo()
    assert _speeds(window) == [["7"] * 3] * 3


def test_both_boxes_with_a_parameter_of_no_channel(
    window: ParameterWindow, nodes: list[int]
) -> None:
    a = nodes[0]
    _check_both_boxes(window)
    window.enter(window.field(a, OTHER), "7")
    assert window.values(OTHER) == ["7"] * 3
    assert window.notified == [
        "Changed: 3 devices\nNo matching parameter found in other channels"
    ]
    # The devices that refuse a value are named in the same message.
    window.project.set_param(window.device(a), MODE, "1")
    window.frames(2)
    window.enter(window.field(a, TIME), "20")
    assert window.values(TIME) == ["20", "0", "0"]
    assert window.warned == [
        "Changed: 1 device\nNo matching parameter found in other channels\n"
        "Not changed in 2 devices: 1.1.2  B, 1.1.3  C"
    ]


def test_a_value_no_device_takes_changes_nothing(
    window: ParameterWindow, nodes: list[int]
) -> None:
    _check_both_boxes(window)
    steps = window.steps
    window.enter(window.field(nodes[0], TIME), "20")
    assert window.values(TIME) == ["0"] * 3
    assert window.steps == steps
    assert window.notified == []
    assert window.warned == ["Not changed in 3 devices: 1.1.1  A, 1.1.2  B, 1.1.3  C"]


def test_a_long_list_of_channels_of_devices_is_shortened() -> None:
    names = [f"D: {n}" for n in range(1, 13)]
    assert M.CHANNELS_OF_DEVICES_EDIT_RESULT(12, 12, [], names).split("\n") == [
        "Changed: 12 devices, 12 channels",
        f"Not changed in 12 channels: {', '.join(names[:10])}",
        "+ 2 more",
    ]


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
    first, more = M.DEVICES_LEFT_OUT(names).split("\n")
    assert first == f"Not changed in 12 devices: {', '.join(names[:10])}"
    assert more == "+ 2 more"
    assert "\n" not in M.DEVICES_LEFT_OUT(names[:10])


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
    assert first == M.PARAMETER_REMOVED_LINKS(1).format(count=1)
    assert link == "1.1.1 #1 Switch: 0/0/1 Light"
    assert window.project.undo()
    (switch,) = window.device(a).com_objects
    assert switch.db_id is not None
    (kept,) = window.project.get_links_for_com_object(switch.db_id)
    assert kept.group_address_id == group


# --- Devices that cannot be edited -------------------------------------------


def test_a_device_whose_application_loads_shows_no_fields(
    window: ParameterWindow, nodes: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = [False]
    monkeypatch.setattr(window.panel, "_application_ready", lambda _d: ready[0])
    window.frames(2)
    assert window.shown_fields(nodes[0]) == set()
    ready[0] = True
    window.frames(2)
    assert window.shown_fields(nodes[0]) == {MODE, TIME, OTHER}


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
