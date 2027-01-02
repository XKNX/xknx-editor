from typing import TYPE_CHECKING

from xknxeditor.app.integrations.discovery import InsideHomeAssistant, Registration

from .binary import binary
from .service import ConfigAppService

if TYPE_CHECKING:
    from editor_mcp.context import McpContext
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.monitor.service import MonitorService


def build(api: "PluginAPI", _monitor: "MonitorService") -> ConfigAppService:
    return ConfigAppService(api)


def register_tools(mcp: "FastMCP", ctx: "McpContext") -> None:
    from .mcp_tools import register

    register(mcp, ctx)


def integration(host: object | None) -> Registration | None:
    if isinstance(host, InsideHomeAssistant) or binary() is None:
        return None
    return Registration(ConfigAppService.name, build, register_tools, order=1)
