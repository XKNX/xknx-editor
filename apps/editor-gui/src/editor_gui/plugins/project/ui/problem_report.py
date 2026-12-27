"""Dialog of "Report Problem…" on a failed operation: what is on the clipboard and that the report
will be public, before the bug report form opens in the browser."""

from __future__ import annotations

from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from xknxeditor.app.plugins.project.problem_report import ProblemReport


class ProblemReportDialog:
    def __init__(self, on_open_form: Callable[[str], None]) -> None:
        self._on_open_form = on_open_form
        self._report: ProblemReport | None = None
        self._open_requested = False

    def open(self, report: ProblemReport) -> None:
        """Copy the report's log and show the note; the form opens from the dialog."""
        if report.log:
            imgui.set_clipboard_text(report.log)
        self._report = report
        self._open_requested = True

    def render(self) -> None:
        popup = f"{S.PROBLEM_REPORT_TITLE}###problem_report"
        if self._open_requested:
            self._open_requested = False
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=QUESTION_WIDTH):
            return
        report = self._report
        imgui.text_wrapped(
            S.PROBLEM_REPORT_LOG_COPIED
            if report is not None and report.log
            else S.PROBLEM_REPORT_NO_LOG
        )
        imgui.spacing()
        imgui.text_wrapped(S.PROBLEM_REPORT_PUBLIC)
        clicked = dialog_buttons(S.PROBLEM_REPORT_OPEN, S.BTN_CANCEL)
        if clicked == 0 and report is not None:
            self._on_open_form(report.url)
        if clicked is not None:
            self._report = None
            imgui.close_current_popup()
        end_dialog()
