"""Typing a value into a slider: in an imgui context of the test, or for a test that puts its own
controls in the place of imgui's."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets.typed_numbers import use_system_decimal_separator


def taken(value: Any, args: tuple[Any, ...]) -> Any:
    """What a slider called with ``args`` (minimum, maximum, format, flags) makes of the typed
    ``value``: only one with ``always_clamp`` keeps it within the range."""
    if isinstance(value, str) or len(args) < 4:
        return value  # a text field with the same label
    if not args[3] & imgui.SliderFlags_.always_clamp:
        return value
    return min(max(value, args[0]), args[1])


def type_into_slider(render: Callable[[], object], widget: str, text: str) -> None:
    """Type ``text`` into the slider ``widget`` (Ctrl+click) and press Enter."""
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(600, 900)
    io.config_mac_osx_behaviors = False  # Ctrl stays Ctrl, on macOS too
    use_system_decimal_separator()  # as the app does at its start
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    middle: list[tuple[float, float]] = []

    def frame() -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(500, 800))
        imgui.begin("Page")
        render()
        imgui.end()
        imgui.end_frame()

    with pytest.MonkeyPatch.context() as patch:
        for name in ("slider_int", "slider_float", "slider_float2"):
            real = getattr(imgui, name)

            def slider(label: str, *args: object, _real: Any = real) -> Any:
                result = _real(label, *args)
                if label == widget and not middle:
                    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                    # The left half: of a pair of values, its first one.
                    middle.append(((low.x * 3 + high.x) / 4, (low.y + high.y) / 2))
                return result

            patch.setattr(imgui, name, slider)
        frame()
        io.add_mouse_pos_event(*middle[0])
        frame()
        io.add_key_event(imgui.Key.mod_ctrl, True)
        io.add_mouse_button_event(0, True)
        frame()
        io.add_mouse_button_event(0, False)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        frame()
        assert io.want_text_input
        io.add_input_characters_utf8(text)
        frame()
        for down in (True, False):
            io.add_key_event(imgui.Key.enter, down)
            frame()
        frame()
