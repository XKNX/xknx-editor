"""The button that switches a device's programming LED, and what the device view says while the LED
is on (see :mod:`editor_gui.programming_led`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.device import Device
from editor_gui.plugins.project.strings import S
from editor_gui.programming_led import Led
from editor_gui.theme import status_color
from editor_gui.widgets.description import wrapped_tooltip
from editor_gui.widgets.flow import button_width, same_line_if_fits


@dataclass(frozen=True)
class ProgrammingLedActions:
    # The device whose LED the editor has on.
    current: Callable[[], Led | None]
    # Why the LED of a device can't be switched on now.
    refusal: Callable[[Device], str | None]
    switch: Callable[[Device, bool], None]


def programming_led_button(
    actions: ProgrammingLedActions, device: Device, *, first: bool
) -> None:
    """Switches the device's LED on, or off again while the editor has it on."""
    led = actions.current()
    on = led is not None and led.node_id == device.node_id
    label = S.BTN_PROGRAMMING_LED_OFF if on else S.BTN_PROGRAMMING_LED_ON
    refusal = None if on else actions.refusal(device)
    if not first:
        same_line_if_fits(button_width(label))
    imgui.begin_disabled(refusal is not None)
    if imgui.button(label):
        actions.switch(device, not on)
    imgui.end_disabled()
    if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
        hint = refusal or S.PROGRAMMING_LED_HINT
        if refusal is None and led is not None and not on:
            hint = f"{S.PROGRAMMING_LED_OTHER_FIRST.format(device=led.label)}\n{hint}"
        wrapped_tooltip(hint)


def programming_led_state(actions: ProgrammingLedActions, device: Device) -> None:
    """Says that the device's LED is on, and for how long yet."""
    led = actions.current()
    if led is None or led.node_id != device.node_id:
        return
    if led.unconfirmed:
        text = S.PROGRAMMING_LED_UNCONFIRMED.format(device=led.label)
    else:
        minutes, seconds = divmod(led.seconds_left, 60)
        text = S.PROGRAMMING_LED_IS_ON.format(time=f"{minutes}:{seconds:02}")
    imgui.push_style_color(imgui.Col_.text, status_color("warning"))
    imgui.text_wrapped(text)
    imgui.pop_style_color()
