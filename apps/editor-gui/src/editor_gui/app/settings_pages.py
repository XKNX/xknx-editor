import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from imgui_bundle import hello_imgui, imgui

from editor_gui import host, web
from editor_gui.app._declared import Declared
from editor_gui.app.language import (
    _alphabetical,  # pyright: ignore[reportPrivateUsage]
    _product_language_items,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.cache import cache_dir, cache_size
from editor_gui.languages import LANGUAGES, product_language
from editor_gui.log_file import log_dir
from editor_gui.plugins.backups.plugin import SETTINGS_PAGE as BACKUPS_SETTINGS_PAGE
from editor_gui.plugins.connection.plugin import (
    SETTINGS_PAGE as CONNECTION_SETTINGS_PAGE,
)
from editor_gui.plugins.connection.plugin import parse_connection_type
from editor_gui.plugins.home_assistant.plugin import (
    SETTINGS_PAGE as HOME_ASSISTANT_SETTINGS_PAGE,
)
from editor_gui.plugins.home_assistant.strings import S as _home_assistant_strings
from editor_gui.plugins.mcp.plugin import DISCOVERY_TOKENS
from editor_gui.plugins.mcp.plugin import advertise_url as _mcp_advertise_url
from editor_gui.settings import (
    config_dir,
    load_settings,
    save_changed_settings,
    save_settings,
)
from editor_gui.settings_model import Setting, SettingsPage
from editor_gui.strings import S, get_locale
from editor_gui.theme import (
    FontScaleSlider,
    apply_theme,
    status_color,
    theme_menu_groups,
)
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dpi import px
from editor_gui.widgets.icon_button import text_with_copy_button
from editor_gui.widgets.parameter_widgets import set_highlight_changes

# The page of the Settings window with the MCP server.
_MCP_SETTINGS_PAGE = "mcp"


# What the MCP server's settings are until they are stored.
_MCP_DEFAULTS = {"host": "127.0.0.1", "port": "8765", "token": "", "running": False}


# The settings file of the MCP server's Tool Discovery, and its choices.
_MCP_TOOLS_SETTINGS = "mcp_tools"


_MCP_DISCOVERY = ("all", "search", "catalog")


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


class SettingsPagesMixin(Declared):
    def _memory_use(self) -> str:
        from editor_gui.memory_use import normalized

        return normalized(load_settings("app").get("memory_use"))

    def _set_memory_use(self, mode: str) -> None:
        from editor_gui.memory_use import normalized

        data = load_settings("app")
        data["memory_use"] = normalized(mode)
        save_settings("app", data)
        self._apply_memory_use()

    def _apply_memory_use(self) -> None:
        """Size what stays in memory to switch between devices (see :mod:`memory_use`):
        at the start and when the setting changes."""
        from editor_gui.memory_use import applications_now, available_memory, memory_use
        from xknxeditor.prod.application import set_resident_budget

        mode = self._memory_use()
        use = memory_use(mode, available_memory() if mode == "automatic" else None)
        set_resident_budget(
            use.applications, now=applications_now if mode == "automatic" else None
        )
        self._project_service.set_resident_devices(use.devices)
        self._log.info(
            "memory use",
            mode=mode,
            applications_mb=use.applications // 1_000_000,
            devices=use.devices,
        )

    def _open_last_project_enabled(self) -> bool:
        return bool(load_settings("app").get("open_last_project", False))

    def _set_open_last_project_enabled(self, enabled: bool) -> None:
        data = load_settings("app")
        data["open_last_project"] = enabled
        save_settings("app", data)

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

    def _context_help_setting(self) -> tuple[str, bool]:
        """The setting whether the editor shows its context help, and its default: on a phone
        (navigation and one section) apart and off at first, as there is little room."""
        if self._form in ("rows", "columns"):
            return "show_context_help_phone", False
        return "show_context_help", True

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

    def _set_context_help(self, shown: bool) -> None:
        self._project_plugin.show_context_help = shown
        data = load_settings("app")
        data[self._context_help_setting()[0]] = shown
        save_settings("app", data)

    def _save_mcp_settings(self, running: bool | None) -> None:
        """Host, port, token and whether the server runs (None: as it is stored), restored on the
        next start; nothing when the program that started the editor set up the server (--mcp)."""
        if host.current().mcp_managed:
            return
        data: dict[str, Any] = {
            "host": self._mcp_host,
            "port": self._mcp_port,
            "token": self._mcp_token,
        }
        if running is not None:
            data["running"] = running
        save_changed_settings("mcp", data, _MCP_DEFAULTS)

    def _persist_mcp_fields(self) -> None:
        """Store the current host/port/token without changing the stored running flag.

        The main save path only fires on start/stop; typing a new host without restarting would
        otherwise be lost on the next app launch. Call after every edit of these fields."""
        self._save_mcp_settings(running=None)

    def _render_mcp_error(self) -> None:
        """Why the last start failed, while the server is stopped."""
        if self._mcp_error is None or self._mcp_plugin.is_running:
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
            self._mcp_host, self._mcp_port
        )

    @staticmethod
    def _mcp_managed_text() -> str:
        """Who set up the MCP server and how clients sign in, when the editor did not."""
        if host.home_assistant():
            return S.MCP_HOME_ASSISTANT
        return S.MCP_MANAGED

    # --- the Settings window ---------------------------------------------------------------

    def _connect_like_home_assistant(self, transport: str, address: str) -> None:
        """Connect the editor over the interface or router Home Assistant's KNX integration
        uses (``address``: the gateway, or the multicast group for routing)."""
        routing = transport == "routing"
        self._connection_plugin.configure(
            "" if routing else address,
            address if routing else "",
            routing,
            connection_type=parse_connection_type(transport),
        )
        self._connection_plugin.connect()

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
                    lambda: S.SETTINGS_PAGE_MONITOR,
                    self._monitor_plugin.settings(self._open_folder),
                ),
            ]
            if host.home_assistant():
                self._settings_page_list.append(
                    SettingsPage(
                        HOME_ASSISTANT_SETTINGS_PAGE,
                        lambda: _home_assistant_strings.MENU,
                        self._home_assistant_plugin.settings(),
                    )
                )
        return self._settings_page_list

    def _general_settings(self) -> list[Setting]:
        params = hello_imgui.get_runner_params()
        font_scale = FontScaleSlider()

        def set_language(code: object) -> None:
            # Asked only in the Settings window; through MCP the product language stays.
            self._choose_language(str(code), ask=self._settings_window.is_open())

        def set_product_language(code: object) -> None:
            if str(code) != product_language():
                self._switch_product_language(str(code))

        def set_fps(shown: object) -> None:
            self._show_status_fps = bool(shown)

        def set_idling(enabled: object) -> None:
            params.fps_idling.enable_idling = bool(enabled)

        return [
            Setting(
                "language",
                lambda: S.SETTING_LANGUAGE,
                "choice",
                get=get_locale,
                set=set_language,
                choices=_language_items,
            ),
            Setting(
                "product_language",
                lambda: S.SETTING_PRODUCT_LANGUAGE,
                "choice",
                get=product_language,
                set=set_product_language,
                choices=_product_language_items,
                hint=lambda: S.SETTING_PRODUCT_LANGUAGE_HINT,
            ),
            Setting(
                "theme",
                lambda: S.SETTING_THEME,
                "custom",
                get=lambda: params.imgui_window_params.tweaked_theme.theme.name,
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
                set=set_fps,
            ),
            # The web mode paces its frames itself: no idling to toggle there.
            Setting(
                "idling",
                lambda: S.SETTING_IDLING,
                "bool",
                get=lambda: params.fps_idling.enable_idling,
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
                "export_format",
                lambda: S.SETTING_EXPORT_FORMAT,
                "choice",
                get=lambda: self._export_schema,
                set=lambda value: self._set_export_schema(str(value)),
                choices=lambda: [
                    ("23", S.EXPORT_FORMAT_ETS6),
                    ("20", S.EXPORT_FORMAT_ETS5),
                ],
            ),
            Setting(
                "export_method",
                lambda: S.SETTING_EXPORT_METHOD,
                "choice",
                get=lambda: self._export_method or "auto",
                set=lambda value: self._set_export_method(
                    "" if str(value) == "auto" else str(value)
                ),
                choices=lambda: [
                    ("auto", S.SETTING_EXPORT_METHOD_AUTO),
                    ("ets", S.MYKNX_ETS_TAB),
                    ("myknx", S.MYKNX_SIGN_TAB),
                    ("dongle", S.MYKNX_DONGLE_TAB),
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
                    if imgui.selectable(label, theme == tweaked.theme)[0]:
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

        def set_host(value: object) -> None:
            self._mcp_host = str(value).strip()
            self._persist_mcp_fields()

        def set_port(value: object) -> None:
            port = str(value).strip()
            if port and not (port.isdigit() and 0 < int(port) < 65536):
                raise ValueError(f"not a port: {value!r}")
            self._mcp_port = port
            self._persist_mcp_fields()

        def set_token(value: object) -> None:
            self._mcp_token = str(value)
            self._persist_mcp_fields()

        def set_discovery(value: object) -> None:
            if value not in _MCP_DISCOVERY:
                raise ValueError(f"not a tool discovery: {value!r}")
            self._mcp_discovery = str(value)
            save_settings(_MCP_TOOLS_SETTINGS, {"discovery": self._mcp_discovery})

        return [
            Setting(
                "mcp_status",
                lambda: S.PANEL_MCP,
                "custom",
                get=lambda: "running" if self._mcp_plugin.is_running else "stopped",
                render=self._render_mcp_status_setting,
            ),
            Setting(
                "mcp_host",
                lambda: S.SETTINGS_MCP_HOST,
                "custom",
                get=lambda: self._mcp_host,
                set=set_host,
                hint=lambda: S.MCP_HOST_HINT,
                render=self._render_mcp_host_setting,
                shown=configurable,
            ),
            Setting(
                "mcp_port",
                lambda: S.SETTINGS_MCP_PORT,
                "text",
                get=lambda: self._mcp_port,
                set=set_port,
                shown=configurable,
            ),
            Setting(
                "mcp_token",
                lambda: S.SETTINGS_MCP_TOKEN,
                "password",
                get=lambda: self._mcp_token,
                set=set_token,
                shown=configurable,
                secret=True,
            ),
            Setting(
                "mcp_tool_discovery",
                lambda: S.SETTING_MCP_TOOL_DISCOVERY,
                "choice",
                get=lambda: self._mcp_discovery,
                set=set_discovery,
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
                get=lambda: dict(self._mcp_client_commands(placeholder=True)),
                # Found by the names of the tools too.
                keywords=lambda: " ".join(n for n, _ in self._mcp_client_commands()),
                render=self._render_mcp_clients,
                wide=True,
            ),
        ]

    def _render_mcp_status_setting(self) -> None:
        self._render_mcp_status_row(self._mcp_plugin.is_running)
        self._render_mcp_error()

    def _render_mcp_host_setting(self) -> None:
        """Host preset first (this computer only / all networks), then the free host input below
        it: a specific interface's address shows as neither preset."""
        presets = ("127.0.0.1", "0.0.0.0")
        try:
            selected = presets.index(self._mcp_host.strip())
        except ValueError:
            selected = -1
        labels = [S.MCP_HOST_PRESET_LOCAL, S.MCP_HOST_PRESET_NETWORK]
        chosen: str | None = None
        imgui.set_next_item_width(-1)
        if begin_combo("##mcp_host_preset", labels[selected] if selected >= 0 else ""):
            for preset, label in zip(presets, labels, strict=True):
                if imgui.selectable(label, preset == self._mcp_host.strip())[0]:
                    chosen = preset
            end_combo()
        imgui.set_next_item_width(-1)
        changed, self._mcp_host = imgui.input_text("##mcp_host", self._mcp_host)
        if chosen is not None:
            self._mcp_host = chosen
            changed = True
        if changed:
            self._persist_mcp_fields()

    def _render_mcp_clients(self) -> None:
        imgui.push_text_wrap_pos(0.0)
        managed = host.current().mcp_managed
        if host.home_assistant() and managed:
            imgui.text_disabled(S.MCP_COMMANDS_HINT_HOME_ASSISTANT)
        else:
            imgui.text_disabled(
                S.MCP_COMMANDS_HINT_MANAGED if managed else S.MCP_COMMANDS_HINT
            )
        imgui.pop_text_wrap_pos()
        for label, command in self._mcp_client_commands():
            # Each tool as the section itself: its name, then the text, as close as the
            # section's title is to its text; the copy button right of the text it copies.
            imgui.spacing()
            imgui.text(label)
            if text_with_copy_button(f"mcp_cmd_{label}", command):
                self._flash_toast(S.COPIED)

    def _mcp_client_commands(
        self, *, placeholder: bool = False
    ) -> list[tuple[str, str]]:
        """The commands that register the MCP server in the AI tools, with the tools' names. A
        bearer token, when set, is woven in (an inline header for the first, an env var for the
        second, which only takes the token by env-var name); ``placeholder`` puts ``<token>`` in
        its place."""
        url = self._mcp_url()
        token = self._mcp_command_token()
        if token and placeholder:
            token = "<token>"
        claude_cmd = (
            S.MCP_CLAUDE_CMD_AUTH.format(url=url, token=token)
            if token
            else S.MCP_CLAUDE_CMD.format(url=url)
        )
        codex_cmd = (
            S.MCP_CODEX_CMD_AUTH.format(url=url, token=token)
            if token
            else S.MCP_CODEX_CMD.format(url=url)
        )
        return [("Claude Code", claude_cmd), ("Codex", codex_cmd)]

    def _mcp_command_token(self) -> str:
        """The bearer token in the example commands: the one set here; inside Home Assistant a
        placeholder for the user's Home Assistant token (MCP_HOME_ASSISTANT says so); else the
        one the program that started the editor set."""
        if not host.current().mcp_managed:
            return self._mcp_token.strip()
        if host.home_assistant():
            return host.HOME_ASSISTANT_TOKEN_PLACEHOLDER
        return os.environ.get("XKNX_MCP_AUTH_TOKEN", "").strip()

    def _copy_row(self, text: str, ident: str) -> None:
        """``text`` with a button that copies it, on the line of the setting's name."""
        if text_with_copy_button(ident, text, aligned=True):
            self._flash_toast(S.COPIED)
