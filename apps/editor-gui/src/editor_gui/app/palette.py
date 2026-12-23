from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import hello_imgui, imgui

from editor_gui import feedback, host
from editor_gui.app._declared import Declared
from editor_gui.app.language import _product_language_items  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.menus import _view_menu_windows  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.settings_pages import _language_items  # pyright: ignore[reportPrivateUsage]
from editor_gui.device import device_label
from editor_gui.languages import product_language
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.settings_model import matches
from editor_gui.strings import S, get_locale
from editor_gui.theme import theme_menu_groups
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box


@dataclass(frozen=True, slots=True)
class PaletteItem:
    """A row of the command palette: what it does, where it is (a menu, the settings, a device),
    what it runs, and its shortcut."""

    label: str
    where: str
    action: Callable[[], None]
    shortcut: str = ""


# Rows the command palette shows at most.
_PALETTE_ROWS = 60


class PaletteMixin(Declared):
    def _open_palette(self) -> None:
        """The command palette (Edit menu, Ctrl+P), with an empty query."""
        self._palette_open = True
        self._palette_focus = True
        self._palette_query = ""
        self._palette_index = 0

    def _palette_items(self) -> list[PaletteItem]:
        """What the command palette offers: the commands of the menus that can run now, the
        settings, the panels, and the open project's devices and group addresses."""
        return [
            *self._palette_commands(),
            *self._palette_settings(),
            *self._palette_languages(),
            *self._palette_panels(),
            *self._palette_project(),
        ]

    def _palette_commands(self) -> list[PaletteItem]:
        is_open = self._project_service.is_open
        connected = self._connection_plugin.connected
        running = self._mcp_plugin.is_running
        managed = host.current().mcp_managed
        theme = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme.theme
        file, edit, view = S.MENU_FILE, S.MENU_EDIT, S.MENU_VIEW
        mcp, helps = S.MENU_MCP, S.MENU_HELP
        gateway = self._connection_plugin.menu_label
        commands: list[tuple[bool, str, str, str, Callable[[], None]]] = [
            (True, file, S.MENU_NEW_PROJECT, S.SHORTCUT_NEW, self._new_project),
            (True, file, S.MENU_OPEN_PROJECT, S.SHORTCUT_OPEN, self._open_project),
            (is_open, file, S.MENU_SAVE_AS, "", self._save_as),
            (
                is_open,
                file,
                S.MENU_EXPORT_KNXPROJ,
                S.SHORTCUT_EXPORT,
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
            (
                True,
                file,
                S.MENU_SETTINGS,
                S.SHORTCUT_SETTINGS,
                self._settings_window.open,
            ),
            (self._can_undo(), edit, S.MENU_UNDO, S.SHORTCUT_UNDO, self._undo),
            (self._can_redo(), edit, S.MENU_REDO, S.SHORTCUT_REDO, self._redo),
            (True, view, S.MENU_RESTORE_LAYOUT, "", self._restore_default_layout),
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
            (
                connected,
                gateway,
                self._connection_plugin.disconnect_label,
                "",
                self._connection_plugin.disconnect,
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

    def _palette_settings(self) -> list[PaletteItem]:
        """Each setting, opening the Settings window where it is."""
        return [
            PaletteItem(
                setting.label(),
                f"{S.SETTINGS_TITLE} > {page.title()}",
                lambda p=page.key: self._settings_window.open(p),
            )
            for page in self._settings_window.pages()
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
                for code, label in _product_language_items()
                if code != product
            ),
        ]

    def _palette_panels(self) -> list[PaletteItem]:
        """Each panel, shown and brought to the front."""

        def show(window: hello_imgui.DockableWindow) -> None:
            window.is_visible = True
            window.focus_window_at_next_frame = True

        return [
            PaletteItem(w.label.split("###")[0], S.MENU_PANELS, lambda w=w: show(w))
            for w in _view_menu_windows()
        ]

    def _palette_project(self) -> list[PaletteItem]:
        """The open project's devices and group addresses, as their lists name them; built
        again when the project changes."""
        service = self._project_service
        if not service.is_open or service.loading:
            return []
        key = (service.generation, service.revision)
        if self._palette_project_items[0] == key:
            return self._palette_project_items[1]
        items: list[PaletteItem] = []
        for device in service.devices:

            def select(dev: object = device) -> None:
                service.selected_device = dev  # type: ignore[assignment]
                service.focus_editor()

            items.append(
                PaletteItem(device_label(device), PROJECT_S.PANEL_DEVICE, select)
            )
        for ga in service.group_addresses:

            def reveal(ga_id: int = ga.id) -> None:
                service.request_group_address(ga_id)
                service.focus_group_addresses()

            label = f"{ga.address}  {ga.name}" if ga.name else ga.address
            items.append(PaletteItem(label, PROJECT_S.PANEL_GROUP_ADDRESS, reveal))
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
        self._palette_query = filter_box(
            "##cmd_query", S.PALETTE_HINT, self._palette_query
        )
        found = [
            item
            for item in self._palette_items()
            if matches(self._palette_query, (item.label, item.where))
        ][:_PALETTE_ROWS]
        if found:
            self._palette_index = max(0, min(self._palette_index, len(found) - 1))
            keyed = True
            if imgui.is_key_pressed(imgui.Key.down_arrow):
                self._palette_index = (self._palette_index + 1) % len(found)
            elif imgui.is_key_pressed(imgui.Key.up_arrow):
                self._palette_index = (self._palette_index - 1) % len(found)
            else:
                keyed = False
            chosen = -1
            if imgui.is_key_pressed(imgui.Key.enter) or imgui.is_key_pressed(
                imgui.Key.keypad_enter
            ):
                chosen = self._palette_index
            # A framed list as wide as the field above it, as high as its rows (up to 16).
            rows = min(len(found), 16) * imgui.get_text_line_height_with_spacing()
            padding = imgui.get_style().window_padding.y
            if imgui.begin_child(
                "##cmd_list",
                imgui.ImVec2(0.0, rows + 2 * padding),
                imgui.ChildFlags_.borders,
            ):
                for i, item in enumerate(found):
                    current = i == self._palette_index
                    if self._render_palette_row(item, i, current):
                        chosen = i
                    # The row moved to with the arrow keys stays in sight.
                    if current and keyed and not imgui.is_item_visible():
                        imgui.set_scroll_here_y()
                imgui.end_child()
            if chosen >= 0:
                imgui.close_current_popup()
                found[chosen].action()
        else:
            imgui.text_disabled(S.PALETTE_NO_MATCH)
        if imgui.is_key_pressed(imgui.Key.escape):
            imgui.close_current_popup()
        imgui.end_popup()

    @staticmethod
    def _render_palette_row(item: PaletteItem, index: int, current: bool) -> bool:
        """One row: what it does, with its shortcut, and where it is (a menu, the settings, a
        device) at the right, greyed. Whether it was clicked."""
        start = imgui.get_cursor_pos_x()
        # The visible width, without the scrollbar (the row's highlight reaches under it).
        right = start + imgui.get_content_region_avail().x
        clicked = imgui.selectable(f"##cmd{index}", current)[0]
        imgui.same_line(start)
        imgui.text(item.label)
        if item.shortcut:
            imgui.same_line()
            imgui.text_disabled(item.shortcut)
        # Where it is, at the right; left out where the row has no room for it (a phone).
        imgui.same_line()
        where = imgui.calc_text_size(item.where).x
        if imgui.get_cursor_pos_x() + where <= right:
            imgui.same_line(right - where)
            imgui.text_disabled(item.where)
        else:
            imgui.new_line()
        return clicked
