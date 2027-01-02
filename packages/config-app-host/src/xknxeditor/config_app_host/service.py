"""Manage one approved app on a private export of the open project."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from xknxeditor.app import running_tasks
from xknxeditor.app.device_plugins import (
    ConfigurationApp,
    device_plugins,
)
from xknxeditor.app.export_snapshot import CapturedSources, capture_export
from xknxeditor.app.i18n import get_locale
from xknxeditor.app.integrations import Integration
from xknxeditor.app.languages import culture
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.service_mixins.config_app import (
    ConfigRefusal,
    Stamp,
    VerifiedEdit,
    preview_config_app_result,
)
from xknxeditor.app.settings import config_dir, load_settings, save_settings
from xknxeditor.proj import ExportInputs, export_knxproj
from xknxeditor.proj.core.knxproj_export import ExportResult

from . import messages, run
from .archive import SecretInProject, read_archive
from .binary import binary
from .cache import Cache, Entry
from .stream import Stage

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.project.service import ProjectService


@dataclass(frozen=True)
class Package:
    app: ConfigurationApp
    source: str | None
    sha256: str
    approved: bool

    def info(self) -> dict[str, Any]:
        return dict(
            app_id=self.app.app_id,
            name=self.app.name,
            manufacturer=self.app.manufacturer,
            version=self.app.version,
            filename=self.app.filename,
            source=self.source or "project",
            sha256=self.sha256,
            approved=self.approved,
        )


@dataclass
class Session:
    node: int
    application: str
    package: Package
    stamp: Stamp
    language: str
    labels: dict[str, str]
    run_id: str = field(default_factory=lambda: uuid4().hex)
    cancel: Event = field(default_factory=Event)
    status: str = "exporting"
    changes: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    outside: list[str] = field(default_factory=list[str])
    blocks: list[str] = field(default_factory=list[str])
    verified: VerifiedEdit | None = None
    # What went wrong, for the user and the log.
    error: str | None = None

    control: run.Control = field(default_factory=run.Control)
    lock: Lock = field(default_factory=Lock)

    def update(
        self,
        status: str,
        block: str | None = None,
        verified: VerifiedEdit | None = None,
        error: str | None = None,
    ) -> None:
        with self.lock:
            self.status = status
            self.verified = verified
            if block:
                self.blocks = [*self.blocks, block]
            if error:
                self.error = error

    @property
    def running(self) -> bool:
        return self.status in {"exporting", "starting", "open", "checking"}

    @property
    def context(self) -> dict[str, object]:
        app = self.package.app
        return dict(
            app=app.app_id,
            version=app.version,
            sha256=self.package.sha256[:12],
            node=self.node,
            run=self.run_id[:8],
        )


def _export(
    products: CapturedSources,
    source: Path,
    path: Path,
    inputs: ExportInputs,
    node: int,
    cancel: Event,
) -> ExportResult:
    return export_knxproj(
        source,
        path,
        config_device_id=node,
        schema="23",
        catalog_sources=products.catalog_sources,
        fetch_master=False,
        master_cache_dir=config_dir(),
        cancelled=cancel.is_set,
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
        outdated_couplers=inputs.outdated_couplers,
        binary_data_transform=binary_data_for_export,
    )


class ConfigAppService(Integration):
    name = "config_app_host"
    label = "ETSApp"

    def __init__(self, api: PluginAPI) -> None:
        self.api = api
        self.path = binary()
        self.browser = False
        self.root = config_dir() / self.name
        run.cleanup(self.root)
        settings = load_settings(self.name)
        self.cache = Cache(self.root / "apps")
        self._approved: set[str] = set(settings.get("approved", []))
        self.current: Session | None = None
        self._busy = Lock()
        api.project.subscribe("closing", self.close)
        api.project.subscribe("opened", self._opened)
        if self.root.is_dir():

            def load() -> None:
                self.cache.load()
                api.project.wake_ui()

            running_tasks.start(messages.title(), load, name="app-index", asks=False)
        if api.project.is_open:
            self._opened()

    def _opened(self) -> None:
        packages = self.api.project.configuration_packages()
        if not packages:
            return

        def remember() -> None:
            try:
                for app in packages:
                    if app.app_id and app.sha256 not in self.cache.entries:
                        self.cache.store(app)
            except OSError:
                logger.exception("Could not cache a project app")
                if self.api.warn:
                    self.api.warn(messages.cache_error())
            finally:
                self.api.project.wake_ui()

        running_tasks.start(messages.title(), remember, name="cache-apps")

    def close(self) -> None:
        if self.current:
            self.current.cancel.set()
            self.current = None

    def eligible(self, device: Device) -> bool:
        if not self.path or not device.app:
            return False
        if self.current and self.current.node == device.node_id:
            return True
        return (
            self.assigned(device) is not None
            or device_plugins(device).any
            or self.api.project.manufacturer_tool(device).tab is not None
        )

    def cached(self, entry: Entry) -> Package:
        return Package(entry.app, "cache", entry.sha256, entry.sha256 in self._approved)

    def assigned(self, device: Device) -> Package | None:
        if not device.app or not self.path:
            return None
        application = device.app.id
        cached = self.cache.entries
        embedded = [
            Entry(
                app,
                app.sha256,
                cached[app.sha256].added if app.sha256 in cached else index,
            )
            for index, app in enumerate(
                self.api.project.configuration_packages(application)
            )
            if app.app_id
        ]
        if embedded:
            best = max(embedded, key=lambda e: e.order)
            return Package(best.app, None, best.sha256, best.sha256 in self._approved)
        found = max(
            (e for e in cached.values() if e.app.applies_to(application)),
            key=lambda e: e.order,
            default=None,
        )
        return self.cached(found) if found else None

    def approve(self, package: Package) -> None:
        approved = self._approved | {package.sha256}
        if not save_settings(self.name, dict(approved=sorted(approved))):
            raise ValueError("Settings unavailable")
        self._approved = approved

    def start(self, device: Device, sha256: str, *, controlled: bool = False) -> str:
        if self.current is not None:
            raise ValueError("Discard the previous run first")
        package = self.assigned(device)
        if not package or package.sha256 != sha256:
            raise ValueError("Assigned package changed")
        if not device.app or not self.path:
            raise ValueError("Package unavailable")
        if not package.approved:
            raise ValueError("Approve this package in the editor first")
        session = Session(
            device.node_id,
            device.app.id,
            package,
            self.api.project.config_app_stamp(),
            culture(get_locale()),
            messages.labels(),
            control=run.Control(
                controlled,
                Stage(self.api.project.wake_ui) if self.browser else None,
            ),
        )
        if not self._busy.acquire(blocking=False):
            raise ValueError("Previous app is closing")
        self.current = session
        try:
            running_tasks.start(
                messages.title(),
                lambda: self._work(session),
                name=self.name,
                cancel=session.cancel.set,
            )
        except Exception:
            self._busy.release()
            self.current = None
            raise
        return session.run_id

    def _work(self, session: Session) -> None:
        project = self.api.project
        logger.info(
            "Opening the app %s", session.package.app.name, extra=session.context
        )
        try:
            package = session.package
            if session.cancel.is_set():
                return
            if package.source is None and package.sha256 not in self.cache.entries:
                self.cache.store(package.app)
            data = self.cache.verified(package.sha256)
            with run.run_dir(self.root) as folder:
                self._process(session, Path(folder), data)
        except SecretInProject:
            logger.warning(
                "The app's result contains protected data", extra=session.context
            )
            session.update("blocked", "SecretInProject")
        except ConfigRefusal as error:
            logger.warning(
                "The app's run was refused: %s", error, extra=session.context
            )
            session.update("blocked", str(error))
        except Exception as error:
            logger.exception("The app failed", extra=session.context)
            detail = (
                str(error)
                if isinstance(error, run.HostError | TimeoutError)
                else f"{type(error).__name__}: {error}"
            )
            with session.lock:
                checking = session.status == "checking"
            if checking:
                session.update("blocked", "Verification", error=detail)
            else:
                session.update("error", error=detail)
        finally:
            if session.cancel.is_set():
                session.update("canceled")
            logger.info(
                "The app's run ended: %s", session.status, extra=session.context
            )
            # Nothing to review: the tab returns to its start; an agent still reads the status.
            if (
                session.status in ("canceled", "unchanged")
                and not session.control.controlled
                and self.current is session
            ):
                self.current = None
                if session.status == "unchanged" and self.api.notify:
                    self.api.notify(messages.no_changes())
            self._busy.release()
            project.wake_ui()

    def _process(self, session: Session, folder: Path, data: bytes) -> None:
        from . import delta

        assert self.path
        project = self.api.project
        cancel = session.cancel
        package = session.package
        with project.io_lock:
            if session.cancel.is_set() or session.stamp != project.config_app_stamp():
                raise ConfigRefusal("project_revision")
            device = project.find_device_by_node_id(session.node)
            assigned = self.assigned(device) if device else None
            if (
                not assigned
                or assigned.sha256 != package.sha256
                or not assigned.approved
            ):
                raise ConfigRefusal("project_revision")
            prepared = capture_export(
                project, self.api.catalog, project.download_generation, scratch=folder
            )
        products = prepared.products
        started = time.monotonic()
        try:
            inputs = prepared.evaluate(cancel, lambda _progress, _text: None)
            path = folder / "in.knxproj"
            node = session.node
            result = _export(products, prepared.source, path, inputs, node, cancel)
            logger.info(
                "Exported the project for the app",
                extra=dict(
                    session.context,
                    seconds=round(time.monotonic() - started, 1),
                    size=path.stat().st_size,
                ),
            )
            if (
                node in prepared.unloaded
                or result.missing_products
                or result.missing_references
            ):
                logger.warning(
                    "Product data for the app is missing",
                    extra=dict(
                        session.context,
                        unloaded=node in prepared.unloaded,
                        products=[str(m) for m in result.missing_products[:20]],
                        references=result.missing_references[:20],
                    ),
                )
                session.update("blocked", "ProductRefId")
                return
            device_id = result.device_ids[node]
            baseline = read_archive(path)
            if (
                f"{session.application.split('_')[0]}/{session.application}.xml"
                not in baseline.files
            ):
                logger.warning(
                    "The export has no application program for the app",
                    extra=dict(session.context, application=session.application),
                )
                session.update("blocked", "ApplicationProgram")
                return

        finally:
            if self.api.main_thread is not None:
                prepared.finish(self.api.main_thread)
            else:
                prepared.cleanup()
        del prepared, inputs

        def opened() -> None:
            session.update("open")
            project.wake_ui()

        session.update("starting")
        project.wake_ui()
        status, after = run.execute(
            self.path,
            folder,
            session.run_id,
            device_id,
            package.app.app_id,
            data,
            session.language,
            session.labels,
            cancel,
            opened,
            session.control,
        )
        if after is None:
            session.update(status)
            return
        session.update("checking")
        project.wake_ui()
        report = delta.compare(
            baseline,
            after,
            device_id,
            result.group_address_ids,
            node,
            session.application,
        )
        with session.lock:
            session.changes, session.outside, session.blocks = (
                report.changes,
                report.outside,
                report.blocks,
            )
        logger.info(
            "Compared the app's result",
            extra=dict(
                session.context,
                changes={
                    kind: len(entries) for kind, entries in report.changes.items()
                },
                outside=len(report.outside),
                blocks=report.blocks,
            ),
        )
        if report.blocks or not report.changes:
            session.update("blocked" if report.blocks else "unchanged")
            return
        with project.io_lock:
            if session.stamp != project.config_app_stamp() or cancel.is_set():
                raise ConfigRefusal("project_revision")
            preview = project.capture_edit_preview(scratch=folder)
        if preview is None:
            raise ValueError("Preview unavailable")

        def verify(copy: ProjectService) -> None:
            if copy.working_path is None:
                raise ValueError("Preview unavailable")
            output = folder / "preview.knxproj"
            exported = _export(
                products, copy.working_path, output, copy.export_inputs(), node, cancel
            )
            delta.verify(
                read_archive(output),
                exported.device_ids[node],
                exported.group_address_ids,
                report.expected,
            )

        verified = preview_config_app_result(
            *preview, cancel, report.edit, session.stamp, verify
        )
        logger.info("Verified the app's changes", extra=session.context)
        session.update("review", verified=verified)

    def _session(self, run_id: str) -> Session:
        if not self.current or self.current.run_id != run_id:
            raise ValueError("Unknown run")
        return self.current

    def panel(self, run_id: str) -> run.Control:
        session = self._session(run_id)
        with session.lock:
            if (
                session.status != "open"
                or session.cancel.is_set()
                or session.package.sha256 not in self._approved
            ):
                raise ValueError("An open, approved app is required")
            return session.control

    def status(self, run_id: str) -> dict[str, Any]:
        session = self._session(run_id)
        with session.lock:
            return self._snapshot(session)

    def _snapshot(self, session: Session) -> dict[str, Any]:
        run_id = session.run_id
        blocks = session.blocks.copy()
        if (
            session.status == "review"
            and session.stamp != self.api.project.config_app_stamp()
        ):
            blocks.append("project_revision")
        report = dict(
            run_id=run_id,
            node_id=session.node,
            sha256=session.package.sha256,
            status=session.status,
            error=session.error,
            running=session.running,
            changes=session.changes,
            outside=session.outside,
            not_applied=session.outside,
            blocks=blocks,
            can_apply=session.status == "review"
            and session.verified is not None
            and not blocks
            and not session.cancel.is_set(),
        )

        if report["can_apply"]:
            report["receipt"] = hashlib.sha256(
                json.dumps(report, sort_keys=True).encode()
            ).hexdigest()
        return report

    def apply(
        self, run_id: str, dry_run: bool = False, *, receipt: str | None = None
    ) -> dict[str, Any]:
        session = self._session(run_id)
        report = self.status(run_id)
        if not report["can_apply"] or session.verified is None:
            raise ValueError("No verified result")
        if not dry_run:
            if receipt is not None and receipt != report["receipt"]:
                raise ValueError("Read config_app_status before applying the changes")
            self.api.project.apply_config_app_result(session.verified)
            logger.info("Applied the app's changes", extra=session.context)
            self.current = None
        return dict(report, applied=not dry_run)

    def discard(self, run_id: str) -> None:
        session = self._session(run_id)
        logger.info("Discarding the app's run", extra=session.context)
        with session.lock:
            if session.running:
                session.cancel.set()
            else:
                self.current = None
