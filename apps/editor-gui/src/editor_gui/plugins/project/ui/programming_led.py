"""The button that switches a device's programming LED, and what the device view says while the LED
is on (see :mod:`xknxeditor.app.programming_led`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.flow import button_width, same_line_if_fits
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.programming_led import Led


@dataclass(frozen=True)
class ProgrammingLedActions:
    # The device whose LED the editor has on.
    current: Callable[[], Led | None]
    switch: Callable[[Device, bool], None]


def programming_led_button(
    actions: ProgrammingLedActions, device: Device, *, first: bool
) -> None:
    """Puts the device into programming mode, which its LED shows, or ends it again: it is
    highlighted meanwhile. It waits in the queue while another operation runs, as the actions
    beside it do."""
    led = actions.current()
    on = led is not None and led.is_at(device)
    label = S.BTN_PROGRAMMING_MODE
    if not first:
        same_line_if_fits(button_width(label))
    imgui.begin_disabled(not on and not device.individual_address)
    if on:
        tint = status_color("warning")
        imgui.push_style_color(
            imgui.Col_.button, imgui.ImVec4(tint.x, tint.y, tint.z, 0.35)
        )
    if imgui.button(label):
        actions.switch(device, not on)
    if on:
        imgui.pop_style_color()
    imgui.end_disabled()


def programming_led_state(actions: ProgrammingLedActions, device: Device) -> None:
    """Says that the device's LED is on, and for how long yet."""
    led = actions.current()
    if led is None or not led.is_at(device):
        return
    if led.unconfirmed:
        text = M.PROGRAMMING_LED_UNCONFIRMED.format(device=led.label)
    else:
        minutes, seconds = divmod(led.seconds_left, 60)
        text = S.PROGRAMMING_LED_IS_ON.format(time=f"{minutes}:{seconds:02}")
    imgui.push_style_color(imgui.Col_.text, status_color("warning"))
    imgui.text_wrapped(text)
    imgui.pop_style_color()
