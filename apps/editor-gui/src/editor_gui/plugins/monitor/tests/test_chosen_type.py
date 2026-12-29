"""Write to a group address the project gives no data point type: the user chooses one, in the
Group Monitor and in the Group Objects tab."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.panel_support import (
    _READ,
    _WRITE,
    Panel,
    _focus_telegram,
    _press_enter_in_the_value_field,
    _type_address,
    panel,
)
from editor_gui.widgets import dpt_select, dpt_value, type_choice
from editor_gui.widgets.flow import right_edge
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests.typing_support import Typist
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry
from xknxeditor.app.plugins.monitor.service import MonitorKind

# pyright: reportPrivateUsage=false

__all__ = ["panel"]

_NAMES = {
    "DPT-1": "1-bit",
    "DPST-1-1": "switch",
    "DPT-5": "8-bit unsigned value",
    "DPST-5-1": "percentage (0..100%)",
    "DPST-9-1": "temperature (°C)",
}
_UNKNOWN = "9/1/30"
_UNTYPED = "1/2/4"


class Bar:
    """A command bar whose drop-down of the types is used by :meth:`choose`."""

    def __init__(
        self, panel: Panel, monkeypatch: pytest.MonkeyPatch, objects: bool
    ) -> None:
        self.panel, self.monkeypatch, self.objects = panel, monkeypatch, objects
        panel.objects = objects
        panel.index.type_names = _NAMES
        self.write = S.MONITOR_WRITE if objects else _WRITE
        self.value = panel.panel._write_value if objects else panel.panel._cmd_value
        self.set_type(_UNTYPED, None)
        # The type the drop-down showed in the last frame; None without a drop-down.
        self.shown: str | None = None
        self.tooltips: list[str] = []
        self._pick: str | None = None
        real, tooltip = type_choice.dpt_combo, imgui.set_item_tooltip

        def combo(widget_id: str, token: str, *args: Any) -> tuple[bool, str]:
            self.shown = token
            real(widget_id, token, *args)
            pick, self._pick = self._pick, None
            return (False, token) if pick is None else (True, pick)

        def noted(text: str) -> None:
            self.tooltips.append(text)
            tooltip(text)

        monkeypatch.setattr(type_choice, "dpt_combo", combo)
        monkeypatch.setattr(imgui, "set_item_tooltip", noted)

    def set_type(self, address: str, token: str | None) -> None:
        """Give ``address`` this type in the project."""
        raw = GroupAddress(address).raw
        self.panel.index.group_addresses[raw] = GroupAddressEntry(address, "", token)
        for ga in self.panel.group_addresses:
            if ga.address == address:
                ga.datapoint_type = token

    def frame(self) -> None:
        self.shown = None
        self.tooltips.clear()
        self.panel.screen.frame()

    def go_to(self, address: str) -> None:
        if self.objects:
            self.panel.panel._selected = address
        else:
            self.panel.panel._cmd_address = address
        self.frame()

    def choose(self, token: str) -> None:
        self._pick = token
        self.frame()
        assert self._pick is None, "no drop-down"
        self.frame()

    @property
    def can_write(self) -> bool:
        return self.panel.screen.buttons[self.write]


@pytest.fixture(params=[False, True], ids=["group_monitor", "group_objects"])
def bar(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Bar:
    return Bar(panel, monkeypatch, request.param)


@pytest.fixture
def commands(panel: Panel, monkeypatch: pytest.MonkeyPatch) -> Bar:
    return Bar(panel, monkeypatch, False)


def test_a_value_is_sent_once_a_type_is_chosen(bar: Bar) -> None:
    bar.go_to(_UNTYPED)
    assert bar.shown == "" and not bar.can_write
    assert WIDGET_S.DPT_CHOOSE_TYPE in bar.tooltips
    bar.choose("DPST-1-1")
    assert bar.shown == "DPST-1-1" and bar.can_write
    assert WIDGET_S.DPT_CHOOSE_TYPE not in bar.tooltips
    bar.panel.screen.click(bar.write)
    assert bar.panel.sent == [(_UNTYPED, GroupValueWrite(DPTBinary(0)))]
    # None again.
    bar.choose("")
    assert not bar.can_write


@pytest.mark.parametrize("text", [_UNKNOWN, "9/286", "18718"])
def test_an_address_outside_the_project_is_written_too(
    commands: Bar, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    commands.go_to(text)
    assert commands.shown == "" and not commands.can_write
    _press_enter_in_the_value_field(commands.panel, monkeypatch)
    assert commands.panel.sent == []
    commands.choose("DPST-1-1")
    _press_enter_in_the_value_field(commands.panel, monkeypatch)
    commands.panel.screen.click(_READ)
    assert commands.panel.sent == [
        (_UNKNOWN, GroupValueWrite(DPTBinary(0))),
        (_UNKNOWN, GroupValueRead()),
    ]


def test_an_address_with_a_type_has_no_drop_down(bar: Bar) -> None:
    bar.go_to("3/0/32")
    assert bar.shown is None and bar.can_write
    assert not bar.panel.screen.shows(S.MONITOR_TYPE_LABEL)


def test_no_address_has_no_drop_down(bar: Bar) -> None:
    bar.frame()
    assert bar.shown is None and not bar.can_write


def test_a_selected_address_the_project_no_longer_has(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    bar = Bar(panel, monkeypatch, True)
    bar.go_to("7/7/7")
    assert bar.shown is None and not bar.can_write


def test_the_type_of_the_project_counts(bar: Bar) -> None:
    bar.go_to(_UNTYPED)
    bar.choose("DPST-1-1")
    bar.set_type(_UNTYPED, "DPST-9-1")
    # A click in the frame in which it appears was for the chosen type.
    bar.panel.screen._press = bar.write
    bar.frame()
    assert bar.shown is None and not bar.can_write
    bar.panel.screen._press = None
    bar.frame()
    assert bar.can_write and isinstance(bar.value._editor, dpt_value._Number)
    assert bar.panel.sent == []


# From the type a value is typed for to the one that counts next, both "chosen" or "project".
_CHANGES = {
    "chosen_to_project": (("DPST-5-1", None), ("DPST-5-1", "DPST-9-1")),
    "project_to_chosen": (("DPST-5-1", "DPST-9-1"), ("DPST-5-1", None)),
    "project_to_project": (("", "DPST-9-1"), ("", "DPST-5-1")),
}


@pytest.mark.parametrize("at_once", [True, False], ids=["same_frame", "later"])
@pytest.mark.parametrize("change", _CHANGES.values(), ids=_CHANGES)
def test_a_value_typed_for_one_type_is_not_sent_as_another(
    bar: Bar, change: Any, at_once: bool
) -> None:
    (chosen, before), (_, after) = change
    bar.go_to(_UNTYPED)
    if chosen:
        bar.choose(chosen)
    bar.set_type(_UNTYPED, before)
    typist = Typist(bar.monkeypatch, bar.frame, bar.value.widget_id)
    typist.type("50")
    # As over MCP or by an undo, while the cursor is in the field.
    bar.set_type(_UNTYPED, after)
    if not at_once:
        typist.frame()
    typist.enter()
    assert bar.panel.sent == []
    assert isinstance(bar.value._editor, dpt_value._Number)
    assert bar.value._editor.text == ""
    # What is typed now is sent as the type shown.
    typist.type("21")
    typist.enter()
    payload = {"DPST-9-1": (0x0C, 0x1A), "DPST-5-1": (0x36,)}[after or chosen]
    assert bar.panel.sent == [(_UNTYPED, GroupValueWrite(DPTArray(payload)))]


def test_a_value_typed_is_sent_while_the_type_stays(bar: Bar) -> None:
    bar.go_to(_UNTYPED)
    bar.choose("DPST-9-1")
    typist = Typist(bar.monkeypatch, bar.frame, bar.value.widget_id)
    typist.type("21")
    typist.frame()
    typist.enter()
    assert bar.panel.sent == [(_UNTYPED, GroupValueWrite(DPTArray((0x0C, 0x1A))))]


@pytest.mark.parametrize("before", ["DPST-9-1", "DPST-5-1"])
def test_a_click_is_for_the_type_shown_before(bar: Bar, before: str) -> None:
    """Also where the type that counts next has a value from the start."""
    bar.go_to(_UNTYPED)
    bar.choose("DPST-1-1")
    bar.set_type(_UNTYPED, before)
    bar.frame()
    bar.set_type(_UNTYPED, None)
    bar.panel.screen._press = bar.write
    bar.frame()
    assert bar.shown == "DPST-1-1" and not bar.can_write
    bar.panel.screen._press = None
    bar.frame()
    assert bar.can_write and bar.panel.sent == []


def test_a_type_change_leaves_what_is_typed_elsewhere(
    commands: Bar,
) -> None:
    """The address being typed is not lost when the type of the address shown changes."""
    commands.go_to(_UNTYPED)
    commands.choose("DPST-1-1")
    typist = Typist(commands.monkeypatch, commands.frame, "mon_cmd_address")
    typist.click()
    imgui.get_io().add_key_event(imgui.Key.end, True)
    typist.frame()
    commands.set_type(_UNTYPED, "DPST-9-1")
    typist.frame()
    imgui.get_io().add_input_characters_utf8("4")
    typist.frame()
    assert commands.panel.panel._cmd_address == _UNTYPED + "4"


def test_the_type_is_kept_for_its_address_only(bar: Bar) -> None:
    bar.set_type("1/1/44", None)
    bar.go_to(_UNTYPED)
    bar.choose("DPST-5-1")
    for _ in range(3):
        bar.frame()
    assert bar.shown == "DPST-5-1"
    for other in ("1/1/44", "3/0/32"):
        bar.go_to(other)
        assert bar.shown in ("", None)
        bar.go_to(_UNTYPED)
        assert bar.shown == "" and not bar.can_write
        bar.choose("DPST-5-1")


def test_a_value_entered_for_another_address_is_not_left(bar: Bar) -> None:
    bar.go_to("3/0/32")
    editor = bar.value._editor
    assert isinstance(editor, dpt_value._Choice)
    editor.selected = 1
    bar.go_to(_UNTYPED)
    bar.choose("DPST-1-1")
    bar.panel.screen.click(bar.write)
    assert bar.panel.sent == [(_UNTYPED, GroupValueWrite(DPTBinary(0)))]


def test_another_project_drops_the_type(bar: Bar) -> None:
    bar.go_to(_UNTYPED)
    bar.choose("DPST-1-1")
    bar.panel.session += 1
    bar.frame()
    assert bar.shown == "" and not bar.can_write


def test_the_same_address_in_another_spelling_keeps_the_type(commands: Bar) -> None:
    commands.go_to(_UNKNOWN)
    commands.choose("DPST-1-1")
    for text in ("9/1/", "", "9/286"):
        commands.go_to(text)
    assert commands.shown == "DPST-1-1" and commands.can_write


def test_a_clicked_telegram_of_another_address_drops_the_type(commands: Bar) -> None:
    commands.set_type("3/0/32", None)
    commands.go_to(_UNKNOWN)
    commands.choose("DPST-1-1")
    _focus_telegram(commands.panel)
    commands.frame()
    assert commands.panel.panel._cmd_address == "3/0/32"
    assert commands.shown == "" and not commands.can_write


def test_a_clicked_telegram_of_the_address_fills_in_its_value(commands: Bar) -> None:
    commands.set_type("3/0/32", None)
    commands.go_to("3/0/32")
    commands.choose("DPST-1-1")
    _focus_telegram(commands.panel)
    commands.panel.screen.click(_WRITE)
    assert commands.panel.sent == [("3/0/32", GroupValueWrite(DPTBinary(1)))]


# --- What is refused as before ---------------------------------------------------------------


def test_a_protected_address_is_not_written(bar: Bar) -> None:
    set_protected([_UNTYPED, _UNKNOWN])
    for address in (_UNTYPED, *([] if bar.objects else [_UNKNOWN])):
        bar.go_to(address)
        bar.choose("DPST-1-1")
        assert not bar.can_write and bar.panel.screen.shows(S.MONITOR_PROTECTED)
    _press_enter(bar)
    assert bar.panel.sent == []


def _press_enter(bar: Bar) -> None:
    with bar.monkeypatch.context() as patch:
        patch.setattr(bar.value, "render", lambda *_args, **_kwargs: True)
        bar.frame()


def test_blocked_bus_writes_send_nothing(bar: Bar) -> None:
    bar.panel.connection.block_bus_writes = True
    for address in (_UNTYPED, *([] if bar.objects else [_UNKNOWN])):
        bar.go_to(address)
        bar.choose("DPST-1-1")
        bar.panel.screen.click(bar.write)
    assert bar.panel.sent == []


def test_an_address_secured_on_the_connection_is_refused(bar: Bar) -> None:
    asked: list[tuple[str, bool]] = []

    def refusal(address: str, *, write: bool) -> str:
        asked.append((address, write))
        return "No suitable device"

    bar.monkeypatch.setattr(bar.panel.connection, "secure_sender_refusal", refusal)
    addresses = [_UNTYPED, *([] if bar.objects else [_UNKNOWN])]
    for address in addresses:
        bar.go_to(address)
        bar.choose("DPST-1-1")
        bar.panel.screen.click(bar.write)
    assert asked == [(address, True) for address in addresses]
    assert bar.panel.sent == []


@pytest.mark.parametrize("text", ["0/0/0", "0/0", "0"])
def test_the_broadcast_address_has_no_drop_down(commands: Bar, text: str) -> None:
    commands.go_to(text)
    assert commands.shown is None and not commands.can_write
    assert commands.panel.screen.shows(S.MONITOR_INVALID_ADDRESS)


# --- The same telegram as over MCP -----------------------------------------------------------


def _number(text: str) -> Callable[[Any], None]:
    return lambda editor: setattr(editor, "text", text)


def _dim(editor: Any) -> None:
    fields = {item.name: item for item in editor.fields}
    fields["control"].selected = fields["control"].choices.index("increase")
    fields["step_code"].text = "3"


@pytest.mark.parametrize(
    ("dpt", "token", "enter", "value", "expected"),
    [
        (
            "1.001",
            "DPST-1-1",
            lambda editor: setattr(editor, "selected", 1),
            "on",
            DPTBinary(1),
        ),
        ("5.001", "DPST-5-1", _number("50"), "50", DPTArray((0x80,))),
        ("9.001", "DPST-9-1", _number("21"), "21", DPTArray((0x0C, 0x1A))),
        (
            "3.007",
            "DPST-3-7",
            _dim,
            {"control": "increase", "step_code": 3},
            DPTBinary(0b1011),
        ),
    ],
)
async def test_the_payload_is_that_of_the_mcp_tool(
    commands: Bar,
    tmp_path: Path,
    dpt: str,
    token: str,
    enter: Callable[[Any], None],
    value: Any,
    expected: DPTArray | DPTBinary,
) -> None:
    commands.go_to(_UNKNOWN)
    commands.choose(token)
    enter(commands.value._editor)
    commands.panel.screen.click(_WRITE)

    ctx = _build_ctx(tmp_path)
    sent: list[tuple[str, object]] = []
    ctx.monitor.elsewhere_available = lambda: True
    ctx.monitor.send_elsewhere = lambda address, apci: (
        sent.append((address, apci)) or True
    )
    async with Client(build_server(ctx)) as client:
        await _data(
            client, "monitor_send_write", address=_UNKNOWN, value=value, dpt=dpt
        )
    assert commands.panel.sent == sent == [(_UNKNOWN, GroupValueWrite(expected))]


# --- With the mouse, also where the window is narrow -----------------------------------------


class Mouse:
    """The panel in a window ``width`` wide, used with the mouse."""

    def __init__(
        self, panel: Panel, monkeypatch: pytest.MonkeyPatch, width: int
    ) -> None:
        self.panel, self.width = panel, width
        panel.screen.size = (width, 700)
        imgui.get_io().display_size = imgui.ImVec2(width + 200, 800)
        # Where the content of the window ends on the screen, of the frame drawn last.
        self.edge = 0.0
        imgui.get_io().config_input_trickle_event_queue = False
        self.rects: dict[str, tuple[float, float, float, float]] = {}
        real_combo, real_select = dpt_select.begin_combo, imgui.selectable

        def note(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.rects[label] = (low.x, low.y, high.x, high.y)

        def begin(label: str, preview: str) -> bool:
            is_open = real_combo(label, preview)
            if not is_open:
                note(label)
            return is_open

        def selectable(label: str, *args: Any) -> Any:
            result = real_select(label, *args)
            note(label)
            return result

        real_button = imgui.button

        def button(label: str, *args: Any) -> bool:
            result = real_button(label, *args)
            note(label)
            if label == _WRITE:
                self.edge = right_edge()
            return result

        monkeypatch.setattr(dpt_select, "begin_combo", begin)
        monkeypatch.setattr(imgui, "selectable", selectable)
        monkeypatch.setattr(imgui, "button", button)

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            self.rects.clear()
            imgui.get_io().delta_time = 1 / 60
            self.panel.screen.frame()

    def click(self, label: str) -> None:
        left, top, right, bottom = self.rects[label]
        io = imgui.get_io()
        io.add_mouse_pos_event((left + right) / 2, (top + bottom) / 2)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(30)


@pytest.fixture
def mouse(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Mouse]:
    panel.index.type_names = _NAMES
    yield Mouse(panel, monkeypatch, request.param)


@pytest.mark.parametrize("mouse", [360, 1000], indirect=True, ids=["narrow", "wide"])
def test_a_type_is_chosen_and_sent_with_the_mouse(mouse: Mouse) -> None:
    mouse.panel.panel._cmd_address = _UNKNOWN
    mouse.frames()
    mouse.click("##mon_cmd_type")
    mouse.click("1.001 switch##DPST-1-1")
    for label in ("##mon_cmd_type", _WRITE, _READ):
        assert mouse.rects[label][2] <= mouse.edge, f"{label} is cut off"
    mouse.panel.screen.click(_WRITE)
    assert mouse.panel.sent == [(_UNKNOWN, GroupValueWrite(DPTBinary(0)))]


@pytest.mark.parametrize("mouse", [360], indirect=True)
def test_an_open_list_does_not_choose_for_the_next_address(mouse: Mouse) -> None:
    mouse.panel.panel._cmd_address = _UNKNOWN
    mouse.frames()
    mouse.click("##mon_cmd_type")
    assert "1.001 switch##DPST-1-1" in mouse.rects
    mouse.panel.panel._cmd_address = "9/1/31"
    mouse.frames()
    assert "1.001 switch##DPST-1-1" not in mouse.rects


def test_without_master_data_it_says_that_there_are_no_types(bar: Bar) -> None:
    bar.panel.index.type_names = {}
    bar.go_to(_UNTYPED)
    assert bar.panel.screen.shows(WIDGET_S.DPT_TYPES_MISSING)
    assert not bar.can_write
    bar.panel.index.type_names = _NAMES
    bar.frame()
    assert not bar.panel.screen.shows(WIDGET_S.DPT_TYPES_MISSING)


def test_the_tooltip_without_an_address_asks_for_one(commands: Bar) -> None:
    commands.go_to("")
    assert S.MONITOR_UNKNOWN_ADDRESS in commands.tooltips
    assert WIDGET_S.DPT_CHOOSE_TYPE not in commands.tooltips


def test_a_telegram_without_a_value_changes_only_the_address(commands: Bar) -> None:
    commands.go_to(_UNKNOWN)
    commands.choose("DPST-1-1")
    view = commands.panel.panel._views[MonitorKind.GROUP]
    frame = SimpleNamespace(
        group_value=True, destination=GroupAddress(_UNKNOWN).raw, value_payload=None
    )
    commands.monkeypatch.setattr(view, "focused", SimpleNamespace(frame=frame))
    commands.panel.panel._prefill_from_selection(commands.panel.index)
    assert commands.panel.panel._cmd_address == _UNKNOWN
    _type_address(commands.panel, _UNKNOWN)
    assert commands.shown == "DPST-1-1"
