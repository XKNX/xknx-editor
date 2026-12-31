"""The ABB i-bus tab: draws the pages of a device the i-bus Tool knows and its actions; what
happens with them is the :class:`AbbIbusSession`'s."""

from __future__ import annotations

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
    TableKey,
    ViewKey,
    complete,
)
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.programming_abb_ibus import format_value, ibus_device
from xknxeditor.proj.core.whole_file import write_whole_text
from xknxeditor.vendor.ibus import missing_descriptions
from xknxeditor.vendor.ibus.model import (
    Action,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Row,
    Table,
    Value,
    Values,
)
from xknxeditor.vendor.ibus.model import Device as IbusDevice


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


def value_text(value: Value, unit: str = "") -> str:
    """A value as the tab shows it."""
    return format_value(value, label, unit)


def param_widget(
    param: Param,
    value: ParamValue | None,
    widget_id: str,
    typed: dict[Hashable, str],
    typed_key: Hashable,
    *,
    width: float | None = None,
) -> ParamValue | None:
    """The input of ``param`` showing ``value``; returns the value entered, None for a whole
    number that is not in the range, which ``typed`` keeps under ``typed_key``. In a table cell
    (``width`` -1) a checkbox has no text."""
    imgui.push_id(widget_id)
    try:
        if param.kind == "bool":
            text = "##value" if width is not None else label(param.label)
            changed, checked = checkbox(text, bool(value), centred=width is None)
            return checked if changed else value
        imgui.set_next_item_width(imgui.get_font_size() * 9 if width is None else width)
        if param.kind == "int":
            return number_field(
                f"##{param.key}",
                None if value is None else int(value),
                int(param.minimum),
                int(param.maximum),
                typed,
                typed_key,
            )
        assert value is not None  # only a whole number can be refused
        if param.kind == "choice":
            values: list[ParamValue] = [c.value for c in param.choices]
            texts = [label(c.label) for c in param.choices]
            if value not in values:
                # A value the device reported that is not a choice stays as it is.
                values.append(value)
                texts.append(value_text(value))
            changed, index = combo(f"##{param.key}", values.index(value), texts)
            return values[index] if changed else value
        changed, number = imgui.input_double(f"##{param.key}", float(value))
        if not changed:
            return value
        return float(min(max(number, param.minimum), param.maximum))
    finally:
        imgui.pop_id()


def param_text(param: Param) -> str:
    """The text beside an input, with its unit."""
    text = label(param.label)
    return f"{text} ({param.unit})" if param.unit else text


def action_text(action: Action) -> str:
    """An action's button: one that asks first ends with "…"."""
    text = label(action.label)
    return f"{text}…" if action.confirm and not text.endswith("…") else text


def _param_width(param: Param) -> float:
    """The width of an input with its text."""
    text = imgui.calc_text_size(param_text(param)).x
    if param.kind == "bool":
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
        found = ibus_device(device.app.id if device.app else None)
        if found is None:
            return
        session = self.sessions.of(device)
        imgui.push_id(f"abb_ibus_{self.sessions.project.generation}_{device.node_id}")
        try:
            _hint(f"{found.product.name}: {S.NOT_VERIFIED}")
            self._descriptions(found)
            session.update()
            busy = session.busy
            imgui.begin_disabled(busy)
            if len(found.channels) > 1:
                _, channel = combo(
                    S.CHANNEL,
                    min(session.channel, len(found.channels) - 1),
                    list(found.channels),
                )
                session.choose_channel(channel)
            changed, allow = checkbox(S.ALLOW_CHANGES_OPTION, session.allow_changes)
            if changed:
                if allow:
                    self.shown(session).asking_changes = True
                else:
                    session.allow(False)
            imgui.end_disabled()
            error = session.error
            if not device.individual_address:
                _hint(S.NO_ADDRESS)
                connected = False
            elif not connected:
                _hint(S.CONNECT_FIRST)
            if error:
                _wrapped(error, status_color("error"))
            if (
                session.channel in session.outdated
                and not busy
                and error != S.ADDRESSES_CHANGED
            ):
                _wrapped(S.ADDRESSES_CHANGED, status_color("warning"))
            self._save_report(session)
            self._ask_changes(session)
            self._confirm(session)
            pages = found.pages()
            if len(pages) == 1:
                session.page = pages[0].key
                self._page(pages[0], session, busy, connected)
            elif begin_tab_bar("##abb_ibus_pages"):
                for page in pages:
                    if imgui.begin_tab_item(f"{label(page.title)}###{page.key}")[0]:
                        session.page = page.key
                        self._page(page, session, busy, connected)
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

    def _descriptions(self, found: IbusDevice) -> None:
        """Offer to load the device descriptions the device lacks."""
        loader = self._loader
        if self._choosing is not None and self._choosing.ready(0):
            chosen = self._choosing.result()
            self._choosing = None
            if chosen:
                loader.start(chosen[0])
        loader.update()
        missing = missing_descriptions(found)
        if missing is None:
            return
        _wrapped(label(missing.text), status_color("warning"))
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
            session.answer(question, False)
            question = None
        if question is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            if question is None:
                # What was asked about is out of date.
                imgui.close_current_popup()
                end_dialog()
                return
            imgui.text_wrapped(question.text)
            clicked = dialog_buttons(S.CONTINUE, S.CANCEL)
            if clicked is not None:
                session.answer(question, clicked == 0)
                imgui.close_current_popup()
            end_dialog()

    def _action_button(
        self,
        session: AbbIbusSession,
        page: str,
        action: Action,
        row: str | None,
        enabled: bool,
        seen: int,
    ) -> None:
        imgui.push_id(action.key)
        inputs = session.action_inputs(page, action)
        for index, param in enumerate(action.params):
            if index:
                same_line_if_fits(_param_width(param))
            inputs[param.key] = param_widget(
                param,
                inputs[param.key],
                param.key,
                self.shown(session).typed_numbers,
                ("input", page, action.key, param.key),
            )
            if param.kind != "bool":
                text = param_text(param)
                same_line_if_fits(imgui.calc_text_size(text).x)
                imgui.text(text)
        text = action_text(action)
        if action.params:
            same_line_if_fits(button_width(text))
        allowed = (
            enabled
            and (session.allow_changes or not action.changes)
            and complete(inputs) is not None
        )
        imgui.begin_disabled(not allowed)
        if imgui.button(text) and allowed:
            session.run(page, action.key, row, seen=seen)
        imgui.end_disabled()
        imgui.pop_id()

    def _page(
        self, page: Page, session: AbbIbusSession, busy: bool, connected: bool
    ) -> None:
        imgui.push_id(page.key)
        imgui.begin_disabled(busy or not connected)
        if page.item is not None:
            item = param_widget(
                page.item,
                session.item(page.key),
                "item",
                self.shown(session).typed_numbers,
                ("item", page.key),
            )
            session.choose_item(page.key, item)
            imgui.same_line()
            imgui.text(label(page.item.label))
        refused = page.item is not None and session.item(page.key) is None
        imgui.begin_disabled(refused)
        if imgui.button(S.READ):
            session.read(page.key)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.AUTO_REFRESH) + imgui.get_frame_height())
        _, session.auto_refresh = checkbox(
            S.AUTO_REFRESH, session.auto_refresh, centred=True
        )
        imgui.end_disabled()
        if refused:
            # Nothing is shown for it, and nothing can be done with it.
            imgui.pop_id()
            return
        seen = session.seen
        view = session.view(page.key)
        current = session.pages.get(view)
        if current is None:
            _hint(S.READ_FIRST)
        else:
            for note in current.notes:
                _wrapped(label(note.text), status_color("warning"))
            for block in page.blocks:
                imgui.separator_text(label(block.title))
                if isinstance(block, Values):
                    self._values(block, current)
                else:
                    self._table(view, block, current, session, busy, connected, seen)
        if page.actions:
            imgui.separator()
            for action in page.actions:
                self._action_button(
                    session, page.key, action, None, not busy and connected, seen
                )
        imgui.pop_id()

    def _values(self, block: Values, current: PageState) -> None:
        values = current.values.get(block.key, {})
        flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
        if not begin_data_table(block.key, 2, flags):
            return
        for item in block.fields:
            if item.key not in values:
                continue
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(label(item.label))
            imgui.table_next_column()
            imgui.text(value_text(values[item.key], item.unit))
        imgui.end_table()

    def _table(
        self,
        view: ViewKey,
        table: Table,
        current: PageState,
        session: AbbIbusSession,
        busy: bool,
        connected: bool,
        seen: int,
    ) -> None:
        rows = current.rows.get(table.key, [])
        page = view[0]
        key: TableKey = (*view, table.key)
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        line = imgui.get_frame_height_with_spacing()
        height = min(
            line * (len(rows) + 2),
            max(line * 4, imgui.get_content_region_avail().y * 0.55),
        )
        imgui.push_id(table.key)
        if begin_data_table(
            "rows", len(table.columns) + 1, flags, imgui.ImVec2(0, height)
        ):
            imgui.table_setup_column("#")
            for column in table.columns:
                imgui.table_setup_column(
                    label(column.label) + (f" ({column.unit})" if column.unit else "")
                )
            data_table_headers()
            for row in rows:
                self._row(table, row, session, key, busy, seen)
            imgui.end_table()
        selected = session.selected.get(key)
        enabled = not busy and connected
        if table.actions:
            row = next((r for r in rows if r.key == selected), None)
            if row is None:
                _hint(S.SELECT_ROW)
            else:
                imgui.text(S.SELECTED_ROW.format(row=value_text(row.label)))
            for action in table.actions:
                self._action_button(
                    session,
                    page,
                    action,
                    selected,
                    enabled and row is not None,
                    seen,
                )
        if table.apply is not None:
            changed, valid = session.changes(key)
            self._action_button(
                session, page, table.apply, None, enabled and changed and valid, seen
            )
            same_line_if_fits(button_width(S.DISCARD_CHANGES))
            imgui.begin_disabled(not changed or busy)
            if imgui.button(S.DISCARD_CHANGES):
                session.discard(key)
            imgui.end_disabled()
        imgui.pop_id()

    def _row(
        self,
        table: Table,
        row: Row,
        session: AbbIbusSession,
        key: TableKey,
        busy: bool,
        seen: int,
    ) -> None:
        imgui.push_id(row.key)
        imgui.table_next_row()
        imgui.table_next_column()
        if imgui.selectable(
            value_text(row.label), session.selected.get(key) == row.key
        )[0]:
            session.select(key, row.key)
        for column in table.columns:
            imgui.table_next_column()
            value = row.cells.get(column.key)
            if column.edit is None or value is None or isinstance(value, str | Label):
                imgui.text(value_text(value))
                continue
            shown = session.cell(key, row.key, column.key, value)
            imgui.begin_disabled(busy or not session.allow_changes)
            entered = param_widget(
                column.edit,
                shown,
                column.key,
                self.shown(session).typed_numbers,
                ("cell", *key, row.key, column.key),
                width=-1,
            )
            imgui.end_disabled()
            if entered != shown:
                session.edit(key, row.key, column.key, entered, value, seen=seen)
        imgui.pop_id()
