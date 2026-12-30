import os
import shutil
import sys
from pathlib import Path

from editor_mcp.settings import should_autostart
from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs, host, web
from editor_gui.app._declared import Declared
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.server_errors import bind_error_text
from editor_gui.strings import S
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.icon_button import text_with_copy_button
from xknxeditor.app import exit_notes
from xknxeditor.app.error_text import error_text
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.ports import PortInUseError
from xknxeditor.app.settings import load_settings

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
        self._connection_session.skip_startup_connect = self.no_connect
        self._connection_session.autostart()
        if host.current().mcp_managed or should_autostart(
            load_settings("mcp"), lambda text: self._log.warning(text)
        ):
            self._start_mcp(save=False)
        self._session_started = True
        self._exit_notes = exit_notes.load()
        startup = self.startup_file
        if not startup:
            # An error with the last project would end every start: the editor starts without it.
            try:
                startup = self._last_project_to_reopen()
            except Exception as e:
                self._log.error("last project not reopened", error=error_text(e))
        if startup is None:
            return

        def open_project() -> None:
            try:
                self._do_open_project(
                    startup,
                    password_file=self.startup_password_file,
                    password=os.environ.get(PROJECT_PASSWORD_ENV) or None,
                )
            except Exception as e:
                self._log.error(
                    "could not open project", path=startup, error=error_text(e)
                )

        # What failed at the last exit is told first. Not so on a server, where a browser may
        # connect much later, or never: Home Assistant and MCP clients need the project before.
        if self._exit_notes and web.active_hub is None:
            self._open_after_exit_notes = open_project
        else:
            open_project()

    def _render_exit_notes_modal(self) -> None:
        """What failed while the editor ended the last time, until the user confirms it."""
        title = f"{S.EXIT_NOTES_TITLE}###exit-notes"
        if closed_by_error(title):
            # Nobody has read them: they stay stored for the next start.
            self._exit_notes = []
            self._after_exit_notes()
        hub = web.active_hub
        watched = hub is None or hub.connected
        if self._exit_notes and watched and not _any_popup_open():
            # Without what was written back or backed up meanwhile.
            self._exit_notes = exit_notes.load()
            if self._exit_notes:
                imgui.open_popup(title)
            else:
                self._after_exit_notes()
        if not begin_dialog(title, width=560.0):
            return
        for index, note in enumerate(self._exit_notes):
            if index:
                imgui.separator()
            if note.when is not None:
                imgui.text_disabled(date_time_text(note.when))
            imgui.text_wrapped(exit_notes.text(note))
        if dialog_buttons(S.BTN_CLOSE) == 0:
            imgui.close_current_popup()
            for note in self._exit_notes:
                exit_notes.seen(note)
            self._exit_notes = []
            self._after_exit_notes()
        end_dialog()

    def _after_exit_notes(self) -> None:
        """Open the project of this start, unless another one was opened meanwhile (over MCP)."""
        open_project, self._open_after_exit_notes = self._open_after_exit_notes, None
        if (
            open_project is not None
            and not self._project_service.is_open
            and self._bg_thread is None
        ):
            open_project()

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

    def _poll_dialogs(self) -> None:
        self._poll_import()
        self._poll_bg()

        if self._open_file_dialog is not None and self._open_file_dialog.ready():
            result = self._open_file_dialog.result()
            self._open_file_dialog = None
            if result:
                self._load_product(*result)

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
                result = file_dialogs.renamed(result, with_ending(result, ".xknx"))
                self._maybe_replace_project(
                    result,
                    lambda r=result: self._do_new_project(r),
                )

        if self._save_as_dialog is not None and self._save_as_dialog.ready():
            result = self._save_as_dialog.result()
            self._save_as_dialog = None
            session = self._save_as_session
            if result and self._project_service.download_generation != session:
                # Not asked first whether to replace a file.
                self._refuse_save_as(result)
            elif result:
                result = file_dialogs.renamed(result, with_ending(result, ".xknx"))
                self._maybe_replace_project(
                    result,
                    lambda r=result, s=session: self._run_short(
                        S.PROGRESS_SAVE_AS, lambda: self._do_save_as(r, s)
                    ),
                    save_in_place_ok=True,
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
                # The same format keeps "for the editor", which the list does not offer.
                if chosen is not None and chosen != self._export_schema:
                    self._set_export_schema(chosen)
            if result and other:
                # Not asked first whether to replace a file.
                self._refuse_export(result)
            elif result:
                dest = file_dialogs.renamed(result, with_ending(result, ".knxproj"))
                # Ask about MyKnx certificate signing before running the export.
                self._maybe_overwrite_then(
                    dest,
                    lambda r=dest, s=session: self._begin_export_sign_prompt(r, s),
                    # The portal asked about the name as it was typed.
                    confirmed=isinstance(dialog, PortalSaveDialog) and dest == result,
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
                as_csv = self._ga_export_options.get("format") == "csv"
                result = file_dialogs.renamed(
                    result, with_ending(result, ".csv" if as_csv else ".xml")
                )
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._do_export_ga_export(r, s),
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
                result = file_dialogs.renamed(result, with_ending(result, ".xknx"))
                self._maybe_replace_project(
                    result,
                    lambda r=result, s=source: self._do_import_knxproj(s, r),
                )
            elif source is not None:
                self._warn_toast(S.IMPORT_DEST_CANCELLED)

        if (
            self._import_ga_export_save_dialog is not None
            and self._import_ga_export_save_dialog.ready()
        ):
            result = self._import_ga_export_save_dialog.result()
            self._import_ga_export_save_dialog = None
            source = self._import_ga_export_source
            self._import_ga_export_source = None
            if result and source is not None:
                result = file_dialogs.renamed(result, with_ending(result, ".xknx"))
                self._maybe_replace_project(
                    result,
                    lambda r=result, s=source: self._do_import_ga_export(s, r),
                )
            elif source is not None:
                self._warn_toast(S.IMPORT_DEST_CANCELLED)

    def _start_mcp(self, *, save: bool = True) -> None:
        """Start the MCP server; when it cannot start, say why (a toast, and beside the status)."""
        self._mcp_error = None
        try:
            config = self._mcp_config
            self._mcp.start(config.host, int(config.port or "8765"), config.token)
        except PortInUseError as e:
            self._mcp_error = S.MCP_PORT_IN_USE.format(port=e.port)
        except Exception as e:
            self._log.error("MCP server start failed", error=f"{type(e).__name__}: {e}")
            self._mcp_error = S.MCP_START_FAILED.format(error=bind_error_text(e))
        if self._mcp_error is not None:
            self._flash_toast(self._mcp_error)
        elif save:
            self._mcp_config.save(running=True)

    def _stop_mcp(self) -> None:
        self._mcp.stop()
        self._mcp_config.save(running=False)
        self._log.info("MCP server stopped")
