"""Connect editor services without loading the UI."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.connection.service import ConnectionService
    from editor_gui.plugins.health.service import HealthService
    from editor_gui.plugins.home_assistant.service import HomeAssistantService
    from editor_gui.plugins.keyring.service import KeyringService
    from editor_gui.plugins.monitor.service import MonitorService
    from editor_gui.plugins.project.service import ProjectService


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


def use_health_senders(
    health: HealthService,
    monitor: MonitorService,
    home_assistant: HomeAssistantService | None,
) -> None:
    """Count Home Assistant and writers seen outside the project as value sources."""
    if home_assistant is not None:
        health.external_senders = home_assistant.senders
    health.bus_writers = monitor.group_writers
