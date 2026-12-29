"""Short messages at the bottom right of the app: a confirmation ("Copied") in green for a moment,
a warning (an edit refused, and why) in an orange box for longer, an error in a red box, and what
the app is doing in a grey box until it is done. A click (or tap) on one closes it at once, a right
click copies it or shows its entry in the log.

Each is shown for its full time: the time starts when it is first drawn, those there is no room for
wait (errors and warnings go first), and it stands still while the mouse is over the messages."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from itertools import count

from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.dpi import px
from editor_gui.widgets.strings import S
from xknxeditor.app.plugins.logger.service import LogRecord, LogService

# How many show at once, and how wide a line of one gets before it wraps.
_SHOWN = 5
_WRAP = 420.0

_keys = count()


@dataclass
class Toast:
    text: str
    # "success", "working", "warning", "error" or "critical".
    level: str
    # How long it is still to be shown.
    left: float
    # Its entry in the log, None for one that has none ("Copied").
    record: LogRecord | None = None
    # Another one each time it is told.
    key: int = field(default_factory=lambda: next(_keys))


def log_toast(
    level: str, plugin: str, event: str, payload: Mapping[str, str]
) -> str | None:
    """The toast text of a log record, None when it gets none: below a warning, or shown where
    the user sees it anyway (``shown``: in a dialog, or in the history of the operations as a
    failed programming). ``failed_task`` in the record is what the user asked for, as the toast
    shown meanwhile had it."""
    if level not in ("warning", "error", "critical") or payload.get("shown"):
        return None
    detail = payload.get("error") or ""
    if task := payload.get("failed_task"):
        return S.TASK_FAILED.format(task=task.rstrip("…"), error=detail)
    return f"[{plugin}] {event}" + (f": {detail}" if detail else "")


def _boxed(level: str) -> tuple[imgui.ImVec4, imgui.ImVec4] | None:
    """The box and text colours of a toast of ``level``; None: plain green text."""
    if level in ("error", "critical"):
        return imgui.ImVec4(0.8, 0.2, 0.2, 1.0), imgui.ImVec4(1.0, 1.0, 1.0, 1.0)
    if level == "success":
        return None
    if level == "working":
        return imgui.ImVec4(0.3, 0.33, 0.38, 1.0), imgui.ImVec4(1.0, 1.0, 1.0, 1.0)
    return imgui.ImVec4(0.96, 0.6, 0.12, 1.0), imgui.ImVec4(0.08, 0.06, 0.02, 1.0)


# The rank of errors and warnings.
_PROBLEM = 1


def _rank(level: str) -> int:
    """Which toasts are shown first: what the app is doing now, then errors and warnings, then
    confirmations."""
    return {"working": 0, "success": 2}.get(level, _PROBLEM)


class Toasts:
    """Warnings and errors are in the ``log`` too (None: there is none), once each; ``show_record``
    opens it at an entry."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        log: LogService | None = None,
        show_record: Callable[[LogRecord], None] = lambda _record: None,
    ) -> None:
        self._clock = clock
        self.log = log
        self._show_record = show_record
        self._items: list[Toast] = []
        # Workers add toasts too.
        self._lock = threading.Lock()
        # The toasts of the last frame, when it was, and whether the mouse held their time.
        self._drawn: list[Toast] = []
        self._drawn_at = 0.0
        self._held = False

    def add(
        self, text: str, level: str, seconds: float, record: LogRecord | None = None
    ) -> Toast:
        """Show ``text`` for ``seconds``. One that says the same and is still to be shown starts
        again instead, so a repeated message does not fill the queue. A warning or an error
        without a ``record`` gets the entry logged with ``text`` as its ``told``, else ``text`` is
        logged as it is (see :meth:`LogService.log_told`)."""
        if record is None and self.log is not None and _rank(level) == _PROBLEM:
            record = self.log.log_told(text, level)
        with self._lock:
            for toast in self._items:
                if (toast.text, toast.level) == (text, level) and level != "working":
                    toast.left, toast.key = seconds, next(_keys)
                    toast.record = record or toast.record
                    return toast
            toast = Toast(text, level, seconds, record)
            self._items.append(toast)
        return toast

    def add_records(self, records: Iterable[LogRecord]) -> None:
        """Show those of the log ``records`` that get a toast (see :func:`log_toast`)."""
        for rec in records:
            text = log_toast(rec.level, rec.plugin, rec.event, rec.payload)
            if text is not None:
                self.add(text, rec.level, 6.0, rec)

    def remove(self, toast: Toast) -> None:
        """Take ``toast`` away before its time."""
        with self._lock:
            self._items = [t for t in self._items if t is not toast]

    @property
    def items(self) -> list[Toast]:
        """The toasts shown or still to show, oldest first."""
        return list(self._items)

    def _pass_time(self) -> None:
        """Count the time since the last frame for the toasts it showed."""
        now = self._clock()
        if not self._held:
            for toast in self._drawn:
                toast.left -= now - self._drawn_at
        self._drawn_at = now
        with self._lock:
            self._items = [t for t in self._items if t.left > 0]

    def _choose(self, wrap: float, room: float) -> list[Toast]:
        """The toasts to draw, oldest first: as many as fit into the height ``room``, but at
        least one."""
        style = imgui.get_style()
        chosen: list[Toast] = []
        items = self.items
        for toast in sorted(items, key=lambda t: _rank(t.level))[:_SHOWN]:
            text = imgui.calc_text_size(toast.text, wrap_width=wrap)
            room -= text.y + style.frame_padding.y * 2
            if chosen and room < 0:
                break
            room -= style.item_spacing.y
            chosen.append(toast)
        return [t for t in items if any(t is c for c in chosen)]

    def render(self) -> None:
        self._pass_time()
        self._drawn, self._held = [], False
        if not self._items:
            return
        viewport = imgui.get_main_viewport()
        imgui.set_next_window_pos(
            imgui.ImVec2(
                viewport.work_pos.x + viewport.work_size.x - px(12.0),
                viewport.work_pos.y + viewport.work_size.y - px(12.0),
            ),
            imgui.Cond_.always,
            imgui.ImVec2(1.0, 1.0),
        )
        imgui.set_next_window_bg_alpha(0.9)
        flags = (
            imgui.WindowFlags_.no_decoration
            | imgui.WindowFlags_.no_saved_settings
            | imgui.WindowFlags_.always_auto_resize
            | imgui.WindowFlags_.no_focus_on_appearing
            | imgui.WindowFlags_.no_nav
        )
        # Narrower on a small screen (a phone), so a toast never runs past its edge.
        style = imgui.get_style()
        room = (
            viewport.work_size.x
            - px(24.0)
            - (style.window_padding.x + style.frame_padding.x) * 2
        )
        wrap = max(px(120.0), min(px(_WRAP), room))
        if imgui.begin("##toasts", None, flags)[0]:
            height = viewport.work_size.y - px(24.0) - style.window_padding.y * 2
            self._drawn = self._choose(wrap, height)
            for toast in self._drawn:
                if self._render_one(toast, wrap):
                    self.remove(toast)
                elif imgui.begin_popup_context_item(f"##toast_menu{toast.key}"):
                    self._held = True
                    self._render_menu(toast)
                    imgui.end_popup()
            low, size = imgui.get_window_pos(), imgui.get_window_size()
            # Also while a dialog takes the clicks.
            if imgui.is_mouse_hovering_rect(
                low, imgui.ImVec2(low.x + size.x, low.y + size.y), False
            ):
                self._held = True
        imgui.end()

    def _render_menu(self, toast: Toast) -> None:
        if imgui.menu_item(S.COPY, "", False)[0]:
            imgui.set_clipboard_text(toast.text)
        record = toast.record
        # The log can have been cleared.
        if record is not None and self.log is not None:
            kept = self.log.holds(record)
            if imgui.menu_item(S.TOAST_SHOW_IN_LOG, "", False, kept)[0]:
                self._show_record(record)

    @staticmethod
    def _render_one(toast: Toast, wrap: float) -> bool:
        """Draw ``toast``, its lines at most ``wrap`` wide; True when it was clicked (to
        close)."""
        pad = imgui.get_style().frame_padding
        size = imgui.calc_text_size(toast.text, wrap_width=wrap)
        start = imgui.get_cursor_screen_pos()
        end = imgui.ImVec2(start.x + size.x + pad.x * 2, start.y + size.y + pad.y * 2)
        colors = _boxed(toast.level)
        if colors is not None:
            imgui.get_window_draw_list().add_rect_filled(
                start,
                end,
                imgui.get_color_u32(colors[0]),
                imgui.get_style().frame_rounding,
            )
        text_color = colors[1] if colors is not None else status_color("success")
        imgui.set_cursor_screen_pos(imgui.ImVec2(start.x + pad.x, start.y + pad.y))
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + wrap)
        imgui.text_colored(text_color, toast.text)
        imgui.pop_text_wrap_pos()
        # The whole box takes the click.
        imgui.set_cursor_screen_pos(start)
        imgui.invisible_button(
            f"##toast{toast.key}", imgui.ImVec2(end.x - start.x, end.y - start.y)
        )
        if imgui.is_item_hovered():
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
        return imgui.is_item_clicked()
