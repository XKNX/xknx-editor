import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd
from sqlalchemy.orm import Session

from editor_gui import file_dialogs, web
from editor_gui.app._declared import Declared
from editor_gui.app.export_ways import outcome_color, stored_way
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    dialog_room,
    end_dialog,
    keep_dialog_open,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.fonts import heading
from editor_gui.widgets.text_util import human_size
from xknxeditor.app import __version__, running_tasks
from xknxeditor.app.cache import helper_build_dir
from xknxeditor.app.export_outcome import (
    ExportTarget,
    export_target,
    result_outcome,
    through_ets,
)
from xknxeditor.app.export_snapshot import OtherProjectOpen, capture_export
from xknxeditor.app.file_names import file_name
from xknxeditor.app.import_note_texts import notes_intro
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    collect_manufacturer_bundle,
)
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.schema_products import devices_of_manufacturers
from xknxeditor.app.settings import config_dir, load_settings, save_settings
from xknxeditor.proj import (
    EtsExportError,
    ExportCancelled,
    InvalidProjectPassword,
    MyKnxError,
    ProjectPasswordRequired,
    ets5_local_sign,
    ets_local_add,
    ets_local_sign,
    export_knxproj,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core import project_store
from xknxeditor.proj.core.compact import device_products
from xknxeditor.proj.core.control_characters import CleanedText, UnwritableText
from xknxeditor.proj.core.damaged_files import DamagedProductFiles, imported_members
from xknxeditor.proj.core.knxproj_export import ExportResult, heal_extra_files
from xknxeditor.proj.core.manufacturer_xml import (
    combine_product_members,
    merge_members,
)
from xknxeditor.proj.core.missing_products import MissingProduct
from xknxeditor.proj.core.packed_members import PackedMembers
from xknxeditor.proj.core.product_data import stored_members
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.core.project_store_exchange import (
    ProjectFolderInUse,
    ProjectInTwoPlaces,
    ProjectNotPutBack,
    restore_interrupted_exports,
)
from xknxeditor.proj.core.project_store_left_out import (
    SINGLE_KINDS,
    LeftOut,
    LeftOutGroup,
    LeftOutKind,
)
from xknxeditor.proj.core.project_store_serialize import (
    MissingStoreReferences,
    next_free_pid,
    store_pid_exists,
    write_project_store,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Installation, Project


def _bullet_list(list_id: str, labels: Sequence[str]) -> None:
    """A list in a dialog. Only the list scrolls when it is long: the dialog with its buttons stays
    on screen."""
    line_h = imgui.get_text_line_height_with_spacing()
    height = min(len(labels) * line_h, dialog_room(3 * line_h / px(1.0)))
    imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
    if imgui.begin_child(
        list_id, imgui.ImVec2(0.0, height), imgui.ChildFlags_.auto_resize_x
    ):
        for label in labels:
            imgui.bullet_text(label)
    imgui.end_child()
    imgui.pop_style_color()


# How many of the texts with control characters a message names, and the window after an export
# (the log has them all).
_TEXTS_NAMED = 5
_TEXTS_LISTED = 200


def cleaned_notice(cleaned: Sequence[CleanedText]) -> str:
    """What an export changed in the texts of the project, for a message without a list."""
    texts = [f'"{text}"' for text in cleaned[:_TEXTS_NAMED]]
    if len(cleaned) > _TEXTS_NAMED:
        texts.append("…")
    return f"{S.EXPORT_CLEANED_TEXTS} {', '.join(texts)}"


def left_out_notice(left_out: Sequence[LeftOut]) -> str:
    """What an export to the project store leaves out, in groups with the numbers."""
    groups: list[str] = []
    for group in LeftOutGroup:
        rows = [
            f"- {S.PROJECTSTORE_LEFT_OUT_KINDS[entry.kind]}"
            + ("" if entry.kind in SINGLE_KINDS else f" ({entry.count})")
            for entry in left_out
            if entry.kind.group is group
        ]
        if rows:
            groups.append("\n".join([S.PROJECTSTORE_LEFT_OUT_GROUPS[group], *rows]))
    return "\n\n".join(groups)


def missing_products_notice(missing: Sequence[MissingProduct]) -> str:
    """The devices whose product the exported file lacks, for a message."""
    devices = "\n".join(f"- {product}" for product in missing)
    return f"{S.EXPORT_SUMMARY_NO_PRODUCT(len(missing))}\n{devices}"


def _missing_reason(result: ExportResult) -> str:
    """Why a file that refers to missing product data is not usable, with the devices."""
    reason = S.EXPORT_FAILED_MISSING.format(
        references=", ".join(result.missing_references)
    )
    if result.missing_products:
        reason += f"\n\n{missing_products_notice(result.missing_products)}"
    return reason


def _failure_reason(error: Exception) -> str:
    if isinstance(error, UnwritableText) and error.values:
        values = "\n".join(str(value) for value in error.values[:_TEXTS_NAMED])
        more = "\n…" if len(error.values) > _TEXTS_NAMED else ""
        return f"{S.EXPORT_FAILED_CONTROL_CHARACTERS}\n\n{values}{more}"
    if isinstance(error, DamagedProductFiles):
        files = "\n".join(error.files[:_TEXTS_NAMED])
        more = "\n…" if len(error.files) > _TEXTS_NAMED else ""
        reason = S.EXPORT_FAILED_DAMAGED_FILES(len(error.files))
        return f"{reason}\n\n{files}{more}"
    if isinstance(error, ProjectFolderInUse):
        return S.PROJECTSTORE_IN_USE.format(folder=error.folder)
    if isinstance(error, ProjectNotPutBack):
        return S.PROJECTSTORE_NOT_PUT_BACK.format(folder=error.folder)
    if isinstance(error, ProjectInTwoPlaces):
        return S.PROJECTSTORE_IN_TWO_PLACES.format(folder=error.folder)
    return str(error) or type(error).__name__


def _projectstore_dir(store_format: project_store.StoreFormat) -> Path:
    """Default project store for ``store_format``: %ProgramData%\\KNX\\ETS{5,6}\\ProjectStore."""
    base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(base) / "KNX" / store_format.app_dir / "ProjectStore"


class KnxprojExportMixin(Declared):
    def _export_knxproj(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        # The project's name, as a file name.
        info = self._project_service.get_project_metadata()
        name = file_name(info.name) if info is not None else ""
        default = f"{name or 'project'}.knxproj"
        self._export_knxproj_default = default
        self._export_knxproj_session = self._project_service.download_generation
        # On Linux the file-type list is the ETS version. The portal returns which
        # entry was confirmed; ETS 6 is the initial selection.
        if sys.platform == "linux" and web.active_hub is None:
            ets6 = S.FILE_DIALOG_ETS6_FILTER
            ets5 = S.FILE_DIALOG_ETS5_FILTER
            self._export_knxproj_dialog = PortalSaveDialog(
                S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
                default,
                [(ets6, "*.knxproj"), (ets5, "*.knxproj")],
                current=ets5 if self._export_schema == "20" else ets6,
            )
            return
        self._export_knxproj_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
            default,
            [S.FILE_DIALOG_KNXPROJ_FILTER, "*.knxproj", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _refuse_export(self, dest: str) -> None:
        """Say that nothing was exported to ``dest``: the project it was chosen for is not open
        any more."""
        text = S.EXPORT_OTHER_PROJECT.format(path=dest)
        self._log.warning(
            "export refused: another project is open", path=dest, told=text
        )
        self._warn_toast(text)

    def _do_export_knxproj(
        self,
        dest: str,
        session: int,
        signer: Callable[[str, bytes, str], bytes | None] | None = None,
        leave_out: Sequence[str] = (),
    ) -> None:
        """Export the project of ``session`` to ``dest`` on a worker thread, not one opened since
        the file was asked for.

        The devices of the manufacturers ``leave_out`` (``M-XXXX``) are missing in the file; the
        open project keeps them.

        When ``signer`` is given (the MyKnx certificate signer), the export also requests a project
        certificate and embeds it. Runs off the UI thread because signing does blocking network I/O.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        # Warn once per session before signing with a placeholder key: the folder signature would
        # be invalid and ETS rejects the import. Defer this export until the warning is confirmed.
        # A file that is not for ETS needs no key.
        target = export_target(self._export_schema, self._export_for_editor)
        if (
            target is not ExportTarget.EDITOR
            and signing_key_is_placeholder()
            and not self._signing_warning_acknowledged
        ):
            self._signing_warning_pending = (dest, session, signer, leave_out)
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service, session
            )
        except OtherProjectOpen:
            self._refuse_export(dest)
            return
        except Exception as e:
            self._log.error("export preparation failed", path=dest, error=str(e))
            self._show_export_failure(dest, _failure_reason(e))
            return
        remove_unused = self._export_remove_unused
        schema = self._export_schema
        # Set by the progress window's Cancel; the export stops at its next step.
        cancel_requested = threading.Event()

        def stage(text: str) -> None:
            if not cancel_requested.is_set():
                self.set_progress(None, text)

        # The signer shows its step in the progress window.
        certificate_signer: Callable[[str, bytes, str], bytes | None] | None = None
        if signer is not None:
            sign = signer

            def sign_with_stage(pid: str, signature: bytes, name: str) -> bytes | None:
                stage(S.EXPORT_STAGE_CERTIFICATE)
                return sign(pid, signature, name)

            certificate_signer = sign_with_stage

        def cancel_export() -> None:
            cancel_requested.set()
            self.set_progress(None, S.EXPORT_STAGE_CANCELLING)

        def _run() -> None:
            try:
                _export()
            finally:
                self._progress_running = False
                prepared.finish(self._ui_executor)

        def _export() -> None:
            self._log.debug(
                "export knxproj",
                dest=dest,
                schema=schema,
                signed=signer is not None,
                remove_unused_products=remove_unused,
                left_out=", ".join(leave_out),
            )
            try:
                left_out = prepared.leave_out(leave_out) if leave_out else []
                inputs = prepared.evaluate(cancel_requested, self.set_progress)
                stage(S.EXPORT_STAGE_BUNDLE)
                result = export_knxproj(
                    prepared.source,
                    Path(dest),
                    password=prepared.password,
                    schema=schema,
                    catalog_sources=partial(
                        prepared.catalog_sources,
                        log=self._log,
                        on_collected=lambda: stage(S.EXPORT_STAGE_WRITE),
                    ),
                    # The current signed master, cached with the app's master data for exports
                    # without a download.
                    fetch_master=True,
                    master_cache_dir=config_dir(),
                    certificate_signer=certificate_signer,
                    remove_unused_products=remove_unused,
                    cancelled=cancel_requested.is_set,
                    module_arguments=inputs.module_arguments,
                    group_object_trees=inputs.group_object_trees,
                    outdated_couplers=inputs.outdated_couplers,
                    binary_data_transform=binary_data_for_export,
                    editor_version=__version__,
                )
                used_schema = result.schema
                self._last_export_path = dest
                file_dialogs.saved(dest)
                # Read from what was exported, another project may be open by now.
                incompatible = result.schema_incompatible_products
                self._export_summary_incompat_rows = (
                    devices_of_manufacturers(prepared.source, incompatible)
                    if incompatible
                    else []
                )
                self._export_summary_left_out = left_out
                self._export_summary_leave_out = [*leave_out, *incompatible]
                self._export_summary_session = session
                self._export_summary_target = target
                # Report the schema actually written (it follows the device product data, so it may
                # differ from the selection -- e.g. project/20 when the catalog is schema-20-era).
                labels = {
                    "14": "ETS4",
                    "20": "ETS5/6 (project/20)",
                    "22": "ETS6",
                    "23": "ETS6 (project/23)",
                }
                # An export that references manufacturer data missing from the bundle is not a
                # usable archive (ETS aborts the import); do not report it as a success. The error
                # below surfaces the reason. Otherwise show the success summary window (set state
                # here on the worker thread; the modal opens on the next UI frame via the flag).
                if not result.missing_references:
                    self._export_summary = result
                    self._export_summary_path = dest
                    self._export_summary_schema = labels.get(
                        used_schema, f"project/{used_schema}"
                    )
                    self._export_summary_at = date_time_text(datetime.now())
                    self._export_summary_signer = signer
                    self._export_summary_requested = True
                if result.import_notes:
                    # Remind the user what the source .knxproj carried that this export omits. Set
                    # state here (worker thread); the modal opens on the next UI frame via the flag.
                    self._import_notes = result.import_notes
                    self._import_notes_intro = notes_intro(
                        result.import_notes, exported=True
                    )
                    self._import_notes_requested = True
                self._log.info(
                    "project exported", path=dest, certificate=result.certificate
                )
                if result.product_prune is not None:
                    self._log.info(
                        "export: unused product data left out",
                        applications=len(result.product_prune.application_programs),
                        manufacturers=len(result.product_prune.manufacturers),
                        size_before=result.product_prune.size_before,
                        size_after=result.product_prune.size_after,
                    )
                if result.unverifiable_folders:
                    # The export succeeded, but the file order of one or more folders depends on
                    # characters we have no Windows-NLS sort key for, so their signature is a
                    # best-effort one. Surface as an error log record -> the toast system alerts the
                    # user; the export-complete window names the files.
                    self._log.error(
                        "export: folders without a verifiable signature; ETS may reject the import",
                        folders=", ".join(result.unverifiable_folders),
                        files=", ".join(result.unverifiable_files),
                        path=dest,
                    )
                if result.missing_references:
                    # The installation references manufacturer data absent from the bundle; the
                    # import converter aborts with "The given key was not present in the dictionary".
                    # Surface as an error log record -> the toast system alerts the user.
                    self._log.error(
                        "export: references missing from the manufacturer bundle; ETS will reject "
                        "the import (add the missing product to the catalog)",
                        references=", ".join(result.missing_references),
                        path=dest,
                        shown="dialog",
                    )
                    self._show_export_failure(
                        dest,
                        _missing_reason(result),
                        heading=S.EXPORT_FAILED_NOT_IMPORTABLE,
                    )
                if result.schema_incompatible_products:
                    # A product is only available at a newer schema than the chosen ETS version
                    # (e.g. an ETS6 product in an ETS5 export). The target ETS rejects the whole
                    # archive as "created with a newer version". Logged here; the export-complete
                    # window shows the warning and offers to export without the device(s).
                    self._log.error(
                        "export: products have no data for the chosen ETS version; that ETS will "
                        "reject the import (export without these devices, or for the newer ETS)",
                        products=", ".join(result.schema_incompatible_products),
                        path=dest,
                    )
                    # Ensure the export-complete window opens even if it was gated out above.
                    self._export_summary = result
                    self._export_summary_path = dest
                    self._export_summary_schema = labels.get(
                        used_schema, f"project/{used_schema}"
                    )
                    self._export_summary_at = date_time_text(datetime.now())
                    self._export_summary_signer = signer
                    self._export_summary_requested = True
            except ExportCancelled:
                self._log.info("export cancelled", path=dest)
                self._flash_toast(S.EXPORT_CANCELLED)
            except MyKnxError as e:
                # Clean, actionable text goes to the toast (error=); full server detail + HTTP
                # status stay in the Log record for debugging.
                self._log.error(
                    "export signing failed",
                    path=dest,
                    error=e.user_message,
                    status=e.status,
                    detail=e.detail,
                    exception=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, e.user_message, signing=True)
            except (
                Exception
            ) as e:  # OSError/ValueError from export, or other HTTP errors
                self._log.error(
                    "export failed",
                    path=dest,
                    error=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, _failure_reason(e))

        try:
            self._begin_progress(S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name))
            self._progress_cancel = cancel_export
            self._myknx_thread = running_tasks.start(
                S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name),
                _run,
                name="project-export",
            )
        except Exception as e:
            self._progress_running = False
            prepared.cleanup()
            self._log.error("export start failed", path=dest, error=str(e))
            self._show_export_failure(dest, _failure_reason(e))

    def _show_export_failure(
        self,
        dest: str,
        reason: str,
        signing: bool = False,
        heading: str | None = None,
    ) -> None:
        """Open the Export Failed window for ``dest`` with ``reason`` on the next frame (called on
        the export worker thread). ``heading`` (with ``{name}``) defaults to "could not be
        exported"."""
        name = Path(dest).name
        text = (heading or S.EXPORT_FAILED_TEXT).format(name=name)
        self._export_failure = (text, reason, signing)
        self._export_failure_requested = True

    def _show_ets_result(self, message: str) -> None:
        """Open the Export Complete window for an ETS export with ``message`` on the next frame
        (called on the export worker thread), instead of a toast."""
        self._ets_result = message
        self._ets_result_requested = True

    def _set_export_schema(self, code: str) -> None:
        """Set and persist the .knxproj export schema (ETS version format), so it sticks."""
        self._set_export_target(export_target(code, False))

    def _set_export_target(self, target: ExportTarget) -> None:
        """Set and persist what an export is for. A file for the editor has the ETS 6 format."""
        self._export_schema = "20" if target is ExportTarget.ETS5 else "23"
        self._export_for_editor = target is ExportTarget.EDITOR
        data = load_settings("app")
        data["export_schema"] = self._export_schema
        data["export_for_editor"] = self._export_for_editor
        save_settings("app", data)

    def _set_export_method(
        self, method: str, target: ExportTarget = ExportTarget.ETS6
    ) -> None:
        """Set and persist the preferred way to export for ``target``; empty = by availability."""
        method = stored_way(method, target)
        ets5 = target is ExportTarget.ETS5
        if method == (self._export_method_ets5 if ets5 else self._export_method):
            return
        if ets5:
            self._export_method_ets5 = method
        else:
            self._export_method = method
        data = load_settings("app")
        data["export_method_ets5" if ets5 else "export_method"] = method
        save_settings("app", data)

    def _ets_projectstore_dir(self, store_format: project_store.StoreFormat) -> Path:
        return _projectstore_dir(store_format)

    def _begin_projectstore_export(
        self, store_format: project_store.StoreFormat, session: int
    ) -> None:
        """Resolve the ProjectStore folder for ``store_format`` (default, else ask), then export
        the project of ``session``."""
        self._projectstore_format = store_format
        store = self._ets_projectstore_dir(store_format)
        if store.parent.exists():
            self._resolve_installer_guid_then_export(store, session)
        else:
            # ETS not at the default location (or non-Windows): ask the user for the store folder.
            ets = "ETS 5" if store_format is project_store.StoreFormat.ETS5 else "ETS 6"
            self._projectstore_session = session
            self._projectstore_dialog = file_dialogs.select_folder(
                S.MYKNX_DONGLE_PICK_STORE.format(ets=ets),
                "",
                offer_download=True,
            )

    def _resolve_installer_guid_then_export(self, store: Path, session: int) -> None:
        """Resolve the target ETS installation GUID (read it locally, else let the user pick it)."""
        if self._project_service.download_generation != session:
            # Not asked for the GUID first.
            self._refuse_export(str(store))
            return
        guid = project_store.read_installer_guid(self._projectstore_format, store=store)
        if guid:
            self._prepare_projectstore_export(store, guid, session)
        else:
            # The .store descriptor binds the project to the target ETS installation; on a machine
            # without ETS (e.g. a Mac exporting for a Windows ETS), ask for the installer.guid file
            # copied from that ETS version's %ProgramData%/KNX/ETS{5,6}/Installer. ETS 5 and ETS 6
            # do not share a GUID.
            self._pending_store = (store, session)
            self._installer_guid_dialog = file_dialogs.open_file(
                S.MYKNX_DONGLE_PICK_INSTALLER,
                "",
                [
                    S.MYKNX_DONGLE_INSTALLER_FILTER,
                    "installer.guid *.guid",
                    S.FILE_DIALOG_ALL_FILES,
                    "*",
                ],
            )

    def _prepare_projectstore_export(
        self, store: Path, installer_guid: str, session: int
    ) -> None:
        """Export now, or ask first when the export leaves out parts of the project."""
        if self._project_service.download_generation != session:
            self._refuse_export(str(store))
            return
        try:
            left_out = self._project_service.left_out_of_store()
        except Exception as e:
            self._log.error(
                "ProjectStore export preparation failed", error=str(e), shown="dialog"
            )
            self._show_export_failure(str(store), _failure_reason(e))
            return
        if left_out:
            self._projectstore_left_out_confirm = (
                store,
                installer_guid,
                session,
                left_out,
            )
        else:
            self._ask_about_projectstore_keys(store, installer_guid, session)

    def _ask_about_projectstore_keys(
        self, store: Path, installer_guid: str, session: int
    ) -> None:
        """Export now, or ask first when the project password protects group keys: the export has
        them in the clear."""
        if (
            self._project_service.project_password is not None
            and self._project_service.has_group_keys()
        ):
            self._projectstore_keys_confirm = (store, installer_guid, session)
        else:
            self._choose_projectstore_folder(store, installer_guid, session)

    def _choose_projectstore_folder(
        self, store: Path, installer_guid: str, session: int
    ) -> None:
        """Export now, or ask the user when a folder for this project id already exists."""
        try:
            # Before the question, as a project that an interrupted export left aside exists too.
            restore_interrupted_exports(store)
        except OSError as e:
            self._log.error(
                "ProjectStore export preparation failed", error=str(e), shown="dialog"
            )
            self._show_export_failure(str(store), _failure_reason(e))
            return
        pid = self._project_service.pid
        if pid is not None and store_pid_exists(store, pid):
            # Let the user decide: replace that folder or write a separate, renamed copy.
            self._projectstore_confirm = (store, installer_guid, session)
        else:
            self._export_to_ets6_projectstore(
                store, installer_guid, session, create_copy=False
            )

    def _export_to_ets6_projectstore(
        self, store: Path, installer_guid: str, session: int, *, create_copy: bool
    ) -> None:
        """Write the ``P-XXXX`` store folder of the project of ``session`` into ``store``,
        not that of one opened since the export was chosen.

        The shape follows ``self._projectstore_format``: ETS 5 and ETS 6 do not read each other's
        topology. ``store`` is that version's ProjectStore.

        ETS loads a project from its store without an import signature/certificate check; the user
        then copies/clones it in ETS, which re-signs and re-licenses it with their dongle. The
        folder uses ETS' internal stream format (not a ``.knxproj``), bound to ``installer_guid``.

        ``create_copy`` writes to a fresh id with a tagged name instead of replacing the existing
        folder, so an export can sit next to the original in the store.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service, session
            )
        except OtherProjectOpen:
            self._refuse_export(str(store))
            return
        except Exception as e:
            self._log.error(
                "ProjectStore export preparation failed", error=str(e), shown="dialog"
            )
            self._show_export_failure(str(store), _failure_reason(e))
            return
        store_format = self._projectstore_format
        cancel_requested = threading.Event()
        # Another task can have started while the folder picker was open: it keeps the window.
        window = not self._progress_running

        def show(fraction: float | None, text: str) -> None:
            if window:
                self.set_progress(fraction, text)

        def cancel_export() -> None:
            cancel_requested.set()
            self.set_progress(None, S.EXPORT_STAGE_CANCELLING)

        def _run() -> None:
            try:
                inputs = prepared.evaluate(cancel_requested, show)
                # From here on it runs to the end.
                if window:
                    self._progress_cancel = None
                if cancel_requested.is_set():
                    raise ExportCancelled
                show(None, S.EXPORT_STAGE_BUNDLE)
                catalog_members = PackedMembers()
                try:
                    bundle = collect_manufacturer_bundle(
                        prepared.program_refs, prepared.catalog
                    )
                    catalog_members = bundle.extra_files.select(
                        name
                        for name in bundle.extra_files
                        if "/" in name and name.split("/", 1)[0].startswith("M-")
                    )
                except Exception as e:
                    self._log.warning(
                        "manufacturer bundle failed",
                        error=f"{type(e).__name__}: {e}",
                    )
                prepared.products.check()
                engine = make_engine(url_for(prepared.source))
                try:
                    with Session(engine, autoflush=False) as session:
                        project = session.query(Project).first()
                        if project is None:
                            self._log.error("ProjectStore export: no project row")
                            return
                        reveal = None
                        if project.password_salt:
                            if not prepared.password:
                                raise ProjectPasswordRequired(
                                    "the project is password-protected"
                                )
                            cipher = ProjectCipher.derive(
                                prepared.password, project.password_salt
                            )
                            if not cipher.verify(project.password_check or ""):
                                raise InvalidProjectPassword("wrong project password")
                            reveal = cipher.reveal
                        installation = (
                            session.query(Installation)
                            .order_by(Installation.index)
                            .first()
                        )
                        # Imported manufacturer data wins; stored rows and catalog sources are
                        # merged in (combining Hardware.xml/Catalog.xml/Baggages.xml across sources
                        # rather than dropping same-manufacturer additions) and healed to the store
                        # schema, matching export_knxproj.
                        own = imported_members(project)
                        sources = stored_members(session)
                        if catalog_members:
                            sources = merge_members(sources, catalog_members)
                        combined = (
                            combine_product_members(
                                own, sources, device_products(session)
                            )
                            if (sources or catalog_members)
                            else own
                        )
                        members = combined.select(
                            name
                            for name in combined
                            if "/" in name and name.split("/", 1)[0].startswith("M-")
                        )
                        store_schema = (
                            "20"
                            if store_format is project_store.StoreFormat.ETS5
                            else "23"
                        )
                        heal_extra_files(members, store_schema, lambda: None)
                        if create_copy:
                            # A separate copy: free id, name tagged so it is distinguishable in ETS.
                            pid = next_free_pid(store)
                            project_name = (
                                f"{project.name} ({S.MYKNX_DONGLE_COPY_SUFFIX})"
                            )
                        else:
                            pid, project_name = project.id, None
                        built = write_project_store(
                            store / pid,
                            project,
                            installation,
                            installer_guid,
                            pid=pid,
                            project_name=project_name,
                            product_members=members,
                            overwrite=not create_copy,
                            reveal=reveal,
                            store_format=store_format,
                            module_arguments=inputs.module_arguments,
                            group_object_trees=inputs.group_object_trees,
                            binary_data_transform=binary_data_for_export,
                            require_references=True,
                        )
                finally:
                    engine.dispose()
                ets = (
                    "ETS 5"
                    if store_format is project_store.StoreFormat.ETS5
                    else "ETS 6"
                )
                self._log.info(
                    "exported to ETS ProjectStore",
                    ets=ets,
                    path=str(store / built.pid),
                    pid=built.pid,
                )
                file_dialogs.saved(store)
                messages: list[str] = []
                if built.omitted_unassigned_devices:
                    count = built.omitted_unassigned_devices
                    self._log.warning(
                        "ProjectStore export omitted devices on no line",
                        count=count,
                        path=str(store / built.pid),
                        shown="dialog",
                    )
                    messages.append(
                        S.PROJECTSTORE_UNASSIGNED_OMITTED(count).format(count=count)
                    )
                if store_format is project_store.StoreFormat.ETS6:
                    # Into a folder of the user's own, or as a download, it still has to be
                    # copied to the ETS.
                    done = (
                        S.MYKNX_DONGLE_DONE
                        if store == _projectstore_dir(store_format)
                        else S.MYKNX_DONGLE_COPY.format(folder=built.pid)
                    )
                    messages.append(f"{through_ets(ExportTarget.ETS6).text}\n\n{done}")
                # The devices on no line have their own message above.
                left_out = [
                    entry
                    for entry in built.left_out
                    if entry.kind is not LeftOutKind.UNASSIGNED_DEVICES
                ]
                if left_out:
                    # No warning: the user agreed to it before.
                    self._log.info(
                        "ProjectStore export left out parts of the project",
                        left_out=", ".join(f"{x.kind}={x.count}" for x in left_out),
                        path=str(store / built.pid),
                    )
                    messages.append(
                        f"{S.PROJECTSTORE_LEFT_OUT_DONE}\n\n{left_out_notice(left_out)}"
                    )
                if messages:
                    self._show_ets_result("\n\n".join(messages))
                if built.cleaned_texts:
                    self._warn_toast(cleaned_notice(built.cleaned_texts))
            except ExportCancelled:
                self._log.info("export cancelled", path=str(store))
                self._flash_toast(S.EXPORT_CANCELLED)
            except MissingStoreReferences as e:
                self._log.error(
                    "export: references missing from the manufacturer bundle; ETS will reject "
                    "the import (add the missing product to the catalog)",
                    references=", ".join(e.references),
                    path=str(store),
                    shown="dialog",
                )
                self._show_export_failure(
                    str(store),
                    S.PROJECTSTORE_MISSING.format(references=", ".join(e.references)),
                )
            except Exception as e:
                self._log.error(
                    "ProjectStore export failed",
                    error=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(str(store), _failure_reason(e))
            finally:
                if window:
                    self._progress_running = False
                prepared.finish(self._ui_executor)

        try:
            if window:
                self._begin_progress(S.EXPORT_PROGRESS_TEXT.format(name=store.name))
                self._progress_cancel = cancel_export
            self._myknx_thread = running_tasks.start(
                S.EXPORT_PROGRESS_TEXT.format(name=store.name),
                _run,
                name="project-export",
            )
        except Exception as e:
            if window:
                self._progress_running = False
            prepared.cleanup()
            self._log.error(
                "ProjectStore export start failed", error=str(e), shown="dialog"
            )
            self._show_export_failure(str(store), _failure_reason(e))

    def _render_export_summary_modal(self) -> None:
        """A window shown after a completed .knxproj export: first whether ETS will open the file, in
        the words of the window before the export, then the archive's details: file size, device/building/group-address counts, bundled manufacturer folders, and whether
        it carries a folder signature and a MyKnx certificate."""
        if self._export_summary_requested:
            imgui.open_popup(S.EXPORT_SUMMARY_TITLE)
            self._export_summary_requested = False
        if not begin_dialog(S.EXPORT_SUMMARY_TITLE, min_width=420.0):
            return
        summary = self._export_summary
        if summary is None:
            end_dialog()
            return
        outcome = result_outcome(self._export_summary_target, summary)
        imgui.push_style_color(imgui.Col_.text, outcome_color(outcome))
        imgui.text_wrapped(outcome.text)
        imgui.pop_style_color()
        imgui.spacing()
        imgui.text_wrapped(
            S.EXPORT_SUMMARY_INTRO.format(name=Path(self._export_summary_path).name)
        )
        imgui.spacing()
        yes, no = S.EXPORT_SUMMARY_YES, S.EXPORT_SUMMARY_NO
        rows = [
            (S.EXPORT_SUMMARY_PROJECT, summary.project_name),
            (S.EXPORT_SUMMARY_FILE_SIZE, human_size(summary.file_size)),
            (S.EXPORT_SUMMARY_FORMAT, self._export_summary_schema),
            (S.EXPORT_SUMMARY_MASTER_VERSION, str(summary.master_version)),
            (S.EXPORT_SUMMARY_EXPORTED_AT, self._export_summary_at),
            (S.EXPORT_SUMMARY_DEVICES, str(summary.device_count)),
            (
                S.EXPORT_SUMMARY_TOPOLOGY,
                f"{summary.area_count} / {summary.line_count}",
            ),
            (S.EXPORT_SUMMARY_BUILDINGS, str(summary.building_count)),
            (
                S.EXPORT_SUMMARY_FLOORS_ROOMS,
                f"{summary.floor_count} / {summary.room_count}",
            ),
            (S.EXPORT_SUMMARY_GROUP_ADDRESSES, str(summary.group_address_count)),
            (S.EXPORT_SUMMARY_GROUP_OBJECT_LINKS, str(summary.com_object_link_count)),
            (S.EXPORT_SUMMARY_FUNCTIONS, str(summary.function_count)),
            (S.EXPORT_SUMMARY_MANUFACTURERS, str(summary.manufacturer_count)),
            (
                S.EXPORT_SUMMARY_SIGNED,
                yes if summary.signed and not summary.placeholder_key else no,
            ),
            (S.EXPORT_SUMMARY_CERTIFICATE, yes if summary.certificate else no),
        ]
        if imgui.begin_table("##export_summary", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, value in rows:
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(value)
            imgui.end_table()
        if summary.placeholder_key and outcome.target is not ExportTarget.EDITOR:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(
                S.EXPORT_SUMMARY_NO_KEY.format(place=S.SIGNING_KEY_PLACE)
            )
            imgui.pop_style_color()
        if summary.unverifiable_folders:
            # The signature is a best-effort one the importer may reject: say why and name the files.
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            text = S.EXPORT_SUMMARY_UNSIGNED
            if self._export_summary_signer is not None and not summary.certificate:
                text += f" {S.EXPORT_SUMMARY_NOT_CERTIFIED}"
            imgui.text_wrapped(text)
            imgui.pop_style_color()
            _bullet_list("##export_unsigned_files", summary.unverifiable_files)
        if left_out := self._export_summary_left_out:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.EXPORT_SUMMARY_LEFT_OUT(len(left_out)))
            imgui.pop_style_color()
            _bullet_list("##export_left_out", [label for _nid, label in left_out])
        if summary.missing_products:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(
                S.EXPORT_SUMMARY_NO_PRODUCT(len(summary.missing_products))
            )
            imgui.pop_style_color()
            _bullet_list(
                "##export_missing_products", list(map(str, summary.missing_products))
            )
        if summary.cleaned_texts:
            imgui.spacing()
            imgui.text_wrapped(S.EXPORT_CLEANED_TEXTS)
            names = [str(text) for text in summary.cleaned_texts[:_TEXTS_LISTED]]
            if len(summary.cleaned_texts) > _TEXTS_LISTED:
                names.append("…")
            _bullet_list("##export_cleaned_texts", names)
        incompatible = bool(summary.schema_incompatible_products)
        # Only offered while the exported project is open.
        count = len(self._export_summary_incompat_rows)
        can_leave_out = (
            incompatible
            and count > 0
            and self._export_summary_session
            == self._project_service.download_generation
        )
        if incompatible:
            # The chosen ETS version cannot read some device's product data; this file will not
            # import. Flag it in red and list the affected devices, with an export without them
            # below.
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            text = S.EXPORT_SUMMARY_INCOMPAT
            if can_leave_out:
                text += f" {S.EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(count)}"
            imgui.text_wrapped(text)
            imgui.pop_style_color()
            _bullet_list(
                "##export_incompat_devices",
                [label for _nid, label in self._export_summary_incompat_rows],
            )
        if can_leave_out:
            labels = [
                S.EXPORT_INCOMPAT_LEAVE_OUT(count),
                S.BTN_OPEN_FOLDER,
                S.EXPORT_SUMMARY_CLOSE,
            ]
            clicked = dialog_buttons(*labels)
            if clicked == 0:
                imgui.close_current_popup()
                self._do_export_knxproj(
                    self._export_summary_path,
                    self._export_summary_session,
                    self._export_summary_signer,
                    self._export_summary_leave_out,
                )
            elif clicked == 1:
                self._open_folder(Path(self._export_summary_path).parent)
            elif clicked == 2:
                imgui.close_current_popup()
        else:
            clicked = dialog_buttons(S.BTN_OPEN_FOLDER, S.EXPORT_SUMMARY_CLOSE)
            if clicked == 0:
                self._open_folder(Path(self._export_summary_path).parent)
            elif clicked == 1:
                imgui.close_current_popup()
        end_dialog()

    def _render_export_failure_modal(self) -> None:
        """The Export Failed window: which file, why, and for a certificate that could not be
        obtained the ways to export without one."""
        if self._export_failure_requested:
            imgui.open_popup(S.EXPORT_FAILED_TITLE)
            self._export_failure_requested = False
        if not begin_dialog(S.EXPORT_FAILED_TITLE, width=520.0):
            return
        failure = self._export_failure
        if failure is None:
            imgui.close_current_popup()
            end_dialog()
            return
        text, reason, signing = failure
        with heading():
            imgui.text_wrapped(text)
        imgui.spacing()
        if signing:
            imgui.text_wrapped(S.EXPORT_FAILED_CERTIFICATE)
        imgui.text_wrapped(reason)
        if signing:
            imgui.spacing()
            imgui.text_wrapped(S.EXPORT_FAILED_CERTIFICATE_HINT)
        if dialog_buttons(S.EXPORT_SUMMARY_CLOSE) == 0:
            self._export_failure = None
            imgui.close_current_popup()
        end_dialog()

    def _render_ets_result_modal(self) -> None:
        """The Export Complete window for an export through the installed ETS: whether it was
        certified, or exported without a certificate."""
        # The same title as the export summary, but a window of its own: closing this one
        # (nothing to show) must not close the summary.
        title = f"{S.EXPORT_SUMMARY_TITLE}###installed_tool_export_result"
        if self._ets_result_requested:
            imgui.open_popup(title)
            self._ets_result_requested = False
        if not begin_dialog(title, width=520.0):
            return
        message = self._ets_result
        if message is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(message)
        if dialog_buttons(S.EXPORT_SUMMARY_CLOSE) == 0:
            self._ets_result = None
            imgui.close_current_popup()
        end_dialog()

    def _render_projectstore_left_out_modal(self) -> None:
        """Ask whether to export although the folder lacks parts of the project."""
        if closed_by_error(S.PROJECTSTORE_LEFT_OUT_TITLE):
            self._projectstore_left_out_confirm = None
        pending = self._projectstore_left_out_confirm
        if (
            pending is not None
            and self._project_service.download_generation != pending[2]
        ):
            # Another project is open than the one to export.
            self._refuse_export(str(pending[0]))
            self._projectstore_left_out_confirm = pending = None
        if pending is not None and not keep_dialog_open(S.PROJECTSTORE_LEFT_OUT_TITLE):
            return
        if not begin_dialog(S.PROJECTSTORE_LEFT_OUT_TITLE, width=QUESTION_WIDTH):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        store, installer_guid, session, left_out = pending
        imgui.text_wrapped(S.PROJECTSTORE_LEFT_OUT_PROMPT)
        imgui.spacing()
        imgui.text_wrapped(left_out_notice(left_out))
        clicked = dialog_buttons(S.SIGNING_WARNING_EXPORT_ANYWAY, S.BTN_CANCEL)
        if clicked is not None:
            self._projectstore_left_out_confirm = None
            imgui.close_current_popup()
            if clicked == 0:
                self._ask_about_projectstore_keys(store, installer_guid, session)
        end_dialog()

    def _render_projectstore_keys_modal(self) -> None:
        """Ask whether to export although the folder has the group keys in the clear."""
        if closed_by_error(S.PROJECTSTORE_KEYS_TITLE):
            self._projectstore_keys_confirm = None
        pending = self._projectstore_keys_confirm
        if (
            pending is not None
            and self._project_service.download_generation != pending[2]
        ):
            # Another project is open than the one to export.
            self._refuse_export(str(pending[0]))
            self._projectstore_keys_confirm = pending = None
        if pending is not None and not keep_dialog_open(S.PROJECTSTORE_KEYS_TITLE):
            return
        if not begin_dialog(S.PROJECTSTORE_KEYS_TITLE, width=QUESTION_WIDTH):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.PROJECTSTORE_KEYS_PROMPT)
        clicked = dialog_buttons(S.SIGNING_WARNING_EXPORT_ANYWAY, S.BTN_CANCEL)
        if clicked is not None:
            self._projectstore_keys_confirm = None
            imgui.close_current_popup()
            if clicked == 0:
                self._choose_projectstore_folder(*pending)
        end_dialog()

    def _render_projectstore_confirm_modal(self) -> None:
        """Ask whether to overwrite an existing store folder or add a separate, renamed copy."""
        if closed_by_error(S.MYKNX_DONGLE_EXISTS_TITLE):
            self._projectstore_confirm = None
        pending = self._projectstore_confirm
        if (
            pending is not None
            and self._project_service.download_generation != pending[2]
        ):
            # Another project is open than the one to export.
            self._refuse_export(str(pending[0]))
            self._projectstore_confirm = pending = None
        if pending is not None and not keep_dialog_open(S.MYKNX_DONGLE_EXISTS_TITLE):
            return
        if not begin_dialog(S.MYKNX_DONGLE_EXISTS_TITLE, width=QUESTION_WIDTH):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        store, installer_guid, session = pending
        imgui.text_wrapped(
            S.MYKNX_DONGLE_EXISTS_PROMPT.format(pid=self._project_service.pid or "")
        )
        clicked = dialog_buttons(
            S.MYKNX_DONGLE_OVERWRITE, S.MYKNX_DONGLE_NEW_COPY, S.BTN_CANCEL
        )
        if clicked is not None:
            self._projectstore_confirm = None
            imgui.close_current_popup()
            if clicked == 0:
                self._export_to_ets6_projectstore(
                    store, installer_guid, session, create_copy=False
                )
            elif clicked == 1:
                self._export_to_ets6_projectstore(
                    store, installer_guid, session, create_copy=True
                )
        end_dialog()

    def _do_export_via_ets(
        self,
        dest: str,
        session: int,
        *,
        accept_untested: bool,
        add_to_store: bool = False,
        replace: bool = False,
    ) -> None:
        """Export the project of ``session`` to a temp file, then re-export it through the installed
        ETS to ``dest``, or with ``add_to_store`` put it into the project store of ETS 6 instead,
        with ``replace`` also in place of an earlier state of the same project.

        The installed tool uses the user's licence; a file must carry a validated certificate.
        Runs off the UI thread because a run can take minutes.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service, session
            )
        except OtherProjectOpen:
            self._refuse_export(dest)
            return
        except Exception as e:
            self._log.error("export preparation failed", path=dest, error=str(e))
            self._show_export_failure(dest, _failure_reason(e))
            return
        remove_unused = self._export_remove_unused
        # ETS 5 reads only project/20; stage at 20 for it regardless of the chosen export format.
        schema = "20" if self._ets_is5 else self._export_schema
        target = ExportTarget.ETS5 if self._ets_is5 else ExportTarget.ETS6
        # Pick the matching helper for the detected version (captured on the UI thread).
        sign_local = ets5_local_sign if self._ets_is5 else ets_local_sign
        cancel_requested = threading.Event()

        def stage(text: str) -> None:
            if not cancel_requested.is_set():
                self.set_progress(None, text)

        def cancel_export() -> None:
            cancel_requested.set()
            self.set_progress(None, S.EXPORT_STAGE_CANCELLING)

        def _run() -> None:
            try:
                _export()
            finally:
                self._progress_running = False
                prepared.finish(self._ui_executor)

        def _export() -> None:
            work: Path | None = None
            unsigned_files: list[str] = []
            try:
                inputs = prepared.evaluate(cancel_requested, self.set_progress)
                stage(S.EXPORT_STAGE_BUNDLE)
                work = Path(tempfile.mkdtemp(prefix="xknx_etsexport_"))
                staged = work / Path(dest).name
                result = export_knxproj(
                    prepared.source,
                    staged,
                    password=prepared.password,
                    schema=schema,
                    catalog_sources=partial(
                        prepared.catalog_sources,
                        log=self._log,
                        on_collected=lambda: stage(S.EXPORT_STAGE_WRITE),
                    ),
                    fetch_master=True,
                    master_cache_dir=config_dir(),
                    remove_unused_products=remove_unused,
                    cancelled=cancel_requested.is_set,
                    module_arguments=inputs.module_arguments,
                    group_object_trees=inputs.group_object_trees,
                    outdated_couplers=inputs.outdated_couplers,
                    binary_data_transform=binary_data_for_export,
                    editor_version=__version__,
                )
                if result.missing_references:
                    self._log.error(
                        "export: references missing from the manufacturer bundle; ETS will reject "
                        "the import (add the missing product to the catalog)",
                        references=", ".join(result.missing_references),
                        path=dest,
                        shown="dialog",
                    )
                    self._show_export_failure(
                        dest,
                        _missing_reason(result),
                        heading=S.EXPORT_FAILED_NOT_IMPORTABLE,
                    )
                    return
                unsigned_files = result.unverifiable_files
                # The ETS run itself cannot be interrupted; honour a cancel issued during the
                # staging export before it starts.
                self._progress_cancel = None
                if cancel_requested.is_set():
                    raise ExportCancelled
                if add_to_store:
                    added = ets_local_add(
                        staged,
                        build_dir=helper_build_dir(),
                        password=prepared.password or None,
                        accept_untested=accept_untested,
                        progress=stage,
                        replace=replace,
                    )
                    self._log.info(
                        "project added to ETS through the installed ETS",
                        project=added.project_id,
                        replaced=added.replaced,
                        license=added.license_name,
                        devices=added.licensed_devices,
                        notes="; ".join(added.notes),
                    )
                    message = S.MYKNX_ETS_DONE_ADDED.format(
                        project=added.project_id, name=added.license_name
                    )
                    # E.g. a work folder left in the project store to delete by hand.
                    if added.notes:
                        message += "\n\n" + "\n".join(added.notes)
                else:
                    sign = sign_local(
                        staged,
                        dest,
                        build_dir=helper_build_dir(),
                        password=prepared.password or None,
                        accept_untested=accept_untested,
                        progress=stage,
                    )
                    self._last_export_path = dest
                    file_dialogs.saved(dest)
                    self._log.info(
                        "project exported through the installed ETS",
                        path=dest,
                        certificate=sign.certificate_written,
                        validation=sign.validation_ok,
                        license=sign.license_name,
                        devices=sign.licensed_devices,
                        notes="; ".join(sign.notes),
                    )
                    done = S.MYKNX_ETS_DONE_CERT.format(name=sign.license_name)
                    message = f"{through_ets(target).text}\n\n{done}"
                if result.missing_products:
                    message += f"\n\n{missing_products_notice(result.missing_products)}"
                if result.cleaned_texts:
                    message += f"\n\n{cleaned_notice(result.cleaned_texts)}"
                self._show_ets_result(message)
            except ExportCancelled:
                self._log.info("export cancelled", path=dest)
                self._flash_toast(S.EXPORT_CANCELLED)
            except EtsExportError as e:
                self._log.error(
                    "ETS export failed",
                    path=dest,
                    error=str(e),
                    unsigned_files=", ".join(unsigned_files),
                    shown="dialog",
                )
                reason = str(e)
                if unsigned_files:
                    # The likely cause: the file handed to ETS had no reliable signature.
                    reason += (
                        f"\n\n{S.EXPORT_SUMMARY_UNSIGNED}\n{', '.join(unsigned_files)}"
                    )
                self._show_export_failure(dest, reason)
            except Exception as e:
                self._log.error(
                    "export failed",
                    path=dest,
                    error=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, _failure_reason(e))
            finally:
                if work is not None:
                    shutil.rmtree(work, ignore_errors=True)

        try:
            self._begin_progress(S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name))
            self._progress_cancel = cancel_export
            self._myknx_thread = running_tasks.start(
                S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name),
                _run,
                name="project-export",
            )
        except Exception as e:
            self._progress_running = False
            prepared.cleanup()
            self._log.error("export start failed", path=dest, error=str(e))
            self._show_export_failure(dest, _failure_reason(e))
