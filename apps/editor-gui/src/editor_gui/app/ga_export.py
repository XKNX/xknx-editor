import threading
from pathlib import Path

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd
from sqlalchemy.exc import SQLAlchemyError

from editor_gui import file_dialogs
from editor_gui.app._declared import Declared
from editor_gui.app.knxproj_export import cleaned_notice
from editor_gui.strings import S
from editor_gui.widgets.checkbox import (
    checkbox,
    radio_button,
    wrapped_radio_button,
)
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.plugins.project.group_address_files import (
    GroupAddressFileError,
    code_page_of,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins.project_file import LOSSY_GA_CSV
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj import ProjectStorageError
from xknxeditor.proj.core.control_characters import CleanedText
from xknxeditor.proj.core.ga_export import CSV_LAYOUTS, CSV_SEPARATORS, GaCsvExport


class GaExportMixin(Declared):
    def _import_group_addresses(self) -> None:
        if self._can_launch_file_dialog():
            self._project_plugin.import_group_addresses()

    def _can_export_ga(self) -> bool:
        """Whether the open project has group addresses to export (while it loads, its reads come
        back empty: then it may)."""
        service = self._project_service
        return service.is_open and (service.loading or bool(service.group_addresses))

    def _export_ga_export(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        self._ga_export_options_session = self._project_service.download_generation
        # While a project loads its reads come back empty; then the export goes on as usual.
        if (
            not self._project_service.loading
            and not self._project_service.group_addresses
        ):
            self._ga_export_empty_requested = True
            return
        saved = load_settings("app").get("ga_export", {})
        options = {
            "format": "xml",
            "csv_layout": CSV_LAYOUTS[0],
            "csv_header": False,
            "csv_separator": "tab",
        }
        if isinstance(saved, dict):
            options.update(
                (key, value)
                for key, value in saved.items()  # type: ignore[reportUnknownVariableType]
                if key in options and isinstance(value, type(options[key]))
            )
        if options["format"] not in ("xml", "csv"):
            options["format"] = "xml"
        if options["csv_layout"] not in CSV_LAYOUTS:
            options["csv_layout"] = CSV_LAYOUTS[0]
        if options["csv_separator"] not in CSV_SEPARATORS:
            options["csv_separator"] = "tab"
        options["csv_header"] = bool(options["csv_header"])
        self._ga_export_options = options
        self._ga_export_options_requested = True

    def _render_ga_export_options_modal(self) -> None:
        # Another project is open than the one whose group addresses were to be exported.
        session = self._ga_export_options_session
        other = session != self._project_service.download_generation
        if self._ga_export_options_requested:
            if not other:
                imgui.open_popup(S.GA_EXPORT_OPTIONS_TITLE)
            self._ga_export_options_requested = False
        if not begin_dialog(S.GA_EXPORT_OPTIONS_TITLE, width=520.0):
            return
        if other:
            imgui.close_current_popup()
            end_dialog()
            return
        options = self._ga_export_options
        imgui.text_disabled(S.GA_EXPORT_OUTPUT_FORMAT)
        for index, (value, label) in enumerate((("xml", "XML"), ("csv", "CSV"))):
            if index:
                imgui.same_line()
            if radio_button(label, options["format"] == value):
                options["format"] = value
        imgui.spacing()
        imgui.begin_disabled(options["format"] != "csv")
        imgui.text_disabled(S.GA_EXPORT_CSV_FORMAT)
        layouts = dict(
            zip(
                CSV_LAYOUTS,
                (
                    S.GA_EXPORT_CSV_3_1,
                    S.GA_EXPORT_CSV_1_3,
                    S.GA_EXPORT_CSV_1_1,
                    S.GA_EXPORT_CSV_3_3,
                ),
                strict=True,
            )
        )
        for layout, label in layouts.items():
            if wrapped_radio_button(label, options["csv_layout"] == layout):
                options["csv_layout"] = layout
        imgui.spacing()
        _, options["csv_header"] = checkbox(
            S.GA_EXPORT_CSV_HEADER, options["csv_header"]
        )
        imgui.spacing()
        imgui.text_disabled(S.GA_EXPORT_CSV_SEPARATOR)
        separators = (
            ("tab", S.GA_EXPORT_SEPARATOR_TAB),
            ("comma", S.GA_EXPORT_SEPARATOR_COMMA),
            ("semicolon", S.GA_EXPORT_SEPARATOR_SEMICOLON),
        )
        for index, (key, label) in enumerate(separators):
            if index:
                imgui.same_line()
            if radio_button(f"{label}##ga_sep", options["csv_separator"] == key):
                options["csv_separator"] = key
        imgui.end_disabled()
        clicked = dialog_buttons(S.BTN_EXPORT, S.BTN_CANCEL)
        if clicked == 0:
            imgui.close_current_popup()
            data = load_settings("app")
            data["ga_export"] = dict(options)
            save_settings("app", data)
            self._open_ga_export_save_dialog(session)
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_ga_export_empty_modal(self) -> None:
        title = f"{S.FILE_DIALOG_GA_EXPORT_SAVE_TITLE}###ga_export_empty"
        if self._ga_export_empty_requested:
            imgui.open_popup(title)
            self._ga_export_empty_requested = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(S.GA_EXPORT_EMPTY)
        if dialog_buttons(S.BTN_OK) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _open_ga_export_save_dialog(self, session: int) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        suffix = ".csv" if self._ga_export_options.get("format") == "csv" else ".xml"
        default = f"group-addresses{suffix}"
        if self._project_service.path is not None:
            default = f"{self._project_service.path.stem}-ga{suffix}"
        name = (
            S.FILE_DIALOG_GA_EXPORT_CSV_FILTER
            if suffix == ".csv"
            else S.FILE_DIALOG_GA_EXPORT_FILTER
        )
        self._export_ga_export_session = session
        self._export_ga_export_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_GA_EXPORT_SAVE_TITLE,
            default,
            [name, f"*{suffix}", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _do_export_ga_export(self, dest: str, session: int) -> None:
        """Write the group-address tree of the project of ``session`` to ``dest`` (.xml or .csv),
        not that of one opened since the file was asked for."""
        options = self._ga_export_options
        cleaned: list[CleanedText] = []
        try:
            with self._catalog_service.io_lock:
                if self._project_service.download_generation != session:
                    self._refuse_export(dest)
                    return
                if options.get("format") == "csv":
                    written = self._project_service.export_ga_csv(
                        Path(dest),
                        layout=str(options["csv_layout"]),
                        separator=CSV_SEPARATORS[str(options["csv_separator"])],
                        header=bool(options["csv_header"]),
                    )
                else:
                    written = GaCsvExport(
                        self._project_service.export_ga_export(Path(dest), cleaned)
                    )
        except Exception as e:  # surfaced as an error toast via the log
            self._log.error("ga export failed", dest=dest, error=str(e))
            return
        self._last_export_path = dest
        file_dialogs.saved(dest)
        count = written.addresses
        self._flash_toast(S.GA_EXPORT_OK(count).format(count=count))
        lossy = [
            text(number).format(count=number)
            for text, number in (
                (S.GA_EXPORT_LOSSY_ADDRESSES, written.lossy_addresses),
                (S.GA_EXPORT_LOSSY_GROUPS, written.lossy_groups),
            )
            if number
        ]
        if lossy:
            text = S.GA_EXPORT_LOSSY.format(items=", ".join(lossy))
            self._log.told_as(LOSSY_GA_CSV, text)
            self._warn_toast(text)
        if cleaned:
            self._warn_toast(cleaned_notice(cleaned))

    def _prompt_ga_export_dest(self, source: str) -> None:
        """Ask where to save the .xknx project imported from the GA export ``source``."""
        if not self._can_launch_file_dialog():
            return

        def chosen(dest: str) -> None:
            dest = file_dialogs.renamed(dest, with_ending(dest, ".xknx"))
            self._maybe_replace_project(
                dest, lambda: self._do_import_ga_export(source, dest)
            )

        self._files.ask(
            file_dialogs.save_file(
                S.FILE_DIALOG_IMPORT_PROJECT_SAVE_TITLE,
                Path(source).with_suffix(".xknx").name,
                [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
                pfd.opt.force_overwrite,
                beside_project=False,
            ),
            chosen,
            cancelled=lambda: self._warn_toast(S.IMPORT_DEST_CANCELLED),
            about="import group addresses",
        )

    def _do_import_ga_export(self, source: str, dest: str) -> None:
        # A network destination asks for consent (work on a local copy) before the import runs.
        self._maybe_consent_then(
            dest,
            lambda: self._start_ga_export_import(source, dest),
            lambda: self._prompt_ga_export_dest(source),
        )

    def _start_ga_export_import(
        self,
        source: str,
        dest: str,
        encoding: str | None = None,
        *,
        again: bool = False,
    ) -> None:
        """Make the project ``dest`` from the group address file ``source`` in the background,
        or make it ``again``: then the one made before stays when this fails."""
        cancel = threading.Event()
        result = self._project_plugin.group_address_import

        def told_saved() -> None:
            file_dialogs.saved(dest, copy=self._project_service.copy_to)

        def worker() -> None:
            self._log.info("importing ga export", source=source, dest=dest)
            try:
                made = self._project_service.import_ga_export(
                    Path(source),
                    Path(dest),
                    encoding=encoding,
                    cancel=cancel,
                    committing=self._cancel_no_longer_possible,
                )
                # Import opens the freshly built .xknx; record it in Open Recent like a normal open.
                self._add_recent(dest)
                if self._project_service.mirroring_active:
                    self._mirror_notice = str(self._project_service.mirror_home)
                path = self._project_service.path
                if code_page_of(made.encoding) is None:
                    told_saved()
                    result.show_new_project(made)
                else:
                    # Downloaded once no other encoding is chosen, which makes it again.
                    result.show_new_project(
                        made,
                        lambda chosen: self._make_ga_project_again(
                            source, dest, path, chosen
                        ),
                        told_saved,
                    )
            except ImportCancelled:
                self._log.info("ga export import cancelled", source=source)
                self._knxprod_result = S.IMPORT_CANCELLED
            except ProjectStorageError as e:
                self._log.error(
                    "Cannot save the project here", source=source, error=str(e)
                )
            except (OSError, ValueError, SQLAlchemyError) as e:
                readable = isinstance(e, GroupAddressFileError) and e.code_page
                self._log.error(
                    "ga export import failed",
                    source=source,
                    error=str(e),
                    **({"shown": True} if readable else {}),
                )
                if not (isinstance(e, GroupAddressFileError) and readable):
                    return
                if again:
                    result.show_new_project_kept(e)
                else:
                    # With another encoding the headings may be known.
                    result.show_new_project_failed(
                        e,
                        lambda chosen: self._start_ga_export_import(
                            source, dest, chosen
                        ),
                    )

        self._run_bg(S.PROGRESS_IMPORT_GA_EXPORT, worker, cancel=cancel)

    def _make_ga_project_again(
        self, source: str, dest: str, path: Path | None, encoding: str
    ) -> None:
        """Make the project just made from ``source`` again with another encoding, while it is
        still open at ``path`` without a change."""
        project = self._project_service
        if project.path != path or project.can_undo():
            self._warn_toast(M.GA_IMPORT_CHANGED_SINCE)
            return
        self._start_ga_export_import(source, dest, encoding, again=True)
