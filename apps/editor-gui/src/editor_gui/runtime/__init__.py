"""Build the editor services without loading panels."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from editor_gui.cache import product_cache_dir
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.master_data import MasterDataInfo, MasterDataLoader, load_master
from editor_gui.plugins.base import API_VERSION, Logger, PluginAPI
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.runtime.wiring import use_project_lookups
from editor_gui.settings import config_dir
from xknxeditor.prod import MasterData
from xknxeditor.proj import ProjectWriteError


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
    run_short: Callable[[str, Callable[[], None]], None] | None = None
    after_background: Callable[[Callable[[], None]], None] | None = None
    can_run_background: Callable[[], bool] | None = None
    master_reloaded: Callable[[MasterData, MasterDataInfo], None] | None = None
    request_project_password: (
        Callable[[str, Callable[[], None], Callable[[], None]], None] | None
    ) = None
    request_vd_password: Callable[[Callable[[], None]], None] | None = None


@dataclass
class Runtime:
    """Editor services and their shared plugin API, independent of the panels."""

    api: PluginAPI
    executor: MainThreadExecutor
    operations: OperationsService
    project: ProjectService
    connection: ConnectionService
    log: LogService
    master_info: MasterDataInfo | None = None
    master_loader: MasterDataLoader | None = None

    def close(self) -> None:
        """Close the current project, if any."""
        self.project.close()


def build_runtime(
    catalog_path: Path, hooks: RuntimeHooks, *, master: MasterData | None = None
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
    use_project_lookups(connection, project)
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
    runtime = Runtime(api, executor, api.operations, project, connection, log)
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
