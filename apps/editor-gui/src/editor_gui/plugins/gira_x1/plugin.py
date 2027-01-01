"""The Gira X1 tab of the device editor: the logic of a Gira X1 (a .gpa project or an export of
the X1) beside the project, with its pages, the findings of its checks and the group addresses it
uses, its KNX data points beside the names in the project and the tiles of its visualization; and
below a group address's details, the pages that use it.

Here the data points can take the names of the project. Other edits and the live functions of the
X1 are offered to AI tools over MCP only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs
from editor_gui.integration_plugin import IntegrationPlugin
from editor_gui.plugins.gira_x1.strings import S
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.strings import S as widget_strings
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app import running_tasks
from xknxeditor.app.csv_file import csv_text, write_csv
from xknxeditor.app.integrations import find_integration
from xknxeditor.app.word_search import has_words, search_text, search_words
from xknxeditor.gira_x1.content import (
    Archive,
    Content,
    NameRow,
    References,
    compare_names,
)
from xknxeditor.gira_x1.edits import Edit, EditError, rename_datapoints
from xknxeditor.gira_x1.service import (
    AddressUse,
    GiraLogicError,
    GiraX1Service,
    LogicProject,
    is_gira_x1,
    is_protected,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

if TYPE_CHECKING:
    from editor_gui.file_dialogs import OpenFileDialog, SaveFileDialog
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.project.service import GroupAddressInfo
    from xknxeditor.app.runtime import Runtime

# Runs ``work`` beside the user interface; ``asks``: exiting asks about it first.
type StartWork = Callable[[str, Callable[[], None], bool], object]

_TABLE = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg
_RENAMES = ("different", "spacing")


def _discard_title() -> str:
    return f"{S.DISCARD_TITLE}###gira_x1_discard"


def _password_title() -> str:
    return f"{S.PASSWORD_TITLE}###gira_x1_password"


def _rename_title() -> str:
    return f"{S.TAKE_NAMES_TITLE}###gira_x1_take_names"


@dataclass(frozen=True)
class _DataPointRow:
    """A data point as its table shows it."""

    id: str
    name: str
    sends_on: str
    reads_from: str
    dpt: str
    names: NameRow | None
    tiles: str
    pages: str
    timers: str
    search: str


def _datapoint_rows(
    content: Content,
    names: Mapping[int, Sequence[str]],
    style: GroupAddressStyle,
) -> list[_DataPointRow]:
    compared = {row.datapoint: row for row in compare_names(content, names)}

    def address(raw: int) -> str:
        return format_ga(raw, style) if raw else ""

    rows: list[_DataPointRow] = []
    for dp in content.datapoints.values():
        refs = content.references.get(dp.id, References())
        cells = (
            dp.name,
            address(dp.write),
            address(dp.read),
            dp.dpt,
            ", ".join(dict.fromkeys(u.tile for u in refs.tiles)),
            ", ".join(dict.fromkeys(u.page for u in refs.logic)),
            ", ".join(refs.timers),
        )
        row = compared.get(dp.id)
        rows.append(
            _DataPointRow(
                dp.id,
                *cells[:4],
                row,
                *cells[4:],
                search=search_text([*cells, row.project_name if row else ""]),
            )
        )
    return rows


def _status_text(status: str) -> str:
    return {
        "same": S.NAME_SAME,
        "different": S.NAME_DIFFERENT,
        "spacing": S.NAME_SPACING,
        "ambiguous": S.NAME_AMBIGUOUS,
        "shared": S.NAME_SHARED,
        "not_in_project": S.NOT_IN_PROJECT,
    }.get(status, status)


def _check_rows(
    content: Content, style: GroupAddressStyle
) -> list[tuple[str, str, str]]:
    """The checks of the data points and tiles: (severity, kind of check, details)."""
    check = content.check

    def name(dp_id: str) -> str:
        dp = content.datapoints.get(dp_id)
        return dp.name if dp else dp_id

    rows: list[tuple[str, str, str]] = []
    for kind, clashes in (
        ("type_clash", check.type_clashes),
        ("shared_write", check.shared_writes),
    ):
        for clash in clashes:
            names = ", ".join(map(name, clash.datapoints))
            rows.append(
                ("warning", kind, f"{format_ga(clash.address, style)}: {names}")
            )
    rows += [("info", "without_address", name(i)) for i in check.without_address]
    rows += [("info", "unused", name(i)) for i in check.unused]
    for tile_id, slot in check.empty_slots:
        tile = content.tiles.get(tile_id)
        rows.append(("info", "empty_slot", f"{tile.name if tile else tile_id}: {slot}"))
    return rows


def _check_text(kind: str) -> str:
    return {
        "type_clash": S.CHECK_TYPE_CLASH,
        "shared_write": S.CHECK_SHARED_WRITE,
        "without_address": S.CHECK_WITHOUT_ADDRESS,
        "unused": S.CHECK_UNUSED,
        "empty_slot": S.CHECK_EMPTY_SLOT,
    }[kind]


def _tile_rows(content: Content) -> list[tuple[str, tuple[str, ...], str]]:
    """The tiles as their table shows them: (id, cells, search text)."""
    rows: list[tuple[str, tuple[str, ...], str]] = []
    for tile in content.tiles.values():
        slots = "; ".join(
            f"{slot.name}: "
            + ", ".join(
                content.datapoints[i].name
                for i in slot.datapoints
                if i in content.datapoints
            )
            for slot in tile.slots
        )
        cells = (
            tile.name,
            tile.channel_type or tile.type,
            ", ".join(map(content.place_name, tile.locations)),
            slots,
        )
        rows.append((tile.id, cells, search_text(cells)))
    return rows


def _start(label: str, work: Callable[[], None], asks: bool) -> object:
    return running_tasks.start(label, work, name="gira-x1", asks=asks)


def _use_text(use: AddressUse) -> str:
    return f"{use.page}: {use.node}" if use.node else use.page


def _state_text(state: str) -> str:
    return {
        "active": S.STATE_ACTIVE,
        "INACTIVE": S.STATE_INACTIVE,
        "UNASSIGNED": S.STATE_UNASSIGNED,
    }.get(state, state)


def _severity_text(severity: str) -> str:
    return {
        "error": S.SEVERITY_ERROR,
        "warning": S.SEVERITY_WARNING,
        "info": S.SEVERITY_INFO,
    }.get(severity, severity)


class GiraX1Plugin(IntegrationPlugin):
    name = "gira_x1"

    def __init__(
        self, api: PluginAPI, service: GiraX1Service, start: StartWork = _start
    ) -> None:
        self._api = api
        self._service = service
        self._start = start
        self._open_dialog: OpenFileDialog | None = None
        self._save_dialog: SaveFileDialog | None = None
        # The file chosen while the loaded logic has unsaved edits, until the user answers, and
        # the logic asked about.
        self._waiting: str | None = None
        self._asked_about: LogicProject | None = None
        self._discard_requested = False
        self._working = False
        # What a load or save tells, for the main thread: (worked, text).
        self._told: list[tuple[bool, str]] = []
        # The project's group addresses by raw address (a project can have one twice), and the
        # list they were made from.
        self._by_raw: dict[int, list[GroupAddressInfo]] = {}
        self._by_raw_from: list[GroupAddressInfo] | None = None
        # A file protected by a password, until the user gives it: (path, discard the edits).
        self._password_for: tuple[str, bool] | None = None
        self._password = ""
        self._password_requested = False
        self._datapoint_filter = ""
        self._tile_filter = ""
        # The rows of the data points and what they were made from.
        self._rows: list[_DataPointRow] = []
        self._rows_from: tuple[object, ...] | None = None
        self._checks: list[tuple[str, str, str]] = []
        self._checks_from: tuple[object, ...] | None = None
        self._tiles: list[tuple[str, tuple[str, ...], str]] = []
        self._tiles_from: Content | None = None
        # The data points the user is asked to rename.
        self._renames: list[NameRow] = []
        self._rename_requested = False
        self._csv_dialog: SaveFileDialog | None = None

    @classmethod
    def attach(cls, runtime: Runtime) -> GiraX1Plugin:
        service = find_integration(runtime.integrations, GiraX1Service)
        if service is None:
            raise RuntimeError("Gira X1 is not enabled")
        return cls(runtime.api, service)

    # --- loading and saving ---

    def _choose_file(self) -> None:
        self._open_dialog = file_dialogs.open_file(
            S.BTN_OPEN,
            "",
            [S.FILTER, "*.gpa *.zip", app_strings.FILE_DIALOG_ALL_FILES, "*"],
        )

    def _choose_target(self) -> None:
        project = self._service.project
        source = Path(project.source) if project is not None else None
        default = (
            str(source.with_name(f"{source.stem} edited.gpa"))
            if source is not None and source.is_file()
            else ""
        )
        # The logic never replaces a file, so the dialog does not ask about one.
        self._save_dialog = file_dialogs.save_file(
            S.BTN_SAVE,
            default,
            [S.FILTER, "*.gpa *.zip"],
            pfd.opt.force_overwrite,
            beside_project=False,
        )

    def _open(self, path: str, discard_changes: bool) -> None:
        if is_protected(path):
            self._password_for = (path, discard_changes)
            self._password_requested = True
        else:
            self._load(path, discard_changes)

    def _load(
        self, path: str, discard_changes: bool, password: str | None = None
    ) -> None:
        service = self._service
        # Discarded only if the logic is still the one the user was asked about.
        seen = self._asked_about if discard_changes else None

        def work() -> None:
            try:
                service.load(
                    path, discard_changes=discard_changes, password=password, seen=seen
                )
            except GiraLogicError as exc:
                self._told.append((False, str(exc)))
            else:
                project = service.project
                name = project.project_name if project is not None else ""
                self._told.append((True, S.LOADED.format(name=name or Path(path).name)))
            finally:
                self._working = False
                self._api.project.wake_ui()

        self._working = True
        self._start(S.TASK_LOAD, work, False)

    def _save(self, chosen: str) -> None:
        if chosen.lower().endswith(".zip"):
            path = chosen
        else:
            path = file_dialogs.with_extension(chosen, ".gpa")
        service = self._service

        def work() -> None:
            # The copy never replaces a file: one there before was not written now.
            existed = Path(path).exists()
            try:
                text = service.save(path)
            except GiraLogicError as exc:
                self._told.append((False, str(exc)))
            else:
                if not existed and Path(path).is_file():
                    file_dialogs.saved(path)
                    self._told.append((True, S.SAVED.format(path=path)))
                else:
                    # Nothing to save any more (an AI tool saved the edits meanwhile).
                    self._told.append((False, text))
            finally:
                self._working = False
                self._api.project.wake_ui()

        self._working = True
        self._start(S.TASK_SAVE, work, True)

    def _poll(self) -> None:
        if self._open_dialog is not None and self._open_dialog.ready(0):
            chosen = self._open_dialog.result()
            self._open_dialog = None
            if chosen:
                project = self._service.project
                if project is not None and project.unsaved_edits:
                    self._waiting = chosen[0]
                    self._asked_about = project
                    self._discard_requested = True
                else:
                    self._open(chosen[0], False)
        if self._save_dialog is not None and self._save_dialog.ready(0):
            target = self._save_dialog.result()
            self._save_dialog = None
            if target:
                self._save(target)
        if self._csv_dialog is not None and self._csv_dialog.ready(0):
            target = self._csv_dialog.result()
            self._csv_dialog = None
            if target:
                self._export_csv(target)
        while self._service.lost_edits:
            count = self._service.lost_edits.pop(0)
            self._api.tell_refused(S.EDITS_LOST(count).format(count=count))
        while self._told:
            worked, text = self._told.pop(0)
            if worked:
                if self._api.notify is not None:
                    self._api.notify(text)
            else:
                self._api.tell_refused(text)

    # --- what is shown ---

    # --- data points ---

    def _project_names(self) -> dict[int, list[str]]:
        return {
            raw: [ga.name for ga in gas]
            for raw, gas in self._project_addresses().items()
        }

    def _datapoints(self, content: Content) -> list[_DataPointRow]:
        self._project_addresses()
        style = self._api.project.group_address_style
        source = (content, self._by_raw_from, style)
        if self._rows_from is None or any(
            a is not b for a, b in zip(source, self._rows_from, strict=True)
        ):
            self._rows = _datapoint_rows(content, self._project_names(), style)
            self._rows_from = source
        return self._rows

    def _rename(self, rows: list[NameRow]) -> None:
        """Rename the data points as the user saw it; refused if they changed meanwhile."""
        service = self._service

        def make(archive: Archive, content: Content) -> Edit:
            for row in rows:
                dp = content.datapoints.get(row.datapoint)
                if dp is None or dp.name != row.name:
                    raise EditError(S.RENAME_CHANGED)
            return rename_datapoints(
                archive, content, {row.datapoint: row.new_name for row in rows}
            )

        def work() -> None:
            try:
                edit = service.change(make)
            except GiraLogicError as exc:
                self._told.append((False, str(exc)))
            else:
                count = len(edit.messages)
                self._told.append((True, S.RENAMED(count).format(count=count)))
            finally:
                self._working = False
                self._api.project.wake_ui()

        self._working = True
        self._start(S.TASK_RENAME, work, False)

    def _choose_csv(self) -> None:
        project = self._service.project
        stem = Path(project.source).stem if project is not None else ""
        self._csv_dialog = file_dialogs.save_file(
            S.EXPORT_CSV_TITLE,
            f"{stem or 'gira'} data points.csv",
            ["CSV", "*.csv"],
            beside_project=False,
        )

    def _export_csv(self, chosen: str) -> None:
        project = self._service.project
        if project is None:
            return
        path = file_dialogs.with_extension(chosen, ".csv")
        content = project.content
        by_id = {row.id: row for row in self._datapoints(content)}
        style = self._api.project.group_address_style
        header = (
            S.COLUMN_NAME,
            S.COLUMN_LOGICAL_NAME,
            S.COLUMN_SENDS_ON,
            S.COLUMN_READS_FROM,
            S.COLUMN_LISTENS_TO,
            S.COLUMN_TYPE,
            S.COLUMN_DEVICE,
            S.COLUMN_PROJECT_NAME,
            S.COLUMN_STATUS,
            S.COLUMN_TILES,
            S.COLUMN_LOGIC_PAGES,
            S.COLUMN_TIMERS,
        )
        rows: list[tuple[str, ...]] = []
        for dp in content.datapoints.values():
            row = by_id[dp.id]
            names = row.names
            rows.append(
                (
                    dp.name,
                    dp.logical_name,
                    row.sends_on,
                    row.reads_from,
                    ", ".join(format_ga(a, style) for a in dp.listeners),
                    dp.dpt,
                    dp.device,
                    names.project_name if names else "",
                    _status_text(names.status) if names else "",
                    row.tiles,
                    row.pages,
                    row.timers,
                )
            )
        try:
            write_csv(path, csv_text(header, rows))
        except OSError as exc:
            self._api.tell_refused(str(exc))
            return
        file_dialogs.saved(path)
        if self._api.notify is not None:
            self._api.notify(S.EXPORTED.format(path=path))

    # --- what is shown ---

    def render_window(self) -> None:
        self._poll()
        if self._discard_requested:
            self._discard_requested = False
            imgui.open_popup(_discard_title())
        self._render_discard()
        if self._password_requested:
            self._password_requested = False
            imgui.open_popup(_password_title())
        self._render_password()
        if self._rename_requested:
            self._rename_requested = False
            imgui.open_popup(_rename_title())
        self._render_rename()

    def _render_password(self) -> None:
        if not begin_dialog(_password_title(), width=QUESTION_WIDTH):
            # Closed some other way (Escape): nothing typed is kept.
            self._password = ""
            self._password_for = None
            return
        imgui.text_wrapped(S.PASSWORD_TEXT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._password = imgui.input_text(
            "##gira_x1_password",
            self._password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        clicked = dialog_buttons(
            app_strings.BTN_OK,
            app_strings.BTN_CANCEL,
            enabled=[bool(self._password), True],
        )
        waiting = self._password_for
        if (clicked == 0 or submitted) and waiting is not None and self._password:
            password, self._password = self._password, ""
            self._password_for = None
            path, discard = waiting
            project = self._service.project
            if (
                discard
                and project is not None
                and project.unsaved_edits
                and project is not self._asked_about
            ):
                # Edited while the password was asked for (by an AI tool): asked again.
                self._waiting, self._asked_about = path, project
                self._discard_requested = True
            else:
                self._load(path, discard, password)
            imgui.close_current_popup()
        elif clicked == 1:
            self._password_for = None
            self._password = ""
            imgui.close_current_popup()
        end_dialog()

    def _render_rename(self) -> None:
        if not begin_dialog(_rename_title(), width=QUESTION_WIDTH * 1.5):
            return
        count = len(self._renames)
        imgui.text_wrapped(S.TAKE_NAMES_TEXT(count).format(count=count))
        imgui.text_wrapped(S.TAKE_NAMES_HINT)
        height = imgui.get_text_line_height_with_spacing() * min(count + 1, 12)
        if begin_data_table(
            "##gira_x1_renames",
            2,
            _TABLE | imgui.TableFlags_.scroll_y,
            imgui.ImVec2(0, height + px(8)),
        ):
            imgui.table_setup_column(S.COLUMN_NAME)
            imgui.table_setup_column(S.COLUMN_NEW_NAME)
            imgui.table_setup_scroll_freeze(0, 1)
            data_table_headers()
            clipper = imgui.ListClipper()
            clipper.begin(count)
            while clipper.step():
                for index in range(clipper.display_start, clipper.display_end):
                    row = self._renames[index]
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text(row.name)
                    imgui.table_next_column()
                    imgui.text(row.new_name)
            imgui.end_table()
        clicked = dialog_buttons(S.BTN_RENAME, app_strings.BTN_CANCEL)
        if clicked == 0:
            self._rename(self._renames)
        if clicked is not None:
            self._renames = []
            imgui.close_current_popup()
        end_dialog()

    def _render_discard(self) -> None:
        if not begin_dialog(_discard_title(), width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(S.DISCARD_TEXT)
        clicked = dialog_buttons(S.BTN_DISCARD, app_strings.BTN_CANCEL)
        if clicked is not None:
            project = self._service.project
            if clicked != 0 or self._waiting is None:
                self._waiting = None
            elif (
                project is not None
                and project.unsaved_edits
                and project is not self._asked_about
            ):
                # The logic changed while asked (an AI tool edited it): asked again.
                self._asked_about = project
                self._discard_requested = True
            else:
                self._open(self._waiting, True)
                self._waiting = None
            imgui.close_current_popup()
        end_dialog()

    def device_tab(self, device: Device) -> str | None:
        app = device.app
        return S.TAB if app is not None and is_gira_x1(app.id) else None

    def render_device_tab(self, device: Device) -> None:
        project = self._service.project
        imgui.begin_disabled(self._working)
        if imgui.button(S.BTN_OPEN):
            self._choose_file()
        imgui.set_item_tooltip(S.OPEN_HINT)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.BTN_SAVE))
        imgui.begin_disabled(
            self._working or project is None or not project.unsaved_edits
        )
        if imgui.button(S.BTN_SAVE):
            self._choose_target()
        imgui.set_item_tooltip(S.SAVE_HINT)
        imgui.end_disabled()
        if project is None:
            imgui.text_wrapped(S.NOTHING_LOADED)
            return
        imgui.text(project.project_name)
        imgui.text_disabled(project.source)
        if project.protected:
            imgui.text_disabled(S.PROTECTED)
        if project.unsaved_edits:
            imgui.text_colored(
                status_color("warning"),
                S.UNSAVED(project.unsaved_edits).format(count=project.unsaved_edits),
            )
        if not begin_tab_bar("##gira_x1_tabs"):
            return
        content = project.content
        checks = self._content_checks(content)
        tabs = (
            (S.TAB_PAGES, len(project.pages), "pages", self._render_pages),
            (
                S.TAB_CHECKS,
                len(project.findings) + len(checks),
                "checks",
                self._render_checks,
            ),
            (
                S.TAB_ADDRESSES,
                len(project.addresses),
                "addresses",
                self._render_addresses,
            ),
            (
                S.TAB_DATAPOINTS,
                len(content.datapoints),
                "datapoints",
                self._render_datapoints,
            ),
            (S.TAB_TILES, len(content.tiles), "tiles", self._render_tiles),
        )
        for label, count, key, render in tabs:
            if imgui.begin_tab_item(f"{label} ({count})###{key}")[0]:
                render(project)
                imgui.end_tab_item()
        imgui.end_tab_bar()

    def _render_pages(self, project: LogicProject) -> None:
        if not begin_data_table("##gira_x1_pages", 4, _TABLE, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.COLUMN_NAME)
        imgui.table_setup_column(S.COLUMN_STATE)
        imgui.table_setup_column(S.COLUMN_NODES)
        imgui.table_setup_column(S.COLUMN_CONNECTIONS)
        data_table_headers()
        for page in project.pages:
            imgui.push_id(page.id)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(page.name)
            imgui.table_next_column()
            state = _state_text(page.state)
            if page.state == "active":
                imgui.text(state)
            else:
                imgui.text_disabled(state)
            imgui.table_next_column()
            imgui.text(str(page.nodes))
            imgui.table_next_column()
            imgui.text(str(page.connections))
            imgui.pop_id()
        imgui.end_table()

    def _content_checks(self, content: Content) -> list[tuple[str, str, str]]:
        style = self._api.project.group_address_style
        if self._checks_from is None or any(
            a is not b for a, b in zip((content, style), self._checks_from, strict=True)
        ):
            self._checks = _check_rows(content, style)
            self._checks_from = (content, style)
        return self._checks

    def _render_checks(self, project: LogicProject) -> None:
        checks = self._content_checks(project.content)
        if not project.findings and not checks:
            imgui.text_disabled(S.NO_FINDINGS)
            return
        if project.findings:
            self._render_findings(project)
        if checks:
            imgui.separator_text(S.CHECKS_CONTENT)
            self._render_content_checks(checks)

    def _render_content_checks(self, checks: list[tuple[str, str, str]]) -> None:
        if not begin_data_table(
            "##gira_x1_content_checks", 3, _TABLE, scroll_when_narrow=True
        ):
            return
        imgui.table_setup_column(S.COLUMN_SEVERITY)
        imgui.table_setup_column(S.COLUMN_CHECK)
        imgui.table_setup_column(S.COLUMN_DETAILS)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(checks))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                severity, kind, details = checks[index]
                imgui.table_next_row()
                imgui.table_next_column()
                text = _severity_text(severity)
                if severity == "info":
                    imgui.text(text)
                else:
                    imgui.text_colored(status_color(severity), text)
                imgui.table_next_column()
                imgui.text(_check_text(kind))
                imgui.table_next_column()
                imgui.text(details)
        imgui.end_table()

    def _render_findings(self, project: LogicProject) -> None:
        if not begin_data_table("##gira_x1_checks", 5, _TABLE, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.COLUMN_SEVERITY)
        imgui.table_setup_column(S.COLUMN_CODE)
        imgui.table_setup_column(S.COLUMN_PAGE)
        imgui.table_setup_column(S.COLUMN_NODE)
        imgui.table_setup_column(S.COLUMN_MESSAGE)
        data_table_headers()
        for index, finding in enumerate(project.findings):
            imgui.push_id(index)
            imgui.table_next_row()
            imgui.table_next_column()
            severity = _severity_text(finding.severity)
            if finding.severity == "info":
                imgui.text(severity)
            else:
                imgui.text_colored(status_color(finding.severity), severity)
            imgui.table_next_column()
            imgui.text(finding.code)
            imgui.table_next_column()
            imgui.text(finding.page)
            imgui.table_next_column()
            imgui.text(finding.node)
            imgui.table_next_column()
            imgui.text_wrapped(finding.message)
            imgui.pop_id()
        imgui.end_table()

    def _project_addresses(self) -> dict[int, list[GroupAddressInfo]]:
        addresses = self._api.project.group_addresses
        if addresses is not self._by_raw_from:
            by_raw: dict[int, list[GroupAddressInfo]] = {}
            for ga in addresses:
                by_raw.setdefault(ga.raw, []).append(ga)
            self._by_raw = by_raw
            self._by_raw_from = addresses
        return self._by_raw

    def _render_addresses(self, project: LogicProject) -> None:
        if not project.addresses:
            imgui.text_disabled(S.NO_ADDRESSES)
            return
        if not begin_data_table(
            "##gira_x1_addresses", 5, _TABLE, scroll_when_narrow=True
        ):
            return
        imgui.table_setup_column(S.COLUMN_ADDRESS)
        imgui.table_setup_column(S.COLUMN_PROJECT_NAME)
        imgui.table_setup_column(S.COLUMN_DATA_POINTS)
        imgui.table_setup_column(S.COLUMN_SENT_BY)
        imgui.table_setup_column(S.COLUMN_TRIGGERS)
        data_table_headers()
        known = self._project_addresses()
        style = self._api.project.group_address_style
        for raw, address in project.addresses.items():
            imgui.push_id(raw)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(format_ga(raw, style))
            imgui.table_next_column()
            matches = known.get(raw)
            if not matches:
                imgui.text_colored(status_color("warning"), S.NOT_IN_PROJECT)
            else:
                imgui.text_wrapped(", ".join(ga.name for ga in matches))
            imgui.table_next_column()
            imgui.text_wrapped(", ".join(address.datapoints))
            imgui.table_next_column()
            imgui.text_wrapped(", ".join(map(_use_text, address.sends)))
            imgui.table_next_column()
            imgui.text_wrapped(", ".join(map(_use_text, address.triggers)))
            imgui.pop_id()
        imgui.end_table()

    def _render_datapoints(self, project: LogicProject) -> None:
        content = project.content
        if not content.datapoints:
            imgui.text_disabled(S.NO_DATAPOINTS)
            return
        rows = self._datapoints(content)
        renames = [
            row.names
            for row in rows
            if row.names and row.names.status in _RENAMES and row.names.new_name
        ]
        imgui.begin_disabled(self._working or not renames)
        if imgui.button(S.BTN_TAKE_NAMES):
            self._renames = renames
            self._rename_requested = True
        imgui.set_item_tooltip(S.TAKE_NAMES_HINT)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.BTN_EXPORT_CSV))
        if imgui.button(S.BTN_EXPORT_CSV):
            self._choose_csv()
        self._datapoint_filter = filter_box(
            "##gira_x1_datapoint_filter",
            widget_strings.SEARCH_HINT,
            self._datapoint_filter,
        )
        words = search_words(self._datapoint_filter)
        shown = [row for row in rows if has_words(words, row.search)]
        if not begin_data_table(
            "##gira_x1_datapoints", 8, _TABLE, scroll_when_narrow=True
        ):
            return
        for label in (
            S.COLUMN_NAME,
            S.COLUMN_SENDS_ON,
            S.COLUMN_READS_FROM,
            S.COLUMN_TYPE,
            S.COLUMN_PROJECT_NAME,
            S.COLUMN_TILES,
            S.COLUMN_LOGIC_PAGES,
            S.COLUMN_TIMERS,
        ):
            imgui.table_setup_column(label)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(shown))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                self._render_datapoint(shown[index])
        imgui.end_table()

    def _render_datapoint(self, row: _DataPointRow) -> None:
        imgui.push_id(row.id)
        imgui.table_next_row()
        for text in (row.name, row.sends_on, row.reads_from, row.dpt):
            imgui.table_next_column()
            imgui.text(text)
        imgui.table_next_column()
        names = row.names
        if names is None:
            imgui.text("")
        elif names.status == "same":
            imgui.text(names.project_name)
        elif names.status == "not_in_project":
            imgui.text_disabled(S.NOT_IN_PROJECT)
        elif names.status in _RENAMES:
            imgui.text_colored(status_color("warning"), names.project_name)
            imgui.set_item_tooltip(_status_text(names.status))
        else:
            imgui.text_disabled(names.project_name)
            imgui.set_item_tooltip(_status_text(names.status))
        for text in (row.tiles, row.pages, row.timers):
            imgui.table_next_column()
            imgui.text(text)
        imgui.pop_id()

    def _render_tiles(self, project: LogicProject) -> None:
        content = project.content
        if not content.tiles:
            imgui.text_disabled(S.NO_TILES)
            return
        self._tile_filter = filter_box(
            "##gira_x1_tile_filter", widget_strings.SEARCH_HINT, self._tile_filter
        )
        words = search_words(self._tile_filter)
        if not begin_data_table("##gira_x1_tiles", 4, _TABLE, scroll_when_narrow=True):
            return
        imgui.table_setup_column(S.COLUMN_NAME)
        imgui.table_setup_column(S.COLUMN_TYPE)
        imgui.table_setup_column(S.COLUMN_ROOMS)
        imgui.table_setup_column(S.COLUMN_DATA_POINTS)
        data_table_headers()
        if content is not self._tiles_from:
            self._tiles = _tile_rows(content)
            self._tiles_from = content
        shown = [row for row in self._tiles if has_words(words, row[2])]
        clipper = imgui.ListClipper()
        clipper.begin(len(shown))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                tile_id, cells, _ = shown[index]
                imgui.push_id(tile_id)
                imgui.table_next_row()
                for text in cells:
                    imgui.table_next_column()
                    imgui.text(text)
                imgui.pop_id()
        imgui.end_table()

    def render_group_address(self, raw: int) -> None:
        """Below a group address's details: the logic pages that use it."""
        project = self._service.project
        address = project.addresses.get(raw) if project is not None else None
        if address is None:
            return
        imgui.spacing()
        imgui.separator_text(S.TAB)
        if not begin_data_table(
            "##gira_x1_usage", 3, imgui.TableFlags_.borders_inner_h
        ):
            return
        imgui.table_setup_column(S.COLUMN_PAGE)
        imgui.table_setup_column(S.COLUMN_NODE)
        imgui.table_setup_column(S.COLUMN_USE)
        data_table_headers()
        rows = [(u, S.USE_SENDS) for u in address.sends] + [
            (u, S.USE_TRIGGERED) for u in address.triggers
        ]
        for index, (use, text) in enumerate(rows):
            imgui.push_id(index)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(use.page)
            imgui.table_next_column()
            imgui.text(use.node)
            imgui.table_next_column()
            imgui.text(text)
            imgui.pop_id()
        imgui.end_table()
