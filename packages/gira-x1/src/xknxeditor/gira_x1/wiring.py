"""Connect the Gira X1 logic to the editor services."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.integrations.discovery import Registration
from xknxeditor.app.plugins.base import Logger
from xknxeditor.gira_x1.service import GiraX1Service

if TYPE_CHECKING:
    from editor_mcp.context import McpContext
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.monitor.service import MonitorService


def build_gira_x1(api: PluginAPI, _monitor: MonitorService) -> GiraX1Service:
    service = GiraX1Service(wake=lambda: api.project.wake_ui())
    service.set_logger(Logger(api.log, "gira_x1"))
    # The logic belongs to the X1 of the open project.
    api.project.subscribe("closing", service.close)
    return service


def register_tools(mcp: FastMCP, ctx: McpContext) -> None:
    """Load FastMCP only when the server starts."""
    from xknxeditor.gira_x1.mcp_tools import register

    register(mcp, ctx)


def integration(_host: object | None) -> Registration:
    return Registration(GiraX1Service.name, build_gira_x1, register_tools)
