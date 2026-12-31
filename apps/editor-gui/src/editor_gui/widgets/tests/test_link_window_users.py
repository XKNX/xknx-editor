"""The window for linking a group object tells who uses each group address: dimmed in its row,
and all of them in a tooltip, which follows the arrow keys too, or with a long press."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import description
from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.tests.link_window_rows_support import _LONG, _OBJECT, _Window
from editor_gui.widgets.tests.link_window_rows_support import _context as _context

_SENDER = "Sender: 1.1.1  Push button in the kitchen"
_LIST = "1.1.1  Push button in the kitchen: 3  Rocker (Sends)\n+ 4 more"


class _Users(_Window):
    """The window with users of every address but the second."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, count: int = 100, **options: Any
    ) -> None:
        self.asked: list[int] = []
        # The tooltip beside a row, with the edges of the row.
        self.beside: tuple[str, imgui.ImVec2, imgui.ImVec2] | None = None

        def users(ga_id: int) -> Any:
            self.asked.append(ga_id)
            if ga_id == 1:
                return None
            return SimpleNamespace(short=_SENDER, whole=_LIST)

        def beside(text: str, low: imgui.ImVec2, high: imgui.ImVec2) -> None:
            self.beside = (text, low, high)

        monkeypatch.setattr(widgets, "tooltip_beside", beside)
        super().__init__(monkeypatch, count, get_address_users=users, **options)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.beside = None
            super().frames()

    def type(self, text: str) -> None:
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(3)


def _opened(monkeypatch: pytest.MonkeyPatch, **options: Any) -> _Users:
    window = _Users(monkeypatch, 50, height=1500, **options)
    window.set_types("DPST-1-1", None, "DPST-1-1", None, "DPST-1-1")
    window.open_all()
    return window


def test_the_users_are_dimmed_behind_name_and_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _opened(monkeypatch, width=800)
    dimmed = imgui.get_color_u32(imgui.Col_.text_disabled)
    name, dpt, users = window.texts[0]
    assert [t[0] for t in (name, dpt, users)] == [
        "0/0/0  Light 0",
        "1.001 Switch",
        _SENDER,
    ]
    assert users[2] == dimmed and name[2] != dimmed
    assert users[1].x > dpt[1].x + imgui.calc_text_size(dpt[0]).x
    # Without a type right behind the name; nothing where it is not known.
    assert [t[0] for t in window.texts[3]] == ["0/0/3  Light 3", _SENDER]
    assert [t[0] for t in window.texts[1]] == ["0/0/1  Light 1"]


@pytest.mark.parametrize("width", [484, 320, 200])
def test_number_and_name_are_not_cut_for_the_users(
    monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    with monkeypatch.context() as patch:
        plain = _Window(patch, 50, height=1500, width=width)
        plain.set_types("DPST-1-1", None, "DPST-1-1", None, "DPST-1-1")
        plain.open_all()
        names = {row: texts[0][0] for row, texts in plain.texts.items()}
    window = _opened(monkeypatch, width=width)
    assert {row: texts[0][0] for row, texts in window.texts.items()} == names
    right = window.list.inner_rect.max.x
    for texts in window.texts.values():
        text, place, _ = texts[-1]
        assert place.x + imgui.calc_text_size(text).x <= right + 1
    # The long name has all the room, as before.
    assert _SENDER[:6] not in "".join(t[0] for t in window.texts[4])
    # In a normal and in a narrow window something of the users is read.
    shown = window.texts[3][-1][0]
    assert shown.startswith("Sender") == (width > 200)
    if width == 320:
        assert shown.endswith("…")


def test_the_tooltip_lists_the_users(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _opened(monkeypatch, size="1 Byte")
    assert window.hover(3) == _LIST
    # With the other reasons for a tooltip above.
    whole, reason, users = window.hover(4).split("\n", 2)
    assert whole.startswith("0/0/4  Living")
    assert reason == "1 Bit, the object has 1 Byte"
    assert users == _LIST
    assert window.hover(1) == ""


def test_the_address_chosen_with_the_keyboard_tells_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Users(monkeypatch)
    window.type("0/0/2")
    # Several are found and none is chosen yet.
    assert window.beside is None
    window.key(imgui.Key.down_arrow)
    assert window.beside is not None and window.beside[0] == _LIST
    first = window.beside[1].y
    window.key(imgui.Key.down_arrow)
    assert window.beside is not None and window.beside[1].y > first
    # The mouse takes over, and the keyboard again.
    assert window.hover(23) == _LIST
    assert window.beside is None
    window.key(imgui.Key.down_arrow)
    assert window.beside is not None and window.tooltip == ""


def test_the_only_address_found_tells_its_users_before_enter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Users(monkeypatch)
    window.type("0/1/33")
    assert window.beside is not None and window.beside[0] == _LIST
    window.key(imgui.Key.enter)
    # It is linked as before, without a question.
    assert window.linked == [(_OBJECT, 83)]


def test_a_right_click_lists_the_users_without_linking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    real = imgui.text_unformatted

    def noted(text: str) -> None:
        texts.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_unformatted", noted)
    window = _opened(monkeypatch, width=320)
    window.hover(3)
    for down in (True, False):
        imgui.get_io().add_mouse_button_event(1, down)
        window.frames()
    texts.clear()
    window.frames(2)
    assert _LIST in texts
    assert window.linked == []


def test_the_search_does_not_look_at_the_users(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Users(monkeypatch)
    for text in ("kitchen", "Rocker", "1.1.1"):
        window.search(text)
        assert not window.drawn, text


def test_only_the_rows_drawn_are_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Users(monkeypatch, 5000)
    window.search("/")
    window.asked.clear()
    window.frames()
    assert 0 < len(window.asked) < 60


def test_a_name_with_no_room_left_shows_no_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _opened(monkeypatch, width=484)
    assert window.hover(4) == f"0/0/4  {_LONG}  1.001 Switch\n{_LIST}"


def _place_beside(
    low: tuple[float, float], high: tuple[float, float]
) -> tuple[Any, Any]:
    """Where the tooltip for a row from ``low`` to ``high`` is drawn on an 800 x 600 screen."""
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.add_mouse_pos_event(400, 300)
    for _ in range(3):
        io.delta_time = 1 / 60
        imgui.new_frame()
        imgui.begin("list")
        description.tooltip_beside(_LIST, imgui.ImVec2(*low), imgui.ImVec2(*high))
        imgui.end()
        imgui.end_frame()
    tooltip = next(
        w
        for w in imgui.get_current_context().windows
        if w.name.startswith("##Tooltip") and w.active
    )
    return tooltip.pos, tooltip.size


def test_the_tooltip_of_the_keyboard_covers_no_other_row() -> None:
    # Right of the row, left of it, and below or above a row as wide as the screen.
    at, _ = _place_beside((10, 100), (300, 115))
    assert at.x > 300 and at.y == 100
    at, size = _place_beside((450, 100), (790, 115))
    assert at.x + size.x < 450 and at.y == 100
    at, _ = _place_beside((5, 100), (795, 115))
    assert at.y == 115
    at, size = _place_beside((5, 580), (795, 595))
    assert at.y + size.y <= 580
    at, size = _place_beside((10, 580), (300, 595))
    assert at.x > 300 and at.y + size.y <= 600
