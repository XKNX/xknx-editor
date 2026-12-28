"""Connect editor services without loading the UI."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.integrations.home_assistant.messages import S as ha_strings
from xknxeditor.app.integrations.home_assistant.service import HomeAssistantService
from xknxeditor.app.integrations.home_assistant.telegrams import (
    link_info,
    telegram_frame,
)
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.persistence import ProjectLog
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.settings import load_settings, save_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from xknxeditor.app.integrations import Integration
    from xknxeditor.app.integrations.home_assistant.host_link import HostLink
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.health.service import HealthService
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.plugins.project.service import ProjectService


def use_project_lookups(
    connection: ConnectionService,
    project: ProjectService,
    keyring: KeyringService | None = None,
) -> None:
    """Use the current project's lookups and the loaded keyring for bus operations."""
    # Data Secure: programming/testing take a device's tool key from the project, else from the
    # loaded keyring.
    connection.keyring = keyring
    project.keyring = keyring
    connection.project_keys = project.device_keys
    connection.project_access_key = project.access_key
    connection.project_rf_domain_address = project.device_rf_domain_address
    connection.project_route_couplers = project.route_couplers
    connection.project_rf_device_modes = project.rf_device_modes
    connection.project_ip_domain_address = project.device_ip_domain_address
    connection.project_serial_number_known = project.serial_number_known
    connection.project_device = project.find_device_by_address
    # KNX IP Secure tunnels and routing, and KNX Data Secure group communication, of the
    # editor's own connection: from the project, else from the loaded keyring.
    connection.project_tunnels = project.secure_tunnels
    connection.project_backbone = project.secure_backbone
    connection.project_data_secure = project.data_secure_tables
    connection.project_secure_sender = lambda address, write: (
        project.secure_group_sender(address, write=write)
    )


def build_monitor(api: PluginAPI) -> tuple[MonitorService, ProjectLog]:
    """Start recording before the connection can open."""
    connection = api.connection
    frames.secure_group_keys = connection.secure_group_keys
    service = MonitorService(connection)
    logger = Logger(api.log, "monitor")
    service.set_logger(logger)
    settings = load_settings("monitor")
    # Restore the persisted caps (each set in its monitor's toolbar); one number is the
    # Group Monitor's, from when the monitors shared one cap.
    stored = settings.get("max_records")
    if isinstance(stored, int):
        stored = {MonitorKind.GROUP.value: stored}
    if isinstance(stored, dict):
        for kind in MonitorKind:
            value = cast(dict[str, Any], stored).get(kind.value)
            # 0 is a valid cap (unlimited); only a negative or non-int value is ignored.
            if isinstance(value, int) and value >= 0:
                service.set_max_records(kind, value)
    service.on_max_records_changed = _save_max_records
    project_log = ProjectLog(
        api,
        service.channel(MonitorKind.GROUP).log,
        logger,
        settings,
        going_on=lambda: service.going_on(MonitorKind.GROUP),
    )
    api.project.subscribe("closing", service.clear_address_filters)
    connection.add_raw_cemi_listener(service.on_raw_cemi)
    connection.add_sent_cemi_listener(service.on_sent_cemi)
    connection.add_connected_listener(service.on_connected)
    connection.add_disconnected_listener(service.on_disconnected)
    connection.add_link_state_listener(service.on_link_state)
    connection.add_busmonitor_listener(service.on_busmonitor_cemi)
    connection.add_busmonitor_state_listener(service.on_busmonitor_state)

    return service, project_log


def _save_max_records(kind: MonitorKind, value: int) -> None:
    data = load_settings("monitor")
    stored = data.get("max_records")
    caps = dict(cast(dict[str, Any], stored)) if isinstance(stored, dict) else {}
    caps[kind.value] = value
    data["max_records"] = caps
    save_settings("monitor", data)


def build_home_assistant(
    api: PluginAPI,
    host_link: Callable[[], HostLink | None],
    monitor: MonitorService | None = None,
    *,
    enabled: bool = False,
) -> HomeAssistantService:
    """Share Home Assistant's connection and telegrams with the Group Monitor."""
    service = HomeAssistantService(api.project, host_link, wake=api.project.wake_ui)
    api.project.subscribe("closing", service.cancel_build)
    service.set_logger(Logger(api.log, "home_assistant"))
    api.project.integrations = (service,)
    if monitor is None:
        return service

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
    monitor.elsewhere_available = lambda: enabled and service.can_send_group
    return service


def use_health_senders(
    health: HealthService,
    monitor: MonitorService,
    integrations: Sequence[Integration],
) -> None:
    """Count integrations and writers seen outside the project as value sources."""
    health.external_senders = lambda: frozenset[int]().union(
        *(i.senders() for i in integrations)
    )
    health.bus_writers = monitor.group_writers
