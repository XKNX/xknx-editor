"""The recover window: scan range, results table, and add-to-project actions."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs
from editor_gui.plugins.recover.strings import S
from editor_gui.strings import S as AppS
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, wrapped_checkbox
from editor_gui.widgets.combo import begin_combo, combo, combo_entry, end_combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.replace_file import project_kept_prompt, replace_file_question
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    freeze_header,
    row_selectable,
    table_header,
    table_header_menu,
    text_table_height,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.device_info import application_version_text
from xknxeditor.app.plugins.recover.in_project import Comparison
from xknxeditor.app.plugins.recover.service import project_file
from xknxeditor.proj.core.whole_file import write_whole_text
from xknxeditor.recover import RecoveryEffort
from xknxeditor.recover.recover import STAGE_GROUP_COMMUNICATION, STAGE_PARAMETERS

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknxeditor.app.plugins.recover.in_project import ProjectMatch, ProjectMatches
    from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
    from xknxeditor.app.plugins.recover.unanswered import ScannedDevice


def _stage_label(stage: str) -> str:
    """Localized label for a recovery stage id (evaluated per frame for i18n)."""
    return {
        STAGE_GROUP_COMMUNICATION: S.STAGE_GROUP_COMMUNICATION,
        STAGE_PARAMETERS: S.STAGE_PARAMETERS,
    }.get(stage, "…")


_EFFORTS = (
    RecoveryEffort.FAST,
    RecoveryEffort.MEDIUM,
    RecoveryEffort.MAXIMUM,
    RecoveryEffort.UNLIMITED,
)


def _effort_labels() -> list[str]:
    """Localized labels of the search efforts, in the order of ``_EFFORTS``."""
    return [S.EFFORT_FAST, S.EFFORT_MEDIUM, S.EFFORT_MAXIMUM, S.EFFORT_UNLIMITED]


def _label(text: str, field_width: float, *, first: bool = False) -> None:
    """``text`` before the field that follows, ``field_width`` wide, as fields are labelled in a
    row: beside the previous item, or in the next line together with the field where the window
    is too narrow for both."""
    if not first:
        same_line_if_fits(
            text_width(text) + imgui.get_style().item_spacing.x + field_width
        )
    imgui.align_text_to_frame_padding()
    imgui.text_disabled(text)
    imgui.same_line()
    imgui.set_next_item_width(field_width)


def _match_text(entry: RecoverEntry, match: ProjectMatch) -> str:
    """A device of the project at the address of ``entry``, and what differs in it."""
    device = match.device
    text = {
        Comparison.SAME: "%(name)s",
        Comparison.OTHER_VERSION: S.OTHER_VERSION,
        Comparison.OTHER_APPLICATION: S.OTHER_APPLICATION,
        Comparison.NOT_REPORTED: S.NO_APPLICATION_REPORTED,
        Comparison.NOTHING_TO_COMPARE: S.NOTHING_TO_COMPARE,
    }[match.comparison]
    return text % {
        "name": device.name or "?",
        "project": device.app_id.version_text if device.app_id else "-",
        "device": entry.app_id.version_text if entry.app_id else "-",
    }


def _project_text(entry: RecoverEntry, matches: ProjectMatches) -> str:
    """The Project column of ``entry``; empty while the project cannot be read."""
    found = matches.get(entry.address)
    if found is None:
        return ""
    return "; ".join(_match_text(entry, match) for match in found) or S.NOT_IN_PROJECT


class RecoverPanel:
    """Renders the recover window contents against a :class:`RecoverService`."""

    def __init__(
        self,
        service: RecoverService,
        on_open_device: Callable[[int], None] = lambda _node_id: None,
    ) -> None:
        self._service = service
        self._on_open_device = on_open_device
        self._start = "1.1.1"
        self._end = "1.1.20"
        self._save_dialog: file_dialogs.SaveFileDialog | None = None
        # The existing file a new project would replace, while the user is asked about it.
        self._replace_target: Path | None = None
        self._replace_requested = False
        self._snapshot_dialog: file_dialogs.SaveFileDialog | None = None
        self._import_dialog: file_dialogs.OpenFileDialog | None = None
        # The height the action row took in the last frame: it goes on in a second row where the
        # window is narrow.
        self._actions_h = 0.0
        # The same of the lists of devices that did not answer or could not be read.
        self._lists_h = 0.0
        self._versions_address: str | None = None
        self._versions_requested = False
        self._hide_same = False

    def render(self) -> None:
        service = self._service
        self._poll_save_dialog()

        # Without a bus a snapshot can still be imported, searched again and added.
        if not service.connected():
            imgui.text_colored(status_color("warning"), S.STATUS_NOT_CONNECTED)
        self._render_scan_controls()
        if service.error:
            imgui.text_colored(status_color("error"), service.error)
        imgui.separator()
        self._render_status()
        self._render_results()
        self._render_scan_lists()
        self._render_actions()
        self._render_other_versions()
        self._render_replace_question()

    def _render_scan_controls(self) -> None:
        service = self._service
        busy = service.busy
        _label(S.RANGE_START, px(120), first=True)
        _, self._start = imgui.input_text("##recover_start", self._start)
        _label(S.RANGE_END, px(120))
        _, self._end = imgui.input_text("##recover_end", self._end)
        same_line_if_fits(button_width(S.BTN_SCAN))
        imgui.begin_disabled(busy or not service.connected())
        if imgui.button(S.BTN_SCAN):
            service.start_scan(self._start, self._end)
        imgui.end_disabled()
        # While a bus operation runs, offer Stop (cooperative cancel).
        if service.can_stop:
            imgui.same_line()
            if imgui.button(S.BTN_STOP):
                service.stop()
        same_line_if_fits(imgui.get_frame_height() + text_width(S.AUTO_APPLY) + px(8))
        _, service.auto_apply = checkbox(S.AUTO_APPLY, service.auto_apply, centred=True)
        _label(S.SEARCH_EFFORT, px(110))
        imgui.begin_disabled(busy)
        changed, index = combo(
            "##recover_effort", _EFFORTS.index(service.effort), _effort_labels()
        )
        if changed:
            service.effort = _EFFORTS[index]
        imgui.end_disabled()
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.SEARCH_EFFORT_HINT)

    def _render_status(self) -> None:
        service = self._service
        if service.phase == "scanning":
            if service.scan_total:
                imgui.text_disabled(
                    S.STATUS_SCAN_PROGRESS
                    % {
                        "address": service.scan_current or "-",
                        "done": service.scan_done,
                        "total": service.scan_total,
                        "found": len(service.entries),
                    }
                )
            else:
                imgui.text_disabled(S.STATUS_SCANNING)
        elif service.phase == "recovering":
            if service.recover_total:
                imgui.text_disabled(
                    S.STATUS_RECOVER_PROGRESS
                    % {
                        "address": service.recover_current or "-",
                        "done": service.recover_done,
                        "total": service.recover_total,
                        "stage": _stage_label(service.recover_stage),
                    }
                )
            else:
                imgui.text_disabled(S.STATUS_RECOVERING)
        elif service.phase == "verifying":
            imgui.text_disabled(S.STATUS_VERIFYING)
        elif service.phase == "searching":
            imgui.text_disabled(
                S.STATUS_SEARCH_PROGRESS
                % {
                    "address": service.recover_current or "-",
                    "done": service.recover_done,
                    "total": service.recover_total,
                }
            )
        elif service.phase == "idle":
            imgui.text_disabled(S.STATUS_IDLE)
        if service.phase == "recovered":
            imgui.text(service.summary())
            warnings = service.link_warnings()
            if warnings:
                imgui.text_colored(
                    status_color("warning"),
                    S.OVERVIEW_WARNINGS(len(warnings)) % {"count": len(warnings)},
                )
        if service.fetch_status:
            imgui.text_disabled(S.STATUS_FETCHING % {"what": service.fetch_status})
        if service.fetch_error:
            imgui.text_wrapped(service.fetch_error)
        if service.kept_products:
            imgui.text_wrapped(service.kept_products)
        if service.apply_status:
            imgui.text_colored(status_color("success"), service.apply_status)
        if warning := service.apply_warning():
            imgui.text_colored(status_color("warning"), warning)
        if service.apply_error:
            imgui.text_colored(status_color("error"), service.apply_error)

    def _render_results(self) -> None:
        service = self._service
        busy = service.busy
        if not service.entries:
            return
        matches = service.project_matches()
        shown = service.entries
        if matches is not None:
            shown = self._render_filter(matches)
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.scroll_y
        )
        # The table scrolls under its header and leaves room for the lists and actions below it.
        height = (
            imgui.get_content_region_avail().y - self._lists_h - self._actions_height()
        )
        size = imgui.ImVec2(0.0, max(height, px(120.0)))
        # The column settings go by id and position, so each form of the table has its own.
        table, columns = (
            ("##recover_results", 6)
            if matches is None
            else ("##recover_results_project", 7)
        )
        if not begin_data_table(table, columns, flags, size):
            return
        imgui.table_setup_column("", imgui.TableColumnFlags_.width_fixed)
        for header in (
            S.COL_ADDRESS,
            S.COL_MASK,
            S.COL_PRODUCT,
            *(() if matches is None else (S.COL_PROJECT,)),
            S.COL_STATUS,
            S.COL_DETAILS,
        ):
            imgui.table_setup_column(header)
        self._render_headers(shown)
        for index, entry in enumerate(shown):
            candidates = entry.catalog_candidates
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            imgui.begin_disabled(not entry.recoverable or busy)
            _, entry.selected = checkbox(f"##sel{index}", entry.selected)
            imgui.end_disabled()
            imgui.table_set_column_index(1)
            imgui.text(entry.address)
            imgui.table_set_column_index(2)
            imgui.text(f"{entry.mask_version:#06x}")
            # Texts cut off by their column show in full in a tooltip.
            imgui.table_set_column_index(3)
            if len(candidates) > 1:
                current = next(
                    (
                        i
                        for i, candidate in enumerate(candidates)
                        if candidate.product_ref_id == entry.product_ref_id
                        and candidate.hardware2program_ref_id
                        == entry.hardware2program_ref_id
                        and entry.application is not None
                        and candidate.application_id == entry.application.id
                    ),
                    0,
                )
                # A device read already takes the products of the program it was read with.
                possible = [service.can_choose(entry, item) for item in candidates]
                imgui.begin_disabled(
                    busy or service.is_applied(entry) or sum(possible) < 2
                )
                if begin_combo(f"##product{index}", candidates[current].label):
                    for candidate_index, candidate in enumerate(candidates):
                        imgui.begin_disabled(not possible[candidate_index])
                        clicked = combo_entry(
                            f"{candidate.label}##{candidate_index}",
                            current == candidate_index,
                        )
                        imgui.end_disabled()
                        if clicked:
                            service.choose_candidate(entry.address, candidate_index)
                    end_combo()
                imgui.end_disabled()
            else:
                text_clipped_tooltip(
                    candidates[0].label
                    if candidates
                    else entry.product_name
                    or (entry.app_id.manufacturer_id if entry.app_id else "-")
                )
            if matches is not None:
                imgui.table_next_column()
                text_clipped_tooltip(_project_text(entry, matches))
            imgui.table_next_column()
            text_clipped_tooltip(service.entry_state(entry))
            imgui.table_next_column()
            text_clipped_tooltip(service.entry_detail(entry))
            if entry.other_versions_available:
                imgui.begin_disabled(busy)
                if imgui.button(f"{S.BTN_OTHER_VERSIONS}##versions{index}"):
                    self._versions_address = entry.address
                    self._versions_requested = True
                imgui.end_disabled()
        imgui.end_table()

    def _render_filter(self, matches: ProjectMatches) -> list[RecoverEntry]:
        """The checkbox that hides the devices the project has with the same application, and how
        many it hides; the devices to show."""
        entries = self._service.entries
        _, self._hide_same = wrapped_checkbox(S.HIDE_SAME, self._hide_same)
        if not self._hide_same:
            return entries

        def same(entry: RecoverEntry) -> bool:
            found = matches.get(entry.address)
            return bool(found) and all(m.comparison is Comparison.SAME for m in found)

        shown = [entry for entry in entries if not same(entry)]
        if hidden := len(entries) - len(shown):
            selected = sum(entry.selected for entry in entries) - sum(
                entry.selected for entry in shown
            )
            text = ", ".join(
                (
                    S.DEVICES_HIDDEN(hidden) % {"count": hidden},
                    S.HIDDEN_SELECTED(selected) % {"count": selected},
                )
            )
            same_line_if_fits(text_width(text))
            imgui.text_disabled(text)
        return shown

    def _render_scan_lists(self) -> None:
        """What the last scan tells besides the devices it read: whether it covered the range, the
        devices of the project that did not answer, and those that could not be read."""
        report = self._service.scan_report()
        top = imgui.get_cursor_pos_y()
        if report is not None:
            if not report.complete:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(S.SCAN_PARTIAL)
                if report.interrupted:
                    imgui.text_wrapped(S.SCAN_INTERRUPTED)
                imgui.pop_style_color()
            lists = self._service.scan_lists()
            self._render_scan_list(
                "silent", S.SILENT_TITLE, S.SILENT_HINT, lists.silent
            )
            self._render_scan_list(
                "unreadable", S.UNREADABLE_TITLE, S.UNREADABLE_HINT, lists.unreadable
            )
        self._lists_h = imgui.get_cursor_pos_y() - top

    def _render_scan_list(
        self, key: str, title: str, hint: str, devices: tuple[ScannedDevice, ...]
    ) -> None:
        """One list of devices by address and name; a click opens the device."""
        if not devices:
            return
        imgui.separator_text(title % {"count": len(devices)})
        imgui.text_wrapped(hint)
        notes = key == "silent"
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        # Up to five devices; more are scrolled to.
        height = text_table_height(min(len(devices), 5))
        if not begin_data_table(
            f"##recover_{key}", 3 if notes else 2, flags, imgui.ImVec2(0.0, height)
        ):
            return
        imgui.table_setup_column(S.COL_ADDRESS, 0, 1.0)
        imgui.table_setup_column(S.COL_NAME, 0, 3.0)
        if notes:
            imgui.table_setup_column(S.COL_NOTE, 0, 5.0)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(devices))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                device = devices[index]
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                if device.node_id is None:
                    imgui.text(device.address)
                elif row_selectable(
                    f"{device.address}##{key}{device.node_id}",
                    False,
                    imgui.SelectableFlags_.span_all_columns,
                )[0]:
                    self._on_open_device(device.node_id)
                imgui.table_set_column_index(1)
                text_clipped_tooltip(device.name)
                if notes:
                    imgui.table_set_column_index(2)
                    if not device.programmed:
                        text_clipped_tooltip(S.SILENT_NOT_PROGRAMMED)
        imgui.end_table()

    def _render_other_versions(self) -> None:
        service = self._service
        title = f"{S.OTHER_VERSIONS}###recover_other_versions"
        if self._versions_requested:
            imgui.open_popup(title)
            self._versions_requested = False
        if not begin_dialog(title, width=620.0):
            return
        entry = next(
            (
                entry
                for entry in service.entries
                if entry.address == self._versions_address
            ),
            None,
        )
        if entry is not None and entry.app_id is not None:
            imgui.text(entry.address)
            imgui.text_wrapped(
                S.OTHER_VERSION_NOTICE % {"installed": entry.app_id.version_text}
            )
            imgui.begin_disabled(service.busy or not entry.other_versions_available)
            for index, option in enumerate(entry.online_versions):
                imgui.push_id(index)
                imgui.separator()
                imgui.text_wrapped(f"{option.product_name} ({option.order_number})")
                label = S.BTN_LOAD_VERSION % {
                    "version": application_version_text(option.application_version)
                }
                if imgui.button(label):
                    service.start_load_other_version(
                        entry.address, option.catalog_item_id
                    )
                    imgui.close_current_popup()
                imgui.pop_id()
            imgui.end_disabled()
        if dialog_buttons(AppS.BTN_CLOSE) is not None:
            imgui.close_current_popup()
        end_dialog()

    def _render_headers(self, shown: list[RecoverEntry]) -> None:
        """The header row: a checkbox that selects every device ``shown`` that can be read (or
        none), then the column titles."""
        service = self._service
        freeze_header()
        imgui.table_next_row(imgui.TableRowFlags_.headers)
        for column in range(imgui.table_get_column_count()):
            imgui.table_set_column_index(column)
            if column:
                table_header(imgui.table_get_column_name(column) or "")
                continue
            readable = [entry for entry in shown if entry.recoverable]
            every = bool(readable) and all(entry.selected for entry in readable)
            imgui.begin_disabled(not readable or service.busy)
            changed, every = checkbox("##recover_all", every)
            imgui.end_disabled()
            if changed:
                for entry in readable:
                    entry.selected = every
        table_header_menu()

    def _actions_height(self) -> float:
        """The height :meth:`_render_actions` took in the last frame (one row, more where the
        window is narrow, and a line of text when no project is open)."""
        return self._actions_h

    def _render_actions(self) -> None:
        """The actions in one row (going on in the next where the window is narrow): each works
        on the selected devices."""
        service = self._service
        top = imgui.get_cursor_pos_y()
        busy = service.busy
        connected = service.connected()
        chosen = bool(service.chosen())
        readable = any(e.selected and e.recoverable for e in service.entries)
        actions = (
            (S.BTN_RECOVER_SELECTED, busy or not connected or not readable),
            (S.BTN_VERIFY, busy or not connected or not chosen),
            (S.BTN_SEARCH_AGAIN, busy or not service.can_search_again()),
            (S.BTN_IMPORT_SNAPSHOT, busy),
            (S.BTN_EXPORT_SNAPSHOT, not chosen),
            (S.BTN_ADD_NEW, busy or not chosen),
            (
                S.BTN_ADD_MERGE,
                busy or not chosen or not service.has_project() or service.waiting(),
            ),
        )
        for index, (label, disabled) in enumerate(actions):
            if index:
                same_line_if_fits(button_width(label))
            imgui.begin_disabled(disabled)
            clicked = imgui.button(label)
            imgui.end_disabled()
            if label == S.BTN_SEARCH_AGAIN and imgui.is_item_hovered():
                imgui.set_tooltip(S.SEARCH_AGAIN_HINT)
            if clicked:
                self._act(label)
        if not service.has_project() and chosen:
            imgui.text_disabled(S.STATUS_NO_PROJECT)
        self._actions_h = (
            imgui.get_cursor_pos_y() - top + imgui.get_style().item_spacing.y
        )

    def _act(self, label: str) -> None:
        service = self._service
        if label == S.BTN_RECOVER_SELECTED:
            service.start_recover()
        elif label == S.BTN_VERIFY:
            service.start_verify()
        elif label == S.BTN_SEARCH_AGAIN:
            service.start_search_again()
        elif label == S.BTN_IMPORT_SNAPSHOT:
            self._import_dialog = file_dialogs.open_file(
                S.BTN_IMPORT_SNAPSHOT,
                "",
                [S.SNAPSHOT_FILTER, "*.json", S.ALL_FILES, "*"],
            )
        elif label == S.BTN_EXPORT_SNAPSHOT:
            self._snapshot_dialog = file_dialogs.save_file(
                S.BTN_EXPORT_SNAPSHOT,
                "recover-snapshot.json",
                [S.SNAPSHOT_FILTER, "*.json", S.ALL_FILES, "*"],
            )
        elif label == S.BTN_ADD_NEW:
            # The window asks itself before it replaces a file (see _create_project).
            self._save_dialog = file_dialogs.save_file(
                S.BTN_ADD_NEW,
                "recovered.xknx",
                [AppS.FILE_DIALOG_PROJECT_FILTER, "*.xknx"],
                pfd.opt.force_overwrite,
                beside_project=False,
            )
        elif label == S.BTN_ADD_MERGE:
            service.start_add_to_open_project()

    def _poll_save_dialog(self) -> None:
        # The system's file dialog leaves the window usable: a file chosen while something else
        # runs waits for it, as the buttons do.
        if (
            self._save_dialog is not None
            and not self._service.busy
            and self._save_dialog.ready()
        ):
            path = self._save_dialog.result()
            self._save_dialog = None
            if path:
                target = project_file(path)
                file_dialogs.renamed(path, target)
                self._create_project(target)
        if self._snapshot_dialog is not None and self._snapshot_dialog.ready():
            path = self._snapshot_dialog.result()
            self._snapshot_dialog = None
            if path:
                target = Path(file_dialogs.with_extension(path, ".json"))
                self._service.apply_status = ""
                self._service.apply_error = ""
                try:
                    write_whole_text(target, self._service.snapshot_text())
                    file_dialogs.saved(target)
                except OSError as exc:
                    self._service.apply_error = str(exc)
        if (
            self._import_dialog is not None
            and not self._service.busy
            and self._import_dialog.ready()
        ):
            paths = self._import_dialog.result()
            self._import_dialog = None
            if paths:
                source = Path(paths[0])
                try:
                    text = source.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    self._service.apply_status = ""
                    self._service.apply_error = f"{source.name}: {exc}"
                    return
                self._service.start_import_snapshot(text, source.name)

    def _create_project(self, target: Path, *, replace: bool = False) -> None:
        """Create a project with the selected devices at ``target``. An existing file is replaced
        only with ``replace``, after the user confirmed it, the open project never."""
        service = self._service
        if service.is_open_project(target):
            service.apply_status = ""
            service.apply_error = S.NEW_IS_OPEN % {"name": target.name}
            return
        if target.exists() and not replace:
            self._replace_target = target
            self._replace_requested = True
            return
        service.start_new_project(target, replace=replace, on_saved=file_dialogs.saved)

    def _render_replace_question(self) -> None:
        title = f"{AppS.OVERWRITE_TITLE}###recover_replace"
        if self._replace_requested:
            imgui.open_popup(title)
            self._replace_requested = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        target = self._replace_target
        answer = (
            replace_file_question(target, project_kept_prompt(target))
            if target is not None
            else False
        )
        if answer is not None:
            self._replace_target = None
            imgui.close_current_popup()
        end_dialog()
        if answer and target is not None:
            self._create_project(target, replace=True)

    def has_results(self) -> bool:
        return bool(self._service.entries)
