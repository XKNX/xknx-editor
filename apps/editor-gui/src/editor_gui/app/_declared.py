from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from editor_gui import file_dialogs
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog import CatalogService
    from editor_gui.plugins.project import ProjectPlugin, ProjectService
    from editor_gui.plugins.signing.plugin import SigningPlugin
    from editor_gui.portal_save import PortalSaveDialog
    from xknxeditor.proj import EtsDetection, EtsInstall, ExportResult, MyKnxSession
    from xknxeditor.proj.core import project_store
    from xknxeditor.proj.core.import_notes import ImportLoss


class Declared:
    if TYPE_CHECKING:
        _catalog_service: CatalogService
        _dongle_steps_wrapped: tuple[tuple[str, float], str]
        _ets_accept_untested: bool
        _ets_backend_ok: bool
        _ets_detection: EtsDetection | None
        _ets_install: EtsInstall | None
        _ets_install_checked: bool
        _ets_is5: bool
        _ets_result: str | None
        _ets_result_requested: bool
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
        _ga_export_empty_requested: bool
        _ga_export_options: dict[str, Any]
        _ga_export_options_requested: bool
        _ga_export_options_session: int
        _import_ga_export_save_dialog: file_dialogs.SaveFileDialog | None
        _import_ga_export_source: str | None
        _import_notes: list[ImportLoss]
        _import_notes_intro: str
        _import_notes_requested: bool
        _installer_guid_dialog: file_dialogs.OpenFileDialog | None
        _knxprod_result: str | None
        _last_export_path: str | None
        _log: Logger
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
        _pending_store: tuple[Path, int] | None
        _progress_cancel: Callable[[], None] | None
        _progress_running: bool
        _project_plugin: ProjectPlugin
        _project_service: ProjectService
        _projectstore_confirm: tuple[Path, str, int] | None
        _projectstore_dialog: file_dialogs.SelectFolderDialog | None
        _projectstore_format: project_store.StoreFormat
        _projectstore_session: int
        _sign_title_w: float
        _signing_plugin: SigningPlugin
        _signing_warning_acknowledged: bool
        _signing_warning_pending: (
            tuple[str, int, Callable[[str, bytes, str], bytes | None] | None] | None
        )

        def _add_recent(self, path: str) -> None: ...
        def _begin_export_sign_prompt(self, dest: str, session: int) -> None: ...
        def _begin_progress(self, text: str) -> None: ...
        def _begin_projectstore_export(
            self, store_format: project_store.StoreFormat, session: int
        ) -> None: ...
        def _can_export_ga(self) -> bool: ...
        def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool: ...
        def _cancel_no_longer_possible(self) -> None: ...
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
        def _export_ga_export(self) -> None: ...
        def _export_knxproj(self) -> None: ...
        def _flash_toast(self, text: str) -> None: ...
        def _import_group_addresses(self) -> None: ...
        def _maybe_consent_then(
            self, home: str, action: Callable[[], None]
        ) -> None: ...
        def _open_folder(self, path: Path) -> None: ...
        def _prepare_projectstore_export(
            self, store: Path, installer_guid: str, session: int
        ) -> None: ...
        def _prompt_ga_export_dest(self, source: str) -> None: ...
        def _refuse_export(self, dest: str) -> None: ...
        def _render_ets_result_modal(self) -> None: ...
        def _render_export_failure_modal(self) -> None: ...
        def _render_export_summary_modal(self) -> None: ...
        def _render_ga_export_empty_modal(self) -> None: ...
        def _render_ga_export_options_modal(self) -> None: ...
        def _render_myknx_sign_modal(self) -> None: ...
        def _render_projectstore_confirm_modal(self) -> None: ...
        def _render_signing_key_modal(self) -> None: ...
        def _render_signing_warning_modal(self) -> None: ...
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
        def _set_export_method(self, method: str) -> None: ...
        def _set_export_schema(self, code: str) -> None: ...
        def _warn_toast(self, text: str) -> None: ...
        def set_progress(
            self, fraction: float | None, stage: str = "", *, note: str = ""
        ) -> None: ...
