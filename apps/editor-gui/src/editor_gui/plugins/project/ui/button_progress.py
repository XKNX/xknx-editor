"""Progress dialog for an offline button handler."""

import time

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.dialog import begin_dialog, closed_by_error, end_dialog
from xknxeditor.app.plugins.project.button_runner import ButtonRunner
from xknxeditor.app.plugins.project.messages import S as M

_POPUP_ID = "###button_script_running"
_FORCE_STOP_AFTER = 10.0


def render_button_progress(runner: ButtonRunner) -> None:
    run = runner.current
    if run is None:
        return
    title = f"{M.SCRIPT_OPERATION}{_POPUP_ID}"
    if closed_by_error(title):
        run.hidden = True
    if run.hidden:
        runner.poll()
        return
    if not imgui.is_popup_open(title):
        imgui.open_popup(title)
    if begin_dialog(title, flags=imgui.WindowFlags_.no_move):
        imgui.text(M.SCRIPT_RUNNING)
        if time.monotonic() - run.started >= _FORCE_STOP_AFTER:
            imgui.text_disabled(S.SCRIPT_NOT_RESPONDING)
            if imgui.button(S.SCRIPT_FORCE_STOP):
                run.abort.request()
        if not run.future.done():
            end_dialog()
            return
        imgui.close_current_popup()
        end_dialog()
    runner.poll()
