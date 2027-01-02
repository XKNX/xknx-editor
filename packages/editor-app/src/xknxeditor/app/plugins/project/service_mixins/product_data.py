import threading
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Mapping,
)
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import (
    io_guarded,
)
from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.device_snapshot import (
    snapshot_key,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.prod import Application
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.proj import (
    ProjectWriteError,
)
from xknxeditor.proj.core.export_inputs import (
    ExportDevice,
    ExportInputCache,
    ExportInputs,
    ModuleArguments,
    evaluate_export_inputs,
    export_input_key,
)
from xknxeditor.proj.core.export_inputs import (
    group_object_trees as evaluate_group_object_trees,
)
from xknxeditor.proj.core.export_inputs import (
    module_arguments as evaluate_module_arguments,
)
from xknxeditor.proj.core.import_notes import UNREADABLE_PRODUCTS, ImportLoss
from xknxeditor.proj.core.manufacturer_xml import DeviceProduct as ProductRefs
from xknxeditor.proj.core.product_data import Row, missing_programs, product_rows

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.knxproj_manufacturer import ProductSource
    from xknxeditor.catalog import ProductDeletion
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.proj.core.compact import CompactResult
    from xknxeditor.proj.core.product_prune import ProductPruneReport, ProgressCallback

__all__ = ["BuildCancelled", "ProductDataMixin", "_ProductJob", "_device_source_key"]


class BuildCancelled(Exception):
    """A device build stopped on request (see ``ProjectService.build_cancelled``)."""


_COLUMN_KEYS: dict[type[Any], tuple[str, ...]] = {}


def _row_values(obj: Any) -> tuple[Any, ...]:
    row_type = cast(type[Any], type(obj))
    keys = _COLUMN_KEYS.get(row_type)
    if keys is None:
        keys = tuple(column.key for column in obj.__table__.columns)
        _COLUMN_KEYS[row_type] = keys
    # The loaded values directly (far cheaper than the mapped attributes), the attributes for
    # a row whose values are not loaded.
    values = obj.__dict__
    try:
        return tuple(values[key] for key in keys)
    except KeyError:
        return tuple(getattr(obj, key) for key in keys)


def _device_source_key(row: Any) -> tuple[Any, ...]:
    """Everything a device is built from: its program, parameters, module instances, com objects."""
    return (
        row.hardware2program_ref_id,
        getattr(row, "application_program_ref_id", None),
        tuple(_row_values(p) for p in row.parameters),
        tuple(_row_values(mi) for mi in row.module_instances),
        tuple(_row_values(co) for co in row.com_objects),
        tuple((r.name, bytes(r.data or b"")) for r in getattr(row, "binary_data", ())),
    )


@dataclass(frozen=True)
class _ProductJob:
    """What the project's product data lacks, read under the shared lock for the background sync:
    the hardware programs that need product data with the devices that need it, the product files
    with the manufacturers needed from them, the products that are in a file of their own, and the
    programs the project has product data of already."""

    generation: int
    missing: dict[str, list[ProductRefs]]
    needed: dict[str, set[str]]
    products: "Collection[ProductSource]" = ()
    known: frozenset[str] = frozenset()


class _Stop(threading.Event):
    """Set when it is set itself or ``cancel`` is."""

    def __init__(self, cancel: threading.Event | None) -> None:
        super().__init__()
        self._cancel = cancel

    def is_set(self) -> bool:
        return super().is_set() or (self._cancel is not None and self._cancel.is_set())


class ProductDataMixin(Declared):
    @io_guarded(dict)
    def module_arguments(self) -> ModuleArguments:
        """The evaluated module arguments and instances for export."""
        return evaluate_module_arguments(self.devices)

    def group_object_trees(self) -> dict[int, str]:
        """The evaluated replacement group object trees for export."""
        return evaluate_group_object_trees(
            self._export_tree_rows(),
            self.find_device_by_node_id,
            self._retain_tree_evaluator,
        )

    def export_inputs(
        self, before_each: Callable[[Device], None] | None = None
    ) -> ExportInputs:
        """Compute the evaluated inputs for the archive or project model under the project guard.
        ``before_each`` is called with every device right before its evaluation: what else needs
        the device's application then finds it loaded."""
        with self._io_lock:
            if self._pid is None:
                return ExportInputs()
            pid = self._pid
            rows = {row.id: row for row in self._svc.devices(pid, with_contents=True)}
            language = self._catalog.product_languages()

            def cache_key(device: ExportDevice) -> str | None:
                # Only cache evaluation of committed values. A script or a calculation
                # anew can have live results that the next project open would not see.
                if (
                    not isinstance(device, Device)
                    or device.app is None
                    or device.edited_in_place
                    or device.native_objects is not None
                    or (row := rows.get(device.node_id)) is None
                    or (source := device.app.source) is None
                    or source.language != language
                ):
                    return None
                origin = f"{source.archive_hash}|{device.app.id}|{device.app.version}|{language}"
                return export_input_key(
                    snapshot_key(_device_source_key(row), origin),
                    row.group_object_tree,
                    self._code_page,
                )

            def readable(device: Device) -> Device | None:
                if self.build_cancelled is not None and self.build_cancelled():
                    raise BuildCancelled
                if before_each is not None:
                    before_each(device)
                # A button script owns its device's evaluator until it ends (see
                # Device.begin_script): the export evaluates the stored values instead.
                if not device.script_running:
                    return device
                row = rows.get(device.node_id)
                return None if row is None else self._committed_device(row)

            def anew(device: ExportDevice) -> bool:
                return isinstance(device, Device) and device.calculate_anew

            def settled(device: ExportDevice, anew: bool) -> bool:
                # Calculating the device anew would change nothing: its application has no
                # Assign, or the evaluation just was that calculation and changed nothing.
                if not isinstance(device, Device):
                    return False
                ui = device.dynamic_ui if device.evaluated else None
                if ui is not None and not ui.has_assigns:
                    return True
                with self._calculated_lock:
                    return (
                        anew
                        and device.node_id in self._calculated_anew
                        and device.node_id not in self._calculated_pending
                    )

            cache = ExportInputCache(
                self._svc.device_export_input_snapshots(pid),
                cache_key,
                anew=anew,
                settled=settled,
            )

            inputs = evaluate_export_inputs(
                lambda: [
                    (row.id, row.group_object_tree, list(row.com_objects))
                    for row in rows.values()
                ],
                lambda: self.devices,
                readable,
                self._retain_tree_evaluator,
                cache=cache,
            )
            try:
                self._svc.store_device_export_input_snapshots(pid, cache.updates())
            except Exception as exc:
                self._log.debug("export inputs not cached", error=str(exc))
            return replace(inputs, outdated_couplers=self.couplers_needing_download())

    @io_guarded(list)
    def missing_program_refs(self) -> list[str]:
        """Hardware-program refs of devices whose application is NOT in the local catalog.

        These are the devices dropped from the view with "application not found"; the refs can be
        fetched from the online catalog (they are a prefix of the online catalog item id).
        Guarded because it is polled every frame and also read from the fetch worker. Kept until
        the next revision: the catalog lookups change only with one (an import or a deleted
        product calls refresh_catalog_resolution / forget_deleted_product, which advance it)."""
        if self._pid is None:
            return []
        if self._missing_refs is not None and self._missing_refs[0] == self._version:
            return list(self._missing_refs[1])
        missing: list[str] = []
        for row in self._svc.devices(self._pid):
            ref = row.hardware2program_ref_id
            if (
                ref
                and ref not in missing
                and self._resolve_app(ref, row.application_program_ref_id) is None
                and not self._without_application(ref)
            ):
                missing.append(ref)
        self._missing_refs = (self._version, missing)
        return list(missing)

    def refresh_catalog_resolution(
        self,
        *,
        rebuild: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> bool:
        """Drop the cached catalog lookups and invalidate the device view — call after new .knxprod
        products were imported (so unresolved apps now resolve) or after a UI-language change (so
        device labels re-parse in the new language).

        With ``rebuild=True`` the device views are rebuilt *now*, while the lock is held — use this
        from a worker thread (behind the progress modal) so the slow re-parse doesn't freeze the UI
        thread on the next frame. Holds the shared lock across clear + rebuild so per-frame UI reads
        (which acquire it non-blocking and bail otherwise) never see a half-cleared cache or trigger
        the rebuild themselves. The lock is re-entrant, so the ``devices`` read below still works.

        ``cancelled`` is asked between devices; once it answers ``True`` the rebuild stops and the
        lookups are back as before, so the next device read reuses every device built before.
        Returns whether the rebuild was not cancelled."""
        with self._io_lock:
            kept_apps, kept_sources = dict(self._app_cache), dict(self._source_cache)
            self._app_cache.clear()
            self._source_cache.clear()
            with self._loading_lock:
                self._failed_loads.clear()
            self._handled_failures.clear()
            self._bump()
            if rebuild:
                self.build_cancelled = cancelled
                try:
                    # Rebuild under the held lock instead of lazily on the UI thread.
                    _ = self.devices
                except BuildCancelled:
                    self._app_cache.clear()
                    self._app_cache.update(kept_apps)
                    self._source_cache.clear()
                    self._source_cache.update(kept_sources)
                    # Snapshots of the devices built so far are of the abandoned rebuild.
                    self._new_snapshots.clear()
                    self._bump()
                    return False
                finally:
                    self.build_cancelled = None
            self._load_ahead_anew(kept_apps.values())
        return True

    def forget_deleted_product(
        self, deletion: "ProductDeletion", *, rebuild: bool = False
    ) -> None:
        """Drop the cached catalog lookups that went through the hardware programs or applications
        of a product deleted from the catalog, and invalidate the device view. Only devices built
        from a dropped lookup are rebuilt; ``rebuild`` as in :meth:`refresh_catalog_resolution`."""
        programs = set(deletion.removed_programs)
        apps = {a for a in deletion.program_applications.values() if a is not None}
        with self._io_lock:
            dropped: list[Application] = []
            for key, app in list(self._app_cache.items()):
                if key in programs or key in apps or app.id in apps:
                    dropped.append(self._app_cache.pop(key))
            for ref in programs:
                self._plugin_cache.pop(ref, None)
            self._source_cache.clear()
            self._bump()
            if rebuild:
                _ = self.devices
            self._load_ahead_anew(dropped)

    @io_guarded(frozenset[str])
    def product_data_in_use(self) -> frozenset[str]:
        """The ids of the hardware programs and application programs the devices of the open
        project use."""
        if self._pid is None:
            return frozenset()
        return frozenset(
            ref
            for row in self._svc.devices(self._pid)
            for ref in (row.hardware2program_ref_id, row.application_program_ref_id)
            if ref
        )

    @io_guarded(int)
    def count_devices_losing_product(self, deletion: "ProductDeletion") -> int:
        """How many devices of the open project could no longer be loaded once ``deletion`` is
        applied: they use a removed hardware program or application and nothing else resolves."""
        if self._pid is None:
            return 0
        programs = set(deletion.removed_programs)
        apps = set(deletion.removed_applications)
        count = 0
        for row in self._svc.devices(self._pid):
            program = row.hardware2program_ref_id
            app_ref = row.application_program_ref_id
            if program not in programs and app_ref not in apps:
                continue
            if (
                program is not None
                and program not in programs
                and self._catalog.get_program_application_id(program) is not None
            ):
                continue
            if (
                app_ref is not None
                and app_ref not in apps
                and self._catalog.has_application(app_ref)
            ):
                continue
            count += 1
        return count

    # --- compact project ---------------------------------------------------

    def analyse_compaction(
        self, progress: "ProgressCallback | None" = None
    ) -> "CompactResult | None":
        """What "Compact Project" would remove and the estimated file size (no changes)."""
        if self._pid is None:
            return None
        with self._io_lock:
            return self._svc.analyse_compaction(self._pid, progress)

    # --- product data in the project ------------------------------------

    @contextmanager
    def _parsing_products_ahead(
        self, source: Path, password: str | None, cancel: threading.Event | None
    ) -> Generator["Callable[[], ParsedMembers | None]"]:
        """While the block reads the project of the ``.knxproj`` ``source``, helper processes parse
        its application programs, which take longest. The block gets a function that waits for
        them (raising ``ImportCancelled`` once ``cancel`` is set) and returns what the catalog's
        import takes as ``parsed``, ``None`` when that has to parse them itself.

        Nothing is parsed before ``password`` has proved right. When the block ends early, the
        parsing stops, without being waited for; what it had parsed stays in the parse cache. From
        then on it tells no progress either: the listener may show something else by now."""
        stop = _Stop(cancel)
        telling = threading.Lock()
        parsed: list[ParsedMembers] = []

        def until_stopped[*Ts](
            report: Callable[[*Ts], None] | None,
        ) -> Callable[[*Ts], None] | None:
            if report is None:
                return None

            def tell(*args: *Ts) -> None:
                with telling:
                    if not stop.is_set():
                        report(*args)

            return tell

        progress = until_stopped(self.product_import_progress)
        parsed_share = until_stopped(self.product_import_share)

        def parse() -> None:
            from xknxeditor.proj.core.knxproj_import import is_readable

            try:
                if is_readable(source, password):
                    parsed.append(
                        self._catalog.parse_project_products(
                            source,
                            cancel=stop,
                            progress=progress,
                            parsed_share=parsed_share,
                        )
                    )
            except ImportCancelled:
                pass
            except Exception as e:
                # Not told to the user: the import parses them itself then, and tells what is
                # wrong with them.
                self._log.debug(
                    "could not parse the product data ahead",
                    error=f"{type(e).__name__}: {e}",
                )

        def wait() -> "ParsedMembers | None":
            while thread.is_alive():
                check_cancelled(cancel)
                thread.join(0.1)
            return parsed[0] if parsed else None

        thread = threading.Thread(target=parse, name="parse-ahead", daemon=True)
        thread.start()
        try:
            yield wait
        finally:
            with telling:
                stop.set()

    def _note_unreadable_products(self, programs: Collection[str]) -> None:
        """Note in the project just imported which of its devices cannot be edited, and their
        products: those of the hardware ``programs`` whose application could not be read."""
        if self._pid is None or not programs:
            return
        concerned = {
            device.node_id: device
            for device in self.unloaded_devices
            if device.program_ref in programs
        }
        products: dict[str, list[str]] = {}
        for row in self._svc.devices(self._pid):
            device = concerned.get(row.id)
            if device is None:
                continue
            product = " ".join(filter(None, (row.product_name, row.order_number)))
            label = " ".join(filter(None, (device.individual_address, device.name)))
            products.setdefault(product or row.product_ref_id, []).append(label or "?")
        if not products:
            return
        detail = "; ".join(
            f"{product} ({', '.join(devices)})"
            for product, devices in sorted(products.items())
        )
        self._svc.add_import_note(
            self._pid, ImportLoss(UNREADABLE_PRODUCTS, len(concerned), detail)
        )
        self._log.warning(
            "devices without their product data, as it could not be read",
            devices=detail,
            shown=True,
        )

    def _import_product_data(self) -> None:
        """Import the project's product data into the catalog when its devices use hardware programs
        the catalog does not have (or whose product file is gone), or products (e.g. another color)
        it does not have, and the project carries them: the
        project then opens with them editable, also on a computer it was not made on. Best effort,
        as a missing product only leaves its devices not editable."""
        if self._pid is None:
            return
        try:
            programs = set(self._svc.device_programs(self._pid).values())
            unknown = {p for p in programs if not self._catalog.has_product_file(p)}
            carried = unknown and unknown & self._svc.product_data_programs(self._pid)
            used = {
                d.product for d in self._svc.device_products(self._pid) if d.product
            }
            products = {p for p in used if not self._catalog.has_product(p)}
            carried_products = products and self._carried_products(self._pid, products)
            if not carried and not carried_products:
                return
            from xknxeditor.app.master_data import master_xml_bytes

            # The app's master data only when the project has none of its own (it may download).
            own_master = self._svc.project(self._pid).knx_master_xml is not None
            archives = self._svc.product_archives(
                self._pid, None if own_master else master_xml_bytes()
            )
            if not archives:
                self._log.warning(
                    "product data of the project not imported: no master data",
                    programs=len(carried),
                    products=len(carried_products),
                )
                return
            self._log.info(
                "importing the project's product data into the catalog",
                programs=len(carried),
                products=len(carried_products),
            )
            report = self.product_import_progress
            if report is not None:
                report(0, 0)
            added = [
                product
                for archive in archives
                for product in self._catalog.import_project_archive(
                    archive, progress=report, parsed_share=self.product_import_share
                )
            ]
            self._log.info(
                "catalog updated from the project's product data",
                programs=len(carried),
                added=len(added),
            )
        except Exception as e:
            self._log.warning(
                "could not import the project's product data",
                error=f"{type(e).__name__}: {e}",
            )

    def _carried_products(self, pid: str, products: set[str]) -> set[str]:
        """Those of ``products`` the project's product data has."""
        named = {
            (program, product)
            for program, stored in self._svc.stored_products(pid).items()
            for product in products & stored
        }
        lacking = self._svc.undeclared_products(pid, {program for program, _ in named})
        return products & (
            self._svc.imported_products(pid)
            | {product for _, product in named - lacking}
        )

    def _check_stored_products(
        self, pid: str, stored: Mapping[str, Collection[str]]
    ) -> None:
        """Look once whether the data of a program has the products it names, where the catalog has
        one in another file than the program: an older version read only the program's file, and
        named the product all the same. The data of all others need not be read."""
        doubtful = {
            program
            for program, products in stored.items()
            if program not in self._checked_programs
            and any(
                (own := self._catalog.get_product_source(product, program)) is not None
                and own != self._catalog.get_program_source(program)
                for product in products
            )
        }
        if doubtful:
            self._undeclared_products |= self._svc.undeclared_products(pid, doubtful)
            self._checked_programs |= doubtful

    def _sync_product_data(self) -> None:
        """Add to the project's product data what its devices use and it does not carry yet (a
        device added from the catalog, or given another application program), from the product files
        the catalog has them from, so the project carries the product data of every device. Called
        after each structural change: finding what is missing is cheap, the rest runs in the
        background (it reads and packs megabytes) and the main thread stores the result
        (take_product_data). A change while it runs makes it look again afterwards."""
        with self._product_lock:
            if self._product_running:
                self._product_again = True
                return
        job = self._product_job()
        if job is None:
            return
        with self._product_lock:
            self._product_running = True
            self._product_again = False
        threading.Thread(
            target=self._run_product_sync, args=(job,), name="product-data", daemon=True
        ).start()

    def _product_job(self) -> _ProductJob | None:
        """What the background sync needs (under the shared lock), or ``None`` when the project's
        product data lacks nothing a product file of the catalog has. Best effort."""
        if self._pid is None:
            return None
        try:
            if self._imported_programs is None:
                self._imported_programs = frozenset(
                    self._svc.imported_product_programs(self._pid)
                )
                self._imported_products = frozenset(
                    self._svc.imported_products(self._pid)
                )
                self._undeclared_products.clear()
                self._checked_programs.clear()
            if self._unavailable_generation != self._catalog.generation:
                self._unavailable_products.clear()
                self._unavailable_generation = self._catalog.generation
            named = self._svc.stored_products(self._pid)
            self._check_stored_products(self._pid, named)
            stored = {
                program: {
                    product
                    for product in products
                    if (program, product) not in self._undeclared_products
                }
                for program, products in named.items()
            }
            missing = missing_programs(
                [
                    d
                    for d in self._svc.device_products(self._pid)
                    if (d.hardware2program, d.product) not in self._unavailable_products
                ],
                self._imported_programs,
                self._imported_products,
                stored,
            )
            if not missing:
                return None
            from xknxeditor.app.plugins.project.knxproj_manufacturer import (
                product_sources,
                program_sources,
            )

            needed, skipped = program_sources(missing, self._catalog)
            # What no product file has stays missing until the catalog changes.
            self._unavailable_products |= {
                (program, d.product) for program in skipped for d in missing[program]
            }
            if not needed:
                return None
            return _ProductJob(
                generation=self._load_generation,
                missing={p: u for p, u in missing.items() if p not in skipped},
                needed=needed,
                products=product_sources(
                    [d for users in missing.values() for d in users], self._catalog
                ),
                known=self._imported_programs | stored.keys(),
            )
        except Exception as e:
            self._log.warning(
                "could not add product data to the project",
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _product_rows(self, job: _ProductJob) -> dict[str, Row]:
        """The product data of each program ``job`` lacks (no lock needed)."""
        from xknxeditor.app.plugins.project.knxproj_manufacturer import (
            read_manufacturer_bundle,
        )

        try:
            bundle = read_manufacturer_bundle(job.needed, variants=job.products)
            if bundle.damaged_files:
                self._log.warning(
                    "product files cannot be read whole, nothing was taken from them",
                    files=", ".join(bundle.damaged_files),
                )
            return product_rows(bundle.extra_files, job.missing, job.known)
        except Exception as e:
            self._log.warning(
                "could not add product data to the project",
                error=f"{type(e).__name__}: {e}",
            )
            return {}

    def _run_product_sync(self, job: _ProductJob) -> None:
        rows = self._product_rows(job)
        with self._product_lock:
            self._product_results.append((job, rows))
            self._product_running = False

    @io_guarded(lambda: None)
    def take_product_data(self) -> None:
        """Store what the background sync grew (main thread, every frame), and look again when the
        project changed while it ran."""
        with self._product_lock:
            if not self._product_results and not (
                self._product_again and not self._product_running
            ):
                return
            results, self._product_results = self._product_results, []
        for job, rows in results:
            self._store_product_data(job, rows)
        with self._product_lock:
            again = self._product_again and not self._product_running
            if again:
                self._product_again = False
        if again:
            self._sync_product_data()

    def _store_product_data(self, job: _ProductJob, rows: dict[str, Row]) -> None:
        """Store what the sync of ``job`` read (under the shared lock), unless another project is
        open by now."""
        if self._pid is None or job.generation != self._load_generation:
            return
        if rows:
            try:
                self._svc.store_product_rows(self._pid, rows)
            except ProjectWriteError as e:
                # The project can still be closed, or saved somewhere else.
                self._log.warning(
                    "could not add product data to the project", error=str(e)
                )
                return
        for program, (products, _data) in rows.items():
            self._undeclared_products -= {(program, product) for product in products}
        unavailable = {
            (program, d.product)
            for program, users in job.missing.items()
            for d in users
            if program not in rows or (d.product and d.product not in rows[program][0])
        }
        self._unavailable_products |= unavailable
        self._log.info(
            "product data added to the project",
            programs=len(rows),
            unavailable=len({program for program, _product in unavailable}),
        )

    def _finish_product_data(self) -> None:
        """Complete a sync still due before the project closes: what a device added just before
        needs is then in the file, not only in the catalog."""
        with self._product_lock:
            results, self._product_results = self._product_results, []
            due = self._product_running or self._product_again
            self._product_again = False
        for job, rows in results:
            self._store_product_data(job, rows)
        if not due:
            return
        job = self._product_job()
        if job is not None:
            self._store_product_data(job, self._product_rows(job))

    def compact(
        self,
        progress: "ProgressCallback | None" = None,
        cancelled: Callable[[], bool] | None = None,
        expected: "ProductPruneReport | None" = None,
    ) -> "CompactResult | None":
        """Remove stored product data no device uses and compact the project file.

        Not undoable. Holds the shared lock for the whole operation; raises
        :class:`~xknxeditor.proj.CompactCancelled` when ``cancelled`` is set before the write, and
        :class:`~xknxeditor.proj.CompactChanged` when more would be removed than ``expected``
        (the report of :meth:`analyse_compaction`) names."""
        if self._pid is None:
            return None
        with self._io_lock:
            result = self._svc.compact(self._pid, progress, cancelled, expected)
            self._labelled_history = None
            self._revision_cache.clear()
            self._imported_programs = None
            self._bump(structural=False)
        self._log.info(
            "project compacted",
            removed_applications=len(result.report.application_programs),
            removed_manufacturers=len(result.report.manufacturers),
            size_before=result.file_size_before,
            size_after=result.file_size_after,
        )
        return result
