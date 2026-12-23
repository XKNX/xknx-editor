"""Mouse and keyboard input for a rich text field in a headless imgui context, as a user gives it."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import rich_text_edit
from editor_gui.widgets.rich_text_edit import RichTextEdit

CTRL = imgui.Key.reserved_for_mod_ctrl
SHIFT = imgui.Key.reserved_for_mod_shift


@contextmanager
def headless_context() -> Iterator[None]:
    """An imgui context without a window and with a clipboard of its own."""
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    clipboard = [""]
    platform = imgui.get_platform_io()
    platform.platform_set_clipboard_text_fn = lambda _ctx, text: clipboard.__setitem__(
        0, text
    )
    platform.platform_get_clipboard_text_fn = lambda _ctx: clipboard[0]
    rich_text_edit._copied = None  # pyright: ignore[reportPrivateUsage]
    rich_text_edit._selection = ""  # pyright: ignore[reportPrivateUsage]
    yield
    rich_text_edit._copied = None  # pyright: ignore[reportPrivateUsage]
    rich_text_edit._selection = ""  # pyright: ignore[reportPrivateUsage]
    imgui.destroy_context(context)


class RichTextInput:
    """Draws frames with ``frame`` and gives them the input."""

    def __init__(
        self, frame: Callable[[], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.frame = frame
        # The centre of each menu item and button drawn last, by its label.
        self.centers: dict[str, tuple[float, float]] = {}
        menu_item, button = imgui.menu_item, imgui.button

        def record(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.centers[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)

        def recorded_item(
            label: str, shortcut: str, selected: bool, enabled: bool
        ) -> tuple[bool, bool]:
            result = menu_item(label, shortcut, selected, enabled)
            record(label)
            return result

        def recorded_button(label: str, size: imgui.ImVec2) -> bool:
            result = button(label, size)
            record(label)
            return result

        monkeypatch.setattr(rich_text_edit.imgui, "menu_item", recorded_item)
        monkeypatch.setattr(rich_text_edit.imgui, "button", recorded_button)

    def press(self, key: imgui.Key, *modifiers: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in modifiers:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frame()
        self.frame()
        io.add_key_event(key, False)
        for modifier in modifiers:
            io.add_key_event(modifier, False)
        self.frame()
        self.frame()

    def type(self, text: str) -> None:
        for ch in text:
            if ch == "\n":
                self.press(imgui.Key.enter)
            else:
                imgui.get_io().add_input_characters_utf8(ch)
                self.frame()
        self.frame()

    def click(
        self,
        at: tuple[float, float],
        *,
        button: int = 0,
        shift: bool = False,
        times: int = 1,
    ) -> None:
        """Click ``at`` a point; it is no double click with an earlier one."""
        io = imgui.get_io()
        io.delta_time = 1.0
        io.add_mouse_pos_event(*at)
        io.add_key_event(SHIFT, shift)
        self.frame()
        self.frame()
        io.delta_time = 1.0 / 60.0
        for _ in range(times):
            io.add_mouse_button_event(button, True)
            self.frame()
            io.add_mouse_button_event(button, False)
            self.frame()
        io.add_key_event(SHIFT, False)
        self.frame()
        self.frame()

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        io = imgui.get_io()
        io.delta_time = 1.0
        io.add_mouse_pos_event(*start)
        self.frame()
        io.delta_time = 1.0 / 60.0
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_pos_event(*end)
        self.frame()
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame()


def point(edit: RichTextEdit, line: int, column: int) -> tuple[float, float]:
    """Where the character boundary ``column`` of paragraph ``line`` is on the screen."""
    x, y = edit._caret_xy((line, column))  # pyright: ignore[reportPrivateUsage]
    origin = edit._origin  # pyright: ignore[reportPrivateUsage]
    height = edit._line_height  # pyright: ignore[reportPrivateUsage]
    return origin.x + x + 0.5, origin.y + y + height / 2
