"""Real mouse and keyboard input on a tree drawn in a window of a test."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import tree

LEFT = 0
RIGHT = 1


@contextmanager
def input_context() -> Iterator[None]:
    """An imgui context that takes keyboard navigation, as the editor's does."""
    ctx = imgui.create_context()
    # The menu a test before left open, in a window of the same name.
    tree._menu_row = None  # pyright: ignore[reportPrivateUsage]
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    # Every input reaches the next frame.
    io.config_input_trickle_event_queue = False
    try:
        yield
    finally:
        imgui.destroy_context(ctx)


class TreeInput:
    """The tree area ``area`` that ``render`` draws in a 500 by 700 window."""

    def __init__(self, render: Callable[[], object], area: str) -> None:
        self._render = render
        self._area = area
        self.frames(3)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(500, 700))
            imgui.begin("Tree")
            self._render()
            imgui.end()
            imgui.end_frame()

    @property
    def window(self) -> Any:
        """The window of the tree area."""
        return next(
            window
            for window in imgui.get_current_context().windows
            if self._area in window.name
        )

    @property
    def open_menus(self) -> int:
        """How many popups are on the screen."""
        return sum(
            window.active and bool(window.flags & imgui.WindowFlags_.popup)
            for window in imgui.get_current_context().windows
        )

    def scroll(self, y: float, x: float = 0.0) -> None:
        """Scroll to ``y`` (at most to the end), as with the mouse wheel."""
        internal.set_scroll_x(self.window, x)
        internal.set_scroll_y(self.window, min(y, self.window.scroll_max.y))
        self.frames(3)

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        """Press ``key`` once, with the keys ``held`` down."""
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frames()
        io.add_key_event(key, False)
        # imgui moves to the row in the next frame.
        self.frames()
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(2)

    def move(self, x: float, y: float) -> None:
        """Move the pointer to this place of the tree area."""
        pos = self.window.pos
        imgui.get_io().add_mouse_pos_event(pos.x + x, pos.y + y)
        self.frames()

    def button(self, down: bool, button: int = LEFT) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frames(2)

    def click(self, x: float, y: float, button: int = LEFT) -> None:
        self.move(x, y)
        self.button(True, button)
        self.button(False, button)
