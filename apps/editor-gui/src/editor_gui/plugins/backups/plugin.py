"""Backups of the open project: the "Backups" submenu of the File menu, the dialog that lists
a project's backups, and the settings.

A backup is made, restored and checked in the background (see ``service``); the window shows
how far one being made is, and a toast tells when it is done."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Collection
from datetime import datetime
from pathlib import Path

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.backups.strings import S
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import human_size
from xknxeditor.app import exit_notes, running_tasks
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.backups.messages import S as M
from xknxeditor.app.plugins.backups.service import (
    BackupJob,
    BackupService,
    ProjectDamaged,
    StepRestore,
    StepsChanged,
)
from xknxeditor.app.plugins.backups.settings import (
    EXPIRE_DAYS,
    INTERVAL_MINUTES,
    KEEP_NEWEST,
    BackupSettings,
    default_folder,
)
from xknxeditor.app.plugins.backups.store import (
    NOT_RESTORED,
    Backup,
    BackupError,
    short_names,
    unique,
)
from xknxeditor.app.plugins.base import Logger, PanelDefinition, PluginAPI
from xknxeditor.app.plugins.project.service_mixins.project_file import (
    DeviceWithKey,
    KeysLost,
)
from xknxeditor.app.settings_model import Setting

# The page of the Settings window with the backup settings.
SETTINGS_PAGE = "backups"
# A button for the chosen backup: label, tooltip, what it does, and why it does not apply to it
# ("" where it does).
_Action = tuple[str, str, Callable[[Backup], None], str]


def when(moment: datetime) -> str:
    """A backup's time, in local time in the regional formats."""
    return date_time_text(moment)


def size_text(size: int) -> str:
    """A backup's size in the unit that suits it."""
    return human_size(size)


def _comment_line(backup: Backup) -> None:
    """The comment given to ``backup``, below the question about it."""
    if backup.info.comment:
        imgui.spacing()
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.COMMENT_LINE.format(comment=backup.info.comment))
        imgui.pop_text_wrap_pos()


def _made_from(backup: Backup) -> str:
    """Which project file ``backup`` was made from, with its whole path."""
    if not backup.info.source:
        return S.MADE_FROM_UNKNOWN
    return S.MADE_FROM.format(path=backup.info.source)


def _button_rows(labels: list[str]) -> int:
    """How many rows buttons with ``labels`` take in a row that goes on in the next line where
    the window is too narrow (see ``same_line_if_fits``)."""
    room = imgui.get_content_region_avail().x
    gap = imgui.get_style().item_spacing.x
    rows, used = 1, 0.0
    for label in labels:
        width = button_width(label)
        if used and used + gap + width > room:
            rows, used = rows + 1, width
        else:
            used += (gap if used else 0.0) + width
    return rows


class BackupsPlugin:
    name = "backups"

    def __init__(
        self,
        api: PluginAPI,
        *,
        service: BackupService | None = None,
        open_folder: Callable[[Path], None] | None = None,
        open_project: Callable[[str], None] | None = None,
        compare: Callable[[str, str, str | None], None] | None = None,
    ) -> None:
        """``open_folder`` shows a folder in the file manager, ``open_project`` opens a project
        file, ``compare`` shows Project Diff with a file (path, its name, its password)."""
        self._api = api
        self._log = Logger(api.log, "backups")
        self._service = (
            service
            if service is not None
            else BackupService(api.project, api.catalog.io_lock, self._log)
        )
        self._open_folder = open_folder
        self._open_project = open_project
        self._compare = compare
        # The list of backups asked for (a dialog), and asked to close (for Project Diff).
        self._list_requested = False
        self._close_list = False
        # What a restore, export or check started from the list is doing (shown there).
        self._busy = ""
        self._selected: Path | None = None
        # The dialog to open on the next frame.
        self._request: str | None = None
        self._comment = ""
        # The backup a dialog is about, and the password asked for to restore it.
        self._target: Backup | None = None
        self._password = ""
        self._password_error = ""
        # The devices whose keys the backup to restore lacks, and the certificates it lacks. Its
        # password when asked for.
        self._keys_lost: list[DeviceWithKey] = []
        self._restore_password: str | None = None
        # The open project is damaged: what is asked before a backup is restored over it.
        self._project_damaged: ProjectDamaged | None = None
        # Opens the Settings window on a page (set by the app).
        self.open_settings: Callable[[str], None] | None = None
        # The backup folder being typed on the settings page, kept once it is left.
        self._folder_text: str | None = None
        # Why the folder typed was refused; the text stays in the field.
        self._folder_error = ""
        # Whether it was told that the stored folder is not a full path.
        self._folder_told = False
        self._folder_dialog: file_dialogs.SelectFolderDialog | None = None
        # Where to export a backup is asked in a window of its own: the backup is not the
        # ``_target``, as the list can ask about another one meanwhile.
        self._export_dialog: file_dialogs.SaveFileDialog | None = None
        self._exporting: Backup | None = None
        # A project that could not be opened, what the dialog says, and its newest backup.
        self._damaged: tuple[Path, str, Backup | None] | None = None
        # A message to show in a dialog (the outcome of a check).
        self._message = ""
        # The backup asked for in the Create Backup dialog: its progress and outcome are shown in
        # a dialog until confirmed.
        self._creating: BackupJob | None = None
        # The way to an older step of the history while its later steps are saved as a backup, or
        # while asked what to do when that failed.
        self._step: StepRestore | None = None
        # The last such backup job: its failure is asked about, not told in a toast.
        self._step_job: BackupJob | None = None
        # The steps (their key) for which the user was told where they are kept.
        self._steps_told = ""

    @property
    def service(self) -> BackupService:
        return self._service

    @property
    def panels(self) -> list[PanelDefinition]:
        return []

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass

    def shutdown(self, timeout: float = 600.0) -> None:
        """Wait for the backups still being written (the one of a project closed at exit). No frame
        shows any more that one failed: the next start tells it."""
        failed: list[tuple[BackupJob, str]] = []
        if not self._service.wait_idle(timeout):
            self._log.warning("backups still being written at exit")
            failed += [(job, S.NOT_FINISHED) for job in self._service.unfinished()]
        for job in self._service.take_finished():
            error = job.future.exception()
            if error is not None:
                failed.append((job, str(error) or type(error).__name__))
        for job, reason in failed:
            if job.project is not None and not exit_notes.add(
                "backup", job.project, reason, job.folder
            ):
                self._log.warning(
                    "the failed backup cannot be noted for the next start",
                    project=str(job.project),
                )

    # --- menu ---------------------------------------------------------------

    def render_file_menu(self) -> None:
        """The "Backups" submenu of the File menu."""
        if not imgui.begin_menu(S.MENU):
            return
        is_open = self._api.project.is_open
        if imgui.menu_item(S.MENU_CREATE_BACKUP, "", False, is_open)[0]:
            self.ask_create()
        if imgui.menu_item(S.MENU_SHOW, "", False)[0]:
            self.show_window()
        imgui.separator()
        if imgui.menu_item(S.MENU_SETTINGS, "", False)[0]:
            self.ask_settings()
        imgui.end_menu()

    @property
    def create_label(self) -> str:
        """The command that makes a backup (File > Backups)."""
        return S.MENU_CREATE_BACKUP

    @property
    def show_label(self) -> str:
        """The command that shows the backups (File > Backups)."""
        return S.MENU_SHOW

    def ask_create(self) -> None:
        self._comment = ""
        self._request = "create"

    def ask_settings(self) -> None:
        """The backup settings: the Backups page of the Settings window."""
        if self.open_settings is not None:
            self.open_settings(SETTINGS_PAGE)

    def show_window(self) -> None:
        """Show the list of the open project's backups (a dialog)."""
        self._list_requested = True

    # --- going back in the history ------------------------------------------------

    def restore_step(self, event_id: int) -> None:
        """Bring the project to the step ``event_id`` of its history, once the steps after it are
        saved as a backup (see ``BackupService.begin_step``); a dialog shows how far that is."""
        if self._step is not None:
            return
        try:
            step = self._service.begin_step(event_id)
        except BackupError as e:
            self._warn(S.FAILED.format(error=e))
            return
        self._step_job = step.job
        if step.job is None:
            self._finish_step(step)
            return
        self._step = step
        self._request = "step"

    def _poll_step(self) -> None:
        """Go to the step once its backup is made; a failure is asked about in the dialog."""
        step = self._step
        if step is None or step.job is None or not step.ready:
            return
        if step.job.future.exception() is None:
            self._step = None
            if self._request == "step":
                self._request = None
            self._finish_step(step)

    def _finish_step(self, step: StepRestore, *, without_backup: bool = False) -> None:
        try:
            there = self._service.finish_step(step, without_backup=without_backup)
        except StepsChanged:
            self._warn(S.STEPS_CHANGED)
            return
        except BackupError as e:
            self._warn(S.FAILED.format(error=e))
            return
        if there and step.kept is not None and self._steps_told != step.steps:
            self._steps_told = step.steps
            self._notify(
                S.STEPS_KEPT.format(created=when(step.kept.info.created)),
            )

    # --- a project file that cannot be opened ----------------------------------

    def offer_restore(self, path: str, closed: Path | None = None) -> None:
        """Say in a dialog that the project file ``path`` could not be opened or no longer exists,
        and offer its newest backup if there is one, but not for a file that cannot be accessed:
        a backup cannot be put there either. ``closed`` is the project that was closed for it.
        Any thread."""
        file = self._api.project.opened_file(Path(path))

        def look() -> None:
            problem = self._api.project.why_not_opened(file)
            reason = {
                "missing": M.MISSING_TEXT,
                "inaccessible": S.INACCESSIBLE_TEXT,
                "damaged": S.DAMAGED_TEXT,
                "damaged copy": S.COPY_DAMAGED_TEXT,
                "other": S.NOT_OPENED_TEXT,
            }[problem]
            texts = [reason.format(name=file.name)]
            found: list[Backup] = []
            if problem != "inaccessible":
                found = self._service.backups_of_file(file)
                texts.append(
                    S.DAMAGED_OFFER.format(created=when(found[0].info.created))
                    if found
                    else S.NO_BACKUP_OF_FILE
                )
            if closed is not None:
                texts.append(S.PROJECT_CLOSED.format(name=closed.name))

            def offer() -> None:
                self._damaged = (file, "\n\n".join(texts), found[0] if found else None)
                self._request = "damaged"

            self._on_ui(offer)

        threading.Thread(target=look, name="backup-lookup", daemon=True).start()

    # --- every frame ------------------------------------------------------------

    def render_window(self) -> None:
        """The list of backups, the dialogs and the outcome of finished backups; called every
        frame. A dialog asked for while the list is shown opens on top of it."""
        self._report_finished()
        self._poll_step()
        self._tell_folder_notice()
        self._poll_dialogs()
        title = f"{S.WINDOW_TITLE}###backups_list"
        if self._list_requested:
            imgui.open_popup(title)
            self._list_requested = False
        if not begin_dialog(title, width=860.0, height=460.0):
            self._render_dialogs()
            return
        self._render_contents()
        clicked = dialog_buttons(app_strings.BTN_CLOSE)
        if clicked is not None or self._close_list:
            self._close_list = False
            imgui.close_current_popup()
        self._render_dialogs()
        end_dialog()

    @property
    def list_shown(self) -> bool:
        """Whether the list of backups is shown (for tests)."""
        return imgui.is_popup_open(f"{S.WINDOW_TITLE}###backups_list")

    def _report_finished(self) -> None:
        for job in self._service.take_finished():
            if job is self._creating or job is self._step_job:
                # Its dialog tells the outcome.
                continue
            error = job.future.exception()
            if error is not None:
                self._warn(S.FAILED.format(error=error))
                continue
            backup = job.future.result()
            if backup is not None and job.kind == "manual":
                self._notify(S.CREATED.format(name=backup.path.name))

    def _tell_folder_notice(self) -> None:
        """Once per start: where the backups are when the stored folder is not a full path."""
        if not self._folder_told:
            self._folder_told = True
            if notice := self._service.settings.folder_notice:
                self._warn(notice)

    def _render_folder_notice(self) -> None:
        if notice := self._service.settings.folder_notice:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(notice)
            imgui.pop_style_color()

    def _notify(self, text: str) -> None:
        if self._api.notify is not None:
            self._api.notify(text)

    def _warn(self, text: str) -> None:
        if self._api.warn is not None:
            self._api.warn(text)

    def _on_ui(self, fn: Callable[[], None]) -> None:
        if self._api.main_thread is not None:
            self._api.main_thread.submit(fn)
        else:
            fn()

    def _background(self, label: str, fn: Callable[[], None]) -> None:
        """Run ``fn`` behind the app's progress dialog (no list of backups shown)."""
        if self._api.run_background is not None:
            self._api.run_background(label, fn)
        else:
            fn()

    def _in_list(
        self, label: str, fn: Callable[[], None], *, ask_on_exit: bool = True
    ) -> None:
        """Run ``fn`` on a worker thread while the list of backups shows ``label`` with a
        progress bar (the app's progress dialog would close the list); without a UI at once.
        ``ask_on_exit``: see :func:`running_tasks.start`."""
        if self._api.main_thread is None:
            fn()
            return
        self._busy = label

        def run() -> None:
            try:
                fn()
            except Exception as e:
                self._log.error("backup task failed", error=f"{type(e).__name__}: {e}")
            finally:
                self._busy = ""

        running_tasks.start(label, run, name="backup-task", asks=ask_on_exit)

    # --- the window -------------------------------------------------------------

    def _render_contents(self) -> None:
        if not self._api.project.is_open:
            imgui.text_disabled(S.NO_PROJECT)
            return
        backups = self._service.backups()
        job = self._service.current
        imgui.begin_disabled(job is not None)
        if imgui.button(S.BTN_CREATE):
            self.ask_create()
        imgui.end_disabled()
        same_line_if_fits(button_width(S.BTN_OPEN_FOLDER))
        if imgui.button(S.BTN_OPEN_FOLDER) and self._open_folder is not None:
            self._open_folder(self._service.folder())
        if job is not None:
            self._render_progress(job)
        if self._busy:
            busy_bar("##backups_busy", imgui.ImVec2(-1, 0), self._busy)
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.FOLDER.format(path=self._service.folder()))
        imgui.pop_text_wrap_pos()
        self._render_folder_notice()
        if not backups:
            imgui.spacing()
            imgui.text_disabled(S.NO_BACKUPS)
            return
        selected = next((b for b in backups if b.path == self._selected), None)
        actions = self._actions(selected)
        rows = _button_rows([action[0] for action in actions])
        style = imgui.get_style()
        frame, spacing = imgui.get_frame_height(), style.item_spacing.y
        # The rows of buttons below the table, and the dialog's own row of buttons below them.
        reserved = rows * frame + (rows + 1) * spacing
        reserved += 4 * spacing + style.separator_size + frame
        # The line about the chosen backup. Room for the longest one is kept, so that the table
        # stays as it is when another one is chosen (between the clicks of a double click).
        width = imgui.get_content_region_avail().x
        reserved += spacing + max(
            imgui.calc_text_size(text, wrap_width=width).y
            for text in {_made_from(b) for b in backups}
        )
        height = max(imgui.get_content_region_avail().y - reserved, px(80))
        self._render_table(backups, height)
        if selected is not None:
            imgui.text_wrapped(_made_from(selected))
        self._render_actions(None if self._busy else selected, actions)

    def _render_progress(self, job: BackupJob) -> None:
        text = M.STEP.get(job.step, M.STEP["copy"])
        if job.total:
            imgui.progress_bar(job.done / job.total, imgui.ImVec2(-1, 0), text)
        else:
            busy_bar("##backup_job_busy", imgui.ImVec2(-1, 0), text)

    def _render_table(self, backups: list[Backup], height: float) -> None:
        flags = (
            imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        if not begin_data_table(
            "##backups_files",
            7,
            flags,
            imgui.ImVec2(0.0, height),
            # A phone shows the time and the file side by side, the rest scrolls sideways.
            min_width=760.0,
        ):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        for title, weight in (
            (S.COL_CREATED, 1.35),
            (S.COL_FILE, 1.9),
            (S.COL_KIND, 1.0),
            (S.COL_COMMENT, 1.4),
            (S.COL_COMPUTER, 0.9),
            (S.COL_USER, 0.7),
            (S.COL_SIZE, 0.7),
        ):
            imgui.table_setup_column(
                title, imgui.TableColumnFlags_.width_stretch, weight
            )
        data_table_headers()
        names = self._file_names(backups)
        for backup in backups:
            info = backup.info
            # The name of another file has a second line that says so.
            other = self._service.of_open_file(backup) is False
            lines = 2 if other else 1
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            chosen = backup.path == self._selected
            if row_selectable(
                f"{when(info.created)}##{backup.path.name}",
                chosen,
                imgui.SelectableFlags_.span_all_columns
                | imgui.SelectableFlags_.allow_overlap,
                imgui.ImVec2(0.0, lines * imgui.get_text_line_height()),
            )[0]:
                self._selected = backup.path
            if imgui.is_item_hovered() and imgui.is_mouse_double_clicked(0):
                self._selected = backup.path
                self._ask_restore(backup)
            imgui.table_set_column_index(1)
            if other:
                imgui.text_colored(
                    status_color("warning"),
                    f"{names[info.source]}\n{S.ANOTHER_FILE}",
                )
            elif info.source:
                imgui.text(names[info.source])
            else:
                imgui.text_disabled(S.FILE_UNKNOWN)
            kind = S.KIND.get(info.kind, info.kind)
            cells = (
                f"{kind}, {S.PINNED}" if backup.pinned else kind,
                info.comment,
                info.machine,
                info.user,
                size_text(backup.size),
            )
            for column, text in enumerate(cells, start=2):
                imgui.table_set_column_index(column)
                imgui.text(text)
        imgui.end_table()

    def _file_names(self, backups: list[Backup]) -> dict[str, str]:
        """What to call the project files ``backups`` were made from, and the open one, by their
        paths."""
        sources = {b.info.source for b in backups if b.info.source}
        if self._api.project.path is not None:
            sources.add(str(self._api.project.path))
        return short_names(sources)

    def _actions(self, backup: Backup | None) -> list[_Action]:
        """The buttons for the chosen backup."""
        pinned = backup is not None and backup.pinned
        # A backup made by hand is never deleted automatically: nothing to pin.
        manual = backup is not None and not backup.automatic and not pinned
        return [
            (S.BTN_RESTORE, "", self._ask_restore, ""),
            (S.BTN_EXPORT, "", self._ask_export, ""),
            (
                S.BTN_UNPIN if pinned else S.BTN_PIN,
                S.TIP_PIN,
                lambda b: self._pin(b, not b.pinned),
                S.PIN_NOT_NEEDED if manual else "",
            ),
            (S.BTN_COMPARE, S.TIP_COMPARE, self._compare_with, ""),
            (S.BTN_CHECK, S.TIP_CHECK, self._check, ""),
            (S.BTN_DELETE, "", self._ask_delete, ""),
        ]

    def _render_actions(
        self,
        backup: Backup | None,
        actions: list[_Action],
    ) -> None:
        """The buttons in as many rows as the window's width needs; one that does not apply
        to the chosen backup says why when pointed at."""
        for index, (label, tip, action, why_not) in enumerate(actions):
            if index:
                same_line_if_fits(button_width(label))
            imgui.begin_disabled(backup is None or bool(why_not))
            if imgui.button(label) and backup is not None:
                action(backup)
            imgui.end_disabled()
            if why_not and imgui.is_item_hovered(
                imgui.HoveredFlags_.allow_when_disabled
                | imgui.HoveredFlags_.delay_normal
            ):
                imgui.set_tooltip(why_not)
            elif (
                tip
                and backup is not None
                and imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal)
            ):
                imgui.set_tooltip(tip)

    def _ask_delete(self, backup: Backup) -> None:
        self._target = backup
        self._request = "delete"

    # --- actions ------------------------------------------------------------------

    def _compare_with(self, backup: Backup) -> None:
        if self._compare is None:
            return
        name = S.COMPARE_NAME.format(created=when(backup.info.created))
        self._compare(str(backup.path), name, self._api.project.project_password)
        # Project Diff shows in the Tools panel, behind the list.
        self._close_list = True

    def _ask_restore(self, backup: Backup) -> None:
        self._target = backup
        self._request = "restore"

    def _restore(
        self,
        backup: Backup,
        password: str | None,
        *,
        without_keys: Collection[DeviceWithKey] = (),
    ) -> None:
        from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired

        def work() -> None:
            try:
                devices = self._service.restore(
                    backup, password, without_keys=without_keys
                )
            except KeysLost as e:
                lost = e.devices
                self._on_ui(lambda: self._ask_without_keys(backup, password, lost))
                return
            except ProjectDamaged as e:
                question = e
                self._on_ui(lambda: self._ask_over_damaged(backup, password, question))
                return
            except (ProjectPasswordRequired, InvalidProjectPassword):
                self._on_ui(lambda: self._ask_password(backup, password is not None))
                return
            except (BackupError, OSError, ValueError) as e:
                text = self._restore_failed(e)
                self._on_ui(lambda: self._warn(text))
                return
            text = self._restored_text(backup, len(devices))
            self._on_ui(lambda: self._notify(text))

        self._in_list(S.PROGRESS_RESTORE, work)

    def _restore_failed(self, error: Exception) -> str:
        """The message about a restore that failed. The log has it once."""
        text = S.RESTORE_FAILED.format(error=error)
        if isinstance(error, BackupError) and error.logged:
            self._log.told_as(NOT_RESTORED, text)
        return text

    @staticmethod
    def _restored_text(backup: Backup, devices: int) -> str:
        text = S.RESTORED.format(created=when(backup.info.created))
        if devices:
            text += f"\n{S.RESTORED_DEVICES(devices).format(count=devices)}"
        return text

    def _restore_over_damaged(
        self, backup: Backup, password: str | None, answered: ProjectDamaged
    ) -> None:
        """Restore ``backup`` after the user said yes to the question ``answered``. What became of
        the damaged file stays on the screen until it is confirmed."""

        def work() -> None:
            try:
                done = self._service.restore_over_damaged(
                    backup, password, without_keys=answered.keys_lost
                )
            except ProjectDamaged as e:
                question = e
                self._on_ui(lambda: self._ask_over_damaged(backup, password, question))
                return
            except (BackupError, OSError, ValueError) as e:
                text = self._restore_failed(e)
                self._on_ui(lambda: self._warn(text))
                return
            beside = done.kept.parent == answered.path.parent
            kept = done.kept.name if beside else str(done.kept)
            texts = (
                self._restored_text(backup, len(done.devices)),
                S.DAMAGED_KEPT.format(name=kept),
                S.DOWNLOADS_NOT_KNOWN,
            )
            self._on_ui(lambda: self._tell("\n\n".join(texts)))

        self._in_list(S.PROGRESS_RESTORE, work)

    def _tell(self, text: str) -> None:
        """Show ``text`` in a dialog."""
        self._message = text
        self._request = "message"

    def _ask_password(self, backup: Backup, wrong: bool) -> None:
        self._target = backup
        self._password = ""
        self._password_error = S.WRONG_PASSWORD if wrong else ""
        self._request = "password"

    def _ask_without_keys(
        self, backup: Backup, password: str | None, devices: list[DeviceWithKey]
    ) -> None:
        self._target, self._restore_password = backup, password
        self._keys_lost = devices
        self._request = "keys"

    def _ask_over_damaged(
        self, backup: Backup, password: str | None, question: ProjectDamaged
    ) -> None:
        self._target, self._restore_password = backup, password
        self._project_damaged = question
        self._request = "over_damaged"

    def _ask_export(self, backup: Backup) -> None:
        self._exporting = backup
        name = f"{backup.path.stem}.xknx"
        self._export_dialog = file_dialogs.save_file(
            S.EXPORT_TITLE, name, [S.EXPORT_FILTER, "*.xknx"]
        )

    def _export(self, backup: Backup, dest: Path) -> None:
        def work() -> None:
            try:
                self._service.export(backup, dest)
            except (BackupError, OSError) as e:
                text = S.FAILED.format(error=e)
                self._on_ui(lambda: self._warn(text))
                return
            file_dialogs.saved(dest)
            text = S.EXPORTED.format(name=dest.name)
            self._on_ui(lambda: self._notify(text))

        self._in_list(S.PROGRESS_EXPORT, work)

    def _pin(self, backup: Backup, pinned: bool) -> None:
        try:
            self._service.set_pinned(backup, pinned)
        except BackupError as e:
            self._warn(S.FAILED.format(error=e))

    def _check(self, backup: Backup) -> None:
        def work() -> None:
            problem = self._service.check(backup)
            text = (
                S.CHECK_OK if problem is None else S.CHECK_FAILED.format(error=problem)
            )

            self._on_ui(lambda: self._tell(text))

        self._in_list(S.PROGRESS_CHECK, work, ask_on_exit=False)

    def _restore_damaged(self, path: Path, backup: Backup) -> None:
        def work() -> None:
            try:
                kept = self._service.restore_file(backup, path)
            except (BackupError, OSError) as e:
                text = self._restore_failed(e)
                self._on_ui(lambda: self._warn(text))
                return

            def reopen() -> None:
                if kept is not None:
                    self._notify(S.DAMAGED_KEPT.format(name=kept.name))
                if self._open_project is not None:
                    self._open_project(str(path))

            # Opening is a background task of its own.
            if self._api.after_background is not None:
                self._api.after_background(reopen)
            else:
                self._on_ui(reopen)

        self._background(S.PROGRESS_RESTORE, work)

    def _poll_dialogs(self) -> None:
        if self._folder_dialog is not None and self._folder_dialog.ready():
            folder = self._folder_dialog.result()
            self._folder_dialog = None
            if folder:
                self._change_folder(str(Path(folder).absolute()))
        if self._export_dialog is not None and self._export_dialog.ready():
            dest = self._export_dialog.result()
            self._export_dialog = None
            backup, self._exporting = self._exporting, None
            if dest and backup is not None:
                path = with_ending(dest, ".xknx")
                if path != Path(dest):
                    # The dialog asked about the name as typed, not about this file.
                    path = unique(path)
                    file_dialogs.renamed(dest, path)
                self._export(backup, path)

    # --- dialogs ----------------------------------------------------------------

    def _render_dialogs(self) -> None:
        titles = {
            "create": f"{S.CREATE_TITLE}###backup_create",
            "restore": f"{S.RESTORE_TITLE}###backup_restore",
            "password": f"{S.RESTORE_TITLE}###backup_password",
            "keys": f"{S.RESTORE_TITLE}###backup_keys",
            "over_damaged": f"{S.RESTORE_TITLE}###backup_over_damaged",
            "delete": f"{S.DELETE_TITLE}###backup_delete",
            "damaged": f"{S.DAMAGED_TITLE}###backup_damaged",
            "message": f"{S.WINDOW_TITLE}###backup_message",
            "creating": f"{S.CREATE_TITLE}###backup_creating",
            "step": f"{S.STEP_TITLE}###backup_step",
        }
        # The offer for a project that could not be opened waits for the progress of the open
        # (another dialog) to end.
        waits = self._request == "damaged" and imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup_id
        )
        if self._request is not None and not waits:
            imgui.open_popup(titles[self._request])
            self._request = None
        self._render_create(titles["create"])
        self._render_restore(titles["restore"])
        self._render_password(titles["password"])
        self._render_keys_lost(titles["keys"])
        self._render_over_damaged(titles["over_damaged"])
        self._render_delete(titles["delete"])
        self._render_damaged(titles["damaged"])
        self._render_message(titles["message"])
        self._render_creating(titles["creating"])
        self._render_step(titles["step"])

    def _render_create(self, title: str) -> None:
        if not begin_dialog(title, width=440.0):
            return
        imgui.text_wrapped(S.CREATE_TEXT)
        imgui.spacing()
        imgui.text(S.CREATE_COMMENT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._comment = imgui.input_text(
            "##backup_comment",
            self._comment,
            imgui.InputTextFlags_.enter_returns_true,
        )
        clicked = dialog_buttons(S.BTN_CREATE_OK, S.BTN_CANCEL)
        if clicked == 0 or submitted:
            imgui.close_current_popup()
            try:
                self._creating = self._service.create(self._comment.strip())
                self._request = "creating"
            except BackupError as e:
                self._warn(S.FAILED.format(error=e))
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_restore(self, title: str) -> None:
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        backup = self._target
        if backup is not None:
            imgui.text_wrapped(S.RESTORE_TEXT.format(created=when(backup.info.created)))
            self._render_source(backup)
            _comment_line(backup)
        clicked = dialog_buttons(S.BTN_RESTORE_OK, S.BTN_CANCEL)
        if clicked == 0 and backup is not None:
            imgui.close_current_popup()
            self._restore(backup, None)
        elif clicked is not None:
            imgui.close_current_popup()
        end_dialog()

    def _render_source(self, backup: Backup) -> None:
        """Which project file ``backup`` was made from, and a hint when it is not the open one."""
        imgui.spacing()
        if self._service.of_open_file(backup) is not False:
            imgui.text_wrapped(_made_from(backup))
            return
        source, own = backup.info.source, str(self._api.project.path)
        names = short_names({source, own})
        imgui.push_style_color(imgui.Col_.text, status_color("warning"))
        imgui.text_wrapped(
            S.RESTORE_OTHER_FILE.format(
                backup_path=source,
                open_path=own,
                backup=names[source],
                open=names[own],
            )
        )
        imgui.pop_style_color()

    def _render_password(self, title: str) -> None:
        if not begin_dialog(title, width=440.0):
            return
        imgui.text_wrapped(S.RESTORE_PASSWORD)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._password = imgui.input_text(
            "##backup_password",
            self._password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._password_error:
            imgui.text_colored(status_color("error"), self._password_error)
        clicked = dialog_buttons(
            S.BTN_RESTORE_OK, S.BTN_CANCEL, enabled=[bool(self._password), True]
        )
        backup = self._target
        if (clicked == 0 or submitted) and self._password and backup is not None:
            imgui.close_current_popup()
            password, self._password = self._password, ""
            self._restore(backup, password)
        elif clicked == 1:
            self._password = ""
            imgui.close_current_popup()
        end_dialog()

    def _render_keys_lost(self, title: str) -> None:
        """The devices whose key the project would not have after the restore, the certificates it
        would not have, and where they stay."""
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        self._render_missing(self._keys_lost)
        imgui.text_wrapped(S.MISSING_KEPT)
        clicked = dialog_buttons(S.BTN_RESTORE_ANYWAY, S.BTN_CANCEL)
        backup = self._target
        if clicked is not None:
            imgui.close_current_popup()
            password, self._restore_password = self._restore_password, None
            if clicked == 0 and backup is not None:
                self._restore(backup, password, without_keys=self._keys_lost)
        end_dialog()

    def _render_missing(self, missing: list[DeviceWithKey]) -> None:
        """The devices with a key and the certificates, each with what it means."""
        if devices := [m for m in missing if not m.is_certificate]:
            self._render_labels("devices", S.KEYS_MISSING_TEXT, devices)
            imgui.text_wrapped(S.KEYS_NEEDED)
            imgui.spacing()
        if certificates := [m for m in missing if m.is_certificate]:
            text = S.CERTIFICATES_MISSING_TEXT
            self._render_labels("certificates", text, certificates)
            imgui.text_wrapped(S.CERTIFICATES_NEEDED)
            imgui.spacing()

    @staticmethod
    def _render_labels(name: str, text: str, missing: list[DeviceWithKey]) -> None:
        imgui.text_wrapped(text)
        # As high as the names need, up to eight lines.
        height = 8 * imgui.get_text_line_height_with_spacing()
        imgui.set_next_window_size_constraints(
            imgui.ImVec2(0.0, 0.0), imgui.ImVec2(math.inf, height)
        )
        if imgui.begin_child(
            f"##backup_keys_{name}", child_flags=imgui.ChildFlags_.auto_resize_y
        ):
            for each in missing:
                imgui.bullet()
                imgui.text_wrapped(each.label)
        imgui.end_child()
        imgui.spacing()

    def _render_over_damaged(self, title: str) -> None:
        """The open project is damaged, not the backup: whether to restore it all the same, and
        which KNX Secure keys and certificates the project would not have then."""
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        backup, question = self._target, self._project_damaged
        if backup is not None and question is not None:
            created = when(backup.info.created)
            imgui.text_wrapped(
                S.OPEN_DAMAGED_TEXT.format(name=question.path.name, created=created)
            )
            imgui.spacing()
            if question.keys_lost is None:
                imgui.text_wrapped(S.KEYS_UNREADABLE)
                imgui.spacing()
            if question.keys_known_lost:
                self._render_missing(question.keys_known_lost)
                imgui.text_wrapped(S.MISSING_ONLY_IN_DAMAGED)
        clicked = dialog_buttons(S.BTN_RESTORE_ANYWAY, S.BTN_CANCEL)
        if clicked is not None:
            imgui.close_current_popup()
            password, self._restore_password = self._restore_password, None
            self._project_damaged = None
            if clicked == 0 and backup is not None and question is not None:
                self._restore_over_damaged(backup, password, question)
        end_dialog()

    def _render_delete(self, title: str) -> None:
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        backup = self._target
        if backup is not None:
            imgui.text_wrapped(S.DELETE_TEXT.format(created=when(backup.info.created)))
            _comment_line(backup)
        clicked = dialog_buttons(S.BTN_DELETE_OK, S.BTN_CANCEL)
        if clicked == 0 and backup is not None:
            imgui.close_current_popup()
            try:
                self._service.delete(backup)
            except BackupError as e:
                self._warn(S.FAILED.format(error=e))
        elif clicked is not None:
            imgui.close_current_popup()
        end_dialog()

    def _render_damaged(self, title: str) -> None:
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if self._damaged is not None:
            path, text, backup = self._damaged
            imgui.text_wrapped(text)
            if backup is None:
                clicked = dialog_buttons(S.BTN_OK)
            else:
                clicked = dialog_buttons(S.BTN_RESTORE_OK, S.BTN_CANCEL)
            if clicked is not None:
                imgui.close_current_popup()
                self._damaged = None
                if clicked == 0 and backup is not None:
                    self._restore_damaged(path, backup)
        end_dialog()

    def _render_creating(self, title: str) -> None:
        """How far the backup asked for is, then whether it was made, until confirmed."""
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        job = self._creating
        done = job is None or job.future.done()
        if job is not None and not done:
            self._render_progress(job)
        elif job is not None and job.future.exception() is not None:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(S.FAILED.format(error=job.future.exception()))
            imgui.pop_style_color()
        elif job is not None:
            backup = job.future.result()
            if backup is not None:
                imgui.text_wrapped(S.CREATED.format(name=backup.path.name))
                imgui.spacing()
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(S.FOLDER.format(path=backup.path.parent))
                imgui.pop_text_wrap_pos()
        if dialog_buttons(S.BTN_OK, enabled=[done]) == 0 and done:
            self._creating = None
            imgui.close_current_popup()
        end_dialog()

    def _render_step(self, title: str) -> None:
        """How far the backup of the later steps is, and what to do when it failed."""
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        step = self._step
        if step is None or step.job is None:
            imgui.close_current_popup()
        elif not step.ready or step.job.future.exception() is None:
            # Once made, the next frame goes to the step.
            self._render_progress(step.job)
            if dialog_buttons(S.BTN_CANCEL) == 0:
                self._step = None
                imgui.close_current_popup()
        else:
            error = step.job.future.exception()
            imgui.text_wrapped(S.STEPS_NOT_KEPT.format(error=error))
            clicked = dialog_buttons(S.BTN_RESTORE_ANYWAY, S.BTN_CANCEL)
            if clicked is not None:
                self._step = None
                imgui.close_current_popup()
            if clicked == 0:
                self._finish_step(step, without_backup=True)
        end_dialog()

    def _render_message(self, title: str) -> None:
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(self._message)
        if dialog_buttons(S.BTN_OK) == 0:
            imgui.close_current_popup()
        end_dialog()

    # --- the settings page ------------------------------------------------------------

    def settings(self) -> list[Setting]:
        """The backup settings, for the Backups page of the Settings window (and MCP)."""

        def flag(name: str) -> tuple[Callable[[], bool], Callable[[bool], None]]:
            return (
                lambda: bool(getattr(self._service.settings, name)),
                lambda value: self._change(**{name: bool(value)}),
            )

        def number(name: str) -> tuple[Callable[[], int], Callable[[int], None]]:
            return (
                lambda: int(getattr(self._service.settings, name)),
                lambda value: self._change(**{name: int(value)}),
            )

        on_close, interval, expire = flag("on_close"), flag("interval"), flag("expire")
        minutes, days, newest = (
            number("interval_minutes"),
            number("expire_days"),
            number("keep_newest"),
        )
        return [
            Setting(
                "backup_folder",
                lambda: S.BACKUP_FOLDER,
                "custom",
                get=lambda: self._service.settings.folder,
                set=lambda value: self._change_folder(str(value)),
                hint=lambda: S.BACKUPS_HINT,
                render=self._render_folder,
                wide=True,
            ),
            Setting("backup_on_close", lambda: S.ON_CLOSE, "bool", *on_close),
            Setting("backup_interval", lambda: S.INTERVAL, "bool", *interval),
            Setting(
                "backup_interval_minutes",
                lambda: S.INTERVAL_MINUTES,
                "int",
                *minutes,
                bounds=INTERVAL_MINUTES,
                read_only=lambda: not self._service.settings.interval,
            ),
            Setting("backup_expire", lambda: S.EXPIRE, "bool", *expire),
            Setting(
                "backup_expire_days",
                lambda: S.EXPIRE_DAYS,
                "int",
                *days,
                bounds=EXPIRE_DAYS,
                read_only=lambda: not self._service.settings.expire,
            ),
            Setting(
                "backup_keep_newest",
                lambda: S.KEEP_NEWEST,
                "int",
                *newest,
                bounds=KEEP_NEWEST,
                hint=lambda: S.AUTOMATIC_HINT,
                read_only=lambda: not self._service.settings.expire,
            ),
        ]

    def _change(self, **changes: object) -> None:
        settings = self._service.settings.to_dict()
        settings.update(changes)
        self._service.set_settings(BackupSettings.from_dict(settings))

    def _change_folder(self, folder: str) -> None:
        """Keep ``folder`` as the backup folder, "" for the default one; raises
        :class:`ValueError` with the reason when it is not a full path."""
        self._service.set_settings(self._service.settings.with_folder(folder))
        self._folder_text, self._folder_error = None, ""

    def _render_folder(self) -> None:
        """The backup folder: typed (kept once the field is left), chosen, or the default. A text
        that is refused stays in the field, with the reason below."""
        settings = self._service.settings
        shown = self._folder_text
        if shown is None:
            shown = str(settings.root)
        imgui.set_next_item_width(-1)
        changed, text = imgui.input_text("##backup_folder", shown)
        finished = finished_edit(shown, text)
        if changed:
            self._folder_text = text
        if finished:
            typed = text.strip()
            try:
                self._change_folder("" if typed == str(default_folder()) else typed)
            except ValueError as e:
                self._folder_text, self._folder_error = text, str(e)
        elif imgui.is_item_deactivated() and not self._folder_error:
            self._folder_text = None
        if self._folder_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._folder_error)
            imgui.pop_style_color()
        self._render_folder_notice()
        if imgui.button(S.BTN_CHOOSE_FOLDER) and self._folder_dialog is None:
            self._folder_dialog = file_dialogs.select_folder(
                S.CHOOSE_FOLDER_TITLE, str(settings.root)
            )
        imgui.same_line()
        imgui.begin_disabled(not settings.folder and not self._folder_error)
        if imgui.button(S.BTN_DEFAULT_FOLDER):
            self._change_folder("")
        imgui.end_disabled()
