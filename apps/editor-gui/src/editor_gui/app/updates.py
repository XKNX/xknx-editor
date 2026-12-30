import platform
import shutil
import threading
from collections.abc import Callable
from pathlib import Path

from imgui_bundle import imgui

from editor_gui import host, web
from editor_gui.app._declared import Declared
from editor_gui.app.instances import (
    _in_topmost_dialog,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.os_open import open_url
from editor_gui.strings import S
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px_vec2
from editor_gui.widgets.markdown import COMPACT as COMPACT_MARKDOWN
from editor_gui.widgets.markdown import render_markdown
from editor_gui.widgets.text_util import fit_text
from xknxeditor.app import __version__, build_info, instances, self_update
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.app.update_check import (
    ReleaseAsset,
    UpdateCheckError,
    UpdateInfo,
    fetch_update,
)

__all__ = ["COMPACT_MARKDOWN", "UpdatesMixin"]

_REPO_URL = "https://github.com/xknx/xknx-editor"


def _link(url: str) -> None:
    """``url`` as a link that opens it, with a menu to copy it (the built-in one is untranslated).
    A URL longer than the room left on the line is shown shortened with "…"; opening, the tooltip
    and copying keep the whole URL."""
    shown = fit_text(url, imgui.get_content_region_avail().x)
    if imgui.text_link(f"{shown}###{url}"):
        open_url(url)
    if imgui.is_item_hovered():
        imgui.set_tooltip(S.LINK_OPEN.format(url=url))
    if imgui.begin_popup_context_item(f"##link_{url}"):
        if imgui.menu_item(S.LINK_COPY, "", False)[0]:
            imgui.set_clipboard_text(url)
        imgui.end_popup()


class UpdatesMixin(Declared):
    # The downloaded update while the exit question is open: installs it (True) or drops it.
    _finish_update: Callable[[bool], None] | None = None
    # On macOS, whether other editors were running when the update dialog opened.
    _update_other_editors: bool = False
    no_bus_writes: bool = False
    no_connect: bool = False

    # --- update check (GitHub releases) -----------------------------------

    def _update_check_enabled(self) -> bool:
        return bool(load_settings("app").get("update_check_enabled", True))

    def _set_update_check_enabled(self, enabled: bool) -> None:
        data = load_settings("app")
        data["update_check_enabled"] = enabled
        save_settings("app", data)

    def _skipped_update_version(self) -> str:
        return str(load_settings("app").get("skipped_update_version", ""))

    def _skip_update_version(self, version: str) -> None:
        data = load_settings("app")
        data["skipped_update_version"] = version
        save_settings("app", data)

    def _open_feedback(self, url: str) -> None:
        """Open a page of the project's GitHub issues in the default browser: a new report with
        what the editor knows about itself filled in (see :mod:`xknxeditor.app.feedback`), or the list."""
        try:
            open_url(url)
        except Exception as e:
            self._log.error("could not open feedback page", url=url, error=str(e))

    def _render_about_modal(self) -> None:
        if self._about_requested:
            imgui.open_popup(S.ABOUT_TITLE)
            self._about_requested = False
        if not begin_dialog(S.ABOUT_TITLE, width=420.0):
            return
        imgui.text(S.APP_TITLE)
        imgui.text_disabled(S.ABOUT_VERSION.format(version=build_info.version_text()))
        imgui.spacing()
        imgui.text_wrapped(S.ABOUT_TEXT)
        imgui.spacing()
        imgui.text_disabled(S.ABOUT_LICENSE)
        imgui.text(S.ABOUT_WEBSITE)
        imgui.same_line()
        _link(_REPO_URL)
        clicked = dialog_buttons(S.MENU_CHECK_UPDATES, S.BTN_OK)
        if clicked == 0:
            self._start_update_check(manual=True)
        elif clicked == 1:
            imgui.close_current_popup()
        # The check's dialogs open on top of this one, which stays open behind them.
        self._render_update_check_modal()
        self._render_update_modal()
        end_dialog()

    def _render_update_check_modal(self) -> None:
        """A user-triggered update check: running, then up to date or why it failed. A found update
        replaces it with the update dialog."""
        if self._update_check_open_requested:
            imgui.open_popup(S.MENU_CHECK_UPDATES)
            self._update_check_open_requested = False
        if not begin_dialog(S.MENU_CHECK_UPDATES, width=QUESTION_WIDTH):
            return
        state = self._update_check_state
        if state is None:
            imgui.close_current_popup()
            end_dialog()
            return
        if state == "checking":
            imgui.text(S.UPDATE_CHECKING)
        elif state == "current":
            imgui.text_wrapped(S.UPDATE_UP_TO_DATE.format(version=__version__))
        else:
            imgui.text_wrapped(
                S.UPDATE_CHECK_FAILED.format(error=self._update_check_error)
            )
        label = S.BTN_CANCEL if state == "checking" else S.BTN_OK
        if dialog_buttons(label) == 0:
            self._update_check_state = None
            # Canceled: a failure is no longer told.
            self._update_manual = False
            imgui.close_current_popup()
        end_dialog()

    def _render_update_modal(self) -> None:
        # The check at the start ends at any time: a dialog open by then (the password of a project)
        # would be closed, so this one waits for it.
        if self._update_prompt_requested and _in_topmost_dialog(S.UPDATE_TITLE):
            imgui.open_popup(S.UPDATE_TITLE)
            self._update_prompt_requested = False
        if not begin_dialog(S.UPDATE_TITLE, width=460.0):
            return
        info = self._update_info
        if info is None:
            end_dialog()
            return
        imgui.text_wrapped(
            S.UPDATE_AVAILABLE.format(latest=info.version, current=__version__)
        )
        if info.notes:
            imgui.spacing()
            imgui.separator()
            imgui.text_disabled(S.UPDATE_NOTES_HEADER)
            if imgui.begin_child("##update-notes", px_vec2(0.0, 220.0), True):
                # The release notes are Markdown: short sections of short items, laid out closer
                # than help pages.
                render_markdown(
                    info.notes, COMPACT_MARKDOWN, self._update_notes_selection
                )
            imgui.end_child()
        if host.home_assistant():
            # Home Assistant updates the editor with its integration.
            imgui.spacing()
            imgui.text_wrapped(S.UPDATE_HOME_ASSISTANT_INTEGRATION)
            # Nothing to choose: the dialog only informs. Seen once, the check at start does not
            # show this version again (Help > Check for Updates still does).
            if dialog_buttons(S.BTN_CLOSE) == 0:
                self._skip_update_version(info.version)
                imgui.close_current_popup()
            end_dialog()
            return
        # Check once when the dialog appears rather than every frame: instances.others() pings
        # local sockets.
        if (
            imgui.is_window_appearing()
            and self._update_installation is not None
            and self._update_installation.kind == "macos"
        ):
            self._update_other_editors = bool(instances.others())
        asset = self._update_asset(info)
        if asset is not None:
            imgui.spacing()
            imgui.text_wrapped(S.UPDATE_INSTALL_HINT)
        clicked = dialog_buttons(
            S.UPDATE_INSTALL if asset is not None else S.UPDATE_DOWNLOAD,
            S.UPDATE_SKIP,
            S.UPDATE_LATER,
        )
        if clicked == 0 and asset is not None:
            self._install_update(asset, info.version)
            imgui.close_current_popup()
        elif clicked == 0:
            try:
                open_url(info.url)
            except Exception as e:
                self._log.error(
                    "could not open release page", url=info.url, error=str(e)
                )
            imgui.close_current_popup()
        elif clicked == 1:
            self._skip_update_version(info.version)
            imgui.close_current_popup()
        elif clicked == 2:
            imgui.close_current_popup()
        end_dialog()

    def _update_asset(self, info: UpdateInfo) -> ReleaseAsset | None:
        """The release's update file for this machine, when this installation updates in place.
        Not from the browser UI (an update would start the desktop app instead), and not on macOS
        while another editor runs (swapping the bundle underneath it would break it)."""
        installation = self._update_installation
        if installation is None or web.active_hub is not None:
            return None
        if installation.kind == "macos" and self._update_other_editors:
            return None
        return self_update.pick_asset(info.assets, installation, platform.machine())

    def _install_update(self, asset: ReleaseAsset, expected_version: str) -> None:
        """Download and prepare ``asset`` behind the progress modal, then start the update and
        exit; it restarts the app with the project that is open now."""
        installation = self._update_installation
        if installation is None:
            return
        megabyte = 1024 * 1024

        def report(done: int, total: int) -> None:
            self.set_progress(
                done / total if total else None,
                S.UPDATE_DOWNLOAD_PROGRESS.format(
                    done=done // megabyte, total=total // megabyte
                )
                if total
                else "",
            )

        def worker() -> None:
            folder: Path | None = None
            try:
                folder = self_update.new_download_folder()
                target = folder / asset.name
                self_update.download(asset, target, report)
            except Exception as e:
                if folder is not None:
                    shutil.rmtree(folder, ignore_errors=True)
                self._log.error(
                    "update could not be downloaded", url=asset.url, error=str(e)
                )
                return
            try:
                if installation.kind != "windows":
                    self.set_progress(None, "")
                prepared = self_update.prepare_update(
                    installation, target, expected_version
                )
            except Exception as e:
                shutil.rmtree(folder, ignore_errors=True)
                self._log.error(
                    "update could not be prepared", url=asset.url, error=str(e)
                )
                return
            self._ui_executor.submit(lambda: self._exit_for_update(prepared))

        self._run_bg(S.PROGRESS_DOWNLOAD_UPDATE, worker, ask_on_exit=False)

    def _exit_for_update(self, prepared: self_update.PreparedUpdate) -> None:
        """Install the prepared update, which ends the app: as with Exit, the user is asked first
        while bus operations or other tasks run or wait."""

        def finish(install: bool) -> None:
            # The project open now: another one may have been opened during the download (MCP).
            project = (
                self._project_service.path if self._project_service.is_open else None
            )
            open_project = str(project) if project is not None else None
            if not (install and self._start_update(prepared, open_project)):
                self_update.cleanup_prepared(prepared)

        if self._ask_before_exit():
            finish(True)
        else:
            self._finish_update = finish

    def _take_finish_update(self) -> Callable[[bool], None] | None:
        """The update waiting for the exit question, once."""
        finish, self._finish_update = self._finish_update, None
        return finish

    def _start_update(
        self, prepared: self_update.PreparedUpdate, open_project: str | None
    ) -> bool:
        """Start the update (installer on Windows, swap helper on macOS and Linux) and exit;
        whether it could be started."""
        if prepared.installation.kind == "macos" and instances.others():
            self._log.error(
                "update could not be started",
                error="another XKNX Editor is running; close it and try again",
            )
            return False
        options: list[str] = []
        if self.no_bus_writes:
            options.append("--no-bus-writes")
        if self.no_connect:
            options.append("--no-connect")
        try:
            self_update.start_update(prepared, open_project, options=options)
        except OSError as e:
            self._log.error(
                "could not start the installer"
                if prepared.installation.kind == "windows"
                else "could not start the update",
                path=str(prepared.staged),
                error=str(e),
            )
            return False
        self._log.info("update started", path=str(prepared.staged))
        # The updated app opens it again.
        self._fresh_untitled = None
        self._exit_now()
        return True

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
