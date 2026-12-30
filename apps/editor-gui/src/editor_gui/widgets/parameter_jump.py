"""The jump to a parameter in the Parameters tab: the tab opens on the page of the parameter, which
scrolls to it and highlights it for a moment."""

from __future__ import annotations

import time
from collections.abc import Callable

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

# How long the parameter is highlighted, in seconds.
_HIGHLIGHT_SECONDS = 2.0


class ParameterJump:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        # The parameter to show, by the device's node id, until its page is opened.
        self._wanted: tuple[int, str] | None = None
        self._open_tab = False
        self._highlighted: tuple[int, str] | None = None
        self._until = 0.0
        self._scroll = False

    def show(self, node_id: int, ref_id: str) -> None:
        """Show the parameter ``ref_id`` of the device in the next frames."""
        self._wanted = (node_id, ref_id)
        self._open_tab = True

    def forget(self) -> None:
        self._wanted = self._highlighted = None
        self._open_tab = self._scroll = False

    def tab_flags(self, node_id: int) -> int:
        """The flags of the Parameters tab of the device shown: selects it for a new jump. A jump
        in another device is forgotten."""
        if self._wanted is not None and self._wanted[0] != node_id:
            self.forget()
        if not self._open_tab:
            return int(imgui.TabItemFlags_.none)
        self._open_tab = False
        return int(imgui.TabItemFlags_.set_selected)

    def wanted(self, node_id: int) -> str | None:
        """The parameter whose page is to be opened now, None for none."""
        if self._wanted is None or self._wanted[0] != node_id:
            return None
        return self._wanted[1]

    def opened(self) -> None:
        """The page of the parameter is open from this frame on."""
        self._highlighted, self._wanted = self._wanted, None
        self._until = self._clock() + _HIGHLIGHT_SECONDS
        self._scroll = True

    def _marked(self, node_id: int) -> str | None:
        if self._highlighted is None or self._highlighted[0] != node_id:
            return None
        if self._clock() >= self._until:
            self._highlighted = None
            self._scroll = False
            return None
        return self._highlighted[1]

    def scrolls_to(self, node_id: int) -> str | None:
        """The parameter the page scrolls to once it is drawn, None for none."""
        return self._marked(node_id) if self._scroll else None

    def mark(
        self, node_id: int, ref_id: str, target: imgui.TableBgTarget_, height: float
    ) -> None:
        """Highlight the table row or cell just begun, ``height`` high, if it is the
        parameter's, and scroll to it at first."""
        if ref_id != self._marked(node_id):
            return
        imgui.table_set_bg_color(
            target, imgui.get_color_u32(imgui.Col_.text_selected_bg)
        )
        if self._scroll:
            self._scroll = False
            top = imgui.get_cursor_screen_pos()
            # In every window around it: a short, narrow editor scrolls as a whole too.
            internal.scroll_to_rect(
                internal.get_current_window(),
                internal.ImRect(top.x, top.y, top.x + 1, top.y + height),
                internal.ScrollFlags_.keep_visible_center_y,
            )
