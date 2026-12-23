import os
import shutil
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from imgui_bundle import hello_imgui, imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import __version__, file_dialogs, host, web
from editor_gui.app._declared import Declared
from editor_gui.instances import (
    BROWSER,
    DESKTOP,
    Instance,
    Registry,
    allow_foreground,
    request,
    same_file,
)
from editor_gui.os_open import open_url
from editor_gui.plugins.project.program_queue import operations_pending
from editor_gui.plugins.project.ui.program_queue import operation_status
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.ports import PortInUseError
from editor_gui.settings import load_settings
from editor_gui.strings import S
from editor_gui.update_check import UpdateCheckError, UpdateInfo, fetch_update
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.icon_button import text_with_copy_button
from editor_gui.window_title import bring_to_front, wake

_LINUX_FILE_DIALOG_HELPERS = ("zenity", "kdialog", "matedialog", "qarma")


def _find_linux_file_dialog_helper(path: str | None = None) -> str | None:
    """Return the first portable-file-dialog helper available on ``path``."""
    return next(
        (
            helper
            for helper in _LINUX_FILE_DIALOG_HELPERS
            if shutil.which(helper, path=path)
        ),
        None,
    )


def _any_popup_open() -> bool:
    """Whether a popup or dialog is open now."""
    return imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)


# The part of the exit question's title that stays the same in every language.
_EXIT_QUESTION = "###exit-pending"


def _in_topmost_dialog(but: str) -> bool:
    """Whether a dialog opened now goes on top of all others: in the topmost open one, or outside
    any while none is open (not in one that closes in this frame). Never while the dialog whose
    title ends with ``but`` is open."""
    context = imgui.get_current_context()
    top = imgui.internal.get_top_most_popup_modal()
    # The bindings type it as non-optional, but it is None without a modal dialog.
    if top is None:  # pyright: ignore[reportUnnecessaryComparison]
        return len(context.begin_popup_stack) == 0
    return (
        not top.name.endswith(but)
        and imgui.internal.get_current_window().id_ == top.id_
    )


def writes_note(running: list[Instance], blocked_here: bool) -> str | None:
    """What the dialog at a start while ``running`` editors run says about bus writes: that this
    one writes to the bus (``blocked_here`` False) while one of them blocks them, as a start from
    the Start menu has no --no-bus-writes; else nothing."""
    if blocked_here or not any(other.bus_writes_blocked for other in running):
        return None
    return S.EDITOR_WRITES_NOT_BLOCKED


# The password of the project given on the command line, without --password-file.
PROJECT_PASSWORD_ENV = "XKNX_PROJECT_PASSWORD"


def _linux_display_env() -> dict[str, str]:
    """Snapshot the display/sandbox variables that decide whether a file-dialog helper can show a
    window. A helper present on PATH but unable to reach a display server returns no selection, which
    looks like 'nothing happens'; logging this on an empty result pins the cause without a repro."""
    return {
        "helper": _find_linux_file_dialog_helper() or "none",
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "display": os.environ.get("DISPLAY", ""),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "flatpak": os.environ.get("FLATPAK_ID", ""),
        "snap": os.environ.get("SNAP", ""),
        "appimage": os.environ.get("APPIMAGE", ""),
    }


class LifecycleMixin(Declared):
    def _start_session(self) -> None:
        """What a start does besides showing the app: connect, restart the MCP server, and open the
        project given on the command line."""
        # Discover KNX gateways at startup and auto-connect to the last-used (or first) one,
        # unless Connect at Startup is off or --no-connect was given.
        self._connection_plugin.skip_startup_connect = self.no_connect
        self._connection_plugin.autostart()
        # The MCP server set up by the program that started the editor, else the one that was
        # running at the last exit.
        if host.current().mcp_managed or load_settings("mcp").get("running"):
            self._start_mcp(save=False)
        self._session_started = True
        startup = self.startup_file or self._last_project_to_reopen()
        if startup is not None:
            self._do_open_project(
                startup,
                password_file=self.startup_password_file,
                password=os.environ.get(PROJECT_PASSWORD_ENV) or None,
            )

    def open_files(self, files: list[str]) -> None:
        """The Finder opens ``files`` with this app (see mac_open.py): the first one, as one project
        is open at a time. Until the session starts it is the project given at the start, later it
        is opened like another editor's request, once nothing else is in progress."""
        if not files:
            return
        if self._session_started:
            self._finder_file, self._finder_file_waits = files[0], 2
        else:
            self.startup_file = files[0]

    def _finder_file_can_open(self) -> bool:
        """Whether no task runs, no dialog waits for the user and no other editor's request is left:
        another project would take the dialog's place, or be the one saved or exported by its
        answer. Nor in the two frames before: a closed file dialog is taken in the next frame, and
        what is asked then (a password, to overwrite a file) is a popup only at its end."""
        if (
            self._bg_thread is not None
            or self._import_thread is not None
            or self._editor_requests
            or _any_popup_open()
            or file_dialogs.any_open()
        ):
            self._finder_file_waits = 2
            return False
        self._finder_file_waits -= 1
        return self._finder_file_waits < 0

    # --- other running editors (instances.py) -----------------------------

    def _register_editor(self) -> None:
        """Make this editor known to others started later, and answer their requests."""
        hub = web.active_hub

        def received(command: dict[str, Any]) -> None:
            # On the registry's thread: queue it and wake the idle render loop.
            self._editor_requests.append(command)
            if hub is not None:
                hub.wake.set()
            else:
                wake()

        mode = BROWSER if hub is not None else DESKTOP
        try:
            self._registry = Registry(
                mode,
                web.page_url,
                received,
                bus_writes_blocked=self._connection_service.writes_blocked,
            )
        except OSError as e:
            self._log.warning("not registered for other editors", error=str(e))

    def _handle_editor_requests(self) -> None:
        """Another editor asked this one to come to the front, and maybe to open a project."""
        if self._registry is not None:
            path = self._project_service.path
            self._registry.set_project(str(path) if path is not None else "")
        if self._finder_file is not None and self._finder_file_can_open():
            self._editor_requests.append({"cmd": "activate", "file": self._finder_file})
            self._finder_file = None
        while self._editor_requests:
            command = self._editor_requests[0]
            file = command.get("file")
            if isinstance(file, str) and file:
                current = self._project_service.path
                if current is None or not same_file(str(current), file):
                    if self._bg_thread is not None or self._import_thread is not None:
                        return  # opened once the running task is done
                    # The file with the password, not the password, comes with the request.
                    password_file = command.get("password_file")
                    self._do_open_project(
                        file,
                        password_file=password_file
                        if isinstance(password_file, str) and password_file
                        else None,
                    )
            self._editor_requests.popleft()
            if web.active_hub is None:
                bring_to_front()

    def _switch_to(
        self, other: Instance, file: str | None, password_file: str | None = None
    ) -> bool:
        """Bring ``other`` to the front (or its browser UI), opening ``file`` there (with the
        password in ``password_file``); whether it answered."""
        allow_foreground(other.pid)
        command: dict[str, Any] = {"cmd": "activate"}
        if file:
            command["file"] = file
            if password_file:
                command["password_file"] = password_file
        if request(other, command) is None:
            self._flash_toast(S.EDITOR_GONE)
            return False
        if other.mode == BROWSER:
            if web.active_hub is not None:
                web.active_hub.go_to(other.url)
            else:
                open_url(other.url)
        return True

    def _editor_label(self, other: Instance) -> str:
        kind = (
            S.EDITOR_BROWSER.format(url=other.url)
            if other.mode == BROWSER
            else S.EDITOR_WINDOW
        )
        project = Path(other.project).name if other.project else S.EDITOR_NO_PROJECT
        entry = (
            S.EDITOR_ENTRY_WRITES_BLOCKED
            if other.bus_writes_blocked
            else S.EDITOR_ENTRY
        )
        return entry.format(kind=kind, project=project)

    def _render_running_editors_modal(self) -> None:
        """At a start while other editors run: switch to one of them, or start this one too."""
        title = f"{S.EDITOR_RUNNING_TITLE}###editor-running"
        # Opened (again) while no other dialog is open: one opened meanwhile would replace it.
        if self.running_editors and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        imgui.text_wrapped(S.EDITOR_RUNNING_TEXT)
        imgui.spacing()
        switched = self._render_editor_rows(
            self.running_editors, self.startup_file, self.startup_password_file
        )
        note = writes_note(
            self.running_editors, self._connection_service.writes_blocked()
        )
        if note is not None:
            imgui.spacing()
            imgui.text_wrapped(note)
        imgui.spacing()
        clicked = dialog_buttons(S.EDITOR_START_ANOTHER, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self.running_editors = []
            hello_imgui.get_runner_params().app_shall_exit = True
        elif clicked == 0:
            imgui.close_current_popup()
            self.running_editors = []
            self._start_session()
        end_dialog()

    def _render_editor_rows(
        self,
        editors: list[Instance],
        file: str | None,
        password_file: str | None = None,
    ) -> bool:
        """One row per editor with its "Switch to It" button; whether one was switched to. On a
        narrow screen (a phone) the label wraps and the button goes below it."""
        switched = False
        style = imgui.get_style()
        button = imgui.calc_text_size(S.EDITOR_SWITCH).x + 2 * style.frame_padding.x
        indent = imgui.get_tree_node_to_label_spacing()
        for index, other in enumerate(editors):
            imgui.push_id(f"editor-{index}")
            label = self._editor_label(other)
            one_line = (
                indent + imgui.calc_text_size(label).x + style.item_spacing.x + button
                <= imgui.get_content_region_avail().x
            )
            imgui.align_text_to_frame_padding()
            if one_line:
                imgui.bullet_text(label)
                imgui.same_line()
            else:
                imgui.bullet()
                imgui.text_wrapped(label)
                imgui.indent(indent)
            clicked = imgui.button(S.EDITOR_SWITCH)
            if not one_line:
                imgui.unindent(indent)
            if clicked and self._switch_to(other, file, password_file):
                switched = True
            imgui.pop_id()
        return switched

    def _render_project_elsewhere_modal(self) -> None:
        """Before opening a project another editor has open: switch there, or open it anyway."""
        title = f"{S.PROJECT_ELSEWHERE_TITLE}###project-elsewhere"
        if self._elsewhere is not None and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        if self._elsewhere is None:
            imgui.close_current_popup()
            end_dialog()
            return
        path, editors, password_file, password = self._elsewhere
        imgui.text_wrapped(S.PROJECT_ELSEWHERE_TEXT.format(name=Path(path).name))
        imgui.spacing()
        switched = self._render_editor_rows(editors, None)
        imgui.spacing()
        clicked = dialog_buttons(S.PROJECT_OPEN_ANYWAY, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self._elsewhere = None
        elif clicked == 0:
            imgui.close_current_popup()
            self._elsewhere = None
            self._do_open_project(
                path,
                open_anyway=True,
                password_file=password_file,
                password=password,
            )
        end_dialog()

    def _start_update_check(self, *, manual: bool) -> None:
        if manual:
            # A dialog shows the check running and then its result (or the update found).
            self._update_check_state = "checking"
            self._update_check_open_requested = True
        if self._update_thread is not None and self._update_thread.is_alive():
            self._update_manual = self._update_manual or manual
            return
        self._update_manual = manual

        def worker() -> None:
            error = ""
            try:
                info = fetch_update(__version__)
            except UpdateCheckError as e:
                info, error = None, str(e)
            # Marshal the result back onto the UI thread (touches settings + popups).
            self._ui_executor.submit(lambda: self._on_update_result(info, error))

        self._update_thread = threading.Thread(
            target=worker, daemon=True, name="update-check"
        )
        self._update_thread.start()

    def _on_update_result(self, info: UpdateInfo | None, error: str = "") -> None:
        self._update_thread = None
        manual, self._update_manual = self._update_manual, False
        # A user-triggered check ignores a previously skipped version and tells when up to date or
        # when the check failed; the startup check stays silent then.
        if info is not None and (
            manual or info.version != self._skipped_update_version()
        ):
            self._update_check_state = None
            self._update_info = info
            self._update_prompt_requested = True
        elif manual and error:
            self._log.warning("update check failed", error=error)
            self._update_check_state = "failed"
            self._update_check_error = error
        elif manual:
            self._update_check_state = "current"

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        # The browser view draws its own file dialogs; only a desktop on Linux needs a helper.
        if sys.platform != "linux" or web.active_hub is not None:
            return True
        if self._file_dialogs_available is None:
            helper = _find_linux_file_dialog_helper()
            self._file_dialog_missing = []
            packages: list[str] = []
            if helper is None:
                self._file_dialog_missing.append(
                    "zenity / kdialog / matedialog / qarma"
                )
                packages.append("zenity")
            if shutil.which("which") is None:
                self._file_dialog_missing.append("which")
                packages.append("gnu-which")
            self._file_dialogs_available = not self._file_dialog_missing
            self._file_dialog_install_command = "sudo apt install " + " ".join(packages)
            if not self._file_dialogs_available:
                self._log.error(
                    "file dialog unavailable",
                    missing=", ".join(self._file_dialog_missing),
                    error="Install the missing programs, then restart the app.",
                )
            else:
                self._log.debug("file dialog helper found", helper=helper)
        if not self._file_dialogs_available and show_error:
            self._file_dialog_error_requested = True
        return self._file_dialogs_available

    def _render_file_dialog_error_modal(self) -> None:
        title = f"{S.FILE_DIALOG_UNAVAILABLE_TITLE}###file-dialog-unavailable"
        if self._file_dialog_error_requested and not _any_popup_open():
            imgui.open_popup(title)
            self._file_dialog_error_requested = False
        if not begin_dialog(title, width=560.0):
            return
        # The command ends the text: on its own line, with the copy button right of it.
        imgui.text_wrapped(
            S.FILE_DIALOG_UNAVAILABLE_TEXT.format(
                programs=", ".join(self._file_dialog_missing), command=""
            ).rstrip()
        )
        if text_with_copy_button(
            "file_dialog_command", self._file_dialog_install_command, disabled=False
        ):
            self._flash_toast(S.COPIED)
        if dialog_buttons(S.BTN_CLOSE) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _exit(self) -> None:
        """File > Exit (on the desktop only): the window closes."""
        if self.confirm_exit():
            hello_imgui.get_runner_params().app_shall_exit = True

    def _operations_pending(self) -> bool:
        return operations_pending(
            self._operations.program_queue, self._connection_service
        )

    def confirm_exit(self) -> bool:
        """Whether the app may exit now; while bus operations run or wait, the user is asked
        first. Also hello_imgui's callback for a closed window and Cmd+Q, called outside a frame:
        no imgui here, the question opens in the next frame."""
        if not self._operations_pending():
            return True
        self._exit_requested = True
        # Asked from the Dock or the taskbar, the window may be minimized.
        bring_to_front()
        return False

    def render_exit_modal(self) -> None:
        """The question before an exit that would cut bus operations off, until it is answered or
        the last operation has ended. Called after the app's windows and at the end of every
        dialog (``dialog.nested_content``): it opens inside the topmost one, which stays open
        below it."""
        title = f"{S.EXIT_PENDING_TITLE}{_EXIT_QUESTION}"
        pending = self._operations_pending()
        self._exit_requested = self._exit_requested and pending
        if self._exit_requested and _in_topmost_dialog(_EXIT_QUESTION):
            imgui.open_popup(title)
        if not begin_dialog(title, width=480.0):
            return
        imgui.text_wrapped(S.EXIT_PENDING_TEXT)
        imgui.spacing()
        imgui.text_wrapped(
            operation_status(self._operations.program_queue, self._connection_service)
        )
        clicked = dialog_buttons(S.EXIT_ANYWAY, S.EXIT_KEEP_WORKING)
        if imgui.is_window_appearing():
            # The Enter that chose File > Exit in this frame does not answer the question.
            clicked = None
        if clicked == 0:
            hello_imgui.get_runner_params().app_shall_exit = True
        if clicked is not None or not pending:
            self._exit_requested = False
            imgui.close_current_popup()
        end_dialog()

    def _run_bg(
        self,
        text: str,
        fn: "Callable[[], None]",
        *,
        cancel: threading.Event | None = None,
    ) -> None:
        """Run ``fn`` on a worker thread behind the progress modal. ``fn`` must hold the shared IO
        lock while it writes so per-frame UI reads bail (see ProjectService/CatalogService). With
        ``cancel``, the modal offers Cancel, which sets it."""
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
                self._log.error(
                    "background task failed", error=f"{type(e).__name__}: {e}"
                )

        self._bg_thread = threading.Thread(
            target=worker, daemon=True, name="background-task"
        )
        self._bg_thread.start()
        self._log.debug(
            "background task dispatched", task=text, thread=self._bg_thread.name
        )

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

    def _poll_dialogs(self) -> None:
        self._poll_import()
        self._poll_bg()

        if self._open_file_dialog is not None and self._open_file_dialog.ready():
            result = self._open_file_dialog.result()
            self._open_file_dialog = None
            if result:
                self._load_product(result[0])

        if self._url_folder_dialog is not None and self._url_folder_dialog.ready():
            folder = self._url_folder_dialog.result()
            self._url_folder_dialog = None
            if folder:
                self._start_folder_import(folder)

        if self._url_files_dialog is not None and self._url_files_dialog.ready():
            paths = self._url_files_dialog.result()
            self._url_files_dialog = None
            if paths:
                self._start_files_import(paths)

        if self._save_project_dialog is not None and self._save_project_dialog.ready():
            result = self._save_project_dialog.result()
            self._save_project_dialog = None
            if result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result: self._do_new_project(r),
                    default_suffix=".xknx",
                )

        if self._save_as_dialog is not None and self._save_as_dialog.ready():
            result = self._save_as_dialog.result()
            self._save_as_dialog = None
            session = self._save_as_session
            if result and self._project_service.download_generation != session:
                # Not asked first whether to replace a file.
                self._refuse_save_as(result)
            elif result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._do_save_as(r, s),
                    save_in_place_ok=True,
                    default_suffix=".xknx",
                )

        if self._open_project_dialog is not None and self._open_project_dialog.ready():
            self._log.debug("project file dialog ready")
            result = self._open_project_dialog.result()
            self._log.info(
                "project file dialog result", result=result[0] if result else ""
            )
            self._open_project_dialog = None
            if result:
                self._do_open_project(result[0])
            elif sys.platform == "linux":
                # Empty result on Linux usually means the helper could not display a window (no
                # display server reachable), not a user cancel. Record the environment so the cause
                # is visible in the log.
                self._log.warning(
                    "file dialog returned no selection", **_linux_display_env()
                )

        if (
            self._export_knxproj_dialog is not None
            and self._export_knxproj_dialog.ready()
        ):
            dialog = self._export_knxproj_dialog
            result = dialog.result()
            self._export_knxproj_dialog = None
            session = self._export_knxproj_session
            other = self._project_service.download_generation != session
            if isinstance(dialog, PortalSaveDialog) and dialog.error:
                # The portal dialog never opened. Fall back to the helper dialog; the
                # format combo in the next window still chooses ETS 5 or ETS 6.
                self._log.warning("portal save dialog failed", error=dialog.error)
                if other:
                    self._refuse_export(self._export_knxproj_default)
                    return
                self._export_knxproj_dialog = file_dialogs.save_file(
                    S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
                    self._export_knxproj_default,
                    [
                        S.FILE_DIALOG_KNXPROJ_FILTER,
                        "*.knxproj",
                        S.FILE_DIALOG_ALL_FILES,
                        "*",
                    ],
                    pfd.opt.force_overwrite,
                )
                return
            if isinstance(dialog, PortalSaveDialog):
                schemas = {
                    S.FILE_DIALOG_ETS6_FILTER: "23",
                    S.FILE_DIALOG_ETS5_FILTER: "20",
                }
                chosen = schemas.get(dialog.selected_filter)
                if chosen is not None:
                    self._set_export_schema(chosen)
            if result and other:
                # Not asked first whether to replace a file.
                self._refuse_export(result)
            elif result:
                # Ask about MyKnx certificate signing before running the export.
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._begin_export_sign_prompt(r, s),
                    confirmed=isinstance(dialog, PortalSaveDialog),
                )

        if (
            self._export_ga_export_dialog is not None
            and self._export_ga_export_dialog.ready()
        ):
            result = self._export_ga_export_dialog.result()
            self._export_ga_export_dialog = None
            session = self._export_ga_export_session
            if result and self._project_service.download_generation != session:
                self._refuse_export(result)
            elif result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._do_export_ga_export(r, s),
                    default_suffix=".csv"
                    if self._ga_export_options.get("format") == "csv"
                    else ".xml",
                )

        if self._projectstore_dialog is not None and self._projectstore_dialog.ready():
            folder = self._projectstore_dialog.result()
            self._projectstore_dialog = None
            if folder:
                self._resolve_installer_guid_then_export(
                    Path(folder), self._projectstore_session
                )

        if (
            self._installer_guid_dialog is not None
            and self._installer_guid_dialog.ready()
        ):
            picked = self._installer_guid_dialog.result()
            self._installer_guid_dialog = None
            pending_store = self._pending_store
            self._pending_store = None
            if picked and pending_store is not None:
                try:
                    guid = Path(picked[0]).read_text(encoding="utf-8-sig").strip()
                except OSError as e:
                    self._log.error("could not read installer.guid", error=str(e))
                    guid = ""
                if guid:
                    store, session = pending_store
                    self._prepare_projectstore_export(store, guid, session)

        if (
            self._import_knxproj_save_dialog is not None
            and self._import_knxproj_save_dialog.ready()
        ):
            self._log.debug("knxproj import destination dialog ready")
            result = self._import_knxproj_save_dialog.result()
            self._log.info(
                "knxproj import destination dialog result", result=result or ""
            )
            self._import_knxproj_save_dialog = None
            source = self._import_knxproj_source
            self._import_knxproj_source = None
            if result and source is not None:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=source: self._do_import_knxproj(s, r),
                    default_suffix=".xknx",
                )

        if (
            self._import_ga_export_save_dialog is not None
            and self._import_ga_export_save_dialog.ready()
        ):
            result = self._import_ga_export_save_dialog.result()
            self._import_ga_export_save_dialog = None
            source = self._import_ga_export_source
            self._import_ga_export_source = None
            if result and source is not None:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=source: self._do_import_ga_export(s, r),
                    default_suffix=".xknx",
                )

    def _poll_background(self) -> None:
        """What other threads handed over, and the background work that is due, every frame."""
        self._ui_executor.drain()
        if self._master_loader is not None:
            self._master_loader.poll()
        self._home_assistant_plugin.poll()

    def _tick_runtime(self) -> None:
        # A recovery can finish behind another tab. Apply its results and release the
        # bus before the programming queue tries to start the next operation.
        self._recover_plugin.service.poll()
        self._operations.tick()
        self._keep_awake.hold(self._operations_pending())

    def _start_mcp(self, *, save: bool = True) -> None:
        """Start the MCP server; when it cannot start, say why (a toast, and beside the status)."""
        self._mcp_error = None
        try:
            self._mcp_plugin.start(
                self._mcp_host, int(self._mcp_port or "8765"), self._mcp_token
            )
        except PortInUseError as e:
            self._mcp_error = S.MCP_PORT_IN_USE.format(port=e.port)
        except Exception as e:
            self._log.error("MCP server start failed", error=f"{type(e).__name__}: {e}")
            self._mcp_error = S.MCP_START_FAILED.format(error=str(e))
        if self._mcp_error is not None:
            self._flash_toast(self._mcp_error)
        elif save:
            self._save_mcp_settings(running=True)

    def _stop_mcp(self) -> None:
        self._mcp_plugin.stop()
        self._save_mcp_settings(running=False)
        self._log.info("MCP server stopped")
