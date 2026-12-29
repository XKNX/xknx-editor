"""The data point type a value is sent as where the project gives none: the user chooses it. It is
kept beside the project, never in it, and only for the group address it was chosen for."""

from __future__ import annotations

from collections.abc import Hashable, Mapping

from imgui_bundle import imgui

from editor_gui.widgets.dpt_select import dpt_combo
from editor_gui.widgets.flow import same_line_if_fits, text_width
from editor_gui.widgets.strings import S


class TypeChoice:
    """The type chosen for one group address."""

    def __init__(self, widget_id: str) -> None:
        self._widget_id = widget_id
        self._address: Hashable = None
        self._token = ""
        self._in_use = False
        self.replaced = False
        """Whether the project gave the address a type since the last frame, which showed the
        chosen one: what was entered for that one is not sent."""

    def clear(self) -> None:
        self._address, self._token = None, ""
        self._in_use = self.replaced = False

    def of(self, address: Hashable) -> str | None:
        """The type chosen for ``address``, None without one."""
        return (self._token or None) if address == self._address else None

    def follow(self, address: Hashable, given: str | None) -> str | None:
        """The type to send to ``address`` as, None while there is none: ``given``, the project's
        type, else the chosen one. Another address than before drops the choice."""
        if address != self._address:
            self.clear()
            self._address = address
        self.replaced = self._in_use and bool(given)
        self._in_use = not given and bool(self._token)
        return given or self._token or None

    def render(self, names: Mapping[str, str], width: float) -> bool:
        """The drop-down of all types for the address followed last; ``True`` when another one
        was chosen. Without ``names`` (no KNX master data) it says beside it that there is
        nothing to choose."""
        # An id per address: the list left open for one does not choose for the next.
        imgui.push_id(str(self._address))
        imgui.begin_disabled(not names)
        imgui.set_next_item_width(width)
        changed, token = dpt_combo(
            self._widget_id, self._token, names, S.DPT_TYPE_FILTER_HINT
        )
        imgui.end_disabled()
        imgui.pop_id()
        if not names:
            same_line_if_fits(text_width(S.DPT_TYPES_MISSING))
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(S.DPT_TYPES_MISSING)
            imgui.pop_text_wrap_pos()
        if not changed or token == self._token:
            return False
        self._token = token
        self._in_use = bool(token)
        return True
