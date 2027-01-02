from typing import TYPE_CHECKING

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
