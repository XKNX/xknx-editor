"""Integrations offered by the GUI."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from editor_gui import host
from editor_gui.plugins.home_assistant.plugin import (
    HomeAssistantPlugin,
    active_host_link,
    host_socket,
)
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


INTEGRATIONS: tuple[GuiIntegration, ...] = (
    GuiIntegration(
        host.home_assistant,
        partial(build_home_assistant, host_link=active_host_link),
        HomeAssistantPlugin.attach,
        register_tools,
        program_socket=host_socket,
    ),
)


def program_sockets() -> tuple[SocketFactory, ...]:
    """Register every path. The web server checks availability on each connection."""
    return tuple(i.program_socket for i in INTEGRATIONS if i.program_socket is not None)
