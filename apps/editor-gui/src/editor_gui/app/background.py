import logging
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

from imgui_bundle import hello_imgui, imgui

from editor_gui import file_dialogs, web
from editor_gui.app._declared import Declared
from editor_gui.app.lifecycle import _any_popup_open  # pyright: ignore[reportPrivateUsage]
from editor_gui.strings import S
from editor_gui.widgets.dialog import (
    begin_dialog,
    dialog_buttons,
    end_dialog,
    front_dialog,
    screen_room,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.text_util import fit_text
from xknxeditor.app import running_tasks
from xknxeditor.app.error_text import error_text
from xknxeditor.app.plugins.base.api import CountedWork
from xknxeditor.proj import ProjectWriteError

# Refresh rate (Hz) once input stops, and while a progress dialog shows work going on (on the
# desktop, in the browser view: as often as its animations move there, see widgets.animation).
_FPS_IDLE = 6.0


_FPS_PROGRESS = 30.0


_FPS_PROGRESS_WEB = 2.0


# Goes to the app's log with the traceback (see the logger plugin's service).
logger = logging.getLogger(__name__)

# How long the window stands still for a short task (see _run_short) before it shows its progress
# (seconds): set, not measured. Up to a second it is enough to see that the click arrived.
_SHORT_TASK = 1.0


# In how many frames its toast is drawn first: a new window is hidden in the first one.
_TOAST_FRAMES = 2


def progress_fps() -> float:
    """The refresh rate while a progress dialog shows work going on."""
    return _FPS_PROGRESS if web.active_hub is None else _FPS_PROGRESS_WEB


def device_progress(app: Declared) -> Callable[[int, int, str], None]:
    def report(done: int, total: int, label: str = "") -> None:
        text = S.PROGRESS_DEVICES.format(done=done, total=total)
        app.set_progress(
            done / total if total else None,
            f"{text} — {label}" if label else text,
        )

    return report


class BackgroundMixin(Declared):
    # The progress modal opens in this frame.
    _progress_requested = False

    def _begin_progress(self, text: str) -> None:
        self._progress_text = text
        self._progress_running = True
        self._progress_requested = True
        self._progress_started_at = time.time()
        self._progress_fraction = None
        self._progress_stage = ""
        self._progress_note = ""
        self._progress_cancel = None

    def _prepare_views(self) -> None:
        """After a project opened, on its worker: what the views show is read behind the progress
        dialog, which says so (the devices are all loaded by then)."""
        self.set_progress(None, S.PROGRESS_PREPARING_VIEWS)
        self._project_service.prepare_views()

    @contextmanager
    def _showing_product_import(
        self, cancel: threading.Event | None = None
    ) -> Generator[None]:
        """While a project is opened or imported in this block, on its worker, the progress dialog
        shows how far its product data is on the way into the catalog. No longer once ``cancel`` is
        set: the dialog says then that it is cancelling."""
        # The application programs parsed, out of how many, and the share of their XML.
        counted = [0, 0]
        parsed: list[float | None] = [None]

        def show() -> None:
            if cancel is not None and cancel.is_set():
                return
            done, total = counted
            share = parsed[0]
            if share is None and total:
                share = done / total
            self.set_progress(
                share,
                S.PROGRESS_PROJECT_PRODUCTS_COUNT.format(done=done, total=total)
                if total
                else S.PROGRESS_PROJECT_PRODUCTS,
                note=S.PROGRESS_PROJECT_PRODUCTS_NOTE,
            )
            if cancel is not None and cancel.is_set():
                # Pressed while this was shown, which is not to stay in the place of its text.
                self.set_progress(None, S.PROGRESS_CANCELLING)

        def programs(done: int, total: int) -> None:
            counted[:] = [done, total]
            if not total:
                parsed[0] = None
            show()

        def share_parsed(share: float) -> None:
            parsed[0] = share
            show()

        service = self._project_service
        service.product_import_progress = programs
        service.product_import_share = share_parsed
        try:
            yield
        finally:
            service.product_import_progress = None
            service.product_import_share = None

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        """Update the progress modal from a worker: ``fraction`` in [0,1] for a determinate bar,
        or None for the indeterminate animation. ``stage`` is an optional sub-step label (one
        line), ``note`` an optional explanation of the step (wrapped, under the title)."""
        self._progress_fraction = fraction
        self._progress_stage = stage
        self._progress_note = note

    def _offer_cancel(self, cancel: threading.Event) -> None:
        """Show Cancel in the progress modal: it sets ``cancel`` (the worker stops at its next
        check) and says so until the worker ends."""

        def request() -> None:
            cancel.set()
            self.set_progress(None, S.PROGRESS_CANCELLING)

        self._progress_cancel = request

    def _cancel_no_longer_possible(self) -> None:
        """Hide Cancel from the progress modal (called by a worker that started storing)."""
        self._progress_cancel = None

    def _progress_in_front(self) -> bool:
        """Whether the progress modal is the topmost dialog, or opens in this frame."""
        return self._progress_requested or front_dialog() == S.PROGRESS_TITLE

    def _render_progress_modal(self) -> None:
        # Without input the window drops to the idle refresh rate, at which a progress bar looks
        # frozen; it keeps redrawing at the active rate while work is in progress (in the browser
        # view twice a second: its animations move in steps that often, every frame is sent).
        idling = hello_imgui.get_runner_params().fps_idling
        # Do not let a burst of queued requests wait for the desktop's 6 Hz idle frames.
        if self._ui_executor.pending and web.active_hub is None:
            idling.fps_idle = idling.fps_max
        else:
            idling.fps_idle = progress_fps() if self._progress_running else _FPS_IDLE
        if self._progress_requested:
            # Not for a task already over: the window would take the place of its result, which
            # can have opened in the frame the task was started in.
            if self._progress_running:
                imgui.open_popup(S.PROGRESS_TITLE)
            self._progress_requested = False
        # Keep auto-resize (height fits content) but enforce a comfortable minimum width so long
        # device names in the status line don't wrap into a cramped, tall popup; on a phone no
        # wider than its screen.
        room = screen_room()
        if not begin_dialog(S.PROGRESS_TITLE, min_width=560.0):
            return
        imgui.text_wrapped(self._progress_text)
        if self._progress_note:
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(self._progress_note)
            imgui.pop_style_color()
        elapsed = time.time() - self._progress_started_at
        fraction = self._progress_fraction
        # The window's content width, at least 520 px (or what the screen leaves): a stretch (-1)
        # bar inside an auto-resizing modal feeds back and shrinks it, a fixed width leaves a
        # wider margin on the right.
        least = min(px(520.0), room - 2 * imgui.get_style().window_padding.x)
        bar_size = imgui.ImVec2(max(least, imgui.get_content_region_avail().x), 0.0)
        if fraction is not None:
            fraction = max(0.0, min(1.0, fraction))
            imgui.progress_bar(fraction, bar_size, f"{fraction * 100:0.0f}%")
        else:
            busy_bar("##progress_busy", bar_size)
        # The current step, shortened with "…" where it would reach them, and the seconds so far
        # right-aligned with the bar on the same line.
        seconds = f"{elapsed:0.0f}s"
        seconds_width = imgui.calc_text_size(seconds).x
        right = imgui.get_cursor_pos_x() + bar_size.x - seconds_width
        stage = self._progress_stage
        if stage:
            room = bar_size.x - seconds_width - imgui.get_style().item_spacing.x
            shown = fit_text(stage, room)
            imgui.text_disabled(shown)
            if shown != stage and imgui.is_item_hovered():
                imgui.set_tooltip(stage)
            imgui.same_line()
        imgui.set_cursor_pos_x(max(right, imgui.get_cursor_pos_x()))
        imgui.text_disabled(seconds)
        cancel = self._progress_cancel
        if cancel is not None and dialog_buttons(S.BTN_CANCEL) == 0:
            self._progress_cancel = None
            cancel()
        if not self._progress_running:
            imgui.close_current_popup()
        end_dialog()

    def _run_bg(
        self,
        text: str,
        fn: "Callable[[], None]",
        *,
        cancel: threading.Event | None = None,
        ask_on_exit: bool = True,
    ) -> None:
        """Run ``fn`` on a worker thread behind the progress modal. ``fn`` must hold the shared IO
        lock while it writes so per-frame UI reads bail (see ProjectService/CatalogService). With
        ``cancel``, the modal offers Cancel, which sets it. ``ask_on_exit`` False: nothing is lost
        when the app exits meanwhile, so it does not ask."""
        if self._bg_thread is not None or self._import_thread is not None:
            busy_threads: dict[str, Any] = {}
            if self._bg_thread is not None:
                busy_threads["background_thread"] = self._bg_thread.name
                busy_threads["background_alive"] = self._bg_thread.is_alive()
            if self._import_thread is not None:
                busy_threads["import_thread"] = self._import_thread.name
                busy_threads["import_alive"] = self._import_thread.is_alive()
            self._log.warning(
                "background task not started; worker busy",
                task=text,
                **busy_threads,
            )
            return
        self._begin_progress(text)
        if cancel is not None:
            self._offer_cancel(cancel)

        def worker() -> None:
            try:
                fn()
            except Exception as e:
                self._log.error("background task failed", error=error_text(e))

        self._bg_thread = running_tasks.start(
            text, worker, name="background-task", asks=ask_on_exit
        )
        self._log.debug(
            "background task dispatched", task=text, thread=self._bg_thread.name
        )

    def _run_counted(self, text: str, fn: CountedWork) -> None:
        """Run ``fn`` as ``_run_bg`` does, for work on several elements: the modal shows how many
        are done and offers Cancel."""
        cancel = threading.Event()
        report = device_progress(self)

        def shown(done: int, total: int, label: str) -> None:
            if not cancel.is_set():
                report(done, total, label)
            if cancel.is_set():
                # Pressed while this was shown, which is not to stay in the place of its text.
                self.set_progress(None, S.PROGRESS_CANCELLING)

        self._run_bg(text, lambda: fn(shown, cancel.is_set), cancel=cancel)

    def _run_short(self, text: str, fn: "Callable[[], None]") -> None:
        """Run ``fn``, an edit that is mostly over at once, on a worker thread as ``_run_bg`` does.
        The next frames still show the window as it is, with ``text`` as a toast. Then the task
        starts, once the one running now is over, and the window stands still for ``_SHORT_TASK``:
        drawn while the worker holds the project, its views would be empty for a moment. Only a
        task that takes longer shows the progress modal. An unexpected error is logged, and its
        toast names the task."""
        toast = self._toasts.add(text, "working", 60.0)
        # Exiting asks about it already.
        started = running_tasks.expect(text)
        # A text field that is being typed in stores its text in these frames.
        imgui.internal.clear_active_id()

        def work() -> None:
            try:
                fn()
            except ProjectWriteError as e:
                error = e
                self._after_bg(lambda: self._show_not_saved(error))
            except Exception as e:
                logger.exception(
                    "background task failed",
                    extra={"failed_task": text, "error": error_text(e)},
                )

        def start() -> None:
            try:
                self._run_bg(text, work)
            finally:
                started()
            thread = self._bg_thread
            if thread is not None:
                thread.join(_SHORT_TASK)
                if not thread.is_alive():
                    self._progress_requested = False
            # Over, or told by the progress modal from now on.
            self._toasts.remove(toast)

        self._short_tasks.append((imgui.get_frame_count() + _TOAST_FRAMES, start))

    def _can_run_bg(self) -> bool:
        """Whether _run_bg would run a task now, and no question of the task before is left. Such a
        question comes over the UI thread's queue and is a popup only at the end of the next frame,
        so two frames without a task or a popup are needed."""
        return (
            self._bg_thread is None
            and self._import_thread is None
            and self._idle_frames >= 2
        )

    def _count_idle_frames(self) -> None:
        busy = (
            self._bg_thread is not None
            or self._import_thread is not None
            or bool(self._short_tasks)
            # Goes on once a value being typed is stored, maybe with a task.
            or bool(self._after_edits)
            # Requests are left for the next frame, a question of the task may be among them.
            or self._ui_executor.pending
            or _any_popup_open()
            # The file chosen there starts a task.
            or file_dialogs.any_open()
        )
        self._idle_frames = 0 if busy else self._idle_frames + 1

    def _poll_bg(self) -> None:
        if self._bg_thread is not None and not self._bg_thread.is_alive():
            self._log.debug(
                "background task worker finished", thread=self._bg_thread.name
            )
            self._bg_thread = None
            self._progress_running = False
            self._progress_cancel = None
        # A followup can start the next task; the others then wait for that one.
        while (
            self._bg_followups
            and self._bg_thread is None
            and self._import_thread is None
        ):
            self._bg_followups.popleft()()

    def _after_bg(self, fn: "Callable[[], None]") -> None:
        """Run ``fn`` on the UI thread once the running background task is over, so it can start
        the next one. Any thread, also the task itself: handed to ``_ui_executor`` from there,
        ``fn`` would run while the task still counts as running, and ``_run_bg`` would refuse
        the next one."""
        self._bg_followups.append(fn)

    def _poll_background(self) -> None:
        """What other threads handed over, and the background work that is due, every frame."""
        self._frame_work.requests()
        if self._short_tasks:
            frame = imgui.get_frame_count()
            for start in [start for due, start in self._short_tasks if due <= frame]:
                self._short_tasks.popleft()
                self._after_bg(start)
        self._frame_work.master()
        self._frame_work.home_assistant()
