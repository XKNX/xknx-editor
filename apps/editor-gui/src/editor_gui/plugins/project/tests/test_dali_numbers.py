"""The numbers typed in the windows of the DALI gateways that choose what an action reaches: one out
of range reaches nothing, and every other one gets the telegrams it always got."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.gira_dali import read_project_line, set_identifying
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.gira_dali_window import Gateway
from xknxeditor.dali.gira import (
    GiraChannelType,
    GiraDimmDirection,
    activate_scene,
    dimm_channel,
    learn_scene,
    switch_channel,
    switch_evg,
)

from .gira_dali_window import GiraWindow, imgui_screen

Rect = tuple[float, float, float, float]
_ADDRESS = f"{M.E64_SHORT_ADDRESS} (0..63)"
_TARGET = f"{S.GIRA_DALI_TARGET_SA} (0..63)"
_GROUP = f"{S.E64_GROUP} (1..32)"
_SINGLE = f"{S.E64_SINGLE_ECG} (1..64)"
_SCENE = f"{S.DALI_SCENE} (1..64)"
_SENSOR = f"{S.GIRA_DALI_CONTROL_DEVICES} (0..63)##sensor_sa"


def _choose_line(window: GiraWindow, line: int) -> None:
    """Line 0 has an ECG and a list of the groups and single ECGs; line 1 has neither, so that
    their numbers are typed."""
    window.panel._state(window.device).line = line


class MouseWindow:
    """The Gira window used with the mouse and the keyboard, its operations as in
    :class:`GiraWindow`."""

    def __init__(self, tab: str, line: int, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.MonkeyPatch.context() as scripted:
            self.window = GiraWindow(scripted)
        _choose_line(self.window, line)
        self.tab = tab
        self.ids: list[str] = []
        self.rects: dict[str, Rect] = {}
        self.texts: list[str] = []
        real = {n: getattr(imgui, n) for n in ("push_id", "pop_id", "text_wrapped")}

        def push(key: Any) -> None:
            self.ids.append(str(key))
            real["push_id"](key)

        def pop() -> None:
            self.ids.pop()
            real["pop_id"]()

        def text(shown: str) -> None:
            self.texts.append(shown)
            real["text_wrapped"](shown)

        monkeypatch.setattr(imgui, "push_id", push)
        monkeypatch.setattr(imgui, "pop_id", pop)
        monkeypatch.setattr(imgui, "text_wrapped", text)
        for name in ("button", "input_text", "selectable"):
            monkeypatch.setattr(imgui, name, self._noted(getattr(imgui, name)))
        tab_item = imgui.begin_tab_item

        def begin_tab_item(label: str) -> Any:
            chosen = label.endswith("###gira_test_" + self.tab)
            return tab_item(
                label, flags=imgui.TabItemFlags_.set_selected if chosen else 0
            )

        monkeypatch.setattr(imgui, "begin_tab_item", begin_tab_item)
        monkeypatch.setattr(
            "editor_gui.plugins.project.ui.gira_dali.collapsing_header", lambda *_: True
        )
        self.frames(4)

    def _noted(self, real: Any) -> Any:
        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            # The parts of a number field are told apart by its label.
            name = label if label not in ("##number", "+", "-") else self.ids[-1]
            if label in ("+", "-"):
                name += label
            self.rects.setdefault(name, (low.x, low.y, high.x, high.y))
            return result

        return item

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.rects.clear()
            self.texts.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1300, 1700))
            imgui.begin("DALI")
            self.window.panel.render(self.window.device, connected=True)
            imgui.end()
            imgui.end_frame()

    def click(self, label: str) -> None:
        left, top, _, bottom = self.rects[label]
        io = imgui.get_io()
        io.add_mouse_pos_event(left + 5, (top + bottom) / 2)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(2)

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames()

    def type(self, field: str, text: str, *, enter: bool) -> None:
        self.click(field)
        io = imgui.get_io()
        io.add_key_event(imgui.Key.mod_ctrl, True)
        self.key(imgui.Key.a)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        self.key(imgui.Key.delete)
        io.add_input_characters_utf8(text)
        self.frames(2 + len(text))
        if enter:
            self.key(imgui.Key.enter)

    def sent(self) -> list[tuple[int, bytes]]:
        """What the gateway gets from the operation the last click queued."""
        self.window.gateway.sent.clear()
        asyncio.run(self.window.execute(writes=True))
        self.frames(2)  # without the note that it runs, which moves what is below
        return list(self.window.gateway.sent)


@pytest.fixture
def mouse(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., MouseWindow]]:
    with imgui_screen():
        imgui.get_io().config_mac_osx_behaviors = False
        yield lambda tab, line=1: MouseWindow(tab, line, monkeypatch)
    forget_shown_tab_bars()


# --- the telegrams -----------------------------------------------------------------------------

Send = Callable[[Any, int], Awaitable[object]]


def _identify(kind: Any, start: bool) -> Send:
    return lambda gateway, number: set_identifying(gateway, (kind, 1, number), start)


def _switch(kind: GiraChannelType, on: bool) -> Send:
    return lambda gateway, number: switch_channel(gateway, kind, number, on, line=1)


def _dim(kind: GiraChannelType, direction: GiraDimmDirection, start: bool) -> Send:
    return lambda gateway, number: dimm_channel(
        gateway, kind, number, direction, start, line=1
    )


def _channel(kind: GiraChannelType) -> dict[str, Send]:
    return {
        M.DALI_SWITCH_ON: _switch(kind, True),
        M.DALI_SWITCH_OFF: _switch(kind, False),
        M.GIRA_DALI_DIM_UP: _dim(kind, GiraDimmDirection.UP, True),
        M.GIRA_DALI_DIM_DOWN: _dim(kind, GiraDimmDirection.DOWN, True),
        M.DALI_STOP: _dim(kind, GiraDimmDirection.UP, False),
    }


# The tab and the field, its numbers, and what each button of it sends for a number.
_FIELDS: dict[str, tuple[str, str, range, dict[str, Send]]] = {
    "short address": (
        "ecg",
        _ADDRESS,
        range(64),
        {
            M.DALI_BLINK: _identify("ecg", True),
            M.DALI_STOP: _identify("ecg", False),
            M.DALI_SWITCH_ON: lambda g, n: switch_evg(g, n, True, line=1),
            M.DALI_SWITCH_OFF: lambda g, n: switch_evg(g, n, False, line=1),
            S.GIRA_DALI_EMERGENCY_IDENT: _identify("emergency", True),
            f"{M.DALI_STOP}##em_stop": _identify("emergency", False),
        },
    ),
    "group": ("groups", _GROUP, range(1, 33), _channel(GiraChannelType.GROUP)),
    "single": (
        "single",
        _SINGLE,
        range(1, 65),
        _channel(GiraChannelType.SINGLE_DEVICE),
    ),
    "scene": (
        "scenes",
        _SCENE,
        range(1, 65),
        {
            M.E64_CALL_SCENE: lambda g, n: activate_scene(g, n, line=1),
            M.GIRA_DALI_LEARN_SCENE: lambda g, n: learn_scene(g, n, line=1),
        },
    ),
    "sensor": (
        "ecg",
        _SENSOR,
        range(64),
        {
            f"{M.GIRA_DALI_IDENTIFY}##sensor_ident": _identify("sensor", True),
            f"{M.DALI_STOP}##sensor_stop": _identify("sensor", False),
        },
    ),
}


def _telegrams(send: Send, number: int) -> list[tuple[int, bytes]]:
    gateway = Gateway()
    asyncio.run(_awaited(send(gateway, number)))
    return gateway.sent


async def _awaited(sending: Awaitable[object]) -> None:
    await sending


@pytest.mark.parametrize("name", _FIELDS)
def test_every_valid_number_sends_what_it_always_sent(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab, field, numbers, actions = _FIELDS[name]
    with imgui_screen():
        window = GiraWindow(monkeypatch)
        window.tab = tab
        _choose_line(window, 1)
        monkeypatch.setattr(
            "editor_gui.plugins.project.ui.gira_dali.collapsing_header", lambda *_: True
        )
        for number in numbers:
            window.inputs[field] = number
            for button, send in actions.items():
                window.frame(button)
                assert window.clicked, (number, button)
                window.gateway.sent.clear()
                asyncio.run(window.execute(writes=True))
                expected = _telegrams(send, number)
                assert expected and window.gateway.sent == expected, (number, button)


@pytest.mark.parametrize("name", _FIELDS)
@pytest.mark.parametrize("enter", [True, False])
def test_a_typed_number_reaches_what_it_names(
    mouse: Callable[..., MouseWindow], name: str, enter: bool
) -> None:
    tab, field, numbers, actions = _FIELDS[name]
    window = mouse(tab)
    button, send = next(iter(actions.items()))
    for number in (numbers[-1], numbers[0], 17):
        window.type(field, str(number), enter=enter)
        window.click(button)
        assert window.sent() == _telegrams(send, number)


# --- out of range ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", _FIELDS)
@pytest.mark.parametrize("typed", ["over", "-1", "4294967301", ""])
@pytest.mark.parametrize("enter", [True, False])
def test_a_number_out_of_range_reaches_nothing(
    mouse: Callable[..., MouseWindow], name: str, typed: str, enter: bool
) -> None:
    tab, field, numbers, actions = _FIELDS[name]
    window = mouse(tab)
    named = f"Enter a value from {numbers[0]} to {numbers[-1]}."
    assert named not in window.texts
    window.type(field, str(numbers[-1] + 1) if typed == "over" else typed, enter=enter)
    for button in actions:
        window.click(button)
        assert not window.window.pending, button
        assert named in window.texts
    # Correcting it is enough.
    window.type(field, "5", enter=enter)
    assert named not in window.texts
    button, send = next(iter(actions.items()))
    window.click(button)
    assert window.sent() == _telegrams(send, 5)


@pytest.mark.parametrize("name", _FIELDS)
def test_plus_and_minus_end_at_the_range(
    mouse: Callable[..., MouseWindow], name: str
) -> None:
    tab, field, numbers, actions = _FIELDS[name]
    window = mouse(tab)
    button, send = next(iter(actions.items()))
    for typed, sign in ((numbers[-1], "+"), (numbers[0], "-")):
        window.type(field, str(typed), enter=False)
        window.click(field + sign)
        window.click(button)
        assert window.sent() == _telegrams(send, typed)
    window.type(field, "8", enter=False)
    window.click(field + "+")
    window.click(button)
    assert window.sent() == _telegrams(send, 9)


@pytest.mark.parametrize("typed", ["64", "-1", "4294967301", ""])
@pytest.mark.parametrize("enter", [True, False])
def test_an_ecg_is_not_moved_to_another_target(
    mouse: Callable[..., MouseWindow], typed: str, enter: bool
) -> None:
    window = mouse("ecg", 0)
    before = read_project_line(window.window.device, 0)
    window.type(_TARGET, typed, enter=enter)
    window.click(S.GIRA_DALI_MOVE_OR_SWAP)
    assert "Enter a value from 0 to 63." in window.texts
    assert not window.window.edits
    assert read_project_line(window.window.device, 0) == before
    window.type(_TARGET, "9", enter=enter)
    window.click(S.GIRA_DALI_MOVE_OR_SWAP)
    line = read_project_line(window.window.device, 0)
    assert line is not None and line.groups == {1: (9,)}


def test_a_short_address_out_of_range_changes_nothing_in_the_project(
    mouse: Callable[..., MouseWindow],
) -> None:
    """Address 0, the one valid last, has an ECG in the project."""
    window = mouse("ecg", 0)
    window.type(_ADDRESS, "64", enter=False)
    window.type(_TARGET, "9", enter=False)
    for button in (
        S.GIRA_DALI_MOVE_OR_SWAP,
        f"{S.E64_REMOVE}##remove_ecg",
        f"{S.E64_APPLY}##edit_groups",
    ):
        window.click(button)
        assert not window.window.edits, button


def test_an_ecg_chosen_in_the_list_replaces_a_number_out_of_range(
    mouse: Callable[..., MouseWindow],
) -> None:
    window = mouse("ecg", 0)
    window.type(_ADDRESS, "64", enter=False)
    row = next(label for label in window.rects if label.startswith("0##"))
    window.click(row)
    assert "Enter a value from 0 to 63." not in window.texts
    window.click(M.DALI_SWITCH_OFF)
    expected = Gateway()
    asyncio.run(switch_evg(expected, 0, False, line=0))
    assert window.sent() == expected.sent


@pytest.mark.parametrize(
    ("option", "field", "kind"),
    [
        (S.GIRA_DALI_AUTO_BLINK, _ADDRESS, "ecg"),
        (S.GIRA_DALI_AUTO_IDENTIFY, _SENSOR, "sensor"),
    ],
)
def test_identifying_by_itself_stops_while_the_number_is_out_of_range(
    monkeypatch: pytest.MonkeyPatch, option: str, field: str, kind: str
) -> None:
    with imgui_screen():
        window = GiraWindow(monkeypatch)
        monkeypatch.setattr(
            "editor_gui.plugins.project.ui.gira_dali.collapsing_header", lambda *_: True
        )

        _choose_line(window, 1)

        def sent() -> list[tuple[int, bytes]]:
            window.gateway.sent.clear()
            asyncio.run(window.execute(writes=True))
            return list(window.gateway.sent)

        window.inputs[field] = 6
        window.frame()
        window.frame(option)
        window.frame()
        assert sent() == _telegrams(_identify(kind, True), 6)
        window.inputs[field] = 64
        window.frame()
        window.frame()
        assert sent() == _telegrams(_identify(kind, False), 6)
        window.frame()
        assert not window.pending


class Typing:
    """Lamp or sensor 5 is identified by itself, and another number is typed over it, one key after
    the other. Each operation ends before the next key, so that every number that counts on the
    way would be sent."""

    def __init__(self, window: MouseWindow, option: str, field: str, kind: str) -> None:
        self.window = window
        self.field = field
        self.kind = kind
        self.sent: list[tuple[int, bytes]] = []
        window.type(field, "5", enter=True)
        # "auto_blink" or "auto_identify_sensor": the checkbox
        setattr(window.window.panel._state(window.window.device), option, True)
        self.frames(3)
        assert self.taken() == self.telegrams(True, 5)

    def frames(self, count: int) -> None:
        for _ in range(count):
            self.window.frames()
            if self.window.window.pending:
                gateway = self.window.window.gateway
                gateway.sent.clear()
                asyncio.run(self.window.window.execute(writes=True))
                self.sent += gateway.sent

    def taken(self) -> list[tuple[int, bytes]]:
        """What was sent since the last time."""
        sent, self.sent = self.sent, []
        return sent

    def telegrams(self, start: bool, number: int) -> list[tuple[int, bytes]]:
        return _telegrams(_identify(self.kind, start), number)

    def over(self, text: str) -> None:
        self.window.click(self.field)
        io = imgui.get_io()
        io.add_key_event(imgui.Key.mod_ctrl, True)
        self.window.key(imgui.Key.a)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        for digit in text:
            io.add_input_characters_utf8(digit)
            self.frames(10)

    def key(self, key: imgui.Key) -> None:
        self.window.key(key)
        self.frames(3)


@pytest.fixture(params=["blink", "identify"])
def typing(request: pytest.FixtureRequest, mouse: Callable[..., MouseWindow]) -> Typing:
    return Typing(
        mouse("ecg"),
        *{
            "blink": ("auto_blink", _ADDRESS, "ecg"),
            "identify": ("auto_identify_sensor", _SENSOR, "sensor"),
        }[request.param],
    )


def test_the_first_digit_of_a_number_is_not_identified_by_itself(
    typing: Typing,
) -> None:
    typing.over("12")
    assert not typing.taken()
    typing.key(imgui.Key.enter)
    assert typing.taken() == typing.telegrams(False, 5) + typing.telegrams(True, 12)


def test_typing_a_number_out_of_range_only_stops_what_is_identified(
    typing: Typing,
) -> None:
    typing.over("64")
    assert typing.taken() == typing.telegrams(False, 5)
    typing.key(imgui.Key.enter)
    assert not typing.taken()


def test_a_number_taken_back_with_escape_is_not_identified(typing: Typing) -> None:
    typing.over("12")
    typing.key(imgui.Key.escape)
    assert not typing.taken()


def test_a_number_typed_into_an_emptied_field_is_not_identified_in_part(
    typing: Typing,
) -> None:
    typing.over("")
    typing.window.key(imgui.Key.delete)
    typing.frames(5)
    assert typing.taken() == typing.telegrams(False, 5)
    typing.over("12")
    assert not typing.taken()
    typing.key(imgui.Key.enter)
    assert typing.taken() == typing.telegrams(True, 12)


def test_plus_held_down_is_not_followed_number_by_number(typing: Typing) -> None:
    window = typing.window
    left, top, right, bottom = window.rects[typing.field + "+"]
    io = imgui.get_io()
    io.add_mouse_pos_event((left + right) / 2, (top + bottom) / 2)
    typing.frames(2)
    io.add_mouse_button_event(0, True)
    typing.frames(60)
    assert not typing.taken()
    io.add_mouse_button_event(0, False)
    typing.frames(3)
    panel, device = window.window.panel, window.window.device
    state = panel._state(device)
    number = state.selected_sa if typing.kind == "ecg" else state.selected_sensor_sa
    assert number is not None and number > 5
    assert typing.taken() == typing.telegrams(False, 5) + typing.telegrams(True, number)


def test_a_typed_address_is_identified_when_another_tab_is_opened(
    mouse: Callable[..., MouseWindow],
) -> None:
    typing = Typing(mouse("ecg"), "auto_blink", _ADDRESS, "ecg")
    typing.over("12")
    typing.window.tab = "groups"
    typing.frames(4)
    assert typing.taken() == typing.telegrams(False, 5) + typing.telegrams(True, 12)


def test_why_the_project_buttons_are_disabled_shows_in_every_tab(
    mouse: Callable[..., MouseWindow],
) -> None:
    window = mouse("ecg", 0)
    reason = f"{M.E64_SHORT_ADDRESS}: Enter a value from 0 to 63."
    assert reason not in window.texts
    window.type(_ADDRESS, "64", enter=True)
    window.tab = "groups"
    window.frames(4)
    assert _ADDRESS not in window.rects
    assert reason in window.texts
