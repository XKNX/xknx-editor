import atexit
import threading
from dataclasses import dataclass
from pathlib import Path

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs
from editor_gui.app._declared import Declared
from editor_gui.app.background import device_progress
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
    keep_dialog_open,
)
from editor_gui.widgets.fonts import heading
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app import running_tasks
from xknxeditor.app.error_text import error_text
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.import_note_texts import (
    note_text,
    notes_as_text,
    notes_intro,
    notes_title,
)
from xknxeditor.app.plugins.project.import_failure import (
    ImportProblem,
    ImportReport,
    problem_of,
)
from xknxeditor.app.runtime.projects import ProjectFiles
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj import ProjectPasswordRequired


@dataclass
class ImportFailure:
    """An import of a .knxproj that failed, for the window that tells it."""

    file: str
    # The project file it was to become.
    dest: Path
    problem: ImportProblem
    # Technical details.
    error: str
    report: ImportReport

    def texts(self) -> list[str]:
        """What went wrong, what to do about it, and which files are not as they were."""
        advice = {
            ImportProblem.DAMAGED: S.IMPORT_FAILED_DAMAGED,
            ImportProblem.NO_PROJECT: S.IMPORT_FAILED_NO_PROJECT,
            ImportProblem.UNREADABLE: S.IMPORT_FAILED_UNREADABLE,
            ImportProblem.REPLACES_SOURCE: S.IMPORT_FAILED_REPLACES_SOURCE,
            ImportProblem.NOT_SAVED: S.IMPORT_FAILED_NOT_SAVED.format(path=self.dest),
            ImportProblem.UNEXPECTED: S.IMPORT_FAILED_UNEXPECTED.format(
                menu=f"{S.MENU_HELP} > {S.MENU_REPORT_BUG}"
            ),
            ImportProblem.AFTERWARDS: S.IMPORT_FAILED_AFTERWARDS,
        }
        texts = [advice[self.problem]]
        texts += [
            S.IMPORT_FAILED_KEPT.format(path=self.dest, kept=kept)
            for kept in self.report.kept
        ]
        if self.report.unfinished is not None:
            texts.append(S.IMPORT_FAILED_UNFINISHED.format(path=self.report.unfinished))
        if self.report.not_reopened is not None:
            texts.append(
                S.IMPORT_FAILED_NOT_REOPENED.format(path=self.report.not_reopened)
            )
        return texts


class ProjectImportMixin(Declared):
    # Cancels the import that runs.
    _import_cancel: threading.Event | None = None
    # Set by the import that failed, until the window about it is closed.
    _import_failure: ImportFailure | None = None

    def _do_import_knxproj(self, source: str, dest: str) -> None:
        self._log.info("knxproj import requested", source=source, dest=dest)
        self._import_knxproj_source = source
        self._import_knxproj_dest = dest
        # A network destination asks for consent (work on a local copy) before the import runs.
        self._maybe_consent_then(
            dest,
            lambda: self._start_import(None),
            lambda: self._prompt_import_dest(source),
        )

    def _start_import(
        self, password: str | None, project_password: str | None = None
    ) -> None:
        """Run the import on a worker thread so the UI stays responsive (the facade holds the shared
        lock, so per-frame reads bail to empty placeholders while it runs)."""
        source, dest = self._import_knxproj_source, self._import_knxproj_dest
        if source is None or dest is None:
            self._log.warning(
                "knxproj import not started",
                source=source or "",
                dest=dest or "",
                reason="missing source or destination",
            )
            return
        if self._import_thread is not None:
            self._log.warning(
                "knxproj import not started; worker busy",
                source=source,
                dest=dest,
                thread=self._import_thread.name,
                alive=self._import_thread.is_alive(),
            )
            return
        self._log.info("importing knxproj", source=source, dest=dest)
        self._import_pw = password
        self._import_project_password = project_password
        self._import_needs_password = False
        self._import_needs_project_password = False
        self._begin_progress(S.IMPORT_PROGRESS_TEXT)
        cancel = threading.Event()
        self._offer_cancel(cancel)
        self._import_cancel = cancel
        self._import_thread = running_tasks.start(
            S.IMPORT_PROGRESS_TEXT,
            lambda: self._run_import(source, dest, password, project_password, cancel),
            name="knxproj-import",
        )
        atexit.register(self._end_import_at_exit)
        self._log.debug("knxproj import dispatched", thread=self._import_thread.name)

    def _end_import_at_exit(self) -> None:
        """The editor ends while an import runs: cancel it and wait, else the thread is cut off
        and leaves its unfinished file beside the destination."""
        thread, cancel = self._import_thread, self._import_cancel
        if thread is not None and cancel is not None:
            cancel.set()
            thread.join(60.0)

    def _run_import(
        self,
        source: str,
        dest: str,
        password: str | None,
        project_password: str | None,
        cancel: threading.Event | None = None,
    ) -> None:
        # Worker thread: only touches services + logging (never imgui). Outcome is read in
        # _poll_import on the UI thread once the thread has finished.
        self._import_needs_password = self._try_import_knxproj(
            source, dest, password, project_password, cancel
        )

    def _poll_import(self) -> None:
        thread = self._import_thread
        if thread is None or thread.is_alive():
            return
        self._log.debug("knxproj import worker finished", thread=thread.name)
        self._import_thread = None
        atexit.unregister(self._end_import_at_exit)
        self._progress_running = False
        if self._import_needs_project_password:
            # An archive with KNX Secure data but no password: the new project needs one.
            password = self._import_pw
            self._request_new_password(
                lambda chosen: self._start_import(password, chosen),
                self._clear_import_prompt,
            )
        elif self._import_needs_password:
            # Wrong password on retry (a password was supplied); otherwise the first prompt.
            self._import_password_error = (
                S.IMPORT_PASSWORD_WRONG if self._import_pw is not None else None
            )
            self._import_password = ""
            self._password_prompt_requested = True
        else:
            self._clear_import_prompt()
            if self._import_notes:
                self._import_notes_intro = notes_intro(
                    self._import_notes, exported=False
                )
                self._import_notes_requested = True

    def _try_import_knxproj(
        self,
        source: str,
        dest: str,
        password: str | None,
        project_password: str | None = None,
        cancel: threading.Event | None = None,
    ) -> bool:
        """Attempt the import. Returns ``True`` if a password is required (or wrong) and the caller
        should prompt; ``False`` on success, cancel (``cancel`` set before the new project was
        installed) or any other failure (which is logged, and told in a window)."""
        from xknxproject.exceptions import InvalidPasswordException

        self._project_service.build_progress = device_progress(self)
        self._import_notes = []
        report = ImportReport()
        try:
            service = self._project_service
            with self._showing_product_import(cancel):
                self._import_notes = ProjectFiles(
                    service, self._add_recent, self._prepare_views
                ).import_knxproj(
                    Path(source),
                    Path(dest),
                    password=password,
                    project_password=project_password,
                    cancel=cancel,
                    committing=self._cancel_no_longer_possible,
                    report=report,
                )
            if service.mirroring_active:
                self._mirror_notice = str(service.mirror_home)
            file_dialogs.saved(dest, copy=service.copy_to)
        except ImportCancelled:
            self._log.info("knxproj import cancelled", source=source)
            self._knxprod_result = S.IMPORT_CANCELLED
        except InvalidPasswordException:
            return True
        except ProjectPasswordRequired:
            self._import_needs_project_password = True
        except Exception as e:
            # Runs on a worker thread: never let an unexpected error kill the thread silently, or
            # the UI would wait on a spinner that never clears.
            problem = problem_of(e, report)
            self._log.error(
                "knxproj import failed",
                source=source,
                dest=dest,
                problem=problem.name,
                error=error_text(e),
                shown=True,
            )
            self._import_failure = ImportFailure(
                Path(source).name,
                with_ending(dest, ".xknx"),
                problem,
                error_text(e),
                report,
            )
        finally:
            self._project_service.build_progress = None
        return False

    def _render_import_failure_modal(self) -> None:
        """The Import Failed window: which file, why and what to do, and which project is open."""
        if closed_by_error(S.IMPORT_FAILED_TITLE):
            self._import_failure = None
        failure = self._import_failure
        if failure is None or self._import_thread is not None:
            return
        if not keep_dialog_open(S.IMPORT_FAILED_TITLE):
            return
        if not begin_dialog(S.IMPORT_FAILED_TITLE, width=560.0):
            return
        with heading():
            imgui.text_wrapped(
                (
                    S.IMPORT_FAILED_IMPORTED
                    if failure.report.installed
                    else S.IMPORT_FAILED
                ).format(file=failure.file)
            )
        for text in failure.texts():
            imgui.spacing()
            imgui.text_wrapped(text)
        imgui.spacing()
        # As it is now: another program can switch the project over MCP while this is open.
        path = self._project_service.path
        imgui.text_wrapped(
            S.IMPORT_FAILED_NONE_OPEN
            if path is None
            else S.IMPORT_FAILED_OPEN_NOW.format(path=path)
        )
        imgui.spacing()
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(S.IMPORT_FAILED_DETAILS.format(error=failure.error))
        imgui.pop_style_color()
        if dialog_buttons(S.IMPORT_NOTES_CLOSE) == 0:
            self._import_failure = None
            imgui.close_current_popup()
        end_dialog()

    def _render_import_password_modal(self) -> None:
        if self._password_prompt_requested:
            imgui.open_popup(S.IMPORT_PASSWORD_TITLE)
            self._password_prompt_requested = False
        if not begin_dialog(S.IMPORT_PASSWORD_TITLE, width=420.0):
            return
        imgui.text_wrapped(S.IMPORT_PASSWORD_PROMPT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._import_password = imgui.input_text(
            "##import-password",
            self._import_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._import_password_error:
            imgui.text_colored(status_color("error"), self._import_password_error)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        confirm = clicked == 0 or submitted
        cancel = clicked == 1
        source, dest = self._import_knxproj_source, self._import_knxproj_dest
        if confirm and source is not None and dest is not None:
            # Retry on a worker thread; _poll_import re-opens this modal if the password was wrong.
            imgui.close_current_popup()
            self._start_import(self._import_password)
        elif cancel:
            self._clear_import_prompt()
            imgui.close_current_popup()
        end_dialog()

    def _clear_import_prompt(self) -> None:
        self._import_knxproj_source = None
        self._import_knxproj_dest = None
        self._import_password = ""
        self._import_password_error = None
        # Not kept longer than the import needs them.
        self._import_pw = None
        self._import_project_password = None

    def _prompt_import_dest(self, source: str) -> None:
        """Ask where to save the .xknx project imported from the .knxproj ``source``."""
        if not self._can_launch_file_dialog():
            return
        self._log.debug("opening knxproj import destination dialog", source=source)

        def chosen(dest: str) -> None:
            self._log.debug("knxproj import destination dialog ready")
            self._log.info("knxproj import destination dialog result", result=dest)
            dest = file_dialogs.renamed(dest, with_ending(dest, ".xknx"))
            self._maybe_replace_project(
                dest, lambda: self._do_import_knxproj(source, dest)
            )

        def cancelled() -> None:
            self._log.debug("knxproj import destination dialog ready")
            self._log.info("knxproj import destination dialog result", result="")
            self._warn_toast(S.IMPORT_DEST_CANCELLED)

        # Pass only the default file name, not a full path: on macOS a path with "/" in the save
        # dialog's name field gets mangled into ":"-separated segments.
        self._files.ask(
            file_dialogs.save_file(
                S.FILE_DIALOG_IMPORT_PROJECT_SAVE_TITLE,
                Path(source).with_suffix(".xknx").name,
                [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
                pfd.opt.force_overwrite,
                beside_project=False,
            ),
            chosen,
            cancelled=cancelled,
            about="import project",
        )
        self._log.debug("knxproj import destination dialog opened", source=source)

    def _render_import_notes_modal(self) -> None:
        title = notes_title(self._import_notes)
        if self._import_notes_requested:
            imgui.open_popup(title)
            self._import_notes_requested = False
        if not begin_dialog(title, min_width=520.0):
            return
        if self._import_notes_intro:
            imgui.text_wrapped(self._import_notes_intro)
            imgui.spacing()
        for note in self._import_notes:
            imgui.bullet()
            imgui.text_wrapped(note_text(note))
        clicked = dialog_buttons(WIDGET_S.COPY_ALL, S.IMPORT_NOTES_CLOSE)
        if clicked == 0:
            imgui.set_clipboard_text(
                notes_as_text(self._import_notes, self._import_notes_intro)
            )
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()
