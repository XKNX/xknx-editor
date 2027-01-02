import contextlib
from collections.abc import Callable, Collection, Generator, Sequence
from pathlib import Path

from imgui_bundle import hello_imgui, imgui

from editor_gui import host, web, zoom
from editor_gui.app._declared import Declared
from editor_gui.app.lifecycle import _any_popup_open  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.settings_pages import _MCP_SETTINGS_PAGE  # pyright: ignore[reportPrivateUsage]
from editor_gui.imgui_context import current_context
from editor_gui.plugins.project.ui.refused_edit import refused_since
from editor_gui.shortcuts import SHORTCUT
from editor_gui.strings import S
from editor_gui.theme import theme_menu_groups
from editor_gui.widgets.dialog import front_dialog, is_undoable
from editor_gui.widgets.dpi import px
from xknxeditor.app import feedback, interfaces
from xknxeditor.app.cache import cache_dir
from xknxeditor.app.settings import config_dir

# The one menu that holds the menus that do not fit side by side (Font Awesome "bars").
_ICON_MENU = ""


# The button at the right end of the menu bar that opens the Settings window (Font Awesome "gear").
_ICON_SETTINGS = ""


# How many refused values Ctrl+S names, each in a toast of its own.
_REFUSED_SHOWN = 3


def _view_menu_windows() -> list[hello_imgui.DockableWindow]:
    """The panels the View menu shows and hides."""
    docking = hello_imgui.get_runner_params().docking_params
    return [w for w in docking.dockable_windows if w.include_in_view_menu]


def _show_panels(visible: bool) -> None:
    """Show all panels, or hide all that can be closed."""
    for window in _view_menu_windows():
        if visible or window.can_be_closed:
            window.is_visible = visible


def _load_from_url_label() -> str:
    """In the browser UI the files come from the browser instead of a folder."""
    if web.active_hub is not None:
        return S.MENU_LOAD_FROM_URL_FILES
    return S.MENU_LOAD_FROM_URL


def menus_shown(widths: Sequence[float], room: float, overflow: float) -> int:
    """How many menus ``widths`` wide fit side by side in ``room``: all, or as many as fit
    beside the one menu ``overflow`` wide that holds the others."""
    if sum(widths) <= room:
        return len(widths)
    used, shown = overflow, 0
    for width in widths:
        if used + width > room:
            break
        used += width
        shown += 1
    return shown


def _menu_width(label: str) -> float:
    """About as wide as a menu ``label`` is in the menu bar, with the spacing after it."""
    return (
        imgui.calc_text_size(label, hide_text_after_double_hash=True).x
        + 2 * imgui.get_style().item_spacing.x
    )


@contextlib.contextmanager
def _bar_item_spacing() -> Generator[None]:
    """The spacing for an entry of the menu bar: its highlight reaches half the item spacing
    past the text, and so down to the bar's lower edge (one pixel stays free at the top, as
    imgui rounds the upper half down)."""
    style = imgui.get_style()
    reach = style.frame_padding.y * 2 - 1.0
    imgui.push_style_var(
        imgui.StyleVar_.item_spacing, imgui.ImVec2(style.item_spacing.x, reach)
    )
    try:
        yield
    finally:
        imgui.pop_style_var()


# Hover check for a menu bar title: ignore keyboard nav override and pending popups of another
# bar menu that has not drawn its window yet.
_BAR_HOVER_FLAGS = (
    imgui.HoveredFlags_.no_nav_override
    | imgui.HoveredFlags_.allow_when_blocked_by_popup
)


def _popup_at(context: imgui.internal.Context, level: int) -> tuple[int, int]:
    """The popup id and opening frame at ``level`` of the open popup stack, or ``(0, 0)``."""
    if level < len(context.open_popup_stack):
        popup = context.open_popup_stack[level]
        return popup.popup_id, popup.open_frame_count
    return 0, 0


def _bar_menu(label: str) -> bool:
    """``imgui.begin_menu`` for a menu of the menu bar, highlighted down to the bar's edge; its
    contents keep the usual spacing.

    When hovering over this menu switched from another open menu, the first left-click on it
    keeps it open instead of closing it; the next click closes it as usual."""
    context = current_context()
    window = imgui.internal.get_current_window()
    menu_id = window.get_id(label)
    hover_key = window.get_id(f"##bar_menu_hover:{menu_id}")
    press_key = window.get_id(f"##bar_menu_press:{menu_id}")
    storage = window.state_storage
    level = len(context.begin_popup_stack)
    before_id, before_frame = _popup_at(context, level)
    clicked = imgui.is_mouse_clicked(0) and imgui.internal.test_key_owner(
        imgui.Key.mouse_left, menu_id
    )
    hover_opened = (
        before_id == menu_id
        and before_frame > 0
        and storage.get_int(hover_key, 0) == before_frame
    )
    saved_owner: int | None = None
    if hover_opened and clicked:
        key_owner = imgui.internal.get_key_owner_data(context, imgui.Key.mouse_left)
        saved_owner = key_owner.owner_curr
        # Hide the left-click from BeginMenu so it does not close a hover-opened menu;
        # restore right after so entries inside the menu and other widgets see it normally.
        key_owner.owner_curr = 1 if menu_id != 1 else 2
    try:
        with _bar_item_spacing():
            opened = imgui.begin_menu(label)
    finally:
        if saved_owner is not None:
            imgui.internal.get_key_owner_data(
                context, imgui.Key.mouse_left
            ).owner_curr = saved_owner
    after_id, after_frame = _popup_at(context, level)
    hovered_here = imgui.is_item_hovered(_BAR_HOVER_FLAGS)
    if clicked and hovered_here:
        storage.set_int(press_key, context.frame_count)
        if hover_opened:
            storage.set_int(hover_key, 0)
    elif (
        before_id != 0
        and before_id != menu_id
        and after_id == menu_id
        and hovered_here
        # A click on a title while another menu's popup is still pending completes one frame later.
        and storage.get_int(press_key, 0) != after_frame - 1
    ):
        storage.set_int(hover_key, after_frame)
    return opened


class MenusMixin(Declared):
    def _handle_shortcuts(self) -> None:
        if web.active_hub is not None and web.active_hub.stage_keyboard:
            return
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        working = self._progress_in_front()
        dialog = front_dialog()
        # Command palette opens even from a focused text field (Ctrl+P is not a printable char),
        # but not over a dialog: it would take its place, and what was entered there with it.
        if (
            ctrl
            and imgui.is_key_pressed(imgui.Key.p)
            and dialog is None
            and not working
        ):
            self._open_palette()
        zoom.handle_shortcuts()
        # Also from a text field, whose text is stored first.
        if (
            ctrl
            and not io.key_shift
            and imgui.is_key_pressed(imgui.Key.s, False)
            and self._project_service.is_open
        ):
            told = {toast.key for toast in self._toasts.items}
            asked = imgui.get_frame_count()
            self._after_open_edit(
                lambda: self._answer_save(told, asked), keep_field=True
            )
        if imgui.get_io().want_text_input:
            return  # don't steal typing in text fields
        # A dialog keeps the project behind it as it is, and nothing opens over it. Undo and Redo
        # go on in a dialog that changes the project directly, and behind the progress window,
        # where they wait for the task (see _after_tasks).
        if dialog is not None and not working and not is_undoable(dialog):
            return
        if ctrl and imgui.is_key_pressed(imgui.Key.z):
            self._redo() if io.key_shift else self._undo()
        elif ctrl and imgui.is_key_pressed(imgui.Key.y):
            self._redo()
        elif working or dialog is not None:
            return
        elif ctrl and imgui.is_key_pressed(imgui.Key.comma):
            self._settings_window.open()
        elif ctrl and imgui.is_key_pressed(imgui.Key.n):
            self._new_project()
        elif ctrl and imgui.is_key_pressed(imgui.Key.o):
            self._open_project()
        elif (
            ctrl and imgui.is_key_pressed(imgui.Key.e) and self._project_service.is_open
        ):
            self._export_knxproj()

    def _answer_save(self, told: Collection[int], asked: int) -> None:
        """Ctrl+S, once the field typed into has stored its value: the project is saved with every
        change, which a toast says, or asks where to keep a project that has no name yet. A value
        that was refused is not saved: the toast says why instead, unless one that is not among
        ``told`` (their keys) does already. ``asked`` is the frame of Ctrl+S: a field that shows
        its reason beside it may have told it in the one before."""
        project = self._project_service
        if not project.is_open:
            return
        refused = [*project.refused_inputs(), *refused_since(asked - 1)]
        for text in refused[:_REFUSED_SHOWN]:
            if all(toast.text != text for toast in self._toasts.items):
                self._warn_toast(text)
        if project.is_untitled:
            if not self._files.waiting("save as") and not _any_popup_open():
                self._save_as()
        elif not refused and not any(
            toast.level in ("warning", "error", "critical") and toast.key not in told
            for toast in self._toasts.items
        ):
            self._flash_toast(S.SAVED_AUTOMATICALLY)

    def _render_menu_separator(self) -> None:
        """The line between the menu bar and the docked panels, drawn from the menu bar like the
        line above the status bar: 1 px in the border color over the window background. A menu
        bar in a theme with window borders ends in its own 1 px border, which the line covers; the
        panels start below the rest of it."""
        style = imgui.get_style()
        gap = 1.0
        own = 1.0 if style.window_border_size > 0 else 0.0
        window_params = hello_imgui.get_runner_params().imgui_window_params
        # The margin is in units of the font size.
        window_params.full_screen_window_margin_top_left = imgui.ImVec2(
            0.0, (gap - own) / imgui.get_font_size()
        )
        pos, size = imgui.get_window_pos(), imgui.get_window_size()
        top = pos.y + size.y - own
        top_left = imgui.ImVec2(pos.x, top)
        bottom_right = imgui.ImVec2(pos.x + size.x, top + gap)
        draw_list = imgui.get_window_draw_list()
        draw_list.push_clip_rect(top_left, bottom_right, False)
        draw_list.add_rect_filled(
            top_left, bottom_right, imgui.get_color_u32(imgui.Col_.window_bg)
        )
        draw_list.add_rect_filled(
            top_left, bottom_right, imgui.get_color_u32(imgui.Col_.border)
        )
        draw_list.pop_clip_rect()

    def gui_menu(self) -> None:
        # The menu bar is not a window to switch to with Ctrl+Tab (it would be listed there with
        # an untranslated name).
        imgui.internal.get_current_window().flags |= imgui.WindowFlags_.no_nav_focus
        self._render_menu_separator()
        self._render_menus()
        self._poll_background()
        self._poll_dialogs()
        self._count_idle_frames()
        self._catalog_plugin.poll()
        self._handle_shortcuts()

    def _menus(self) -> list[tuple[str, Callable[[], None]]]:
        """The labels and contents in menu bar order."""
        return [
            (S.MENU_FILE, self._render_file_menu),
            (S.MENU_EDIT, self._render_edit_menu),
            (S.MENU_VIEW, self._render_view_menu),
            (self._connection_plugin.menu_label, self._connection_plugin.render_menu),
            (S.MENU_MCP, self._render_mcp_menu),
            *(
                (label, plugin.render_menu)
                for plugin in self._integrations
                if plugin.in_menu_bar and (label := plugin.menu_label) is not None
            ),
            (self._keyring_plugin.menu_label, self._keyring_plugin.render_menu),
            (S.MENU_HELP, self._render_help_menu),
        ]

    def _render_menus(self) -> None:
        """The menus side by side, and the Settings button at the right end. The menus that do
        not fit (a narrow window, a phone) are in one menu after the others, from the right."""
        menus = self._menus()
        style = imgui.get_style()
        settings_width = _menu_width(_ICON_SETTINGS)
        room = imgui.get_window_width() - 2 * style.window_padding.x - settings_width
        # Measured at each font size: a hidden menu keeps the width it had when it was last shown.
        size = imgui.get_font_size()
        widths = [
            self._menu_widths.get((label, size)) or _menu_width(label)
            for label, _ in menus
        ]
        shown = menus_shown(widths, room, _menu_width(_ICON_MENU))
        left = imgui.get_cursor_screen_pos().x
        for label, render in menus[:shown]:
            if _bar_menu(label):
                render()
                imgui.end_menu()
            right = imgui.get_item_rect_max().x + style.item_spacing.x
            self._menu_widths[label, size] = right - left
            left = right
        if shown < len(menus) and _bar_menu(f"{_ICON_MENU}##all_menus"):
            for label, render in menus[shown:]:
                if imgui.begin_menu(label):
                    render()
                    imgui.end_menu()
            imgui.end_menu()
        settings_x = imgui.get_window_width() - style.window_padding.x - settings_width
        imgui.set_cursor_pos_x(max(settings_x, imgui.get_cursor_pos_x()))
        with _bar_item_spacing():
            settings = imgui.menu_item(f"{_ICON_SETTINGS}##settings", "", False)[0]
        if settings:
            self._settings_window.open()
        if imgui.is_item_hovered():
            imgui.set_tooltip(f"{S.SETTINGS_TITLE} ({SHORTCUT.SETTINGS})")

    def _render_file_menu(self) -> None:
        if imgui.menu_item(S.MENU_NEW_PROJECT, SHORTCUT.NEW, False)[0]:
            self._new_project()
        if imgui.menu_item(S.MENU_OPEN_PROJECT, SHORTCUT.OPEN, False)[0]:
            self._open_project()
        recent = self._recent_files()
        if imgui.begin_menu(S.MENU_OPEN_RECENT, bool(recent)):
            for path in recent:
                # Append the full path as a hidden id part: two recents can share a filename
                # (e.g. the same project on a share and locally), and a bare label would give
                # them the same imgui ID ("conflicting ID" warning, see _render_welcome).
                if imgui.menu_item(f"{Path(path).name}##{path}", "", False)[0]:
                    self._do_open_project(path)
                if imgui.is_item_hovered():
                    imgui.set_tooltip(path)
            imgui.end_menu()
        if imgui.menu_item(S.MENU_SAVE_AS, "", False, self._project_service.is_open)[0]:
            self._save_as()
        if imgui.menu_item(
            S.MENU_EXPORT_KNXPROJ,
            SHORTCUT.EXPORT,
            False,
            self._project_service.is_open,
        )[0]:
            self._export_knxproj()
        if imgui.menu_item(S.MENU_COMPACT_PROJECT, "", False, self._can_compact())[0]:
            self._start_compact_analysis()
        self._backups_plugin.render_file_menu()
        imgui.separator()
        if imgui.menu_item(
            S.MENU_EXPORT_GA_EXPORT,
            "",
            False,
            self._can_export_ga(),
        )[0]:
            self._export_ga_export()
        if imgui.menu_item(
            S.MENU_IMPORT_GA,
            "",
            False,
            self._project_service.is_open,
        )[0]:
            self._import_group_addresses()
        imgui.separator()
        if imgui.menu_item(S.MENU_LOAD_PRODUCT, "", False)[0]:
            self._choose_product_file()
        if imgui.menu_item(_load_from_url_label(), "", False)[0]:
            self._ask_load_from_url()
        imgui.separator()
        if imgui.menu_item(S.MENU_SETTINGS, SHORTCUT.SETTINGS, False)[0]:
            self._settings_window.open()
        # On the desktop only: the browser UI is stopped from the tray icon or by the program
        # that started it (Home Assistant, a service, Ctrl+C), not from a browser.
        if web.active_hub is None:
            imgui.separator()
            if imgui.menu_item(S.MENU_EXIT, "", False)[0]:
                self._exit()

    def _ask_load_from_url(self) -> None:
        """Ask for the address or folder to load products from."""
        self._url_input = ""
        self._url_prompt_requested = True

    def _render_edit_menu(self) -> None:
        if imgui.menu_item(S.MENU_UNDO, SHORTCUT.UNDO, False, self._can_undo())[0]:
            self._undo()
        if imgui.menu_item(S.MENU_REDO, SHORTCUT.REDO, False, self._can_redo())[0]:
            self._redo()
        imgui.separator()
        if imgui.menu_item(S.MENU_COMMAND_PALETTE, SHORTCUT.PALETTE, False)[0]:
            self._open_palette()

    def _render_help_menu(self) -> None:
        if imgui.menu_item(S.MENU_CHECK_UPDATES, "", False)[0]:
            self._start_update_check(manual=True)
        imgui.separator()
        if imgui.menu_item(S.MENU_REPORT_BUG, "", False)[0]:
            self._open_feedback(feedback.bug_report_url())
        if imgui.menu_item(S.MENU_SUGGEST_FEATURE, "", False)[0]:
            self._open_feedback(feedback.feature_request_url())
        if imgui.menu_item(S.MENU_SHOW_ISSUES, "", False)[0]:
            self._open_feedback(feedback.ISSUES_URL)
        imgui.separator()
        if imgui.menu_item(S.SETTING_CONFIG_FOLDER, "", False)[0]:
            self._open_folder(config_dir())
        if imgui.menu_item(S.SETTING_CACHE_FOLDER, "", False)[0]:
            self._open_folder(cache_dir())
        imgui.separator()
        if imgui.menu_item(S.MENU_ABOUT, "", False)[0]:
            self._about_requested = True

    def _render_view_menu(self) -> None:
        """View menu: the default layout, the zoom, which panels are shown, the status bar, and the light
        and the dark theme."""
        params = hello_imgui.get_runner_params()
        if imgui.menu_item(S.MENU_RESTORE_LAYOUT, "", False)[0]:
            self._restore_default_layout()
        imgui.separator()
        if imgui.menu_item(S.MENU_ZOOM_IN, SHORTCUT.ZOOM_IN, False, zoom.can_step(1))[
            0
        ]:
            zoom.step(1)
        if imgui.menu_item(
            S.MENU_ZOOM_OUT, SHORTCUT.ZOOM_OUT, False, zoom.can_step(-1)
        )[0]:
            zoom.step(-1)
        reset = f"{S.MENU_ZOOM_RESET} ({round(zoom.current() * 100)} %)"
        if imgui.menu_item(reset, SHORTCUT.ZOOM_RESET, False, zoom.can_step(0))[0]:
            zoom.step(0)
        imgui.separator()
        windows = _view_menu_windows()
        # The panels in a submenu of their own: they are many.
        if imgui.begin_menu(S.MENU_PANELS):
            if imgui.menu_item(S.MENU_SHOW_ALL, "", False)[0]:
                _show_panels(True)
            if imgui.menu_item(S.MENU_HIDE_ALL, "", False)[0]:
                _show_panels(False)
            imgui.separator()
            for w in windows:
                changed, visible = imgui.menu_item(
                    w.label, "", w.is_visible, w.can_be_closed
                )
                if changed:
                    w.is_visible = visible
            imgui.end_menu()
        imgui.separator()
        if imgui.menu_item(S.MENU_HIGHLIGHT_CHANGES, "", self._highlight_changes)[0]:
            self._set_highlight_changes(not self._highlight_changes)
        context_help = self._project_plugin.show_context_help
        if imgui.menu_item(S.MENU_CONTEXT_HELP, "", context_help)[0]:
            self._set_context_help(not context_help)
        changed, shown = imgui.menu_item(S.MENU_STATUS_BAR, "", self._show_status_bar)
        if changed:
            self._show_status_bar = shown
        # The light and the dark theme at hand; the others in the settings.
        imgui.separator()
        current = params.imgui_window_params.tweaked_theme.theme
        for label, theme in theme_menu_groups()[0]:
            if imgui.menu_item(label, "", theme == current)[0] and theme != current:
                self._set_theme(theme.name)
        if imgui.menu_item(S.MENU_MORE_THEMES, "", False)[0]:
            self._settings_window.open("general")
        if interfaces.installed() and imgui.begin_menu(S.USER_INTERFACE):
            selected = interfaces.preference()
            for name, label in interfaces.choices():
                if imgui.menu_item(label, "", name == selected)[0]:
                    interfaces.choose(name, self._flash_toast)
            imgui.end_menu()

    def _render_mcp_menu(self) -> None:
        """The MCP menu's content (the app draws the menu itself): whether the embedded server
        runs, Start/Stop, its address, and its settings (the AI/MCP page of the Settings window)."""
        running = self._mcp.is_running
        managed = host.current().mcp_managed
        self._render_mcp_status_row(running)
        self._render_mcp_error()
        if managed:
            imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(360.0))
            imgui.text_disabled(self._mcp_managed_text())
            imgui.pop_text_wrap_pos()
        if running or managed:
            imgui.text_disabled(self._mcp_url())
        imgui.separator()
        if imgui.menu_item(S.MENU_SETTINGS, "", False)[0]:
            self._settings_window.open(_MCP_SETTINGS_PAGE)
