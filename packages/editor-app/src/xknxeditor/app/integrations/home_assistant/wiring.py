"""Connect Home Assistant to the editor services."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xknxeditor.app.integrations.home_assistant.messages import S as ha_strings
from xknxeditor.app.integrations.home_assistant.service import HomeAssistantService
from xknxeditor.app.integrations.home_assistant.telegrams import (
    link_info,
    telegram_frame,
)
from xknxeditor.app.plugins.base import Logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknxeditor.app.integrations.home_assistant.host_link import HostLink
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.monitor.service import MonitorService


def build_home_assistant(
    api: PluginAPI,
    monitor: MonitorService,
    *,
    host_link: Callable[[], HostLink | None] = lambda: None,
) -> HomeAssistantService:
    """Share Home Assistant's connection and telegrams with the Group Monitor."""
    service = HomeAssistantService(api.project, host_link, wake=api.project.wake_ui)
    api.project.subscribe("closing", service.cancel_build)
    service.set_logger(Logger(api.log, "home_assistant"))

    def take_telegram(telegram: dict[str, Any], log: bool) -> None:
        frame = telegram_frame(telegram)
        if frame is not None:
            raw, when = frame
            monitor.on_foreign_cemi(raw, when, link_info(service.connection), log=log)

    def take_history(telegrams: list[dict[str, Any]]) -> None:
        history = [frame for t in telegrams if (frame := telegram_frame(t)) is not None]
        count = monitor.load_foreign(history, link_info(service.connection))
        if api.notify is not None:
            api.notify(ha_strings.HISTORY_LOADED(count).format(count=count))

    service.on_telegram = take_telegram
    service.on_history = take_history
    # Without a connection of its own the editor sends over Home Assistant's.
    monitor.send_elsewhere = service.send_group
    monitor.elsewhere_available = lambda: service.can_send_group
    return service
