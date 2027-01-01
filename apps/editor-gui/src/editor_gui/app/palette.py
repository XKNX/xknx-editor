from bisect import bisect_right
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from imgui_bundle import hello_imgui, imgui

from editor_gui import host, web, zoom
from editor_gui.app._declared import Declared
from editor_gui.app.language import product_language_items
from editor_gui.app.menus import (
    _load_from_url_label,  # pyright: ignore[reportPrivateUsage]
    _show_panels,  # pyright: ignore[reportPrivateUsage]
    _view_menu_windows,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.app.palette_places import menu_items, recent_items, tab_items
from editor_gui.app.palette_project import PATH_SEPARATOR, project_items
from editor_gui.app.palette_search import PaletteItem as PaletteItem
from editor_gui.app.settings_pages import _language_items  # pyright: ignore[reportPrivateUsage]
from editor_gui.shortcuts import SHORTCUT
from editor_gui.strings import S, get_locale
from editor_gui.theme import theme_menu_groups
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.text_util import fit_text
from xknxeditor.app import feedback, interfaces
from xknxeditor.app.cache import cache_dir
from xknxeditor.app.languages import product_language
from xknxeditor.app.settings import config_dir
from xknxeditor.app.word_search import Words, has_words, search_text, search_words

# Rows the command palette shows at most.
_PALETTE_ROWS = 60


class PaletteMixin(Declared):
    def _open_palette(self) -> None:
        """The command palette (Edit menu, Ctrl+P), with an empty query."""
        self._palette_open = True
        self._palette_focus = True
        self._palette_query = ""
        self._palette_index = 0

    def _palette_app(self) -> list[PaletteItem]:
        """What the command palette offers besides the project: the commands of the menus that
        can run now, the settings, the languages, and the panels with their tabs."""
        return [
            *self._palette_commands(),
            *self._palette_plugin_menus(),
            *recent_items(
                f"{S.MENU_FILE}{PATH_SEPARATOR}{S.MENU_OPEN_RECENT}",
                self._recent_files(),
                self._do_open_project,
            ),
            *self._palette_settings(),
            *self._palette_languages(),
            *self._palette_panels(),
        ]

    def _palette_commands(self) -> list[PaletteItem]:
        is_open = self._project_service.is_open
        running = self._mcp.is_running
        managed = host.current().mcp_managed
        theme = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme.theme
        file, edit, view = S.MENU_FILE, S.MENU_EDIT, S.MENU_VIEW
        mcp, helps = S.MENU_MCP, S.MENU_HELP
        panels = f"{view}{PATH_SEPARATOR}{S.MENU_PANELS}"
        selected = interfaces.preference() if interfaces.installed() else None
        commands: list[tuple[bool, str, str, str, Callable[[], None]]] = [
            (True, file, S.MENU_NEW_PROJECT, SHORTCUT.NEW, self._new_project),
            (True, file, S.MENU_OPEN_PROJECT, SHORTCUT.OPEN, self._open_project),
            (is_open, file, S.MENU_SAVE_AS, "", self._save_as),
            (
                is_open,
                file,
                S.MENU_EXPORT_KNXPROJ,
                SHORTCUT.EXPORT,
                self._export_knxproj,
            ),
            (
                self._can_compact(),
                file,
                S.MENU_COMPACT_PROJECT,
                "",
                self._start_compact_analysis,
            ),
            (
                is_open,
                file,
                self._backups_plugin.create_label,
                "",
                self._backups_plugin.ask_create,
            ),
            (
                True,
                file,
                self._backups_plugin.show_label,
                "",
                self._backups_plugin.show_window,
            ),
            (
                self._can_export_ga(),
                file,
                S.MENU_EXPORT_GA_EXPORT,
                "",
                self._export_ga_export,
            ),
            (
                is_open,
                file,
                S.MENU_IMPORT_GA,
                "",
                self._import_group_addresses,
            ),
            (
                True,
                file,
                S.MENU_LOAD_PRODUCT,
                "",
                self._choose_product_file,
            ),
            (True, file, _load_from_url_label(), "", self._ask_load_from_url),
            # As in the menu: not in the browser UI, which is stopped from elsewhere.
            (web.active_hub is None, file, S.MENU_EXIT, "", self._exit),
            (
                True,
                file,
                S.MENU_SETTINGS,
                SHORTCUT.SETTINGS,
                self._settings_window.open,
            ),
            (True, panels, S.MENU_SHOW_ALL, "", lambda: _show_panels(True)),
            (True, panels, S.MENU_HIDE_ALL, "", lambda: _show_panels(False)),
            (
                True,
                view,
                S.MENU_STATUS_BAR,
                "",
                lambda: setattr(self, "_show_status_bar", not self._show_status_bar),
            ),
            (self._can_undo(), edit, S.MENU_UNDO, SHORTCUT.UNDO, self._undo),
            (self._can_redo(), edit, S.MENU_REDO, SHORTCUT.REDO, self._redo),
            (True, view, S.MENU_RESTORE_LAYOUT, "", self._restore_default_layout),
            *(
                (zoom.can_step(way), view, label, keys, lambda way=way: zoom.step(way))
                for way, label, keys in (
                    (1, S.MENU_ZOOM_IN, SHORTCUT.ZOOM_IN),
                    (-1, S.MENU_ZOOM_OUT, SHORTCUT.ZOOM_OUT),
                    (0, S.MENU_ZOOM_RESET, SHORTCUT.ZOOM_RESET),
                )
            ),
            (
                True,
                view,
                S.MENU_HIGHLIGHT_CHANGES,
                "",
                lambda: self._set_highlight_changes(not self._highlight_changes),
            ),
            (
                True,
                view,
                S.MENU_CONTEXT_HELP,
                "",
                lambda: self._set_context_help(
                    not self._project_plugin.show_context_help
                ),
            ),
            *(
                (t != theme, view, label, "", lambda n=t.name: self._set_theme(n))
                for label, t in theme_menu_groups()[0]
            ),
            *(
                (
                    name != selected,
                    f"{view}{PATH_SEPARATOR}{S.USER_INTERFACE}",
                    label,
                    "",
                    lambda n=name: interfaces.choose(n, self._flash_toast),
                )
                for name, label in interfaces.choices()
            ),
            (
                not managed and not running,
                mcp,
                S.SETTINGS_MCP_START,
                "",
                self._start_mcp,
            ),
            (not managed and running, mcp, S.SETTINGS_MCP_STOP, "", self._stop_mcp),
            (
                True,
                S.MENU_SETTINGS,
                self._signing_plugin.menu_label,
                "",
                self._signing_plugin.open_window,
            ),
            (
                True,
                helps,
                S.MENU_CHECK_UPDATES,
                "",
                lambda: self._start_update_check(manual=True),
            ),
            (
                True,
                helps,
                S.MENU_REPORT_BUG,
                "",
                lambda: self._open_feedback(feedback.bug_report_url()),
            ),
            (
                True,
                helps,
                S.MENU_SUGGEST_FEATURE,
                "",
                lambda: self._open_feedback(feedback.feature_request_url()),
            ),
            (
                True,
                helps,
                S.MENU_SHOW_ISSUES,
                "",
                lambda: self._open_feedback(feedback.ISSUES_URL),
            ),
            (
                True,
                helps,
                S.SETTING_CONFIG_FOLDER,
                "",
                lambda: self._open_folder(config_dir()),
            ),
            (
                True,
                helps,
                S.SETTING_CACHE_FOLDER,
                "",
                lambda: self._open_folder(cache_dir()),
            ),
            (
                True,
                helps,
                S.MENU_ABOUT,
                "",
                lambda: setattr(self, "_about_requested", True),
            ),
        ]
        return [
            PaletteItem(label, where, action, shortcut)
            for shown, where, label, shortcut, action in commands
            if shown
        ]

    def _palette_plugin_menus(self) -> list[PaletteItem]:
        """The menus of the plugins as they are now, and the recording of the monitors."""
        connection, keyring = self._connection_plugin, self._keyring_plugin
        return [
            *menu_items(connection.menu_label, connection.menu_actions()),
            *menu_items(keyring.menu_label, keyring.menu_actions()),
            *(
                item
                for plugin in self._integrations
                if (label := plugin.menu_label) is not None
                for item in menu_items(label, plugin.menu_actions())
            ),
            *menu_items("", self._monitor_plugin.menu_actions()),
        ]

    def _palette_settings(self) -> list[PaletteItem]:
        """Each setting, opening the Settings window where it is."""
        return [
            PaletteItem(
                setting.label(),
                f"{S.SETTINGS_TITLE} > {page.title()}",
                lambda p=page.key: self._settings_window.open(p),
            )
            for page in self._settings_window.model.pages()
            for setting in page.settings
        ]

    def _palette_languages(self) -> list[PaletteItem]:
        """The other interface and product languages, switched to as in the settings."""
        current, product = get_locale(), product_language()
        return [
            *(
                PaletteItem(
                    label, S.SETTING_LANGUAGE, lambda c=code: self._choose_language(c)
                )
                for code, label in _language_items()
                if code != current
            ),
            *(
                PaletteItem(
                    label,
                    S.SETTING_PRODUCT_LANGUAGE,
                    lambda c=code: self._switch_product_language(c),
                )
                for code, label in product_language_items()
                if code != product
            ),
        ]

    def _palette_panels(self) -> list[PaletteItem]:
        """Each panel and each tab of those with tabs, shown and brought to the front."""

        def show(window: hello_imgui.DockableWindow) -> None:
            window.is_visible = True
            window.focus_window_at_next_frame = True

        tabbed = {
            "catalog": self._catalog_plugin.panel,
            "monitor": self._monitor_plugin.panel,
            "tools": self._project_plugin.tools_panel,
        }
        items: list[PaletteItem] = []
        for window in _view_menu_windows():
            label, _, name = window.label.partition("###")
            items.append(PaletteItem(label, S.MENU_PANELS, lambda w=window: show(w)))
            if name in tabbed:
                items += tab_items(label, tabbed[name], lambda w=window: show(w))
        return items

    def _palette_project(self) -> list[PaletteItem]:
        """The open project's devices, building parts, functions and group addresses, as their
        lists name them; built again when the project or a language changes."""
        service = self._project_service
        if not service.is_open:
            return []
        with service.reading() as real:
            if not real:
                return []
            key = (service.generation, service.revision, get_locale())
            known, items = self._palette_project_items
            if known != key:
                items = project_items(service)
                self._palette_project_items = (key, items)
        return items

    def _render_command_palette(self) -> None:
        if self._palette_open:
            imgui.open_popup("##cmd_palette")
            self._palette_open = False
        center = imgui.get_main_viewport().get_center()
        imgui.set_next_window_pos(
            imgui.ImVec2(center.x, center.y - px(180.0)),
            imgui.Cond_.appearing,
            imgui.ImVec2(0.5, 0.0),
        )
        width = min(px(620.0), imgui.get_main_viewport().size.x - px(16.0))
        imgui.set_next_window_size(imgui.ImVec2(width, 0.0), imgui.Cond_.appearing)
        # Its own arrow keys and Enter move through and pick from the list below its field, so
        # imgui's keyboard navigation stays out of it (it would move away from the field).
        if not imgui.begin_popup("##cmd_palette", imgui.WindowFlags_.no_nav_inputs):
            return
        if self._palette_focus:
            imgui.set_keyboard_focus_here()
            self._palette_focus = False
        # The search field with its clear button, as everywhere; as wide as the list below.
        query = filter_box("##cmd_query", S.PALETTE_HINT, self._palette_query)
        # Other rows: Enter runs the best match again, not the row the arrow keys had reached.
        typed = query != self._palette_query
        if typed:
            self._palette_query = query
            self._palette_index = 0
        found, more = self._palette_search.find(
            self._palette_query,
            self._palette_app(),
            self._palette_project(),
            _PALETTE_ROWS,
        )
        if found:
            self._palette_index = max(0, min(self._palette_index, len(found) - 1))
            keyed = True
            if imgui.is_key_pressed(imgui.Key.down_arrow):
                self._palette_index = (self._palette_index + 1) % len(found)
            elif imgui.is_key_pressed(imgui.Key.up_arrow):
                self._palette_index = (self._palette_index - 1) % len(found)
            else:
                keyed = typed
            chosen = -1
            if imgui.is_key_pressed(imgui.Key.enter) or imgui.is_key_pressed(
                imgui.Key.keypad_enter
            ):
                chosen = self._palette_index
            # A framed list as wide as the field above it, as high as its rows (up to 16 lines).
            style = imgui.get_style()
            padding = style.window_padding
            width = imgui.get_content_region_avail().x - 2 * padding.x
            words = search_words(self._palette_query)
            rows = [
                _lay_out_row(item, words, width - style.scrollbar_size)
                for item in found
            ]
            lines = min(sum(1 + len(row.below) for row in rows), 16)
            height = lines * imgui.get_text_line_height_with_spacing()
            if imgui.begin_child(
                "##cmd_list",
                imgui.ImVec2(0.0, height + 2 * padding.y),
                imgui.ChildFlags_.borders,
            ):
                for i, row in enumerate(rows):
                    current = i == self._palette_index
                    if self._render_palette_row(row, i, current, keyed):
                        chosen = i
            imgui.end_child()
            if more:
                imgui.text_disabled(S.PALETTE_MORE(more).format(count=more))
            if chosen >= 0:
                imgui.close_current_popup()
                found[chosen].action()
        else:
            imgui.text_disabled(S.PALETTE_NO_MATCH)
        if imgui.is_key_pressed(imgui.Key.escape):
            imgui.close_current_popup()
        imgui.end_popup()

    @staticmethod
    def _render_palette_row(
        row: "_PaletteRow", index: int, current: bool, keyed: bool
    ) -> bool:
        """One row, whose texts are laid out. Whether it was clicked. ``keyed``: the row moved to
        with the arrow keys or by typing (the ``current`` one) stays in sight."""
        start = imgui.get_cursor_pos()
        # The visible width, without the scrollbar (the row's highlight reaches under it).
        right = start.x + imgui.get_content_region_avail().x
        line = imgui.get_text_line_height_with_spacing()
        height = imgui.get_text_line_height() + len(row.below) * line
        clicked = imgui.selectable(
            f"##cmd{index}", current, 0, imgui.ImVec2(0.0, height)
        )[0]
        if current and keyed:
            top = imgui.get_window_pos().y
            low, high = imgui.get_item_rect_min().y, imgui.get_item_rect_max().y
            if low < top or high > top + imgui.get_window_height():
                imgui.set_scroll_here_y()
        # The texts take the room of the row again, so the next one starts right below.
        imgui.set_cursor_pos(start)
        imgui.text(row.label)
        if row.shortcut:
            imgui.same_line()
            imgui.text_disabled(row.shortcut)
        if row.where:
            imgui.same_line(right - imgui.calc_text_size(row.where).x)
            imgui.text_disabled(row.where)
        for number, text in enumerate(row.below, start=1):
            imgui.set_cursor_pos(imgui.ImVec2(start.x, start.y + number * line))
            imgui.text_disabled(text)
        return clicked


class _PaletteRow(NamedTuple):
    """The texts of a row, as they fit: what it does with its shortcut, where it is (a menu, the
    settings, a device) at the right, greyed, and the lines below."""

    label: str
    shortcut: str
    where: str
    below: list[str]


def _lay_out_row(item: PaletteItem, words: Words, width: float) -> _PaletteRow:
    """The row of ``item`` in ``width`` pixels. Where it is is left out when there is no room for
    it (a phone), or goes below when it tells it apart from others. Of the path of a file its name
    shows, with the folder in place of where it is. The description shows when
    ``words`` are found only with it."""
    spacing = imgui.get_style().item_spacing.x
    room = width
    if item.shortcut:
        room -= imgui.calc_text_size(item.shortcut).x + spacing
    label, where, below = item.label, item.where, list[str]()
    if item.is_path:
        file = Path(label)
        label, where = file.name, str(file.parent)
    needed = imgui.calc_text_size(label).x + spacing
    if needed + imgui.calc_text_size(where).x > room:
        if item.is_path:
            below += _folder_lines(where, width)
        elif item.show_where:
            below.append(_fit_path(where, width))
        where = ""
    named = search_text((item.label, item.where))
    if item.description and not has_words(words, named):
        word = next(word for word in words if word not in named)
        below.append(_excerpt(item.description, word, width))
    return _PaletteRow(fit_text(label, room), item.shortcut, where, below)


def _fit_path(path: str, room: float) -> str:
    """``path`` in ``room`` pixels: the parts in its middle go first, as buildings differ in the
    first one and rooms are found by the last one."""
    parts = path.split(PATH_SEPARATOR)
    while imgui.calc_text_size(path).x > room and len(parts) > 2:
        del parts[1]
        path = PATH_SEPARATOR.join([parts[0], "…", *parts[1:]])
    return fit_text(path, room)


def _folder_lines(folder: str, room: float) -> list[str]:
    """``folder`` in lines of ``room`` pixels, which end with one of its parts where they can."""
    lines = list[str]()
    while folder:
        lengths = range(1, len(folder) + 1)
        end = bisect_right(
            lengths, room, key=lambda n: imgui.calc_text_size(folder[:n]).x
        )
        if end < len(folder):
            after_part = max(folder.rfind("/", 0, end), folder.rfind("\\", 0, end)) + 1
            end = after_part if after_part > 1 else max(end, 1)
        lines.append(folder[:end])
        folder = folder[end:]
    return lines


# Letters shown before the word found, when the start of a description is left out.
_BEFORE_WORD = 12


def _excerpt(description: str, word: str, room: float) -> str:
    """``description`` on one line of ``room`` pixels, with ``word`` (in lower case) in it."""
    text = " ".join(description.split())
    at = max(text.casefold().find(word), 0)
    if imgui.calc_text_size(text[: at + len(word)] + "…").x > room:
        text = "…" + text[max(at - _BEFORE_WORD, 0) :]
    return fit_text(text, room)
