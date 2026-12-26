"""Settings for the embedded MCP server and its tool list."""

from collections.abc import Callable
from typing import Any

from editor_gui import host
from editor_gui.settings import load_settings, save_changed_settings, save_settings

_DEFAULTS = {"host": "127.0.0.1", "port": "8765", "token": "", "running": False}
_DISCOVERY = ("all", "search", "catalog")


def should_autostart(stored: dict[str, Any], warn: Callable[[str], None]) -> bool:
    """Restore a running server only when its saved credentials are readable."""
    if host.current().mcp_managed:
        return True
    if stored.get("running") is not True:
        return False
    if not isinstance(stored.get("token", ""), str):
        warn("MCP server not started: its bearer token in the settings cannot be read")
        return False
    return True


class McpSettings:
    """Live server and tool discovery settings, including launcher overrides."""

    def __init__(self) -> None:
        stored = load_settings("mcp")
        options = host.current()
        if options.mcp_managed:
            # The launcher supplies the token through XKNX_MCP_AUTH_TOKEN.
            self.host = options.mcp_host or "127.0.0.1"
            self.port = str(options.mcp_port)
            self.token = ""
        else:
            self.host = str(stored.get("host") or "127.0.0.1")
            self.port = str(stored.get("port") or "8765")
            self.token = str(stored.get("token") or "")
        # Tool discovery remains editable even when a launcher manages the endpoint.
        discovery = load_settings("mcp_tools").get("discovery")
        self.discovery = discovery if discovery in _DISCOVERY else "all"

    def save(self, running: bool | None = None) -> None:
        """Host, port, token and whether the server runs (None: as it is stored), restored on the
        next start; nothing when the program that started the editor set up the server (--mcp)."""
        if host.current().mcp_managed:
            return
        data: dict[str, Any] = {
            "host": self.host,
            "port": self.port,
            "token": self.token,
        }
        if running is not None:
            data["running"] = running
        save_changed_settings("mcp", data, _DEFAULTS)

    def set_host(self, value: object) -> None:
        self.host = str(value).strip()
        self.save()

    def set_port(self, value: object) -> None:
        port = str(value).strip()
        if port and not (port.isdigit() and 0 < int(port) < 65536):
            raise ValueError(f"not a port: {value!r}")
        self.port = port
        self.save()

    def set_token(self, value: object) -> None:
        self.token = str(value)
        self.save()

    def set_discovery(self, value: object) -> None:
        if value not in _DISCOVERY:
            raise ValueError(f"not a tool discovery: {value!r}")
        self.discovery = str(value)
        save_settings("mcp_tools", {"discovery": self.discovery})
