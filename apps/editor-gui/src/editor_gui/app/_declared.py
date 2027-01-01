from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections
    import threading
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Any

    from editor_mcp import McpServerPlugin
    from editor_mcp.settings import McpSettings

    from editor_gui import file_dialogs
    from editor_gui.app.palette_search import PaletteItem, PaletteSearch
    from editor_gui.app.product_import import _ProductRow  # pyright: ignore[reportPrivateUsage]
    from editor_gui.dock_proportions import SectionProportions
    from editor_gui.integration_plugin import IntegrationPlugin
    from editor_gui.keep_awake import KeepAwake
    from editor_gui.late_views import LateViews
    from editor_gui.plugins.backups import BackupsPlugin
    from editor_gui.plugins.catalog import CatalogPlugin, CatalogService
    from editor_gui.plugins.connection.plugin import ConnectionPlugin
    from editor_gui.plugins.keyring import KeyringPlugin
    from editor_gui.plugins.logger import LogService
    from editor_gui.plugins.logger.plugin import LoggerPlugin
    from editor_gui.plugins.monitor import MonitorPlugin
    from editor_gui.plugins.project import ProjectPlugin, ProjectService
    from editor_gui.plugins.recover.plugin import RecoverPlugin
    from editor_gui.plugins.signing.plugin import SigningPlugin
    from editor_gui.portal_save import PortalSaveDialog
    from editor_gui.settings_window import SettingsWindow
    from editor_gui.theme import ThemeWindow
    from editor_gui.widgets.password_form import NewPasswordForm
    from editor_gui.widgets.text_selection import TextSelection
    from editor_gui.widgets.toasts import Toasts
    from xknxeditor.app.concurrency import MainThreadExecutor
    from xknxeditor.app.exit_notes import ExitNote
    from xknxeditor.app.export_outcome import ExportTarget
    from xknxeditor.app.instances import Instance, Registry
    from xknxeditor.app.master_data import MasterDataInfo
    from xknxeditor.app.plugins.base import Logger, PanelDefinition
    from xknxeditor.app.plugins.base.api import CountedWork
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.connection.session import ConnectionSession
    from xknxeditor.app.plugins.project.local_copy import (
        Choice,
        LocalCopyConflict,
        Newer,
    )
    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.app.runtime import FrameWork, Runtime
    from xknxeditor.app.self_update import Installation
    from xknxeditor.app.settings_model import SettingsPage
    from xknxeditor.app.update_check import UpdateInfo
    from xknxeditor.proj import (
        CompactResult,
        EtsDetection,
        ExportResult,
        MyKnxSession,
        NewerProject,
        ProjectWriteError,
    )
    from xknxeditor.proj.core import project_store
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.import_notes import ImportLoss
    from xknxeditor.proj.core.project_store_left_out import LeftOut


class Declared:
    if TYPE_CHECKING:
        _after_edits: tuple[Callable[[], None], ...]
        _about_requested: bool
        _backups_plugin: BackupsPlugin
        _bg_followups: collections.deque[Callable[[], None]]
        _short_tasks: collections.deque[tuple[int, Callable[[], None]]]
        _bg_thread: threading.Thread | None
        _cache_checked: float
        _cache_has_files: bool
        _catalog_plugin: CatalogPlugin
        _catalog_service: CatalogService
        _ai_app: str
        _clear_cache_requested: bool
        _clear_cache_size: int
        _compact_analysis: CompactResult | None
        _compact_cancel: bool
        _compact_confirm_requested: bool
        _compact_result: CompactResult | None
        _compact_result_requested: bool
        _compact_session: int
        _connection_plugin: ConnectionPlugin
        _logger_plugin: LoggerPlugin
        _connection_session: ConnectionSession
        _connection_service: ConnectionService
        _copy_conflict: tuple[LocalCopyConflict, Callable[[Choice], None]] | None
        _newer_project: tuple[NewerProject, Callable[[Newer], None]] | None
        _dongle_steps_wrapped: tuple[tuple[str, float], str]
        _editor_requests: collections.deque[dict[str, Any]]
        _elsewhere: tuple[str, list[Instance], str | None, str | None] | None
        _ets_accept_untested: bool
        _ets_add_to_store: bool
        _ets_replace_in_store: bool
        _ets_detection: EtsDetection | None
        _ets_install_checked: bool
        _ets_is5: bool
        _ets_result: str | None
        _ets_result_requested: bool
        _exit_notes: list[ExitNote]
        _exit_requested: bool
        _export_for_editor: bool
        _export_failure: tuple[str, str, bool] | None
        _export_failure_requested: bool
        _export_ga_export_dialog: file_dialogs.SaveFileDialog | None
        _export_ga_export_session: int
        _export_knxproj_default: str
        _export_knxproj_dialog: file_dialogs.SaveFileDialog | PortalSaveDialog | None
        _export_knxproj_session: int
        _export_method: str
        _export_method_ets5: str
        _export_pending: tuple[str, int] | None
        _export_remove_unused: bool
        _export_schema: str
        _export_summary: ExportResult | None
        _export_summary_at: str
        _export_summary_incompat_rows: list[tuple[int, str]]
        _export_summary_leave_out: list[str]
        _export_summary_left_out: list[tuple[int, str]]
        _export_summary_path: str
        _export_summary_requested: bool
        _export_summary_schema: str
        _export_summary_session: int
        _export_summary_target: ExportTarget
        _export_summary_signer: Callable[[str, bytes, str], bytes | None] | None
        _file_dialog_error_requested: bool
        _file_dialog_install_command: str
        _file_dialog_missing: list[str]
        _file_dialogs_available: bool | None
        _finder_file: str | None
        _finder_file_waits: int
        _focus_after_dialog: list[str]
        _form: str
        _form_since: float | None
        _fresh_untitled: tuple[Path, bytes, str] | None
        _ga_export_empty_requested: bool
        _ga_export_options: dict[str, Any]
        _ga_export_options_requested: bool
        _ga_export_options_session: int
        _gl_logged: bool
        _highlight_changes: bool
        _integrations: tuple[IntegrationPlugin, ...]
        _idle_frames: int
        _import_ga_export_save_dialog: file_dialogs.SaveFileDialog | None
        _import_ga_export_source: str | None
        _import_knxproj_dest: str | None
        _import_knxproj_save_dialog: file_dialogs.SaveFileDialog | None
        _import_knxproj_source: str | None
        _import_needs_password: bool
        _import_needs_project_password: bool
        _import_notes: list[ImportLoss]
        _import_notes_intro: str
        _import_notes_requested: bool
        _import_password: str
        _import_password_error: str | None
        _import_project_password: str | None
        _import_pw: str | None
        _import_rows: tuple[str, list[_ProductRow]] | None
        _import_rows_result: tuple[str, list[_ProductRow]] | None
        _import_thread: threading.Thread | None
        _installer_guid_dialog: file_dialogs.OpenFileDialog | None
        _keep_awake: KeepAwake
        _kept_tab: tuple[str, int] | None
        _keyring_plugin: KeyringPlugin
        _knxprod_msg: str | None
        _knxprod_result: str | None
        _language_question: str | None
        _last_export_path: str | None
        _last_input: float
        _log: Logger
        _log_service: LogService
        _manufacturer_hidden: bool
        _manufacturer_tabs: list[str]
        _master_info: MasterDataInfo | None
        _runtime: Runtime
        _frame_work: FrameWork
        _mcp: McpServerPlugin
        _mcp_config: McpSettings
        _mcp_error: str | None
        _menu_widths: dict[tuple[str, float], float]
        _mirror_notice: str | None
        _monitor_plugin: MonitorPlugin
        _myknx_2fa_prompt: bool
        _myknx_client_id: str
        _myknx_client_secret: str
        _myknx_login_error: str
        _myknx_login_thread: threading.Thread | None
        _myknx_oauth_dll_dialog: file_dialogs.OpenFileDialog | None
        _myknx_oauth_extract_error: str
        _myknx_oauth_extract_thread: threading.Thread | None
        _myknx_oauth_session: MyKnxSession | None
        _myknx_oauth_url: str
        _myknx_oauth_user_code: str
        _myknx_open_oauth_config: bool
        _myknx_password: str
        _myknx_products: list[tuple[str, str, bool]] | None
        _myknx_prompt_requested: bool
        _myknx_selected_pid: str
        _myknx_thread: threading.Thread | None
        _myknx_username: str
        _network_consent: tuple[str, str, str, Callable[[], None]] | None
        _network_consent_requested: bool
        _new_password_action: Callable[[str], None] | None
        _new_password_cancel: Callable[[], None] | None
        _new_password_form: NewPasswordForm
        _new_password_prompt: str | None
        _new_password_requested: bool
        _new_password_session: int | None
        _new_project_name: str
        _new_project_requested: bool
        _new_project_style: GroupAddressStyle
        _open_file_dialog: file_dialogs.OpenFileDialog | None
        _open_password: str
        _open_password_conflict: Choice | None
        _open_password_newer: Newer | None
        _open_password_error: str | None
        _open_password_path: str | None
        _open_password_requested: bool
        _open_project_dialog: file_dialogs.OpenFileDialog | None
        _operations: OperationsService
        _overwrite_queue: list[tuple[str, Callable[[], None], str]]
        _palette_focus: bool
        _palette_index: int
        _palette_open: bool
        _palette_project_items: tuple[tuple[int, int, str], list[PaletteItem]]
        _palette_search: PaletteSearch
        _palette_query: str
        _password_prompt_requested: bool
        _pending_store: tuple[Path, int] | None
        _product_widths: tuple[tuple[int, float], list[float]]
        _progress_cancel: Callable[[], None] | None
        _progress_fraction: float | None
        _progress_note: str
        _progress_requested: bool
        _progress_running: bool
        _progress_stage: str
        _progress_started_at: float
        _progress_text: str
        _project_log_hidden: bool
        _open_after_exit_notes: Callable[[], None] | None
        _project_plugin: ProjectPlugin
        _project_service: ProjectService
        _projectstore_confirm: tuple[Path, str, int] | None
        _projectstore_keys_confirm: tuple[Path, str, int] | None
        _projectstore_left_out_confirm: tuple[Path, str, int, list[LeftOut]] | None
        _projectstore_dialog: file_dialogs.SelectFolderDialog | None
        _projectstore_format: project_store.StoreFormat
        _projectstore_session: int
        _read_only_notice: str | None
        _recover_plugin: RecoverPlugin
        _registry: Registry | None
        _save_as_dialog: file_dialogs.SaveFileDialog | None
        _save_as_session: int
        _save_project_dialog: file_dialogs.SaveFileDialog | None
        _section_proportions: SectionProportions
        _session_started: bool
        _settings_page_list: list[SettingsPage] | None
        _settings_window: SettingsWindow
        _show_status_bar: bool
        _show_status_fps: bool
        _sign_title_w: float
        _signing_plugin: SigningPlugin
        _signing_warning_acknowledged: bool
        _signing_warning_pending: (
            tuple[
                str,
                int,
                Callable[[str, bytes, str], bytes | None] | None,
                Sequence[str],
            ]
            | None
        )
        _status_full: bool
        _status_reserved: float
        _stored_layout_replaced: bool
        _tab_order: list[str]
        _tab_order_from: int
        _tab_order_until: int
        _theme_window: ThemeWindow
        _late_views: LateViews
        _counts: tuple[tuple[int, int] | None, tuple[int, int]]
        _title_key: tuple[int, int] | None
        _title_name: str
        _toast_seen_ts: float
        _toasts: Toasts
        _unreachable_told: tuple[str, float] | None
        _ui_executor: MainThreadExecutor
        _update_check_error: str
        _update_check_open_requested: bool
        _update_check_state: str | None
        _update_info: UpdateInfo | None
        _update_installation: Installation | None
        _update_manual: bool
        _update_notes_selection: TextSelection
        _update_other_editors: bool
        _update_prompt_requested: bool
        _update_thread: threading.Thread | None
        _url_files_dialog: file_dialogs.OpenFileDialog | None
        _url_folder_dialog: file_dialogs.SelectFolderDialog | None
        _url_input: str
        _url_prompt_requested: bool
        _vd_password: str
        _vd_password_files: str
        _vd_password_given_up: Callable[[], None] | None
        _vd_password_requested: bool
        _vd_password_retry: Callable[[], None] | None
        _welcome_dismissed: bool
        _wide_layout: dict[str, Any]
        _wide_measured: float
        _wide_ratios: dict[str, float]
        bottom_expanded: bool
        no_bus_writes: bool
        no_connect: bool
        running_editors: list[Instance]
        startup_file: str | None
        startup_password_file: str | None

        def _add_recent(self, path: str) -> None: ...
        def _after_open_edit(
            self,
            then: Callable[[], None],
            *,
            keep_field: bool = False,
            resumable: bool = False,
        ) -> None: ...
        def _drop_open_edit(self) -> None: ...
        def _finish_open_edits(self) -> None: ...
        def _resume_open_edit(self) -> None: ...
        def _after_bg(self, fn: "Callable[[], None]") -> None: ...
        def _apply_memory_use(self) -> None: ...
        def _ask_project_password(
            self, prompt: str, then: Callable[[], None], cancel: Callable[[], None]
        ) -> None: ...
        def _ask_vd_password(
            self,
            retry: Callable[[], None],
            given_up: Callable[[], None] | None = None,
            files: Sequence[str] = (),
        ) -> None: ...
        def _begin_export_sign_prompt(self, dest: str, session: int) -> None: ...
        def _begin_progress(self, text: str) -> None: ...
        def _begin_projectstore_export(
            self, store_format: project_store.StoreFormat, session: int
        ) -> None: ...
        def _cache_holds_files(self) -> bool: ...
        def _can_compact(self) -> bool: ...
        def _can_export_ga(self) -> bool: ...
        def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool: ...
        def _can_redo(self) -> bool: ...
        def _can_run_bg(self) -> bool: ...
        def _can_undo(self) -> bool: ...
        def _cancel_no_longer_possible(self) -> None: ...
        def _choose_language(self, code: str, *, ask: bool = True) -> None: ...
        def _choose_product_file(self) -> None: ...
        def _clear_import_prompt(self) -> None: ...
        def _context_help_setting(self) -> tuple[str, bool]: ...
        def _count_idle_frames(self) -> None: ...
        def _do_export_ga_export(self, dest: str, session: int) -> None: ...
        def _do_export_knxproj(
            self,
            dest: str,
            session: int,
            signer: Callable[[str, bytes, str], bytes | None] | None = None,
            leave_out: Sequence[str] = (),
        ) -> None: ...
        def _do_export_via_ets(
            self,
            dest: str,
            session: int,
            *,
            accept_untested: bool,
            add_to_store: bool = False,
            replace: bool = False,
        ) -> None: ...
        def _do_import_ga_export(self, source: str, dest: str) -> None: ...
        def _do_import_knxproj(self, source: str, dest: str) -> None: ...
        def _do_new_project(self, path: str) -> None: ...
        def _do_open_project(
            self,
            path: str,
            *,
            open_anyway: bool = False,
            password_file: str | None = None,
            password: str | None = None,
        ) -> None: ...
        def _do_save_as(self, path: str, session: int) -> None: ...
        def _drop_unchanged_untitled(self) -> None: ...
        def _exit(self) -> None: ...
        def _export_ga_export(self) -> None: ...
        def _export_knxproj(self) -> None: ...
        def _flash_toast(self, text: str) -> None: ...
        def _handle_editor_requests(self) -> None: ...
        def _import_group_addresses(self) -> None: ...
        def _keep_section_shares(self) -> None: ...
        def _keep_selected_tab(self) -> None: ...
        def _last_project_to_reopen(self) -> str | None: ...
        def _load_product(self, *paths: str) -> None: ...
        def _maybe_consent_then(
            self,
            home: str,
            action: Callable[[], None],
            choose_again: Callable[[], None] | None = None,
        ) -> None: ...
        def _maybe_overwrite_then(
            self,
            path: str,
            action: Callable[[], None],
            *,
            save_in_place_ok: bool = False,
            confirmed: bool = False,
            prompt: str | None = None,
        ) -> None: ...
        def _maybe_replace_project(
            self,
            path: str,
            action: Callable[[], None],
            *,
            save_in_place_ok: bool = False,
        ) -> None: ...
        @staticmethod
        def _mcp_managed_text() -> str: ...
        def _mcp_url(self) -> str: ...
        def _new_project(self) -> None: ...
        def _new_untitled_project(self) -> None: ...
        def _offer_cancel(self, cancel: threading.Event) -> None: ...
        def _open_feedback(self, url: str) -> None: ...
        def _open_folder(self, path: Path) -> None: ...
        def _open_last_project_enabled(self) -> bool: ...
        def _open_palette(self) -> None: ...
        def _progress_in_front(self) -> bool: ...
        def _ask_load_from_url(self) -> None: ...
        def _open_project(self) -> None: ...
        def _operations_pending(self) -> bool: ...
        def _poll_background(self) -> None: ...
        def _poll_bg(self) -> None: ...
        def _poll_dialogs(self) -> None: ...
        def _poll_import(self) -> None: ...
        def _prepare_projectstore_export(
            self, store: Path, installer_guid: str, session: int
        ) -> None: ...
        def _prepare_views(self) -> None: ...
        def _prompt_ga_export_dest(self, source: str) -> None: ...
        def _prompt_import_dest(self, source: str) -> None: ...
        def _recent_files(self) -> list[str]: ...
        def _redo(self) -> None: ...
        def _refresh_dock_titles(self) -> None: ...
        def _refuse_export(self, dest: str) -> None: ...
        def _refuse_save_as(self, path: str) -> None: ...
        def _register_editor(self) -> None: ...
        def _render_about_modal(self) -> None: ...
        def _render_clear_cache_modal(self) -> None: ...
        def _render_command_palette(self) -> None: ...
        def _render_compact_modal(self) -> None: ...
        def _render_compact_result_modal(self) -> None: ...
        def _render_copy_conflict_modal(self) -> None: ...
        def _render_newer_project_modal(self) -> None: ...
        def _render_ets_result_modal(self) -> None: ...
        def _render_exit_notes_modal(self) -> None: ...
        def _render_export_failure_modal(self) -> None: ...
        def _render_export_summary_modal(self) -> None: ...
        def _render_file_dialog_error_modal(self) -> None: ...
        def _render_ga_export_empty_modal(self) -> None: ...
        def _render_ga_export_options_modal(self) -> None: ...
        def _render_import_failure_modal(self) -> None: ...
        def _render_import_notes_modal(self) -> None: ...
        def _render_import_password_modal(self) -> None: ...
        def _render_knxprod_result_modal(self) -> None: ...
        def _render_language_question(self) -> None: ...
        def _render_mcp_error(self) -> None: ...
        def _render_mcp_status_row(self, running: bool) -> None: ...
        def _render_myknx_sign_modal(self) -> None: ...
        def _render_network_consent_modal(self) -> None: ...
        def _render_new_password_modal(self) -> None: ...
        def _render_new_project_modal(self) -> None: ...
        def _render_open_password_modal(self) -> None: ...
        def _render_overwrite_modal(self) -> None: ...
        def _render_progress_modal(self) -> None: ...
        def _render_project_elsewhere_modal(self) -> None: ...
        def _render_projectstore_confirm_modal(self) -> None: ...
        def _render_projectstore_keys_modal(self) -> None: ...
        def _render_projectstore_left_out_modal(self) -> None: ...
        def _render_running_editors_modal(self) -> None: ...
        def _render_settings_dialogs(self) -> None: ...
        def _render_signing_key_modal(self) -> None: ...
        def _render_signing_warning_modal(self) -> None: ...
        def _render_update_check_modal(self) -> None: ...
        def _render_update_modal(self) -> None: ...
        def _render_url_prompt_modal(self) -> None: ...
        def _render_vd_password_modal(self) -> None: ...
        def _request_new_password(
            self,
            action: Callable[[str], None],
            cancel: Callable[[], None],
            prompt: str | None = None,
            *,
            session: int | None = None,
        ) -> None: ...
        def _resolve_installer_guid_then_export(
            self, store: Path, session: int
        ) -> None: ...
        def _restore_default_layout(self) -> None: ...
        def _restore_hidden_tabs(self) -> None: ...
        def _run_bg(
            self,
            text: str,
            fn: "Callable[[], None]",
            *,
            cancel: threading.Event | None = None,
            ask_on_exit: bool = True,
        ) -> None: ...
        def _run_counted(self, text: str, fn: CountedWork) -> None: ...
        def _run_short(self, text: str, fn: Callable[[], None]) -> None: ...
        def _save_as(self) -> None: ...
        def _save_layout_state(self) -> None: ...
        def _set_context_help(self, shown: bool) -> None: ...
        def _set_export_method(
            self, method: str, target: ExportTarget = ...
        ) -> None: ...
        def _set_export_target(self, target: ExportTarget) -> None: ...
        def _set_export_schema(self, code: str) -> None: ...
        def _set_highlight_changes(self, shown: bool) -> None: ...
        def _set_theme(self, name: object) -> None: ...
        def _set_update_check_enabled(self, enabled: bool) -> None: ...
        def _settings_pages(self) -> list[SettingsPage]: ...
        def _settle_tab_order(self) -> None: ...
        def _show_not_saved(self, error: ProjectWriteError) -> None: ...
        def _showing_product_import(
            self, cancel: threading.Event | None = None
        ) -> AbstractContextManager[None]: ...
        def _start_compact_analysis(self) -> None: ...
        def _start_files_import(self, paths: list[str]) -> None: ...
        def _start_folder_import(self, folder: str) -> None: ...
        def _start_mcp(self, *, save: bool = True) -> None: ...
        def _start_session(self) -> None: ...
        def _start_update_check(self, *, manual: bool) -> None: ...
        def _take_finish_update(self) -> Callable[[bool], None] | None: ...
        def _stop_mcp(self) -> None: ...
        def _switch_language(self, code: str, product: str | None) -> None: ...
        def _switch_product_language(self, code: str) -> None: ...
        def _sync_device_section(self) -> None: ...
        def _sync_project_log(self) -> None: ...
        def _toggle_bottom_expanded(self) -> None: ...
        def _ui_busy(self) -> bool: ...
        def _undo(self) -> None: ...
        def _update_check_enabled(self) -> bool: ...
        def _update_web_layout(self) -> None: ...
        def _warn_toast(self, text: str) -> None: ...
        def get_all_panels(self) -> list[PanelDefinition]: ...
        def confirm_exit(self) -> bool: ...
        def _ask_before_exit(self) -> bool: ...
        def _exit_now(self) -> None: ...
        def render_exit_modal(self) -> None: ...
        def set_progress(
            self, fraction: float | None, stage: str = "", *, note: str = ""
        ) -> None: ...
