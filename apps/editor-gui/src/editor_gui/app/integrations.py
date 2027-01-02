"""Integrations offered by the GUI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from editor_gui.plugins.config_app_host.plugin import ConfigAppPlugin
from editor_gui.plugins.gira_x1.plugin import GiraX1Plugin
from editor_gui.plugins.home_assistant.plugin import (
    HomeAssistantPlugin,
    host_socket,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from editor_gui.integration_plugin import IntegrationPlugin
    from editor_gui.web.program_socket import SocketFactory
    from xknxeditor.app.runtime import Runtime


@dataclass(frozen=True)
class GuiIntegration:
    attach: Callable[[Runtime], IntegrationPlugin]
    program_socket: SocketFactory | None = None


WINDOWS = {
    HomeAssistantPlugin.name: GuiIntegration(HomeAssistantPlugin.attach, host_socket),
    GiraX1Plugin.name: GuiIntegration(GiraX1Plugin.attach),
    ConfigAppPlugin.name: GuiIntegration(ConfigAppPlugin.attach),
}


def program_sockets() -> tuple[SocketFactory, ...]:
    """Register every path. The web server checks availability on each connection."""
    return tuple(
        i.program_socket for i in WINDOWS.values() if i.program_socket is not None
    )
