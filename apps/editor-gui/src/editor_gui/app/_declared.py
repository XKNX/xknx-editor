from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections
    import threading
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from editor_gui import file_dialogs
    from editor_gui.app.product_import import _ProductRow  # pyright: ignore[reportPrivateUsage]
    from editor_gui.concurrency import MainThreadExecutor
    from editor_gui.instances import Instance, Registry
    from editor_gui.keep_awake import KeepAwake
    from editor_gui.master_data import MasterDataLoader
    from editor_gui.plugins.backups import BackupsPlugin
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog import CatalogService
    from editor_gui.plugins.connection.plugin import ConnectionPlugin
    from editor_gui.plugins.connection.service import ConnectionService
    from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
    from editor_gui.plugins.mcp import McpServerPlugin
    from editor_gui.plugins.project import ProjectPlugin, ProjectService
    from editor_gui.plugins.project.local_copy import Choice, LocalCopyConflict
    from editor_gui.plugins.project.operations_service import OperationsService
    from editor_gui.plugins.recover.plugin import RecoverPlugin
    from editor_gui.plugins.signing.plugin import SigningPlugin
    from editor_gui.portal_save import PortalSaveDialog
    from editor_gui.update_check import UpdateInfo
    from editor_gui.widgets.password_form import NewPasswordForm
    from editor_gui.widgets.text_selection import TextSelection
    from editor_gui.widgets.toasts import Toasts
    from xknxeditor.proj import (
        CompactResult,
        EtsDetection,
        EtsInstall,
        ExportResult,
        MyKnxSession,
        ProjectWriteError,
    )
    from xknxeditor.proj.core import project_store
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.import_notes import ImportLoss


class Declared:
    if TYPE_CHECKING:
        _about_requested: bool
        _backups_plugin: BackupsPlugin
        _bg_followups: collections.deque[Callable[[], None]]
        _bg_thread: threading.Thread | None
        _cache_checked: float
        _cache_has_files: bool
        _catalog_service: CatalogService
        _clear_cache_requested: bool
        _clear_cache_size: int
        _compact_analysis: CompactResult | None
        _compact_cancel: bool
        _compact_confirm_requested: bool
        _compact_result: CompactResult | None
        _compact_result_requested: bool
        _compact_session: int
        _connection_plugin: ConnectionPlugin
        _connection_service: ConnectionService
        _copy_conflict: tuple[LocalCopyConflict, Callable[[Choice], None]] | None
        _dongle_steps_wrapped: tuple[tuple[str, float], str]
        _editor_requests: collections.deque[dict[str, Any]]
        _elsewhere: tuple[str, list[Instance], str | None, str | None] | None
        _ets_accept_untested: bool
        _ets_backend_ok: bool
        _ets_detection: EtsDetection | None
        _ets_install: EtsInstall | None
        _ets_install_checked: bool
        _ets_is5: bool
        _ets_result: str | None
        _ets_result_requested: bool
        _exit_requested: bool
        _export_failure: tuple[str, str, bool] | None
        _export_failure_requested: bool
        _export_ga_export_dialog: file_dialogs.SaveFileDialog | None
        _export_ga_export_session: int
        _export_knxproj_default: str
        _export_knxproj_dialog: file_dialogs.SaveFileDialog | PortalSaveDialog | None
        _export_knxproj_session: int
        _export_method: str
        _export_pending: tuple[str, int] | None
        _export_preselect: bool
        _export_remove_unused: bool
        _export_schema: str
        _export_summary: ExportResult | None
        _export_summary_at: str
        _export_summary_incompat_rows: list[tuple[int, str]]
        _export_summary_path: str
        _export_summary_requested: bool
        _export_summary_schema: str
        _export_summary_session: int
        _export_summary_signer: Callable[[str, bytes, str], bytes | None] | None
        _file_dialog_error_requested: bool
        _file_dialog_install_command: str
        _file_dialog_missing: list[str]
        _file_dialogs_available: bool | None
        _finder_file: str | None
        _finder_file_waits: int
        _fresh_untitled: tuple[Path, bytes, str] | None
        _ga_export_empty_requested: bool
        _ga_export_options: dict[str, Any]
        _ga_export_options_requested: bool
        _ga_export_options_session: int
        _home_assistant_plugin: HomeAssistantPlugin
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
        _knxprod_msg: str | None
        _knxprod_result: str | None
        _last_export_path: str | None
        _log: Logger
        _master_loader: MasterDataLoader | None
        _mcp_error: str | None
        _mcp_host: str
        _mcp_plugin: McpServerPlugin
        _mcp_port: str
        _mcp_token: str
        _mirror_notice: str | None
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
        _network_consent_action: Callable[[], None] | None
        _network_consent_home: str | None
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
        _open_password_error: str | None
        _open_password_path: str | None
        _open_password_requested: bool
        _open_project_dialog: file_dialogs.OpenFileDialog | None
        _operations: OperationsService
        _overwrite_queue: list[tuple[str, Callable[[], None]]]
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
        _project_plugin: ProjectPlugin
        _project_service: ProjectService
        _projectstore_confirm: tuple[Path, str, int] | None
        _projectstore_dialog: file_dialogs.SelectFolderDialog | None
        _projectstore_format: project_store.StoreFormat
        _projectstore_session: int
        _read_only_notice: str | None
        _recover_plugin: RecoverPlugin
        _registry: Registry | None
        _save_as_dialog: file_dialogs.SaveFileDialog | None
        _save_as_session: int
        _save_project_dialog: file_dialogs.SaveFileDialog | None
        _session_started: bool
        _sign_title_w: float
        _signing_plugin: SigningPlugin
        _signing_warning_acknowledged: bool
        _signing_warning_pending: (
            tuple[str, int, Callable[[str, bytes, str], bytes | None] | None] | None
        )
        _toasts: Toasts
        _ui_executor: MainThreadExecutor
        _update_check_error: str
        _update_check_open_requested: bool
        _update_check_state: str | None
        _update_info: UpdateInfo | None
        _update_manual: bool
        _update_notes_selection: TextSelection
        _update_prompt_requested: bool
        _update_scope: str | None
        _update_thread: threading.Thread | None
        _url_files_dialog: file_dialogs.OpenFileDialog | None
        _url_folder_dialog: file_dialogs.SelectFolderDialog | None
        _url_input: str
        _url_prompt_requested: bool
        _vd_password: str
        _vd_password_requested: bool
        _vd_password_retry: Callable[[], None] | None
        no_connect: bool
        running_editors: list[Instance]
        startup_file: str | None
        startup_password_file: str | None

        def _add_recent(self, path: str) -> None: ...
        def _after_bg(self, fn: "Callable[[], None]") -> None: ...
        def _ask_project_password(
            self, prompt: str, then: Callable[[], None], cancel: Callable[[], None]
        ) -> None: ...
        def _ask_vd_password(self, retry: Callable[[], None]) -> None: ...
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
        def _choose_product_file(self) -> None: ...
        def _clear_import_prompt(self) -> None: ...
        def _count_idle_frames(self) -> None: ...
        def _do_export_ga_export(self, dest: str, session: int) -> None: ...
        def _do_export_knxproj(
            self,
            dest: str,
            session: int,
            signer: Callable[[str, bytes, str], bytes | None] | None = None,
        ) -> None: ...
        def _do_export_via_ets(
            self, dest: str, session: int, *, accept_untested: bool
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
        def _last_project_to_reopen(self) -> str | None: ...
        def _load_product(self, path: str) -> None: ...
        def _maybe_consent_then(
            self, home: str, action: Callable[[], None]
        ) -> None: ...
        def _maybe_overwrite_then(
            self,
            path: str,
            action: Callable[[], None],
            *,
            save_in_place_ok: bool = False,
            default_suffix: str | None = None,
            confirmed: bool = False,
        ) -> None: ...
        def _new_project(self) -> None: ...
        def _new_untitled_project(self) -> None: ...
        def _offer_cancel(self, cancel: threading.Event) -> None: ...
        def _open_feedback(self, url: str) -> None: ...
        def _open_folder(self, path: Path) -> None: ...
        def _open_last_project_enabled(self) -> bool: ...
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
        def _refuse_export(self, dest: str) -> None: ...
        def _refuse_save_as(self, path: str) -> None: ...
        def _register_editor(self) -> None: ...
        def _render_about_modal(self) -> None: ...
        def _render_clear_cache_modal(self) -> None: ...
        def _render_compact_modal(self) -> None: ...
        def _render_compact_result_modal(self) -> None: ...
        def _render_copy_conflict_modal(self) -> None: ...
        def _render_ets_result_modal(self) -> None: ...
        def _render_export_failure_modal(self) -> None: ...
        def _render_export_summary_modal(self) -> None: ...
        def _render_file_dialog_error_modal(self) -> None: ...
        def _render_ga_export_empty_modal(self) -> None: ...
        def _render_ga_export_options_modal(self) -> None: ...
        def _render_import_notes_modal(self) -> None: ...
        def _render_import_password_modal(self) -> None: ...
        def _render_knxprod_result_modal(self) -> None: ...
        def _render_myknx_sign_modal(self) -> None: ...
        def _render_network_consent_modal(self) -> None: ...
        def _render_new_password_modal(self) -> None: ...
        def _render_new_project_modal(self) -> None: ...
        def _render_open_password_modal(self) -> None: ...
        def _render_overwrite_modal(self) -> None: ...
        def _render_progress_modal(self) -> None: ...
        def _render_project_elsewhere_modal(self) -> None: ...
        def _render_projectstore_confirm_modal(self) -> None: ...
        def _render_running_editors_modal(self) -> None: ...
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
        def _run_bg(
            self,
            text: str,
            fn: "Callable[[], None]",
            *,
            cancel: threading.Event | None = None,
        ) -> None: ...
        def _save_as(self) -> None: ...
        def _save_mcp_settings(self, running: bool) -> None: ...
        def _set_export_method(self, method: str) -> None: ...
        def _set_export_schema(self, code: str) -> None: ...
        def _set_update_check_enabled(self, enabled: bool) -> None: ...
        def _show_not_saved(self, error: ProjectWriteError) -> None: ...
        def _start_compact_analysis(self) -> None: ...
        def _start_files_import(self, paths: list[str]) -> None: ...
        def _start_folder_import(self, folder: str) -> None: ...
        def _start_mcp(self, *, save: bool = True) -> None: ...
        def _start_session(self) -> None: ...
        def _start_update_check(self, *, manual: bool) -> None: ...
        def _stop_mcp(self) -> None: ...
        def _tick_runtime(self) -> None: ...
        def _undo(self) -> None: ...
        def _update_check_enabled(self) -> bool: ...
        def _warn_toast(self, text: str) -> None: ...
        def render_exit_modal(self) -> None: ...
        def set_progress(
            self, fraction: float | None, stage: str = "", *, note: str = ""
        ) -> None: ...
