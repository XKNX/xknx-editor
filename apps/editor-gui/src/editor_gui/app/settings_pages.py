import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from editor_mcp.plugin import DISCOVERY_TOKENS
from editor_mcp.plugin import advertise_url as _mcp_advertise_url
from imgui_bundle import hello_imgui, imgui

from editor_gui import host, web
from editor_gui.app.ai_apps import AiApp, ai_apps
from editor_gui.app.language import (
    _alphabetical,  # pyright: ignore[reportPrivateUsage]
    product_language_items,
)
from editor_gui.app.settings_values import SettingsValuesMixin
from editor_gui.os_open import open_app_link
from editor_gui.plugins.backups.plugin import SETTINGS_PAGE as BACKUPS_SETTINGS_PAGE
from editor_gui.plugins.connection.plugin import (
    SETTINGS_PAGE as CONNECTION_SETTINGS_PAGE,
)
from editor_gui.plugins.monitor.strings import S as _monitor_strings
from editor_gui.strings import S, get_locale
from editor_gui.theme import (
    FontScaleSlider,
    apply_theme,
    status_color,
    theme_menu_groups,
)
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.icon_button import text_with_copy_button
from editor_gui.widgets.parameter_widgets import set_highlight_changes
from xknxeditor.app import interfaces
from xknxeditor.app.cache import cache_dir, cache_size
from xknxeditor.app.export_outcome import ExportTarget, export_target
from xknxeditor.app.feedback import (
    _in_container,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.languages import LANGUAGES, culture, product_language
from xknxeditor.app.log_file import log_dir
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
from xknxeditor.app.settings import (
    config_dir,
    load_settings,
    save_settings,
)
from xknxeditor.app.settings_model import Setting, SettingsPage

__all__ = [
    "BACKUPS_SETTINGS_PAGE",
    "CONNECTION_SETTINGS_PAGE",
    "SettingsPagesMixin",
]

# The page of the Settings window with the MCP server.
_MCP_SETTINGS_PAGE = "mcp"


def _theme_items() -> list[tuple[str, hello_imgui.ImGuiTheme_]]:
    """The themes with their labels, the light and the dark theme first."""
    return [item for group in theme_menu_groups() for item in group]


def _theme_choices() -> list[tuple[str, str]]:
    """The themes as choices of the theme setting: their names and labels."""
    return [(theme.name, label) for label, theme in _theme_items()]


def _language_items() -> list[tuple[str, str]]:
    """The interface languages' ``(code, label)`` choices, alphabetical as they read: by the name in the
    current language, ignoring case and accents."""
    items: list[tuple[str, str]] = []
    for language in LANGUAGES:
        label = language.name()
        if label != language.native:
            label = S.LANGUAGE_ITEM.format(name=label, native=language.native)
        items.append((language.code, label))
    return sorted(items, key=lambda item: _alphabetical(item[1]))


def _only_here(mcp_url: str) -> bool:
    """Whether the browser UI may run on another computer than the one ``mcp_url`` is good for:
    an address of this computer or of the inside of a container is another one there."""
    if web.active_hub is None:
        return False
    return _in_container() or urlsplit(mcp_url).hostname in {
        "127.0.0.1",
        "localhost",
        "::1",
    }


class SettingsPagesMixin(SettingsValuesMixin):
    def _open_folder(self, path: Path) -> None:
        """Reveal a directory in the OS file manager (created if missing); in the browser UI, list
        its files for download."""
        if web.active_hub is not None:
            path.mkdir(parents=True, exist_ok=True)
            web.active_hub.show_folder(path)
            return
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            elif sys.platform == "win32":
                getattr(os, "startfile")(str(path))  # noqa: B009 - Windows-only API
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            self._log.error("could not open folder", path=str(path), error=str(e))

    def _render_language_question(self) -> None:
        title = f"{S.SETTING_PRODUCT_LANGUAGE}###language_question"
        if closed_by_error(title):
            self._language_question = None
        code = self._language_question
        if code is not None and not imgui.is_popup_open(title):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        name = next(
            (
                label
                for c, label in product_language_items()
                if c == culture(code or "")
            ),
            "",
        )
        imgui.text_wrapped(S.LANGUAGE_PRODUCT_TOO.format(language=name))
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO, S.BTN_CANCEL)
        if clicked is not None:
            imgui.close_current_popup()
            self._language_question = None
            if code is not None and clicked == 0:
                # The product texts follow the interface language.
                self._switch_language(code, None)
            elif code is not None and clicked == 1:
                self._switch_language(code, product_language())
        end_dialog()

    def _render_settings_dialogs(self) -> None:
        """The dialogs a setting opens, on top of the Settings window."""
        self._render_clear_cache_modal()
        self._render_language_question()

    def _set_highlight_changes(self, shown: bool) -> None:
        self._highlight_changes = shown
        set_highlight_changes(shown)
        data = load_settings("app")
        data["highlight_changes"] = shown
        save_settings("app", data)

    def _render_mcp_error(self) -> None:
        """Why the last start failed, while the server is stopped."""
        if self._mcp_error is None or self._mcp.is_running:
            return
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(360.0))
        imgui.text_colored(status_color("error"), self._mcp_error)
        imgui.pop_text_wrap_pos()

    def _render_mcp_status_row(self, running: bool) -> None:
        """Whether the server runs, and the button that starts or stops it right-aligned beside
        it (not where the program that started the editor runs it)."""
        if host.current().mcp_managed:
            self._render_mcp_status(running)
            return
        imgui.align_text_to_frame_padding()
        self._render_mcp_status(running)
        label = S.SETTINGS_MCP_STOP if running else S.SETTINGS_MCP_START
        button_w = imgui.calc_text_size(label).x + 2 * imgui.get_style().frame_padding.x
        imgui.same_line()
        right = imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x - button_w
        imgui.set_cursor_pos_x(max(right, imgui.get_cursor_pos_x()))
        if imgui.button(label):
            if running:
                self._stop_mcp()
            else:
                self._start_mcp()

    def _render_mcp_status(self, running: bool) -> None:
        if running:
            imgui.text_colored(status_color("success"), S.SETTINGS_MCP_RUNNING)
        else:
            imgui.text_disabled(S.SETTINGS_MCP_STOPPED)

    def _mcp_url(self) -> str:
        """The address MCP clients use: the one the program that started the editor gave
        (--mcp-url, a proxy in front), else the server's own."""
        return host.current().mcp_url or _mcp_advertise_url(
            self._mcp_config.host, self._mcp_config.port
        )

    @staticmethod
    def _mcp_managed_text() -> str:
        """Who set up the MCP server and how clients sign in, when the editor did not."""
        if host.home_assistant():
            return S.MCP_HOME_ASSISTANT
        return S.MCP_MANAGED

    # --- the Settings window ---------------------------------------------------------------

    def _settings_pages(self) -> list[SettingsPage]:
        """The pages of the Settings window (built once; their settings read the live state)."""
        if self._settings_page_list is None:
            self._settings_page_list = [
                SettingsPage(
                    "general", lambda: S.SETTINGS_PAGE_GENERAL, self._general_settings()
                ),
                SettingsPage(
                    CONNECTION_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_CONNECTION,
                    self._connection_plugin.settings(),
                ),
                SettingsPage(
                    BACKUPS_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_BACKUPS,
                    self._backups_plugin.settings(),
                ),
                SettingsPage(
                    _MCP_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_MCP,
                    self._mcp_settings(),
                    intro=lambda: (
                        S.MCP_INFO_MANAGED if host.current().mcp_managed else S.MCP_INFO
                    ),
                ),
                SettingsPage(
                    "folders", lambda: S.SETTINGS_PAGE_FOLDERS, self._folder_settings()
                ),
                SettingsPage(
                    "catalog",
                    lambda: S.SETTINGS_PAGE_CATALOG,
                    self._catalog_plugin.settings(),
                ),
                SettingsPage(
                    "monitor",
                    lambda: _monitor_strings.PANEL_MONITOR,
                    self._monitor_plugin.settings(self._open_folder),
                ),
            ]
            for integration in self._integrations:
                page = integration.settings_page()
                if page is not None:
                    self._settings_page_list.append(page)
        return self._settings_page_list

    def _general_settings(self) -> list[Setting]:
        font_scale = FontScaleSlider()

        def set_idling(enabled: object) -> None:
            hello_imgui.get_runner_params().fps_idling.enable_idling = bool(enabled)

        return [
            *(
                [interfaces.setting(self._flash_toast)]
                if interfaces.installed()
                else []
            ),
            Setting(
                "language",
                lambda: S.SETTING_LANGUAGE,
                "choice",
                get=get_locale,
                set=lambda code: self._choose_language(str(code), ask=False),
                on_select=self._choose_language,
                choices=_language_items,
            ),
            Setting(
                "product_language",
                lambda: S.SETTING_PRODUCT_LANGUAGE,
                "choice",
                get=product_language,
                set=self._set_product_language,
                choices=product_language_items,
                hint=lambda: S.SETTING_PRODUCT_LANGUAGE_HINT,
            ),
            Setting(
                "theme",
                lambda: S.SETTING_THEME,
                "custom",
                get=lambda: (
                    hello_imgui.get_runner_params().imgui_window_params.tweaked_theme.theme.name
                ),
                set=self._set_theme,
                choices=_theme_choices,
                render=self._render_theme_setting,
            ),
            Setting(
                "font_scale",
                lambda: S.THEME_FONT_SCALE,
                "int",
                get=font_scale.get,
                set=lambda percent: font_scale.set(int(percent)),
                bounds=(font_scale.MIN, font_scale.MAX),
                render=font_scale.render,
            ),
            Setting(
                "status_fps",
                lambda: S.SETTING_STATUS_FPS,
                "bool",
                get=lambda: self._show_status_fps,
                set=self._set_fps,
            ),
            # The web mode paces its frames itself: no idling to toggle there.
            Setting(
                "idling",
                lambda: S.SETTING_IDLING,
                "bool",
                get=lambda: hello_imgui.get_runner_params().fps_idling.enable_idling,
                set=set_idling,
                hint=lambda: S.SETTING_IDLING_HINT,
                shown=lambda: web.active_hub is None,
            ),
            Setting(
                "update_check",
                lambda: S.SETTING_UPDATE_CHECK,
                "bool",
                get=self._update_check_enabled,
                set=lambda enabled: self._set_update_check_enabled(bool(enabled)),
            ),
            Setting(
                "memory_use",
                lambda: S.SETTING_MEMORY_USE,
                "choice",
                get=self._memory_use,
                set=lambda mode: self._set_memory_use(str(mode)),
                choices=lambda: [
                    ("automatic", S.MEMORY_USE_AUTOMATIC),
                    ("low", S.MEMORY_USE_LOW),
                    ("high", S.MEMORY_USE_HIGH),
                ],
                hint=lambda: S.SETTING_MEMORY_USE_HINT,
            ),
            Setting(
                "open_last_project",
                lambda: S.SETTING_OPEN_LAST_PROJECT,
                "bool",
                get=self._open_last_project_enabled,
                set=lambda enabled: self._set_open_last_project_enabled(bool(enabled)),
                hint=lambda: S.SETTING_OPEN_LAST_PROJECT_HINT,
            ),
            Setting(
                "description_first",
                lambda: S.SETTING_DESCRIPTION_FIRST,
                "bool",
                get=lambda: self._project_plugin.description_first,
                set=lambda enabled: self._set_description_first(bool(enabled)),
                hint=lambda: S.SETTING_DESCRIPTION_FIRST_HINT,
            ),
            Setting(
                "export_format",
                lambda: S.SETTING_EXPORT_FORMAT,
                "choice",
                get=lambda: (
                    "editor" if self._export_for_editor else self._export_schema
                ),
                set=lambda value: self._set_export_target(
                    export_target(str(value), value == "editor")
                ),
                choices=lambda: [
                    ("23", S.EXPORT_FORMAT_ETS6),
                    ("20", S.EXPORT_FORMAT_ETS5),
                    ("editor", S.EXPORT_FOR_EDITOR),
                ],
            ),
            Setting(
                "export_method",
                lambda: S.SETTING_EXPORT_METHOD_ETS6,
                "choice",
                get=lambda: self._export_method or "auto",
                set=lambda value: self._set_export_method(str(value)),
                choices=lambda: [
                    ("auto", S.SETTING_EXPORT_METHOD_AUTO),
                    ("ets", S.MYKNX_ETS_TAB),
                    ("dongle", S.MYKNX_DONGLE_TAB),
                    ("myknx", S.MYKNX_SIGN_TAB),
                    ("none", S.EXPORT_WAY_NONE),
                ],
            ),
            Setting(
                "export_method_ets5",
                lambda: S.SETTING_EXPORT_METHOD_ETS5,
                "choice",
                get=lambda: self._export_method_ets5 or "auto",
                set=lambda value: self._set_export_method(
                    str(value), ExportTarget.ETS5
                ),
                choices=lambda: [
                    ("auto", S.SETTING_EXPORT_METHOD_AUTO),
                    ("none", S.EXPORT_WAY_KEY),
                    ("ets", S.MYKNX_ETS_TAB),
                    ("myknx", S.MYKNX_SIGN_TAB),
                ],
            ),
            Setting(
                "signing_key",
                lambda: S.SIGNING_KEY_TITLE,
                "custom",
                render=self._render_signing_setting,
            ),
        ]

    def _render_signing_setting(self) -> None:
        """Open the Signing Key dialog (the key that signs .knxproj exports); like the theme
        button, close the Settings window first so the dialog is not covered by it."""
        if imgui.button(S.SIGNING_KEY_BUTTON):
            imgui.close_current_popup()
            self._signing_plugin.open_window()

    def _set_theme(self, name: object) -> None:
        theme = next((t for _, t in _theme_items() if t.name == str(name)), None)
        if theme is None:
            raise ValueError(f"unknown theme {name!r}")
        tweaked = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme
        tweaked.theme = theme
        apply_theme(tweaked)

    def _render_theme_setting(self) -> None:
        """The theme: a drop-down with the light and the dark theme first, and the button that
        opens the theme's colours (closing the Settings window, which would cover them)."""
        tweaked = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme
        current = next(
            (label for label, theme in _theme_items() if theme == tweaked.theme), ""
        )
        customize = S.SETTING_THEME_CUSTOMIZE
        button = (
            imgui.calc_text_size(customize).x + 2 * imgui.get_style().frame_padding.x
        )
        room = (
            imgui.get_content_region_avail().x
            - button
            - imgui.get_style().item_spacing.x
        )
        beside = room >= px(160.0)
        imgui.set_next_item_width(room if beside else -1)
        if begin_combo("##theme", current):
            for index, group in enumerate(theme_menu_groups()):
                if index:
                    imgui.separator()
                for label, theme in group:
                    if combo_entry(label, theme == tweaked.theme):
                        self._set_theme(theme.name)
            end_combo()
        if beside:
            imgui.same_line()
        if imgui.button(customize):
            imgui.close_current_popup()
            self._theme_window.open = True

    def _folder_settings(self) -> list[Setting]:
        def folder(
            key: str, label: Callable[[], str], path: Callable[[], Path]
        ) -> Setting:
            def render() -> None:
                imgui.align_text_to_frame_padding()
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(str(path()))
                imgui.pop_text_wrap_pos()
                if imgui.button(f"{S.BTN_OPEN_FOLDER}##{key}"):
                    self._open_folder(path())
                if key == "cache_folder":
                    imgui.same_line()
                    imgui.begin_disabled(not self._cache_holds_files())
                    if imgui.button(S.BTN_CLEAR_CACHE):
                        self._clear_cache_size = cache_size()
                        self._clear_cache_requested = True
                    imgui.end_disabled()

            return Setting(key, label, "custom", get=lambda: str(path()), render=render)

        return [
            folder("cache_folder", lambda: S.SETTING_CACHE_FOLDER, cache_dir),
            folder("config_folder", lambda: S.SETTING_CONFIG_FOLDER, config_dir),
            folder("log_folder", lambda: S.SETTING_LOG_FOLDER, log_dir),
        ]

    def _mcp_settings(self) -> list[Setting]:
        """The AI/MCP page: the embedded MCP server, its address, and how to register it in
        an AI tool. Where the program that started the editor runs the server (Home Assistant),
        only its status, address and how to sign in."""

        def managed() -> bool:
            return host.current().mcp_managed

        def configurable() -> bool:
            return not managed()

        return [
            Setting(
                "mcp_status",
                lambda: S.PANEL_MCP,
                "custom",
                get=lambda: "running" if self._mcp.is_running else "stopped",
                render=self._render_mcp_status_setting,
            ),
            Setting(
                "mcp_host",
                lambda: S.SETTINGS_MCP_HOST,
                "custom",
                get=lambda: self._mcp_config.host,
                set=self._mcp_config.set_host,
                hint=lambda: S.MCP_HOST_HINT,
                render=self._render_mcp_host_setting,
                shown=configurable,
                mcp_may_set=self._mcp_config.client_may_set_host,
            ),
            Setting(
                "mcp_port",
                lambda: S.SETTINGS_MCP_PORT,
                "text",
                get=lambda: self._mcp_config.port,
                set=self._mcp_config.set_port,
                shown=configurable,
            ),
            Setting(
                "mcp_token",
                lambda: S.SETTINGS_MCP_TOKEN,
                "password",
                get=lambda: self._mcp_config.token,
                set=self._mcp_config.set_token,
                shown=configurable,
                secret=True,
                mcp_may_set=self._mcp_config.client_may_set_token,
            ),
            Setting(
                "mcp_read_only",
                lambda: S.SETTING_MCP_READ_ONLY,
                "bool",
                get=lambda: self._mcp_config.read_only,
                set=self._set_mcp_read_only,
                hint=lambda: S.SETTING_MCP_READ_ONLY_HINT,
                # An AI tool may restrict itself, but not lift the restriction.
                mcp_may_set=bool,
            ),
            Setting(
                "mcp_tool_discovery",
                lambda: S.SETTING_MCP_TOOL_DISCOVERY,
                "choice",
                get=lambda: self._mcp_config.discovery,
                set=self._mcp_config.set_discovery,
                choices=lambda: [
                    (mode, f"{label} (~{DISCOVERY_TOKENS[mode]}k tokens)")
                    for mode, label in (
                        ("all", S.MCP_DISCOVERY_ALL),
                        ("search", S.MCP_DISCOVERY_SEARCH),
                        ("catalog", S.MCP_DISCOVERY_CATALOG),
                    )
                ],
                hint=lambda: S.SETTING_MCP_TOOL_DISCOVERY_HINT,
            ),
            Setting(
                "mcp_endpoint",
                lambda: S.MCP_ENDPOINT,
                "custom",
                get=self._mcp_url,
                hint=lambda: self._mcp_managed_text() if managed() else "",
                render=lambda: self._copy_row(self._mcp_url(), "endpoint"),
            ),
            Setting(
                "mcp_clients",
                lambda: S.SETTING_MCP_CLIENTS,
                "custom",
                get=lambda: {
                    app.name: "\n".join(
                        filter(None, (app.text, app.snippet, app.command, app.note))
                    )
                    for app in self._ai_apps(placeholder=True)
                },
                # Found by the names of the apps too.
                keywords=lambda: " ".join(app.name for app in self._ai_apps()),
                render=self._render_mcp_clients,
                wide=True,
            ),
            Setting(
                "mcp_questions",
                lambda: S.SETTING_MCP_QUESTIONS,
                "custom",
                get=lambda: list(S.MCP_QUESTIONS.values()),
                hint=lambda: S.SETTING_MCP_QUESTIONS_HINT,
                render=self._render_mcp_questions,
                wide=True,
            ),
        ]

    def _set_mcp_read_only(self, value: object) -> None:
        """Let AI tools only read, or change things too. What they have started and still waits
        is canceled then; a running operation goes on, as stopping it could leave a device
        partially programmed."""
        self._mcp_config.set_read_only(value)
        if self._mcp_config.read_only:
            self._operations.program_queue.cancel_waiting(ORIGIN_MCP)

    def _render_mcp_status_setting(self) -> None:
        self._render_mcp_status_row(self._mcp.is_running)
        self._render_mcp_error()

    def _render_mcp_host_setting(self) -> None:
        """Host preset first (this computer only / all networks), then the free host input below
        it: a specific interface's address shows as neither preset."""
        presets = ("127.0.0.1", "0.0.0.0")
        try:
            selected = presets.index(self._mcp_config.host.strip())
        except ValueError:
            selected = -1
        labels = [S.MCP_HOST_PRESET_LOCAL, S.MCP_HOST_PRESET_NETWORK]
        chosen: str | None = None
        imgui.set_next_item_width(-1)
        if begin_combo("##mcp_host_preset", labels[selected] if selected >= 0 else ""):
            for preset, label in zip(presets, labels, strict=True):
                if combo_entry(label, preset == self._mcp_config.host.strip()):
                    chosen = preset
            end_combo()
        imgui.set_next_item_width(-1)
        changed, address = imgui.input_text("##mcp_host", self._mcp_config.host)
        if chosen is not None or changed:
            self._mcp_config.set_host(chosen if chosen is not None else address)

    def _render_mcp_clients(self) -> None:
        """The chosen AI app: what to do there, with the text to copy."""
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(
            S.MCP_COMMANDS_HINT_HOME_ASSISTANT
            if self._mcp_token_is_placeholder()
            else S.MCP_COMMANDS_HINT
        )
        imgui.pop_text_wrap_pos()
        apps = self._ai_apps()
        chosen = next((a for a in apps if a.name == self._ai_app), apps[0])
        imgui.set_next_item_width(-1)
        if begin_combo("##mcp_ai_app", chosen.name):
            for app in apps:
                if combo_entry(app.name, app is chosen):
                    self._ai_app = app.name
            end_combo()
        imgui.spacing()
        imgui.push_text_wrap_pos(0.0)
        imgui.text(chosen.text)
        imgui.pop_text_wrap_pos()
        if chosen.link is not None and imgui.button(
            S.MCP_APP_ADD.format(app=chosen.name)
        ):
            self._open_ai_app(chosen)
        if text_with_copy_button(f"mcp_cmd_{chosen.name}", chosen.snippet):
            self._flash_toast(S.COPIED)
        if chosen.command:
            imgui.push_text_wrap_pos(0.0)
            imgui.text(S.MCP_APP_OR_COMMAND)
            imgui.pop_text_wrap_pos()
            if text_with_copy_button(f"mcp_term_{chosen.name}", chosen.command):
                self._flash_toast(S.COPIED)
        if chosen.note:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(chosen.note)
            imgui.pop_text_wrap_pos()

    def _open_ai_app(self, app: AiApp) -> None:
        assert app.link is not None
        if not open_app_link(app.link):
            self._flash_toast(S.MCP_APP_NOT_OPENED.format(app=app.name))

    def _render_mcp_questions(self) -> None:
        for name, question in S.MCP_QUESTIONS.items():
            if text_with_copy_button(f"mcp_question_{name}", question):
                self._flash_toast(S.COPIED)

    def _mcp_token_is_placeholder(self) -> bool:
        return host.current().mcp_managed and host.home_assistant()

    def _ai_apps(self, *, placeholder: bool = False) -> list[AiApp]:
        """How to register the MCP server in the AI apps. ``placeholder`` puts ``<token>`` in
        place of a bearer token."""
        token = self._mcp_command_token()
        if token and placeholder:
            token = "<token>"
        url = self._mcp_url()
        links = not self._mcp_token_is_placeholder() and not _only_here(url)
        return ai_apps(url, token, links=links)

    def _mcp_command_token(self) -> str:
        """The bearer token in the example commands: the one set here; inside Home Assistant a
        placeholder for the user's Home Assistant token (MCP_HOME_ASSISTANT says so); else the
        one the program that started the editor set."""
        if not host.current().mcp_managed:
            return self._mcp_config.token.strip()
        if host.home_assistant():
            return host.HOME_ASSISTANT_TOKEN_PLACEHOLDER
        return os.environ.get("XKNX_MCP_AUTH_TOKEN", "").strip()

    def _copy_row(self, text: str, ident: str) -> None:
        """``text`` with a button that copies it, on the line of the setting's name."""
        if text_with_copy_button(ident, text, aligned=True):
            self._flash_toast(S.COPIED)
