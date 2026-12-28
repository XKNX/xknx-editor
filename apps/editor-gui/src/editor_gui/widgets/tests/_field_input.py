"""Real mouse and keyboard input on the parameter fields of a window."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import parameter_widgets, value_pickers
from editor_gui.widgets.tests._tree_input import LEFT, input_context
from xknxeditor.prod.parser_v2.ui import UiParameter

Rect = tuple[float, float, float, float]
WIDTH = 200.0


class Fields:
    """Parameter fields below each other. What a field stores is noted in ``stored`` and shown
    from then on, as in the editor. ``rects`` has where each item was drawn last, by its label."""

    def __init__(self, rects: dict[str, Rect]) -> None:
        self.rects = rects
        self.params: list[UiParameter] = []
        self.differs = False
        self.stored: list[str] = []
        self.draw: Callable[[], None] = self._draw_fields

    def show(self, widget: Any, value: str, *, differs: bool = False) -> None:
        """Show the field "p0", or one more below ("p1", ...)."""
        self.params.append(
            UiParameter(
                ref_id=f"p{len(self.params)}", label="", value=value, widget=widget
            )
        )
        self.differs = differs
        self.frames(3)

    def store(self, ref_id: str, value: str) -> None:
        self.stored.append(value)
        self.differs = False
        self.params = [
            replace(p, value=value) if p.ref_id == ref_id else p for p in self.params
        ]

    def _draw_fields(self) -> None:
        for param in self.params:
            imgui.set_next_item_width(WIDTH)
            parameter_widgets.render_param_widget(
                param,
                param.ref_id,
                lambda value, ref=param.ref_id: self.store(ref, value),
                differs=self.differs,
            )

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            self.rects.clear()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(500, 700))
            imgui.begin("Parameters")
            self.draw()
            imgui.end()
            imgui.end_frame()

    # Mouse

    def move(self, label: str, x: float = 0.5, y: float = 0.5) -> None:
        """Move the pointer into the item ``label``, ``x`` and ``y`` from 0 to 1 across it."""
        left, top, right, bottom = self.rects[label]
        imgui.get_io().add_mouse_pos_event(
            left + (right - left) * x, top + (bottom - top) * y
        )
        self.frames(2)

    def button(self, down: bool, button: int = LEFT) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frames(2)

    def click(
        self, label: str, x: float = 0.5, y: float = 0.5, button: int = LEFT
    ) -> None:
        self.move(label, x, y)
        self.button(True, button)
        self.button(False, button)
        self.frames(2)

    # Keyboard

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frames()
        io.add_key_event(key, False)
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(2)

    def type(self, text: str) -> None:
        """Type ``text`` in place of the text of the field that is being edited."""
        self.key(imgui.Key.a, imgui.Key.mod_ctrl)
        self.key(imgui.Key.delete)
        for char in text:
            imgui.get_io().add_input_character(ord(char))
            self.frames()

    def edit(self, label: str = "##p0") -> None:
        """Start typing into a field."""
        self.click(label, x=0.1)

    def edit_slider(self, label: str = "##p0") -> None:
        """Start typing into a slider (Ctrl+click)."""
        self.move(label)
        imgui.get_io().add_key_event(imgui.Key.mod_ctrl, True)
        self.frames()
        self.button(True)
        self.button(False)
        imgui.get_io().add_key_event(imgui.Key.mod_ctrl, False)
        self.frames(2)

    def enter(self, text: str, label: str = "##p0") -> None:
        self.edit(label)
        self.type(text)
        self.key(imgui.Key.enter)


_ITEMS = (
    "input_text",
    "input_text_with_hint",
    "slider_float",
    "slider_int",
    "invisible_button",
    "arrow_button",
    "button",
    "selectable",
    "menu_item",
    "checkbox",
    "radio_button",
    "color_button",
    "color_picker3",
    "begin_combo",
    "begin_tab_item",
    "text",
)


@pytest.fixture
def fields(monkeypatch: pytest.MonkeyPatch) -> Iterator[Fields]:
    rects: dict[str, Rect] = {}

    def noted(real: Callable[..., Any]) -> Callable[..., Any]:
        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            rects[label] = (low.x, low.y, high.x, high.y)
            return result

        return item

    for name in _ITEMS:
        monkeypatch.setattr(imgui, name, noted(getattr(imgui, name)))
    # What a field a test before left open keeps.
    monkeypatch.setattr(parameter_widgets, "_slider_values", {})
    monkeypatch.setattr(parameter_widgets, "_slider_texts", {})
    monkeypatch.setattr(value_pickers, "_dragged_color", [])
    monkeypatch.setattr(value_pickers, "_shown_month", {})
    with input_context():
        # Ctrl is the shortcut key on every system.
        imgui.get_io().config_mac_osx_behaviors = False
        yield Fields(rects)
