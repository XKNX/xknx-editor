"""Build the editor services without loading panels."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from editor_gui.browser_files import BrowserFiles
from editor_gui.cache import product_cache_dir
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.master_data import MasterDataInfo, MasterDataLoader, load_master
from editor_gui.plugins.backups.service import BackupService
from editor_gui.plugins.base import API_VERSION, Logger, PluginAPI
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.session import ConnectionSession
from editor_gui.plugins.health.service import HealthService
from editor_gui.plugins.home_assistant.service import HomeAssistantService
from editor_gui.plugins.keyring.service import KeyringService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.mcp import McpServerPlugin
from editor_gui.plugins.mcp.settings import McpSettings
from editor_gui.plugins.monitor.persistence import ProjectLog
from editor_gui.plugins.monitor.service import MonitorService
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.recover.service import RecoverService
from editor_gui.runtime.wiring import (
    build_home_assistant,
    build_monitor,
    use_health_senders,
    use_project_lookups,
)
from editor_gui.settings import config_dir
from editor_gui.settings_model import SettingsModel
from xknxeditor.prod import MasterData
from xknxeditor.proj import ProjectWriteError

if TYPE_CHECKING:
    from editor_gui.web.host_link import HostLink


@dataclass(frozen=True)
class RuntimeOptions:
    """Launcher settings that affect the editor services."""

    home_assistant: bool = False
    managed_mcp: tuple[str, int] | None = None


@dataclass
class RuntimeHooks:
    """Without a UI, feedback goes to the log and no dialogs or background tasks run."""

    host_link: Callable[[], "HostLink | None"] = lambda: None
    wake: Callable[[], None] = lambda: None
    # Called for work queued for the main thread (``wake`` without it), not for progress.
    wake_for_request: Callable[[], None] | None = None
    notify: Callable[[str], None] | None = None
    warn: Callable[[str], None] | None = None
    not_saved: Callable[[ProjectWriteError], None] | None = None
    run_background: Callable[[str, Callable[[], None]], None] | None = None
    run_short: Callable[[str, Callable[[], None]], None] | None = None
    after_background: Callable[[Callable[[], None]], None] | None = None
    can_run_background: Callable[[], bool] | None = None
    master_reloaded: Callable[[MasterData, MasterDataInfo], None] | None = None
    request_project_password: (
        Callable[[str, Callable[[], None], Callable[[], None]], None] | None
    ) = None
    request_vd_password: Callable[[Callable[[], None]], None] | None = None
    settings: SettingsModel | None = None
    browser_files: Callable[[], BrowserFiles | None] = lambda: None


class FrameWork(NamedTuple):
    """The service calls in order, named so a skipped drawing callback cannot shift them."""

    begin: Callable[[], None]
    requests: Callable[[], None]
    master: Callable[[], None]
    home_assistant: Callable[[], None]
    project: Callable[[], None]
    connection: Callable[[], None]
    monitor: Callable[[], None]
    backups: Callable[[], None]
    operations: Callable[[], None]


@dataclass
class Runtime:
    """Editor services and their shared plugin API, independent of the panels."""

    options: RuntimeOptions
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
    home_assistant: HomeAssistantService
    backups: BackupService
    mcp: McpServerPlugin
    mcp_settings: McpSettings
    master_info: MasterDataInfo | None = None
    master_loader: MasterDataLoader | None = None

    def start_mcp(self) -> None:
        """Bind the server using the current settings."""
        config = self.mcp_settings
        self.mcp.start(config.host, int(config.port or "8765"), config.token)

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
            self._poll_home_assistant,
            self._apply_project_results,
            self.connection_session.tick,
            self.monitor_log.autosave_tick,
            self.backups.tick,
            self._advance_operations,
        )

    def _poll_master(self) -> None:
        if self.master_loader is not None:
            self.master_loader.poll()

    def _poll_home_assistant(self) -> None:
        if self.options.home_assistant:
            self.home_assistant.poll()

    def _apply_project_results(self) -> None:
        self.project.take_rechecked_devices()
        self.project.take_calculated_values()
        self.project.take_product_data()
        self.project.load_applications_ahead()

    def _advance_operations(self) -> None:
        # A recovery can finish behind another tab. Apply its results and release the
        # bus before the programming queue tries to start the next operation.
        self.recover.poll()
        self.operations.tick()
        self.api.catalog.tend()

    def close(self) -> None:
        """Stop MCP before shutting down the services its tools use."""
        self.mcp.stop()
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
    connection = ConnectionService(wake=hooks.wake)
    log = LogService()
    logger = Logger(log, "app")
    project.set_logger(Logger(log, "project"))
    connection.set_logger(Logger(log, "connection"))
    keyring = KeyringService()
    keyring.set_logger(Logger(log, "keyring"))
    use_project_lookups(connection, project, keyring)
    api = PluginAPI(
        api_version=API_VERSION,
        project=project,
        catalog=catalog,
        connection=connection,
        log=log,
        notify=hooks.notify or logger.info,
        warn=hooks.warn or logger.warning,
        not_saved=hooks.not_saved,
        main_thread=executor,
        run_background=hooks.run_background,
        run_short=hooks.run_short,
        after_background=hooks.after_background,
        can_run_background=hooks.can_run_background,
        request_project_password=hooks.request_project_password,
        request_vd_password=hooks.request_vd_password,
    )

    def tell(text: str) -> None:
        # Refusals and failures of the bus come from other threads too.
        executor.submit(lambda: api.tell_refused(text))

    connection.tell = tell
    api.operations = OperationsService(api)
    recover = RecoverService(api)
    recover.set_logger(Logger(log, "recover"))
    backups = BackupService(project, catalog.io_lock, Logger(log, "backups"))
    monitor, monitor_log = build_monitor(api)
    home_assistant = build_home_assistant(
        api, hooks.host_link, monitor, enabled=options.home_assistant
    )
    health = HealthService(project)
    use_health_senders(health, monitor, home_assistant)
    session = ConnectionSession(api, home_assistant=options.home_assistant)
    session.bind_service()
    mcp_settings = McpSettings(managed_endpoint=options.managed_mcp)
    mcp = McpServerPlugin(
        api,
        executor.run,
        session.controller,
        monitor,
        keyring,
        backups=backups,
        settings=hooks.settings,
        browser_files=hooks.browser_files,
        recover=recover,
        home_assistant=home_assistant,
        tool_discovery=lambda: mcp_settings.discovery,
    )
    runtime = Runtime(
        mcp=mcp,
        mcp_settings=mcp_settings,
        options=options,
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
        home_assistant=home_assistant,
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

    from editor_gui.programming_abb_ibus import restore_descriptions

    restore_descriptions(config_dir())
    return runtime
