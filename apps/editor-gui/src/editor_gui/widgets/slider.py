"""A slider for whole numbers that stays within its range, also when a value is typed into it."""

from __future__ import annotations

from imgui_bundle import imgui


def slider_int(label: str, value: int, minimum: int, maximum: int) -> tuple[bool, int]:
    """``imgui.slider_int`` for a value that is used as it is (a channel, an index): imgui itself
    takes any number typed into a slider (Ctrl+click)."""
    return imgui.slider_int(
        label, value, minimum, maximum, "%d", imgui.SliderFlags_.always_clamp
    )
