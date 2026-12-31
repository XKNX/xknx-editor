"""The ABB i-bus tab: draws what ``abb_ibus.view`` gives of a device the i-bus Tool knows,
and passes what the user does to its :class:`AbbIbusSession`."""

from __future__ import annotations

import math
from collections.abc import Hashable
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_text_indent
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.number_field import number_field
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.abb_ibus.session import (
    AbbIbusSession,
    AbbIbusSessions,
    DescriptionLoader,
)
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.plugins.project.abb_ibus.view import (
    PageView,
    TabView,
    page_view,
    tab_view,
)
from xknxeditor.app.plugins.project.tab_blocks import (
    ActionView,
    CellView,
    InputValue,
    InputView,
    RowView,
    TableView,
    ValuesView,
)
from xknxeditor.app.programming_abb_ibus import ibus_device
from xknxeditor.proj.core.whole_file import write_whole_text


@dataclass
class _Saving:
    """Saving a report: the file dialog, and what came of it."""

    dialog: file_dialogs.SaveFileDialog | None = None
    text: str = ""
    message: str = ""
    failed: bool = False


@dataclass
class _Shown:
    """What only this tab keeps of a session."""

    # What is typed into the number fields that hold no number in their range.
    typed_numbers: dict[Hashable, str] = field(default_factory=dict[Hashable, str])
    asking_changes: bool = False
    saving: _Saving = field(default_factory=_Saving)


def _wrapped(text: str, color: imgui.ImVec4) -> None:
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _hint(text: str) -> None:
    _wrapped(text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))


def input_widget(
    field: InputView,
    widget_id: str,
    typed: dict[Hashable, str],
    typed_key: Hashable,
    *,
    width: float | None = None,
) -> InputValue | None:
    """The input ``field``; returns the value entered, None for a whole number that is not in
    the range, which ``typed`` keeps under ``typed_key``. In a table cell (``width`` -1) a
    checkbox has no text."""
    value = field.value
    imgui.push_id(widget_id)
    try:
        if field.kind == "bool":
            text = "##value" if width is not None else field.text
            changed, checked = checkbox(text, bool(value), centred=width is None)
            return checked if changed else value
        imgui.set_next_item_width(imgui.get_font_size() * 9 if width is None else width)
        if field.kind == "int":
            return number_field(
                f"##{field.key}",
                None if value is None else int(value),
                int(field.minimum),
                int(field.maximum),
                typed,
                typed_key,
            )
        if field.kind == "choice":
            assert value is not None  # only a number can be refused
            values = [c.value for c in field.choices]
            changed, index = combo(
                f"##{field.key}", values.index(value), [c.text for c in field.choices]
            )
            return values[index] if changed else value
        changed, number = imgui.input_double(
            f"##{field.key}", math.nan if value is None else float(value)
        )
        if not changed:
            return value
        return float(min(max(number, field.minimum), field.maximum))
    finally:
        imgui.pop_id()


def _input_width(field: InputView) -> float:
    """The width of an input with its text."""
    text = imgui.calc_text_size(field.text).x
    if field.kind == "bool":
        return checkbox_text_indent() + text
    return imgui.get_font_size() * 9 + imgui.get_style().item_spacing.x + text


class AbbIbusPanel:
    """One panel per project; each device keeps its session."""

    def __init__(
        self, sessions: AbbIbusSessions, loader: DescriptionLoader | None = None
    ) -> None:
        self.sessions = sessions
        self._loader = DescriptionLoader() if loader is None else loader
        self._choosing: file_dialogs.OpenFileDialog | None = None
        self._shown: WeakKeyDictionary[AbbIbusSession, _Shown] = WeakKeyDictionary()

    def shown(self, session: AbbIbusSession) -> _Shown:
        return self._shown.setdefault(session, _Shown())

    def render(self, device: Device, connected: bool) -> None:
        if ibus_device(device.app.id if device.app else None) is None:
            return
        session = self.sessions.of(device)
        imgui.push_id(f"abb_ibus_{self.sessions.project.generation}_{device.node_id}")
        try:
            self._load_descriptions()
            session.update()
            tab = tab_view(session, connected=connected)
            _hint(tab.about)
            self._descriptions(tab)
            imgui.begin_disabled(tab.busy)
            if len(tab.channels) > 1:
                _, channel = combo(S.CHANNEL, tab.channel, list(tab.channels))
                if channel != tab.channel:
                    session.choose_channel(channel)
                    tab = tab_view(session, connected=connected)
            changed, allow = checkbox(S.ALLOW_CHANGES_OPTION, tab.allow_changes)
            if changed:
                if allow:
                    self.shown(session).asking_changes = True
                else:
                    session.allow(False)
            imgui.end_disabled()
            for notice in tab.notices:
                if notice.kind == "hint":
                    _hint(notice.text)
                else:
                    _wrapped(notice.text, status_color(notice.kind))
            self._save_report(session)
            self._ask_changes(session)
            self._confirm(session)
            if len(tab.pages) == 1:
                self._page(session, tab.pages[0][0], connected)
            elif begin_tab_bar("##abb_ibus_pages"):
                for key, title in tab.pages:
                    if imgui.begin_tab_item(f"{title}###{key}")[0]:
                        self._page(session, key, connected)
                        imgui.end_tab_item()
                imgui.end_tab_bar()
            typed = self.shown(session).typed_numbers
            session.refresh(
                connected=connected,
                # Else 1 would be read instead of 12.
                typing=("item", session.page) in typed
                or (bool(typed) and imgui.is_any_item_active()),
            )
        finally:
            imgui.pop_id()

    def _load_descriptions(self) -> None:
        """Load the device descriptions of the file chosen."""
        if self._choosing is not None and self._choosing.ready(0):
            chosen = self._choosing.result()
            self._choosing = None
            if chosen:
                self._loader.start(chosen[0])
        self._loader.update()

    def _descriptions(self, tab: TabView) -> None:
        """Offer to load the device descriptions the device lacks."""
        loader = self._loader
        if not tab.descriptions_needed:
            return
        _wrapped(tab.descriptions_needed, status_color("warning"))
        _hint(S.DESCRIPTIONS_HINT)
        imgui.begin_disabled(self._choosing is not None or loader.reading)
        if imgui.button(S.LOAD_DESCRIPTIONS):
            loader.message = ""
            self._choosing = file_dialogs.open_file(
                S.LOAD_DESCRIPTIONS, filters=[S.DESCRIPTION_FILES, "*.msi *.dll"]
            )
        imgui.end_disabled()
        if loader.reading:
            _hint(S.READING_DESCRIPTIONS)
        elif loader.message:
            _wrapped(loader.message, status_color("error" if loader.failed else "info"))

    def _save_report(self, session: AbbIbusSession) -> None:
        """Ask where to save a report read, and save it as text."""
        saving = self.shown(session).saving
        report = session.take_report() if saving.dialog is None else None
        if report is not None:
            name, saving.text = report
            saving.message = ""
            saving.dialog = file_dialogs.save_file(
                S.SAVE_REPORT, name, [S.TEXT_FILES, "*.txt"]
            )
        if saving.dialog is not None and saving.dialog.ready(0):
            path = saving.dialog.result()
            saving.dialog = None
            if path:
                path = file_dialogs.with_extension(path, ".txt")
                try:
                    write_whole_text(path, saving.text)
                except OSError as exc:
                    saving.message = S.REPORT_FAILED.format(error=exc)
                    saving.failed = True
                else:
                    file_dialogs.saved(path)
                    saving.message = S.REPORT_SAVED.format(path=path)
                    saving.failed = False
            saving.text = ""
        if saving.message:
            _wrapped(saving.message, status_color("error" if saving.failed else "info"))

    def _ask_changes(self, session: AbbIbusSession) -> None:
        title = f"{S.ALLOW_CHANGES}###abb_ibus_allow"
        shown = self.shown(session)
        if shown.asking_changes:
            imgui.open_popup(title)
            shown.asking_changes = False
        if begin_dialog(title, width=QUESTION_WIDTH):
            imgui.text_wrapped(S.ALLOW_CHANGES_WARNING)
            clicked = dialog_buttons(S.CONTINUE, S.CANCEL)
            if clicked is not None:
                session.allow(clicked == 0)
                imgui.close_current_popup()
            end_dialog()

    def _confirm(self, session: AbbIbusSession) -> None:
        title = f"{S.CONFIRM_TITLE}###abb_ibus_confirm"
        question = session.question
        if closed_by_error(title) and question is not None:
            session.answer(question.number, False)
            question = None
        if question is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            if question is None:
                # What was asked about is out of date.
                imgui.close_current_popup()
                end_dialog()
                return
            imgui.text_wrapped(label(question.action.confirm))
            clicked = dialog_buttons(S.CONTINUE, S.CANCEL)
            if clicked is not None:
                session.answer(question.number, clicked == 0)
                imgui.close_current_popup()
            end_dialog()

    def _action_button(
        self,
        session: AbbIbusSession,
        page: PageView,
        action: ActionView,
        row: str | None = None,
    ) -> None:
        imgui.push_id(action.key)
        for index, entry in enumerate(action.inputs):
            if index:
                same_line_if_fits(_input_width(entry))
            entered = input_widget(
                entry,
                entry.key,
                self.shown(session).typed_numbers,
                ("input", page.key, action.key, entry.key),
            )
            if entered != entry.value:
                session.enter(page.key, action.key, entry.key, entered)
            if entry.kind != "bool":
                same_line_if_fits(imgui.calc_text_size(entry.text).x)
                imgui.text(entry.text)
        if action.inputs:
            same_line_if_fits(button_width(action.text))
        imgui.begin_disabled(not action.enabled)
        if imgui.button(action.text) and action.enabled:
            session.run(page.key, action.key, row, seen=page.seen)
        imgui.end_disabled()
        if action.reason and imgui.is_item_hovered(
            imgui.HoveredFlags_.for_tooltip | imgui.HoveredFlags_.allow_when_disabled
        ):
            imgui.set_tooltip(action.reason)
        imgui.pop_id()

    def _page(self, session: AbbIbusSession, key: str, connected: bool) -> None:
        session.page = key
        page = page_view(session, key, connected=connected)
        imgui.push_id(key)
        imgui.begin_disabled(not page.can_choose)
        if page.item is not None:
            item = input_widget(
                page.item, "item", self.shown(session).typed_numbers, ("item", key)
            )
            if item != page.item.value:
                session.choose_item(key, item)
                page = page_view(session, key, connected=connected)
            imgui.same_line()
            imgui.text(page.item.text if page.item is not None else "")
        imgui.begin_disabled(not page.can_read)
        if imgui.button(S.READ):
            session.read(key)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.AUTO_REFRESH) + imgui.get_frame_height())
        _, session.auto_refresh = checkbox(
            S.AUTO_REFRESH, session.auto_refresh, centred=True
        )
        imgui.end_disabled()
        if page.hint:
            _hint(page.hint)
        for note in page.notes:
            _wrapped(note, status_color("warning"))
        for block in page.blocks:
            imgui.separator_text(block.title)
            if block.kind == "values":
                self._values(block)
            else:
                self._table(session, page, block)
        if page.actions:
            imgui.separator()
            for action in page.actions:
                self._action_button(session, page, action)
        imgui.pop_id()

    def _values(self, block: ValuesView) -> None:
        flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
        if not begin_data_table(block.key, 2, flags):
            return
        for name, value in block.lines:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(name)
            imgui.table_next_column()
            imgui.text(value)
        imgui.end_table()

    def _table(self, session: AbbIbusSession, page: PageView, table: TableView) -> None:
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        line = imgui.get_frame_height_with_spacing()
        height = min(
            line * (len(table.rows) + 2),
            max(line * 4, imgui.get_content_region_avail().y * 0.55),
        )
        imgui.push_id(table.key)
        if begin_data_table(
            "rows", len(table.columns) + 1, flags, imgui.ImVec2(0, height)
        ):
            imgui.table_setup_column(table.row_title)
            for column in table.columns:
                imgui.table_setup_column(column.text)
            data_table_headers()
            for row in table.rows:
                self._row(session, page, table, row)
            imgui.end_table()
        if table.selection:
            if table.selected is None:
                _hint(table.selection)
            else:
                imgui.text(table.selection)
        for action in table.actions:
            self._action_button(session, page, action, table.selected)
        if table.apply is not None:
            self._action_button(session, page, table.apply)
            same_line_if_fits(button_width(S.DISCARD_CHANGES))
            imgui.begin_disabled(not table.can_discard)
            if imgui.button(S.DISCARD_CHANGES):
                session.discard(page.key, table.key, seen=page.seen)
            imgui.end_disabled()
        imgui.pop_id()

    def _row(
        self, session: AbbIbusSession, page: PageView, table: TableView, row: RowView
    ) -> None:
        imgui.push_id(row.key)
        imgui.table_next_row()
        imgui.table_next_column()
        if imgui.selectable(row.text, row.selected)[0]:
            session.select(page.key, table.key, row.key, seen=page.seen)
        for cell in row.cells:
            imgui.table_next_column()
            if cell.input is None:
                imgui.text(cell.text)
            else:
                self._cell(session, page, table, row, cell, cell.input)
        imgui.pop_id()

    def _cell(
        self,
        session: AbbIbusSession,
        page: PageView,
        table: TableView,
        row: RowView,
        cell: CellView,
        field: InputView,
    ) -> None:
        item = None if page.item is None else page.item.value
        imgui.begin_disabled(not cell.editable)
        entered = input_widget(
            field,
            cell.column,
            self.shown(session).typed_numbers,
            ("cell", page.key, page.channel, item, table.key, row.key, cell.column),
            width=-1,
        )
        imgui.end_disabled()
        if entered != field.value:
            session.edit(
                page.key, table.key, row.key, cell.column, entered, seen=page.seen
            )
