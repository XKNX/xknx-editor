"""Zooming the editor, by the View menu, the command palette and Ctrl (Cmd on a Mac) with +, - and 0:
the font scale of the settings, or in the browser UI the zoom the controlling browser keeps."""

from __future__ import annotations

from imgui_bundle import imgui

from editor_gui import theme, web, window_title

# As in the browser UI's page (client.js).
STEPS = (0.5, 0.67, 0.75, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)
_TOLERANCE = 0.001

# The keys a keyboard layout can have a + on that ImGui does not name by it, but by what a US
# keyboard has at that place: GLFW's code of the place, and ImGui's key.
_PLUS_PLACES = {
    ord("1"): imgui.Key._1,
    ord("-"): imgui.Key.minus,
    ord("="): imgui.Key.equal,
    ord("["): imgui.Key.left_bracket,
    ord("]"): imgui.Key.right_bracket,
    ord("\\"): imgui.Key.backslash,
    ord(";"): imgui.Key.semicolon,
    ord("'"): imgui.Key.apostrophe,
    ord("`"): imgui.Key.grave_accent,
    ord(","): imgui.Key.comma,
    ord("."): imgui.Key.period,
    ord("/"): imgui.Key.slash,
}


def current() -> float:
    """The zoom (1.0: 100 %)."""
    hub = web.active_hub
    return hub.zoom if hub is not None else imgui.get_style().font_scale_main


def _target(direction: int) -> float | None:
    zoom = current()
    if direction == 0:
        return 1.0 if abs(zoom - 1.0) > _TOLERANCE else None
    if direction > 0:
        return next((z for z in STEPS if z > zoom + _TOLERANCE), None)
    return next((z for z in reversed(STEPS) if z < zoom - _TOLERANCE), None)


def can_step(direction: int) -> bool:
    """Whether :func:`step` changes anything."""
    return _target(direction) is not None


def step(direction: int) -> None:
    """Zoom in (1), out (-1) or back to 100 % (0)."""
    target = _target(direction)
    if target is None:
        return
    hub = web.active_hub
    if hub is not None:
        hub.set_zoom(target)
    else:
        theme.set_font_scale(target)


def handle_shortcuts() -> None:
    """Zoom when one of the shortcuts is pressed in this frame. The browser UI's page handles them
    itself."""
    io = imgui.get_io()
    # AltGr, which types characters, is Ctrl+Alt on Windows.
    if web.active_hub is not None or not (io.key_ctrl or io.key_super) or io.key_alt:
        return
    if _plus_pressed():
        step(1)
    elif io.key_shift:
        return
    elif _minus_pressed():
        step(-1)
    elif _pressed(imgui.Key._0, imgui.Key.keypad0):
        step(0)


def _pressed(*keys: imgui.Key) -> bool:
    return any(imgui.is_key_pressed(key, False) for key in keys)


def _plus_pressed() -> bool:
    """Whether the key with + on it is pressed, or the one with =, which has the + of a US
    keyboard."""
    if _pressed(imgui.Key.equal, imgui.Key.keypad_add):
        return True
    if imgui.get_io().key_shift and _pressed(imgui.Key._1):
        # Where + has no key of its own it is Shift+1 (Swiss). GLFW only tells what a key types
        # without Shift.
        names = {window_title.key_name(place) for place in _PLUS_PLACES}
        return "1" in names and not names & {"+", "="}
    return any(
        _pressed(key)
        and window_title.key_name(place) == "+"
        and (key != imgui.Key.minus or window_title.key_held(place))
        for place, key in _PLUS_PLACES.items()
    )


def _minus_pressed() -> bool:
    """Whether the key with - on it is pressed. ImGui also calls the key minus that has the place of
    the - of a US keyboard, whatever is on it (+ on a Swedish one, ß on a German one)."""
    if _pressed(imgui.Key.keypad_subtract):
        return True
    if not _pressed(imgui.Key.minus):
        return False
    name = window_title.key_name(ord("-"))
    if name in ("-", ""):
        return True
    if window_title.key_held(ord("-")):
        return False
    # Released since, it could have been the +: then only a - that is held counts.
    return name != "+" or any(
        window_title.key_name(place) == "-" and window_title.key_held(place)
        for place in _PLUS_PLACES
    )
