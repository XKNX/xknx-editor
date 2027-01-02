import collections
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from editor_mcp import McpServerPlugin
from editor_mcp.settings import McpSettings
from imgui_bundle import hello_imgui, imgui

from editor_gui import cli, file_dialogs, host, web
from editor_gui.app._declared import Declared
from editor_gui.app.export_ways import stored_way
from editor_gui.app.integrations import INTEGRATIONS
from editor_gui.app.layout import (
    _DOCK_LABELS,  # pyright: ignore[reportPrivateUsage]
    _DOCK_TAB_ORDER,  # pyright: ignore[reportPrivateUsage]
    _dock_window_name,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.app.palette_search import PaletteItem, PaletteSearch
from editor_gui.app.product_import import _ProductRow  # pyright: ignore[reportPrivateUsage]
from editor_gui.dock_proportions import SectionProportions
from editor_gui.keep_awake import KeepAwake
from editor_gui.late_views import LateViews
from editor_gui.plugins.backups import BackupsPlugin
from editor_gui.plugins.bus_diagram import BusDiagramPlugin
from editor_gui.plugins.catalog import CatalogPlugin
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.connection.configured_ui import connection_label
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.keyring import KeyringPlugin
from editor_gui.plugins.logger import LoggerPlugin
from editor_gui.plugins.monitor import MonitorPlugin
from editor_gui.plugins.project import ProjectPlugin
from editor_gui.plugins.recover.plugin import RecoverPlugin
from editor_gui.plugins.signing.plugin import SigningPlugin
from editor_gui.plugins.timeline import TimelinePlugin
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S
from editor_gui.theme import (
    ThemeWindow,
)
from editor_gui.web import wake_frame
from editor_gui.web.wake import TelegramWake
from editor_gui.widgets.description import set_pending_downloads, set_secure_devices
from editor_gui.widgets.parameter_widgets import set_highlight_changes
from editor_gui.widgets.password_form import NewPasswordForm
from editor_gui.widgets.text_selection import TextSelection
from editor_gui.widgets.toasts import Toasts
from editor_gui.widgets.typed_numbers import use_system_decimal_separator
from editor_gui.window_title import wake
from xknxeditor.app import exit_notes, self_update
from xknxeditor.app import signing_key as signing_key_store
from xknxeditor.app import trace_key as trace_key_store
from xknxeditor.app.cache import repeat_index_dir
from xknxeditor.app.exit_notes import ExitNote
from xknxeditor.app.export_outcome import ExportTarget, stored_for_editor
from xknxeditor.app.instances import (
    Instance,
    Registry,
)
from xknxeditor.app.log_file import session_log
from xknxeditor.app.master_data import MasterDataInfo
from xknxeditor.app.myknx_oauth import (
    load_cached_credentials as load_myknx_oauth_credentials,
)
from xknxeditor.app.plugins.base import Logger, PanelDefinition
from xknxeditor.app.plugins.project.local_copy import Choice, LocalCopyConflict, Newer
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.runtime import RuntimeHooks, RuntimeOptions, build_runtime
from xknxeditor.app.settings import export_schema, load_settings
from xknxeditor.app.settings_model import SettingsModel, SettingsPage
from xknxeditor.app.update_check import (
    UpdateInfo,
)
from xknxeditor.prod import MasterData
from xknxeditor.prod.gc_pause import keep_long_lived
from xknxeditor.prod.parse_cache import set_tree_code
from xknxeditor.proj import (
    CompactResult,
    EtsDetection,
    ExportResult,
    MyKnxSession,
    NewerProject,
)
from xknxeditor.proj.core import project_store
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.import_notes import ImportLoss
from xknxeditor.proj.core.repeat_index_cache import repeat_index_cache

if TYPE_CHECKING:
    from editor_gui.classic import KnxGuiApp
    from editor_gui.integration_plugin import IntegrationPlugin
    from editor_gui.plugins.project.ui.configure import DeviceTab
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        SuggestedGroupAddresses,
    )


__all__ = [
    "PROJECT_S",
    "WiringMixin",
    "configure_app_window",
    "create_dockable_windows",
    "load_myknx_oauth_credentials",
    "wake_for_request",
]


def wake_for_request() -> None:
    """Draw the next frame now, of the idle window or the browser UI: another thread queued work
    for the main thread, e.g. the end of a download, which the next one waits for."""
    if web.active_hub is None:
        wake()
    else:
        wake_frame()


def create_dockable_windows(app: "KnxGuiApp") -> list[hello_imgui.DockableWindow]:
    windows: list[hello_imgui.DockableWindow] = []
    for panel in app.get_all_panels():
        window = hello_imgui.DockableWindow()
        getter = _DOCK_LABELS.get(panel.name)
        title = getter() if getter is not None else panel.label
        window.label = f"{title}###{panel.name}"
        window.dock_space_name = panel.dock
        window.gui_function = panel.render
        windows.append(window)
    rank = {name: i for i, name in enumerate(_DOCK_TAB_ORDER)}
    windows.sort(key=lambda w: rank.get(_dock_window_name(w), len(_DOCK_TAB_ORDER)))
    # Each section starts on its first tab. Every window appearing takes the focus, and imgui shows
    # the focused window's tab: the last one created (the Project Log) would win its section.
    sections: set[str] = set()
    for w in windows:
        if w.dock_space_name not in sections:
            sections.add(w.dock_space_name)
            w.focus_window_at_next_frame = True
    return windows


def configure_app_window(params: hello_imgui.AppWindowParams) -> None:
    """Start maximized (fills the screen, keeps the title bar); 1280x720 when un-maximized.

    The last run's geometry is not restored: a maximized start ignores its size and position,
    and hello_imgui still scales the maximized window by the ratio of the current monitor's
    scale to the one saved at exit. Closed on a 100 % monitor and started on a 175 % one, the
    window grew 1.75 times and spread over both monitors.
    """
    params.window_title = S.APP_TITLE
    params.window_geometry.size = (1280, 720)
    params.window_geometry.window_size_state = hello_imgui.WindowSizeState.maximized
    params.restore_previous_geometry = False


class WiringMixin(Declared):
    def __init__(self, catalog_path: Path, *, browser: bool = False) -> None:
        self._catalog_service_path = catalog_path

        self._open_file_dialog: file_dialogs.OpenFileDialog | None = None
        self._save_file_dialog: file_dialogs.SaveFileDialog | None = None
        self._open_project_dialog: file_dialogs.OpenFileDialog | None = None
        self._save_project_dialog: file_dialogs.SaveFileDialog | None = None
        # New-project wizard: collected before the save dialog opens, then applied to the fresh file.
        self._new_project_requested = False
        self._new_project_name = PROJECT_S.PROJECT_DEFAULT_NAME
        self._new_project_style = GroupAddressStyle.THREE_LEVEL
        self._save_as_dialog: file_dialogs.SaveFileDialog | None = None
        # The project session (see ProjectService.download_generation) Save As was chosen in.
        self._save_as_session = 0
        # The untitled project made last: its file, the file's content then and the project's GUID.
        # While the content is the same, the file goes away with the project (see
        # _drop_unchanged_untitled).
        self._fresh_untitled: tuple[Path, bytes, str] | None = None
        self._import_knxproj_save_dialog: file_dialogs.SaveFileDialog | None = None
        self._import_ga_export_save_dialog: file_dialogs.SaveFileDialog | None = None
        self._import_ga_export_source: str | None = None
        self._export_knxproj_dialog: (
            file_dialogs.SaveFileDialog | PortalSaveDialog | None
        ) = None
        self._export_knxproj_default = ""
        # The project session each of these dialogs was opened in. One of its own for each: the
        # next export can be chosen while a file dialog of the one before is still open.
        self._export_knxproj_session = 0
        self._ga_export_options_session = 0
        self._export_ga_export_session = 0
        self._export_ga_export_dialog: file_dialogs.SaveFileDialog | None = None
        self._ga_export_options_requested = False
        self._ga_export_options: dict[str, Any] = {}
        # The project has no group addresses: say so instead of exporting an empty file.
        self._ga_export_empty_requested = False
        # Clear Cache…: the confirmation, with the size the cache had when it was asked for.
        self._clear_cache_requested = False
        # The AI app whose setup the settings show ("": the first one).
        self._ai_app = ""
        self._clear_cache_size = 0
        # Whether the cache holds files, and when that was looked up (at most once a second, for
        # the Clear Cache button, which is off while it is empty).
        self._cache_has_files = True
        self._cache_checked = float("-inf")
        # Folder picker for the ProjectStore export when the default path is not found, and which
        # ETS generation that export is aimed at (set when the export starts, read by the dialogs).
        self._projectstore_dialog: file_dialogs.SelectFolderDialog | None = None
        self._projectstore_format = project_store.StoreFormat.ETS6
        # File picker for the ETS installer.guid when it is not found locally (e.g. exporting on a
        # Mac for a Windows ETS), plus the store folder resolved in the step before it and the project
        # session.
        self._installer_guid_dialog: file_dialogs.OpenFileDialog | None = None
        self._pending_store: tuple[Path, int] | None = None
        # The project session the folder dialog was opened in.
        self._projectstore_session = 0
        # Set when a P-XXXX folder already exists in the store: (store_root, installer_guid, project
        # session) held until the user picks overwrite vs. new copy in the confirmation modal.
        self._projectstore_confirm: tuple[Path, str, int] | None = None
        # The same, held until the user agrees to an export with the group keys in the clear.
        self._projectstore_keys_confirm: tuple[Path, str, int] | None = None
        self._last_export_path: str | None = None
        self._file_dialogs_available: bool | None = None
        self._file_dialog_missing: list[str] = []
        self._file_dialog_install_command = ""
        self._file_dialog_error_requested = False
        # One-shot guard for the startup OpenGL renderer log (see _log_gl_renderer). Done from the
        # frame path, not post_init, so the GL context is guaranteed current (a context-less
        # glGetString segfaults at the C level and would be uncatchable).
        self._gl_logged = False
        # The project state the numbers in the status bar are of, and the numbers.
        self._counts: tuple[tuple[int, int] | None, tuple[int, int]] = (None, (0, 0))
        self._title_key: tuple[int, int] | None = None
        self._title_name = ""
        self._theme_window = ThemeWindow()
        # FPS and the idling toggle at the end of the status bar.
        self._show_status_fps = False
        self._show_status_bar = True
        # The Manufacturer tab was hidden for a selected space (see _sync_device_section), and the
        # tabs of its section in their order then.
        self._manufacturer_hidden = False
        self._manufacturer_tabs: list[str] = []
        # The Project Log tab hidden because the open project has no log (see _sync_project_log);
        # kept in the settings, as the window's visibility is.
        self._project_log_hidden = bool(load_settings("app").get("project_log_hidden"))
        # The window whose tab stays selected in its section while the Manufacturer tab comes
        # back (imgui selects a tab added to a section), until the frame given.
        self._kept_tab: tuple[str, int] | None = None
        # Overwrite guard: the portable file dialog does not confirm replacing an existing file on
        # macOS (it wraps AppleScript's "choose file name"), so we ask here. Requests queue as
        # (target, action) pairs so a second dialog resolving mid-confirmation cannot drop the first.
        self._overwrite_queue: list[tuple[str, Callable[[], None], str]] = []
        self._myknx_thread: threading.Thread | None = None
        # MyKnx sign-on-export prompt: after the save dialog, ask whether to also request a
        # project certificate. Credentials are prefilled from the environment for convenience.
        # The file chosen, and the project session it was chosen in.
        self._export_pending: tuple[str, int] | None = None
        self._myknx_prompt_requested = False
        self._myknx_username = os.environ.get("MYKNX_USERNAME", "") or str(
            load_settings("app").get("myknx_username", "")
        )
        self._myknx_password = os.environ.get("MYKNX_PASSWORD", "")
        # After login we fetch the account's licenses so the user picks one instead of typing an
        # opaque product id. None = not logged in yet; [] = logged in but no licenses.
        self._myknx_products: list[tuple[str, str, bool]] | None = None
        self._myknx_selected_pid = os.environ.get("MYKNX_PRODUCT_ID", "")
        self._myknx_login_thread: threading.Thread | None = None
        self._myknx_login_error = ""
        # OAuth device-code login for 2FA accounts: an established session (used instead of
        # username/password for the signer) and the user code to display while the browser is open.
        self._myknx_oauth_session: MyKnxSession | None = None
        self._myknx_oauth_user_code = ""
        self._myknx_oauth_url = ""
        # Shown after a 401: ask whether the password was wrong or the account uses 2FA.
        self._myknx_2fa_prompt = False
        # Request to open the OAuth-credentials config modal next frame (set from a button handler).
        self._myknx_open_oauth_config = False
        # The dongle steps wrapped to the width of their box: ((text, width), wrapped text).
        self._dongle_steps_wrapped: tuple[tuple[str, float], str] = (("", 0.0), "")
        # Local-ETS re-export: the detected installation (probed per dialog open), whether it is an
        # ETS 5 (dongle-only cert), whether the build backend is present, the full probe report (for
        # the message + log), and whether the user accepted an untested version.
        self._ets_install_checked = False
        self._ets_is5 = False
        self._ets_detection: EtsDetection | None = None
        self._ets_accept_untested = False
        self._ets_add_to_store = False
        self._ets_replace_in_store = False
        # Width of the login fields' titles column in the Export Project window (set each frame).
        self._sign_title_w = 0.0
        # OAuth client credentials (client id/secret) for the device-code flow: entered by hand or
        # extracted from the user's Knx.Ets.MyKnx.dll, cached per-user.
        _oauth_creds = load_myknx_oauth_credentials()
        self._myknx_client_id = _oauth_creds[0] if _oauth_creds else ""
        self._myknx_client_secret = _oauth_creds[1] if _oauth_creds else ""
        self._myknx_oauth_dll_dialog: file_dialogs.OpenFileDialog | None = None
        self._myknx_oauth_extract_thread: threading.Thread | None = None
        self._myknx_oauth_extract_error = ""
        self._import_knxproj_source: str | None = None
        self._import_knxproj_dest: str | None = None
        self._password_prompt_requested = False
        self._import_password = ""
        self._import_password_error: str | None = None
        # The password for an import of an archive with KNX Secure data but without a password.
        self._import_project_password: str | None = None
        # Opening a password-protected project: the file, the entered password and the last error.
        self._open_password_path: str | None = None
        self._open_password_requested = False
        self._open_password = ""
        self._open_password_error: str | None = None
        # The version chosen before the password was asked for (see _copy_conflict).
        self._open_password_conflict: Choice | None = None
        # The answer for a project of a newer version, given before it too.
        self._open_password_newer: Newer | None = None
        # A newer version has written the project: whether to open a copy of it is asked, and the
        # function then opens it.
        self._newer_project: tuple[NewerProject, Callable[[Newer], None]] | None = None
        # The file on a network drive and its local copy both changed: which one to open is asked,
        # and the function then opens it.
        self._copy_conflict: (
            tuple[LocalCopyConflict, Callable[[Choice], None]] | None
        ) = None
        # Importing a password-protected product database (.vd): entered password and the retry.
        self._vd_password_requested = False
        self._vd_password = ""
        self._vd_password_retry: Callable[[], None] | None = None
        self._vd_password_given_up: Callable[[], None] | None = None
        self._vd_password_files = ""
        # The password a project with KNX Secure data needs: set it (``_action``) or give up.
        self._new_password_requested = False
        self._new_password_action: Callable[[str], None] | None = None
        self._new_password_cancel: Callable[[], None] | None = None
        self._new_password_prompt: str | None = None
        # The project session the password is for; None for one of an import.
        self._new_password_session: int | None = None
        self._new_password_form = NewPasswordForm()
        # Network-drive consent: when opening/importing to a location SQLite can't use (SMB/NFS), we
        # ask before working on a local copy. Also asked when the folder cannot be written.
        self._network_consent_requested = False
        # Title, text, first button and what it does.
        self._network_consent: tuple[str, str, str, Callable[[], None]] | None = None
        # "Load product from URL" prompt (imports a .knxprod / OpenKNX release / product XML).
        self._url_prompt_requested = False
        self._url_input = ""
        # Folder picker launched from that prompt, to import every product source in a folder.
        self._url_folder_dialog: file_dialogs.SelectFolderDialog | None = None
        # In the browser UI, a pick of product files (uploaded or in the file folder) instead.
        self._url_files_dialog: file_dialogs.OpenFileDialog | None = None
        # Background import (keeps the UI responsive during the slow parse/catalog/device build).
        self._import_thread: threading.Thread | None = None
        self._import_pw: str | None = None
        self._import_needs_password = False
        self._import_needs_project_password = False
        # Generic background worker (catalog load, project open) sharing the progress modal.
        self._bg_thread: threading.Thread | None = None
        # What runs on the UI thread once no worker is left (see _after_bg).
        self._bg_followups: collections.deque[Callable[[], None]] = collections.deque()
        # The short tasks whose toast is not shown yet, each with the frame it starts in (see
        # _run_short).
        self._short_tasks: collections.deque[tuple[int, Callable[[], None]]] = (
            collections.deque()
        )
        # Shared progress-modal state, driven by both the importer and generic background ops.
        self._progress_running = False
        self._progress_started_at = 0.0
        self._progress_text = ""
        # Optional determinate progress: fraction in [0,1] (None = indeterminate animated bar) and a
        # sub-step label. Assigned from worker threads (float/str assignment is atomic under the GIL).
        self._progress_fraction: float | None = None
        self._progress_stage = ""
        # Optional explanation of the current step, wrapped under the title.
        self._progress_note = ""
        # Optional cancel action for the running background task (a Cancel button in the modal).
        self._progress_cancel: Callable[[], None] | None = None
        # Compact Project: the analysis shown for confirmation, the result shown at the end, and the
        # cancel request the worker polls before writing (worker->render handoff via the flags).
        self._compact_analysis: CompactResult | None = None
        # The project session that was analysed.
        self._compact_session = 0
        self._compact_confirm_requested = False
        self._compact_result: CompactResult | None = None
        self._compact_result_requested = False
        self._compact_cancel = False
        # Export option: leave out product data no device uses (persisted).
        self._export_remove_unused = bool(
            load_settings("app").get("export_remove_unused_products", False)
        )
        # Why the last start failed (port in use, ...), shown with the server status until the next
        # start.
        self._mcp_error: str | None = None
        # Transient toasts, auto-raised from warning/error log records (visible failure feedback).
        self._toasts = Toasts(
            show_record=lambda record: self._logger_plugin.show_record(record),
        )
        # That the project file cannot be reached was last told, or would have been: the text and
        # imgui's time.
        self._unreachable_told: tuple[str, float] | None = None
        self._toast_seen_ts = time.time()
        # Set by the export worker on success; the render loop opens a summary window with the
        # archive's details (size, counts, signing). Worker->render handoff via the request flag.
        self._export_summary: ExportResult | None = None
        self._export_summary_path = ""
        self._export_summary_schema = ""
        self._export_summary_at = ""
        self._export_summary_requested = False
        # A failed .knxproj export: (heading, reason, whether getting the certificate
        # failed). Set by the export worker; the Export Failed window shows it.
        self._export_failure: tuple[str, str, bool] | None = None
        self._export_failure_requested = False
        # The result of an export through the installed ETS, shown in its own window (not a toast).
        self._ets_result: str | None = None
        self._ets_result_requested = False
        # A one-time warning before an export signs with a placeholder key (ETS would reject the
        # signature on import). Acknowledged once per session; the deferred export is re-run then.
        self._signing_warning_acknowledged = False
        self._signing_warning_pending: (
            tuple[
                str,
                int,
                Callable[[str, bytes, str], bytes | None] | None,
                Sequence[str],
            ]
            | None
        ) = None
        # The certificate signer used for the export, kept so the export-complete window can
        # export again without the devices whose product data is too new for the chosen ETS.
        self._export_summary_signer: (
            Callable[[str, bytes, str], bytes | None] | None
        ) = None
        # Devices (node_id, label) the summary flags as incompatible with the chosen ETS version,
        # and the project session they were exported in: their ids are only valid there.
        self._export_summary_incompat_rows: list[tuple[int, str]] = []
        self._export_summary_session = 0
        self._export_summary_target = ExportTarget.ETS6
        # The devices missing in the file, and the manufacturers to leave out of the next one.
        self._export_summary_left_out: list[tuple[int, str]] = []
        # The damaged product files that export took nothing from.
        self._export_summary_damaged: list[str] = []
        self._export_summary_leave_out: list[str] = []
        # Set by the .knxprod load worker; the render loop opens a modal message box with it so a
        # catalog import gives explicit, click-to-dismiss feedback (not just a log line). _msg holds
        # the text while the modal is open (worker->render handoff via _result, latched into _msg).
        self._knxprod_result: str | None = None
        self._knxprod_msg: str | None = None
        # A detailed product-import result rendered as a table: (header, rows). The worker sets
        # ``_import_rows_result``; the render loop latches it into ``_import_rows`` until OK.
        self._import_rows_result: tuple[str, list[_ProductRow]] | None = None
        self._import_rows: tuple[str, list[_ProductRow]] | None = None
        # The content width of the table's columns: ((rows id, font size), widths).
        self._product_widths: tuple[tuple[int, float], list[float]] = ((0, 0.0), [])
        # Lossy-import notes to show in a readable modal (set after a lossy import or before an
        # export that echoes them); rendered by _render_import_notes_modal.
        self._import_notes: list[ImportLoss] = []
        self._import_notes_intro: str = ""
        self._import_notes_requested = False
        # Set by the open/import worker when a network project is mirrored locally; the toast
        # renderer turns it into an info toast on the UI thread.
        self._mirror_notice: str | None = None
        # The opened project's file is write-protected: the note shown about it.
        self._read_only_notice: str | None = None
        self._welcome_dismissed = False  # user closed the welcome card this session
        self._about_requested = False
        # GitHub update check (best-effort, off the UI thread; see update_check.py).
        self._update_info: UpdateInfo | None = None
        # The text selected in the release notes of the update dialog (it can be copied).
        self._update_notes_selection = TextSelection("update_notes")
        self._update_prompt_requested = False
        self._update_thread: threading.Thread | None = None
        # Present when this app runs from a Windows installer, a writable macOS .app bundle or a
        # writable Linux AppImage, which update in place (self_update.py); None opens the release
        # page instead.
        self._update_installation = self_update.current_installation()
        self._update_other_editors = False
        # A project passed on the command line, opened once the window is up, and the file with
        # its password (--password-file).
        self.startup_file: str | None = None
        self.startup_password_file: str | None = None
        # Whether that project was taken (_start_session), so a later one is a request of its own.
        self._session_started = False
        # What failed at the last exit and was not read yet, and what opens the project of this
        # start once it was (_start_session).
        self._exit_notes: list[ExitNote] = []
        self._open_after_exit_notes: Callable[[], None] | None = None
        # A file opened from the Finder while the app runs, and the frames it still waits.
        self._finder_file: str | None = None
        self._finder_file_waits = 0
        # Frames in a row without a task or a dialog (see _can_run_bg).
        self._idle_frames = 0
        # --no-connect / --no-bus-writes: this start keeps them active until exit (and passes them
        # on across a macOS/Linux self-update).
        self.no_connect = False
        self.no_bus_writes = False
        # Keeps the computer awake while bus operations run or wait (set every frame).
        self._keep_awake = KeepAwake()
        # The user wants to exit while bus operations run or wait: asked about first.
        self._exit_requested = False
        # Other editors running when this one started: asked about first (see instances.py).
        self.running_editors: list[Instance] = []
        # This editor's entry for the others, and their requests (handled on the UI thread).
        self._registry: Registry | None = None
        self._editor_requests: collections.deque[dict[str, Any]] = collections.deque()
        # A project another editor has open, and those editors: asked about before opening it.
        self._elsewhere: tuple[str, list[Instance], str | None, str | None] | None = (
            None
        )
        self._update_manual = False  # a user-triggered check also reports "up to date"
        # The dialog of a user-triggered check: "checking", "current", "failed", or None (closed).
        self._update_check_state: str | None = None
        self._update_check_error = ""
        self._update_check_open_requested = False
        # Target schema for .knxproj export. ETS 6 (project/23) is the default; ETS 5 is project/20.
        # Persisted so a chosen ETS version sticks across sessions.
        self._export_schema = export_schema()
        self._export_for_editor = stored_for_editor()
        # The way to export the window starts with, for each ETS version: the last one used, or an
        # explicit General choice; empty = pick by availability.
        app_settings = load_settings("app")
        method = app_settings.get("export_method")
        self._export_method = stored_way(method, ExportTarget.ETS6)
        # Until there was one for each version, the installed ETS was remembered for both.
        fallback = "ets" if method == "ets" and self._export_schema == "20" else ""
        self._export_method_ets5 = stored_way(
            app_settings.get("export_method_ets5", fallback), ExportTarget.ETS5
        )
        # Command palette (Ctrl+P): fuzzy jump to devices / run actions.
        self._palette_open = False
        self._palette_query = ""
        self._palette_index = 0
        self._palette_focus = False
        self._palette_search = PaletteSearch()
        # What the palette lists of the open project, by project state and language.
        self._palette_project_items: tuple[tuple[int, int, str], list[PaletteItem]] = (
            (-1, -1, ""),
            [],
        )

        settings = SettingsModel(self._settings_pages)
        hooks = RuntimeHooks(
            wake=wake_frame,
            wake_for_request=wake_for_request,
            master_reloaded=self._set_master,
            notify=self._flash_toast,
            warn=self._warn_toast,
            not_saved=self._show_not_saved,
            run_background=self._run_bg,
            run_counted=self._run_counted,
            run_short=self._run_short,
            after_background=self._after_bg,
            after_open_edit=partial(self._after_open_edit, resumable=True),
            resume_open_edit=self._resume_open_edit,
            drop_open_edit=self._drop_open_edit,
            can_run_background=self._can_run_bg,
            request_project_password=self._ask_project_password,
            request_vd_password=self._ask_vd_password,
        )
        options = host.current()
        chosen = [i for i in INTEGRATIONS if i.enabled()]
        rt = build_runtime(
            catalog_path,
            hooks,
            options=RuntimeOptions(
                integrations=tuple(i.build for i in chosen),
                connect_unasked=options.home_assistant,
            ),
        )
        from xknxeditor.app.integrations import find_integration
        from xknxeditor.config_app_host.service import ConfigAppService

        if apps := find_integration(rt.integrations, ConfigAppService):
            apps.browser = browser
        self._catalog_service = rt.api.catalog
        self._project_service = rt.project
        self._connection_session = rt.connection_session
        self._connection_service = rt.connection
        # After the runtime's own listeners: the frame then drawn shows the telegram.
        telegram_wake = TelegramWake()
        rt.connection.add_raw_cemi_listener(telegram_wake)
        rt.connection.add_busmonitor_listener(telegram_wake)
        self._log_service = rt.log
        self._toasts.log = rt.log
        self._log = Logger(rt.log, "app")
        self._ui_executor = rt.executor
        self._plugin_api = rt.api
        self._operations = rt.operations
        self._master_info = rt.master_info
        self._runtime = rt
        self._mcp_config = McpSettings(
            managed_endpoint=(options.mcp_host or "127.0.0.1", options.mcp_port)
            if options.mcp_port is not None
            else None,
        )
        self._mcp = McpServerPlugin.attach(
            rt,
            self._mcp_config,
            integration_tools=tuple(i.register_tools for i in chosen),
            settings=settings,
            browser_files=lambda: web.active_hub,
        )
        self._frame_work = rt.frame_work()
        project = self._project_service
        self._late_views = LateViews(
            lambda: (project.generation, project.revision), wake_frame
        )
        self._plugin_api.late_view = self._late_views.turn
        # When the user last moved the mouse, clicked or typed (see note_input).
        self._last_input = 0.0
        self._project_service.ui_busy = self._ui_busy
        self._catalog_service.on_filled = self._load_filled_products

        self._catalog_plugin = CatalogPlugin(self._plugin_api)
        # Load before anything changes a connection setting, as earlier changes are not saved.
        rt.connection_session.load_settings()
        self._connection_plugin = ConnectionPlugin(rt.connection_session)
        self._monitor_plugin = MonitorPlugin(
            self._plugin_api, rt.monitor, rt.monitor_log
        )
        self._keyring_plugin = KeyringPlugin(self._plugin_api, rt.keyring)
        self._signing_plugin = SigningPlugin(self._plugin_api)
        self._recover_plugin = RecoverPlugin(self._plugin_api, rt.recover)
        self._integrations: tuple[IntegrationPlugin, ...] = tuple(
            i.attach(rt) for i in chosen
        )
        self._health_plugin = HealthPlugin(self._plugin_api, rt.health)
        self._cockpit_plugin = CockpitPlugin(self._plugin_api)
        self._bus_diagram_plugin = BusDiagramPlugin(self._plugin_api)
        self._timeline_plugin = TimelinePlugin(
            self._plugin_api,
            read_log=rt.monitor.read_group_log,
            is_recording=rt.monitor.is_group_recording,
        )
        self._project_plugin = ProjectPlugin(
            self._plugin_api,
            get_selected_node_ids=lambda: [],
            export_group_addresses=self._export_ga_export,
            get_latest_value=rt.monitor.latest_text,
            get_interfaces=lambda: [
                (
                    g.name,
                    g.ip_addr,
                    g.port,
                    str(g.individual_address) if g.individual_address else "",
                )
                for g in rt.connection_session.gateways
                if g.supports_tunnelling
            ],
            get_configured_interfaces=lambda: [
                (c.to_parameter(), connection_label(c))
                for c in rt.connection_session.configured_connections
            ],
            health=self._health_plugin.service,
        )
        self._project_plugin.show_context_help = bool(
            load_settings("app").get("show_context_help", True)
        )
        self._project_plugin.description_first = bool(
            load_settings("app").get("description_first", False)
        )
        self._highlight_changes = bool(
            load_settings("app").get("highlight_changes", True)
        )
        set_highlight_changes(self._highlight_changes)
        # Device rows mark the devices commissioned with KNX Data Secure with a shield.
        set_secure_devices(
            self._project_service.secure_device_ids, lambda: S.DATA_SECURE_DEVICE
        )
        set_pending_downloads(self._project_service.pending_download_text)
        self.bottom_expanded = bool(load_settings("app").get("bottom_expanded", False))
        # The browser UI's layout for the size it is shown in (see form_factor), the usual one
        # meanwhile remembered, and since when another one would fit.
        self._form = "wide"
        self._wide_layout: dict[str, Any] = {}
        self._form_since: float | None = None
        # Panels to bring to the front once the open modal dialog is closed (see
        # _keep_dialog_open).
        self._focus_after_dialog: list[str] = []
        # The status bar's parts: whether one no longer fitted, and the room kept at the right.
        self._status_full = False
        self._status_reserved = 0.0
        # Width each menu takes in the menu bar, by its label (see gui_menu).
        self._menu_widths: dict[tuple[str, float], float] = {}
        # After a layout switch: the order the tabs are moved into (window ids), from the frame
        # the new layout is built until a later one.
        self._tab_order: list[str] = []
        self._tab_order_from = 0
        self._tab_order_until = 0
        # The usual layout's section sizes, measured while it had its room (a smaller browser
        # squeezes it before the layout changes).
        self._wide_ratios: dict[str, float] = {}
        self._wide_measured = 0.0
        # The sections beside the main one keep their share when the app's size changes.
        self._section_proportions = SectionProportions()
        self._stored_layout_replaced = False
        self._monitor_plugin.set_monitor_extended(self.bottom_expanded)
        self._monitor_plugin.set_layout_toggler(self._toggle_bottom_expanded)

        self._logger_plugin = LoggerPlugin(self._log_service)

        self._backups_plugin = BackupsPlugin(
            self._plugin_api,
            service=rt.backups,
            open_folder=self._open_folder,
            open_project=self._do_open_project,
            compare=self._project_plugin.open_project_diff,
        )
        self._project_plugin.set_show_backups(self._backups_plugin.show_window)
        self._project_plugin.restore_step = self._backups_plugin.restore_step
        self._project_plugin.group_address_extras = self._render_group_address_extras
        self._project_plugin.suggest_tunnel_group_addresses = self._addresses_for_tunnel
        self._project_plugin.integration_tabs = self._integration_tabs
        # The Settings window, its pages built once (their settings read the live state).
        self._settings_page_list: list[SettingsPage] | None = None
        self._settings_window = SettingsWindow(
            settings, nested=self._render_settings_dialogs
        )
        # A new interface language chosen in the settings, while asked whether the product
        # texts change with it.
        self._language_question: str | None = None
        self._backups_plugin.open_settings = self._settings_window.open
        self._connection_plugin.open_settings = self._settings_window.open
        for integration in self._integrations:
            integration.open_settings = self._settings_window.open

        self._plugins: list[Any] = [
            self._catalog_plugin,
            self._connection_plugin,
            self._monitor_plugin,
            self._keyring_plugin,
            self._backups_plugin,
            self._signing_plugin,
            self._recover_plugin,
            self._project_plugin,
            self._cockpit_plugin,
            self._bus_diagram_plugin,
            self._timeline_plugin,
            self._health_plugin,
            self._logger_plugin,
        ]

    def _render_group_address_extras(self, raw: int) -> None:
        for integration in self._integrations:
            integration.render_group_address(raw)

    def _integration_tabs(self, device: "Device") -> list["DeviceTab"]:
        return [
            (label, integration)
            for integration in self._integrations
            if (label := integration.device_tab(device)) is not None
        ]

    def _addresses_for_tunnel(
        self, interface: "BusInterfaceInfo"
    ) -> "SuggestedGroupAddresses | None":
        for integration in self._integrations:
            suggestion = integration.addresses_for_tunnel(interface)
            if suggestion is not None:
                return suggestion
        return None

    def setup(self) -> None:
        self._log.info(
            "editor started",
            installation=self._update_installation.label
            if self._update_installation is not None
            else "none",
        )
        if web.active_hub is None:
            # Imgui raises what it finds wrong (see draw_guard), so it neither prints it as well,
            # in every frame, nor shows its tooltip for developers. The web mode sets its own.
            io = imgui.get_io()
            io.config_error_recovery_enable_debug_log = False
            io.config_error_recovery_enable_tooltip = False
        use_system_decimal_separator()
        self._apply_memory_use()
        # Programs and devices are left out of the garbage collections (see gc_pause), which
        # would otherwise stop the user interface for seconds now and then.
        keep_long_lived(True)
        # The parse cache keeps the evaluation trees too, as this code builds them.
        from xknxeditor.app.device_snapshot import code_fingerprint

        set_tree_code(code_fingerprint())
        # The first .knxproj export of a session uses what earlier ones computed.
        repeat_index_cache.folder = repeat_index_dir()
        self._can_launch_file_dialog(show_error=False)
        # In the browser UI, notes about downloads show as this app's toasts.
        if web.active_hub is not None:
            web.active_hub.notify = self._flash_toast
            web.active_hub.warn = self._warn_toast
            # The open project's files are not deleted from the browser.
            from editor_gui.web.files import held_open

            web.active_hub.file_in_use = lambda path: held_open(
                path,
                [self._project_service.path, self._project_service.working_path],
            )
            web.active_hub.project_file = lambda: self._project_service.path
            web.active_hub.copy_project = self._copy_for_download
        # Apply a previously extracted/saved signing key so exports are signed with it.
        if signing_key_store.apply_cached_key():
            self._log.info("signing key loaded")
        # Apply a previously extracted project-log (trace) key so comments decrypt on open.
        if trace_key_store.apply_cached_key():
            self._log.info("trace key loaded")
        self._register_editor()
        if self._update_installation is not None:
            self_update.remove_old_downloads(self._update_installation.staging_dir)
        # Best-effort check for a newer release on GitHub (unless the user disabled it).
        if self._update_check_enabled():
            self._start_update_check(manual=False)
        # With other editors running, the user is asked first (_render_running_editors_modal).
        if not self.running_editors:
            self._start_session()

    def _copy_for_download(self, dest: Path) -> None:
        """Write the open project as it is now to ``dest``, with the text of a field still being
        typed in. Called from the web server's threads: the field is read on the UI thread, which
        another thread's hold on the project would keep from storing it, so that is waited for."""
        project = self._project_service
        while not self._ui_executor.run(project.store_open_edits):
            with project.io_lock:  # until the other thread is done
                pass
        project.copy_to(dest)

    def block_bus_writes_this_start(self) -> None:
        """``--no-bus-writes``: nothing is written to the bus until the editor ends."""
        self.no_bus_writes = True
        self._connection_session.block_bus_writes_this_start()

    def tell_start_options(self, messages: list[str]) -> None:
        """Tell in the terminal and in the log what of the command line was not understood."""
        for message in messages:
            self._log.warning(message)
        # The log writes to the terminal too, but the packaged Windows app has none of its own.
        if messages and sys.stdout is session_log():
            cli.write_parent_console("\n".join(messages))

    def log_frames(self) -> None:
        """``--log-frames``: every frame exchanged with the KNX interface goes into the log."""
        self._log_service.log_frames()

    def _set_master(self, master: MasterData, info: MasterDataInfo) -> None:
        """Use ``master`` everywhere: the readers take it from the connection service each time."""
        self._connection_service.master = master
        self._master_info = info
        wake_frame()

    def _load_filled_products(self) -> None:
        """A new catalog was filled (on its worker thread): the devices of the open project that
        lacked their product load now."""
        if self._project_service.is_open:
            self._project_service.refresh_catalog_resolution(rebuild=True)
        wake_frame()

    def shutdown(self) -> None:
        self._save_layout_state()
        if self._registry is not None:
            self._registry.close()
        self._keep_awake.hold(False)
        # Stop the MCP server first so in-flight tool calls stop before the bus loop and project they
        # depend on are torn down.
        self._mcp.stop()
        self._catalog_plugin.stop_alternative()
        self._connection_session.shutdown()
        self._catalog_service.stop_filling()
        # Persist the group monitor while the project is still open (closing it flushes too).
        self._monitor_plugin.flush_current()
        untitled: Path | None = None
        if self._project_service.is_open:
            path = self._project_service.path
            untitled = path if self._project_service.is_untitled else None
            self._project_service.close()
            if path is not None:
                self._note_not_written_back(path)
        self._drop_unchanged_untitled()
        # The backup made when the project closed is written before the app ends.
        self._backups_plugin.shutdown()
        if untitled is not None and not untitled.exists():
            # Never changed, so it was removed: nobody misses its backup.
            exit_notes.settled(untitled, backup=True)

    def _note_not_written_back(self, path: Path) -> None:
        """Note for the next start that the project ``path``, closed at the exit, was not written
        back to its network drive: no frame shows it any more."""
        result = self._project_service.last_write_back
        if result not in ("failed", "conflict"):
            return
        damaged = self._project_service.damaged_copy
        kind = "conflict" if result == "conflict" else "not_written"
        if damaged is not None:
            kind = "damaged"
        error = self._project_service.last_write_back_error
        if not exit_notes.add(kind, path, error, damaged):
            self._log.warning(
                "that the project was not written back cannot be noted for the next start",
                project=str(path),
            )

    def get_all_panels(self) -> list[PanelDefinition]:
        panels: list[PanelDefinition] = []
        for plugin in self._plugins:
            panels.extend(plugin.panels)
        return panels
