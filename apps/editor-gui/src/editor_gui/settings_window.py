"""The Settings window: the program's settings on pages, found by a search over their names in the
interface language and in English. The same settings are read and changed through MCP
(``settings_get`` / ``settings_set``), with the same functions the window calls."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from imgui_bundle import imgui

from editor_gui.settings_model import Setting, SettingsModel, SettingsPage
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import (
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.text_util import control_hint

# Below this width (unscaled pixels) the pages are a drop-down above the settings, and a name is
# above its control.
_NARROW = 560.0
# Width of the list of pages (unscaled pixels).
_PAGE_LIST = 170.0
# Share of a page's width the names take beside their controls.
_LABEL_SHARE = 0.42


class SettingsWindow(SettingsModel):
    """The window (a dialog). Opened with :meth:`open`, drawn by :meth:`render` every frame."""

    TITLE_ID = "###settings_window"

    def __init__(
        self,
        pages: Callable[[], Sequence[SettingsPage]],
        *,
        nested: Callable[[], None] | None = None,
    ) -> None:
        """``pages`` gives the pages; ``nested`` draws the dialogs a setting opens (e.g. a
        confirmation), on top of the window."""
        super().__init__(pages)
        self._nested = nested
        self._page = ""
        self._query = ""
        self._open_requested = False
        # The frame the window was drawn in last.
        self._shown_frame = -2

    def open(self, page: str = "") -> None:
        """Open the window, on the page ``page`` (the one shown last when empty)."""
        if page:
            self._page = page
        self._query = ""
        self._open_requested = True

    @property
    def title(self) -> str:
        return f"{S.SETTINGS_TITLE}{self.TITLE_ID}"

    def is_open(self) -> bool:
        """Whether the window is shown (drawn in this frame or the one before); from anywhere,
        also from inside it, where imgui's popup ids differ."""
        return imgui.get_frame_count() - self._shown_frame <= 1

    def render(self) -> None:
        if self._open_requested:
            self._open_requested = False
            imgui.open_popup(self.title)
        if not begin_dialog(self.title, width=820.0, height=680.0):
            return
        self._shown_frame = imgui.get_frame_count()
        pages = self.pages()
        if pages and self._page not in {p.key for p in pages}:
            self._page = pages[0].key
        self._query = filter_box("##settings_search", S.SETTINGS_SEARCH, self._query)
        narrow = imgui.get_content_region_avail().x < px(_NARROW)
        if narrow and not self._query:
            self._render_page_combo(pages)
        # The rest of the dialog, but the row of buttons below.
        style = imgui.get_style()
        buttons = (
            4 * style.item_spacing.y + style.separator_size + imgui.get_frame_height()
        )
        height = max(imgui.get_content_region_avail().y - buttons, px(160.0))
        if not narrow:
            imgui.begin_child(
                "##settings_pages",
                imgui.ImVec2(px(_PAGE_LIST), height),
                imgui.ChildFlags_.borders,
            )
            self._render_page_list(pages)
            imgui.end_child()
            imgui.same_line()
        imgui.begin_child(
            "##settings_content", imgui.ImVec2(0.0, height), imgui.ChildFlags_.borders
        )
        self._render_content(pages, narrow)
        imgui.end_child()
        if self._nested is not None:
            self._nested()
        if dialog_buttons(S.BTN_CLOSE) is not None:
            imgui.close_current_popup()
        end_dialog()

    def _render_page_list(self, pages: Sequence[SettingsPage]) -> None:
        found = {page.key for page, _ in self.search(self._query)}
        for index, page in enumerate(pages):
            # A divider sets the default General page apart from the alphabetical rest.
            if index == 1:
                imgui.separator()
            # While searching, the pages without a match are dimmed.
            imgui.begin_disabled(bool(self._query) and page.key not in found)
            if imgui.selectable(
                f"{page.title()}##page_{page.key}",
                not self._query and page.key == self._page,
            )[0]:
                self._page = page.key
                self._query = ""
            imgui.end_disabled()

    def _render_page_combo(self, pages: Sequence[SettingsPage]) -> None:
        current = next((p for p in pages if p.key == self._page), None)
        imgui.set_next_item_width(-1)
        if begin_combo("##settings_page", current.title() if current else ""):
            for index, page in enumerate(pages):
                if index == 1:
                    imgui.separator()
                if imgui.selectable(page.title(), page.key == self._page)[0]:
                    self._page = page.key
            end_combo()

    def _render_content(self, pages: Sequence[SettingsPage], narrow: bool) -> None:
        if self._query:
            found = self.search(self._query)
            if not found:
                imgui.text_disabled(S.SETTINGS_NOTHING_FOUND)
            for index, (page, settings) in enumerate(found):
                if index:
                    imgui.spacing()
                imgui.separator_text(page.title())
                self._render_settings(settings, narrow)
            return
        for page in pages:
            if page.key == self._page:
                if page.intro is not None:
                    imgui.push_text_wrap_pos(0.0)
                    imgui.text_disabled(page.intro())
                    imgui.pop_text_wrap_pos()
                    imgui.spacing()
                self._render_settings(page.settings, narrow)

    def _render_settings(self, settings: Sequence[Setting], narrow: bool) -> None:
        for setting in settings:
            imgui.push_id(setting.key)
            _render_setting(setting, narrow)
            imgui.pop_id()


def _render_setting(setting: Setting, narrow: bool) -> None:
    """A setting's name, its control beside it (below it on a narrow page or when ``wide``), and
    its hint below."""
    width = imgui.get_content_region_avail().x
    label_width = round(width * _LABEL_SHARE)
    beside = not narrow and not setting.wide
    if beside:
        imgui.align_text_to_frame_padding()
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + label_width - px(8.0))
        imgui.text(setting.label())
        imgui.pop_text_wrap_pos()
        imgui.same_line(label_width)
    elif setting.kind != "bool":
        imgui.text(setting.label())
    imgui.begin_group()
    imgui.begin_disabled(setting.read_only())
    _render_control(setting, label="" if beside else setting.label())
    imgui.end_disabled()
    hint = setting.hint() if setting.hint is not None else ""
    if hint:
        control_hint(hint)
    imgui.end_group()
    imgui.spacing()


# The texts typed into the fields of settings applied when done, by key, until they are done.
_drafts: dict[str, str] = {}


def _render_text_applied_when_done(setting: Setting, value: str, flags: int) -> None:
    """The field of a text ``applied_when_done``: what is typed stays in it, and the setting is
    set once the field is done (Enter, or leaving it)."""
    changed, text = imgui.input_text("##value", _drafts.get(setting.key, value), flags)
    if changed:
        _drafts[setting.key] = text
    if imgui.is_item_deactivated_after_edit():
        done = _drafts.pop(setting.key, text)
        if setting.set is not None and done != value:
            setting.set(done)
    elif not imgui.is_item_active():
        _drafts.pop(setting.key, None)


# The setting whose field holds a text the setting refuses (e.g. no port number), while it is typed.
_refused: list[str] = []


def _set_text(setting: Setting, text: str) -> None:
    """Set a text setting; a text it refuses is named below the field, and the setting stays."""
    _refused.clear()
    if setting.set is None:
        return
    try:
        setting.set(text)
    except ValueError:
        _refused.append(setting.key)


def _render_refused(setting: Setting) -> None:
    """Below a text field: its text is not taken. Gone once the field is left, which shows the
    setting's value again."""
    if setting.key not in _refused:
        return
    if not imgui.is_item_active():
        _refused.clear()
        return
    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored(status_color("error"), S.SETTING_VALUE_REFUSED)
    imgui.pop_text_wrap_pos()


def _render_control(setting: Setting, label: str) -> None:
    if setting.render is not None:
        setting.render()
        return
    value = setting.get() if setting.get is not None else None
    change = setting.set
    imgui.set_next_item_width(-1)
    if setting.kind == "bool":
        # Beside its name the box alone; on its own its name is its text.
        changed, checked = checkbox(f"{label}##value", bool(value), centred=not label)
        if changed and change is not None:
            change(checked)
    elif setting.kind == "choice":
        change = setting.on_select or change
        choices = list(setting.choices() if setting.choices is not None else [])
        preview = next(
            (text for key, text in choices if key == value), str(value or "")
        )
        if begin_combo("##value", preview):
            for key, text in choices:
                chosen = imgui.selectable(f"{text}##{key}", key == value)[0]
                if chosen and key != value and change is not None:
                    change(key)
            end_combo()
    elif setting.kind in ("text", "password"):
        flags = imgui.InputTextFlags_.password if setting.kind == "password" else 0
        if setting.applied_when_done:
            _render_text_applied_when_done(setting, str(value or ""), flags)
            return
        changed, text = imgui.input_text("##value", str(value or ""), flags)
        if changed:
            _set_text(setting, text)
        _render_refused(setting)
    elif setting.kind == "int":
        changed, number = imgui.input_int("##value", int(value or 0))
        if changed and change is not None:
            if setting.bounds is not None:
                number = min(max(number, setting.bounds[0]), setting.bounds[1])
            change(number)
    elif setting.kind == "info":
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(str(value or ""))
