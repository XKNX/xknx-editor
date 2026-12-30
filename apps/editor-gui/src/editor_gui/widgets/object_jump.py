"""The jump to a group object in the Group Objects tab: the tab opens, the table scrolls to the
object's row and highlights it for a moment. Or to all objects without a link, which it then shows."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol

from imgui_bundle import imgui

from editor_gui.widgets.strings import S
from xknxeditor.app.device import Device

# How long the row is highlighted, in seconds.
_HIGHLIGHT_SECONDS = 2.0


class ObjectRequest(Protocol):
    """The group object (its database id) of a device to show; None: those without a link."""

    @property
    def node_id(self) -> int: ...
    @property
    def com_object_id(self) -> int | None: ...


class ObjectJump:
    """``requested`` gives the object to show, the same request until ``done`` was called."""

    def __init__(
        self,
        requested: Callable[[], ObjectRequest | None],
        done: Callable[[], None],
        tell: Callable[[str], None] = lambda _text: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._requested = requested
        self._done = done
        self._tell = tell
        self._clock = clock
        # The request the tab was opened for: once only, the user may open another one while the
        # objects are not there yet.
        self._opened: ObjectRequest | None = None
        self._highlighted: int | None = None
        self._until = 0.0
        self._scroll = False

    def _request_for(self, device: Device) -> ObjectRequest | None:
        request = self._requested()
        return request if request and request.node_id == device.node_id else None

    def tab_flags(self, device: Device) -> int:
        """The flags of the Group Objects tab of ``device``: selects it for a new request."""
        request = self._request_for(device)
        if request is None or request is self._opened:
            return int(imgui.TabItemFlags_.none)
        self._opened = request
        return int(imgui.TabItemFlags_.set_selected)

    def without_link(self, device: Device) -> bool:
        """Whether the table of ``device``, drawn now, is to show the objects without a link: once
        for each request, as soon as the device shows its objects."""
        request = self._request_for(device)
        if request is None or request.com_object_id is not None:
            return False
        if not device.get_visible_com_objects():
            return False
        self._done()
        return True

    def arrived(self, device: Device) -> int | None:
        """The object to show now that the table of ``device`` is drawn, None for none: also while
        the device does not show its objects yet, and when it does not show this one."""
        request = self._request_for(device)
        if request is None or request.com_object_id is None:
            return None
        wanted = request.com_object_id
        if all(co.db_id != wanted for co in device.com_objects):
            self._done()  # Deleted since.
            return None
        visible = device.get_visible_com_objects()
        if not visible:
            return None
        self._done()
        if all(co.db_id != wanted for co in visible):
            self._tell(S.GROUP_OBJECTS_HIDDEN_BY_PARAMETERS)
            return None
        self._highlighted, self._scroll = wanted, True
        self._until = self._clock() + _HIGHLIGHT_SECONDS
        return wanted

    @property
    def scrolls_to(self) -> int | None:
        """The object whose row the table scrolls to once it is drawn, None for none."""
        return self._highlighted if self._scroll else None

    def mark_row(self, com_object_id: int | None) -> None:
        """Highlight the table row just begun if it is the object's, and scroll to it at first."""
        if com_object_id is None or com_object_id != self._highlighted:
            return
        if self._clock() >= self._until:
            self._highlighted = None
            return
        imgui.table_set_bg_color(
            imgui.TableBgTarget_.row_bg1,
            imgui.get_color_u32(imgui.Col_.text_selected_bg),
        )
        if self._scroll:
            self._scroll = False
            imgui.set_scroll_here_y()
