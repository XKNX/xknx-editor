"""Which row of a list was clicked with the right mouse button, in a list whose rows can move."""

from __future__ import annotations

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

_RIGHT = imgui.MouseButton_.right


class RowPress[T]:
    """The click belongs to the row the button was pressed on: another one can be under the mouse
    before it is let go."""

    def __init__(self) -> None:
        # The row pressed in this frame, and the one of the click that goes on.
        self._hit: T | None = None
        self._pressed: T | None = None

    @staticmethod
    def starts() -> bool:
        """Whether the button went down in this frame, so the row under the mouse counts."""
        return imgui.is_mouse_clicked(_RIGHT)

    def hit(self, row: T) -> None:
        """The button went down on ``row``."""
        self._hit = row

    def clicked(self) -> T | None:
        """The row of a click that ends in this frame. Call once per frame, after the rows."""
        if self.starts():
            self._pressed = self._hit
        self._hit = None
        if not imgui.is_mouse_released(_RIGHT):
            return None
        pressed, self._pressed = self._pressed, None
        return None if internal.is_mouse_drag_past_threshold(_RIGHT) else pressed
