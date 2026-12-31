"""Settings for the embedded MCP server and its tool list."""

import os
from collections.abc import Callable
from typing import Any

from xknxeditor.app.settings import (
    load_settings,
    save_changed_settings,
    save_settings,
    settings_lost,
)

_DEFAULTS = {"host": "127.0.0.1", "port": "8765", "token": "", "running": False}
_DISCOVERY = ("all", "search", "catalog")
# The addresses only programs on this computer reach.
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")


def should_autostart(stored: dict[str, Any], warn: Callable[[str], None]) -> bool:
    """Restore a running server only when its saved credentials are readable."""
    if stored.get("running") is not True:
        return False
    if not isinstance(stored.get("token", ""), str):
        warn("MCP server not started: its bearer token in the settings cannot be read")
        return False
    return True


class McpSettings:
    """Live server and tool discovery settings, including launcher overrides."""

    def __init__(self, *, managed_endpoint: tuple[str, int] | None = None) -> None:
        self._managed = managed_endpoint is not None
        if managed_endpoint is not None:
            # The launcher supplies the token through XKNX_MCP_AUTH_TOKEN.
            self.host, port = managed_endpoint
            self.port = str(port)
            self.token = ""
        else:
            stored = load_settings("mcp")
            self.host = str(stored.get("host") or "127.0.0.1")
            self.port = str(stored.get("port") or "8765")
            self.token = str(stored.get("token") or "")
        # These remain editable even when a launcher manages the endpoint.
        tools = load_settings("mcp_tools")
        discovery = tools.get("discovery")
        self.discovery = discovery if discovery in _DISCOVERY else "all"
        # Whether clients may only read, also when it is not known because the file is damaged.
        self.read_only = settings_lost("mcp_tools") or (
            tools.get("read_only", False) is not False
        )

    def save(self, running: bool | None = None) -> None:
        """Host, port, token and whether the server runs (None: as it is stored), restored on the
        next start; nothing when the program that started the editor set up the server (--mcp)."""
        if self._managed:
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

    def client_may_set_host(self, value: object) -> bool:
        """Whether an MCP client may set the host to ``value``: only to this computer alone, or
        to what it is. Only the user makes the server reachable from the network."""
        return str(value).strip() in (*LOCAL_HOSTS, self.host.strip())

    def client_may_set_token(self, value: object) -> bool:
        """Whether an MCP client may set the token to ``value``: only where none protects the
        server yet. It never removes or replaces one."""
        token = self.token.strip() or os.environ.get("XKNX_MCP_AUTH_TOKEN", "").strip()
        return not token or str(value) == self.token

    def set_discovery(self, value: object) -> None:
        if value not in _DISCOVERY:
            raise ValueError(f"not a tool discovery: {value!r}")
        self.discovery = str(value)
        self._save_for_tools("discovery", self.discovery)

    def set_read_only(self, value: object) -> None:
        self.read_only = bool(value)
        self._save_for_tools("read_only", self.read_only)

    def _save_for_tools(self, key: str, value: object) -> None:
        """Save only this one: another editor may have changed the other meanwhile."""
        stored = load_settings("mcp_tools")
        if settings_lost("mcp_tools"):
            stored["read_only"] = self.read_only
        save_settings("mcp_tools", {**stored, key: value})
