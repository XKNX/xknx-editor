"""Live application settings shared by the Settings pages and MCP."""

from typing import Any

from editor_gui import host
from editor_gui.app._declared import Declared
from editor_gui.languages import product_language
from editor_gui.settings import load_settings, save_changed_settings, save_settings

# What the MCP server's settings are until they are stored.
_MCP_DEFAULTS = {"host": "127.0.0.1", "port": "8765", "token": "", "running": False}


# The settings file of the MCP server's Tool Discovery, and its choices.
_MCP_TOOLS_SETTINGS = "mcp_tools"


_MCP_DISCOVERY = ("all", "search", "catalog")


class SettingsValuesMixin(Declared):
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

    def _context_help_setting(self) -> tuple[str, bool]:
        """The setting whether the editor shows its context help, and its default: on a phone
        (navigation and one section) apart and off at first, as there is little room."""
        if self._form in ("rows", "columns"):
            return "show_context_help_phone", False
        return "show_context_help", True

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

    def _set_product_language(self, code: object) -> None:
        if str(code) != product_language():
            self._switch_product_language(str(code))

    def _set_fps(self, shown: object) -> None:
        self._show_status_fps = bool(shown)

    def _set_mcp_host(self, value: object) -> None:
        self._mcp_host = str(value).strip()
        self._persist_mcp_fields()

    def _set_mcp_port(self, value: object) -> None:
        port = str(value).strip()
        if port and not (port.isdigit() and 0 < int(port) < 65536):
            raise ValueError(f"not a port: {value!r}")
        self._mcp_port = port
        self._persist_mcp_fields()

    def _set_mcp_token(self, value: object) -> None:
        self._mcp_token = str(value)
        self._persist_mcp_fields()

    def _set_mcp_discovery(self, value: object) -> None:
        if value not in _MCP_DISCOVERY:
            raise ValueError(f"not a tool discovery: {value!r}")
        self._mcp_discovery = str(value)
        save_settings(_MCP_TOOLS_SETTINGS, {"discovery": self._mcp_discovery})
