"""Build the editor services without loading panels."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from xknxeditor.app.cache import product_cache_dir
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.dpt_formats import shown_master_names
from xknxeditor.app.integrations import BuildIntegration, Integration
from xknxeditor.app.integrations.discovery import Registration
from xknxeditor.app.master_data import MasterDataInfo, MasterDataLoader, load_master
from xknxeditor.app.messages import S
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.base import API_VERSION, Logger, PluginAPI
from xknxeditor.app.plugins.base.api import CountedWork
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.keyring.service import KeyringService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.monitor.persistence import ProjectLog
from xknxeditor.app.plugins.monitor.service import MonitorService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.recover.service import RecoverService
from xknxeditor.app.runtime.wiring import (
    build_monitor,
    keep_failed_coupler_answers,
    use_health_senders,
    use_project_lookups,
)
from xknxeditor.app.settings import config_dir
from xknxeditor.prod import MasterData
from xknxeditor.proj import ProjectWriteError

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuntimeOptions:
    """Launcher settings that affect the editor services."""

    connect_unasked: bool = False
    integrations: tuple[BuildIntegration | Registration, ...] = ()


@dataclass
class RuntimeHooks:
    """Without a UI, feedback goes to the log and no dialogs or background tasks run."""

    wake: Callable[[], None] = lambda: None
    # Called for work queued for the main thread (``wake`` without it), not for progress.
    wake_for_request: Callable[[], None] | None = None
    notify: Callable[[str], None] | None = None
    warn: Callable[[str], None] | None = None
    not_saved: Callable[[ProjectWriteError], None] | None = None
    run_background: Callable[[str, Callable[[], None]], None] | None = None
    run_counted: Callable[[str, CountedWork], None] | None = None
    run_short: Callable[[str, Callable[[], None]], None] | None = None
    after_background: Callable[[Callable[[], None]], None] | None = None
    after_open_edit: Callable[[Callable[[], None]], None] | None = None
    resume_open_edit: Callable[[], None] | None = None
    drop_open_edit: Callable[[], None] | None = None
    can_run_background: Callable[[], bool] | None = None
    master_reloaded: Callable[[MasterData, MasterDataInfo], None] | None = None
    request_project_password: (
        Callable[[str, Callable[[], None], Callable[[], None]], None] | None
    ) = None
    request_vd_password: Callable[[Callable[[], None]], None] | None = None


class FrameWork(NamedTuple):
    """The service calls in order, named so a skipped drawing callback cannot shift them."""

    begin: Callable[[], None]
    requests: Callable[[], None]
    master: Callable[[], None]
    integrations: Callable[[], None]
    project: Callable[[], None]
    connection: Callable[[], None]
    monitor: Callable[[], None]
    backups: Callable[[], None]
    operations: Callable[[], None]


@dataclass
class Runtime:
    """Editor services and their shared plugin API, independent of the panels."""

    api: PluginAPI
    executor: MainThreadExecutor
    operations: OperationsService
    project: ProjectService
    connection: ConnectionService
    connection_session: ConnectionSession
    log: LogService
    keyring: KeyringService
    health: HealthService
    recover: RecoverService
    monitor: MonitorService
    monitor_log: ProjectLog
    integrations: tuple[Integration, ...]
    backups: BackupService
    registrations: tuple[Registration, ...] = ()
    stop_clients: Callable[[], None] = lambda: None
    master_info: MasterDataInfo | None = None
    master_loader: MasterDataLoader | None = None

    def tick(self) -> None:
        """Run one complete round of service work on the main thread."""
        for run in self.frame_work():
            run()

    def frame_work(self) -> FrameWork:
        """Give the app the same steps to run between its drawing callbacks."""
        return FrameWork(
            self.project.release_unused_dynamic_ui,
            self.executor.drain,
            self._poll_master,
            self._poll_integrations,
            self._apply_project_results,
            self.connection_session.tick,
            self._follow_monitor,
            self.backups.tick,
            self._advance_operations,
        )

    def _poll_master(self) -> None:
        if self.master_loader is not None:
            self.master_loader.poll()

    def _poll_integrations(self) -> None:
        for integration in self.integrations:
            integration.poll()

    def _follow_monitor(self) -> None:
        self.monitor.refresh_group_keys()
        self.monitor_log.autosave_tick()

    def _apply_project_results(self) -> None:
        self.project.take_rechecked_devices()
        self.project.take_calculated_values()
        self.project.take_product_data()
        self.project.load_applications_ahead()

    def _advance_operations(self) -> None:
        # A recovery can finish behind another tab. Apply its results and release the
        # bus before the programming queue tries to start the next operation.
        self.recover.match_changed_catalog()
        self.recover.poll()
        self.operations.tick()
        self.api.catalog.tend()

    def close(self) -> None:
        """Stop clients before shutting down the services they use."""
        self.stop_clients()
        self.connection_session.shutdown()
        self.api.catalog.stop_filling()
        self.monitor_log.close()
        self.project.close()


def build_runtime(
    catalog_path: Path,
    hooks: RuntimeHooks,
    *,
    options: RuntimeOptions = RuntimeOptions(),
    master: MasterData | None = None,
) -> Runtime:
    """Supply master data to skip loading the user's master and device descriptions."""
    executor = MainThreadExecutor(
        wake=hooks.wake_for_request or hooks.wake, not_saved=hooks.not_saved
    )
    catalog = CatalogService(catalog_path, parse_cache_dir=product_cache_dir())
    project = ProjectService(catalog)
    project.wake_ui = hooks.wake
    connection = ConnectionService(wake=hooks.wake)
    log = LogService()
    logger = Logger(log, "app")
    project.set_logger(Logger(log, "project"))
    connection.set_logger(Logger(log, "connection"))
    project.type_names = lambda: shown_master_names(connection.master)
    keyring = KeyringService()
    keyring.set_logger(Logger(log, "keyring"))
    use_project_lookups(connection, project, keyring)
    warn = hooks.warn or logger.warning
    api = PluginAPI(
        api_version=API_VERSION,
        project=project,
        catalog=catalog,
        connection=connection,
        log=log,
        notify=hooks.notify or logger.info,
        warn=warn,
        not_saved=hooks.not_saved,
        main_thread=executor,
        run_background=hooks.run_background,
        run_counted=hooks.run_counted,
        run_short=hooks.run_short,
        after_background=hooks.after_background,
        after_open_edit=hooks.after_open_edit,
        resume_open_edit=hooks.resume_open_edit,
        drop_open_edit=hooks.drop_open_edit,
        can_run_background=hooks.can_run_background,
        request_project_password=hooks.request_project_password,
        request_vd_password=hooks.request_vd_password,
    )

    def tell(text: str) -> None:
        # Refusals and failures of the bus come from other threads too.
        executor.submit(lambda: api.tell_refused(text))

    connection.tell = tell
    api.operations = OperationsService(api)
    keep_failed_coupler_answers(connection, api.operations.program_queue)
    recover = RecoverService(api)
    recover.set_logger(Logger(log, "recover"))
    backups = BackupService(project, catalog.io_lock, Logger(log, "backups"))
    monitor, monitor_log = build_monitor(api)
    services: list[Integration] = []
    registrations: list[Registration] = []
    for item in options.integrations:
        if not isinstance(item, Registration):
            services.append(item(api, monitor))
            continue
        send, available = monitor.send_elsewhere, monitor.elsewhere_available
        try:
            with project.adding_listeners():
                service = item.build(api, monitor)
                if not isinstance(service, Integration) or service.name != item.name:  # pyright: ignore[reportUnnecessaryIsInstance]
                    raise ValueError("expected an Integration with the registered name")
        except (Exception, SystemExit):
            monitor.send_elsewhere, monitor.elsewhere_available = send, available
            _LOG.warning("Cannot start integration %s", item.name, exc_info=True)
            warn(S.INTEGRATION_UNAVAILABLE.format(name=item.name))
            continue
        services.append(service)
        registrations.append(item)
    integrations = tuple(services)
    project.integrations = integrations
    health = HealthService(project)
    use_health_senders(health, monitor, integrations)
    session = ConnectionSession(api, connect_unasked=options.connect_unasked)
    session.bind_service()
    runtime = Runtime(
        api=api,
        executor=executor,
        operations=api.operations,
        project=project,
        connection=connection,
        connection_session=session,
        log=log,
        keyring=keyring,
        recover=recover,
        health=health,
        backups=backups,
        monitor=monitor,
        monitor_log=monitor_log,
        integrations=integrations,
        registrations=tuple(registrations),
    )
    if master is not None:
        connection.master = master
        return runtime

    def loaded(data: MasterData, info: MasterDataInfo) -> None:
        connection.master = data
        runtime.master_info = info
        if hooks.master_reloaded is not None:
            hooks.master_reloaded(data, info)
        else:
            hooks.wake()

    try:
        connection.master, runtime.master_info = load_master()
    except Exception as exc:
        logger.warning(
            "KNX master data could not be loaded; until it is, some devices cannot be "
            "programmed and data point types have no names",
            error=str(exc) or type(exc).__name__,
        )
        runtime.master_loader = MasterDataLoader(loaded, logger)
        connection.load_master = runtime.master_loader.load
    else:
        hooks.wake()

    from xknxeditor.app.programming_abb_ibus import restore_descriptions

    restore_descriptions(config_dir())
    return runtime
