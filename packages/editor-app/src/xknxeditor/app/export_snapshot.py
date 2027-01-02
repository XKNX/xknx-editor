"""Copy the project for an export at the click, and evaluate the copy on the export's worker."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, cast

from sqlalchemy.orm import Session

from xknxeditor.app import __version__, settings
from xknxeditor.app.messages import S
from xknxeditor.app.plugins.backups.store import BackupError
from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    catalog_export_sources,
    collect_manufacturer_bundle,
)
from xknxeditor.proj import (
    ExportCancelled,
    ExportInputs,
    InvalidProjectPassword,
    ProjectPasswordRequired,
    export_knxproj,
)
from xknxeditor.proj.core.compact import device_products
from xknxeditor.proj.core.damaged_files import imported_members
from xknxeditor.proj.core.knxproj_export import heal_extra_files
from xknxeditor.proj.core.manufacturer_xml import (
    combine_product_members,
    merge_members,
)
from xknxeditor.proj.core.packed_members import PackedMembers
from xknxeditor.proj.core.product_data import stored_members
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.core.project_store import StoreFormat
from xknxeditor.proj.core.project_store_serialize import (
    next_free_pid,
    write_project_store,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Installation, Project

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from threading import Event

    from xknxeditor.app.concurrency import MainThreadExecutor
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.project.project_model import (
        EvaluatedExport,
        ProjectModelSnapshot,
    )
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj import ExportResult
    from xknxeditor.proj.core.knxproj_export import CertificateSigner
    from xknxeditor.proj.core.manufacturer_xml import DeviceProduct
    from xknxeditor.proj.core.project_store_serialize import StoreStreams


DELETED_MEANWHILE = "a product of the project was deleted from the catalog meanwhile"


class OtherProjectOpen(Exception):
    """The project an export was asked for is not open any more."""


class CapturedSources:
    """Where the catalog had the product data of each hardware program, and of each product with
    its program, when the project was copied, None for one it does not have. An export asks this in place of the catalog, which
    also answers None while another task holds the shared lock."""

    def __init__(
        self,
        sources: Mapping[str, tuple[str, str] | None],
        products: Mapping[tuple[str, str], tuple[str, str] | None],
    ) -> None:
        self._sources = sources
        self._products = products
        found = [*sources.values(), *products.values()]
        self._files = {s[0] for s in found if s and os.path.exists(s[0])}

    def get_program_source(self, program_id: str) -> tuple[str, str] | None:
        """As :meth:`CatalogService.get_program_source`; a program that was not looked up is an
        error, not one the catalog does not have."""
        return self._sources[program_id]

    def get_product_source(
        self, product_id: str, program_id: str
    ) -> tuple[str, str] | None:
        """As :meth:`CatalogService.get_product_source`, see :meth:`get_program_source`."""
        return self._products[product_id, program_id]

    def check(self) -> None:
        """Raise :class:`ValueError` when a product file is gone that was there when the project
        was copied: what was read of the files may lack it."""
        if not all(map(os.path.exists, self._files)):
            raise ValueError(DELETED_MEANWHILE)

    def catalog_sources(
        self,
        devices: list[DeviceProduct],
        missing: list[DeviceProduct] | None,
        *,
        log: Logger | None = None,
        on_collected: Callable[[], None] | None = None,
    ) -> tuple[Mapping[str, bytes], bytes | None, bool]:
        """The product data of the catalog for ``export_knxproj``, as the catalog was when the
        project was copied (see :func:`catalog_export_sources`)."""
        found = catalog_export_sources(
            devices,
            missing,
            catalog=cast("CatalogService", self),
            log=log,
            on_collected=on_collected,
        )
        self.check()
        return found


@dataclass
class ExportSnapshot:
    source: Path
    program_refs: set[str]
    products: CapturedSources = field(repr=False)
    password: str | None = field(repr=False)
    directory: tempfile.TemporaryDirectory[str] = field(repr=False)
    model: ProjectModelSnapshot = field(repr=False)
    project: ProjectService = field(repr=False)
    session: int

    # The devices the open project could not load either.
    unloaded: frozenset[int] = frozenset()
    # The couplers with an outdated filter table, as the open project tells them: the copy is
    # opened anew.
    outdated_couplers: frozenset[int] = frozenset()
    evaluated: EvaluatedExport | None = field(default=None, init=False, repr=False)
    _devices_left_out: bool = field(default=False, init=False, repr=False)

    def leave_out(self, folders: Collection[str]) -> list[tuple[int, str]]:
        """Take the devices of the manufacturer ``folders`` out of the copy, with their product
        data; the open project keeps them. To be called before :meth:`evaluate`. Gives (node_id,
        label) of the devices (see :func:`leave_out_manufacturers`)."""
        from xknxeditor.app.plugins.project.schema_products import (
            leave_out_manufacturers,
        )

        left_out = leave_out_manufacturers(self.source, folders)
        self._devices_left_out = self._devices_left_out or bool(left_out)
        return left_out

    def evaluate(
        self, cancel: Event, report: Callable[[float | None, str], None]
    ) -> ExportInputs:
        """Evaluate the devices of the copy, on the export's worker. Raises
        :class:`ExportCancelled` once ``cancel`` is set."""

        def progress(done: int, total: int) -> None:
            if total and not cancel.is_set():
                text = S.PROGRESS_DEVICES.format(done=done, total=total)
                report(done / total, text)

        try:
            evaluated = self.model.evaluate_export(cancel, progress)
        except Exception as exc:
            # The build of the copy stops with exceptions of its own.
            if cancel.is_set():
                raise ExportCancelled from exc
            raise
        if evaluated.unloaded - self.unloaded:
            # The copy reads the catalog later than the open project did.
            raise ValueError(DELETED_MEANWHILE)
        self.evaluated = evaluated
        if self._devices_left_out:
            # The filter tables are those without these devices, which only the copy knows.
            return evaluated.inputs
        return replace(evaluated.inputs, outdated_couplers=self.outdated_couplers)

    def write_knxproj(
        self,
        dest: Path,
        inputs: ExportInputs,
        *,
        schema: str,
        certificate_signer: CertificateSigner | None = None,
        remove_unused_products: bool = False,
        cancel: Event | None = None,
        on_collected: Callable[[], None] | None = None,
        log: Logger | None = None,
    ) -> ExportResult:
        """Write the copy to the ``.knxproj`` file ``dest``, with the ``inputs`` that
        :meth:`evaluate` gave (see :func:`export_knxproj`). ``on_collected`` is called once the
        product data is read and the file itself is next. Raises :class:`ExportCancelled` once
        ``cancel`` is set."""
        from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export

        return export_knxproj(
            self.source,
            dest,
            schema=schema,
            password=self.password,
            catalog_sources=partial(
                self.products.catalog_sources, log=log, on_collected=on_collected
            ),
            # The current signed master, cached with the app's master data for exports without a
            # download.
            fetch_master=True,
            master_cache_dir=settings.config_dir(),
            certificate_signer=certificate_signer,
            remove_unused_products=remove_unused_products,
            cancelled=cancel.is_set if cancel is not None else None,
            module_arguments=inputs.module_arguments,
            group_object_trees=inputs.group_object_trees,
            outdated_couplers=inputs.outdated_couplers,
            binary_data_transform=binary_data_for_export,
            editor_version=__version__,
        )

    def write_to_store(
        self,
        store: Path,
        inputs: ExportInputs,
        *,
        installer_guid: str,
        store_format: StoreFormat,
        copy_suffix: str | None = None,
        log: Logger,
    ) -> StoreStreams:
        """Write the copy as a ``P-XXXX`` folder into the project store ``store`` of the ETS with
        ``installer_guid``, with the ``inputs`` that :meth:`evaluate` gave (see
        :func:`write_project_store`). It takes the place of the folder with the project's id. With
        ``copy_suffix`` it gets a free id instead, and the suffix in its name, so that the user
        can tell it from the original in ETS. Raises :class:`MissingStoreReferences` when product
        data is missing."""
        from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export

        catalog_members = self._catalog_members(log)
        self.products.check()
        engine = make_engine(url_for(self.source))
        try:
            with Session(engine, autoflush=False) as session:
                project = session.query(Project).first()
                if project is None:
                    raise ValueError("the copy is not a project (no project row)")
                reveal = self._cipher(project).reveal if project.password_salt else None
                installation = (
                    session.query(Installation).order_by(Installation.index).first()
                )
                members = _store_members(session, project, catalog_members)
                schema = "20" if store_format is StoreFormat.ETS5 else "23"
                heal_extra_files(members, schema, lambda: None)
                if copy_suffix is None:
                    pid, name = project.id, None
                else:
                    pid, name = next_free_pid(store), f"{project.name} ({copy_suffix})"
                return write_project_store(
                    store / pid,
                    project,
                    installation,
                    installer_guid,
                    pid=pid,
                    project_name=name,
                    product_members=members,
                    overwrite=copy_suffix is None,
                    reveal=reveal,
                    store_format=store_format,
                    module_arguments=inputs.module_arguments,
                    group_object_trees=inputs.group_object_trees,
                    binary_data_transform=binary_data_for_export,
                    require_references=True,
                )
        finally:
            engine.dispose()

    def _catalog_members(self, log: Logger) -> PackedMembers:
        """The files of the manufacturers that the catalog has for the project's devices. None
        when they cannot be read: the project may have all it needs itself."""
        try:
            bundle = collect_manufacturer_bundle(self.program_refs, self.catalog)
            return _in_manufacturer_folders(bundle.extra_files)
        except Exception as e:
            log.warning("manufacturer bundle failed", error=f"{type(e).__name__}: {e}")
            return PackedMembers()

    def _cipher(self, project: Project) -> ProjectCipher:
        """What decrypts the keys of the protected ``project``, with the password it was opened
        with."""
        if not self.password:
            raise ProjectPasswordRequired("the project is password-protected")
        cipher = ProjectCipher.derive(self.password, project.password_salt or "")
        if not cipher.verify(project.password_check or ""):
            raise InvalidProjectPassword("wrong project password")
        return cipher

    @property
    def catalog(self) -> CatalogService:
        """What the export reads of the catalog."""
        return cast("CatalogService", self.products)

    def finish(self, main_thread: MainThreadExecutor) -> None:
        """Remove the copy at the end of the export. The open project takes over what an
        evaluation of its own would have left in it, while it is still the one exported."""
        self.cleanup()
        if (evaluated := self.evaluated) is None:
            return

        def take_over(action: Callable[[ProjectService], None]) -> None:
            def run() -> None:
                if self.project.download_generation == self.session:
                    action(self.project)

            main_thread.submit(run)

        take_over(lambda p: p.store_model_export_cache(evaluated.export_cache))
        # One device a request: a frame does not wait for all of them.
        for node_id in evaluated.calculated:
            take_over(lambda p, node_id=node_id: p.calculate_first(node_id))

    def cleanup(self) -> None:
        self.directory.cleanup()


def _in_manufacturer_folders(members: PackedMembers) -> PackedMembers:
    """Only the files in the folder of a manufacturer, ``M-XXXX/…``."""
    return members.select(
        name for name in members if "/" in name and name.startswith("M-")
    )


def _store_members(
    session: Session, project: Project, catalog_members: PackedMembers
) -> PackedMembers:
    """The product data for the project store, put together as ``export_knxproj`` does: what was
    imported with the project wins, and the rows stored in it and the files of the catalog add
    what it lacks."""
    own = imported_members(project)
    sources = stored_members(session)
    if catalog_members:
        sources = merge_members(sources, catalog_members)
    if sources:
        own = combine_product_members(own, sources, device_products(session))
    return _in_manufacturer_folders(own)


def capture_export(
    project: ProjectService,
    catalog: CatalogService,
    session: int,
    *,
    scratch: Path | None = None,
) -> ExportSnapshot:
    """Copy the database, with what evaluating it needs and where ``catalog`` has its product
    data, under the shared project lock. It is the open project's, whatever is at the place of its
    file by now. ``session`` is the project session (``ProjectService.download_generation``) the
    export was asked for in: raises :class:`OtherProjectOpen` when it is over, and
    :class:`BackupError` when the project cannot be copied."""
    directory = tempfile.TemporaryDirectory(prefix="xknx_export_", dir=scratch)
    try:
        with catalog.io_lock:
            if project.download_generation != session:
                raise OtherProjectOpen
            refs = project.program_refs()
            sources = {ref: catalog.get_program_source(ref) for ref in refs}
            products = {
                key: catalog.get_product_source(*key) for key in project.product_refs()
            }
            database = Path(directory.name) / "project.xknx"
            try:
                project.copy_to(database)
            except (OSError, sqlite3.Error) as e:
                raise BackupError(str(e)) from e
            model = project.capture_model_snapshot(database, scratch=scratch)
            if model is None:
                raise ValueError("No project open")
            unloaded = frozenset(d.node_id for d in project.unloaded_devices)
            outdated_couplers = project.couplers_needing_download()
            password = project.project_password
        return ExportSnapshot(
            database,
            refs,
            CapturedSources(sources, products),
            password,
            directory,
            model,
            project,
            session,
            unloaded,
            outdated_couplers,
        )
    except BaseException:
        directory.cleanup()
        raise
