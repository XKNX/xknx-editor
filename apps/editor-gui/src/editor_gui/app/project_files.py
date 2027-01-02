import contextlib
import hashlib
import sqlite3
from collections.abc import Callable
from pathlib import Path

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd
from sqlalchemy.exc import SQLAlchemyError

from editor_gui import file_dialogs
from editor_gui.app._declared import Declared
from editor_gui.app.background import device_progress
from editor_gui.app.lifecycle import _any_popup_open  # pyright: ignore[reportPrivateUsage]
from editor_gui.imgui_context import current_context
from editor_gui.plugins.project.ui import name_focus
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
    keep_dialog_open,
)
from editor_gui.widgets.fonts import heading
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.replace_file import project_kept_prompt
from xknxeditor.app.file_names import file_name, with_ending
from xknxeditor.app.instances import others, same_file, with_project
from xknxeditor.app.local_time import MISSING, date_time_text
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.project.local_copy import Choice, LocalCopyConflict, Newer
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.runtime.projects import (
    OpenFailed,
    ProjectFiles,
    add_recent,
    recent_files,
)
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.proj import (
    InvalidProjectPassword,
    NewerProject,
    ProjectPasswordRequired,
    ProjectStorageError,
    ProjectUnreachableError,
    ProjectWriteError,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.text_limits import MAX_PROJECT_NAME


def _file_digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def read_password_file(path: str) -> str | None:
    """The first line of the file at ``path`` (a byte order mark, as Windows editors write, left
    out); None when it is empty. Raises OSError when it cannot be read."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return lines[0] if lines and lines[0] else None


def _last_input() -> float:
    """When the user last pressed a mouse button (or touched the screen) or a key, in imgui's
    time."""
    key = current_context().last_keyboard_key_press_time
    return max(key, *imgui.get_io().mouse_clicked_time)


class ProjectFilesMixin(Declared):
    def _last_project_to_reopen(self) -> str | None:
        """The project to open at a start without one given: the most recent one, while Open
        Last Project on Startup is on, it can still be opened (``ProjectService.can_open``, like
        the normal open) and no other editor has it open. Otherwise nothing is reported at the
        start: a file that is missing or cannot be accessed stays in Open Recent until it is
        picked, and a project open in another editor stays there."""
        if not self._open_last_project_enabled():
            return None
        recent = self._recent_files()
        if not recent:
            return None
        last = Path(recent[0])
        if not self._project_service.can_open(last):
            error = self._project_service.access_error(last)
            if error is None:
                self._log.info("last project not found, not reopened", path=recent[0])
            else:
                self._log.info(
                    "last project cannot be accessed, not reopened",
                    path=recent[0],
                    error=str(error),
                )
            return None
        if with_project(recent[0], others()):
            self._log.info(
                "last project open in another editor, not reopened", path=recent[0]
            )
            return None
        self._log.info("reopening the last project", path=recent[0])
        return recent[0]

    # --- recent files (persisted in the app settings) ---------------------

    def _recent_files(self) -> list[str]:
        return recent_files(load_settings("app").get("recent_files"))

    def _add_recent(self, path: str) -> None:
        add_recent(path)

    def _remove_recent(self, path: str) -> None:
        """Drop a path from the recent list (e.g. a file that no longer exists)."""
        recent = [p for p in self._recent_files() if p != path]
        data = load_settings("app")
        data["recent_files"] = recent
        save_settings("app", data)

    def _new_project(self) -> None:
        # Open the wizard first; it collects name + GA style, then opens the save dialog on confirm.
        self._new_project_name = PROJECT_S.PROJECT_DEFAULT_NAME
        self._new_project_style = GroupAddressStyle.THREE_LEVEL
        self._new_project_requested = True

    def _open_new_project_save_dialog(self) -> None:
        if not self._can_launch_file_dialog():
            return

        def chosen(path: str) -> None:
            path = file_dialogs.renamed(path, with_ending(path, ".xknx"))
            self._maybe_replace_project(path, lambda: self._do_new_project(path))

        self._files.ask(
            file_dialogs.save_file(
                S.FILE_DIALOG_PROJECT_SAVE_TITLE,
                f"{file_name(self._new_project_name) or 'New project'}.xknx",
                [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
                pfd.opt.force_overwrite,
                beside_project=False,
            ),
            chosen,
            about="new project",
        )

    def _save_as(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        session = self._project_service.download_generation

        def chosen(path: str) -> None:
            if self._project_service.download_generation != session:
                # Not asked first whether to replace a file.
                self._refuse_save_as(path)
                return
            path = file_dialogs.renamed(path, with_ending(path, ".xknx"))
            self._maybe_replace_project(
                path,
                lambda: self._run_short(
                    S.PROGRESS_SAVE_AS, lambda: self._do_save_as(path, session)
                ),
                save_in_place_ok=True,
            )

        self._files.ask(
            file_dialogs.save_file(
                S.FILE_DIALOG_SAVE_AS_TITLE,
                "",
                [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
                pfd.opt.force_overwrite,
            ),
            chosen,
            about="save as",
        )

    def _open_project(self) -> None:
        if not self._can_launch_file_dialog():
            return
        # Accept .knxproj and .xml here too: _do_open_project routes .knxproj archives and ETS
        # group-address exports (ga-export/01 .xml) through their importers.
        self._log.debug("opening project file dialog")
        self._files.ask(
            file_dialogs.open_file(
                S.FILE_DIALOG_PROJECT_TITLE,
                "",
                [
                    S.FILE_DIALOG_OPEN_FILTER,
                    "*.xknx *.knxproj *.xml *.csv",
                    S.FILE_DIALOG_PROJECT_FILTER,
                    "*.xknx",
                    S.FILE_DIALOG_KNXPROJ_FILTER,
                    "*.knxproj",
                    S.FILE_DIALOG_GA_IMPORT_FILTER,
                    "*.xml *.csv",
                    S.FILE_DIALOG_ALL_FILES,
                    "*",
                ],
            ),
            lambda files: self._open_chosen_project(files[0]),
            cancelled=self._no_project_chosen,
            about="open project",
        )
        self._log.debug("project file dialog opened")

    def _open_chosen_project(self, path: str) -> None:
        self._log.debug("project file dialog ready")
        self._log.info("project file dialog result", result=path)
        self._do_open_project(path)

    def _maybe_consent_then(
        self,
        home: str,
        action: Callable[[], None],
        choose_again: Callable[[], None] | None = None,
    ) -> None:
        """Run ``action`` now, or, if ``home`` is a location SQLite can't use (network share), ask
        the user first and run it only on consent. The mirroring itself happens in the facade.
        ``choose_again`` asks where to put a new project: offered instead of ``action`` when the
        folder cannot be written. What is being typed into a field of the project open now, which
        ``action`` closes, is stored before."""
        self._after_open_edit(lambda: self._consent_then(home, action, choose_again))

    def _consent_then(
        self,
        home: str,
        action: Callable[[], None],
        choose_again: Callable[[], None] | None,
    ) -> None:
        service, path = self._project_service, Path(home)
        if not service.location_needs_local_copy(path):
            action()
            return
        title = S.NETWORK_CONSENT_TITLE
        text = S.NETWORK_CONSENT_PROMPT.format(home=home)
        button = S.NETWORK_CONSENT_USE_LOCAL
        if notice := service.unwritable_notice(path):
            title, text = S.FOLDER_NOT_WRITABLE_TITLE, notice
            if choose_again is not None:
                text = S.FOLDER_NOT_WRITABLE.format(folder=path.parent)
                button, action = S.URL_PROMPT_BROWSE_FOLDER, choose_again
        self._network_consent = (title, text, button, action)
        self._network_consent_requested = True

    def _maybe_overwrite_then(
        self,
        path: str,
        action: Callable[[], None],
        *,
        save_in_place_ok: bool = False,
        confirmed: bool = False,
        prompt: str | None = None,
    ) -> None:
        """Run ``action`` now, or — if ``path`` already exists — ask for overwrite confirmation
        first. This is the one confirmation on every OS: the native save dialogs are opened with
        ``force_overwrite`` (no prompt of their own, which they do not show the same way on every
        OS). ``confirmed`` skips it for a path the save dialog already confirmed (the XDG portal
        always asks). ``path`` is the file that is really written, with its extension
        (:func:`with_ending`). ``save_in_place_ok`` skips the prompt when the target is the
        currently-open project itself (a plain save is no loss); it is NOT set for
        New/Import/Export, which would replace that file with different content. ``prompt`` is what
        the question says below the name of the file, when its content is not lost. Requests queue so a second dialog resolving mid-confirmation never drops the first action."""
        target = Path(path)
        current = self._project_service.path
        same_as_open = (
            save_in_place_ok
            and current is not None
            and target.resolve() == current.resolve()
            # Another file at its place would be lost.
            and self._project_service.file_in_place
        )
        if target.exists() and not same_as_open and not confirmed:
            text = prompt or S.OVERWRITE_PROMPT.format(dir=str(target.parent))
            self._overwrite_queue.append((path, action, text))
        else:
            action()

    def _maybe_replace_project(
        self, path: str, action: Callable[[], None], *, save_in_place_ok: bool = False
    ) -> None:
        """:meth:`_maybe_overwrite_then` for an import, a new project and Save As, which keep the
        project in the file ``path`` as a backup."""
        self._maybe_overwrite_then(
            path,
            action,
            save_in_place_ok=save_in_place_ok,
            prompt=project_kept_prompt(Path(path)),
        )

    def _render_overwrite_modal(self) -> None:
        if closed_by_error(S.OVERWRITE_TITLE):
            del self._overwrite_queue[:1]
        if not self._overwrite_queue:
            return
        # Don't steal the stage from another modal — the action of a prior confirmation may have
        # opened one (e.g. Export opens the MyKnx sign prompt).
        if not keep_dialog_open(S.OVERWRITE_TITLE):
            return
        if not begin_dialog(S.OVERWRITE_TITLE, width=QUESTION_WIDTH):
            return
        path, action, text = self._overwrite_queue[0]
        target = Path(path)
        with heading():
            imgui.text_wrapped(S.OVERWRITE_HEADING.format(name=target.name))
        imgui.text_wrapped(text)
        clicked = dialog_buttons(S.BTN_OVERWRITE, S.BTN_CANCEL)
        replace, cancel = clicked == 0, clicked == 1
        if replace or cancel:
            # Pop and close before running the action: the action may open its own modal (e.g. the
            # export sign prompt), and a queued request re-opens this popup on the next frame.
            self._overwrite_queue.pop(0)
            imgui.close_current_popup()
            if replace:
                action()
        end_dialog()

    def _render_network_consent_modal(self) -> None:
        if self._network_consent is None:
            return
        title, text, button, action = self._network_consent
        title = f"{title}###network-consent"
        if self._network_consent_requested:
            imgui.open_popup(title)
            self._network_consent_requested = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(text)
        clicked = dialog_buttons(button, S.BTN_CANCEL)
        if clicked is not None:
            self._network_consent = None
            imgui.close_current_popup()
        if clicked == 0:
            action()
        elif clicked == 1:
            self._clear_import_prompt()  # harmless when opening (import fields are None)
        end_dialog()

    def _render_new_project_modal(self) -> None:
        if self._new_project_requested:
            imgui.open_popup(S.NEW_PROJECT_TITLE)
            self._new_project_requested = False
        if not begin_dialog(S.NEW_PROJECT_TITLE, width=420.0):
            return
        styles = (
            (GroupAddressStyle.FREE, S.NEW_PROJECT_STYLE_FREE),
            (GroupAddressStyle.TWO_LEVEL, S.NEW_PROJECT_STYLE_TWO_LEVEL),
            (GroupAddressStyle.THREE_LEVEL, S.NEW_PROJECT_STYLE_THREE_LEVEL),
        )
        imgui.text_disabled(S.NEW_PROJECT_NAME_LABEL)
        imgui.set_next_item_width(-1)
        name_focus.focus_name_when_appearing()
        _, self._new_project_name = limited_input(
            "##new_project_name", self._new_project_name, MAX_PROJECT_NAME
        )
        name_focus.select_name()
        imgui.spacing()
        imgui.text_disabled(S.NEW_PROJECT_STYLE_LABEL)
        imgui.set_next_item_width(-1)
        current = next(
            label for style, label in styles if style is self._new_project_style
        )
        if begin_combo("##new_project_style", current):
            for style, label in styles:
                if combo_entry(label, style is self._new_project_style):
                    self._new_project_style = style
            end_combo()
        clicked = dialog_buttons(S.NEW_PROJECT_CREATE, S.BTN_CANCEL)
        if clicked == 0:
            imgui.close_current_popup()
            self._open_new_project_save_dialog()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _do_new_project(self, path: str) -> None:
        def create() -> None:
            name = self._new_project_name.strip() or None
            try:
                ProjectFiles(self._project_service, self._add_recent).new(
                    Path(path), self._new_project_style, name
                )
            except (
                OSError,
                sqlite3.Error,
                SQLAlchemyError,
                ProjectStorageError,
            ) as e:
                # The project open before is open again.
                text = S.NEW_PROJECT_FAILED.format(path=path, error=str(e))
                self._log.error(
                    "project not created", path=path, error=str(e), told=text
                )
                self._toasts.add(text, "error", 15.0)
                return
            self._log.info("project created", path=path)
            file_dialogs.saved(path, copy=self._project_service.copy_to)

        # A network location asks for consent (work on a local copy) before it is created.
        # Not on the UI thread: a project it replaces is saved as a backup first.
        self._maybe_consent_then(
            path,
            lambda: self._run_short(S.PROGRESS_CREATE_PROJECT, create),
            self._open_new_project_save_dialog,
        )

    def _do_save_as(self, path: str, session: int) -> None:
        """Save the project of ``session`` to ``path``, not one opened since the file was asked
        for."""
        service = self._project_service
        # An import or open in the background may switch the project while this waits for the
        # lock: only the project that is saved here is removed from its old place.
        with service.switching_project():
            if service.download_generation != session:
                self._refuse_save_as(path)
                return
            untitled = service.path if service.is_untitled else None
            try:
                saved = service.save_as(Path(path))
            except (OSError, sqlite3.Error, ProjectStorageError) as e:
                # The project is still open.
                text = S.SAVE_AS_FAILED.format(path=path, error=str(e))
                self._log.error("save as failed", path=path, error=str(e), told=text)
                self._toasts.add(text, "error", 15.0)
                return
            if (
                saved is not None
                and untitled is not None
                and not same_file(str(untitled), str(saved))
            ):
                self._remove_untitled(untitled)
            if saved is not None:
                file_dialogs.saved(path, copy=service.copy_to)
        if saved is not None:
            self._add_recent(str(saved))
            self._flash_toast(S.SAVE_AS_OK.format(name=saved.name))

    def _refuse_save_as(self, path: str) -> None:
        text = S.SAVE_AS_OTHER_PROJECT.format(path=path)
        self._log.warning(
            "save as refused: another project is open", path=path, told=text
        )
        self._warn_toast(text)

    def _new_untitled_project(self) -> None:
        """Create a project the user has not named yet, so closing the Welcome screen never leaves
        the app project-less. It stays in the app's data folder and in Open Recent, however the
        app ends; Save As… moves it to a real, user-chosen location."""
        service = self._project_service
        path = service.new_untitled()
        self._add_recent(str(path))
        guid = service.ensure_guid()
        # With a local copy at work, the file itself does not tell what was changed: it stays.
        self._fresh_untitled = (
            None if service.mirroring_active else (path, _file_digest(path), guid)
        )
        self._toasts.add(
            S.UNTITLED_NOTICE.format(recent=S.MENU_OPEN_RECENT, save_as=S.MENU_SAVE_AS),
            "success",
            10.0,
        )
        self._log.info("untitled project created", path=str(path))

    def _drop_unchanged_untitled(self) -> None:
        """Once the untitled project made last is closed: remove it if nothing was ever written to
        it, so starts without any work leave no empty projects behind. Called every frame and at
        the exit. Not while an open or import runs: that closes a project before it opens one,
        maybe the same one again."""
        if self._fresh_untitled is None:
            return
        if self._bg_thread is not None or self._import_thread is not None:
            return
        lock = self._catalog_service.io_lock
        # Not waited for on the UI thread: the next frame tries again.
        if not lock.acquire(blocking=False):
            return
        try:
            path, content, guid = self._fresh_untitled
            current = self._project_service.path
            if current is not None and same_file(str(current), str(path)):
                return
            self._fresh_untitled = None
            with contextlib.suppress(OSError):
                # A recording of the Group Monitor belongs to the project, but is a file apart.
                recorded = persistence.load(persistence.group_file(guid, ""))
                if not recorded and _file_digest(path) == content:
                    self._remove_untitled(path)
        finally:
            lock.release()

    def _remove_untitled(self, path: Path) -> None:
        """Delete the file of an untitled project (empty, or saved elsewhere), unless another
        editor has it open."""
        if with_project(str(path), others()):
            return
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            self._log.warning(
                "untitled project not removed", path=str(path), error=str(e)
            )
            return
        self._remove_recent(str(path))
        self._log.info("untitled project removed", path=str(path))

    def _do_open_project(
        self,
        path: str,
        *,
        open_anyway: bool = False,
        password_file: str | None = None,
        password: str | None = None,
    ) -> None:
        """Open the project at ``path`` (or import it); an ``.xknx`` with the password in the
        first line of ``password_file`` (--password-file), else ``password``, instead of asking
        for it."""
        suffix = Path(path).suffix.lower()
        self._log.info(
            "routing open project",
            path=path,
            is_knxproj=suffix == ".knxproj",
            is_xml=suffix == ".xml",
            is_xknx=suffix == ".xknx",
        )
        # A .knxproj is a project archive, not an .xknx SQLite document. If one is picked here (a common
        # mix-up), route it through the importer instead of trying to open it as a database.
        if suffix == ".knxproj":
            self._log.info(
                "open project route selected", path=path, route="knxproj import"
            )
            self._prompt_import_dest(path)
            return

        # An ETS group-address export is a plain .xml holding only the GA tree. Detect it and route
        # it through its own importer (builds a new project whose GA tree mirrors the export).
        if suffix == ".csv":
            self._log.info(
                "open project route selected", path=path, route="ga csv import"
            )
            self._prompt_ga_export_dest(path)
            return
        if suffix == ".xml":
            is_ga_export = self._project_service.is_ga_export(Path(path))
            self._log.debug(
                "xml project classification", path=path, ga_export=is_ga_export
            )
            if is_ga_export:
                self._log.info(
                    "open project route selected", path=path, route="ga export import"
                )
                self._prompt_ga_export_dest(path)
                return

        self._log.info(
            "open project route selected",
            path=path,
            route="xknx open" if suffix == ".xknx" else "project open",
        )

        # A recent entry (or a startup default) may point at a file that was moved or deleted. Report
        # it clearly (in a dialog) and drop it from the recent list, instead of failing later on the
        # opaque SQLite "unable to open database file" error. can_open() also accepts a network home
        # whose file is missing but has a local mirror (crash recovery). A file that cannot be
        # accessed now, such as on a server that is off, stays in the recent list.
        asked, path = path, str(self._project_service.opened_file(Path(path)))
        if not self._project_service.can_open(Path(path)):
            error = self._project_service.access_error(Path(path))
            if error is None:
                self._log.error("project file no longer exists", path=path, shown=True)
                self._remove_recent(asked)
            else:
                self._log.error(
                    "project file cannot be accessed",
                    path=path,
                    error=str(error),
                    shown=True,
                )
            self._backups_plugin.offer_restore(path)
            return
        # Another editor has it open: ask first, as only one of the two can change it then.
        if not open_anyway:
            elsewhere = with_project(path, others())
            if elsewhere:
                self._elsewhere = (path, elsewhere, password_file, password)
                return

        if password_file is not None:
            try:
                password = read_password_file(password_file)
            except OSError as e:
                # Opened as without the file: a protected project asks for its password.
                self._log.error(
                    "cannot read the project password file",
                    path=password_file,
                    error=str(e),
                )
        self._open_xknx(path, device_progress(self), password, consented=False)

    def _open_xknx(
        self,
        path: str,
        report: Callable[[int, int, str], None],
        password: str | None = None,
        *,
        consented: bool | None = None,
        on_conflict: Choice | None = None,
        newer: Newer | None = None,
    ) -> None:
        """Open the ``.xknx`` at ``path`` behind the progress modal. A protected project asks for
        its password (also when ``password`` is wrong); one with KNX Secure data but no password
        asks to set one. A project on a network location asks for consent to work on a local
        copy first, unless ``consented`` (by default: when a password is given, as the password
        prompt is answered after that question), and, when both the file there and the local copy
        changed, which one to open, unless ``on_conflict`` says so. For a project that a newer
        version has written, it asks whether to open a copy, unless ``newer`` says so."""

        def worker() -> None:
            self._project_service.build_progress = report
            service = self._project_service
            try:
                with self._showing_product_import():
                    ProjectFiles(service, self._add_recent, self._prepare_views).open(
                        Path(path), password, on_conflict, newer
                    )
                if service.mirroring_active and not service.unwritable_notice(
                    Path(path)
                ):
                    self._mirror_notice = str(service.mirror_home)
                self._read_only_notice = self._project_service.read_only_notice
                self._require_password_if_secure()
            except ProjectPasswordRequired:
                self._request_open_password(path, None, on_conflict, newer)
            except InvalidProjectPassword:
                self._request_open_password(
                    path, S.IMPORT_PASSWORD_WRONG, on_conflict, newer
                )
            except LocalCopyConflict as e:
                self._copy_conflict = (e, open_version)
            except NewerProject as e:
                self._newer_project = (e, open_newer)
            except ProjectStorageError as e:
                # The file lives somewhere SQLite can't operate (network share, read-only dir).
                self._log.error("Cannot open the project here", path=path, error=str(e))
            except OpenFailed as e:
                self._log.error(
                    "could not open project", path=path, error=str(e), shown=True
                )
                self._backups_plugin.offer_restore(path, e.closed)
            finally:
                self._project_service.build_progress = None

        def open_version(choice: Choice) -> None:
            self._open_xknx(path, report, password, consented=True, on_conflict=choice)

        def open_newer(choice: Newer) -> None:
            self._open_xknx(
                path,
                report,
                password,
                consented=True,
                on_conflict=on_conflict,
                newer=choice,
            )

        # Open on a worker thread behind the spinner: building a large project's device view is slow.
        # A network location asks for consent first (work on a local copy), then runs the worker.
        if consented if consented is not None else password is not None:
            self._after_open_edit(
                lambda: self._run_bg(S.PROGRESS_OPEN_PROJECT, worker, ask_on_exit=False)
            )
            return
        self._maybe_consent_then(
            path,
            lambda: self._run_bg(S.PROGRESS_OPEN_PROJECT, worker, ask_on_exit=False),
        )

    def _render_copy_conflict_modal(self) -> None:
        """Ask which version of a project to open when the file on the network drive and the
        local copy both changed."""
        title = f"{S.COPY_CONFLICT_TITLE}###copy-conflict"
        if closed_by_error(title):
            self._copy_conflict = None
        # Opened once the open's worker (and its progress modal) is gone.
        if (
            self._copy_conflict is not None
            and self._bg_thread is None
            and not _any_popup_open()
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        if self._copy_conflict is None:
            imgui.close_current_popup()
            end_dialog()
            return
        conflict, open_version = self._copy_conflict
        network, local = (
            MISSING if moment is None else date_time_text(moment)
            for moment in (conflict.network_changed, conflict.local_changed)
        )
        imgui.text_wrapped(
            S.COPY_CONFLICT_TEXT.format(
                name=conflict.home.name, network=network, local=local
            )
        )
        clicked = dialog_buttons(
            S.COPY_CONFLICT_USE_LOCAL, S.COPY_CONFLICT_USE_NETWORK, S.BTN_CANCEL
        )
        if clicked is not None:
            self._copy_conflict = None
            imgui.close_current_popup()
        if clicked in (0, 1):
            open_version("local" if clicked == 0 else "network")
        end_dialog()

    def _render_newer_project_modal(self) -> None:
        """Ask whether to open a copy of a project that a newer version of the editor has
        written."""
        title = f"{S.NEWER_PROJECT_TITLE}###newer-project"
        if closed_by_error(title):
            self._newer_project = None
        # Opened once the open's worker (and its progress modal) is gone.
        if (
            self._newer_project is not None
            and self._bg_thread is None
            and not _any_popup_open()
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if self._newer_project is None:
            imgui.close_current_popup()
            end_dialog()
            return
        project, open_newer = self._newer_project
        imgui.text_wrapped(
            S.NEWER_PROJECT_TEXT.format(
                name=project.path.name, copy=S.NEWER_PROJECT_COPY
            )
        )
        clicked = dialog_buttons(
            S.NEWER_PROJECT_COPY, S.PROJECT_OPEN_ANYWAY, S.BTN_CANCEL
        )
        if clicked is not None:
            self._newer_project = None
            imgui.close_current_popup()
        if clicked in (0, 1):
            open_newer("copy" if clicked == 0 else "anyway")
        end_dialog()

    def _request_open_password(
        self,
        path: str,
        error: str | None,
        on_conflict: Choice | None = None,
        newer: Newer | None = None,
    ) -> None:
        # Worker thread: only flags; the modal opens on the UI thread.
        self._open_password_conflict = on_conflict
        self._open_password_newer = newer
        self._open_password_path = path
        self._open_password = ""
        self._open_password_error = error
        self._open_password_requested = True

    def _render_open_password_modal(self) -> None:
        title = f"{S.IMPORT_PASSWORD_TITLE}###open-password"
        # Opened once the open's worker (and its progress modal) is gone.
        if self._open_password_requested and self._bg_thread is None:
            imgui.open_popup(title)
            self._open_password_requested = False
        if not begin_dialog(title, width=420.0):
            return
        imgui.text_wrapped(S.OPEN_PASSWORD_PROMPT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._open_password = imgui.input_text(
            "##open-password",
            self._open_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._open_password_error:
            imgui.text_colored(status_color("error"), self._open_password_error)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        path = self._open_password_path
        if (clicked == 0 or submitted) and path is not None and self._open_password:
            imgui.close_current_popup()
            password, self._open_password = self._open_password, ""

            self._open_xknx(
                path,
                device_progress(self),
                password,
                on_conflict=self._open_password_conflict,
                newer=self._open_password_newer,
            )
        elif clicked == 1:
            self._open_password_path = None
            self._open_password = ""
            imgui.close_current_popup()
        end_dialog()

    def _require_password_if_secure(self) -> None:
        """Ask for a password when the open project holds KNX Secure data without one (from an
        earlier version); without it the project is closed again."""
        # Worker thread: the lock keeps the project that is asked about open.
        with self._catalog_service.io_lock:
            if not self._project_service.needs_password_setup():
                return
            session = self._project_service.download_generation

        def protect(password: str) -> None:
            def work() -> None:
                self._protect_project(password, session)

            self._run_bg(S.PROGRESS_PROTECT_PROJECT, work)

        def give_up() -> None:
            self._log.warning(
                "project closed: a project with KNX Secure data needs a password"
            )
            ProjectFiles(self._project_service).close()

        self._request_new_password(protect, give_up, session=session)

    def _protect_project(self, password: str, session: int) -> bool:
        """Set the password of the project of ``session``. ``False`` when it is not open any
        more."""
        with self._catalog_service.io_lock:
            if self._project_service.download_generation != session:
                self._log.warning("password not set: another project is open")
                return False
            self._project_service.set_project_password(password)
            return True

    def _request_new_password(
        self,
        action: Callable[[str], None],
        cancel: Callable[[], None],
        prompt: str | None = None,
        *,
        session: int | None = None,
    ) -> None:
        """Ask for a new password: ``action`` gets it, ``cancel`` runs when the user declines.
        With ``session``, it is for that project session: once another one is open, the dialog
        closes and neither runs."""
        # First: this can run on a worker, while a frame looks at the session.
        self._new_password_session = session
        self._new_password_action = action
        self._new_password_cancel = cancel
        self._new_password_prompt = prompt
        self._new_password_form.reset()
        self._new_password_requested = True

    def _ask_project_password(
        self, prompt: str, then: Callable[[], None], cancel: Callable[[], None]
    ) -> None:
        """Ask for a new password of the open project (see ``PluginAPI``): it is set behind the
        progress modal, then ``then`` runs on the UI thread."""
        session = self._project_service.download_generation

        def protect(password: str) -> None:
            def work() -> None:
                if self._protect_project(password, session):
                    self._after_bg(then)

            self._run_bg(S.PROGRESS_PROTECT_PROJECT, work)

        self._request_new_password(protect, cancel, prompt, session=session)

    def _render_new_password_modal(self) -> None:
        title = f"{S.IMPORT_PASSWORD_TITLE}###new-password"
        session = self._new_password_session
        if session not in (None, self._project_service.download_generation):
            # Another project is open: the password was for the one before.
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            self._new_password_requested = False
            self._new_password_form.reset()
        # Opened once the worker that asked for it (and its progress modal) is gone.
        if (
            self._new_password_requested
            and self._bg_thread is None
            and self._import_thread is None
        ):
            imgui.open_popup(title)
            self._new_password_requested = False
        if not begin_dialog(title, width=460.0):
            return
        if self._new_password_action is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(self._new_password_prompt or S.NEW_PASSWORD_PROMPT)
        imgui.spacing()
        form = self._new_password_form
        submitted = form.render(
            S.PASSWORD_LABEL, S.PASSWORD_REPEAT_LABEL, S.PASSWORD_MISMATCH
        )
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL, enabled=[form.valid, True])
        if clicked == 0 or (submitted and form.valid):
            action, password = self._new_password_action, form.password
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            form.reset()
            imgui.close_current_popup()
            if action is not None:
                action(password)
        elif clicked == 1:
            cancel = self._new_password_cancel
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            form.reset()
            imgui.close_current_popup()
            if cancel is not None:
                cancel()
        end_dialog()

    def _undo(self) -> None:
        self._after_tasks(self._project_service.undo)

    def _redo(self) -> None:
        self._after_tasks(self._project_service.redo)

    def _after_tasks(self, step: "Callable[[], object]") -> None:
        """Run ``step`` of the history after the tasks that run or wait, in the order the user
        asked for them. In the middle of a paste on the worker it would write to the project from
        two threads, and take back a part of the paste."""
        session = self._project_service.download_generation

        def run() -> None:
            # Not in a project opened meanwhile.
            if self._project_service.download_generation == session:
                step()

        if self._short_tasks:
            self._short_tasks.append((self._short_tasks[-1][0], run))
        elif (
            self._bg_thread is not None
            or self._import_thread is not None
            or self._bg_followups
        ):
            self._after_bg(run)
        else:
            step()

    def _can_undo(self) -> bool:
        return self._project_service.is_open and self._project_service.can_undo()

    def _can_redo(self) -> bool:
        return self._project_service.is_open and self._project_service.can_redo()

    def _show_not_saved(self, error: ProjectWriteError) -> None:
        """Say why a change was not written to the project file, in a toast that stays long enough
        to read what helps. Not again while it shows: the same edit may be tried in every
        frame. When the file cannot be reached at all, whatever is drawn fails: told again only
        after the user has done something else."""
        text = str(error)
        shown = any(toast.text == text for toast in self._toasts.items)
        unreachable = isinstance(error, ProjectUnreachableError)
        if unreachable:
            told = self._unreachable_told
            self._unreachable_told = (text, imgui.get_time())
            if not shown and told is not None and told[0] == text:
                shown = _last_input() <= told[1]
        if shown:
            return
        self._log.error(
            "project file not reachable" if unreachable else "change not saved",
            error=text,
            cause=str(error.__cause__),
            told=text,
        )
        self._toasts.add(text, "error", 15.0)
