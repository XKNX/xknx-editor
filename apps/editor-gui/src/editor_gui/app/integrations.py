"""Integrations offered by the GUI."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from editor_gui import host
from editor_gui.plugins.config_app_host.plugin import ConfigAppPlugin
from editor_gui.plugins.gira_x1.plugin import GiraX1Plugin
from editor_gui.plugins.home_assistant.plugin import (
    HomeAssistantPlugin,
    active_host_link,
    host_socket,
)
from xknxeditor.config_app_host.binary import binary
from xknxeditor.config_app_host.wiring import build as build_config_app
from xknxeditor.config_app_host.wiring import register_tools as config_app_tools
from xknxeditor.gira_x1.wiring import build_gira_x1
from xknxeditor.gira_x1.wiring import register_tools as gira_x1_tools
from xknxeditor.home_assistant.wiring import build_home_assistant, register_tools

if TYPE_CHECKING:
    from collections.abc import Callable

    from editor_mcp.context import RegisterTools

    from editor_gui.integration_plugin import IntegrationPlugin
    from editor_gui.web.program_socket import SocketFactory
    from xknxeditor.app.integrations import BuildIntegration
    from xknxeditor.app.runtime import Runtime


@dataclass(frozen=True)
class GuiIntegration:
    enabled: Callable[[], bool]
    build: BuildIntegration
    attach: Callable[[Runtime], IntegrationPlugin]
    register_tools: RegisterTools
    program_socket: SocketFactory | None = None


def config_app_enabled() -> bool:
    return not host.home_assistant() and binary() is not None


INTEGRATIONS: tuple[GuiIntegration, ...] = (
    GuiIntegration(
        host.home_assistant,
        partial(build_home_assistant, host_link=active_host_link),
        HomeAssistantPlugin.attach,
        register_tools,
        program_socket=host_socket,
    ),
    GuiIntegration(lambda: True, build_gira_x1, GiraX1Plugin.attach, gira_x1_tools),
    GuiIntegration(
        config_app_enabled,
        build_config_app,
        ConfigAppPlugin.attach,
        config_app_tools,
    ),
)


def program_sockets() -> tuple[SocketFactory, ...]:
    """Register every path. The web server checks availability on each connection."""
    return tuple(i.program_socket for i in INTEGRATIONS if i.program_socket is not None)
