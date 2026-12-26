"""An error while a panel, the menus or the windows over them are drawn does not end the app (in
the browser UI: every browser's session): it is logged with its traceback, shown as a toast, and
the rest is drawn on."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from imgui_bundle import hello_imgui, imgui

from editor_gui.widgets.dialog import content_failed
from xknxeditor.proj import ProjectWriteError

# Goes to the app's log (see the logger plugin's service), whose errors show as toasts.
logger = logging.getLogger(__name__)

# An error that keeps coming back in the same place is reported again after this many seconds.
_REPORT_SECONDS = 10.0


def protect_drawing(
    runner_params: hello_imgui.RunnerParams,
    render_toasts: Callable[[], None],
    not_saved: Callable[[ProjectWriteError], None],
) -> None:
    """Guard every panel, the menus and the overlays of ``runner_params``. The overlays end with
    the toasts: ``render_toasts`` draws them when the overlays fail before. ``not_saved`` tells
    the user about a change that could not be written to the project file, which is no internal
    error."""
    for window in runner_params.docking_params.dockable_windows:
        window.gui_function = guarded(
            window.label.split("###")[-1],
            window.gui_function or _nothing,
            not_saved=not_saved,
        )
    callbacks = runner_params.callbacks
    callbacks.show_menus = guarded(
        "menus", callbacks.show_menus or _nothing, not_saved=not_saved
    )
    callbacks.post_render_dockable_windows = guarded(
        "overlays",
        callbacks.post_render_dockable_windows or _nothing,
        guarded("toasts", render_toasts),
        not_saved,
    )


def guarded(
    where: str,
    call: Callable[[], None],
    after_error: Callable[[], None] | None = None,
    not_saved: Callable[[ProjectWriteError], None] | None = None,
) -> Callable[[], None]:
    """``call`` (drawing a panel, the menus) so that an error in it does not end the app: imgui
    is brought back to the state before it, and the error is logged with its traceback, the same
    place at most every few seconds. In a dialog the error names it, and one that keeps failing is
    closed (see :func:`content_failed`). A change that could not be written to the project file goes to
    ``not_saved`` instead. ``after_error`` is called after each error."""
    # When an error was last reported, by the dialog it was in (None: in none).
    reported: dict[str | None, float] = {}

    def run() -> None:
        state = imgui.internal.ErrorRecoveryState()
        imgui.internal.error_recovery_store_state(state)
        window = imgui.internal.get_current_window()
        alpha = imgui.get_style().alpha
        try:
            call()
            # Something left open (a missing end_child) is an error too.
            _recover(state, window, raises=True)
        except Exception as error:
            dialog = content_failed()
            _recover(state, window)
            # For a begin_disabled(False) left open, imgui sets the opacity to 0: nothing would be
            # drawn any more, and the desktop app would end.
            imgui.get_style().alpha = alpha
            now = time.monotonic()
            if isinstance(error, ProjectWriteError) and not_saved is not None:
                not_saved(error)
            elif now - reported.get(dialog, -_REPORT_SECONDS) >= _REPORT_SECONDS:
                reported[dialog] = now
                text = f"{type(error).__name__}: {error}"
                if dialog is not None:
                    text = f'{text} (in the dialog "{dialog}")'
                logger.exception(
                    "internal error",
                    extra={"where": where, "error": text},
                )
            if after_error is not None:
                after_error()

    return run


def _recover(
    state: imgui.internal.ErrorRecoveryState,
    window: imgui.internal.Window,
    *,
    raises: bool = False,
) -> None:
    """Close what was opened in imgui since ``state``, in ``window``: windows, IDs, styles. With
    ``raises``, the first of them raises a RuntimeError instead. Imgui itself prints nothing, else
    an error in every frame would fill the log."""
    io = imgui.get_io()
    before = (
        io.config_error_recovery_enable_assert,
        io.config_error_recovery_enable_debug_log,
        io.config_error_recovery_enable_tooltip,
    )
    # The menus are drawn inside hello_imgui's menu bar, which it ends itself: imgui would end
    # it here whenever it is open.
    menu_bar = window.dc.menu_bar_appending
    window.dc.menu_bar_appending = False
    io.config_error_recovery_enable_assert = raises
    io.config_error_recovery_enable_debug_log = False
    io.config_error_recovery_enable_tooltip = False
    try:
        imgui.internal.error_recovery_try_to_recover_state(state)
    finally:
        window.dc.menu_bar_appending = menu_bar
        (
            io.config_error_recovery_enable_assert,
            io.config_error_recovery_enable_debug_log,
            io.config_error_recovery_enable_tooltip,
        ) = before


def _nothing() -> None:
    pass
