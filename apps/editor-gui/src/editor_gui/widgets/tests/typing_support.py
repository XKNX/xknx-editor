"""Real typing in a value field: imgui itself keeps the text typed while the cursor is in it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui


class Typist:
    """Clicks the text field ``widget_id``, types in it and presses Enter; ``frame`` draws one."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, frame: Callable[[], None], widget_id: str
    ) -> None:
        self._frame = frame
        self._place: imgui.ImVec2 | None = None
        imgui.get_io().config_input_trickle_event_queue = False
        real = imgui.input_text_with_hint

        def field(label: str, *args: Any) -> Any:
            result = real(label, *args)
            if label == f"##{widget_id}":
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self._place = (low + high) * 0.5
            return result

        monkeypatch.setattr(imgui, "input_text_with_hint", field)

    def frame(self) -> None:
        self._place = None
        imgui.get_io().delta_time = 1 / 60
        self._frame()

    def click(self) -> None:
        self.frame()
        self.frame()
        assert self._place is not None, "no text field"
        io = imgui.get_io()
        io.add_mouse_pos_event(self._place.x, self._place.y)
        self.frame()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frame()
        # Not a double click with the next one, which selects the text.
        for _ in range(30):
            self.frame()

    def type(self, text: str) -> None:
        """Click the field and type ``text``; the cursor stays in it."""
        self.click()
        imgui.get_io().add_input_characters_utf8(text)
        self.frame()
        assert imgui.get_io().want_text_input

    def enter(self) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(imgui.Key.enter, down)
            self.frame()
