"""The ABB i-bus tab: draws what ``abb_ibus.view`` gives of a device the i-bus Tool knows,
and passes what the user does to its :class:`AbbIbusSession`."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary, ref

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.ui.tab_blocks import (
    BlockDrawer,
    Discard,
    colored,
    draw_input,
    draw_notices,
    hint,
)
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.question import PlainQuestion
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
from xknxeditor.app.plugins.project.tab_blocks import InputValue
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
    consent: PlainQuestion = field(
        default_factory=lambda: PlainQuestion("abb_ibus_allow")
    )
    saving: _Saving = field(default_factory=_Saving)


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
            hint(tab.about)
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
                    self._ask_consent(session)
                else:
                    session.allow(False)
            imgui.end_disabled()
            draw_notices(tab.notices)
            self._save_report(session)
            self.shown(session).consent.render()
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

    def _ask_consent(self, session: AbbIbusSession) -> None:
        # The question is kept as long as the session, so it must not keep the session itself.
        asked = ref(session)

        def allow() -> None:
            if (session := asked()) is not None:
                session.allow(True)

        self.shown(session).consent.ask(
            S.ALLOW_CHANGES,
            S.ALLOW_CHANGES_WARNING,
            (S.CONTINUE, S.CANCEL),
            allow,
        )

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
        colored(tab.descriptions_needed, status_color("warning"))
        hint(S.DESCRIPTIONS_HINT)
        imgui.begin_disabled(self._choosing is not None or loader.reading)
        if imgui.button(S.LOAD_DESCRIPTIONS):
            loader.message = ""
            self._choosing = file_dialogs.open_file(
                S.LOAD_DESCRIPTIONS, filters=[S.DESCRIPTION_FILES, "*.msi *.dll"]
            )
        imgui.end_disabled()
        if loader.reading:
            hint(S.READING_DESCRIPTIONS)
        elif loader.message:
            colored(loader.message, status_color("error" if loader.failed else "info"))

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
            colored(saving.message, status_color("error" if saving.failed else "info"))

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

    def _page(self, session: AbbIbusSession, key: str, connected: bool) -> None:
        session.page = key
        page = page_view(session, key, connected=connected)
        imgui.push_id(key)
        imgui.begin_disabled(not page.can_choose)
        if page.item is not None:
            imgui.push_id("item")
            typed = self.shown(session).typed_numbers
            changed, item = draw_input(page.item, typed, ("item", key))
            imgui.pop_id()
            if changed:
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
            hint(page.hint)
        for note in page.notes:
            colored(note, status_color("warning"))
        drawer = self._drawer(session, page)
        for block in page.blocks:
            if block.kind == "values":
                drawer.values(block)
            else:
                drawer.table(block)
        if page.actions:
            imgui.separator()
            for action in page.actions:
                drawer.action(action)
        imgui.pop_id()

    def _drawer(self, session: AbbIbusSession, page: PageView) -> BlockDrawer:
        key, seen = page.key, page.seen

        def run(action: str, row: str | None) -> None:
            session.run(key, action, row, seen=seen)

        def edit(table: str, row: str, column: str, value: InputValue | None) -> None:
            session.edit(key, table, row, column, value, seen=seen)

        def enter(action: str, entry: str, value: InputValue | None) -> None:
            session.enter(key, action, entry, value)

        return BlockDrawer(
            run=run,
            edit=edit,
            enter=enter,
            select=lambda table, row: session.select(key, table, row, seen=seen),
            discard=Discard(
                S.DISCARD_CHANGES, lambda table: session.discard(key, table, seen=seen)
            ),
            typed=self.shown(session).typed_numbers,
            page=key,
            rows_of=(page.channel, None if page.item is None else page.item.value),
        )
