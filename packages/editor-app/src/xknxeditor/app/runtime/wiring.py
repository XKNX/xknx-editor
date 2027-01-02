"""Connect editor services without loading the UI."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.group_keys import GroupKeys
from xknxeditor.app.plugins.monitor.persistence import ProjectLog
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.settings import load_settings, save_settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xknxeditor.app.integrations import Integration
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.health.service import HealthService
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue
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
    connection.project_secures_tunnels = project.secures_tunnels
    connection.project_secures_routing = lambda: project.backbone_security() == "On"
    connection.project_data_secure = project.data_secure_tables
    connection.project_secure_sender = lambda address, write: (
        project.secure_group_sender(address, write=write)
    )


def keep_failed_coupler_answers(
    connection: ConnectionService, queue: ProgramQueue
) -> None:
    """A coupler that did not tell what it passes is not asked again for the devices that wait in
    the queue, only by the next queue."""
    answers = connection.coupler_answers
    answers.keep_failed = lambda: queue.waiting_count > 0
    queue.on_empty = answers.forget_failed


def _group_keys(api: PluginAPI) -> GroupKeys:
    """The keys to show secured telegrams with: the project's, else the loaded keyring's, as the
    connection has them, but read without making the ones that are missing."""
    project, connection = api.project, api.connection

    def stamp() -> tuple[int, ...] | None:
        stored = project.data_secure_stamp()
        if stored is None:
            return None
        keyring = connection.keyring
        return (*stored, keyring.changes if keyring is not None else 0)

    def read() -> dict[int, bytes] | None:
        # Never waits for a thread that took the project meanwhile.
        with project.reading() as held:
            if not held:
                return None
            if keys := project.stored_group_keys():
                return keys
        keyring = connection.keyring
        tables = keyring.data_secure_tables() if keyring is not None else None
        return tables[0] if tables is not None else {}

    return GroupKeys(stamp, read)


def build_monitor(api: PluginAPI) -> tuple[MonitorService, ProjectLog]:
    """Start recording before the connection can open."""
    connection = api.connection
    keys = _group_keys(api)
    frames.secure_group_keys = keys.current
    frames.group_keys_version = lambda: keys.version
    # The connection makes the keys that are missing, and receives telegrams with them at once.
    connection.on_group_keys = keys.use
    service = MonitorService(connection)
    service.refresh_group_keys = keys.refresh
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

    def forget_values() -> None:
        # The next project would show them with its own data types.
        if not api.project.saving_as:
            service.forget_values()

    api.project.subscribe("closing", forget_values)
    # Not with the keys of a project that is no longer open.
    api.project.subscribe("closing", keys.forget)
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
